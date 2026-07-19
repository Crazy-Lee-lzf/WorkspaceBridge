from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from workspace_bridge.audit import AuditLogger
from workspace_bridge.jobs import JobManager
from workspace_bridge.results import ResultStore
from workspace_bridge.storage import StorageManager
from workspace_bridge.tasks import TaskManager


def _old(path: Path, days: int = 3) -> None:
    timestamp = time.time() - days * 86400
    os.utime(path, (timestamp, timestamp))


def _manager(config) -> tuple[AuditLogger, JobManager, StorageManager]:
    audit = AuditLogger(config.state.database)
    jobs = JobManager(config.state.job_dir, max_timeout=20)
    return audit, jobs, StorageManager(config, audit, jobs)


def test_storage_status_reports_candidates_and_protects_active_state(config, tmp_path: Path) -> None:
    audit, jobs, storage = _manager(config)
    result_store = ResultStore(config, audit)
    created = result_store.create("req_result", "test", {"stdout": "value"})
    assert created is not None
    result_path = Path(config.state.result_dir) / created["result_ref"]
    manifest = json.loads((result_path / "manifest.json").read_text(encoding="utf-8"))
    manifest["created_at"] = time.time() - 3 * 86400
    (result_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    terminal_job = jobs.start_job(
        [sys.executable, "-c", "print('finished')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )
    assert jobs.wait_job(terminal_job, timeout_sec=10)
    jobs._jobs[terminal_job]["finished_at"] = time.time() - 3 * 86400
    jobs._save_job(jobs._jobs[terminal_job])

    active_job = jobs.start_job(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )
    active_record = jobs.storage_records()[active_job]
    active_record["result_ref"] = created["result_ref"]
    jobs._jobs[active_job]["result_ref"] = created["result_ref"]
    jobs._save_job(jobs._jobs[active_job])

    log_dir = Path(config.state.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    active_log = log_dir / "workspace-bridge.log"
    active_log.write_text("active", encoding="utf-8")
    _old(active_log)

    status = storage.get_status("req_status")

    assert status["categories"]["jobs"]["protected"] == 1
    assert status["categories"]["jobs"]["candidates"] == 1
    assert status["categories"]["results"]["protected"] == 1
    assert status["categories"]["logs"]["protected"] == 1
    assert status["totals"]["protected"] == 3
    assert jobs.stop_job(active_job) is True


def test_cleanup_defaults_to_dry_run_and_changes_nothing(config) -> None:
    _, _, storage = _manager(config)
    old_log = Path(config.state.log_dir) / "old.log"
    old_log.parent.mkdir(parents=True, exist_ok=True)
    old_log.write_text("old", encoding="utf-8")
    _old(old_log)

    result = storage.cleanup("req_preview", categories=["logs"])

    assert result["status"] == "previewed"
    assert result["selected_total"] == 1
    assert result["deleted_total"] == 0
    assert old_log.exists()


def test_cleanup_removes_old_state_and_updates_audit_records(config, tmp_path: Path) -> None:
    audit, jobs, storage = _manager(config)

    job_id = jobs.start_job(
        [sys.executable, "-c", "print('done')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )
    waited = jobs.wait_job(job_id, timeout_sec=10)
    assert waited and str(waited["status"]) == "JobStatus.SUCCEEDED"
    jobs._jobs[job_id]["finished_at"] = time.time() - 3 * 86400
    jobs._save_job(jobs._jobs[job_id])

    snapshots = Path(config.state.trash_dir) / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=True)
    snapshot = snapshots / "old.snapshot"
    snapshot.write_text("snapshot", encoding="utf-8")
    _old(snapshot)
    audit.log_file_change(
        "req_change", "workspace", "demo.txt", "write", snapshot_path=str(snapshot)
    )

    trash = Path(config.state.trash_dir) / "old-trash"
    trash.write_text("trash", encoding="utf-8")
    _old(trash)
    audit.log_deleted_item(
        "req_delete", str(tmp_path / "demo.txt"), str(trash), "workspace", "demo.txt"
    )

    old_log = Path(config.state.log_dir) / "old.log"
    old_log.parent.mkdir(parents=True, exist_ok=True)
    old_log.write_text("old", encoding="utf-8")
    _old(old_log)

    result = storage.cleanup(
        "req_cleanup",
        categories=["jobs", "snapshots", "trash", "logs"],
        dry_run=False,
    )

    assert result["status"] == "succeeded"
    assert result["deleted_total"] == 4
    assert jobs.get_status(job_id) is None
    assert not snapshot.exists()
    assert not trash.exists()
    assert not old_log.exists()
    with sqlite3.connect(config.state.database) as connection:
        snapshot_path = connection.execute(
            "SELECT snapshot_path FROM file_changes WHERE request_id = 'req_change'"
        ).fetchone()[0]
        deleted_state = connection.execute(
            "SELECT purged_at, purged_request_id FROM deleted_items WHERE request_id = 'req_delete'"
        ).fetchone()
    assert snapshot_path is None
    assert deleted_state[0] is not None
    assert deleted_state[1] == "req_cleanup"


def test_result_reference_is_retained_until_referencing_job_is_cleaned(config, tmp_path: Path) -> None:
    audit, jobs, storage = _manager(config)
    result_store = ResultStore(config, audit)
    created = result_store.create("req_result", "test", {"stdout": "value"})
    assert created is not None
    result_ref = created["result_ref"]
    manifest_path = Path(config.state.result_dir) / result_ref / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["created_at"] = time.time() - 3 * 86400
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    job_id = jobs.start_job(
        [sys.executable, "-c", "print('done')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )
    assert jobs.wait_job(job_id, timeout_sec=10)
    jobs._jobs[job_id]["result_ref"] = result_ref
    jobs._jobs[job_id]["finished_at"] = time.time()
    jobs._save_job(jobs._jobs[job_id])

    protected = storage.cleanup(
        "req_results_only", categories=["results"], dry_run=False
    )
    assert protected["deleted_total"] == 0
    assert (Path(config.state.result_dir) / result_ref).exists()

    jobs._jobs[job_id]["finished_at"] = time.time() - 3 * 86400
    jobs._save_job(jobs._jobs[job_id])
    removed = storage.cleanup(
        "req_jobs_results", categories=["jobs", "results"], dry_run=False
    )
    assert removed["deleted_total"] == 2
    assert not (Path(config.state.result_dir) / result_ref).exists()


def test_cleanup_respects_max_items_and_rejects_invalid_categories(config) -> None:
    _, _, storage = _manager(config)
    log_dir = Path(config.state.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    for index in range(3):
        path = log_dir / f"old-{index}.log"
        path.write_text(str(index), encoding="utf-8")
        _old(path)

    result = storage.cleanup(
        "req_limited", categories=["logs"], dry_run=False, max_items=2
    )
    assert result["deleted_total"] == 2
    assert len(list(log_dir.glob("old-*.log"))) == 1

    try:
        storage.cleanup("req_invalid", categories=["artifacts"])
    except ValueError as exc:
        assert "Unknown storage categories" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("invalid category was accepted")


def test_cleanup_is_noop_when_retention_is_disabled(config) -> None:
    _, _, storage = _manager(config)
    config.retention.enabled = False
    old_log = Path(config.state.log_dir) / "old-disabled.log"
    old_log.parent.mkdir(parents=True, exist_ok=True)
    old_log.write_text("old", encoding="utf-8")
    _old(old_log)

    result = storage.cleanup(
        "req_disabled", categories=["logs"], dry_run=False
    )

    assert result["status"] == "disabled"
    assert result["deleted_total"] == 0
    assert old_log.exists()

def test_task_storage_cleanup_protects_active_tasks_and_referenced_results(config) -> None:
    audit = AuditLogger(config.state.database)
    jobs = JobManager(config.state.job_dir, max_timeout=20)
    tasks = TaskManager(config.state.task_dir, jobs, max_timeout=20)
    storage = StorageManager(config, audit, jobs, tasks)
    result_store = ResultStore(config, audit)
    created = result_store.create("req_task_result", "test", {"stdout": "value"})
    assert created is not None
    result_ref = created["result_ref"]
    manifest_path = Path(config.state.result_dir) / result_ref / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["created_at"] = time.time() - 3 * 86400
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    active_task = tasks.create("workflow", "wb_run_workflow", "req_active_task")
    completed_task = tasks.create("process", "wb_run_process", "req_completed_task")
    tasks.complete(
        completed_task,
        status="succeeded",
        phase="completed",
        result_ref=result_ref,
        summary={"exit_code": 0},
    )
    old_timestamp = time.time() - 3 * 86400
    tasks._tasks[completed_task]["created_at"] = old_timestamp
    tasks._tasks[completed_task]["finished_at"] = old_timestamp
    tasks._tasks[completed_task]["updated_at"] = old_timestamp
    tasks._save_task(tasks._tasks[completed_task])

    status = storage.get_status("req_task_storage")
    assert status["categories"]["tasks"]["protected"] == 1
    assert status["categories"]["tasks"]["candidates"] == 1
    assert status["categories"]["results"]["protected"] == 0

    results_only = storage.cleanup(
        "req_task_result_only", categories=["results"], dry_run=False
    )
    assert results_only["deleted_total"] == 0
    assert (Path(config.state.result_dir) / result_ref).exists()

    removed = storage.cleanup(
        "req_task_and_result", categories=["tasks", "results"], dry_run=False
    )
    assert removed["deleted_total"] == 2
    assert tasks.get_task(active_task)["status"] == "running"
    assert not (Path(config.state.result_dir) / result_ref).exists()
    with pytest.raises(ValueError, match="Task not found"):
        tasks.get_task(completed_task)


def test_job_linked_task_is_retained_until_owning_job_is_cleaned(
    config, tmp_path: Path
) -> None:
    audit = AuditLogger(config.state.database)
    jobs = JobManager(config.state.job_dir, max_timeout=20)
    job_id = jobs.start_job(
        [sys.executable, "-c", "print('linked-task')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )
    assert jobs.wait_job(job_id, timeout_sec=10)

    tasks = TaskManager(config.state.task_dir, jobs, max_timeout=20)
    storage = StorageManager(config, audit, jobs, tasks)
    task = tasks.list_tasks(task_types=["job"], limit=10)["tasks"][0]
    task_id = task["task_id"]
    old_timestamp = time.time() - 3 * 86400
    tasks._tasks[task_id]["created_at"] = old_timestamp
    tasks._tasks[task_id]["finished_at"] = old_timestamp
    tasks._tasks[task_id]["updated_at"] = old_timestamp
    tasks._save_task(tasks._tasks[task_id])

    status = storage.get_status("req_linked_task_status")
    task_report = status["categories"]["tasks"]
    assert task_report["protected"] == 1
    assert task_report["candidates"] == 0

    tasks_only = storage.cleanup(
        "req_linked_tasks_only", categories=["tasks"], dry_run=False
    )
    assert tasks_only["deleted_total"] == 0
    assert tasks.get_task(task_id)["source_id"] == job_id
    assert jobs.get_status(job_id).task_id == task_id

    jobs._jobs[job_id]["finished_at"] = old_timestamp
    jobs._save_job(jobs._jobs[job_id])
    removed = storage.cleanup(
        "req_linked_jobs_tasks",
        categories=["jobs", "tasks"],
        dry_run=False,
    )
    assert removed["deleted_total"] == 2
    assert jobs.get_status(job_id) is None
    with pytest.raises(ValueError, match="Task not found"):
        tasks.get_task(task_id)

def test_cleanup_removes_nested_transaction_snapshots_and_updates_audit(config) -> None:
    audit, _, storage = _manager(config)
    snapshot_dir = Path(config.state.trash_dir) / "snapshots" / "txn_nested"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot = snapshot_dir / "000_value.txt"
    snapshot.write_text("before", encoding="utf-8")
    _old(snapshot_dir)
    _old(snapshot)
    source_id = audit.log_file_change(
        "req_nested_snapshot",
        "workspace",
        "value.txt",
        "transaction_write",
        old_hash="0" * 64,
        new_hash="1" * 64,
        snapshot_path=str(snapshot),
    )

    result = storage.cleanup(
        "req_nested_cleanup", categories=["snapshots"], dry_run=False
    )

    assert result["status"] == "succeeded"
    assert result["deleted_total"] == 1
    assert not snapshot_dir.exists()
    with sqlite3.connect(config.state.database) as connection:
        row = connection.execute(
            "SELECT snapshot_path, snapshot_removed_request_id FROM file_changes WHERE id = ?",
            (source_id,),
        ).fetchone()
    assert row == (None, "req_nested_cleanup")
