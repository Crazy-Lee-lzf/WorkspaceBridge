"""Persistent service-owned result references for bounded MCP responses."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from .audit import AuditLogger
from .config import Config


class ResultStore:
    """Store large text payloads and expose bounded, audited readers."""

    REF_PATTERN = re.compile(r"^res_[0-9a-f]{16}$")
    ENTRY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

    def __init__(self, config: Config, audit: AuditLogger):
        self.config = config
        self.audit = audit
        self.result_dir = Path(config.state.result_dir)
        self.result_dir.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        request_id: str,
        operation: str,
        entries: dict[str, str],
        metadata: dict | None = None,
        source_truncated: bool = False,
    ) -> dict | None:
        valid_entries = {
            name: value
            for name, value in entries.items()
            if isinstance(value, str) and value
        }
        if not valid_entries:
            return None
        for name in valid_entries:
            self._validate_entry_name(name)

        result_ref = f"res_{uuid.uuid4().hex[:16]}"
        temporary = Path(
            tempfile.mkdtemp(prefix=f".{result_ref}_", dir=self.result_dir)
        )
        destination = self.result_dir / result_ref
        maximum = self.config.limits.max_result_mb * 1024 * 1024
        manifest_entries = []
        any_storage_truncated = False
        try:
            for name, value in valid_entries.items():
                raw = value.encode("utf-8")
                stored = raw[:maximum]
                storage_truncated = len(stored) < len(raw)
                if storage_truncated:
                    stored_text = stored.decode("utf-8", errors="ignore")
                    stored = stored_text.encode("utf-8")
                else:
                    stored_text = value
                any_storage_truncated = any_storage_truncated or storage_truncated
                entry_path = temporary / f"{name}.txt"
                entry_path.write_bytes(stored)
                manifest_entries.append(
                    {
                        "name": name,
                        "bytes": len(stored),
                        "chars": len(stored_text),
                        "lines": len(stored_text.splitlines()),
                        "sha256": hashlib.sha256(stored).hexdigest(),
                        "storage_truncated": storage_truncated,
                        "original_bytes": len(raw),
                    }
                )
            manifest = {
                "result_ref": result_ref,
                "operation": operation,
                "request_id": request_id,
                "created_at": time.time(),
                "source_truncated": bool(source_truncated),
                "storage_truncated": any_storage_truncated,
                "metadata": metadata or {},
                "entries": manifest_entries,
            }
            (temporary / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temporary, destination)
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        return {
            "result_ref": result_ref,
            "entries": manifest_entries,
            "source_truncated": bool(source_truncated),
            "storage_truncated": any_storage_truncated,
        }

    def reference_info(self, result_ref: str) -> dict:
        """Return stored-reference metadata for internal reuse without an audit read."""
        manifest = self._manifest(result_ref)
        return {
            "result_ref": result_ref,
            "entries": manifest.get("entries", []),
            "source_truncated": bool(manifest.get("source_truncated")),
            "storage_truncated": bool(manifest.get("storage_truncated")),
        }

    def read_result(
        self,
        request_id: str,
        result_ref: str,
        entry: str | None = None,
        offset_chars: int = 0,
        max_chars: int = 10000,
    ) -> dict:
        manifest = self._manifest(result_ref)
        if entry is None:
            self.audit.log_tool_call(
                request_id,
                "wb_read_result",
                relative_path=result_ref,
                risk_level="low",
            )
            return manifest
        if isinstance(offset_chars, bool) or not isinstance(offset_chars, int) or offset_chars < 0:
            raise ValueError("offset_chars must be an integer greater than or equal to 0")
        limit = self._validate_max_chars(max_chars)
        record = self._entry_record(manifest, entry)
        text = self._entry_text(result_ref, entry)
        content = text[offset_chars : offset_chars + limit]
        next_offset = offset_chars + len(content)
        has_more = next_offset < len(text)
        self.audit.log_tool_call(
            request_id,
            "wb_read_result",
            relative_path=f"{result_ref}:{entry}",
            risk_level="low",
        )
        return {
            "result_ref": result_ref,
            "entry": entry,
            "offset_chars": offset_chars,
            "content": content,
            "returned_chars": len(content),
            "total_chars": len(text),
            "truncated": has_more or offset_chars > 0,
            "has_more": has_more,
            "next_offset_chars": next_offset if has_more else None,
            "sha256": record["sha256"],
            "source_truncated": manifest["source_truncated"],
            "storage_truncated": record["storage_truncated"],
        }

    def read_result_range(
        self,
        request_id: str,
        result_ref: str,
        entry: str,
        start_line: int = 1,
        end_line: int | None = None,
        max_chars: int = 10000,
    ) -> dict:
        if isinstance(start_line, bool) or not isinstance(start_line, int) or start_line < 1:
            raise ValueError("start_line must be an integer greater than or equal to 1")
        if end_line is not None:
            if isinstance(end_line, bool) or not isinstance(end_line, int):
                raise ValueError("end_line must be an integer")
            if end_line < start_line:
                raise ValueError("end_line must be greater than or equal to start_line")
        limit = self._validate_max_chars(max_chars)
        manifest = self._manifest(result_ref)
        record = self._entry_record(manifest, entry)
        text = self._entry_text(result_ref, entry)
        lines = text.splitlines(keepends=True)
        total_lines = len(lines)
        requested_end = total_lines if end_line is None else min(end_line, total_lines)
        selected = lines[start_line - 1 : requested_end] if start_line <= total_lines else []
        chunks: list[str] = []
        used = 0
        returned_lines = 0
        partial_line = False
        for line in selected:
            remaining = limit - used
            if remaining <= 0:
                break
            if len(line) <= remaining:
                chunks.append(line)
                used += len(line)
                returned_lines += 1
                continue
            if not chunks:
                chunks.append(line[:remaining])
                used += remaining
                returned_lines = 1
                partial_line = True
            break
        actual_end = start_line + returned_lines - 1 if returned_lines else None
        truncated = returned_lines < len(selected) or partial_line
        has_more = truncated or requested_end < total_lines
        next_start = None
        if has_more and not partial_line:
            next_start = start_line + returned_lines
        self.audit.log_tool_call(
            request_id,
            "wb_read_result_range",
            relative_path=f"{result_ref}:{entry}",
            risk_level="low",
        )
        return {
            "result_ref": result_ref,
            "entry": entry,
            "content": "".join(chunks),
            "total_lines": total_lines,
            "requested_start_line": start_line,
            "requested_end_line": end_line,
            "returned_start_line": start_line if returned_lines else None,
            "returned_end_line": actual_end,
            "returned_lines": returned_lines,
            "truncated": truncated,
            "partial_line": partial_line,
            "has_more": has_more,
            "next_start_line": next_start,
            "sha256": record["sha256"],
            "source_truncated": manifest["source_truncated"],
            "storage_truncated": record["storage_truncated"],
        }

    def _manifest(self, result_ref: str) -> dict:
        directory = self._result_path(result_ref)
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"Result not found: {result_ref}")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Result manifest is invalid: {result_ref}") from exc
        return manifest

    def _entry_text(self, result_ref: str, entry: str) -> str:
        self._validate_entry_name(entry)
        path = self._result_path(result_ref) / f"{entry}.txt"
        if not path.is_file():
            raise ValueError(f"Result entry not found: {entry}")
        return path.read_text(encoding="utf-8", errors="replace")

    def _result_path(self, result_ref: str) -> Path:
        if not isinstance(result_ref, str) or not self.REF_PATTERN.fullmatch(result_ref):
            raise ValueError("result_ref is invalid")
        path = self.result_dir / result_ref
        if not path.is_dir():
            raise ValueError(f"Result not found: {result_ref}")
        return path

    def _entry_record(self, manifest: dict, entry: str) -> dict:
        self._validate_entry_name(entry)
        for record in manifest.get("entries", []):
            if record.get("name") == entry:
                return record
        raise ValueError(f"Result entry not found: {entry}")

    @classmethod
    def _validate_entry_name(cls, entry: str) -> None:
        if not isinstance(entry, str) or not cls.ENTRY_PATTERN.fullmatch(entry):
            raise ValueError("result entry name is invalid")

    def _validate_max_chars(self, max_chars: int) -> int:
        if isinstance(max_chars, bool) or not isinstance(max_chars, int):
            raise ValueError("max_chars must be an integer")
        if max_chars < 1 or max_chars > self.config.execution.max_stdout_chars:
            raise ValueError(
                f"max_chars must be between 1 and {self.config.execution.max_stdout_chars}"
            )
        return max_chars
