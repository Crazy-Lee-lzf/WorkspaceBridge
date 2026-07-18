import threading

from workspace_bridge.batch import BatchExecutor
from workspace_bridge.server import TOOL_DEFINITIONS, WorkspaceBridgeServer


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


def test_batch_dependency_failure_blocks_descendants_but_runs_independent_operations(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch_dependencies",
        "wb_batch",
        {
            "stop_on_error": False,
            "operations": [
                {
                    "id": "missing",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                },
                {
                    "id": "blocked",
                    "tool": "wb_get_capabilities",
                    "depends_on": ["missing"],
                },
                {
                    "id": "descendant",
                    "tool": "wb_get_system_info",
                    "depends_on": ["blocked"],
                },
                {"id": "independent", "tool": "wb_get_capabilities"},
            ],
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["has_dependencies"] is True
    assert result["counts"] == {
        "total": 4,
        "succeeded": 1,
        "failed": 1,
        "skipped": 0,
        "blocked": 2,
    }
    operations = {item["id"]: item for item in result["operations"]}
    assert operations["missing"]["status"] == "failed"
    assert operations["independent"]["status"] == "succeeded"
    assert operations["blocked"]["status"] == "blocked"
    assert operations["blocked"]["blocked_by"] == ["missing"]
    assert operations["blocked"]["dependency_statuses"] == {"missing": "failed"}
    assert operations["descendant"]["status"] == "blocked"
    assert operations["descendant"]["dependency_statuses"] == {"blocked": "blocked"}


def test_batch_stop_on_error_distinguishes_blocked_and_skipped(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_batch_dependency_stop",
        "wb_batch",
        {
            "stop_on_error": True,
            "operations": [
                {
                    "id": "missing",
                    "tool": "wb_read_file",
                    "arguments": {"root": "workspace", "path": "missing.txt"},
                },
                {
                    "id": "dependent",
                    "tool": "wb_get_system_info",
                    "depends_on": ["missing"],
                },
                {"id": "independent", "tool": "wb_get_capabilities"},
            ],
        },
    )

    assert response["ok"] is True
    assert response["result"]["counts"] == {
        "total": 3,
        "succeeded": 0,
        "failed": 1,
        "skipped": 1,
        "blocked": 1,
    }
    operations = {item["id"]: item for item in response["result"]["operations"]}
    assert operations["dependent"]["status"] == "blocked"
    assert operations["dependent"]["skip_reason"] == "dependency_not_succeeded"
    assert operations["independent"]["status"] == "skipped"
    assert operations["independent"]["skip_reason"] == "stop_on_error"


def test_batch_accepts_forward_dependencies_and_preserves_output_order() -> None:
    calls: list[str] = []

    def dispatch(request_id: str, tool: str, arguments: dict) -> dict:
        calls.append(tool)
        return {
            "ok": True,
            "operation": tool,
            "request_id": request_id,
            "duration_ms": 1,
            "result": arguments,
            "warnings": [],
            "errors": [],
        }

    executor = BatchExecutor(
        dispatch=dispatch,
        allowed_tools={"wb_get_capabilities", "wb_get_system_info"},
        max_parallel=2,
        max_output_chars=50000,
    )
    result = executor.execute(
        "req_forward",
        {
            "operations": [
                {
                    "id": "after",
                    "tool": "wb_get_capabilities",
                    "depends_on": ["before"],
                },
                {"id": "before", "tool": "wb_get_system_info"},
            ]
        },
    )

    assert calls == ["wb_get_system_info", "wb_get_capabilities"]
    assert [item["id"] for item in result["operations"]] == ["after", "before"]
    assert all(item["status"] == "succeeded" for item in result["operations"])


def test_batch_parallel_executes_ready_dependency_layer_concurrently() -> None:
    barrier = threading.Barrier(2)
    calls: list[str] = []
    lock = threading.Lock()

    def dispatch(request_id: str, tool: str, arguments: dict) -> dict:
        if tool in {"wb_get_capabilities", "wb_get_system_info"}:
            barrier.wait(timeout=2)
        with lock:
            calls.append(tool)
        return {
            "ok": True,
            "operation": tool,
            "request_id": request_id,
            "duration_ms": 1,
            "result": arguments,
            "warnings": [],
            "errors": [],
        }

    executor = BatchExecutor(
        dispatch=dispatch,
        allowed_tools={"wb_get_capabilities", "wb_get_system_info", "wb_list_ports"},
        max_parallel=2,
        max_output_chars=50000,
    )
    result = executor.execute(
        "req_parallel_graph",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {
                    "id": "join",
                    "tool": "wb_list_ports",
                    "depends_on": ["left", "right"],
                },
                {"id": "left", "tool": "wb_get_capabilities"},
                {"id": "right", "tool": "wb_get_system_info"},
            ],
        },
    )

    assert calls[-1] == "wb_list_ports"
    assert set(calls[:2]) == {"wb_get_capabilities", "wb_get_system_info"}
    assert [item["id"] for item in result["operations"]] == ["join", "left", "right"]
    assert result["counts"] == {"total": 3, "succeeded": 3, "failed": 0, "skipped": 0}


def test_batch_rejects_invalid_dependency_graphs(config) -> None:
    server = WorkspaceBridgeServer(config)
    cases = [
        [
            {
                "id": "unknown",
                "tool": "wb_get_capabilities",
                "depends_on": ["missing"],
            }
        ],
        [
            {
                "id": "self",
                "tool": "wb_get_capabilities",
                "depends_on": ["self"],
            }
        ],
        [
            {
                "id": "duplicate",
                "tool": "wb_get_capabilities",
                "depends_on": ["base", "base"],
            },
            {"id": "base", "tool": "wb_get_system_info"},
        ],
        [
            {"id": "a", "tool": "wb_get_capabilities", "depends_on": ["b"]},
            {"id": "b", "tool": "wb_get_system_info", "depends_on": ["a"]},
        ],
    ]

    for index, operations in enumerate(cases):
        response = server.dispatch(
            f"req_invalid_dependency_{index}",
            "wb_batch",
            {"operations": operations},
        )
        assert response["ok"] is False
        assert response["errors"][0]["code"] == "INVALID_PARAMS"


def test_batch_public_schema_exposes_depends_on() -> None:
    definition = next(item for item in TOOL_DEFINITIONS if item["name"] == "wb_batch")
    operation_schema = definition["inputSchema"]["properties"]["operations"]["items"]

    assert operation_schema["properties"]["depends_on"] == {
        "type": "array",
        "uniqueItems": True,
        "items": {"type": "string"},
        "default": [],
    }
