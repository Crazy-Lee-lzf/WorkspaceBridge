from pathlib import Path

from workspace_bridge.audit import AuditLogger
from workspace_bridge.results import ResultStore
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
    assert result["return_mode"] == "full"


def test_search_summary_and_tail_modes(config, workspace_dir: Path, monkeypatch) -> None:
    (workspace_dir / "one.txt").write_text("needle one\nneedle two\n", encoding="utf-8")
    (workspace_dir / "two.txt").write_text("needle three\n", encoding="utf-8")
    tools = SearchTools(config, AuditLogger(config.state.database))
    monkeypatch.setattr("workspace_bridge.tools.search.shutil.which", lambda _name: None)

    summary = tools.search_text(
        "req_summary", "workspace", "needle", return_mode="summary",
    )
    tail = tools.search_text(
        "req_tail", "workspace", "needle", return_mode="tail", tail_results=1,
    )

    assert summary["count"] == 3
    assert summary["matched_files"] == 2
    assert summary["results"] == []
    assert summary["omitted_count"] == 3
    assert summary["file_counts"][0]["matches"] == 2
    assert tail["returned_count"] == 1
    assert tail["omitted_count"] == 2
    assert tail["results"][0]["content"] == "needle three"


def test_inspect_non_git_project(config, workspace_dir: Path) -> None:
    (workspace_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    (workspace_dir / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    tools = SearchTools(config, AuditLogger(config.state.database))
    result = tools.inspect_project("req_inspect", "workspace")
    assert result["git_status"] is None
    assert "pyproject.toml" in result["build_files"]
    assert "python" in result["languages"]
    assert result["readme"] == "# Demo\n"


def test_inspect_project_summary_and_tail_previews(config, workspace_dir: Path) -> None:
    readme = "header\n" + "x" * 100 + "END"
    (workspace_dir / "README.md").write_text(readme, encoding="utf-8")
    tools = SearchTools(config, AuditLogger(config.state.database))

    summary = tools.inspect_project(
        "req_inspect_summary", "workspace", return_mode="summary",
    )
    tail = tools.inspect_project(
        "req_inspect_tail", "workspace", return_mode="tail", preview_chars=20,
    )

    assert "readme" not in summary
    assert summary["documents"]["readme"] == {"present": True, "chars": len(readme)}
    assert tail["readme"].endswith("END")
    assert len(tail["readme"]) <= 20



def test_search_summary_creates_jsonl_result_reference(
    config, workspace_dir: Path, monkeypatch
) -> None:
    (workspace_dir / "large.txt").write_text(
        "".join(f"needle value {index:04d} {'x' * 40}\n" for index in range(100)),
        encoding="utf-8",
    )
    audit = AuditLogger(config.state.database)
    store = ResultStore(config, audit)
    tools = SearchTools(config, audit, store)
    monkeypatch.setattr("workspace_bridge.tools.search.shutil.which", lambda _name: None)

    result = tools.search_text(
        "req_search_ref", "workspace", "needle", max_results=100, return_mode="summary"
    )

    assert result["result_ref"].startswith("res_")
    assert result["result_format"] == "jsonl"
    ranged = store.read_result_range(
        "req_read_search_ref", result["result_ref"], "matches", start_line=1, end_line=2
    )
    assert ranged["returned_lines"] == 2
    assert '"file":"large.txt"' in ranged["content"]
