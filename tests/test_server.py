import sys

from workspace_bridge.server import TOOL_NAMES, WorkspaceBridgeServer, create_server


def test_capabilities_are_local_only(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch("req_caps", "wb_get_capabilities", {})
    assert response["ok"] is True
    result = response["result"]
    assert result["remote_workers"] is False
    assert result["agent_execution"] is False
    assert result["public_file_transfer"] is False
    assert result["compact_output"] == {
        "return_modes": ["full", "summary", "tail", "errors"],
        "default": "full",
        "tools": [
            "wb_run_process",
            "wb_run_shell",
            "wb_search_text",
            "wb_inspect_project",
            "wb_git_diff",
        ],
    }
    assert all(name.startswith("wb_") for name in result["tools"])
    assert not any("agent" in name or "worker" in name for name in TOOL_NAMES)


def test_mcp_server_can_be_created(config) -> None:
    assert create_server(config) is not None


def test_read_only_root_write_returns_path_not_allowed(config) -> None:
    config.roots[0].permission = "read-only"
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_read_only",
        "wb_write_file",
        {"root": "workspace", "path": "blocked.txt", "content": "blocked"},
    )
    assert response["ok"] is False
    assert response["errors"][0]["code"] == "PATH_NOT_ALLOWED"


def test_new_read_tools_are_exposed_and_dispatched(config, workspace_dir) -> None:
    (workspace_dir / "first.txt").write_text("""a
b
c
""", encoding="utf-8")
    (workspace_dir / "second.txt").write_text("second", encoding="utf-8")
    server = WorkspaceBridgeServer(config)

    assert "wb_read_files" in TOOL_NAMES
    assert "wb_read_file_range" in TOOL_NAMES
    many = server.dispatch(
        "req_many", "wb_read_files",
        {"root": "workspace", "paths": ["first.txt", "second.txt"]},
    )
    ranged = server.dispatch(
        "req_range", "wb_read_file_range",
        {"root": "workspace", "path": "first.txt", "start_line": 2, "end_line": 2},
    )

    assert many["ok"] is True
    assert many["result"]["counts"]["succeeded"] == 2
    assert ranged["ok"] is True
    assert ranged["result"]["content"].replace("\r\n", "\n") == "b\n"
    assert server._capabilities()["limits"]["max_read_files"] == 10


def test_compact_process_dispatch_and_invalid_mode(config) -> None:
    server = WorkspaceBridgeServer(config)
    summary = server.dispatch(
        "req_compact",
        "wb_run_process",
        {
            "root": "workspace",
            "executable": sys.executable,
            "args": ["-c", "print('compact-value')"],
            "return_mode": "summary",
        },
    )
    invalid = server.dispatch(
        "req_invalid_compact",
        "wb_run_process",
        {
            "root": "workspace",
            "executable": sys.executable,
            "args": ["-c", "print('should-not-run')"],
            "return_mode": "invalid",
        },
    )

    assert summary["ok"] is True
    assert summary["result"]["stdout"] == ""
    assert summary["result"]["last_stdout_line"] == "compact-value"
    assert invalid["ok"] is False
    assert invalid["errors"][0]["code"] == "INVALID_PARAMS"
