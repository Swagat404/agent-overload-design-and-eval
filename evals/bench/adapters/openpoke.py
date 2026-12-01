"""OpenPoke and its variants, run in-process with their real code.

* ``openpoke``: upstream as shipped: persistent named agents (one per task),
  full log replay, the agent roster, and the chat summary at its defaults.
* ``openpoke+watches``: upstream with only the watcher fixed: the same email watches as the other two (the
  ``watchEmail`` tool, a watched email passed on whatever the classifier thinks, and one line in each prompt
  saying so), and nothing else. The fair baseline for "persistent agents, fixed".
* ``openpoke+search``: the same, plus OpenPoke's own suggested fix for overload: the coordinator sees only the 5
  agents whose descriptions are most similar to the current message (semantic search), not the whole roster.
* ``disposable``: the same code base with disposable jobs and no notes. The
  coordinator's chat summary is the only memory. The simplest fix, and a control.
* ``ours``: disposable jobs, notes keyed by the ids tools hand out, search over
  the whole chat, and the chat summary.

All three keep upstream's conversation summarization on, at its defaults
(summarize every 100 entries, keep a raw tail of 10).
"""

from __future__ import annotations

import asyncio
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from ...world import ME
from .base import Arrival, Assistant, PastTask, tool_schemas

MODEL = os.getenv("EVAL_MODEL", "anthropic/claude-haiku-5.5")
CACHE = Path(__file__).resolve().parents[1] / "cache"
COMPACTION = (8000, 20)  # summary_trigger_tokens, summary_keep_last: the server's defaults, the same for every system


def cache_dir(key: str, past: Optional[List[PastTask]] = None) -> Path:
    """Where a summarized history is cached. Keyed by the history itself, the summarizer's code and the
    compaction settings, so a change to any of them rebuilds the summary instead of reusing a stale one."""

    import hashlib

    root = Path(__file__).resolve().parents[3] / "server" / "services" / "conversation" / "summarization"
    code = b"".join((root / f).read_bytes() for f in ("summarizer.py", "prompt_builder.py"))
    history = repr([(p.at.isoformat(), p.user, p.title, p.report, p.reply, p.done_at and p.done_at.isoformat())
                    for p in past or []]).encode()
    digest = hashlib.sha256(code + repr(COMPACTION).encode() + history).hexdigest()[:8]
    return CACHE / f"{key}-{digest}"


class _Clock:
    def __init__(self, apps):
        self.apps = apps
        self.at: Optional[datetime] = None

    def __call__(self, fmt=None, *, default="UTC"):
        when = self.at or self.apps.now
        return when.strftime(fmt) if fmt else when


class OpenPoke(Assistant):
    # variant: (architecture, notes, email watches in legacy mode, roster top-k in legacy mode: 0 lists all)
    VARIANTS = {"openpoke": ("legacy", True, False, 0), "openpoke+watches": ("legacy", True, True, 0),
                "openpoke+search": ("legacy", True, True, 5),
                "disposable": ("stateless", False, False, 0), "ours": ("stateless", True, False, 0)}

    def __init__(self, variant: str):
        self.name = variant
        self.arch, self.notes_on, self.legacy_watches, self.top_k = self.VARIANTS[variant]
        self.usage = {r: {"calls": 0, "prompt": 0, "completion": 0, "cached": 0, "cost": 0.0, "errors": 0}
                      for r in ("ia", "ea", "sum", "watch")}
        self._seen = 0

    # -- wiring -----------------------------------------------------------------------------
    async def start(self, apps, home: Path) -> None:
        from server.agents import hub
        from server.agents.execution_agent import agent as ea_agent, batch_manager, runtime as ea_runtime
        from server.agents.interaction_agent import agent as ia_agent, runtime as ia_runtime, tools as ia_tools
        from server.config import get_settings
        from ..llm import request as real_llm
        from server.services.conversation import log as conv_mod
        from server.services.conversation.summarization import summarizer as sum_mod, working_memory_log as wm_mod
        from server.services.execution import log_store as log_mod
        from server.services.execution.log_store import ExecutionAgentLogStore
        from server.services.execution.notes import NoteStore, set_note_store
        from server.services.execution.roster import AgentRoster

        self.apps, self.home = apps, Path(home)
        s = get_settings()
        s.architecture, s.notes_enabled, s.legacy_email_watches = self.arch, self.notes_on, self.legacy_watches
        s.legacy_roster_top_k = self.top_k
        s.interaction_agent_model = s.execution_agent_model = s.summarizer_model = s.email_classifier_model = MODEL
        s.summary_trigger_tokens, s.summary_keep_last = COMPACTION

        self.clock = _Clock(apps)
        from server.utils import timezones

        for mod in (conv_mod, wm_mod, log_mod, timezones):
            mod.now_in_user_timezone = self.clock
        self.wm = wm_mod.WorkingMemoryLog(self.home / "working_memory.log")
        conv_mod._resolve_working_memory_log = lambda: self.wm
        self.convo = conv_mod.ConversationLog(self.home / "conversation.log")
        self.logs = ExecutionAgentLogStore(self.home / "agents")
        self.roster = AgentRoster(self.home / "agents" / "roster.json")
        self.notes = NoteStore(self.home / "notes.jsonl")

        conv_mod.get_conversation_log = ia_runtime.get_conversation_log = ia_tools.get_conversation_log = lambda: self.convo
        ia_runtime.get_working_memory_log = sum_mod.get_working_memory_log = lambda: self.wm
        ea_agent.get_execution_agent_logs = ia_tools.get_execution_agent_logs = lambda: self.logs
        ia_tools.get_agent_roster = ia_agent.get_agent_roster = lambda: self.roster
        set_note_store(self.notes)
        from server.agents.execution_agent.tools import watches as watch_tools
        from server.services.execution.watches import WatchStore, set_watch_store

        set_watch_store(WatchStore(self.home / "watches.jsonl"))
        from server.services.execution.profile import ProfileStore, set_profile_store

        set_profile_store(ProfileStore(self.home / "profile.jsonl"))
        extra = watch_tools.get_schemas() if s.watches_on else []  # the server's own: on with disposable jobs
        ea_runtime.get_tool_registry = lambda agent_name: {**apps.tools(agent_name),
                                                           **(watch_tools.build_registry() if extra else {})}
        ea_runtime.get_tool_schemas = lambda: tool_schemas() + [{k: v for k, v in x.items() if k != "annotations"} for x in extra]
        ea_runtime.read_only_tools = lambda: set(apps.READ_ONLY) | {x["function"]["name"] for x in extra
                                                                     if (x.get("annotations") or {}).get("readOnlyHint")}
        ia_tools._EXECUTION_BATCH_MANAGER = batch_manager.ExecutionBatchManager()
        hub.install(None, None)

        def metered(role):
            async def call(**kw):
                for attempt in range(4):
                    try:
                        resp = await real_llm(**kw)
                        break
                    except Exception as exc:
                        # a spend cap or auth failure will not heal by retrying; either way the run is invalid
                        if attempt == 3 or "limit" in str(exc).lower() or "(40" in str(exc):
                            self.usage[role]["errors"] += 1
                            raise
                        await asyncio.sleep(2 * (attempt + 1))
                u = resp.get("usage") or {}
                self.usage[role]["calls"] += 1
                self.usage[role]["prompt"] += u.get("prompt_tokens", 0)
                self.usage[role]["completion"] += u.get("completion_tokens", 0)
                self.usage[role]["cached"] += (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
                self.usage[role]["cost"] += float(u.get("cost") or 0)
                return resp
            return call

        ia_runtime.request_chat_completion = metered("ia")
        ea_runtime.request_chat_completion = metered("ea")
        if hasattr(sum_mod, "request_chat_completion"):
            sum_mod.request_chat_completion = metered("sum")
        from server.services.gmail import importance_classifier

        importance_classifier.request_chat_completion = metered("watch")

    # -- history ----------------------------------------------------------------------------
    async def load_history(self, past: List[PastTask], cache_key: str = "") -> None:
        """Chat (with real summarization), plus each system's own store: roster+logs, or notes."""

        self._seed_stores(past)
        cached = cache_dir(cache_key, past) if cache_key else None
        if cached and (cached / "conversation.log").exists():
            for name in ("conversation.log", "working_memory.log"):
                shutil.copy(cached / name, self.home / name)
            self.wm.__init__(self.home / "working_memory.log")
        else:
            await self._seed_chat(past)
            if cached:
                cached.mkdir(parents=True, exist_ok=True)
                for name in ("conversation.log", "working_memory.log"):
                    shutil.copy(self.home / name, cached / name)
        self._seen = sum(1 for _ in self.convo.iter_entries())

    async def _seed_chat(self, past: List[PastTask]) -> None:
        """Replay the chat task by task. Compaction runs after each one, at that moment's time, as it would live."""

        from server.services.conversation.summarization.summarizer import summarize_conversation

        notify, self.convo._notify_summarization = self.convo._notify_summarization, lambda: None
        try:
            for p in past:
                self.clock.at = p.at
                self.convo.record_user_message(p.user)
                self.clock.at = p.done_at or p.at
                self.convo.record_agent_message(f"[SUCCESS] {p.title}: {p.report}")
                self.convo.record_reply(p.reply)
                while await summarize_conversation():
                    pass
        finally:
            self.clock.at = None
            self.convo._notify_summarization = notify

    def _seed_stores(self, past: List[PastTask]) -> None:
        from server.agents.execution_agent.runtime import ExecutionAgentRuntime
        from server.services.execution.entities import acted_on, did, labels, where_to_write
        from server.services.execution.notes import named_in, note_line

        dump = ExecutionAgentRuntime._safe_json_dump
        read_only = self.apps.READ_ONLY
        with self.notes.bulk():
            for p in past:
                self.clock.at = p.at
                if self.arch == "legacy":
                    if p.title not in self.roster.get_agents():
                        self.roster.add_agent(p.title)
                    self.logs.record_request(p.title, p.request or p.user)
                    for c in p.calls:
                        self.logs.record_action(p.title, f"Calling {c.tool} with: {dump(None, c.args)[:200]}")
                        self.logs.record_tool_response(p.title, c.tool, dump(None, c.result)[:500])
                    self.logs.record_agent_response(p.title, p.report)
                elif self.notes_on:  # exactly what the runtime writes (runtime._write_back)
                    writes = [(c.tool, acted_on(c.tool, c.args, c.result, read_only)) for c in p.calls]
                    writes = [(tool, ids) for tool, ids in writes if ids]
                    acted = [ids for _, ids in writes]
                    request = p.request or p.user
                    keys = where_to_write(acted, named_in(request))
                    if keys:
                        line = note_line(f"{p.at:%Y-%m-%d}", request, [did(t, ids) for t, ids in writes], p.report)
                        self.notes.add(sorted(keys), line, title=p.title, labels=labels(acted))
        self.clock.at = None

    async def add_history(self, past: List[PastTask]) -> None:
        """Routine work done between setup and moment: appended, then summarization catches up."""

        self._seed_stores(past)
        await self._seed_chat(past)
        self._seen = sum(1 for _ in self.convo.iter_entries())

    def watch(self, outbox: List) -> None:
        import time

        record = self.convo.record_reply

        def recorded(content: str) -> None:
            outbox.append((time.monotonic(), content))
            record(content)

        self.convo.record_reply = recorded

    # -- live turns -------------------------------------------------------------------------
    async def user(self, text: str, at: datetime) -> None:
        from server.agents import hub
        from server.agents.interaction_agent import runtime as ia_runtime
        from server.agents.interaction_agent.inbox import Event

        if self.arch == "legacy":  # upstream: each message starts its own interaction turn
            asyncio.ensure_future(ia_runtime.InteractionAgentRuntime().execute(text))
        else:
            await hub.get_inbox().post(Event("user", text))

    async def notify(self, email: Arrival, at: datetime) -> Optional[str]:
        """The email goes through the server's own watcher code: the importance classifier, then (ours) the
        thread's notes. What it decides is what the assistant hears; an email it drops is never seen."""

        from server.services.gmail.importance_watcher import decide, dispatch
        from server.services.gmail.processing import ProcessedEmail

        pe = ProcessedEmail(id=email.id, thread_id=email.thread_id, query="label:INBOX", subject=email.subject,
                            sender=f"{email.sender_name} <{email.sender}>" if email.sender_name else email.sender,
                            recipient=ME,
                            timestamp=at, label_ids=["INBOX"], clean_text=email.body, has_attachments=False,
                            attachment_count=0, attachment_filenames=[])
        text = await decide(pe)
        if text:
            if self.arch == "legacy":  # upstream: each alert starts its own interaction turn
                asyncio.ensure_future(dispatch(text))
            else:
                await dispatch(text)
        return text

    async def settle(self, timeout: float = 300) -> List[str]:
        loop = asyncio.get_running_loop()
        start = loop.time()
        while True:
            rest = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
            if not rest:
                break
            if loop.time() - start > timeout:
                for t in rest:
                    t.cancel()
                break
            await asyncio.wait(rest, timeout=1)
        entries = list(self.convo.iter_entries())
        new = [p for tag, _, p in entries[self._seen:] if tag == "poke_reply"]
        self._seen = len(entries)
        return new


__all__ = ["OpenPoke"]
