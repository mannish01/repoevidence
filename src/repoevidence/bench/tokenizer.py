"""Backward-compatible re-export; canonical implementation in retrieval.tokenizer."""

from repoevidence.retrieval.tokenizer import TokenizerUnavailable, count_tokens

__all__ = ["TokenizerUnavailable", "count_tokens"]
