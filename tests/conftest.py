from __future__ import annotations

from pathlib import Path

import pytest

from workspace_bridge.config import Config, ExecutionConfig, RootConfig, StateConfig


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
            result_dir=str(data / "results"),
            log_dir=str(data / "logs"),
            pid_file=str(data / "workspace-bridge.pid"),
        ),
        execution=ExecutionConfig(default_shell="cmd.exe"),
        roots=[RootConfig(name="workspace", path=str(workspace_dir))],
    )
