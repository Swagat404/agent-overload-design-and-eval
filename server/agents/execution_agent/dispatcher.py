"""Run jobs: steering instead of queueing, results joined per request.

Upstream's ``ExecutionBatchManager`` holds a single global batch. Every job
joins whichever batch is open, and nothing is delivered until the batch is
empty. In practice:

* a 2-second lookup waits behind an unrelated 80-second search;
* under steady traffic the batch never empties, so nothing is delivered until
  each job's 90-second timeout;
* two jobs sent to the same agent run at once against the same log.

The dispatcher keeps the one property worth keeping, that parallel parts of a
single request reach the user as one answer, and scopes it correctly:

* **Per job:** a message for a job that is still running is handed to that
  job (``steer``), which reads it before its next step. A message sent while
  work runs is usually this kind of steering ("make it friday instead");
  queueing it behind the job, or starting a second job, produces stale or
  duplicate drafts. A message that lands after the job's last step
  continues the same job: its runtime keeps its conversation (see
  ``hub.py``), so the follow-up knows what the job already did. Both answers
  are delivered.
* **Per request:** results from one interaction turn are joined. They are
  delivered when every part is back, or ``join_seconds`` after the first part
  returns, whichever comes first. A straggler is delivered on its own when it
  lands.
* **Across requests:** independent. Nothing waits on unrelated work.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional, Set

from ...logging_config import logger
from .runtime import ExecutionResult

JOB_ID = re.compile(r"J-[0-9a-f]{10}", re.I)  # random, so ids never repeat across restarts

RunFn = Callable[[str, str, List[str]], Awaitable[ExecutionResult]]
DeliverFn = Callable[[List[ExecutionResult]], Awaitable[None]]


@dataclass
class _Request:
    expected: int = 0
    results: List[ExecutionResult] = field(default_factory=list)
    delivered: bool = False
    timer: Optional[asyncio.TimerHandle] = None


class Dispatcher:
    def __init__(self, run: RunFn, deliver: DeliverFn, *, join_seconds: float = 20.0, max_running: int = 4):
        self._run = run
        # at most this many jobs call the model at once; the rest wait their turn,
        # and a waiting job still collects corrections, which it reads when it starts
        self._slots = asyncio.Semaphore(max_running)
        self.max_running = max_running
        self._deliver = deliver
        self.join_seconds = join_seconds
        self._live: Dict[str, List[str]] = {}  # job key -> steering messages not yet read
        self._what: Dict[str, str] = {}         # job key -> what it was asked
        self._requests: Dict[str, _Request] = {}
        self._tasks: Set[asyncio.Task] = set()

    # -- public ------------------------------------------------------------
    @staticmethod
    def new_key(title: str) -> str:
        return f"J-{uuid.uuid4().hex[:10]}: {' '.join(title.split())[:60]}"

    def find_running(self, ref: str) -> Optional[str]:
        """The running job a reference names (its id, or its full key); None if it isn't running."""

        return find_key(ref, self._live)

    def submit(self, key: str, instructions: str, request_id: Optional[str] = None) -> "Optional[asyncio.Task[ExecutionResult]]":
        """Start a job under this key, or steer its live job (returns None then)."""

        if key in self._live:
            self._live[key].append(instructions)
            return None
        self._live[key] = []
        self._what[key] = instructions
        request_id = request_id or uuid.uuid4().hex
        self._requests.setdefault(request_id, _Request()).expected += 1
        task = asyncio.get_running_loop().create_task(self._job(key, instructions, request_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def running(self) -> Dict[str, str]:
        """Jobs running right now: key -> what each was asked. Bounded by concurrency, not history."""

        return {k: self._what.get(k, "") for k in self._live}

    async def drain(self) -> None:
        """Wait for every submitted job and pending delivery (tests, shutdown)."""

        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # -- internals ---------------------------------------------------------
    async def _job(self, key: str, instructions: str, request_id: str) -> ExecutionResult:
        steer = self._live[key]
        started = time.monotonic()
        try:
            async with self._slots:
                result = await self._attempt(key, instructions, steer)
                result.asked = instructions
                while steer:  # arrived after the job's last step: the same job continues its conversation
                    update = "\n".join(steer)
                    steer.clear()
                    more = await self._attempt(key, update, steer)
                    result = ExecutionResult(key, result.success and more.success,
                                             f"{result.response}\n\nThen, after the update \"{update}\": {more.response}",
                                             more.error or result.error)
                    result.asked = f"{instructions} / then: {update}"
        finally:
            self._live.pop(key, None)
            self._what.pop(key, None)
        logger.info(f"[{key}] finished in {time.monotonic() - started:.1f}s")
        await self._collect(request_id, result)
        return result

    async def _attempt(self, key: str, instructions: str, steer: List[str]) -> ExecutionResult:
        """One run of the job. Its time limit is the runtime's own, so a stopped job still reports what it did."""

        try:
            return await self._run(key, instructions, steer)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception(f"[{key}] execution failed")
            return ExecutionResult(key, False, f"Execution failed: {exc}", str(exc))

    async def _collect(self, request_id: str, result: ExecutionResult) -> None:
        req = self._requests[request_id]
        if req.delivered:  # straggler after the join deadline: deliver alone
            await self._send([result], request_id, final=len(req.results) + 1 >= req.expected)
            req.results.append(result)
            return
        req.results.append(result)
        if len(req.results) >= req.expected:
            await self._flush(request_id)
        elif req.timer is None:
            loop = asyncio.get_running_loop()
            req.timer = loop.call_later(self.join_seconds, lambda: self._spawn(self._flush(request_id)))

    async def _flush(self, request_id: str) -> None:
        req = self._requests.get(request_id)
        if req is None or req.delivered:
            return
        req.delivered = True
        if req.timer:
            req.timer.cancel()
        await self._send(list(req.results), request_id, final=len(req.results) >= req.expected)

    async def _send(self, results: List[ExecutionResult], request_id: str, *, final: bool) -> None:
        if final:
            self._requests.pop(request_id, None)
        await self._deliver(results)

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def find_key(ref: str, keys) -> Optional[str]:
    """The job key among ``keys`` that ``ref`` names: exactly its id, or the whole key."""

    ref = (ref or "").strip().lower()
    return next((k for k in keys if ref in (k.lower(), k.split(":", 1)[0].lower())), None)


__all__ = ["Dispatcher", "JOB_ID", "find_key"]
