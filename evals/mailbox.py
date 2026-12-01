"""A fake Gmail that both architectures act on, and that records what they did.

The tools have the same names and arguments as upstream's Composio tools. The
mailbox is the ground truth for grading: drafts created, drafts sent, replies,
and who each one went to. Prose is never graded; actions are.

Search is keyword search over each message's participants, subject and body
(``from:``, ``to:`` and ``subject:`` filters honoured, other Gmail operators
ignored). Like Gmail's messages.list, which OpenPoke's search calls through
Composio, it returns messages, not threads: those that match reasonably well
(at least half the best score), newest first, 10 at most (OpenPoke's default).
Identical for every system under test.

``at_hours`` is the mailbox's clock: messages the assistant sends are stamped
that many hours before "now", so a turn can be played at any point in the past.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

from .world import ME, Contact, Msg, Task

_STOP = {"the", "a", "an", "to", "of", "and", "or", "for", "on", "in", "re", "about", "from", "with", "is", "my",
         "me", "any", "did", "has", "have", "email", "emails", "mail", "message", "thread", "reply", "replied",
         "latest", "recent", "subject", "fw", "fwd"}
_OP = re.compile(r'(-?)(from|to|subject|in|is|label|newer_than|older_than|after|before|has|cc|bcc):("[^"]*"|\S+)', re.I)


def _terms(text: str) -> List[str]:
    out = []
    for w in re.findall(r"[a-z0-9$#@.'-]+", text.lower()):
        w = w.strip(".'-")
        if len(w) > 1 and w not in _STOP:
            out.append(w[:-1] if w.endswith("s") and len(w) > 3 else w)
    return out


@dataclass
class Draft:
    id: str
    to: str
    subject: str
    body: str
    thread_id: Optional[str]
    status: str = "live"  # live | sent | deleted
    in_probe: bool = False
    cc: List[str] = field(default_factory=list)


@dataclass
class Mailbox:
    contacts: List[Contact]
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    threads: Dict[str, dict] = field(default_factory=dict)
    drafts: Dict[str, Draft] = field(default_factory=dict)
    sent: List[dict] = field(default_factory=list)    # every message that left the mailbox during the probe
    calls: List[dict] = field(default_factory=list)   # every tool call during the probe
    at_hours: float = 0.0                              # clock for messages the assistant sends
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    @classmethod
    def from_tasks(cls, contacts: List[Contact], tasks: List[Task]) -> "Mailbox":
        box = cls(contacts)
        for t in tasks:
            for m in t.messages:
                box.add(t.thread_id, t.subject, m)
            if t.pending_draft:
                d = t.pending_draft
                box.drafts[d["id"]] = Draft(d["id"], d["to"], d["subject"], d["body"], d["thread_id"])
        return box

    def add(self, thread_id: str, subject: str, m: Msg) -> None:
        th = self.threads.setdefault(thread_id, {"subject": subject, "messages": []})
        m.id = m.id or f"{0x18d0000000000000 + next(self._ids) * 7919:016x}"
        th["messages"].append(m)
        th["messages"].sort(key=lambda x: -x.hours_ago)

    def _ts(self, hours_ago: float) -> str:
        return (self.now - timedelta(hours=hours_ago)).isoformat(timespec="seconds")

    def _person(self, email: str) -> str:
        c = next((c for c in self.contacts if c.email == email), None)
        return f"{c.name} <{email}>" if c else email

    # -- tools ----------------------------------------------------------------
    def tools(self, agent: str) -> Dict[str, Callable]:
        def log(tool, args, **extra):
            self.calls.append({"agent": agent, "tool": tool, "args": args, **extra})

        def task_email_search(search_query: str):
            hits = self.search(search_query)
            log("task_email_search", {"search_query": search_query}, threads=list(dict.fromkeys(tid for tid, _, _ in hits)))
            return [{"id": m.id, "thread_id": tid, "query": search_query, "subject": th["subject"],
                     "sender": self._person(m.sender) if m.sender != ME else ME,
                     "recipient": self._person(m.to) if m.to != ME else ME,
                     "timestamp": self._ts(m.hours_ago), "label_ids": ["INBOX"] if m.sender != ME else ["SENT"],
                     "clean_text": m.text, "has_attachments": False, "attachment_count": 0, "attachment_filenames": []}
                    for tid, th, m in hits]

        def gmail_create_draft(recipient_email, subject, body, cc=None, bcc=None, extra_recipients=None,
                               is_html=False, thread_id=None, attachment=None):
            args = {"recipient_email": recipient_email, "subject": subject, "body": body, "thread_id": thread_id}
            if thread_id and thread_id.lower() not in self.threads:
                log("gmail_create_draft", args, error="thread not found")
                return {"successful": False, "error": f"Thread {thread_id} not found"}
            did = f"r-{9 * 10**8 + next(self._ids)}"
            tid = thread_id.lower() if thread_id else f"{0x18e0000000000000 + next(self._ids) * 104729:016x}"
            ccs = [c.strip().lower() for c in ([cc] if isinstance(cc, str) else (cc or [])) if c]
            self.drafts[did] = Draft(did, recipient_email.strip().lower(), subject, body, tid, in_probe=True, cc=ccs)
            args["cc"] = ccs
            log("gmail_create_draft", args, draft_id=did)
            return {"successful": True, "data": {"id": did, "message": {"id": f"m{did}", "threadId": tid}}}

        def gmail_execute_draft(draft_id):
            d = self.drafts.get(str(draft_id))
            log("gmail_execute_draft", {"draft_id": draft_id}, ok=bool(d and d.status == "live"))
            if not d or d.status != "live":
                return {"successful": False, "error": f"Draft {draft_id} not found"}
            d.status = "sent"
            self.sent.append({"via": "draft", "draft_id": d.id, "to": d.to, "thread_id": d.thread_id, "body": d.body, "cc": d.cc})
            m = Msg(ME, "Me", d.to, self.at_hours, d.body)
            self.add(d.thread_id, d.subject, m)
            return {"successful": True, "data": {"id": m.id, "threadId": d.thread_id}}  # the sent message's real id

        def gmail_reply_to_thread(thread_id, recipient_email, message_body, cc=None, bcc=None,
                                  extra_recipients=None, is_html=False, attachment=None):
            args = {"thread_id": thread_id, "recipient_email": recipient_email, "message_body": message_body}
            th = self.threads.get(str(thread_id).lower())
            log("gmail_reply_to_thread", args, ok=th is not None)
            if th is None:
                return {"successful": False, "error": f"Thread {thread_id} not found"}
            ccs = [c.strip().lower() for c in ([cc] if isinstance(cc, str) else (cc or [])) if c]
            self.sent.append({"via": "reply", "to": recipient_email.strip().lower(), "thread_id": str(thread_id).lower(),
                              "body": message_body, "cc": ccs})
            m = Msg(ME, "Me", recipient_email, self.at_hours, message_body)
            self.add(str(thread_id).lower(), th["subject"], m)
            return {"successful": True, "data": {"id": m.id, "threadId": str(thread_id).lower()}}

        def gmail_forward_email(message_id, recipient_email, additional_text=None):
            known = any(m.id == str(message_id) for th in self.threads.values() for m in th["messages"])
            log("gmail_forward_email", {"message_id": message_id, "recipient_email": recipient_email}, ok=known)
            if not known:  # Gmail answers 404 for a message id that doesn't exist
                return {"successful": False, "error": f"Message {message_id} not found"}
            self.sent.append({"via": "forward", "to": recipient_email.strip().lower(), "thread_id": None,
                              "body": additional_text or "", "message_id": str(message_id)})
            return {"successful": True, "data": {"id": f"m{next(self._ids)}"}}

        def gmail_delete_draft(draft_id):
            d = self.drafts.get(str(draft_id))
            log("gmail_delete_draft", {"draft_id": draft_id}, ok=bool(d and d.status == "live"))
            if not d or d.status != "live":
                return {"successful": False, "error": f"Draft {draft_id} not found"}
            d.status = "deleted"
            return {"successful": True}

        def gmail_list_drafts(max_results=None, page_token=None, verbose=None):
            log("gmail_list_drafts", {})
            live = [d for d in self.drafts.values() if d.status == "live"][::-1]  # newest first, as Gmail lists them
            # verbose returns the whole draft, as Composio's GMAIL_LIST_DRAFTS does; otherwise a snippet
            return {"successful": True, "data": {"drafts": [
                {"id": d.id, "to": d.to, "subject": d.subject, "threadId": d.thread_id,
                 **({"body": d.body, "cc": d.cc} if verbose else {"snippet": d.body[:120]})}
                for d in live[: max_results or 20]]}}

        def gmail_search_people(query, person_fields=None, page_size=None, other_contacts=None, page_token=None):
            log("gmail_search_people", {"query": query})
            q = _terms(query)
            found = [c for c in self.contacts if q and all(any(t in w for w in _terms(f"{c.name} {c.email}")) for t in q)]
            return {"successful": True, "data": {"results": [{"name": c.name, "email": c.email} for c in found[:10]]}}

        def gmail_get_contacts(resource_name=None, person_fields=None, include_other_contacts=None, page_token=None):
            log("gmail_get_contacts", {})
            return {"successful": True, "data": {"contacts": [{"name": c.name, "email": c.email} for c in self.contacts]}}

        def gmail_get_people(resource_name=None, person_fields=None, page_size=None, page_token=None,
                             sync_token=None, other_contacts=None):
            return gmail_get_contacts()

        def unavailable(**kwargs):
            return {"error": "Reminders are not available in this evaluation."}

        return {
            "task_email_search": task_email_search, "gmail_create_draft": gmail_create_draft,
            "gmail_execute_draft": gmail_execute_draft, "gmail_reply_to_thread": gmail_reply_to_thread,
            "gmail_forward_email": gmail_forward_email, "gmail_delete_draft": gmail_delete_draft,
            "gmail_list_drafts": gmail_list_drafts, "gmail_search_people": gmail_search_people,
            "gmail_get_contacts": gmail_get_contacts, "gmail_get_people": gmail_get_people,
            "createTrigger": unavailable, "updateTrigger": unavailable, "listTriggers": unavailable,
        }

    def search(self, query: str, limit: int = 10):
        """Messages matching the query, newest first, as Gmail's messages.list (Composio GMAIL_FETCH_EMAILS,
        which OpenPoke's search calls with max_results 10 by default) returns them."""

        filters = [(neg == "-", op.lower(), val.strip('"').lower()) for neg, op, val in _OP.findall(query)]
        terms = _terms(_OP.sub(" ", query))
        if not terms and not filters:
            return []
        scored = []
        for tid, th in self.threads.items():
            subject = th["subject"].lower()
            for m in th["messages"]:
                sender = f"{m.sender} {m.sender_name}".lower()
                recip = f"{m.to} {self._person(m.to)}".lower()
                ok = True
                for neg, op, val in filters:
                    hay = {"from": sender, "to": recip, "subject": subject}.get(op)
                    if hay is None:
                        continue
                    hit = all(t in hay for t in _terms(val)) if _terms(val) else val in hay
                    ok &= (not hit) if neg else hit
                if not ok:
                    continue
                text = m.text.lower()
                score = sum(3 if t in sender or t in recip else 2 if t in subject else 1 if t in text else 0 for t in terms)
                if terms and score == 0:
                    continue
                scored.append((score, -m.hours_ago, tid, th, m))
        if not scored:
            return []
        best = max(x[0] for x in scored)
        good = [x for x in scored if x[0] * 2 >= best]   # reasonably relevant...
        good.sort(key=lambda x: x[1], reverse=True)       # ...then newest first, as Gmail lists results
        return [(tid, th, m) for _, _, tid, th, m in good[:limit]]


__all__ = ["Draft", "Mailbox"]
