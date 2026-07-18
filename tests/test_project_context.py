from __future__ import annotations

import subprocess
from pathlib import Path

from workspace_bridge.audit import AuditLogger
from workspace_bridge.project_context import ProjectContextTools


def _git(path: Path, *args: str) -> str:
    process = subprocess.run(
        ["git", "-C", str(path), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return process.stdout.strip()


def _project(workspace_dir: Path) -> None:
    (workspace_dir / "src").mkdir()
    (workspace_dir / "docs").mkdir()
    (workspace_dir / "README.md").write_text("Project heading\n" + "R" * 200, encoding="utf-8")
    (workspace_dir / "CLAUDE.md").write_text("Instruction tail\n", encoding="utf-8")
    (workspace_dir / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    (workspace_dir / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (workspace_dir / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")
    _git(workspace_dir, "init")
    _git(workspace_dir, "config", "user.email", "test@example.com")
    _git(workspace_dir, "config", "user.name", "Test User")
    _git(workspace_dir, "add", "README.md", "CLAUDE.md", "pyproject.toml", "src/app.py", "docs/guide.md")
    _git(workspace_dir, "commit", "-m", "initial")


def test_project_context_summary_is_live_and_versioned(config, workspace_dir: Path) -> None:
    _project(workspace_dir)
    tools = ProjectContextTools(config, AuditLogger(config.state.database))

    result = tools.project_context("req_context", "workspace")

    assert result["context_version"].startswith("ctx_")
    assert len(result["context_version"]) == 28
    assert result["cache"] == {"enabled": False, "hit": False, "reason": "live_snapshot"}
    assert result["git"]["present"] is True
    assert result["git"]["dirty"] is False
    assert result["git"]["head"] == _git(workspace_dir, "rev-parse", "HEAD")
    assert {item["name"] for item in result["languages"]} == {"Python"}
    assert {item["name"] for item in result["build_systems"]} == {"Python"}
    assert any(item["path"] == "pyproject.toml" for item in result["build_files"])
    assert {item["path"] for item in result["documents"]} == {"README.md", "CLAUDE.md"}
    assert all("preview" not in item for item in result["documents"])
    assert any(item["path"] == "src" and item["type"] == "directory" for item in result["structure"])
    assert result["counts"]["files_scanned"] == 5


def test_project_context_full_and_tail_document_previews(config, workspace_dir: Path) -> None:
    _project(workspace_dir)
    tools = ProjectContextTools(config, AuditLogger(config.state.database))

    full = tools.project_context(
        "req_full", "workspace", return_mode="full", preview_chars=30
    )
    tail = tools.project_context(
        "req_tail", "workspace", return_mode="tail", preview_chars=20
    )

    readme_full = next(item for item in full["documents"] if item["path"] == "README.md")
    readme_tail = next(item for item in tail["documents"] if item["path"] == "README.md")
    assert readme_full["preview"].startswith("Project heading")
    assert len(readme_full["preview"]) == 30
    assert readme_full["preview_truncated"] is True
    assert len(readme_tail["preview"]) <= 20
    assert readme_tail["preview"].endswith("R" * 16)


def test_project_context_version_changes_with_worktree(config, workspace_dir: Path) -> None:
    _project(workspace_dir)
    tools = ProjectContextTools(config, AuditLogger(config.state.database))
    before = tools.project_context("req_before", "workspace")

    (workspace_dir / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    after = tools.project_context("req_after", "workspace")

    assert before["context_version"] != after["context_version"]
    assert after["git"]["dirty"] is True
    assert after["git"]["files"]["unstaged"] == 1


def test_project_context_non_git_and_limits(config, workspace_dir: Path) -> None:
    (workspace_dir / "main.go").write_text("package main\n", encoding="utf-8")
    tools = ProjectContextTools(config, AuditLogger(config.state.database))

    result = tools.project_context(
        "req_non_git",
        "workspace",
        max_recent_files=1,
        max_structure_entries=1,
    )

    assert result["git"] == {"enabled": True, "present": False}
    assert result["languages"] == [{"name": "Go", "files": 1}]
    assert len(result["recent_files"]) == 1
    assert len(result["structure"]) == 1


def test_project_context_rejects_invalid_limits(config) -> None:
    tools = ProjectContextTools(config, AuditLogger(config.state.database))

    for kwargs in (
        {"preview_chars": 0},
        {"max_recent_files": 101},
        {"max_structure_entries": 501},
    ):
        try:
            tools.project_context("req_invalid", "workspace", **kwargs)
        except ValueError as exc:
            assert "must be between" in str(exc)
        else:
            raise AssertionError("expected invalid limit to fail")
