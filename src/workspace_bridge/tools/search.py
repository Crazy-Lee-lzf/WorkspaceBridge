"""Cross-platform file search and project inspection tools."""

from __future__ import annotations

import fnmatch
import json
import os
import shutil
import subprocess
from pathlib import Path

from ..audit import AuditLogger
from ..config import Config
from ..output import (
    DEFAULT_PREVIEW_CHARS,
    DEFAULT_TAIL_RESULTS,
    tail_text,
    validate_positive_limit,
    validate_return_mode,
)
from ..results import ResultStore
from ..security.guards import PathGuard

_SKIP_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    "build",
    "dist",
}

_TEXT_EXTENSIONS = {
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx",
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".java", ".cs",
    ".rs", ".go", ".lua", ".uc", ".ini", ".cfg", ".conf", ".toml",
    ".yaml", ".yml", ".json", ".xml", ".html", ".css", ".scss",
    ".md", ".rst", ".txt", ".cmd", ".bat", ".ps1", ".sh", ".cmake",
}


class SearchTools:
    """File search and project inspection within allowed roots."""

    RESULT_REF_THRESHOLD_CHARS = 1000

    def __init__(
        self, config: Config, audit: AuditLogger, result_store: ResultStore | None = None
    ):
        self.config = config
        self.audit = audit
        self.guard = PathGuard(config)
        self.result_store = result_store

    def find_files(
        self,
        request_id: str,
        root: str,
        pattern: str = "*",
        path: str = "",
        max_results: int = 200,
    ) -> dict:
        real = self.guard.resolve(root, path)
        if not os.path.isdir(real):
            raise ValueError(f"Not a directory: {path}")

        requested = min(max(1, int(max_results)), self.config.limits.max_directory_entries)
        results: list[dict] = []
        matched_total = 0
        base_depth = len(Path(real).parts)

        for directory, dirnames, filenames in os.walk(real):
            depth = len(Path(directory).parts) - base_depth
            dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRECTORIES]
            if depth >= 10:
                dirnames.clear()
            for name in filenames:
                if not fnmatch.fnmatch(name, pattern):
                    continue
                matched_total += 1
                if len(results) >= requested:
                    continue
                full_path = os.path.join(directory, name)
                try:
                    stat = os.stat(full_path)
                except OSError:
                    continue
                results.append(
                    {
                        "path": os.path.relpath(full_path, real),
                        "size": stat.st_size,
                        "modified": stat.st_mtime,
                    }
                )

        self.audit.log_tool_call(
            request_id,
            "wb_find_files",
            root=root,
            relative_path=path,
            risk_level="low",
        )
        return {
            "root": root,
            "path": path,
            "pattern": pattern,
            "results": results,
            "count": len(results),
            "matched_total": matched_total,
            "truncated": matched_total > len(results),
        }

    def search_text(
        self,
        request_id: str,
        root: str,
        query: str,
        path: str = "",
        max_results: int = 100,
        case_sensitive: bool = False,
        return_mode: str = "full",
        tail_results: int = DEFAULT_TAIL_RESULTS,
    ) -> dict:
        validate_return_mode(return_mode)
        validate_positive_limit(tail_results, "tail_results", 5000)
        real = self.guard.resolve(root, path)
        if not os.path.exists(real):
            raise ValueError(f"Path not found: {path}")
        requested = min(max(1, int(max_results)), 5000)

        rg_path = shutil.which("rg")
        if rg_path:
            results, truncated = self._search_with_ripgrep(
                rg_path,
                real,
                query,
                requested,
                case_sensitive,
            )
            tool = "rg"
        else:
            results, truncated = self._search_with_python(
                real,
                query,
                requested,
                case_sensitive,
            )
            tool = "python"

        self.audit.log_tool_call(
            request_id,
            "wb_search_text",
            root=root,
            relative_path=path,
            risk_level="low",
        )
        return self._format_search_result(
            request_id,
            {
                "root": root,
                "path": path,
                "query": query,
                "results": results,
                "count": len(results),
                "truncated": truncated,
                "tool": tool,
            },
            return_mode,
            tail_results,
        )

    def _format_search_result(
        self, request_id: str, result: dict, return_mode: str, tail_results: int
    ) -> dict:
        mode = validate_return_mode(return_mode)
        limit = validate_positive_limit(tail_results, "tail_results", 5000)
        matches = result.pop("results")
        file_counts: dict[str, int] = {}
        for match in matches:
            file_name = str(match.get("file", ""))
            file_counts[file_name] = file_counts.get(file_name, 0) + 1
        result["return_mode"] = mode
        result["matched_files"] = len(file_counts)
        if mode != "full":
            result["file_counts"] = [
                {"file": file_name, "matches": count}
                for file_name, count in sorted(
                    file_counts.items(), key=lambda item: (-item[1], item[0])
                )[:50]
            ]
        if mode == "full":
            returned = matches
        elif mode == "tail":
            returned = matches[-limit:]
        else:
            returned = []
        result["results"] = returned
        result["returned_count"] = len(returned)
        result["omitted_count"] = len(matches) - len(returned)
        result["source_truncated"] = result["truncated"]
        serialized = "".join(
            json.dumps(match, ensure_ascii=False, separators=(",", ":")) + "\n"
            for match in matches
        )
        incomplete = result["omitted_count"] > 0 or result["source_truncated"]
        if (
            self.result_store is not None
            and incomplete
            and len(serialized) >= self.RESULT_REF_THRESHOLD_CHARS
        ):
            created = self.result_store.create(
                request_id,
                "wb_search_text",
                {"matches": serialized},
                metadata={
                    "root": result["root"],
                    "path": result["path"],
                    "query": result["query"],
                    "count": result["count"],
                },
                source_truncated=result["source_truncated"],
            )
            if created:
                result["result_ref"] = created["result_ref"]
                result["result_entries"] = ["matches"]
                result["result_format"] = "jsonl"
                result["result_storage_truncated"] = created["storage_truncated"]
        return result

    @staticmethod
    def _search_with_ripgrep(
        executable: str,
        target: str,
        query: str,
        max_results: int,
        case_sensitive: bool,
    ) -> tuple[list[dict], bool]:
        command = [
            executable,
            "--json",
            "--line-number",
            "--no-messages",
            "--hidden",
            "--glob",
            "!.git/**",
            "--glob",
            "!.venv/**",
            "--glob",
            "!node_modules/**",
        ]
        if not case_sensitive:
            command.append("--ignore-case")
        command.extend([query, target])

        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            assert process.stdout is not None
            results: list[dict] = []
            truncated = False
            for raw_line in process.stdout:
                try:
                    event = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "match":
                    continue
                data = event["data"]
                path_text = data["path"].get("text", "")
                line_text = data["lines"].get("text", "").rstrip("\r\n")
                results.append(
                    {
                        "file": os.path.relpath(path_text, target)
                        if os.path.isdir(target)
                        else os.path.basename(path_text),
                        "line": data.get("line_number", 0),
                        "content": line_text[:500],
                    }
                )
                if len(results) >= max_results:
                    truncated = True
                    process.terminate()
                    break
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            return results, truncated
        except OSError:
            return SearchTools._search_with_python(
                target,
                query,
                max_results,
                case_sensitive,
            )

    @staticmethod
    def _search_with_python(
        target: str,
        query: str,
        max_results: int,
        case_sensitive: bool,
    ) -> tuple[list[dict], bool]:
        needle = query if case_sensitive else query.casefold()
        target_path = Path(target)
        files = [target_path] if target_path.is_file() else SearchTools._iter_text_files(target_path)
        results: list[dict] = []

        for file_path in files:
            try:
                if file_path.stat().st_size > 10 * 1024 * 1024:
                    continue
                with file_path.open("r", encoding="utf-8", errors="replace") as handle:
                    for line_number, line in enumerate(handle, 1):
                        haystack = line if case_sensitive else line.casefold()
                        if needle not in haystack:
                            continue
                        results.append(
                            {
                                "file": os.path.relpath(file_path, target_path)
                                if target_path.is_dir()
                                else file_path.name,
                                "line": line_number,
                                "content": line.rstrip("\r\n")[:500],
                            }
                        )
                        if len(results) >= max_results:
                            return results, True
            except (OSError, UnicodeError):
                continue
        return results, False

    @staticmethod
    def _iter_text_files(root: Path):
        for directory, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRECTORIES]
            for name in filenames:
                file_path = Path(directory) / name
                if file_path.suffix.lower() in _TEXT_EXTENSIONS or file_path.suffix == "":
                    yield file_path

    def inspect_project(self, request_id: str, root: str, path: str = "",
                        return_mode: str = "full",
                        preview_chars: int = DEFAULT_PREVIEW_CHARS) -> dict:
        validate_return_mode(return_mode)
        validate_positive_limit(preview_chars, "preview_chars", 2000)
        real = self.guard.resolve(root, path)
        if not os.path.isdir(real):
            raise ValueError(f"Not a directory: {path}")

        result = {
            "directory": path or root,
            "git_status": None,
            "build_files": [],
            "readme": None,
            "claude_md": None,
            "agents_md": None,
            "large_files": [],
            "languages": [],
            "file_count": 0,
            "dir_count": 0,
        }
        languages: set[str] = set()

        build_file_languages = {
            "pyproject.toml": "python",
            "setup.py": "python",
            "requirements.txt": "python",
            "package.json": "javascript/typescript",
            "tsconfig.json": "javascript/typescript",
            "cargo.toml": "rust",
            "go.mod": "go",
            "cmakelists.txt": "c/c++",
            "makefile": "c/c++",
            "dockerfile": "docker",
        }

        try:
            for entry in os.scandir(real):
                name = entry.name
                lowered = name.lower()
                if entry.is_dir(follow_symlinks=False):
                    result["dir_count"] += 1
                    continue
                result["file_count"] += 1
                if lowered in build_file_languages:
                    result["build_files"].append(name)
                    languages.add(build_file_languages[lowered])
                if lowered.startswith("readme"):
                    result["readme"] = self._read_preview(entry.path)
                elif lowered == "claude.md":
                    result["claude_md"] = self._read_preview(entry.path)
                elif lowered == "agents.md":
                    result["agents_md"] = self._read_preview(entry.path)
                try:
                    size = entry.stat(follow_symlinks=False).st_size
                    if size > 1024 * 1024:
                        result["large_files"].append(
                            {"name": name, "size_mb": round(size / (1024 * 1024), 2)}
                        )
                except OSError:
                    pass
        except PermissionError:
            pass

        if os.path.isdir(os.path.join(real, ".git")):
            result["git_status"] = self._git_status(real)
        result["languages"] = sorted(languages)

        self.audit.log_tool_call(
            request_id,
            "wb_inspect_project",
            root=root,
            relative_path=path,
            risk_level="low",
        )
        return self._format_project_result(result, return_mode, preview_chars)

    @staticmethod
    def _format_project_result(result: dict, return_mode: str, preview_chars: int) -> dict:
        mode = validate_return_mode(return_mode)
        limit = validate_positive_limit(preview_chars, "preview_chars", 2000)
        previews = {
            "readme": result.pop("readme"),
            "claude_md": result.pop("claude_md"),
            "agents_md": result.pop("agents_md"),
        }
        result["return_mode"] = mode
        result["documents"] = {
            name: {"present": content is not None, "chars": len(content or "")}
            for name, content in previews.items()
        }
        if mode == "full":
            result.update(previews)
        elif mode == "tail":
            result.update(
                {
                    name: tail_text(content, limit) if content is not None else None
                    for name, content in previews.items()
                }
            )
        return result

    @staticmethod
    def _read_preview(path: str) -> str | None:
        try:
            return Path(path).read_text(encoding="utf-8", errors="replace")[:2000]
        except OSError:
            return None

    @staticmethod
    def _git_status(repo_path: str) -> dict:
        try:
            status = subprocess.run(
                ["git", "-C", repo_path, "status", "--porcelain"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            branch = subprocess.run(
                ["git", "-C", repo_path, "branch", "--show-current"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            changed = [line for line in status.stdout.splitlines() if line]
            return {
                "branch": branch.stdout.strip() or "unknown",
                "changed_files": len(changed),
                "dirty": bool(changed),
            }
        except (OSError, subprocess.TimeoutExpired):
            return {"error": "Could not read git status"}
