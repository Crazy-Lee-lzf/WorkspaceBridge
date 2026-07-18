from workspace_bridge.server import TOOL_DEFINITIONS, WorkspaceBridgeServer


def _operation_map(response: dict) -> dict[str, dict]:
    return {item["id"]: item for item in response["result"]["operations"]}


def test_on_failure_continue_overrides_global_stop(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_failure_continue",
        "wb_batch",
        {
            "stop_on_error": True,
            "operations": [
                {
                    "id": "failure",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "on_failure": "continue",
                },
                {"id": "independent", "tool": "wb_get_capabilities"},
            ],
        },
    )

    assert response["ok"] is True
    assert response["result"]["counts"] == {
        "total": 2,
        "succeeded": 1,
        "failed": 1,
        "skipped": 0,
    }
    operations = _operation_map(response)
    assert operations["failure"]["failure_policy"] == "continue"
    assert operations["independent"]["status"] == "succeeded"


def test_on_failure_stop_overrides_global_continue(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_failure_stop",
        "wb_batch",
        {
            "stop_on_error": False,
            "operations": [
                {
                    "id": "failure",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "on_failure": "stop",
                },
                {"id": "independent", "tool": "wb_get_capabilities"},
            ],
        },
    )

    assert response["ok"] is True
    assert response["result"]["counts"] == {
        "total": 2,
        "succeeded": 0,
        "failed": 1,
        "skipped": 1,
    }
    operations = _operation_map(response)
    assert operations["failure"]["failure_policy"] == "stop"
    assert operations["independent"]["status"] == "skipped"


def test_compensation_success_can_continue_after_global_stop(config, workspace_dir) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_compensate_continue",
        "wb_batch",
        {
            "stop_on_error": True,
            "operations": [
                {
                    "id": "create",
                    "tool": "wb_write_file",
                    "arguments": {
                        "root": "workspace",
                        "path": "created.txt",
                        "content": "created",
                    },
                },
                {
                    "id": "verify",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "depends_on": ["create"],
                    "on_failure": "compensate",
                    "compensation": {
                        "tool": "wb_move_path",
                        "arguments": {
                            "root": "workspace",
                            "source": {
                                "$ref": "create",
                                "path": ["result", "path"],
                            },
                            "destination": "rolled-back.txt",
                        },
                        "after": "continue",
                    },
                },
                {"id": "independent", "tool": "wb_get_capabilities"},
            ],
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["has_failure_policies"] is True
    assert result["has_compensations"] is True
    assert result["has_references"] is True
    assert result["references_resolved"] == 1
    assert result["compensations"] == {"attempted": 1, "succeeded": 1, "failed": 0}
    assert result["counts"] == {
        "total": 3,
        "succeeded": 2,
        "failed": 1,
        "skipped": 0,
    }
    operations = _operation_map(response)
    failed = operations["verify"]
    assert failed["failure_policy"] == "compensate"
    assert failed["compensated"] is True
    assert failed["compensation"]["status"] == "succeeded"
    assert failed["compensation"]["after"] == "continue"
    assert failed["compensation"]["references_resolved"] == 1
    assert operations["independent"]["status"] == "succeeded"
    assert not (workspace_dir / "created.txt").exists()
    assert (workspace_dir / "rolled-back.txt").read_text(encoding="utf-8") == "created"


def test_compensation_success_can_stop(config, workspace_dir) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_compensate_stop",
        "wb_batch",
        {
            "stop_on_error": False,
            "operations": [
                {
                    "id": "create",
                    "tool": "wb_write_file",
                    "arguments": {
                        "root": "workspace",
                        "path": "created.txt",
                        "content": "created",
                    },
                },
                {
                    "id": "verify",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "depends_on": ["create"],
                    "on_failure": "compensate",
                    "compensation": {
                        "tool": "wb_move_path",
                        "arguments": {
                            "root": "workspace",
                            "source": "created.txt",
                            "destination": "rolled-back.txt",
                        },
                    },
                },
                {
                    "id": "independent",
                    "tool": "wb_get_capabilities",
                    "depends_on": ["create"],
                },
            ],
        },
    )

    assert response["ok"] is True
    assert response["result"]["counts"] == {
        "total": 3,
        "succeeded": 1,
        "failed": 1,
        "skipped": 1,
    }
    operations = _operation_map(response)
    assert operations["verify"]["compensated"] is True
    assert operations["verify"]["compensation"]["after"] == "stop"
    assert operations["independent"]["status"] == "skipped"
    assert not (workspace_dir / "created.txt").exists()
    assert (workspace_dir / "rolled-back.txt").exists()


def test_compensation_failure_always_stops(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_compensate_failure",
        "wb_batch",
        {
            "stop_on_error": False,
            "return_mode": "errors",
            "operations": [
                {
                    "id": "failure",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "on_failure": "compensate",
                    "compensation": {
                        "tool": "wb_move_path",
                        "arguments": {
                            "root": "workspace",
                            "source": "also-missing.txt",
                            "destination": "rollback.txt",
                        },
                        "after": "continue",
                    },
                },
                {"id": "independent", "tool": "wb_get_capabilities"},
            ],
        },
    )

    assert response["ok"] is True
    assert response["result"]["compensations"] == {
        "attempted": 1,
        "succeeded": 0,
        "failed": 1,
    }
    assert response["result"]["counts"] == {
        "total": 2,
        "succeeded": 0,
        "failed": 1,
        "skipped": 1,
    }
    operations = _operation_map(response)
    failed = operations["failure"]
    assert failed["compensated"] is False
    assert failed["compensation"]["status"] == "failed"
    assert failed["compensation"]["response"]["ok"] is False
    assert operations["independent"]["status"] == "skipped"


def test_compensation_reference_failure_stops(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_compensation_reference_failure",
        "wb_batch",
        {
            "stop_on_error": False,
            "return_mode": "errors",
            "operations": [
                {"id": "source", "tool": "wb_get_capabilities"},
                {
                    "id": "failure",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "depends_on": ["source"],
                    "on_failure": "compensate",
                    "compensation": {
                        "tool": "wb_move_path",
                        "arguments": {
                            "root": "workspace",
                            "source": {
                                "$ref": "source",
                                "path": ["result", "missing_path"],
                            },
                            "destination": "rollback.txt",
                        },
                        "after": "continue",
                    },
                },
                {
                    "id": "independent",
                    "tool": "wb_get_system_info",
                    "depends_on": ["source"],
                },
            ],
        },
    )

    assert response["ok"] is True
    operations = _operation_map(response)
    compensation = operations["failure"]["compensation"]
    assert compensation["status"] == "failed"
    assert compensation["response"]["errors"][0]["code"] == "BATCH_REFERENCE_ERROR"
    assert operations["independent"]["status"] == "skipped"


def test_parallel_mode_rejects_stop_and_compensation_policies(config) -> None:
    server = WorkspaceBridgeServer(config)
    operations_list = [
        [
            {
                "id": "stop",
                "tool": "wb_get_capabilities",
                "on_failure": "stop",
            }
        ],
        [
            {
                "id": "compensate",
                "tool": "wb_get_capabilities",
                "on_failure": "compensate",
                "compensation": {"tool": "wb_get_system_info"},
            }
        ],
    ]
    for index, operations in enumerate(operations_list):
        response = server.dispatch(
            f"req_parallel_failure_policy_{index}",
            "wb_batch",
            {
                "mode": "parallel",
                "stop_on_error": False,
                "operations": operations,
            },
        )
        assert response["ok"] is False
        assert response["errors"][0]["code"] == "INVALID_PARAMS"


def test_invalid_compensation_definitions_are_rejected(config) -> None:
    server = WorkspaceBridgeServer(config)
    cases = [
        {
            "id": "invalid-policy",
            "tool": "wb_get_capabilities",
            "on_failure": "rollback",
        },
        {
            "id": "missing-definition",
            "tool": "wb_get_capabilities",
            "on_failure": "compensate",
        },
        {
            "id": "unexpected-definition",
            "tool": "wb_get_capabilities",
            "compensation": {"tool": "wb_get_system_info"},
        },
        {
            "id": "unknown-tool",
            "tool": "wb_get_capabilities",
            "on_failure": "compensate",
            "compensation": {"tool": "unknown_tool"},
        },
        {
            "id": "bad-after",
            "tool": "wb_get_capabilities",
            "on_failure": "compensate",
            "compensation": {"tool": "wb_get_system_info", "after": "retry"},
        },
        {
            "id": "extra-key",
            "tool": "wb_get_capabilities",
            "on_failure": "compensate",
            "compensation": {"tool": "wb_get_system_info", "retry": 1},
        },
    ]
    for index, operation in enumerate(cases):
        response = server.dispatch(
            f"req_invalid_compensation_{index}",
            "wb_batch",
            {"operations": [operation]},
        )
        assert response["ok"] is False
        assert response["errors"][0]["code"] == "INVALID_PARAMS"


def test_operations_and_compensations_share_execution_step_limit(config) -> None:
    server = WorkspaceBridgeServer(config)
    operations = []
    for index in range(11):
        operations.append(
            {
                "id": f"operation-{index}",
                "tool": "wb_get_capabilities",
                "on_failure": "compensate",
                "compensation": {"tool": "wb_get_system_info"},
            }
        )
    response = server.dispatch(
        "req_compensation_step_limit",
        "wb_batch",
        {"operations": operations},
    )

    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"
    assert "too many execution steps" in response["errors"][0]["message"]


def test_batch_schema_exposes_failure_policy_and_compensation() -> None:
    definition = next(item for item in TOOL_DEFINITIONS if item["name"] == "wb_batch")
    operation_schema = definition["inputSchema"]["properties"]["operations"]["items"]
    properties = operation_schema["properties"]

    assert properties["on_failure"] == {
        "type": "string",
        "enum": ["inherit", "continue", "stop", "compensate"],
        "default": "inherit",
    }
    compensation = properties["compensation"]
    assert compensation["type"] == "object"
    assert compensation["required"] == ["tool"]
    assert compensation["properties"]["after"]["enum"] == ["continue", "stop"]


def test_compensation_is_not_attempted_when_primary_operation_succeeds(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_compensation_not_needed",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "success",
                    "tool": "wb_get_capabilities",
                    "on_failure": "compensate",
                    "compensation": {"tool": "wb_get_system_info"},
                }
            ]
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["counts"] == {
        "total": 1,
        "succeeded": 1,
        "failed": 0,
        "skipped": 0,
    }
    assert result["has_compensations"] is True
    assert "compensations" not in result
    operation = result["operations"][0]
    assert operation["status"] == "succeeded"
    assert "compensation" not in operation
    assert "compensated" not in operation


def test_compensation_reference_source_must_be_direct_dependency(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_compensation_reference_dependency",
        "wb_batch",
        {
            "operations": [
                {"id": "source", "tool": "wb_get_capabilities"},
                {
                    "id": "failure",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "on_failure": "compensate",
                    "compensation": {
                        "tool": "wb_move_path",
                        "arguments": {
                            "root": "workspace",
                            "source": {
                                "$ref": "source",
                                "path": ["result", "roots", 0, "name"],
                            },
                            "destination": "rollback.txt",
                        },
                    },
                },
            ]
        },
    )

    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"
    assert "must be listed in depends_on" in response["errors"][0]["message"]


def test_asynchronous_job_start_is_forbidden_as_compensation(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_async_compensation",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "failure",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                    "on_failure": "compensate",
                    "compensation": {
                        "tool": "wb_start_job",
                        "arguments": {
                            "root": "workspace",
                            "command": ["python", "-c", "print('rollback')"],
                        },
                    },
                }
            ]
        },
    )

    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"
    assert "must complete synchronously" in response["errors"][0]["message"]
