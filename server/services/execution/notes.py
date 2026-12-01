"""Memory keyed by id.

OpenPoke keeps memory inside agents, so every request first asks: which of my
agents knows about this? With hundreds of agents that is a guess, and the
guess is what "agent overload" is.

Here memory is keyed by the ids tools already hand out (an email thread, a
draft, a calendar event, an order, a person's address), exactly as the tool
gave them:

    18c2f0a9d3b4e5f6    r-42    ev_9k2    alice.chen@acme.com

Two rules, both mechanical (see ``entities.py`` for how ids are read):

* **write**: when a job finishes, code adds one line to the ids it acted on
  and the addresses it was asked about.
* **read**: any id a job meets in structured tool data comes with its note,
  and a job can't act on an id before it has seen that id's note.

Nothing is guessed from prose: from free text (a job's instructions) only
email addresses and job ids are read, because both have an exact format.
Reading is a dictionary lookup on the id, so it doesn't get harder with more
history, and it can't return another thing's memory: two Alices have two
addresses and so two notes. A note keeps every line; it grows only with work
done on that one thing.
"""

from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_JOB = re.compile(r"\bJ-[0-9a-f]{10}\b", re.I)  # our own job ids (see dispatcher.new_key); a job's full report is kept under its id


def note_line(day: str, request: str, did: List[str], reported: str) -> str:
    """One line per job: what the user asked (in full), what we did, what we reported."""

    request = " ".join((request or "").split())
    reported = " ".join((reported or "").split())
    if len(reported) > 240:
        reported = reported[:239].rstrip() + "…"
    return f"{day} asked: {request} | did: {', '.join(did) or 'nothing changed'} | reported: {reported}"


def named_in(text: str) -> List[str]:
    """The ids free text names exactly: email addresses and job ids. Nothing else is read out of prose."""

    found = [e.lower().rstrip(".") for e in _EMAIL.findall(text or "")]
    found += [j.lower() for j in _JOB.findall(text or "")]
    return list(dict.fromkeys(found))


class NoteStore:
    """Notes in memory, persisted as an append-only log: one JSON line per write, replayed on start."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._notes: Dict[str, dict] = {}
        self._pending: List[str] = []
        self._deferred = False
        if self.path.exists():
            for raw in self.path.read_text().splitlines():
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue  # a torn last line from a crash
                self._apply(entry["ids"], entry["line"], entry.get("title"), entry.get("labels"))

    def _apply(self, ids: Iterable[str], line: str, title: Optional[str], labels: Optional[Mapping[str, str]]) -> None:
        for ident in ids:
            note = self._notes.setdefault(ident, {"title": "", "labels": [], "lines": []})
            if title and not note["title"]:
                note["title"] = str(title)[:80]
            label = (labels or {}).get(ident)
            if label and label not in note["labels"]:
                note["labels"].append(label)
            note["lines"].append(line)

    # -- write ---------------------------------------------------------------
    def add(self, ids: Iterable[str], line: str, title: Optional[str] = None,
            labels: Optional[Mapping[str, str]] = None) -> None:
        """Append ``line`` to each id's note. ``labels`` ("thread", "draft") and ``title`` are for display only."""

        ids = list(dict.fromkeys(ids))
        if not ids:
            return
        labels = {i: l for i, l in (labels or {}).items() if i in ids and l}
        with self._lock:
            self._apply(ids, line, title, labels)
            self._pending.append(json.dumps({"ids": ids, "line": line, "title": title, "labels": labels or None}))
            self._save()

    def clear(self) -> None:
        with self._lock:
            self._notes, self._pending = {}, []
            self.path.unlink(missing_ok=True)

    # -- read ----------------------------------------------------------------
    def get(self, ident: str) -> Optional[dict]:
        return self._notes.get(ident)

    def find(self, ids: Iterable[str]) -> List[str]:
        """The ids among these that have a note. A dictionary lookup, independent of how many notes exist."""

        return [i for i in dict.fromkeys(ids) if self._notes.get(i, {}).get("lines")]

    def render(self, ids: Iterable[str]) -> str:
        blocks = []
        for ident in ids:
            note = self._notes.get(ident)
            if note and note["lines"]:
                head = ident + (f" ({', '.join(note['labels'])})" if note.get("labels") else "")
                head += f' "{note["title"]}"' if note["title"] else ""
                blocks.append(head + "\n" + "\n".join(f"  - {ln}" for ln in note["lines"]))
        return "\n".join(blocks)

    def __len__(self) -> int:
        return len(self._notes)

    @contextmanager
    def bulk(self):
        """Write once at the end (seeding many notes in tests and evals)."""

        self._deferred = True
        try:
            yield self
        finally:
            self._deferred = False
            self._save()

    def _save(self) -> None:
        if self._deferred or not self._pending:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write("\n".join(self._pending) + "\n")
        self._pending = []


_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_store: Optional[NoteStore] = None


def get_note_store() -> NoteStore:
    global _store
    if _store is None:
        _store = NoteStore(_DATA_DIR / "notes.jsonl")
    return _store


def set_note_store(store: Optional[NoteStore]) -> None:
    global _store
    _store = store


__all__ = ["NoteStore", "get_note_store", "named_in", "note_line", "set_note_store"]
