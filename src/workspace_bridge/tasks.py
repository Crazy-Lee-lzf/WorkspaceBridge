"""Persistent unified task state for WorkspaceBridge operations."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .jobs import JobManager

TASK_STATUSES = (
    "queued",
    "running",
    "succeeded",
    "partial",
    "failed",
    "cancelled",
    "timed_out",
    "interrupted",
)
TASK_TYPES = (
    "process",
    "shell",
    "job",
    "workflow",
    "batch",
    "transaction",
    "maintenance",
)
ACTIVE_TASK_STATUSES = {"queued", "running"}
TERMINAL_TASK_STATUSES = set(TASK_STATUSES) - ACTIVE_TASK_STATUSES
_TASK_ID_PATTERN = re.compile(r"^task_[0-9a-f]{12}$")


class TaskManager:
    """Persist and normalize foreground, workflow, batch, transaction, and Job state."""

    MAX_LIST_TASKS = 200

    def __init__(self, task_dir: str, job_manager: JobManager, max_timeout: int = 1800):
        self.task_dir = os.path.abspath(task_dir)
        self.job_manager = job_manager
        self.max_timeout = max(1, int(max_timeout))
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._tasks: dict[str, dict] = {}
        os.makedirs(self.task_dir, exist_ok=True)
        self._load_state()
        self._reconcile_jobs()

    def _task_path(self, task_id: str) -> Path:
        return Path(self.task_dir) / f"{task_id}.json"

    def _load_state(self) -> None:
        now = time.time()
        for file_path in Path(self.task_dir).glob("task_*.json"):
            try:
                task = json.loads(file_path.read_text(encoding="utf-8"))
                task_id = str(task["task_id"])
                if not _TASK_ID_PATTERN.fullmatch(task_id):
                    continue
                self._tasks[task_id] = task
            except (OSError, json.JSONDecodeError, KeyError, TypeError):
                continue

        for task in self._tasks.values():
            if task.get("status") not in ACTIVE_TASK_STATUSES:
                continue
            if task.get("task_type") == "job" and task.get("source_id"):
                continue
            task["status"] = "interrupted"
            task["phase"] = "interrupted"
            task["finished_at"] = now
            task["updated_at"] = now
            task["duration_ms"] = self._duration_ms(task)
            task["error"] = {"message": "Service restarted before the task completed"}
            self._save_task(task)

    def _reconcile_jobs(self) -> None:
        records = self.job_manager.storage_records()
        source_map = {
            str(task.get("source_id")): task_id
            for task_id, task in self._tasks.items()
            if task.get("task_type") == "job" and task.get("source_id")
        }
        for job_id, record in records.items():
            task_id = str(record.get("task_id") or source_map.get(job_id) or "")
            if not _TASK_ID_PATTERN.fullmatch(task_id):
                task_id = self.create(
                    "job",
                    "wb_start_job",
                    request_id="recovered",
                    status=str(record.get("status", "interrupted")),
                    phase=self._job_phase(str(record.get("status", "interrupted"))),
                    cancel_supported=True,
                    created_at=self._number(record.get("created_at"), time.time()),
                    metadata={"recovered": True},
                )
            if task_id not in self._tasks:
                self.create(
                    "job",
                    "wb_start_job",
                    request_id="recovered",
                    status=str(record.get("status", "interrupted")),
                    phase=self._job_phase(str(record.get("status", "interrupted"))),
                    cancel_supported=True,
                    created_at=self._number(record.get("created_at"), time.time()),
                    metadata={"recovered": True},
                    task_id=task_id,
                )
            self.bind_source(task_id, job_id)
            self.job_manager.set_task_id(job_id, task_id)
            self.sync_job(task_id)

        with self._lock:
            for task in self._tasks.values():
                if task.get("task_type") != "job":
                    continue
                source_id = task.get("source_id")
                if source_id in records or task.get("status") not in ACTIVE_TASK_STATUSES:
                    continue
                task["status"] = "interrupted"
                task["phase"] = "interrupted"
                task["finished_at"] = time.time()
                task["updated_at"] = task["finished_at"]
                task["duration_ms"] = self._duration_ms(task)
                task["error"] = {"message": "Background Job state is no longer available"}
                self._save_task(task)

    def create(
        self,
        task_type: str,
        operation: str,
        request_id: str,
        *,
        status: str | None = None,
        phase: str | None = None,
        cancel_supported: bool = False,
        metadata: dict | None = None,
        created_at: float | None = None,
        task_id: str | None = None,
    ) -> str:
        if task_type not in TASK_TYPES:
            raise ValueError(f"Unknown task type: {task_type}")
        task_id = task_id or f"task_{uuid.uuid4().hex[:12]}"
        if not _TASK_ID_PATTERN.fullmatch(task_id):
            raise ValueError("Invalid task_id")
        now = time.time()
        initial_status = status or ("queued" if task_type == "job" else "running")
        if initial_status not in TASK_STATUSES:
            initial_status = "interrupted"
        initial_phase = phase or ("queued" if initial_status == "queued" else "executing")
        created = created_at if created_at is not None else now
        task = {
            "task_id": task_id,
            "task_type": task_type,
            "operation": operation,
            "source_id": None,
            "request_id": request_id,
            "status": initial_status,
            "phase": initial_phase,
            "created_at": created,
            "started_at": None if initial_status == "queued" else created,
            "finished_at": created if initial_status in TERMINAL_TASK_STATUSES else None,
            "duration_ms": 0 if initial_status in TERMINAL_TASK_STATUSES else None,
            "progress": {"completed": 0, "total": None},
            "summary": {},
            "result_ref": None,
            "error": None,
            "cancel_supported": bool(cancel_supported),
            "metadata": self._clip_value(metadata or {}),
            "updated_at": now,
        }
        with self._condition:
            self._tasks[task_id] = task
            self._save_task(task)
            self._condition.notify_all()
        return task_id

    def bind_source(self, task_id: str, source_id: str, summary: dict | None = None) -> dict:
        with self._condition:
            task = self._require(task_id)
            task["source_id"] = source_id
            if summary:
                task["summary"].update(self._clip_value(summary))
            task["updated_at"] = time.time()
            self._save_task(task)
            self._condition.notify_all()
            return self._public(task)

    def complete_from_result(self, task_id: str, operation: str, result: dict) -> dict:
        status, phase, summary, progress, result_ref = self._normalize_result(operation, result)
        return self.complete(
            task_id,
            status=status,
            phase=phase,
            source_id=self._result_source_id(operation, result),
            summary=summary,
            progress=progress,
            result_ref=result_ref,
        )

    def complete(
        self,
        task_id: str,
        *,
        status: str,
        phase: str,
        source_id: str | None = None,
        summary: dict | None = None,
        progress: dict | None = None,
        result_ref: str | None = None,
        error: dict | None = None,
    ) -> dict:
        if status not in TASK_STATUSES:
            raise ValueError(f"Unknown task status: {status}")
        now = time.time()
        with self._condition:
            task = self._require(task_id)
            task["status"] = status
            task["phase"] = phase
            if source_id is not None:
                task["source_id"] = source_id
            if task.get("started_at") is None:
                task["started_at"] = task.get("created_at", now)
            if status in TERMINAL_TASK_STATUSES:
                task["finished_at"] = now
            task["duration_ms"] = self._duration_ms(task)
            if summary is not None:
                task["summary"] = self._clip_value(summary)
            if progress is not None:
                task["progress"] = self._normalize_progress(progress)
            if result_ref:
                task["result_ref"] = result_ref
            if error is not None:
                task["error"] = self._clip_value(error)
            task["updated_at"] = now
            self._save_task(task)
            self._condition.notify_all()
            return self._public(task)

    def fail(self, task_id: str | None, message: str) -> None:
        if not task_id:
            return
        try:
            self.complete(
                task_id,
                status="failed",
                phase="failed",
                error={"message": message},
                progress={"completed": 1, "total": 1},
            )
        except ValueError:
            return

    def sync_job(self, task_id: str) -> dict:
        with self._lock:
            task = dict(self._require(task_id))
        source_id = task.get("source_id")
        if not source_id:
            return self._public(task)
        record = self.job_manager.storage_records().get(source_id)
        if record is None:
            if task.get("status") in ACTIVE_TASK_STATUSES:
                return self.complete(
                    task_id,
                    status="interrupted",
                    phase="interrupted",
                    error={"message": "Background Job state is no longer available"},
                )
            return self.get_task(task_id, refresh=False)

        job_status = str(record.get("status", "interrupted"))
        status = job_status if job_status in TASK_STATUSES else "interrupted"
        summary = {
            "job_id": source_id,
            "command_summary": str(record.get("command_summary", ""))[:500],
            "root": record.get("root"),
            "exit_code": record.get("exit_code"),
        }
        now = time.time()
        with self._condition:
            current = self._require(task_id)
            current["status"] = status
            current["phase"] = self._job_phase(status)
            current["created_at"] = self._number(record.get("created_at"), current["created_at"])
            current["started_at"] = self._optional_number(record.get("started_at"))
            current["finished_at"] = self._optional_number(record.get("finished_at"))
            current["duration_ms"] = self._duration_ms(current)
            current["summary"] = self._clip_value(summary)
            current["result_ref"] = record.get("result_ref")
            current["error"] = None if status in {"queued", "running", "succeeded"} else current.get("error")
            current["progress"] = {
                "completed": 1 if status in TERMINAL_TASK_STATUSES else 0,
                "total": 1,
            }
            current["updated_at"] = now
            self._save_task(current)
            self._condition.notify_all()
            return self._public(current)

    def refresh_job_tasks(self) -> None:
        """Synchronize all known Job-backed tasks from persisted Job state."""
        with self._lock:
            task_ids = [
                task_id
                for task_id, task in self._tasks.items()
                if task.get("task_type") == "job"
            ]
        for task_id in task_ids:
            self.sync_job(task_id)

    def get_task(self, task_id: str, *, refresh: bool = True) -> dict:
        with self._lock:
            task = dict(self._require(task_id))
        if refresh and task.get("task_type") == "job":
            return self.sync_job(task_id)
        return self._public(task)

    def list_tasks(
        self,
        *,
        statuses: list[str] | None = None,
        task_types: list[str] | None = None,
        active_only: bool = False,
        limit: int = 50,
    ) -> dict:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= self.MAX_LIST_TASKS:
            raise ValueError(f"limit must be between 1 and {self.MAX_LIST_TASKS}")
        status_filter = self._validate_filter(statuses, TASK_STATUSES, "statuses")
        type_filter = self._validate_filter(task_types, TASK_TYPES, "task_types")
        if not isinstance(active_only, bool):
            raise ValueError("active_only must be a boolean")

        self.refresh_job_tasks()

        with self._lock:
            items = sorted(
                self._tasks.values(),
                key=lambda item: (float(item.get("created_at", 0)), item.get("task_id", "")),
                reverse=True,
            )
            filtered = []
            for task in items:
                if active_only and task.get("status") not in ACTIVE_TASK_STATUSES:
                    continue
                if status_filter and task.get("status") not in status_filter:
                    continue
                if type_filter and task.get("task_type") not in type_filter:
                    continue
                filtered.append(self._public(task))
        return {
            "tasks": filtered[:limit],
            "count": min(len(filtered), limit),
            "matched": len(filtered),
            "limit": limit,
            "truncated": len(filtered) > limit,
            "filters": {
                "statuses": sorted(status_filter) if status_filter else [],
                "task_types": sorted(type_filter) if type_filter else [],
                "active_only": active_only,
            },
        }

    def wait_task(self, task_id: str, timeout_sec: int = 120) -> dict:
        if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, int):
            raise ValueError("timeout_sec must be an integer")
        if timeout_sec < 1 or timeout_sec > self.max_timeout:
            raise ValueError(f"timeout_sec must be between 1 and {self.max_timeout}")
        started = time.monotonic()
        task = self.get_task(task_id)
        if task["status"] in TERMINAL_TASK_STATUSES:
            task["wait_timed_out"] = False
            task["waited_ms"] = 0
            return task

        if task.get("task_type") == "job" and task.get("source_id"):
            self.job_manager.wait_job(task["source_id"], timeout_sec=timeout_sec, return_mode="summary")
            task = self.sync_job(task_id)
        else:
            deadline = started + timeout_sec
            with self._condition:
                while self._tasks[task_id].get("status") in ACTIVE_TASK_STATUSES:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(timeout=remaining)
                task = self._public(self._tasks[task_id])

        task["wait_timed_out"] = task["status"] in ACTIVE_TASK_STATUSES
        task["waited_ms"] = int((time.monotonic() - started) * 1000)
        return task

    def cancel_task(self, task_id: str) -> dict:
        task = self.get_task(task_id)
        if task["status"] in TERMINAL_TASK_STATUSES:
            task["cancelled"] = False
            task["already_terminal"] = True
            return task
        if not task.get("cancel_supported") or task.get("task_type") != "job":
            raise ValueError("Task does not support cancellation")
        source_id = task.get("source_id")
        if not source_id:
            raise ValueError("Task has no cancellable source")
        stopped = self.job_manager.stop_job(source_id)
        task = self.sync_job(task_id)
        task["cancelled"] = bool(stopped or task["status"] == "cancelled")
        task["already_terminal"] = False
        return task

    def storage_records(self) -> dict[str, dict]:
        with self._lock:
            return {task_id: dict(task) for task_id, task in self._tasks.items()}

    def forget_task(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return True
            if task.get("status") in ACTIVE_TASK_STATUSES:
                return False
            self._tasks.pop(task_id, None)
            return True

    def _normalize_result(
        self, operation: str, result: dict
    ) -> tuple[str, str, dict, dict, str | None]:
        result_ref = result.get("result_ref") if isinstance(result, dict) else None
        if operation in {"wb_run_process", "wb_run_shell"}:
            timed_out = bool(result.get("timed_out", False))
            exit_code = result.get("exit_code")
            status = "timed_out" if timed_out else "succeeded" if exit_code == 0 else "failed"
            phase = "timed_out" if timed_out else "completed" if status == "succeeded" else "failed"
            summary = self._select(
                result,
                "exit_code",
                "timed_out",
                "duration_ms",
                "stdout_chars",
                "stderr_chars",
                "last_stdout_line",
                "last_stderr_line",
            )
            return status, phase, summary, {"completed": 1, "total": 1}, result_ref

        if operation == "wb_run_workflow":
            raw = str(result.get("status", "failed"))
            status = {"passed": "succeeded", "partial": "partial"}.get(raw, "failed")
            summary = self._select(
                result,
                "workflow_id",
                "workflow",
                "workflow_kind",
                "workflow_version",
                "definition_hash",
                "batch_id",
                "return_mode_applied",
                "truncated",
                "status",
                "root",
                "path",
                "duration_ms",
            )
            check_counts = self._nested_counts(result)
            if check_counts:
                summary["counts"] = check_counts
            progress = self._progress_from_counts(check_counts)
            return status, "completed" if status == "succeeded" else status, summary, progress, result_ref

        if operation == "wb_batch":
            counts = result.get("counts") if isinstance(result.get("counts"), dict) else {}
            failed = int(counts.get("failed", 0) or 0)
            skipped = int(counts.get("skipped", 0) or 0)
            blocked = int(counts.get("blocked", 0) or 0)
            succeeded = int(counts.get("succeeded", 0) or 0)
            status = (
                "succeeded"
                if failed == 0 and skipped == 0 and blocked == 0
                else "partial"
                if succeeded
                else "failed"
            )
            summary = self._select(
                result,
                "batch_id",
                "mode",
                "has_dependencies",
                "has_references",
                "references_resolved",
                "has_failure_policies",
                "has_compensations",
                "compensations",
                "duration_ms",
                "truncated",
            )
            summary["counts"] = self._clip_value(counts)
            return status, "completed" if status == "succeeded" else status, summary, self._progress_from_counts(counts), result_ref

        if operation == "wb_apply_changes":
            raw = str(result.get("status", "failed"))
            status = "succeeded" if raw in {"validated", "succeeded"} else "partial" if raw == "partial" else "failed"
            phase = "validated" if raw == "validated" else "completed" if status == "succeeded" else status
            summary = self._select(result, "transaction_id", "root", "status", "dry_run", "total_bytes")
            counts = result.get("counts") if isinstance(result.get("counts"), dict) else {}
            if counts:
                summary["counts"] = self._clip_value(counts)
            return status, phase, summary, self._progress_from_counts(counts), result_ref

        if operation == "wb_cleanup_recovery_items":
            raw = str(result.get("status", "failed"))
            status = (
                "partial"
                if raw == "partial"
                else "succeeded"
                if raw in {"previewed", "succeeded"}
                else "failed"
            )
            phase = (
                "previewed"
                if raw == "previewed"
                else "completed"
                if status == "succeeded"
                else status
            )
            counts = result.get("counts") if isinstance(result.get("counts"), dict) else {}
            summary = self._select(result, "status", "dry_run")
            summary["counts"] = self._clip_value(counts)
            total = int(counts.get("requested", 0) or 0)
            completed = (
                total
                if result.get("dry_run", True)
                else int(counts.get("cleaned", 0) or 0)
                + int(counts.get("skipped", 0) or 0)
                + int(counts.get("failed", 0) or 0)
            )
            return status, phase, summary, {"completed": completed, "total": total}, result_ref

        if operation == "wb_cleanup_storage":
            raw = str(result.get("status", "failed"))
            status = "partial" if raw == "partial" else "succeeded" if raw in {"previewed", "succeeded", "disabled"} else "failed"
            phase = raw if raw in {"previewed", "disabled"} else "completed" if status == "succeeded" else status
            summary = self._select(
                result,
                "status",
                "dry_run",
                "selected_total",
                "selected_bytes",
                "deleted_total",
                "deleted_bytes",
                "failed_total",
            )
            total = result.get("selected_total")
            completed = result.get("deleted_total") if not result.get("dry_run", True) else total
            progress = {"completed": int(completed or 0), "total": int(total or 0)}
            return status, phase, summary, progress, result_ref

        return "succeeded", "completed", self._clip_value(result), {"completed": 1, "total": 1}, result_ref

    @staticmethod
    def _result_source_id(operation: str, result: dict) -> str | None:
        field = {
            "wb_run_workflow": "workflow_id",
            "wb_batch": "batch_id",
            "wb_apply_changes": "transaction_id",
        }.get(operation)
        if field is None:
            return None
        value = result.get(field)
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _nested_counts(result: dict) -> dict:
        direct = result.get("counts")
        if isinstance(direct, dict):
            return direct
        summary = result.get("summary")
        if isinstance(summary, dict):
            for key in ("checks", "steps", "counts"):
                value = summary.get(key)
                if isinstance(value, dict):
                    return value
        return {}

    @staticmethod
    def _progress_from_counts(counts: dict) -> dict:
        if not counts:
            return {"completed": 1, "total": 1}
        total = counts.get("total")
        if isinstance(total, int) and not isinstance(total, bool):
            completed = sum(
                int(counts.get(key, 0) or 0)
                for key in ("succeeded", "failed", "skipped", "passed", "blocked")
            )
            if completed == 0:
                completed = total
            return {"completed": min(completed, total), "total": total}
        return {"completed": 1, "total": 1}

    @staticmethod
    def _normalize_progress(progress: dict) -> dict:
        completed = progress.get("completed", 0)
        total = progress.get("total")
        completed = completed if isinstance(completed, int) and not isinstance(completed, bool) else 0
        total = total if isinstance(total, int) and not isinstance(total, bool) else None
        return {"completed": max(0, completed), "total": max(0, total) if total is not None else None}

    @staticmethod
    def _validate_filter(value: list[str] | None, allowed: tuple[str, ...], name: str) -> set[str]:
        if value is None:
            return set()
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"{name} must be an array of strings")
        unknown = sorted(set(value) - set(allowed))
        if unknown:
            raise ValueError(f"Unknown {name}: {', '.join(unknown)}")
        return set(value)

    def _require(self, task_id: str) -> dict:
        if not isinstance(task_id, str) or not _TASK_ID_PATTERN.fullmatch(task_id):
            raise ValueError("Task not found")
        task = self._tasks.get(task_id)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")
        return task

    def _save_task(self, task: dict) -> None:
        target = self._task_path(task["task_id"])
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, target)

    @staticmethod
    def _public(task: dict) -> dict:
        result = {
            key: task.get(key)
            for key in (
                "task_id",
                "task_type",
                "operation",
                "source_id",
                "request_id",
                "status",
                "phase",
                "created_at",
                "started_at",
                "finished_at",
                "duration_ms",
                "progress",
                "summary",
                "result_ref",
                "error",
                "cancel_supported",
                "metadata",
                "updated_at",
            )
        }
        result["terminal"] = task.get("status") in TERMINAL_TASK_STATUSES
        return result

    @staticmethod
    def _job_phase(status: str) -> str:
        return {
            "queued": "queued",
            "running": "executing",
            "succeeded": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
            "timed_out": "timed_out",
            "interrupted": "interrupted",
        }.get(status, "interrupted")

    @staticmethod
    def _duration_ms(task: dict) -> int | None:
        started = task.get("started_at")
        if not isinstance(started, (int, float)) or isinstance(started, bool):
            return None
        finished = task.get("finished_at")
        end = finished if isinstance(finished, (int, float)) and not isinstance(finished, bool) else time.time()
        return max(0, int((float(end) - float(started)) * 1000))

    @staticmethod
    def _number(value: object, fallback: float) -> float:
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else fallback

    @staticmethod
    def _optional_number(value: object) -> float | None:
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    @classmethod
    def _clip_value(cls, value: Any, depth: int = 0) -> Any:
        if depth >= 4:
            return "[truncated]"
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, str):
            return value if len(value) <= 1000 else value[:1000] + "...[truncated]"
        if isinstance(value, dict):
            return {
                str(key): cls._clip_value(item, depth + 1)
                for key, item in list(value.items())[:30]
            }
        if isinstance(value, (list, tuple)):
            return [cls._clip_value(item, depth + 1) for item in list(value)[:30]]
        return cls._clip_value(str(value), depth + 1)

    @staticmethod
    def _select(source: dict, *keys: str) -> dict:
        return {key: source[key] for key in keys if key in source}
