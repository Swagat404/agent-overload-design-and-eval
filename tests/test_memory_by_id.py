"""The guarantees, as tests that pass or fail. No model involved (a scripted one where a job runs).

1. Nothing to choose: the interaction agent's prompt is byte-identical whether
   there are 0 or 10,000 past tasks.
2. Exact join: a job sees a note if and only if that note's id appears in the
   structured data it read. Checked on 2,000 random cases over stores of up to
   10,000 notes, full of lookalikes (two Alices, ids one character apart).
   Prose never joins: "$1234.00" in an email body is not order 1234.
3. Look before acting: a job can't act on an id before it has seen that id's note.
4. Write side: each piece of work gets a line on the things it touched, decided
   from the tool calls' data and the tools' own read-only flags, never from names.
5. Follow-ups continue the job: a correction reaches the job's own conversation.
6. Nothing is lost: a note keeps every line; a stopped job still leaves its
   note; the notes log survives a restart; a long report is kept whole.
"""

import asyncio
import json
import random
import re

import pytest

from server.services.execution.entities import acted_on, ids_in, where_to_write
from server.services.execution.notes import NoteStore, named_in

FIRST = ["alice", "alice", "sam", "sam", "ben", "ben", "priya", "jen", "jen", "omar"]
LAST = ["chen", "haddad", "patel", "kim", "rossi", "nguyen"]
READS = {"task_email_search", "gmail_list_drafts", "calendar_list_events"}  # what those tools declare


def _random_ids(rng: random.Random, n: int):
    ids = set()
    while len(ids) < n:
        kind = rng.choice(["thread", "draft", "person"])
        if kind == "thread":
            ids.add(f"{rng.getrandbits(64):016x}")
        elif kind == "draft":
            ids.add(f"r-{rng.randint(1, 10**9)}")
        else:
            ids.add(f"{rng.choice(FIRST)}.{rng.choice(LAST)}{rng.randint(1, 99)}@{rng.choice(['acme.com', 'gmail.com'])}")
    return sorted(ids)


def _neighbour(ident: str) -> str:
    """An id that looks almost the same: one hex digit off, one digit longer, a different Alice."""

    if "@" in ident:
        user, domain = ident.split("@")
        return f"x{user}@{domain}"
    if ident.startswith("r-"):
        return f"{ident}7"
    return f"{ident[:-1]}{'0' if ident[-1] != '0' else '1'}"


def _tool_result(ids):
    """A search result that carries these ids the way Gmail tools do, plus prose that mentions them."""

    hits = []
    for ident in ids:
        if "@" in ident:
            hits.append({"sender": f"{ident.split('@')[0].title()} <{ident}>", "clean_text": "Thanks!"})
        elif ident.startswith("r-"):
            hits.append({"id": ident, "to": "someone@acme.com"})
        else:
            hits.append({"thread_id": ident, "subject": "Re: Q3 numbers"})
    return {"emails": hits}


def _job(name="J-0000000001: test"):
    from server.agents.execution_agent.runtime import ExecutionAgentRuntime

    return ExecutionAgentRuntime(name)


def _script(monkeypatch, tools, replies):
    """Run jobs against fake tools and a scripted model: ``replies`` is a list of (tool, args) or final text."""

    from server.agents.execution_agent import runtime as ea_runtime

    monkeypatch.setattr(ea_runtime, "get_tool_registry", lambda agent_name: tools)
    seen = []

    async def llm(*, messages, **_):
        seen.append([dict(m) for m in messages])
        step = replies.pop(0)
        if isinstance(step, str):
            return {"choices": [{"message": {"content": step}}]}
        name, args = step
        return {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": f"c{len(seen)}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}]}

    monkeypatch.setattr(ea_runtime, "request_chat_completion", llm)
    return seen


# -- 1. nothing to choose ----------------------------------------------------

def test_interaction_prompt_is_identical_at_any_history_size(notes, tmp_path):
    from server.agents.interaction_agent.agent import build_system_prompt, prepare_message_with_history

    def prompt_after(n_tasks: int) -> str:
        store = NoteStore(tmp_path / f"n{n_tasks}.jsonl")
        rng = random.Random(n_tasks)
        with store.bulk():
            for i, ident in enumerate(_random_ids(rng, n_tasks)):
                store.add([ident], f"2026-01-01 asked: task {i} | did: drafted | reported: ok")
        body = prepare_message_with_history("did alice reply?", "<user>hi</user>", running={},
                                            events=[{"kind": "user", "text": "did alice reply?"}])[0]["content"]
        return build_system_prompt() + body

    prompts = {n: prompt_after(n) for n in (0, 10, 100, 1000, 10000)}
    assert len(set(prompts.values())) == 1
    assert "<active_agents>" not in prompts[0] and "<running_jobs>\nNone\n</running_jobs>" in prompts[0]


async def test_a_job_id_steers_or_continues_that_job_and_any_title_starts_a_new_one(notes, monkeypatch):
    from server.agents import hub
    from server.agents.execution_agent.dispatcher import Dispatcher
    from server.agents.execution_agent.runtime import ExecutionResult
    from server.agents.interaction_agent import tools as ia_tools

    started = []

    async def run(key, instructions, steer):
        started.append((key, instructions))
        return ExecutionResult(key, True, "ok")

    async def deliver(results):
        return None

    d = Dispatcher(run, deliver)
    monkeypatch.setattr(hub, "get_dispatcher", lambda: d)
    monkeypatch.setattr(ia_tools, "get_execution_agent_logs",
                        lambda: type("L", (), {"record_request": lambda *a: None})())
    d._live["J-00000000a5: Draft to Jen"] = []                       # running
    hub._jobs["J-00000000b6: Lunch with Sam"] = object()             # finished, still kept
    send = ia_tools._send_stateless
    assert send("J-00000000a5", "make it friday").payload["status"] == "steered the running job"
    assert send("J-00000000b6", "make it 1pm").payload["status"].startswith("continued the finished job")
    assert send("Email to Alice re venue", "did alice reply?").payload["status"] == "submitted"
    assert send("J-00000000c7", "send it").payload["status"] == "submitted"  # not kept any more: a new job
    assert d._live["J-00000000a5: Draft to Jen"] == ["make it friday"]
    await d.drain()
    keys = [k for k, _ in started]
    assert keys[0] == "J-00000000b6: Lunch with Sam" and keys[1].endswith(": Email to Alice re venue")
    assert keys[2].endswith(": send it") and len({k.split(":")[0] for k in keys}) == 3
    hub._jobs.clear()


# -- 2. the exact join ---------------------------------------------------------

@pytest.mark.parametrize("n_notes", [10, 1000, 10000])
def test_a_job_sees_a_note_iff_its_id_appeared(notes, n_notes):
    rng = random.Random(n_notes)
    ids = _random_ids(rng, n_notes)
    with notes.bulk():
        for ident in ids:
            notes.add([ident], f"note for {ident}")
    checks = 2000 if n_notes == 10000 else 300
    for _ in range(checks):
        mentioned = rng.sample(ids, rng.randint(0, min(5, len(ids))))
        lookalikes = [k for k in (_neighbour(i) for i in rng.sample(ids, 3)) if k not in ids]
        result = _tool_result(mentioned + lookalikes)
        shown = _job()._with_notes(json.dumps(result), ids_in(result))
        assert set(re.findall(r"note for (\S+)", shown)) == set(mentioned)


def test_prose_never_joins(notes):
    """Only id fields and addresses are ids. A number in a body, a room name, a first name: never."""

    for ident in ("1234", "j12", "alice"):
        notes.add([ident], f"note for {ident}")
    result = {"emails": [{"id": "m-9", "subject": "Room J12", "clean_text": "Alice says the total is $1234.00"}]}
    assert notes.find(ids_in(result)) == []
    assert named_in("Alice replied about order 1234 in room J12") == []


def test_two_alices_never_share_memory(notes):
    notes.add(["alice.chen@acme.com"], "asked: email Alice Chen about the venue; when she replies forward it to Ben")
    notes.add(["alice.haddad@globex.co"], "asked: email Alice Haddad about the W-9")
    chen = notes.render(notes.find(ids_in({"sender": "Alice Chen <alice.chen@acme.com>"})))
    assert "venue" in chen and "W-9" not in chen
    assert "sal@x.com" in named_in("from sal@x.com") and "al@x.com" not in named_in("from sal@x.com")


# -- 3. look before acting -----------------------------------------------------

async def test_a_job_sees_an_ids_note_before_it_acts_on_it(notes, monkeypatch):
    """Told only "send the draft r-42", the job is shown r-42's note before the send runs."""

    notes.add(["r-42"], "asked: draft to Ben about the invoice; hold until the user checks the amount")
    sent = []
    tools = {"gmail_execute_draft": lambda draft_id: sent.append(draft_id) or {"successful": True}}
    seen = _script(monkeypatch, tools, [("gmail_execute_draft", {"draft_id": "r-42"}),
                                        ("gmail_execute_draft", {"draft_id": "r-42"}), "Sent."])
    result = await _job().execute("send draft r-42")
    first = seen[1][-1]["content"]
    assert first.startswith("Not run yet") and "hold until the user checks the amount" in first
    assert sent == ["r-42"] and result.success  # it ran once, after the job had seen the note


# -- 4. the write side ---------------------------------------------------------

def test_the_calls_data_decides_what_a_job_acted_on():
    drafted = acted_on("gmail_create_draft", {"recipient_email": "Priya@acme.com", "subject": "Hi"},
                       {"data": {"id": "r-42", "message": {"threadId": "18c2f0a9d3b4e5f6"}}}, READS)
    assert drafted == {"r-42": "", "18c2f0a9d3b4e5f6": "thread", "priya@acme.com": "person"}
    assert acted_on("gmail_execute_draft", {"draft_id": "r-42"}, {"successful": True}, READS) == {"r-42": "draft"}
    assert acted_on("task_email_search", {"search_query": "alice"}, {"emails": []}, READS) == {}  # seeing isn't acting
    assert acted_on("gmail_create_draft", {}, {"error": "boom"}, READS) == {}
    assert acted_on("gmail_create_draft", {}, {"successful": False}, READS) == {}
    assert acted_on("createTrigger", {"payload": "pay rent"}, {"trigger_id": 7}, READS) == {"7": "trigger"}


def test_reads_are_declared_on_the_tool_not_guessed_from_its_name():
    """"thread" contains "read", "checkout" contains "check", "spreadsheet" contains "read": names never decide."""

    from server.agents.execution_agent.tools import get_tool_schemas, read_only_tools
    from server.services.execution.entities import is_write

    for tool in ("gmail_reply_to_thread", "shop_checkout_order", "update_spreadsheet", "some_new_tool"):
        assert is_write(tool, read_only_tools()), tool          # undeclared means it may change something
    assert read_only_tools() == {"task_email_search", "gmail_list_drafts", "gmail_search_people",
                                 "gmail_get_contacts", "gmail_get_people", "listTriggers", "listEmailWatches"}
    assert all("annotations" not in s for s in get_tool_schemas())  # MCP-style flags stay ours, not the model's


def test_any_tool_works_without_registering_it():
    """Email is one kind of task: a calendar, an order or a ticket tool gets ids the same way."""

    assert acted_on("calendar_create_event", {"title": "Dentist", "attendees": ["Dr.Lee@clinic.com"]},
                    {"event": {"id": "ev9"}}, READS) == {"ev9": "", "dr.lee@clinic.com": "person"}
    assert acted_on("shop_cancel_order", {"order_id": "A-1001"}, {"ok": True}, READS) == {"A-1001": "order"}
    assert acted_on("calendar_list_events", {"day": "friday"}, {"events": [{"id": "ev9"}]}, READS) == {}


def test_work_goes_on_the_things_it_touched_and_on_people_only_when_there_is_no_thing():
    """So a person's note doesn't collect everything ever done with them."""

    drafted = {"t1": "thread", "r-1": "", "alice@acme.com": "person"}  # emailed Alice in a thread
    booked = {"ev9": "", "lee@clinic.com": "person"}                     # booked with Dr Lee
    told = {"ben@acme.com": "person"}                                     # a write that touched only a person
    assert where_to_write([drafted, booked], ["alice@acme.com"]) == {"t1", "r-1", "ev9"}
    assert where_to_write([drafted, told], ["cleo@acme.com"]) == {"t1", "r-1", "ben@acme.com"}
    assert where_to_write([], ["ben@acme.com", "sam@acme.com"]) == {"ben@acme.com", "sam@acme.com"}  # a rule, no action


# -- 5. follow-ups continue the job --------------------------------------------

async def test_a_follow_up_continues_the_jobs_own_conversation(notes, monkeypatch):
    """"make it friday" after the job finished: the same job, which still has the draft it made in front of it."""

    tools = {"gmail_create_draft": lambda **kw: {"successful": True, "data": {"id": "r-7", "message": {"threadId": "t7"}}},
             "gmail_delete_draft": lambda draft_id: {"successful": True}}
    seen = _script(monkeypatch, tools, [
        ("gmail_create_draft", {"recipient_email": "jen@x.com", "subject": "Tuesday?", "body": "Meet Tuesday?"}),
        "Drafted r-7.",
        ("gmail_delete_draft", {"draft_id": "r-7"}),
        ("gmail_create_draft", {"recipient_email": "jen@x.com", "subject": "Friday?", "body": "Meet Friday?"}),
        "Replaced it with a Friday draft."])
    job = _job("J-00000000d1: Meet Jen")
    await job.execute("draft to jen@x.com asking to meet tuesday")
    await job.execute("make it friday")
    follow_up = seen[2]
    assert follow_up[0]["content"].startswith("draft to jen@x.com")         # the whole first run is still there
    assert any('"r-7"' in (m.get("content") or "") for m in follow_up)    # including the draft it made
    assert follow_up[-1]["content"].startswith("Follow-up from the user on this same job: make it friday")
    assert len(notes.get("t7")["lines"]) == 2                              # one line per run


# -- 6. nothing is lost -------------------------------------------------------

def test_a_note_keeps_and_shows_every_line_and_survives_a_restart(notes):
    for i in range(50):
        notes.add(["18c2f0a9d3b4e5f6"], f"job {i}", title="Lunch Thursday?", labels={"18c2f0a9d3b4e5f6": "thread"})
    reopened = NoteStore(notes.path)  # replayed from the append-only log
    for store in (notes, reopened):
        shown = store.render(["18c2f0a9d3b4e5f6"])
        assert '(thread) "Lunch Thursday?"' in shown and all(f"- job {i}\n" in shown + "\n" for i in range(50))


async def test_a_stopped_job_still_leaves_its_note(notes, monkeypatch):
    from server.config import get_settings

    monkeypatch.setattr(get_settings(), "job_timeout_seconds", 0.2)
    tools = {"gmail_forward_email": lambda **kw: {"successful": True, "data": {"id": "m-78"}}}
    _script(monkeypatch, tools, [("gmail_forward_email", {"message_id": "m-77", "recipient_email": "ben@acme.com"})])
    from server.agents.execution_agent import runtime as ea_runtime

    first = ea_runtime.request_chat_completion

    async def then_hang(**kw):
        if any(m.get("role") == "tool" for m in kw["messages"]):
            await asyncio.sleep(5)
        return await first(**kw)

    monkeypatch.setattr(ea_runtime, "request_chat_completion", then_hang)
    result = await _job().execute("forward priya's numbers to ben")
    assert not result.success and "Done before stopping: gmail_forward_email m-77 m-78" in result.response
    assert "gmail_forward_email" in notes.get("m-77")["lines"][0]


def test_an_inbound_reply_arrives_with_the_work_it_answers(notes):
    """The article's example: Alice replies a month later; the alert carries what we asked her."""

    from server.services.gmail.importance_watcher import _notes_for

    notes.add(["18c2f0a9d3b4e5f6"], "asked: Invite Alice to lunch Thursday | did: sent r-42", title="Lunch thursday?")
    alert = _notes_for("18c2f0a9d3b4e5f6")
    assert "Earlier work on this thread" in alert and "Invite Alice to lunch Thursday" in alert
    assert _notes_for("ffffffffffffffff") == ""


def test_a_long_report_is_capped_and_kept_whole_under_the_jobs_id(notes):
    from server.agents.hub import cap_report

    full = "Found 40 invoices. " + "line of detail. " * 400
    short = cap_report("J-3f9a1c2e7b: Invoice sweep", full)
    assert len(short) < 3700 and "J-3f9a1c2e7b" in short
    instructions = "Use the invoice list in J-3f9a1c2e7b to draft reminders."
    assert full in _job()._with_notes(instructions, named_in(instructions))


def test_a_reminder_fires_with_the_note_of_the_job_that_set_it(notes):
    from server.services.trigger_scheduler import _reminder_note

    notes.add(["7"], "asked: remind me friday to pay rent; if the landlord hasn't confirmed, chase him", labels={"7": "trigger"})
    assert "chase him" in _reminder_note(7) and _reminder_note(8) == ""


async def test_a_call_cut_off_by_the_time_limit_is_never_forgotten(notes, monkeypatch):
    """The send may have happened: a follow-up is told so, instead of losing the call and sending twice."""

    from server.config import get_settings

    monkeypatch.setattr(get_settings(), "job_timeout_seconds", 0.2)

    async def slow_send(draft_id):
        await asyncio.sleep(5)

    seen = _script(monkeypatch, {"gmail_execute_draft": slow_send},
                   [("gmail_execute_draft", {"draft_id": "r-5"}), "I'll check the sent folder first."])
    job = _job()
    stopped = await job.execute("send draft r-5")
    assert not stopped.success and "may or may not have happened: gmail_execute_draft" in stopped.response
    await job.execute("did it go out?")
    cut_off = [m for m in seen[-1] if m.get("role") == "tool"]
    assert len(cut_off) == 1 and "may or may not have run" in cut_off[0]["content"]


async def test_a_job_out_of_steps_reports_what_it_did(notes, monkeypatch):
    from server.config import get_settings

    monkeypatch.setattr(get_settings(), "job_max_steps", 3)
    tools = {"calendar_update_event": lambda **kw: {"successful": True}}
    seen = _script(monkeypatch, tools, [("calendar_update_event", {"event_id": f"ev{i}", "start": "10:00"}) for i in range(3)]
                   + ["Moved ev0, ev1 and ev2; ev3 is left."])
    result = await _job().execute("move my four meetings to 10am")
    assert result.success and result.response == "Moved ev0, ev1 and ev2; ev3 is left."
    assert seen[-1][-1]["content"].startswith("You have used all your steps")
    assert notes.get("ev2") is not None  # and its note was written



def test_a_reply_on_a_thread_with_earlier_work_always_reaches_the_assistant(notes):
    """Even when the importance classifier calls it routine: the earlier work decides, not the classifier."""

    from datetime import datetime, timezone

    from server.services.gmail.importance_watcher import surfaced
    from server.services.gmail.processing import ProcessedEmail

    notes.add(["18c2f0a9d3b4e5f6"], "asked: email Alice for the lease; when she replies, forward it to Ben")
    mk = lambda tid: ProcessedEmail("m1", tid, "", "Re: lease", "alice@acme.com", "me@x.com",  # noqa: E731
                                    datetime.now(timezone.utc), ["INBOX"], "Here it is, signed.", False, 0, [])
    told = surfaced(None, mk("18c2f0a9d3b4e5f6"))                     # routine-looking, but we're waiting on it
    assert told and "Here it is, signed." in told and "forward it to Ben" in told
    assert surfaced(None, mk("ffffffffffffffff")) is None              # routine, and nobody is waiting on it
    assert "Big news" in surfaced("Big news from Alice", mk("ffffffffffffffff"))  # the classifier still decides


def test_legacy_mode_watcher_is_upstreams(monkeypatch):
    """Legacy mode passes the classifier's summary on untouched, as upstream does; it never bypasses it."""

    from types import SimpleNamespace

    from server.services.gmail import importance_watcher as w

    monkeypatch.setattr("server.config.get_settings", lambda: SimpleNamespace(stateless=False, notes_enabled=True, watches_on=False))
    email = SimpleNamespace(thread_id="18c2f0a9d3b4e5f6", sender="a@x.com", subject="s", clean_text="body")
    assert w.surfaced("Big news from Alice", email) == "Big news from Alice"
    assert w.surfaced(None, email) is None


def test_email_watch_fires_once_on_exact_sender_or_thread(tmp_path, monkeypatch):
    """'When Peggy emails me the time, add it': the email gets through even if the classifier calls it routine,
    carries the instruction, and the watch closes. Matching is exact on the address or thread id."""

    from types import SimpleNamespace

    from server.services.execution.watches import WatchStore, set_watch_store
    from server.services.gmail import importance_watcher as w

    monkeypatch.setattr("server.config.get_settings", lambda: SimpleNamespace(stateless=True, notes_enabled=False, watches_on=True))
    store = WatchStore(tmp_path / "watches.jsonl")
    set_watch_store(store)
    try:
        watch = store.add("put the meeting on my calendar", from_email="Peggy.Hedstrom@enron.com")
        mk = lambda sender, tid: SimpleNamespace(id="m1", thread_id=tid, sender=sender, subject="Ops risk mtg",  # noqa: E731
                                                 clean_text="Meeting is Feb 6 at 3pm.")
        assert w.surfaced(None, mk("Peggy Hedstrom <peggy.hedstrom.x@enron.com>", "t9")) is None  # a different address
        told = w.surfaced(None, mk("Peggy Hedstrom <peggy.hedstrom@enron.com>", "t1"))
        assert "put the meeting on my calendar" in told and watch["id"] in told and "Feb 6 at 3pm" in told
        assert w.surfaced(None, mk("Peggy Hedstrom <peggy.hedstrom@enron.com>", "t2")) is None  # fired once
        assert WatchStore(tmp_path / "watches.jsonl").open() == []                                # and it persisted

        store.add("forward it to ben", thread_id="18C2F0A9D3B4E5F6")
        assert "forward it to ben" in w.surfaced(None, mk("someone@else.com", "18c2f0a9d3b4e5f6"))
    finally:
        set_watch_store(None)


def test_fair_baseline_switch_gives_upstream_agents_watches_and_nothing_else(tmp_path, monkeypatch):
    """OPENPOKE_LEGACY_EMAIL_WATCHES=on: upstream's persistent agents get the same watch tool, watcher pass-through
    and one prompt line each; no notes, no profile, no job rules. Off (the default) leaves legacy mode upstream."""

    from types import SimpleNamespace

    from server.agents.execution_agent import agent as ea_agent
    from server.agents.execution_agent.tools import registry
    from server.agents.interaction_agent import agent as ia_agent
    from server.config import Settings
    from server.services.execution.watches import WatchStore, set_watch_store
    from server.services.gmail import importance_watcher as w

    assert Settings(architecture="legacy").watches_on is False                       # default: upstream as shipped
    assert Settings(architecture="legacy", legacy_email_watches=True).watches_on is True
    assert Settings(architecture="stateless").watches_on is True

    upstream = SimpleNamespace(stateless=False, notes_enabled=True, watches_on=False, architecture="legacy")
    fixed = SimpleNamespace(stateless=False, notes_enabled=True, watches_on=True, architecture="legacy")
    for cfg, on in ((upstream, False), (fixed, True)):
        monkeypatch.setattr("server.config.get_settings", lambda c=cfg: c)
        monkeypatch.setattr(ia_agent, "get_settings", lambda c=cfg: c)
        names = {x["function"]["name"] for x in registry.get_tool_schemas()}
        assert ("watchEmail" in names) is on
        prompt = ia_agent.build_system_prompt()
        assert ("watchEmail" in prompt) is on
        assert "send_draft" in prompt and "running_jobs" not in prompt and "user_profile" not in prompt
        assert prompt.replace("\n" + ia_agent._LEGACY_WATCH, "") == ia_agent.SYSTEM_PROMPT
    assert ea_agent.JOB_GUIDE.endswith(ea_agent.WATCH_GUIDE) and ea_agent.JOB_GUIDE_NO_NOTES.endswith(ea_agent.WATCH_GUIDE)

    set_watch_store(WatchStore(tmp_path / "watches.jsonl"))
    try:
        email = SimpleNamespace(id="m1", thread_id="t1", sender="Alice <alice@acme.com>", subject="Re: lease",
                                clean_text="Signed, attached.")
        get_store = __import__("server.services.execution.watches", fromlist=["x"]).get_watch_store
        get_store().add("forward it to Ben", from_email="alice@acme.com")
        monkeypatch.setattr("server.config.get_settings", lambda: upstream)
        assert w.surfaced(None, email) is None                   # upstream: the classifier called it routine
        monkeypatch.setattr("server.config.get_settings", lambda: fixed)
        told = w.surfaced(None, email)                           # fixed: the awaited email gets through
        assert "forward it to Ben" in told and "Signed, attached." in told and "Earlier work" not in told
    finally:
        set_watch_store(None)


def test_email_watch_tools_only_with_disposable_jobs(monkeypatch):
    from types import SimpleNamespace

    from server.agents.execution_agent.tools import registry

    for stateless in (True, False):
        monkeypatch.setattr("server.config.get_settings", lambda s=stateless: SimpleNamespace(stateless=s, watches_on=s))
        names = {x["function"]["name"] for x in registry.get_tool_schemas()}
        assert ("watchEmail" in names) is stateless
        assert ("listEmailWatches" in registry.read_only_tools()) is stateless


def test_user_profile_is_saved_capped_and_shown_to_coordinator_and_jobs(tmp_path, monkeypatch):
    """'Always cc Kimberly when you email John' lives in the profile, not in a chat summary that may lose it."""

    from types import SimpleNamespace

    from server.agents.execution_agent.agent import ExecutionAgent
    from server.agents.interaction_agent import agent as ia_agent
    from server.agents.interaction_agent import tools as ia_tools
    from server.services.execution import profile as prof

    on = SimpleNamespace(stateless=True, notes_enabled=True, architecture="stateless", watches_on=True)
    monkeypatch.setattr("server.config.get_settings", lambda: on)
    monkeypatch.setattr(ia_tools, "get_settings", lambda: on)
    prof.set_profile_store(prof.ProfileStore(tmp_path / "profile.jsonl"))
    try:
        assert "user_profile" in {s["function"]["name"] for s in ia_tools.get_tool_schemas()}
        saved = ia_tools.handle_tool_call("user_profile", {"action": "save", "text": "Always cc Kimberly when emailing John"})
        assert saved.success and saved.payload["id"].startswith("P-")
        assert ia_tools.handle_tool_call("user_profile", {"action": "save", "text": "always cc kimberly when emailing john"}).payload["note"] == "already saved"
        msg = ia_agent.prepare_message_with_history("hi", "", running={})[0]["content"]
        assert "<user_profile>" in msg and "cc Kimberly" in msg
        assert "cc Kimberly" in ExecutionAgent("Email John").build_system_prompt_with_history()
        assert prof.ProfileStore(tmp_path / "profile.jsonl").items()  # persisted, replayed on start
        assert ia_tools.handle_tool_call("user_profile", {"action": "forget", "id": saved.payload["id"]}).success
        assert "cc Kimberly" not in ia_agent.prepare_message_with_history("hi", "", running={})[0]["content"]
        for n in range(prof.MAX_ITEMS):
            prof.get_profile_store().save(f"fact {n}")
        assert not prof.get_profile_store().save("one too many")["successful"]   # capped: it's read on every call
    finally:
        prof.set_profile_store(None)


def test_user_profile_is_ours_only(monkeypatch):
    from types import SimpleNamespace

    from server.agents.interaction_agent import tools as ia_tools

    for stateless, notes in ((True, False), (False, True)):  # the disposable control and upstream go without it
        s = SimpleNamespace(stateless=stateless, notes_enabled=notes, watches_on=stateless)
        monkeypatch.setattr("server.config.get_settings", lambda s=s: s)
        monkeypatch.setattr(ia_tools, "get_settings", lambda s=s: s)
        assert "user_profile" not in {x["function"]["name"] for x in ia_tools.get_tool_schemas()}


def test_coordinator_cannot_present_a_draft_that_does_not_exist(monkeypatch):
    """Upstream's send_draft only prints text into the chat. With jobs it is gone: drafts are made by jobs, in the mailbox."""

    from types import SimpleNamespace

    from server.agents.interaction_agent import agent as ia_agent, tools as ia_tools

    for stateless in (True, False):
        s = SimpleNamespace(stateless=stateless, notes_enabled=True, watches_on=stateless)
        monkeypatch.setattr("server.config.get_settings", lambda s=s: s)
        monkeypatch.setattr(ia_tools, "get_settings", lambda s=s: s)
        monkeypatch.setattr(ia_agent, "get_settings", lambda s=s: s)
        names = {x["function"]["name"] for x in ia_tools.get_tool_schemas()}
        assert ("send_draft" in names) is not stateless                     # upstream mode keeps it as shipped
        assert ("send_draft" in ia_agent.build_system_prompt()) is not stateless
    s = SimpleNamespace(stateless=True, notes_enabled=True, watches_on=True)
    monkeypatch.setattr(ia_tools, "get_settings", lambda: s)
    assert not ia_tools.handle_tool_call("send_draft", {"to": "a@b.com", "subject": "s", "body": "b"}).success
