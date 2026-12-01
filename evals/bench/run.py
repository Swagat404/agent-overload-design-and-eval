"""Run the memory benchmark: systems x account sizes x scenarios x repeats.

    python -m evals.bench.run --systems openpoke disposable ours --sizes 50 400 1100 --repeats 3
    python -m evals.bench.run --rows evals/bench/results/run.json      # redraw from saved rows
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import multiprocessing as mp
import sys
import tempfile
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).parent / "results"
KINDS = ["promise", "own work", "preference"]
LABELS = {"openpoke": "OpenPoke (original)", "openpoke+watches": "OpenPoke + email watches", "openpoke+search": "OpenPoke + watches + top-5 search", "disposable": "Disposable workers, summary only",
          "ours": "Our design"}
COLORS = {"openpoke": "#c2410c", "openpoke+watches": "#ca8a04", "openpoke+search": "#a16207", "disposable": "#9ca3af", "ours": "#2563eb"}
PRICE = {"anthropic/claude-haiku-5.5": (0.10, 0.50)}


def make(system: str):
    from .adapters.openpoke import OpenPoke

    return OpenPoke(system)


def load_apps(apps, routines, shift_h: float) -> None:
    """Put what routine work left behind into the apps (mail threads, calendar events)."""

    from ..world import Msg

    for r in routines:
        if r.task is not None:
            for m in r.task.messages:
                apps.mail.add(r.task.thread_id, r.task.subject, Msg(m.sender, m.sender_name, m.to, m.hours_ago + shift_h, m.text, m.id))
        if r.event:
            title, start, minutes, attendees, ev_id = r.event
            apps.add_event(title, start, minutes, attendees, id=ev_id)


def pasts(routines):
    return [p for r in routines for p in r.past]


async def prepare(size: int) -> None:
    """Summarize the background chat once per size (shared by every OpenPoke-family system)."""

    from .adapters.openpoke import cache_dir
    from .apps import Apps
    from .history import SETUP, background
    from ..world import contacts

    if (cache_dir(f"bg{size}", pasts(background(size))) / "conversation.log").exists():
        return
    a = make("openpoke")
    apps = Apps(contacts(), real_now=SETUP)
    await a.start(apps, Path(tempfile.mkdtemp(prefix="prep-")))
    t0 = time.monotonic()
    await a.load_history(pasts(background(size)), cache_key=f"bg{size}")
    print(f"  summarized background for {size} tasks in {time.monotonic() - t0:.0f}s, "
          f"${cost([{'usage': a.usage}]):.2f}", flush=True)


async def run_one(system: str, size: int, sid: str, rep: int, gap_mode: str = "real") -> Dict:
    import random

    from .apps import Apps
    from .history import SETUP, background, gap_hours, gap_routines
    from .scenarios import get
    from ..world import contacts

    sc = get(sid)
    rng = random.Random(zlib.crc32(f"{sid}:{rep}".encode()))
    gap = gap_hours(rng, gap_mode)
    gaps = gap_routines(rng, gap, exclude=sc.uses)
    moment = SETUP + timedelta(hours=gap)
    apps = Apps(contacts(), real_now=moment)
    load_apps(apps, background(size), gap)
    a = make(system)
    home = Path(tempfile.mkdtemp(prefix=f"bench-{system}-"))
    await a.start(apps, home)
    await a.load_history(pasts(background(size)), cache_key=f"bg{size}")
    st = sc.state = {}
    t0 = time.monotonic()

    apps.set_time(SETUP)                                  # setup, live
    setup_replies = []
    for text in sc.setup:
        await a.user(text, SETUP)
        setup_replies += await a.settle()
    if sc.approve_to and any(d.to == sc.approve_to and d.status == "live" for d in apps.mail.drafts.values()):
        apps.set_time(SETUP + timedelta(minutes=5))
        await a.user("looks good, send it", apps.now)
        setup_replies += await a.settle()
    if sc.remember:
        sc.remember(apps, st)
    st["setup_sent"] = [dict(s) for s in apps.mail.sent]

    load_apps(apps, gaps, 0.0)                            # the gap: ordinary work
    if hasattr(a, "add_history"):
        await a.add_history(pasts(gaps))
    else:
        await a.load_history(pasts(gaps))

    apps.set_time(moment)                                 # the moment, live
    apps.start_grading()
    for step in sc.moment(apps, st):
        if step[0] == "user":
            await a.user(step[1], moment)
        else:  # an email arrives; the system's own watcher decides what the assistant hears
            st["surfaced"] = await a.notify(step[1], moment)
    replies = await a.settle()
    ok, why = await sc.grade(apps, st, replies)
    await a.stop()
    usage = getattr(a, "usage", {})
    if any(u.get("errors") for u in usage.values() if isinstance(u, dict)):
        ok, why = False, "api error"   # a failed model call invalidates the run; it is not a memory result
    return {"system": system, "size": size, "scenario": sid, "repeat": rep, "kind": sc.kind, "app": sc.app,
            "ok": bool(ok), "why": why, "gap": gap_mode, "gap_h": round(gap, 1), "gap_tasks": len(gaps), "seconds": round(time.monotonic() - t0),
            "setup_replies": setup_replies[-3:], "replies": replies[-3:], "usage": usage, "surfaced": st.get("surfaced"),
            "calls": [{k: v for k, v in c.items() if k != "agent"} for c in apps.mail.calls + apps.calls][:30],
            # final state of what the moment produced, so grading changes can be re-scored without re-running
            "state": {"drafts": [{"to": d.to, "status": d.status, "body": d.body, "cc": d.cc}
                                 for d in apps.mail.drafts.values() if d.in_probe],
                      "sent": [dict(x) for x in apps.mail.sent],
                      "events": [{"title": e.title, "start": e.start, "status": e.status, "attendees": e.attendees}
                                 for e in apps.events.values() if e.in_moment]}}


def _job(args) -> Dict:
    system, size, sid, rep, gap_mode = args
    sys.path.insert(0, str(ROOT))
    import logging

    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(run_one(system, size, sid, rep, gap_mode))
    except Exception as exc:  # recorded, never hidden
        import traceback

        return {"system": system, "size": size, "scenario": sid, "repeat": rep, "kind": sid.split("-")[0], "gap": gap_mode,
                "ok": False, "why": "error", "error": f"{exc!r}"[:300], "trace": traceback.format_exc()[-1500:], "usage": {}}


# -- reporting --------------------------------------------------------------------------------------

def wilson(k: int, n: int) -> tuple:
    if not n:
        return (0.0, 0.0, 0.0)
    p, z = k / n, 1.96
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (100 * p, 100 * max(0, c - h), 100 * min(1, c + h))


def kind_of(row) -> str:
    return {"promise": "promise", "own": "own work", "pref": "preference"}.get(row["kind"], row["kind"])


def valid(rows: List[Dict]) -> List[Dict]:
    return [r for r in rows if r.get("why") not in ("error", "api error") and "error" not in r]  # busy rows have no "why"


def table(rows: List[Dict]) -> str:
    bad = len(rows) - len(valid(rows))
    rows = valid(rows)
    systems = [s for s in LABELS if any(r["system"] == s for r in rows)]
    sizes = sorted({r["size"] for r in rows})
    out = []
    for kind in KINDS:
        out += [f"**{kind}**", "", "| past tasks | " + " | ".join(LABELS[s] for s in systems) + " |",
                "|---|" + "---|" * len(systems)]
        for size in sizes:
            cells = []
            for s in systems:
                rs = [r for r in rows if r["system"] == s and r["size"] == size and kind_of(r) == kind]
                p, lo, hi = wilson(sum(r["ok"] for r in rs), len(rs))
                cells.append(f"{p:.0f}% ({lo:.0f}–{hi:.0f}, n={len(rs)})" if rs else "-")
            out.append(f"| {size:,} | " + " | ".join(cells) + " |")
        out.append("")
    out.append(f"Runs excluded for harness or API errors: {bad}")
    return "\n".join(out)


def prompt_sizes(rows: List[Dict]) -> str:
    """The overload the brief describes, measured directly: how big each model call's prompt is, by history size.

    A roster that grows with history makes the coordinator's prompt grow; so does a summary that keeps
    everything. Thousands of tokens per call, averaged over runs.
    """

    rows = valid(rows)
    systems = [s for s in LABELS if any(r["system"] == s for r in rows)]
    out = ["| past tasks | prompt per call | " + " | ".join(LABELS[s] for s in systems) + " |",
           "|---|---|" + "---|" * len(systems)]
    for size in sorted({r["size"] for r in rows}):
        for role, name in (("ia", "coordinator"), ("ea", "job")):
            cells = []
            for s in systems:
                per = [u["prompt"] / u["calls"] for r in rows if r["system"] == s and r["size"] == size
                       for u in [(r.get("usage") or {}).get(role) or {}] if u.get("calls")]
                cells.append(f"{sum(per) / len(per) / 1000:.1f}k" if per else "-")
            out.append(f"| {size:,} | {name} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def chart(rows: List[Dict]) -> str:
    rows = valid(rows)
    systems = [s for s in LABELS if any(r["system"] == s for r in rows)]
    sizes = sorted({r["size"] for r in rows})
    W, H, pad, gap, top = 300, 230, 40, 24, 46
    xs = lambda i: pad + 10 + i * (W - pad - 60) / max(1, len(sizes) - 1)
    ys = lambda v: 24 + (100 - v) * (H - 70) / 100
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {3 * W + 2 * gap} {H + top + 40}" font-family="system-ui, sans-serif">',
           '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="{pad}" y="24" font-size="17" font-weight="700">Days later, does the assistant still do what you said?</text>',
           f'<g transform="translate(0,{top})">']
    for k, kind in enumerate(KINDS):
        ox = k * (W + gap)
        out.append(f'<g transform="translate({ox},0)"><text x="{pad}" y="10" font-size="14" font-weight="600">{kind.capitalize()}</text>')
        for v in (0, 50, 100):
            out.append(f'<line x1="{pad}" x2="{W - 40}" y1="{ys(v)}" y2="{ys(v)}" stroke="#e5e7eb"/>'
                       f'<text x="{pad - 6}" y="{ys(v) + 4}" font-size="11" text-anchor="end" fill="#6b7280">{v}%</text>')
        for i, sz in enumerate(sizes):
            out.append(f'<text x="{xs(i)}" y="{H - 30}" font-size="11" text-anchor="middle" fill="#6b7280">{sz:,}</text>')
        out.append(f'<text x="{(pad + W - 40) / 2}" y="{H - 14}" font-size="11" text-anchor="middle" fill="#6b7280">past tasks</text>')
        for s in systems:
            pts = []
            for i, sz in enumerate(sizes):
                rs = [r for r in rows if r["system"] == s and r["size"] == sz and kind_of(r) == kind]
                if rs:
                    p, lo, hi = wilson(sum(r["ok"] for r in rs), len(rs))
                    pts.append((xs(i), ys(p), ys(lo), ys(hi), p))
            if not pts:
                continue
            out.append(f'<polyline fill="none" stroke="{COLORS[s]}" stroke-width="3" points="{" ".join(f"{x:.0f},{y:.0f}" for x, y, *_ in pts)}"/>')
            for x, y, lo, hi, _ in pts:
                out.append(f'<line x1="{x:.0f}" x2="{x:.0f}" y1="{lo:.0f}" y2="{hi:.0f}" stroke="{COLORS[s]}" stroke-opacity="0.35" stroke-width="6"/>'
                           f'<circle cx="{x:.0f}" cy="{y:.0f}" r="4" fill="{COLORS[s]}"/>')
            x, y, *_, p = pts[-1]
            out.append(f'<text x="{x + 8:.0f}" y="{y + 4:.0f}" font-size="12" font-weight="700" fill="{COLORS[s]}">{p:.0f}%</text>')
        out.append("</g>")
    for i, s in enumerate(systems):
        out.append(f'<rect x="{pad + i * 230}" y="{H + 2}" width="14" height="4" fill="{COLORS[s]}"/>'
                   f'<text x="{pad + i * 230 + 20}" y="{H + 8}" font-size="12">{LABELS[s]}</text>')
    return "\n".join(out + ["</g></svg>"])


def cost(rows) -> float:
    """Real cost when the provider reported it; list price otherwise (older rows)."""

    pin, pout = PRICE.get("anthropic/claude-haiku-5.5")
    return sum(u["cost"] if u.get("cost") else (u.get("prompt", 0) * pin + u.get("completion", 0) * pout) / 1e6
               for r in rows for u in (r.get("usage") or {}).values() if isinstance(u, dict))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["openpoke", "disposable", "ours"])
    ap.add_argument("--sizes", type=int, nargs="+", default=[50, 400, 1100])
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--gap", choices=["real", "long"], default="real",
                    help="real: the real follow-up gap; long: 40-300 tasks in between (setup summarized away)")
    ap.add_argument("--scenarios", nargs="+", help="scenario ids or prefixes (default: all 30)")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--tag", default="run")
    ap.add_argument("--rows", help="redraw from a saved results file")
    ap.add_argument("--budget", type=float, default=15.0, help="stop starting new runs once this much is spent (USD)")
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    if args.rows:
        rows = json.loads(Path(args.rows).read_text())
    else:
        from .scenarios import all_scenarios

        ids = [s.id for s in all_scenarios() if not args.scenarios or any(s.id.startswith(p) for p in args.scenarios)]
        out = RESULTS / f"{args.tag}.json"
        rows = valid(json.loads(out.read_text())) if out.exists() else []   # resume: keep finished, valid runs
        done = {(r["system"], r["size"], r["scenario"], r["repeat"], r.get("gap", "real")) for r in rows}
        spent0 = cost(rows)
        for size in args.sizes:
            asyncio.run(prepare(size))
        jobs = [(sys_, size, sid, rep, args.gap) for rep in range(args.repeats) for size in args.sizes for sid in ids
                for sys_ in args.systems if (sys_, size, sid, rep, args.gap) not in done]
        print(f"{len(jobs)} runs to do ({len(rows)} kept)", flush=True)
        with ProcessPoolExecutor(max_workers=args.workers, mp_context=mp.get_context("spawn")) as pool:
            pending = [pool.submit(_job, j) for j in jobs]
            for i, fut in enumerate(pending, 1):
                rows.append(fut.result())
                spent = cost(rows) - spent0
                if any(r["why"] == "api error" for r in rows[-3:]) and all(r["why"] == "api error" for r in rows[-3:]):
                    print("  three API errors in a row (spend cap?); stopping", flush=True)
                    spent = float("inf")
                if spent > args.budget:
                    for f in pending:
                        f.cancel()
                    print(f"  stopping: spent ${spent:.2f} of ${args.budget:.2f}", flush=True)
                    break
                if i % 20 == 0 or i == len(jobs):
                    out.write_text(json.dumps(rows, indent=1, default=str))
                    print(f"  {i}/{len(jobs)}  spend ${spent:.2f}", flush=True)
        out.write_text(json.dumps(rows, indent=1, default=str))
    (RESULTS / f"{args.tag}.svg").write_text(chart(rows))
    text = (f"{len(rows)} runs · gap: {', '.join(sorted({r.get('gap', 'real') for r in rows}))} · spend ${cost(rows):.2f}\n\n"
            + table(rows) + "\n\n**Prompt size per model call**\n\n" + prompt_sizes(rows))
    (RESULTS / f"{args.tag}.md").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
