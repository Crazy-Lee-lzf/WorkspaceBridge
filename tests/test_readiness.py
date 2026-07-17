import os
from pathlib import Path

from workspace_bridge.server import WorkspaceBridgeServer, readiness_checks


def prepare_state(config) -> None:
    for value in (
        config.state.artifact_dir,
        config.state.trash_dir,
        config.state.job_dir,
        config.state.log_dir,
    ):
        Path(value).mkdir(parents=True, exist_ok=True)
    Path(config.state.pid_file).parent.mkdir(parents=True, exist_ok=True)
    Path(config.state.pid_file).write_text(str(os.getpid()), encoding="ascii")


def test_readiness_checks_validate_state_and_roots(config) -> None:
    prepare_state(config)
    WorkspaceBridgeServer(config)

    assert all(readiness_checks(config).values())

    Path(config.roots[0].path).rmdir()
    assert readiness_checks(config)["roots"] is False
