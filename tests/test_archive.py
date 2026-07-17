from pathlib import Path

from workspace_bridge.audit import AuditLogger
from workspace_bridge.tools.archive import ArchiveTools


def test_zip_create_and_extract(config, workspace_dir: Path) -> None:
    (workspace_dir / "input.txt").write_text("archive-data", encoding="utf-8")
    tools = ArchiveTools(config, AuditLogger(config.state.database))
    created = tools.create_archive("req_zip", "workspace", ["input.txt"], "zip", "sample.zip")
    assert Path(created["path"]).is_file()
    extracted = tools.extract_archive("req_extract", "sample.zip", "workspace", "unpacked")
    assert extracted["extracted"] is True
    assert (workspace_dir / "unpacked" / "input.txt").read_text(encoding="utf-8") == "archive-data"
