from workspace_bridge.server import TOOL_NAMES, WorkspaceBridgeServer


def test_tool_help_catalog_detail_validation_and_batch_safety(config) -> None:
    server = WorkspaceBridgeServer(config)

    catalog = server.dispatch(
        "req_tool_help_catalog",
        "wb_get_tool_help",
        {"query": "process", "limit": 10},
    )
    detail = server.dispatch(
        "req_tool_help_detail",
        "wb_get_tool_help",
        {"tool": "wb_run_process"},
    )
    unknown = server.dispatch(
        "req_tool_help_unknown",
        "wb_get_tool_help",
        {"tool": "wb_unknown"},
    )
    conflicting = server.dispatch(
        "req_tool_help_conflict",
        "wb_get_tool_help",
        {"tool": "wb_run_process", "query": "process"},
    )
    batched = server.dispatch(
        "req_tool_help_batch",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {
                    "id": "help",
                    "tool": "wb_get_tool_help",
                    "arguments": {"tool": "wb_read_file"},
                }
            ],
        },
    )

    assert "wb_get_tool_help" in TOOL_NAMES
    assert catalog["ok"] is True
    assert catalog["result"]["mode"] == "catalog"
    assert catalog["result"]["protocol_discovery"]["method"] == "tools/list"
    assert all("input_schema" not in item for item in catalog["result"]["tools"])
    assert any(
        item["name"] == "wb_run_process" for item in catalog["result"]["tools"]
    )

    assert detail["ok"] is True
    tool = detail["result"]["tools"][0]
    assert tool["name"] == "wb_run_process"
    assert tool["required_parameters"] == ["executable"]
    assert tool["minimal_arguments"] == {"executable": "<executable>"}
    assert tool["default_arguments"]["root"] == "workspace"
    assert tool["call_template"]["timeout_sec"] == 120
    assert tool["input_schema"]["required"] == ["executable"]
    assert any(
        item["name"] == "return_mode" and item["enum"]
        for item in tool["parameters"]
    )

    assert unknown["ok"] is False
    assert unknown["errors"][0]["code"] == "INVALID_PARAMS"
    assert conflicting["ok"] is False
    assert conflicting["errors"][0]["code"] == "INVALID_PARAMS"
    assert batched["ok"] is True
    assert batched["result"]["counts"]["succeeded"] == 1
    assert server._capabilities()["tool_help"]["mcp_discovery_method"] == "tools/list"


def test_tool_help_catalog_is_bounded_and_validates_filters(config) -> None:
    server = WorkspaceBridgeServer(config)

    catalog = server.dispatch("req_tool_help_all", "wb_get_tool_help", {})
    invalid_limit = server.dispatch(
        "req_tool_help_limit", "wb_get_tool_help", {"limit": 101}
    )
    invalid_query = server.dispatch(
        "req_tool_help_query", "wb_get_tool_help", {"query": " "}
    )

    assert catalog["ok"] is True
    assert catalog["result"]["tool_count"] == 45
    assert catalog["result"]["matched"] == 45
    assert catalog["result"]["returned"] == 45
    assert catalog["result"]["truncated"] is False
    assert invalid_limit["errors"][0]["code"] == "INVALID_PARAMS"
    assert invalid_query["errors"][0]["code"] == "INVALID_PARAMS"
