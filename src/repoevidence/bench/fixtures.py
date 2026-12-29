"""Fetch, verify and extract checksum-pinned benchmark fixture repositories."""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

CHUNK_SIZE = 1024 * 1024
MARKER = ".repoevidence-fixture-ok"


class FixtureError(Exception):
    """Raised when a fixture is missing, corrupt or unsafe."""


@dataclass(frozen=True)
class FixtureManifest:
    id: str
    repo: str
    commit: str
    sha256: str
    license: str
    language: str
    extensions: tuple[str, ...]
    gold_file: str

    @property
    def tarball_url(self) -> str:
        return f"https://github.com/{self.repo}/archive/{self.commit}.tar.gz"

    @property
    def tarball_name(self) -> str:
        return f"{self.id}-{self.commit[:12]}.tar.gz"


def load_manifests(benchmarks_dir: Path) -> list[FixtureManifest]:
    manifests: list[FixtureManifest] = []
    for path in sorted((benchmarks_dir / "fixtures").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        manifests.append(
            FixtureManifest(
                id=data["id"],
                repo=data["repo"],
                commit=data["commit"],
                sha256=data["sha256"],
                license=data["license"],
                language=data["language"],
                extensions=tuple(data["extensions"]),
                gold_file=data["gold_file"],
            )
        )
    if not manifests:
        raise FixtureError(f"No fixture manifests found in {benchmarks_dir / 'fixtures'}")
    return manifests


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_extract(tarball: Path, destination: Path) -> None:
    """Extract a tar.gz refusing any member that escapes destination."""
    root = destination.resolve()
    with tarfile.open(tarball, "r:gz") as archive:
        for member in archive.getmembers():
            target = (root / member.name).resolve()
            if not target.is_relative_to(root):
                raise FixtureError(f"Unsafe tar member: {member.name}")
            if member.issym() or member.islnk():
                raise FixtureError(f"Link member not allowed in fixture: {member.name}")
        archive.extractall(root, filter="data")


def _single_child(directory: Path) -> Path:
    children = [p for p in directory.iterdir() if not p.name.startswith(".")]
    if len(children) != 1 or not children[0].is_dir():
        raise FixtureError(f"Expected one top-level directory in {directory}")
    return children[0]


def ensure_fixture(manifest: FixtureManifest, cache_dir: Path) -> Path:
    """Return the extracted fixture root, fetching and verifying it if absent."""
    fixture_dir = cache_dir / manifest.id / manifest.commit
    if (fixture_dir / MARKER).is_file():
        return fixture_dir

    tarballs = cache_dir / "tarballs"
    tarballs.mkdir(parents=True, exist_ok=True)
    tarball = tarballs / manifest.tarball_name

    if not tarball.is_file() or sha256_file(tarball) != manifest.sha256:
        try:
            with (
                urllib.request.urlopen(manifest.tarball_url, timeout=120) as response,
                tarball.open("wb") as out,
            ):
                shutil.copyfileobj(response, out)
        except OSError as exc:
            raise FixtureError(f"Failed to download {manifest.tarball_url}: {exc}") from exc

    actual = sha256_file(tarball)
    if actual != manifest.sha256:
        tarball.unlink(missing_ok=True)
        raise FixtureError(
            f"Checksum mismatch for {manifest.id}: expected {manifest.sha256}, got {actual}"
        )

    extract_tmp = cache_dir / manifest.id / "_extract"
    if extract_tmp.exists():
        shutil.rmtree(extract_tmp)
    extract_tmp.mkdir(parents=True)
    _safe_extract(tarball, extract_tmp)

    extracted = _single_child(extract_tmp)
    if fixture_dir.exists():
        shutil.rmtree(fixture_dir)
    fixture_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(extracted), str(fixture_dir))
    shutil.rmtree(extract_tmp, ignore_errors=True)
    (fixture_dir / MARKER).write_text(f"{manifest.commit}\n{manifest.sha256}\n", encoding="utf-8")
    return fixture_dir
