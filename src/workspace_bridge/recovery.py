"""Bounded snapshot and trash recovery management."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .audit import AuditLogger
from .config import Config
from .filenames import safe_filename_component
from .security.guards import PathGuard, sha256_file
from .tasks import TaskManager

RECOVERY_ITEM_TYPES = ("snapshot", "trash")
RECOVERY_STATUSES = ("active", "missing", "restored", "cleaned")


class RecoveryItemNotFound(ValueError):
    """Raised when a stable recovery item ID is unavailable."""


class RecoveryManager:
    """List, inspect, restore, and clean service-owned recovery items."""

    MAX_LIMIT = 200
    MAX_OFFSET = 10_000
    MAX_FILTER_ITEMS = 50
    MAX_CLEANUP_ITEMS = 100
    MAX_SCAN_ITEMS = 20_000
    MAX_TIMESTAMP = 253402300799.0
    _ITEM_ID_PATTERN = re.compile(r"^(snapshot|trash):(\d+)$")
    _SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")

    _ITEMS_SQL = """
    SELECT
        'snapshot' AS item_type,
        fc.id AS source_id,
        fc.request_id AS request_id,
        fc.root AS root,
        fc.relative_path AS relative_path,
        fc.operation AS source_operation,
        fc.old_hash AS stored_hash,
        fc.snapshot_path AS internal_path,
        fc.timestamp AS timestamp,
        fc.snapshot_removed_at AS cleaned_at,
        fc.snapshot_removed_request_id AS cleaned_request_id,
        NULL AS restored_at,
        NULL AS restored_request_id
    FROM file_changes fc
    WHERE fc.snapshot_path IS NOT NULL OR fc.snapshot_removed_at IS NOT NULL

    UNION ALL

    SELECT
        'trash' AS item_type,
        di.id AS source_id,
        di.request_id AS request_id,
        di.root AS root,
        di.relative_path AS relative_path,
        'delete' AS source_operation,
        NULL AS stored_hash,
        di.trash_path AS internal_path,
        di.timestamp AS timestamp,
        di.purged_at AS cleaned_at,
        di.purged_request_id AS cleaned_request_id,
        di.restored_at AS restored_at,
        di.restored_request_id AS restored_request_id
    FROM deleted_items di
    """

    def __init__(self, config: Config, audit: AuditLogger, task_manager: TaskManager):
        self.config = config
        self.audit = audit
        self.task_manager = task_manager
        self.guard = PathGuard(config)
        self.snapshot_dir = Path(config.state.trash_dir).resolve() / "snapshots"
        self.trash_dir = Path(config.state.trash_dir).resolve()

    def list_items(
        self,
        current_request_id: str,
        *,
        item_types: list[str] | None = None,
        statuses: list[str] | None = None,
        root: str | None = None,
        path: str | None = None,
        path_prefix: str | None = None,
        task_id: str | None = None,
        request_id: str | None = None,
        since: float | None = None,
        until: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        if path is not None and path_prefix is not None:
            raise ValueError("path and path_prefix cannot be used together")
        effective_until = time.time() if until is None else until
        filters = {
            "item_types": self._validate_string_list(
                item_types if item_types is not None else list(RECOVERY_ITEM_TYPES),
                "item_types",
                set(RECOVERY_ITEM_TYPES),
            ),
            "statuses": self._validate_string_list(
                statuses if statuses is not None else ["active", "missing"],
                "statuses",
                set(RECOVERY_STATUSES),
            ),
            "root": self._validate_optional_text(root, "root", 200),
            "path": self._validate_optional_text(path, "path", 1000),
            "path_prefix": self._validate_optional_text(path_prefix, "path_prefix", 1000),
            "task_id": self._validate_optional_text(task_id, "task_id", 100),
            "request_id": self._validate_optional_text(request_id, "request_id", 300),
            "since": self._validate_timestamp(since, "since"),
            "until": self._validate_timestamp(effective_until, "until"),
            "limit": self._validate_limit(limit),
            "offset": self._validate_offset(offset),
        }
        if filters["task_id"] and filters["request_id"]:
            raise ValueError("task_id and request_id cannot be used together")
        if filters["since"] is not None and filters["since"] > filters["until"]:
            raise ValueError("since cannot be greater than until")
        rows, scan_truncated = self._query_rows(filters)
        items = [self._public_item(row) for row in rows]
        items = [item for item in items if item["status"] in filters["statuses"]]
        matched = len(items)
        page_items = items[offset : offset + limit]
        result = self._page(page_items, matched, limit, offset)
        result["items"] = page_items
        result["filters"] = {
            key: value
            for key, value in filters.items()
            if key not in {"limit", "offset"} and value not in (None, [])
        }
        result["as_of"] = filters["until"]
        result["as_of_iso"] = self._timestamp_iso(filters["until"])
        result["scan_limit"] = self.MAX_SCAN_ITEMS
        result["scan_truncated"] = scan_truncated
        result["matched_is_lower_bound"] = scan_truncated
        if result.get("next_offset") is not None:
            result["next_page"] = {
                "offset": result["next_offset"],
                "limit": limit,
                "until": filters["until"],
            }
        self.audit.log_tool_call(
            current_request_id, "wb_list_recovery_items", risk_level="low"
        )
        return result

    def get_item(self, current_request_id: str, item_id: str) -> dict:
        row = self._get_row(item_id)
        item = self._public_item(row, include_target=True)
        self.audit.log_tool_call(
            current_request_id,
            "wb_get_recovery_item",
            root=item.get("root"),
            relative_path=item.get("path"),
            risk_level="low",
        )
        return {"item": item}

    def restore_snapshot(
        self,
        current_request_id: str,
        snapshot_id: str,
        *,
        dry_run: bool = True,
        expected_current_sha256: str | None = None,
    ) -> dict:
        self._validate_bool(dry_run, "dry_run")
        if expected_current_sha256 is not None:
            if not isinstance(expected_current_sha256, str) or not self._SHA256_PATTERN.fullmatch(
                expected_current_sha256
            ):
                raise ValueError("expected_current_sha256 must be a 64-character hexadecimal SHA-256")
        row = self._get_row(snapshot_id, expected_type="snapshot")
        item = self._public_item(row, include_target=True)
        self._require_available(item)
        internal_path = self._safe_internal_path(row)
        if not internal_path.is_file():
            raise ValueError("Snapshot recovery item is not a regular file")
        if internal_path.stat().st_size > self.config.limits.max_write_file_mb * 1024 * 1024:
            raise ValueError("Snapshot exceeds max write size")
        target = Path(self.guard.validate_write(item["root"], item["path"]))
        target_exists = target.exists()
        current_hash = sha256_file(str(target)) if target_exists and target.is_file() else None
        if target_exists and not target.is_file():
            raise ValueError("Snapshot target exists and is not a regular file")
        expected_matches_current = (
            expected_current_sha256 is not None
            and current_hash == expected_current_sha256.lower()
        )
        if not dry_run and target_exists and expected_current_sha256 is None:
            raise ValueError(
                "expected_current_sha256 is required when the snapshot target already exists"
            )
        if not dry_run and target_exists and not expected_matches_current:
            raise ValueError(
                "CONFLICT: current target SHA256 does not match expected_current_sha256"
            )
        source_hash = sha256_file(str(internal_path))
        plan = {
            "snapshot_id": snapshot_id,
            "root": item["root"],
            "path": item["path"],
            "dry_run": dry_run,
            "target_exists": target_exists,
            "current_sha256": current_hash,
            "snapshot_sha256": source_hash,
            "will_create_safety_snapshot": target_exists,
            "requires_expected_current_sha256": target_exists,
            "expected_matches_current": expected_matches_current if expected_current_sha256 else None,
        }
        if dry_run:
            plan.update({"status": "previewed", "restored": False})
            self.audit.log_tool_call(
                current_request_id,
                "wb_restore_snapshot",
                root=item["root"],
                relative_path=item["path"],
                command_summary=f"preview {snapshot_id}",
                risk_level="medium",
            )
            return plan

        safety_path = None
        safety_snapshot_id = None
        change_id = None
        restored_written = False
        if target_exists:
            safety_path = self._create_safety_snapshot(current_request_id, target)
        try:
            self._atomic_copy(internal_path, target)
            restored_written = True
            new_hash = sha256_file(str(target))
            change_id = self.audit.log_file_change(
                current_request_id,
                item["root"],
                item["path"],
                "restore_snapshot",
                old_hash=current_hash,
                new_hash=new_hash,
                snapshot_path=str(safety_path) if safety_path else None,
            )
            if safety_path:
                safety_snapshot_id = f"snapshot:{change_id}"
            self.audit.log_tool_call(
                current_request_id,
                "wb_restore_snapshot",
                root=item["root"],
                relative_path=item["path"],
                command_summary=snapshot_id,
                risk_level="high",
                file_hash=new_hash,
                file_size=target.stat().st_size,
            )
        except Exception:
            if restored_written:
                if safety_path and safety_path.exists():
                    self._atomic_copy(safety_path, target)
                elif target.exists():
                    self._delete_path(target)
            if change_id is not None:
                try:
                    self.audit.remove_file_change(change_id, current_request_id)
                except Exception:
                    pass
            if safety_path and safety_path.exists():
                try:
                    safety_path.unlink()
                except OSError:
                    pass
            raise
        plan.update(
            {
                "status": "succeeded",
                "restored": True,
                "dry_run": False,
                "sha256": new_hash,
                "safety_snapshot_id": safety_snapshot_id,
            }
        )
        return {key: value for key, value in plan.items() if value is not None}

    def restore_trash_item(
        self, current_request_id: str, trash_id: str, *, dry_run: bool = True
    ) -> dict:
        self._validate_bool(dry_run, "dry_run")
        row = self._get_row(trash_id, expected_type="trash")
        item = self._public_item(row, include_target=True)
        self._require_available(item)
        internal_path = self._safe_internal_path(row)
        target = Path(self.guard.validate_write(item["root"], item["path"]))
        destination_conflict = target.exists()
        if not dry_run and destination_conflict:
            raise ValueError("Destination already exists for trash restore")
        plan = {
            "trash_id": trash_id,
            "root": item["root"],
            "path": item["path"],
            "dry_run": dry_run,
            "item_kind": item.get("item_kind"),
            "bytes": item.get("bytes", 0),
            "destination_conflict": destination_conflict,
            "executable": not destination_conflict,
        }
        if dry_run:
            plan.update({"status": "previewed", "restored": False})
            self.audit.log_tool_call(
                current_request_id,
                "wb_restore_trash_item",
                root=item["root"],
                relative_path=item["path"],
                command_summary=f"preview {trash_id}",
                risk_level="medium",
            )
            return plan
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(internal_path), str(target))
        marked_restored = False
        change_id = None
        try:
            if self.audit.mark_deleted_restored(
                int(row["source_id"]), current_request_id
            ) != 1:
                raise RuntimeError("Trash recovery item state changed before restore completed")
            marked_restored = True
            new_hash = sha256_file(str(target)) if target.is_file() else None
            change_id = self.audit.log_file_change(
                current_request_id,
                item["root"],
                item["path"],
                "restore",
                new_hash=new_hash,
            )
            self.audit.log_tool_call(
                current_request_id,
                "wb_restore_trash_item",
                root=item["root"],
                relative_path=item["path"],
                command_summary=trash_id,
                risk_level="high",
                file_hash=new_hash,
                file_size=self._path_size(target),
            )
        except Exception:
            if change_id is not None:
                try:
                    self.audit.remove_file_change(change_id, current_request_id)
                except Exception:
                    pass
            if marked_restored:
                try:
                    self.audit.undo_deleted_restored(
                        int(row["source_id"]), current_request_id
                    )
                except Exception:
                    pass
            if target.exists() and not internal_path.exists():
                shutil.move(str(target), str(internal_path))
            raise
        plan.update(
            {
                "status": "succeeded",
                "restored": True,
                "dry_run": False,
                "sha256": new_hash,
            }
        )
        return {key: value for key, value in plan.items() if value is not None}

    def cleanup_items(
        self,
        current_request_id: str,
        item_ids: list[str],
        *,
        dry_run: bool = True,
    ) -> dict:
        self._validate_bool(dry_run, "dry_run")
        if not isinstance(item_ids, list) or not item_ids:
            raise ValueError("item_ids must be a non-empty array")
        if len(item_ids) > self.MAX_CLEANUP_ITEMS:
            raise ValueError(
                f"item_ids supports at most {self.MAX_CLEANUP_ITEMS} recovery items"
            )
        if not all(isinstance(item_id, str) for item_id in item_ids):
            raise ValueError("item_ids must contain only strings")
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("item_ids contains duplicates")
        rows = [self._get_row(item_id) for item_id in item_ids]
        items = [self._public_item(row) for row in rows]
        planned = [item for item in items if item["status"] in {"active", "missing"}]
        skipped = [
            {"item_id": item["item_id"], "status": item["status"], "reason": "already_consumed"}
            for item in items
            if item["status"] not in {"active", "missing"}
        ]
        result = {
            "dry_run": dry_run,
            "status": "previewed" if dry_run else "succeeded",
            "counts": {
                "requested": len(item_ids),
                "planned": len(planned),
                "cleaned": 0,
                "skipped": len(skipped),
                "failed": 0,
            },
            "items": [
                {
                    "item_id": item["item_id"],
                    "item_type": item["item_type"],
                    "status": item["status"],
                    "root": item["root"],
                    "path": item["path"],
                    "bytes": item.get("bytes", 0),
                }
                for item in planned
            ],
            "skipped": skipped,
            "failures": [],
        }
        if dry_run:
            self.audit.log_tool_call(
                current_request_id,
                "wb_cleanup_recovery_items",
                command_summary=f"preview {len(planned)} of {len(item_ids)} recovery items",
                risk_level="medium",
            )
            return result

        cleaned: list[dict] = []
        failures: list[dict] = []
        for row, item in zip(rows, items, strict=True):
            if item["status"] not in {"active", "missing"}:
                continue
            try:
                if item["status"] == "active":
                    path = self._safe_internal_path(row)
                    self._delete_path(path)
                if item["item_type"] == "snapshot":
                    changed = self.audit.mark_snapshot_cleaned(
                        int(row["source_id"]), current_request_id
                    )
                else:
                    changed = self.audit.mark_deleted_cleaned(
                        int(row["source_id"]), current_request_id
                    )
                if changed != 1:
                    raise RuntimeError("Recovery item state changed before cleanup completed")
                cleaned.append(
                    {
                        "item_id": item["item_id"],
                        "item_type": item["item_type"],
                        "root": item["root"],
                        "path": item["path"],
                    }
                )
                self.audit.log_tool_call(
                    current_request_id,
                    "wb_cleanup_recovery_items",
                    root=item["root"],
                    relative_path=item["path"],
                    command_summary=item["item_id"],
                    risk_level="high",
                )
            except Exception as exc:
                failures.append({"item_id": item["item_id"], "error": str(exc)[:500]})
                self.audit.log_tool_call(
                    current_request_id,
                    "wb_cleanup_recovery_items",
                    root=item.get("root"),
                    relative_path=item.get("path"),
                    command_summary=item["item_id"],
                    risk_level="high",
                    exit_code=1,
                    error_code="RECOVERY_OPERATION_FAILED",
                )
        result["counts"]["cleaned"] = len(cleaned)
        result["counts"]["failed"] = len(failures)
        result["cleaned"] = cleaned
        result["failures"] = failures
        result["status"] = (
            "succeeded" if not failures else "partial" if cleaned or skipped else "failed"
        )
        return result

    def _query_rows(self, filters: dict) -> tuple[list[sqlite3.Row], bool]:
        clauses = ["timestamp <= ?"]
        arguments: list[Any] = [filters["until"]]
        self._append_in(clauses, arguments, "item_type", filters["item_types"])
        if filters["root"]:
            clauses.append("root = ?")
            arguments.append(filters["root"])
        if filters["path"]:
            clauses.append("LOWER(relative_path) = LOWER(?)")
            arguments.append(filters["path"])
        if filters["path_prefix"]:
            clauses.append("LOWER(relative_path) LIKE LOWER(?) ESCAPE '\\'")
            arguments.append(self._escape_like(filters["path_prefix"]) + "%")
        if filters["since"] is not None:
            clauses.append("timestamp >= ?")
            arguments.append(filters["since"])
        if filters["task_id"]:
            task = self.task_manager.get_task(filters["task_id"])
            clauses.append("(request_id = ? OR request_id LIKE ? ESCAPE '\\')")
            arguments.extend(
                (task["request_id"], self._escape_like(task["request_id"]) + ":%")
            )
        elif filters["request_id"]:
            clauses.append("request_id = ?")
            arguments.append(filters["request_id"])
        sql = (
            "WITH recovery_items AS ("
            + self._ITEMS_SQL
            + ") SELECT * FROM recovery_items WHERE "
            + " AND ".join(clauses)
            + " ORDER BY timestamp DESC, item_type, source_id DESC LIMIT ?"
        )
        with self._connect() as connection:
            rows = connection.execute(sql, [*arguments, self.MAX_SCAN_ITEMS + 1]).fetchall()
        return rows[: self.MAX_SCAN_ITEMS], len(rows) > self.MAX_SCAN_ITEMS

    def _get_row(self, item_id: str, expected_type: str | None = None) -> sqlite3.Row:
        item_type, source_id = self._parse_item_id(item_id)
        if expected_type and item_type != expected_type:
            raise ValueError(f"Expected a {expected_type} recovery item ID")
        sql = (
            "WITH recovery_items AS ("
            + self._ITEMS_SQL
            + ") SELECT * FROM recovery_items WHERE item_type = ? AND source_id = ? LIMIT 1"
        )
        with self._connect() as connection:
            row = connection.execute(sql, (item_type, source_id)).fetchone()
        if row is None:
            raise RecoveryItemNotFound(f"Recovery item unavailable: {item_id}")
        return row

    def _public_item(self, row: sqlite3.Row, *, include_target: bool = False) -> dict:
        item_type = str(row["item_type"])
        base_status = (
            "cleaned"
            if row["cleaned_at"] is not None
            else "restored"
            if item_type == "trash" and row["restored_at"] is not None
            else "active"
        )
        path = None
        available = False
        storage_boundary_valid = True
        item_kind = "missing"
        size = 0
        if base_status == "active":
            try:
                path = self._safe_internal_path(row)
                available = path.exists()
                if available:
                    item_kind = "directory" if path.is_dir() else "file" if path.is_file() else "other"
                    size = self._path_size(path)
            except ValueError:
                storage_boundary_valid = False
        status = base_status if base_status != "active" or available else "missing"
        item = {
            "item_id": f"{item_type}:{int(row['source_id'])}",
            "item_type": item_type,
            "status": status,
            "available": available,
            "storage_boundary_valid": storage_boundary_valid,
            "root": row["root"],
            "path": row["relative_path"],
            "source_request_id": row["request_id"],
            "task_id": self._task_id_for_request(str(row["request_id"])),
            "source_operation": row["source_operation"],
            "stored_sha256": row["stored_hash"],
            "timestamp": float(row["timestamp"]),
            "timestamp_iso": self._timestamp_iso(row["timestamp"]),
            "item_kind": item_kind,
            "bytes": size,
            "cleaned_at": row["cleaned_at"],
            "cleaned_at_iso": self._optional_timestamp_iso(row["cleaned_at"]),
            "cleaned_request_id": row["cleaned_request_id"],
            "restored_at": row["restored_at"],
            "restored_at_iso": self._optional_timestamp_iso(row["restored_at"]),
            "restored_request_id": row["restored_request_id"],
        }
        if include_target:
            item["target"] = self._target_metadata(row["root"], row["relative_path"])
        return {key: value for key, value in item.items() if value is not None}

    def _target_metadata(self, root: str, relative_path: str) -> dict:
        try:
            target = Path(self.guard.resolve(root, relative_path))
        except ValueError as exc:
            return {"accessible": False, "error": str(exc)[:300]}
        exists = target.exists()
        result = {
            "accessible": True,
            "exists": exists,
            "kind": "directory" if exists and target.is_dir() else "file" if exists and target.is_file() else "missing",
            "bytes": self._path_size(target) if exists else 0,
        }
        if exists and target.is_file():
            result["sha256"] = sha256_file(str(target))
        return result

    def _safe_internal_path(self, row: sqlite3.Row) -> Path:
        raw = row["internal_path"]
        if not raw:
            raise ValueError("Recovery item has no active internal path")
        path = Path(str(raw))
        if path.is_symlink():
            raise ValueError("Recovery item symlinks are not allowed")
        base = self.snapshot_dir if row["item_type"] == "snapshot" else self.trash_dir
        resolved = path.resolve(strict=False)
        base_resolved = base.resolve(strict=False)
        try:
            common = Path(os.path.commonpath([str(resolved), str(base_resolved)]))
        except ValueError as exc:
            raise ValueError("Recovery item is outside the managed state directory") from exc
        if common != base_resolved or resolved == base_resolved:
            raise ValueError("Recovery item is outside the managed state directory")
        if row["item_type"] == "trash":
            try:
                snapshot_common = Path(
                    os.path.commonpath([str(resolved), str(self.snapshot_dir)])
                )
            except ValueError:
                snapshot_common = Path()
            if snapshot_common == self.snapshot_dir:
                raise ValueError("Snapshot storage cannot be addressed as trash")
        return resolved

    def _require_available(self, item: dict) -> None:
        if item["status"] != "active" or not item["available"]:
            raise ValueError(
                f"Recovery item is not available for restore: {item['item_id']} ({item['status']})"
            )
        if not item.get("storage_boundary_valid", False):
            raise ValueError("Recovery item storage boundary validation failed")

    def _create_safety_snapshot(self, request_id: str, target: Path) -> Path:
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        name = safe_filename_component(
            f"{request_id}_{time.time_ns()}_{target.name}"
        )
        path = self.snapshot_dir / name
        shutil.copy2(target, path)
        return path

    @staticmethod
    def _atomic_copy(source: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(dir=target.parent, prefix=".wb_recovery_")
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            shutil.copy2(source, temp_path)
            with temp_path.open("rb+") as handle:
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, target)
        finally:
            if temp_path.exists():
                temp_path.unlink()

    @staticmethod
    def _delete_path(path: Path) -> None:
        if not path.exists():
            return
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()

    def _task_id_for_request(self, request_id: str) -> str | None:
        matches = []
        for task_id, task in self.task_manager.storage_records().items():
            root_request_id = task.get("request_id")
            if isinstance(root_request_id, str) and (
                request_id == root_request_id or request_id.startswith(root_request_id + ":")
            ):
                matches.append((len(root_request_id), task_id))
        return max(matches, default=(0, None))[1]

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.audit.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        return connection

    @classmethod
    def _parse_item_id(cls, item_id: str) -> tuple[str, int]:
        if not isinstance(item_id, str):
            raise ValueError("recovery item ID must be a string")
        match = cls._ITEM_ID_PATTERN.fullmatch(item_id)
        if match is None:
            raise ValueError("recovery item ID must use snapshot:numeric_id or trash:numeric_id")
        return match.group(1), int(match.group(2))

    @staticmethod
    def _append_in(
        clauses: list[str], arguments: list[Any], column: str, values: list[str]
    ) -> None:
        placeholders = ",".join("?" for _ in values)
        clauses.append(f"{column} IN ({placeholders})")
        arguments.extend(values)

    @staticmethod
    def _escape_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def _validate_string_list(
        self, value: Any, name: str, allowed: set[str]
    ) -> list[str]:
        if not isinstance(value, list) or not value:
            raise ValueError(f"{name} must be a non-empty array")
        if len(value) > self.MAX_FILTER_ITEMS:
            raise ValueError(f"{name} supports at most {self.MAX_FILTER_ITEMS} values")
        if not all(isinstance(item, str) and item for item in value):
            raise ValueError(f"{name} must contain non-empty strings")
        if len(value) != len(set(value)):
            raise ValueError(f"{name} contains duplicates")
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ValueError(f"{name} contains unsupported values: {', '.join(unknown)}")
        return list(value)

    @staticmethod
    def _validate_optional_text(value: Any, name: str, max_length: int) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or not value or len(value) > max_length:
            raise ValueError(f"{name} must be a non-empty string up to {max_length} characters")
        return value

    @classmethod
    def _validate_timestamp(cls, value: Any, name: str) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a Unix timestamp number")
        number = float(value)
        if not 0 <= number <= cls.MAX_TIMESTAMP:
            raise ValueError(f"{name} must be within the supported UTC timestamp range")
        return number

    def _validate_limit(self, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= self.MAX_LIMIT:
            raise ValueError(f"limit must be between 1 and {self.MAX_LIMIT}")
        return value

    def _validate_offset(self, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= self.MAX_OFFSET:
            raise ValueError(f"offset must be between 0 and {self.MAX_OFFSET}")
        return value

    @staticmethod
    def _validate_bool(value: Any, name: str) -> None:
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a boolean")

    @staticmethod
    def _path_size(path: Path) -> int:
        try:
            if path.is_file() or path.is_symlink():
                return path.stat().st_size
            total = 0
            for directory, _, filenames in os.walk(path):
                for name in filenames:
                    try:
                        total += (Path(directory) / name).stat().st_size
                    except OSError:
                        continue
            return total
        except OSError:
            return 0

    @staticmethod
    def _timestamp_iso(value: Any) -> str:
        return datetime.fromtimestamp(float(value), tz=UTC).isoformat().replace("+00:00", "Z")

    @classmethod
    def _optional_timestamp_iso(cls, value: Any) -> str | None:
        return cls._timestamp_iso(value) if value is not None else None

    def _page(self, items: list[dict], matched: int, limit: int, offset: int) -> dict:
        returned = len(items)
        has_more = offset + returned < matched
        next_offset = offset + returned if has_more and offset + returned <= self.MAX_OFFSET else None
        return {
            "returned": returned,
            "matched": matched,
            "limit": limit,
            "offset": offset,
            "truncated": has_more,
            "next_offset": next_offset,
            "pagination_limit_reached": has_more and next_offset is None,
        }
