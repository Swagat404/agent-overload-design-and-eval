"""Which ids a tool call touched, read from the call's data. Tool-agnostic; nothing is guessed.

* **An id** is the value of a field named ``id``, ``*_id`` or ``*Id``, the
  naming APIs use for identifiers (Gmail's ``threadId``, Calendar's ``id``,
  Stripe's ``customer_id``). It is kept exactly as the tool gave it. The field
  name labels it for display ("thread", "draft"); the label decides nothing.
* **A person** is an email address, recognised by its format, wherever it appears.
* **Read or write** is declared by the tool, the way MCP tools declare
  ``readOnlyHint``. A tool that doesn't declare it counts as a write: a
  needless note costs a line, while a missed one loses memory.

No tool needs registering, so a calendar, an order or a ticket tool works the
same way an email tool does.
"""

from __future__ import annotations

import json
import re
from typing import AbstractSet, Any, Dict, Iterable, Mapping, Set

_ID_KEY = re.compile(r"^(.*?)[_-]?(?:id|Id|ID)$")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def is_write(tool: str, read_only: AbstractSet[str] = frozenset()) -> bool:
    return bool(tool) and tool not in read_only


def ids_in(data: Any) -> Dict[str, str]:
    """id -> label for every id field and email address in a tool's arguments or result (JSON text is parsed)."""

    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return {e.lower(): "person" for e in _EMAIL.findall(data)}
    found: Dict[str, str] = {}
    _walk(data, "", found, 0)
    return found


def _walk(obj: Any, key: str, found: Dict[str, str], depth: int) -> None:
    if depth > 8:
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            _walk(v, str(k), found, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _walk(v, key, found, depth + 1)
    elif obj is not None and not isinstance(obj, bool):
        text = str(obj).strip()
        if not text:
            return
        match = _ID_KEY.match(key)
        if match and not _EMAIL.fullmatch(text):
            found.setdefault(text, re.sub(r"[^a-z]", "", match.group(1).lower()))
        for email in _EMAIL.findall(text):
            found[email.lower()] = "person"


def acted_on(tool: str, args: Mapping[str, Any], result: Any,
             read_only: AbstractSet[str] = frozenset()) -> Dict[str, str]:
    """The ids (id -> label) a successful write call took or returned; empty for reads and failed calls."""

    failed = isinstance(result, Mapping) and (result.get("error") or result.get("successful") is False)
    if not is_write(tool, read_only) or failed:
        return {}
    return {**ids_in(result), **ids_in(dict(args or {}))}


def did(tool: str, ids: Mapping[str, str]) -> str:
    """How a write appears in a note line: the tool and the things it touched."""

    return " ".join([tool, *sorted(i for i, label in ids.items() if label != "person")])


def where_to_write(acted: Iterable[Mapping[str, str]], asked: Iterable[str]) -> Set[str]:
    """The ids a job's line goes on: the things its writes touched (a thread, a draft, an event).

    People get the line only when there is no thing to put it on: a write that
    touched nothing but a person ("forward it to Ben"), or a run that wrote
    nothing at all, whose line goes on the addresses it was asked about ("from
    now on, cc Sam when you email ben@acme.com"). Otherwise looking a person
    up returns the threads and events they're in, with their notes attached,
    and a person's note doesn't collect everything ever done with them.
    """

    keys: Set[str] = set()
    for ids in acted:
        things = {i for i, label in ids.items() if label != "person"}
        keys |= things or set(ids)
    return keys or set(asked)


def labels(acted: Iterable[Mapping[str, str]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for ids in acted:
        for i, label in ids.items():
            if label:
                out.setdefault(i, label)
    return out


__all__ = ["acted_on", "did", "ids_in", "is_write", "labels", "where_to_write"]
