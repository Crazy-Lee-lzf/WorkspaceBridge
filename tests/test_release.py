from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

from workspace_bridge import __version__
from workspace_bridge.config import load_config
from workspace_bridge.server import WorkspaceBridgeServer

ROOT = Path(__file__).resolve().parents[1]


def test_release_version_metadata_is_consistent() -> None:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        project = tomllib.load(handle)["project"]
    assert project["version"] == "0.2.0b1"
    assert __version__ == project["version"]
    assert isinstance(project["dependencies"], list) and project["dependencies"]
    assert project["urls"]["Repository"].endswith("/WorkspaceBridge")
    assert "Development Status :: 4 - Beta" in project["classifiers"]


def test_public_config_example_is_safe_and_loadable(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    example = (ROOT / "config" / "workspace-bridge.example.toml").read_text(encoding="utf-8")
    config_path = config_dir / "workspace-bridge.toml"
    config_path.write_text(example, encoding="utf-8")

    config = load_config(config_path)
    assert len(config.roots) == 1
    root = config.roots[0]
    assert root.permission == "read-only"
    assert root.allow_process is False
    assert root.allow_shell is False
    assert config.policy.shell_enabled is False
    assert Path(root.path) == tmp_path


def test_local_config_is_ignored_and_install_bootstraps_from_example() -> None:
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    install = (ROOT / "scripts" / "windows" / "install.cmd").read_text(encoding="utf-8")
    assert "config/workspace-bridge.toml" in ignore
    assert "workspace-bridge.example.toml" in install
    assert 'set "INSTALL_MODE=runtime"' in install
    assert 'set "INSTALL_MODE=dev"' in install
    assert 'pip install -e ".[dev]"' in install
    assert "WORKSPACEBRIDGE_PYTHON" in install
    assert ":try_python_candidate" in install
    assert "-m pip --version" in install


def test_release_builder_help_runs() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "build_release.py"), "--help"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "Build clean WorkspaceBridge release artifacts" in result.stdout


def test_capabilities_report_package_version(config) -> None:
    response = WorkspaceBridgeServer(config).dispatch(
        "req_release_version", "wb_get_capabilities", {}
    )
    assert response["ok"] is True
    assert response["result"]["version"] == __version__
