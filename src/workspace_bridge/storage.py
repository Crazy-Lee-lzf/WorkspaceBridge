"""Service-owned state storage reporting and retention cleanup."""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .audit import AuditLogger
from .config import Config
from .jobs import JobManager
from .tasks import ACTIVE_TASK_STATUSES, TaskManager

STORAGE_CATEGORIES = ("jobs", "tasks", "results", "snapshots", "trash", "logs")
_ACTIVE_JOB_STATUSES = {"queued", "running"}


@dataclass
class StorageEntry:
    category: str
    name: str
    timestamp: float
    size: int
    protected: bool = False
    protection_reason: str | None = None
    result_ref: str | None = None
    job_id: str | None = None
    task_id: str | None = None
    paths: tuple[Path, ...] = ()

    def public(self) -> dict:
        return {
            "category": self.category,
            "name": self.name,
            "timestamp": self.timestamp,
            "age_days": round(max(0.0, (time.time() - self.timestamp) / 86400), 2),
            "bytes": self.size,
            "protected": self.protected,
            "protection_reason": self.protection_reason,
        }


class StorageManager:
    """Inspect and clean WorkspaceBridge-owned state using fixed retention policy."""

    MAX_DETAIL_ITEMS = 50

    def __init__(
        self,
        config: Config,
        audit: AuditLogger,
        job_manager: JobManager,
        task_manager: TaskManager | None = None,
    ):
        self.config = config
        self.audit = audit
        self.job_manager = job_manager
        self.task_manager = task_manager or TaskManager(
            config.state.task_dir, job_manager, config.execution.max_timeout_sec
        )
        self.job_dir = Path(config.state.job_dir)
        self.task_dir = Path(config.state.task_dir)
        self.result_dir = Path(config.state.result_dir)
        self.trash_dir = Path(config.state.trash_dir)
        self.snapshot_dir = self.trash_dir / "snapshots"
        self.log_dir = Path(config.state.log_dir)

    def get_status(self, request_id: str) -> dict:
        now = time.time()
        entries = self._scan_entries(now)
        job_candidates = self._candidate_jobs(entries["jobs"], now)
        candidate_job_ids = {entry.job_id for entry in job_candidates if entry.job_id}
        self._mark_task_job_protection(
            entries["tasks"], entries["jobs"], candidate_job_ids
        )
        task_candidates = self._candidate_entries(entries["tasks"], "tasks", now)
        candidate_task_ids = {entry.task_id for entry in task_candidates if entry.task_id}
        protected_refs = self._protected_result_refs(
            entries["jobs"], candidate_job_ids, entries["tasks"], candidate_task_ids
        )
        self._mark_result_protection(entries["results"], protected_refs)
        report = self._build_report(entries, now, STORAGE_CATEGORIES, None)
        self.audit.log_tool_call(
            request_id,
            "wb_get_storage_status",
            risk_level="low",
        )
        return report

    def cleanup(
        self,
        request_id: str,
        categories: list[str] | None = None,
        dry_run: bool = True,
        max_items: int | None = None,
    ) -> dict:
        selected_categories = self._validate_categories(categories)
        item_limit = self._validate_max_items(max_items)
        now = time.time()
        entries = self._scan_entries(now)

        if not self.config.retention.enabled:
            report = self._build_report(entries, now, selected_categories, item_limit)
            report.update(
                {
                    "dry_run": bool(dry_run),
                    "status": "disabled",
                    "selected": {
                        category: {"items": 0, "bytes": 0}
                        for category in selected_categories
                    },
                    "selected_total": 0,
                    "selected_bytes": 0,
                    "deleted_total": 0,
                    "deleted_bytes": 0,
                    "failed_total": 0,
                    "items": [],
                    "details_truncated": False,
                }
            )
            self.audit.log_tool_call(
                request_id,
                "wb_cleanup_storage",
                risk_level="low",
            )
            return report

        planned: dict[str, list[StorageEntry]] = {name: [] for name in STORAGE_CATEGORIES}
        remaining = item_limit

        if "jobs" in selected_categories and remaining > 0:
            candidates = self._candidate_jobs(entries["jobs"], now)
            planned["jobs"] = candidates[:remaining]
            remaining -= len(planned["jobs"])
        planned_job_ids = {entry.job_id for entry in planned["jobs"] if entry.job_id}
        self._mark_task_job_protection(
            entries["tasks"], entries["jobs"], planned_job_ids
        )
        if "tasks" in selected_categories and remaining > 0:
            candidates = self._candidate_entries(entries["tasks"], "tasks", now)
            planned["tasks"] = candidates[:remaining]
            remaining -= len(planned["tasks"])

        planned_task_ids = {entry.task_id for entry in planned["tasks"] if entry.task_id}
        protected_refs = self._protected_result_refs(
            entries["jobs"], planned_job_ids, entries["tasks"], planned_task_ids
        )
        self._mark_result_protection(entries["results"], protected_refs)

        for category in STORAGE_CATEGORIES:
            if category in {"jobs", "tasks"} or category not in selected_categories or remaining <= 0:
                continue
            candidates = self._candidate_entries(entries[category], category, now)
            planned[category] = candidates[:remaining]
            remaining -= len(planned[category])

        report = self._build_report(entries, now, selected_categories, item_limit)
        report["dry_run"] = bool(dry_run)
        report["selected"] = {
            category: {
                "items": len(planned[category]),
                "bytes": sum(entry.size for entry in planned[category]),
            }
            for category in selected_categories
        }
        report["selected_total"] = sum(len(planned[name]) for name in selected_categories)
        report["selected_bytes"] = sum(
            entry.size for name in selected_categories for entry in planned[name]
        )
        report["items"] = [
            entry.public()
            for category in selected_categories
            for entry in planned[category][: self.MAX_DETAIL_ITEMS]
        ][: self.MAX_DETAIL_ITEMS]
        report["details_truncated"] = report["selected_total"] > len(report["items"])

        if dry_run:
            report["status"] = "previewed"
            report["deleted_total"] = 0
            report["deleted_bytes"] = 0
            report["failed_total"] = 0
            self.audit.log_tool_call(
                request_id,
                "wb_cleanup_storage",
                risk_level="medium",
            )
            return report

        deleted: list[StorageEntry] = []
        failures: list[dict] = []
        failed_owner_refs: set[str] = set()
        failed_job_ids: set[str] = set()

        for entry in planned["jobs"]:
            try:
                self._delete_job(entry)
                deleted.append(entry)
            except Exception as exc:  # pragma: no cover - exercised through injected failures
                if entry.job_id:
                    failed_job_ids.add(entry.job_id)
                if entry.result_ref:
                    failed_owner_refs.add(entry.result_ref)
                failures.append(self._failure(entry, exc))

        for entry in planned["tasks"]:
            if entry.job_id and entry.job_id in failed_job_ids:
                if entry.result_ref:
                    failed_owner_refs.add(entry.result_ref)
                failures.append(
                    {
                        "category": "tasks",
                        "name": entry.name,
                        "error": "Task retained because its Job cleanup failed",
                    }
                )
                continue
            try:
                self._delete_task(entry)
                deleted.append(entry)
            except Exception as exc:  # pragma: no cover - exercised through injected failures
                if entry.result_ref:
                    failed_owner_refs.add(entry.result_ref)
                failures.append(self._failure(entry, exc))

        for category in ("results", "snapshots", "trash", "logs"):
            for entry in planned[category]:
                if category == "results" and entry.name in failed_owner_refs:
                    failures.append(
                        {
                            "category": category,
                            "name": entry.name,
                            "error": "Result retained because its owning task or Job cleanup failed",
                        }
                    )
                    continue
                try:
                    self._delete_entry(entry, request_id)
                    deleted.append(entry)
                except Exception as exc:  # pragma: no cover - exercised through injected failures
                    failures.append(self._failure(entry, exc))

        report["deleted_total"] = len(deleted)
        report["deleted_bytes"] = sum(entry.size for entry in deleted)
        report["failed_total"] = len(failures)
        report["failures"] = failures[: self.MAX_DETAIL_ITEMS]
        report["failures_truncated"] = len(failures) > self.MAX_DETAIL_ITEMS
        report["status"] = "succeeded" if not failures else "partial"
        self.audit.log_tool_call(
            request_id,
            "wb_cleanup_storage",
            risk_level="high",
            exit_code=0 if not failures else 1,
        )
        return report

    def _scan_entries(self, now: float) -> dict[str, list[StorageEntry]]:
        job_entries = self._scan_jobs()
        return {
            "jobs": job_entries,
            "tasks": self._scan_tasks(),
            "results": self._scan_results(),
            "snapshots": self._scan_children(self.snapshot_dir, "snapshots"),
            "trash": self._scan_trash(),
            "logs": self._scan_logs(now),
        }

    def _scan_jobs(self) -> list[StorageEntry]:
        records = self.job_manager.storage_records()
        ids = set(records)
        ids.update(path.stem for path in self.job_dir.glob("job_*.json"))
        ids.update(path.name for path in self.job_dir.glob("job_*") if path.is_dir())
        entries: list[StorageEntry] = []
        for job_id in sorted(ids):
            metadata = records.get(job_id)
            json_path = self.job_dir / f"{job_id}.json"
            output_dir = self.job_dir / job_id
            if metadata is None and json_path.is_file():
                try:
                    metadata = json.loads(json_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    metadata = {}
            metadata = metadata or {}
            status = str(metadata.get("status", "orphaned"))
            active = status in _ACTIVE_JOB_STATUSES
            timestamp = self._number_timestamp(
                metadata.get("finished_at") or metadata.get("created_at"),
                self._latest_mtime((json_path, output_dir)),
            )
            paths = tuple(path for path in (json_path, output_dir) if path.exists())
            entries.append(
                StorageEntry(
                    category="jobs",
                    name=job_id,
                    job_id=job_id,
                    timestamp=timestamp,
                    size=sum(self._path_size(path) for path in paths),
                    protected=active,
                    protection_reason="active_job" if active else None,
                    result_ref=metadata.get("result_ref"),
                    paths=paths,
                )
            )
        return entries

    def _scan_tasks(self) -> list[StorageEntry]:
        self.task_manager.refresh_job_tasks()
        records = self.task_manager.storage_records()
        ids = set(records)
        ids.update(path.stem for path in self.task_dir.glob("task_*.json"))
        entries: list[StorageEntry] = []
        for task_id in sorted(ids):
            metadata = records.get(task_id)
            json_path = self.task_dir / f"{task_id}.json"
            if metadata is None and json_path.is_file():
                try:
                    metadata = json.loads(json_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    metadata = {}
            metadata = metadata or {}
            status = str(metadata.get("status", "interrupted"))
            active = status in ACTIVE_TASK_STATUSES
            timestamp = self._number_timestamp(
                metadata.get("finished_at") or metadata.get("created_at"),
                self._latest_mtime((json_path,)),
            )
            paths = (json_path,) if json_path.exists() else ()
            entries.append(
                StorageEntry(
                    category="tasks",
                    name=task_id,
                    task_id=task_id,
                    job_id=(
                        str(metadata.get("source_id"))
                        if metadata.get("task_type") == "job" and metadata.get("source_id")
                        else None
                    ),
                    timestamp=timestamp,
                    size=sum(self._path_size(path) for path in paths),
                    protected=active,
                    protection_reason="active_task" if active else None,
                    result_ref=metadata.get("result_ref"),
                    paths=paths,
                )
            )
        return entries

    def _scan_results(self) -> list[StorageEntry]:
        entries: list[StorageEntry] = []
        if not self.result_dir.is_dir():
            return entries
        for path in sorted(self.result_dir.iterdir(), key=lambda item: item.name):
            if not path.is_dir() or not path.name.startswith("res_"):
                continue
            manifest = path / "manifest.json"
            created_at = None
            if manifest.is_file():
                try:
                    created_at = json.loads(manifest.read_text(encoding="utf-8")).get("created_at")
                except (OSError, json.JSONDecodeError):
                    created_at = None
            entries.append(
                StorageEntry(
                    category="results",
                    name=path.name,
                    timestamp=self._number_timestamp(created_at, self._latest_mtime((path,))),
                    size=self._path_size(path),
                    paths=(path,),
                )
            )
        return entries

    def _scan_children(self, directory: Path, category: str) -> list[StorageEntry]:
        if not directory.is_dir():
            return []
        return [
            StorageEntry(
                category=category,
                name=path.name,
                timestamp=self._latest_mtime((path,)),
                size=self._path_size(path),
                paths=(path,),
            )
            for path in sorted(directory.iterdir(), key=lambda item: item.name)
        ]

    def _scan_trash(self) -> list[StorageEntry]:
        entries = self._scan_children(self.trash_dir, "trash")
        return [entry for entry in entries if entry.name != "snapshots"]

    def _scan_logs(self, now: float) -> list[StorageEntry]:
        entries = self._scan_children(self.log_dir, "logs")
        for entry in entries:
            if entry.name == "workspace-bridge.log":
                entry.protected = True
                entry.protection_reason = "active_log"
        return entries

    def _candidate_jobs(self, entries: list[StorageEntry], now: float) -> list[StorageEntry]:
        return self._sorted_candidates(entries, self.config.retention.jobs_days, now)

    def _candidate_entries(
        self,
        entries: list[StorageEntry],
        category: str,
        now: float,
    ) -> list[StorageEntry]:
        days = getattr(self.config.retention, f"{category}_days")
        return self._sorted_candidates(entries, days, now)

    @staticmethod
    def _sorted_candidates(
        entries: Iterable[StorageEntry],
        retention_days: int,
        now: float,
    ) -> list[StorageEntry]:
        cutoff = now - retention_days * 86400
        return sorted(
            (
                entry
                for entry in entries
                if not entry.protected and entry.timestamp <= cutoff
            ),
            key=lambda entry: (entry.timestamp, entry.name),
        )

    @staticmethod
    def _mark_task_job_protection(
        task_entries: list[StorageEntry],
        job_entries: list[StorageEntry],
        planned_job_ids: set[str],
    ) -> None:
        retained_job_ids = {
            entry.job_id
            for entry in job_entries
            if entry.job_id and entry.job_id not in planned_job_ids
        }
        for entry in task_entries:
            if entry.job_id in retained_job_ids and not entry.protected:
                entry.protected = True
                entry.protection_reason = "retained_job_task_reference"

    @staticmethod
    def _protected_result_refs(
        job_entries: list[StorageEntry],
        planned_job_ids: set[str | None],
        task_entries: list[StorageEntry],
        planned_task_ids: set[str | None],
    ) -> set[str]:
        refs = {
            entry.result_ref
            for entry in job_entries
            if entry.result_ref and entry.job_id not in planned_job_ids
        }
        refs.update(
            entry.result_ref
            for entry in task_entries
            if entry.result_ref and entry.task_id not in planned_task_ids
        )
        return refs

    @staticmethod
    def _mark_result_protection(entries: list[StorageEntry], protected_refs: set[str]) -> None:
        for entry in entries:
            if entry.name in protected_refs:
                entry.protected = True
                entry.protection_reason = "retained_task_or_job_reference"

    def _build_report(
        self,
        entries: dict[str, list[StorageEntry]],
        now: float,
        categories: Iterable[str],
        max_items: int | None,
    ) -> dict:
        category_names = list(categories)
        category_report = {}
        total_items = 0
        total_bytes = 0
        candidate_items = 0
        candidate_bytes = 0
        protected_items = 0
        for category in category_names:
            category_entries = entries[category]
            candidates = self._candidate_entries(category_entries, category, now)
            category_bytes = sum(entry.size for entry in category_entries)
            protected = [entry for entry in category_entries if entry.protected]
            category_report[category] = {
                "retention_days": getattr(self.config.retention, f"{category}_days"),
                "items": len(category_entries),
                "bytes": category_bytes,
                "candidates": len(candidates),
                "candidate_bytes": sum(entry.size for entry in candidates),
                "protected": len(protected),
                "oldest_timestamp": min(
                    (entry.timestamp for entry in category_entries), default=None
                ),
                "newest_timestamp": max(
                    (entry.timestamp for entry in category_entries), default=None
                ),
                "candidate_sample": [entry.public() for entry in candidates[:10]],
            }
            total_items += len(category_entries)
            total_bytes += category_bytes
            candidate_items += len(candidates)
            candidate_bytes += sum(entry.size for entry in candidates)
            protected_items += len(protected)
        return {
            "checked_at": now,
            "categories": category_report,
            "totals": {
                "items": total_items,
                "bytes": total_bytes,
                "candidates": candidate_items,
                "candidate_bytes": candidate_bytes,
                "protected": protected_items,
            },
            "policy": {
                "enabled": self.config.retention.enabled,
                "max_cleanup_items": self.config.retention.max_cleanup_items,
            },
            "requested_categories": category_names,
            "max_items": max_items,
        }

    def _delete_job(self, entry: StorageEntry) -> None:
        if not entry.job_id:
            raise RuntimeError("Job entry is missing job_id")
        current = self.job_manager.storage_records().get(entry.job_id)
        if current and current.get("status") in _ACTIVE_JOB_STATUSES:
            raise RuntimeError("Job became active and was retained")
        for path in sorted(entry.paths, key=lambda item: item.is_dir()):
            self._delete_path(path)
        self.job_manager.forget_job(entry.job_id)

    def _delete_task(self, entry: StorageEntry) -> None:
        if not entry.task_id:
            raise RuntimeError("Task entry is missing task_id")
        current = self.task_manager.storage_records().get(entry.task_id)
        if current and current.get("status") in ACTIVE_TASK_STATUSES:
            raise RuntimeError("Task became active and was retained")
        for path in entry.paths:
            self._delete_path(path)
        self.task_manager.forget_task(entry.task_id)

    def _delete_entry(self, entry: StorageEntry, request_id: str) -> None:
        snapshot_paths: list[str] = []
        if entry.category == "snapshots":
            for path in entry.paths:
                if path.is_dir() and not path.is_symlink():
                    snapshot_paths.extend(
                        str(child) for child in path.rglob("*") if child.is_file()
                    )
                else:
                    snapshot_paths.append(str(path))
        for path in entry.paths:
            self._delete_path(path)
        if entry.category == "snapshots":
            self.audit.remove_snapshot_records(snapshot_paths, request_id=request_id)
        elif entry.category == "trash":
            self.audit.remove_deleted_records(
                [str(path) for path in entry.paths], request_id=request_id
            )

    @staticmethod
    def _delete_path(path: Path) -> None:
        if not path.exists():
            return
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()

    @staticmethod
    def _failure(entry: StorageEntry, exc: Exception) -> dict:
        return {
            "category": entry.category,
            "name": entry.name,
            "error": str(exc),
        }

    def _validate_categories(self, categories: list[str] | None) -> list[str]:
        if categories is None:
            return list(STORAGE_CATEGORIES)
        if not isinstance(categories, list) or not categories:
            raise ValueError("categories must be a non-empty array")
        if not all(isinstance(item, str) for item in categories):
            raise ValueError("categories must contain only strings")
        unknown = sorted(set(categories) - set(STORAGE_CATEGORIES))
        if unknown:
            raise ValueError(f"Unknown storage categories: {', '.join(unknown)}")
        return [name for name in STORAGE_CATEGORIES if name in set(categories)]

    def _validate_max_items(self, max_items: int | None) -> int:
        value = self.config.retention.max_cleanup_items if max_items is None else max_items
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("max_items must be an integer")
        if value < 1 or value > self.config.retention.max_cleanup_items:
            raise ValueError(
                "max_items must be between 1 and "
                f"{self.config.retention.max_cleanup_items}"
            )
        return value

    @staticmethod
    def _path_size(path: Path) -> int:
        try:
            if path.is_file() or path.is_symlink():
                return path.stat().st_size
            total = 0
            for directory, _, filenames in os.walk(path):
                for name in filenames:
                    try:
                        total += (Path(directory) / name).stat().st_size
                    except OSError:
                        continue
            return total
        except OSError:
            return 0

    @staticmethod
    def _latest_mtime(paths: Iterable[Path]) -> float:
        mtimes: list[float] = []
        for path in paths:
            try:
                mtimes.append(path.stat().st_mtime)
            except OSError:
                continue
        return max(mtimes, default=time.time())

    @staticmethod
    def _number_timestamp(value: object, fallback: float) -> float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return fallback
