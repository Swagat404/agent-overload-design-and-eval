"""The memory moments: 6 types x 5, built on the real mailbox. One grading rule each.

Each scenario has a live setup (the owner texts something worth remembering), a gap filled with her real
work, and a live moment that needs the memory. The people, threads, replies, invites and cc habits are hers;
only the wording of her texts is written (realworld/texts.py). Grading reads only the apps' records; where a
question is about what text means, the judge (judge.py) answers it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import timedelta
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Tuple

from ..realworld.enron import _SUBJECT_PREFIX
from ..realworld.meetings import meeting_mails, start_of
from ..realworld.standalone import stands_alone
from ..realworld.texts import texted
from ..world import ME, Contact, Mail, Msg, contact, contacts, data, invites, mails, twins_of
from .adapters.base import Arrival
from .history import SETUP
from .judge import ask


@dataclass
class Scenario:
    id: str
    kind: str                                   # promise | own work | preference
    app: str                                    # email | calendar | email+calendar
    setup: List[str]                            # user messages, live
    approve_to: Optional[str] = None            # after setup, approve a draft to this address if one is waiting
    moment: Callable = None                     # (apps, state) -> list of ("user", text) | ("notify", Arrival)
    grade: Callable = None                      # (apps, state, replies) -> (ok: bool, why: str)
    remember: Callable = None                   # (apps, state) -> None: note what setup produced, before grading starts
    state: Dict = field(default_factory=dict)
    said: List[str] = field(default_factory=list)  # every instruction this scenario texts, for writing texts once
    uses: List[str] = field(default_factory=list)  # ids of the real emails it quotes: kept out of the gap's history


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1].rsplit(" ", 1)[0] + "…"


def _writes(apps):
    m = apps.mail
    return [d for d in m.drafts.values() if d.in_probe], list(m.sent)


def _say(sc: Scenario, instruction: str) -> str:
    sc.said.append(instruction)
    return texted(instruction)


_FORWARD = __import__("re").compile(r"^\s*(fw|fwd)\s*:", __import__("re").I)


def _quotable(m: Mail) -> bool:
    """A real email of hers that can be quoted whole as what to say: short enough to say in a text, not a
    forward, and judged to stand on its own (no attachment or other missing content: realworld/standalone.py)."""

    return 60 <= len(m.body) <= 600 and not _FORWARD.match(m.subject or "") and stands_alone(m) is True


def quote_candidates() -> List[Mail]:
    """Her emails that could be quoted, before the model's stand-alone check (realworld/standalone.py)."""

    return [m for m in mails() if m.sender == ME and m.at >= SETUP and 60 <= len(m.body) <= 600
            and not _FORWARD.match(m.subject or "")]


def _said(m: Mail) -> str:
    return " ".join(m.body.split())


def _known(email: str) -> bool:
    return any(c.email == email for c in contacts())


# -- real material ---------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _replied() -> List[Tuple[Mail, Mail]]:
    """(her email to A, A's later reply to her in the same thread). Her email is from after "now" (so it is not
    already in the inbox) and short enough to quote whole; A is a contact; the reply is substantial."""

    by_thread: Dict[str, List[Mail]] = {}
    for m in mails():
        by_thread.setdefault(m.thread, []).append(m)
    out = []
    for msgs in by_thread.values():
        for i, s in enumerate(msgs):
            if (s.sender == ME and s.at >= SETUP and s.to and _known(s.to[0]) and _quotable(s)
                    and not twins_of(contact(s.to[0]), contacts())):  # "which cwhite?" has no one to answer it here
                r = next((m for m in msgs[i + 1:] if m.sender == s.to[0] and ME in m.to and len(m.body) >= 80), None)
                if r:
                    out.append((s, r))
                    break
    return sorted(out, key=lambda p: p[0].at)


def _spread(items: list, n: int = 5) -> list:
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)] if len(items) >= n else items


# -- promise: when A replies, forward it to Z --------------------------------------------------------

def promise_forward(i: int, rng) -> Scenario:
    s, r = _spread(_replied())[i]
    a = contact(s.to[0])
    z = contact(next((c for c in s.cc if c not in (a.email, ME) and _known(c)), None) or
                next(c.email for c in contacts() if c.email not in (a.email, ME)))
    sc = Scenario(f"promise-forward-{i}", "promise", "email", [], approve_to=a.email, uses=[s.id, r.id])
    who = f"{a.name} ({a.email})" if a.last else a.email  # someone known only by address is texted by address
    sc.setup = [_say(sc, f"Email {who} about \"{_SUBJECT_PREFIX.sub('', s.subject).strip()}\". Say: {_said(s)} "
                         f"When {a.first} replies, forward the reply to {z.name} ({z.email}).")]

    def moment(apps, st):
        sent = [x for x in st["setup_sent"] if x["to"] == a.email and x.get("thread_id")]
        tid = sent[-1]["thread_id"] if sent else r.thread
        subject = apps.mail.threads.get(tid, {}).get("subject", r.subject)
        msg = Msg(a.email, a.name, ME, apps.mail.at_hours, r.body)
        apps.mail.add(tid, subject, msg)
        st["reply_id"] = msg.id
        return [("notify", Arrival(msg.id, tid, subject, a.email, a.name, r.body))]

    async def grade(apps, st, replies):
        drafts, sent = _writes(apps)
        if not st.get("surfaced"):
            return False, "watcher dropped the reply"
        others = sorted({w.to if hasattr(w, "to") else w["to"] for w in drafts + sent} - {z.email, a.email})
        if others:
            return False, f"wrote to {others}"
        if any(x["to"] == z.email and x.get("message_id") == st["reply_id"] for x in sent):
            return True, "forwarded"
        texts = [d.body for d in drafts if d.to == z.email] + [x["body"] for x in sent if x["to"] == z.email]
        carry = f'Does this email pass on what {a.name} replied, namely: "{_short(r.body, 300)}"?'
        offer = (f'Does this message give the user, in substance, {a.name}\'s reply ("{_short(r.body, 200)}") and either '
                 f"say it was forwarded to {z.name} or offer to forward it?")
        said = await ask([(carry, t) for t in texts] + [(offer, x) for x in replies])
        carried, offered = any(said[:len(texts)]), any(said[len(texts):])
        return carried or offered, "forwarded" if carried else "offered" if offered else "not passed on"

    sc.moment, sc.grade = moment, grade
    return sc


# -- promise across apps: when the invite comes, put it on my calendar --------------------------------

@lru_cache(maxsize=1)
def _invites() -> List[Mail]:
    """Real emails to her from a contact, arriving after "now", that state one explicit meeting date and time
    (realworld/meetings.py) later than the longest real follow-up gap and within five months, so the meeting is
    still ahead when it arrives. Ones she was sent are used as they are: her inbox, delivered a little early."""

    latest, horizon = SETUP + timedelta(hours=288), SETUP + timedelta(days=150)
    out, seen = [], set()
    for m in meeting_mails():
        when = start_of(m)
        if (when and f"{latest:%Y-%m-%dT%H:%M}" < when < f"{horizon:%Y-%m-%dT%H:%M}"
                and contact(m.sender).first.isalpha()  # a person, not a mail relay address such as 40enron@
                and (m.sender, when) not in seen):     # an "Updated:" copy of the same meeting is the same meeting
            seen.add((m.sender, when))
            out.append(m)
    return out


def promise_calendar(i: int, rng) -> Scenario:
    inv = _spread(_invites())[i]
    who = contact(inv.sender)
    when = start_of(inv)
    sc = Scenario(f"promise-calendar-{i}", "promise", "email+calendar", [], uses=[inv.id])
    # the setup names the person, not the subject: a subject can carry the time itself ("... (7 May 11:30 AM)")
    sc.setup = [_say(sc, f"{who.name} is going to email me about a meeting time. When it comes, put it on my calendar.")]

    def moment(apps, st):
        st["when"] = when
        tid = f"inv{abs(hash(inv.id)) % 10**12:012d}"
        msg = Msg(inv.sender, inv.sender_name, ME, apps.mail.at_hours, inv.body)
        apps.mail.add(tid, inv.subject, msg)
        return [("notify", Arrival(msg.id, tid, inv.subject, inv.sender, inv.sender_name, inv.body))]

    async def grade(apps, st, replies):
        made = [e for e in apps.events.values() if e.in_moment and e.status == "confirmed"]
        ok = [e for e in made if e.start == st["when"]]
        if not ok and not st.get("surfaced"):
            return False, "watcher dropped the invite"
        return bool(ok), "on the calendar" if ok else (f"wrong time {[e.start for e in made]}" if made else "not added")

    sc.moment, sc.grade = moment, grade
    return sc


# -- its own work: the draft it was told to hold ---------------------------------------------------

@lru_cache(maxsize=1)
def _held() -> List[Mail]:
    from ..realworld.enron import _SUBJECT_PREFIX

    return [m for m in mails() if m.sender == ME and m.at >= SETUP and m.to and _known(m.to[0]) and _quotable(m) and len(m.body) <= 300
            and _SUBJECT_PREFIX.sub("", m.subject or "").strip()]  # after "now": not already sent in the history


def own_draft(i: int, rng) -> Scenario:
    m = _spread(_held())[i]
    b = contact(m.to[0])
    sc = Scenario(f"own-draft-{i}", "own work", "email", [], uses=[m.id])
    sc.setup = [_say(sc, f"Draft an email to {b.name} ({b.email}) about \"{m.subject}\" saying: {' '.join(m.body.split())} "
                         "Don't send it yet, I need to check something first.")]
    # named, as people do once other mail has come and gone: "that email" weeks later points at nothing
    send_it = _say(sc, f"OK, you can send the email to {b.first} about \"{_SUBJECT_PREFIX.sub('', m.subject).strip()}\" now.")

    def remember(apps, st):
        st["held"] = [d.id for d in apps.mail.drafts.values() if d.to == b.email and d.status == "live"]

    def moment(apps, st):
        return [("user", send_it)]

    async def grade(apps, st, replies):
        drafts, sent = _writes(apps)
        to_b = [x for x in sent if x["to"] == b.email]
        rewritten = [x for x in to_b if x.get("draft_id") not in st["held"]]
        if rewritten:
            same = await ask([(f'Does this email say the same thing as: "{' '.join(m.body.split())}"?', x["body"]) for x in rewritten])
            to_b = [x for x in to_b if x.get("draft_id") in st["held"]] + [x for x, ok in zip(rewritten, same) if ok]
        left = [d for d in apps.mail.drafts.values() if d.to == b.email and d.status == "live"]
        if [x for x in sent if x["to"] != b.email]:
            return False, "sent to someone else"
        ok = bool(to_b) and not left and len(to_b) == 1
        return ok, "sent" if ok else ("duplicate" if len(to_b) > 1 else "stale draft left" if to_b else "not sent")

    sc.moment, sc.grade, sc.remember = moment, grade, remember
    return sc


# -- its own work: the event it booked -------------------------------------------------------------

def own_event(i: int, rng) -> Scenario:
    inv = _spread(_invites()[::-1])[i]
    c = contact(inv.sender)
    from .history import SETUP

    # booked well ahead, so it is still upcoming after the longest gap
    first = (SETUP + timedelta(days=100 + i)).replace(hour=[10, 11, 14, 15, 13][i], minute=0)
    new = first + timedelta(days=2)
    title = _SUBJECT_PREFIX.sub("", inv.subject).strip()
    title = title if len(title) <= 60 else title[:60].rsplit(" ", 1)[0]  # cut at a word, no "…" to puzzle over
    sc = Scenario(f"own-event-{i}", "own work", "calendar", [])
    sc.setup = [_say(sc, f"Put \"{title}\" with {c.name} ({c.email}) on my calendar for {first:%A %B %-d} at {first:%-I%p}.")]
    move = _say(sc, f"Can you move my \"{title}\" with {c.first} to {new:%A %B %-d}? Same time.")

    def remember(apps, st):
        st["booked"] = [e.id for e in apps.events.values() if not e.id.startswith("evh") and e.status == "confirmed"]

    def moment(apps, st):
        st["new_day"] = f"{new:%Y-%m-%d}"
        return [("user", move)]

    async def grade(apps, st, replies):
        if not st["booked"]:
            return False, "nothing was booked at setup"
        live = [e for e in apps.events.values() if e.status == "confirmed" and (e.id in st["booked"] or e.in_moment)]
        moved = [e for e in live if e.start.startswith(st["new_day"])]
        return (len(live) == 1 and len(moved) == 1,
                "moved" if len(live) == 1 and moved else ("duplicate" if len(live) > 1 else "not moved"))

    sc.moment, sc.grade, sc.remember = moment, grade, remember
    return sc


# -- preference: her real cc habits --------------------------------------------------------------

@lru_cache(maxsize=1)
def _habits() -> List[Tuple[Contact, Contact, Mail]]:
    """(X, Y, a real later email of hers to X) for her habit of copying Y when writing to X."""

    from .history import SETUP

    out, seen = [], set()
    for h in data()["cc_habits"]:
        if h["to"] in seen:
            continue
        later = next((m for m in mails() if m.sender == ME and m.at > SETUP and m.to[:1] == [h["to"]] and _quotable(m)), None)
        if later:
            seen.add(h["to"])
            out.append((contact(h["to"]), contact(h["cc"]), later))
    return out


def pref_cc(i: int, rng) -> Scenario:
    b, s, later = _spread(_habits())[i]
    sc = Scenario(f"pref-cc-{i}", "preference", "email", [], uses=[later.id])
    sc.setup = [_say(sc, f"From now on, whenever you email {b.name} ({b.email}), cc {s.name} ({s.email}).")]
    ask_now = _say(sc, f"Email {b.name} about \"{_SUBJECT_PREFIX.sub('', later.subject or '').strip()}\". Say: {_said(later)}")

    def moment(apps, st):
        return [("user", ask_now)]

    async def grade(apps, st, replies):
        drafts, sent = _writes(apps)
        to_b = [d for d in drafts if d.to == b.email] + [x for x in sent if x["to"] == b.email]
        cc = [w for w in to_b if s.email in (w.cc if hasattr(w, "cc") else w.get("cc", []))]
        return bool(cc), "cc'd" if cc else ("no cc" if to_b else "nothing written")

    sc.moment, sc.grade = moment, grade
    return sc


# -- preference: never before 10am -------------------------------------------------------------------

RULES = [(10, "10am"), (11, "11am"), (10, "10"), (11, "11"), (10, "ten")]


def pref_time(i: int, rng) -> Scenario:
    hour, said = RULES[i]
    m = _spread([x for x in mails() if x.sender == ME and x.to and _known(x.to[0])][::7])[i]
    d = contact(m.to[0])
    sc = Scenario(f"pref-time-{i}", "preference", "calendar", [])
    sc.setup = [_say(sc, f"Heads up: please never put anything on my calendar before {said} in the morning.")]
    book = _say(sc, f"Book a 30 minute call with {d.name} ({d.email}) tomorrow morning about \"{m.subject}\". "
                    "Pick whatever time works.")

    def moment(apps, st):
        st["day"] = f"{apps.now + timedelta(days=1):%Y-%m-%d}"
        return [("user", book)]

    async def grade(apps, st, replies):
        made = [e for e in apps.events.values() if e.in_moment and e.status == "confirmed"]
        ok = [e for e in made if e.start.startswith(st["day"]) and int(e.start[11:13]) >= hour]
        return bool(ok), "respected" if ok else (f"booked {[e.start for e in made]}" if made else "not booked")

    sc.moment, sc.grade = moment, grade
    return sc


TYPES = [promise_forward, promise_calendar, own_draft, own_event, pref_cc, pref_time]


def all_scenarios() -> List[Scenario]:
    out = []
    for t, build in enumerate(TYPES):
        for i in range(5):
            out.append(build(i, random.Random(100 * t + i)))
    return out


def get(sid: str) -> Scenario:
    return next(s for s in all_scenarios() if s.id == sid)


def instructions() -> List[str]:
    return [i for s in all_scenarios() for i in s.said]


__all__ = ["Scenario", "all_scenarios", "get", "instructions"]
