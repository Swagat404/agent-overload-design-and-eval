"""The article's charts, one per claim, drawn from the final result files.

    python -m evals.bench.article_charts      # writes docs/figures/chart-*.svg

Each system has one colour in every chart (validated categorical palette, light and dark); every bar carries its
value as text, so no reading depends on colour alone.
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "evals" / "bench" / "results"
OUT = ROOT / "docs" / "figures"
SYSTEMS = [("openpoke", "OpenPoke"), ("disposable", "Disposable jobs (control)"), ("ours", "This design")]
# the fair baseline (upstream's persistent agents with only the watcher fixed) wears a darker shade of OpenPoke's
# blue: the same family, told apart by lightness (which survives colour blindness) and by its legend and labels
WITH_BASELINE = [("openpoke", "OpenPoke", 0), ("openpoke+watches", "OpenPoke + watches", 3),
                 ("disposable", "Control", 1), ("ours", "This design", 2)]

STYLE = """<style>
  .bg{fill:#ffffff} .t1{fill:#1a1a1a} .t2{fill:#5f5f5f} .grid{stroke:#e6e6e6} .axis{stroke:#bdbdbd}
  .s0{fill:#257de0;stroke:#257de0} .s1{fill:#f47230;stroke:#f47230} .s2{fill:#00b894;stroke:#00b894}
  .s3{fill:#164a86;stroke:#164a86}
  text{font-family:system-ui,-apple-system,'Segoe UI',sans-serif}
  @media (prefers-color-scheme: dark){
    .bg{fill:#191919} .t1{fill:#efefef} .t2{fill:#9c9c9c} .grid{stroke:#2e2e2e} .axis{stroke:#4a4a4a}
    .s0{fill:#338ced;stroke:#338ced} .s1{fill:#e76624;stroke:#e76624} .s2{fill:#00a888;stroke:#00a888}
    .s3{fill:#8bb8ee;stroke:#8bb8ee}
  }
</style>"""


def _svg(w: int, h: int, body: List[str], title: str, desc: str) -> str:
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}">',
                      f"<title>{escape(title)}</title><desc>{escape(desc)}</desc>", STYLE,
                      f'<rect class="bg" width="{w}" height="{h}"/>', *body, "</svg>"])


def _legend(x: int, y: int, names: Sequence[str], slots: Sequence[int] = (0, 1, 2)) -> List[str]:
    """Swatch + name per series; ``slots`` keeps each system's colour the same in every chart."""

    out, cx = [], x
    for k, name in zip(slots, names):
        out.append(f'<rect class="s{k}" x="{cx}" y="{y - 9}" width="10" height="10" rx="2"/>'
                   f'<text class="t2" x="{cx + 15}" y="{y}" font-size="12">{escape(name)}</text>')
        cx += 15 + round(6.6 * len(name)) + 22
    return out


def _bar(x0: float, y: float, length: float, h: float, k: int) -> str:
    """A horizontal bar anchored at x0, rounded (4px) at its data end only."""

    if length <= 0:
        return f'<rect class="s{k}" x="{x0}" y="{y}" width="2" height="{h}"/>'
    r = min(4, length / 2, h / 2)
    x1 = x0 + length
    return (f'<path class="s{k}" d="M{x0},{y} H{x1 - r} Q{x1},{y} {x1},{y + r} V{y + h - r} Q{x1},{y + h} {x1 - r},{y + h} '
            f'H{x0} Z"/>')


def bars(title: str, subtitle: str, groups: List[Tuple[str, List[Optional[float]]]], unit: str, vmax: float,
         ticks: Sequence[float], w: int = 680, systems: Sequence[Tuple[str, str, int]] = None) -> Tuple[str, str]:
    """Grouped horizontal bars: one group per row label, one bar per system (None: that system wasn't run)."""

    systems = systems or [(k, n, i) for i, (k, n) in enumerate(SYSTEMS)]
    ns = len(systems)
    longest = max((len(part) for g, _ in groups for part in g.split("\n")), default=0)
    left, right, top, bh, gap, ggap = (24 if longest == 0 else 30 + round(6.6 * longest)), 70, 78, 14, 2, 18
    plot = w - left - right
    h = top + len(groups) * (ns * (bh + gap) + ggap) + 30
    x = lambda v: left + plot * v / vmax  # noqa: E731
    fmt = (lambda v: f"{v:.0f}%") if unit == "%" else (lambda v: f"{v:.0f}")  # noqa: E731
    body = [f'<text class="t1" x="16" y="28" font-size="16" font-weight="650">{escape(title)}</text>',
            f'<text class="t2" x="16" y="47" font-size="12">{escape(subtitle)}</text>']
    body += _legend(16, 66, [n for _, n, _ in systems], [k for _, _, k in systems])
    y_end = h - 26
    for t in ticks:
        body.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{top - 4}" y2="{y_end}"/>'
                    f'<text class="t2" x="{x(t):.1f}" y="{y_end + 16}" font-size="11" text-anchor="middle">{fmt(t)}</text>')
    y = top
    for label, values in groups:
        mid = y + (ns * (bh + gap)) / 2
        lines = label.split("\n")
        for n, part in enumerate(lines):
            cls = "t1" if n == 0 else "t2"
            body.append(f'<text class="{cls}" x="{left - 12}" y="{mid + 4 + 15 * (n - (len(lines) - 1) / 2):.1f}" '
                        f'font-size="{12.5 if n == 0 else 11}" text-anchor="end">{escape(part)}</text>')
        for (_, _, k), v in zip(systems, values):
            if v is None:
                body.append(f'<text class="t2" x="{left + 6}" y="{y + bh - 3}" font-size="11">not run</text>')
            else:
                body.append(_bar(left, y, x(v) - left, bh, k))
                body.append(f'<text class="t1" x="{x(v) + 6:.1f}" y="{y + bh - 3}" font-size="11.5">{fmt(v)}</text>')
            y += bh + gap
        y += ggap
    body.append(f'<line class="axis" x1="{left}" x2="{left}" y1="{top - 4}" y2="{y_end}"/>')
    desc = "; ".join(f"{g.replace(chr(10), ', ') or title}: " + ", ".join(f"{n} {'not run' if v is None else fmt(v)}"
                                                                         for (_, n, _), v in zip(systems, vals))
                     for g, vals in groups)
    return _svg(w, h, body, title, desc), desc


def growth() -> str:
    rows = []
    for line in (RESULTS / "growth.md").read_text().splitlines()[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append((int(cells[0]), int(cells[3].replace(",", "")), int(cells[4])))
    w, h, left, right, top, bottom = 680, 330, 64, 120, 78, 52
    xmax, ymax = rows[-1][0], 15000
    x = lambda v: left + (w - left - right) * v / xmax  # noqa: E731
    y = lambda v: h - bottom - (h - top - bottom) * v / ymax  # noqa: E731
    title = "The size of the problem: every call carries the whole roster"
    body = [f'<text class="t1" x="16" y="28" font-size="16" font-weight="650">{escape(title)}</text>',
            '<text class="t2" x="16" y="47" font-size="12">Tokens added per coordinator call, replaying a real '
            'executive\'s requests. Counted, not a model result</text>']
    body += _legend(left, 66, ["OpenPoke: one agent per task, all listed", "This design: only running jobs"], (0, 2))
    for t in (0, 5000, 10000, 15000):
        body.append(f'<line class="grid" x1="{left}" x2="{w - right}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                    f'<text class="t2" x="{left - 8}" y="{y(t) + 4:.1f}" font-size="11" text-anchor="end">{t // 1000}k</text>')
    for t in (0, 200, 400, 600, 800, 1000):
        body.append(f'<text class="t2" x="{x(t):.1f}" y="{h - bottom + 18}" font-size="11" text-anchor="middle">{t}</text>')
    body.append(f'<text class="t2" x="{(left + w - right) / 2:.0f}" y="{h - 12}" font-size="11.5" text-anchor="middle">'
                'past requests</text>')
    for k, col in ((0, 1), (2, 2)):
        pts = " ".join(f"{x(r[0]):.1f},{y(r[col]):.1f}" for r in rows)
        body.append(f'<polyline class="s{k}" fill="none" stroke-width="2" points="{pts}" style="fill:none"/>')
        last = rows[-1]
        body.append(f'<circle class="s{k}" cx="{x(last[0]):.1f}" cy="{y(last[col]):.1f}" r="4"/>'
                    f'<text class="t1" x="{x(last[0]) + 9:.1f}" y="{y(last[col]) + 4:.1f}" font-size="12" font-weight="600">'
                    f'{last[col]:,} tokens</text>')
    four = next(r for r in rows if r[0] == 400)
    body.append(f'<circle class="s0" cx="{x(400):.1f}" cy="{y(four[1]):.1f}" r="4"/>'
                f'<text class="t2" x="{x(400) - 8:.1f}" y="{y(four[1]) - 9:.1f}" font-size="11.5" text-anchor="end">'
                f'400 requests (about 4 months): {four[1]:,}</text>')
    return _svg(w, h, body, title, f"OpenPoke adds {four[1]:,} tokens per call at 400 past requests and {rows[-1][1]:,} at "
                f"{rows[-1][0]}; this design adds {rows[-1][2]} regardless.")


def _rate(rows: List[Dict], **match) -> float:
    rs = [r for r in rows if all(r.get(k) == v for k, v in match.items())]
    return 100 * sum(r["ok"] for r in rs) / len(rs) if rs else 0.0


def main() -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / "chart-growth.svg").write_text(growth())

    busy = [r for r in json.loads((RESULTS / "busy.json").read_text()) if r.get("items")]
    corr, dups = [], []
    for s, _ in SYSTEMS:
        its = [i for r in busy if r["system"] == s for i in r["items"]]
        c = [i for i in its if i["item"] == "correction"]
        corr.append(100 * sum(i["ok"] for i in c) / len(c))
        dups.append(sum(1 for i in its if i["why"] == "duplicate"))
    svg, _ = bars("When requests pile up, corrections get lost", "Busy hour: 1–4 requests at once, one corrected mid-way "
                  "(\"actually make it Thursday\"); 120 episodes per system", [("", corr)],
                  "%", 100, (0, 25, 50, 75, 100))
    (OUT / "chart-busy-corrections.svg").write_text(svg)
    svg, _ = bars("...and the old version stays behind", "Duplicate drafts or bookings left in the apps, same 120 episodes",
                  [("", dups)], "n", max(60, max(dups)), (0, 20, 40, 60))
    (OUT / "chart-busy-duplicates.svg").write_text(svg)

    groups = []
    for name, file in (("Sally's mailbox\nreal gap: hours to days", "mem-real"),
                       ("Sally's mailbox\nlong gap: 40–300 requests", "mem-long"),
                       ("held-out mailbox\nreal gap, run once", "heldout-mem-real")):
        rows = [r for f in (f"{file}.json", f"{file}-watches.json") if (RESULTS / f).exists()
                for r in json.loads((RESULTS / f).read_text()) if r.get("why") not in ("error", "api error")]
        if not rows:
            continue
        groups.append((name, [_rate(rows, system=s, kind="promise", size=400)
                              if any(r["system"] == s and r["size"] == 400 for r in rows) else None
                              for s, _, _ in WITH_BASELINE]))
    svg, _ = bars("Promises kept, weeks into use", "\"When he replies, forward it to Patti\": share kept, account with 400 "
                  "past tasks, 30 moments per bar", groups, "%", 100, (0, 25, 50, 75, 100), systems=WITH_BASELINE)
    (OUT / "chart-promises.svg").write_text(svg)
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("chart-*.svg"))))


if __name__ == "__main__":
    main()
