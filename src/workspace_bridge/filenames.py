"""Cross-platform filename helpers for request-derived state and artifacts."""

from __future__ import annotations

import hashlib
import re

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WHITESPACE = re.compile(r"\s+")
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def safe_filename_component(value: str, max_length: int = 120) -> str:
    """Return a bounded Windows/POSIX-safe component with collision-resistant rewriting."""
    if not isinstance(value, str):
        value = str(value)
    if max_length < 24:
        raise ValueError("max_length must be at least 24")

    cleaned = _INVALID_FILENAME_CHARS.sub("_", value)
    cleaned = _WHITESPACE.sub("_", cleaned).strip(" ._")
    if not cleaned:
        cleaned = "request"
    if cleaned.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
        cleaned = f"_{cleaned}"

    changed = cleaned != value
    digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:10]
    suffix = f"_{digest}" if changed else ""
    if len(cleaned) + len(suffix) > max_length:
        suffix = f"_{digest}"
        available = max_length - len(suffix)
        cleaned = cleaned[:available].rstrip(" ._") or "request"
    return f"{cleaned}{suffix}"
