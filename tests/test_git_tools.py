import subprocess
from pathlib import Path

from workspace_bridge.audit import AuditLogger
from workspace_bridge.results import ResultStore
from workspace_bridge.tools.git_tools import GitTools


def _prepare_diff_repo(workspace_dir: Path) -> None:
    subprocess.run(["git", "init"], cwd=workspace_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "core.autocrlf", "false"],
        cwd=workspace_dir,
        check=True,
        capture_output=True,
    )
    target = workspace_dir / "demo.txt"
    target.write_text("one\n", encoding="utf-8")
    subprocess.run(["git", "add", "demo.txt"], cwd=workspace_dir, check=True, capture_output=True)
    target.write_text("one\ntwo\n", encoding="utf-8")


def test_git_diff_compact_modes(config, workspace_dir: Path) -> None:
    _prepare_diff_repo(workspace_dir)
    tools = GitTools(config, AuditLogger(config.state.database))

    summary = tools.git_diff("req_git_summary", "workspace", return_mode="summary")
    tail = tools.git_diff(
        "req_git_tail", "workspace", return_mode="tail", tail_chars=80,
    )
    full = tools.git_diff("req_git_full", "workspace")
    errors = tools.git_diff("req_git_errors", "workspace", return_mode="errors")

    assert summary["has_changes"] is True
    assert summary["files_changed"] == 1
    assert summary["insertions"] == 1
    assert summary["deletions"] == 0
    assert summary["diff"] == ""
    assert summary["truncated"] is True
    assert len(tail["diff"]) <= 80
    assert "+two" in tail["diff"]
    assert "diff --git" in full["diff"]
    assert errors["diff"] == ""



def test_git_diff_summary_creates_result_reference(config, workspace_dir: Path) -> None:
    _prepare_diff_repo(workspace_dir)
    target = workspace_dir / "demo.txt"
    target.write_text("one\n" + "changed-value\n" * 300, encoding="utf-8")
    audit = AuditLogger(config.state.database)
    store = ResultStore(config, audit)
    tools = GitTools(config, audit, store)

    result = tools.git_diff("req_git_ref", "workspace", return_mode="summary")

    assert result["result_ref"].startswith("res_")
    content = store.read_result(
        "req_read_git_ref", result["result_ref"], "diff", max_chars=200
    )
    assert "diff --git" in content["content"]
