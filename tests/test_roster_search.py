"""The search baseline: OpenPoke's own suggested fix (semantic search over agent descriptions), behind a switch."""

from types import SimpleNamespace


def test_roster_search_lists_all_by_default_and_the_k_closest_when_on(monkeypatch):
    from server.agents.interaction_agent import agent as ia_agent
    from server.agents.interaction_agent import tools as ia_tools
    from server.services.execution import roster_search

    names = ["Email to Alice", "Dentist booking", "Q3 budget"]
    roster = SimpleNamespace(load=lambda: None, get_agents=lambda: list(names))
    logs = SimpleNamespace(iter_entries=lambda name: iter([("agent_request", "", f"first request of {name}")]))
    monkeypatch.setattr(ia_agent, "get_agent_roster", lambda: roster)
    monkeypatch.setattr(ia_tools, "get_execution_agent_logs", lambda: logs)

    def fake_embed(texts):  # a direction per topic: no network in tests
        for t in texts:
            low = t.lower()
            roster_search._cache[t] = [float("alice" in low or "lunch" in low), float("dentist" in low), float("budget" in low)]

    monkeypatch.setattr(roster_search, "_embed", fake_embed)

    settings = SimpleNamespace(legacy_roster_top_k=0)
    monkeypatch.setattr(ia_agent, "get_settings", lambda: settings)
    assert ia_agent._render_active_agents("did alice reply about lunch?").count("<agent ") == 3  # default: all

    settings.legacy_roster_top_k = 1
    shown = ia_agent._render_active_agents("did alice reply about lunch?")
    assert shown.count("<agent ") == 1 and "Email to Alice" in shown
