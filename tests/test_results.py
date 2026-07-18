from __future__ import annotations

import pytest

from workspace_bridge.audit import AuditLogger
from workspace_bridge.results import ResultStore


def test_result_store_manifest_character_and_line_reads(config) -> None:
    store = ResultStore(config, AuditLogger(config.state.database))
    created = store.create(
        "req_create_result",
        "test-operation",
        {"stdout": "one\ntwo\nthree\n", "stderr": "warning\n"},
        metadata={"exit_code": 0},
    )
    assert created is not None
    result_ref = created["result_ref"]

    manifest = store.read_result("req_manifest", result_ref)
    chunk = store.read_result(
        "req_chunk", result_ref, "stdout", offset_chars=4, max_chars=4
    )
    ranged = store.read_result_range(
        "req_range", result_ref, "stdout", start_line=2, end_line=3, max_chars=100
    )

    assert manifest["operation"] == "test-operation"
    assert {entry["name"] for entry in manifest["entries"]} == {"stdout", "stderr"}
    assert chunk["content"] == "two\n"
    assert chunk["has_more"] is True
    assert ranged["content"] == "two\nthree\n"
    assert ranged["returned_start_line"] == 2
    assert ranged["returned_end_line"] == 3


def test_result_store_rejects_invalid_refs_entries_and_limits(config) -> None:
    store = ResultStore(config, AuditLogger(config.state.database))
    created = store.create("req_create", "test", {"value": "content"})
    assert created is not None

    with pytest.raises(ValueError, match="result_ref is invalid"):
        store.read_result("req_invalid", "../escape")
    with pytest.raises(ValueError, match="Result entry not found"):
        store.read_result("req_missing", created["result_ref"], "missing")
    with pytest.raises(ValueError, match="max_chars"):
        store.read_result("req_limit", created["result_ref"], "value", max_chars=0)



def test_result_store_enforces_storage_limit_without_invalid_utf8(config) -> None:
    config.limits.max_result_mb = 1
    store = ResultStore(config, AuditLogger(config.state.database))
    created = store.create(
        "req_result_limit",
        "large-unicode",
        {"value": "界" * 400000},
    )
    assert created is not None
    assert created["storage_truncated"] is True

    manifest = store.read_result("req_result_limit_manifest", created["result_ref"])
    entry = manifest["entries"][0]
    content = store.read_result(
        "req_result_limit_read",
        created["result_ref"],
        "value",
        max_chars=config.execution.max_stdout_chars,
    )

    assert entry["bytes"] <= 1024 * 1024
    assert entry["storage_truncated"] is True
    assert "\ufffd" not in content["content"]
