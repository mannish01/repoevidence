"""Stable symbol identity across edits.

id = sha256(repo_id + "\\0" + normalized_qualified_name + "\\0" + occurrence_index)[:24]

Renames are delete + insert; reverse-edge invalidation handles the fallout.
"""

from __future__ import annotations

import hashlib
import re

IDENTIFIER_RE = re.compile(r"[^\W\d]\w*", re.UNICODE)


def normalize_qualified_name(qualified_name: str) -> str:
    parts = [p.strip() for p in qualified_name.split(".") if p.strip()]
    return ".".join(parts)


def symbol_id(repo_id: str, qualified_name: str, occurrence_index: int = 0) -> str:
    payload = f"{repo_id}\0{normalize_qualified_name(qualified_name)}\0{occurrence_index}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def repo_id_for_root(root: str) -> str:
    """Opaque identifier for a machine path; the path itself is never stored."""
    return hashlib.sha256(root.encode("utf-8")).hexdigest()[:16]
