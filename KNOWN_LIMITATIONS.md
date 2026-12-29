# Known limitations (v0.1.0)

Honest boundaries of the current implementation. Every claim below is measured or directly visible in code; none is a roadmap promise.

## Resolution and precision

- **Default syntactic resolution is conservative but not type-aware.** `Resolver` emits an edge only when a single in-repository target is proven from imports and local declarations. Python method calls through `self`/`cls` or base classes are recorded as `ambiguous` observations; `pyright` definition agreement on 59 confirmed `calls` edges in `small-py` is **0.5593** (`repoe bench --lsp-precision <indexed-repo>`), below the >= 0.95 target. For type-aware resolution meeting that gate, opt in with `repoe index --semantic` (Python + `pyright-langserver`): precision **1.0000** on 35 checked calls, with unresolved Python calls recorded as `lsp_unresolved` observations instead of guessed edges.
- **Cross-file imports in Go** use suffix matching on dotted module paths and module bindings; vendor paths and aliased package names not matching the repo-relative suffix remain unresolved observations.
- **Dynamic imports, `getattr`, re-exports through variables, and generated code** are never guessed; they become observations with reasons.

## Retrieval quality

- `med-ts` combined `exact_symbol + cross_file` recall is 0.786 (target >= 0.80); `conceptual` recall 0.500 (target >= 0.65). Dense + RRF still wins decisively over BM25 on that fixture (0.650 vs 0.000).
- `large-go` uses `bm25_graph` by default; dense indexing of 18,809 Go chunks takes tens of minutes on CPU and is opt-in (`repoe index --dense`). The benchmark harness records dense skips in `meta.skipped_ablations`.
- The cross-encoder reranker (`--rerank`, alpha=0.5 score blending) ties `hybrid_rrf` on recall@5/10 (0.9125/0.9187) and improves mrr@10 (0.950 vs 0.923) at +31 mean tokens, but adds a second ~80 MB model; it therefore remains opt-in rather than default.
- **Natural-language retrieval quality:** the 120-query gold set is now 100% hand-authored natural-language questions. On that harder set, `dense_only` recall@10 = 0.588 and `hybrid_rrf` = 0.487 (30 seed queries: `hybrid_rrf` 0.750), below the 0.80/0.65 per-type targets. The 67 MB English `bge-small-en-v1.5` embedding model and keyword BM25 are insufficient for behavior-level questions over unfamiliar code; a code-specific/larger embedding model (outside the v0.1 ~30–80 MB budget) and better query-aware fusion are needed. All numbers are reported unmodified in `docs/BENCHMARKS.md` §13.

## Scope and operations

- Source files are read-only; there is no auto-patching, hosted service, account system, or multi-user sharing.
- Single-repository, local SQLite index at `.repoevidence/index.sqlite`; no cross-repo index and no remote model API.
- Embedding and reranker weights are not shipped in the wheel; `repoe model fetch` downloads them explicitly (~67 MB and ~80 MB) and `--offline` fails clearly when absent.
- `sqlite-vec` and `fastembed` are optional at runtime in the sense that a missing native extension degrades retrieval to `bm25_graph` rather than crashing; on platforms without compatible wheels this must be verified via the CI matrix.
- Watch mode uses `watchfiles` debouncing; atomic SQLite transactions ensure readers never observe a partial index, but an OS-level crash between file write and watch notification requires `repoe index` to catch up.
- `export-graph` renders up to 300 nodes by default (deterministic circular layout), not a full force-directed layout for million-line monorepos.

## Python compatibility

- Developed and verified on Python 3.12; CI targets 3.12, 3.13 and 3.14 across Linux, macOS and Windows. Native tree-sitter / ONNX wheel availability is enforced by loose lower bounds rather than exact pins.
