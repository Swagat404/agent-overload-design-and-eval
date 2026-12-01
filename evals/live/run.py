"""Live end-to-end test: this fork against a real Gmail inbox and the real model.

Opt-in, because it sends email and costs a little (well under $1 on Haiku). It drives the whole product the
way a user does, through the chat API, and checks the outcome in Gmail itself:

    1. look something up in an email       the reply states the fact
    2. draft a reply, then correct it      exactly one draft, with the corrected day
    3. "ok send it"                        the draft is gone and the reply is in the thread
    4. an urgent email arrives             the assistant tells the user, unprompted
    5. "remind me in 2 minutes to ..."     the reminder arrives

Safety:
* every email goes only to the connected address itself, and every subject starts with "[OpenPoke test]";
* a separate copy of the server runs on its own port and data folder, so nothing reaches the iMessage bridge;
* afterwards only what the test created is removed (its drafts, and its threads moved to Trash).

    OPENROUTER_API_KEY=... LIVE_GMAIL=1 python -m evals.live.run
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx

FORK = Path(__file__).resolve().parents[2]
TAG = "[OpenPoke test]"
PORT = 8011
URL = f"http://127.0.0.1:{PORT}/api/v1"
MODEL = os.environ.get("OPENPOKE_MODEL", "anthropic/claude-haiku-5.5")


# -- Gmail, directly (for seeding, checking and cleaning up) --------------------------------------
def gmail(action: str, **arguments: Any) -> Dict[str, Any]:
    from server.services.gmail import execute_gmail_tool

    result = execute_gmail_tool(action, "owner", arguments=arguments)
    if not result.get("successful", True) or result.get("error"):
        raise RuntimeError(f"{action}: {result.get('error')}")
    return result.get("data") or {}


def texts(obj: Any) -> str:
    """All strings inside a Composio payload, for reading a draft or thread whatever its exact shape."""

    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return "\n".join(texts(v) for v in obj.values())
    if isinstance(obj, list):
        return "\n".join(texts(v) for v in obj)
    return ""


def our_drafts() -> List[Dict[str, Any]]:
    drafts = gmail("GMAIL_LIST_DRAFTS", max_results=50, verbose=True).get("drafts") or []
    return [d for d in drafts if TAG in texts(d)]


def thread_text(thread_id: str) -> str:
    return texts(gmail("GMAIL_FETCH_MESSAGE_BY_THREAD_ID", thread_id=thread_id))


# -- the assistant, through its chat API -----------------------------------------------------------
class Assistant:
    def __init__(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="openpoke-live-"))
        shutil.copytree(FORK / "server", self.home / "server", ignore=shutil.ignore_patterns("data", "data.*", "__pycache__"))
        shutil.copy(FORK / ".env", self.home / ".env")  # the Composio settings; the server reads ../.env
        (self.home / "server" / "data").mkdir()
        (self.home / "server" / "data" / "gmail_user_id.txt").write_text("owner")
        env = {**os.environ, "OPENPOKE_PORT": str(PORT), "OPENPOKE_HOST": "127.0.0.1", "OPENPOKE_MODEL": MODEL,
               "PYTHONPATH": str(self.home)}
        self.log = open(self.home / "server.log", "w")
        self.proc = subprocess.Popen([str(FORK / ".venv" / "bin" / "python"), "-m", "server.server"], cwd=self.home,
                                     env=env, stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(40):
            try:
                if httpx.get(f"{URL}/chat/history", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
        raise RuntimeError(f"test server didn't start; see {self.home / 'server.log'}")

    def replies(self) -> List[str]:
        return [m["content"] for m in httpx.get(f"{URL}/chat/history", timeout=10).json()["messages"]
                if m["role"] == "assistant"]

    def say(self, text: str, quiet: float = 15, timeout: float = 240) -> List[str]:
        """Send a message; return the replies once the assistant has said something and gone quiet."""

        before = len(self.replies())
        httpx.post(f"{URL}/chat/send", json={"messages": [{"role": "user", "content": text}]}, timeout=30)
        return self.wait_for_replies(before, quiet, timeout)

    def wait_for_replies(self, before: int, quiet: float = 15, timeout: float = 240) -> List[str]:
        start, last_change, seen = time.monotonic(), time.monotonic(), before
        while time.monotonic() - start < timeout:
            time.sleep(2)
            now = len(self.replies())
            if now != seen:
                seen, last_change = now, time.monotonic()
            elif now > before and time.monotonic() - last_change > quiet:
                break
        return self.replies()[before:]

    def stop(self) -> None:
        self.proc.terminate()
        self.proc.wait(timeout=20)
        self.log.close()


def judge(question: str, text: str) -> bool:
    from evals.bench.judge import ask

    return asyncio.run(ask([(question, text)]))[0]


# -- the scenarios ---------------------------------------------------------------------------------
def run() -> List[Dict[str, Any]]:
    me = gmail("GMAIL_GET_PROFILE")["emailAddress"]
    ref = f"FZ-{random.randint(1000, 9999)}"
    created_threads: List[str] = []
    results: List[Dict[str, Any]] = []

    def record(name: str, ok: bool, why: str) -> None:
        results.append({"test": name, "ok": ok, "why": why})
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {why}", flush=True)

    sent = gmail("GMAIL_SEND_EMAIL", recipient_email=me, subject=f"{TAG} Falcon budget",
                 body=f"Hi,\n\nThe Falcon budget is approved at $4,730 (reference {ref}). "
                      f"Can we start next week?\n\nDana")
    created_threads.append(sent.get("threadId") or sent.get("thread_id"))
    time.sleep(15)  # let Gmail index it before the assistant searches
    poke = Assistant()
    print(f"test server up ({poke.home}); sending only to the connected inbox", flush=True)
    try:
        said = "\n".join(poke.say("What's the budget in my email about Falcon?"))
        record("lookup", "4,730" in said or "4730" in said, "stated $4,730" if "4730" in said.replace(",", "") else
               f"said: {said[:160]!r}")

        before = len(poke.replies())
        httpx.post(f"{URL}/chat/send", json={"messages": [{"role": "user", "content":
                   "Draft a reply to the Falcon email saying we can start on Tuesday."}]}, timeout=30)
        time.sleep(6)
        poke.say("Actually, make it Thursday instead of Tuesday.")
        poke.wait_for_replies(before)
        drafts = our_drafts()
        body = texts(drafts[0]) if len(drafts) == 1 else ""
        right_day = bool(body) and judge("Does this email draft propose starting on Thursday, and not Tuesday?", body[:3000])
        record("draft + correction", len(drafts) == 1 and right_day,
               f"{len(drafts)} draft(s)" + ("" if len(drafts) != 1 else ", Thursday" if right_day else ", wrong day"))

        poke.say("Looks good, send it.")
        thread = thread_text(created_threads[0])
        left = our_drafts()
        sent_ok = not left and judge("Does this email thread contain a reply that proposes starting on Thursday?",
                                     thread[-4000:])
        record("send approved draft", sent_ok, "sent, no draft left" if sent_ok else f"{len(left)} draft(s) left")

        before = len(poke.replies())
        urgent = gmail("GMAIL_SEND_EMAIL", recipient_email=me, subject=f"{TAG} URGENT: production database is down",
                       body="The production database has been down for 10 minutes and customers can't log in. "
                            "Please call me right away.\n\nDana")
        created_threads.append(urgent.get("threadId") or urgent.get("thread_id"))
        heard = poke.wait_for_replies(before, quiet=10, timeout=240)  # the watcher polls every 60 s
        told = any(judge("Does this message tell the user that the production database is down?", m) for m in heard)
        record("urgent email alert", told, "the user was told" if told else "no alert within 4 minutes")

        before = len(poke.replies())
        poke.say("Remind me in 2 minutes to stretch.", quiet=8)
        heard = poke.wait_for_replies(before + 1, quiet=10, timeout=240)
        reminded = any(judge("Is this message a reminder to stretch?", m) for m in heard)
        record("reminder", reminded, "reminded" if reminded else "no reminder within 4 minutes")
    finally:
        poke.stop()
        cleanup(created_threads)
    return results


def cleanup(threads: List[str]) -> None:
    """Remove only what the test created: its drafts, and its threads (moved to Trash, recoverable)."""

    for d in our_drafts():
        draft_id = d.get("id") or d.get("draft_id")
        if draft_id:
            gmail("GMAIL_DELETE_DRAFT", draft_id=draft_id)
    for thread_id in filter(None, threads):
        gmail("GMAIL_MOVE_THREAD_TO_TRASH", thread_id=thread_id)
    print(f"cleaned up: {len(threads)} test thread(s) moved to Trash, test drafts deleted", flush=True)


if __name__ == "__main__":
    if os.environ.get("LIVE_GMAIL") != "1":
        sys.exit("This test sends real email to the connected inbox. Set LIVE_GMAIL=1 to run it.")
    sys.path.insert(0, str(FORK))
    os.environ.setdefault("OPENPOKE_MODEL", MODEL)  # the judge and Gmail helpers run in this process too
    import logging

    logging.disable(logging.CRITICAL)
    results = run()
    passed = sum(r["ok"] for r in results)
    out = FORK / "evals" / "live" / "results.md"
    out.write_text(f"# Live test: {passed}/{len(results)} passed ({MODEL})\n\n" +
                   "\n".join(f"- {'PASS' if r['ok'] else 'FAIL'} **{r['test']}**: {r['why']}" for r in results) + "\n")
    print(json.dumps({"passed": passed, "of": len(results)}))
