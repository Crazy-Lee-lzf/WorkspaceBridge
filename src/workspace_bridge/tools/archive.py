"""Archive and artifact tools: create_archive, extract_archive, list_artifacts."""

from __future__ import annotations

import os
import tarfile
import zipfile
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

        # Create archive in artifacts dir
        artifact_dir = self.config.state.artifact_dir
        os.makedirs(artifact_dir, exist_ok=True)

        if not archive_name:
            archive_name = f"{safe_filename_component(request_id)}.{format.replace('.', '_')}"
        archive_path = os.path.join(artifact_dir, archive_name)

        if format == "zip":
            self._create_zip(resolved, archive_path)
        else:
            self._create_tar(resolved, archive_path, format)

        archive_size = os.path.getsize(archive_path)
        archive_hash = sha256_file(archive_path)

        # Count files in archive
        file_count = len(resolved)

        self.audit.log_tool_call(request_id, "wb_create_archive", root=root,
                                 relative_path=", ".join(paths[:3]),
                                 risk_level="low", file_hash=archive_hash,
                                 file_size=archive_size)
        self.audit.log_artifact(request_id, archive_path, format, archive_size, archive_hash, file_count)

        return {
            "path": archive_path,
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
        artifact_dir = self.config.state.artifact_dir
        archive_path = os.path.join(artifact_dir, os.path.basename(artifact_name))
        if not os.path.isfile(archive_path):
            raise ValueError(f"Artifact not found: {artifact_name}")

        dest_real = self.guard.resolve(root, destination)
        os.makedirs(dest_real, exist_ok=True)

        max_total = self.config.limits.max_archive_mb * 1024 * 1024

        is_zip = archive_path.endswith(".zip")

        # Safety checks before extraction
        if is_zip:
            self._extract_zip_safe(archive_path, dest_real, max_total)
        else:
            self._extract_tar_safe(archive_path, dest_real, max_total)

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
        mode = "r:gz" if archive_path.endswith(".gz") else "r"
        with tarfile.open(archive_path, mode) as tf:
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
