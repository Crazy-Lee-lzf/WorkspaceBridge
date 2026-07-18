"""Compact output helpers shared by high-volume WorkspaceBridge tools."""

from __future__ import annotations

from typing import Any

RETURN_MODES = ("full", "summary", "tail", "errors")
DEFAULT_TAIL_CHARS = 4000
DEFAULT_TAIL_RESULTS = 20
DEFAULT_PREVIEW_CHARS = 1000


def validate_return_mode(value: str) -> str:
    if value not in RETURN_MODES:
        allowed = ", ".join(RETURN_MODES)
        raise ValueError(f"return_mode must be one of: {allowed}")
    return value


def validate_positive_limit(value: int, name: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < 1 or value > maximum:
        raise ValueError(f"{name} must be between 1 and {maximum}")
    return value


def text_line_count(value: str) -> int:
    return len(value.splitlines())


def last_nonempty_line(value: str, limit: int = 500) -> str:
    for line in reversed(value.splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped[-limit:]
    return ""


def tail_text(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    marker = "...\n"
    if limit <= len(marker):
        return value[-limit:]
    return marker + value[-(limit - len(marker)):]


def format_process_output(
    *,
    exit_code: int,
    stdout: str,
    stderr: str,
    duration_ms: int,
    timed_out: bool,
    return_mode: str,
    tail_chars: int,
    max_stdout_chars: int,
    max_stderr_chars: int,
) -> dict[str, Any]:
    mode = validate_return_mode(return_mode)
    tail_limit = validate_positive_limit(
        tail_chars,
        "tail_chars",
        max(max_stdout_chars, max_stderr_chars),
    )
    stdout_chars = len(stdout)
    stderr_chars = len(stderr)
    result: dict[str, Any] = {
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "timed_out": timed_out,
        "return_mode": mode,
        "stdout_chars": stdout_chars,
        "stderr_chars": stderr_chars,
        "stdout_lines": text_line_count(stdout),
        "stderr_lines": text_line_count(stderr),
        "last_stdout_line": last_nonempty_line(stdout),
        "last_stderr_line": last_nonempty_line(stderr),
    }

    returned_stdout = ""
    returned_stderr = ""
    if mode == "full":
        returned_stdout = stdout[:max_stdout_chars]
        returned_stderr = stderr[:max_stderr_chars]
    elif mode == "tail":
        returned_stdout = tail_text(stdout, min(tail_limit, max_stdout_chars))
        returned_stderr = tail_text(stderr, min(tail_limit, max_stderr_chars))
    elif mode == "errors":
        if exit_code != 0 or timed_out:
            returned_stdout = tail_text(stdout, min(tail_limit, max_stdout_chars))
        if stderr:
            returned_stderr = tail_text(stderr, min(tail_limit, max_stderr_chars))

    result.update(
        {
            "stdout": returned_stdout,
            "stderr": returned_stderr,
            "stdout_truncated": len(returned_stdout) < stdout_chars,
            "stderr_truncated": len(returned_stderr) < stderr_chars,
            "stdout_returned_chars": len(returned_stdout),
            "stderr_returned_chars": len(returned_stderr),
        }
    )
    return result
