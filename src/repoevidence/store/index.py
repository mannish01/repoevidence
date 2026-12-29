"""Transactional SQLite index store (WAL mode, atomic file replacement)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from repoevidence.graph.model import (
    ChunkRecord,
    Edge,
    FileIndexData,
    Observation,
    SourceFile,
    SymbolKind,
    SymbolRecord,
)
from repoevidence.store.schema import DDL, SCHEMA_VERSION


class StoreError(Exception):
    """Raised when the index is missing, corrupt or incompatible."""


class IndexStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.conn: sqlite3.Connection | None = None
        self._tx_depth = 0
        self.vec_available = False
        self.vec_dim: int | None = None

    @property
    def connection(self) -> sqlite3.Connection:
        if self.conn is None:
            raise StoreError("Index is not open")
        return self.conn

    def open(self, create: bool = True) -> None:
        if self.conn is not None:
            return
        if not create and not self.path.is_file():
            raise StoreError(f"No index found at {self.path}; run `repoe index` first")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.vec_available = self._load_vec_extension()
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        if create:
            self._migrate()
        else:
            version = self.get_meta("schema_version")
            if version != str(SCHEMA_VERSION):
                raise StoreError(
                    f"Unsupported index schema version {version!r}; expected {SCHEMA_VERSION}"
                )

    def _load_vec_extension(self) -> bool:
        assert self.conn is not None
        try:
            import sqlite_vec  # type: ignore[import-untyped]
        except ImportError:
            return False
        try:
            self.conn.enable_load_extension(True)
            sqlite_vec.load(self.conn)
            self.conn.enable_load_extension(False)
        except (OSError, sqlite3.OperationalError, AttributeError):
            return False
        return True

    def _migrate(self) -> None:
        self.connection.executescript(DDL)
        if self.vec_available:
            dim = self.get_meta("embedding_dim")
            self.vec_dim = int(dim) if dim and dim.isdigit() else None
            if self.vec_dim is None:
                from repoevidence.retrieval.dense import DEFAULT_DIM, DEFAULT_MODEL

                self.configure_dense(DEFAULT_MODEL, DEFAULT_DIM)
        self.set_meta("schema_version", str(SCHEMA_VERSION))

    def configure_dense(self, model: str, dim: int) -> None:
        """Create or resize the vec0 table and record the active model/dimension."""
        if not self.vec_available:
            raise StoreError("sqlite-vec extension is unavailable; dense retrieval disabled")
        conn = self.connection
        if self.vec_dim is not None and self.vec_dim != dim:
            conn.execute("DROP TABLE IF EXISTS vec_chunks")
        conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0("
            f"chunk_id TEXT PRIMARY KEY, embedding FLOAT[{dim}])"
        )
        self.set_meta("embedding_model", model)
        self.set_meta("embedding_dim", str(dim))
        self.vec_dim = dim

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connection
        if self._tx_depth:
            self._tx_depth += 1
            try:
                yield conn
            finally:
                self._tx_depth -= 1
            return
        conn.execute("BEGIN IMMEDIATE")
        self._tx_depth = 1
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")
        finally:
            self._tx_depth = 0

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def __enter__(self) -> IndexStore:
        self.open(create=True)
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get_meta(self, key: str) -> str | None:
        row = self.connection.execute(
            "SELECT value FROM index_meta WHERE key = ?", (key,)
        ).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO index_meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def clear_all(self) -> None:
        """Clear every derived table inside a transaction (full rebuild only)."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM fts_chunks")
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM symbols")
            conn.execute("DELETE FROM edges")
            conn.execute("DELETE FROM observations")
            conn.execute("DELETE FROM files")
            if self.vec_available:
                conn.execute("DELETE FROM vec_chunks")

    def replace_file(self, data: FileIndexData) -> None:
        """Replace all derived rows for one file in a single transaction."""
        path = data.file.path
        with self.transaction() as conn:
            old_chunks = [
                row["id"]
                for row in conn.execute("SELECT id FROM chunks WHERE file_path = ?", (path,))
            ]
            for chunk_id in old_chunks:
                conn.execute("DELETE FROM fts_chunks WHERE chunk_id = ?", (chunk_id,))
            self.delete_vec_chunks(old_chunks)
            conn.execute("DELETE FROM chunks WHERE file_path = ?", (path,))
            conn.execute("DELETE FROM symbols WHERE file_path = ?", (path,))
            conn.execute("DELETE FROM edges WHERE source_path = ?", (path,))
            conn.execute("DELETE FROM observations WHERE source_path = ?", (path,))
            conn.execute(
                "INSERT INTO files(path, sha256, size, mtime_ns, language, status, indexed_at) "
                "VALUES (?, ?, ?, ?, ?, 'indexed', strftime('%Y-%m-%dT%H:%M:%fZ','now')) "
                "ON CONFLICT(path) DO UPDATE SET sha256 = excluded.sha256, size = excluded.size, "
                "mtime_ns = excluded.mtime_ns, language = excluded.language, status = 'indexed', "
                "indexed_at = excluded.indexed_at, error = NULL",
                (
                    path,
                    data.file.sha256,
                    data.file.size,
                    data.file.mtime_ns,
                    data.file.language,
                ),
            )
            conn.executemany(
                "INSERT INTO symbols(id, file_path, qualified_name, kind, start_line, end_line, "
                "start_byte, end_byte, node_path, signature_hash, provenance) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        s.id,
                        s.file_path,
                        s.qualified_name,
                        s.kind,
                        s.start_line,
                        s.end_line,
                        s.start_byte,
                        s.end_byte,
                        s.node_path,
                        s.signature_hash,
                        s.provenance,
                    )
                    for s in data.symbols
                ],
            )
            conn.executemany(
                "INSERT OR IGNORE INTO edges(src_id, dst_id, kind, provenance, source_path, "
                "start_line, end_line, sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        e.src_id,
                        e.dst_id,
                        e.kind,
                        e.provenance,
                        e.source_path,
                        e.start_line,
                        e.end_line,
                        e.sha256,
                    )
                    for e in data.edges
                ],
            )
            conn.executemany(
                "INSERT OR IGNORE INTO observations(id, source_path, start_line, end_line, sha256, "
                "expression, state, candidates_json, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        o.id,
                        o.source_path,
                        o.start_line,
                        o.end_line,
                        o.sha256,
                        o.expression,
                        o.state,
                        json.dumps(list(o.candidates)),
                        o.reason,
                    )
                    for o in data.observations
                ],
            )
            conn.executemany(
                "INSERT INTO chunks(id, file_path, symbol_id, start_line, end_line, sha256, text, "
                "token_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        c.id,
                        c.file_path,
                        c.symbol_id,
                        c.start_line,
                        c.end_line,
                        c.sha256,
                        c.text,
                        c.token_count,
                    )
                    for c in data.chunks
                ],
            )
            conn.executemany(
                "INSERT INTO fts_chunks(chunk_id, path, start_line, end_line, sha256, text) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (c.id, c.file_path, c.start_line, c.end_line, c.sha256, c.text)
                    for c in data.chunks
                ],
            )

    def delete_file(self, path: str) -> None:
        with self.transaction() as conn:
            old_chunks = [
                row["id"]
                for row in conn.execute("SELECT id FROM chunks WHERE file_path = ?", (path,))
            ]
            for chunk_id in old_chunks:
                conn.execute("DELETE FROM fts_chunks WHERE chunk_id = ?", (chunk_id,))
            self.delete_vec_chunks(old_chunks)
            conn.execute("DELETE FROM chunks WHERE file_path = ?", (path,))
            conn.execute("DELETE FROM symbols WHERE file_path = ?", (path,))
            conn.execute("DELETE FROM edges WHERE source_path = ?", (path,))
            conn.execute("DELETE FROM observations WHERE source_path = ?", (path,))
            conn.execute("DELETE FROM files WHERE path = ?", (path,))

    @staticmethod
    def _vec_literal(embedding: Sequence[float]) -> str:
        return "[" + ",".join(str(float(v)) for v in embedding) + "]"

    def delete_vec_chunks(self, chunk_ids: Sequence[str]) -> None:
        if not self.vec_available or not chunk_ids:
            return
        ids = list(chunk_ids)
        for start in range(0, len(ids), 400):
            batch = ids[start : start + 400]
            placeholders = ",".join("?" for _ in batch)
            self.connection.execute(
                f"DELETE FROM vec_chunks WHERE chunk_id IN ({placeholders})", batch
            )

    def insert_vec_chunks(self, rows: Sequence[tuple[str, Sequence[float]]]) -> None:
        if not self.vec_available or not rows:
            return
        dim = self.vec_dim
        with self.transaction() as conn:
            for chunk_id, embedding in rows:
                if dim is not None and len(embedding) != dim:
                    raise StoreError(
                        f"Embedding dimension {len(embedding)} does not match configured {dim}"
                    )
                conn.execute(
                    "INSERT OR REPLACE INTO vec_chunks(chunk_id, embedding) VALUES (?, ?)",
                    (chunk_id, self._vec_literal(embedding)),
                )

    def vec_search(self, embedding: Sequence[float], limit: int = 60) -> list[tuple[str, float]]:
        if not self.vec_available:
            return []
        rows = self.connection.execute(
            "SELECT chunk_id, distance FROM vec_chunks WHERE embedding MATCH ? "
            "ORDER BY distance LIMIT ?",
            (self._vec_literal(embedding), limit),
        ).fetchall()
        return [(str(r["chunk_id"]), float(r["distance"])) for r in rows]

    def vec_count(self) -> int:
        if not self.vec_available:
            return 0
        return int(self.connection.execute("SELECT count(*) FROM vec_chunks").fetchone()[0])

    def iter_files(self) -> Iterator[SourceFile]:
        for row in self.connection.execute(
            "SELECT path, sha256, size, mtime_ns, language FROM files ORDER BY path"
        ):
            yield SourceFile(
                row["path"], row["sha256"], row["size"], row["mtime_ns"], row["language"]
            )

    def get_file(self, path: str) -> SourceFile | None:
        row = self.connection.execute(
            "SELECT path, sha256, size, mtime_ns, language FROM files WHERE path = ?", (path,)
        ).fetchone()
        if row is None:
            return None
        return SourceFile(row["path"], row["sha256"], row["size"], row["mtime_ns"], row["language"])

    def iter_symbols(self) -> Iterator[SymbolRecord]:
        for row in self.connection.execute("SELECT * FROM symbols ORDER BY file_path, start_byte"):
            yield _symbol_from_row(row)

    def find_symbols(
        self, name: str | None = None, kind: SymbolKind | None = None, limit: int = 100
    ) -> list[SymbolRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if name:
            clauses.append("qualified_name LIKE ?")
            params.append(f"%{name}%")
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        rows = self.connection.execute(
            "SELECT * FROM symbols" + where + " ORDER BY qualified_name LIMIT ?", params
        ).fetchall()
        return [_symbol_from_row(row) for row in rows]

    def symbols_of_path(self, path: str) -> list[SymbolRecord]:
        rows = self.connection.execute(
            "SELECT * FROM symbols WHERE file_path = ? ORDER BY start_line", (path,)
        ).fetchall()
        return [_symbol_from_row(r) for r in rows]

    def dependents_of(self, symbol_ids: Collection[str]) -> set[str]:
        """Source paths with edges pointing to any of the given symbol IDs."""
        targets = sorted(set(symbol_ids))
        paths: set[str] = set()
        for start in range(0, len(targets), 400):
            batch = targets[start : start + 400]
            placeholders = ",".join("?" for _ in batch)
            rows = self.connection.execute(
                f"SELECT DISTINCT source_path FROM edges WHERE dst_id IN ({placeholders})",
                batch,
            ).fetchall()
            paths.update(row["source_path"] for row in rows)
        return paths

    def observation_dependents(self, paths: Sequence[str], symbol_ids: Sequence[str]) -> set[str]:
        """Paths whose unresolved/ambiguous observations mention changed files or symbols."""
        wanted_paths = set(paths)
        wanted_ids = set(symbol_ids)
        result: set[str] = set()
        rows = self.connection.execute(
            "SELECT source_path, candidates_json FROM observations WHERE candidates_json != '[]'"
        )
        for row in rows:
            try:
                candidates = json.loads(row["candidates_json"])
            except (ValueError, TypeError):
                continue
            if any(c in wanted_paths or c in wanted_ids for c in candidates):
                result.add(row["source_path"])
        return result

    def symbols_in_range(self, path: str, start_line: int, end_line: int) -> list[SymbolRecord]:
        rows = self.connection.execute(
            "SELECT * FROM symbols WHERE file_path = ? AND start_line <= ? AND end_line >= ? "
            "ORDER BY start_line LIMIT 20",
            (path, end_line, start_line),
        ).fetchall()
        return [_symbol_from_row(r) for r in rows]

    def chunks_in_range(self, path: str, start_line: int, end_line: int) -> list[ChunkRecord]:
        rows = self.connection.execute(
            "SELECT * FROM chunks WHERE file_path = ? AND start_line <= ? AND end_line >= ? "
            "ORDER BY start_line LIMIT 10",
            (path, end_line, start_line),
        ).fetchall()
        return [
            ChunkRecord(
                id=r["id"],
                file_path=r["file_path"],
                symbol_id=r["symbol_id"],
                start_line=r["start_line"],
                end_line=r["end_line"],
                sha256=r["sha256"],
                text=r["text"],
                token_count=r["token_count"],
            )
            for r in rows
        ]

    def get_symbol(self, symbol_id: str) -> SymbolRecord | None:
        row = self.connection.execute("SELECT * FROM symbols WHERE id = ?", (symbol_id,)).fetchone()
        return None if row is None else _symbol_from_row(row)

    def iter_edges(self) -> Iterator[Edge]:
        for row in self.connection.execute("SELECT * FROM edges ORDER BY source_path, start_line"):
            yield _edge_from_row(row)

    def edges_from(self, symbol_id: str, kind: str | None = None) -> list[Edge]:
        sql = "SELECT * FROM edges WHERE src_id = ?"
        params: list[Any] = [symbol_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        return [_edge_from_row(r) for r in self.connection.execute(sql, params)]

    def edges_to(self, symbol_id: str, kind: str | None = None) -> list[Edge]:
        sql = "SELECT * FROM edges WHERE dst_id = ?"
        params: list[Any] = [symbol_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        return [_edge_from_row(r) for r in self.connection.execute(sql, params)]

    def count_rows(self, table: str) -> int:
        if table not in {"symbols", "edges", "observations", "chunks", "files"}:
            raise ValueError(f"Unknown table: {table}")
        return int(self.connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0])

    def iter_observations(self) -> Iterator[Observation]:
        for row in self.connection.execute(
            "SELECT * FROM observations ORDER BY source_path, start_line"
        ):
            yield Observation(
                id=row["id"],
                source_path=row["source_path"],
                start_line=row["start_line"],
                end_line=row["end_line"],
                sha256=row["sha256"],
                expression=row["expression"],
                state=row["state"],
                candidates=tuple(json.loads(row["candidates_json"])),
                reason=row["reason"],
            )

    def iter_chunks(self) -> Iterator[ChunkRecord]:
        for row in self.connection.execute("SELECT * FROM chunks ORDER BY file_path, start_line"):
            yield ChunkRecord(
                id=row["id"],
                file_path=row["file_path"],
                symbol_id=row["symbol_id"],
                start_line=row["start_line"],
                end_line=row["end_line"],
                sha256=row["sha256"],
                text=row["text"],
                token_count=row["token_count"],
            )

    def fts_search(self, match: str, limit: int = 60) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT chunk_id, path, start_line, end_line, sha256, text, -bm25(fts_chunks) AS score "
            "FROM fts_chunks WHERE fts_chunks MATCH ? ORDER BY bm25(fts_chunks) LIMIT ?",
            (match, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def snapshot(self) -> dict[str, list[tuple[Any, ...]]]:
        """Deterministic structural snapshot for incremental-vs-full parity checks."""
        return {
            # Exclude volatile indexed_at timestamp from structural parity comparisons.
            "files": [
                tuple(r)
                for r in self.connection.execute(
                    "SELECT path, sha256, size, mtime_ns, language, status, error "
                    "FROM files ORDER BY path"
                )
            ],
            "symbols": list(
                self.connection.execute(
                    "SELECT id, file_path, qualified_name, kind FROM symbols ORDER BY id"
                )
            ),
            "edges": list(
                self.connection.execute("SELECT * FROM edges ORDER BY src_id, dst_id, kind")
            ),
            "observations": list(self.connection.execute("SELECT * FROM observations ORDER BY id")),
            "chunks": list(
                self.connection.execute(
                    "SELECT id, file_path, start_line, end_line, sha256 FROM chunks ORDER BY id"
                )
            ),
        }


def _symbol_from_row(row: sqlite3.Row) -> SymbolRecord:
    return SymbolRecord(
        id=row["id"],
        file_path=row["file_path"],
        qualified_name=row["qualified_name"],
        kind=row["kind"],
        start_line=row["start_line"],
        end_line=row["end_line"],
        start_byte=row["start_byte"],
        end_byte=row["end_byte"],
        node_path=row["node_path"],
        signature_hash=row["signature_hash"],
        provenance=row["provenance"],
    )


def _edge_from_row(row: sqlite3.Row) -> Edge:
    return Edge(
        src_id=row["src_id"],
        dst_id=row["dst_id"],
        kind=row["kind"],
        provenance=row["provenance"],
        source_path=row["source_path"],
        start_line=row["start_line"],
        end_line=row["end_line"],
        sha256=row["sha256"],
    )
