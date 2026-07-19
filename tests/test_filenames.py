from pathlib import Path

from workspace_bridge.filenames import safe_filename_component
from workspace_bridge.server import WorkspaceBridgeServer


def test_safe_filename_component_is_deterministic_bounded_and_collision_resistant() -> None:
    unsafe = "req:batch/workflow*child?"
    first = safe_filename_component(unsafe)
    second = safe_filename_component(unsafe)

    assert first == second
    assert first != unsafe
    assert not any(character in first for character in '<>:"/\\|?*')
    assert len(first) <= 120
    assert safe_filename_component("req:a") != safe_filename_component("req_a")
    assert safe_filename_component("CON").startswith("_CON")
    assert len(safe_filename_component("x" * 500)) <= 120


def test_batch_default_archive_name_uses_safe_child_request_id(config, workspace_dir) -> None:
    (workspace_dir / "payload.txt").write_text("payload", encoding="utf-8")
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_archive_parent",
        "wb_batch",
        {
            "return_mode": "full",
            "operations": [
                {
                    "id": "archive",
                    "tool": "wb_create_archive",
                    "arguments": {
                        "root": "workspace",
                        "paths": ["payload.txt"],
                    },
                }
            ],
        },
    )

    assert response["ok"] is True
    operation = response["result"]["operations"][0]
    assert operation["status"] == "succeeded"
    name = operation["response"]["result"]["name"]
    assert ":" not in name
    assert "path" not in operation["response"]["result"]
    assert (Path(config.state.artifact_dir) / name).is_file()


def test_batch_overwrite_snapshot_uses_safe_child_request_id(config, workspace_dir) -> None:
    target = workspace_dir / "snapshot.txt"
    target.write_text("before", encoding="utf-8")
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_snapshot_parent",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "overwrite",
                    "tool": "wb_write_file",
                    "arguments": {
                        "root": "workspace",
                        "path": "snapshot.txt",
                        "content": "after",
                    },
                }
            ],
        },
    )

    assert response["ok"] is True
    assert target.read_text(encoding="utf-8") == "after"
    snapshots = list((Path(config.state.trash_dir) / "snapshots").iterdir())
    assert len(snapshots) == 1
    assert ":" not in snapshots[0].name


def test_delete_compensation_uses_safe_child_request_id(config, workspace_dir) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_delete_compensation_parent",
        "wb_batch",
        {
            "return_mode": "full",
            "stop_on_error": False,
            "operations": [
                {
                    "id": "create",
                    "tool": "wb_write_file",
                    "arguments": {
                        "root": "workspace",
                        "path": "delete-me.txt",
                        "content": "temporary",
                    },
                },
                {
                    "id": "verify",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "depends_on": ["create"],
                    "on_failure": "compensate",
                    "compensation": {
                        "tool": "wb_delete_path",
                        "arguments": {
                            "root": "workspace",
                            "path": {
                                "$ref": "create",
                                "path": ["result", "path"],
                            },
                        },
                        "after": "continue",
                    },
                },
            ],
        },
    )

    assert response["ok"] is True
    verify = next(item for item in response["result"]["operations"] if item["id"] == "verify")
    assert verify["compensation"]["status"] == "succeeded"
    delete_result = verify["compensation"]["response"]["result"]
    assert "trash_path" not in delete_result
    assert delete_result["trash_id"].startswith("trash:")
    recovery = server.dispatch(
        "req_delete_compensation_recovery",
        "wb_get_recovery_item",
        {"item_id": delete_result["trash_id"]},
    )
    assert recovery["ok"] is True
    assert recovery["result"]["item"]["available"] is True
    assert not (workspace_dir / "delete-me.txt").exists()
