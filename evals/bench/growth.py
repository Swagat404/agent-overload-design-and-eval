"""Agent overload, measured exactly: what persistent agents add to every coordinator call as history grows.

No model is called. The owner's real requests (history.py) are replayed in time order. Upstream gets one
persistent agent per distinct job, the way the benchmark seeds it (the kindest case for upstream: in real use
the coordinator also starts new agents for repeat work). Upstream's coordinator lists every agent by name in
every message (``<active_agents>``); this design lists only the jobs running right now (``<running_jobs>``).

    python -m evals.bench.growth          # prints the table, writes results/growth.svg and growth.md
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Dict, List

from .history import _past, requests

RESULTS = Path(__file__).resolve().parent / "results"
SIZES = [0, 50, 100, 200, 400, 600, 800, 1000]
PER_WEEK = 22  # assumed pace of a heavy user, used only to label weeks of use


def tokens(text: str) -> int:
    return len(text) // 4  # the usual rough count; the same rule for both systems


def measure() -> List[Dict[str, int]]:
    reqs = requests()
    rows = []
    for n in [s for s in SIZES if s <= len(reqs)]:
        titles = list(dict.fromkeys(_past(*r).title for r in reqs[:n]))
        roster = "\n".join(f'<agent name="{escape(t, quote=True)}" />' for t in titles) or "None"
        rows.append({"tasks": n, "weeks": round(n / PER_WEEK, 1), "agents": len(titles),
                     "upstream": tokens(f"<active_agents>\n{roster}\n</active_agents>"),
                     "ours": tokens("<running_jobs>\nNone\n</running_jobs>")})
    return rows


def chart(rows: List[Dict[str, int]]) -> str:
    W, H, pad = 640, 300, 56
    xmax, ymax = max(r["tasks"] for r in rows), max(r["upstream"] for r in rows) * 1.1
    x = lambda v: pad + v / xmax * (W - pad - 90)  # noqa: E731
    y = lambda v: H - 40 - v / ymax * (H - 90)  # noqa: E731
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="system-ui, sans-serif">',
           '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="{pad}" y="24" font-size="16" font-weight="700">Every message to the coordinator carries this much, as use grows</text>']
    for v in (0, ymax / 2, ymax):
        out.append(f'<line x1="{pad}" x2="{W - 90}" y1="{y(v):.0f}" y2="{y(v):.0f}" stroke="#e5e7eb"/>'
                   f'<text x="{pad - 6}" y="{y(v) + 4:.0f}" font-size="11" text-anchor="end" fill="#6b7280">{v / 1000:.0f}k</text>')
    for r in rows:
        out.append(f'<text x="{x(r["tasks"]):.0f}" y="{H - 24}" font-size="11" text-anchor="middle" fill="#6b7280">{r["tasks"]}</text>')
    out.append(f'<text x="{(pad + W - 90) / 2:.0f}" y="{H - 6}" font-size="11" text-anchor="middle" fill="#6b7280">'
               f'past requests (about {PER_WEEK} a week)</text>')
    for key, color, label in (("upstream", "#c2410c", "OpenPoke: the agent roster"), ("ours", "#2563eb", "This design: running jobs")):
        pts = " ".join(f"{x(r['tasks']):.0f},{y(r[key]):.0f}" for r in rows)
        last = rows[-1]
        out.append(f'<polyline fill="none" stroke="{color}" stroke-width="3" points="{pts}"/>'
                   f'<text x="{x(last["tasks"]) + 8:.0f}" y="{y(last[key]) + 4:.0f}" font-size="12" font-weight="700" '
                   f'fill="{color}">{last[key]:,} tokens</text>'
                   f'<text x="{pad + (0 if key == "upstream" else 240)}" y="44" font-size="12" fill="{color}">■ {label}</text>')
    return "\n".join(out + ["</svg>"])


if __name__ == "__main__":
    rows = measure()
    lines = ["| past requests | weeks of use | persistent agents (upstream) | upstream: tokens per coordinator call | "
             "this design |", "|---|---|---|---|---|"]
    lines += [f"| {r['tasks']} | {r['weeks']} | {r['agents']} | {r['upstream']:,} | {r['ours']} |" for r in rows]
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "growth.md").write_text("\n".join(lines) + "\n")
    (RESULTS / "growth.svg").write_text(chart(rows))
    print("\n".join(lines))
