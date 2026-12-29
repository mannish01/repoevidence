# Architecture: RepoEvidence

Companion to `SPEC.md`. Describes component boundaries, the SQLite data model, the retrieval pipeline, incremental invalidation, and failure modes.

## 1. System shape

One Python package, one SQLite file, no services.

```
CLI / MCP  ──▶  Retrieval pipeline  ──▶  SQLite index (FTS5 + sqlite-vec)
                        ▲                        ▲
                        │                        │
                 Evidence gate ◀── Freshness ◀── Incremental updater
                                                  ▲
                                    tree-sitter  +  optional LSP
```

Components communicate through typed dataclasses, never through raw SQL or dicts across boundaries. Source files are **read-only** inputs; the only writes are the index file and (optionally) an offline HTML export requested explicitly.

## 2. Data model (SQLite, schema v2)

```sql
index_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)
-- schema_version, repo_id, updated_at, extensions, embedding_model, embedding_dim, lsp_status

files(path TEXT PRIMARY KEY, sha256 TEXT NOT NULL, size INT, mtime_ns INT,
      language TEXT, status TEXT NOT NULL, indexed_at TEXT, error TEXT)
-- status: indexed | stale | failed | skipped

symbols(id TEXT PRIMARY KEY, file_path TEXT NOT NULL REFERENCES files(path) ON DELETE CASCADE,
        qualified_name TEXT NOT NULL, kind TEXT NOT NULL,
        start_line INT, end_line INT, start_byte INT, end_byte INT,
        node_path TEXT NOT NULL, signature_hash TEXT NOT NULL,
        provenance TEXT NOT NULL)

edges(src_id TEXT NOT NULL, dst_id TEXT NOT NULL, kind TEXT NOT NULL,
      provenance TEXT NOT NULL, source_path TEXT NOT NULL,
      start_line INT, end_line INT, sha256 TEXT NOT NULL,
      PRIMARY KEY (src_id, dst_id, kind, provenance))
-- kind: imports | calls | inherits | references
-- provenance: syntactic | type_resolved | inferred

observations(id TEXT PRIMARY KEY, source_path TEXT, start_line INT, end_line INT,
             sha256 TEXT, expression TEXT, state TEXT NOT NULL,
             candidates_json TEXT, reason TEXT)
-- state: ambiguous | unresolved | external | dynamic
-- Edges are facts. Uncertainty lives here, never as an edge.

chunks(id TEXT PRIMARY KEY, file_path TEXT, symbol_id TEXT,
       start_line INT, end_line INT, sha256 TEXT NOT NULL,
       text TEXT NOT NULL, token_count INT NOT NULL)
fts_chunks USING fts5(chunk_id UNINDEXED, path UNINDEXED, start_line UNINDEXED,
                      end_line UNINDEXED, sha256 UNINDEXED, text)
vec_chunks USING vec0(chunk_id TEXT PRIMARY KEY, embedding FLOAT[dim])
```

`vec0` dimensions are model-dependent; the configured dimension is recorded in `index_meta` and enforced at index time. Every row that quotes source stores its file `sha256` so evidence validity is a single lookup.

### Symbol identity (hardest problem in incremental mode)

`id = sha256(repo_id + "\0" + normalized_qualified_name + "\0" + occurrence_index)`

- `normalized_qualified_name` uses language-level scope separators (`.` / `::`), strips comments and whitespace, and lowercases only where the language is case-insensitive.
- `occurrence_index` disambiguates overloads, local duplicates, and same-name definitions in one scope, ordered by `(start_byte, signature_hash)`.
- Constraint: editing a symbol's *name* is treated as delete + insert, and reverse-edge invalidation handles the fallout. Renames are not tracked as identity continuity; that is deliberate, not a bug. Documented in `KNOWN_LIMITATIONS.md` once v0.1 ships.

## 3. Component boundaries

| Module | Owns | Does NOT own |
|---|---|---|
| `parse/discovery.py` | `.gitignore`-aware, symlink-safe file enumeration, language detection | Parsing, hashing policy |
| `parse/languages/*` | tree-sitter queries → symbols, imports, call sites, spans | Resolution, storage |
| `semantic/provider.py` | `SyntacticProvider`, `LspProvider` JSON-RPC over stdio, hash-keyed SQLite response cache, 2 s timeout | Being required for correctness |
| `export/graph_html.py` | Single static strict-CSP HTML graph explorer | Server/backend, network calls |
| `graph/resolve.py` | Conservative resolution to unique in-repo targets, provenance tagging | Embeddings, retrieval |
| `graph/incremental.py` | Diff → affected files → reverse-edge invalidation set | Watch event loop |
| `store/index.py` | Atomic SQLite transactions (WAL), content-addressed upserts | Business rules |
| `retrieval/*` | Query → ranked, deduped, fresh, token-budgeted evidence bundle | MCP protocol |
| `mcp_server.py` | Thin tool registration + argument validation over retrieval/graph | Indexing, file access outside repo root |

## 4. Retrieval pipeline

```
query
  │
  ├─▶ identifier expansion (camelCase/snake_case split, symbol literals)
  │
  ├─▶ candidate channels (profile-dependent)
  │     ├─ FTS5 BM25 over symbol-aligned chunks (lexical exactness)
  │     ├─ sqlite-vec L2 KNN over query embedding when --dense was indexed
  │     └─ exact symbol-name candidates split to MAX_SYMBOL_CHUNK_LINES
  │
  ├─▶ RRF fusion (k=60) for hybrid; 1-hop graph expansion of top lexical anchors
  ├─▶ optional cross-encoder rerank (--rerank; lost to hybrid_rrf on the gate, opt-in)
  ├─▶ overlap dedup, freshness gate (drop stale/missing paths)
  └─▶ exact tiktoken o200k_base budget (1200 tokens, max 12 spans) + EvidenceSpan bundle
```

Every returned span includes `path`, `start_line`, `end_line`, `sha256`, `score`, and `reason`. The MCP `get_context` tool returns the bundle plus `index_status` so an agent can verify or refuse stale knowledge. No whole-file dumps.

Defaults: `--budget 1200` tokens, max 12 spans, max 1-hop graph expansion. All bounded so latency and context pollution stay predictable.

## 5. Incremental update and watch mode

1. `watchfiles` (`repoe watch`) yields changed paths; debounce 300 ms; coalesce bursts, or call `update_index` directly.
2. Discover current paths and hash all candidate source files; compare against `files.sha256` to derive `changed` (new, edited, deleted).
3. Parse only changed files; compare each file's sorted declaration signature `(qualified_name, kind, start_line, end_line, signature_hash)` before and after.
   - Body/comment-only edits invalidate only that file's own rows (and its vectors when `--dense`).
   - Declaration changes additionally invalidate reverse `edges` and `observations` mentioning changed paths/symbol IDs, iteratively up to `MAX_INVALIDATION_ROUNDS = 6`.
4. In one SQLite transaction: `replace_file`/`delete_file` for affected paths and `updated_at`. `store.snapshot()` excludes volatile `indexed_at` so differential parity with a full build is exact (0 differences).
5. `status` compares `files.sha256` with current on-disk hashes; any mismatch or new/deleted file ⇒ `STALE`/`PARTIAL` with the exact path list.

Failure atomicity: WAL + single transaction means an MCP client never observes a half-updated index. A crash during a watch update rolls back cleanly and `status` detects staleness on next run.

## 6. Semantic provider (LSP enrichment)

`SemanticProvider` has two implementations:
- `SyntacticProvider` (default): tree-sitter only, provenance `syntactic`, zero external dependencies.
- `LspProvider` (opt-in per language): starts the configured language server over stdio, opens a workspace snapshot, requests `textDocument/definition` and `textDocument/references`, caches responses keyed by file hash + position, emits edges with provenance `type_resolved`.

LSP is **opt-in, never a hard requirement**: `repoe index --semantic` starts `pyright-langserver` for Python files, emits `type_resolved` call edges from unique definitions, and records unresolved Python calls as `lsp_unresolved` observations instead of guessing syntactic edges. If the server is missing, slow (> 2 s), or errors, indexing falls back to default syntactic resolution and records `lsp_status` in `index_meta`. Measured call-edge precision: 1.0000 in `--semantic` mode vs 0.5593 for default syntactic resolution.

## 7. Safety and threat model

- All input paths resolved and checked against repo root; symlinked or escaping paths refused.
- `.gitignore`, virtualenvs, caches, build outputs, and the index file itself excluded from discovery.
- Source files never written; index writes are atomic via temp file + SQLite transaction.
- MCP server registers only six read-only tools; no write/shell tools exist in v0.1.0.
- No secret redaction is performed: served snippets contain verbatim source lines, so callers must not index repositories with credentials in source.
- Model downloads are explicit (`repoe model fetch`, `repoe model fetch --rerank`), never silent at index time; `--offline` fails clearly when weights are absent.
- `tiktoken o200k_base` encoding file is vendored in `src/repoevidence/data/` with a verified SHA-256 so exact token counting never needs network access.

## 8. Key risks and mitigations

| Risk | Mitigation |
|---|---|
| Generic embeddings underperform BM25 on exact symbol names | Hybrid + RRF; benchmark gate decides whether dense/rerank ship enabled |
| Symbol ID churn on edits breaks incremental correctness | Stable ID rule + reverse-edge invalidation; differential tests against full re-index |
| LSP state diverges from on-disk files | Cache by file hash, discard cache entries on invalidation, treat LSP as advisory |
| `sqlite-vec` / `fastembed` native wheel portability | Loose version bounds, CI on 3.12–3.14 across Linux/macOS/Windows, pure-Python fallback to BM25+graph if unavailable |
| Index bloat on large repos | Chunk caps, per-file evidence caps, `index_meta` size telemetry in `repoe status` |
| Context pollution in agents | Fixed span/token caps, evidence bundles instead of file dumps, explicit `reason` per span |
