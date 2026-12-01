"""The article's charts, one finding per chart, drawn from the result files.

    python -m evals.bench.article_charts      # writes docs/figures/chart-*.svg

Each chart compares the same four systems as labelled rows, so no legend is needed. This design is drawn in the
accent colour and the others in one neutral grey; every bar carries its value as text, so nothing depends on
colour alone. Light and dark versions follow the reader's setting.
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "evals" / "bench" / "results"
OUT = ROOT / "docs" / "figures"
SYSTEMS = [("openpoke", "OpenPoke"), ("openpoke+watches", "OpenPoke, watcher fixed"),
           ("disposable", "Disposable jobs only"), ("ours", "This design")]

STYLE = """<style>
  .bg{fill:#fdfdfc} .t1{fill:#1c1c1a} .t2{fill:#6b6b66} .grid{stroke:#ececea} .axis{stroke:#cfcfcb}
  .base{fill:#c9c9c4;stroke:#c9c9c4} .hi{fill:#1f6fd1;stroke:#1f6fd1}
  text{font-family:Inter,system-ui,-apple-system,'Segoe UI',sans-serif}
  @media (prefers-color-scheme: dark){
    .bg{fill:#161615} .t1{fill:#ecebe6} .t2{fill:#9b9a94} .grid{stroke:#2b2b29} .axis{stroke:#44443f}
    .base{fill:#5a5a55;stroke:#5a5a55} .hi{fill:#4b93ec;stroke:#4b93ec}
  }
</style>"""


def _svg(w: int, h: int, body: List[str], title: str, desc: str) -> str:
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}">',
                      f"<title>{escape(title)}</title><desc>{escape(desc)}</desc>", STYLE,
                      f'<rect class="bg" width="{w}" height="{h}"/>', *body, "</svg>"])


def _bar(x0: float, y: float, length: float, h: float, cls: str) -> str:
    """A horizontal bar anchored at x0, rounded (4px) at its data end only."""

    if length <= 1:
        return f'<rect class="{cls}" x="{x0}" y="{y}" width="2" height="{h}"/>'
    r = min(4, length / 2, h / 2)
    x1 = x0 + length
    return (f'<path class="{cls}" d="M{x0},{y} H{x1 - r} Q{x1},{y} {x1},{y + r} V{y + h - r} Q{x1},{y + h} {x1 - r},{y + h} '
            f'H{x0} Z"/>')


def bars(title: str, subtitle: str, values: Sequence[float], unit: str = "%", vmax: float = 100,
         ticks: Sequence[float] = (0, 25, 50, 75, 100), w: int = 680) -> Tuple[str, str]:
    """One finding: one bar per system, this design highlighted."""

    left, right, top, bh, gap = 190, 64, 76, 26, 12
    h = top + len(SYSTEMS) * (bh + gap) + 34
    plot = w - left - right
    x = lambda v: left + plot * v / vmax  # noqa: E731
    fmt = (lambda v: f"{v:.0f}%") if unit == "%" else (lambda v: f"{v:.0f}")  # noqa: E731
    body = [f'<text class="t1" x="20" y="32" font-size="17" font-weight="650">{escape(title)}</text>',
            f'<text class="t2" x="20" y="54" font-size="12.5">{escape(subtitle)}</text>']
    y_end = top + len(SYSTEMS) * (bh + gap) - gap + 6
    for t in ticks:
        body.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{top - 6}" y2="{y_end}"/>'
                    f'<text class="t2" x="{x(t):.1f}" y="{y_end + 18}" font-size="11.5" text-anchor="middle">{fmt(t)}</text>')
    y = top
    for (key, label), v in zip(SYSTEMS, values):
        hi = key == "ours"
        weight = ' font-weight="650"' if hi else ""
        body.append(f'<text class="t1" x="{left - 14}" y="{y + bh / 2 + 5}" font-size="13.5" text-anchor="end"'
                    f'{weight}>{escape(label)}</text>')
        body.append(_bar(left, y, x(v) - left, bh, "hi" if hi else "base"))
        body.append(f'<text class="t1" x="{x(v) + 8:.1f}" y="{y + bh / 2 + 5}" font-size="13.5"{weight}>{fmt(v)}</text>')
        y += bh + gap
    body.append(f'<line class="axis" x1="{left}" x2="{left}" y1="{top - 6}" y2="{y_end}"/>')
    desc = "; ".join(f"{label}: {fmt(v)}" for (_, label), v in zip(SYSTEMS, values))
    return _svg(w, h, body, title, desc), desc


def growth() -> str:
    rows = []
    for line in (RESULTS / "growth.md").read_text().splitlines()[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append((int(cells[0]), int(cells[3].replace(",", "")), int(cells[4])))
    w, h, left, right, top, bottom = 680, 320, 64, 132, 72, 50
    xmax, ymax = rows[-1][0], 15000
    x = lambda v: left + (w - left - right) * v / xmax  # noqa: E731
    y = lambda v: h - bottom - (h - top - bottom) * v / ymax  # noqa: E731
    title = "OpenPoke's coordinator carries a roster that never stops growing"
    body = [f'<text class="t1" x="20" y="32" font-size="17" font-weight="650">{escape(title)}</text>',
            '<text class="t2" x="20" y="54" font-size="12.5">Tokens the agent list adds to every coordinator call, '
            'as past requests pile up</text>']
    for t in (0, 5000, 10000, 15000):
        body.append(f'<line class="grid" x1="{left}" x2="{w - right}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                    f'<text class="t2" x="{left - 10}" y="{y(t) + 4:.1f}" font-size="11.5" text-anchor="end">{t // 1000}k</text>')
    for t in (0, 250, 500, 750, 1000):
        body.append(f'<text class="t2" x="{x(t):.1f}" y="{h - bottom + 20}" font-size="11.5" text-anchor="middle">{t}</text>')
    body.append(f'<text class="t2" x="{(left + w - right) / 2:.0f}" y="{h - 10}" font-size="12" text-anchor="middle">'
                'past requests</text>')
    for col, cls, label in ((1, "base", "OpenPoke"), (2, "hi", "This design")):
        pts = " ".join(f"{x(r[0]):.1f},{y(r[col]):.1f}" for r in rows)
        body.append(f'<polyline class="{cls}" points="{pts}" style="fill:none" stroke-width="{3 if cls == "hi" else 2.5}"/>')
        last = rows[-1]
        dy = (-3, 13) if col == 1 else (-26, -10)  # this design's line sits on the axis: label it from above
        body.append(f'<circle class="{cls}" cx="{x(last[0]):.1f}" cy="{y(last[col]):.1f}" r="4.5"/>'
                    f'<text class="t1" x="{x(last[0]) + 10:.1f}" y="{y(last[col]) + dy[0]:.1f}" font-size="13" font-weight="650">'
                    f'{label}</text>'
                    f'<text class="t2" x="{x(last[0]) + 10:.1f}" y="{y(last[col]) + dy[1]:.1f}" font-size="12">{last[col]:,} tokens</text>')
    return _svg(w, h, body, title, f"OpenPoke adds {rows[-1][1]:,} tokens per call after {rows[-1][0]} past requests; "
                f"this design adds {rows[-1][2]}.")


def _load(*names: str) -> List[Dict]:
    rows = []
    for n in names:
        path = RESULTS / n
        if path.exists():
            rows += [r for r in json.loads(path.read_text()) if r.get("why") not in ("error", "api error")]
    return rows


def _rate(rows: List[Dict], system: str) -> float:
    rs = [r for r in rows if r["system"] == system]
    return 100 * sum(r["ok"] for r in rs) / len(rs) if rs else 0.0


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("chart-*.svg"):
        old.unlink()
    (OUT / "chart-growth.svg").write_text(growth())

    busy = [r for r in _load("busy.json", "busy-watches.json") if r.get("items")]
    corr = []
    for s, _ in SYSTEMS:
        c = [i for r in busy if r["system"] == s for i in r["items"] if i["item"] == "correction"]
        corr.append(100 * sum(i["ok"] for i in c) / len(c))
    svg, _ = bars("Disposable jobs apply corrections; persistent agents miss half",
                  "How often a correction sent mid-task (\"make it Thursday\") was applied cleanly, out of 120 busy hours",
                  corr)
    (OUT / "chart-corrections.svg").write_text(svg)

    long = _load("mem-long.json", "mem-long-watches.json")
    svg, _ = bars("Once the chat has forgotten, disposable jobs keep far more",
                  "How often it still did what you asked after 40–300 other requests came in between, out of 180 tests",
                  [_rate(long, s) for s, _ in SYSTEMS])
    (OUT / "chart-memory.svg").write_text(svg)
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("chart-*.svg"))))


if __name__ == "__main__":
    main()
