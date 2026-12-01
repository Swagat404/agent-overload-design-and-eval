"""One real person's mailbox from the Enron email corpus, as the benchmark's account.

The Enron corpus (about 500,000 emails from 150 employees, released during the federal investigation; the
CMU release at https://www.cs.cmu.edu/~enron/) is the standard set of real workplace email in research. Its
mail is what a real inbox is like: long reply chains, forwards, travel itineraries, newsletters, approvals,
half-answered questions, typos.

``parse(maildir)`` reads one employee's folders and returns their messages, de-duplicated (the same message
sits in several folders), each with only its new text (quoted history and forwarded copies are cut), and
grouped into threads by subject and participants.

    python -m evals.realworld.enron /path/to/maildir/beck-s   # prints the mailbox's shape
"""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email import message_from_binary_file, policy
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Dict, List

_QUOTE_START = re.compile(
    r"^\s*(-{2,}\s*Original Message\s*-{2,}|-{5,}\s*Forwarded by|_{5,}|From:\s|Sent:\s|"
    r".{3,80}\s+on\s+\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}|To:\s.*@)", re.I)
_SUBJECT_PREFIX = re.compile(r"^\s*((re|fw|fwd)\s*:\s*)+", re.I)


@dataclass
class Mail:
    id: str                      # Message-ID
    at: datetime
    sender: str                  # address
    sender_name: str
    to: List[str]
    cc: List[str]
    subject: str
    body: str                    # new text only
    folder: str
    thread: str = ""


@dataclass
class Thread:
    id: str
    subject: str
    mails: List[Mail] = field(default_factory=list)

    @property
    def people(self) -> List[str]:
        seen: Dict[str, None] = {}
        for m in self.mails:
            for a in [m.sender, *m.to, *m.cc]:
                seen.setdefault(a, None)
        return list(seen)


def topic(subject: str) -> str:
    return " ".join(_SUBJECT_PREFIX.sub("", subject or "").split()).lower()


def new_text(body: str) -> str:
    """The part of a message its sender wrote: everything above the first quoted or forwarded block."""

    lines = []
    for line in body.replace("\r", "").split("\n"):
        if _QUOTE_START.match(line) and lines:
            break
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def _addresses(raw: str) -> List[str]:
    return [a.lower() for _, a in getaddresses([raw or ""]) if "@" in a]


def _name(x_from: str, address: str) -> str:
    x_from = str(x_from or "")
    name = re.sub(r"\s*<.*?>", "", x_from).strip().strip('"')
    if not name or "@" in name or "/" in name:  # Lotus Notes forms like "Sally Beck/HOU/ECT@ECT"
        name = (x_from or "").split("/")[0].strip().strip('"') or address.split("@")[0].replace(".", " ").title()
    return name


def parse(maildir: Path) -> List[Mail]:
    mails: Dict[str, Mail] = {}
    for path in sorted(Path(maildir).rglob("*")):
        if not path.is_file():
            continue
        with path.open("rb") as f:
            msg = message_from_binary_file(f, policy=policy.compat32)
        try:
            at = parsedate_to_datetime(msg["Date"]).astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
        sender = (_addresses(msg["From"]) or [""])[0]
        payload = msg.get_payload(decode=True) or b""
        body = new_text(payload.decode("latin-1", errors="replace"))
        key = hashlib.sha1(f"{at.isoformat()}|{sender}|{msg['Subject']}|{body[:200]}".encode()).hexdigest()
        if key in mails or not sender:
            continue
        mails[key] = Mail(id=str(msg["Message-ID"] or key).strip("<>"), at=at, sender=sender,
                          sender_name=_name(msg["X-From"], sender), to=_addresses(msg["To"]), cc=_addresses(msg["Cc"]),
                          subject=" ".join((msg["Subject"] or "").split()), body=body,
                          folder=path.parent.relative_to(maildir).as_posix())
    return sorted(mails.values(), key=lambda m: m.at)


def threads(mails: List[Mail], owner: str = "") -> List[Thread]:
    """Group by topic, splitting a topic when its participants don't overlap (two unrelated "Meeting" threads).

    The corpus has no reply headers, so this is the only way to thread it. The mailbox owner is in every one of
    their emails, so they don't count as overlap: Jordan's and Doug's separate "Promotion" notes stay separate.
    """

    out: Dict[str, Thread] = {}
    by_topic: Dict[str, List[Thread]] = {}
    for m in mails:
        people = {m.sender, *m.to, *m.cc} - {owner}
        candidates = by_topic.setdefault(topic(m.subject) or m.id, [])
        t = next((t for t in candidates if people & set(t.people)), None)
        if t is None:
            tid = hashlib.sha1(f"{topic(m.subject)}|{m.id}".encode()).hexdigest()[:16]
            t = out[tid] = Thread(tid, _SUBJECT_PREFIX.sub("", m.subject).strip() or "(no subject)")
            candidates.append(t)
        m.thread = t.id
        t.mails.append(m)
    return list(out.values())


if __name__ == "__main__":
    import collections

    box = Path(sys.argv[1])
    mails = parse(box)
    owner = collections.Counter(m.sender for m in mails if "sent" in m.folder).most_common(1)[0][0]
    ts = threads(mails, owner)
    by_month = collections.Counter(m.at.strftime("%Y-%m") for m in mails)
    replied = [t for t in ts if any(m.sender == owner for m in t.mails)
               and any(m.sender != owner and m.at > min(x.at for x in t.mails if x.sender == owner) for m in t.mails)]
    people = collections.Counter(m.sender for m in mails if m.sender != owner)
    print(f"owner {owner}: {len(mails)} messages, {len(ts)} threads, {len(people)} senders")
    print("busiest months:", by_month.most_common(8))
    print(f"threads where the owner wrote and someone answered later: {len(replied)}")
    print("top senders:", people.most_common(8))
    print("median new-text length:", sorted(len(m.body) for m in mails)[len(mails) // 2], "chars")
