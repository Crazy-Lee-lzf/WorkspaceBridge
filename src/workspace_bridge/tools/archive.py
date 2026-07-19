"""Archive and artifact tools: create_archive, extract_archive, list_artifacts."""

from __future__ import annotations

import os
import tarfile
import zipfile
from pathlib import Path
from typing import Optional

from ..audit import AuditLogger
from ..config import Config
from ..filenames import safe_filename_component
from ..security.guards import PathGuard, sha256_file


class ArchiveTools:
    """Safe archive creation and extraction."""

    def __init__(self, config: Config, audit: AuditLogger):
        self.config = config
        self.audit = audit
        self.guard = PathGuard(config)

    def _artifact_path(self, artifact_name: str) -> Path:
        if not isinstance(artifact_name, str) or not artifact_name:
            raise ValueError("artifact name must be a non-empty string")
        safe_name = safe_filename_component(artifact_name, max_length=180)
        if safe_name != artifact_name:
            raise ValueError("artifact name must be a safe filename without path components")
        artifact_dir = Path(self.config.state.artifact_dir).resolve()
        artifact_dir.mkdir(parents=True, exist_ok=True)
        candidate = (artifact_dir / safe_name).resolve(strict=False)
        try:
            common = Path(os.path.commonpath([str(candidate), str(artifact_dir)]))
        except ValueError as exc:
            raise ValueError("artifact path escapes the managed artifact directory") from exc
        if common != artifact_dir or candidate.parent != artifact_dir:
            raise ValueError("artifact path escapes the managed artifact directory")
        return candidate

    def create_archive(self, request_id: str, root: str, paths: list[str],
                       format: str = "zip", archive_name: Optional[str] = None) -> dict:
        """Create a zip or tar.gz archive from specified paths within a root."""
        if format not in ("zip", "tar.gz", "tar"):
            raise ValueError(f"Unsupported archive format: {format}. Use 'zip', 'tar.gz', or 'tar'.")

        max_size = self.config.limits.max_archive_mb * 1024 * 1024

        # Resolve all paths
        resolved = []
        total_size = 0
        for p in paths:
            rp = self.guard.resolve(root, p)
            if not os.path.exists(rp):
                raise ValueError(f"Path not found: {p}")
            resolved.append((p, rp))
            if os.path.isfile(rp):
                total_size += os.path.getsize(rp)
            elif os.path.isdir(rp):
                for dirpath, _dirnames, filenames in os.walk(rp):
                    for fn in filenames:
                        fp = os.path.join(dirpath, fn)
                        try:
                            total_size += os.path.getsize(fp)
                        except OSError:
                            pass

        if total_size > max_size:
            raise ValueError(f"Total size ({total_size / (1024*1024):.1f}MB) exceeds max ({self.config.limits.max_archive_mb}MB)")

        if not archive_name:
            suffix = {"zip": ".zip", "tar": ".tar", "tar.gz": ".tar.gz"}[format]
            archive_name = f"{safe_filename_component(request_id)}{suffix}"
        archive_path = self._artifact_path(archive_name)

        if format == "zip":
            self._create_zip(resolved, str(archive_path))
        else:
            self._create_tar(resolved, str(archive_path), format)

        archive_size = archive_path.stat().st_size
        archive_hash = sha256_file(str(archive_path))

        # Count files in archive
        file_count = len(resolved)

        self.audit.log_tool_call(request_id, "wb_create_archive", root=root,
                                 relative_path=", ".join(paths[:3]),
                                 risk_level="low", file_hash=archive_hash,
                                 file_size=archive_size)
        self.audit.log_artifact(request_id, str(archive_path), format, archive_size, archive_hash, file_count)

        return {
            "name": archive_name,
            "format": format,
            "size": archive_size,
            "sha256": archive_hash,
            "file_count": file_count,
        }

    def _create_zip(self, resolved: list, archive_path: str) -> None:
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for orig_path, real_path in resolved:
                if os.path.isfile(real_path):
                    zf.write(real_path, orig_path)
                else:
                    for dirpath, _dirnames, filenames in os.walk(real_path):
                        for fn in filenames:
                            fp = os.path.join(dirpath, fn)
                            arcname = os.path.join(orig_path, os.path.relpath(fp, real_path))
                            zf.write(fp, arcname)

    def _create_tar(self, resolved: list, archive_path: str, format: str) -> None:
        mode = "w:gz" if format == "tar.gz" else "w"
        with tarfile.open(archive_path, mode) as tf:
            for orig_path, real_path in resolved:
                tf.add(real_path, arcname=orig_path)

    def extract_archive(self, request_id: str, artifact_name: str,
                        root: str, destination: str = "") -> dict:
        """Extract an archive from artifacts into an allowed root.

        Includes path-traversal safety checks.
        """
        archive_path = self._artifact_path(artifact_name)
        if not archive_path.is_file():
            raise ValueError(f"Artifact not found: {artifact_name}")

        dest_real = self.guard.validate_write(root, destination)
        os.makedirs(dest_real, exist_ok=True)

        max_total = self.config.limits.max_archive_mb * 1024 * 1024

        # Detect by archive content rather than trusting the filename extension.
        if zipfile.is_zipfile(archive_path):
            self._extract_zip_safe(str(archive_path), dest_real, max_total)
        elif tarfile.is_tarfile(archive_path):
            self._extract_tar_safe(str(archive_path), dest_real, max_total)
        else:
            raise ValueError(f"Unsupported or corrupt archive: {artifact_name}")

        self.audit.log_file_change(
            request_id, root, destination or ".", "extract_archive",
        )
        self.audit.log_tool_call(request_id, "wb_extract_archive", root=root,
                                 relative_path=destination, risk_level="medium")
        return {"artifact": artifact_name, "extracted_to": destination, "root": root, "extracted": True}

    def _extract_zip_safe(self, archive_path: str, dest: str, max_total: int) -> None:
        """Extract zip with path-traversal protection."""
        with zipfile.ZipFile(archive_path, "r") as zf:
            # Pre-check all entries
            total_size = 0
            for info in zf.infolist():
                # Path traversal check
                member_path = os.path.normpath(info.filename)
                if member_path.startswith("/") or ".." in member_path.split("/"):
                    raise ValueError(f"Path traversal detected in archive: {info.filename}")
                total_size += info.file_size

            if total_size > max_total:
                raise ValueError(f"Archive extraction would exceed size limit ({total_size / (1024*1024):.1f}MB)")

            if len(zf.infolist()) > self.config.limits.max_directory_entries:
                raise ValueError(f"Too many files in archive: {len(zf.infolist())}")

            # Extract
            for info in zf.infolist():
                member_path = os.path.normpath(info.filename)
                target = os.path.join(dest, member_path)
                # Double-check: resolved path must be within dest
                real_target = os.path.realpath(target)
                if not real_target.startswith(os.path.realpath(dest) + os.sep) and real_target != os.path.realpath(dest):
                    raise ValueError(f"Path escape on extraction: {info.filename}")
                zf.extract(info, dest)

    def _extract_tar_safe(self, archive_path: str, dest: str, max_total: int) -> None:
        """Extract tar/tar.gz with path-traversal protection."""
        with tarfile.open(archive_path, "r:*") as tf:
            # Pre-check
            total_size = 0
            members = tf.getmembers()
            for member in members:
                member_path = os.path.normpath(member.name)
                if member_path.startswith("/") or ".." in member_path.split("/"):
                    raise ValueError(f"Path traversal detected in archive: {member.name}")
                if member.isfile():
                    total_size += member.size

            if total_size > max_total:
                raise ValueError(f"Archive extraction would exceed size limit ({total_size / (1024*1024):.1f}MB)")

            if len(members) > self.config.limits.max_directory_entries:
                raise ValueError(f"Too many files in archive: {len(members)}")

            # Extract with filter
            for member in members:
                tf.extract(member, dest, filter="data")

    def list_artifacts(self, request_id: str) -> dict:
        artifact_dir = self.config.state.artifact_dir
        os.makedirs(artifact_dir, exist_ok=True)
        artifacts = []
        for fname in os.listdir(artifact_dir):
            fpath = os.path.join(artifact_dir, fname)
            if os.path.isfile(fpath):
                try:
                    st = os.stat(fpath)
                    artifacts.append({
                        "name": fname,
                        "size": st.st_size,
                        "modified": st.st_mtime,
                        "sha256": sha256_file(fpath),
                    })
                except Exception:
                    pass

        self.audit.log_tool_call(request_id, "wb_list_artifacts", risk_level="low")
        return {"artifacts": artifacts, "count": len(artifacts)}
