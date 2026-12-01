"""Which of her real emails stand on their own: read once by a model, then fixed in data/standalone.json.

A scenario quotes one of her emails as what to write ("draft an email to Greg saying: here is the final
presentation"). The corpus has no attachments, so an email that hands something over ("here is", "attached",
"see below") can't be sent as written, and a careful assistant rightly stops to ask. Such emails are not used.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from ..world import Mail

from ..world import data_file

PATH = data_file("standalone.json")

PROMPT = """For each email, answer whether it can be sent exactly as written, as a complete message: true if
it needs nothing else; false if it hands over or points to something that isn't in the text itself (an
attachment, a file, a presentation, a forwarded message "below"). Reply with only JSON:
{"ok": [true, false, ...]}, one per email, in order."""

_cache: Dict[str, bool] = {}


def load() -> Dict[str, bool]:
    if not _cache and PATH.exists():
        _cache.update(json.loads(PATH.read_text()))
    return _cache


def stands_alone(m: Mail) -> Optional[bool]:
    return load().get(m.id)


async def check(candidates: Iterable[Mail], batch: int = 15) -> int:
    from evals.bench.llm import request
    from server.config import get_settings

    known = load()
    todo: List[Mail] = list({m.id: m for m in candidates if m.id not in known}.values())
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        body = "\n\n".join(f"{n}. subject: {m.subject}\n{m.body}" for n, m in enumerate(chunk, 1))
        resp = await request(model=get_settings().execution_agent_model, system=PROMPT, temperature=0,
                             messages=[{"role": "user", "content": body}])
        text = (resp.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        found = re.search(r"\{.*\}", text, re.S)
        try:
            ok = json.loads(found.group(0)).get("ok") if found else None
        except ValueError:
            ok = None
        if isinstance(ok, list) and len(ok) == len(chunk):
            for m, yes in zip(chunk, ok):
                known[m.id] = yes is True
            PATH.write_text(json.dumps(known, indent=0))
    return sum(known.values())
