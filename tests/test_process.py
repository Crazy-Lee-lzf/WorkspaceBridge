import sys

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


def test_run_shell_with_cmd(config) -> None:
    tools = ProcessTools(config, AuditLogger(config.state.database))
    result = tools.run_shell("req_shell", "echo shell-ok", root="workspace", timeout_sec=10)
    assert result["exit_code"] == 0
    assert "shell-ok" in result["stdout"]
