from pathlib import Path

from workspace_bridge.audit import AuditLogger
from workspace_bridge.tools.search import SearchTools


def test_find_files_is_cross_platform(config, workspace_dir: Path) -> None:
    (workspace_dir / "src").mkdir()
    (workspace_dir / "src" / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (workspace_dir / "src" / "ignore.txt").write_text("hello\n", encoding="utf-8")
    tools = SearchTools(config, AuditLogger(config.state.database))
    result = tools.find_files("req_find", "workspace", "*.py")
    assert result["count"] == 1
    assert result["results"][0]["path"].endswith("main.py")


def test_search_text_works_without_linux_tools(config, workspace_dir: Path, monkeypatch) -> None:
    (workspace_dir / "代码.txt").write_text("第一行\nNeedle Value\n", encoding="utf-8")
    tools = SearchTools(config, AuditLogger(config.state.database))
    monkeypatch.setattr("workspace_bridge.tools.search.shutil.which", lambda _name: None)
    result = tools.search_text("req_search", "workspace", "needle")
    assert result["tool"] == "python"
    assert result["count"] == 1
    assert result["results"][0]["line"] == 2


def test_inspect_non_git_project(config, workspace_dir: Path) -> None:
    (workspace_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    (workspace_dir / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    tools = SearchTools(config, AuditLogger(config.state.database))
    result = tools.inspect_project("req_inspect", "workspace")
    assert result["git_status"] is None
    assert "pyproject.toml" in result["build_files"]
    assert "python" in result["languages"]
