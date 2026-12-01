"""Run one WorkBench task through one OpenPoke checkout. Called by run.py in a fresh process.

The checkout under test comes first on PYTHONPATH, so ``server`` is that checkout's code: unmodified upstream
OpenPoke, or this fork in either mode. Its workers get WorkBench's tools instead of Gmail, each read tool
flagged read-only from WorkBench's own list of tools with side effects. Every call is recorded in
WorkBench's action format for its grader. Prints one JSON line: actions, replies, usage, error.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, List

MODEL_FIELDS = ("interaction_agent_model", "execution_agent_model", "execution_agent_search_model",
                "summarizer_model", "email_classifier_model")


def _metered(usage: Dict[str, float]):
    """The benchmarks' model client (evals/bench/llm.py: the same request, with prompt caching), metered."""

    from evals.bench.llm import request as cached

    async def request(**kw):
        for attempt in range(4):
            try:
                body = await cached(**kw)
                break
            except Exception as exc:
                transient = any(code in str(exc) for code in ("(429)", "(500)", "(502)", "(503)", "failed:"))
                if attempt == 3 or not transient:
                    usage["errors"] += 1
                    raise
                await asyncio.sleep(2 * (attempt + 1))
        u = body.get("usage") or {}
        usage["calls"] += 1
        usage["prompt"] += u.get("prompt_tokens", 0)
        usage["completion"] += u.get("completion_tokens", 0)
        usage["cost"] += float(u.get("cost") or 0)
        return body

    return request


def _oracle(usage: Dict[str, float], truth: List[str]):
    """A stand-in model for checking the plumbing: the coordinator hands the task to a job, and the job makes
    WorkBench's ground-truth calls through the installed tools. A correct harness then scores 100%."""

    import ast

    calls = []
    for action in truth:
        node = ast.parse(action, mode="eval").body
        name = ast.unparse(node.func).removesuffix(".func").replace(".", "_")
        calls.append((name, {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords}))

    def reply(content="", tool_calls=None):
        usage["calls"] += 1
        msg = {"content": content, **({"tool_calls": tool_calls} if tool_calls else {})}
        return {"choices": [{"message": msg}], "usage": {}}

    async def request(*, messages, tools=None, **_):
        names = {t["function"]["name"] for t in tools or []}
        done = any(m.get("role") == "tool" for m in messages)
        if "send_message_to_agent" in names:  # the coordinator
            if done:
                return reply("Done.")
            first = messages[0]["content"] if isinstance(messages[0]["content"], str) else ""
            if "<new_agent_message>" in first.rsplit("</running_jobs>", 1)[-1] or "agent_message" in first[-400:]:
                return reply("", [{"id": "u1", "type": "function", "function": {
                    "name": "send_message_to_user", "arguments": json.dumps({"message": "Done."})}}])
            return reply("", [{"id": "a1", "type": "function", "function": {
                "name": "send_message_to_agent", "arguments": json.dumps({"agent_name": "Task", "instructions": "Do it."})}}])
        if tools and not done and calls:  # a job: make the ground-truth calls
            return reply("", [{"id": f"t{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(kw)}}
                              for i, (n, kw) in enumerate(calls)])
        return reply("Done.")

    return request


def _install_tools(actions: List[str]) -> None:
    from src.evals.actions import convert_intermediate_step_to_function_call
    from src.evals.agent import _sanitized_tool_schemas
    from src.tools.toolkits import all_tools, tools_with_side_effects

    schemas, original = _sanitized_tool_schemas(all_tools)
    by_name = {t.name: t for t in all_tools}
    writes = {t.name for t in tools_with_side_effects}
    read_only = {s for s, name in original.items() if name not in writes}

    def wrap(tool):
        def call(**kwargs):
            actions.append(convert_intermediate_step_to_function_call(tool.name, kwargs))
            return tool.func(**kwargs)
        return call

    registry = {s: wrap(by_name[name]) for s, name in original.items()}
    import server.agents.execution_agent.runtime as rt

    rt.get_tool_registry = lambda agent_name=None: registry
    rt.get_tool_schemas = lambda: schemas
    if hasattr(rt, "read_only_tools"):  # this fork: the tools' own read-only flags
        rt.read_only_tools = lambda: set(read_only)


def _install_clock(now: datetime) -> None:
    """Every module's clock reads WorkBench's 'now', so prompts and logs agree with the task's date line."""

    def clock(fmt=None, **_):
        return now.strftime(fmt) if fmt else now

    for mod in list(sys.modules.values()):
        if mod and getattr(mod, "__name__", "").startswith("server") and hasattr(mod, "now_in_user_timezone"):
            mod.now_in_user_timezone = clock


async def _settle(timeout: float) -> None:
    loop = asyncio.get_running_loop()
    start = loop.time()
    while True:
        rest = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
        if not rest or loop.time() - start > timeout:
            for t in rest:
                t.cancel()
            return
        await asyncio.wait(rest, timeout=1)


async def main(arch: str, text: str, now: datetime, timeout: float) -> Dict[str, Any]:
    from server.config import get_settings

    settings = get_settings()
    for field in MODEL_FIELDS:
        setattr(settings, field, os.environ["WB_MODEL"])
    if hasattr(settings, "architecture"):  # this fork; unmodified upstream has no switch
        settings.architecture = "legacy" if arch == "legacy" else "stateless"
        settings.notes_enabled = arch == "ours"

    actions: List[str] = []
    usage = {"calls": 0, "prompt": 0, "completion": 0, "cost": 0.0, "errors": 0}
    _install_tools(actions)
    request = _metered(usage)
    if os.environ.get("WB_DRY"):  # plumbing check at no cost (see _oracle)
        request = _oracle(usage, json.loads(os.environ.get("WB_ORACLE", "[]")))
    for mod in list(sys.modules.values()):
        if mod and getattr(mod, "__name__", "").startswith("server") and hasattr(mod, "request_chat_completion"):
            mod.request_chat_completion = request
    _install_clock(now)

    error = ""
    try:
        if arch in ("ours", "disposable"):
            from server.agents import hub
            from server.agents.interaction_agent.inbox import Event

            await hub.get_inbox().post(Event("user", text))
        else:
            from server.agents.interaction_agent.runtime import InteractionAgentRuntime

            await InteractionAgentRuntime().execute(user_message=text)
        await _settle(timeout)
    except Exception as exc:  # recorded, never hidden
        error = f"{exc!r}"[:300]
    from server.services.conversation import get_conversation_log

    replies = [p for tag, _, p in get_conversation_log().iter_entries() if tag == "poke_reply"]
    return {"actions": actions, "replies": replies[-3:], "usage": usage, "error": error}


if __name__ == "__main__":
    import logging

    logging.disable(logging.CRITICAL)
    job = json.loads(sys.stdin.read())
    out = asyncio.run(main(job["arch"], job["text"], datetime.fromisoformat(job["now"]), job["timeout"]))
    print("WB_RESULT " + json.dumps(out))
