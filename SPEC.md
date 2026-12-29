# Spec: RepoEvidence (working name)

> Status: **Phase 1 approved (defaults taken) — Slice 0 in progress.**

## Decisions (defaults taken on 2026-12-28)

1. **Name:** RepoEvidence, CLI `repoe` (revisable before v0.1.0 release).
2. **Index location:** `.repoevidence/index.sqlite` inside the analyzed repo, gitignored, with `--cache-dir` override.
3. **Fixtures:** `pallets/itsdangerous` (Python), `fastify/fastify` (JS + TypeScript declarations), `cli/cli` (Go), pinned to SHA + tarball checksum in `benchmarks/fixtures/`.
4. **Embedding model:** explicit `repoe model fetch`, downloaded once into user cache; `--offline` fails clearly if absent (no weights in the wheel).
5. **First LSP:** `pyright` (Python), opt-in via `--semantic`.
6. **License:** MIT.

## Assumptions

1. Local-first CLI + MCP tool; no hosted service, no accounts, no network required for core analysis.
2. Solo open-source project built over months; MIT license; Python 3.12+ on Linux/macOS/Windows.
3. The unit of truth is always the source file on disk. Every retrieved claim carries `path`, `line range`, and `SHA-256` content hash. Stale results are flagged or recomputed, never silently served.
4. Team/sharing features and autonomous code modification are **out of scope** for v0.1.
5. Base directory `/home/manish/repo-evidence`; `.repoevidence/index.sqlite` is the local index location.

See Decisions above for the choices made on the originally open questions.

## Objective

Build a local-first repository intelligence engine that gives developers and AI coding agents **verifiable, fresh, token-efficient context** about a codebase.

Who it's for: developers using Claude Code, Codex, or other MCP clients on medium-to-large polyglot repos, plus engineers onboarding onto an unfamiliar codebase.

Success looks like:
- Ask "where is the order total calculated and what breaks if I change it?" and get ranked source spans with an evidence bundle (path, lines, hash, graph provenance) matching the current files on disk.
- Edit one file and have the index update incrementally (milliseconds, not a full re-scan).
- A published benchmark proving recall and token efficiency against explicit baselines — no unmeasured "saves tokens" claim.

Non-goals: autonomous coding agent, IDE, generic RAG chatbot, hosted SaaS, multi-tenant team features.

## Tech Stack

| Layer | Choice | Rationale |
|---|---|---|
| Language | Python 3.12+ | Best ecosystem for tree-sitter, MCP SDK, local ONNX inference |
| Index store | SQLite with `FTS5` + `sqlite-vec`, WAL mode | Single file, zero server, transactional incremental writes, keyword + vector in one DB |
| Parsing | `tree-sitter` + language grammars (Python, TS/JS, Go, Rust) | Fast, error-tolerant, polyglot, precise byte spans |
| Semantic enrichment | Optional external LSP (`pyright`, `typescript-language-server`, `gopls`, `rust-analyzer`) via JSON-RPC over stdio | Type-aware references without reimplementing type checkers |
| Embeddings | Local ONNX via `fastembed` (small code/text model, ~30–80 MB) | No API key, no network after first model fetch |
| Reranking | Optional local cross-encoder, enabled only if benchmark shows gain | CPU-budgeted; fast path without it |
| Token counting | `tiktoken` (`o200k_base`, encoding file vendored for offline use) | Exact counts, no `chars/4` estimate |
| CLI | `click` | Small, stable, good `--help` |
| Watch mode | `watchfiles` | Cross-platform debounced file events |
| MCP | Official `mcp` Python SDK, stdio transport | Read-only tools by default |
| Tests | `pytest` + `pytest-asyncio` | Unit + integration + benchmark smoke |

Dependency policy: **loose lower bounds, no exact pins on native wheels**; CI tests Python 3.12, 3.13, 3.14.

## Commands

Full executable commands (run from repo root):

```
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"                 # install package + test tools
repoe index [PATH] [--watch] [--full]   # build or incrementally update the index
repoe query [PATH] "question" [--budget 1200] [--format text|json]
repoe symbols [PATH] --name "Order" [--kind class|function|method]
repoe impact [PATH] --diff <file|->      # affected symbols/tests for a diff, with evidence
repoe status [PATH] [--json] [--strict] # freshness + index diagnostics
repoe mcp [PATH] [--allow-write]        # stdio MCP server, read-only by default
repoe bench [--suite smoke|full]        # run benchmark harness, emit results JSON
pytest -q                               # unit + integration tests
python -m build                         # wheel + sdist
```

Exit codes: `0` success · `1` runtime safety/index error (message, no traceback) · `2` usage error · `3` `--strict` with stale/partial result.

## Project Structure

```
SPEC.md                    # this file, living document
ARCHITECTURE.md            # components, data model, failure modes
docs/BENCHMARKS.md         # harness design, datasets, metrics, thresholds
tasks/plan.md              # dependency-ordered implementation plan
tasks/todo.md              # discrete tasks with acceptance + verification
src/repoevidence/
  __init__.py
  cli.py                   # click commands
  config.py                # paths, budgets, feature flags
  store/
    schema.py              # SQLite DDL + migrations
    index.py               # atomic read/write transactions, content-addressed ops
    freshness.py           # hash checks, stale flagging
  parse/
    discovery.py           # .gitignore-aware, symlink-safe file walker
    syntactic.py           # tree-sitter symbol/import/call extraction per language
    languages/             # one adapter per language (~150-250 L each)
  semantic/
    provider.py            # SemanticProvider port (syntactic baseline / LSP enrichment)
    lsp.py                 # optional LSP client, response cache by file hash
  graph/
    model.py               # typed nodes, edges, observations, provenance
    identity.py            # stable symbol ID rule
    resolve.py             # conservative cross-file resolution
    incremental.py         # change propagation / reverse invalidation
  retrieval/
    lexical.py             # FTS5 BM25
    dense.py               # fastembed + sqlite-vec
    fuse.py                # RRF fusion + graph expansion
    rerank.py              # optional cross-encoder
    assemble.py            # dedup, freshness gate, tiktoken budget, evidence bundle
  mcp_server.py            # thin read-only surface over the index
  watch.py                 # watchfiles + debounce
src/repoevidence/bench/    # benchmark harness (Slice 0)
  fixtures.py              # fetch, checksum-verify, extract pinned fixture tarballs
  gold.py                  # load & validate labeled query -> evidence JSONL
  chunking.py              # deterministic line-window chunks with sha256
  tokenizer.py             # exact tiktoken counting, explicit offline failure
  baselines.py             # bm25_only and lexical_graph baselines
  metrics.py               # recall@k, MRR, evidence validity, bootstrap CI
  harness.py               # orchestrate suites, write results JSON
benchmarks/
  fixtures/                # checksum-pinned fixture repo manifests (no vendored copies)
  gold/                    # labeled query -> evidence JSONL
  results/                 # committed benchmark result JSON files
tests/                     # mirrors src/, unit + integration + safety tests
```

## Code Style

Small modules, single responsibility, typed boundaries, no god files. Any module over ~400 lines is a smell to refactor, not a badge of depth. Every graph edge is a fact with provenance; uncertainty lives in a separate `observations` table.

```python
# Provenance is explicit and mandatory; uncertain relationships never become edges.
@dataclass(frozen=True)
class Edge:
    src_id: str
    dst_id: str
    kind: Literal["imports", "calls", "inherits", "references"]
    provenance: Literal["syntactic", "type_resolved", "inferred"]
    source_path: str
    start_line: int
    end_line: int
    source_hash: str

@dataclass(frozen=True)
class EvidenceSpan:
    path: str
    start_line: int
    end_line: int
    sha256: str          # hash of file content at index time
    score: float
    reason: str          # why this span was retrieved
```

Conventions: `ruff` format + lint, `mypy --strict` on `src/`, relative paths only in stored data (no absolute machine paths), atomic writes, `.gitignore` and symlink safety on all file operations.

## Testing Strategy

| Level | What it covers | Location |
|---|---|---|
| Unit | Parsers, identity rule, resolver, FTS/vector queries, token budget, freshness | `tests/unit/` |
| Integration | Full index → query → evidence on temporary repos; watch/incremental updates | `tests/integration/` |
| Safety | Symlink escape, path traversal, ownership checks, source files never modified | `tests/safety/` |
| Benchmark smoke | Subset of gold queries + 1-file incremental check, must finish < 60 s in CI | `pytest -q` via `tests/benchmark_smoke.py` |
| Full benchmark | All suites, resource and latency measurements, results committed | `repoe bench --suite full` |

Target: every bug fix ships with a regression test; no test deleted to make CI green. Coverage gate on `src/` >= 80% once v0.1 lands.

## Boundaries

- **Always:** run `pytest -q`, `ruff check`, `mypy` before commits; validate all input paths; keep source files read-only; update `SPEC.md` and `BENCHMARKS.md` in the same PR when behavior or metrics change.
- **Ask first:** adding dependencies, changing the SQLite schema after v0.1, enabling write/agent tools, adding a new language or LSP, changing metric definitions.
- **Never:** commit secrets, model weights, fixture tarballs, or `results/` scratch files; hard-pin native wheels; store absolute paths; return unhashed evidence; guess an ambiguous edge.

## Success Criteria

v0.1.0 is done when all are true and measured on the published harness:

1. `repoe index`, `query`, `symbols`, `impact`, `status`, `mcp` work on Python + TypeScript fixture repos with 0 unhandled tracebacks.
2. 100% of returned evidence spans match current on-disk file hashes (`status --strict` exit 0 on an unchanged freshly indexed repo).
3. `recall@10 >= 0.80` on exact-symbol and cross-file queries; hybrid + rerank beats BM25-only and lexical+graph baselines on the full gold set. **v0.1.0 status: not met on the 120 hand-authored natural-language queries** (`dense_only` 0.588, `hybrid_rrf` 0.487; seed subset `hybrid_rrf` 0.750); measured without threshold relaxation in `docs/BENCHMARKS.md` §13. Rerank blending ties recall and improves MRR on the seed suite but is opt-in.
4. One-file incremental update in `med-ts` takes <= 5% of full re-index wall time.
5. MCP server passes a real stdio client test; no write/shell tools registered without `--allow-write`.
6. `SPEC.md`, `ARCHITECTURE.md`, `docs/BENCHMARKS.md` match the code; CI green on Python 3.12–3.14; real v0.1.0 GitHub release with description, topics, and demo GIF.

## Open Questions

None blocking Slice 0. Revisit the project name and first LSP before Slice 4.
