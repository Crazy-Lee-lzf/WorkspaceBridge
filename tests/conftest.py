from __future__ import annotations

from pathlib import Path

import pytest

from workspace_bridge.config import (
    Config,
    ExecutionConfig,
    PolicyConfig,
    RetentionConfig,
    RootConfig,
    StateConfig,
    WorkflowsConfig,
)


@pytest.fixture
def workspace_dir(tmp_path: Path) -> Path:
    path = tmp_path / "workspace"
    path.mkdir()
    return path


@pytest.fixture
def config(tmp_path: Path, workspace_dir: Path) -> Config:
    data = tmp_path / "data"
    return Config(
        state=StateConfig(
            database=str(data / "workspace-bridge.db"),
            artifact_dir=str(data / "artifacts"),
            trash_dir=str(data / "trash"),
            job_dir=str(data / "jobs"),
            task_dir=str(data / "tasks"),
            result_dir=str(data / "results"),
            log_dir=str(data / "logs"),
            pid_file=str(data / "workspace-bridge.pid"),
        ),
        execution=ExecutionConfig(default_shell="cmd.exe"),
        policy=PolicyConfig(shell_enabled=True),
        retention=RetentionConfig(
            results_days=1,
            jobs_days=1,
            tasks_days=1,
            snapshots_days=1,
            trash_days=1,
            logs_days=1,
            max_cleanup_items=100,
        ),
        workflows=WorkflowsConfig(directory=str(data / "workflows")),
        roots=[
            RootConfig(
                name="workspace",
                path=str(workspace_dir),
                permission="read-write",
                allow_process=True,
                allow_shell=True,
            )
        ],
    )
