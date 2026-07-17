from pathlib import Path

from workspace_bridge.audit import AuditLogger
from workspace_bridge.tools.files import FileTools


def test_write_read_and_patch_file(config, workspace_dir: Path) -> None:
    tools = FileTools(config, AuditLogger(config.state.database))
    written = tools.write_file("req_write", "workspace", "demo.txt", "alpha\r\nbeta\r\n")
    read = tools.read_file("req_read", "workspace", "demo.txt")
    assert read["content"] == "alpha\r\nbeta\r\n"
    patch = """--- a/demo.txt
+++ b/demo.txt
@@ -1,2 +1,2 @@
 alpha
-beta
+gamma
"""
    result = tools.apply_patch("req_patch", "workspace", "demo.txt", patch, written["sha256"])
    assert result["patched"] is True
    assert (workspace_dir / "demo.txt").read_text(encoding="utf-8") == "alpha\ngamma\n"


def test_copy_move_delete_and_restore(config, workspace_dir: Path) -> None:
    tools = FileTools(config, AuditLogger(config.state.database))
    tools.write_file("req_write", "workspace", "source.txt", "data")
    tools.copy_path("req_copy", "workspace", "source.txt", "copy.txt")
    tools.move_path("req_move", "workspace", "copy.txt", "moved.txt")
    tools.delete_path("req_delete", "workspace", "moved.txt")
    assert not (workspace_dir / "moved.txt").exists()
    restored = tools.restore_deleted("req_restore", str(workspace_dir / "moved.txt"))
    assert restored["restored"] is True
    assert (workspace_dir / "moved.txt").read_text(encoding="utf-8") == "data"
