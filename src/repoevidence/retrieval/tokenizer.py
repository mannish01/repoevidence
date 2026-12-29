"""Exact token counting via tiktoken; no char/4 estimates."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import tiktoken

VENDORED_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(VENDORED_DATA_DIR))


class TokenizerUnavailable(Exception):
    """Raised when the exact BPE encoding cannot be loaded (e.g. offline without cache)."""


@lru_cache(maxsize=4)
def _encoding(name: str) -> tiktoken.Encoding:
    try:
        return tiktoken.get_encoding(name)
    except Exception as exc:
        raise TokenizerUnavailable(
            f"Cannot load tiktoken encoding {name!r}; exact token counting is required. "
            "Provide access to the encoding file or pre-populate TIKTOKEN_CACHE_DIR."
        ) from exc


def count_tokens(text: str, encoding_name: str = "o200k_base") -> int:
    return len(_encoding(encoding_name).encode(text, disallowed_special=()))
