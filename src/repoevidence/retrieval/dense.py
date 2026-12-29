"""Local ONNX embeddings via fastembed; explicit download and strict offline behavior."""

from __future__ import annotations

import os
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from repoevidence.retrieval.lexical import ScoredChunk
from repoevidence.store.index import IndexStore

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_DIM = 384

MODEL_DIMS: dict[str, int] = {
    DEFAULT_MODEL: 384,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
    "BAAI/bge-base-en-v1.5": 768,
    "snowflake/snowflake-arctic-embed-xs": 384,
}


class DenseError(Exception):
    """Raised when dense retrieval cannot be configured or used."""


class ModelUnavailable(DenseError):
    """Raised when model weights are absent and downloading is disallowed."""


class DenseUnavailable(DenseError):
    """Raised when fastembed or sqlite-vec is not installed on this platform."""


def default_cache_dir() -> Path:
    override = os.environ.get("REPOEVIDENCE_MODEL_DIR")
    return (
        Path(override).expanduser()
        if override
        else Path.home() / ".cache" / "repoevidence" / "models"
    )


def _hf_cache_prefix(model: str) -> str | None:
    """Resolve fastembed's HF repo id from static metadata (no network calls)."""
    try:
        from fastembed import TextEmbedding
    except ImportError:
        return None
    for entry in TextEmbedding.list_supported_models():
        if entry["model"] == model:
            hf_repo = (entry.get("sources") or {}).get("hf")
            if hf_repo:
                return "models--" + str(hf_repo).replace("/", "--")
    return None


def model_dim(model: str) -> int:
    if model in MODEL_DIMS:
        return MODEL_DIMS[model]
    try:
        from fastembed import TextEmbedding

        for entry in TextEmbedding.list_supported_models():
            if entry["model"] == model:
                return int(entry["dim"])
    except ImportError as exc:
        raise DenseUnavailable("fastembed is not installed") from exc
    raise DenseError(f"Unknown embedding model: {model}")


def model_is_cached(model: str = DEFAULT_MODEL, cache_dir: Path | None = None) -> bool:
    """Check the local fastembed/HF cache without touching the network."""
    root = cache_dir or default_cache_dir()
    if not root.is_dir():
        return False
    prefixes = {"models--" + model.replace("/", "--")}
    hf_prefix = _hf_cache_prefix(model)
    if hf_prefix:
        prefixes.add(hf_prefix)
    for prefix in prefixes:
        model_root = root / prefix
        if model_root.is_dir() and list(model_root.glob("snapshots/**/*.onnx")):
            return True
    return False


@lru_cache(maxsize=4)
def _cached_embedder(model: str, cache_path: str) -> Any:
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=model, cache_dir=cache_path)


def load_embedder(
    model: str = DEFAULT_MODEL,
    cache_dir: Path | None = None,
    offline: bool = False,
) -> Any:
    """Return a fastembed TextEmbedding instance; never downloads when offline."""
    root = cache_dir or default_cache_dir()
    if offline and not model_is_cached(model, root):
        raise ModelUnavailable(
            f"Embedding model {model!r} is not cached in {root}. "
            "Run `repoe model fetch` first, or omit --offline to download it."
        )
    try:
        import fastembed  # noqa: F401
    except ImportError as exc:
        raise DenseUnavailable("fastembed is not installed") from exc
    return _cached_embedder(model, str(root))


def fetch_model(model: str = DEFAULT_MODEL, cache_dir: Path | None = None) -> Path:
    """Explicitly download model weights into the user cache."""
    root = cache_dir or default_cache_dir()
    load_embedder(model=model, cache_dir=root, offline=False)
    if not model_is_cached(model, root):
        raise DenseError(f"Model download finished but weights were not found in {root}")
    return root


def embed_texts(
    texts: list[str],
    model: str = DEFAULT_MODEL,
    dim: int | None = None,
    cache_dir: Path | None = None,
    offline: bool = False,
) -> list[tuple[float, ...]]:
    """Embed texts locally, enforcing the configured embedding dimension."""
    if not texts:
        return []
    expected = dim or model_dim(model)
    embedder = load_embedder(model, cache_dir, offline)
    vectors = [tuple(float(v) for v in vec) for vec in embedder.embed(texts, batch_size=32)]
    for vec in vectors:
        if len(vec) != expected:
            raise DenseError(
                f"Embedding dimension mismatch: model {model!r} produced {len(vec)}, "
                f"index is configured for {expected}"
            )
    return vectors


def enrich_chunk_text(path: str, text: str, symbol_names: Sequence[str]) -> str:
    """Add file/symbol context to the embedded text only; evidence stays verbatim."""
    header = f"# file: {path}\n"
    if symbol_names:
        header += "# symbols: " + ", ".join(dict.fromkeys(symbol_names)) + "\n"
    return header + text[:1800]


def embed_chunks(
    chunks: list[tuple[str, str]],
    model: str = DEFAULT_MODEL,
    dim: int | None = None,
    cache_dir: Path | None = None,
    offline: bool = False,
) -> list[tuple[str, tuple[float, ...]]]:
    """Embed (chunk_id, text) pairs while preserving chunk identity."""
    if not chunks:
        return []
    vectors = embed_texts(
        [text for _, text in chunks],
        model=model,
        dim=dim,
        cache_dir=cache_dir,
        offline=offline,
    )
    return [(chunk_id, vec) for (chunk_id, _), vec in zip(chunks, vectors, strict=True)]


def dense_search(
    store: IndexStore,
    query: str,
    model: str = DEFAULT_MODEL,
    cache_dir: Path | None = None,
    offline: bool = False,
    limit: int = 60,
) -> list[ScoredChunk]:
    """Search sqlite-vec for query embeddings; returns [] when dense channel is unavailable."""
    if not store.vec_available or store.vec_count() == 0:
        return []
    active_model = store.get_meta("embedding_model") or model
    vector = embed_texts(
        [query],
        model=active_model,
        dim=store.vec_dim,
        cache_dir=cache_dir,
        offline=offline,
    )[0]
    chunks = {c.id: c for c in store.iter_chunks()}
    results: list[ScoredChunk] = []
    for chunk_id, distance in store.vec_search(vector, limit=limit):
        chunk = chunks.get(chunk_id)
        if chunk is None:
            continue
        results.append(
            ScoredChunk(
                path=chunk.file_path,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                sha256=chunk.sha256,
                text=chunk.text,
                score=1.0 / (1.0 + max(distance, 0.0)),
                reason="dense",
            )
        )
    return results
