from pathlib import Path

import pytest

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
    deleted = tools.delete_path("req_delete", "workspace", "moved.txt")
    assert deleted["trash_id"].startswith("trash:")
    assert "trash_path" not in deleted
    assert not (workspace_dir / "moved.txt").exists()
    restored = tools.restore_deleted("req_restore", str(workspace_dir / "moved.txt"))
    assert restored["restored"] is True
    assert restored["trash_id"] == deleted["trash_id"]
    assert restored["root"] == "workspace"
    assert restored["path"] == "moved.txt"
    assert str(workspace_dir) not in str(restored)
    assert (workspace_dir / "moved.txt").read_text(encoding="utf-8") == "data"


def test_read_files_bounds_output_and_keeps_errors(config, workspace_dir: Path) -> None:
    tools = FileTools(config, AuditLogger(config.state.database))
    (workspace_dir / "a.txt").write_text("abcdefgh", encoding="utf-8")
    (workspace_dir / "b.txt").write_text("12345678", encoding="utf-8")

    result = tools.read_files(
        "req_many", "workspace", ["a.txt", "missing.txt", "b.txt"],
        max_chars_per_file=4, max_total_chars=12,
    )

    assert result["counts"] == {"total": 3, "succeeded": 2, "failed": 1}
    assert result["limits"]["max_chars_per_file"] == 4
    assert result["content_chars"] == 8
    assert result["files"][0]["content"] == "abcd"
    assert result["files"][0]["truncated"] is True
    assert result["files"][1]["status"] == "failed"
    assert result["files"][2]["content"] == "1234"


def test_read_file_range_returns_line_metadata(config, workspace_dir: Path) -> None:
    tools = FileTools(config, AuditLogger(config.state.database))
    (workspace_dir / "lines.txt").write_text("""one
two
three
four
""", encoding="utf-8")

    result = tools.read_file_range(
        "req_range", "workspace", "lines.txt", start_line=2, end_line=3,
    )

    assert result["content"].replace("\r\n", "\n") == """two
three
"""
    assert result["total_lines"] == 4
    assert result["returned_start_line"] == 2
    assert result["returned_end_line"] == 3
    assert result["returned_lines"] == 2
    assert result["truncated"] is False
    assert result["has_more"] is True
    assert result["next_start_line"] == 4


def test_read_file_range_respects_character_limit(config, workspace_dir: Path) -> None:
    tools = FileTools(config, AuditLogger(config.state.database))
    (workspace_dir / "limited.txt").write_text("""one
two
three
""", encoding="utf-8")

    result = tools.read_file_range(
        "req_limited", "workspace", "limited.txt", start_line=1, max_chars=6,
    )

    assert result["content"].replace("\r\n", "\n") == "one\n"
    assert result["returned_lines"] == 1
    assert result["truncated"] is True
    assert result["partial_line"] is False
    assert result["next_start_line"] == 2



def test_read_files_rejects_unknown_root(config) -> None:
    tools = FileTools(config, AuditLogger(config.state.database))
    with pytest.raises(ValueError, match="Unknown root"):
        tools.read_files("req_bad_root", "missing-root", ["a.txt"])

def test_delete_rejects_read_only_root(config, workspace_dir: Path) -> None:
    target = workspace_dir / "read-only.txt"
    target.write_text("keep", encoding="utf-8")
    config.roots[0].permission = "read-only"
    tools = FileTools(config, AuditLogger(config.state.database))

    with pytest.raises(ValueError, match="not writable"):
        tools.delete_path("req_read_only_delete", "workspace", "read-only.txt")

    assert target.read_text(encoding="utf-8") == "keep"
