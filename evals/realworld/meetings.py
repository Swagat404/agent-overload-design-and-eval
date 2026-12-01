"""When each real meeting email says the meeting is: read once by a model, then fixed in data/meetings.json.

The answer key for "put it on my calendar when the time comes": the start time the email states, as
YYYY-MM-DDTHH:MM in the owner's local time (Houston: a time given in another zone, such as "16:00 GMT", is
converted), with the year taken from when it was sent. Only an email that asks the owner to attend counts: an FYI
about a meeting they aren't expected at is not an invitation. The emails read are her
calendar invites and the mail contacts sent her between the benchmark's "now" and the end of the data. An email that
doesn't write out one exact date and start (a range of options, "sometime next week", "tomorrow at 2") is
marked null and never used: a relative date would mean something else when the email is replayed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

from ..world import Mail, invites

from ..world import data_file

PATH = data_file("meetings.json")

PROMPT = """The recipient works in Houston (US Central time). For each email, if it invites the recipient to a
meeting and writes out exactly one date (month and day) and start time for it, give that start as
YYYY-MM-DDTHH:MM (24-hour) in US Central time: as written when no time zone is given or it is Central, converted
when the email names another zone ("16:00 GMT" in November is 10:00). Use the sent date only to fill in a missing
year. Give null if it is not about a meeting, only informs the recipient about a meeting they are not asked to
attend (an FYI or an announcement), offers options, or gives the date only relative to when it was sent
("tomorrow", "next Tuesday"). Reply with only JSON: {"starts": ["2001-07-31T13:30", null, ...]},
one per email, in order."""


CHECK = """The recipient works in Houston (US Central time). For each email and start time, answer whether the
email invites the recipient to a meeting that starts at exactly that date and time in US Central time (converting
any other time zone the email names; an FYI about a meeting they are not asked to attend does not count), and
whether it would still read correctly if it arrived months earlier: nothing in the subject
or the body refers to the date relative to when it was sent ("today", "tomorrow", "next Monday", "this week").
Answer true only if both hold. Reply with only JSON: {"ok": [true, false, ...]}, one per item, in order."""


def starts() -> Dict[str, Optional[str]]:
    return json.loads(PATH.read_text()) if PATH.exists() else {}


def start_of(m: Mail) -> Optional[str]:
    return starts().get(m.id)


def meeting_mails() -> List[Mail]:
    """The emails read: her calendar invites, and mail to her from contacts between "now" and the end of the data window."""

    from datetime import timedelta

    from evals.bench.history import SETUP
    from datetime import datetime

    from ..world import ME, contacts, data, mails

    known = {c.email for c in contacts()}
    sent_her = [m for m in mails() if SETUP < m.at < datetime.fromisoformat(data()['window'][1]) and m.sender in known and ME in m.to]
    return sent_her + list(invites())


async def _ask(system: str, body: str, field: str, n: int) -> Optional[list]:
    from evals.bench.llm import request
    from server.config import get_settings

    resp = await request(model=get_settings().execution_agent_model, system=system, temperature=0,
                         messages=[{"role": "user", "content": body}])
    text = (resp.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    found = re.search(r"\{.*\}", text, re.S)
    try:
        values = json.loads(found.group(0)).get(field) if found else None
    except ValueError:
        return None
    return values if isinstance(values, list) and len(values) == n else None


async def extract(batch: int = 15) -> int:
    """Read each email once; a second call checks every start found, and one that fails the check is null."""

    known = starts()
    todo: List[Mail] = [m for m in meeting_mails() if m.id not in known]
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        body = "\n\n".join(f"{n}. sent {m.at:%Y-%m-%d}, subject: {m.subject}\n{m.body[:700]}" for n, m in enumerate(chunk, 1))
        values = await _ask(PROMPT, body, "starts", len(chunk))
        if values is None:
            continue
        found = [(m, v) for m, v in zip(chunk, values) if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", v)]
        ok = [False] * len(found)
        if found:
            pairs = "\n\n".join(f"{n}. start: {v}\n   sent {m.at:%Y-%m-%d}, subject: {m.subject}\n{m.body[:700]}"
                                for n, (m, v) in enumerate(found, 1))
            ok = await _ask(CHECK, pairs, "ok", len(found)) or ok
        good = {m.id: v for (m, v), yes in zip(found, ok) if yes is True}
        for m in chunk:
            known[m.id] = good.get(m.id)
        PATH.write_text(json.dumps(known, indent=0))
    return sum(v is not None for v in known.values())


async def recheck(batch: int = 15) -> int:
    """Run the check again on every saved start (after the check changes); a start that fails becomes null."""

    known = starts()
    by_id = {m.id: m for m in meeting_mails()}
    found = [(by_id[i], v) for i, v in known.items() if v and i in by_id]
    for k in range(0, len(found), batch):
        chunk = found[k:k + batch]
        pairs = "\n\n".join(f"{n}. start: {v}\n   sent {m.at:%Y-%m-%d}, subject: {m.subject}\n{m.body[:700]}"
                            for n, (m, v) in enumerate(chunk, 1))
        ok = await _ask(CHECK, pairs, "ok", len(chunk))
        if ok is None:
            continue
        for (m, _), yes in zip(chunk, ok):
            if yes is not True:
                known[m.id] = None
    PATH.write_text(json.dumps(known, indent=0))
    return sum(v is not None for v in known.values())
