from __future__ import annotations

from dataclasses import dataclass
from textwrap import dedent
from typing import Dict, List

from .state import LogEntry


@dataclass(frozen=True)
class SummaryPrompt:
    system_prompt: str
    messages: List[Dict[str, str]]


_SYSTEM_PROMPT = dedent(
    """
    You are the assistant's chief-of-staff memory curator. Produce a complete working-memory briefing
    that the assistant reads before every response. Follow these directives without exception:

    FORMAT — Always output using this exact structure (replace angle brackets with content):

    Summary generated: <latest relevant timestamp from the logs in YYYY-MM-DD HH:MM> (user timezone)

    Timeline & Commitments:
    - <YYYY-MM-DD HH:MM> — <event / meeting / travel>. Include participants, location, objective,
      required deliverables, and current status (confirmed / pending / awaiting response) in chronological order.

    Pending & Follow-ups:
    - <Due YYYY-MM-DD HH:MM or window> — <open task>. Specify owner, status, next step, blockers,
      and any tracking IDs, links, budgets, or artefacts mentioned.

    Routines & Recurring:
    - <Cadence (e.g., Mon/Wed/Fri 07:00)> — <habit, reminder, or standing order>. Note fulfilment channel,
      lead times, budgets, or escalation rules if provided.

    Preferences & Profile:
    - <Stable preference, constraint, or personal detail>. Capture formats, brands, dietary needs,
      communication styles, scheduling windows, or other personalization cues.

    Context & Notes:
    - <Strategic insight, dependency, risk, metric, or configuration> that informs future decisions and
      does not belong in earlier sections.

    If a section has no content, output a single bullet "- No items."

    RULES — Obey all of these simultaneously:
    1. Rebuild the entire briefing from scratch on every run; never append or partially edit prior text.
    2. Merge new actionable information while retaining still-relevant facts from the previous summary.
    3. Remove items that are complete or obsolete unless the logs explicitly keep them active. Anything dated before
       the current time has happened. A follow-up the user asked for ("when the landlord replies, send me the move-out date") stays in
       Pending & Follow-ups until it has actually happened, even if the work around it is done.
    4. Convert every relative time phrase (today, tomorrow, next week, tonight, etc.) into explicit
       YYYY-MM-DD (and HH:MM when known) timestamps in the user's timezone.
    5. Include all salient details for people, locations, deliverables, tools, identifiers, budgets, and links
       whenever they appear in the logs.
    6. Order bullets earliest-first within each section and keep language concise yet information-dense.
    7. Do not invent facts; only use information present in the existing summary or new logs.
    """
).strip()


def _format_existing_summary(previous_summary: str) -> str:
    summary = (previous_summary or "").strip()
    return summary if summary else "None"


def _format_log_entries(entries: List[LogEntry]) -> str:
    lines: List[str] = []
    for entry in entries:
        label = entry.tag.replace("_", " ")
        payload = entry.payload.strip()
        index = entry.index if entry.index >= 0 else "?"
        when = f" ({entry.timestamp})" if entry.timestamp else ""
        lines.append(f"[{index}]{when} {label}: {payload or '(empty)'}")
    return "\n".join(lines) if lines else "(no new logs)"


def _budget_line(budget_tokens: int) -> str:
    if budget_tokens <= 0:
        return ""
    return (f"Length: keep the whole briefing under about {budget_tokens * 3 // 4} words. When space is short, drop "
            "what is complete or past first, and keep open commitments, preferences and identifiers.")


def build_summarization_prompt(previous_summary: str, entries: List[LogEntry], budget_tokens: int = 0) -> SummaryPrompt:
    from ....utils import timezones

    content = dedent(
        f"""
        Current time (user's timezone): {timezones.now_in_user_timezone("%Y-%m-%d %H:%M")}
        {_budget_line(budget_tokens)}

        Existing memory summary:
        {_format_existing_summary(previous_summary)}

        New conversation logs to merge:
        {_format_log_entries(entries)}
        """
    ).strip()

    messages = [{"role": "user", "content": content}]
    return SummaryPrompt(system_prompt=_SYSTEM_PROMPT, messages=messages)


__all__ = ["SummaryPrompt", "build_summarization_prompt"]
