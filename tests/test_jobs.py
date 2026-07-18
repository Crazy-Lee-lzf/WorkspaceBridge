import sys
from pathlib import Path

from workspace_bridge.jobs import JobManager
from workspace_bridge.schemas import JobStatus


def test_background_job_completes_with_single_wait(tmp_path: Path) -> None:
    manager = JobManager(str(tmp_path / "jobs"), max_timeout=20)
    job_id = manager.start_job(
        [sys.executable, "-c", "print('job-ok')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )

    result = manager.wait_job(job_id, timeout_sec=10, return_mode="summary")

    assert result is not None
    assert result["status"] == JobStatus.SUCCEEDED
    assert result["terminal"] is True
    assert result["wait_timed_out"] is False
    assert result["job_timed_out"] is False
    assert "logs" not in result


def test_wait_timeout_does_not_cancel_running_job(tmp_path: Path) -> None:
    manager = JobManager(str(tmp_path / "jobs"), max_timeout=10)
    job_id = manager.start_job(
        [sys.executable, "-c", "import time; time.sleep(2); print('late-ok')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=5,
    )

    result = manager.wait_job(job_id, timeout_sec=1, return_mode="summary")

    assert result is not None
    assert result["status"] in {JobStatus.QUEUED, JobStatus.RUNNING}
    assert result["terminal"] is False
    assert result["wait_timed_out"] is True
    assert result["job_timed_out"] is False
    assert manager.stop_job(job_id) is True


def test_job_timeout_is_distinct_from_wait_timeout(tmp_path: Path) -> None:
    manager = JobManager(str(tmp_path / "jobs"), max_timeout=10)
    job_id = manager.start_job(
        [sys.executable, "-c", "import time; time.sleep(3)"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=1,
    )

    result = manager.wait_job(job_id, timeout_sec=4, return_mode="errors", tail_chars=200)

    assert result is not None
    assert result["status"] == JobStatus.TIMED_OUT
    assert result["terminal"] is True
    assert result["wait_timed_out"] is False
    assert result["job_timed_out"] is True
    assert "logs" in result


def test_wait_job_tail_returns_bounded_log_end(tmp_path: Path) -> None:
    manager = JobManager(str(tmp_path / "jobs"), max_timeout=10)
    job_id = manager.start_job(
        [sys.executable, "-c", "print('abcdefghijklmnopqrstuvwxyz')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=5,
    )

    result = manager.wait_job(job_id, timeout_sec=5, return_mode="tail", tail_chars=12)

    assert result is not None
    assert result["status"] == JobStatus.SUCCEEDED
    logs = result["logs"]
    assert len(logs["stdout"]) <= 12
    assert logs["stdout"].rstrip().endswith("z")
    assert logs["stdout_truncated"] is True


def test_wait_job_returns_none_for_unknown_job(tmp_path: Path) -> None:
    manager = JobManager(str(tmp_path / "jobs"), max_timeout=10)
    assert manager.wait_job("job_missing", timeout_sec=1) is None
