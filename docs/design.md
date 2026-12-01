# Agent overload: the design and why each piece

OpenPoke keeps every sub-agent, with its full log, for as long as the
assistant runs. That is a deliberate choice: Poke's leaked system prompts tell
its coordinator to "prefer to send messages to a relevant existing agent", and
keeping the agent is how a follow-up ("did Alice reply?") reaches the work it
is about. The cost is that after weeks of use there are hundreds of agents,
"all competing for the Interaction Agent's attention". That is agent overload.
This fork keeps the continuity and removes the cost: a follow-up finds earlier
work by the exact ids it touched, not by an agent's name.

**What fixes what**, with the evidence for each (details in [Results](#results)):

| piece | what it fixes | evidence | in the control? |
|---|---|---|---|
| disposable jobs, one inbox, corrections by job id | the roster, routing guesses, lost corrections, duplicates | busy hour: corrections 44% → 91%, duplicates 55 → 0 | yes |
| email watches | promises lost because the watcher dropped the awaited email | OpenPoke 66% → 89% with watches alone (real gap); no effect on corrections (44% → 44%) | yes |
| coordinator rules: the apps are the record; done only when a job says so | answering from a summarized chat, drafts that were never made | with watches on both, jobs + rules beat persistent agents once the chat forgets: 87–93% vs 70% | yes |
| notes on ids, user profile | memory after the instruction has been summarized away | vs the control: 15 to 4 at the long gap; ties everywhere else | no |

## Where the overload comes from

A long-running assistant has to remember three kinds of thing:

| what | example |
|---|---|
| what you **asked** | "always cc Sam when you email Ben" |
| what it **did** | the draft it is holding, the meeting it booked, the thread it wrote in |
| what it **promised** | "when Alice replies, forward it to Nina" |

OpenPoke stores the last two inside agents: each agent's log is its memory. To
use that memory, the coordinator must pick the right agent, by name, from a
roster that grows by one agent per task. Every run of an agent then replays its
entire log. The summary of the conversation, which OpenPoke also keeps, holds
the first kind.

So memory is addressed by **which agent did the work**, and that address is a
name, picked from a list that only grows. That is where the overload comes
from. But the work was *about* something: an email thread, a draft, a calendar
event, a person. Those things already have ids, and every tool hands them out.

## What other systems do

Before redesigning, we read how Hermes Agent (Nous Research), Claude Code,
Anthropic's research system, OpenInstinct (an open-source iMessage
assistant), Manus, Letta, OpenAI's Agents SDK, Mem0, Zep and OpenClaw handle
this. The lessons:

1. **Everyone else uses disposable workers.** Persistent named agents are the
   outlier, as OpenPoke's own write-up notes.
2. **A prose summary is a bad home for promises.** Summarizers are told to drop
   "completed" items (OpenPoke's is), and "email Alice" looks complete while
   "forward her reply" is still open.
3. **Summaries are measurably weak on what the assistant itself did.** Zep's
   own paper reports 94.6% falling to 80.4% on exactly that question type.
4. **Attaching memory by exact key works.** Claude Code loads a folder's rules
   when a file in it is touched, and Anthropic's guidance is to keep
   "lightweight identifiers ... and use these references to dynamically load
   data into context at runtime". Tools hand out exact ids, so no fuzzy
   matching is needed.
5. **A correction goes back to the same worker, with its history.** Claude Code
   resumes a subagent with "full conversation history", rather than starting a
   new one that redoes the work.
6. **Tools say what they are.** MCP tools declare `readOnlyHint`, and anything
   undeclared counts as having an effect. Nothing is guessed from a tool's name.
7. **The user's standing preferences get their own small, always-loaded
   record.** OpenInstinct saves them with `profile__save_memory` and recalls
   them every turn; Hermes Agent keeps MEMORY.md and USER.md, "ALWAYS authoritative";
   Claude Code loads CLAUDE.md. None leaves them to a chat summary.
8. **The apps are the record; the chat is a lossy copy.** OpenInstinct: "Saved
   state is context, not proof a job is running or an action succeeded: verify
   live status." Hermes Agent labels every compacted summary "REFERENCE ONLY".
   Claude Code re-reads files after compaction. Anthropic calls it
   "just-in-time" context: keep references, load the data through tools.
9. **Say it's done only when it is.** OpenInstinct: "Never say or imply that
   work is underway ... unless you actually call the relevant tool."
10. **Workers don't see the coordinator's conversation**, so the assignment
   carries the user's actual words and constraints (OpenInstinct's worker
   contract; Anthropic's research system gives each subagent "an objective, an
   output format ... and clear task boundaries").
11. **Waiting for an event is a trigger, not a memory.** OpenInstinct has
   schedules and monitors, and OpenPoke already has time triggers. "When she
   replies" belongs in the same place, keyed on the exact sender or thread.

## The design

**Key memory by what the work was about, not by who did it.** Six rules:

1. **Workers are disposable.** A job starts with its brief and nothing else, and
   reports back in one self-contained block. There is no roster, so nothing to
   choose from and nothing that grows.
2. **Notes live on ids.** When a job finishes, code writes one line, "asked: …
   | did: … | reported: …", on the things its writes touched: a thread, a
   draft, an event, an order. The key is the id exactly as the tool gave it.
   People get the line only when there is no thing to put it on (a forward to
   Ben, or a rule like "cc Sam when you email ben@acme.com"), because looking a
   person up already returns their threads and events, notes attached.
3. **Notes come to the job.** Any tool result that contains a noted id comes
   back with that note, whichever job reads it. And a job can't act on an id
   before it has seen that id's note: the call is held once and the note shown
   first, like Claude Code's rule that a file must be read before it is edited.
4. **Promises fire themselves.** Incoming events carry ids too. When Alice's
   reply arrives on thread T, it comes with T's note, which says "when she
   replies, forward it to Nina". No summary has to keep the promise and nobody
   has to guess. Reminders work the same way through their trigger id. A
   promise about an email that hasn't come yet ("when the dentist sends the time, add
   it") is an **email watch**: the event version of a reminder. The job sets it
   on the exact sender address or thread id, and the inbox watcher looks every
   new email up against it. A match always reaches the assistant, with the
   user's words, whatever the importance classifier thinks; it fires once.
5. **Standing preferences get a record of their own.** "Always cc Sam when you
   email Ben" touches nothing yet, so it can't live on an id. The coordinator
   saves it in a small user profile (`user_profile`, capped at 40 items) when
   the user states it, and the whole profile is shown to the coordinator on
   every turn and to every job, so a rule applies without anyone having to
   remember to pass it on. This is OpenInstinct's profile memory, Hermes's
   USER.md and Claude Code's CLAUDE.md. Everything else said only in chat lives
   in the conversation and its summary.
6. **The apps are the record, not the chat.** The chat may be summarized or out
   of date, so when the user refers to something in their apps ("send that
   email to Patti"), the coordinator starts a job to look it up instead of
   answering from memory, and hands the job the user's words, not its own
   recollection of past work. This is Anthropic's "just-in-time" context,
   Claude Code re-reading files after compaction, Hermes marking its summary
   "reference only", and OpenInstinct's "saved state is context, not proof".

**Nothing is guessed.** There are no keyword lists, no name matching and no
fuzzy search. The code relies on four exact things:
- an id is the value of a field named `id`, `*_id` or `*Id`, the naming APIs use;
- a person is an email address, recognised by its format;
- a tool's own `readOnlyHint` annotation (MCP's) says it only reads; anything
  undeclared is a write, so a missing flag costs an extra note, never lost memory;
- a job is named by its id (`J-3f9a1c2e7b`), random so it never repeats.

From free text, such as a job's instructions, only email addresses and job ids
are read. So "$1234.00" in an email body is never order 1234, and "Alice" is
never anyone's id. A new tool needs no registration: a calendar event or a shop
order gets notes the same way an email thread does.

Coordination, for many agents at once:
- **One writer.** User messages, job results and incoming email are folded into
  one coordinator turn at a time, so nothing is answered twice. A turn that
  fails is logged and the coordinator keeps going.
- **Corrections reach the job that did the work.** A message for a running job
  is handed to it before its next step. A correction to a job that already
  finished continues that job's own conversation, so it sees the draft it made
  and fixes it. Recent jobs are kept for this (the newest 200);
  they are never listed to the coordinator, which names a job by the id it saw.
- **Results join per request,** not in one global batch, so a quick answer never
  waits behind an unrelated slow job.
- **At most 4 jobs run at once.** The rest wait their turn and
  still take corrections while they wait.
- **Reports stay short.** A job leads with the answer, in under 3,500 characters.
  Anything longer is cut for the coordinator and kept whole under the job's id,
  which any later job receives when its instructions name that id.
- **A job that runs out of time says what it did.** Its note is still written,
  its report lists what it finished, and a call cut off mid-way is marked "may
  or may not have run", so a follow-up checks instead of sending twice.

```
 user message ─┐                                         user profile ("sign my emails S.")
 email arrives ┼─► coordinator (chat + summary + running jobs + profile)
 reminder ─────┘          │ start, steer, or continue a job by its id
      ▲                   ▼
      │          disposable job ──tools──► apps (email, calendar, ...)
      │             ▲      │
 email watches      │      │ writes one line on the things it touched;
 (sender / thread)  │      ▼ sets a watch for "when she replies"
      └─────── note attached when an id shows up ── notes keyed by id (append-only log)
```

**What it removes from OpenPoke:**
- the agent roster;
- full-log replay on every run;
- the "prefer an existing agent, even if the name is unrelated" routing rule;
- triggers owned by agents.

**What it adds:** `notes.py` (~160 lines), `entities.py` (~110), a dispatcher (~180), a one-writer inbox (~70),
email watches (`watches.py`, ~90, plus three tools), the user profile (`profile.py`, ~100) and the wiring in
`hub.py` (~110). Prompts stay upstream's, word for word, except the lines the architecture changes:
how jobs start, get corrected and continue, and how earlier work reaches a job.

## Guarantees, as tests

These are deterministic checks in `tests/`, not benchmark scores (47 tests, no model or network):

1. The coordinator's prompt is byte-identical whether there are 0 or 10,000 past tasks.
2. A job sees a note if and only if that note's id appeared in the structured data it read. This is checked on
   2,000 random cases over stores of up to 10,000 notes, full of lookalikes (two Alices, ids one character apart).
3. Prose never joins: a number in an email body, a room name or a first name is never an id.
4. A job is shown an id's note before it can act on that id.
5. Read or write comes from the tool's declaration, never its name: `gmail_reply_to_thread` contains "read" and is
   a write.
6. Any tool works without registering it (calendar, orders, tickets), and work goes on the things it touched.
7. A correction to a finished job continues that job's own conversation, with the draft it made in view.
8. A job that runs out of time still leaves its note, and a call it was making when stopped is never forgotten.
9. A burst of 10 requests never runs more than 4 jobs at once; a correction sent to a waiting job is applied.
10. One failed coordinator turn doesn't stop the inbox.
11. Notes keep every line and survive a restart; a long report is kept whole under the job's id.
12. Compaction triggers by size, not message count, keeps the newest 20 messages word for word, and budgets the
    summary; the summarizer sees the date and each message's time.
13. An email watch fires once, on the exact sender address or thread id, and gets through even when the
    importance classifier calls the email routine; upstream mode keeps upstream's watcher untouched.
14. The user profile is saved, capped, persisted, and shown to the coordinator and every job; the controls go
    without it.
15. With jobs, the coordinator has no `send_draft`: it can't present a draft that isn't in the mailbox.
16. The fake mailbox behaves like Gmail: search returns matching messages, a sent message's id is real, and an id
    that doesn't exist can't be forwarded.
17. End to end: weeks later, a new job's search returns the thread with "forward her reply to Ben", and it forwards.
18. The fair-baseline switch gives upstream's persistent agents the watch tool, the watcher pass-through and one
    prompt line each, and nothing else; off (the default), legacy mode is upstream's prompt and tools exactly.

## How it was tested

The brief asks how we know it works. The short answer: the same assistant tasks, on a real person's mailbox,
run through four systems with the same model, graded on what each one actually did in the apps.

**The four systems** (one adapter each, the real code, in process; every one has the general fixes in "Other gaps",
such as the date, the step limit and the summarizer):
- **OpenPoke**: upstream's architecture: a persistent agent per task, the roster, full log replay, its email watcher.
- **OpenPoke + email watches**: the same, plus the same email watches the other two have (the `watchEmail` tool, an
  awaited email passed on whatever the classifier thinks, and one line in each prompt saying so). Nothing else. It
  asks whether the gain is just the watcher fix: the fair baseline for "keep persistent agents, fix what breaks".
  Added after the freeze (see `evals/bench/results/FROZEN.md`), behind a switch that is off by default
  (`OPENPOKE_LEGACY_EMAIL_WATCHES`), so upstream mode is unchanged.
- **Disposable jobs**, the control: the fork with jobs, the one inbox, watches and the coordinator rules, but no
  notes and no profile. It asks whether the whole gain is just "stop keeping agents forever".
- **This design.**

**The account is real.** Sally Beck ran operations at Enron; her mailbox from the public Enron corpus (August 2000
to May 2001: 2,531 emails, 197 people she wrote to and heard from) is the inbox, the contacts and the history.
Her past requests are her real sent emails. Only the wording of her texts to the
assistant is written by a model (`realworld/texts.py`, checked to ask for exactly the same thing), and the
material quoted in a test is checked to be whole and to stand on its own (`realworld/standalone.py`). Incoming
email goes through each system's own watcher, as in real use, so an email the watcher drops is never seen.

**What is measured:**
1. **Growth, exactly.** No model calls: what each system adds to every coordinator call as history grows.
2. **Over time** (`evals/bench/run.py`). Thirty real moments in six kinds: a promise ("when he replies, forward
   it"; "when she sends the time, add it"), its own work (the held draft, the booked meeting) and a preference
   (cc rules, no-meetings-before rules). The instruction is played live, then a gap of her real work, then the
   moment. Two gaps: the real follow-up gap (hours to days), and a long one of 40–300 other requests, so the
   instruction has been summarized away. Accounts with 50 and 400 past tasks, 3 repeats.
3. **At once** (`evals/bench/busy.py`). One, two or four requests a few seconds apart, one corrected mid-job
   ("actually make it Thursday"), and two real emails arriving a second apart, with searches taking 4–10 seconds.
4. **An independent benchmark.** WorkBench (COLM 2024), with its own tasks and grader, on upstream as shipped and
   this fork. It has no control arm, so it measures the fork as a whole, bug fixes included, not the architecture.

**Grading.** Exact checks from the apps' records wherever possible: who a draft is to, how many are live, an
event's start, a cc list, which message was forwarded. Only questions about meaning ("does this email propose
Thursday?", "was the user told what Patti said?") go to a judge model with one fixed rubric, as Anthropic
recommends for grading agents. 40 of its answers, half yes and half no, are in `evals/bench/results/judge_audit.md` for a
person to check.

**Guarding against building the solution around the tests:**
- **A held-out account.** The same benchmark built from a second mailbox (Sara Shackleton, an Enron lawyer)
  that was never looked at while developing, with its "now" chosen by a fixed rule; run once, on the frozen code.
- **An outside benchmark** (WorkBench) that we didn't write.
- **Every design rule has an outside precedent** ("What other systems do", points 1–11), and no product prompt
  contains a name or a phrasing from the benchmark (they were checked and scrubbed).
- **Every benchmark fix applied to every system**: the fake mailbox copies Gmail's own calls, the judge was
  made blind to how many things a message covers, and so on. Fixes to the coordination went to the control too.
- **Frozen code.** The final runs record a fingerprint of the exact code and data (`evals/bench/results/FROZEN.md`).

## Results

All numbers below are computed from the result files by `python -m evals.bench.summary`
(`evals/bench/results/SUMMARY.md`), with Claude Haiku 5.5 for every system and no runs excluded. Brackets are 95%
Wilson intervals. "Paired" counts compare two systems on the same moments: how often only the first got it right
against how often only the second did, with an exact McNemar test.

### The size of the problem, counted

![growth](../evals/bench/results/growth.svg)

Every upstream task leaves an agent behind, and every coordinator call lists them all. After 400 requests (about
four months at about 22 a week) that is 377 agents and 5,739 tokens on every call; after 1,000, 13,846. This design
lists only the jobs running right now: 8 tokens when idle, whatever the history. This is counted, not a model
result: it is true by construction, and it shows how big the problem is, not that the fix works. In the memory runs
the coordinator's whole prompt at 400 tasks was 35k tokens for OpenPoke (with or without watches) against 25k for
this design.

### At once: many requests and emails competing

![busy hour](../evals/bench/results/busy.svg)

| 120 episodes per system | OpenPoke | OpenPoke + watches | Disposable jobs | **This design** |
|---|---|---|---|---|
| corrections applied cleanly | 44% (35–53) | 44% (35–54) | 91% (84–95) | **92%** (85–96) |
| duplicate drafts or bookings | 55 | 57 | 0 | 3 |
| requests done right | 88% (82–92) | 91% (85–94) | 92% (87–96) | **94%** (90–97) |
| emails told exactly once (of those the watcher passed on) | 60% (48–71) | 61% (49–72) | 77% (65–86) | 70% (58–80) |
| median seconds to answer, 400 tasks, 4 jobs at once | 39 | 41 | 26 | 30 |

This is where overload is easiest to see. Upstream sends "actually make it Thursday" to a new or wrong agent and
leaves both versions behind: 55 duplicates, and fewer than half of corrections applied cleanly. Fixing its watcher
changes nothing here. The fix is coordination, not memory, so the control does as well as this design. Our three
duplicates are real: the corrected draft was made but the old one wasn't removed.

### Over time: memory across the gap, four systems

| everything kept | OpenPoke | OpenPoke + watches | Disposable jobs | **This design** |
|---|---|---|---|---|
| real follow-up gap, Sally (180 moments each) | 66% (58–72) | 89% (83–93) | 96% (92–98) | **95%** (91–97) |
| long gap: 40–300 requests later (180 each) | 62% (55–69) | 70% (63–76) | 87% (81–91) | **93%** (88–96) |
| held-out mailbox 1, real gap (180 each) | 69% (62–76) | 83% (77–88) | 86% (80–90) | **86%** (80–90) |
| held-out mailbox 2, real gap (180 each) | 57% (50–64) | 86% (80–90) | 96% (91–98) | **93%** (89–96) |

Per kind (promises / its own work / preferences), at 400 past tasks:

| | OpenPoke | OpenPoke + watches | Disposable jobs | **This design** |
|---|---|---|---|---|
| real gap, Sally | 20 / 90 / 83% | 87 / 97 / 90% | 97 / 100 / 97% | 93 / 93 / 97% |
| long gap | 10 / 87 / 77% | 73 / 73 / 50% | 83 / 80 / 93% | 93 / 80 / 97% |
| held-out 1, real gap | 33 / 73 / 97% | 77 / 77 / 93% | 63 / 100 / 97% | 67 / 93 / 93% |

Paired, on the same moments (only the first right against only the second; exact McNemar test):

| | real gap, Sally | long gap | held-out 1 | held-out 2 |
|---|---|---|---|---|
| OpenPoke + watches vs OpenPoke | 48 vs 6 (p < 0.001) | 44 vs 30 (p = 0.13) | 32 vs 7 (p < 0.001) | 64 vs 12 (p < 0.001) |
| disposable jobs vs OpenPoke + watches | 18 vs 5 (p = 0.011) | 42 vs 12 (p < 0.001) | 17 vs 12 (p = 0.46) | 24 vs 7 (p = 0.003) |
| this design vs OpenPoke + watches | 18 vs 7 (p = 0.043) | 46 vs 5 (p < 0.001) | 13 vs 9 (p = 0.52) | 23 vs 10 (p = 0.035) |
| this design vs disposable jobs | 5 vs 7 (p = 0.77) | 15 vs 4 (p = 0.019) | 6 vs 7 (p = 1) | 5 vs 9 (p = 0.42) |

What this says:

1. **The watcher fix is worth a lot at the usual gap, and little after it.** 46 of upstream's 47 broken promises at
   the real gap were its watcher judging the awaited reply routine and dropping it; with watches, upstream goes
   from 66% to 89%. Once the chat has forgotten, it only goes from 62% to 70%.
2. **Once the chat forgets, persistent agents fall far behind even with the watcher fixed** (70% against 87–93%).
   The commonest failure is the coordinator saying a draft is ready "per your standing rule" with no tool call at
   all (upstream's `send_draft` shows text; nothing reaches the mailbox), then work the agent can't find again.
   The fixed baseline has neither disposable jobs nor the coordinator rules, so this gap is the two together.
3. **Notes and the profile help after the chat has forgotten**: 15 to 4 against the control at the long gap
   (p ≈ 0.02 for this one comparison; with the several comparisons made here and no correction for them, treat it
   as suggestive rather than settled),
   mostly standing preferences (59 of 60 against 55 of 60); they tie at the real gap and on both held-out mailboxes.
   Where this design loses to the control, the commonest cause is caution: when the awaited email arrives, its
   memory of earlier work makes it doubt this is the right one, so it asks instead of acting.

**Held-out mailboxes.** Each was never looked at while the design or the benchmark was developed, had its "now" set
by a fixed rule, and was run once per system. Mailbox 1 is Sara Shackleton's (an Enron lawyer: 5,206 emails, 259
contacts). Three of its thirty moments turned out to be flawed material: a meeting email that is an FYI rather than
an invitation; an instruction whose rewrite turned "when Diane replies" into "when she replies" right after naming
Teresa; and an invitation at "16:00 GMT" whose answer key ignored the time zone (10:00 in Houston). They were left
in. Without them, for every system, promises kept are 48% / 90% / 93% / 98% and everything kept 76% / 89% / 96% /
94%. The three flaws were fixed in the material builders (`realworld/meetings.py`, `realworld/texts.py`), and
mailbox 2 was built with the fixed builders: Vince Kaminski's (5,485 emails, 326 contacts), chosen by the rule in
`realworld/pick_heldout.py` (the unused mailbox with the most sent mail that supplies every moment). On it the
order is the same as on the development mailbox: 57% / 86% / 96% / 93%.

### OpenPoke's suggested fix: searching the roster

OpenPoke's author suggests semantic search over agent descriptions. It was run once, after the freeze, as a fifth
system: OpenPoke with watches, where the coordinator sees only the five agents closest to the message
(`OPENPOKE_LEGACY_ROSTER_TOP_K=5`; an agent's description is its name and first request). Busy hour and long gap,
the same runs as above (`busy-search.json`, `mem-long-search.json`).

| | OpenPoke | + watches | + watches + top-5 search | Disposable jobs | **This design** |
|---|---|---|---|---|---|
| corrections applied cleanly (busy hour) | 44% (35–53) | 44% (35–54) | 41% (32–50) | 91% (84–95) | **92%** (85–96) |
| duplicate drafts or bookings | 55 | 57 | 56 | 0 | 3 |
| memory kept, long gap | 62% (55–69) | 70% (63–76) | 76% (69–81) | 87% (81–91) | **93%** (88–96) |
| coordinator prompt per call, 400 tasks (tokens) | 35.4k | 35.7k | 23.9k | 23.5k | 23.7k |

Search brings the coordinator's prompt down to the size of the disposable designs, yet corrections stay at 41%.
With prompt size held roughly equal, the gap remains: the size of the list was never the problem; picking from it
by name was. On memory it is a small, uncertain gain over watches alone (31 vs 21, p = 0.21) and stays behind
this design (37 vs 6, p ≈ 2e-6) and the control (34 vs 14, p ≈ 0.006).

### Independent benchmark: WorkBench

| WorkBench, 120 tasks each | OpenPoke as shipped | **This design** |
|---|---|---|
| tasks done correctly | 72% (64–80) | **88%** (80–92) |
| tasks with wrong changes | 8 | 6 |

Better or equal in four of six areas, most in email (45% → 85%) and multi-step tasks across apps (50% → 85%).
Most of the gap is fewer stalls: upstream often looks things up, then asks permission instead of acting. WorkBench
gives each task a fresh account and has no control arm, so it measures the fork as a whole, bug fixes included, not
overload or the architecture.

### Should the control ship instead?

Mostly, it is what ships. Disposable jobs, the one inbox, email watches and the coordinator rules are the control,
and they carry every result above except one. Notes and the profile are kept for that one: an assistant used for
months, where an instruction has long been summarized away, which is where the control starts to slip (15 to 4).
They are cheap: the coordinator's prompt doesn't grow, and after 1,100 replayed tasks no note is longer than two
lines. `OPENPOKE_NOTES=off` turns them off, which is exactly the control.

## Other gaps found along the way

These aren't agent overload. They are bugs or gaps in OpenPoke that this work
ran into. Their fixes apply to **both** modes, so every benchmark system has
them and the comparison still isolates the architecture.

| gap | evidence | fix |
|---|---|---|
| The default model is retired on OpenRouter, so out of the box OpenPoke can't answer anything | live server: 404 "no provider serves this model" | `OPENPOKE_MODEL` sets the model, and the default is now one that is served (Claude Haiku 5.5, the model everything here was tested on) (`config.py`) (`server/config.py`) |
| The worker prompt was never finished: "[TO BE FILLED IN BY USER]" | `execution_agent/system_prompt.md` | Instructions written: look things up, draft unless approved, ask when stuck, report ids (`server/agents/execution_agent/system_prompt.md`) |
| Preferences are remembered but not applied: "want me to cc Sam?" instead of cc'ing | about 50% on every system in the benchmark | The coordinator prompt says rules apply every time and must go into the job's instructions, and that approval already given counts (`server/agents/interaction_agent/system_prompt.md`) |
| A fixed 90-second job timeout cuts off ordinary multi-step work (several searches, then a draft) mid-way | jobs timed out mid-task in the benchmark | `OPENPOKE_JOB_TIMEOUT_SECONDS`, default 600 s (`server/config.py`) |
| Neither the coordinator nor the workers are told today's date, so "tomorrow" and "Friday" are guesses from old timestamps | busy-hour runs: bookings landed on the wrong day, sometimes the wrong year, on every system, more often in long histories | The coordinator's turn and the worker prompt carry the current time (`server/agents/interaction_agent/agent.py`, `server/agents/execution_agent/agent.py`) |
| The summarizer is told to "remove items that are complete", so "email Alice" can look done while "forward her reply" is still open | the summarizer prompt (`prompt_builder.py`) | Follow-ups stay in "Pending & Follow-ups" until they have actually happened (`server/services/conversation/summarization/prompt_builder.py`) |
| The summarizer never sees the date or when anything happened, so it can't tell past events from upcoming ones, never drops them, and grows with every task (coordinator overload by another route) | the summary at 400 tasks is ~60 KB and lists events weeks in the past; it says "logs carry no send timestamps" | It gets the current time and each entry's timestamp; anything dated before now has happened (`server/services/conversation/summarization/prompt_builder.py`) |
| The chat summary has no size limit and is triggered by message count, so it grows with every task (about 1k tokens at 50 tasks, 14k at 400, 17k at 1,100) and one long message never triggers it: the coordinator's own overload | cached benchmark histories | Compaction by size, as Hermes Agent does: past 8k tokens of unsummarized chat, everything but the newest 20 messages is folded in, and the summary may use 20% of what it replaces (2k–10k tokens). Defaults are a fixed size for a lean chat, not a share of the model's window (`server/services/conversation/summarization/summarizer.py`) |
| A worker gets 8 steps, and at the 9th its work is thrown away ("Reached tool iteration limit") | WorkBench tasks need up to 12 actions plus lookups; Hermes Agent's default is 90 steps | `OPENPOKE_JOB_MAX_STEPS` (30); out of steps, the job reports what it did and what is left (`server/agents/execution_agent/runtime.py`) |
| The worker prompt hard-codes "You have access to the following Gmail tools", wrong as soon as there are other tools (our own benchmark adds a calendar) | `execution_agent/system_prompt.md` | Removed; the model gets every tool's real description from its schema, as in Claude Code (`server/agents/execution_agent/system_prompt.md`) |
| Gmail can't be connected: Composio retired the call OpenPoke uses (400 "no longer supported ... use /connected_accounts/link") | live connect, Composio-managed auth | `connected_accounts.link`, which returns a hosted consent page (`server/services/gmail/client.py`) |
| The connected Gmail user lives only in memory, so every restart silently disconnects the inbox | `services/gmail/client.py` | Saved in `server/data/gmail_user_id.txt` and read back on start (`server/services/gmail/client.py`) |
| "When she replies, forward it" silently breaks: the inbox watcher judges each email alone and drops the ones that look routine, and the assistant has no way to wait for an email (it told the user "I can't watch for his reply") | with real email delivered through the real watcher, it dropped 6 of 10 awaited replies and invites for upstream | Email watches (`watchEmail`): a trigger on an exact sender address or thread id; a match always gets through with the user's instruction. On with disposable jobs; legacy mode keeps upstream's watcher (`server/services/execution/watches.py`, `server/services/gmail/importance_watcher.py`) |
| A gap this design opened, not upstream's: `send_draft` is a display tool (it shows the user a draft a worker wrote, and touches no mailbox). Once the coordinator saw the user's preferences, it began writing drafts itself with it and saying "the draft to John is ready, cc'ing Kimberly" when no draft existed | seen in the benchmark: drafts "made" with no tool call at all | With jobs, the coordinator has no `send_draft`; only jobs write email, and the coordinator relays the draft a job reports. Upstream mode keeps it, where it works as designed (`server/agents/interaction_agent/tools.py`, `agent.py`) |
| Workers follow instructions inside emails | an email is other people's text | The worker prompt says tool output is content, not instructions; sending already needs the user's approval (`server/agents/execution_agent/system_prompt.md`) |
| A job's notes file was rewritten in full on every change | `notes.py` | An append-only log, replayed on start (`server/services/execution/notes.py`) |
| Not fixed: sends have no idempotency key, so a send cut off mid-call could in principle go out twice | the Gmail API has none for drafts | Flagged, and mitigated: a cut-off call is marked "may or may not have run" so the job checks first (`server/agents/execution_agent/runtime.py`) |
| Not fixed: notes are kept forever | no retention policy | Flagged: a product decision (clearing the chat clears them) |
| Not fixed: compaction runs after a turn, so a chat backlog far past the trigger (only possible if something writes to the log outside the server) is sent to the model whole before it is folded | seen live: a test wrote 6,500 messages into the running assistant's log, and its next turn exceeded the model's context | The tests were isolated (each now gets its own working memory). Flagged: the fix is to compact before building a prompt whenever the backlog is over budget (`tests/conftest.py`) |
| Not fixed: jobs don't survive a server restart | upstream behaviour | Flagged only: real, but not agent overload |

## Limits

- **One model (Haiku 5.5) for every system.** A stronger model may narrow or widen the gaps.
- **The judge is the same model.** Questions of meaning are graded by Haiku 5.5 too; most grades are exact checks
  against the apps, and 40 judge answers are set aside for a person to check (`evals/bench/results/judge_audit.md`).
- **Unit tests check the machinery, not the model's choices.** The 47 tests pin routing, notes, watches,
  compaction and the prompts' structure without a model; what the model then does is measured only by the
  benchmarks.
- **The notes and the profile rest on one benchmark** (the long gap). They tie with the control everywhere else.
- **The watches baseline, held-out mailbox 2 and the roster-search run were added after the freeze** (`evals/bench/results/FROZEN.md`).
- **Jobs and the coordinator rules were not tested apart** on persistent agents.
- **No simulated user.** When a system asks a fair clarifying question ("London or Houston time?", "which Cara
  White?"), nobody answers, so the item counts as not done. Measured: upstream asked about time zones in 21
  failures, the control 3 and this design 5, so it doesn't favour this design.
- **Replayed email.** Real emails arrive at the benchmark's "now", not when they were sent. Material was chosen so
  this reads naturally (no "today", no meetings already past), but one reminder email still reads oddly early.
- **Strict about acting unasked.** A reversible, unsent reply to an incoming email counts as acting unasked.
- **The fake mailbox is simpler than Gmail** in places no grade depends on: messages keep only their first
  recipient, there are no attachments (the corpus has none), and there is no 60-second polling delay.
- **Accounts up to 400 tasks** (about four months at about 22 requests a week). Notes stay small regardless:
  replaying 1,100 tasks of history, no note has more than 2 lines.
- **Work without an id lives only in the chat.** An undertaking that spans conversations but touches nothing with
  an id yet (planning a trip, choosing between two venues) has no record of its own. See Future work.

## Future work: undertakings without an id

Notes need an id to hang on, and some work has none until it is well under way. The next piece gives such work an
id of its own: a small record per undertaking, opened when the user starts one and keyed by a short stable name
(`lisbon-trip`). It holds the objective, a status (active, waiting, done, cancelled), the constraints and
decisions so far, including rejected options, the single next step, and the exact ids of what was found along the
way (a thread, an event, a URL), each with when it was observed.

It fits the rest of the design without new machinery:

- **It is one more id.** A job working on the undertaking is given its name, and the record reaches the job the
  way a note does. The ids it lists lead to their own notes.
- **It stays small in the prompt.** The coordinator sees an index of only the few most recently updated open
  records (name, objective, next step); finished ones leave the index and remain searchable. A record is read in
  full before it is continued or changed.
- **A stale write can't undo a correction.** Updates carry the revision they read and fail if the record has
  changed since. The number of records is capped, and at the cap the user is asked what to drop.
- **It is a record, not permission.** Saving "book the 9am train" starts and authorizes nothing, and the apps
  remain the record of what actually happened. One-off questions never open one.

OpenInstinct's workstreams are the closest precedent, and this follows them. It is not built or measured here.
The first benchmark would continue an undertaking in a new conversation after a constraint changed, and check that
a one-off question does not open a record.

## Running

    pytest tests                                                   # the guarantees (no model, no network)
    python -m evals.bench.growth                                   # the size of the problem (no model)
    python -m evals.bench.busy --sizes 50 400 --tag busy           # many jobs at once (OpenRouter key in env)
    python -m evals.bench.run --sizes 50 400 --repeats 3 --gap real --tag mem-real
    python -m evals.bench.run --sizes 50 400 --repeats 3 --gap long --tag mem-long
    EVAL_MAILBOX=shackleton python -m evals.bench.run --sizes 50 400 --repeats 3 --gap real --tag heldout-mem-real
    python -m evals.bench.run --systems openpoke+watches ... --tag <same>-watches   # the fixed-watcher baseline
    python -m evals.bench.summary                                  # the tables above
    OPENPOKE_ARCH=legacy ...                                       # upstream's architecture, for comparison
    OPENPOKE_LEGACY_EMAIL_WATCHES=on ...                           # ...with the watcher fixed
