"""File operation tools: list, read, write, patch, copy, move, delete, restore."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Optional

from ..audit import AuditLogger
from ..config import Config
from ..filenames import safe_filename_component
from ..security.guards import PathGuard, get_file_info, sha256_file


def _apply_unified_patch_text(original: str, patch_content: str) -> str:
    """Apply unified-diff hunks to one text file without external tools."""
    import re

    newline = "\r\n" if "\r\n" in original else "\n"
    had_final_newline = original.endswith(("\n", "\r"))
    source = original.splitlines()
    patch_lines = patch_content.splitlines()
    output: list[str] = []
    source_index = 0
    index = 0
    hunk_pattern = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
    applied_hunks = 0

    while index < len(patch_lines):
        line = patch_lines[index]
        match = hunk_pattern.match(line)
        if not match:
            index += 1
            continue

        old_start = int(match.group(1))
        hunk_source_index = max(0, old_start - 1)
        if hunk_source_index < source_index:
            raise ValueError("Patch failed: overlapping or out-of-order hunks")
        output.extend(source[source_index:hunk_source_index])
        source_index = hunk_source_index
        index += 1

        while index < len(patch_lines) and not hunk_pattern.match(patch_lines[index]):
            hunk_line = patch_lines[index]
            index += 1
            if hunk_line.startswith("\\ No newline at end of file"):
                continue
            if not hunk_line:
                raise ValueError("Patch failed: malformed hunk line")
            marker, text = hunk_line[0], hunk_line[1:]
            if marker == " ":
                if source_index >= len(source) or source[source_index] != text:
                    raise ValueError(f"Patch failed: context mismatch near line {source_index + 1}")
                output.append(source[source_index])
                source_index += 1
            elif marker == "-":
                if source_index >= len(source) or source[source_index] != text:
                    raise ValueError(f"Patch failed: removal mismatch near line {source_index + 1}")
                source_index += 1
            elif marker == "+":
                output.append(text)
            else:
                raise ValueError(f"Patch failed: unsupported hunk marker {marker!r}")
        applied_hunks += 1

    if applied_hunks == 0:
        raise ValueError("Patch failed: no unified diff hunks found")
    output.extend(source[source_index:])
    result = newline.join(output)
    if had_final_newline:
        result += newline
    return result


class FileTools:
    """Secure file operations within allowed roots."""

    MAX_MULTI_READ_FILES = 10

    def __init__(self, config: Config, audit: AuditLogger):
        self.config = config
        self.audit = audit
        self.guard = PathGuard(config)

    def list_directory(self, request_id: str, root: str, path: str = "",
                       max_entries: Optional[int] = None) -> dict:
        max_e = max_entries or self.config.limits.max_directory_entries
        real = self.guard.resolve(root, path)
        if not os.path.isdir(real):
            raise ValueError(f"Not a directory: {path}")

        entries = []
        with os.scandir(real) as it:
            for entry in it:
                if len(entries) >= max_e:
                    break
                info = {
                    "name": entry.name,
                    "is_dir": entry.is_dir(),
                    "size": entry.stat().st_size if not entry.is_dir() else 0,
                    "modified": entry.stat().st_mtime,
                }
                entries.append(info)

        self.audit.log_tool_call(request_id, "wb_list_directory", root=root,
                                 relative_path=path, risk_level="low")
        return {
            "root": root,
            "path": path,
            "entries": entries,
            "count": len(entries),
            "truncated": len(entries) >= max_e,
        }

    def read_file(self, request_id: str, root: str, path: str) -> dict:
        real = self.guard.resolve(root, path)
        if not os.path.isfile(real):
            raise ValueError(f"Not a file: {path}")

        max_bytes = self.config.limits.max_read_file_mb * 1024 * 1024
        file_size = os.path.getsize(real)
        truncated = file_size > max_bytes

        with open(real, "rb") as f:
            content = f.read(max_bytes)

        # Try to decode as text
        try:
            text = content.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            text = content.hex()
            encoding = "hex"

        file_hash = sha256_file(real, max_bytes * 2)
        info = get_file_info(real)

        self.audit.log_tool_call(request_id, "wb_read_file", root=root,
                                 relative_path=path, risk_level="low",
                                 file_hash=file_hash, file_size=file_size)
        return {
            "root": root,
            "path": path,
            "content": text,
            "encoding": encoding,
            "size": file_size,
            "sha256": file_hash,
            "modified": info["modified"],
            "truncated": truncated,
        }

    def read_files(self, request_id: str, root: str, paths: list[str],
                   max_chars_per_file: Optional[int] = None,
                   max_total_chars: Optional[int] = None) -> dict:
        """Read several files while bounding aggregate response content."""
        if not isinstance(paths, list) or not paths:
            raise ValueError("paths must be a non-empty array")
        if len(paths) > self.MAX_MULTI_READ_FILES:
            raise ValueError(f"paths exceeds maximum of {self.MAX_MULTI_READ_FILES}")
        if not all(isinstance(path, str) and path for path in paths):
            raise ValueError("paths must contain non-empty strings")
        self.guard.resolve(root, ".")

        output_limit = self.config.execution.max_stdout_chars
        if max_total_chars is not None:
            if isinstance(max_total_chars, bool) or not isinstance(max_total_chars, int):
                raise ValueError("max_total_chars must be an integer")
            if max_total_chars < 1 or max_total_chars > output_limit:
                raise ValueError(f"max_total_chars must be between 1 and {output_limit}")
            output_limit = max_total_chars
        if output_limit < len(paths):
            raise ValueError("max_total_chars must be at least the number of paths")

        requested_per_file = 10000 if max_chars_per_file is None else max_chars_per_file
        if isinstance(requested_per_file, bool) or not isinstance(requested_per_file, int):
            raise ValueError("max_chars_per_file must be an integer")
        if requested_per_file < 1 or requested_per_file > self.config.execution.max_stdout_chars:
            raise ValueError(
                "max_chars_per_file must be between 1 and "
                f"{self.config.execution.max_stdout_chars}"
            )

        effective_per_file = min(requested_per_file, output_limit // len(paths))
        results = []
        succeeded = 0
        failed = 0
        content_chars = 0
        for index, path in enumerate(paths):
            try:
                item = self.read_file(f"{request_id}:{index}", root, path)
                content = item["content"]
                clipped = len(content) > effective_per_file
                if clipped:
                    content = content[:effective_per_file]
                results.append({
                    "path": path,
                    "status": "succeeded",
                    "content": content,
                    "encoding": item["encoding"],
                    "size": item["size"],
                    "sha256": item["sha256"],
                    "modified": item["modified"],
                    "truncated": item["truncated"] or clipped,
                })
                content_chars += len(content)
                succeeded += 1
            except ValueError as exc:
                results.append({"path": path, "status": "failed", "error": str(exc)})
                failed += 1

        self.audit.log_tool_call(
            request_id, "wb_read_files", root=root,
            relative_path=f"{len(paths)} paths", risk_level="low",
        )
        return {
            "root": root,
            "counts": {"total": len(paths), "succeeded": succeeded, "failed": failed},
            "limits": {
                "max_total_chars": output_limit,
                "max_chars_per_file": effective_per_file,
            },
            "content_chars": content_chars,
            "files": results,
        }

    def read_file_range(self, request_id: str, root: str, path: str,
                        start_line: int = 1, end_line: Optional[int] = None,
                        max_chars: Optional[int] = None) -> dict:
        """Read a 1-based inclusive line range from a UTF-8 text file."""
        if isinstance(start_line, bool) or not isinstance(start_line, int) or start_line < 1:
            raise ValueError("start_line must be an integer greater than or equal to 1")
        if end_line is not None:
            if isinstance(end_line, bool) or not isinstance(end_line, int):
                raise ValueError("end_line must be an integer")
            if end_line < start_line:
                raise ValueError("end_line must be greater than or equal to start_line")

        output_limit = self.config.execution.max_stdout_chars if max_chars is None else max_chars
        if isinstance(output_limit, bool) or not isinstance(output_limit, int):
            raise ValueError("max_chars must be an integer")
        if output_limit < 1 or output_limit > self.config.execution.max_stdout_chars:
            raise ValueError(
                f"max_chars must be between 1 and {self.config.execution.max_stdout_chars}"
            )

        real = self.guard.resolve(root, path)
        if not os.path.isfile(real):
            raise ValueError(f"Not a file: {path}")
        file_size = os.path.getsize(real)
        max_bytes = self.config.limits.max_read_file_mb * 1024 * 1024
        if file_size > max_bytes:
            raise ValueError(
                f"File exceeds max read size ({self.config.limits.max_read_file_mb}MB)"
            )

        raw = Path(real).read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Range read requires a UTF-8 text file") from exc

        lines = text.splitlines(keepends=True)
        total_lines = len(lines)
        requested_end = total_lines if end_line is None else min(end_line, total_lines)
        selected = lines[start_line - 1:requested_end] if start_line <= total_lines else []

        chunks: list[str] = []
        used_chars = 0
        returned_lines = 0
        partial_line = False
        for line in selected:
            remaining = output_limit - used_chars
            if remaining <= 0:
                break
            if len(line) <= remaining:
                chunks.append(line)
                used_chars += len(line)
                returned_lines += 1
                continue
            if not chunks:
                chunks.append(line[:remaining])
                used_chars += remaining
                returned_lines = 1
                partial_line = True
            break

        actual_end = start_line + returned_lines - 1 if returned_lines else None
        truncated = returned_lines < len(selected) or partial_line
        has_more = truncated or requested_end < total_lines
        next_start_line = None
        if has_more and not partial_line:
            next_start_line = start_line + returned_lines

        file_hash = sha256_file(real, max_bytes * 2)
        info = get_file_info(real)
        self.audit.log_tool_call(
            request_id, "wb_read_file_range", root=root, relative_path=path,
            risk_level="low", file_hash=file_hash, file_size=file_size,
        )
        return {
            "root": root,
            "path": path,
            "content": "".join(chunks),
            "encoding": "utf-8",
            "size": file_size,
            "sha256": file_hash,
            "modified": info["modified"],
            "total_lines": total_lines,
            "requested_start_line": start_line,
            "requested_end_line": end_line,
            "returned_start_line": start_line if returned_lines else None,
            "returned_end_line": actual_end,
            "returned_lines": returned_lines,
            "truncated": truncated,
            "partial_line": partial_line,
            "has_more": has_more,
            "next_start_line": next_start_line,
        }

    def write_file(self, request_id: str, root: str, path: str,
                   content: str, encoding: str = "utf-8",
                   expected_sha256: str = "") -> dict:
        real = self.guard.validate_write(root, path)

        # Conflict detection: if expected_sha256 provided, verify current file matches
        if expected_sha256 and os.path.exists(real):
            current_hash = sha256_file(real)
            if current_hash != expected_sha256:
                raise ValueError(
                    f"CONFLICT: file was modified since last read. "
                    f"Expected SHA256={expected_sha256[:12]}..., Current SHA256={current_hash[:12]}..."
                )

        max_bytes = self.config.limits.max_write_file_mb * 1024 * 1024
        if encoding == "hex":
            data = bytes.fromhex(content)
        elif encoding == "base64":
            import base64
            data = base64.b64decode(content)
        else:
            data = content.encode("utf-8")

        if len(data) > max_bytes:
            raise ValueError(f"Content exceeds max write size ({self.config.limits.max_write_file_mb}MB)")

        # Snapshot before write
        old_hash = None
        snapshot_path = None
        if self.config.policy.snapshot_before_write and os.path.exists(real):
            old_hash = sha256_file(real)
            snapshot_dir = os.path.join(self.config.state.trash_dir, "snapshots")
            os.makedirs(snapshot_dir, exist_ok=True)
            snapshot_name = safe_filename_component(
                f"{request_id}_{time.time_ns()}_{os.path.basename(path)}"
            )
            snapshot_path = os.path.join(snapshot_dir, snapshot_name)
            shutil.copy2(real, snapshot_path)

        # Atomic write: write to temp file then rename
        dir_name = os.path.dirname(real)
        os.makedirs(dir_name, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=dir_name, prefix=".wb_tmp_")
        try:
            os.write(fd, data)
            os.fsync(fd)
            os.close(fd)
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, real)
        except Exception:
            os.close(fd)
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

        new_hash = sha256_file(real)
        info = get_file_info(real)

        self.audit.log_tool_call(request_id, "wb_write_file", root=root,
                                 relative_path=path, risk_level="medium",
                                 file_hash=new_hash, file_size=len(data))
        self.audit.log_file_change(request_id, root, path, "write",
                                   old_hash=old_hash, new_hash=new_hash,
                                   snapshot_path=snapshot_path)
        return {
            "root": root,
            "path": path,
            "size": len(data),
            "sha256": new_hash,
            "modified": info["modified"],
            "had_snapshot": snapshot_path is not None,
        }

    def apply_patch(self, request_id: str, root: str, path: str,
                    patch_content: str, expected_sha256: str = "") -> dict:
        """Apply a unified diff patch to a single text file."""
        real = self.guard.validate_write(root, path)
        if not os.path.isfile(real):
            raise ValueError(f"Not a file: {path}")

        current_hash = sha256_file(real)
        if expected_sha256 and current_hash != expected_sha256:
            raise ValueError(
                f"CONFLICT: file was modified since last read. "
                f"Expected SHA256={expected_sha256[:12]}..., Current SHA256={current_hash[:12]}..."
            )

        raw = Path(real).read_bytes()
        try:
            original = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Patch failed: target file is not UTF-8 text") from exc
        patched = _apply_unified_patch_text(original, patch_content)

        snapshot_path = None
        if self.config.policy.snapshot_before_write:
            snapshot_dir = os.path.join(self.config.state.trash_dir, "snapshots")
            os.makedirs(snapshot_dir, exist_ok=True)
            snapshot_name = safe_filename_component(
                f"{request_id}_{time.time_ns()}_{os.path.basename(path)}"
            )
            snapshot_path = os.path.join(snapshot_dir, snapshot_name)
            shutil.copy2(real, snapshot_path)

        dir_name = os.path.dirname(real)
        fd, temp_path = tempfile.mkstemp(dir=dir_name, prefix=".wb_patch_")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(patched.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, real)
        except Exception:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
            raise

        new_hash = sha256_file(real)
        self.audit.log_tool_call(
            request_id, "wb_apply_patch", root=root, relative_path=path,
            risk_level="medium", file_hash=new_hash,
        )
        self.audit.log_file_change(
            request_id, root, path, "patch", old_hash=current_hash,
            new_hash=new_hash, snapshot_path=snapshot_path,
        )
        return {"root": root, "path": path, "sha256": new_hash, "patched": True}

    def copy_path(self, request_id: str, root: str, source: str,
                  destination: str) -> dict:
        real_src = self.guard.resolve(root, source)
        real_dst = self.guard.validate_write(root, destination)

        if not os.path.exists(real_src):
            raise ValueError(f"Source not found: {source}")
        if os.path.exists(real_dst):
            raise ValueError(f"Destination already exists: {destination}")

        os.makedirs(os.path.dirname(real_dst), exist_ok=True)

        if os.path.isdir(real_src):
            shutil.copytree(real_src, real_dst)
        else:
            shutil.copy2(real_src, real_dst)

        new_hash = sha256_file(real_dst) if os.path.isfile(real_dst) else None
        self.audit.log_tool_call(request_id, "wb_copy_path", root=root,
                                 relative_path=f"{source} -> {destination}",
                                 risk_level="medium", file_hash=new_hash)
        self.audit.log_file_change(
            request_id, root, destination, "copy", new_hash=new_hash,
        )
        return {"source": source, "destination": destination, "copied": True}

    def move_path(self, request_id: str, root: str, source: str,
                  destination: str) -> dict:
        real_src = self.guard.resolve(root, source)
        real_dst = self.guard.validate_write(root, destination)

        if not os.path.exists(real_src):
            raise ValueError(f"Source not found: {source}")
        if os.path.exists(real_dst):
            raise ValueError(f"Destination already exists: {destination}")

        source_hash = sha256_file(real_src) if os.path.isfile(real_src) else None
        os.makedirs(os.path.dirname(real_dst), exist_ok=True)
        shutil.move(real_src, real_dst)

        self.audit.log_tool_call(request_id, "wb_move_path", root=root,
                                 relative_path=f"{source} -> {destination}",
                                 risk_level="medium")
        self.audit.log_file_change(
            request_id, root, source, "move_from", old_hash=source_hash,
        )
        self.audit.log_file_change(
            request_id, root, destination, "move_to", new_hash=source_hash,
        )
        return {"source": source, "destination": destination, "moved": True}

    def delete_path(self, request_id: str, root: str, path: str) -> dict:
        real = self.guard.validate_write(root, path)
        if not os.path.exists(real):
            raise ValueError(f"Path not found: {path}")

        old_hash = sha256_file(real) if os.path.isfile(real) else None
        if self.config.policy.trash_instead_of_delete:
            trash_dir = self.config.state.trash_dir
            os.makedirs(trash_dir, exist_ok=True)
            trash_name = safe_filename_component(
                f"{request_id}_{time.time_ns()}_{os.path.basename(real)}"
            )
            trash_path = os.path.join(trash_dir, trash_name)
            shutil.move(real, trash_path)
            deleted_id = self.audit.log_deleted_item(request_id, real, trash_path, root, path)
            self.audit.log_file_change(
                request_id, root, path, "delete", old_hash=old_hash,
            )
            self.audit.log_tool_call(request_id, "wb_delete_path", root=root,
                                     relative_path=path, risk_level="high")
            return {
                "path": path,
                "deleted": True,
                "trash_id": f"trash:{deleted_id}",
                "recoverable": True,
            }
        else:
            if os.path.isdir(real):
                shutil.rmtree(real)
            else:
                os.unlink(real)
            self.audit.log_file_change(
                request_id, root, path, "delete", old_hash=old_hash,
            )
            self.audit.log_tool_call(request_id, "wb_delete_path", root=root,
                                     relative_path=path, risk_level="high")
            return {"path": path, "deleted": True, "recoverable": False}

    def restore_deleted(self, request_id: str, original_path: str) -> dict:
        """Restore a previously deleted file from trash.

        original_path is the real filesystem path that was deleted.
        """
        row = self.audit.find_latest_deleted(original_path)

        if not row:
            raise ValueError(f"No deleted record found for: {original_path}")

        deleted_id, trash_path, root, relative_path = row
        trash_entry = Path(trash_path)
        trash_root = Path(self.config.state.trash_dir).resolve(strict=False)
        snapshot_root = (trash_root / "snapshots").resolve(strict=False)
        if trash_entry.is_symlink():
            raise ValueError("Trash entry symlinks are not allowed")
        resolved_trash = trash_entry.resolve(strict=False)
        try:
            trash_common = Path(os.path.commonpath([str(resolved_trash), str(trash_root)]))
            snapshot_common = Path(
                os.path.commonpath([str(resolved_trash), str(snapshot_root)])
            )
        except ValueError as exc:
            raise ValueError("Trash entry is outside the managed state directory") from exc
        if (
            trash_common != trash_root
            or resolved_trash == trash_root
            or snapshot_common == snapshot_root
        ):
            raise ValueError("Trash entry is outside the managed trash directory")
        if not resolved_trash.exists():
            raise ValueError("Trash entry no longer exists")

        real_original = self.guard.validate_write(root, relative_path)
        if os.path.exists(real_original):
            raise ValueError(f"Destination already exists: {original_path}")

        shutil.move(str(resolved_trash), real_original)
        marked_restored = False
        change_id = None
        try:
            if self.audit.mark_deleted_restored(deleted_id, request_id) != 1:
                raise RuntimeError("Trash recovery item state changed before restore completed")
            marked_restored = True
            new_hash = sha256_file(real_original) if os.path.isfile(real_original) else None
            change_id = self.audit.log_file_change(
                request_id, root, relative_path, "restore", new_hash=new_hash,
            )
            self.audit.log_tool_call(
                request_id,
                "wb_restore_deleted",
                root=root,
                relative_path=relative_path,
                risk_level="medium",
            )
        except Exception:
            if change_id is not None:
                try:
                    self.audit.remove_file_change(change_id, request_id)
                except Exception:
                    pass
            if marked_restored:
                try:
                    self.audit.undo_deleted_restored(deleted_id, request_id)
                except Exception:
                    pass
            if os.path.exists(real_original) and not resolved_trash.exists():
                shutil.move(real_original, str(resolved_trash))
            raise
        return {
            "restored": True,
            "trash_id": f"trash:{deleted_id}",
            "root": root,
            "path": relative_path,
        }
