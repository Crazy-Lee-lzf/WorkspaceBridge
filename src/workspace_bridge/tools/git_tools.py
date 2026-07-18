"""Git tools: status, diff, log (read-only in v1)."""

from __future__ import annotations

import os
import subprocess
from typing import Optional

from ..audit import AuditLogger
from ..config import Config
from ..output import DEFAULT_TAIL_CHARS, tail_text, validate_positive_limit, validate_return_mode
from ..results import ResultStore
from ..security.guards import PathGuard


class GitTools:
    """Read-only git operations."""

    RESULT_REF_THRESHOLD_CHARS = 1000

    def __init__(
        self, config: Config, audit: AuditLogger, result_store: ResultStore | None = None
    ):
        self.config = config
        self.audit = audit
        self.guard = PathGuard(config)
        self.result_store = result_store

    def _find_git_root(self, root: str, path: str) -> str:
        """Find the git repository root for a given path."""
        real = self.guard.resolve(root, path)
        # Walk up to find .git
        current = real if os.path.isdir(real) else os.path.dirname(real)
        while current and current != "/":
            if os.path.isdir(os.path.join(current, ".git")):
                return current
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        raise ValueError(f"No git repository found at or above: {path}")

    def _check_enabled(self) -> None:
        if not self.config.git.enabled:
            raise ValueError("Git operations are disabled in configuration")

    def git_status(self, request_id: str, root: str, path: str = "") -> dict:
        self._check_enabled()
        repo = self._find_git_root(root, path)
        try:
            proc = subprocess.run(
                ["git", "-C", repo, "status", "--porcelain", "--branch"],
                capture_output=True, text=True, timeout=30,
            )
        except subprocess.TimeoutExpired:
            raise ValueError("Git status timed out")

        lines = proc.stdout.strip().split("\n")
        branch_info = ""
        changed = []
        for line in lines:
            if line.startswith("## "):
                branch_info = line[3:]
            elif line.strip():
                changed.append(line)

        self.audit.log_tool_call(request_id, "wb_git_status", root=root,
                                 relative_path=path, risk_level="low")
        return {
            "repository": repo,
            "branch_info": branch_info,
            "changed_files": changed,
            "dirty": len(changed) > 0,
        }

    def git_diff(self, request_id: str, root: str, path: str = "",
                 staged: bool = False, file_path: Optional[str] = None,
                 return_mode: str = "full",
                 tail_chars: int = DEFAULT_TAIL_CHARS) -> dict:
        mode = validate_return_mode(return_mode)
        limit = validate_positive_limit(
            tail_chars, "tail_chars", self.config.execution.max_stdout_chars
        )
        self._check_enabled()
        repo = self._find_git_root(root, path)
        cmd = ["git", "-C", repo, "diff"]
        if staged:
            cmd.append("--staged")
        if file_path:
            # Validate file_path is within the repo
            validated = self.guard.resolve(root, file_path)
            cmd.append("--")
            cmd.append(validated)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise ValueError("Git diff timed out")

        diff_text = proc.stdout
        files_changed = sum(line.startswith("diff --git ") for line in diff_text.splitlines())
        insertions = sum(
            line.startswith("+") and not line.startswith("+++")
            for line in diff_text.splitlines()
        )
        deletions = sum(
            line.startswith("-") and not line.startswith("---")
            for line in diff_text.splitlines()
        )
        if mode == "full":
            returned_diff = diff_text[: self.config.execution.max_stdout_chars]
        elif mode == "tail":
            returned_diff = tail_text(diff_text, limit)
        else:
            returned_diff = ""

        self.audit.log_tool_call(request_id, "wb_git_diff", root=root,
                                 relative_path=path, risk_level="low")
        result = {
            "repository": repo,
            "staged": staged,
            "return_mode": mode,
            "has_changes": bool(diff_text),
            "files_changed": files_changed,
            "insertions": insertions,
            "deletions": deletions,
            "diff_chars": len(diff_text),
            "diff_lines": len(diff_text.splitlines()),
            "diff": returned_diff,
            "returned_chars": len(returned_diff),
            "truncated": len(returned_diff) < len(diff_text),
        }
        if (
            self.result_store is not None
            and result["truncated"]
            and len(diff_text) >= self.RESULT_REF_THRESHOLD_CHARS
        ):
            created = self.result_store.create(
                request_id,
                "wb_git_diff",
                {"diff": diff_text},
                metadata={"repository": repo, "staged": staged, "file_path": file_path},
            )
            if created:
                result["result_ref"] = created["result_ref"]
                result["result_entries"] = ["diff"]
                result["result_storage_truncated"] = created["storage_truncated"]
        return result

    def git_log(self, request_id: str, root: str, path: str = "",
                max_count: int = 20) -> dict:
        self._check_enabled()
        repo = self._find_git_root(root, path)
        cmd = ["git", "-C", repo, "log",
               f"--max-count={max_count}",
               "--format=%H|%ai|%an|%s"]

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            raise ValueError("Git log timed out")

        commits = []
        for line in proc.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("|", 3)
            if len(parts) >= 4:
                commits.append({
                    "hash": parts[0],
                    "date": parts[1],
                    "author": parts[2],
                    "subject": parts[3],
                })

        self.audit.log_tool_call(request_id, "wb_git_log", root=root,
                                 relative_path=path, risk_level="low")
        return {"repository": repo, "commits": commits, "count": len(commits)}
