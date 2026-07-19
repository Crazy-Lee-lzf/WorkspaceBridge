from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from workspace_bridge.audit import AuditLogger
from workspace_bridge.security.guards import sha256_file
from workspace_bridge.server import WorkspaceBridgeServer
from workspace_bridge.transactions import FileTransactionError, FileTransactionTools


def test_apply_changes_writes_and_patches_atomically(config, workspace_dir: Path) -> None:
    first = workspace_dir / "first.txt"
    first.write_text("alpha\nbeta\n", encoding="utf-8")
    old_hash = sha256_file(str(first))
    tools = FileTransactionTools(config, AuditLogger(config.state.database))

    result = tools.apply_changes(
        "req_transaction",
        "workspace",
        [
            {
                "id": "patch-first",
                "operation": "patch",
                "path": "first.txt",
                "expected_sha256": old_hash,
                "patch_content": """--- a/first.txt
+++ b/first.txt
@@ -1,2 +1,2 @@
 alpha
-beta
+gamma
""",
            },
            {
                "id": "write-second",
                "operation": "write",
                "path": "nested/second.txt",
                "content": "second\n",
            },
        ],
    )

    assert result["status"] == "succeeded"
    assert result["counts"] == {
        "total": 2,
        "changed": 2,
        "unchanged": 0,
        "writes": 1,
        "patches": 1,
    }
    assert first.read_text(encoding="utf-8") == "alpha\ngamma\n"
    assert (workspace_dir / "nested" / "second.txt").read_text(encoding="utf-8") == "second\n"
    snapshot_id = result["changes"][0]["snapshot_id"]
    assert result["changes"][0]["snapshot_available"] is True
    assert "snapshot_path" not in result["changes"][0]

    with sqlite3.connect(config.state.database) as connection:
        rows = list(connection.execute(
            "SELECT operation, snapshot_path FROM file_changes WHERE request_id = ? ORDER BY id",
            ("req_transaction",),
        ))
    assert [row[0] for row in rows] == ["transaction_patch", "transaction_write"]
    snapshot_path = Path(rows[0][1])
    assert snapshot_path.is_file()
    assert snapshot_path.is_relative_to(Path(config.state.trash_dir) / "snapshots")

    server = WorkspaceBridgeServer(config)
    detail = server.dispatch(
        "req_transaction_snapshot_detail",
        "wb_get_recovery_item",
        {"item_id": snapshot_id},
    )
    assert detail["ok"] is True
    assert detail["result"]["item"]["status"] == "active"
    preview = server.dispatch(
        "req_transaction_snapshot_preview",
        "wb_restore_snapshot",
        {"snapshot_id": snapshot_id},
    )
    restored = server.dispatch(
        "req_transaction_snapshot_restore",
        "wb_restore_snapshot",
        {
            "snapshot_id": snapshot_id,
            "dry_run": False,
            "expected_current_sha256": preview["result"]["current_sha256"],
        },
    )
    assert restored["ok"] is True
    assert first.read_text(encoding="utf-8") == "alpha\nbeta\n"


def test_apply_changes_dry_run_does_not_modify_files(config, workspace_dir: Path) -> None:
    target = workspace_dir / "target.txt"
    target.write_text("before\n", encoding="utf-8")
    tools = FileTransactionTools(config, AuditLogger(config.state.database))

    result = tools.apply_changes(
        "req_dry_run",
        "workspace",
        [
            {"operation": "write", "path": "target.txt", "content": "after\n"},
            {"operation": "write", "path": "new.txt", "content": "new\n"},
        ],
        dry_run=True,
    )

    assert result["status"] == "validated"
    assert result["dry_run"] is True
    assert target.read_text(encoding="utf-8") == "before\n"
    assert not (workspace_dir / "new.txt").exists()


def test_apply_changes_preflight_conflict_leaves_all_files_untouched(config, workspace_dir: Path) -> None:
    first = workspace_dir / "first.txt"
    second = workspace_dir / "second.txt"
    first.write_text("first-old\n", encoding="utf-8")
    second.write_text("second-old\n", encoding="utf-8")
    tools = FileTransactionTools(config, AuditLogger(config.state.database))

    with pytest.raises(ValueError, match="CONFLICT"):
        tools.apply_changes(
            "req_conflict",
            "workspace",
            [
                {"operation": "write", "path": "first.txt", "content": "first-new\n"},
                {
                    "operation": "write",
                    "path": "second.txt",
                    "content": "second-new\n",
                    "expected_sha256": "0" * 64,
                },
            ],
        )

    assert first.read_text(encoding="utf-8") == "first-old\n"
    assert second.read_text(encoding="utf-8") == "second-old\n"


def test_apply_changes_rolls_back_when_a_later_write_fails(
    config, workspace_dir: Path, monkeypatch
) -> None:
    first = workspace_dir / "first.txt"
    second = workspace_dir / "second.txt"
    first.write_text("first-old\n", encoding="utf-8")
    second.write_text("second-old\n", encoding="utf-8")
    tools = FileTransactionTools(config, AuditLogger(config.state.database))
    original_write = tools._atomic_write
    calls = 0

    def fail_second(real_path: str, data: bytes, old_mode: int | None) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected write failure")
        original_write(real_path, data, old_mode)

    monkeypatch.setattr(tools, "_atomic_write", fail_second)
    with pytest.raises(FileTransactionError, match="rollback succeeded"):
        tools.apply_changes(
            "req_rollback",
            "workspace",
            [
                {"operation": "write", "path": "first.txt", "content": "first-new\n"},
                {"operation": "write", "path": "second.txt", "content": "second-new\n"},
            ],
        )

    assert first.read_text(encoding="utf-8") == "first-old\n"
    assert second.read_text(encoding="utf-8") == "second-old\n"


def test_apply_changes_rejects_duplicate_paths_and_missing_patch_target(
    config, workspace_dir: Path
) -> None:
    tools = FileTransactionTools(config, AuditLogger(config.state.database))

    with pytest.raises(ValueError, match="duplicate target path"):
        tools.apply_changes(
            "req_duplicate",
            "workspace",
            [
                {"operation": "write", "path": "same.txt", "content": "one"},
                {"operation": "write", "path": "same.txt", "content": "two"},
            ],
        )
    with pytest.raises(ValueError, match="Not a file"):
        tools.apply_changes(
            "req_missing_patch",
            "workspace",
            [
                {
                    "operation": "patch",
                    "path": "missing.txt",
                    "patch_content": "@@ -1 +1 @@\n-a\n+b\n",
                }
            ],
        )


def test_apply_changes_rollback_removes_new_files_and_directories(
    config, workspace_dir: Path, monkeypatch
) -> None:
    existing = workspace_dir / "existing.txt"
    existing.write_text("old\n", encoding="utf-8")
    tools = FileTransactionTools(config, AuditLogger(config.state.database))
    original_write = tools._atomic_write
    calls = 0

    def fail_second(real_path: str, data: bytes, old_mode: int | None) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected second failure")
        original_write(real_path, data, old_mode)

    monkeypatch.setattr(tools, "_atomic_write", fail_second)
    with pytest.raises(FileTransactionError, match="rollback succeeded"):
        tools.apply_changes(
            "req_new_rollback",
            "workspace",
            [
                {
                    "operation": "write",
                    "path": "created/deep/new.txt",
                    "content": "new\n",
                },
                {
                    "operation": "write",
                    "path": "existing.txt",
                    "content": "changed\n",
                },
            ],
        )

    assert not (workspace_dir / "created" / "deep" / "new.txt").exists()
    assert not (workspace_dir / "created").exists()
    assert existing.read_text(encoding="utf-8") == "old\n"
