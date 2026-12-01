"""The user's standing preferences and facts: "sign my emails just S.", "no calls on Fridays".

Notes live on the things work touched; a preference touches nothing yet, so it gets its own small record, like
OpenInstinct's profile memory, Hermes Agent's USER.md and Claude Code's CLAUDE.md. The coordinator saves one when the
user states it and forgets it when they take it back; the whole profile is shown to the coordinator on every
turn and to every job, so a rule applies without anyone having to remember to pass it on. It is capped (it is
read on every call, so it must stay small) and persisted as an append-only log of JSON lines, replayed on start.
"""

from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path
from typing import Dict, List, Optional

MAX_ITEMS = 40
MAX_CHARS = 300


class ProfileStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._items: Dict[str, str] = {}
        if self.path.exists():
            for raw in self.path.read_text().splitlines():
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue  # a torn last line from a crash
                if entry.get("op") == "save":
                    self._items[entry["id"]] = entry["text"]
                else:
                    self._items.pop(entry["id"], None)

    def _log(self, entry: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(entry) + "\n")

    def save(self, text: str) -> dict:
        text = " ".join((text or "").split())
        if not text:
            return {"successful": False, "error": "say what to remember"}
        if len(text) > MAX_CHARS:
            return {"successful": False, "error": f"keep it under {MAX_CHARS} characters"}
        with self._lock:
            same = next((i for i, t in self._items.items() if t.lower() == text.lower()), None)
            if same:
                return {"successful": True, "id": same, "note": "already saved"}
            if len(self._items) >= MAX_ITEMS:
                return {"successful": False, "error": f"the profile is full ({MAX_ITEMS}); ask which item to forget"}
            ident = f"P-{secrets.token_hex(3)}"
            self._items[ident] = text
            self._log({"op": "save", "id": ident, "text": text})
        return {"successful": True, "id": ident}

    def forget(self, ident: str) -> dict:
        with self._lock:
            if ident not in self._items:
                return {"successful": False, "error": f"no profile item {ident}"}
            del self._items[ident]
            self._log({"op": "forget", "id": ident})
        return {"successful": True}

    def items(self) -> Dict[str, str]:
        return dict(self._items)

    def render(self) -> str:
        return "\n".join(f"- {t} ({i})" for i, t in self._items.items())


_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_store: Optional[ProfileStore] = None


def get_profile_store() -> ProfileStore:
    global _store
    if _store is None:
        _store = ProfileStore(_DATA_DIR / "profile.jsonl")
    return _store


def set_profile_store(store: Optional[ProfileStore]) -> None:
    global _store
    _store = store


def profile_on() -> bool:
    """The profile is part of the full design (disposable jobs with notes); the controls go without it."""

    from ...config import get_settings

    return bool(get_settings().stateless and get_settings().notes_enabled)


__all__ = ["ProfileStore", "get_profile_store", "profile_on", "set_profile_store"]
