"""Email watch tools: a trigger that fires on an incoming email instead of at a time."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from server.services.execution.watches import get_watch_store

_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "watchEmail",
            "description": (
                "Act when an email arrives: 'when my landlord emails the move-out date', 'when the contractor replies, forward it to my partner'. "
                "Give the sender's exact address (look it up first) and/or the thread_id of an email you sent. When a "
                "matching email arrives, the assistant is told, with this instruction, even if the email looks "
                "routine. Fires once."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "instruction": {"type": "string", "description": "What to do when the email arrives, in the user's terms."},
                    "from_email": {"type": "string", "description": "The sender's exact email address."},
                    "thread_id": {"type": "string", "description": "The thread id a reply would arrive on."},
                },
                "required": ["instruction"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancelEmailWatch",
            "description": "Stop waiting for an email (the user changed their mind).",
            "parameters": {
                "type": "object",
                "properties": {"watch_id": {"type": "string", "description": "The W-... id watchEmail returned."}},
                "required": ["watch_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "annotations": {"readOnlyHint": True},  # only looks (MCP tool annotation)
        "function": {
            "name": "listEmailWatches",
            "description": "List the emails the assistant is waiting for.",
            "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        },
    },
]


def get_schemas() -> List[Dict[str, Any]]:
    return _SCHEMAS


def _watch(instruction: str, from_email: Optional[str] = None, thread_id: Optional[str] = None) -> Dict[str, Any]:
    try:
        w = get_watch_store().add(instruction, from_email=from_email, thread_id=thread_id)
    except ValueError as exc:
        return {"successful": False, "error": str(exc)}
    return {"successful": True, "data": {"watch_id": w["id"], "on": w["on"]}}


def _cancel(watch_id: str) -> Dict[str, Any]:
    ok = get_watch_store().close(str(watch_id))
    return {"successful": True} if ok else {"successful": False, "error": f"No open watch {watch_id}"}


def _list() -> Dict[str, Any]:
    return {"successful": True, "data": {"watches": [
        {"watch_id": w["id"], "on": w["on"], "instruction": w["instruction"]} for w in get_watch_store().open()]}}


def build_registry() -> Dict[str, Callable[..., Any]]:
    return {"watchEmail": _watch, "cancelEmailWatch": _cancel, "listEmailWatches": _list}


__all__ = ["build_registry", "get_schemas"]
