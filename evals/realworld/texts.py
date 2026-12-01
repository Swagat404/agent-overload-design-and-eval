"""How the owner texts their assistant: written once from the real emails, then fixed in data/texts.json.

Each request starts as a clear instruction built from a real email ("Email Shona Wilson about 'Q4 accrual':
say ..."). A model rewrites it the way people actually text an assistant: mostly lowercase, terse, "pls",
"tmrw", first names, the odd typo, sometimes two things in one text, sometimes a vague reference when the
context makes it clear. A second call checks that each text still asks for exactly the same thing, with the
same names, dates, times and numbers; a text that fails is rewritten once, and if it fails again the plain
instruction is kept. Everything is saved, so every system gets the same words and anyone can read them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import Dict, List, Sequence

from ..world import data_file

PATH = data_file("texts.json")

STYLE = """You write the text messages a busy operations executive sends her AI assistant over iMessage.
Write like a real person texting: mostly lowercase, terse, no greeting, abbreviations people really use (pls,
thx, tmrw, mtg, fyi, abt, w/), the occasional typo or missing apostrophe, sometimes a trailing aside. Vary it:
about one in four is a plain full sentence, some are a bit rambly.
People don't type email addresses or exact subject lines: name people by first name (full name only when she
would need it to be clear; keep the address when the instruction names someone only by address) and refer to things by a short gist ("the exec program thing", "patti's intern
email"). When the instruction says what to write, say it in her own short words, as she would tell an
assistant what to say, but keep every concrete fact: dates, times, amounts, names, decisions.
When the instruction waits for someone ("When Diane replies, forward it to Ben"), name that person; never
replace them with "she" or "he", which could point to someone else in the same text.
Never change what is asked and never add facts.
Reply with only JSON: {"texts": ["...", ...]}, one per instruction, in order."""

CHECK = """For each pair, answer whether the text message asks the assistant for exactly what the instruction
asks: same action, same people, same dates, times and amounts, nothing added or lost. Informal wording,
typos, paraphrase, dropping the exact subject line, dropping an email address when the person is also named,
and a first name that clearly points to the same person are all fine; dropping the address of someone named
only by address is not, and neither is a "she" or "he" that could refer to a different person in the text. Reply with only JSON: {"ok": [true, false, ...]}, one per pair, in order."""

_cache: Dict[str, str] = {}


def _key(instruction: str) -> str:
    return hashlib.sha256(instruction.encode()).hexdigest()[:16]


def load() -> Dict[str, str]:
    if not _cache and PATH.exists():
        _cache.update(json.loads(PATH.read_text()))
    return _cache


def texted(instruction: str) -> str:
    """The saved text for an instruction (the instruction itself if none was generated)."""

    return load().get(_key(instruction), instruction)


async def _ask(system: str, body: str, field: str, n: int) -> List:
    from evals.bench.llm import request
    from server.config import get_settings

    for _ in range(3):
        resp = await request(model=get_settings().execution_agent_model, system=system, temperature=0.9 if field == "texts" else 0,
                             messages=[{"role": "user", "content": body}])
        text = (resp.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        match = re.search(r"\{.*\}", text, re.S)
        try:
            out = json.loads(match.group(0))[field] if match else None
        except (ValueError, KeyError):
            out = None
        if isinstance(out, list) and len(out) == n:
            return out
    raise RuntimeError(f"no usable {field} for {n} items")


def _shared_names() -> List[str]:
    """Full names of contacts who share a first name with another contact: "susan" alone would be ambiguous."""

    from evals.world import contacts, twins_of

    people = contacts()
    return sorted({c.name for c in people if c.last and twins_of(c, people)})


def keeps_names(instruction: str, text: str) -> bool:
    """Every shared-first-name person the instruction names in full is still named in full in the text."""

    low = " ".join(text.lower().split())
    return all(n.lower() in low for n in _shared_names() if n.lower() in instruction.lower())


async def generate(instructions: Sequence[str], batch: int = 20) -> Dict[str, int]:
    """Write texts for instructions that don't have one yet. Returns counts: written, kept plain."""

    cache = load()
    for i in dict.fromkeys(instructions):  # a saved text that lost a needed full name is rewritten
        if _key(i) in cache and cache[_key(i)] != i and not keeps_names(i, cache[_key(i)]):
            del cache[_key(i)]
    todo = [i for i in dict.fromkeys(instructions) if _key(i) not in cache]
    shared = _shared_names()
    style = STYLE + (f"\nThese people share a first name with someone else she knows, so always use their full name: "
                     f"{', '.join(shared)}." if shared else "")
    counts = {"written": 0, "plain": 0}
    queue = [todo[i:i + batch] for i in range(0, len(todo), batch)]
    while queue:
        chunk = queue.pop(0)
        for attempt in range(2):
            numbered = "\n".join(f"{n}. {i}" for n, i in enumerate(chunk, 1))
            try:
                texts = await _ask(style, numbered, "texts", len(chunk))
                pairs = "\n\n".join(f"{n}. instruction: {i}\n   text: {t}" for n, (i, t) in enumerate(zip(chunk, texts), 1))
                ok = await _ask(CHECK, pairs, "ok", len(chunk))
            except RuntimeError:  # the model lost count on this batch: ask the halves; one alone stays plain
                if len(chunk) > 1:
                    queue[:0] = [chunk[:len(chunk) // 2], chunk[len(chunk) // 2:]]
                else:
                    cache[_key(chunk[0])] = chunk[0]
                    counts["plain"] += 1
                chunk = []
                break
            retry = []
            for instruction, text, good in zip(chunk, texts, ok):
                if good and keeps_names(instruction, text):
                    cache[_key(instruction)] = text.strip()
                    counts["written"] += 1
                elif attempt == 1:
                    cache[_key(instruction)] = instruction
                    counts["plain"] += 1
                else:
                    retry.append(instruction)
            chunk = retry
            if not chunk:
                break
        PATH.write_text(json.dumps(cache, indent=0, ensure_ascii=False))
    return counts


def generate_sync(instructions: Sequence[str]) -> Dict[str, int]:
    return asyncio.run(generate(instructions))
