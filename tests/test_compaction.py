"""Compaction of the coordinator's chat by size, as Hermes Agent does (no model: a stand-in summarizer).

* By size, not message count: many short messages don't compact; one long one does.
* The newest messages stay word for word (like Hermes Agent's protect_last_n).
* The summary gets a budget: 20% of what it replaces, between 2k and 10k tokens.
* The summarizer is told the date and when each message happened, so it can drop what is past.
"""

import pytest

from server.services.conversation.summarization import summarizer
from server.services.conversation.summarization.state import LogEntry


@pytest.fixture
def chat(tmp_path, monkeypatch):
    from server.config import get_settings
    from server.services.conversation import log as conv_log
    from server.services.conversation.summarization import working_memory_log as wm_mod

    wm = wm_mod.WorkingMemoryLog(tmp_path / "working_memory.log")
    monkeypatch.setattr(conv_log, "_resolve_working_memory_log", lambda: wm)  # before the log is built: it reads this once
    convo = conv_log.ConversationLog(tmp_path / "conversation.log")
    monkeypatch.setattr(summarizer, "get_working_memory_log", lambda: wm)
    monkeypatch.setattr(summarizer, "_resolve_conversation_log", lambda: convo)
    monkeypatch.setattr(convo, "_notify_summarization", lambda: None)  # run it by hand here
    monkeypatch.setattr(get_settings(), "summary_trigger_tokens", 8000)
    monkeypatch.setattr(get_settings(), "summary_keep_last", 20)
    prompts = []

    async def fake_summarizer(prompt, model, api_key):
        prompts.append(prompt.messages[0]["content"])
        return "Pending & Follow-ups:\n- forward Alice's reply to Nina"

    monkeypatch.setattr(summarizer, "_call_openrouter", fake_summarizer)
    return convo, wm, prompts


async def test_compaction_is_triggered_by_size_not_by_message_count(chat):
    convo, wm, prompts = chat
    for i in range(150):                         # 150 short messages: far past upstream's 110, still small
        convo.record_user_message(f"ok {i}")
    assert await summarizer.summarize_conversation() is False and prompts == []
    convo.record_user_message("Here is the contract text: " + "clause. " * 5000)   # one long message
    for i in range(20):
        convo.record_reply(f"noted {i}")
    assert await summarizer.summarize_conversation() is True
    state = wm.load_summary_state()
    assert [e.payload for e in state.unsummarized_entries] == [f"noted {i}" for i in range(20)]  # newest 20 kept
    assert "forward Alice's reply to Nina" in state.summary_text
    assert await summarizer.summarize_conversation() is False  # nothing left to fold


async def test_the_summarizer_gets_a_budget_the_date_and_each_messages_time(chat):
    convo, wm, prompts = chat
    convo.record_user_message("Here is the contract text: " + "clause. " * 5000)
    for i in range(20):
        convo.record_reply(f"noted {i}")
    await summarizer.summarize_conversation()
    prompt = prompts[0]
    assert prompt.startswith("Current time (user's timezone): ") and "keep the whole briefing under about" in prompt
    assert "] (20" in prompt  # "[0] (2026-11-29 22:57:01) user message: ..."


def test_the_summary_budget_scales_with_what_it_replaces():
    entry = lambda chars: LogEntry("user_message", "x" * chars, 0)
    assert summarizer.summary_budget("", [entry(4_000)]) == 2_000            # floor
    assert 7_900 < summarizer.summary_budget("s" * 80_000, [entry(80_000)]) < 8_100  # 20% of ~40k tokens replaced
    assert summarizer.summary_budget("s" * 400_000, [entry(80_000)]) == 10_000  # ceiling
