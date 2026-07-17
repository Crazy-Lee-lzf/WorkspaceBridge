from pathlib import Path

import pytest

from workspace_bridge.approvals import audit_command
from workspace_bridge.security.guards import PathGuard


def test_path_guard_accepts_path_inside_root(config, workspace_dir: Path) -> None:
    guard = PathGuard(config)
    assert Path(guard.resolve("workspace", "project/file.txt")) == workspace_dir / "project" / "file.txt"


def test_path_guard_rejects_parent_escape(config) -> None:
    guard = PathGuard(config)
    with pytest.raises(ValueError):
        guard.resolve("workspace", "../outside.txt")


def test_command_audit_allows_normal_development_command() -> None:
    assert audit_command("python -m pytest")[0] is True


def test_command_audit_blocks_disk_format() -> None:
    allowed, reason = audit_command("format C: /Q")
    assert allowed is False
    assert reason
