"""Configuration loading for WorkspaceBridge."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib


class RootConfig(BaseModel):
    name: str
    path: str
    permission: Literal["read-only", "read-write"] = "read-only"
    allow_process: bool = False
    allow_shell: bool = False


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 27677
    transport: str = "streamable-http"
    log_level: str = "info"


class StateConfig(BaseModel):
    database: str = "data/workspace-bridge.db"
    artifact_dir: str = "data/artifacts"
    trash_dir: str = "data/trash"
    job_dir: str = "data/jobs"
    task_dir: str = "data/tasks"
    result_dir: str = "data/results"
    log_dir: str = "data/logs"
    pid_file: str = "data/workspace-bridge.pid"


class ExecutionConfig(BaseModel):
    max_timeout_sec: int = 1800
    max_stdout_chars: int = 50000
    max_stderr_chars: int = 50000
    max_parallel_jobs: int = 3
    kill_process_tree_on_timeout: bool = True
    default_shell: str = "cmd.exe"


class LimitsConfig(BaseModel):
    max_read_file_mb: int = 10
    max_write_file_mb: int = 50
    max_archive_mb: int = 2048
    max_directory_entries: int = 5000
    max_result_mb: int = 100


class PolicyConfig(BaseModel):
    snapshot_before_write: bool = True
    trash_instead_of_delete: bool = True
    shell_enabled: bool = False


class RetentionConfig(BaseModel):
    enabled: bool = True
    results_days: int = Field(default=14, ge=1)
    jobs_days: int = Field(default=14, ge=1)
    tasks_days: int = Field(default=14, ge=1)
    snapshots_days: int = Field(default=30, ge=1)
    trash_days: int = Field(default=30, ge=1)
    logs_days: int = Field(default=14, ge=1)
    max_cleanup_items: int = Field(default=1000, ge=1, le=10000)


class GitConfig(BaseModel):
    enabled: bool = True
    allow_commit: bool = False
    allow_push: bool = False
    allow_force: bool = False


class WorkflowsConfig(BaseModel):
    enabled: bool = True
    directory: str = "workflows"
    max_definitions: int = Field(default=100, ge=1, le=500)
    max_file_kb: int = Field(default=256, ge=1, le=1024)
    max_inputs: int = Field(default=20, ge=1, le=100)
    max_input_chars: int = Field(default=50000, ge=1000, le=1000000)


class Config(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    state: StateConfig = Field(default_factory=StateConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    git: GitConfig = Field(default_factory=GitConfig)
    workflows: WorkflowsConfig = Field(default_factory=WorkflowsConfig)
    roots: list[RootConfig] = Field(default_factory=list)

    def get_root_by_name(self, name: str) -> RootConfig | None:
        return next((root for root in self.roots if root.name == name), None)


def _resolve_path(value: str, base_dir: Path) -> str:
    expanded = os.path.expanduser(os.path.expandvars(value))
    path = Path(expanded)
    if not path.is_absolute():
        path = base_dir / path
    return str(path.resolve())


def load_config(path: str | os.PathLike[str]) -> Config:
    config_path = Path(path).expanduser().resolve()
    with config_path.open("rb") as handle:
        raw = tomllib.load(handle)

    config = Config(**raw)
    base_dir = config_path.parent

    for field in ("database", "artifact_dir", "trash_dir", "job_dir", "task_dir", "result_dir", "log_dir", "pid_file"):
        setattr(config.state, field, _resolve_path(getattr(config.state, field), base_dir))

    config.workflows.directory = _resolve_path(config.workflows.directory, base_dir)

    for root in config.roots:
        root.path = _resolve_path(root.path, base_dir)

    if not config.roots:
        raise ValueError("At least one [[roots]] entry is required")

    _ensure_dirs(config)
    return config


def _ensure_dirs(config: Config) -> None:
    Path(config.state.database).parent.mkdir(parents=True, exist_ok=True)
    for value in (config.state.artifact_dir, config.state.trash_dir, config.state.job_dir, config.state.task_dir, config.state.result_dir, config.state.log_dir):
        Path(value).mkdir(parents=True, exist_ok=True)
    Path(config.state.pid_file).parent.mkdir(parents=True, exist_ok=True)
    Path(config.workflows.directory).mkdir(parents=True, exist_ok=True)
