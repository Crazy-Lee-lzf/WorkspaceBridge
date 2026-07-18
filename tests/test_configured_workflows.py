from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from workspace_bridge.batch import BatchExecutor
from workspace_bridge.server import TOOL_DEFINITIONS, WorkspaceBridgeServer


def _write_definition(config, filename: str, definition: dict | str) -> Path:
    directory = Path(config.workflows.directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    if isinstance(definition, str):
        path.write_text(definition, encoding="utf-8")
    else:
        path.write_text(
            json.dumps(definition, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    os.utime(path, None)
    return path


def _read_workflow_definition(name: str = "find-and-read") -> dict:
    return {
        "name": name,
        "description": "Find text files and read their contents.",
        "version": "1",
        "inputs": {
            "root": {
                "type": "string",
                "required": True,
                "enum": ["workspace"],
                "max_length": 64,
            },
            "pattern": {
                "type": "string",
                "default": "*.txt",
                "max_length": 100,
            },
            "max_results": {
                "type": "integer",
                "default": 10,
                "minimum": 1,
                "maximum": 10,
            },
        },
        "allowed_tools": ["wb_find_files", "wb_read_files"],
        "mode": "sequential",
        "stop_on_error": True,
        "return_mode": "summary",
        "operations": [
            {
                "id": "find",
                "tool": "wb_find_files",
                "arguments": {
                    "root": {"$input": "root"},
                    "pattern": {"$input": "pattern"},
                    "max_results": {"$input": "max_results"},
                },
            },
            {
                "id": "read",
                "tool": "wb_read_files",
                "depends_on": ["find"],
                "arguments": {
                    "root": {"$input": "root"},
                    "paths": {
                        "$ref": "find",
                        "path": ["result", "results"],
                        "take": 10,
                        "select": ["path"],
                    },
                },
            },
        ],
    }


def _single_read_definition(name: str = "read-one") -> dict:
    return {
        "name": name,
        "description": "Read one input-selected file.",
        "version": "1",
        "inputs": {
            "root": {
                "type": "string",
                "required": True,
                "enum": ["workspace"],
                "max_length": 64,
            },
            "path": {
                "type": "string",
                "required": True,
                "min_length": 1,
                "max_length": 20,
            },
        },
        "allowed_tools": ["wb_read_file"],
        "operations": [
            {
                "id": "read",
                "tool": "wb_read_file",
                "arguments": {
                    "root": {"$input": "root"},
                    "path": {"$input": "path"},
                },
            }
        ],
    }


def _operation_map(response: dict) -> dict[str, dict]:
    return {item["id"]: item for item in response["result"]["steps"]}


def test_configured_workflow_lists_runs_and_persists_task_summary(
    config, workspace_dir: Path
) -> None:
    (workspace_dir / "a.txt").write_text("alpha", encoding="utf-8")
    (workspace_dir / "b.txt").write_text("beta", encoding="utf-8")
    _write_definition(config, "find-and-read.json", _read_workflow_definition())
    server = WorkspaceBridgeServer(config)

    listed = server.dispatch("req_list_workflows", "wb_list_workflows", {})
    assert listed["ok"] is True
    assert listed["result"]["counts"] == {
        "built_in": 3,
        "configured": 1,
        "configured_enabled": 1,
        "configured_disabled": 0,
        "invalid": 0,
    }
    configured = listed["result"]["configured"][0]
    assert configured["name"] == "find-and-read"
    assert configured["operation_count"] == 2
    assert configured["input_count"] == 3
    assert configured["allowed_tool_count"] == 2
    assert configured["risk_level"] == "low"
    assert "inputs" not in configured

    detailed = server.dispatch(
        "req_list_workflow_details",
        "wb_list_workflows",
        {
            "workflow": "find-and-read",
            "include_details": True,
            "include_invalid": False,
        },
    )
    detail = detailed["result"]["configured"][0]
    assert detail["input_references"] == ["max_results", "pattern", "root"]
    assert set(detail["inputs"]) == {"root", "pattern", "max_results"}
    assert detail["allowed_tools"] == ["wb_find_files", "wb_read_files"]

    response = server.dispatch(
        "req_run_configured",
        "wb_run_workflow",
        {"workflow": "find-and-read", "inputs": {"root": "workspace"}},
    )
    assert response["ok"] is True
    result = response["result"]
    assert result["status"] == "passed"
    assert result["workflow_kind"] == "configured"
    assert result["workflow_version"] == "1"
    assert result["return_mode_applied"] == "summary"
    assert result["counts"] == {
        "total": 2,
        "succeeded": 2,
        "failed": 0,
        "skipped": 0,
    }
    assert result["summary"]["inputs"] == {
        "declared": 3,
        "provided": ["root"],
        "defaulted": ["max_results", "pattern"],
    }
    operations = _operation_map(response)
    assert operations["find"]["status"] == "succeeded"
    assert operations["read"]["status"] == "succeeded"
    assert operations["read"]["references_resolved"] == 1

    task = server.dispatch(
        "req_get_configured_task",
        "wb_get_task",
        {"task_id": response["task_id"]},
    )
    assert task["ok"] is True
    task_result = task["result"]
    assert task_result["status"] == "succeeded"
    assert task_result["source_id"] == result["workflow_id"]
    assert task_result["summary"]["workflow_kind"] == "configured"
    assert task_result["summary"]["workflow_version"] == "1"
    assert task_result["summary"]["definition_hash"] == result["definition_hash"]
    assert task_result["summary"]["batch_id"] == result["batch_id"]


def test_configured_workflows_hot_reload_and_isolate_invalid_files(config) -> None:
    definition = _single_read_definition("hot-reload")
    definition["enabled"] = True
    path = _write_definition(config, "hot-reload.json", definition)
    _write_definition(config, "broken.json", "{not valid JSON")
    server = WorkspaceBridgeServer(config)

    first = server.dispatch("req_hot_reload_first", "wb_list_workflows", {})
    assert first["ok"] is True
    assert first["result"]["counts"]["configured"] == 1
    assert first["result"]["counts"]["invalid"] == 1
    assert first["result"]["configured"][0]["version"] == "1"
    hidden_invalid = server.dispatch(
        "req_hot_reload_without_invalid",
        "wb_list_workflows",
        {"include_invalid": False},
    )
    assert hidden_invalid["result"]["invalid"] == []
    assert hidden_invalid["result"]["counts"]["invalid"] == 1
    first_revision = first["result"]["revision"]

    time.sleep(0.01)
    definition["version"] = "2"
    _write_definition(config, "hot-reload.json", definition)
    second = server.dispatch("req_hot_reload_second", "wb_list_workflows", {})
    assert second["result"]["configured"][0]["version"] == "2"
    assert second["result"]["revision"] != first_revision

    path.unlink()
    third = server.dispatch("req_hot_reload_third", "wb_list_workflows", {})
    assert third["result"]["counts"]["configured"] == 0
    assert third["result"]["counts"]["invalid"] == 1


def test_disabled_builtin_collision_and_duplicate_names_are_reported(config) -> None:
    disabled = _single_read_definition("disabled-one")
    disabled["enabled"] = False
    _write_definition(config, "disabled.json", disabled)

    collision = _single_read_definition("project-preflight")
    _write_definition(config, "collision.json", collision)

    duplicate_a = _single_read_definition("duplicate-name")
    duplicate_b = _single_read_definition("duplicate-name")
    duplicate_b["version"] = "2"
    _write_definition(config, "duplicate-a.json", duplicate_a)
    _write_definition(config, "duplicate-b.json", duplicate_b)

    server = WorkspaceBridgeServer(config)
    listed = server.dispatch("req_list_invalid_workflows", "wb_list_workflows", {})
    assert listed["ok"] is True
    assert listed["result"]["counts"] == {
        "built_in": 3,
        "configured": 1,
        "configured_enabled": 0,
        "configured_disabled": 1,
        "invalid": 3,
    }
    assert listed["result"]["configured"][0]["name"] == "disabled-one"
    errors = "\n".join(item["error"] for item in listed["result"]["invalid"])
    assert "collides with built-in" in errors
    assert "duplicate configured workflow name" in errors

    disabled_response = server.dispatch(
        "req_run_disabled",
        "wb_run_workflow",
        {
            "workflow": "disabled-one",
            "inputs": {"root": "workspace", "path": "file.txt"},
        },
    )
    assert disabled_response["ok"] is False
    assert disabled_response["errors"][0]["code"] == "INVALID_PARAMS"


def test_configured_workflow_input_validation(config, workspace_dir: Path) -> None:
    (workspace_dir / "ok.txt").write_text("ok", encoding="utf-8")
    _write_definition(config, "read-one.json", _single_read_definition())
    server = WorkspaceBridgeServer(config)

    invalid_cases = [
        ({"path": "ok.txt"}, "missing required workflow input"),
        ({"root": "workspace", "path": "ok.txt", "extra": 1}, "unknown workflow inputs"),
        ({"root": "other", "path": "ok.txt"}, "enum values"),
        ({"root": "workspace", "path": 1}, "must be a string"),
        ({"root": "workspace", "path": "x" * 21}, "length must be between"),
    ]
    for index, (inputs, message) in enumerate(invalid_cases):
        response = server.dispatch(
            f"req_invalid_input_{index}",
            "wb_run_workflow",
            {"workflow": "read-one", "inputs": inputs},
        )
        assert response["ok"] is False
        assert response["errors"][0]["code"] == "INVALID_PARAMS"
        assert message in response["errors"][0]["message"]

    config.workflows.max_input_chars = 20
    oversized = server.dispatch(
        "req_oversized_inputs",
        "wb_run_workflow",
        {
            "workflow": "read-one",
            "inputs": {"root": "workspace", "path": "ok.txt"},
        },
    )
    assert oversized["ok"] is False
    assert "too many serialized characters" in oversized["errors"][0]["message"]


def test_invalid_definition_boundaries_are_reported_without_disabling_valid_peer(config) -> None:
    _write_definition(config, "valid.json", _single_read_definition("valid-peer"))

    cases = {
        "async.json": {
            "name": "async-job",
            "inputs": {},
            "allowed_tools": ["wb_start_job"],
            "operations": [
                {
                    "id": "job",
                    "tool": "wb_start_job",
                    "arguments": {"command": "echo test"},
                }
            ],
        },
        "undeclared.json": {
            "name": "undeclared-tool",
            "inputs": {},
            "allowed_tools": ["wb_get_capabilities"],
            "operations": [
                {"id": "system", "tool": "wb_get_system_info", "arguments": {}}
            ],
        },
        "unknown-input.json": {
            "name": "unknown-input",
            "inputs": {},
            "allowed_tools": ["wb_get_capabilities"],
            "operations": [
                {
                    "id": "capabilities",
                    "tool": "wb_get_capabilities",
                    "arguments": {"value": {"$input": "missing"}},
                }
            ],
        },
        "input-extra.json": {
            "name": "input-extra",
            "inputs": {
                "value": {"type": "string", "required": True}
            },
            "allowed_tools": ["wb_get_capabilities"],
            "operations": [
                {
                    "id": "capabilities",
                    "tool": "wb_get_capabilities",
                    "arguments": {
                        "value": {"$input": "value", "default": "bad"}
                    },
                }
            ],
        },
        "bad-bound.json": {
            "name": "bad-bound",
            "inputs": {
                "value": {
                    "type": "string",
                    "required": True,
                    "max_length": "large",
                }
            },
            "allowed_tools": ["wb_get_capabilities"],
            "operations": [
                {"id": "capabilities", "tool": "wb_get_capabilities", "arguments": {}}
            ],
        },
        "optional.json": {
            "name": "optional-without-default",
            "inputs": {"value": {"type": "string"}},
            "allowed_tools": ["wb_get_capabilities"],
            "operations": [
                {"id": "capabilities", "tool": "wb_get_capabilities", "arguments": {}}
            ],
        },
        "cycle.json": {
            "name": "cycle-definition",
            "inputs": {},
            "allowed_tools": ["wb_get_capabilities", "wb_get_system_info"],
            "operations": [
                {
                    "id": "a",
                    "tool": "wb_get_capabilities",
                    "depends_on": ["b"],
                },
                {
                    "id": "b",
                    "tool": "wb_get_system_info",
                    "depends_on": ["a"],
                },
            ],
        },
    }
    for filename, definition in cases.items():
        _write_definition(config, filename, definition)
    _write_definition(
        config,
        "nonfinite.json",
        '{"name":"nonfinite","inputs":{},"allowed_tools":["wb_get_capabilities"],"operations":[{"id":"capabilities","tool":"wb_get_capabilities","arguments":{"value":NaN}}]}',
    )
    _write_definition(
        config,
        "duplicate-key.json",
        '{"name":"duplicate-key","name":"duplicate-key-2","inputs":{},"allowed_tools":["wb_get_capabilities"],"operations":[{"id":"capabilities","tool":"wb_get_capabilities","arguments":{}}]}',
    )
    _write_definition(
        config,
        "long-invalid-name.json",
        {
            "name": "x" * 5000,
            "inputs": {},
            "allowed_tools": ["wb_get_capabilities"],
            "operations": [
                {"id": "capabilities", "tool": "wb_get_capabilities", "arguments": {}}
            ],
        },
    )

    server = WorkspaceBridgeServer(config)
    listed = server.dispatch("req_invalid_boundaries", "wb_list_workflows", {})
    assert listed["ok"] is True
    assert [item["name"] for item in listed["result"]["configured"]] == ["valid-peer"]
    assert listed["result"]["counts"]["invalid"] == len(cases) + 3
    errors = "\n".join(item["error"] for item in listed["result"]["invalid"])
    long_name_record = next(
        item
        for item in listed["result"]["invalid"]
        if item["file"] == "long-invalid-name.json"
    )
    assert long_name_record["name"] is None
    assert len(long_name_record["error"]) <= 1000

    for expected in (
        "cannot use asynchronous tools",
        "not declared in allowed_tools",
        "unknown workflow input placeholder",
        "$input placeholder cannot contain other fields",
        "string lengths must be integers",
        "must be required or define a default",
        "dependency cycle detected",
        "non-finite JSON constant is not allowed",
        "duplicate JSON object key is not allowed",
    ):
        assert expected in errors


def test_configured_workflow_runs_explicit_compensation(config, workspace_dir: Path) -> None:
    definition = {
        "name": "compensated-write",
        "description": "Create a file, fail verification, then move it as compensation.",
        "version": "1",
        "inputs": {
            "root": {
                "type": "string",
                "required": True,
                "enum": ["workspace"],
            }
        },
        "allowed_tools": [
            "wb_write_file",
            "wb_read_file",
            "wb_move_path",
            "wb_get_capabilities",
        ],
        "mode": "sequential",
        "stop_on_error": False,
        "return_mode": "summary",
        "operations": [
            {
                "id": "create",
                "tool": "wb_write_file",
                "arguments": {
                    "root": {"$input": "root"},
                    "path": "created.txt",
                    "content": "created",
                },
            },
            {
                "id": "verify",
                "tool": "wb_read_file",
                "depends_on": ["create"],
                "arguments": {
                    "root": {"$input": "root"},
                    "path": "missing.txt",
                },
                "on_failure": "compensate",
                "compensation": {
                    "tool": "wb_move_path",
                    "arguments": {
                        "root": {"$input": "root"},
                        "source": "created.txt",
                        "destination": "rolled-back.txt",
                    },
                    "after": "continue",
                },
            },
            {"id": "independent", "tool": "wb_get_capabilities", "arguments": {}},
        ],
    }
    _write_definition(config, "compensated-write.json", definition)
    server = WorkspaceBridgeServer(config)

    response = server.dispatch(
        "req_configured_compensation",
        "wb_run_workflow",
        {
            "workflow": "compensated-write",
            "inputs": {"root": "workspace"},
            "return_mode": "tail",
        },
    )
    assert response["ok"] is True
    result = response["result"]
    assert result["status"] == "partial"
    assert result["return_mode"] == "tail"
    assert result["return_mode_applied"] == "summary"
    assert result["summary"]["compensations"] == {
        "attempted": 1,
        "succeeded": 1,
        "failed": 0,
    }
    operations = _operation_map(response)
    assert operations["verify"]["status"] == "failed"
    assert operations["verify"]["compensated"] is True
    assert operations["verify"]["compensation"]["status"] == "succeeded"
    assert operations["independent"]["status"] == "succeeded"
    assert not (workspace_dir / "created.txt").exists()
    assert (workspace_dir / "rolled-back.txt").read_text(encoding="utf-8") == "created"


def test_workflow_tool_schema_and_parallel_batch_listing(config) -> None:
    _write_definition(config, "simple.json", {
        "name": "simple-list",
        "inputs": {},
        "allowed_tools": ["wb_get_capabilities"],
        "mode": "parallel",
        "stop_on_error": False,
        "operations": [
            {"id": "capabilities", "tool": "wb_get_capabilities", "arguments": {}}
        ],
    })
    server = WorkspaceBridgeServer(config)

    assert len(TOOL_DEFINITIONS) == 49
    workflow_tool = next(item for item in TOOL_DEFINITIONS if item["name"] == "wb_run_workflow")
    assert "enum" not in workflow_tool["inputSchema"]["properties"]["workflow"]
    assert "inputs" in workflow_tool["inputSchema"]["properties"]
    assert "wb_list_workflows" in BatchExecutor.PARALLEL_SAFE_TOOLS

    batch = server.dispatch(
        "req_parallel_list_workflows",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {"id": "workflows", "tool": "wb_list_workflows", "arguments": {}},
                {"id": "capabilities", "tool": "wb_get_capabilities", "arguments": {}},
            ],
        },
    )
    assert batch["ok"] is True
    assert batch["result"]["counts"]["succeeded"] == 2

    capabilities = server.dispatch("req_configured_capabilities", "wb_get_capabilities", {})
    assert "simple-list" in capabilities["result"]["workflows"]
    assert capabilities["result"]["workflow_catalog"]["configured"] == 1


def test_configured_workflows_can_be_globally_disabled(config) -> None:
    config.workflows.enabled = False
    _write_definition(config, "disabled-globally.json", _single_read_definition("global-off"))
    server = WorkspaceBridgeServer(config)

    listed = server.dispatch("req_global_off_list", "wb_list_workflows", {})
    assert listed["ok"] is True
    assert listed["result"]["configured_enabled"] is False
    assert listed["result"]["counts"]["configured"] == 0

    response = server.dispatch(
        "req_global_off_run",
        "wb_run_workflow",
        {
            "workflow": "global-off",
            "inputs": {"root": "workspace", "path": "anything.txt"},
        },
    )
    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"


def test_definition_file_size_and_count_limits_are_bounded(config) -> None:
    config.workflows.max_file_kb = 1
    _write_definition(config, "large.json", "{" + " " * 2048 + "}")
    server = WorkspaceBridgeServer(config)
    listed = server.dispatch("req_large_definition", "wb_list_workflows", {})
    assert listed["result"]["counts"]["invalid"] == 1
    assert "exceeds limit" in listed["result"]["invalid"][0]["error"]

    config.workflows.max_file_kb = 256
    config.workflows.max_definitions = 1
    Path(config.workflows.directory, "large.json").unlink()
    _write_definition(config, "one.json", _single_read_definition("one"))
    _write_definition(config, "two.json", _single_read_definition("two"))
    second_server = WorkspaceBridgeServer(config)
    count_limited = second_server.dispatch("req_count_limit", "wb_list_workflows", {})
    assert count_limited["result"]["counts"]["configured"] == 0
    assert count_limited["result"]["counts"]["invalid"] == 1
    assert "file count exceeds limit" in count_limited["result"]["invalid"][0]["error"]


def test_configured_workflow_rejects_builtin_only_top_level_parameters(config) -> None:
    _write_definition(config, "read-one.json", _single_read_definition())
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_configured_extra_top_level",
        "wb_run_workflow",
        {
            "workflow": "read-one",
            "root": "workspace",
            "inputs": {"root": "workspace", "path": "file.txt"},
        },
    )
    assert response["ok"] is False
    assert "only accept workflow, inputs, and return_mode" in response["errors"][0]["message"]


def test_configured_workflow_directory_cannot_be_inside_writable_root(
    config, workspace_dir: Path
) -> None:
    config.workflows.directory = str(workspace_dir / "workflow-definitions")
    with pytest.raises(ValueError, match="must not be inside a read-write root"):
        WorkspaceBridgeServer(config)


def test_configured_workflow_top_level_audit_redacts_input_values(
    config, workspace_dir: Path
) -> None:
    (workspace_dir / "audit.txt").write_text("audit", encoding="utf-8")
    _write_definition(config, "audit-read.json", _single_read_definition("audit-read"))
    server = WorkspaceBridgeServer(config)

    response = server.dispatch(
        "req_configured_audit_redaction",
        "wb_run_workflow",
        {
            "workflow": "audit-read",
            "inputs": {"root": "workspace", "path": "audit.txt"},
        },
    )
    assert response["ok"] is True

    with sqlite3.connect(config.state.database) as connection:
        row = connection.execute(
            "SELECT params FROM requests WHERE request_id = ? ORDER BY id DESC LIMIT 1",
            ("req_configured_audit_redaction",),
        ).fetchone()
    assert row is not None
    audit_params = json.loads(row[0])
    assert audit_params["inputs"] == {
        "count": 2,
        "names": ["path", "root"],
        "values_redacted": True,
    }
    assert "audit.txt" not in row[0]

def test_workflow_directory_error_is_reported_without_crashing_service(
    config, tmp_path: Path
) -> None:
    directory_file = tmp_path / "workflow-directory-file"
    directory_file.write_text("not a directory", encoding="utf-8")
    config.workflows.directory = str(directory_file)
    server = WorkspaceBridgeServer(config)

    listed = server.dispatch("req_workflow_directory_error", "wb_list_workflows", {})
    assert listed["ok"] is True
    assert listed["result"]["counts"]["configured"] == 0
    assert listed["result"]["counts"]["invalid"] == 1
    assert "directory is unreadable" in listed["result"]["invalid"][0]["error"]


def test_builtin_workflow_rejects_configured_inputs(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_builtin_inputs",
        "wb_run_workflow",
        {
            "workflow": "project-preflight",
            "root": "workspace",
            "inputs": {"root": "workspace"},
        },
    )
    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"
    assert "built-in workflows do not accept inputs" in response["errors"][0]["message"]


def test_workflow_catalog_details_require_filter_and_lists_are_bounded(config) -> None:
    _write_definition(config, "one.json", _single_read_definition("catalog-one"))
    _write_definition(config, "two.json", _single_read_definition("catalog-two"))
    server = WorkspaceBridgeServer(config)

    invalid = server.dispatch(
        "req_catalog_unfiltered_details",
        "wb_list_workflows",
        {"include_details": True},
    )
    assert invalid["ok"] is False
    assert invalid["errors"][0]["code"] == "INVALID_PARAMS"

    limited = server.dispatch(
        "req_catalog_limited",
        "wb_list_workflows",
        {"limit": 1, "include_invalid": False},
    )
    assert limited["ok"] is True
    assert limited["result"]["counts"]["configured"] == 2
    assert limited["result"]["returned"]["configured"] == 1
    assert limited["result"]["truncated"] is True
    assert limited["result"]["filters"]["limit"] == 1

def test_stop_job_configured_workflow_is_classified_high_risk(config) -> None:
    _write_definition(
        config,
        "stop-job.json",
        {
            "name": "stop-job-risk",
            "inputs": {},
            "allowed_tools": ["wb_stop_job"],
            "operations": [
                {
                    "id": "stop",
                    "tool": "wb_stop_job",
                    "arguments": {"job_id": "job_example"},
                }
            ],
        },
    )
    server = WorkspaceBridgeServer(config)
    listed = server.dispatch(
        "req_stop_job_risk",
        "wb_list_workflows",
        {"workflow": "stop-job-risk", "include_details": True},
    )
    assert listed["ok"] is True
    assert listed["result"]["configured"][0]["risk_level"] == "high"

def test_invalid_definition_claiming_valid_name_invalidates_both(config) -> None:
    valid = _single_read_definition("claimed-name")
    _write_definition(config, "claimed-a-valid.json", valid)
    invalid = _single_read_definition("claimed-name")
    invalid["allowed_tools"] = []
    _write_definition(config, "claimed-z-invalid.json", invalid)
    server = WorkspaceBridgeServer(config)

    listed = server.dispatch(
        "req_claimed_name",
        "wb_list_workflows",
        {"workflow": "claimed-name", "include_invalid": True},
    )
    assert listed["ok"] is True
    assert listed["result"]["counts"]["configured"] == 0
    assert listed["result"]["counts"]["invalid"] == 2
    errors = "\n".join(item["error"] for item in listed["result"]["invalid"])
    assert "allowed_tools must be a non-empty array" in errors
    assert "is claimed by both" in errors

    run = server.dispatch(
        "req_claimed_name_run",
        "wb_run_workflow",
        {
            "workflow": "claimed-name",
            "inputs": {"root": "workspace", "path": "anything.txt"},
        },
    )
    assert run["ok"] is False
    assert run["errors"][0]["code"] == "INVALID_PARAMS"


def test_configured_workflow_propagates_batch_output_downgrade(config) -> None:
    config.execution.max_stdout_chars = 1000
    _write_definition(
        config,
        "large-output.json",
        {
            "name": "large-output",
            "inputs": {},
            "allowed_tools": ["wb_get_capabilities", "wb_get_system_info"],
            "mode": "sequential",
            "stop_on_error": False,
            "return_mode": "full",
            "operations": [
                {"id": "capabilities", "tool": "wb_get_capabilities", "arguments": {}},
                {"id": "system", "tool": "wb_get_system_info", "arguments": {}},
            ],
        },
    )
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_large_configured_output",
        "wb_run_workflow",
        {"workflow": "large-output", "inputs": {}, "return_mode": "full"},
    )
    assert response["ok"] is True
    assert response["result"]["truncated"] is True
    assert response["result"]["return_mode"] == "full"
    assert response["result"]["return_mode_applied"] == "summary"
    assert response["result"]["summary"]["truncated"] is True

    task = server.dispatch(
        "req_large_configured_task",
        "wb_get_task",
        {"task_id": response["task_id"]},
    )
    assert task["result"]["summary"]["truncated"] is True
    assert task["result"]["summary"]["return_mode_applied"] == "summary"
