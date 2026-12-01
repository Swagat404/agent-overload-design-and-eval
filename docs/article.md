# Fixing OpenPoke's agent overload

*Keep the continuity, not the agents. Most of the fix is that one change; the rest is about what happens once the chat forgets.*

Near the end of his [OpenPoke write-up](https://www.shloked.com/writing/openpoke), Shlok Khemani lists the
places his open-source Poke clone falls short. The first one is called **Execution Agent Overload**:

> Currently, the entire roster of Execution Agents is passed to the Interaction Agent with every request. After
> days of use, you might have hundreds of specialized agents ... all competing for the Interaction Agent's
> attention.

He sketches some fixes: semantic search over agent descriptions, archiving dormant agents, clustering related
ones, a hot cache of recent ones. All of them keep the agents and manage the pile, and that's no accident: the
agents are the point of the design, as we'll see. I spent a week on this problem and ended up somewhere
different. I kept what the agents are for, and let the agents go.

This post walks through what overload actually looks like, what I changed, how I tested it on a real person's
mailbox, and what I got wrong along the way.

## The lunch, three weeks later

OpenPoke's own example is a good place to start. You text: *"Can you ask Alice if she's free for lunch
tomorrow?"* The coordinator (OpenPoke calls it the Interaction Agent) spawns a worker named "Email to Alice",
which finds her address, writes a draft and waits. You say send it. Done.

In OpenPoke that worker never goes away. It keeps a full log of everything it did, and when you ask *"did Alice
reply?"* an hour later, the coordinator finds "Email to Alice" on its roster and wakes it up, memory intact.

That's deliberate. Shlok rebuilt OpenPoke from Poke's leaked system prompts, which tell the coordinator to "prefer
to send messages to a relevant existing agent rather than starting a new one". He then went a step further: where
most systems, in his words, "treat sub-agents as ephemeral", OpenPoke keeps every agent and its whole log
indefinitely. What that buys is continuity. A follow-up reaches the work it's about.

Now fast-forward three weeks. The roster has a few hundred names on it: "Email to Alice", "Lunch with Alice",
"Alice re: offsite", "Reschedule dentist". Three things start to go wrong:

1. **Every message gets heavier.** The coordinator sees the whole roster on every turn, whether it needs it or
   not. Replaying a real executive's mailbox, that's 377 agents and about 5,700 extra tokens on every single call
   after four months, and nearly 14,000 after about ten months.
2. **The coordinator has to guess.** *"Actually, make it Thursday"* has to land on the right agent. Pick a new
   one, or the wrong old one, and you get a second draft next to the first.
3. **Promises fall through the cracks.** *"When Alice replies, forward it to Nina"* lives in that agent's log,
   but nothing wakes the agent when the reply arrives. The email watcher decides on its own whether an email is
   worth mentioning, and a plain "sounds good, see you Thursday" usually isn't.

![Tokens added to every coordinator call as history grows: OpenPoke's roster reaches 5,739 tokens at 400 requests and 13,846 at 1,000; this design stays at 8](figures/chart-growth.svg)

## How others design it

Before changing anything, I read how other assistants handle this: Claude Code, Hermes Agent, Anthropic's
multi-agent research system, OpenInstinct, and a handful of memory libraries. They disagree about a lot, but on
this the ones I read agree: **workers are disposable**. A sub-agent gets a task, does it, reports back and is gone.
OpenPoke's persistent agents are the outlier, as Shlok says himself.

So where does the memory go? The answers rhyme too. Claude Code loads a folder's rules when you touch a file in
it. Anthropic's guidance is to keep "lightweight identifiers" and load the real data through tools when you need
it. OpenInstinct puts it bluntly: "saved state is context, not proof." The memory lives next to the thing, and
the source of truth is the app, not the chat.

That gave me the idea the rest of this post is built on. The work OpenPoke remembers was always *about*
something: an email thread, a draft, a calendar event. Those things already have ids, and every tool hands them
out. So keep the continuity, but find earlier work by *what* it was about instead of *who* did it.

## Five small pieces

Here's the design. The first piece is the overload fix. The second fixes dropped promises. The last three are about
remembering. They didn't all earn their place equally, and I'll come back to that.

**Jobs, not agents.** Every request starts a fresh job with its instructions and nothing else. When it's done, it
reports and disappears. The coordinator only ever sees the jobs running right now, so its prompt doesn't grow
with history. A correction ("make it Thursday") goes straight to the job by its id; if the job already finished,
it picks up its own conversation and edits the draft it made, instead of starting a second one. That's the
continuity OpenPoke's agents were for, reached by an exact id instead of a name picked from a list.

**Notes on the things.** When a job finishes, the code (not the model) writes one line onto each thing it
touched:

```
thread 18c2f0a9…  →  asked: email Alice re lunch, forward her reply to Nina | did: sent | reported: sent
draft r-42        →  asked: draft to Ben, don't send yet | did: created | reported: held
```

Whenever a later job's tool results contain that id, the note comes along, and a job can't change something
before it has seen its note, the same way Claude Code won't let you edit a file you haven't read. Nothing is
guessed: an id is an id, and a person is an email address.

**Watches for "when she replies".** A promise about an email that hasn't arrived yet becomes a watch on Alice's
address or on the thread. Every new email is checked against open watches, and a match always reaches the
assistant with your words attached, whatever the importance filter thinks of it. It's the event version of the
reminders OpenPoke already had.

**A small profile for standing rules.** "Always cc Sam on emails to Ben" isn't attached to anything yet, so it gets
its own record: a short list the coordinator saves when you state a rule, shown to the coordinator and every job
on every turn, instead of being left to a summary of the chat.

**The apps are the record.** When you say "send that email to Patti", the coordinator doesn't answer from its
memory of the chat, which might be summarized or wrong. It starts a job to look.

![The design: your texts, arriving emails and reminders go to one coordinator, which starts short-lived jobs; jobs write notes onto the things they touched, notes come back when those ids show up, and watches wake the coordinator when an awaited email arrives](figures/design.svg)

## How I tested it

Unit tests are the easy part. The hard question is whether the assistant actually behaves better, and I wanted
an answer I'd believe myself. So I set a few rules.

**Use a real person's mail.** The public Enron corpus has the real mailboxes of real executives. I used Sally
Beck's, who ran operations: 2,531 emails, 197 people, her real sent mail as her past requests at her real pace.
Only the wording of her texts to the assistant is generated ("pls email patti re the ENW staff mtg, say...") and
checked to mean exactly the same thing.

**Compare against the strongest alternative, not the weakest.** Four systems, all on the same model and with the
same general bug fixes: OpenPoke's persistent agents; the same agents with their email watcher fixed; a *control*
with disposable jobs but no notes or profile; and the full design. The control asks whether the whole gain is just
"stop keeping agents". The fixed-watcher baseline asks whether it's just the watcher. I added that one late, after
a reviewer asked exactly that, and I'm glad they did.

**Grade what was done, not what was said.** Who did the draft go to? Is Kimberly on the cc? Is there one event at
2pm, or two? A model only judges questions of meaning ("does this email propose Thursday?"), and I kept 40 of its
answers for a person to check.

**Don't build the answer around the test.** This was the hardest rule to keep. Every fix I made had to exist in
some other system for the same reason; no prompt in the product mentions a name or a phrasing from the tests; and
at the end I built the same benchmark from mailboxes I'd never looked at and ran each one once: Sara Shackleton's,
a lawyer, and then Vince Kaminski's, who ran research, built after fixing three flaws the first one exposed in my
test material. I also ran WorkBench, a published benchmark I had nothing to do with.

**And use it.** I hooked the fork up to iMessage, with a real Gmail account, and used it from my phone.

## What I found

**Overload: disposable jobs fix it, and fixing the watcher doesn't.** Four requests a few seconds apart, one of
them corrected mid-way ("actually, make it Thursday"), two emails arriving in the middle; 120 episodes per system.

![Corrections applied cleanly: OpenPoke 44%, OpenPoke with its watcher fixed 44%, disposable jobs only 91%, this design 92%](figures/chart-corrections.svg)

OpenPoke applies fewer than half of the corrections cleanly and leaves 55 duplicate drafts or bookings behind:
the correction lands on a new agent, and both versions survive. Fixing its email watcher changes neither. With
disposable jobs, a correction goes to the job that did the work, and the duplicates all but disappear (0 to 3).
This is routing, not memory: the control, which has no notes, gets 91%. Searching the roster, OpenPoke's own
suggestion, brings the prompt down to the same size as the disposable designs, yet corrections stay at 41%. The
size of the list was never the problem; picking from it by name was.

**Memory: once the chat has forgotten, disposable jobs keep far more.** Here, 40 to 300 of Sally's other requests
come between setting something up and needing it, so the chat summary has long since lost the instruction.

![Memory kept 40 to 300 requests later: OpenPoke 62%, OpenPoke with its watcher fixed 70%, disposable jobs only 87%, this design 93%](figures/chart-memory.svg)

Fixing OpenPoke's watcher barely helps here. Disposable jobs, with a coordinator that checks the apps instead of
trusting the chat, keep 87%, and the notes and the profile take it to 93%.

**At the usual follow-up gap, any system with a working watcher does well.** Here the moment comes hours to days
after the request, while it is still in the recent chat. Each number is how often the assistant still did what it
had been asked: kept a promise ("when Diane replies, forward it to Ben"), finished its own earlier work ("send the
draft you're holding"), or applied a standing rule ("always cc Sam").

| Mailbox | OpenPoke | OpenPoke, watcher fixed | Disposable jobs only | This design |
|---|---:|---:|---:|---:|
| Sally Beck (development) | 66% | 89% | 96% | 95% |
| Sara Shackleton (held out) | 69% | 83% | 86% | 86% |
| Vince Kaminski (held out) | 57% | 86% | 96% | 93% |

*180 tests per system on each mailbox. The held-out mailboxes were never looked at while building the design.*

46 of OpenPoke's 47 broken promises on Sally's mailbox came from one bug: its email watcher judged the awaited
reply routine and dropped it. Fixing the watcher recovers most of them; what remains is a smaller gap in favour of
disposable jobs. At this gap the notes and the profile add nothing: disposable jobs alone tie with the full design
or edge ahead on every mailbox.

**On a benchmark I didn't write**, WorkBench's 120 workplace tasks, the fork completes 88% against OpenPoke's 72%.
That measures the assistant as a whole, bug fixes included.

Every bar and cell is 120 to 180 tests per system, so 95% intervals are about ±4 to ±8 points. The full
intervals, paired tests and failure analysis are in [the design document](design.md#results).

## Should I have just shipped the control?

Mostly, I did. Disposable jobs, one inbox, email watches and a coordinator that checks the apps are the core of
the design, and they carry every result above. The notes and the profile are a small layer on top that earns its
place once the chat has forgotten, which is exactly the situation of an assistant you've used for months. They
cost little, since the coordinator's prompt doesn't grow, and `OPENPOKE_NOTES=off` turns them off.

## What I got wrong along the way

Most of the week went into finding out my measurements were wrong, not my design. Three mistakes taught me the
most:

- **My fake mailbox searched like Gmail's inbox, not like Gmail's API.** It showed only the last two messages of
  each thread, so an early email hid behind its replies and every system "couldn't find" Patti's itinerary. Each
  bug like this hit every system, and each was fixed for all of them before the final runs.
- **I gave the coordinator a tool to misuse.** OpenPoke's `send_draft` only displays a draft a worker wrote. In my
  design the coordinator started writing drafts with it and told the user they were ready, with nothing in the
  mailbox. The fix was to take the tool away, not to add a rule.
- **My coordinator answered from memory.** Weeks into a long history it said "that email already went out,
  twice" without checking, because a summary said something like it. That became the rule that the apps are the
  record.

## Where it falls short

- **The memory layer rests on one benchmark.** Notes and the profile beat disposable jobs alone only once the chat
  has forgotten an instruction (15 moments to 4, p ≈ 0.02, not corrected for multiple comparisons). Everywhere else the control ties or is slightly ahead, as on
  telling the user about each email exactly once (77% against 70%).
- **One model.** Everything ran on Claude Haiku 5.5. A stronger model might narrow the gaps.
- **A benchmark isn't a user.** Nobody answers a fair clarifying question ("London or Houston time?"), and replayed
  email arrives at the benchmark's "now", not when it was sent.
- **Work without an id still lives only in the chat.** That's the next thing I'd build.

## Next: work that has no id

Everything above leans on ids, and most of what an assistant does has them. Some work doesn't. "Help me plan the
Lisbon trip" or "help me choose between the two venues" runs over weeks and many conversations, with no thread or
event to hang it on. Today it lives only in the chat, and the chat forgets.

The fix is to give that work an id of its own. When you start something like that, the assistant opens a small
record under a short name, say "lisbon-trip". It holds the goal, the decisions so far (including what you ruled
out), the one open next step, and the exact ids of what turned up along the way: the email with the hotel quote,
the event for the flight. Any job working on the trip is handed that name, and the record reaches it the way notes
do. The coordinator sees only the few records still open, newest first; finished ones are marked done and drop out
of view, so they never grow back into a roster.

Two rules keep it honest. The record is a summary, not permission: writing down "book the 9am train" books
nothing, and the apps are still checked before anything is called done. And only real undertakings get one; "what
time is it in Lisbon?" doesn't.

I haven't built or measured this yet. The first test I'd write: start planning a trip, change the budget in a
later conversation, and a week later ask what's still undecided.

## Takeaways for builders

- **Keep the continuity, not the agent.** Persistent agents buy something real: follow-ups reach the work they're
  about. Find that work by its ids instead of an agent's name, and jobs that start clean are easier to route and
  to correct, and nothing grows with history.
- **Hang memory on ids.** Threads, drafts, events and orders already have exact keys, so memory can be looked up
  instead of searched for. When the work has no id yet, give it one.
- **"When X happens" is a trigger, not a memory.** If your assistant promises to act on an event, make the event
  wake it up.
- **The app is the truth; the chat is a lossy copy.** Check before saying it's done.
- **Test against the strongest alternative, and keep something held out.** A control showed me most of the gain
  wasn't my cleverest part. Fixing the baseline's watcher separated the architecture's wins from the watcher's. A
  mailbox I'd never looked at showed which results held everywhere. And expect your benchmark to have more bugs
  than your design; mine did.

The code, the benchmarks and every result file are in the repo, and the details this post skips are in
[the design document](design.md).
