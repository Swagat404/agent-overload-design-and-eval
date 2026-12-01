# Decisions

The choices behind this design, each with what was rejected, why, and the evidence. Numbers come from
[SUMMARY.md](evals/bench/results/SUMMARY.md); the full reasoning is in [the design document](docs/design.md).

## 1. Remove the roster instead of managing it

**Chosen:** workers are disposable jobs. A job starts from its brief, reports back and is gone; the coordinator
only ever sees the jobs running now.

**Rejected:** keeping persistent agents and managing the pile: semantic search over agent descriptions, archiving
idle agents, clustering, a recent-agents cache, or a registry with find-or-create matching.

**Why:** every one of those still asks the coordinator to pick an agent by name, so a correction ("actually, make
it Thursday") can still land on the wrong one. The other systems studied (Claude Code, Hermes Agent, Anthropic's
research system, OpenInstinct) use disposable workers.

**Evidence:** corrections applied cleanly 44% → 92%; duplicate drafts or bookings 55 → 3 (120 busy-hour episodes
each). OpenPoke's suggested fix, search that shows only the five closest agents, stays at 41% with 56
duplicates. The roster's cost per coordinator call goes from 5,739 tokens at 400 requests (and growing) to 8.

## 2. Keep continuity by job id

**Chosen:** a correction goes to the job that did the work, by its id; a finished job continues its own
conversation, so it edits the draft it made.

**Rejected:** always starting a fresh job for a correction (it can't see the draft it is correcting), and keeping
jobs forever (the roster again).

**Why:** continuity is what persistent agents were for. An exact id gives it without a list to choose from.
Claude Code resumes a subagent the same way.

**Evidence:** the control (disposable jobs, no notes) leaves 0 duplicates; persistent agents leave 55.

## 3. Memory on the ids of the things work touched

**Chosen:** when a job finishes, code writes one line ("asked … | did … | reported …") onto each thread, draft or
event it touched. The note comes back whenever that id appears in a later tool result.

**Rejected:** semantic or embedding search over memories (a fuzzy match can return the wrong Alice), and the chat
summary alone (summaries drop what looks complete).

**Why:** tools already hand out exact ids, so memory can be looked up instead of searched.

**Evidence:** modest, and from one test. Against the control it ties at the usual follow-up gap and on both
held-out mailboxes, and wins only once the chat has forgotten: 15 moments to 4 (p ≈ 0.02, not corrected for
multiple comparisons). It is kept because it costs little: the coordinator's prompt doesn't grow, and no note
exceeds two lines after 1,100 replayed tasks. `OPENPOKE_NOTES=off` removes it.

## 4. "When she replies" is a trigger, not a memory

**Chosen:** email watches. A job registers the exact sender or thread it is waiting for; a matching email always
reaches the assistant with the user's instruction attached.

**Rejected:** relying on OpenPoke's importance filter to notice the reply, or on the summary to remember the
promise.

**Why:** the filter judges each email alone, without knowing what the user is waiting for.

**Evidence:** 46 of OpenPoke's 47 broken promises at the usual gap were the filter dropping the awaited reply.
Watches alone take OpenPoke from 66% to 89% of memory kept.

## 5. Standing preferences get their own record

**Chosen:** a small user profile (at most 40 items), saved when the user states a rule and shown to the
coordinator and every job.

**Rejected:** leaving "always cc Sam" to the chat summary.

**Why:** a preference touches nothing yet, so it has no id to hang a note on. OpenInstinct, Hermes Agent and
Claude Code each keep such a record.

**Evidence:** once the chat has forgotten, preferences applied 59 of 60 times against 55 of 60 for the control.

## 6. The apps are the record, not the chat

**Chosen:** the coordinator looks things up through a job instead of answering from the chat, says something is
done only when a job reported it, and has no tool for writing drafts itself.

**Rejected:** a prompt rule asking the coordinator not to invent drafts while keeping the tool that let it.

**Why:** the chat is summarized and can be wrong. In testing, the coordinator said "the draft is ready" with nothing
in the mailbox. Removing the tool makes that impossible; a rule only makes it less likely.

**Evidence:** OpenPoke with its watcher fixed still keeps only 70% once the chat has forgotten, against 87–93%. The
most frequent failure in its 400-task runs is a draft announced without any tool call.

## 7. One inbox, per-request results, at most four jobs at once

**Chosen:** user messages, job results and emails are handled one coordinator turn at a time; results are joined
per request, not in one global batch.

**Rejected:** OpenPoke's global batch, where a quick answer waits behind an unrelated slow job.

**Evidence:** median time to answer with four jobs running at 400 past tasks: 39 s → 30 s.

## 8. How it was tested

**Chosen:**
- real mailboxes from the public Enron corpus;
- grading on what was done in the apps, with a model judging only questions of meaning;
- a control and a fixed-watcher baseline, so each piece's contribution can be separated;
- two held-out mailboxes chosen by a fixed rule and run once;
- WorkBench as an outside benchmark;
- a fingerprint of the frozen code.

**Rejected:** synthetic conversations, grading the assistant's words, and comparing only against OpenPoke as
shipped.

**Why:** the question is whether the assistant behaves better, so the test has to look like real use and be hard
to tune for.

**Known weaknesses:**
- one model (Claude Haiku 5.5) for every system, and it is also the judge;
- the judge's human audit is a sample of 40;
- 120 to 180 tests per condition;
- held-out mailbox 1 has three flawed moments, kept in and disclosed.

## 9. What was deliberately not done

- **No tuning after seeing held-out results.** This design is more cautious than the control when an awaited
  email arrives: its memory makes it doubt the match and ask. That shows up in the results and was left as found.
- **No server change for the live compaction gap** (`docs/design.md`, "Other gaps"): the published results come
  from the current server code.
- **Work without an id** (planning a trip) is designed but not built (`docs/design.md`, "Future work").
