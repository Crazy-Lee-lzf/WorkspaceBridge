"""Transactional multi-file changes for WorkspaceBridge."""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import shutil
import stat
import tempfile
import uuid
from pathlib import Path

from .audit import AuditLogger
from .config import Config
from .schemas import ErrorCode
from .security.guards import PathGuard, sha256_file
from .tools.files import _apply_unified_patch_text


class FileTransactionError(RuntimeError):
    """Raised when an apply-changes transaction fails after preflight."""


class FileTransactionTools:
    """Preflight and atomically apply a bounded set of file changes."""

    MAX_CHANGES = 20
    MAX_TOTAL_MB = 100

    def __init__(self, config: Config, audit: AuditLogger):
        self.config = config
        self.audit = audit
        self.guard = PathGuard(config)

    def apply_changes(
        self,
        request_id: str,
        root: str,
        changes: list[dict],
        dry_run: bool = False,
    ) -> dict:
        if not isinstance(dry_run, bool):
            raise ValueError("dry_run must be a boolean")
        transaction_id = f"txn_{uuid.uuid4().hex[:12]}"
        prepared, total_bytes = self._preflight(root, changes)
        result_changes = [self._public_change(item) for item in prepared]
        counts = self._counts(prepared)

        if dry_run:
            self.audit.log_tool_call(
                request_id,
                "wb_apply_changes",
                root=root,
                relative_path=f"{len(prepared)} changes",
                command_summary=f"dry-run {transaction_id}",
                risk_level="medium",
            )
            return {
                "transaction_id": transaction_id,
                "root": root,
                "status": "validated",
                "dry_run": True,
                "counts": counts,
                "total_bytes": total_bytes,
                "rollback": {"available": False, "used": False},
                "changes": result_changes,
            }

        changed = [item for item in prepared if item["changed"]]
        backup_category = "snapshots" if self.config.policy.snapshot_before_write else "transactions"
        backup_root = Path(self.config.state.trash_dir) / backup_category / transaction_id
        created_directories: list[str] = []
        applied: list[dict] = []
        cleanup_warning = None

        try:
            self._create_backups(changed, backup_root)
            created_directories = self._create_parent_directories(root, changed)
            for item in changed:
                self._atomic_write(item["real_path"], item["data"], item["old_mode"])
                applied.append(item)
                actual_hash = sha256_file(item["real_path"])
                if actual_hash != item["new_sha256"]:
                    raise OSError(f"post-write hash mismatch for {item['path']}")
        except Exception as exc:
            rollback_errors = self._rollback(applied, created_directories)
            if not rollback_errors:
                shutil.rmtree(backup_root, ignore_errors=True)
            rollback_status = "failed" if rollback_errors else "succeeded"
            self.audit.log_tool_call(
                request_id,
                "wb_apply_changes",
                root=root,
                relative_path=f"{len(prepared)} changes",
                command_summary=f"{transaction_id} rollback={rollback_status}",
                risk_level="high",
                error_code=ErrorCode.TRANSACTION_FAILED.value,
            )
            detail = (
                f"Transaction {transaction_id} failed and rollback {rollback_status}: {exc}"
            )
            if rollback_errors:
                detail += "; rollback errors: " + " | ".join(rollback_errors[:5])
            raise FileTransactionError(detail) from exc

        if not self.config.policy.snapshot_before_write and backup_root.exists():
            try:
                shutil.rmtree(backup_root, ignore_errors=False)
            except OSError as exc:
                cleanup_warning = str(exc)

        for item in prepared:
            snapshot_path = item.get("backup_path") if self.config.policy.snapshot_before_write else None
            if item["changed"]:
                change_id = self.audit.log_file_change(
                    request_id,
                    root,
                    item["path"],
                    f"transaction_{item['operation']}",
                    old_hash=item["old_sha256"],
                    new_hash=item["new_sha256"],
                    snapshot_path=snapshot_path,
                )
                if snapshot_path:
                    item["snapshot_id"] = f"snapshot:{change_id}"
        self.audit.log_tool_call(
            request_id,
            "wb_apply_changes",
            root=root,
            relative_path=f"{len(prepared)} changes",
            command_summary=transaction_id,
            risk_level="high",
        )
        return {
            "transaction_id": transaction_id,
            "root": root,
            "status": "succeeded",
            "dry_run": False,
            "counts": counts,
            "total_bytes": total_bytes,
            "rollback": {
                "available": any(item.get("backup_path") for item in prepared),
                "used": False,
            },
            "backup_cleanup_failed": cleanup_warning is not None,
            "changes": [self._public_change(item) for item in prepared],
        }

    def _preflight(self, root: str, changes: list[dict]) -> tuple[list[dict], int]:
        if not isinstance(changes, list) or not changes:
            raise ValueError("changes must be a non-empty array")
        if len(changes) > self.MAX_CHANGES:
            raise ValueError(f"changes exceeds maximum of {self.MAX_CHANGES}")
        self.guard.validate_write(root, ".")

        max_file_bytes = self.config.limits.max_write_file_mb * 1024 * 1024
        max_total_bytes = min(
            self.MAX_TOTAL_MB * 1024 * 1024,
            max_file_bytes * 2,
        )
        prepared: list[dict] = []
        seen_paths: set[str] = set()
        seen_ids: set[str] = set()
        total_bytes = 0

        for index, change in enumerate(changes):
            if not isinstance(change, dict):
                raise ValueError(f"changes[{index}] must be an object")
            operation = change.get("operation")
            if operation not in {"write", "patch"}:
                raise ValueError(f"changes[{index}].operation must be write or patch")
            path = change.get("path")
            if not isinstance(path, str) or not path:
                raise ValueError(f"changes[{index}].path must be a non-empty string")
            change_id = change.get("id", f"change_{index + 1}")
            if not isinstance(change_id, str) or not change_id or len(change_id) > 64:
                raise ValueError(f"changes[{index}].id must be a non-empty string up to 64 characters")
            if change_id in seen_ids:
                raise ValueError(f"duplicate change id: {change_id}")
            seen_ids.add(change_id)

            real_path = self.guard.validate_write(root, path)
            normalized = os.path.normcase(real_path)
            if normalized in seen_paths:
                raise ValueError(f"duplicate target path: {path}")
            seen_paths.add(normalized)
            if os.path.isdir(real_path):
                raise ValueError(f"Not a file: {path}")

            expected = change.get("expected_sha256", "")
            if not isinstance(expected, str):
                raise ValueError(f"changes[{index}].expected_sha256 must be a string")
            old_exists = os.path.isfile(real_path)
            old_sha256 = sha256_file(real_path) if old_exists else None
            if expected and old_sha256 != expected:
                current = old_sha256[:12] + "..." if old_sha256 else "missing"
                raise ValueError(
                    "CONFLICT: file was modified since last read. "
                    f"Expected SHA256={expected[:12]}..., Current SHA256={current}"
                )
            old_mode = stat.S_IMODE(os.stat(real_path).st_mode) if old_exists else None

            if operation == "write":
                data, encoding = self._decode_write(change, index)
            else:
                data, encoding = self._prepare_patch(change, index, real_path, old_exists)
            if len(data) > max_file_bytes:
                raise ValueError(
                    f"Content exceeds max write size ({self.config.limits.max_write_file_mb}MB)"
                )
            total_bytes += len(data)
            if total_bytes > max_total_bytes:
                raise ValueError(
                    f"Transaction content exceeds maximum of {max_total_bytes // (1024 * 1024)}MB"
                )
            new_sha256 = hashlib.sha256(data).hexdigest()
            prepared.append(
                {
                    "id": change_id,
                    "operation": operation,
                    "path": path,
                    "real_path": real_path,
                    "encoding": encoding,
                    "data": data,
                    "size": len(data),
                    "old_exists": old_exists,
                    "old_sha256": old_sha256,
                    "old_mode": old_mode,
                    "new_sha256": new_sha256,
                    "changed": old_sha256 != new_sha256,
                    "backup_path": None,
                    "snapshot_id": None,
                }
            )
        return prepared, total_bytes

    @staticmethod
    def _decode_write(change: dict, index: int) -> tuple[bytes, str]:
        content = change.get("content")
        if not isinstance(content, str):
            raise ValueError(f"changes[{index}].content must be a string for write")
        encoding = change.get("encoding", "utf-8")
        if encoding not in {"utf-8", "hex", "base64"}:
            raise ValueError(f"changes[{index}].encoding must be utf-8, hex, or base64")
        try:
            if encoding == "hex":
                return bytes.fromhex(content), encoding
            if encoding == "base64":
                return base64.b64decode(content, validate=True), encoding
            return content.encode("utf-8"), encoding
        except (ValueError, binascii.Error) as exc:
            raise ValueError(f"changes[{index}] contains invalid {encoding} content") from exc

    def _prepare_patch(
        self,
        change: dict,
        index: int,
        real_path: str,
        old_exists: bool,
    ) -> tuple[bytes, str]:
        if not old_exists:
            raise ValueError(f"Not a file: {change.get('path', '')}")
        patch_content = change.get("patch_content")
        if not isinstance(patch_content, str) or not patch_content:
            raise ValueError(f"changes[{index}].patch_content must be a non-empty string")
        max_read_bytes = self.config.limits.max_read_file_mb * 1024 * 1024
        if os.path.getsize(real_path) > max_read_bytes:
            raise ValueError(
                f"File exceeds max read size ({self.config.limits.max_read_file_mb}MB)"
            )
        raw = Path(real_path).read_bytes()
        try:
            original = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Patch failed: target file is not UTF-8 text") from exc
        patched = _apply_unified_patch_text(original, patch_content)
        return patched.encode("utf-8"), "utf-8"

    def _create_backups(self, changed: list[dict], backup_root: Path) -> None:
        existing = [item for item in changed if item["old_exists"]]
        if not existing:
            return
        backup_root.mkdir(parents=True, exist_ok=False)
        try:
            for index, item in enumerate(existing):
                backup_path = backup_root / f"{index:03d}_{Path(item['path']).name}"
                shutil.copy2(item["real_path"], backup_path)
                item["backup_path"] = str(backup_path)
        except Exception:
            shutil.rmtree(backup_root, ignore_errors=True)
            raise

    def _create_parent_directories(self, root: str, changed: list[dict]) -> list[str]:
        root_config = self.config.get_root_by_name(root)
        if root_config is None:
            raise ValueError(f"Unknown root: {root}")
        boundary = os.path.realpath(root_config.path)
        missing: set[str] = set()
        for item in changed:
            current = os.path.dirname(item["real_path"])
            while current != boundary and not os.path.exists(current):
                missing.add(current)
                current = os.path.dirname(current)
        created: list[str] = []
        try:
            for directory in sorted(missing, key=lambda value: len(Path(value).parts)):
                os.mkdir(directory)
                created.append(directory)
        except OSError:
            for directory in reversed(created):
                try:
                    os.rmdir(directory)
                except OSError:
                    pass
            raise
        return created

    def _rollback(self, applied: list[dict], created_directories: list[str]) -> list[str]:
        errors: list[str] = []
        for item in reversed(applied):
            try:
                if item["old_exists"]:
                    backup_path = item.get("backup_path")
                    if not backup_path:
                        raise OSError("missing rollback backup")
                    self._restore_backup(backup_path, item["real_path"])
                elif os.path.exists(item["real_path"]):
                    os.unlink(item["real_path"])
            except OSError as exc:
                errors.append(f"{item['path']}: {exc}")
        for directory in sorted(
            created_directories,
            key=lambda value: len(Path(value).parts),
            reverse=True,
        ):
            try:
                os.rmdir(directory)
            except OSError:
                pass
        return errors

    @staticmethod
    def _atomic_write(real_path: str, data: bytes, old_mode: int | None) -> None:
        directory = os.path.dirname(real_path)
        fd, temporary = tempfile.mkstemp(dir=directory, prefix=".wb_txn_")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, old_mode if old_mode is not None else 0o644)
            os.replace(temporary, real_path)
        except Exception:
            if os.path.exists(temporary):
                os.unlink(temporary)
            raise

    @staticmethod
    def _restore_backup(backup_path: str, real_path: str) -> None:
        directory = os.path.dirname(real_path)
        fd, temporary = tempfile.mkstemp(dir=directory, prefix=".wb_rollback_")
        os.close(fd)
        try:
            shutil.copy2(backup_path, temporary)
            os.replace(temporary, real_path)
        except Exception:
            if os.path.exists(temporary):
                os.unlink(temporary)
            raise

    @staticmethod
    def _counts(prepared: list[dict]) -> dict:
        return {
            "total": len(prepared),
            "changed": sum(item["changed"] for item in prepared),
            "unchanged": sum(not item["changed"] for item in prepared),
            "writes": sum(item["operation"] == "write" for item in prepared),
            "patches": sum(item["operation"] == "patch" for item in prepared),
        }

    @staticmethod
    def _public_change(item: dict) -> dict:
        result = {
            "id": item["id"],
            "operation": item["operation"],
            "path": item["path"],
            "encoding": item["encoding"],
            "size": item["size"],
            "old_exists": item["old_exists"],
            "old_sha256": item["old_sha256"],
            "new_sha256": item["new_sha256"],
            "changed": item["changed"],
        }
        if item.get("snapshot_id"):
            result["snapshot_id"] = item["snapshot_id"]
            result["snapshot_available"] = True
        return result
