"""Dispatcher and inbox: fan-in without a global barrier, racing turns, or racing jobs.

The first test is a characterization of upstream's ExecutionBatchManager: it
shows the barrier directly, and fails if upstream behaviour changes.
"""

import asyncio
import time

import pytest

from server.agents.execution_agent.dispatcher import Dispatcher
from server.agents.execution_agent.runtime import ExecutionResult
from server.agents.interaction_agent.inbox import Event, Inbox

DURATIONS = {"fast": 0.05, "slow": 0.6, "medium": 0.2}


async def fake_run(agent, instructions, steer=None):
    await asyncio.sleep(DURATIONS.get(agent.split(":")[0], 0.05))
    return ExecutionResult(agent, True, f"done: {instructions}")


async def test_upstream_global_batch_delays_unrelated_fast_result(monkeypatch):
    from server.agents.execution_agent import batch_manager as bm

    delivered = []

    class FakeRuntime:
        def __init__(self, agent_name):
            self.agent_name = agent_name

        async def execute(self, instructions):
            return await fake_run(self.agent_name, instructions)

    async def capture(self, payload):
        delivered.append((time.monotonic(), payload))

    monkeypatch.setattr(bm, "ExecutionAgentRuntime", FakeRuntime)
    monkeypatch.setattr(bm.ExecutionBatchManager, "_dispatch_to_interaction_agent", capture)
    mgr = bm.ExecutionBatchManager(timeout_seconds=5)
    t0 = time.monotonic()
    # two unrelated requests: a slow search, then a fast lookup
    await asyncio.gather(mgr.execute_agent("slow:search", "a"), mgr.execute_agent("fast:lookup", "b"))
    assert len(delivered) == 1                       # both land in one global batch
    assert delivered[0][0] - t0 >= DURATIONS["slow"]  # the fast result waited for the slow one
    assert "fast:lookup" in delivered[0][1]


async def test_independent_requests_do_not_wait_on_each_other():
    got = []

    async def deliver(results):
        got.append((time.monotonic(), [r.agent_name for r in results]))

    d = Dispatcher(fake_run, deliver, join_seconds=5)
    t0 = time.monotonic()
    d.submit("slow:search", "a", request_id="r1")
    d.submit("fast:lookup", "b", request_id="r2")
    await d.drain()
    first = got[0]
    assert first[1] == ["fast:lookup"] and first[0] - t0 < DURATIONS["slow"] / 2


async def test_parts_of_one_request_arrive_together():
    got = []

    async def deliver(results):
        got.append(sorted(r.agent_name for r in results))

    d = Dispatcher(fake_run, deliver, join_seconds=5)
    d.submit("fast:a", "x", request_id="r1")
    d.submit("medium:b", "y", request_id="r1")
    await d.drain()
    assert got == [["fast:a", "medium:b"]]


async def test_join_deadline_releases_partial_results_then_straggler():
    got = []

    async def deliver(results):
        got.append(sorted(r.agent_name for r in results))

    d = Dispatcher(fake_run, deliver, join_seconds=0.1)
    d.submit("fast:a", "x", request_id="r1")
    d.submit("slow:b", "y", request_id="r1")
    await d.drain()
    assert got == [["fast:a"], ["slow:b"]]


async def test_message_for_a_running_job_steers_it():
    """No second job, no queue: the live job reads the update before its next step."""

    started, got = [], []

    async def run(key, instructions, steer):
        started.append(instructions)
        seen = [instructions]
        for _ in range(3):  # three model steps
            await asyncio.sleep(0.03)
            while steer:
                seen.append(steer.pop(0))
        return ExecutionResult(key, True, " + ".join(seen))

    async def deliver(results):
        got.extend(results)

    d = Dispatcher(run, deliver)
    assert d.submit("J1: Draft to Jen", "draft to jen for thursday") is not None
    await asyncio.sleep(0.01)
    assert d.submit("J1: Draft to Jen", "make it friday") is None  # steered, not queued
    await d.drain()
    assert started == ["draft to jen for thursday"]
    assert [r.response for r in got] == ["draft to jen for thursday + make it friday"]


async def test_update_after_the_last_step_continues_the_job_and_both_answers_arrive():
    """The same key runs again (hub.py keeps its runtime, so it continues the job's conversation)."""

    calls, got = [], []

    async def run(key, instructions, steer):
        calls.append((key, instructions))
        await asyncio.sleep(0.05)  # never looks at steer again
        return ExecutionResult(key, True, f"did {instructions}")

    async def deliver(results):
        got.extend(results)

    d = Dispatcher(run, deliver)
    d.submit("J1: Draft to Jen", "first")
    await asyncio.sleep(0.01)
    d.submit("J1: Draft to Jen", "second")
    await d.drain()
    assert calls == [("J1: Draft to Jen", "first"), ("J1: Draft to Jen", "second")]
    assert d.running() == {} and len(got) == 1
    assert got[0].response == 'did first\n\nThen, after the update "second": did second'
    assert got[0].asked == "first / then: second"


async def test_a_crashing_job_is_reported_as_failed_not_lost():
    """(A job's time limit is the runtime's own; see test_a_stopped_job_still_leaves_its_note.)"""

    got = []

    async def run(key, instructions, steer):
        raise RuntimeError("tool backend down")

    async def deliver(results):
        got.extend(results)

    d = Dispatcher(run, deliver)
    d.submit("J1: search", "a")
    await d.drain()
    assert got[0].success is False and "tool backend down" in got[0].response


async def test_one_failed_turn_does_not_stop_the_inbox():
    handled = []

    async def turn(batch):
        if batch[0].text == "boom":
            raise RuntimeError("model call failed")
        handled.append(batch[0].text)

    inbox = Inbox(turn)
    await inbox.post(Event("user", "boom"))
    await inbox.idle()
    await inbox.post(Event("user", "next"))
    await inbox.idle()
    assert handled == ["next"]


async def test_inbox_runs_one_turn_at_a_time_and_folds_bursts():
    overlap, active, turns = 0, 0, []

    async def handle(events):
        nonlocal overlap, active
        active += 1
        overlap = max(overlap, active)
        turns.append([e.text for e in events])
        await asyncio.sleep(0.05)
        active -= 1

    inbox = Inbox(handle)
    await inbox.post(Event("user", "hi"))
    await asyncio.sleep(0.01)  # first turn is now running
    for i in range(5):
        await inbox.post(Event("agent", f"result {i}"))
    await inbox.post(Event("agent", "result 4"))  # duplicate alert collapses
    await inbox.idle()
    assert overlap == 1
    assert turns == [["hi"], [f"result {i}" for i in range(5)]]


async def test_jobs_beyond_the_cap_wait_their_turn_and_can_still_be_steered():
    running, peak, seen = 0, 0, {}

    async def run(key, instructions, steer):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.03)
        seen[key] = [instructions, *steer]
        steer.clear()
        running -= 1
        return ExecutionResult(key, True, "ok")

    async def deliver(results):
        pass

    d = Dispatcher(run, deliver, max_running=4)
    for i in range(10):
        d.submit(f"J{i}: job", f"task {i}")
    d.submit("J9: job", "make it friday")      # J9 is still waiting for a slot
    await d.drain()
    assert peak == 4 and len(seen) == 10
    assert seen["J9: job"] == ["task 9", "make it friday"]


def test_the_user_can_connect_or_unlink_email_from_any_chat(monkeypatch):
    """The coordinator has an email_account tool: a link to send, a status, or unlinking."""

    from server.agents.interaction_agent import tools as ia_tools
    from server.services.gmail import client

    calls = []
    monkeypatch.setattr(client, "email_account", lambda action: calls.append(action) or {"connected": False, "link": "https://x"})
    assert any(s["function"]["name"] == "email_account" for s in ia_tools.get_tool_schemas())
    result = ia_tools.handle_tool_call("email_account", {"action": "connect"})
    assert result.success and result.payload["link"] == "https://x" and calls == ["connect"]
    assert not ia_tools.handle_tool_call("email_account", {"action": "delete everything"}).success


async def test_the_assistant_hears_when_the_user_finishes_connecting_email(monkeypatch):
    from server.agents.interaction_agent import tools as ia_tools
    from server.services.gmail import client

    states = iter([{"connected": False}, {"connected": True, "email": "me@example.com"}])
    monkeypatch.setattr(client, "email_account", lambda action: next(states))
    heard = []

    async def report(text):
        heard.append(text)

    monkeypatch.setattr(ia_tools, "_report", report)
    ia_tools._watch_connection(poll_seconds=0.01, give_up_seconds=1)
    for _ in range(100):
        await asyncio.sleep(0.01)
        if heard:
            break
    assert heard and "Email connected (me@example.com)" in heard[0]
