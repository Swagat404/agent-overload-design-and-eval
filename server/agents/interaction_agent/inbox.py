"""One writer for the conversation.

Upstream starts a fresh interaction-agent turn for every event: each user
message, each agent batch, each important-email alert. Nothing serializes them.
Two turns can read the same history at once, and both answer. The ``wait``
tool ("never show the user the same thing twice") is a prompt-level patch for
that race.

The inbox removes the race at the source. Every event is queued, and one
consumer runs one turn at a time. Whatever arrives during a turn is folded
into the next one, so a burst of N events costs one model turn, not N, and
the model sees them together and can answer them together.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable, List, Optional

from ...logging_config import logger


@dataclass(frozen=True)
class Event:
    kind: str  # "user" | "agent" (agent results, email alerts, trigger results)
    text: str


TurnFn = Callable[[List[Event]], Awaitable[None]]


class Inbox:
    def __init__(self, handle_turn: TurnFn):
        self._handle_turn = handle_turn
        self._queue: "asyncio.Queue[Event]" = asyncio.Queue()
        self._consumer: Optional[asyncio.Task] = None
        self.turns = 0
        self.busy = False

    async def post(self, event: Event) -> None:
        await self._queue.put(event)
        if self._consumer is None or self._consumer.done():
            self._consumer = asyncio.get_running_loop().create_task(self._consume())

    async def _consume(self) -> None:
        while not self._queue.empty():
            batch = [self._queue.get_nowait()]
            while not self._queue.empty():
                batch.append(self._queue.get_nowait())
            # identical alerts (same email surfaced twice) collapse to one
            batch = list(dict.fromkeys(batch))
            self.busy = True
            try:
                await self._handle_turn(batch)
            except Exception:  # one failed turn must not stop the coordinator: log it and keep serving
                logger.exception(f"Interaction turn failed; dropped {len(batch)} event(s)")
            finally:
                self.busy = False
                self.turns += 1

    async def idle(self) -> None:
        while self._consumer is not None and not self._consumer.done():
            await asyncio.sleep(0)
            await asyncio.wait({self._consumer})


__all__ = ["Event", "Inbox"]
