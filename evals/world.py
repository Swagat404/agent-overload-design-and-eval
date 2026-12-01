"""The benchmark's account: one real person's mailbox from the Enron email corpus.

Sally Beck ran operations at Enron. Her mail from August 2000 to May 2001 (2,531 messages, 884 of them
sent by her, 197 people she both wrote to and heard from) is the account every system works in: the
inbox, the people, the history of past requests, and the moments the tests are built on. Nothing in it is
invented except the wording of her texts to the assistant (see realworld/texts.py).

Built by ``python -m evals.realworld.build``; read from ``realworld/data/beck.json.gz``.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

import os

# Which account. "beck" (Sally Beck) is the one the benchmark was developed on; any other is a held-out account,
# never looked at while building, so a result there can't come from tuning to it. Its generated files (texts,
# meeting times, stand-alone checks) live in their own folder; Sally's stay where they always were.
MAILBOX = os.getenv("EVAL_MAILBOX", "beck")
_DATA_DIR = Path(__file__).resolve().parent / "realworld" / "data"
DATA = _DATA_DIR / f"{MAILBOX}.json.gz"


def data_file(name: str) -> Path:
    """A generated file for the current account."""

    if MAILBOX == "beck":
        return _DATA_DIR / name
    (_DATA_DIR / MAILBOX).mkdir(parents=True, exist_ok=True)
    return _DATA_DIR / MAILBOX / name


@dataclass(frozen=True)
class Contact:
    first: str
    last: str
    email: str

    @property
    def name(self) -> str:
        return f"{self.first} {self.last}".strip()


@dataclass
class Msg:
    sender: str     # email
    sender_name: str
    to: str
    hours_ago: float
    text: str
    id: str = ""


@dataclass
class Mail:
    """One real message, as stored in the data file."""

    id: str
    at: datetime
    sender: str
    sender_name: str
    to: List[str]
    cc: List[str]
    subject: str
    body: str
    thread: str


@dataclass
class Task:
    """A thread as the mailbox holds it."""

    thread_id: str
    subject: str
    messages: List[Msg] = field(default_factory=list)
    pending_draft: Optional[Dict] = None


@lru_cache(maxsize=1)
def data() -> dict:
    with gzip.open(DATA, "rt") as f:
        return json.load(f)


ME = data()["owner"]


@lru_cache(maxsize=1)
def contacts() -> List[Contact]:
    return [Contact(c["first"], c["last"], c["email"]) for c in data()["contacts"]]


def contact(email: str) -> Contact:
    found = next((c for c in contacts() if c.email == email), None)
    return found or Contact(email.split("@")[0].split(".")[0].title(), "", email)


@lru_cache(maxsize=1)
def mails() -> List[Mail]:
    return [Mail(m["id"], datetime.fromisoformat(m["at"]), m["sender"], m["sender_name"], m["to"], m["cc"],
                 m["subject"], m["body"], m["thread"]) for m in data()["mails"]]


@lru_cache(maxsize=1)
def invites() -> List[Mail]:
    return [Mail(m["id"], datetime.fromisoformat(m["at"]), m["sender"], m["sender_name"], m["to"], m["cc"],
                 m["subject"], m["body"], m["thread"]) for m in data()["invites"]]


def twins_of(c: Contact, people: List[Contact]) -> List[Contact]:
    return [o for o in people if o.first == c.first and o != c]


__all__ = ["ME", "Contact", "Mail", "Msg", "Task", "contact", "contacts", "data", "invites", "mails", "twins_of"]
