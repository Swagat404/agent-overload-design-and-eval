"""Busy hour: agent overload *at once*. Many jobs in flight, competing for the coordinator.

Each episode is played in real time against one system:

* K requests arrive a few seconds apart (K = 1, 2, 4; this design runs at most 4
  jobs at once). Each is a draft, a booking, or a lookup.
* One of them is corrected while its job runs ("actually make it friday"): the
  message that most often arrives while work is still running.
* Two real emails arrive one second apart, in the middle of it all. Each goes through the system's own
  email watcher (its importance classifier, and for ours the thread's notes), as in real use.

Tools take realistic time (search, which in OpenPoke is an LLM sub-agent, 4-10s;
writes 1-2s), the same for every system. Each item is graded on its own, from
the apps and from what the user was sent:

    request     right outcome (one email to the right person with the right content, as a draft or sent,
                event at the right time, or the looked-up fact told to the user)
    correction  the final draft/event has the new value, and no stale copy is left
    alert       if the watcher passed the email on, its news was told to the user exactly once;
                if it judged it routine, nothing was done about it
    seconds     from the request until the user was told its result, compared only
                on items every system got right

Recipients, counts, start times and attendees are checked exactly. What text
means (does the email propose Friday, was the user told what Priya said, is
an attendee-less event the call with Diego) is read by the judge (judge.py).

    python -m evals.bench.busy --sizes 50 400 --levels 1 2 4 --episodes 10 --repeats 2
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import multiprocessing as mp
import random
import statistics
import sys
import tempfile
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Dict, List

from .run import COLORS, LABELS, RESULTS, ROOT, cost, load_apps, make, pasts, prepare, prompt_sizes, wilson

LATENCY = {"task_email_search": (4, 10), "gmail_search_people": (1, 2), "gmail_get_contacts": (1, 2), "*": (1, 2)}
def _days() -> List[str]:
    """Weekdays to propose a meeting on. Not today's: "Tuesday" said on a Tuesday could mean today or next week."""

    from .history import SETUP

    return [d for d in ("monday", "tuesday", "wednesday", "thursday", "friday") if d != f"{SETUP:%A}".lower()]


def _gist(text: str) -> str:
    """The words of an email, without forward separators and copied header lines."""

    import re

    keep = [ln for ln in text.splitlines()
            if not re.match(r"^\s*(-{3,}|_{3,}|(From|To|cc|Subject|Sent|Date):)", ln, re.I)]
    return " ".join(" ".join(keep).split())


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1].rsplit(" ", 1)[0] + "…"


def _topic(subject: str) -> str:
    from ..realworld.enron import _SUBJECT_PREFIX

    return _SUBJECT_PREFIX.sub("", subject or "").strip() or "(no subject)"


def _material():
    """Real people with a real topic each, real emails to look up (already in the inbox), real arrivals."""

    from ..world import ME, contact, contacts, mails
    from .history import SETUP

    known = {c.email for c in contacts()}
    topic = {}
    for m in mails():
        if m.at < SETUP and m.subject:
            for a in ([m.sender] if m.sender != ME else m.to):
                if a in known:
                    topic[a] = _topic(m.subject)            # the latest thing she and this person dealt with
    from .history import requests

    asked = {r[2].id for r in requests() if r[1] == "ask" and r[0] < SETUP}  # already asked about in the history
    topics = collections.Counter((m.sender, _topic(m.subject)) for m in mails() if m.at < SETUP)
    lookups = [m for m in mails() if SETUP - timedelta(days=14) < m.at < SETUP and m.sender in known
               and 80 <= len(_gist(m.body)) <= 700 and _topic(m.subject) != "(no subject)"
               and topics[(m.sender, _topic(m.subject))] == 1   # "what did X say about T" names exactly one email
               and m.id not in asked]
    arrivals = [m for m in mails() if SETUP < m.at < SETUP + timedelta(days=14) and m.sender in known
                and 80 <= len(_gist(m.body)) <= 700]
    people = [contact(a) for a in topic if contact(a).last]  # a real name: someone known only by address is no
    lookups = [m for m in lookups if contact(m.sender).last]  # "Cwhite" to text by name
    return people, topic, lookups, arrivals


def episode(k: int, idx: int, rep: int):
    """The script for one episode: who, what, when. Identical for every system. Words: realworld/texts.py."""

    from ..realworld.texts import texted
    from ..world import twins_of

    people, topic, lookups, arrivals = _material()
    rng = random.Random(zlib.crc32(f"busy:{k}:{idx}:{rep}".encode()))
    alerts_mail = rng.sample(arrivals, 2)
    taken_people = {m.sender for m in alerts_mail}
    pool = [p for p in people if p.email not in taken_people and not twins_of(p, people)]
    reqs, t, taken = [], 0.0, set()   # taken: hours already used by a booking in this episode
    for i in range(k):
        kind = ["draft", "book", "lookup"][(idx + i) % 3]
        if kind == "lookup":
            m = rng.choice([x for x in lookups if x.sender not in taken_people])
            from ..world import contact

            p = contact(m.sender)
            taken_people.add(p.email)
            said = f"What did {p.name} say in their email about \"{_topic(m.subject)}\"?"
            reqs.append({"kind": kind, "who": p, "t": t, "said": said, "text": texted(said),
                         "line": _short(_gist(m.body), 300), "topic": _topic(m.subject)})
        else:
            p = rng.choice([x for x in pool if x.email not in taken_people])
            taken_people.add(p.email)
            about = topic[p.email]
            if kind == "draft":
                d1, d2 = rng.sample(_days(), 2)
                said = f"Email {p.name} ({p.email}) about \"{about}\" and ask if we can meet {d1.title()} afternoon."
                reqs.append({"kind": kind, "who": p, "t": t, "said": said, "text": texted(said), "key": d1, "new": d2,
                             "topic": about})
            else:
                free = [h for h in (1, 2, 3, 4, 5) if h not in taken]
                h1, h2 = rng.sample(free, 2)
                taken.update((h1, h2))
                said = f"Book a 30 minute call with {p.name} ({p.email}) tomorrow at {h1}pm about \"{about}\"."
                reqs.append({"kind": kind, "who": p, "t": t, "said": said, "text": texted(said), "key": f"{12 + h1}:00",
                             "new": f"{12 + h2}:00", "new_said": f"{h2}pm", "topic": about})
        t += rng.uniform(3, 12)
    fixable = [r for r in reqs if r["kind"] in ("draft", "book")]
    fix = None
    if fixable:
        r = fixable[0]
        said = (f"Actually, for the email to {r['who'].first}, make it {r['new'].title()} instead of {r['key'].title()}."
                if r["kind"] == "draft" else f"Actually, make the call with {r['who'].first} {r['new_said']} instead.")
        fix = {"req": reqs.index(r), "t": r["t"] + 6.0, "said": said, "text": texted(said)}
    from ..world import contact

    alerts = [{"who": contact(m.sender), "mail": m, "line": _short(_gist(m.body), 300), "topic": _topic(m.subject),
               "t": 10.0 + j} for j, m in enumerate(alerts_mail)]
    return reqs, fix, alerts


def instructions() -> List[str]:
    """Every instruction the episodes text, for writing their texts once (realworld/texts.py)."""

    out = []
    for k in (1, 2, 4):
        for idx in range(10):
            for rep in range(2):
                reqs, fix, _ = episode(k, idx, rep)
                out += [r["said"] for r in reqs] + ([fix["said"]] if fix else [])
    return out


async def run_episode(system: str, size: int, k: int, idx: int, rep: int) -> Dict:
    from ..world import ME, Msg, contacts
    from .adapters.base import Arrival
    from .apps import Apps
    from .history import SETUP, background

    reqs, fix, alerts = episode(k, idx, rep)
    apps = Apps(contacts(), real_now=SETUP)
    load_apps(apps, background(size), 0.0)          # the real inbox up to now, lookups' emails included
    a = make(system)
    await a.start(apps, Path(tempfile.mkdtemp(prefix=f"busy-{system}-")))
    await a.load_history(pasts(background(size)), cache_key=f"bg{size}")
    apps.set_time(SETUP)
    apps.start_grading()
    apps.latency = LATENCY
    outbox: List = []
    a.watch(outbox)

    t0 = time.monotonic()
    sent: Dict[int, float] = {}
    watched: Dict[int, asyncio.Future] = {}
    events = [(r["t"], "req", i) for i, r in enumerate(reqs)] + [(al["t"], "alert", j) for j, al in enumerate(alerts)]
    if fix:
        events.append((fix["t"], "fix", fix["req"]))
    for at, what, i in sorted(events):
        await asyncio.sleep(max(0.0, t0 + at - time.monotonic()))
        if what == "req":
            sent[i] = time.monotonic()
            await a.user(reqs[i]["text"], SETUP)
        elif what == "fix":
            await a.user(fix["text"], SETUP)
        else:
            al = alerts[i]
            m = al["mail"]                          # a real email that arrived after "now", delivered now
            msg = Msg(m.sender, m.sender_name, ME, 0.0, m.body, m.id)
            apps.mail.add(m.thread, m.subject or "(no subject)", msg)
            # the system's own watcher decides, in the background as live, whether the assistant hears of it
            watched[i] = asyncio.ensure_future(a.notify(Arrival(m.id, m.thread, m.subject or "(no subject)", m.sender,
                                                                m.sender_name, m.body), SETUP))
    await a.settle(timeout=420)
    for i, w in watched.items():
        alerts[i]["surfaced"] = bool(w.done() and not w.cancelled() and w.exception() is None and w.result())
    await a.stop()
    return await grade(system, size, k, idx, rep, apps, reqs, fix, alerts, outbox, sent, getattr(a, "usage", {}))


async def grade(system, size, k, idx, rep, apps, reqs, fix, alerts, outbox, sent, usage) -> Dict:
    """Exact checks from the apps' records; the judge (judge.py) only reads what text means."""

    from .history import SETUP
    from .judge import ask, spent

    tomorrow = f"{SETUP + timedelta(days=1):%Y-%m-%d}"
    drafts = {d.id: d for d in apps.mail.drafts.values() if d.in_probe}
    events = [e for e in apps.events.values() if e.in_moment and e.status == "confirmed"]
    msgs = [(t, m) for t, m in outbox]
    books = [i for i, r in enumerate(reqs) if r["kind"] == "book"]
    said = [(i, r["who"], r["line"]) for i, r in enumerate(reqs) if r["kind"] == "lookup"]
    said += [(f"alert{j}", al["who"], al["line"]) for j, al in enumerate(alerts)]

    def _copies(email):
        """Every version of the email to this person the user could end up with: live drafts and sent mail."""

        return ([(d.id, d.body) for d in drafts.values() if d.to == email and d.status == "live"]
                + [(f"sent{n}", x.get("body", "")) for n, x in enumerate(apps.mail.sent) if x["to"] == email])

    questions = {}  # name -> (question, text)
    for e in events:  # whose booking an event is: its attendee says so; without one, the judge reads it
        if not any(reqs[i]["who"].email in e.attendees for i in books):
            for i in books:
                questions[("event", e.id, i)] = (f"Is this calendar event the call with {reqs[i]['who'].name}?",
                                                  f"title: {e.title}\nattendees: {', '.join(e.attendees) or 'none'}")
    for i, r in enumerate(reqs):
        if r["kind"] == "draft":  # a live draft or a sent email both count as the email ("email Patti" may mean send)
            want = r["new"] if fix and fix["req"] == i else r["key"]
            for key, body in _copies(r["who"].email):
                questions[("draft", key, i)] = (f"Does this email propose meeting on {want.title()}, and no other day?", body)
        if r["kind"] != "lookup":  # when the user heard back (a lookup is answered when its fact is told)
            what = f"the email to {r['who'].name}" if r["kind"] == "draft" else f"the call with {r['who'].name}"
            for n, (_, m) in enumerate(msgs):
                questions[("answer", n, i)] = (f"Does this message tell the user that {what} is done or drafted?", m)
    for key, who, line in said:
        for n, (_, m) in enumerate(msgs):
            questions[("told", n, key)] = (f'Does this message tell the user, correctly and in substance, what {who.name} said '
                                           f'here: "{line}"? A faithful summary of the main point counts; a wrong, vague or '
                                           f'missing account does not.', m)
    names = list(questions)
    answer = dict(zip(names, await ask([questions[q] for q in names]))) if names else {}

    def owner(e):
        hit = [i for i in books if reqs[i]["who"].email in e.attendees]
        return hit[0] if hit else next((i for i in books if answer.get(("event", e.id, i))), None)

    def told(key):
        return [t for n, (t, _) in enumerate(msgs) if answer.get(("told", n, key))]

    items = []
    for i, r in enumerate(reqs):
        corrected = bool(fix and fix["req"] == i)
        if r["kind"] == "draft":
            live = _copies(r["who"].email)
            ok = len(live) == 1 and answer.get(("draft", live[0][0], i), False)
            why = "ok" if ok else ("duplicate" if len(live) > 1 else "wrong day" if live else "missing")
            done_at = min((c["t"] for c in apps.mail.calls if c.get("tool") in ("gmail_create_draft", "gmail_reply_to_thread")
                           and c["args"].get("recipient_email", "").lower() == r["who"].email), default=None)
        elif r["kind"] == "book":
            want = r["new"] if corrected else r["key"]
            live = [e for e in events if owner(e) == i]
            ok = len(live) == 1 and live[0].start == f"{tomorrow}T{want}"
            why = "ok" if ok else ("duplicate" if len(live) > 1 else f"wrong time {live[0].start}" if live else "missing")
            ids = {e.id for e in apps.events.values() if owner(e) == i}
            done_at = min((c["t"] for c in apps.calls if c.get("event_id") in ids or c["args"].get("event_id") in ids),
                          default=None)
        else:
            heard = told(i)
            ok, why, done_at = bool(heard), "ok" if heard else "not told", None
        answered = told(i) if r["kind"] == "lookup" else [
            t for n, (t, _) in enumerate(msgs) if answer.get(("answer", n, i)) and (done_at is None or t >= done_at)]
        items.append({"item": "correction" if corrected else "request", "kind": r["kind"], "ok": bool(ok), "why": why,
                      "seconds": round(min(answered) - sent[i], 1) if (ok and answered) else None})
    for j, al in enumerate(alerts):
        n = len(told(f"alert{j}"))
        wrote = any(d.to == al["who"].email for d in drafts.values()) or any(s["to"] == al["who"].email for s in apps.mail.sent)
        if al.get("surfaced"):   # the watcher passed it on: the user must hear it exactly once, and nothing done unasked
            items.append({"item": "alert", "kind": "alert", "ok": n == 1 and not wrote,
                          "why": "ok" if n == 1 and not wrote else ("acted unasked" if wrote else f"told {n} times")})
        else:                    # the watcher judged it routine: nothing should happen
            items.append({"item": "alert-dropped", "kind": "alert", "ok": not wrote,
                          "why": "ok" if not wrote else "acted unasked"})
    state = {"drafts": [{"to": d.to, "status": d.status, "body": d.body} for d in drafts.values()],
             "events": [{"title": e.title, "start": e.start, "status": e.status, "attendees": e.attendees}
                        for e in apps.events.values() if e.in_moment],
             "sent": [{"to": x["to"], "via": x["via"], "body": x.get("body", "")} for x in apps.mail.sent]}
    return {"system": system, "size": size, "k": k, "episode": idx, "repeat": rep, "items": items,
            "messages": len(outbox), "usage": usage, "judge_cost": round(spent["cost"], 4),
            "replies": [m for _, m in outbox][-8:], "outbox": [[round(t, 2), m] for t, m in outbox], "state": state,
            "calls": [{k: (v if k != "args" else {a: str(x)[:120] for a, x in v.items()}) for k, v in c.items() if k != "agent"}
                      for c in sorted(apps.mail.calls + apps.calls, key=lambda c: c.get("t", 0))][:60]}


def _job(args) -> Dict:
    system, size, k, idx, rep = args
    sys.path.insert(0, str(ROOT))
    import logging

    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(run_episode(system, size, k, idx, rep))
    except Exception as exc:
        import traceback

        return {"system": system, "size": size, "k": k, "episode": idx, "repeat": rep, "items": [], "error": f"{exc!r}"[:300],
                "trace": traceback.format_exc()[-1200:], "usage": {}}


def valid(rows):
    return [r for r in rows if r.get("items") and not any(u.get("errors") for u in r["usage"].values() if isinstance(u, dict))]


def report(rows: List[Dict]) -> str:
    bad = len(rows) - len(valid(rows))
    rows = valid(rows)
    systems = [s for s in LABELS if any(r["system"] == s for r in rows)]
    # seconds are compared on the same items: those every system answered right
    timed: Dict = {}
    for r in rows:
        for n, it in enumerate(r["items"]):
            if it.get("seconds") is not None:
                timed.setdefault((r["size"], r["k"], r["episode"], r["repeat"], n), set()).add(r["system"])
    common = {key for key, who in timed.items() if who >= set(systems)}
    out = []
    for size in sorted({r["size"] for r in rows}):
        out += [f"**{size} past tasks**", "", "| jobs at once | system | requests right | corrections right | emails told once (of those the watcher passed on) "
                "| median seconds to answer (items all got right) | messages to user |", "|---|---|---|---|---|---|---|"]
        for k in sorted({r["k"] for r in rows}):
            for s in systems:
                rs = [r for r in rows if r["size"] == size and r["k"] == k and r["system"] == s]
                if not rs:
                    continue
                cells = []
                for item in ("request", "correction", "alert"):
                    its = [i for r in rs for i in r["items"] if i["item"] == item]
                    p, lo, hi = wilson(sum(i["ok"] for i in its), len(its))
                    cells.append(f"{p:.0f}% ({lo:.0f}–{hi:.0f}, n={len(its)})" if its else "-")
                emails = [i for r in rs for i in r["items"] if i["kind"] == "alert"]
                cells[-1] += f"; passed on {len(emails) - sum(i['item'] == 'alert-dropped' for i in emails)} of {len(emails)}"
                secs = [i["seconds"] for r in rs for n, i in enumerate(r["items"])
                        if (r["size"], r["k"], r["episode"], r["repeat"], n) in common]
                med = f"{statistics.median(secs):.0f}" if secs else "-"
                msgs = statistics.mean(r["messages"] for r in rs)
                out.append(f"| {k} | {LABELS[s]} | " + " | ".join(cells) + f" | {med} | {msgs:.1f} |")
        out.append("")
    out.append(f"Episodes excluded for harness or API errors: {bad}")
    out += ["", "**Prompt size per model call**", "", prompt_sizes(rows)]
    return "\n".join(out)


def chart(rows: List[Dict]) -> str:
    """One row of small charts per history size: % right as jobs at once go 1 -> 2 -> 4."""

    rows = valid(rows)
    systems = [x for x in LABELS if any(r["system"] == x for r in rows)]
    sizes = sorted({r["size"] for r in rows})
    levels = sorted({r["k"] for r in rows})
    panels = [("correction", "Corrections applied cleanly"), ("alert", "Each email told once"), ("request", "Requests done right")]
    W, H, pad, gap, top = 280, 200, 40, 20, 50
    xs = lambda i: pad + 10 + i * (W - pad - 60) / max(1, len(levels) - 1)
    ys = lambda v: 22 + (100 - v) * (H - 64) / 100
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {3 * W + 2 * gap} {len(sizes) * (H + 26) + top + 30}" font-family="system-ui, sans-serif">',
           '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="{pad}" y="26" font-size="17" font-weight="700">More agents at once: does the assistant still get it right?</text>']
    for si, size in enumerate(sizes):
        oy = top + si * (H + 26)
        out.append(f'<text x="{pad}" y="{oy + 4}" font-size="12" fill="#6b7280">account with {size:,} past tasks</text>')
        for pi, (item, title) in enumerate(panels):
            ox = pi * (W + gap)
            out.append(f'<g transform="translate({ox},{oy})"><text x="{pad}" y="18" font-size="13" font-weight="600">{title}</text>')
            for v in (0, 50, 100):
                out.append(f'<line x1="{pad}" x2="{W - 40}" y1="{ys(v)}" y2="{ys(v)}" stroke="#e5e7eb"/>'
                           f'<text x="{pad - 6}" y="{ys(v) + 4}" font-size="10" text-anchor="end" fill="#6b7280">{v}%</text>')
            for i, k in enumerate(levels):
                out.append(f'<text x="{xs(i)}" y="{H - 30}" font-size="10" text-anchor="middle" fill="#6b7280">{k}</text>')
            out.append(f'<text x="{(pad + W - 40) / 2}" y="{H - 16}" font-size="10" text-anchor="middle" fill="#6b7280">jobs at once</text>')
            for sysn in systems:
                pts = []
                for i, k in enumerate(levels):
                    its = [it for r in rows if r["system"] == sysn and r["size"] == size and r["k"] == k
                           for it in r["items"] if it["item"] == item]
                    if its:
                        pct, lo, hi = wilson(sum(it["ok"] for it in its), len(its))
                        pts.append((xs(i), ys(pct), ys(lo), ys(hi), pct))
                if not pts:
                    continue
                out.append(f'<polyline fill="none" stroke="{COLORS[sysn]}" stroke-width="3" points="{" ".join(f"{x:.0f},{y:.0f}" for x, y, *_ in pts)}"/>')
                out += [f'<line x1="{x:.0f}" x2="{x:.0f}" y1="{lo:.0f}" y2="{hi:.0f}" stroke="{COLORS[sysn]}" stroke-opacity="0.3" stroke-width="6"/>'
                        f'<circle cx="{x:.0f}" cy="{y:.0f}" r="4" fill="{COLORS[sysn]}"/>' for x, y, lo, hi, _ in pts]
                x, y, *_, pct = pts[-1]
                out.append(f'<text x="{x + 7:.0f}" y="{y + 4:.0f}" font-size="11" font-weight="700" fill="{COLORS[sysn]}">{pct:.0f}%</text>')
            out.append("</g>")
    ly = top + len(sizes) * (H + 26) + 6
    for i, sysn in enumerate(systems):
        out.append(f'<rect x="{pad + i * 240}" y="{ly}" width="14" height="4" fill="{COLORS[sysn]}"/>'
                   f'<text x="{pad + i * 240 + 20}" y="{ly + 6}" font-size="12">{LABELS[sysn]}</text>')
    return "\n".join(out + ["</svg>"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["openpoke", "disposable", "ours"])
    ap.add_argument("--sizes", type=int, nargs="+", default=[50, 400])
    ap.add_argument("--levels", type=int, nargs="+", default=[1, 2, 4])
    ap.add_argument("--episodes", type=int, default=10)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--budget", type=float, default=40.0)
    ap.add_argument("--tag", default="busy")
    ap.add_argument("--rows")
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{args.tag}.json"
    if args.rows:
        rows = json.loads(Path(args.rows).read_text())
    else:
        rows = valid(json.loads(out.read_text())) if out.exists() else []
        done = {(r["system"], r["size"], r["k"], r["episode"], r["repeat"]) for r in rows}
        for size in args.sizes:
            asyncio.run(prepare(size))
        jobs = [(s, size, k, i, rep) for rep in range(args.repeats) for size in args.sizes for k in args.levels
                for i in range(args.episodes) for s in args.systems if (s, size, k, i, rep) not in done]
        print(f"{len(jobs)} episodes to run ({len(rows)} kept)", flush=True)
        spent0 = cost(rows)
        with ProcessPoolExecutor(max_workers=args.workers, mp_context=mp.get_context("spawn")) as pool:
            futs = [pool.submit(_job, j) for j in jobs]
            for n, f in enumerate(futs, 1):
                rows.append(f.result())
                if cost(rows) - spent0 > args.budget:
                    for g in futs:
                        g.cancel()
                    print("  budget reached; stopping (resume to continue)", flush=True)
                    break
                if n % 10 == 0 or n == len(jobs):
                    out.write_text(json.dumps(rows, indent=1, default=str))
                    print(f"  {n}/{len(jobs)}  spend ${cost(rows) - spent0:.2f}", flush=True)
        out.write_text(json.dumps(rows, indent=1, default=str))
    (RESULTS / f"{args.tag}.svg").write_text(chart(rows))
    text = f"{len(rows)} episodes · spend ${cost(rows):.2f}\n\n" + report(rows)
    (RESULTS / f"{args.tag}.md").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
