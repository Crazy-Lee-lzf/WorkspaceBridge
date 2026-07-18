"""Built-in, audited WorkspaceBridge project workflows."""

from __future__ import annotations

import fnmatch
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from .audit import AuditLogger
from .config import Config
from .output import DEFAULT_TAIL_CHARS, tail_text, validate_positive_limit, validate_return_mode
from .security.guards import PathGuard

DispatchCallable = Callable[[str, str, dict], dict]


class WorkflowRunner:
    """Run fixed server-side workflows without accepting arbitrary workflow definitions."""

    WORKFLOW_NAMES = ("project-preflight", "verify-changes", "git-preflight")
    _CONFLICT_CODES = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
    _SENSITIVE_PATTERNS = (
        ".env",
        ".env.*",
        "*.pem",
        "*.key",
        "*.p12",
        "*.pfx",
        "*.kdbx",
        "id_rsa*",
        "id_ed25519*",
        "*credential*",
        "*secret*",
        "config/workspace-bridge.toml",
    )
    _SAFE_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
    _RUNTIME_PATTERNS = (
        "data/**",
        ".venv/**",
        "venv/**",
        "**/__pycache__/**",
        ".pytest_cache/**",
        ".ruff_cache/**",
        "node_modules/**",
        "dist/**",
        "build/**",
        "*.log",
        "*.tmp",
        "*.pid",
        ".coverage",
        "coverage.xml",
    )

    def __init__(self, config: Config, audit: AuditLogger, dispatch: DispatchCallable) -> None:
        self.config = config
        self.audit = audit
        self.dispatch = dispatch
        self.guard = PathGuard(config)

    def run(self, request_id: str, params: dict) -> dict:
        workflow = params.get("workflow")
        if workflow not in self.WORKFLOW_NAMES:
            allowed = ", ".join(self.WORKFLOW_NAMES)
            raise ValueError(f"workflow must be one of: {allowed}")
        root = params.get("root", "workspace")
        path = params.get("path", "")
        mode = validate_return_mode(params.get("return_mode", "summary"))
        tail_chars = validate_positive_limit(
            params.get("tail_chars", DEFAULT_TAIL_CHARS),
            "tail_chars",
            max(self.config.execution.max_stdout_chars, self.config.execution.max_stderr_chars),
        )
        timeout_sec = validate_positive_limit(
            params.get("timeout_sec", 300),
            "timeout_sec",
            self.config.execution.max_timeout_sec,
        )
        run_ruff = self._boolean(params, "run_ruff", True)
        run_pytest = self._boolean(params, "run_pytest", True)
        include_doctor = self._boolean(params, "include_doctor", False)
        real = self.guard.resolve(root, path or ".")
        if not os.path.isdir(real):
            raise ValueError(f"Not a directory: {path}")

        started = time.perf_counter()
        workflow_id = f"workflow_{uuid.uuid4().hex[:12]}"
        if workflow == "project-preflight":
            result = self._project_preflight(request_id, root, path, mode, tail_chars)
            risk = "low"
        elif workflow == "git-preflight":
            result = self._git_preflight(request_id, root, path, mode, tail_chars)
            risk = "low"
        else:
            root_config = self.config.get_root_by_name(root)
            if root_config is None:
                raise ValueError(f"Unknown root: {root}")
            if not root_config.allow_process:
                raise ValueError(f"Process execution not allowed on root '{root}'")
            result = self._verify_changes(
                request_id,
                root,
                path,
                real,
                mode,
                tail_chars,
                timeout_sec,
                run_ruff,
                run_pytest,
                include_doctor,
            )
            risk = "medium"

        duration_ms = int((time.perf_counter() - started) * 1000)
        result.update(
            {
                "workflow_id": workflow_id,
                "workflow": workflow,
                "root": root,
                "path": path,
                "return_mode": mode,
                "duration_ms": duration_ms,
            }
        )
        self.audit.log_tool_call(
            request_id,
            "wb_run_workflow",
            root=root,
            relative_path=path,
            command_summary=workflow,
            risk_level=risk,
            duration_ms=duration_ms,
        )
        return result

    @staticmethod
    def _boolean(params: dict, name: str, default: bool) -> bool:
        value = params.get(name, default)
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a boolean")
        return value

    def _child(self, request_id: str, step_id: str, tool: str, arguments: dict) -> dict:
        return self.dispatch(f"{request_id}:workflow:{step_id}", tool, arguments)

    @staticmethod
    def _tool_step(step_id: str, tool: str, response: dict, required: bool = True) -> dict:
        step = {
            "id": step_id,
            "tool": tool,
            "required": required,
            "duration_ms": response.get("duration_ms", 0),
        }
        if response.get("ok"):
            step["status"] = "passed"
        else:
            step["status"] = "failed"
            step["errors"] = response.get("errors", [])
        return step

    @staticmethod
    def _process_step(step_id: str, response: dict, required: bool = True) -> dict:
        step = WorkflowRunner._tool_step(step_id, "wb_run_process", response, required)
        if not response.get("ok"):
            return step
        result = response.get("result") or {}
        passed = result.get("exit_code") == 0 and not result.get("timed_out", False)
        step.update(
            {
                "status": "passed" if passed else "failed",
                "exit_code": result.get("exit_code"),
                "timed_out": result.get("timed_out", False),
                "duration_ms": result.get("duration_ms", step["duration_ms"]),
                "last_stdout_line": result.get("last_stdout_line", ""),
                "last_stderr_line": result.get("last_stderr_line", ""),
                "stdout": result.get("stdout", ""),
                "stderr": result.get("stderr", ""),
                "stdout_chars": result.get("stdout_chars", 0),
                "stderr_chars": result.get("stderr_chars", 0),
            }
        )
        return step

    @staticmethod
    def _step_summary(step: dict) -> dict:
        keys = (
            "id",
            "tool",
            "required",
            "status",
            "duration_ms",
            "exit_code",
            "timed_out",
            "last_stdout_line",
            "last_stderr_line",
            "skip_reason",
        )
        return {key: step[key] for key in keys if key in step}

    @staticmethod
    def _failed_step(step: dict, tail_chars: int) -> dict:
        result = WorkflowRunner._step_summary(step)
        if "errors" in step:
            result["errors"] = step["errors"]
        if step.get("stdout"):
            result["stdout"] = tail_text(step["stdout"], tail_chars)
        if step.get("stderr"):
            result["stderr"] = tail_text(step["stderr"], tail_chars)
        return result

    def _project_preflight(
        self, request_id: str, root: str, path: str, mode: str, tail_chars: int
    ) -> dict:
        list_response = self._child(
            request_id,
            "list-directory",
            "wb_list_directory",
            {"root": root, "path": path, "max_entries": 100},
        )
        inspect_response = self._child(
            request_id,
            "inspect-project",
            "wb_inspect_project",
            {
                "root": root,
                "path": path,
                "return_mode": "full",
                "preview_chars": 2000,
            },
        )
        git_response = self._child(
            request_id,
            "git-status",
            "wb_git_status",
            {"root": root, "path": path},
        )
        log_response = None
        if git_response.get("ok"):
            log_response = self._child(
                request_id,
                "git-log",
                "wb_git_log",
                {"root": root, "path": path, "max_count": 5},
            )

        steps = [
            self._tool_step("list-directory", "wb_list_directory", list_response),
            self._tool_step("inspect-project", "wb_inspect_project", inspect_response),
            self._tool_step("git-status", "wb_git_status", git_response, required=False),
        ]
        if log_response is not None:
            steps.append(self._tool_step("git-log", "wb_git_log", log_response, required=False))

        required_failed = any(step["required"] and step["status"] == "failed" for step in steps)
        optional_failed = any(not step["required"] and step["status"] == "failed" for step in steps)
        status = "failed" if required_failed else "partial" if optional_failed else "passed"
        issues = []
        for step in steps:
            if step["status"] == "failed":
                issues.append(
                    {
                        "code": f"{step['id']}_failed",
                        "severity": "error" if step["required"] else "warning",
                        "message": f"Workflow step failed: {step['id']}",
                    }
                )

        listing = list_response.get("result") or {}
        inspection = inspect_response.get("result") or {}
        git_status = git_response.get("result") if git_response.get("ok") else None
        git_log = log_response.get("result") if log_response and log_response.get("ok") else None
        entries = sorted(
            listing.get("entries", []),
            key=lambda item: (not item.get("is_dir", False), str(item.get("name", "")).lower()),
        )
        documents = inspection.get("documents", {})
        summary = {
            "project": {
                "directory": inspection.get("directory", path or root),
                "languages": inspection.get("languages", []),
                "build_files": inspection.get("build_files", []),
                "top_level_files": inspection.get("file_count", 0),
                "top_level_directories": inspection.get("dir_count", 0),
                "large_files": len(inspection.get("large_files", [])),
                "documents": documents,
            },
            "git": {
                "available": git_status is not None,
                "branch_info": (git_status or {}).get("branch_info"),
                "dirty": (git_status or {}).get("dirty"),
                "changed_files": len((git_status or {}).get("changed_files", [])),
                "recent_commits": (git_log or {}).get("count", 0),
            },
            "top_level_entries": len(entries),
            "top_level_truncated": listing.get("truncated", False),
        }
        result = {
            "status": status,
            "summary": summary,
            "issues": issues,
            "steps": [self._step_summary(step) for step in steps],
        }
        if mode == "full":
            result["details"] = {
                "inspection": inspection,
                "git_status": git_status,
                "git_log": git_log,
                "top_level": entries,
            }
        elif mode == "tail":
            preview_limit = min(tail_chars, 2000)
            result["details"] = {
                "document_tails": {
                    name: tail_text(inspection.get(name) or "", preview_limit)
                    if inspection.get(name) is not None
                    else None
                    for name in ("readme", "claude_md", "agents_md")
                },
                "changed_files": (git_status or {}).get("changed_files", [])[-20:],
                "recent_commits": (git_log or {}).get("commits", [])[-5:],
                "top_level": entries[:30],
            }
        elif mode == "errors":
            result["steps"] = [
                self._failed_step(step, tail_chars) for step in steps if step["status"] == "failed"
            ]
        return result

    def _verify_changes(
        self,
        request_id: str,
        root: str,
        path: str,
        real: str,
        mode: str,
        tail_chars: int,
        timeout_sec: int,
        run_ruff: bool,
        run_pytest: bool,
        include_doctor: bool,
    ) -> dict:
        inspect_response = self._child(
            request_id,
            "inspect-project",
            "wb_inspect_project",
            {"root": root, "path": path, "return_mode": "summary"},
        )
        inspect_step = self._tool_step(
            "inspect-project", "wb_inspect_project", inspect_response, required=False
        )
        inspection = inspect_response.get("result") or {}
        build_files = {str(name).lower() for name in inspection.get("build_files", [])}
        python_project = bool(
            build_files.intersection({"pyproject.toml", "setup.py", "requirements.txt"})
            or Path(real, "tests").is_dir()
        )

        git_response = self._child(
            request_id,
            "git-status",
            "wb_git_status",
            {"root": root, "path": path},
        )
        git_step = self._tool_step("git-status", "wb_git_status", git_response, required=False)
        if not git_response.get("ok"):
            git_step["status"] = "skipped"
            git_step["skip_reason"] = "No Git repository was detected"
            git_step.pop("errors", None)
        steps = [inspect_step, git_step]
        if git_response.get("ok"):
            for step_id, args in (
                ("git-diff-check", ["diff", "--check"]),
                ("git-staged-diff-check", ["diff", "--cached", "--check"]),
            ):
                response = self._child(
                    request_id,
                    step_id,
                    "wb_run_process",
                    {
                        "root": root,
                        "cwd": path,
                        "executable": "git",
                        "args": args,
                        "timeout_sec": min(timeout_sec, 120),
                        "return_mode": "tail",
                        "tail_chars": tail_chars,
                    },
                )
                steps.append(self._process_step(step_id, response))
        else:
            steps.append(
                {
                    "id": "git-diff-check",
                    "tool": "wb_run_process",
                    "required": False,
                    "status": "skipped",
                    "skip_reason": "No Git repository was detected",
                }
            )

        if run_ruff and python_project:
            response = self._child(
                request_id,
                "ruff",
                "wb_run_process",
                {
                    "root": root,
                    "cwd": path,
                    "executable": sys.executable,
                    "args": ["-m", "ruff", "check", "."],
                    "timeout_sec": timeout_sec,
                    "return_mode": "tail",
                    "tail_chars": tail_chars,
                },
            )
            steps.append(self._process_step("ruff", response))
        else:
            steps.append(
                {
                    "id": "ruff",
                    "tool": "wb_run_process",
                    "required": False,
                    "status": "skipped",
                    "skip_reason": "Disabled or no Python project detected",
                }
            )

        if run_pytest and python_project:
            response = self._child(
                request_id,
                "pytest",
                "wb_run_process",
                {
                    "root": root,
                    "cwd": path,
                    "executable": sys.executable,
                    "args": ["-m", "pytest", "-q"],
                    "timeout_sec": timeout_sec,
                    "return_mode": "tail",
                    "tail_chars": tail_chars,
                },
            )
            steps.append(self._process_step("pytest", response))
        else:
            steps.append(
                {
                    "id": "pytest",
                    "tool": "wb_run_process",
                    "required": False,
                    "status": "skipped",
                    "skip_reason": "Disabled or no Python project detected",
                }
            )

        if include_doctor:
            doctor = self._doctor_command(real)
            if doctor is None:
                steps.append(
                    {
                        "id": "doctor",
                        "tool": "wb_run_process",
                        "required": False,
                        "status": "skipped",
                        "skip_reason": "No supported built-in doctor path was found",
                    }
                )
            else:
                executable, args = doctor
                response = self._child(
                    request_id,
                    "doctor",
                    "wb_run_process",
                    {
                        "root": root,
                        "cwd": path,
                        "executable": executable,
                        "args": args,
                        "timeout_sec": timeout_sec,
                        "return_mode": "tail",
                        "tail_chars": tail_chars,
                    },
                )
                steps.append(self._process_step("doctor", response))

        failed = [step for step in steps if step["status"] == "failed"]
        passed = [step for step in steps if step["status"] == "passed"]
        skipped = [step for step in steps if step["status"] == "skipped"]
        verification_steps = [
            step for step in steps if step["id"] not in {"inspect-project", "git-status"}
        ]
        verification_passed = any(step["status"] == "passed" for step in verification_steps)
        status = "failed" if failed else "passed" if verification_passed else "partial"
        issues = [
            {
                "code": f"{step['id']}_failed",
                "severity": "error",
                "message": step.get("last_stderr_line")
                or step.get("last_stdout_line")
                or f"Verification failed: {step['id']}",
            }
            for step in failed
        ]
        if not verification_passed and not failed:
            issues.append(
                {
                    "code": "no_verification_checks",
                    "severity": "warning",
                    "message": "No supported verification commands were executed",
                }
            )
        result = {
            "status": status,
            "summary": {
                "passed": status == "passed",
                "python_project": python_project,
                "checks": {
                    "total": len(steps),
                    "passed": len(passed),
                    "failed": len(failed),
                    "skipped": len(skipped),
                },
            },
            "issues": issues,
            "steps": [self._step_summary(step) for step in steps],
        }
        if mode == "full":
            result["details"] = {"checks": steps}
        elif mode == "tail":
            result["details"] = {
                "checks": [
                    self._failed_step(step, tail_chars)
                    if step["status"] == "failed"
                    else {
                        **self._step_summary(step),
                        **(
                            {"stdout": tail_text(step.get("stdout", ""), tail_chars)}
                            if step.get("stdout")
                            else {}
                        ),
                        **(
                            {"stderr": tail_text(step.get("stderr", ""), tail_chars)}
                            if step.get("stderr")
                            else {}
                        ),
                    }
                    for step in steps
                ]
            }
        elif mode == "errors":
            result["steps"] = [self._failed_step(step, tail_chars) for step in failed]
        return result

    def _doctor_command(self, real: str) -> tuple[str, list[str]] | None:
        windows_doctor = Path(real) / "scripts" / "windows" / "doctor.cmd"
        if windows_doctor.is_file() and os.name == "nt":
            shell = self.config.execution.default_shell
            shell_name = Path(shell).name.lower()
            relative = str(windows_doctor.relative_to(real))
            if shell_name in {"cmd", "cmd.exe"}:
                return shell, ["/d", "/s", "/c", relative]
            if shell_name in {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}:
                return shell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-File", relative]
        posix_doctor = Path(real) / "scripts" / "doctor.sh"
        if posix_doctor.is_file() and os.name != "nt":
            return "bash", [str(posix_doctor.relative_to(real))]
        return None

    def _git_preflight(
        self, request_id: str, root: str, path: str, mode: str, tail_chars: int
    ) -> dict:
        status_response = self._child(
            request_id,
            "git-status",
            "wb_git_status",
            {"root": root, "path": path},
        )
        status_step = self._tool_step("git-status", "wb_git_status", status_response)
        if not status_response.get("ok"):
            return {
                "status": "failed",
                "summary": {"ready_for_commit": False, "safe_to_commit_staged": False},
                "issues": [
                    {
                        "code": "git_status_failed",
                        "severity": "error",
                        "message": "Git repository status could not be read",
                    }
                ],
                "steps": [self._failed_step(status_step, tail_chars)],
            }

        git_status = status_response.get("result") or {}
        repository = git_status.get("repository")
        changed_lines = git_status.get("changed_files", [])
        categorized = self._categorize_status(changed_lines)
        command_steps = [
            self._git_command("unstaged-whitespace", repository, ["diff", "--check"]),
            self._git_command(
                "staged-whitespace", repository, ["diff", "--cached", "--check"]
            ),
            self._git_command("unstaged-numstat", repository, ["diff", "--numstat"]),
            self._git_command(
                "staged-numstat", repository, ["diff", "--cached", "--numstat"]
            ),
        ]
        steps = [status_step, *command_steps]
        unstaged_stats = self._parse_numstat(command_steps[2].get("stdout", ""))
        staged_stats = self._parse_numstat(command_steps[3].get("stdout", ""))
        all_paths = sorted(
            set(
                categorized["staged"]
                + categorized["unstaged"]
                + categorized["untracked"]
                + categorized["conflicts"]
            )
        )
        staged_sensitive, staged_runtime = self._suspicious_paths(categorized["staged"])
        all_sensitive, all_runtime = self._suspicious_paths(all_paths)
        unstaged_whitespace = command_steps[0].get("stdout", "") or command_steps[0].get(
            "stderr", ""
        )
        staged_whitespace = command_steps[1].get("stdout", "") or command_steps[1].get(
            "stderr", ""
        )
        safe_staged = bool(categorized["staged"]) and not any(
            (
                categorized["conflicts"],
                staged_whitespace.strip(),
                staged_sensitive,
                staged_runtime,
            )
        )
        ready = safe_staged and not categorized["unstaged"] and not categorized["untracked"]

        issues = []
        if not categorized["staged"]:
            issues.append(
                {
                    "code": "no_staged_files",
                    "severity": "warning",
                    "message": "No staged files are ready to commit",
                }
            )
        if categorized["unstaged"]:
            issues.append(
                {
                    "code": "unstaged_files",
                    "severity": "warning",
                    "message": f"{len(categorized['unstaged'])} unstaged path(s) require review",
                }
            )
        if categorized["untracked"]:
            issues.append(
                {
                    "code": "untracked_files",
                    "severity": "warning",
                    "message": f"{len(categorized['untracked'])} untracked path(s) require review",
                }
            )
        if categorized["conflicts"]:
            issues.append(
                {
                    "code": "merge_conflicts",
                    "severity": "error",
                    "message": f"{len(categorized['conflicts'])} conflicted path(s) detected",
                }
            )
        for step in command_steps[2:]:
            if step["status"] == "failed":
                issues.append(
                    {
                        "code": f"{step['id']}_failed",
                        "severity": "error",
                        "message": step.get("last_stderr_line")
                        or f"Git preflight step failed: {step['id']}",
                    }
                )
        if unstaged_whitespace.strip() or staged_whitespace.strip():
            issues.append(
                {
                    "code": "whitespace_errors",
                    "severity": "error",
                    "message": "Git diff whitespace errors were detected",
                }
            )
        if all_sensitive:
            issues.append(
                {
                    "code": "sensitive_paths",
                    "severity": "error" if staged_sensitive else "warning",
                    "message": f"{len(all_sensitive)} sensitive-looking path(s) detected",
                    "paths": all_sensitive[:20],
                }
            )
        if all_runtime:
            issues.append(
                {
                    "code": "runtime_artifacts",
                    "severity": "error" if staged_runtime else "warning",
                    "message": f"{len(all_runtime)} runtime/generated path(s) detected",
                    "paths": all_runtime[:20],
                }
            )

        summary = {
            "repository": repository,
            "branch_info": git_status.get("branch_info"),
            "dirty": git_status.get("dirty", False),
            "ready_for_commit": ready,
            "safe_to_commit_staged": safe_staged,
            "files": {key: len(value) for key, value in categorized.items()},
            "staged_diff": staged_stats,
            "unstaged_diff": unstaged_stats,
            "whitespace_errors": {
                "staged": bool(staged_whitespace.strip()),
                "unstaged": bool(unstaged_whitespace.strip()),
            },
            "suspicious": {
                "sensitive": len(all_sensitive),
                "runtime_artifacts": len(all_runtime),
            },
        }
        status = "failed" if any(issue["severity"] == "error" for issue in issues) else "passed"
        result = {
            "status": status,
            "summary": summary,
            "issues": issues,
            "steps": [self._step_summary(step) for step in steps],
        }
        details = {
            "files": categorized,
            "sensitive_paths": all_sensitive,
            "runtime_artifacts": all_runtime,
            "staged_whitespace": staged_whitespace,
            "unstaged_whitespace": unstaged_whitespace,
        }
        if mode == "full":
            result["details"] = details
        elif mode == "tail":
            result["details"] = {
                "files": {key: value[-20:] for key, value in categorized.items()},
                "sensitive_paths": all_sensitive[-20:],
                "runtime_artifacts": all_runtime[-20:],
                "staged_whitespace": tail_text(staged_whitespace, tail_chars),
                "unstaged_whitespace": tail_text(unstaged_whitespace, tail_chars),
            }
        elif mode == "errors":
            result["steps"] = [
                self._failed_step(step, tail_chars) for step in steps if step["status"] == "failed"
            ]
        return result

    @staticmethod
    def _git_command(step_id: str, repository: str, args: list[str]) -> dict:
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                ["git", "-C", repository, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            status = "passed" if completed.returncode == 0 else "failed"
            return {
                "id": step_id,
                "tool": "git",
                "required": True,
                "status": status,
                "exit_code": completed.returncode,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "stdout": completed.stdout,
                "stderr": completed.stderr,
                "last_stdout_line": WorkflowRunner._last_line(completed.stdout),
                "last_stderr_line": WorkflowRunner._last_line(completed.stderr),
            }
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "id": step_id,
                "tool": "git",
                "required": True,
                "status": "failed",
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "stderr": str(exc),
                "last_stderr_line": str(exc),
            }

    @staticmethod
    def _last_line(value: str) -> str:
        for line in reversed(value.splitlines()):
            if line.strip():
                return line.strip()[-500:]
        return ""

    @classmethod
    def _categorize_status(cls, lines: list[str]) -> dict[str, list[str]]:
        result = {"staged": [], "unstaged": [], "untracked": [], "conflicts": []}
        for line in lines:
            if len(line) < 3:
                continue
            code = line[:2]
            path = line[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            path = path.strip('"')
            if code == "??":
                result["untracked"].append(path)
                continue
            if code in cls._CONFLICT_CODES:
                result["conflicts"].append(path)
            if code[0] not in {" ", "?"}:
                result["staged"].append(path)
            if code[1] not in {" ", "?"}:
                result["unstaged"].append(path)
        return {key: sorted(set(value)) for key, value in result.items()}

    @staticmethod
    def _parse_numstat(value: str) -> dict:
        files = 0
        insertions = 0
        deletions = 0
        binary_files = 0
        for line in value.splitlines():
            parts = line.split("\t", 2)
            if len(parts) < 3:
                continue
            files += 1
            if parts[0] == "-" or parts[1] == "-":
                binary_files += 1
                continue
            try:
                insertions += int(parts[0])
                deletions += int(parts[1])
            except ValueError:
                continue
        return {
            "files": files,
            "insertions": insertions,
            "deletions": deletions,
            "binary_files": binary_files,
        }

    @classmethod
    def _suspicious_paths(cls, paths: list[str]) -> tuple[list[str], list[str]]:
        sensitive = []
        runtime = []
        for raw_path in paths:
            normalized = raw_path.replace("\\", "/").lower()
            while normalized.startswith("./"):
                normalized = normalized[2:]
            basename = normalized.rsplit("/", 1)[-1]
            if (
                basename not in cls._SAFE_ENV_TEMPLATES
                and cls._matches(normalized, basename, cls._SENSITIVE_PATTERNS)
            ):
                sensitive.append(raw_path)
            if cls._matches(normalized, basename, cls._RUNTIME_PATTERNS):
                runtime.append(raw_path)
        return sorted(set(sensitive)), sorted(set(runtime))

    @staticmethod
    def _matches(path: str, basename: str, patterns: tuple[str, ...]) -> bool:
        return any(fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(basename, pattern) for pattern in patterns)
