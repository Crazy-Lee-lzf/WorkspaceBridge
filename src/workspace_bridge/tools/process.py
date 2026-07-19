"""Process and shell execution for WorkspaceBridge."""

from __future__ import annotations

import locale
import os
import subprocess
import time
from pathlib import Path
from typing import Optional

import psutil

from ..approvals import audit_command, summarize_command
from ..audit import AuditLogger
from ..config import Config
from ..environment import normalized_environment
from ..output import (
    DEFAULT_TAIL_CHARS,
    format_process_output,
    validate_positive_limit,
    validate_return_mode,
)
from ..results import ResultStore
from ..schemas import ErrorCode
from ..security.guards import PathGuard

_SENSITIVE_ENV_MARKERS = ("PASSWORD", "SECRET", "TOKEN", "AUTH", "PRIVATE_KEY", "SSH_")
_WINDOWS_ENV_KEYS = (
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
)
_POSIX_ENV_KEYS = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR")


def _decode_output(data: bytes) -> str:
    for encoding in ("utf-8", locale.getpreferredencoding(False), "gb18030"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _terminate_process_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
    except psutil.Error:
        return
    children = parent.children(recursive=True)
    for process in children:
        try:
            process.terminate()
        except psutil.Error:
            pass
    try:
        parent.terminate()
    except psutil.Error:
        pass
    _, alive = psutil.wait_procs(children + [parent], timeout=2)
    for process in alive:
        try:
            process.kill()
        except psutil.Error:
            pass


class ProcessTools:
    """Secure process execution within configured roots."""

    RESULT_REF_THRESHOLD_CHARS = 1000

    def __init__(
        self, config: Config, audit: AuditLogger, result_store: ResultStore | None = None
    ):
        self.config = config
        self.audit = audit
        self.guard = PathGuard(config)
        self.result_store = result_store

    def require_process_allowed(self, root: str) -> None:
        """Validate that executable process launch is permitted for one root."""
        root_cfg = self.config.get_root_by_name(root)
        if root_cfg is None:
            raise ValueError(f"Unknown root: {root}")
        if not root_cfg.allow_process:
            raise ValueError(f"Process execution not allowed on root '{root}'")

    def require_shell_allowed(self, root: str) -> None:
        """Validate global and per-root shell policy before launching a shell."""
        if not self.config.policy.shell_enabled:
            raise ValueError("Shell execution is disabled in configuration")
        root_cfg = self.config.get_root_by_name(root)
        if root_cfg is None:
            raise ValueError(f"Unknown root: {root}")
        if not root_cfg.allow_shell:
            raise ValueError(f"Shell execution not allowed on root '{root}'")
        self.require_process_allowed(root)

    def _environment(self, work_dir: str, overrides: Optional[dict] = None) -> dict[str, str]:
        keys = _WINDOWS_ENV_KEYS if os.name == "nt" else _POSIX_ENV_KEYS
        env = {key: value for key in keys if (value := os.environ.get(key)) is not None}
        env = normalized_environment(env)
        env.setdefault("HOME", work_dir)
        env["WORKSPACE_BRIDGE_ROOT"] = work_dir
        if overrides:
            for key, value in overrides.items():
                upper = key.upper()
                if any(marker in upper for marker in _SENSITIVE_ENV_MARKERS):
                    continue
                env[str(key)] = str(value)
        return env

    @staticmethod
    def _popen_options() -> dict:
        if os.name == "nt":
            return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        return {"start_new_session": True}

    def _run(self, request_id: str, tool_name: str, cmd: list[str], root: str,
             cwd: str, timeout_sec: int, env: Optional[dict], risk: str,
             return_mode: str, tail_chars: int) -> dict:
        validate_return_mode(return_mode)
        validate_positive_limit(
            tail_chars,
            "tail_chars",
            max(
                self.config.execution.max_stdout_chars,
                self.config.execution.max_stderr_chars,
            ),
        )
        self.require_process_allowed(root)

        work_dir = self.guard.resolve(root, cwd or ".")
        if not os.path.isdir(work_dir):
            raise ValueError(f"Working directory not found: {cwd or '.'}")

        timeout = min(max(1, int(timeout_sec)), self.config.execution.max_timeout_sec)
        command_summary = summarize_command(subprocess.list2cmdline(cmd))
        start = time.time()

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=work_dir,
                env=self._environment(work_dir, env),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **self._popen_options(),
            )
            try:
                stdout_data, stderr_data = proc.communicate(timeout=timeout)
                exit_code = int(proc.returncode or 0)
                timed_out = False
            except subprocess.TimeoutExpired:
                _terminate_process_tree(proc.pid)
                stdout_data, stderr_data = proc.communicate()
                exit_code = -1
                timed_out = True
        except Exception as exc:
            duration_ms = int((time.time() - start) * 1000)
            self.audit.log_tool_call(
                request_id, tool_name, root=root, relative_path=cwd,
                command_summary=command_summary, risk_level=risk, exit_code=-1,
                duration_ms=duration_ms, error_code=ErrorCode.PROCESS_ERROR.value,
            )
            return format_process_output(
                exit_code=-1,
                stdout="",
                stderr=f"Process error: {exc}",
                duration_ms=duration_ms,
                timed_out=False,
                return_mode=return_mode,
                tail_chars=tail_chars,
                max_stdout_chars=self.config.execution.max_stdout_chars,
                max_stderr_chars=self.config.execution.max_stderr_chars,
            )

        duration_ms = int((time.time() - start) * 1000)
        stdout_text = _decode_output(stdout_data)
        stderr_text = _decode_output(stderr_data)
        if timed_out:
            stderr_text = (stderr_text + "\n" if stderr_text else "") + f"Process timed out after {timeout}s"

        self.audit.log_tool_call(
            request_id, tool_name, root=root, relative_path=cwd,
            command_summary=command_summary, risk_level=risk, exit_code=exit_code,
            duration_ms=duration_ms,
            error_code=ErrorCode.TIMEOUT.value if timed_out else None,
        )
        result = format_process_output(
            exit_code=exit_code,
            stdout=stdout_text,
            stderr=stderr_text,
            duration_ms=duration_ms,
            timed_out=timed_out,
            return_mode=return_mode,
            tail_chars=tail_chars,
            max_stdout_chars=self.config.execution.max_stdout_chars,
            max_stderr_chars=self.config.execution.max_stderr_chars,
        )
        self._attach_result_reference(
            request_id,
            tool_name,
            result,
            stdout_text,
            stderr_text,
            command_summary,
        )
        return result

    def _attach_result_reference(
        self,
        request_id: str,
        tool_name: str,
        result: dict,
        stdout: str,
        stderr: str,
        command_summary: str,
    ) -> None:
        if self.result_store is None:
            return
        incomplete = result["stdout_truncated"] or result["stderr_truncated"]
        if not incomplete or len(stdout) + len(stderr) < self.RESULT_REF_THRESHOLD_CHARS:
            return
        created = self.result_store.create(
            request_id,
            tool_name,
            {"stdout": stdout, "stderr": stderr},
            metadata={
                "exit_code": result["exit_code"],
                "duration_ms": result["duration_ms"],
                "timed_out": result["timed_out"],
                "command_summary": command_summary,
            },
        )
        if created:
            result["result_ref"] = created["result_ref"]
            result["result_entries"] = [item["name"] for item in created["entries"]]
            result["result_storage_truncated"] = created["storage_truncated"]

    def run_process(self, request_id: str, executable: str, args: list[str],
                    root: str = "workspace", cwd: str = "", timeout_sec: int = 120,
                    env: Optional[dict] = None, return_mode: str = "full",
                    tail_chars: int = DEFAULT_TAIL_CHARS) -> dict:
        executable_name = Path(executable).name.lower()
        risk = "medium" if executable_name in {
            "python", "python.exe", "python3", "node", "node.exe", "cmd.exe",
            "powershell.exe", "pwsh.exe", "bash", "bash.exe",
        } else "low"
        return self._run(
            request_id, "wb_run_process", [executable, *args], root, cwd,
            timeout_sec, env, risk, return_mode, tail_chars,
        )

    def run_shell(self, request_id: str, command: str, root: str = "workspace",
                  cwd: str = "", timeout_sec: int = 120,
                  return_mode: str = "full",
                  tail_chars: int = DEFAULT_TAIL_CHARS) -> dict:
        self.require_shell_allowed(root)

        allowed, reason = audit_command(command)
        if not allowed:
            self.audit.log_tool_call(
                request_id, "wb_run_shell", root=root, relative_path=cwd,
                command_summary=summarize_command(command), risk_level="high",
                error_code=ErrorCode.DANGEROUS_COMMAND.value,
            )
            raise ValueError(f"Command rejected: {reason}")

        shell = self.config.execution.default_shell
        shell_name = Path(shell).name.lower()
        if shell_name in {"cmd", "cmd.exe"}:
            cmd = [shell, "/d", "/s", "/c", command]
        elif shell_name in {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}:
            cmd = [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command]
        else:
            cmd = [shell, "-lc", command]
        return self._run(
            request_id, "wb_run_shell", cmd, root, cwd, timeout_sec, None, "high",
            return_mode, tail_chars,
        )
