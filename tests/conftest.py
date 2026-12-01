import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key")


@pytest.fixture(autouse=True)
def _isolated_working_memory(tmp_path, monkeypatch):
    """Every test gets its own working memory: no test may write into the live assistant's server/data.

    A ConversationLog picks its working memory when it is created, so this is patched before any test builds one.
    """

    from server.services.conversation import log as conv_log
    from server.services.conversation.summarization import working_memory_log as wm_mod

    wm = wm_mod.WorkingMemoryLog(tmp_path / "working_memory.isolated.log")
    monkeypatch.setattr(conv_log, "_resolve_working_memory_log", lambda: wm)
    return wm


@pytest.fixture
def notes(tmp_path, monkeypatch):
    from server.agents.execution_agent import agent as ea_agent
    from server.config import get_settings
    from server.services.execution.log_store import ExecutionAgentLogStore
    from server.services.execution.notes import NoteStore, set_note_store

    logs = ExecutionAgentLogStore(tmp_path / "agents")  # jobs run in tests log here, not into server/data
    monkeypatch.setattr(ea_agent, "get_execution_agent_logs", lambda: logs)
    monkeypatch.setattr(get_settings(), "architecture", "stateless")
    monkeypatch.setattr(get_settings(), "notes_enabled", True)
    store = NoteStore(tmp_path / "notes.jsonl")
    set_note_store(store)
    yield store
    set_note_store(None)
