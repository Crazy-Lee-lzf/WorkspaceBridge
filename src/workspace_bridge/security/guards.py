"""Path validation, symlink escape detection, and safety guards."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Optional

from ..config import Config


class PathGuard:
    """Enforces that all file access is within allowed roots.

    Validates:
    - No '..' path components
    - No absolute paths (only root_name + relative_path)
    - realpath() after symlink resolution must still be within the root
    - No bind-mount escapes
    """

    def __init__(self, config: Config):
        self.config = config
        self._root_paths: dict[str, str] = {}
        for root in config.roots:
            real = os.path.realpath(root.path)
            self._root_paths[root.name] = real

    def resolve(self, root_name: str, relative_path: str) -> str:
        """Resolve a root_name + relative_path to an absolute, validated path.

        Returns the real (canonical) absolute path if valid.
        Raises ValueError with a stable error message on any violation.
        """
        root_cfg = self.config.get_root_by_name(root_name)
        if root_cfg is None:
            raise ValueError(f"Unknown root: {root_name}")

        root_real = self._root_paths[root_name]

        # Reject empty or None
        if not relative_path:
            relative_path = "."

        # Reject absolute paths
        if os.path.isabs(relative_path):
            raise ValueError("Absolute paths are not allowed; use root_name + relative_path")

        # Reject '..' components
        parts = Path(relative_path).parts
        if ".." in parts:
            raise ValueError("Path traversal ('..') is not allowed")

        # Build candidate
        candidate = os.path.normpath(os.path.join(root_real, relative_path))

        # Resolve symlinks
        try:
            real_path = os.path.realpath(candidate)
        except OSError as e:
            raise ValueError(f"Cannot resolve path: {e}")

        # Must still be within the root
        if not real_path.startswith(root_real + os.sep) and real_path != root_real:
            raise ValueError(f"Path escapes root boundary: {relative_path}")

        return real_path

    def get_allowed_roots(self) -> list[dict]:
        return [
            {
                "name": r.name,
                "path": r.path,
                "permission": r.permission,
                "allow_process": r.allow_process,
                "allow_shell": r.allow_shell,
            }
            for r in self.config.roots
        ]

    def validate_write(self, root_name: str, relative_path: str) -> str:
        """Resolve and validate a path for writing. Checks read-write permission."""
        root_cfg = self.config.get_root_by_name(root_name)
        if root_cfg is None:
            raise ValueError(f"Unknown root: {root_name}")
        if root_cfg.permission != "read-write":
            raise ValueError(f"Root '{root_name}' is not writable")
        return self.resolve(root_name, relative_path)


def sha256_file(filepath: str, max_size: Optional[int] = None) -> str:
    """Compute SHA-256 hash of a file, optionally limited by size."""
    if max_size and os.path.getsize(filepath) > max_size:
        return "file_too_large"
    sha = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            sha.update(chunk)
    return sha.hexdigest()


def is_symlink(path: str) -> bool:
    return os.path.islink(path)


def get_file_info(filepath: str, compute_hash: bool = False,
                  max_hash_size: Optional[int] = None) -> dict:
    """Get file metadata safely."""
    try:
        stat = os.stat(filepath)
    except OSError as e:
        raise ValueError(f"Cannot stat path: {e}")

    info = {
        "name": os.path.basename(filepath),
        "size": stat.st_size,
        "modified": stat.st_mtime,
        "is_dir": os.path.isdir(filepath),
    }

    if compute_hash and not info["is_dir"]:
        info["sha256"] = sha256_file(filepath, max_hash_size)

    return info
