"""Single static, offline, strict-CSP HTML graph explorer reading the local index."""

from __future__ import annotations

import html
import json
from pathlib import Path

from repoevidence.store.index import IndexStore

CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src 'none'; connect-src 'none'; font-src 'none'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'"
)


def build_graph_data(store: IndexStore, max_nodes: int = 300) -> dict[str, object]:
    symbols = list(store.iter_symbols())[:max_nodes]
    ids = {s.id for s in symbols}
    edges = [
        {
            "src": e.src_id,
            "dst": e.dst_id,
            "kind": e.kind,
            "provenance": e.provenance,
            "path": e.source_path,
            "line": e.start_line,
            "sha256": e.sha256,
        }
        for e in store.iter_edges()
        if e.src_id in ids and e.dst_id in ids
    ]
    hashes = {f.path: f.sha256 for f in store.iter_files()}
    return {
        "symbols": [
            {
                "id": s.id,
                "name": s.qualified_name,
                "kind": s.kind,
                "path": s.file_path,
                "start": s.start_line,
                "end": s.end_line,
                "sha256": hashes.get(s.file_path, ""),
            }
            for s in symbols
        ],
        "edges": edges,
        "files": len(list(store.iter_files())),
        "edge_count": len(list(store.iter_edges())),
    }


def render_html(data: dict[str, object]) -> str:
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape("RepoEvidence — offline graph explorer")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ margin: 0; background: #101318; color: #e6eaf0; font: 14px/1.5 system-ui, sans-serif; }}
  header {{ padding: 12px 18px; border-bottom: 1px solid #2a303c;
            display: flex; gap: 18px; align-items: baseline; }}
  h1 {{ font-size: 16px; margin: 0; }}
  #detail {{ margin-left: auto; color: #9aa6b8;
             font-family: ui-monospace, monospace; font-size: 12px; }}
  svg {{ width: 100vw; height: calc(100vh - 50px); display: block; }}
  circle {{ cursor: pointer; stroke: #101318; stroke-width: 1.5; }}
  line {{ stroke: #3d4759; stroke-width: 1; }}
  text {{ fill: #cdd6e4; font-size: 10px; pointer-events: none; }}
</style>
</head>
<body>
<header>
  <h1>RepoEvidence · offline graph</h1>
  <span id="counts"></span>
  <span id="detail">Click a node for evidence</span>
</header>
<svg id="graph" viewBox="0 0 1200 800" role="img" aria-label="Repository symbol graph"></svg>
<script>
const data = {payload};
const colors = {{module: '#e5a54b', class: '#6fa8ff', function: '#62c98d', method: '#b484e8'}};
const svg = document.getElementById('graph');
const ns = 'http://www.w3.org/2000/svg';
const nodes = data.symbols;
const byId = new Map(nodes.map(n => [n.id, n]));
const radius = 340;
const pos = new Map();
nodes.forEach((n, i) => {{
  const angle = (2 * Math.PI * i) / Math.max(nodes.length, 1);
  const r = radius * (0.35 + 0.65 * ((i % 5) / 4));
  pos.set(n.id, [600 + r * Math.cos(angle), 400 + r * Math.sin(angle)]);
}});
const lineLayer = document.createElementNS(ns, 'g');
const nodeLayer = document.createElementNS(ns, 'g');
svg.append(lineLayer, nodeLayer);
for (const e of data.edges) {{
  const a = pos.get(e.src), b = pos.get(e.dst);
  if (!a || !b) continue;
  const line = document.createElementNS(ns, 'line');
  line.setAttribute('x1', a[0]); line.setAttribute('y1', a[1]);
  line.setAttribute('x2', b[0]); line.setAttribute('y2', b[1]);
  line.setAttribute('stroke', e.kind === 'calls' ? '#6fa8ff' : '#3d4759');
  lineLayer.appendChild(line);
}}
const detail = document.getElementById('detail');
for (const n of nodes) {{
  const [x, y] = pos.get(n.id);
  const c = document.createElementNS(ns, 'circle');
  c.setAttribute('cx', x); c.setAttribute('cy', y);
  c.setAttribute('r', n.kind === 'module' ? 7 : 5);
  c.setAttribute('fill', colors[n.kind] || '#9aa6b8');
  c.setAttribute('tabindex', '0');
  c.setAttribute('aria-label', n.name);
  const show = () => {{
    detail.textContent = n.name + ' · ' + n.path + ':' + n.start + '-' + n.end +
      ' · sha256=' + n.sha256.slice(0, 12);
  }};
  c.addEventListener('click', show);
  c.addEventListener('focus', show);
  nodeLayer.appendChild(c);
  if (nodes.length <= 80) {{
    const t = document.createElementNS(ns, 'text');
    t.setAttribute('x', x + 8); t.setAttribute('y', y + 3);
    t.textContent = n.name.split('.').slice(-1)[0];
    nodeLayer.appendChild(t);
  }}
}}
document.getElementById('counts').textContent =
  nodes.length + ' symbols · ' + data.edges.length + ' edges · ' + data.files + ' files';
</script>
</body>
</html>
"""


def export_graph_html(store: IndexStore, output: Path, max_nodes: int = 300) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    data = build_graph_data(store, max_nodes)
    output.write_text(render_html(data), encoding="utf-8")
    return output
