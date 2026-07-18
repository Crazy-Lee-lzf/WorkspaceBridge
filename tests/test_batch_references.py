from __future__ import annotations

from typing import Any

import pytest

from workspace_bridge.batch import BatchExecutor
from workspace_bridge.batch_references import BatchReferenceError, BatchReferenceResolver
from workspace_bridge.schemas import ErrorCode
from workspace_bridge.server import TOOL_DEFINITIONS, WorkspaceBridgeServer


def _ok_response(request_id: str, operation: str, result: Any) -> dict:
    return {
        "ok": True,
        "operation": operation,
        "request_id": request_id,
        "duration_ms": 1,
        "result": result,
        "warnings": [],
        "errors": [],
    }


def test_batch_find_then_read_files_via_selected_paths(config, workspace_dir) -> None:
    (workspace_dir / "alpha.txt").write_text("alpha", encoding="utf-8")
    (workspace_dir / "beta.txt").write_text("beta", encoding="utf-8")
    (workspace_dir / "ignored.md").write_text("ignored", encoding="utf-8")
    server = WorkspaceBridgeServer(config)

    response = server.dispatch(
        "req_batch_reference_files",
        "wb_batch",
        {
            "stop_on_error": False,
            "return_mode": "full",
            "operations": [
                {
                    "id": "find",
                    "tool": "wb_find_files",
                    "arguments": {
                        "root": "workspace",
                        "pattern": "*.txt",
                        "max_results": 10,
                    },
                },
                {
                    "id": "read",
                    "tool": "wb_read_files",
                    "depends_on": ["find"],
                    "arguments": {
                        "root": "workspace",
                        "paths": {
                            "$ref": "find",
                            "path": ["result", "results"],
                            "select": ["path"],
                            "take": 2,
                        },
                    },
                },
            ],
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["has_references"] is True
    assert result["references_resolved"] == 1
    assert result["counts"] == {
        "total": 2,
        "succeeded": 2,
        "failed": 0,
        "skipped": 0,
    }
    read = result["operations"][1]
    assert read["references_declared"] == 1
    assert read["references_resolved"] == 1
    files = read["response"]["result"]["files"]
    assert {item["path"] for item in files} == {"alpha.txt", "beta.txt"}
    assert {item["content"] for item in files} == {"alpha", "beta"}


def test_batch_reference_supports_nested_values_default_take_and_select() -> None:
    received: dict[str, Any] = {}

    def dispatch(request_id: str, tool: str, arguments: dict) -> dict:
        if tool == "wb_get_capabilities":
            return _ok_response(
                request_id,
                tool,
                {
                    "items": [
                        {"path": "a.txt", "size": 1},
                        {"path": "b.txt", "size": 2},
                        {"path": "c.txt", "size": 3},
                    ]
                },
            )
        received.update(arguments)
        return _ok_response(request_id, tool, {"received": arguments})

    executor = BatchExecutor(
        dispatch=dispatch,
        allowed_tools={"wb_get_capabilities", "wb_get_system_info"},
        max_parallel=2,
        max_output_chars=50_000,
    )
    result = executor.execute(
        "req_reference_transform",
        {
            "return_mode": "full",
            "operations": [
                {"id": "source", "tool": "wb_get_capabilities"},
                {
                    "id": "consumer",
                    "tool": "wb_get_system_info",
                    "depends_on": ["source"],
                    "arguments": {
                        "nested": {
                            "paths": {
                                "$ref": "source",
                                "path": ["result", "items"],
                                "take": 2,
                                "select": ["path"],
                            },
                            "fallback": {
                                "$ref": "source",
                                "path": ["result", "missing"],
                                "default": ["fallback.txt"],
                            },
                        }
                    },
                },
            ],
        },
    )

    assert received == {
        "nested": {
            "paths": ["a.txt", "b.txt"],
            "fallback": ["fallback.txt"],
        }
    }
    assert result["references_resolved"] == 2
    consumer = result["operations"][1]
    assert consumer["references_declared"] == 2
    assert consumer["references_resolved"] == 2


def test_batch_reference_runtime_failure_is_a_child_failure_and_blocks_descendants() -> None:
    def dispatch(request_id: str, tool: str, arguments: dict) -> dict:
        return _ok_response(request_id, tool, {"present": True})

    executor = BatchExecutor(
        dispatch=dispatch,
        allowed_tools={
            "wb_get_capabilities",
            "wb_get_system_info",
            "wb_list_ports",
        },
        max_parallel=2,
        max_output_chars=50_000,
    )
    result = executor.execute(
        "req_reference_missing",
        {
            "stop_on_error": False,
            "operations": [
                {"id": "source", "tool": "wb_get_capabilities"},
                {
                    "id": "consumer",
                    "tool": "wb_get_system_info",
                    "depends_on": ["source"],
                    "arguments": {
                        "value": {
                            "$ref": "source",
                            "path": ["result", "missing"],
                        }
                    },
                },
                {
                    "id": "descendant",
                    "tool": "wb_list_ports",
                    "depends_on": ["consumer"],
                },
            ],
        },
    )

    assert result["counts"] == {
        "total": 3,
        "succeeded": 1,
        "failed": 1,
        "skipped": 0,
        "blocked": 1,
    }
    consumer = result["operations"][1]
    assert consumer["status"] == "failed"
    assert consumer["errors"][0]["code"] == "BATCH_REFERENCE_ERROR"
    assert "source.result.missing" in consumer["errors"][0]["message"]
    descendant = result["operations"][2]
    assert descendant["status"] == "blocked"
    assert descendant["blocked_by"] == ["consumer"]


def test_batch_reference_parallel_join_resolves_completed_dependency_results() -> None:
    received: dict[str, Any] = {}

    def dispatch(request_id: str, tool: str, arguments: dict) -> dict:
        if tool == "wb_get_capabilities":
            return _ok_response(request_id, tool, {"value": "left"})
        if tool == "wb_get_system_info":
            return _ok_response(request_id, tool, {"value": "right"})
        received.update(arguments)
        return _ok_response(request_id, tool, arguments)

    executor = BatchExecutor(
        dispatch=dispatch,
        allowed_tools={
            "wb_get_capabilities",
            "wb_get_system_info",
            "wb_list_ports",
        },
        max_parallel=2,
        max_output_chars=50_000,
    )
    result = executor.execute(
        "req_reference_parallel",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {
                    "id": "join",
                    "tool": "wb_list_ports",
                    "depends_on": ["left", "right"],
                    "arguments": {
                        "values": [
                            {"$ref": "left", "path": ["result", "value"]},
                            {"$ref": "right", "path": ["result", "value"]},
                        ]
                    },
                },
                {"id": "left", "tool": "wb_get_capabilities"},
                {"id": "right", "tool": "wb_get_system_info"},
            ],
        },
    )

    assert received == {"values": ["left", "right"]}
    assert result["counts"] == {
        "total": 3,
        "succeeded": 3,
        "failed": 0,
        "skipped": 0,
    }
    assert result["references_resolved"] == 2


@pytest.mark.parametrize(
    "consumer",
    [
        {
            "id": "consumer",
            "tool": "wb_get_system_info",
            "arguments": {
                "value": {"$ref": "source", "path": ["result", "value"]}
            },
        },
        {
            "id": "consumer",
            "tool": "wb_get_system_info",
            "depends_on": ["source"],
            "arguments": {
                "value": {"$ref": "source", "path": ["task_id"]}
            },
        },
        {
            "id": "consumer",
            "tool": "wb_get_system_info",
            "depends_on": ["source"],
            "arguments": {
                "value": {
                    "$ref": "source",
                    "path": ["result"],
                    "take": 101,
                }
            },
        },
        {
            "id": "consumer",
            "tool": "wb_get_system_info",
            "depends_on": ["source"],
            "arguments": {
                "value": {
                    "$ref": "source",
                    "path": ["result"],
                    "unknown": True,
                }
            },
        },
        {
            "id": "consumer",
            "tool": "wb_get_system_info",
            "depends_on": ["source"],
            "arguments": {
                "value": {
                    "$ref": "source",
                    "path": ["result", "missing"],
                    "default": {
                        "$ref": "source",
                        "path": ["result", "value"],
                    },
                }
            },
        },
    ],
)
def test_batch_rejects_invalid_reference_contracts(config, consumer) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_invalid_reference",
        "wb_batch",
        {
            "operations": [
                {"id": "source", "tool": "wb_get_capabilities"},
                consumer,
            ]
        },
    )

    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"


def test_batch_reference_enforces_list_and_serialized_size_bounds() -> None:
    resolver = BatchReferenceResolver()
    completed = {
        "source": {
            "status": "succeeded",
            "response": _ok_response(
                "req_bounds",
                "wb_get_capabilities",
                {
                    "large_list": list(range(101)),
                    "large_text": "x" * 50_001,
                },
            ),
        }
    }

    with pytest.raises(BatchReferenceError, match="list exceeds maximum"):
        resolver.resolve(
            {
                "value": {
                    "$ref": "source",
                    "path": ["result", "large_list"],
                }
            },
            completed,
        )
    resolved, count = resolver.resolve(
        {
            "value": {
                "$ref": "source",
                "path": ["result", "large_list"],
                "take": 100,
            }
        },
        completed,
    )
    assert count == 1
    assert resolved["value"] == list(range(100))

    with pytest.raises(BatchReferenceError, match="serialized size"):
        resolver.resolve(
            {
                "value": {
                    "$ref": "source",
                    "path": ["result", "large_text"],
                }
            },
            completed,
        )


def test_batch_reference_schema_and_error_code_are_public() -> None:
    definition = next(item for item in TOOL_DEFINITIONS if item["name"] == "wb_batch")
    operation_schema = definition["inputSchema"]["properties"]["operations"]["items"]
    description = operation_schema["properties"]["arguments"]["description"]

    assert "$ref" in description
    assert "select" in description
    assert "take" in description
    assert ErrorCode.BATCH_REFERENCE_ERROR.value == "BATCH_REFERENCE_ERROR"


def test_batch_reference_count_limit_is_enforced_before_execution() -> None:
    resolver = BatchReferenceResolver()
    base_reference = {"$ref": "source", "path": ["result", "value"]}
    arguments = {"values": [dict(base_reference) for _ in range(20)]}

    assert resolver.validate_operation(
        "consumer",
        arguments,
        ["source"],
        {"source", "consumer"},
    ) == 20
    arguments["values"].append(dict(base_reference))
    with pytest.raises(ValueError, match="references exceed maximum"):
        resolver.validate_operation(
            "consumer",
            arguments,
            ["source"],
            {"source", "consumer"},
        )


def test_batch_reference_aggregate_argument_size_is_bounded() -> None:
    resolver = BatchReferenceResolver()
    completed = {
        "left": {
            "status": "succeeded",
            "response": _ok_response(
                "req_aggregate_left",
                "wb_get_capabilities",
                {"value": "a" * 49_990},
            ),
        },
        "right": {
            "status": "succeeded",
            "response": _ok_response(
                "req_aggregate_right",
                "wb_get_system_info",
                {"value": "b" * 49_990},
            ),
        },
    }

    with pytest.raises(BatchReferenceError, match="resolved arguments exceed"):
        resolver.resolve(
            {
                "left": {"$ref": "left", "path": ["result", "value"]},
                "right": {"$ref": "right", "path": ["result", "value"]},
            },
            completed,
        )


def test_batch_reference_values_are_deep_copied_before_dispatch() -> None:
    source_result = {"items": [{"path": "original.txt"}]}

    def dispatch(request_id: str, tool: str, arguments: dict) -> dict:
        if tool == "wb_get_capabilities":
            return _ok_response(request_id, tool, source_result)
        arguments["items"][0]["path"] = "mutated.txt"
        return _ok_response(request_id, tool, arguments)

    executor = BatchExecutor(
        dispatch=dispatch,
        allowed_tools={"wb_get_capabilities", "wb_get_system_info"},
        max_parallel=2,
        max_output_chars=50_000,
    )
    result = executor.execute(
        "req_reference_copy",
        {
            "return_mode": "full",
            "operations": [
                {"id": "source", "tool": "wb_get_capabilities"},
                {
                    "id": "consumer",
                    "tool": "wb_get_system_info",
                    "depends_on": ["source"],
                    "arguments": {
                        "items": {
                            "$ref": "source",
                            "path": ["result", "items"],
                        }
                    },
                },
            ],
        },
    )

    source_response = result["operations"][0]["response"]
    assert source_response["result"]["items"][0]["path"] == "original.txt"
    assert source_result["items"][0]["path"] == "original.txt"
