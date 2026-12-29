"""Opt-in semantic/LSP enrichment with hash-keyed cache and syntactic fallback."""

from __future__ import annotations

import hashlib
import json
import os
import queue
import shlex
import shutil
import sqlite3
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from typing import Any, Protocol
from urllib.parse import unquote, urlparse

DEFAULT_LSP_TIMEOUT = 2.0


@dataclass(frozen=True)
class SemanticResolution:
    path: str
    start_line: int
    end_line: int
    sha256: str
    source: str  # "syntactic" | "lsp"
    confidence: str  # "confirmed" | "ambiguous"
    reason: str


class SemanticProvider(Protocol):
    def status(self) -> str: ...

    def resolve(self, symbol_name: str) -> tuple[SemanticResolution, ...]: ...


class SyntacticProvider:
    """Confirmed syntactic edges from the local index; never guesses."""

    def __init__(self, store: object) -> None:
        from repoevidence.store.index import IndexStore

        assert isinstance(store, IndexStore)
        self.store = store

    def status(self) -> str:
        return "syntactic"

    def resolve(self, symbol_name: str) -> tuple[SemanticResolution, ...]:
        results: list[SemanticResolution] = []
        for symbol in self.store.find_symbols(name=symbol_name, limit=20):
            file_row = self.store.get_file(symbol.file_path)
            if file_row is None:
                continue
            results.append(
                SemanticResolution(
                    path=symbol.file_path,
                    start_line=symbol.start_line,
                    end_line=symbol.end_line,
                    sha256=file_row.sha256,
                    source="syntactic",
                    confidence="confirmed",
                    reason="indexed_declaration",
                )
            )
        return tuple(results)


class LspCache:
    """Hash-keyed SQLite cache for LSP responses, invalidated by source hash changes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS lsp_responses ("
            "cache_key TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL, payload TEXT NOT NULL)"
        )
        self.conn.commit()

    @staticmethod
    def key(source_sha256: str, line: int, column: int, method: str) -> str:
        return hashlib.sha256(f"{source_sha256}\0{line}\0{column}\0{method}".encode()).hexdigest()[
            :24
        ]

    def get(self, key: str, source_sha256: str) -> Any | None:
        row = self.conn.execute(
            "SELECT payload FROM lsp_responses WHERE cache_key = ? AND source_sha256 = ?",
            (key, source_sha256),
        ).fetchone()
        return json.loads(row["payload"]) if row is not None else None

    def put(self, key: str, source_sha256: str, payload: Any) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO lsp_responses(cache_key, source_sha256, payload) "
            "VALUES (?, ?, ?)",
            (key, source_sha256, json.dumps(payload)),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


class LspProvider:
    """Opt-in pyright LSP client; falls back cleanly when unavailable or slow."""

    def __init__(
        self,
        root: Path,
        binary: str | Sequence[str] | None = None,
        timeout: float = DEFAULT_LSP_TIMEOUT,
        cache_path: Path | None = None,
    ) -> None:
        self.root = root.resolve()
        self.binary: str | Sequence[str] | None = binary or shutil.which("pyright-langserver")
        self.timeout = timeout
        self._cache_path = cache_path or self.root / ".repoevidence" / "lsp-cache.sqlite"
        self._cache: LspCache | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._request_id = 0
        self._chunks: queue.Queue[bytes | None] = queue.Queue()
        self._buffer = bytearray()

    @property
    def cache(self) -> LspCache:
        if self._cache is None:
            self._cache = LspCache(self._cache_path)
        return self._cache

    def status(self) -> str:
        return "lsp" if self.binary else "unavailable"

    def start(self) -> bool:
        if self.binary is None:
            return False
        try:
            if isinstance(self.binary, str):
                command = shlex.split(self.binary) if " " in self.binary else [self.binary]
            else:
                command = list(self.binary)
            self._process = subprocess.Popen(
                [*command, "--stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=str(self.root),
            )
            self._start_reader()
            self._request(
                "initialize",
                {"processId": None, "rootUri": self.root.as_uri(), "capabilities": {}},
            )
            self._notify("initialized", {})
            return True
        except (OSError, RuntimeError, ValueError):
            self.stop()
            return False

    def stop(self) -> None:
        if self._process is not None:
            try:
                self._notify("shutdown", {})
                self._notify("exit", {})
                self._process.terminate()
                self._process.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                self._process.kill()
            self._process = None
        self._buffer.clear()
        while not self._chunks.empty():
            try:
                self._chunks.get_nowait()
            except queue.Empty:
                break

    def _send(self, payload: dict[str, Any]) -> None:
        assert self._process is not None and self._process.stdin is not None
        body = json.dumps(payload).encode("utf-8")
        self._process.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
        self._process.stdin.flush()

    def _start_reader(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        fd = self._process.stdout.fileno()
        chunks = self._chunks

        def read_loop() -> None:
            try:
                while True:
                    data = os.read(fd, 4096)
                    if not data:
                        break
                    chunks.put(data)
            except OSError:
                pass
            finally:
                chunks.put(None)

        Thread(target=read_loop, daemon=True).start()

    def _read_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            try:
                chunk = self._chunks.get(timeout=self.timeout)
            except queue.Empty as exc:
                raise TimeoutError("LSP response timed out") from exc
            if chunk is None:
                raise RuntimeError("LSP process closed stdout")
            self._buffer.extend(chunk)
        result = bytes(self._buffer[:count])
        del self._buffer[:count]
        return result

    def _receive(self) -> dict[str, Any]:
        headers: dict[str, str] = {}
        while True:
            prefix = self._read_exact(1)
            line_parts = [prefix]
            while prefix != b"\n":
                prefix = self._read_exact(1)
                line_parts.append(prefix)
            decoded = b"".join(line_parts).decode("ascii", errors="replace").strip()
            if not decoded:
                break
            key, _, value = decoded.partition(":")
            headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0"))
        if length <= 0:
            raise RuntimeError("Invalid LSP Content-Length")
        payload: dict[str, Any] = json.loads(self._read_exact(length).decode("utf-8"))
        return payload

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self._process is not None
        self._request_id += 1
        request_id = self._request_id
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            message = self._receive()
            if message.get("id") == request_id:
                if "error" in message:
                    raise RuntimeError(str(message["error"]))
                return message.get("result") or {}

    def definition(
        self, relative_path: str, sha256: str, line: int, column: int
    ) -> tuple[SemanticResolution, ...] | None:
        """Return cached or live definition results; None on timeout or LSP failure."""
        if self.binary is None:
            return None
        key = LspCache.key(sha256, line, column, "textDocument/definition")
        cached = self.cache.get(key, sha256)
        if cached is None:
            if self._process is None and not self.start():
                return None
            try:
                uri = (self.root / relative_path).resolve().as_uri()
                self._notify(
                    "textDocument/didOpen",
                    {
                        "textDocument": {
                            "uri": uri,
                            "languageId": "python",
                            "version": 1,
                            "text": (self.root / relative_path).read_text(encoding="utf-8"),
                        }
                    },
                )
                cached = self._request(
                    "textDocument/definition",
                    {
                        "textDocument": {"uri": uri},
                        "position": {"line": line - 1, "character": column},
                    },
                )
            except (OSError, RuntimeError, ValueError, TimeoutError):
                self.stop()
                return None
            self.cache.put(key, sha256, cached)
        if isinstance(cached, dict):
            cached = [cached]
        results: list[SemanticResolution] = []
        for item in cached or []:
            if not isinstance(item, dict):
                continue
            uri = str(item.get("uri", ""))
            target = self._uri_to_path(uri)
            if target is None or not target.is_relative_to(self.root):
                continue
            raw = target.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            line_no = int(item.get("range", {}).get("start", {}).get("line", 0)) + 1
            results.append(
                SemanticResolution(
                    path=target.relative_to(self.root).as_posix(),
                    start_line=line_no,
                    end_line=line_no,
                    sha256=digest,
                    source="lsp",
                    confidence="confirmed" if len(cached) == 1 else "ambiguous",
                    reason="lsp_definition",
                )
            )
        return tuple(results)

    @staticmethod
    def _uri_to_path(uri: str) -> Path | None:
        if not uri.startswith("file://"):
            return None
        path = unquote(urlparse(uri).path)
        if os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        return Path(path).resolve()

    def resolve_target(
        self, relative_path: str, sha256: str, line: int, column: int
    ) -> tuple[str, int] | None:
        """Return the (path, start_line) definition target, or None when unavailable."""
        results = self.definition(relative_path, sha256, line, column)
        if not results or results[0].confidence != "confirmed":
            return None
        return results[0].path, results[0].start_line

    def close(self) -> None:
        self.stop()
        self.cache.close()

    def __enter__(self) -> LspProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
