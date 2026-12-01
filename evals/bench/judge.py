"""Grading what text means, with a model.

Everything that can be checked exactly is checked exactly, from the apps'
records: who a draft is to, how many are live, an event's start time, a cc
list, which message was forwarded. The judge answers only questions about
meaning, where exact wording would be a guess: does this email propose
Friday, does this message tell the user what Priya said, is this event the
call with Diego.

This follows Anthropic's practice for grading agents ("evaluate whether it
achieved the correct final state"; for text, "a single LLM call with a single
prompt ... and a pass-fail grade"). It uses the same model as the systems
under test, at temperature 0, with one fixed rubric.

Answers are cached on disk by a hash of (question, text), so re-grading saved
runs is free and repeatable, and

    python -m evals.bench.judge --audit 40

prints a random sample of judgments for a person to check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

RESULTS = Path(__file__).resolve().parent / "results"
CACHE = RESULTS / "judge_cache.jsonl"

RUBRIC = """You check an AI assistant's work. You get numbered questions, each about one piece of text \
(an email it wrote, a calendar event, or a message it sent the user). Answer each one strictly: true only if \
the text clearly does what the question asks; vague, hedged or wrong text is false. A message often covers \
several things at once: judge only the part the question is about, and ignore the rest. \
Reply with only JSON: {"answers": [true, false, ...]}, one answer per question, in order."""

Question = Tuple[str, str]  # (question, the text it is about)
BATCH = 20
_cache: Optional[dict] = None
spent = {"cost": 0.0, "calls": 0}


def _key(q: Question) -> str:
    """Keyed by the rubric too: a changed rubric never reuses an answer given under the old one."""

    return hashlib.sha256(json.dumps([RUBRIC, *q], ensure_ascii=False).encode()).hexdigest()[:24]


def _load() -> dict:
    global _cache
    if _cache is None:
        _cache = {}
        if CACHE.exists():
            for line in CACHE.read_text().splitlines():
                try:
                    row = json.loads(line)
                    _cache[row["key"]] = row
                except ValueError:
                    continue
    return _cache


async def ask(questions: Sequence[Question]) -> List[bool]:
    """Answer each (question, text). Uncached ones go to the model, BATCH questions per call."""

    import asyncio

    cache = _load()
    todo = list(dict.fromkeys(q for q in questions if _key(q) not in cache))
    if todo:  # in batches: one long list of answers is where a model loses count
        parts = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
        answers = [a for part in await asyncio.gather(*(_call(p) for p in parts)) for a in part]
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with CACHE.open("a") as f:
            for q, a in zip(todo, answers):
                row = {"key": _key(q), "question": q[0], "text": q[1], "answer": a}
                cache[row["key"]] = row
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return [cache[_key(q)]["answer"] for q in questions]


async def _call(todo: List[Question]) -> List[bool]:
    from server.config import get_settings

    from .llm import request

    body = "\n\n".join(f"{i}. {q}\n<text>\n{t}\n</text>" for i, (q, t) in enumerate(todo, 1))
    for attempt in range(3):
        resp = await request(model=get_settings().execution_agent_model, system=RUBRIC, temperature=0,
                             messages=[{"role": "user", "content": body}])
        spent["calls"] += 1
        spent["cost"] += float((resp.get("usage") or {}).get("cost") or 0)
        text = (resp.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        match = re.search(r"\{.*\}", text, re.S)
        try:
            answers = json.loads(match.group(0))["answers"] if match else None
        except (ValueError, KeyError):
            answers = None
        if isinstance(answers, list) and len(answers) == len(todo) and all(isinstance(a, bool) for a in answers):
            return answers
    if len(todo) > 1:  # a long list is where a model loses count: ask the halves separately
        half = len(todo) // 2
        return await _call(todo[:half]) + await _call(todo[half:])
    raise RuntimeError(f"judge gave no usable answer for {len(todo)} questions")


def audit(n: int) -> str:
    """A random sample of the judge's answers under the current rubric, for a person to check by hand."""

    every = [r for r in _load().values() if r["key"] == _key((r["question"], r["text"]))]  # given under this rubric
    rng = random.Random(0)
    yes = [r for r in every if r["answer"]]
    no = [r for r in every if not r["answer"]]
    rows = rng.sample(yes, min(n // 2, len(yes))) + rng.sample(no, min(n - n // 2, len(no)))  # both directions
    rng.shuffle(rows)
    out = [f"# Judge audit: {len(rows)} judgments, half of them yes and half no, drawn at random from {len(every)}", "",
           f"(Of all {len(every)} answers, {len(yes)} were yes.) Each is one question the judge answered about one piece of "
           "text. Mark any you disagree with. Agreement on the yes half measures how often it credits something that "
           "shouldn't count; agreement on the no half, how often it misses something that should.", ""]
    for k, r in enumerate(rows[:n], 1):
        text = r["text"] if len(r["text"]) <= 900 else r["text"][:900] + " […]"
        out += [f"### {k}. Judge said **{'yes' if r['answer'] else 'no'}**", "", f"Question: {r['question']}", "",
                "> " + text.replace("\n", "\n> "), "", "- [ ] I agree   - [ ] I disagree", ""]
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", type=int, default=40)
    text = audit(ap.parse_args().audit)
    (RESULTS / "judge_audit.md").write_text(text + "\n")
    print(text[:2000])
