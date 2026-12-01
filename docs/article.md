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

## What everyone else does

Before changing anything, I read how other assistants handle this: Claude Code, Hermes Agent, Anthropic's
multi-agent research system, OpenInstinct, and a handful of memory libraries. They disagree about a lot, but on
this they all agree: **workers are disposable**. A sub-agent gets a task, does it, reports back and is gone.
OpenPoke's persistent agents are the outlier, as Shlok says himself.

So where does the memory go? The answers rhyme too. Claude Code loads a folder's rules when you touch a file in
it. Anthropic's guidance is to keep "lightweight identifiers" and load the real data through tools when you need
it. OpenInstinct puts it bluntly: "saved state is context, not proof." The memory lives next to the thing, and
the source of truth is the app, not the chat. Even Poke seems to agree: its leaked worker prompt tells the worker
that its history "may have gaps", so it can't lean on its own log either.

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

Whenever a later job's tool results contain that id, the note comes along. If a job is about to change something
whose note it hasn't read, the call is held once and the note is shown first, the same way Claude Code won't let
you edit a file you haven't read. Nothing is guessed: an id is a field named `id`, a person is an email address,
and that's it.

**Watches for "when she replies".** A promise about an email that hasn't arrived yet becomes a watch on Alice's
address or on the thread. Every new email is checked against open watches, and a match always reaches the
assistant with your words attached, whatever the importance filter thinks of it. It's the event version of the
reminders OpenPoke already had.

**A small profile for standing rules.** "Always cc Sam on emails to Ben" isn't attached to anything yet, so it gets
its own record: a short list the coordinator saves when you state a rule, shown to the coordinator and every job
on every turn. OpenInstinct, Hermes and Claude Code all keep something like this; none of them leaves it to a
summary of the chat.

**The apps are the record.** When you say "send that email to Patti", the coordinator doesn't answer from its
memory of the chat, which might be summarized or wrong. It starts a job to look.

![The design: your texts, arriving emails and reminders go to one coordinator, which starts short-lived jobs; jobs write notes onto the things they touched, notes come back when those ids show up, and watches wake the coordinator when an awaited email arrives](figures/design.svg)

## How I tested it

Unit tests are easy here (the coordinator's prompt is byte-identical with 0 or 10,000 past tasks, a note shows up
if and only if its id does). The hard question is whether the assistant actually behaves better, and I wanted an
answer I'd believe myself. So I set a few rules.

**Use a real person's mail.** The public Enron corpus has the real mailboxes of real executives. I used Sally
Beck's, who ran operations: 2,531 emails, 197 people, her real sent mail as her past requests at her real pace.
Only the wording of her texts to the assistant is generated ("pls email patti re the ENW staff mtg, say...") and
checked to mean exactly the same thing.

**Compare against the strongest version of the alternative, not the weakest.** Four systems, same model, same
general bug fixes (the retired default model, the missing date, the eight-step limit and so on):
OpenPoke's persistent agents; the same plus email watches, so the only difference left is the architecture; a
*control* with disposable jobs and the coordination fixes but no notes or profile; and the full design. The control
asks "is the whole gain just stop keeping agents?" The watches baseline asks "or just the watcher?" I added that one
late, after someone reviewing a draft asked exactly that, and I'm glad they did.

**Grade what was done, not what was said.** Who did the draft go to? Is Kimberly on the cc? Is there one event at
2pm, or two? A model only judges questions of meaning ("does this email propose Thursday?"), and I kept 40 of its
answers for a person to check.

**Don't build the answer around the test.** This was the hardest rule to keep. Every fix I made had to exist in
some other system for the same reason; no prompt in the product mentions a name or a phrasing from the tests; and
at the end I built the same benchmark from a second mailbox I'd never looked at (Sara Shackleton, a lawyer) and
ran it once. I also ran WorkBench, a published benchmark I had nothing to do with.

**And use it.** I hooked the fork up to iMessage and texted it from my phone, with a real Gmail account connected,
including connecting and disconnecting the inbox by text. A live end-to-end test runs the same path.

## What I found

**When several things happen at once, disposable jobs fix it.** Four requests a few seconds apart, one corrected
mid-way, two emails arriving in the middle:

![Corrections applied cleanly: OpenPoke 44%, control 91%, this design 92%](figures/chart-busy-corrections.svg)

![Duplicate drafts or bookings left behind: OpenPoke 55, control 0, this design 3](figures/chart-busy-duplicates.svg)

| 120 busy-hour episodes each | OpenPoke | Control | This design |
|---|---|---|---|
| corrections applied cleanly | 44% (35–53) | 91% (84–95) | 92% (85–96) |
| duplicate drafts or bookings | 55 | 0 | 3 |
| requests done right | 88% (82–92) | 92% (87–96) | 94% (90–97) |

OpenPoke's duplicates are exactly the guessing problem: the correction lands on a new agent and both drafts
survive. The control fixes it as well as the full design does. This is the overload Shlok described, and the
evidence that disposable jobs fix it is the cleanest I have. (Numbers in brackets are 95% intervals.)

**Most of OpenPoke's broken promises were a different bug.** 46 of its 47 broken promises had one cause: the email
filter judged the awaited reply routine and threw it away, so nobody ever saw it. That isn't overload, and you can
fix it without my design. So I did: I gave OpenPoke's persistent agents the same email watches and ran them again.

| everything kept, by gap | OpenPoke | OpenPoke + watches | Control | This design |
|---|---|---|---|---|
| real follow-up gap (Sally, 180 moments) | 66% | 89% | 96% | 95% |
| held-out mailbox, real gap (180 moments) | 69% | 83% | 86% | 86% |
| 40–300 requests later (400 past tasks, 90 moments) | 58% | 66% | 86% | 90% |

![Promises kept at 400 past tasks, four systems: real gap, long gap and the held-out mailbox](figures/chart-promises.svg)

Three things in that table, in order of how much I trust them:

- **The watcher fix is worth a lot on its own**: 66% to 89% at the real gap. Credit where it's due; that one
  belongs to the watcher, not the architecture.
- **Once the chat forgets, persistent agents fall behind even with the watcher fixed**: 66% against 86–90%. On the
  same 90 moments, this design got it right where the fixed OpenPoke didn't 25 times, and the reverse 3 times. When I
  read the failures, the commonest was the coordinator telling the user a draft was ready "per your standing rule"
  without calling a single tool, then the agent that did the work not finding its own draft. To be precise about
  it: this gap is the architecture *and* the coordinator rules together ("the apps are the record", no drafting
  from the chat), since the fixed OpenPoke has neither.
- **At the real gap the difference is small and not universal**: 96% against 89% on Sally's mail (18 to 5 on the
  same moments), but a tie on the held-out mailbox (86% against 83%), where the fixed OpenPoke actually kept the
  most promises (77%, against 63–67%).

**The memory pieces earn their keep only when the chat forgets.** Against the control (disposable jobs, no notes,
no profile), the full design ties at the real gap, 5 to 7 on the same moments, and ties on the held-out mailbox,
6 to 7. Only at the long gap does it pull ahead: 15 to 4 (exact test, p ≈ 0.02), mostly on standing preferences
(59 of 60 against 55 of 60). It's one test. I believe it, but I wouldn't build a product on it alone.

**And on a benchmark I didn't write**, WorkBench's 120 workplace tasks: 72% for OpenPoke as shipped, 88% for the
fork. Most of OpenPoke's failures were the same thing: it looked something up, then asked permission instead of
doing what it was told. WorkBench has no control arm and gives every task a fresh account, so it says the fork is a
better assistant overall, bug fixes included, not that the architecture is why.

## Should I have just shipped the control?

This is the question a reviewer asked me first, and it's the right one. Mostly, I did. The control *is* the core of
the design: disposable jobs, one inbox, email watches, and a coordinator that checks the apps instead of trusting
the chat. That's what fixes the overload, and it's what beats persistent agents even after their watcher is fixed.

The notes and the profile are a small layer on top. I kept them for one reason: the place they help is an
assistant you've used for months, where the instruction you gave in January has long been summarized away, and
that's exactly where the control starts to slip. They cost little: the coordinator's prompt doesn't grow, and after
1,100 replayed tasks no note is longer than two lines. If I'm wrong about them, `OPENPOKE_NOTES=off` turns them off.

## What I got wrong along the way

Most of the week went into finding out my measurements were wrong, not my design. A few that taught me something:

- **My fake mailbox searched like the Gmail inbox screen, not like the Gmail API.** It showed the last two
  messages of each thread, so an early email was invisible behind later replies, and every system "couldn't
  find" Patti's itinerary. OpenPoke's real search calls Gmail's message search, so mine had to too.
- **I threaded 2001's email by subject, and the mailbox owner was in every thread**, so every "Promotion" email
  from fifteen different people became one thread.
- **The judge marked correct answers wrong** when they shared a message with other news, which quietly penalized
  any system that batches its replies.
- **I gave the coordinator a reason to misuse a tool.** OpenPoke's `send_draft` is a display tool: it shows the
  user a draft a worker already wrote. In my design, once the coordinator had the user's preferences in front of
  it, it started writing drafts itself with that tool, cc and all, and told the user they were ready. Nothing was
  in the mailbox. That was my bug, not OpenPoke's. The fix was to take the tool away from the coordinator when jobs
  write the email, not to add a rule asking it to behave.
- **My coordinator answered from memory.** Weeks into a long history it told the user "that email already went
  out, twice", with no tool calls, because a summary said something like it. That's how I ended up with the
  "apps are the record" rule, and then found OpenInstinct had written the same rule.

The measurement bugs affected every system, and each was fixed for all of them before the final run.

## Where it falls short

- **It still has a small duplicate problem.** Three corrections left the old draft behind next to the new one;
  the control left none. On 120 episodes that difference isn't significant, but it's real.
- **The fixed-watcher baseline didn't run the busy hour.** I ran out of budget. Corrections and duplicates don't go
  through the email watcher, so I don't expect it to change, but I haven't measured it.
- **The memory pieces rest on one test.** Notes and the profile beat the control only at the long gap. Everywhere
  else they tie, including on the held-out mailbox. I believe the long-gap result, but it's one benchmark.
- **One model.** Everything ran on Claude Haiku 5.5. A stronger model might narrow the gaps.
- **No one answers questions.** When an assistant fairly asks "London or Houston time?", the test has no user to
  reply, so it counts as not done.
- **Replayed email isn't live email.** Emails arrive at the benchmark's "now", not when they were sent; I picked
  material that reads naturally, but not all of it does.
- **Ongoing projects without an id** (planning a trip, choosing between two venues) still live only in the chat.
  That's the next thing I'd build.

## Next: work that has no id

Everything above leans on ids, and most of what an assistant does has them. Some work doesn't. "Help me plan the
Lisbon trip" or "help me choose between the two venues" runs over weeks and many conversations, and there's no
thread or event to hang it on. Today it lives only in the chat, and the chat forgets.

The fix is to give that work an id of its own. When you start something like that, the assistant opens a small
record for it under a short name ("lisbon-trip"): the goal, the decisions so far, including what you ruled out,
the one open next step, and the exact ids of what it found along the way, such as the email with the hotel quote
or the event for the flight. A job working on the trip is handed that id, so the record reaches it the way notes
do. The coordinator sees only the few records still open, newest first; finished ones are marked done and drop
out of view, so they don't grow back into a roster.

Two rules keep it honest. The record is a summary, not permission: writing down "book the 9am train" books
nothing, and the apps are still checked before anything is called done. And only real undertakings get one; "what
time is it in Lisbon?" shouldn't. I haven't built or measured this. The first test I'd write: start planning a
trip, change the budget in a later conversation, and a week after that ask what's still undecided.

## Takeaways for builders

- **Keep the continuity, not the agent.** Persistent agents buy something real: follow-ups reach the work they're
  about. Find that work by its ids instead of an agent's name, and a job that starts clean and reports back is
  easier to route, easier to correct and doesn't make anything else heavier.
- **Hang memory on things that already have ids.** Threads, drafts, events and orders come with exact keys. You
  don't need search over your memories if you can look them up. And when the work has no id yet, give it one.
- **"When X happens" is a trigger, not a memory.** If your assistant promises to act on an event, make the event
  wake it up.
- **The app is the truth; the chat is a lossy copy.** Before saying it's done, check.
- **Test against the strongest version of the alternative.** A control told me most of the gain wasn't my
  cleverest part; fixing the baseline's watcher told me which wins were the architecture's and which weren't. A
  held-out mailbox told me which results were real everywhere and which only on the account I'd stared at.
- **Your benchmark has more bugs than your design.** Mine did, by a wide margin.

The code, the benchmarks and every result file are in the repo, and the details this post skips are in
[the design document](design.md).
