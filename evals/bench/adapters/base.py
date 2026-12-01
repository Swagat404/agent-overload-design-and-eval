"""The adapter interface: how any assistant plugs into the benchmark."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional


@dataclass
class Call:
    tool: str
    args: Dict
    result: object


@dataclass
class PastTask:
    """One piece of routine prior work, in neutral form. Each adapter stores it the way its system would have."""

    at: datetime                 # when the user asked
    user: str                    # what the user said
    calls: List[Call]            # what the assistant did, with the apps' tool names
    report: str                  # what the worker reported back
    reply: str                   # what the assistant told the user
    title: str = ""              # a short name for the work (what a coordinator might call the job)
    request: str = ""            # the instructions the coordinator gave the worker
    done_at: datetime = None     # when it finished


@dataclass
class Arrival:
    """An email that just landed in the inbox (already added to the fake mailbox). Each system decides, with its
    own watcher, whether and how to tell the assistant about it."""

    id: str                      # message id
    thread_id: str
    subject: str
    sender: str                  # email address
    sender_name: str
    body: str


def tool_schemas() -> List[dict]:
    """Every fake app's tool schemas (OpenPoke's own Gmail schemas plus the calendar)."""

    from server.agents.execution_agent.tools.registry import get_tool_schemas

    from ..apps import Apps

    keep = {"task_email_search", "gmail_create_draft", "gmail_execute_draft", "gmail_reply_to_thread",
            "gmail_forward_email", "gmail_delete_draft", "gmail_list_drafts", "gmail_search_people", "gmail_get_contacts"}
    mail = [s for s in get_tool_schemas() if s["function"]["name"] in keep]
    return mail + Apps.calendar_schemas()


class Assistant(ABC):
    name: str = "assistant"

    @abstractmethod
    async def start(self, apps, home: Path) -> None:
        """Fresh state in ``home``. Use ``apps.tools()`` and ``tool_schemas()`` as the assistant's tool surface."""

    @abstractmethod
    async def load_history(self, past: List[PastTask]) -> None:
        """Store routine prior work in the system's own memory format (logs, notes, chat history, ...)."""

    @abstractmethod
    async def user(self, text: str, at: datetime) -> None:
        """The user sends a message at virtual time ``at`` (``apps.now`` is already set to it)."""

    @abstractmethod
    async def notify(self, email: Arrival, at: datetime) -> Optional[str]:
        """An email arrived. Run it through the system's own email watcher, as in real use. Return what the
        assistant was told, or None if the watcher let it pass silently."""

    @abstractmethod
    async def settle(self) -> List[str]:
        """Wait until the assistant is idle; return the messages it showed the user since the last call."""

    def watch(self, outbox: List) -> None:
        """Append (time.monotonic(), text) to ``outbox`` each time the user is sent a message."""

    async def stop(self) -> None:
        return None


__all__ = ["Arrival", "Assistant", "Call", "PastTask", "tool_schemas"]
