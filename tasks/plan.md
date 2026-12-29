# Implementation plan

Ordered by dependency, not by excitement. Each slice is a working vertical increment with a verification checkpoint. Phase 1 (spec) must be approved before Phase 4 (implementation) begins.

## Dependency graph

```
S0 harness + spec ──▶ S1 v0.1 single-language ──▶ S2 incremental + watch
                              │                          │
                              └──────────▶ S3 hybrid retrieval ◀┘
                                                  │
                                    ┌─────────────┴─────────────┐
                                    ▼                           ▼
                              S4 polyglot + LSP          (benchmark gate)
                                    │
                                    └──────────▶ S5 agentic + local UX
```

## Slice 0 — Spec + benchmark harness (first, non-negotiable)

- Pin 3 fixture repos with checksums; write ~120 labeled gold queries; build `repoe bench` with `bm25_only` and `lexical_graph` baselines, `tiktoken` counting, and confidence intervals.
- **Checkpoint:** `repoe bench --suite smoke` passes on baselines alone; metrics are real numbers before any engine code exists.
- **Why first:** without this, "hybrid retrieval is better" and "incremental is fast" are opinions. With it, every subsequent task has a pass/fail gate.

## Slice 1 — v0.1: one language, done properly

- SQLite schema + atomic store; `.gitignore`/symlink-safe discovery; tree-sitter Python extraction; conservative resolver with `observations` table; FTS5 retrieval + evidence gate; `tiktoken` budget; CLI (`index`, `query`, `symbols`, `status`); read-only MCP stdio server.
- **Checkpoint:** `pytest -q`, `mypy --strict`, and `repoe bench --suite smoke` against `small-py` with >= 0.70 `recall@10` on lexical baseline; MCP stdio client test passes; `status --strict` exit 0 on unchanged repo.

## Slice 2 — Incremental + watch mode

- Stable symbol IDs; diff-driven recomputation; bounded reverse-edge invalidation; `watchfiles` debounce; `impact` command (read-only, evidence-backed).
- **Checkpoint:** `correctness_parity = 0`, `incrementality_ratio <= 0.05` on `med-ts`, `stale_detection_rate = 1.00`, no partial index visible to a concurrent reader.

## Slice 3 — Hybrid retrieval + reranking

- `fastembed` + `sqlite-vec`; RRF fusion; 1-hop graph expansion; dedup + freshness gate + exact token budget; optional cross-encoder rerank behind a flag; ablations against all baselines.
- **Checkpoint:** acceptance thresholds in `docs/BENCHMARKS.md` met on full gold set; optional stages enabled by default **only** where ablation proves gain. If dense or rerank does not beat BM25+graph, leave it opt-in and say so in the README.

## Slice 4 — Polyglot + LSP enrichment

- Language adapter interface; TypeScript/JS first, then Go, Rust; `SemanticProvider` + `LspProvider` with hash-keyed response cache and graceful fallback; graph precision measurement against LSP ground truth.
- **Checkpoint:** `med-ts` and `large-go` indexed within resource envelope; resolved-edge precision >= 0.95; missing/slow LSP degrades cleanly to syntactic with explicit status.

## Slice 5 — Agentic output + local UX

- Evidence-backed `impact --diff` and PR-oriented review summary (read-only); single static offline HTML graph explorer reading the index, served on `localhost` or opened as a file; documentation polish and v0.1.0 release.
- **Checkpoint:** real stdio MCP client run (Claude Code / Codex) on a live repo; all success criteria in `SPEC.md` satisfied; release published with description, topics, demo GIF.

## Explicitly deferred (do not start early)

Autonomous patching / `--allow-write`, multi-user sharing, hosted service, auth/billing, non-tree-sitter languages, cross-repo indexes, incremental embedding updates for dependent chunks.

## Risks and mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Gold labeling takes longer than expected | High | Start with 40 queries for Slice 0 checkpoint, expand to 120 before Slice 3 gate |
| `sqlite-vec` wheel fails on some platform | Medium | CI matrix 3.12–3.14 × Linux/macOS/Windows; `full` degrades to `bm25_graph` profile if unavailable |
| Symbol identity churn breaks incremental parity | High | Differential test comparing incremental vs fresh index on every mutation fixture |
| Embeddings add latency without quality gain | Medium | Ablation gate in Slice 3; no default enablement without measured gain |
| Scope creep into a dashboard/backend | High | Local UX is a single static file reading SQLite; no server framework, no Postgres |
| LSP cold-start dominates watch latency | Medium | Opt-in, long-lived in watch mode, hash-keyed cache, never on critical path by default |

## Parallelizable work (if you get help later)

Fixture acquisition + gold labeling, language adapters, and offline HTML explorer are independent of the core retrieval pipeline. Everything else is sequential on the index schema.
