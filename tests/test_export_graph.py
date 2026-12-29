from __future__ import annotations

import json
import re
from pathlib import Path

from click.testing import CliRunner

from repoevidence.cli import main
from repoevidence.export.graph_html import CSP
from repoevidence.graph.builder import build_index


def test_export_graph_is_static_offline_and_strict_csp(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        "def alpha():\n    return 1\n\ndef beta():\n    return alpha()\n", encoding="utf-8"
    )
    build_index(tmp_path)
    out = tmp_path / "graph.html"
    result = CliRunner().invoke(main, ["export-graph", str(tmp_path), "-o", str(out)])
    assert result.exit_code == 0, result.output
    page = out.read_text(encoding="utf-8")
    assert CSP in page
    assert "http://" not in page.replace("http://www.w3.org/2000/svg", "")
    assert "https://" not in page
    assert "connect-src 'none'" in page
    match = re.search(r"const data = (\{.*\});", page)
    assert match is not None
    data = json.loads(match.group(1))
    assert len(data["symbols"]) >= 3
    assert any(e["kind"] == "calls" for e in data["edges"])
    assert all(len(s["sha256"]) == 64 for s in data["symbols"])
