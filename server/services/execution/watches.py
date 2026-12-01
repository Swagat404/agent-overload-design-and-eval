"""Email watches: "when my landlord emails" / "when he replies", as a trigger on an incoming email.

A reminder fires at a time; a watch fires on an email. A job sets one with the exact id it already holds from
a tool: the sender's address, or the thread id of an email it sent. The inbox watcher looks each new email's
sender and thread up here (a dictionary lookup, nothing guessed). A match is passed on to the assistant with
the user's instruction, whatever the importance classifier thinks of it, and the watch closes: it fires once.

Like reminders, watches belong to the user, not to a job, so they outlive the job that set them. Persisted as
an append-only log of JSON lines, replayed on start.
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional


class WatchStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._watches: Dict[str, dict] = {}
        if self.path.exists():
            for raw in self.path.read_text().splitlines():
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue  # a torn last line from a crash
                self._watches.setdefault(entry["id"], {}).update(entry)

    def _log(self, entry: dict) -> None:
        self._watches.setdefault(entry["id"], {}).update(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(entry) + "\n")

    def add(self, instruction: str, from_email: Optional[str] = None, thread_id: Optional[str] = None) -> dict:
        on = [v.strip().lower() for v in (from_email, thread_id) if v and v.strip()]
        if not on:
            raise ValueError("give from_email or thread_id")
        entry = {"id": f"W-{secrets.token_hex(4)}", "on": on, "instruction": " ".join(instruction.split()),
                 "status": "open", "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with self._lock:
            self._log(entry)
        return dict(entry)

    def close(self, watch_id: str, status: str = "cancelled") -> bool:
        with self._lock:
            if self._watches.get(watch_id, {}).get("status") != "open":
                return False
            self._log({"id": watch_id, "status": status})
            return True

    def open(self) -> List[dict]:
        return [dict(w) for w in self._watches.values() if w.get("status") == "open"]

    def fire(self, ids: Iterable[str]) -> List[dict]:
        """Open watches on any of these ids (a sender address, a thread id); each is closed as it fires."""

        keys = {i.strip().lower() for i in ids if i}
        with self._lock:
            hit = [dict(w) for w in self._watches.values() if w.get("status") == "open" and keys & set(w["on"])]
            for w in hit:
                self._log({"id": w["id"], "status": "fired"})
        return hit


_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_store: Optional[WatchStore] = None


def get_watch_store() -> WatchStore:
    global _store
    if _store is None:
        _store = WatchStore(_DATA_DIR / "watches.jsonl")
    return _store


def set_watch_store(store: Optional[WatchStore]) -> None:
    global _store
    _store = store


__all__ = ["WatchStore", "get_watch_store", "set_watch_store"]
