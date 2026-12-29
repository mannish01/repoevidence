"""Optional local cross-encoder reranker for fused evidence candidates."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from repoevidence.retrieval.dense import DenseError, DenseUnavailable, default_cache_dir
from repoevidence.retrieval.lexical import ScoredChunk

DEFAULT_RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
DEFAULT_RERANK_LIMIT = 24


def rerank_is_cached(model: str = DEFAULT_RERANK_MODEL, cache_dir: Path | None = None) -> bool:
    root = cache_dir or default_cache_dir()
    if not root.is_dir():
        return False
    prefix = "models--" + model.replace("/", "--")
    model_root = root / prefix
    return model_root.is_dir() and bool(list(model_root.glob("snapshots/**/*.onnx")))


def fetch_reranker(model: str = DEFAULT_RERANK_MODEL, cache_dir: Path | None = None) -> Path:
    """Explicitly download cross-encoder weights into the local cache."""
    root = cache_dir or default_cache_dir()
    load_reranker(model=model, cache_dir=root, offline=False)
    if not rerank_is_cached(model, root):
        raise DenseError(f"Reranker download finished but weights were not found in {root}")
    return root


@lru_cache(maxsize=4)
def _cached_reranker(model: str, cache_path: str) -> Any:
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    return TextCrossEncoder(model_name=model, cache_dir=cache_path)


def load_reranker(
    model: str = DEFAULT_RERANK_MODEL,
    cache_dir: Path | None = None,
    offline: bool = False,
) -> Any:
    root = cache_dir or default_cache_dir()
    if offline and not rerank_is_cached(model, root):
        raise DenseError(
            f"Reranker {model!r} is not cached in {root}. "
            "Run `repoe model fetch --rerank` first, or omit --offline."
        )
    try:
        import fastembed.rerank.cross_encoder  # noqa: F401
    except ImportError as exc:
        raise DenseUnavailable("fastembed reranker is not available") from exc
    return _cached_reranker(model, str(root))


def rerank_candidates(
    query: str,
    candidates: list[ScoredChunk],
    *,
    limit: int = DEFAULT_RERANK_LIMIT,
    model: str = DEFAULT_RERANK_MODEL,
    cache_dir: Path | None = None,
    offline: bool = False,
) -> list[ScoredChunk]:
    """Rerank the top `limit` candidates locally; keep tail candidates unchanged."""
    if not candidates:
        return []
    head, tail = candidates[:limit], candidates[limit:]
    encoder = load_reranker(model=model, cache_dir=cache_dir, offline=offline)
    scores = list(encoder.rerank(query, [c.text for c in head]))
    if len(scores) != len(head):
        raise DenseError("Reranker returned a mismatched number of scores")
    reranked = [
        ScoredChunk(
            path=c.path,
            start_line=c.start_line,
            end_line=c.end_line,
            sha256=c.sha256,
            text=c.text,
            score=float(score),
            reason=c.reason + "+rerank",
        )
        for c, score in zip(head, scores, strict=True)
    ]
    reranked.sort(key=lambda c: (-c.score, c.path, c.start_line, c.end_line))
    return reranked + tail
