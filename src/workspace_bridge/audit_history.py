"""Bounded read-only audit, task-history, and file-change queries."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from .audit import AuditLogger
from .tasks import TaskManager

EVENT_TYPES = ("request", "tool_call", "file_change", "deleted_item", "artifact")
RISK_LEVELS = ("low", "medium", "high")


class AuditEventNotFound(ValueError):
    """Raised when a stable audit event ID no longer exists."""


class AuditHistoryTools:
    """Query sanitized audit history without exposing internal storage paths."""

    MAX_LIMIT = 200
    MAX_OFFSET = 10_000
    MAX_FILTER_ITEMS = 50
    MAX_TEXT_FILTER = 1_000
    MAX_TIMESTAMP = 253_402_300_799.0
    _EVENT_ID_PATTERN = re.compile(
        r"^(request|tool_call|file_change|deleted_item|artifact):(\d+)$"
    )
    _SECRET_TEXT_PATTERNS = (
        re.compile(r"(?i)\bBearer\s+[^\s]+"),
        re.compile(
            r"(?i)\b(password|passwd|secret|token|api[_-]?key|authorization|"
            r"private[_-]?key)\b\s*(?:=|:|\s)\s*(?:\"[^\"]*\"|"
            r"'[^']*'|[^\s&|;]+)"
        ),
        re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^@/\s]+@"),
        re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_\-]{48,}(?![A-Za-z0-9])"),
    )
    _SAFE_PARAM_KEYS = {
        "root",
        "path",
        "cwd",
        "workflow",
        "mode",
        "dry_run",
        "return_mode",
        "limit",
        "offset",
        "task_id",
        "job_id",
        "result_ref",
        "artifact_name",
        "destination",
        "source",
        "staged",
        "max_count",
        "active_only",
        "timeout_sec",
        "tool",
    }
    _REDACTED_PARAM_KEYS = {
        "content",
        "patch_content",
        "env",
        "command",
        "query",
        "inputs",
        "password",
        "secret",
        "token",
        "authorization",
        "api_key",
        "private_key",
    }

    _EVENTS_CTE = """
    WITH request_tools AS (
        SELECT request_id, MAX(tool_name) AS tool_name
        FROM requests
        GROUP BY request_id
    ), events AS (
        SELECT
            'request' AS event_type,
            r.id AS source_id,
            r.request_id AS request_id,
            r.tool_name AS tool_name,
            NULL AS root,
            NULL AS relative_path,
            NULL AS operation,
            NULL AS risk_level,
            NULL AS exit_code,
            NULL AS duration_ms,
            NULL AS file_hash,
            NULL AS error_code,
            NULL AS file_size,
            NULL AS old_hash,
            NULL AS new_hash,
            NULL AS snapshot_path,
            r.params AS params_json,
            NULL AS command_summary,
            NULL AS original_path,
            NULL AS trash_path,
            NULL AS artifact_path,
            NULL AS format_type,
            NULL AS artifact_size,
            NULL AS artifact_sha256,
            NULL AS file_count,
            0 AS duplicate_delete,
            NULL AS recovery_status,
            r.timestamp AS timestamp
        FROM requests r

        UNION ALL

        SELECT
            'tool_call', tc.id, tc.request_id, tc.tool_name, tc.root,
            tc.relative_path, NULL, tc.risk_level, tc.exit_code,
            tc.duration_ms, tc.file_hash, tc.error_code, tc.file_size,
            NULL, NULL, NULL, NULL, tc.command_summary,
            NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0, NULL, tc.timestamp
        FROM tool_calls tc

        UNION ALL

        SELECT
            'file_change', fc.id, fc.request_id, rt.tool_name, fc.root,
            fc.relative_path, fc.operation, NULL, NULL, NULL, NULL, NULL,
            NULL, fc.old_hash, fc.new_hash, fc.snapshot_path, NULL, NULL,
            NULL, NULL, NULL, NULL, NULL, NULL, NULL, 0,
            CASE
                WHEN fc.snapshot_removed_at IS NOT NULL THEN 'cleaned'
                WHEN fc.snapshot_path IS NOT NULL THEN 'active'
                ELSE NULL
            END,
            fc.timestamp
        FROM file_changes fc
        LEFT JOIN request_tools rt ON rt.request_id = fc.request_id

        UNION ALL

        SELECT
            'deleted_item', di.id, di.request_id,
            COALESCE(rt.tool_name, 'wb_delete_path'), di.root,
            di.relative_path, 'delete', 'high', NULL, NULL, NULL, NULL,
            NULL, NULL, NULL, NULL, NULL, NULL, di.original_path,
            di.trash_path, NULL, NULL, NULL, NULL, NULL,
            CASE WHEN EXISTS (
                SELECT 1
                FROM file_changes fc
                WHERE fc.request_id = di.request_id
                  AND fc.root = di.root
                  AND fc.relative_path = di.relative_path
                  AND fc.operation = 'delete'
            ) THEN 1 ELSE 0 END,
            CASE
                WHEN di.purged_at IS NOT NULL THEN 'cleaned'
                WHEN di.restored_at IS NOT NULL THEN 'restored'
                ELSE 'active'
            END,
            di.timestamp
        FROM deleted_items di
        LEFT JOIN request_tools rt ON rt.request_id = di.request_id

        UNION ALL

        SELECT
            'artifact', a.id, a.request_id,
            COALESCE(rt.tool_name, 'wb_create_archive'), NULL,
            NULL, 'create_archive', 'low', NULL, NULL, a.sha256, NULL,
            a.size, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
            a.artifact_path, a.format, a.size, a.sha256, a.file_count,
            0, NULL, a.timestamp
        FROM artifacts a
        LEFT JOIN request_tools rt ON rt.request_id = a.request_id
    )
    """

    def __init__(self, audit: AuditLogger, task_manager: TaskManager):
        self.audit = audit
        self.task_manager = task_manager

    def list_audit_events(
        self,
        current_request_id: str,
        *,
        event_types: list[str] | None = None,
        tools: list[str] | None = None,
        task_id: str | None = None,
        request_id: str | None = None,
        root: str | None = None,
        path_prefix: str | None = None,
        risk_levels: list[str] | None = None,
        errors_only: bool = False,
        since: float | None = None,
        until: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        effective_until = time.time() if until is None else until
        filters = self._validate_common_filters(
            event_types=event_types,
            tools=tools,
            task_id=task_id,
            request_id=request_id,
            root=root,
            path_prefix=path_prefix,
            risk_levels=risk_levels,
            errors_only=errors_only,
            since=since,
            until=effective_until,
            limit=limit,
            offset=offset,
        )
        rows, matched = self._query_events(current_request_id, **filters)
        task_scope = self._task_scope_records()
        events = [self._public_event(row, task_scope, detail=False) for row in rows]
        self.audit.log_tool_call(
            current_request_id, "wb_list_audit_events", risk_level="low"
        )
        page = self._page(
            "events",
            events,
            matched,
            limit,
            offset,
            filters=self._public_filters(filters),
        )
        self._add_page_snapshot(page, filters["until"])
        return page

    def get_audit_event(self, current_request_id: str, event_id: str) -> dict:
        event_type, source_id = self._parse_event_id(event_id)
        sql = (
            self._EVENTS_CTE
            + " SELECT * FROM events WHERE event_type = ? AND source_id = ? LIMIT 1"
        )
        with self._connect() as connection:
            row = connection.execute(sql, (event_type, source_id)).fetchone()
        if row is None:
            raise AuditEventNotFound(f"Audit event unavailable: {event_id}")
        event = self._public_event(row, self._task_scope_records(), detail=True)
        self.audit.log_tool_call(
            current_request_id, "wb_get_audit_event", risk_level="low"
        )
        return {"event": event}

    def list_file_changes(
        self,
        current_request_id: str,
        *,
        root: str | None = None,
        path: str | None = None,
        path_prefix: str | None = None,
        operations: list[str] | None = None,
        task_id: str | None = None,
        request_id: str | None = None,
        since: float | None = None,
        until: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        if path is not None and path_prefix is not None:
            raise ValueError("path and path_prefix cannot be used together")
        operation_filter = self._validate_string_list(
            operations, "operations", allowed=None
        )
        effective_until = time.time() if until is None else until
        filters = self._validate_common_filters(
            event_types=["file_change", "deleted_item"],
            tools=None,
            task_id=task_id,
            request_id=request_id,
            root=root,
            path_prefix=path_prefix,
            risk_levels=None,
            errors_only=False,
            since=since,
            until=effective_until,
            limit=limit,
            offset=offset,
        )
        filters["path"] = self._validate_optional_text(path, "path")
        filters["operations"] = operation_filter
        filters["exclude_duplicate_deletes"] = True
        rows, matched = self._query_events(current_request_id, **filters)
        task_scope = self._task_scope_records()
        changes = [self._public_file_change(row, task_scope) for row in rows]
        operation_counts = dict(Counter(item["operation"] for item in changes))
        self.audit.log_tool_call(
            current_request_id, "wb_list_file_changes", risk_level="low"
        )
        page = self._page(
            "changes",
            changes,
            matched,
            limit,
            offset,
            filters=self._public_filters(filters),
        )
        self._add_page_snapshot(page, filters["until"])
        page["returned_operation_counts"] = operation_counts
        page["coverage"] = {
            "historical_note": (
                "Older records may not include copy, move destination, restore, "
                "delete, or archive extraction changes created before this query layer."
            )
        }
        return page

    def get_task_history(
        self,
        current_request_id: str,
        task_id: str,
        *,
        event_types: list[str] | None = None,
        until: float | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict:
        task = self.task_manager.get_task(task_id)
        effective_until = time.time() if until is None else until
        filters = self._validate_common_filters(
            event_types=event_types,
            tools=None,
            task_id=task_id,
            request_id=None,
            root=None,
            path_prefix=None,
            risk_levels=None,
            errors_only=False,
            since=None,
            until=effective_until,
            limit=limit,
            offset=offset,
        )
        rows, matched = self._query_events(current_request_id, **filters)
        task_scope = self._task_scope_records()
        events = [self._public_event(row, task_scope, detail=False) for row in rows]
        summary = self._task_history_summary(task["request_id"], effective_until)
        self.audit.log_tool_call(
            current_request_id, "wb_get_task_history", risk_level="low"
        )
        page = self._page("events", events, matched, limit, offset)
        self._add_page_snapshot(page, effective_until)
        page.update(
            {
                "task": self._safe_task(task),
                "request_scope": {
                    "root_request_id": task["request_id"],
                    "child_request_count": summary["child_request_count"],
                },
                "event_counts": summary["event_counts"],
                "file_operation_counts": summary["file_operation_counts"],
                "changed_paths": summary["changed_paths"],
            }
        )
        return page

    def _query_events(self, current_request_id: str, **filters: Any) -> tuple[list[sqlite3.Row], int]:
        where, arguments = self._where_clause(current_request_id, filters)
        count_sql = self._EVENTS_CTE + f" SELECT COUNT(*) FROM events {where}"
        page_sql = (
            self._EVENTS_CTE
            + f" SELECT * FROM events {where}"
            + " ORDER BY timestamp DESC, event_type DESC, source_id DESC"
            + " LIMIT ? OFFSET ?"
        )
        with self._connect() as connection:
            matched = int(connection.execute(count_sql, arguments).fetchone()[0])
            rows = connection.execute(
                page_sql,
                [*arguments, filters["limit"], filters["offset"]],
            ).fetchall()
        return rows, matched

    def _where_clause(self, current_request_id: str, filters: dict) -> tuple[str, list[Any]]:
        clauses = ["request_id <> ?"]
        arguments: list[Any] = [current_request_id]
        self._append_in(clauses, arguments, "event_type", filters.get("event_types"))
        self._append_in(clauses, arguments, "tool_name", filters.get("tools"))
        self._append_in(clauses, arguments, "risk_level", filters.get("risk_levels"))
        self._append_in(clauses, arguments, "operation", filters.get("operations"))

        task_id = filters.get("task_id")
        request_id = filters.get("request_id")
        if task_id:
            task = self.task_manager.get_task(task_id)
            self._append_request_scope(clauses, arguments, task["request_id"])
        elif request_id:
            clauses.append("request_id = ?")
            arguments.append(request_id)

        root = filters.get("root")
        if root:
            clauses.append("root = ?")
            arguments.append(root)
        path = filters.get("path")
        if path:
            clauses.append("LOWER(COALESCE(relative_path, '')) = LOWER(?)")
            arguments.append(path)
        path_prefix = filters.get("path_prefix")
        if path_prefix:
            clauses.append(
                "LOWER(COALESCE(relative_path, '')) LIKE LOWER(?) ESCAPE '\\'"
            )
            arguments.append(self._escape_like(path_prefix) + "%")
        if filters.get("exclude_duplicate_deletes"):
            clauses.append("duplicate_delete = 0")
        if filters.get("errors_only"):
            clauses.append(
                "(error_code IS NOT NULL OR (exit_code IS NOT NULL AND exit_code <> 0))"
            )
        since = filters.get("since")
        if since is not None:
            clauses.append("timestamp >= ?")
            arguments.append(since)
        until = filters.get("until")
        if until is not None:
            clauses.append("timestamp <= ?")
            arguments.append(until)
        return "WHERE " + " AND ".join(clauses), arguments

    def _task_history_summary(self, request_id: str, until: float) -> dict:
        scope = "(request_id = ? OR request_id LIKE ? ESCAPE '\\')"
        scope_arguments = (request_id, self._escape_like(request_id) + ":%")
        arguments = (*scope_arguments, until)
        with self._connect() as connection:
            event_rows = connection.execute(
                self._EVENTS_CTE
                + f" SELECT event_type, COUNT(*) AS count FROM events WHERE {scope}"
                + " AND timestamp <= ? GROUP BY event_type",
                arguments,
            ).fetchall()
            child_request_count = int(
                connection.execute(
                    "SELECT COUNT(DISTINCT request_id) FROM requests "
                    f"WHERE {scope} AND timestamp <= ? AND request_id <> ?",
                    (*scope_arguments, until, request_id),
                ).fetchone()[0]
            )
            operation_rows = connection.execute(
                self._EVENTS_CTE
                + f" SELECT operation, COUNT(*) AS count FROM events WHERE {scope}"
                + " AND timestamp <= ?"
                + " AND event_type IN ('file_change', 'deleted_item')"
                + " AND duplicate_delete = 0 GROUP BY operation",
                arguments,
            ).fetchall()
            path_rows = connection.execute(
                self._EVENTS_CTE
                + f" SELECT DISTINCT root, relative_path FROM events WHERE {scope}"
                + " AND timestamp <= ?"
                + " AND event_type IN ('file_change', 'deleted_item')"
                + " AND duplicate_delete = 0 AND relative_path IS NOT NULL"
                + " ORDER BY root, relative_path LIMIT 100",
                arguments,
            ).fetchall()
        return {
            "event_counts": {str(row[0]): int(row[1]) for row in event_rows},
            "child_request_count": child_request_count,
            "file_operation_counts": {
                str(row[0]): int(row[1]) for row in operation_rows if row[0]
            },
            "changed_paths": [
                {"root": row[0], "path": row[1]} for row in path_rows
            ],
        }

    def _public_event(
        self,
        row: sqlite3.Row,
        task_scope: list[tuple[str, str]],
        *,
        detail: bool,
    ) -> dict:
        event_type = str(row["event_type"])
        event = {
            "event_id": f"{event_type}:{int(row['source_id'])}",
            "event_type": event_type,
            "request_id": row["request_id"],
            "task_id": self._task_id_for_request(str(row["request_id"]), task_scope),
            "timestamp": float(row["timestamp"]),
            "timestamp_iso": self._timestamp_iso(row["timestamp"]),
            "tool": row["tool_name"],
        }
        if event_type == "request":
            params = self._load_json_object(row["params_json"])
            event.update(
                {
                    "status": "recorded",
                    "parameter_names": sorted(params),
                }
            )
            if detail:
                event["parameter_summary"] = self._safe_params(params)
        elif event_type == "tool_call":
            event.update(
                {
                    "root": row["root"],
                    "path": row["relative_path"],
                    "risk_level": row["risk_level"],
                    "status": self._tool_call_status(row),
                    "exit_code": row["exit_code"],
                    "error_code": row["error_code"],
                    "duration_ms": int(row["duration_ms"] or 0),
                }
            )
            if detail:
                event.update(
                    {
                        "file_hash": row["file_hash"],
                        "file_size": row["file_size"],
                        "command": self._safe_command_metadata(row["command_summary"]),
                    }
                )
        elif event_type in {"file_change", "deleted_item"}:
            event.update(self._public_file_change(row, task_scope, include_common=False))
        elif event_type == "artifact":
            event.update(
                {
                    "status": "recorded",
                    "operation": "create_archive",
                    "artifact_name": os.path.basename(str(row["artifact_path"] or "")),
                    "format": row["format_type"],
                    "size": row["artifact_size"],
                    "sha256": row["artifact_sha256"],
                    "file_count": row["file_count"],
                }
            )
        event["detail_available"] = True
        return self._remove_none(event)

    def _public_file_change(
        self,
        row: sqlite3.Row,
        task_scope: list[tuple[str, str]],
        *,
        include_common: bool = True,
    ) -> dict:
        event_type = str(row["event_type"])
        result = {
            "event_id": f"{event_type}:{int(row['source_id'])}",
            "event_type": event_type,
            "request_id": row["request_id"],
            "task_id": self._task_id_for_request(str(row["request_id"]), task_scope),
            "tool": row["tool_name"],
            "root": row["root"],
            "path": row["relative_path"],
            "operation": row["operation"] or "delete",
            "old_hash": row["old_hash"],
            "new_hash": row["new_hash"],
            "snapshot_available": bool(row["snapshot_path"]),
            "snapshot_status": row["recovery_status"] if event_type == "file_change" else None,
            "recoverable_recorded": event_type == "deleted_item" and bool(row["trash_path"]),
            "recovery_status": row["recovery_status"] if event_type == "deleted_item" else None,
            "timestamp": float(row["timestamp"]),
            "timestamp_iso": self._timestamp_iso(row["timestamp"]),
            "status": "recorded",
        }
        if not include_common:
            for key in ("event_id", "event_type", "request_id", "task_id", "tool", "timestamp", "timestamp_iso"):
                result.pop(key, None)
        return self._remove_none(result)

    def _safe_task(self, task: dict) -> dict:
        return self._sanitize_public_value(copy.deepcopy(task))

    def _sanitize_public_value(self, value: Any, key: str = "") -> Any:
        normalized = key.lower()
        if normalized and any(
            marker in normalized
            for marker in ("password", "secret", "token", "authorization", "private_key")
        ):
            return "[REDACTED]"
        if isinstance(value, dict):
            return {
                str(item_key): self._sanitize_public_value(item_value, str(item_key))
                for item_key, item_value in value.items()
            }
        if isinstance(value, list):
            return [self._sanitize_public_value(item) for item in value]
        if isinstance(value, str):
            return self._redact_text(value)[:500]
        return value

    def _safe_params(self, params: dict) -> dict:
        summary: dict[str, Any] = {}
        redacted: list[str] = []
        for key, value in params.items():
            normalized = str(key).lower()
            if normalized in self._REDACTED_PARAM_KEYS or any(
                marker in normalized
                for marker in ("password", "secret", "token", "authorization", "private_key")
            ):
                redacted.append(str(key))
                continue
            if key in self._SAFE_PARAM_KEYS and isinstance(value, (str, bool, int, float)):
                summary[str(key)] = self._bounded_scalar(value)
            elif isinstance(value, list):
                summary[str(key)] = {"type": "array", "count": len(value)}
            elif isinstance(value, dict):
                summary[str(key)] = {
                    "type": "object",
                    "key_count": len(value),
                    "keys": sorted(str(item) for item in value)[:50],
                }
            elif value is None:
                summary[str(key)] = None
        return {
            "values": summary,
            "redacted_parameters": sorted(redacted),
            "raw_values_exposed": False,
        }

    def _safe_command_metadata(self, value: Any) -> dict:
        if not value:
            return {"recorded": False}
        text = str(value)
        redacted = self._redact_text(text)
        first_token = redacted.strip().split(maxsplit=1)[0] if redacted.strip() else ""
        return {
            "recorded": True,
            "summary": redacted[:200],
            "summary_chars": len(text),
            "summary_fingerprint": hashlib.sha256(
                redacted.encode("utf-8", errors="replace")
            ).hexdigest(),
            "executable_hint": first_token[:120],
            "redaction_best_effort": True,
        }

    def _redact_text(self, value: str) -> str:
        text = value
        text = self._SECRET_TEXT_PATTERNS[0].sub("Bearer [REDACTED]", text)
        text = self._SECRET_TEXT_PATTERNS[1].sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
        text = self._SECRET_TEXT_PATTERNS[2].sub(r"\1[REDACTED]@", text)
        text = self._SECRET_TEXT_PATTERNS[3].sub("[REDACTED_LONG_TOKEN]", text)
        return text

    def _validate_common_filters(self, **values: Any) -> dict:
        event_types = self._validate_string_list(
            values.get("event_types"), "event_types", allowed=set(EVENT_TYPES)
        )
        tools = self._validate_string_list(values.get("tools"), "tools", allowed=None)
        risk_levels = self._validate_string_list(
            values.get("risk_levels"), "risk_levels", allowed=set(RISK_LEVELS)
        )
        task_id = self._validate_optional_text(values.get("task_id"), "task_id", max_length=100)
        request_id = self._validate_optional_text(
            values.get("request_id"), "request_id", max_length=300
        )
        if task_id and request_id:
            raise ValueError("task_id and request_id cannot be used together")
        root = self._validate_optional_text(values.get("root"), "root", max_length=200)
        path_prefix = self._validate_optional_text(values.get("path_prefix"), "path_prefix")
        errors_only = values.get("errors_only", False)
        if not isinstance(errors_only, bool):
            raise ValueError("errors_only must be a boolean")
        since = self._validate_timestamp(values.get("since"), "since")
        until = self._validate_timestamp(values.get("until"), "until")
        if since is not None and until is not None and since > until:
            raise ValueError("since cannot be greater than until")
        limit = self._validate_limit(values.get("limit", 50))
        offset = self._validate_offset(values.get("offset", 0))
        if task_id:
            self.task_manager.get_task(task_id)
        return {
            "event_types": event_types,
            "tools": tools,
            "task_id": task_id,
            "request_id": request_id,
            "root": root,
            "path_prefix": path_prefix,
            "risk_levels": risk_levels,
            "errors_only": errors_only,
            "since": since,
            "until": until,
            "limit": limit,
            "offset": offset,
        }

    def _task_scope_records(self) -> list[tuple[str, str]]:
        scopes = []
        for task_id, task in self.task_manager.storage_records().items():
            request_id = task.get("request_id")
            if isinstance(request_id, str) and request_id:
                scopes.append((request_id, task_id))
        scopes.sort(key=lambda item: len(item[0]), reverse=True)
        return scopes

    @staticmethod
    def _task_id_for_request(request_id: str, scopes: list[tuple[str, str]]) -> str | None:
        for root_request_id, task_id in scopes:
            if request_id == root_request_id or request_id.startswith(root_request_id + ":"):
                return task_id
        return None

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.audit.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        return connection

    @staticmethod
    def _append_in(
        clauses: list[str], arguments: list[Any], column: str, values: list[str] | None
    ) -> None:
        if not values:
            return
        placeholders = ",".join("?" for _ in values)
        clauses.append(f"{column} IN ({placeholders})")
        arguments.extend(values)

    def _append_request_scope(
        self, clauses: list[str], arguments: list[Any], request_id: str
    ) -> None:
        clauses.append("(request_id = ? OR request_id LIKE ? ESCAPE '\\')")
        arguments.extend((request_id, self._escape_like(request_id) + ":%"))

    @staticmethod
    def _escape_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def _parse_event_id(self, event_id: str) -> tuple[str, int]:
        if not isinstance(event_id, str):
            raise ValueError("event_id must be a string")
        match = self._EVENT_ID_PATTERN.fullmatch(event_id)
        if match is None:
            raise ValueError("event_id must use event_type:numeric_id format")
        return match.group(1), int(match.group(2))

    def _validate_string_list(
        self, value: Any, name: str, *, allowed: set[str] | None
    ) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError(f"{name} must be an array")
        if len(value) > self.MAX_FILTER_ITEMS:
            raise ValueError(f"{name} supports at most {self.MAX_FILTER_ITEMS} values")
        if not all(isinstance(item, str) and 0 < len(item) <= 200 for item in value):
            raise ValueError(f"{name} must contain non-empty strings up to 200 characters")
        if len(value) != len(set(value)):
            raise ValueError(f"{name} contains duplicates")
        if allowed is not None:
            unknown = sorted(set(value) - allowed)
            if unknown:
                raise ValueError(f"{name} contains unsupported values: {', '.join(unknown)}")
        return list(value)

    def _validate_optional_text(
        self, value: Any, name: str, *, max_length: int | None = None
    ) -> str | None:
        if value is None:
            return None
        maximum = max_length or self.MAX_TEXT_FILTER
        if not isinstance(value, str) or not value or len(value) > maximum:
            raise ValueError(f"{name} must be a non-empty string up to {maximum} characters")
        return value

    @staticmethod
    def _validate_timestamp(value: Any, name: str) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a Unix timestamp number")
        number = float(value)
        if not math.isfinite(number) or not 0 <= number <= AuditHistoryTools.MAX_TIMESTAMP:
            raise ValueError(
                f"{name} must be between 0 and {AuditHistoryTools.MAX_TIMESTAMP:g}"
            )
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
    def _tool_call_status(row: sqlite3.Row) -> str:
        if row["error_code"] or (
            row["exit_code"] is not None and int(row["exit_code"]) != 0
        ):
            return "failed"
        return "succeeded"

    @staticmethod
    def _load_json_object(value: Any) -> dict:
        if not value:
            return {}
        try:
            parsed = json.loads(str(value))
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def _timestamp_iso(value: Any) -> str:
        return datetime.fromtimestamp(float(value), tz=UTC).isoformat().replace(
            "+00:00", "Z"
        )

    @staticmethod
    def _bounded_scalar(value: Any) -> Any:
        if isinstance(value, str):
            return value if len(value) <= 300 else value[:300] + "...[truncated]"
        return value

    @staticmethod
    def _remove_none(value: dict) -> dict:
        return {key: item for key, item in value.items() if item is not None}

    @staticmethod
    def _public_filters(filters: dict) -> dict:
        return {
            key: value
            for key, value in filters.items()
            if key not in {"limit", "offset", "exclude_duplicate_deletes"}
            and value not in (None, [], False)
        }

    @staticmethod
    def _add_page_snapshot(page: dict, until: float) -> None:
        page["as_of"] = until
        page["as_of_iso"] = AuditHistoryTools._timestamp_iso(until)
        if page.get("next_offset") is not None:
            page["next_page"] = {
                "offset": page["next_offset"],
                "limit": page["limit"],
                "until": until,
            }

    @staticmethod
    def _page(
        key: str,
        items: list[dict],
        matched: int,
        limit: int,
        offset: int,
        *,
        filters: dict | None = None,
    ) -> dict:
        returned = len(items)
        raw_next_offset = offset + returned if offset + returned < matched else None
        next_offset = (
            raw_next_offset
            if raw_next_offset is not None and raw_next_offset <= AuditHistoryTools.MAX_OFFSET
            else None
        )
        result = {
            key: items,
            "returned": returned,
            "matched": matched,
            "limit": limit,
            "offset": offset,
            "truncated": offset + returned < matched,
            "next_offset": next_offset,
            "pagination_limit_reached": raw_next_offset is not None and next_offset is None,
        }
        if filters is not None:
            result["filters"] = filters
        return result
