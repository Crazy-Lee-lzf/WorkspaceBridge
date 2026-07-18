"""Persistent background job manager for WorkspaceBridge."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

import psutil

from .output import DEFAULT_TAIL_CHARS, tail_text, validate_positive_limit, validate_return_mode
from .schemas import JobResult, JobStatus

_ACTIVE_STATUSES = {JobStatus.QUEUED.value, JobStatus.RUNNING.value}
_TERMINAL_STATUSES = {
    JobStatus.SUCCEEDED.value,
    JobStatus.FAILED.value,
    JobStatus.CANCELLED.value,
    JobStatus.TIMED_OUT.value,
    JobStatus.INTERRUPTED.value,
}


def _terminate_process_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
    except psutil.Error:
        return
    children = parent.children(recursive=True)
    for process in children:
        try:
            process.terminate()
        except psutil.Error:
            pass
    try:
        parent.terminate()
    except psutil.Error:
        pass
    _, alive = psutil.wait_procs(children + [parent], timeout=2)
    for process in alive:
        try:
            process.kill()
        except psutil.Error:
            pass


class JobManager:
    """Run and track background commands with state persisted to disk."""

    def __init__(self, job_dir: str, max_parallel: int = 3, max_timeout: int = 1800,
                 max_stdout: int = 50000, max_stderr: int = 50000,
                 kill_tree: bool = True):
        self.job_dir = os.path.abspath(job_dir)
        self.max_parallel = max_parallel
        self.max_timeout = max_timeout
        self.max_stdout = max_stdout
        self.max_stderr = max_stderr
        self.kill_tree = kill_tree
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._jobs: dict[str, dict] = {}
        self._processes: dict[str, subprocess.Popen] = {}
        os.makedirs(self.job_dir, exist_ok=True)
        self._load_state()

    def _job_path(self, job_id: str) -> str:
        return os.path.join(self.job_dir, f"{job_id}.json")

    def _load_state(self) -> None:
        for file_path in Path(self.job_dir).glob("job_*.json"):
            try:
                job = json.loads(file_path.read_text(encoding="utf-8"))
                if job.get("status") in _ACTIVE_STATUSES:
                    job["status"] = JobStatus.INTERRUPTED.value
                    job["finished_at"] = time.time()
                    self._save_job(job)
                self._jobs[job["job_id"]] = job
            except (OSError, json.JSONDecodeError, KeyError):
                continue

    def _save_job(self, job: dict) -> None:
        target = Path(self._job_path(job["job_id"]))
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, target)

    def start_job(self, cmd: list[str], root: str, cwd: str = "",
                  env: Optional[dict] = None, timeout_sec: Optional[int] = None,
                  task_id: Optional[str] = None) -> str:
        with self._lock:
            running = sum(
                1 for job in self._jobs.values()
                if job.get("status") in _ACTIVE_STATUSES
            )
            if running >= self.max_parallel:
                raise RuntimeError(f"Max parallel jobs ({self.max_parallel}) reached")

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        timeout = min(max(1, int(timeout_sec or self.max_timeout)), self.max_timeout)
        output_dir = Path(self.job_dir) / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = output_dir / "stdout.log"
        stderr_path = output_dir / "stderr.log"
        job = {
            "job_id": job_id,
            "task_id": task_id,
            "status": JobStatus.QUEUED.value,
            "command": cmd,
            "command_summary": subprocess.list2cmdline(cmd)[:500],
            "root": root,
            "cwd": cwd,
            "timeout_sec": timeout,
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "stdout_path": str(stdout_path),
            "stderr_path": str(stderr_path),
        }
        with self._lock:
            self._jobs[job_id] = job
            self._save_job(job)

        thread = threading.Thread(
            target=self._run_job,
            args=(job_id, cmd, cwd, env, timeout, str(stdout_path), str(stderr_path)),
            daemon=True,
            name=f"WorkspaceBridge-{job_id}",
        )
        thread.start()
        return job_id

    def _run_job(self, job_id: str, cmd: list[str], cwd: str, env: Optional[dict],
                 timeout: int, stdout_path: str, stderr_path: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get("status") == JobStatus.CANCELLED.value:
                return
            job["status"] = JobStatus.RUNNING.value
            job["started_at"] = time.time()
            self._save_job(job)
            self._condition.notify_all()

        exit_code = -1
        status = JobStatus.FAILED.value
        try:
            popen_options = (
                {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt" else {"start_new_session": True}
            )
            with open(stdout_path, "w", encoding="utf-8", errors="replace") as out,                     open(stderr_path, "w", encoding="utf-8", errors="replace") as err:
                process = subprocess.Popen(
                    cmd, cwd=cwd or None, env=env, stdout=out, stderr=err,
                    text=True, encoding="utf-8", errors="replace", **popen_options,
                )
                with self._lock:
                    self._processes[job_id] = process
                try:
                    process.wait(timeout=timeout)
                    exit_code = int(process.returncode or 0)
                    status = JobStatus.SUCCEEDED.value if exit_code == 0 else JobStatus.FAILED.value
                except subprocess.TimeoutExpired:
                    self._kill_process(job_id)
                    status = JobStatus.TIMED_OUT.value
        except Exception as exc:
            with open(stderr_path, "a", encoding="utf-8", errors="replace") as err:
                err.write(f"\n[ERROR] {exc}\n")

        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                if job.get("status") != JobStatus.CANCELLED.value:
                    job["status"] = status
                job["exit_code"] = exit_code
                job["finished_at"] = time.time()
                self._save_job(job)
            self._processes.pop(job_id, None)
            self._condition.notify_all()

    def _kill_process(self, job_id: str) -> None:
        process = self._processes.get(job_id)
        if process is None:
            return
        if self.kill_tree:
            _terminate_process_tree(process.pid)
        else:
            try:
                process.terminate()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass

    def get_status(self, job_id: str) -> Optional[JobResult]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            result = JobResult(
                job_id=job["job_id"],
                task_id=job.get("task_id"),
                status=JobStatus(job["status"]),
                command_summary=job["command_summary"],
                root=job["root"],
                created_at=job["created_at"],
                started_at=job.get("started_at"),
                finished_at=job.get("finished_at"),
                exit_code=job.get("exit_code"),
            )
            if job.get("started_at") and job.get("finished_at"):
                result.duration_ms = int((job["finished_at"] - job["started_at"]) * 1000)
            return result

    def wait_job(self, job_id: str, timeout_sec: int = 120,
                 return_mode: str = "summary",
                 tail_chars: int = DEFAULT_TAIL_CHARS) -> Optional[dict]:
        """Wait for a job terminal state without consuming another process slot."""
        mode = validate_return_mode(return_mode)
        timeout = validate_positive_limit(timeout_sec, "timeout_sec", self.max_timeout)
        tail_limit = validate_positive_limit(
            tail_chars, "tail_chars", max(self.max_stdout, self.max_stderr)
        )
        started = time.monotonic()
        deadline = started + timeout

        with self._condition:
            if job_id not in self._jobs:
                return None
            while self._jobs[job_id].get("status") in _ACTIVE_STATUSES:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(timeout=remaining)
            current_status = self._jobs[job_id].get("status")

        status = self.get_status(job_id)
        if status is None:
            return None
        wait_timed_out = current_status in _ACTIVE_STATUSES
        result = status.model_dump()
        result.update(
            {
                "terminal": current_status in _TERMINAL_STATUSES,
                "wait_timed_out": wait_timed_out,
                "job_timed_out": current_status == JobStatus.TIMED_OUT.value,
                "waited_ms": int((time.monotonic() - started) * 1000),
                "return_mode": mode,
            }
        )
        include_logs = mode in {"full", "tail"} or (
            mode == "errors" and current_status != JobStatus.SUCCEEDED.value
        )
        if include_logs:
            result["logs"] = (
                self.read_log(job_id)
                if mode == "full"
                else self.read_log_tail(job_id, tail_limit)
            )
        return result

    def read_log(self, job_id: str) -> Optional[dict]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            job = dict(job)
        result: dict = {
            "job_id": job_id,
            "task_id": job.get("task_id"),
            "status": job["status"],
            "result_ref": job.get("result_ref"),
        }
        for stream, key in (("stdout_path", "stdout"), ("stderr_path", "stderr")):
            path = Path(job.get(stream, ""))
            if not path.is_file():
                result[key] = None
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
            limit = self.max_stdout if key == "stdout" else self.max_stderr
            if len(content) > limit:
                half = max(1, limit // 2)
                result[f"{key}_head"] = content[:half]
                result[f"{key}_tail"] = content[-half:]
                result[f"{key}_truncated"] = True
            else:
                result[key] = content
                result[f"{key}_truncated"] = False
        return result

    def read_log_source(self, job_id: str) -> Optional[dict]:
        """Read complete captured job streams for service-owned result storage."""
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            job = dict(job)
        result: dict = {
            "job_id": job_id,
            "task_id": job.get("task_id"),
            "status": job["status"],
            "result_ref": job.get("result_ref"),
        }
        for stream, key in (("stdout_path", "stdout"), ("stderr_path", "stderr")):
            path = Path(job.get(stream, ""))
            result[key] = (
                path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
            )
        return result

    def read_log_tail(self, job_id: str, tail_chars: int = DEFAULT_TAIL_CHARS) -> Optional[dict]:
        """Read bounded stdout and stderr tails for a job."""
        limit = validate_positive_limit(
            tail_chars, "tail_chars", max(self.max_stdout, self.max_stderr)
        )
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            job = dict(job)
        result: dict = {
            "job_id": job_id,
            "task_id": job.get("task_id"),
            "status": job["status"],
        }
        for stream, key in (("stdout_path", "stdout"), ("stderr_path", "stderr")):
            path = Path(job.get(stream, ""))
            if not path.is_file():
                result[key] = None
                result[f"{key}_chars"] = 0
                result[f"{key}_returned_chars"] = 0
                result[f"{key}_truncated"] = False
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
            returned = tail_text(content, limit)
            result[key] = returned
            result[f"{key}_chars"] = len(content)
            result[f"{key}_returned_chars"] = len(returned)
            result[f"{key}_truncated"] = len(returned) < len(content)
        return result

    def set_task_id(self, job_id: str, task_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return False
            job["task_id"] = task_id
            self._save_job(job)
            return True

    def set_result_ref(self, job_id: str, result_ref: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return False
            job["result_ref"] = result_ref
            self._save_job(job)
            return True

    def stop_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["status"] not in {JobStatus.RUNNING.value, JobStatus.QUEUED.value}:
                return False
            job["status"] = JobStatus.CANCELLED.value
            job["finished_at"] = time.time()
            self._save_job(job)
        self._kill_process(job_id)
        with self._condition:
            self._condition.notify_all()
        return True

    def storage_records(self) -> dict[str, dict]:
        """Return copies of persisted in-memory job records for storage management."""
        with self._lock:
            return {job_id: dict(job) for job_id, job in self._jobs.items()}

    def forget_job(self, job_id: str) -> bool:
        """Forget a terminal job after its persisted files have been removed."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return True
            if job.get("status") in _ACTIVE_STATUSES:
                return False
            self._jobs.pop(job_id, None)
            self._processes.pop(job_id, None)
            return True

    def list_jobs(self) -> list[dict]:
        return [
            {
                "job_id": job["job_id"],
                "task_id": job.get("task_id"),
                "status": job["status"],
                "command_summary": job["command_summary"],
                "created_at": job["created_at"],
            }
            for job in sorted(self._jobs.values(), key=lambda item: item["created_at"], reverse=True)
        ]
