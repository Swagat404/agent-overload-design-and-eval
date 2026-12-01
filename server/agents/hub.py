"""Wiring for stateless mode: one inbox (the conversation's single writer) and one
dispatcher (running jobs, steering, per-request result joins).

    user message ─┐
    email alert ──┼─► Inbox ─► one interaction turn at a time ─► send_message_to_agent
    agent results ┘      ▲                                              │
                         └──────── Dispatcher (joined per request) ◄────┘
    trigger fires ─────────────────► Dispatcher
"""

from __future__ import annotations

from collections import OrderedDict
from typing import List, Optional

from ..config import get_settings
from .execution_agent.dispatcher import Dispatcher, find_key
from .execution_agent.runtime import ExecutionAgentRuntime, ExecutionResult
from .interaction_agent.inbox import Event, Inbox

_inbox: Optional[Inbox] = None
_dispatcher: Optional[Dispatcher] = None
# Recent jobs' runtimes, so a correction to a finished job continues its conversation. Bounded (the newest 200);
# nothing here is listed to the coordinator, which names a job by the id it saw.
KEEP_JOBS = 200
_jobs: "OrderedDict[str, ExecutionAgentRuntime]" = OrderedDict()


def format_results(results: List[ExecutionResult]) -> str:
    """One self-contained block per job: what it was asked, then what it reports."""

    blocks = []
    for r in results:
        asked = " ".join((getattr(r, "asked", "") or "").split())
        head = f"[{'SUCCESS' if r.success else 'FAILED'}] {r.agent_name}"
        if asked:
            head += f"\nasked: {asked[:300]}{'…' if len(asked) > 300 else ''}"
        blocks.append(f"{head}\nresult: {(r.response or '(no response provided)').strip()}")
    return "\n\n".join(blocks)


async def _run_turn(events: List[Event]) -> None:
    from .interaction_agent.runtime import InteractionAgentRuntime

    await InteractionAgentRuntime().process(events)


async def _run_job(key: str, instructions: str, steer: List[str]) -> ExecutionResult:
    runtime = _jobs.pop(key, None) or ExecutionAgentRuntime(agent_name=key)
    _jobs[key] = runtime
    while len(_jobs) > KEEP_JOBS:
        _jobs.popitem(last=False)
    return await runtime.execute(instructions, steer=steer)


def find_finished(ref: str) -> Optional[str]:
    """A recent job that ``ref`` names (its id), so a follow-up can continue it; None if it isn't kept."""

    return find_key(ref, list(_jobs))


def cap_report(key: str, text: str) -> str:
    """Keep the coordinator's context small: a long report is cut, and kept whole under the job's id.

    Every result lands in the chat the coordinator re-reads each turn, so with many jobs one long report
    is paid for again and again. The full text is kept as a note under the job's id: any job whose
    instructions name that id gets it attached.
    """

    settings = get_settings()
    limit = settings.report_chars
    if len(text) <= limit:
        return text
    head = text[:limit].rstrip()
    if not settings.notes_enabled:
        return f"{head}\n…(truncated)"
    from ..services.execution.notes import get_note_store

    ref = key.split(":", 1)[0].lower()
    get_note_store().add([ref], text, title=key, labels={ref: "full report"})
    return f"{head}\n…(truncated; the full report is kept under {key.split(':', 1)[0]}: name that id to a job to read it)"


async def _deliver(results: List[ExecutionResult]) -> None:
    for r in results:
        r.response = cap_report(r.agent_name, r.response or "")
    await get_inbox().post(Event("agent", format_results(results)))


def get_inbox() -> Inbox:
    global _inbox
    if _inbox is None:
        _inbox = Inbox(_run_turn)
    return _inbox


def get_dispatcher() -> Dispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = Dispatcher(_run_job, _deliver, join_seconds=get_settings().result_join_seconds,
                                 max_running=get_settings().max_running_jobs)
    return _dispatcher


def install(inbox: Optional[Inbox] = None, dispatcher: Optional[Dispatcher] = None) -> None:
    """Swap in test doubles."""

    global _inbox, _dispatcher
    _inbox, _dispatcher = inbox, dispatcher
    _jobs.clear()


__all__ = ["find_finished", "format_results", "get_dispatcher", "get_inbox", "install"]
