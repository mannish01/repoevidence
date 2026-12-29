# Benchmark harness design

Purpose: make every performance and quality claim about RepoEvidence **measurable, reproducible, and comparable to explicit baselines**. This document is written before the engine exists so the engine is built against the test, not the reverse.

## 1. Fixtures

Three permissively licensed OSS repositories, pinned to exact commit SHAs, with three size tiers:

| ID | Language | Measured size (pinned commit) | Role |
|---|---|---|---|
| `small-py` | Python (`pallets/itsdangerous`) | 15 files, 1,712 LOC | Fast iteration, full LSP ground truth |
| `med-ts` | JavaScript + `.d.ts` (`fastify/fastify`) | 33 TS files, 8,281 LOC (+ JS impl) | Incremental latency + polyglot parsing |
| `large-go` | Go (`cli/cli`) | 1,137 files, 352,238 LOC | Scale, memory, index size |

Selection rules: MIT/Apache/BSD license, stable build, no generated/vendor code dominating LOC, mixes call graphs and inheritance/interfaces. Fixture **manifests** (URL, SHA, checksum, license) live in `benchmarks/fixtures/`; tarballs are fetched by `repoe bench --fetch-fixtures` into a cache outside git, verified by checksum, never vendored.

## 2. Gold evidence sets

`benchmarks/gold/<fixture>.jsonl`, 120 items (40 per fixture), **all hand-authored in natural language** against the pinned commits: 30 original seed queries plus 90 curated behavior/design questions (`benchmarks/apply_hand_authored.py` installs them). Every `required_spans` path and line range is validated by `repoe bench --validate-gold`. Earlier intermediate results on 90 mechanically declaration-named generated queries are retained in `benchmarks/results/ablations-s4.json` and section 12 for comparison; they are **not** the final gate.

```json
{
  "id": "med-ts-017",
  "query": "where is the request signature verified before dispatch",
  "type": "conceptual",
  "required_spans": [{"path": "src/auth/verify.ts", "start_line": 42, "end_line": 68}],
  "required_symbols": ["AuthVerifier.verifySignature"],
  "distractor_paths": ["src/auth/legacy.ts"],
  "notes": "must include the call site in dispatcher.ts, not only the definition"
}
```

Query types (balanced across fixtures):
- `exact_symbol` — unambiguous name lookup (~25%)
- `cross_file` — call chain or import chain across 2+ files (~30%)
- `conceptual` — natural-language description of behavior (~30%)
- `impact` — "what depends on X" (~10%)
- `adversarial` — ambiguous names, dynamic dispatch, or a claim about code that no longer exists (~5%)

Labeling discipline: one author writes, a second checks against the pinned commit; disagreements resolved by source inspection. Gold files are versioned with the fixture SHA; changing either invalidates the other.

## 3. Metrics

### Retrieval quality (primary)

For each query, retrieve a bounded candidate set (max 12 spans, `--budget 1200` tokens):

- `recall@5`, `recall@10`: fraction of `required_spans` overlapping a returned span (line-range overlap >= 50% of the required span, same path).
- `MRR@10`: reciprocal rank of the first relevant span.
- `evidence_validity`: fraction of returned spans whose `sha256` matches the on-disk file **at evaluation time** (target 100%).
- `tokens_used`: exact count via `tiktoken` `o200k_base` over assembled output, not an estimate.
- `distractor_rate`: fraction of returned spans from `distractor_paths`.

Report macro-averaged per query type **and** overall, with 95% bootstrap confidence intervals over queries.

### Graph quality (when LSP ground truth exists)

On `small-py` and `med-ts`, derive ground truth from `pyright` / `typescript-language-server` `findReferences` on a sampled set of 200 symbols:
- Resolved-edge **precision** and **recall** against LSP references, broken down by `provenance` (`syntactic` vs `type_resolved`).
- `ambiguous / unresolved` rate: fraction of call sites recorded as observations rather than guessed edges (higher is *safer*, not worse — report alongside precision).

### Incremental performance

Apply scripted mutations to a pinned fixture checkout (single-line edit, 10-file edit, symbol rename, file add/delete), measured on warm cache, p50/p95 over 10 runs:
- `index_full_ms` — cold full index
- `index_incremental_ms` — update after mutation
- `incrementality_ratio = index_incremental_ms / index_full_ms`
- `watch_latency_ms` — mutation applied → `status` reports FRESH
- `correctness_parity` — incremental index equals a fresh full index on symbols/edges/chunks (exact structural diff; must be 0 differences)

### Freshness detection

Inject 20 deliberately stale claims/spans (edit lines without re-indexing; delete a file; move a symbol):
- `stale_detection_rate` — fraction detected by `status --strict` and refused/flagged by `query` (target 1.00).
- `false_stale_rate` — stale flags on unchanged repos (target 0.00 over 20 repeated checks).

### Resource envelope

Peak RSS, index size / repo size, cold query p95, MCP `get_context` p95, all per fixture.

## 4. Baselines (every result reports these alongside the engine)

| Baseline | What it is |
|---|---|
| `bm25_only` | FTS5 BM25, no embeddings, no graph expansion, same token budget |
| `lexical_graph` | kiteHut-style lexical + 1-hop graph ranking, same budget, exact token counting |
| `dense_only` | Vector KNN only, same budget |
| `full` | RRF fusion + graph expansion + optional rerank |

Component ablation (`full` minus each stage) is mandatory before enabling any optional stage by default. A stage ships enabled **only** if it improves `recall@10` or reduces `tokens_used` at equal-or-better recall beyond the bootstrap CI.

## 5. v0.1 acceptance thresholds

Measured on the full gold set at pinned commits:

| Metric | Threshold |
|---|---|
| `recall@10` on `exact_symbol` + `cross_file` | >= 0.80 |
| `recall@10` on `conceptual` | >= 0.65 |
| `full` vs `lexical_graph` | >= +0.05 `recall@10` or >= 25% fewer tokens at equal recall |
| `evidence_validity` | 1.00 |
| `stale_detection_rate` | 1.00 |
| `incrementality_ratio` (1-file edit, `med-ts`) | <= 0.05 |
| `correctness_parity` | 0 structural differences |
| Resolved-edge precision (`small-py`) | >= 0.95 (no guessed edges) |

Thresholds are targets to argue about, not to quietly relax. Changing a threshold requires a PR that updates this file and explains why with measured data.

## 6. Anti-gaming rules

- Fixed candidate/token budgets across all baselines; no baseline is handicapped.
- All queries in the gold set are reported; no cherry-picking or post-hoc relabeling.
- Results files include git SHA, tool version, fixture SHAs, model name/version, OS, Python version, and raw per-query scores.
- CI runs `repoe bench --suite smoke` (10 gold queries per fixture + fixture checksum verification, < 60 s); full suite runs locally or on a nightly job and results are committed to `benchmarks/results/`.

## 7. Commands

```
repoe bench --fetch-fixtures         # download + verify pinned fixture checksums
repoe bench --suite smoke            # fast CI gate
repoe bench --suite full             # full gold set + baselines + ablations
repoe bench --suite full --json benchmarks/results/v0.1.0.json
```

Output: one JSON file with metadata, aggregate metrics + confidence intervals, baseline comparisons, ablation table, and per-query raw scores.

## 8. Measured Slice 0 baselines

`benchmarks/results/baselines-s0.json` — 30 seed queries, exact `tiktoken o200k_base` counting, 1200-token budget, 12-span cap:

| Baseline | recall@10 (95% CI) | mrr@10 | mean tokens | evidence validity |
|---|---|---|---|---|
| `bm25_only` | 0.317 [0.183, 0.483] | 0.141 | 1164 | 1.000 |
| `lexical_graph` (import-neighbor proxy) | 0.300 [0.167, 0.450] | 0.141 | 1169 | 1.000 |

The naive import-neighbor expansion slightly **hurt** recall on this seed set — which is exactly why the harness exists: no component ships enabled unless it beats the simpler baseline on measured data.

## 9. Measured Slice 1 engine

`benchmarks/results/slice1.json` — same 30 queries, budget and cap; `slice1_py` applies to the 10 `small-py` (Python) queries only, using symbol-aligned chunks, FTS5 BM25, exact symbol-name candidates, and 1-hop graph neighbors:

| Engine | n | recall@10 (95% CI) | mrr@10 | mean tokens | evidence validity |
|---|---|---|---|---|---|
| `bm25_only` | 30 | 0.317 [0.183, 0.483] | 0.141 | 1164 | 1.000 |
| `lexical_graph` | 30 | 0.300 [0.167, 0.450] | 0.141 | 1169 | 1.000 |
| `slice1_py` | 10 (`small-py`) | 0.850 [0.650, 1.000] | 0.800 | 1112 | 1.000 |

On `small-py`, `slice1_py` beats `bm25_only` by +0.533 recall@10 and uses 60 fewer mean tokens; `exact_symbol` + `cross_file` recall is 1.000 (8/8), `conceptual` 0.500 (1/2), `impact` 0.500, `adversarial` 1.000.

## 10. Measured Slice 3 ablations

`benchmarks/results/ablations-s3.json` — all 30 gold queries, 1200-token budget, 12-span cap, exact `tiktoken o200k_base` counts, `BAAI/bge-small-en-v1.5` (384 dims) and `Xenova/ms-marco-MiniLM-L-6-v2` reranker downloaded explicitly into the local cache. Results include a freshness-extension fix that made dense/hybrid evidence work on non-Python fixtures.

| Profile | n | recall@10 (95% CI) | mrr@10 | mean tokens | evidence validity |
|---|---|---|---|---|---|
| `bm25_only` | 30 | 0.317 [0.183, 0.483] | 0.141 | 1164 | 1.000 |
| `lexical_graph` | 30 | 0.300 [0.167, 0.450] | 0.141 | 1169 | 1.000 |
| `slice1_py` (`bm25_graph`, `small-py` only) | 10 | 0.850 [0.650, 1.000] | 0.800 | 1106 | 1.000 |
| `dense_only` | 30 | 0.450 [0.283, 0.600] | 0.379 | 1152 | 1.000 |
| `hybrid_rrf` | 30 | 0.483 [0.333, 0.633] | 0.387 | 1153 | 1.000 |
| `hybrid_rerank` | 30 | 0.483 [0.350, 0.633] | 0.340 | 1163 | 1.000 |

Per fixture (`recall@10`, `hybrid_rrf` vs `bm25_only`): `small-py` 0.900 vs 0.700, `med-ts` 0.150 vs 0.000 (`dense_only` 0.250), `large-go` 0.400 vs 0.250. On `small-py`, where the full symbol graph is active, `exact_symbol` + `cross_file` recall is 1.000 (8/8).

**Gate decision:** `hybrid_rrf` is enabled by default when a dense index (`repoe index --dense`) is present: +0.166 overall recall@10 over `bm25_only` and +0.183 over `lexical_graph`, with equal validity and one fewer mean token. The cross-encoder reranker ties recall but reduces MRR (0.340 vs 0.387) and increases tokens, so it stays **opt-in** behind `--rerank` / `repoe_get_context(rerank=True)`. Polyglot per-type thresholds (`exact_symbol + cross_file >= 0.80`) remained unmet on JS/Go until language adapters landed in Slice 4.

## 11. Slice 4 polyglot and LSP measurements

`benchmarks/results/ablations-s4.json` — all 30 gold queries, 1200-token budget, 12-span cap, polyglot adapters active (Python, TypeScript/JS, Go, Rust):

| Profile | n | recall@10 (95% CI) | mrr@10 | mean tokens | evidence validity |
|---|---|---|---|---|---|
| `bm25_only` | 30 | 0.317 [0.183, 0.483] | 0.141 | 1164 | 1.000 |
| `lexical_graph` | 30 | 0.300 [0.167, 0.450] | 0.141 | 1169 | 1.000 |
| `slice1_py` (`bm25_graph`, all 3 fixtures) | 30 | 0.650 [0.500, 0.800] | 0.656 | 1095 | 1.000 |
| `dense_only` (`small-py` + `med-ts`) | 20 | 0.650 [0.475, 0.825] | 0.551 | 1093 | 1.000 |
| `hybrid_rrf` (`small-py` + `med-ts`) | 20 | 0.775 [0.625, 0.900] | 0.742 | 1054 | 1.000 |
| `hybrid_rerank` (`small-py` + `med-ts`) | 20 | 0.675 [0.500, 0.850] | 0.441 | 1131 | 1.000 |

Per fixture (`recall@10`, `hybrid_rrf` / `bm25_graph` vs `bm25_only`): `small-py` 0.900 / 0.850 vs 0.700; `med-ts` 0.650 / 0.600 vs 0.000; `large-go` 0.500 (`bm25_graph`) vs 0.250. Dense ablations on `large-go` are skipped unless `repoe index --dense` is explicitly run there: embedding 18,809 Go chunks (~352k LOC) on CPU takes tens of minutes, so dense indexing remains opt-in for very large repositories and the harness records the skip in `meta.skipped_ablations`. Reranking still loses to `hybrid_rrf` and stays opt-in.

- `med-ts` index: 305 files, 1665 symbols, 527 edges, 5607 chunks; `exact_symbol` 0.800, `cross_file` 0.750 (combined 0.786, just below the 0.80 gate).
- `large-go` index: 1199 files, 10797 symbols, 4587 edges, 18809 chunks; full build ~47 s on CPU.
## 12. Intermediate 120-query harness (declaration-named generated queries)

Retained for comparison only; superseded by section 13, which uses 100% hand-authored natural-language queries.

`benchmarks/results/v0.1.0-120q.json` — all 120 gold queries, 1200-token budget, 12-span cap, exact `tiktoken o200k_base` counts (embedder instances cached per process; 164 s full suite):

| Profile | n | recall@10 (95% CI) | mrr@10 | mean tokens | evidence validity |
|---|---|---|---|---|---|
| `bm25_only` | 120 | 0.333 [0.254, 0.417] | 0.250 | 1152 | 1.000 |
| `lexical_graph` | 120 | 0.329 [0.250, 0.413] | 0.250 | 1157 | 1.000 |
| `slice1_py` (`bm25_graph`, all 3 fixtures) | 120 | 0.858 [0.796, 0.908] | 0.868 | 1014 | 1.000 |
| `dense_only` (`small-py` + `med-ts`) | 80 | 0.750 [0.656, 0.831] | 0.606 | 1023 | 1.000 |
| `hybrid_rrf` (`small-py` + `med-ts`) | 80 | 0.919 [0.869, 0.963] | 0.923 | 1094 | 1.000 |
| `hybrid_rerank` (`small-py` + `med-ts`, alpha=0.5) | 80 | 0.919 [0.869, 0.963] | 0.950 | 1125 | 1.000 |

Per-type on `hybrid_rrf`: `exact_symbol` 0.970, `cross_file` 0.917, `conceptual` 0.923, `impact` 0.812, `adversarial` 0.500. On `med-ts`, `exact_symbol` 0.941 and `cross_file` 0.917 (combined 0.928 ≥ 0.80), `conceptual` 0.917 ≥ 0.65 — the Slice 4 per-type gate is now met. On `large-go` (`bm25_graph`), `exact_symbol` 0.840 and `cross_file` 0.667 (combined 0.806 ≥ 0.80).

**Reranker update:** replacing RRF scores with cross-encoder scores regressed `exact_symbol` recall (0.970 → 0.848). Blending with `alpha=0.5` (half candidate score, half normalized cross-encoder score, `REPOEVIDENCE_RERANK_ALPHA`) restores recall@5 (0.9125) and recall@10 (0.919) to parity with `hybrid_rrf` while improving mrr@10 from 0.923 to 0.950 at +31 mean tokens. Because it adds a second ONNX model (~80 MB) and token cost without a recall gain, it remains opt-in behind `--rerank` rather than enabled by default.

## 13. Final v0.1.0 120-query hand-authored harness

`benchmarks/results/v0.1.0-120q.json` — 120 hand-authored natural-language queries, 1200-token budget, 12-span cap, exact `tiktoken o200k_base` counts, enriched dense chunks (file path + in-range symbol names prepended to embedded text only; returned evidence remains verbatim), cached ONNX embedders:

| Profile | n | recall@10 (95% CI) | mrr@10 | mean tokens | evidence validity |
|---|---|---|---|---|---|
| `bm25_only` | 120 | 0.254 [0.179, 0.333] | 0.114 | 1163 | 1.000 |
| `lexical_graph` | 120 | 0.250 [0.175, 0.329] | 0.114 | 1168 | 1.000 |
| `slice1_py` (`bm25_graph`, all 3 fixtures) | 120 | 0.287 [0.208, 0.367] | 0.232 | 1077 | 1.000 |
| `dense_only` (`small-py` + `med-ts`) | 80 | 0.588 [0.481, 0.688] | 0.414 | 1145 | 1.000 |
| `hybrid_rrf` (`small-py` + `med-ts`) | 80 | 0.487 [0.381, 0.594] | 0.317 | 1045 | 1.000 |
| `hybrid_rerank` (`small-py` + `med-ts`, alpha=0.5) | 80 | 0.475 [0.369, 0.588] | 0.324 | 1132 | 1.000 |

Per-type (`dense_only` / `hybrid_rrf`): `exact_symbol` 0.740 / 0.520, `cross_file` 0.417 / 0.417, `conceptual` 0.318 / 0.545, `impact` 0.500 / 0.333, `adversarial` 0.000 / 0.250.

**Honest gate status:** on natural-language questions, the small 67 MB English ONNX model plus BM25 does **not** meet the >= 0.80 `exact_symbol + cross_file` or >= 0.65 `conceptual` thresholds. Weighted RRF (dense 2×) and reranker blending were tested and did not close the gap; these results are reported unmodified rather than relaxing thresholds or reverting to symbol-named queries. On the 30 hand-labeled seed queries (where questions name symbols more often), `hybrid_rrf` recall@10 = 0.750. Closing the natural-language gap requires a code-specific/larger embedding model and expanded query-aware reranking, beyond the v0.1 model budget — see `KNOWN_LIMITATIONS.md`.

- **LSP precision — two modes:** `repoe bench --lsp-precision <indexed-repo>` compares confirmed `calls` edges on `small-py` with `pyright-langserver` definitions at the exact tree-sitter callee identifier position.
  - Default syntactic index (`repoe index`): 0.5593 agreement (33/59). Conservative — ambiguous targets become observations — but not type-aware, so the >= 0.95 target does **not** apply to this mode.
  - Opt-in semantic index (`repoe index --semantic`): `LspProvider` (hash-keyed SQLite cache, 2 s timeout, clean fallback) wires `pyright` definitions into `type_resolved` edges and suppresses syntactic guessing for Python calls; measured precision **1.0000** (35/35, 86 `type_resolved` edges), meeting the >= 0.95 gate for type-aware resolution.
