from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from workspace_bridge.jobs import JobManager
from workspace_bridge.tasks import TaskManager


def _managers(config) -> tuple[JobManager, TaskManager]:
    jobs = JobManager(config.state.job_dir, max_timeout=20)
    tasks = TaskManager(config.state.task_dir, jobs, max_timeout=20)
    return jobs, tasks


def test_completed_task_persists_across_manager_reload(config) -> None:
    jobs, tasks = _managers(config)
    task_id = tasks.create("process", "wb_run_process", "req_process")

    completed = tasks.complete_from_result(
        task_id,
        "wb_run_process",
        {
            "exit_code": 0,
            "timed_out": False,
            "duration_ms": 12,
            "stdout_chars": 3,
            "stderr_chars": 0,
            "result_ref": "res_0123456789abcdef",
        },
    )

    assert completed["status"] == "succeeded"
    assert completed["phase"] == "completed"
    assert completed["terminal"] is True
    assert completed["result_ref"] == "res_0123456789abcdef"

    reloaded = TaskManager(config.state.task_dir, jobs, max_timeout=20)
    restored = reloaded.get_task(task_id)
    assert restored["status"] == "succeeded"
    assert restored["summary"]["exit_code"] == 0


def test_active_foreground_task_becomes_interrupted_after_reload(config) -> None:
    jobs, tasks = _managers(config)
    task_id = tasks.create("workflow", "wb_run_workflow", "req_workflow")

    reloaded = TaskManager(config.state.task_dir, jobs, max_timeout=20)
    restored = reloaded.get_task(task_id)

    assert restored["status"] == "interrupted"
    assert restored["phase"] == "interrupted"
    assert restored["terminal"] is True
    assert "restarted" in restored["error"]["message"]


def test_job_task_wait_and_cancel_share_one_unified_record(config, tmp_path: Path) -> None:
    jobs, tasks = _managers(config)
    task_id = tasks.create(
        "job",
        "wb_start_job",
        "req_job",
        status="queued",
        phase="queued",
        cancel_supported=True,
    )
    job_id = jobs.start_job(
        [sys.executable, "-c", "print('task-ok')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
        task_id=task_id,
    )
    tasks.bind_source(task_id, job_id)
    jobs.set_task_id(job_id, task_id)

    waited = tasks.wait_task(task_id, timeout_sec=10)

    assert waited["status"] == "succeeded"
    assert waited["source_id"] == job_id
    assert waited["summary"]["job_id"] == job_id
    assert waited["wait_timed_out"] is False
    assert jobs.get_status(job_id).task_id == task_id

    cancel_task = tasks.create(
        "job",
        "wb_start_job",
        "req_cancel",
        status="queued",
        phase="queued",
        cancel_supported=True,
    )
    cancel_job = jobs.start_job(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
        task_id=cancel_task,
    )
    tasks.bind_source(cancel_task, cancel_job)
    jobs.set_task_id(cancel_job, cancel_task)
    deadline = time.time() + 5
    while tasks.get_task(cancel_task)["status"] == "queued" and time.time() < deadline:
        time.sleep(0.02)

    cancelled = tasks.cancel_task(cancel_task)
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancelled"] is True


def test_task_result_normalization_and_filters(config) -> None:
    _, tasks = _managers(config)
    workflow = tasks.create("workflow", "wb_run_workflow", "req_wf")
    batch = tasks.create("batch", "wb_batch", "req_batch")
    transaction = tasks.create("transaction", "wb_apply_changes", "req_tx")

    workflow_result = tasks.complete_from_result(
        workflow,
        "wb_run_workflow",
        {
            "workflow_id": "workflow_demo",
            "workflow": "verify-changes",
            "status": "partial",
            "summary": {"checks": {"total": 3, "passed": 2, "failed": 1, "skipped": 0}},
        },
    )
    batch_result = tasks.complete_from_result(
        batch,
        "wb_batch",
        {
            "batch_id": "batch_demo",
            "has_dependencies": True,
            "has_references": True,
            "references_resolved": 1,
            "has_failure_policies": True,
            "has_compensations": True,
            "compensations": {"attempted": 1, "succeeded": 1, "failed": 0},
            "counts": {
                "total": 2,
                "succeeded": 1,
                "failed": 0,
                "skipped": 0,
                "blocked": 1,
            },
        },
    )
    transaction_result = tasks.complete_from_result(
        transaction,
        "wb_apply_changes",
        {"transaction_id": "txn_demo", "status": "validated", "dry_run": True, "counts": {"total": 2}},
    )

    assert workflow_result["status"] == "partial"
    assert workflow_result["source_id"] == "workflow_demo"
    assert workflow_result["progress"] == {"completed": 3, "total": 3}
    assert batch_result["status"] == "partial"
    assert batch_result["source_id"] == "batch_demo"
    assert batch_result["summary"]["has_references"] is True
    assert batch_result["summary"]["references_resolved"] == 1
    assert batch_result["summary"]["has_failure_policies"] is True
    assert batch_result["summary"]["has_compensations"] is True
    assert batch_result["summary"]["compensations"] == {
        "attempted": 1,
        "succeeded": 1,
        "failed": 0,
    }
    assert transaction_result["status"] == "succeeded"
    assert transaction_result["source_id"] == "txn_demo"
    assert transaction_result["phase"] == "validated"

    listed = tasks.list_tasks(statuses=["partial"], task_types=["workflow", "batch"], limit=10)
    assert listed["matched"] == 2
    assert {item["task_id"] for item in listed["tasks"]} == {workflow, batch}

    with pytest.raises(ValueError, match="Unknown statuses"):
        tasks.list_tasks(statuses=["unknown"])
    with pytest.raises(ValueError, match="between 1 and"):
        tasks.list_tasks(limit=0)


def test_existing_job_is_reconciled_into_task_model(config, tmp_path: Path) -> None:
    jobs = JobManager(config.state.job_dir, max_timeout=20)
    job_id = jobs.start_job(
        [sys.executable, "-c", "print('recovered')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )
    assert jobs.wait_job(job_id, timeout_sec=10)

    tasks = TaskManager(config.state.task_dir, jobs, max_timeout=20)
    listed = tasks.list_tasks(task_types=["job"], limit=10)

    assert listed["matched"] == 1
    task = listed["tasks"][0]
    assert task["source_id"] == job_id
    assert task["status"] == "succeeded"
    assert jobs.get_status(job_id).task_id == task["task_id"]


def test_refresh_job_tasks_updates_completed_job_without_explicit_query(
    config, tmp_path: Path
) -> None:
    jobs, tasks = _managers(config)
    task_id = tasks.create(
        "job",
        "wb_start_job",
        "req_refresh",
        status="queued",
        phase="queued",
        cancel_supported=True,
    )
    job_id = jobs.start_job(
        [sys.executable, "-c", "print('refresh')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
        task_id=task_id,
    )
    tasks.bind_source(task_id, job_id)
    jobs.set_task_id(job_id, task_id)
    assert jobs.wait_job(job_id, timeout_sec=10)
    assert tasks.storage_records()[task_id]["status"] in {"queued", "running"}

    tasks.refresh_job_tasks()

    record = tasks.storage_records()[task_id]
    assert record["status"] == "succeeded"
    assert record["finished_at"] is not None
