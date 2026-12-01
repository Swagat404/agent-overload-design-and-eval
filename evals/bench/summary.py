"""The headline numbers, computed from the final result files (no number in the write-up is copied by hand).

    python -m evals.bench.summary          # writes results/SUMMARY.md

Reads busy.json, mem-real.json, mem-long.json, heldout-mem-real.json (if present), growth.md and
../workbench/results/workbench.json. Each memory file's ``-watches`` twin (if present) adds the fair baseline:
upstream's persistent agents with only the email watcher fixed, run after the freeze (see FROZEN.md).
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Dict, List

from .run import wilson

RESULTS = Path(__file__).resolve().parent / "results"
WORKBENCH = Path(__file__).resolve().parents[1] / "workbench" / "results" / "workbench.json"
SYSTEMS = [("openpoke", "OpenPoke"), ("disposable", "Disposable jobs (control)"), ("ours", "This design")]
WATCHED = ("openpoke+watches", "OpenPoke + email watches")
SEARCH = ("openpoke+search", "OpenPoke + watches + top-5 search")


def _systems(rows: List[Dict]):
    present = {r["system"] for r in rows}
    return SYSTEMS[:1] + [x for x in (WATCHED, SEARCH) if x[0] in present] + SYSTEMS[1:]


def exact_mcnemar(b: int, c: int) -> float:
    """Two-sided exact McNemar p: of the b + c moments where exactly one system succeeded, how surprising a split."""

    from math import comb

    n = b + c
    if not n:
        return 1.0
    tail = sum(comb(n, k) for k in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def paired(rows: List[Dict], a: str, b: str) -> str:
    """The same moments (size, scenario, repeat) run by both systems: where exactly one of them got it right."""

    key = lambda r: (r["size"], r["scenario"], r["repeat"])  # noqa: E731
    A = {key(r): r["ok"] for r in rows if r["system"] == a}
    B = {key(r): r["ok"] for r in rows if r["system"] == b}
    both = A.keys() & B.keys()
    only_a = sum(1 for k in both if A[k] and not B[k])
    only_b = sum(1 for k in both if B[k] and not A[k])
    return f"{only_a} vs {only_b} (n={len(both)}, exact McNemar p={exact_mcnemar(only_a, only_b):.2g})"


def _load(name: str) -> List[Dict]:
    path = RESULTS / name
    return json.loads(path.read_text()) if path.exists() else []


def _pct(ok: int, n: int) -> str:
    if not n:
        return "-"
    p, lo, hi = wilson(ok, n)
    return f"{p:.0f}% ({lo:.0f}–{hi:.0f})"


def _header(first: str, systems=SYSTEMS) -> List[str]:
    return [f"| {first} | " + " | ".join(label for _, label in systems) + " |", "|---|" + "---|" * len(systems)]


def busy(rows: List[Dict]) -> List[str]:
    rows = [r for r in rows if r.get("items")]
    systems = _systems(rows)
    n = {s: sum(1 for r in rows if r["system"] == s) for s, _ in systems}
    out = [f"### Busy hour (50 and 400 past tasks, 1–4 jobs at once; episodes per system: "
           + ", ".join(f"{label} {n[s]}" for s, label in systems) + ")", ""]
    out += _header("all episodes", systems)
    for item, label in (("correction", "corrections applied cleanly"), ("request", "requests done right"),
                        ("alert", "emails told exactly once (of those the watcher passed on)")):
        cells = []
        for s, _ in systems:
            its = [i for r in rows if r["system"] == s for i in r["items"] if i["item"] == item]
            cells.append(_pct(sum(i["ok"] for i in its), len(its)))
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    for why, label in (("duplicate", "duplicate drafts or bookings"),):
        out.append(f"| {label} | " + " | ".join(
            str(sum(1 for r in rows if r["system"] == s for i in r["items"] if i["why"] == why)) for s, _ in systems) + " |")
    secs = []
    for s, _ in systems:
        v = [i["seconds"] for r in rows if r["system"] == s and r["size"] == 400 and r["k"] == 4
             for i in r["items"] if i.get("seconds") is not None]
        secs.append(f"{statistics.median(v):.0f}" if v else "-")
    out.append("| median seconds to answer, 400 tasks × 4 jobs | " + " | ".join(secs) + " |")
    return out + [""]


def memory(rows: List[Dict], title: str) -> List[str]:
    rows = [r for r in rows if r.get("why") not in ("error", "api error")]
    if not rows:
        return [f"### {title}", "", "(not run)", ""]
    systems = _systems(rows)
    n = {s: sum(1 for r in rows if r["system"] == s) for s, _ in systems}
    out = [f"### {title} (runs per system: " + ", ".join(f"{label} {n[s]}" for s, label in systems) + ")", ""]
    out += _header("kept the memory (50 / 400 past tasks)", systems)
    for kind, label in (("promise", "promises"), ("own work", "its own work"), ("preference", "preferences")):
        cells = []
        for s, _ in systems:
            parts = []
            for size in (50, 400):
                rs = [r for r in rows if r["system"] == s and r["kind"] == kind and r["size"] == size]
                parts.append(f"{100 * sum(r['ok'] for r in rs) / len(rs):.0f}%" if rs else "-")
            cells.append(" / ".join(parts))
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    cells = []
    for s, _ in systems:
        rs = [r for r in rows if r["system"] == s]
        cells.append(_pct(sum(r["ok"] for r in rs), len(rs)))
    out.append("| all, with 95% interval | " + " | ".join(cells) + " |")
    for size in (50, 400):
        cells = []
        for s, _ in systems:
            rs = [r for r in rows if r["system"] == s and r["size"] == size]
            cells.append(_pct(sum(r["ok"] for r in rs), len(rs)))
        out.append(f"| all at {size} past tasks, with 95% interval | " + " | ".join(cells) + " |")
    dropped = [str(sum(1 for r in rows if r["system"] == s and str(r["why"]).startswith("watcher dropped"))) for s, _ in systems]
    out.append("| failures where the email watcher dropped the awaited email | " + " | ".join(dropped) + " |")
    sizes = []
    for s, _ in systems:
        per = [u["prompt"] / u["calls"] for r in rows if r["system"] == s and r["size"] == 400
               for u in [(r.get("usage") or {}).get("ia") or {}] if u.get("calls")]
        sizes.append(f"{statistics.mean(per) / 1000:.1f}k" if per else "-")
    out.append("| coordinator prompt per call, 400 tasks (tokens) | " + " | ".join(sizes) + " |")
    out += ["", "Paired, on the same moments (only the first system right vs only the second):", ""]
    pairs = [("ours", "disposable")]
    if WATCHED[0] in n:
        pairs += [("ours", WATCHED[0]), ("disposable", WATCHED[0]), (WATCHED[0], "openpoke")]
    if SEARCH[0] in n:
        pairs += [("ours", SEARCH[0]), ("disposable", SEARCH[0]), (SEARCH[0], WATCHED[0])]
    label = dict(systems)
    out += [f"- {label[a]} vs {label[b]}: {paired(rows, a, b)}" for a, b in pairs]
    return out + [""]


def workbench() -> List[str]:
    if not WORKBENCH.exists():
        return []
    rows = [r for r in json.loads(WORKBENCH.read_text()) if r["valid"]]
    out = ["### WorkBench (independent benchmark, COLM 2024; its own tasks and grader)", "",
           "| | OpenPoke | This design |", "|---|---|---|"]
    cells, fx = [], []
    for arm in ("upstream", "ours"):
        rs = [r for r in rows if r["arm"] == arm]
        cells.append(_pct(sum(r["correct"] for r in rs), len(rs)) + f", n={len(rs)}")
        fx.append(str(sum(1 for r in rs if r["side_effects"])))
    return out + ["| tasks done correctly | " + " | ".join(cells) + " |",
                  "| tasks with wrong changes | " + " | ".join(fx) + " |", ""]


def main() -> None:
    lines = ["# Headline results", "", "Computed by `python -m evals.bench.summary` from the final result files; frozen code: "
             "see `FROZEN.md`. Model: Claude Haiku 5.5 for every system.", ""]
    growth = RESULTS / "growth.md"
    if growth.exists():
        lines += ["### The overload, measured exactly (no model calls)", "", growth.read_text().strip(), ""]
    lines += busy(_load("busy.json") + _load("busy-watches.json") + _load("busy-search.json"))
    lines += memory(_load("mem-real.json") + _load("mem-real-watches.json"), "Memory, real follow-up gap (Sally Beck's mailbox)")
    lines += memory(_load("mem-long.json") + _load("mem-long-watches.json") + _load("mem-long-search.json"),
                    "Memory, long gap: 40–300 other requests in between")
    lines += memory(_load("heldout-mem-real.json") + _load("heldout-mem-real-watches.json"),
                    "Memory, held-out mailbox (Sara Shackleton), real gap, run once")
    lines += memory(_load("heldout2-mem-real.json"),
                    "Memory, second held-out mailbox (Vince Kaminski, built with the fixed material builders), real gap, run once")
    lines += workbench()
    (RESULTS / "SUMMARY.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
