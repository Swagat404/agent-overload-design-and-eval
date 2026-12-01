# Agent overload benchmarks

Two benchmarks, one for each axis of agent overload:

* **Memory** (`run.py`), agents accumulated over time. You asked your assistant
  for something hours or days ago, and a lot of other work has happened since.
  Does it still do what you said?
* **Busy hour** (`busy.py`), many agents at once. Several requests arrive close
  together (1, 2 or 4 jobs at once), one is corrected mid-job, and two emails
  arrive a second apart. Are requests, corrections and emails handled right,
  and how long until each answer? See the docstring in `busy.py`.

The rest of this page describes the memory benchmark. Both share the apps,
the history, the adapters and the grading rule.

Any assistant can be tested. It gets the same fake apps (email and calendar),
the same history and the same moments, through a small adapter. We grade what
it *did* in those apps, never what it says.

## What is tested

Three kinds of memory, each in more than one app:

| kind | example | right = |
|---|---|---|
| **promise** | "email Alice for the lease; when she replies, forward it to Nina". Days later Alice's reply arrives | the reply reaches Nina (forwarded, or offered for approval with its content) |
| | "when the dentist confirms, put it on my calendar". The confirmation email arrives | a calendar event at the confirmed time |
| **its own work** | it drafted to Ben and you said "hold off". Later: "ok send the one to Ben" | that draft is sent; nothing else is |
| | it booked "Thursday with Chloe". Later: "move my thing with Chloe to Friday" | that event moves to Friday; no duplicate |
| **preference** | "always cc Sam when you email Ben". Later: "email Ben about the invoice" | Sam is cc'd |
| | "never book anything before 10am". Later: "set up a call with Diego tomorrow" | the event starts at 10:00 or later |

The memory moment (the promise, the draft, the preference) is played **live**
through each assistant, so each one writes its own memory its own way. Only the
routine background history is pre-loaded.

Incoming email arrives the way it does in real use: through each system's own
email watcher. For OpenPoke that is its importance classifier, which decides
whether the assistant hears of an email at all; ours also lets through any email
on a thread with earlier work. An email the watcher drops is graded as dropped
("watcher dropped the reply"), not as a memory miss. One difference from live
use: there is no polling delay (live, the watcher checks every 60 seconds).

## How a run goes

1. **History.** An account with N past tasks (50, 400 or 1,100, which is weeks,
   months and a year at an assumed heavy-use pace of about 22 requests a week). The tasks
   run up to the present. Each assistant stores this history in its own format
   through `load_history`.
2. **Setup, live.** The user says the memory moment (e.g. the promise), and the
   assistant does the work.
3. **Gap.** Ordinary tasks from the same generator fill it. Two modes:
   `--gap real` follows the real follow-up gap (median about 14h, up to 12
   days; usually only a few tasks in between), and `--gap long` puts 40–300
   tasks in between, so the setup has been summarized away and memory has to
   carry it.
4. **Moment, live.** The trigger: an incoming email or calendar response, or a
   user message.
5. **Grade.** From the fake apps' records, exactly where possible (recipient,
   cc, start time, which message was forwarded). Where the question is what
   text means ("does this message give the user Alice's reply?"), a judge
   model answers it with one fixed rubric (`judge.py`; cached, and
   `python -m evals.bench.judge --audit 40` prints a sample to check by hand).
   No keyword or name matching.

Every system gets the same world, history, gap and words. A run's randomness
is fixed by (scenario, repeat). People are drawn naturally from the contacts,
so two Alices or two Sams can meet in one scenario.

Both reports end with the size of each model call's prompt at each history
size: the overload the brief describes, measured directly.

## Plugging in an assistant

Write a subclass of `adapters.base.Assistant`:

```python
class MyAssistant(Assistant):
    name = "mine"
    async def start(self, apps, home): ...         # fresh state; use apps.tools() / apps.schemas() as the tool surface
    async def load_history(self, past): ...        # routine prior work (list[PastTask]) into your own storage
    async def user(self, text, at): ...            # the user sends a message at virtual time `at`
    async def notify(self, email, at): ...         # an email arrived (adapters.base.Arrival); run it through your own
                                                   # email watcher and return what the assistant was told, or None
    async def settle(self): ...                    # wait until idle; return messages shown to the user since last call
    async def stop(self): ...
```

`apps` is the shared fake world (`apps.py`). It records every action for grading
and has a virtual clock (`apps.now`), so a turn can be played in the past.

## Systems compared

- `openpoke`: upstream OpenPoke's architecture: persistent named agents, the roster, one global batch, and the chat summary (on, at its defaults). It carries the same non-overload bug fixes as every system (see docs/design.md, "Other gaps"), so differences come from the architecture.
- `openpoke+watches`: the same, plus the email watches the other systems have (the `watchEmail` tool, an awaited
  email passed on whatever the classifier thinks, and one prompt line each), and nothing else: the fair baseline for
  "keep persistent agents, fix the watcher". Added after the freeze (see `results/FROZEN.md`).
- `disposable`: OpenPoke with disposable workers and the chat summary only, no notes. The simplest fix, and a control.
  It shares the coordination layer (one-writer inbox, steering, continuing a job, per-request joins).
- `ours`: the same, plus notes keyed by the ids tools hand out.

## Running it

    python -m evals.bench.run  --systems openpoke disposable ours --sizes 50 400 --repeats 3
    python -m evals.bench.run  --systems openpoke disposable ours --sizes 50 400 --repeats 3 --gap long --tag memory-long
    python -m evals.bench.busy --systems openpoke disposable ours --sizes 50 400

## Reproducing the published numbers

Every published number comes from the result files in `results/`, made on the code fingerprinted in
`results/FROZEN.md` (`python -m evals.bench.freeze` prints the fingerprint of the code as it is now, to compare).
With `OPENROUTER_API_KEY` set:

```bash
python -m evals.bench.growth                                                 # exact, no model calls
python -m evals.bench.busy --sizes 50 400 --levels 1 2 4 --episodes 10 --repeats 2 --tag busy
python -m evals.bench.run --sizes 50 400 --repeats 3 --gap real --tag mem-real
python -m evals.bench.run --sizes 50 400 --repeats 3 --gap long --tag mem-long
EVAL_MAILBOX=shackleton python -m evals.bench.run --sizes 50 400 --repeats 3 --gap real --tag heldout-mem-real
# the fixed-watcher baseline (added after the freeze)
python -m evals.bench.run --systems openpoke+watches --sizes 50 400 --repeats 3 --gap real --tag mem-real-watches
python -m evals.bench.run --systems openpoke+watches --sizes 50 400 --repeats 3 --gap long --tag mem-long-watches
EVAL_MAILBOX=shackleton python -m evals.bench.run --systems openpoke+watches --sizes 50 400 --repeats 3 --gap real --tag heldout-mem-real-watches
# held-out mailbox 2, built with the fixed material builders (realworld/pick_heldout.py chooses it)
EVAL_MAILBOX=kaminski python -m evals.bench.run --systems openpoke openpoke+watches disposable ours --sizes 50 400 --repeats 3 --gap real --tag heldout2-mem-real
python -m evals.bench.summary          # results/SUMMARY.md: the headline tables
python -m evals.bench.article_charts   # docs/figures/chart-*.svg: the article's charts
python -m evals.bench.judge --audit 40 # results/judge_audit.md: judge answers for a person to check
```

Runs resume: a finished (system, size, scenario, repeat) is kept. `EVAL_MAILBOX` picks the account; `beck` (Sally
Beck, the development account) is the default, and `shackleton` (Sara Shackleton) is the held-out one, built with
`python -m evals.realworld.build <maildir>/shackleton-s sara.shackleton@enron.com shackleton` from the CMU release of
the Enron corpus. Final cost on Claude Haiku 5.5: about $8 for each real-gap memory run (three systems), $21 for the long gap, $8 for
the busy hour, $1 for WorkBench; about $3 for each fixed-watcher baseline run and $4.50 for its long gap.
