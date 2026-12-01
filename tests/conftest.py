import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key")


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
