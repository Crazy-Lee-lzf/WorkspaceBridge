import sys

from workspace_bridge.server import TOOL_NAMES, WorkspaceBridgeServer, create_server
from workspace_bridge.transactions import FileTransactionError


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
            "wb_run_workflow",
            "wb_project_context",
        ],
    }
    assert result["workflows"] == [
        "project-preflight",
        "verify-changes",
        "git-preflight",
    ]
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


def test_wait_job_is_exposed_dispatched_and_excluded_from_batch(config) -> None:
    server = WorkspaceBridgeServer(config)
    started = server.dispatch(
        "req_start_wait",
        "wb_start_job",
        {
            "root": "workspace",
            "command": {
                "executable": sys.executable,
                "args": ["-c", "print('wait-server-ok')"],
            },
            "timeout_sec": 5,
        },
    )
    assert started["ok"] is True
    job_id = started["result"]["job_id"]

    waited = server.dispatch(
        "req_wait",
        "wb_wait_job",
        {
            "job_id": job_id,
            "timeout_sec": 5,
            "return_mode": "tail",
            "tail_chars": 100,
        },
    )
    batched = server.dispatch(
        "req_batch_wait",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "wait",
                    "tool": "wb_wait_job",
                    "arguments": {"job_id": job_id, "timeout_sec": 1},
                }
            ]
        },
    )

    assert "wb_wait_job" in TOOL_NAMES
    assert waited["ok"] is True
    assert waited["result"]["status"] == "succeeded"
    assert waited["result"]["wait_timed_out"] is False
    assert "wait-server-ok" in waited["result"]["logs"]["stdout"]
    assert batched["ok"] is False
    assert "unknown batch tool" in batched["errors"][0]["message"]
    assert server._capabilities()["limits"]["max_wait_job_sec"] == config.execution.max_timeout_sec


def test_workflow_is_exposed_and_excluded_from_batch(config) -> None:
    server = WorkspaceBridgeServer(config)
    batched = server.dispatch(
        "req_batch_workflow",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "workflow",
                    "tool": "wb_run_workflow",
                    "arguments": {"workflow": "project-preflight"},
                }
            ]
        },
    )

    assert "wb_run_workflow" in TOOL_NAMES
    assert batched["ok"] is False
    assert "unknown batch tool" in batched["errors"][0]["message"]


def test_project_context_is_exposed_dispatched_and_batch_safe(config, workspace_dir) -> None:
    (workspace_dir / "README.md").write_text("context\n", encoding="utf-8")
    (workspace_dir / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    server = WorkspaceBridgeServer(config)

    response = server.dispatch(
        "req_project_context",
        "wb_project_context",
        {
            "root": "workspace",
            "return_mode": "summary",
            "max_recent_files": 5,
            "max_structure_entries": 10,
        },
    )
    batched = server.dispatch(
        "req_project_context_batch",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "return_mode": "summary",
            "operations": [
                {
                    "id": "context",
                    "tool": "wb_project_context",
                    "arguments": {"root": "workspace"},
                }
            ],
        },
    )

    assert "wb_project_context" in TOOL_NAMES
    assert response["ok"] is True
    assert response["result"]["context_version"].startswith("ctx_")
    assert batched["ok"] is True
    assert batched["result"]["counts"]["succeeded"] == 1


def test_apply_changes_is_exposed_dispatched_and_excluded_from_batch(config, workspace_dir) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_apply_changes",
        "wb_apply_changes",
        {
            "root": "workspace",
            "changes": [
                {
                    "operation": "write",
                    "path": "transaction.txt",
                    "content": "transaction\n",
                }
            ],
        },
    )
    batched = server.dispatch(
        "req_apply_changes_batch",
        "wb_batch",
        {
            "operations": [
                {
                    "id": "transaction",
                    "tool": "wb_apply_changes",
                    "arguments": {
                        "root": "workspace",
                        "changes": [
                            {
                                "operation": "write",
                                "path": "nested.txt",
                                "content": "nested",
                            }
                        ],
                    },
                }
            ]
        },
    )

    assert "wb_apply_changes" in TOOL_NAMES
    assert response["ok"] is True
    assert response["result"]["status"] == "succeeded"
    assert (workspace_dir / "transaction.txt").read_text(encoding="utf-8") == "transaction\n"
    assert batched["ok"] is False
    assert "unknown batch tool" in batched["errors"][0]["message"]
    assert server._capabilities()["limits"]["max_apply_changes"] == 20


def test_apply_changes_transaction_failure_maps_stable_error(config, monkeypatch) -> None:
    server = WorkspaceBridgeServer(config)

    def fail(*args, **kwargs):
        raise FileTransactionError("Transaction txn_test failed and rollback succeeded")

    monkeypatch.setattr(server.transaction_tools, "apply_changes", fail)
    response = server.dispatch(
        "req_transaction_failure",
        "wb_apply_changes",
        {
            "root": "workspace",
            "changes": [
                {"operation": "write", "path": "target.txt", "content": "value"}
            ],
        },
    )

    assert response["ok"] is False
    assert response["errors"][0]["code"] == "TRANSACTION_FAILED"



def test_result_readers_are_exposed_dispatched_and_batch_safe(config) -> None:
    server = WorkspaceBridgeServer(config)
    created = server.result_store.create(
        "req_result_create", "test", {"value": "one\ntwo\nthree\n"}
    )
    assert created is not None
    result_ref = created["result_ref"]

    manifest = server.dispatch(
        "req_result_manifest", "wb_read_result", {"result_ref": result_ref}
    )
    ranged = server.dispatch(
        "req_result_range",
        "wb_read_result_range",
        {"result_ref": result_ref, "entry": "value", "start_line": 2, "end_line": 3},
    )
    batched = server.dispatch(
        "req_result_batch",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "return_mode": "full",
            "operations": [
                {
                    "id": "manifest",
                    "tool": "wb_read_result",
                    "arguments": {"result_ref": result_ref},
                },
                {
                    "id": "range",
                    "tool": "wb_read_result_range",
                    "arguments": {
                        "result_ref": result_ref,
                        "entry": "value",
                        "start_line": 1,
                        "end_line": 1,
                    },
                },
            ],
        },
    )

    assert "wb_read_result" in TOOL_NAMES
    assert "wb_read_result_range" in TOOL_NAMES
    assert manifest["ok"] is True
    assert ranged["result"]["content"] == "two\nthree\n"
    assert batched["ok"] is True
    assert batched["result"]["counts"]["succeeded"] == 2
    assert server._capabilities()["limits"]["max_result_mb"] == 100



def test_job_log_and_wait_summary_create_result_references(config) -> None:
    server = WorkspaceBridgeServer(config)
    started = server.dispatch(
        "req_job_ref_start",
        "wb_start_job",
        {
            "root": "workspace",
            "command": {
                "executable": sys.executable,
                "args": ["-c", "print('job-result-' * 400)"],
            },
            "timeout_sec": 10,
        },
    )
    job_id = started["result"]["job_id"]

    waited = server.dispatch(
        "req_job_ref_wait",
        "wb_wait_job",
        {"job_id": job_id, "timeout_sec": 10, "return_mode": "summary"},
    )
    waited_again = server.dispatch(
        "req_job_ref_wait_again",
        "wb_wait_job",
        {"job_id": job_id, "timeout_sec": 1, "return_mode": "summary"},
    )
    logs = server.dispatch(
        "req_job_ref_logs",
        "wb_read_job_log",
        {"job_id": job_id},
    )

    assert waited["ok"] is True
    assert waited_again["result"]["result_ref"] == waited["result"]["result_ref"]
    assert waited["result"]["result_ref"].startswith("res_")
    assert logs["ok"] is True
    assert logs["result"]["stdout_truncated"] is False
    assert logs["result"]["result_ref"] == waited["result"]["result_ref"]
    chunk = server.dispatch(
        "req_job_ref_read",
        "wb_read_result",
        {
            "result_ref": waited["result"]["result_ref"],
            "entry": "stdout",
            "max_chars": 50,
        },
    )
    assert chunk["ok"] is True
    assert chunk["result"]["content"].startswith("job-result-")


def test_storage_tools_are_exposed_dispatched_and_cleanup_is_excluded_from_batch(config) -> None:
    server = WorkspaceBridgeServer(config)

    status = server.dispatch("req_storage_status", "wb_get_storage_status", {})
    preview = server.dispatch(
        "req_storage_preview",
        "wb_cleanup_storage",
        {"categories": ["results"], "dry_run": True},
    )
    batched = server.dispatch(
        "req_storage_batch",
        "wb_batch",
        {
            "operations": [
                {"id": "cleanup", "tool": "wb_cleanup_storage", "arguments": {}}
            ]
        },
    )
    parallel_status = server.dispatch(
        "req_storage_parallel",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {
                    "id": "storage",
                    "tool": "wb_get_storage_status",
                    "arguments": {},
                }
            ],
        },
    )

    assert status["ok"] is True
    assert preview["ok"] is True
    assert preview["result"]["status"] == "previewed"
    assert batched["ok"] is False
    assert "unknown batch tool" in batched["errors"][0]["message"]
    assert parallel_status["ok"] is True
    assert parallel_status["result"]["counts"]["succeeded"] == 1
    assert "wb_get_storage_status" in TOOL_NAMES
    assert "wb_cleanup_storage" in TOOL_NAMES
    capabilities = server._capabilities()
    assert capabilities["limits"]["max_cleanup_items"] == 100
    assert capabilities["storage_retention"]["days"]["results"] == 1

def test_unified_task_tools_track_process_and_are_batch_safe(config) -> None:
    server = WorkspaceBridgeServer(config)
    process = server.dispatch(
        "req_task_process",
        "wb_run_process",
        {
            "executable": sys.executable,
            "args": ["-c", "print('unified-task')"],
            "root": "workspace",
            "return_mode": "summary",
        },
    )

    assert process["ok"] is True
    task_id = process["task_id"]
    assert process["result"]["task_id"] == task_id

    fetched = server.dispatch("req_get_task", "wb_get_task", {"task_id": task_id})
    listed = server.dispatch(
        "req_list_task",
        "wb_list_tasks",
        {"statuses": ["succeeded"], "task_types": ["process"], "limit": 10},
    )
    batched = server.dispatch(
        "req_task_batch",
        "wb_batch",
        {
            "mode": "parallel",
            "stop_on_error": False,
            "operations": [
                {"id": "get", "tool": "wb_get_task", "arguments": {"task_id": task_id}},
                {"id": "list", "tool": "wb_list_tasks", "arguments": {"limit": 10}},
            ],
        },
    )

    assert fetched["result"]["status"] == "succeeded"
    assert fetched["result"]["summary"]["exit_code"] == 0
    assert listed["result"]["matched"] >= 1
    assert batched["ok"] is True
    assert batched["result"]["counts"]["succeeded"] == 2
    assert "wb_get_task" in TOOL_NAMES
    assert "wb_list_tasks" in TOOL_NAMES


def test_unified_job_task_wait_cancel_and_compatibility(config) -> None:
    server = WorkspaceBridgeServer(config)
    started = server.dispatch(
        "req_task_job",
        "wb_start_job",
        {
            "command": {"executable": sys.executable, "args": ["-c", "print('job-task')"]},
            "root": "workspace",
            "timeout_sec": 10,
        },
    )
    assert started["ok"] is True
    task_id = started["task_id"]
    job_id = started["result"]["job_id"]

    waited = server.dispatch(
        "req_wait_task",
        "wb_wait_task",
        {"task_id": task_id, "timeout_sec": 10},
    )
    job_status = server.dispatch(
        "req_job_compat",
        "wb_get_job_status",
        {"job_id": job_id},
    )

    assert waited["ok"] is True
    assert waited["result"]["status"] == "succeeded"
    assert waited["result"]["source_id"] == job_id
    assert job_status["result"]["task_id"] == task_id

    long_job = server.dispatch(
        "req_task_cancel_job",
        "wb_start_job",
        {
            "command": {
                "executable": sys.executable,
                "args": ["-c", "import time; time.sleep(5)"],
            },
            "root": "workspace",
            "timeout_sec": 10,
        },
    )
    cancelled = server.dispatch(
        "req_cancel_task",
        "wb_cancel_task",
        {"task_id": long_job["task_id"]},
    )
    assert cancelled["ok"] is True
    assert cancelled["result"]["status"] == "cancelled"


def test_task_wait_and_cancel_are_excluded_from_batch_and_missing_task_has_code(config) -> None:
    server = WorkspaceBridgeServer(config)
    for tool in ("wb_wait_task", "wb_cancel_task"):
        response = server.dispatch(
            f"req_batch_{tool}",
            "wb_batch",
            {
                "operations": [
                    {"id": "task", "tool": tool, "arguments": {"task_id": "task_000000000000"}}
                ]
            },
        )
        assert response["ok"] is False
        assert "unknown batch tool" in response["errors"][0]["message"]

    missing = server.dispatch(
        "req_missing_task",
        "wb_get_task",
        {"task_id": "task_000000000000"},
    )
    assert missing["ok"] is False
    assert missing["errors"][0]["code"] == "TASK_NOT_FOUND"

def test_start_job_respects_process_and_shell_policies(config) -> None:
    config.roots[0].allow_process = False
    server = WorkspaceBridgeServer(config)
    process = server.dispatch(
        "req_job_process_denied",
        "wb_start_job",
        {
            "root": "workspace",
            "command": {
                "executable": sys.executable,
                "args": ["-c", "print('must-not-run')"],
            },
        },
    )
    assert process["ok"] is False
    assert process["errors"][0]["code"] == "PATH_NOT_ALLOWED"

    config.roots[0].allow_process = True
    config.policy.shell_enabled = False
    server = WorkspaceBridgeServer(config)
    globally_disabled = server.dispatch(
        "req_job_shell_disabled",
        "wb_start_job",
        {"root": "workspace", "command": "echo must-not-run"},
    )
    assert globally_disabled["ok"] is False
    assert globally_disabled["errors"][0]["code"] == "PATH_NOT_ALLOWED"

    config.policy.shell_enabled = True
    config.roots[0].allow_shell = False
    server = WorkspaceBridgeServer(config)
    root_disabled = server.dispatch(
        "req_job_root_shell_denied",
        "wb_start_job",
        {"root": "workspace", "command": "echo must-not-run"},
    )
    assert root_disabled["ok"] is False
    assert root_disabled["errors"][0]["code"] == "PATH_NOT_ALLOWED"
