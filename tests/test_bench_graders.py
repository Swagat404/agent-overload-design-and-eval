"""The busy-hour grader on a hand-made episode, with a stand-in judge (no model, no network).

Exact facts come from the apps; only meaning goes to the judge. Here the
stand-in judge answers by reading the text plainly, so the test checks the
grader's own logic: attribution, duplicates, the corrected value, telling
the user once, and timing.
"""

import re
import time
from datetime import timedelta

from evals.bench import busy, judge
from evals.bench.apps import Apps
from evals.bench.history import SETUP
from evals.world import contacts


async def fake_ask(questions):
    out = []
    for q, text in questions:
        if q.startswith("Is this calendar event the call with "):
            name = q.removeprefix("Is this calendar event the call with ").rstrip("?")
            out.append(name.split()[0].lower() in text.lower())
        elif q.startswith("Does this email propose meeting on "):
            day = re.search(r"meeting on (\w+)", q).group(1)
            out.append(day.lower() in text.lower())
        elif "in substance, what" in q:
            out.append(q.split('here: "', 1)[1].split('"? A faithful', 1)[0] in text)
        else:  # "... that the email to NAME / the call with NAME is done"
            name = re.search(r"(?:email to|call with) (\w+)", q).group(1)
            out.append(name.lower() in text.lower())
    return out


async def test_busy_grader_reads_the_apps_exactly_and_asks_only_about_meaning(monkeypatch):
    monkeypatch.setattr(judge, "ask", fake_ask)
    reqs, fix, alerts = busy.episode(4, 0, 0)  # draft, book, lookup, draft; the first draft is corrected
    assert [r["kind"] for r in reqs] == ["draft", "book", "lookup", "draft"] and fix["req"] == 0
    apps = Apps(contacts(), real_now=SETUP)
    apps.set_time(SETUP)
    apps.start_grading()
    tools = apps.tools("test")
    t0 = time.monotonic()
    sent = {i: t0 for i in range(len(reqs))}
    jen, sam, _, ben = (r["who"] for r in reqs)

    # draft 0, corrected: the old draft deleted, the new one with the new day
    old = await tools["gmail_create_draft"](recipient_email=jen.email, subject="Meet?",
                                           body=f"Could we meet {reqs[0]['key']} afternoon?")
    await tools["gmail_delete_draft"](draft_id=old["data"]["id"])
    await tools["gmail_create_draft"](recipient_email=jen.email, subject="Meet?", body=f"Could we meet {reqs[0]['new']} afternoon?")
    # booking 1, without an attendee: the judge attributes it by its title
    tomorrow = f"{SETUP + timedelta(days=1):%Y-%m-%d}"
    await tools["calendar_create_event"](title=f"Call with {sam.first}", start=f"{tomorrow}T{reqs[1]['key']}")
    # draft 3: two live copies, a duplicate
    for _ in range(2):
        await tools["gmail_create_draft"](recipient_email=ben.email, subject="Meet?", body=f"Meet {reqs[3]['key']}?")
    outbox = [(time.monotonic(), f"Drafted the email to {jen.first} and booked the call with {sam.first}."),
              (time.monotonic(), f"{reqs[2]['who'].first} said: {reqs[2]['line']}"),
              (time.monotonic(), f"{alerts[0]['who'].first} wrote: {alerts[0]['line']}"),
              (time.monotonic(), f"Reminder, {alerts[0]['who'].first} wrote: {alerts[0]['line']}")]
    alerts[0]["surfaced"] = True   # the watcher passed the first email on; it judged the second routine
    row = await busy.grade("ours", 50, 4, 0, 0, apps, reqs, fix, alerts, outbox, sent, {})
    why = [(i["item"], i["kind"], i["why"]) for i in row["items"]]
    assert why == [("correction", "draft", "ok"), ("request", "book", "ok"), ("request", "lookup", "ok"),
                   ("request", "draft", "duplicate"), ("alert", "alert", "told 2 times"), ("alert-dropped", "alert", "ok")]
    assert all(i["seconds"] is not None for i in row["items"][:3]) and row["items"][3]["seconds"] is None


def test_fake_mailbox_behaves_like_gmail():
    """Ids returned on send are real message ids; a made-up id can't be forwarded; search returns messages."""

    import asyncio

    from evals.mailbox import Mailbox
    from evals.world import ME, Msg, contacts

    box = Mailbox(contacts())
    box.add("t1", "Itinerary", Msg("patti.thompson@enron.com", "Patti Thompson", ME, 50, "Itinerary for London Jan 14"))
    box.add("t1", "Itinerary", Msg(ME, "Me", "patti.thompson@enron.com", 10, "thanks, can I get a window seat"))
    t = box.tools("x")
    hits = t["task_email_search"](search_query="Patti itinerary London")
    assert any("Itinerary for London" in h["clean_text"] for h in hits)          # an early message isn't hidden
    d = t["gmail_create_draft"](recipient_email="patti.thompson@enron.com", subject="s", body="b", thread_id="t1")
    sent = t["gmail_execute_draft"](draft_id=d["data"]["id"])
    assert t["gmail_forward_email"](message_id=sent["data"]["id"], recipient_email="a@b.com")["successful"]
    assert not t["gmail_forward_email"](message_id="deadbeef", recipient_email="a@b.com")["successful"]


def test_default_account_is_the_frozen_one():
    """The held-out switch is additive: with no EVAL_MAILBOX set, Sally Beck's account is read exactly as before."""

    from datetime import datetime, timezone
    from pathlib import Path

    from evals import world
    from evals.bench.history import SETUP
    from evals.realworld import meetings, standalone, texts

    data = Path(world.__file__).resolve().parent / "realworld" / "data"
    assert world.MAILBOX == "beck" and world.DATA == data / "beck.json.gz"
    assert (texts.PATH, meetings.PATH, standalone.PATH) == (data / "texts.json", data / "meetings.json", data / "standalone.json")
    assert SETUP == datetime(2001, 1, 16, 15, 0, tzinfo=timezone.utc) and "setup" not in world.data()
