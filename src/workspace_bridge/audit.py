"""Thread-safe SQLite audit logging for WorkspaceBridge operations."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any


class AuditLogger:
    """Record requests, tool calls, file changes, deleted items, and artifacts."""

    _SENSITIVE_MARKERS = (
        "PASSWORD",
        "PASSWD",
        "SECRET",
        "TOKEN",
        "AUTHORIZATION",
        "API_KEY",
        "PRIVATE_KEY",
        "SSH_KEY",
    )

    def __init__(self, db_path: str):
        self.db_path = os.path.abspath(db_path)
        self._lock = threading.RLock()
        self._initialize()

    def _initialize(self) -> None:
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._lock, self._connect() as connection:
            connection.executescript(SCHEMA)
            self._ensure_column(connection, "file_changes", "snapshot_removed_at", "REAL")
            self._ensure_column(
                connection, "file_changes", "snapshot_removed_request_id", "TEXT"
            )
            self._ensure_column(connection, "deleted_items", "restored_at", "REAL")
            self._ensure_column(
                connection, "deleted_items", "restored_request_id", "TEXT"
            )
            self._ensure_column(connection, "deleted_items", "purged_at", "REAL")
            self._ensure_column(
                connection, "deleted_items", "purged_request_id", "TEXT"
            )

    @staticmethod
    def _ensure_column(
        connection: sqlite3.Connection, table: str, column: str, definition: str
    ) -> None:
        columns = {
            str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")
        }
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def log_request(self, request_id: str, tool_name: str, params: dict) -> None:
        safe_params = self._sanitize(params)
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO requests (request_id, tool_name, params, timestamp) VALUES (?, ?, ?, ?)",
                (
                    request_id,
                    tool_name,
                    json.dumps(safe_params, ensure_ascii=False, default=str),
                    time.time(),
                ),
            )

    def log_tool_call(
        self,
        request_id: str,
        tool_name: str,
        root: str | None = None,
        relative_path: str | None = None,
        command_summary: str | None = None,
        risk_level: str = "low",
        exit_code: int | None = None,
        duration_ms: int = 0,
        file_hash: str | None = None,
        error_code: str | None = None,
        file_size: int | None = None,
    ) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO tool_calls
                    (request_id, tool_name, root, relative_path, command_summary,
                     risk_level, exit_code, duration_ms, file_hash, error_code,
                     file_size, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    tool_name,
                    root,
                    relative_path,
                    command_summary,
                    risk_level,
                    exit_code,
                    duration_ms,
                    file_hash,
                    error_code,
                    file_size,
                    time.time(),
                ),
            )
            return int(cursor.lastrowid or 0)

    def log_tool_failure_if_absent(
        self,
        request_id: str,
        tool_name: str,
        *,
        root: str | None = None,
        relative_path: str | None = None,
        risk_level: str = "low",
        error_code: str,
        duration_ms: int = 0,
    ) -> int:
        """Record one failed tool call only when the tool layer did not already do so."""
        with self._lock, self._connect() as connection:
            existing = connection.execute(
                "SELECT id FROM tool_calls WHERE request_id = ? AND tool_name = ? LIMIT 1",
                (request_id, tool_name),
            ).fetchone()
            if existing is not None:
                return int(existing[0])
            cursor = connection.execute(
                """
                INSERT INTO tool_calls
                    (request_id, tool_name, root, relative_path, command_summary,
                     risk_level, exit_code, duration_ms, file_hash, error_code,
                     file_size, timestamp)
                VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, NULL, ?, NULL, ?)
                """,
                (
                    request_id,
                    tool_name,
                    root,
                    relative_path,
                    risk_level,
                    duration_ms,
                    error_code,
                    time.time(),
                ),
            )
            return int(cursor.lastrowid or 0)

    def log_file_change(
        self,
        request_id: str,
        root: str,
        relative_path: str,
        operation: str,
        old_hash: str | None = None,
        new_hash: str | None = None,
        snapshot_path: str | None = None,
    ) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO file_changes
                    (request_id, root, relative_path, operation, old_hash,
                     new_hash, snapshot_path, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    root,
                    relative_path,
                    operation,
                    old_hash,
                    new_hash,
                    snapshot_path,
                    time.time(),
                ),
            )
            return int(cursor.lastrowid or 0)

    def log_deleted_item(
        self,
        request_id: str,
        original_path: str,
        trash_path: str,
        root: str,
        relative_path: str,
    ) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO deleted_items
                    (request_id, original_path, trash_path, root, relative_path, timestamp)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    original_path,
                    trash_path,
                    root,
                    relative_path,
                    time.time(),
                ),
            )
            return int(cursor.lastrowid or 0)

    def log_artifact(
        self,
        request_id: str,
        artifact_path: str,
        format_type: str,
        size: int,
        sha256: str,
        file_count: int,
    ) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO artifacts
                    (request_id, artifact_path, format, size, sha256, file_count, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    artifact_path,
                    format_type,
                    size,
                    sha256,
                    file_count,
                    time.time(),
                ),
            )

    def remove_snapshot_records(
        self, snapshot_paths: list[str], request_id: str | None = None
    ) -> int:
        if not snapshot_paths:
            return 0
        placeholders = ",".join("?" for _ in snapshot_paths)
        now = time.time()
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE file_changes
                SET snapshot_path = NULL,
                    snapshot_removed_at = COALESCE(snapshot_removed_at, ?),
                    snapshot_removed_request_id = COALESCE(snapshot_removed_request_id, ?)
                WHERE snapshot_path IN ({placeholders})
                """,
                [now, request_id, *snapshot_paths],
            )
            return int(cursor.rowcount or 0)

    def remove_deleted_records(
        self, trash_paths: list[str], request_id: str | None = None
    ) -> int:
        if not trash_paths:
            return 0
        placeholders = ",".join("?" for _ in trash_paths)
        now = time.time()
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE deleted_items
                SET purged_at = COALESCE(purged_at, ?),
                    purged_request_id = COALESCE(purged_request_id, ?)
                WHERE trash_path IN ({placeholders})
                  AND restored_at IS NULL
                  AND purged_at IS NULL
                """,
                [now, request_id, *trash_paths],
            )
            return int(cursor.rowcount or 0)

    def mark_snapshot_cleaned(self, source_id: int, request_id: str) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE file_changes
                SET snapshot_path = NULL,
                    snapshot_removed_at = COALESCE(snapshot_removed_at, ?),
                    snapshot_removed_request_id = COALESCE(snapshot_removed_request_id, ?)
                WHERE id = ? AND snapshot_removed_at IS NULL
                """,
                (time.time(), request_id, source_id),
            )
            return int(cursor.rowcount or 0)

    def mark_deleted_restored(self, source_id: int, request_id: str) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE deleted_items
                SET restored_at = COALESCE(restored_at, ?),
                    restored_request_id = COALESCE(restored_request_id, ?)
                WHERE id = ? AND restored_at IS NULL AND purged_at IS NULL
                """,
                (time.time(), request_id, source_id),
            )
            return int(cursor.rowcount or 0)

    def mark_deleted_cleaned(self, source_id: int, request_id: str) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE deleted_items
                SET purged_at = COALESCE(purged_at, ?),
                    purged_request_id = COALESCE(purged_request_id, ?)
                WHERE id = ? AND restored_at IS NULL AND purged_at IS NULL
                """,
                (time.time(), request_id, source_id),
            )
            return int(cursor.rowcount or 0)

    def undo_deleted_restored(self, source_id: int, request_id: str) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE deleted_items
                SET restored_at = NULL, restored_request_id = NULL
                WHERE id = ? AND restored_request_id = ? AND purged_at IS NULL
                """,
                (source_id, request_id),
            )
            return int(cursor.rowcount or 0)

    def remove_file_change(self, source_id: int, request_id: str) -> int:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM file_changes WHERE id = ? AND request_id = ?",
                (source_id, request_id),
            )
            return int(cursor.rowcount or 0)

    def find_latest_deleted(self, original_path: str) -> tuple[int, str, str, str] | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, trash_path, root, relative_path
                FROM deleted_items
                WHERE original_path = ?
                  AND restored_at IS NULL
                  AND purged_at IS NULL
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (original_path,),
            ).fetchone()
        if row is None:
            return None
        return int(row[0]), str(row[1]), str(row[2]), str(row[3])

    def _sanitize(self, value: Any, key: str = "") -> Any:
        if key and any(marker in key.upper() for marker in self._SENSITIVE_MARKERS):
            return "[REDACTED]"
        if isinstance(value, dict):
            return {str(item_key): self._sanitize(item_value, str(item_key)) for item_key, item_value in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._sanitize(item) for item in value]
        if isinstance(value, str):
            return value if len(value) <= 500 else value[:500] + "...[truncated]"
        return value


SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    params TEXT,
    timestamp REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    root TEXT,
    relative_path TEXT,
    command_summary TEXT,
    risk_level TEXT DEFAULT 'low',
    exit_code INTEGER,
    duration_ms INTEGER DEFAULT 0,
    file_hash TEXT,
    error_code TEXT,
    file_size INTEGER,
    timestamp REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS file_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    root TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    operation TEXT NOT NULL,
    old_hash TEXT,
    new_hash TEXT,
    snapshot_path TEXT,
    snapshot_removed_at REAL,
    snapshot_removed_request_id TEXT,
    timestamp REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS deleted_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    original_path TEXT NOT NULL,
    trash_path TEXT NOT NULL,
    root TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    restored_at REAL,
    restored_request_id TEXT,
    purged_at REAL,
    purged_request_id TEXT,
    timestamp REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    artifact_path TEXT NOT NULL,
    format TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    file_count INTEGER NOT NULL,
    timestamp REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_requests_request_id ON requests(request_id);
CREATE INDEX IF NOT EXISTS idx_requests_timestamp ON requests(timestamp);
CREATE INDEX IF NOT EXISTS idx_tool_calls_request_id ON tool_calls(request_id);
CREATE INDEX IF NOT EXISTS idx_tool_calls_tool_name ON tool_calls(tool_name);
CREATE INDEX IF NOT EXISTS idx_tool_calls_timestamp ON tool_calls(timestamp);
CREATE INDEX IF NOT EXISTS idx_tool_calls_root_path ON tool_calls(root, relative_path);
CREATE INDEX IF NOT EXISTS idx_file_changes_request_id ON file_changes(request_id);
CREATE INDEX IF NOT EXISTS idx_file_changes_timestamp ON file_changes(timestamp);
CREATE INDEX IF NOT EXISTS idx_file_changes_root_path ON file_changes(root, relative_path);
CREATE INDEX IF NOT EXISTS idx_deleted_items_original_path ON deleted_items(original_path);
CREATE INDEX IF NOT EXISTS idx_deleted_items_timestamp ON deleted_items(timestamp);
CREATE INDEX IF NOT EXISTS idx_deleted_items_root_path ON deleted_items(root, relative_path);
CREATE INDEX IF NOT EXISTS idx_artifacts_request_id ON artifacts(request_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_timestamp ON artifacts(timestamp);
"""
