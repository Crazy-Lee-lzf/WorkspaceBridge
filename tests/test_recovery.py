from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from workspace_bridge.audit import AuditLogger
from workspace_bridge.server import TOOL_DEFINITIONS, TOOL_NAMES, WorkspaceBridgeServer


def _list_all(server: WorkspaceBridgeServer, request_id: str, **filters) -> list[dict]:
    response = server.dispatch(
        request_id,
        "wb_list_recovery_items",
        {
            "statuses": ["active", "missing", "restored", "cleaned"],
            "limit": 200,
            **filters,
        },
    )
    assert response["ok"] is True
    return response["result"]["items"]


def _find_item(items: list[dict], item_type: str, path: str) -> dict:
    return next(
        item
        for item in items
        if item["item_type"] == item_type and item["path"] == path
    )


def test_audit_schema_migrates_existing_recovery_status_columns(config) -> None:
    database = Path(config.state.database)
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE file_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id TEXT NOT NULL,
                root TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                operation TEXT NOT NULL,
                old_hash TEXT,
                new_hash TEXT,
                snapshot_path TEXT,
                timestamp REAL NOT NULL
            );
            CREATE TABLE deleted_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id TEXT NOT NULL,
                original_path TEXT NOT NULL,
                trash_path TEXT NOT NULL,
                root TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                timestamp REAL NOT NULL
            );
            """
        )

    AuditLogger(config.state.database)

    with sqlite3.connect(database) as connection:
        file_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(file_changes)")
        }
        trash_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(deleted_items)")
        }
    assert {"snapshot_removed_at", "snapshot_removed_request_id"} <= file_columns
    assert {
        "restored_at",
        "restored_request_id",
        "purged_at",
        "purged_request_id",
    } <= trash_columns


def test_recovery_listing_and_details_hide_internal_paths(config, workspace_dir: Path) -> None:
    server = WorkspaceBridgeServer(config)
    target = workspace_dir / "recovery" / "version.txt"
    target.parent.mkdir(parents=True)
    target.write_text("old", encoding="utf-8")
    assert server.dispatch(
        "req_recovery_write",
        "wb_write_file",
        {"root": "workspace", "path": "recovery/version.txt", "content": "new"},
    )["ok"] is True

    deleted = workspace_dir / "recovery" / "deleted.txt"
    deleted.write_text("trash", encoding="utf-8")
    assert server.dispatch(
        "req_recovery_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "recovery/deleted.txt"},
    )["ok"] is True

    items = _list_all(server, "req_recovery_list", root="workspace")
    snapshot = _find_item(items, "snapshot", "recovery/version.txt")
    trash = _find_item(items, "trash", "recovery/deleted.txt")
    assert snapshot["status"] == "active"
    assert trash["status"] == "active"
    assert snapshot["item_id"].startswith("snapshot:")
    assert trash["item_id"].startswith("trash:")

    detail = server.dispatch(
        "req_recovery_detail",
        "wb_get_recovery_item",
        {"item_id": snapshot["item_id"]},
    )
    assert detail["ok"] is True
    assert detail["result"]["item"]["target"]["exists"] is True
    serialized = json.dumps({"items": items, "detail": detail}, ensure_ascii=False)
    assert str(config.state.trash_dir) not in serialized
    assert "internal_path" not in serialized
    assert "snapshot_path" not in serialized
    assert "trash_path" not in serialized


def test_snapshot_restore_requires_hash_and_creates_undo_snapshot(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    target = workspace_dir / "snapshot" / "value.txt"
    target.parent.mkdir(parents=True)
    target.write_text("before", encoding="utf-8")
    write = server.dispatch(
        "req_snapshot_write",
        "wb_write_file",
        {"root": "workspace", "path": "snapshot/value.txt", "content": "after"},
    )
    assert write["ok"] is True
    snapshot = _find_item(
        _list_all(server, "req_snapshot_list", path="snapshot/value.txt"),
        "snapshot",
        "snapshot/value.txt",
    )

    preview = server.dispatch(
        "req_snapshot_preview",
        "wb_restore_snapshot",
        {"snapshot_id": snapshot["item_id"]},
    )
    assert preview["ok"] is True
    assert preview["result"]["status"] == "previewed"
    assert preview["result"]["requires_expected_current_sha256"] is True
    current_hash = preview["result"]["current_sha256"]

    missing_hash = server.dispatch(
        "req_snapshot_missing_hash",
        "wb_restore_snapshot",
        {"snapshot_id": snapshot["item_id"], "dry_run": False},
    )
    wrong_hash = server.dispatch(
        "req_snapshot_wrong_hash",
        "wb_restore_snapshot",
        {
            "snapshot_id": snapshot["item_id"],
            "dry_run": False,
            "expected_current_sha256": "0" * 64,
        },
    )
    assert missing_hash["ok"] is False
    assert missing_hash["errors"][0]["code"] == "FILE_CONFLICT"
    assert wrong_hash["ok"] is False
    assert wrong_hash["errors"][0]["code"] == "FILE_CONFLICT"

    restored = server.dispatch(
        "req_snapshot_restore",
        "wb_restore_snapshot",
        {
            "snapshot_id": snapshot["item_id"],
            "dry_run": False,
            "expected_current_sha256": current_hash,
        },
    )
    assert restored["ok"] is True
    assert restored["result"]["restored"] is True
    assert target.read_text(encoding="utf-8") == "before"
    safety_id = restored["result"]["safety_snapshot_id"]
    safety = server.dispatch(
        "req_snapshot_safety",
        "wb_get_recovery_item",
        {"item_id": safety_id},
    )
    assert safety["ok"] is True
    assert safety["result"]["item"]["status"] == "active"
    assert safety["result"]["item"]["stored_sha256"] == current_hash
    original = server.dispatch(
        "req_snapshot_original",
        "wb_get_recovery_item",
        {"item_id": snapshot["item_id"]},
    )
    assert original["result"]["item"]["status"] == "active"


def test_trash_restore_by_id_and_legacy_restore_mark_items_restored(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    first = workspace_dir / "trash" / "first.txt"
    first.parent.mkdir(parents=True)
    first.write_text("first", encoding="utf-8")
    assert server.dispatch(
        "req_trash_delete_first",
        "wb_delete_path",
        {"root": "workspace", "path": "trash/first.txt"},
    )["ok"] is True
    first_item = _find_item(
        _list_all(server, "req_trash_list_first", path="trash/first.txt"),
        "trash",
        "trash/first.txt",
    )
    preview = server.dispatch(
        "req_trash_preview",
        "wb_restore_trash_item",
        {"trash_id": first_item["item_id"]},
    )
    assert preview["ok"] is True
    assert preview["result"]["executable"] is True
    restored = server.dispatch(
        "req_trash_restore",
        "wb_restore_trash_item",
        {"trash_id": first_item["item_id"], "dry_run": False},
    )
    assert restored["ok"] is True
    assert first.read_text(encoding="utf-8") == "first"
    first_detail = server.dispatch(
        "req_trash_restored_detail",
        "wb_get_recovery_item",
        {"item_id": first_item["item_id"]},
    )
    assert first_detail["result"]["item"]["status"] == "restored"

    second = workspace_dir / "trash" / "second.txt"
    second.write_text("second", encoding="utf-8")
    assert server.dispatch(
        "req_trash_delete_second",
        "wb_delete_path",
        {"root": "workspace", "path": "trash/second.txt"},
    )["ok"] is True
    second_item = _find_item(
        _list_all(server, "req_trash_list_second", path="trash/second.txt"),
        "trash",
        "trash/second.txt",
    )
    legacy = server.dispatch(
        "req_trash_legacy_restore",
        "wb_restore_deleted",
        {"original_path": str(second)},
    )
    assert legacy["ok"] is True
    second_detail = server.dispatch(
        "req_trash_legacy_detail",
        "wb_get_recovery_item",
        {"item_id": second_item["item_id"]},
    )
    assert second_detail["result"]["item"]["status"] == "restored"


def test_precise_cleanup_supports_dry_run_missing_items_and_preserves_history(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    target = workspace_dir / "cleanup" / "version.txt"
    target.parent.mkdir(parents=True)
    target.write_text("one", encoding="utf-8")
    assert server.dispatch(
        "req_cleanup_write",
        "wb_write_file",
        {"root": "workspace", "path": "cleanup/version.txt", "content": "two"},
    )["ok"] is True
    deleted = workspace_dir / "cleanup" / "deleted.txt"
    deleted.write_text("delete", encoding="utf-8")
    assert server.dispatch(
        "req_cleanup_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "cleanup/deleted.txt"},
    )["ok"] is True
    items = _list_all(server, "req_cleanup_list", path_prefix="cleanup/")
    snapshot = _find_item(items, "snapshot", "cleanup/version.txt")
    trash = _find_item(items, "trash", "cleanup/deleted.txt")

    with sqlite3.connect(config.state.database) as connection:
        snapshot_path = connection.execute(
            "SELECT snapshot_path FROM file_changes WHERE id = ?",
            (int(snapshot["item_id"].split(":")[1]),),
        ).fetchone()[0]
    Path(snapshot_path).unlink()
    missing = server.dispatch(
        "req_cleanup_missing_detail",
        "wb_get_recovery_item",
        {"item_id": snapshot["item_id"]},
    )
    assert missing["result"]["item"]["status"] == "missing"

    preview = server.dispatch(
        "req_cleanup_preview",
        "wb_cleanup_recovery_items",
        {"item_ids": [snapshot["item_id"], trash["item_id"]]},
    )
    assert preview["ok"] is True
    assert preview["result"]["counts"]["planned"] == 2
    assert preview["result"]["counts"]["cleaned"] == 0
    assert preview["task_id"] == preview["result"]["task_id"]
    preview_task = server.dispatch(
        "req_cleanup_preview_task",
        "wb_get_task",
        {"task_id": preview["task_id"]},
    )
    assert preview_task["result"]["status"] == "succeeded"
    assert preview_task["result"]["phase"] == "previewed"

    cleaned = server.dispatch(
        "req_cleanup_execute",
        "wb_cleanup_recovery_items",
        {
            "item_ids": [snapshot["item_id"], trash["item_id"]],
            "dry_run": False,
        },
    )
    assert cleaned["ok"] is True
    assert cleaned["result"]["counts"]["cleaned"] == 2
    assert cleaned["task_id"] == cleaned["result"]["task_id"]
    cleaned_task = server.dispatch(
        "req_cleanup_execute_task",
        "wb_get_task",
        {"task_id": cleaned["task_id"]},
    )
    assert cleaned_task["result"]["status"] == "succeeded"
    assert cleaned_task["result"]["summary"]["counts"]["cleaned"] == 2
    assert not deleted.exists()
    snapshot_detail = server.dispatch(
        "req_cleanup_snapshot_detail",
        "wb_get_recovery_item",
        {"item_id": snapshot["item_id"]},
    )
    trash_detail = server.dispatch(
        "req_cleanup_trash_detail",
        "wb_get_recovery_item",
        {"item_id": trash["item_id"]},
    )
    assert snapshot_detail["result"]["item"]["status"] == "cleaned"
    assert trash_detail["result"]["item"]["status"] == "cleaned"
    snapshot_event = server.dispatch(
        "req_cleanup_snapshot_event",
        "wb_get_audit_event",
        {"event_id": f"file_change:{snapshot['item_id'].split(':')[1]}"},
    )
    trash_event = server.dispatch(
        "req_cleanup_trash_event",
        "wb_get_audit_event",
        {"event_id": f"deleted_item:{trash['item_id'].split(':')[1]}"},
    )
    assert snapshot_event["result"]["event"]["snapshot_status"] == "cleaned"
    assert trash_event["result"]["event"]["recovery_status"] == "cleaned"
    with sqlite3.connect(config.state.database) as connection:
        snapshot_row = connection.execute(
            "SELECT snapshot_removed_at, snapshot_removed_request_id FROM file_changes WHERE id = ?",
            (int(snapshot["item_id"].split(":")[1]),),
        ).fetchone()
        trash_row = connection.execute(
            "SELECT purged_at, purged_request_id FROM deleted_items WHERE id = ?",
            (int(trash["item_id"].split(":")[1]),),
        ).fetchone()
    assert snapshot_row[0] is not None and snapshot_row[1] == "req_cleanup_execute"
    assert trash_row[0] is not None and trash_row[1] == "req_cleanup_execute"


def test_recovery_internal_path_boundary_never_deletes_external_file(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    external = workspace_dir / "outside.snapshot"
    external.write_text("outside", encoding="utf-8")
    audit = AuditLogger(config.state.database)
    source_id = audit.log_file_change(
        "req_recovery_unsafe_source",
        "workspace",
        "unsafe/value.txt",
        "write",
        snapshot_path=str(external),
    )
    item_id = f"snapshot:{source_id}"
    detail = server.dispatch(
        "req_recovery_unsafe_detail",
        "wb_get_recovery_item",
        {"item_id": item_id},
    )
    assert detail["ok"] is True
    assert detail["result"]["item"]["status"] == "missing"
    assert detail["result"]["item"]["storage_boundary_valid"] is False

    restored = server.dispatch(
        "req_recovery_unsafe_restore",
        "wb_restore_snapshot",
        {"snapshot_id": item_id, "dry_run": False},
    )
    assert restored["ok"] is False
    cleaned = server.dispatch(
        "req_recovery_unsafe_cleanup",
        "wb_cleanup_recovery_items",
        {"item_ids": [item_id], "dry_run": False},
    )
    assert cleaned["ok"] is True
    assert external.read_text(encoding="utf-8") == "outside"


def test_recovery_tools_are_exposed_helped_and_bounded_in_batch(config) -> None:
    server = WorkspaceBridgeServer(config)
    names = {
        "wb_list_recovery_items",
        "wb_get_recovery_item",
        "wb_restore_snapshot",
        "wb_restore_trash_item",
        "wb_cleanup_recovery_items",
    }
    assert names <= set(TOOL_NAMES)
    assert len(TOOL_DEFINITIONS) == 54
    help_result = server.dispatch(
        "req_recovery_help",
        "wb_get_tool_help",
        {"query": "recovery", "limit": 20},
    )
    assert help_result["ok"] is True
    assert names <= {item["name"] for item in help_result["result"]["tools"]}

    parallel = server.dispatch(
        "req_recovery_parallel",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {"id": "list", "tool": "wb_list_recovery_items", "arguments": {}},
                {
                    "id": "missing",
                    "tool": "wb_get_recovery_item",
                    "arguments": {"item_id": "snapshot:999999999"},
                },
            ],
        },
    )
    assert parallel["ok"] is True
    assert parallel["result"]["counts"]["succeeded"] == 1
    assert parallel["result"]["counts"]["failed"] == 1
    missing = next(
        item for item in parallel["result"]["operations"] if item["id"] == "missing"
    )
    assert missing["errors"][0]["code"] == "RECOVERY_ITEM_NOT_FOUND"

    cleanup_in_batch = server.dispatch(
        "req_recovery_cleanup_batch",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "cleanup",
                    "tool": "wb_cleanup_recovery_items",
                    "arguments": {"item_ids": ["snapshot:1"]},
                }
            ]
        },
    )
    assert cleanup_in_batch["ok"] is False
    assert cleanup_in_batch["errors"][0]["code"] == "INVALID_PARAMS"


def test_recovery_listing_uses_stable_pagination_and_task_scope(
    config, workspace_dir: Path
) -> None:
    server = WorkspaceBridgeServer(config)
    for index in range(3):
        path = workspace_dir / "paging" / f"value-{index}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"before-{index}", encoding="utf-8")
    batch = server.dispatch(
        "req_recovery_task_batch",
        "wb_batch",
        {
            "operations": [
                {
                    "id": f"write-{index}",
                    "tool": "wb_write_file",
                    "arguments": {
                        "root": "workspace",
                        "path": f"paging/value-{index}.txt",
                        "content": f"after-{index}",
                    },
                }
                for index in range(3)
            ]
        },
    )
    assert batch["ok"] is True
    task_id = batch["task_id"]
    page_one = server.dispatch(
        "req_recovery_page_one",
        "wb_list_recovery_items",
        {"task_id": task_id, "item_types": ["snapshot"], "limit": 1},
    )
    assert page_one["ok"] is True
    assert page_one["result"]["matched"] == 3
    next_page = page_one["result"]["next_page"]
    page_two = server.dispatch(
        "req_recovery_page_two",
        "wb_list_recovery_items",
        {
            "task_id": task_id,
            "item_types": ["snapshot"],
            **next_page,
        },
    )
    assert page_two["ok"] is True
    assert page_two["result"]["as_of"] == page_one["result"]["as_of"]
    assert page_two["result"]["items"][0]["item_id"] != page_one["result"]["items"][0]["item_id"]


def test_snapshot_restore_to_missing_target_needs_no_hash(config, workspace_dir: Path) -> None:
    server = WorkspaceBridgeServer(config)
    target = workspace_dir / "missing-target" / "value.txt"
    target.parent.mkdir(parents=True)
    target.write_text("before", encoding="utf-8")
    assert server.dispatch(
        "req_missing_target_write",
        "wb_write_file",
        {"root": "workspace", "path": "missing-target/value.txt", "content": "after"},
    )["ok"] is True
    snapshot = _find_item(
        _list_all(server, "req_missing_target_list", path="missing-target/value.txt"),
        "snapshot",
        "missing-target/value.txt",
    )
    target.unlink()

    preview = server.dispatch(
        "req_missing_target_preview",
        "wb_restore_snapshot",
        {"snapshot_id": snapshot["item_id"]},
    )
    assert preview["ok"] is True
    assert preview["result"]["target_exists"] is False
    assert preview["result"]["requires_expected_current_sha256"] is False

    restored = server.dispatch(
        "req_missing_target_restore",
        "wb_restore_snapshot",
        {"snapshot_id": snapshot["item_id"], "dry_run": False},
    )
    assert restored["ok"] is True
    assert restored["result"]["restored"] is True
    assert "safety_snapshot_id" not in restored["result"]
    assert target.read_text(encoding="utf-8") == "before"


def test_directory_trash_item_restores_by_id(config, workspace_dir: Path) -> None:
    server = WorkspaceBridgeServer(config)
    directory = workspace_dir / "trash-directory"
    nested = directory / "nested" / "value.txt"
    nested.parent.mkdir(parents=True)
    nested.write_text("directory-value", encoding="utf-8")
    assert server.dispatch(
        "req_directory_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "trash-directory"},
    )["ok"] is True
    item = _find_item(
        _list_all(server, "req_directory_list", path="trash-directory"),
        "trash",
        "trash-directory",
    )
    assert item["item_kind"] == "directory"

    restored = server.dispatch(
        "req_directory_restore",
        "wb_restore_trash_item",
        {"trash_id": item["item_id"], "dry_run": False},
    )
    assert restored["ok"] is True
    assert nested.read_text(encoding="utf-8") == "directory-value"


def test_default_recovery_list_excludes_consumed_items(config, workspace_dir: Path) -> None:
    server = WorkspaceBridgeServer(config)
    restored_path = workspace_dir / "consumed" / "restored.txt"
    restored_path.parent.mkdir(parents=True)
    restored_path.write_text("restored", encoding="utf-8")
    assert server.dispatch(
        "req_consumed_restore_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "consumed/restored.txt"},
    )["ok"] is True
    restored_item = _find_item(
        _list_all(server, "req_consumed_restore_list", path="consumed/restored.txt"),
        "trash",
        "consumed/restored.txt",
    )
    assert server.dispatch(
        "req_consumed_restore_execute",
        "wb_restore_trash_item",
        {"trash_id": restored_item["item_id"], "dry_run": False},
    )["ok"] is True

    cleaned_path = workspace_dir / "consumed" / "cleaned.txt"
    cleaned_path.write_text("cleaned", encoding="utf-8")
    assert server.dispatch(
        "req_consumed_clean_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "consumed/cleaned.txt"},
    )["ok"] is True
    cleaned_item = _find_item(
        _list_all(server, "req_consumed_clean_list", path="consumed/cleaned.txt"),
        "trash",
        "consumed/cleaned.txt",
    )
    assert server.dispatch(
        "req_consumed_clean_execute",
        "wb_cleanup_recovery_items",
        {"item_ids": [cleaned_item["item_id"]], "dry_run": False},
    )["ok"] is True

    default_list = server.dispatch(
        "req_consumed_default_list",
        "wb_list_recovery_items",
        {"path_prefix": "consumed/", "limit": 50},
    )
    assert default_list["ok"] is True
    assert default_list["result"]["items"] == []

    all_items = _list_all(server, "req_consumed_all_list", path_prefix="consumed/")
    statuses = {item["item_id"]: item["status"] for item in all_items}
    assert statuses[restored_item["item_id"]] == "restored"
    assert statuses[cleaned_item["item_id"]] == "cleaned"


def test_recovery_input_bounds_and_preflight_are_atomic(config, workspace_dir: Path) -> None:
    server = WorkspaceBridgeServer(config)
    path = workspace_dir / "bounds" / "value.txt"
    path.parent.mkdir(parents=True)
    path.write_text("value", encoding="utf-8")
    assert server.dispatch(
        "req_bounds_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "bounds/value.txt"},
    )["ok"] is True
    item = _find_item(
        _list_all(server, "req_bounds_list", path="bounds/value.txt"),
        "trash",
        "bounds/value.txt",
    )

    empty_types = server.dispatch(
        "req_bounds_empty_types",
        "wb_list_recovery_items",
        {"item_types": []},
    )
    empty_statuses = server.dispatch(
        "req_bounds_empty_statuses",
        "wb_list_recovery_items",
        {"statuses": []},
    )
    duplicates = server.dispatch(
        "req_bounds_duplicates",
        "wb_cleanup_recovery_items",
        {"item_ids": [item["item_id"], item["item_id"]]},
    )
    too_many = server.dispatch(
        "req_bounds_too_many",
        "wb_cleanup_recovery_items",
        {"item_ids": [f"snapshot:{index}" for index in range(1, 102)]},
    )
    missing_preflight = server.dispatch(
        "req_bounds_missing_preflight",
        "wb_cleanup_recovery_items",
        {"item_ids": [item["item_id"], "snapshot:999999999"], "dry_run": False},
    )
    assert empty_types["errors"][0]["code"] == "INVALID_PARAMS"
    assert empty_statuses["errors"][0]["code"] == "INVALID_PARAMS"
    assert duplicates["errors"][0]["code"] == "INVALID_PARAMS"
    assert too_many["errors"][0]["code"] == "INVALID_PARAMS"
    assert missing_preflight["errors"][0]["code"] == "RECOVERY_ITEM_NOT_FOUND"
    detail = server.dispatch(
        "req_bounds_detail",
        "wb_get_recovery_item",
        {"item_id": item["item_id"]},
    )
    assert detail["result"]["item"]["status"] == "active"


def test_recovery_rolls_back_when_audit_completion_fails(
    config, workspace_dir: Path, monkeypatch
) -> None:
    server = WorkspaceBridgeServer(config)
    target = workspace_dir / "rollback" / "value.txt"
    target.parent.mkdir(parents=True)
    target.write_text("before", encoding="utf-8")
    assert server.dispatch(
        "req_rollback_write",
        "wb_write_file",
        {"root": "workspace", "path": "rollback/value.txt", "content": "after"},
    )["ok"] is True
    snapshot = _find_item(
        _list_all(server, "req_rollback_list", path="rollback/value.txt"),
        "snapshot",
        "rollback/value.txt",
    )
    preview = server.dispatch(
        "req_rollback_preview",
        "wb_restore_snapshot",
        {"snapshot_id": snapshot["item_id"]},
    )
    current_hash = preview["result"]["current_sha256"]
    before_items = _list_all(
        server, "req_rollback_before_items", path="rollback/value.txt"
    )
    original_log_tool_call = server.audit.log_tool_call

    def fail_restore_log(request_id, tool_name, **kwargs):
        if tool_name == "wb_restore_snapshot" and request_id == "req_rollback_execute":
            raise RuntimeError("injected audit completion failure")
        return original_log_tool_call(request_id, tool_name, **kwargs)

    monkeypatch.setattr(server.audit, "log_tool_call", fail_restore_log)
    failed = server.dispatch(
        "req_rollback_execute",
        "wb_restore_snapshot",
        {
            "snapshot_id": snapshot["item_id"],
            "dry_run": False,
            "expected_current_sha256": current_hash,
        },
    )
    assert failed["ok"] is False
    assert target.read_text(encoding="utf-8") == "after"
    after_items = _list_all(
        server, "req_rollback_after_items", path="rollback/value.txt"
    )
    assert {item["item_id"] for item in after_items} == {
        item["item_id"] for item in before_items
    }


def test_long_source_names_use_bounded_state_filenames(config, workspace_dir: Path) -> None:
    server = WorkspaceBridgeServer(config)
    long_name = "x" * 90 + ".txt"
    target = workspace_dir / "long-names" / long_name
    target.parent.mkdir(parents=True)
    target.write_text("before", encoding="utf-8")
    assert server.dispatch(
        "req:long:snapshot",
        "wb_write_file",
        {"root": "workspace", "path": f"long-names/{long_name}", "content": "after"},
    )["ok"] is True
    snapshot = _find_item(
        _list_all(server, "req_long_snapshot_list", path=f"long-names/{long_name}"),
        "snapshot",
        f"long-names/{long_name}",
    )
    with sqlite3.connect(config.state.database) as connection:
        snapshot_path = connection.execute(
            "SELECT snapshot_path FROM file_changes WHERE id = ?",
            (int(snapshot["item_id"].split(":")[1]),),
        ).fetchone()[0]
    assert len(Path(snapshot_path).name) <= 120

    deleted = workspace_dir / "long-names" / ("y" * 90 + ".txt")
    deleted.write_text("delete", encoding="utf-8")
    assert server.dispatch(
        "req:long:trash",
        "wb_delete_path",
        {"root": "workspace", "path": f"long-names/{deleted.name}"},
    )["ok"] is True
    trash = _find_item(
        _list_all(server, "req_long_trash_list", path=f"long-names/{deleted.name}"),
        "trash",
        f"long-names/{deleted.name}",
    )
    with sqlite3.connect(config.state.database) as connection:
        trash_path = connection.execute(
            "SELECT trash_path FROM deleted_items WHERE id = ?",
            (int(trash["item_id"].split(":")[1]),),
        ).fetchone()[0]
    assert len(Path(trash_path).name) <= 120


def test_legacy_restore_enforces_storage_boundary_and_rolls_back_audit_failure(
    config, workspace_dir: Path, monkeypatch
) -> None:
    server = WorkspaceBridgeServer(config)
    external = workspace_dir / "external-trash-source.txt"
    external.write_text("external", encoding="utf-8")
    unsafe_target = workspace_dir / "legacy-unsafe.txt"
    audit = AuditLogger(config.state.database)
    audit.log_deleted_item(
        "req_legacy_unsafe_source",
        str(unsafe_target),
        str(external),
        "workspace",
        "legacy-unsafe.txt",
    )
    unsafe = server.dispatch(
        "req_legacy_unsafe_restore",
        "wb_restore_deleted",
        {"original_path": str(unsafe_target)},
    )
    assert unsafe["ok"] is False
    assert external.read_text(encoding="utf-8") == "external"
    assert not unsafe_target.exists()

    target = workspace_dir / "legacy-rollback.txt"
    target.write_text("rollback", encoding="utf-8")
    assert server.dispatch(
        "req_legacy_rollback_delete",
        "wb_delete_path",
        {"root": "workspace", "path": "legacy-rollback.txt"},
    )["ok"] is True
    item = _find_item(
        _list_all(server, "req_legacy_rollback_list", path="legacy-rollback.txt"),
        "trash",
        "legacy-rollback.txt",
    )
    original_log_tool_call = server.audit.log_tool_call

    def fail_legacy_log(request_id, tool_name, **kwargs):
        if tool_name == "wb_restore_deleted" and request_id == "req_legacy_rollback_restore":
            raise RuntimeError("injected legacy audit failure")
        return original_log_tool_call(request_id, tool_name, **kwargs)

    monkeypatch.setattr(server.audit, "log_tool_call", fail_legacy_log)
    failed = server.dispatch(
        "req_legacy_rollback_restore",
        "wb_restore_deleted",
        {"original_path": str(target)},
    )
    assert failed["ok"] is False
    assert not target.exists()
    detail = server.dispatch(
        "req_legacy_rollback_detail",
        "wb_get_recovery_item",
        {"item_id": item["item_id"]},
    )
    assert detail["result"]["item"]["status"] == "active"
