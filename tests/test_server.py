from workspace_bridge.server import TOOL_NAMES, WorkspaceBridgeServer, create_server


def test_capabilities_are_local_only(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch("req_caps", "wb_get_capabilities", {})
    assert response["ok"] is True
    result = response["result"]
    assert result["remote_workers"] is False
    assert result["agent_execution"] is False
    assert result["public_file_transfer"] is False
    assert all(name.startswith("wb_") for name in result["tools"])
    assert not any("agent" in name or "worker" in name for name in TOOL_NAMES)


def test_mcp_server_can_be_created(config) -> None:
    assert create_server(config) is not None
