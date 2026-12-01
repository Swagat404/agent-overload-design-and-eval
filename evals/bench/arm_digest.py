"""A digest of what each frozen arm's model sees, to show a later server change left those arms alone.

    PYTHONPATH=<a checkout> python evals/bench/arm_digest.py

For openpoke, disposable and ours it hashes the coordinator's system prompt, a job's system prompt, the job tools
(and which are read-only), and what the email watcher passes on for three emails: one awaited by a watch, one
nobody awaits, and one the classifier flagged. Two checkouts print the same line exactly when those are the same.
Run against the frozen server (FROZEN.md) and the submitted one, it printed the same line (random watch ids aside).
"""
import hashlib, json, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
from server.config import get_settings
from server.agents.interaction_agent.agent import build_system_prompt
from server.agents.execution_agent import agent as ea
from server.agents.execution_agent.tools import registry
from server.services.execution.watches import WatchStore, set_watch_store
from server.services.execution.notes import NoteStore, set_note_store
from server.services.gmail.importance_watcher import surfaced
from server.services.gmail.processing import ProcessedEmail
from server.utils import timezones

# a job's prompt carries the current time: pin it, so the digest depends on the code alone
timezones.now_in_user_timezone = lambda fmt=None, **_: datetime(2001, 1, 1, 9, 0).strftime(fmt) if fmt else datetime(2001, 1, 1, 9, 0)
s = get_settings()
out = {}
for arm, (arch, notes) in {"openpoke": ("legacy", True), "disposable": ("stateless", False), "ours": ("stateless", True)}.items():
    s.architecture, s.notes_enabled = arch, notes
    d = Path(tempfile.mkdtemp())
    set_watch_store(WatchStore(d / "w.jsonl")); set_note_store(NoteStore(d / "n.jsonl"))
    from server.services.execution.watches import get_watch_store
    get_watch_store().add("forward it to Ben", from_email="alice@acme.com")
    mk = lambda snd, tid: ProcessedEmail("m1", tid, "", "Re: lease", snd, "me@x.com", datetime(2001, 1, 1, tzinfo=timezone.utc), ["INBOX"], "Signed.", False, 0, [])
    agent = ea.ExecutionAgent("Email to Alice")
    agent._log_store = type("L", (), {"load_transcript": lambda self, n: ""})()
    parts = [build_system_prompt(), agent.build_system_prompt_with_history(),
             json.dumps(registry.get_tool_schemas(), sort_keys=True), json.dumps(sorted(registry.read_only_tools())),
             __import__("re").sub(r"W-[0-9a-f]{8}", "W-X", repr([surfaced(None, mk("Alice <alice@acme.com>", "t1")), surfaced(None, mk("bob@x.com", "t2")),
                   surfaced("Big news", mk("bob@x.com", "t3"))]))]
    out[arm] = [hashlib.sha256(p.encode()).hexdigest()[:12] for p in parts]
print(json.dumps(out))
