"""Compact live project-context snapshots for WorkspaceBridge."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from .audit import AuditLogger
from .config import Config
from .output import tail_text, validate_positive_limit, validate_return_mode
from .security.guards import PathGuard, sha256_file


class ProjectContextTools:
    """Build bounded, versioned project context without serving stale cache data."""

    MAX_SCANNED_FILES = 10000
    MAX_STRUCTURE_ENTRIES = 500
    MAX_STRUCTURE_SCANNED = 5000
    MAX_RECENT_FILES = 100
    MAX_PREVIEW_CHARS = 4000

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
        "Binaries",
        "DerivedDataCache",
        "Intermediate",
        "Saved",
    }
    _LANGUAGE_BY_SUFFIX = {
        ".c": "C",
        ".cc": "C++",
        ".cpp": "C++",
        ".cxx": "C++",
        ".h": "C/C++",
        ".hh": "C/C++",
        ".hpp": "C/C++",
        ".hxx": "C/C++",
        ".py": "Python",
        ".pyi": "Python",
        ".js": "JavaScript",
        ".jsx": "JavaScript",
        ".ts": "TypeScript",
        ".tsx": "TypeScript",
        ".java": "Java",
        ".cs": "C#",
        ".rs": "Rust",
        ".go": "Go",
        ".lua": "Lua",
        ".uc": "UnrealScript",
        ".swift": "Swift",
        ".kt": "Kotlin",
        ".kts": "Kotlin",
        ".rb": "Ruby",
        ".php": "PHP",
    }
    _EXACT_BUILD_FILES = {
        "pyproject.toml": "Python",
        "setup.py": "Python",
        "requirements.txt": "Python",
        "package.json": "Node.js",
        "cargo.toml": "Cargo",
        "go.mod": "Go",
        "cmakelists.txt": "CMake",
        "makefile": "Make",
        "pom.xml": "Maven",
        "build.gradle": "Gradle",
        "build.gradle.kts": "Gradle",
    }
    _BUILD_SUFFIXES = {
        ".sln": "Visual Studio",
        ".csproj": ".NET",
        ".vcxproj": "MSBuild",
        ".uproject": "Unreal Engine",
        ".uplugin": "Unreal Engine",
    }

    def __init__(self, config: Config, audit: AuditLogger):
        self.config = config
        self.audit = audit
        self.guard = PathGuard(config)

    def project_context(
        self,
        request_id: str,
        root: str,
        path: str = "",
        return_mode: str = "summary",
        preview_chars: int = 1000,
        max_recent_files: int = 20,
        max_structure_entries: int = 100,
    ) -> dict:
        mode = validate_return_mode(return_mode)
        preview_limit = validate_positive_limit(
            preview_chars, "preview_chars", self.MAX_PREVIEW_CHARS
        )
        recent_limit = validate_positive_limit(
            max_recent_files, "max_recent_files", self.MAX_RECENT_FILES
        )
        structure_limit = validate_positive_limit(
            max_structure_entries,
            "max_structure_entries",
            self.MAX_STRUCTURE_ENTRIES,
        )
        real = self.guard.resolve(root, path or ".")
        if not os.path.isdir(real):
            raise ValueError(f"Not a directory: {path}")

        root_config = self.config.get_root_by_name(root)
        if root_config is None:  # guarded above, retained for type narrowing
            raise ValueError(f"Unknown root: {root}")
        root_boundary = os.path.realpath(root_config.path)

        scan = self._scan_project(real)
        requested_structure = structure_limit if mode in {"full", "tail"} else min(structure_limit, 50)
        requested_recent = recent_limit if mode in {"full", "tail"} else min(recent_limit, 10)
        structure = self._structure(real, requested_structure)
        recent_files = scan["recent_files"][:requested_recent]
        documents = self._documents(real, mode, preview_limit)
        git = self._git_context(real, root_boundary)

        version_payload = {
            "schema": 1,
            "root": root,
            "path": path,
            "scan_fingerprint": scan["fingerprint"],
            "git_head": git.get("head"),
            "git_status_fingerprint": git.pop("_status_fingerprint", ""),
            "documents": [
                {
                    "path": item["path"],
                    "sha256": item["sha256"],
                    "size": item["size"],
                    "modified_ns": item.pop("_modified_ns"),
                }
                for item in documents
            ],
        }
        context_version = "ctx_" + hashlib.sha256(
            json.dumps(version_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:24]

        result = {
            "context_version": context_version,
            "generated_at": datetime.now(UTC).isoformat(),
            "return_mode": mode,
            "cache": {
                "enabled": False,
                "hit": False,
                "reason": "live_snapshot",
            },
            "project": {
                "root": root,
                "path": path,
                "resolved_path": real,
                "name": Path(real).name,
            },
            "git": git,
            "languages": scan["languages"],
            "build_systems": scan["build_systems"],
            "build_files": scan["build_files"],
            "documents": documents,
            "structure": structure["entries"],
            "recent_files": recent_files,
            "counts": {
                "files_scanned": scan["file_count"],
                "directories_scanned": scan["dir_count"],
                "structure_available": structure["available"],
                "structure_returned": len(structure["entries"]),
                "recent_available": len(scan["recent_files"]),
                "recent_returned": len(recent_files),
            },
            "truncated": {
                "scan": scan["truncated"],
                "structure": structure["truncated"],
                "recent_files": len(scan["recent_files"]) > len(recent_files),
            },
        }
        self.audit.log_tool_call(
            request_id,
            "wb_project_context",
            root=root,
            relative_path=path,
            risk_level="low",
        )
        return result

    def _scan_project(self, real: str) -> dict:
        fingerprint = hashlib.sha256()
        languages: Counter[str] = Counter()
        build_systems: Counter[str] = Counter()
        build_files: list[dict] = []
        recent_files: list[dict] = []
        file_count = 0
        dir_count = 0
        truncated = False

        for directory, dirnames, filenames in os.walk(real, followlinks=False):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in self._SKIP_DIRECTORIES
                and not os.path.islink(os.path.join(directory, name))
            )
            dir_count += len(dirnames)
            for name in sorted(filenames):
                full_path = os.path.join(directory, name)
                if os.path.islink(full_path):
                    continue
                try:
                    stat = os.stat(full_path, follow_symlinks=False)
                except OSError:
                    continue
                relative = os.path.relpath(full_path, real).replace("\\", "/")
                fingerprint.update(
                    f"{relative}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode(
                        "utf-8", errors="surrogatepass"
                    )
                )
                file_count += 1
                suffix = Path(name).suffix.lower()
                language = self._LANGUAGE_BY_SUFFIX.get(suffix)
                if language:
                    languages[language] += 1
                build_system = self._build_system(name)
                if build_system:
                    build_systems[build_system] += 1
                    build_files.append(
                        {"path": relative, "system": build_system}
                    )
                recent_files.append(
                    {
                        "path": relative,
                        "size": stat.st_size,
                        "modified": stat.st_mtime,
                    }
                )
                if file_count >= self.MAX_SCANNED_FILES:
                    truncated = True
                    dirnames.clear()
                    break
            if truncated:
                break

        recent_files.sort(key=lambda item: (-item["modified"], item["path"]))
        build_files.sort(key=lambda item: item["path"])
        return {
            "fingerprint": fingerprint.hexdigest(),
            "languages": [
                {"name": name, "files": count}
                for name, count in sorted(
                    languages.items(), key=lambda item: (-item[1], item[0])
                )
            ],
            "build_systems": [
                {"name": name, "files": count}
                for name, count in sorted(
                    build_systems.items(), key=lambda item: (-item[1], item[0])
                )
            ],
            "build_files": build_files[:100],
            "recent_files": recent_files,
            "file_count": file_count,
            "dir_count": dir_count,
            "truncated": truncated,
        }

    def _structure(self, real: str, limit: int) -> dict:
        entries: list[dict] = []
        available = 0
        queue: list[tuple[str, int]] = [(real, 0)]
        scan_truncated = False
        while queue:
            directory, depth = queue.pop(0)
            try:
                children = sorted(
                    os.scandir(directory),
                    key=lambda entry: (not entry.is_dir(follow_symlinks=False), entry.name.lower()),
                )
            except OSError:
                continue
            for entry in children:
                if entry.name in self._SKIP_DIRECTORIES:
                    continue
                relative = os.path.relpath(entry.path, real).replace("\\", "/")
                available += 1
                if available > self.MAX_STRUCTURE_SCANNED:
                    scan_truncated = True
                    queue.clear()
                    break
                is_link = entry.is_symlink()
                is_directory = entry.is_dir(follow_symlinks=False)
                if len(entries) < limit:
                    item = {
                        "path": relative,
                        "type": "symlink" if is_link else "directory" if is_directory else "file",
                        "depth": depth + 1,
                    }
                    if not is_directory and not is_link:
                        try:
                            item["size"] = entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            item["size"] = None
                    entries.append(item)
                if is_directory and not is_link and depth < 1:
                    queue.append((entry.path, depth + 1))
        return {
            "entries": entries,
            "available": available,
            "truncated": scan_truncated or available > len(entries),
            "scan_truncated": scan_truncated,
        }

    def _documents(self, real: str, mode: str, preview_chars: int) -> list[dict]:
        candidates: list[Path] = []
        try:
            top_level = [entry for entry in Path(real).iterdir() if entry.is_file()]
        except OSError:
            top_level = []
        for entry in sorted(top_level, key=lambda item: item.name.lower()):
            lowered = entry.name.lower()
            if lowered.startswith("readme") or lowered in {"agents.md", "claude.md"}:
                candidates.append(entry)
        documents: list[dict] = []
        for entry in candidates[:8]:
            try:
                stat = entry.stat()
                sample_limit = min(256 * 1024, self.config.limits.max_read_file_mb * 1024 * 1024)
                with entry.open("rb") as handle:
                    raw = handle.read(sample_limit)
            except OSError:
                continue
            text = raw.decode("utf-8", errors="replace")
            item = {
                "path": entry.name,
                "size": stat.st_size,
                "modified": stat.st_mtime,
                "sha256": sha256_file(str(entry), 5 * 1024 * 1024),
                "sample_chars": len(text),
                "content_truncated": stat.st_size > len(raw),
                "_modified_ns": stat.st_mtime_ns,
            }
            if mode == "full":
                item["preview"] = text[:preview_chars]
                item["preview_truncated"] = len(text) > preview_chars
            elif mode == "tail":
                item["preview"] = tail_text(text, preview_chars)
                item["preview_truncated"] = len(text) > preview_chars
            documents.append(item)
        return documents

    def _git_context(self, real: str, root_boundary: str) -> dict:
        if not self.config.git.enabled:
            return {"enabled": False, "present": False}
        repository = self._find_git_root(real, root_boundary)
        if repository is None:
            return {"enabled": True, "present": False}

        status = self._git(repository, ["status", "--porcelain=v1", "--branch"])
        head = self._git(repository, ["rev-parse", "HEAD"])
        log = self._git(
            repository,
            ["log", "--max-count=5", "--format=%H|%ai|%an|%s"],
        )
        status_lines = [line for line in status.splitlines() if line]
        branch_info = status_lines[0][3:] if status_lines and status_lines[0].startswith("## ") else ""
        changed = [line for line in status_lines if not line.startswith("## ")]
        categories = {"staged": 0, "unstaged": 0, "untracked": 0, "conflicts": 0}
        conflict_codes = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
        for line in changed:
            code = line[:2]
            if code == "??":
                categories["untracked"] += 1
            elif code in conflict_codes:
                categories["conflicts"] += 1
            else:
                if len(code) > 0 and code[0] != " ":
                    categories["staged"] += 1
                if len(code) > 1 and code[1] != " ":
                    categories["unstaged"] += 1
        commits = []
        for line in log.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                commits.append(
                    {
                        "hash": parts[0],
                        "date": parts[1],
                        "author": parts[2],
                        "subject": parts[3],
                    }
                )
        return {
            "enabled": True,
            "present": True,
            "repository": repository,
            "head": head.strip() or None,
            "branch_info": branch_info,
            "dirty": bool(changed),
            "files": categories,
            "changed_files": changed[:50],
            "changed_files_truncated": len(changed) > 50,
            "recent_commits": commits,
            "_status_fingerprint": status,
        }

    @staticmethod
    def _find_git_root(start: str, root_boundary: str) -> str | None:
        current = os.path.realpath(start)
        boundary = os.path.realpath(root_boundary)
        while True:
            try:
                if os.path.commonpath([current, boundary]) != boundary:
                    return None
            except ValueError:
                return None
            if os.path.isdir(os.path.join(current, ".git")):
                return current
            if current == boundary:
                return None
            parent = os.path.dirname(current)
            if parent == current:
                return None
            current = parent

    @staticmethod
    def _git(repository: str, args: list[str]) -> str:
        try:
            process = subprocess.run(
                ["git", "-C", repository, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return process.stdout

    @classmethod
    def _build_system(cls, name: str) -> str | None:
        lowered = name.lower()
        exact = cls._EXACT_BUILD_FILES.get(lowered)
        if exact:
            return exact
        return cls._BUILD_SUFFIXES.get(Path(lowered).suffix)
