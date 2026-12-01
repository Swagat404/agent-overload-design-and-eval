"""Turn one Enron mailbox into the benchmark's account: a fixed, inspectable data file.

    python -m evals.realworld.build /path/to/maildir/beck-s      # writes data/beck.json.gz (the development account)
    python -m evals.realworld.build /path/to/maildir/shackleton-s sara.shackleton@enron.com shackleton   # held out

What goes in, all of it real:
* the owner's mail between WINDOW[0] and WINDOW[1] (new text only, at most 1,500 characters a message);
* contacts: the people the owner both wrote to and heard from (a reciprocal correspondent is a person; that
  drops newsletters, bots and mailing lists without any name or keyword rules);
* the owner's cc habits: who they copied, again and again, when writing to someone;
* meeting invites from the owner's calendar folder.
"""

from __future__ import annotations

import collections
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .enron import parse, threads

OWNER = "sally.beck@enron.com"
WINDOW = (datetime(2000, 8, 1, tzinfo=timezone.utc), datetime(2001, 6, 1, tzinfo=timezone.utc))
OUT = Path(__file__).resolve().parent / "data" / "beck.json.gz"


def _person(name: str, email: str) -> dict:
    if "<" in name or "imceanotes" in name.lower() or "@" in name:  # Lotus Notes wrappers around an address
        name = ""
    parts = [p for p in name.replace(",", " ").split() if p.isalpha() or "-" in p or "'" in p]
    if "," in name and len(parts) >= 2:  # "Wilson, Shona"
        parts = parts[1:] + parts[:1]
    if len(parts) < 2:
        local = email.split("@")[0].replace("..", ".").split(".")
        parts = [p for p in local if p.isalpha()] or [email.split("@")[0]]
    first, last = parts[0].title(), (parts[-1].title() if len(parts) > 1 else "")
    return {"first": first, "last": last, "email": email}


def build(maildir: Path) -> dict:
    all_mail = parse(maildir)
    invites = [m for m in all_mail if m.folder.startswith("calendar") and m.sender != OWNER and m.body]
    mails = [m for m in all_mail if WINDOW[0] <= m.at < WINDOW[1]]
    threads(mails, OWNER)

    wrote_to = collections.Counter(a for m in mails if m.sender == OWNER for a in m.to + m.cc)
    heard = collections.Counter(m.sender for m in mails if m.sender != OWNER)
    names = {m.sender: m.sender_name for m in mails}
    people = sorted({a for a in wrote_to if heard[a] and a != OWNER}, key=lambda a: -(wrote_to[a] + heard[a]))
    contacts = [_person(names.get(a, ""), a) for a in people]

    pairs = collections.Counter((t, c) for m in mails if m.sender == OWNER for t in m.to for c in m.cc if c != t)
    habits = [{"to": t, "cc": c, "times": n} for (t, c), n in pairs.most_common() if n >= 3 and t in people and c in people]

    keep = lambda m: {"id": m.id, "at": m.at.isoformat(), "sender": m.sender, "sender_name": m.sender_name,  # noqa: E731
                      "to": m.to, "cc": m.cc, "subject": m.subject, "body": m.body[:1500], "thread": m.thread}
    return {"source": "", "owner": OWNER,
            "window": [w.isoformat() for w in WINDOW], "contacts": contacts, "cc_habits": habits,
            "mails": [keep(m) for m in mails], "invites": [keep(m) for m in invites]}


def setup_for(name: str) -> str:
    """A held-out account's "now", by a fixed rule rather than by looking: 15:00 UTC on the first weekday after its
    420th request, so the longest history (400 past requests) fits before it and the rest of the window follows."""

    import os
    from datetime import timedelta

    os.environ["EVAL_MAILBOX"] = name
    from evals.bench.history import requests

    at = requests()[419][0] + timedelta(days=1)
    while at.weekday() >= 5:
        at += timedelta(days=1)
    return at.replace(hour=15, minute=0, second=0, microsecond=0).isoformat()


if __name__ == "__main__":
    if len(sys.argv) > 3:  # a held-out account: maildir, owner address, name
        OWNER, OUT = sys.argv[2], OUT.parent / f"{sys.argv[3]}.json.gz"
    data = build(Path(sys.argv[1]))
    data["source"] = f"Enron email corpus (CMU release, 2015-05-07), mailbox {Path(sys.argv[1]).name}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt") as f:
        json.dump(data, f)
    if len(sys.argv) > 3:
        data["setup"] = setup_for(sys.argv[3])
        with gzip.open(OUT, "wt") as f:
            json.dump(data, f)
        print("setup:", data["setup"])
    sent = sum(m["sender"] == data["owner"] for m in data["mails"])
    print(f"{OUT.name}: {len(data['mails'])} mails ({sent} sent), {len(data['contacts'])} contacts, "
          f"{len(data['cc_habits'])} cc habits, {len(data['invites'])} invites, {OUT.stat().st_size // 1024} KB")
    print("top contacts:", [f"{c['first']} {c['last']}" for c in data["contacts"][:10]])
    print("cc habits:", [(h["to"].split("@")[0], h["cc"].split("@")[0], h["times"]) for h in data["cc_habits"][:6]])
