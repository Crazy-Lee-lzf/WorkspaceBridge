from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from workspace_bridge.server import TOOL_DEFINITIONS, TOOL_NAMES, WorkspaceBridgeServer


def test_audit_event_query_redacts_request_values_and_hides_internal_paths(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    secret = "audit-secret-value-should-never-be-returned"
    written = server.dispatch(
        "req_audit_secret_write",
        "wb_write_file",
        {
            "root": "workspace",
            "path": "audit/secret.txt",
            "content": secret,
        },
    )
    assert written["ok"] is True

    listed = server.dispatch(
        "req_audit_secret_list",
        "wb_list_audit_events",
        {"request_id": "req_audit_secret_write", "limit": 20},
    )
    assert listed["ok"] is True
    events = listed["result"]["events"]
    assert {item["event_type"] for item in events} == {
        "request",
        "tool_call",
        "file_change",
    }
    request_event = next(item for item in events if item["event_type"] == "request")
    change_event = next(item for item in events if item["event_type"] == "file_change")

    request_detail = server.dispatch(
        "req_audit_secret_detail",
        "wb_get_audit_event",
        {"event_id": request_event["event_id"]},
    )
    change_detail = server.dispatch(
        "req_audit_change_detail",
        "wb_get_audit_event",
        {"event_id": change_event["event_id"]},
    )
    serialized = json.dumps(
        {"request": request_detail, "change": change_detail},
        ensure_ascii=False,
    )
    assert secret not in serialized
    assert "snapshot_path" not in serialized
    parameter_summary = request_detail["result"]["event"]["parameter_summary"]
    assert parameter_summary["redacted_parameters"] == ["content"]
    assert parameter_summary["raw_values_exposed"] is False
    assert change_detail["result"]["event"]["snapshot_available"] is False


def test_file_change_history_covers_copy_move_delete_restore_and_filters(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    source = workspace_dir / "history" / "source.txt"
    source.parent.mkdir(parents=True)
    source.write_text("history-value\n", encoding="utf-8")

    assert server.dispatch(
        "req_history_copy",
        "wb_copy_path",
        {"root": "workspace", "source": "history/source.txt", "destination": "history/copy.txt"},
    )["ok"] is True
    assert server.dispatch(
        "req_history_move",
        "wb_move_path",
        {"root": "workspace", "source": "history/copy.txt", "destination": "history/moved.txt"},
    )["ok"] is True
    deleted = server.dispatch(
        "req_history_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "history/moved.txt"},
    )
    assert deleted["ok"] is True
    assert server.dispatch(
        "req_history_restore",
        "wb_restore_deleted",
        {"original_path": str(workspace_dir / "history" / "moved.txt")},
    )["ok"] is True

    history = server.dispatch(
        "req_history_list",
        "wb_list_file_changes",
        {"root": "workspace", "path_prefix": "history/", "limit": 50},
    )
    assert history["ok"] is True
    changes = history["result"]["changes"]
    operations = [item["operation"] for item in changes]
    assert set(operations) >= {"copy", "move_from", "move_to", "delete", "restore"}
    assert operations.count("delete") == 1
    assert all("trash_path" not in item and "snapshot_path" not in item for item in changes)

    exact = server.dispatch(
        "req_history_exact",
        "wb_list_file_changes",
        {"root": "workspace", "path": "history/moved.txt", "limit": 50},
    )
    exact_operations = {item["operation"] for item in exact["result"]["changes"]}
    assert exact_operations >= {"move_to", "delete", "restore"}

    invalid = server.dispatch(
        "req_history_invalid_path",
        "wb_list_file_changes",
        {"path": "history/moved.txt", "path_prefix": "history/"},
    )
    assert invalid["ok"] is False
    assert invalid["errors"][0]["code"] == "INVALID_PARAMS"


def test_task_history_correlates_batch_children_and_file_changes(config) -> None:
    server = WorkspaceBridgeServer(config)
    batch = server.dispatch(
        "req_task_history_batch",
        "wb_batch",
        {
            "stop_on_error": False,
            "operations": [
                {
                    "id": "write",
                    "tool": "wb_write_file",
                    "arguments": {
                        "root": "workspace",
                        "path": "task-history/value.txt",
                        "content": "task-history\n",
                    },
                },
                {
                    "id": "read",
                    "tool": "wb_read_file",
                    "depends_on": ["write"],
                    "arguments": {
                        "root": "workspace",
                        "path": "task-history/value.txt",
                    },
                },
            ],
        },
    )
    assert batch["ok"] is True
    task_id = batch["task_id"]

    history = server.dispatch(
        "req_task_history_get",
        "wb_get_task_history",
        {"task_id": task_id, "limit": 100},
    )
    assert history["ok"] is True
    result = history["result"]
    assert result["task"]["task_id"] == task_id
    assert result["task"]["status"] == "succeeded"
    assert result["request_scope"]["root_request_id"] == "req_task_history_batch"
    assert result["request_scope"]["child_request_count"] == 2
    assert result["event_counts"]["request"] == 3
    assert result["event_counts"]["tool_call"] == 2
    assert result["event_counts"]["file_change"] == 1
    assert result["file_operation_counts"] == {"write": 1}
    assert {item["path"] for item in result["changed_paths"]} == {
        "task-history/value.txt"
    }
    assert all(item["task_id"] == task_id for item in result["events"])

    by_task = server.dispatch(
        "req_task_history_list",
        "wb_list_audit_events",
        {"task_id": task_id, "event_types": ["tool_call", "file_change"], "limit": 20},
    )
    assert by_task["ok"] is True
    assert by_task["result"]["matched"] == 3
    assert all(item["task_id"] == task_id for item in by_task["result"]["events"])

    first_page = server.dispatch(
        "req_task_history_page_one",
        "wb_get_task_history",
        {"task_id": task_id, "limit": 1, "offset": 0},
    )
    assert first_page["ok"] is True
    assert first_page["result"]["next_page"]["offset"] == 1
    second_page = server.dispatch(
        "req_task_history_page_two",
        "wb_get_task_history",
        {
            "task_id": task_id,
            "limit": 1,
            "offset": 1,
            "until": first_page["result"]["as_of"],
        },
    )
    assert second_page["ok"] is True
    assert second_page["result"]["as_of"] == first_page["result"]["as_of"]


def test_audit_filters_pagination_error_only_and_missing_event(config) -> None:
    server = WorkspaceBridgeServer(config)
    for index in range(3):
        server.dispatch(
            f"req_audit_page_{index}",
            "wb_get_system_info",
            {},
        )
    first = server.dispatch(
        "req_audit_page_first",
        "wb_list_audit_events",
        {
            "event_types": ["request"],
            "tools": ["wb_get_system_info"],
            "limit": 2,
            "offset": 0,
        },
    )
    assert first["ok"] is True
    assert first["result"]["matched"] == 3
    assert first["result"]["returned"] == 2
    assert first["result"]["truncated"] is True
    assert first["result"]["next_offset"] == 2
    assert first["result"]["next_page"] == {
        "offset": 2,
        "limit": 2,
        "until": first["result"]["as_of"],
    }

    second = server.dispatch(
        "req_audit_page_second",
        "wb_list_audit_events",
        {
            "event_types": ["request"],
            "tools": ["wb_get_system_info"],
            "limit": 2,
            "offset": 2,
            "until": first["result"]["as_of"],
        },
    )
    assert second["result"]["returned"] == 1
    assert second["result"]["truncated"] is False
    assert second["result"]["next_offset"] is None

    failed_process = server.dispatch(
        "req_audit_failed_process",
        "wb_run_process",
        {
            "root": "workspace",
            "executable": sys.executable,
            "args": ["-c", "raise SystemExit(7)"],
            "return_mode": "summary",
        },
    )
    assert failed_process["ok"] is True
    errors = server.dispatch(
        "req_audit_errors_only",
        "wb_list_audit_events",
        {
            "event_types": ["tool_call"],
            "tools": ["wb_run_process"],
            "errors_only": True,
            "limit": 20,
        },
    )
    assert errors["ok"] is True
    assert any(item["exit_code"] == 7 for item in errors["result"]["events"])

    missing = server.dispatch(
        "req_audit_missing",
        "wb_get_audit_event",
        {"event_id": "tool_call:999999999"},
    )
    assert missing["ok"] is False
    assert missing["errors"][0]["code"] == "AUDIT_EVENT_NOT_FOUND"


def test_audit_history_tools_are_exposed_helped_batch_safe_and_indexed(config) -> None:
    server = WorkspaceBridgeServer(config)
    names = {
        "wb_list_audit_events",
        "wb_get_audit_event",
        "wb_list_file_changes",
        "wb_get_task_history",
    }
    assert names <= set(TOOL_NAMES)
    assert len(TOOL_DEFINITIONS) == 54
    task_history_definition = next(
        item for item in TOOL_DEFINITIONS if item["name"] == "wb_get_task_history"
    )
    assert "until" in task_history_definition["inputSchema"]["properties"]

    help_result = server.dispatch(
        "req_audit_help",
        "wb_get_tool_help",
        {"query": "history", "limit": 20},
    )
    assert help_result["ok"] is True
    helped = {item["name"] for item in help_result["result"]["tools"]}
    assert {"wb_list_file_changes", "wb_get_task_history"} <= helped

    batched = server.dispatch(
        "req_audit_batch",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {
                    "id": "audit",
                    "tool": "wb_list_audit_events",
                    "arguments": {"limit": 5},
                },
                {
                    "id": "changes",
                    "tool": "wb_list_file_changes",
                    "arguments": {"limit": 5},
                },
            ],
        },
    )
    assert batched["ok"] is True
    assert batched["result"]["counts"]["succeeded"] == 2

    capabilities = server._capabilities()
    assert capabilities["audit_history"]["max_limit"] == 200
    assert capabilities["audit_history"]["request_values_redacted"] is True

    with sqlite3.connect(config.state.database) as connection:
        index_names = {
            row[1]
            for table in ("requests", "tool_calls", "file_changes", "deleted_items", "artifacts")
            for row in connection.execute(f"PRAGMA index_list({table})")
        }
    assert {
        "idx_requests_timestamp",
        "idx_tool_calls_timestamp",
        "idx_file_changes_root_path",
        "idx_deleted_items_timestamp",
        "idx_artifacts_timestamp",
    } <= index_names


def test_failed_calls_are_recorded_and_command_details_are_redacted(config) -> None:
    server = WorkspaceBridgeServer(config)
    missing = server.dispatch(
        "req_audit_missing_file",
        "wb_read_file",
        {"root": "workspace", "path": "missing-audit-file.txt"},
    )
    assert missing["ok"] is False
    assert missing["errors"][0]["code"] == "PATH_NOT_FOUND"

    failed_events = server.dispatch(
        "req_audit_missing_file_query",
        "wb_list_audit_events",
        {
            "request_id": "req_audit_missing_file",
            "event_types": ["tool_call"],
            "errors_only": True,
        },
    )
    assert failed_events["ok"] is True
    assert failed_events["result"]["matched"] == 1
    assert failed_events["result"]["events"][0]["error_code"] == "PATH_NOT_FOUND"

    secret = "short-command-secret"
    process = server.dispatch(
        "req_audit_command_redaction",
        "wb_run_process",
        {
            "root": "workspace",
            "executable": sys.executable,
            "args": ["-c", "import sys; print('ok')", f"token={secret}"],
            "return_mode": "summary",
        },
    )
    assert process["ok"] is True
    process_events = server.dispatch(
        "req_audit_command_events",
        "wb_list_audit_events",
        {
            "request_id": "req_audit_command_redaction",
            "event_types": ["tool_call"],
        },
    )
    event_id = process_events["result"]["events"][0]["event_id"]
    detail = server.dispatch(
        "req_audit_command_detail",
        "wb_get_audit_event",
        {"event_id": event_id},
    )
    command = detail["result"]["event"]["command"]
    serialized = json.dumps(command, ensure_ascii=False)
    assert secret not in serialized
    assert "token=[REDACTED]" in command["summary"]
    assert "summary_fingerprint" in command
    assert "summary_sha256" not in command


def test_deleted_item_audit_event_remains_visible_and_legacy_delete_is_supported(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    target = workspace_dir / "delete-audit.txt"
    target.write_text("delete-audit", encoding="utf-8")
    deleted = server.dispatch(
        "req_delete_audit_event",
        "wb_delete_path",
        {"root": "workspace", "path": "delete-audit.txt"},
    )
    assert deleted["ok"] is True

    raw_events = server.dispatch(
        "req_delete_audit_raw",
        "wb_list_audit_events",
        {
            "request_id": "req_delete_audit_event",
            "event_types": ["file_change", "deleted_item"],
            "limit": 20,
        },
    )
    assert {item["event_type"] for item in raw_events["result"]["events"]} == {
        "file_change",
        "deleted_item",
    }
    changes = server.dispatch(
        "req_delete_audit_changes",
        "wb_list_file_changes",
        {"request_id": "req_delete_audit_event", "limit": 20},
    )
    assert [item["operation"] for item in changes["result"]["changes"]] == ["delete"]

    with sqlite3.connect(config.state.database) as connection:
        connection.execute(
            """
            INSERT INTO deleted_items
                (request_id, original_path, trash_path, root, relative_path, timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "req_legacy_delete",
                str(workspace_dir / "legacy.txt"),
                str(Path(config.state.trash_dir) / "legacy.txt"),
                "workspace",
                "legacy.txt",
                1.0,
            ),
        )
    legacy = server.dispatch(
        "req_legacy_delete_query",
        "wb_list_file_changes",
        {"request_id": "req_legacy_delete", "limit": 20},
    )
    assert legacy["ok"] is True
    assert legacy["result"]["changes"][0]["event_type"] == "deleted_item"
    assert legacy["result"]["changes"][0]["recoverable_recorded"] is True


def test_audit_time_boundaries_query_redaction_and_pagination_cap(config) -> None:
    server = WorkspaceBridgeServer(config)
    searched = server.dispatch(
        "req_audit_query_secret",
        "wb_search_text",
        {
            "root": "workspace",
            "query": "sensitive-search-needle",
            "path": "",
            "return_mode": "summary",
        },
    )
    assert searched["ok"] is True
    request_events = server.dispatch(
        "req_audit_query_secret_list",
        "wb_list_audit_events",
        {
            "request_id": "req_audit_query_secret",
            "event_types": ["request"],
        },
    )
    event_id = request_events["result"]["events"][0]["event_id"]
    detail = server.dispatch(
        "req_audit_query_secret_detail",
        "wb_get_audit_event",
        {"event_id": event_id},
    )
    parameter_summary = detail["result"]["event"]["parameter_summary"]
    assert "query" in parameter_summary["redacted_parameters"]
    assert "sensitive-search-needle" not in json.dumps(detail, ensure_ascii=False)

    for index, value in enumerate((float("nan"), float("inf"), 253_402_300_800.0)):
        invalid = server.dispatch(
            f"req_audit_invalid_time_{index}",
            "wb_list_audit_events",
            {"since": value},
        )
        assert invalid["ok"] is False
        assert invalid["errors"][0]["code"] == "INVALID_PARAMS"

    capped = server.audit_history._page(
        "events",
        [{"event_id": "request:1"}],
        matched=10_002,
        limit=1,
        offset=10_000,
    )
    assert capped["truncated"] is True
    assert capped["next_offset"] is None
    assert capped["pagination_limit_reached"] is True
