import subprocess
from pathlib import Path

from workspace_bridge.server import WorkspaceBridgeServer
from workspace_bridge.workflows import WorkflowRunner


def _git(repository: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repository), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _initialize_repository(repository: Path) -> None:
    _git(repository, "init")
    _git(repository, "config", "user.email", "tests@example.com")
    _git(repository, "config", "user.name", "WorkspaceBridge Tests")
    (repository / "README.md").write_text("# Test Project\n\nProject instructions.\n", encoding="utf-8")
    (repository / "pyproject.toml").write_text("[project]\nname = 'workflow-fixture'\n", encoding="utf-8")
    (repository / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repository, "add", "README.md", "pyproject.toml", "module.py")
    _git(repository, "commit", "-m", "initial")


def test_project_preflight_returns_compact_context(config, workspace_dir: Path) -> None:
    _initialize_repository(workspace_dir)
    server = WorkspaceBridgeServer(config)

    response = server.dispatch(
        "req_project_preflight",
        "wb_run_workflow",
        {
            "workflow": "project-preflight",
            "root": "workspace",
            "return_mode": "summary",
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["status"] == "passed"
    assert result["summary"]["project"]["languages"] == ["python"]
    assert result["summary"]["project"]["documents"]["readme"]["present"] is True
    assert result["summary"]["git"]["available"] is True
    assert result["summary"]["git"]["dirty"] is False


def test_verify_changes_passes_then_detects_whitespace(config, workspace_dir: Path) -> None:
    _initialize_repository(workspace_dir)
    server = WorkspaceBridgeServer(config)
    arguments = {
        "workflow": "verify-changes",
        "root": "workspace",
        "return_mode": "errors",
        "run_ruff": False,
        "run_pytest": False,
        "timeout_sec": 20,
    }

    clean = server.dispatch("req_verify_clean", "wb_run_workflow", arguments)
    assert clean["ok"] is True
    assert clean["result"]["status"] == "passed"
    assert clean["result"]["summary"]["checks"]["failed"] == 0

    (workspace_dir / "module.py").write_text("VALUE = 2    \n", encoding="utf-8")
    dirty = server.dispatch("req_verify_dirty", "wb_run_workflow", arguments)

    assert dirty["ok"] is True
    assert dirty["result"]["status"] == "failed"
    failed_ids = {step["id"] for step in dirty["result"]["steps"]}
    assert "git-diff-check" in failed_ids
    assert any(issue["code"] == "git-diff-check_failed" for issue in dirty["result"]["issues"])


def test_git_preflight_categorizes_and_flags_paths(config, workspace_dir: Path) -> None:
    _initialize_repository(workspace_dir)
    (workspace_dir / ".env").write_text("TOKEN=test-only\n", encoding="utf-8")
    _git(workspace_dir, "add", ".env")
    (workspace_dir / "module.py").write_text("VALUE = 3\n", encoding="utf-8")
    (workspace_dir / "scratch.log").write_text("runtime\n", encoding="utf-8")
    server = WorkspaceBridgeServer(config)

    response = server.dispatch(
        "req_git_preflight",
        "wb_run_workflow",
        {
            "workflow": "git-preflight",
            "root": "workspace",
            "return_mode": "full",
        },
    )

    assert response["ok"] is True
    result = response["result"]
    assert result["status"] == "failed"
    assert result["summary"]["ready_for_commit"] is False
    assert result["summary"]["safe_to_commit_staged"] is False
    assert ".env" in result["details"]["files"]["staged"]
    assert "module.py" in result["details"]["files"]["unstaged"]
    assert "scratch.log" in result["details"]["files"]["untracked"]
    assert ".env" in result["details"]["sensitive_paths"]
    assert "scratch.log" in result["details"]["runtime_artifacts"]


def test_unknown_workflow_is_rejected(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_unknown_workflow",
        "wb_run_workflow",
        {"workflow": "custom-script", "root": "workspace"},
    )

    assert response["ok"] is False
    assert response["errors"][0]["code"] == "INVALID_PARAMS"


def test_verify_non_git_without_supported_checks_is_partial(config) -> None:
    server = WorkspaceBridgeServer(config)
    response = server.dispatch(
        "req_verify_non_git",
        "wb_run_workflow",
        {
            "workflow": "verify-changes",
            "root": "workspace",
            "run_ruff": False,
            "run_pytest": False,
        },
    )

    assert response["ok"] is True
    assert response["result"]["status"] == "partial"
    assert any(
        issue["code"] == "no_verification_checks" for issue in response["result"]["issues"]
    )
    git_step = next(
        step for step in response["result"]["steps"] if step["id"] == "git-status"
    )
    assert git_step["status"] == "skipped"


def test_env_templates_are_not_flagged_as_secrets() -> None:
    sensitive, runtime = WorkflowRunner._suspicious_paths(
        [".env", ".env.example", ".env.sample", ".env.template"]
    )

    assert sensitive == [".env"]
    assert runtime == []
