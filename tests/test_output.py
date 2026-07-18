from workspace_bridge.output import tail_text


def test_tail_text_never_exceeds_requested_limit() -> None:
    value = "abcdefghijklmnopqrstuvwxyz"
    result = tail_text(value, 12)
    assert len(result) <= 12
    assert result.endswith("xyz")


def test_tail_text_returns_short_values_unchanged() -> None:
    assert tail_text("short", 10) == "short"
