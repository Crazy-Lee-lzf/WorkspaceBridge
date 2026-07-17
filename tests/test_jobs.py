import sys
import time
from pathlib import Path

from workspace_bridge.jobs import JobManager
from workspace_bridge.schemas import JobStatus


def test_background_job_completes(tmp_path: Path) -> None:
    manager = JobManager(str(tmp_path / "jobs"), max_timeout=20)
    job_id = manager.start_job(
        [sys.executable, "-c", "print('job-ok')"],
        root="workspace",
        cwd=str(tmp_path),
        timeout_sec=10,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        status = manager.get_status(job_id)
        if status and status.status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
            break
        time.sleep(0.05)
    status = manager.get_status(job_id)
    assert status is not None
    assert status.status == JobStatus.SUCCEEDED
    assert "job-ok" in (manager.read_log(job_id) or {}).get("stdout", "")
