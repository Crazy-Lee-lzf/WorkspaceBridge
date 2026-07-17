from pathlib import Path

from workspace_bridge import cli


class FakeProcess:
    def __init__(self, command_line: list[str]) -> None:
        self._command_line = command_line

    def cmdline(self) -> list[str]:
        return self._command_line


def test_process_matches_instance_requires_matching_config(monkeypatch, tmp_path: Path) -> None:
    expected = (tmp_path / "expected.toml").resolve()
    other = (tmp_path / "other.toml").resolve()
    monkeypatch.setattr(cli, "process_alive", lambda pid: True)
    monkeypatch.setattr(
        cli.psutil,
        "Process",
        lambda pid: FakeProcess(["python", "-m", "workspace_bridge.server", "--config", str(expected)]),
    )

    assert cli.process_matches_instance(123, expected) is True
    assert cli.process_matches_instance(123, other) is False


def test_command_stop_refuses_pid_mismatch(monkeypatch, config, tmp_path: Path) -> None:
    config_path = tmp_path / "workspace-bridge.toml"
    Path(config.state.pid_file).parent.mkdir(parents=True, exist_ok=True)
    Path(config.state.pid_file).write_text("123", encoding="ascii")
    stopped: list[int] = []
    monkeypatch.setattr(cli, "process_alive", lambda pid: True)
    monkeypatch.setattr(cli, "process_matches_instance", lambda pid, path: False)
    monkeypatch.setattr(cli, "stop_process_tree", stopped.append)

    assert cli.command_stop(config_path, config) == 2
    assert stopped == []
