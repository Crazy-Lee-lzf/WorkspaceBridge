from pathlib import Path

from workspace_bridge.config import load_config


def test_load_config_resolves_relative_state_paths(tmp_path: Path) -> None:
    workspace = tmp_path / "code"
    workspace.mkdir()
    config_path = tmp_path / "workspace-bridge.toml"
    config_path.write_text(
        """
[server]
port = 27677

[state]
database = "data/state.db"
artifact_dir = "data/artifacts"
trash_dir = "data/trash"
job_dir = "data/jobs"
log_dir = "data/logs"
pid_file = "data/service.pid"

[workflows]
directory = "configured-workflows"

[[roots]]
name = "workspace"
path = "code"
""".strip(),
        encoding="utf-8",
    )
    config = load_config(config_path)
    assert config.server.port == 27677
    assert Path(config.state.database) == tmp_path / "data" / "state.db"
    assert Path(config.roots[0].path) == workspace
    assert Path(config.state.artifact_dir).is_dir()
    assert Path(config.workflows.directory) == tmp_path / "configured-workflows"
    assert Path(config.workflows.directory).is_dir()
