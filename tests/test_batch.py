from workspace_bridge.server import WorkspaceBridgeServer


def test_batch_sequential_summary(config, workspace_dir) -> None:
    (workspace_dir / "sample.txt").write_text("hello", encoding="utf-8")
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch",
        "wb_batch",
        {
            "mode": "sequential",
            "stop_on_error": True,
            "return_mode": "summary",
            "operations": [
                {"id": "caps", "tool": "wb_get_capabilities", "arguments": {}},
                {
                    "id": "read",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "sample.txt"},
                },
            ],
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["counts"] == {"total": 2, "succeeded": 2, "failed": 0, "skipped": 0}
    assert [item["id"] for item in result["operations"]] == ["caps", "read"]
    assert all(item["status"] == "succeeded" for item in result["operations"])


def test_batch_stop_on_error_skips_remaining_operations(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch_stop",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "missing",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                },
                {"id": "caps", "tool": "wb_get_capabilities", "arguments": {}},
            ]
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["counts"] == {"total": 2, "succeeded": 0, "failed": 1, "skipped": 1}
    assert result["operations"][0]["errors"][0]["code"] == "PATH_NOT_FOUND"
    assert result["operations"][1]["status"] == "skipped"


def test_batch_parallel_preserves_input_order(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch_parallel",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "return_mode": "errors",
            "operations": [
                {"id": "system", "tool": "wb_get_system_info", "arguments": {}},
                {"id": "caps", "tool": "wb_get_capabilities", "arguments": {}},
            ],
        },
    )

    assert response["ok"] is True
    operations = response["result"]["operations"]
    assert [item["id"] for item in operations] == ["system", "caps"]
    assert all("summary" not in item and "response" not in item for item in operations)


def test_batch_rejects_nested_batch_and_duplicate_ids(config) -> None:
    server = WorkspaceBridgeServer(config)
    nested = server.dispatch(
        "req_nested",
        "wb_batch",
        {"operations": [{"id": "nested", "tool": "wb_batch", "arguments": {}}]},
    )
    duplicate = server.dispatch(
        "req_duplicate",
        "wb_batch",
        {
            "operations": [
                {"id": "same", "tool": "wb_get_capabilities", "arguments": {}},
                {"id": "same", "tool": "wb_get_system_info", "arguments": {}},
            ]
        },
    )

    assert nested["ok"] is False
    assert nested["errors"][0]["code"] == "INVALID_PARAMS"
    assert duplicate["ok"] is False
    assert duplicate["errors"][0]["code"] == "INVALID_PARAMS"


def test_batch_preserves_root_permissions(config) -> None:
    config.roots[0].permission = "read-only"
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch_permission",
        "wb_batch",
        {
            "return_mode": "errors",
            "operations": [
                {
                    "id": "write",
                    "tool": "wb_write_file",
                    "arguments": {"root": "workspace", "path": "blocked.txt", "content": "blocked"},
                }
            ],
        },
    )

    assert response["ok"] is True
    operation = response["result"]["operations"][0]
    assert operation["status"] == "failed"
    assert operation["response"]["errors"][0]["code"] == "PATH_NOT_ALLOWED"


def test_batch_parallel_rejects_side_effecting_tools(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch_parallel_write",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {
                    "id": "write",
                    "tool": "wb_write_file",
                    "arguments": {"root": "workspace", "path": "race.txt", "content": "blocked"},
                }
            ],
        },
    )

    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"


def test_batch_large_full_result_falls_back_to_summary(config, workspace_dir) -> None:
    config.execution.max_stdout_chars = 1000
    (workspace_dir / "large.txt").write_text("x" * 5000, encoding="utf-8")
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch_limit",
        "wb_batch",
        {
            "return_mode": "full",
            "operations": [
                {
                    "id": "large",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "large.txt"},
                }
            ],
        },
    )

    assert response["ok"] is True
    assert response["result"]["truncated"] is True
    assert response["result"]["return_mode_applied"] == "summary"
    assert "response" not in response["result"]["operations"][0]
