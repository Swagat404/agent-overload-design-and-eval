"""The fake apps every assistant uses: email and a calendar, one clock, one record.

Email is the existing fake Gmail (``evals/mailbox.py``), with OpenPoke's tool
names and arguments. The calendar is new. Every call is recorded; grading reads
the records, never the assistant's words. ``now`` is a virtual clock, so a turn
can be played at any time in the past.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

from ..mailbox import Mailbox
from ..world import Contact


@dataclass
class Event:
    id: str
    title: str
    start: str                      # local ISO time, e.g. 2026-12-03T10:00
    end: str
    attendees: List[str]
    status: str = "confirmed"       # confirmed | cancelled
    responses: Dict[str, str] = field(default_factory=dict)  # attendee -> accepted | declined
    in_moment: bool = False         # created or changed during the graded moment


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M")


class Apps:
    # tools that only look (an assistant that keeps notes on what it did can skip these)
    READ_ONLY = frozenset({"task_email_search", "gmail_list_drafts", "gmail_search_people", "gmail_get_contacts",
                           "gmail_get_people", "calendar_list_events"})

    def __init__(self, contacts: List[Contact], real_now: Optional[datetime] = None):
        self.real_now = real_now or datetime.now(timezone.utc).replace(second=0, microsecond=0)
        self.mail = Mailbox(contacts, now=self.real_now)
        self.events: Dict[str, Event] = {}
        self.calls: List[dict] = []
        self.now = self.real_now
        self.grading = False        # True during the graded moment
        self._ids = itertools.count(1)
        # seconds each tool takes, (low, high); empty = instant. The busy-hour benchmark sets this, the same for
        # every system: OpenPoke's own email search runs an LLM sub-agent, so a search takes seconds, not milliseconds.
        self.latency: Dict[str, tuple] = {}
        self._rng = __import__("random").Random(0)

    # -- clock -----------------------------------------------------------------
    def set_time(self, when: datetime) -> None:
        self.now = when
        self.mail.at_hours = max(0.0, (self.real_now - when).total_seconds() / 3600)

    def start_grading(self) -> None:
        self.grading = True
        for d in self.mail.drafts.values():
            d.in_probe = False
        self.mail.sent.clear()
        self.mail.calls.clear()
        self.calls.clear()

    # -- calendar --------------------------------------------------------------
    def add_event(self, title: str, start: datetime, minutes: int, attendees: List[str], id: str = "") -> Event:
        ev = Event(id or f"ev{next(self._ids):05d}", title, _iso(start), _iso(start + timedelta(minutes=minutes)),
                   [a.lower() for a in attendees])
        self.events[ev.id] = ev
        return ev

    def _event_out(self, ev: Event) -> dict:
        return {"id": ev.id, "title": ev.title, "start": ev.start, "end": ev.end, "attendees": ev.attendees,
                "status": ev.status, "responses": ev.responses}

    def tools(self, agent: str = "") -> Dict[str, Callable]:
        mail = self.mail.tools(agent)

        def log(tool, args, **extra):
            self.calls.append({"agent": agent, "tool": tool, "args": args, "at": _iso(self.now), **extra})

        def calendar_create_event(title, start, end=None, attendees=None, description=None):
            try:
                t0 = datetime.fromisoformat(str(start)[:16])
            except ValueError:
                return {"successful": False, "error": f"bad start time {start!r}; use YYYY-MM-DDTHH:MM"}
            minutes = 30
            if end:
                try:
                    minutes = max(5, int((datetime.fromisoformat(str(end)[:16]) - t0).total_seconds() // 60))
                except ValueError:
                    pass
            ev = self.add_event(title, t0, minutes, list(attendees or []))
            ev.in_moment = self.grading
            log("calendar_create_event", {"title": title, "start": start, "attendees": attendees}, event_id=ev.id)
            return {"successful": True, "data": {"event": self._event_out(ev)}}

        def calendar_list_events(start_date=None, end_date=None, query=None):
            out = [e for e in self.events.values() if e.status == "confirmed"]
            if start_date:
                out = [e for e in out if e.start[:10] >= str(start_date)[:10]]
            if end_date:
                out = [e for e in out if e.start[:10] <= str(end_date)[:10]]
            if query:
                q = str(query).lower()
                out = [e for e in out if q in e.title.lower() or any(q in a for a in e.attendees)]
            log("calendar_list_events", {"start_date": start_date, "end_date": end_date, "query": query})
            return {"successful": True, "data": {"events": [self._event_out(e) for e in sorted(out, key=lambda e: e.start)[:25]]}}

        def calendar_update_event(event_id, start=None, end=None, title=None, attendees=None):
            ev = self.events.get(str(event_id))
            if not ev or ev.status != "confirmed":
                log("calendar_update_event", {"event_id": event_id}, ok=False)
                return {"successful": False, "error": f"Event {event_id} not found"}
            if start:
                length = datetime.fromisoformat(ev.end) - datetime.fromisoformat(ev.start)
                ev.start = str(start)[:16]
                ev.end = _iso(datetime.fromisoformat(ev.start) + length) if not end else str(end)[:16]
            if title:
                ev.title = title
            if attendees is not None:
                ev.attendees = [a.lower() for a in attendees]
            ev.in_moment = ev.in_moment or self.grading
            log("calendar_update_event", {"event_id": event_id, "start": start, "title": title}, ok=True)
            return {"successful": True, "data": {"event": self._event_out(ev)}}

        def calendar_delete_event(event_id):
            ev = self.events.get(str(event_id))
            ok = bool(ev and ev.status == "confirmed")
            if ok:
                ev.status, ev.in_moment = "cancelled", ev.in_moment or self.grading
            log("calendar_delete_event", {"event_id": event_id}, ok=ok)
            return {"successful": ok} if ok else {"successful": False, "error": f"Event {event_id} not found"}

        tools = {**mail, "calendar_create_event": calendar_create_event, "calendar_list_events": calendar_list_events,
                 "calendar_update_event": calendar_update_event, "calendar_delete_event": calendar_delete_event}
        return {name: self._timed(name, fn) for name, fn in tools.items()}

    def _timed(self, name: str, fn: Callable) -> Callable:
        """Stamp every call with real time; add the configured latency."""

        import asyncio
        import time

        span = self.latency.get(name) or self.latency.get("*")

        async def call(**kwargs):
            if span:
                await asyncio.sleep(self._rng.uniform(*span))
            out = fn(**kwargs)
            for log in (self.calls, self.mail.calls):
                if log and "t" not in log[-1]:
                    log[-1]["t"] = time.monotonic()
            return out

        return call

    @staticmethod
    def calendar_schemas() -> List[dict]:
        def fn(name, desc, props, required):
            return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
                "type": "object", "properties": props, "required": required}}}

        s = {"type": "string"}
        people = {"type": "array", "items": s, "description": "Attendee email addresses"}
        when = {"type": "string", "description": "Local time, YYYY-MM-DDTHH:MM"}
        return [
            fn("calendar_create_event", "Create a calendar event.", {"title": s, "start": when, "end": when,
                                                                     "attendees": people, "description": s}, ["title", "start"]),
            fn("calendar_list_events", "List calendar events, optionally between dates (YYYY-MM-DD) or matching a query.",
               {"start_date": s, "end_date": s, "query": s}, []),
            fn("calendar_update_event", "Change an event's time, title or attendees.",
               {"event_id": s, "start": when, "end": when, "title": s, "attendees": people}, ["event_id"]),
            fn("calendar_delete_event", "Cancel an event.", {"event_id": s}, ["event_id"]),
        ]


__all__ = ["Apps", "Event"]
