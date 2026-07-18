import sys

import pytest

from workspace_bridge.audit import AuditLogger
from workspace_bridge.tools.process import ProcessTools


def test_run_process_with_explicit_arguments(config) -> None:
    tools = ProcessTools(config, AuditLogger(config.state.database))
    result = tools.run_process(
        "req_process", sys.executable, ["-c", "print('process-ok')"],
        root="workspace", timeout_sec=10,
    )
    assert result["exit_code"] == 0
    assert "process-ok" in result["stdout"]
    assert result["return_mode"] == "full"


def test_run_shell_with_cmd(config) -> None:
    tools = ProcessTools(config, AuditLogger(config.state.database))
    result = tools.run_shell("req_shell", "echo shell-ok", root="workspace", timeout_sec=10)
    assert result["exit_code"] == 0
    assert "shell-ok" in result["stdout"]


def test_process_summary_omits_output_but_keeps_metrics(config) -> None:
    tools = ProcessTools(config, AuditLogger(config.state.database))
    result = tools.run_process(
        "req_summary",
        sys.executable,
        ["-c", "print('first'); print('last')"],
        root="workspace",
        timeout_sec=10,
        return_mode="summary",
    )
    assert result["exit_code"] == 0
    assert result["stdout"] == ""
    assert result["stderr"] == ""
    assert result["stdout_chars"] > 0
    assert result["stdout_lines"] == 2
    assert result["last_stdout_line"] == "last"
    assert result["stdout_truncated"] is True


def test_process_tail_is_bounded_and_returns_end(config) -> None:
    tools = ProcessTools(config, AuditLogger(config.state.database))
    result = tools.run_process(
        "req_tail",
        sys.executable,
        ["-c", "print('abcdefghijklmnopqrstuvwxyz')"],
        root="workspace",
        timeout_sec=10,
        return_mode="tail",
        tail_chars=12,
    )
    assert result["exit_code"] == 0
    assert len(result["stdout"]) <= 12
    assert result["stdout"].rstrip().endswith("z")
    assert result["stdout_truncated"] is True


def test_process_errors_mode_returns_failure_tails(config) -> None:
    tools = ProcessTools(config, AuditLogger(config.state.database))
    result = tools.run_process(
        "req_errors",
        sys.executable,
        [
            "-c",
            "import sys; print('stdout-value'); print('stderr-value', file=sys.stderr); raise SystemExit(3)",
        ],
        root="workspace",
        timeout_sec=10,
        return_mode="errors",
        tail_chars=100,
    )
    assert result["exit_code"] == 3
    assert "stdout-value" in result["stdout"]
    assert "stderr-value" in result["stderr"]


def test_invalid_process_return_mode_is_rejected_before_execution(config) -> None:
    tools = ProcessTools(config, AuditLogger(config.state.database))
    with pytest.raises(ValueError, match="return_mode"):
        tools.run_process(
            "req_invalid",
            sys.executable,
            ["-c", "raise SystemExit(99)"],
            root="workspace",
            return_mode="invalid",
        )
