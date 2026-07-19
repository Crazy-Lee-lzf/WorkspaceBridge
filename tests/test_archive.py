from pathlib import Path

import pytest

from workspace_bridge.audit import AuditLogger
from workspace_bridge.tools.archive import ArchiveTools


def test_zip_create_and_extract(config, workspace_dir: Path) -> None:
    (workspace_dir / "input.txt").write_text("archive-data", encoding="utf-8")
    tools = ArchiveTools(config, AuditLogger(config.state.database))
    created = tools.create_archive("req_zip", "workspace", ["input.txt"], "zip", "sample.zip")
    assert "path" not in created
    assert Path(config.state.artifact_dir, created["name"]).is_file()
    extracted = tools.extract_archive("req_extract", "sample.zip", "workspace", "unpacked")
    assert extracted["extracted"] is True
    assert (workspace_dir / "unpacked" / "input.txt").read_text(encoding="utf-8") == "archive-data"


@pytest.mark.parametrize(
    ("archive_format", "expected_suffix"),
    [("zip", ".zip"), ("tar", ".tar"), ("tar.gz", ".tar.gz")],
)
def test_default_archive_names_and_content_detection(
    config, workspace_dir: Path, archive_format: str, expected_suffix: str
) -> None:
    (workspace_dir / "payload.txt").write_text("payload", encoding="utf-8")
    tools = ArchiveTools(config, AuditLogger(config.state.database))

    created = tools.create_archive(
        f"req_{archive_format}", "workspace", ["payload.txt"], archive_format
    )
    assert created["name"].endswith(expected_suffix)
    extracted = tools.extract_archive(
        f"req_extract_{archive_format}", created["name"], "workspace",
        f"unpacked-{archive_format.replace('.', '-')}",
    )
    assert extracted["extracted"] is True
    target = workspace_dir / f"unpacked-{archive_format.replace('.', '-')}" / "payload.txt"
    assert target.read_text(encoding="utf-8") == "payload"


def test_extract_archive_detects_content_when_extension_is_unusual(
    config, workspace_dir: Path
) -> None:
    (workspace_dir / "payload.txt").write_text("payload", encoding="utf-8")
    tools = ArchiveTools(config, AuditLogger(config.state.database))
    created = tools.create_archive(
        "req_unusual_extension", "workspace", ["payload.txt"], "zip", "payload.data"
    )

    tools.extract_archive(
        "req_unusual_extract", created["name"], "workspace", "unusual"
    )
    assert (workspace_dir / "unusual" / "payload.txt").read_text(encoding="utf-8") == "payload"


@pytest.mark.parametrize(
    "archive_name",
    ["../escaped.zip", "..\\escaped.zip", "C:\\escaped.zip", ".", "unsafe/name.zip"],
)
def test_create_archive_rejects_path_components(
    config, workspace_dir: Path, archive_name: str
) -> None:
    (workspace_dir / "input.txt").write_text("archive-data", encoding="utf-8")
    tools = ArchiveTools(config, AuditLogger(config.state.database))

    with pytest.raises(ValueError, match="safe filename"):
        tools.create_archive(
            "req_archive_escape", "workspace", ["input.txt"], "zip", archive_name
        )

    artifact_dir = Path(config.state.artifact_dir).resolve()
    assert not (artifact_dir.parent / "escaped.zip").exists()


def test_extract_archive_requires_writable_root(config, workspace_dir: Path) -> None:
    (workspace_dir / "input.txt").write_text("archive-data", encoding="utf-8")
    tools = ArchiveTools(config, AuditLogger(config.state.database))
    tools.create_archive("req_readonly_zip", "workspace", ["input.txt"], "zip", "readonly.zip")
    config.roots[0].permission = "read-only"

    with pytest.raises(ValueError, match="not writable"):
        tools.extract_archive("req_readonly_extract", "readonly.zip", "workspace", "blocked")

    assert not (workspace_dir / "blocked").exists()


def test_extract_archive_rejects_artifact_aliases(config) -> None:
    tools = ArchiveTools(config, AuditLogger(config.state.database))
    with pytest.raises(ValueError, match="safe filename"):
        tools.extract_archive("req_alias", "../sample.zip", "workspace")
