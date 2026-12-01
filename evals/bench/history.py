"""The account's history, from the real mailbox: what the inbox holds and what the assistant did before.

* The inbox: every real message up to "now", read or not (newsletters, itineraries, long reply chains).
* The assistant's past work: each email the owner sent is a request she made ("email shona abt the q4
  accrual..."), and some emails she received are questions she asked about ("what did patti say abt the
  offsite"). Requests are worded the way she would text them (realworld/texts.py); what was sent is her
  real email. ``size`` keeps the newest N of these before the setup: 50 is about two weeks, 400 about four
  months (assuming a heavy user's pace of about 22 requests a week).
* Time is real: "now" at setup is 16 January 2001, 9:00 in Houston; gap work is the real mail that came after.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Dict, Iterable, List, Tuple

from ..realworld.texts import texted
from ..world import ME, Mail, Msg, Task, contact, data, mails
from .adapters.base import Call, PastTask

SETUP = (datetime.fromisoformat(data()["setup"]) if "setup" in data()   # a held-out account: set by its build
         else datetime(2001, 1, 16, 15, 0, tzinfo=timezone.utc))  # 9:00 in Houston: when every memory moment is set up
PER_DAY = 22 / 7
ASK_SHARE = 0.3  # of the emails people sent her, the share she asked the assistant about


@dataclass
class Routine:
    """What some stretch of time left behind: threads for the inbox, and the assistant's past work."""

    task: Task = None                # mail for the inbox (a thread's messages in this stretch)
    past: List[PastTask] = None
    event: Tuple = None              # (title, start, minutes, attendees, id) for calendar entries

    def __post_init__(self):
        self.past = self.past or []


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1].rsplit(" ", 1)[0] + "…"


def _topic(subject: str) -> str:
    from ..realworld.enron import _SUBJECT_PREFIX

    return _SUBJECT_PREFIX.sub("", subject or "").strip() or "(no subject)"


def send_instruction(m: Mail) -> str:
    to = ", ".join(f"{contact(a).name} ({a})" for a in m.to[:3])
    cc = f", cc {', '.join(contact(a).name for a in m.cc[:3])}" if m.cc else ""
    return f"Email {to}{cc} about \"{_topic(m.subject)}\". Say: {_short(m.body, 400)}"


def ask_instruction(m: Mail) -> str:
    return f"What did {contact(m.sender).name or m.sender_name} say in their email about \"{_topic(m.subject)}\"?"


@lru_cache(maxsize=1)
def requests() -> List[Tuple[datetime, str, Mail]]:
    """Every request in the mailbox's life, in time order: ("send", her email) or ("ask", an email to her)."""

    rng = random.Random(7)
    people = {a for m in mails() if m.sender == ME for a in m.to + m.cc}
    out = []
    for m in mails():
        if m.sender == ME and m.to and m.body:
            out.append((m.at - timedelta(minutes=3), "send", m))
        elif m.sender in people and m.body and rng.random() < ASK_SHARE:
            out.append((m.at + timedelta(hours=rng.uniform(0.5, 6)), "ask", m))
    return sorted(out, key=lambda r: r[0])


def _past(at: datetime, kind: str, m: Mail) -> PastTask:
    if kind == "send":
        draft = "r-" + hashlib.sha1(m.id.encode()).hexdigest()[:10]
        who = contact(m.to[0])
        create = Call("gmail_create_draft", {"recipient_email": m.to[0], "subject": m.subject, "body": m.body, "cc": m.cc},
                      {"successful": True, "data": {"id": draft, "message": {"threadId": m.thread}}})
        send = Call("gmail_execute_draft", {"draft_id": draft}, {"successful": True, "data": {"threadId": m.thread}})
        instruction = send_instruction(m)
        return PastTask(at=at, user=texted(instruction), calls=[create, send], request=instruction,
                        report=f"Sent to {who.name}: \"{m.subject}\" (thread {m.thread}, draft {draft}).",
                        reply=f"Sent to {who.first}.", title=f"Email {who.first} re {_short(m.subject, 40)}",
                        done_at=m.at)
    who = contact(m.sender)
    search = Call("task_email_search", {"search_query": f"from:{m.sender} {m.subject}"},
                  [{"id": m.id, "thread_id": m.thread, "subject": m.subject, "sender": f"{who.name} <{m.sender}>",
                    "clean_text": _short(m.body, 500)}])
    instruction = ask_instruction(m)
    summary = _short(m.body, 280)
    return PastTask(at=at, user=texted(instruction), calls=[search], request=instruction,
                    report=f"{who.name} wrote on {m.at:%b %-d}: {summary}", reply=f"{who.first} said: {summary}",
                    title=f"{who.first}'s email re {_short(m.subject, 40)}", done_at=at + timedelta(minutes=1))


def _inbox(start: datetime, end: datetime, now: datetime, skip: Iterable[str] = ()) -> List[Routine]:
    skip = set(skip)
    threads: Dict[str, Task] = {}
    for m in mails():
        if start <= m.at < end and m.id not in skip:
            t = threads.setdefault(m.thread, Task(m.thread, m.subject or "(no subject)"))
            t.messages.append(Msg(m.sender, m.sender_name, (m.to or [ME])[0], (now - m.at).total_seconds() / 3600,
                                  m.body, id=m.id))
    return [Routine(task=t) for t in threads.values()]


@lru_cache(maxsize=4)
def background(size: int) -> List[Routine]:
    """The inbox up to the setup, and the newest ``size`` requests before it. Identical for every system."""

    before = [r for r in requests() if r[0] < SETUP - timedelta(minutes=5)][-size:]
    start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    return _inbox(start, SETUP, SETUP) + [Routine(past=[_past(*r)]) for r in before]


def gap_hours(rng: random.Random, mode: str = "real") -> float:
    """Hours between setting a memory up and needing it.

    ``real``: a typical follow-up gap: log-normal, median 14h, kept between 7h and 12 days (an assumption).
    ``long``: 40 to 300 of the owner's real requests in between, so the setup has been summarized away.
    """

    if mode == "long":
        target = round(math.exp(rng.uniform(math.log(40), math.log(300))))
        after = [r[0] for r in requests() if r[0] > SETUP]
        return (after[min(target, len(after)) - 1] - SETUP).total_seconds() / 3600 + 1
    return min(288.0, max(7.0, math.exp(rng.gauss(math.log(14), 1.1))))


def gap_routines(rng: random.Random, gap_h: float, exclude: Iterable[str] = ()) -> List[Routine]:
    """The real mail and requests between the setup and the moment, relative to the moment. ``exclude``: the
    scenario's own emails (the one it asks to draft, the awaited reply), which happen live, not in the gap."""

    skip = set(exclude)
    moment = SETUP + timedelta(hours=gap_h)
    between = [r for r in requests() if SETUP < r[0] < moment - timedelta(minutes=30) and r[2].id not in skip]
    return _inbox(SETUP, moment, moment, skip) + [Routine(past=[_past(*r)]) for r in between]


def instructions(max_gap_tasks: int = 320) -> List[str]:
    """Every request the history can use, for writing their texts once (realworld/texts.py)."""

    before = [r for r in requests() if r[0] < SETUP][-400:]
    after = [r for r in requests() if r[0] >= SETUP][:max_gap_tasks]
    return [send_instruction(m) if kind == "send" else ask_instruction(m) for _, kind, m in before + after]


__all__ = ["Routine", "SETUP", "background", "gap_hours", "gap_routines", "instructions", "requests"]
