"""Aggregate execution agent tool schemas and registries."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Set

from . import gmail, triggers, watches
from ..tasks import get_task_registry, get_task_schemas


def _watches_on() -> bool:
    from ....config import get_settings

    return get_settings().watches_on


def _declared() -> List[Dict[str, Any]]:
    # email watches belong to the user, like reminders; legacy (upstream) mode has none unless the
    # fair-baseline switch (OPENPOKE_LEGACY_EMAIL_WATCHES) turns them on
    return [*gmail.get_schemas(), *get_task_schemas(), *triggers.get_schemas(),
            *(watches.get_schemas() if _watches_on() else [])]


# Return OpenAI/OpenRouter-compatible tool schemas
def get_tool_schemas() -> List[Dict[str, Any]]:
    """Return OpenAI/OpenRouter-compatible tool schemas (annotations are ours, not sent to the model)."""

    return [{k: v for k, v in schema.items() if k != "annotations"} for schema in _declared()]


# Return Python callables for executing tools by name
def get_tool_registry(agent_name: str) -> Dict[str, Callable[..., Any]]:
    """Return Python callables for executing tools by name."""

    registry: Dict[str, Callable[..., Any]] = {}
    registry.update(gmail.build_registry(agent_name))
    registry.update(get_task_registry(agent_name))
    from ....config import get_settings

    # stateless jobs are disposable, so reminders belong to the user, not to a job
    registry.update(triggers.build_registry("assistant" if get_settings().stateless else agent_name))
    if get_settings().watches_on:
        registry.update(watches.build_registry())
    return registry


# Tools whose schema declares they only look (MCP's readOnlyHint); anything else is a write
def read_only_tools() -> Set[str]:
    return {s["function"]["name"] for s in _declared() if (s.get("annotations") or {}).get("readOnlyHint") is True}


__all__ = [
    "get_tool_registry",
    "read_only_tools",
    "get_tool_schemas",
]
