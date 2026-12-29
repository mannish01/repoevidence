# RepoEvidence

Local-first, evidence-backed repository intelligence for developers and AI coding agents.

**v0.1.0** — Python, TypeScript/JS, Go and Rust indexing; incremental/watch; hybrid local retrieval; read-only CLI and MCP. See [SPEC.md](SPEC.md), [ARCHITECTURE.md](ARCHITECTURE.md), [docs/BENCHMARKS.md](docs/BENCHMARKS.md), [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md), and [tasks/plan.md](tasks/plan.md).

## What exists today

- **SQLite + WAL index** at `.repoevidence/index.sqlite` (override with global `--cache-dir`) with FTS5, `sqlite-vec`, typed symbols, provenance-tagged edges, uncertainty observations, and exact `tiktoken o200k_base` counts using a vendored offline encoding file. Source files are read-only.
- **Polyglot tree-sitter graph**: Python, TypeScript/JS (incl. `.d.ts`), Go and Rust declarations, imports, call sites and class/receiver relationships. Ambiguous, dynamic and external targets are recorded as observations rather than guessed edges.
- **Freshness-gated retrieval**: every returned span carries `path`, `line range`, `sha256`, score and reason; stale or missing files are excluded; output never exceeds the exact token budget.
- **Incremental + watch mode**: diff-driven updates with bounded reverse-edge invalidation (`correctness_parity = 0`), `repoe watch`, read-only `repoe impact --diff` and `repoe review --diff`.
- **Hybrid retrieval**: local ONNX embeddings (`BAAI/bge-small-en-v1.5`, explicit `repoe model fetch`), RRF fusion, 1-hop graph expansion, symbol-name candidates, optional cross-encoder rerank behind `--rerank`.
- **Opt-in LSP resolution** (`repoe index --semantic`, Python + `pyright-langserver`): hash-keyed SQLite cache, 2 s timeout, clean fallback; 1.0000 call-edge precision vs pyright vs 0.5593 for default syntactic mode (see `KNOWN_LIMITATIONS.md`).
- **CLI + read-only MCP stdio server** (`index`, `query`, `symbols`, `status`, `impact`, `review`, `watch`, `model`, `export-graph`, `bench`, `mcp`).

Measured on the 120-query gold set (`benchmarks/results/v0.1.0-120q.json`, 1200-token budget): `bm25_only` recall@10 = 0.333 → `hybrid_rrf` = 0.919 (mrr 0.923, 1094 mean tokens, evidence validity 1.000) on Python + TS fixtures; `bm25_graph` across all 3 fixtures = 0.858. Every number is reproducible with `repoe bench --suite full` (164 s with cached embeddings).

## Setup

```
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
ruff check src tests
mypy --strict
repoe bench --fetch-fixtures
repoe bench --validate-gold
repoe bench --suite smoke --no-dense      # CPU-only CI gate
repoe model fetch                         # explicit local model weights (67 MB)
repoe bench --suite smoke                 # includes dense + RRF ablations
```

## Typical use

```
repoe --cache-dir /path/to/shared-index index /path/to/repo   # optional index override
repoe index /path/to/repo                 # add --semantic for opt-in pyright resolution
repoe status /path/to/repo --strict --lsp
repoe query /path/to/repo "how are timestamps signed" --budget 1200
repoe symbols /path/to/repo --name get_signature
git diff > changes.patch && repoe review /path/to/repo --diff changes.patch
repoe watch /path/to/repo
repoe export-graph /path/to/repo -o graph.html
repoe mcp /path/to/repo                   # read-only stdio MCP server
```

Add `--dense` to `repoe index` to store embeddings; `query --profile auto` uses hybrid retrieval when embeddings are present and falls back to `bm25_graph` otherwise. `--offline` never downloads model weights and fails clearly if they are missing. `--rerank` opts into the cross-encoder, which did not beat `hybrid_rrf` on the ablation gate.

## License

MIT — see [LICENSE](LICENSE).
