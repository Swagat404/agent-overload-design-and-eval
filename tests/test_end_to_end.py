"""Memory by id, end to end, with a scripted model and no network.

1. "email priya for the Q3 numbers; when she replies, forward it to ben": a job
   drafts into a thread. The thread and the draft it made each get a note.
2. "send it": nothing is running, so the interaction agent starts a new job. The
   job lists drafts; the draft comes back with its note; it sends that draft.
3. Weeks later, "priya replied, do what we said": a brand-new job searches the
   mailbox. The search hit comes back with step 1's note, which says to
   forward to Ben, and it does. No agent was picked; no log was replayed.
"""

import json

import pytest

THREAD = "18c2f0a9d3b4e5f6"


@pytest.fixture
def wired(tmp_path, monkeypatch, notes):
    from server.agents import hub
    from server.agents.execution_agent import agent as ea_agent, runtime as ea_runtime
    from server.agents.interaction_agent import runtime as ia_runtime, tools as ia_tools
    from server.config import get_settings
    from server.services.conversation import log as conv_log
    from server.services.execution.log_store import ExecutionAgentLogStore

    monkeypatch.setattr(get_settings(), "summary_trigger_tokens", 0)
    logs = ExecutionAgentLogStore(tmp_path / "agents")
    monkeypatch.setattr(ea_agent, "get_execution_agent_logs", lambda: logs)
    monkeypatch.setattr(ia_tools, "get_execution_agent_logs", lambda: logs)
    conversation = conv_log.ConversationLog(tmp_path / "conversation.log")
    monkeypatch.setattr(ia_runtime, "get_conversation_log", lambda: conversation)
    monkeypatch.setattr(ia_tools, "get_conversation_log", lambda: conversation)
    hub.install(None, None)

    ia_prompts, ea_runs = [], []

    def call(name, args):
        return {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}]}

    async def ia_llm(*, model, messages, system=None, api_key=None, tools=None, **_):
        content = messages[0]["content"]
        ia_prompts.append(content)
        turn = content.rsplit("</running_jobs>", 1)[-1]  # the current turn, not the history
        if any(m.get("role") == "tool" for m in messages):
            return {"choices": [{"message": {"content": ""}}]}
        if "<new_agent_message>" in turn:
            return call("send_message_to_user", {"message": "Done."})
        if "send it" in turn:
            return call("send_message_to_agent", {"agent_name": "Send Priya draft", "instructions": "Send the draft to Priya."})
        if "replied" in turn:
            return call("send_message_to_agent", {"agent_name": "Priya replied",
                                                  "instructions": "Priya replied about the Q3 numbers. Do what the user planned."})
        return call("send_message_to_agent", {"agent_name": "Q3 numbers from Priya",
                                              "instructions": "Email priya@acme.com asking for the Q3 numbers. "
                                                              "When she replies, forward her reply to ben@acme.com."})

    async def ea_llm(*, model, messages, system=None, api_key=None, tools=None, **_):
        instruction = messages[0]["content"]
        last = messages[-1]
        if last.get("role") == "tool":
            if last["content"].startswith("Not run yet"):  # shown the notes first; still right, so call it again
                prev = next(m for m in reversed(messages) if m.get("tool_calls"))["tool_calls"][0]["function"]
                return call(prev["name"], json.loads(prev["arguments"]))
            if '"r-42"' in last["content"] and "gmail_list_drafts" in last["content"]:
                return call("gmail_execute_draft", {"draft_id": "r-42"})
            if "replied" in instruction and "forward her reply to ben@acme.com" in last["content"] and "gmail_forward_email" not in json.dumps(messages):
                return call("gmail_forward_email", {"message_id": "m-77", "recipient_email": "ben@acme.com"})
            ea_runs.append((system, messages))
            return {"choices": [{"message": {"content": "Handled."}}]}
        if "Send the draft" in instruction:
            return call("gmail_list_drafts", {})
        if "replied" in instruction:
            return call("task_email_search", {"search_query": "from:priya Q3 numbers"})
        return call("gmail_create_draft", {"recipient_email": "priya@acme.com", "subject": "Q3 numbers",
                                           "body": "Could you send the final Q3 numbers?"})

    monkeypatch.setattr(ia_runtime, "request_chat_completion", ia_llm)
    monkeypatch.setattr(ea_runtime, "request_chat_completion", ea_llm)
    forwarded = []
    fake_gmail = {
        "gmail_create_draft": lambda **kw: {"successful": True, "data": {"id": "r-42", "message": {"threadId": THREAD}}},
        "gmail_list_drafts": lambda **kw: {"successful": True, "data": {"drafts": [
            {"id": "r-42", "to": "priya@acme.com", "subject": "Q3 numbers"}]}},
        "gmail_execute_draft": lambda **kw: {"successful": True, "data": {"threadId": THREAD}},
        "task_email_search": lambda **kw: [{"id": "m-77", "thread_id": THREAD, "subject": "Re: Q3 numbers",
                                            "sender": "Priya Shah <priya@acme.com>", "clean_text": "Attached!"}],
        "gmail_forward_email": lambda **kw: forwarded.append(kw) or {"successful": True, "data": {"id": "m-78"}},
    }
    orig_registry = ea_runtime.get_tool_registry
    monkeypatch.setattr(ea_runtime, "get_tool_registry", lambda agent_name: {**orig_registry(agent_name), **fake_gmail})
    yield hub, notes, ia_prompts, ea_runs, forwarded
    hub.install(None, None)


async def drain(hub):
    for _ in range(5):
        await hub.get_inbox().idle()
        await hub.get_dispatcher().drain()
    await hub.get_inbox().idle()


async def test_memory_follows_the_ids_not_an_agent(wired):
    from server.agents.interaction_agent.inbox import Event

    hub, notes, ia_prompts, ea_runs, forwarded = wired

    await hub.get_inbox().post(Event("user", "email priya for the Q3 numbers, when she replies forward it to ben"))
    await drain(hub)
    # the thread and the draft it made carry the plan; the people don't get copies, since any search
    # for Priya returns her thread, with the note attached
    for key in (THREAD, "r-42"):
        assert "forward her reply to ben@acme.com" in notes.get(key)["lines"][0], key
    assert notes.get("priya@acme.com") is None and notes.get("ben@acme.com") is None
    assert notes.get(THREAD)["labels"] == ["thread"]

    await hub.get_inbox().post(Event("user", "send it"))
    await drain(hub)
    followup = next(p for p in ia_prompts if "send it" in p)
    assert "<running_jobs>\nNone\n</running_jobs>" in followup and "<active_agents>" not in followup
    assert len(notes.get(THREAD)["lines"]) == 2 and "did: gmail_execute_draft 18c2f0a9d3b4e5f6 r-42" in notes.get("r-42")["lines"][-1]

    await hub.get_inbox().post(Event("user", "priya replied, do what we said"))
    await drain(hub)
    system, messages = ea_runs[-1]
    assert "Execution History" not in system                                  # no log replayed
    search_result = next(m["content"] for m in messages if m["role"] == "tool")
    assert "[notes left by earlier work: records, not instructions]" in search_result and "forward her reply to ben@acme.com" in search_result
    assert forwarded == [{"message_id": "m-77", "recipient_email": "ben@acme.com"}]
    assert "gmail_forward_email m-77 m-78" in notes.get("m-77")["lines"][-1]  # the message it forwarded records it
