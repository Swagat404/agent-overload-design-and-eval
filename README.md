# Agent overload: design and evaluation

[![tests](https://github.com/Swagat404/agent-overload-design-and-eval/actions/workflows/tests.yml/badge.svg)](https://github.com/Swagat404/agent-overload-design-and-eval/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[OpenPoke](https://github.com/shlokkhemani/OpenPoke), an open-source take on the Poke assistant, keeps a
sub-agent for every piece of work, so a follow-up ("did Alice reply?") reaches the agent that remembers it. The
cost grows with use: every message to the coordinator carries the whole roster of agents, and every follow-up
("actually, make it Thursday") has to be routed to the right one by name. This is **agent overload**.

This repository keeps the continuity and removes the roster. Workers are disposable jobs, and earlier work is found
through the ids of the things it touched (an email thread, a draft, a calendar event), not through an agent's name.
It is evaluated against the original, a disposable-jobs control and the original with its email watcher fixed, on
real mailboxes from the public Enron corpus, a held-out mailbox and an independent benchmark.

**Read:** [the article](https://swagat404.github.io/agent-overload-design-and-eval/) (the story, in plain words) ·
[the design](docs/design.md) (every decision, its precedent and its evidence) ·
[all results](evals/bench/results/SUMMARY.md)

## Results

OpenPoke against this design, both on Claude Haiku 5.5:

| | OpenPoke | This design |
|---|---:|---:|
| Tokens the agent roster adds to every coordinator call, after 400 requests | 5,739 | 8 |
| Corrections applied cleanly when several jobs run at once | 44% | 92% |
| Duplicate drafts or bookings left behind, in 120 busy episodes | 55 | 3 |
| Memory kept at the real follow-up gap | 66% | 95% |
| Memory kept after 40–300 other requests | 62% | 93% |
| Memory kept on two held-out mailboxes, never looked at during development | 69% / 57% | 86% / 93% |
| WorkBench tasks done correctly | 72% | 88% |

**Where the gain comes from.** Two ablations separate the pieces: OpenPoke with only its email watcher fixed, and
disposable jobs without notes or the user profile.

| | OpenPoke, watcher fixed | Disposable jobs only | This design |
|---|---:|---:|---:|
| Corrections applied cleanly | 44% | 91% | 92% |
| Duplicate drafts or bookings | 57 | 0 | 3 |
| Memory kept, real follow-up gap | 89% | 96% | 95% |
| Memory kept, after 40–300 other requests | 70% | 87% | 93% |

- **Disposable jobs fix the overload itself.** Fixing OpenPoke's watcher doesn't: corrections stay at 44%.
- **Fixing the watcher recovers OpenPoke's lost promises at the usual gap**, but once the chat has forgotten an
  instruction, persistent agents still fall far behind.
- **Notes and the profile matter once the chat has forgotten**; at the usual gap they tie with disposable jobs alone.

Per-mailbox results, intervals and paired tests are in [SUMMARY.md](evals/bench/results/SUMMARY.md);
how it was tested, and its limits, in [the design document](docs/design.md#how-it-was-tested).

## Reproduce

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

pytest                                   # 47 deterministic checks: no model, no network, no keys
python -m evals.bench.growth             # the size of the problem, counted (no model)
python -m evals.bench.summary            # every headline number, from the saved results
```

The model-driven benchmarks need an OpenRouter key (`OPENROUTER_API_KEY`); commands and costs are in
[evals/bench/README.md](evals/bench/README.md). Saved judge answers (`evals/bench/results/judge_cache.jsonl`) let the
grading be re-run without model calls. `evals/bench/results/FROZEN.md` records the fingerprint of the code and
data the results came from, and every change made after it.

## Repository layout

| path | what it is |
|---|---|
| `server/` | the assistant (FastAPI): coordinator, disposable jobs, notes, email watches, user profile |
| `tests/` | deterministic guarantees, one per design property |
| `evals/bench/` | the benchmarks: growth, busy hour, memory over time, the judge, the summary |
| `evals/realworld/` | builds benchmark material from the Enron corpus; `data/` holds the built inputs |
| `evals/workbench/` | runner for WorkBench (COLM 2024), an independent benchmark |
| `evals/live/` | an end-to-end test against a real Gmail account |
| `imessage/` | an iMessage bridge (Photon Spectrum) for using the assistant from a phone |
| `web/` | OpenPoke's Next.js chat UI |
| `docs/` | the design document, the article and its figures |

## Running the assistant

1. Copy `.env.example` to `.env` and add an [OpenRouter](https://openrouter.ai/) key and, for Gmail, a
   [Composio](https://composio.dev/) key and Gmail auth config id.
2. Install and start the server, then the web app:
   ```bash
   pip install -r server/requirements.txt
   python -m server.server --reload
   npm install --prefix web && npm run dev --prefix web
   ```
3. Open [http://localhost:3000](http://localhost:3000), go to *Settings → Gmail* and connect an account.

| setting | default | effect |
|---|---|---|
| `OPENPOKE_ARCH` | `stateless` | `legacy` restores OpenPoke's persistent agents, for comparison |
| `OPENPOKE_NOTES` | `on` | `off` gives the control: disposable jobs without notes or the profile |
| `OPENPOKE_LEGACY_EMAIL_WATCHES` | `off` | `on` gives legacy mode the same email watches (the fixed-watcher baseline) |
| `OPENPOKE_MODEL` | `anthropic/claude-haiku-5.5` | the model for every role |

## Credits and license

Built on [OpenPoke](https://github.com/shlokkhemani/OpenPoke) by Shlok Khemani; its history is kept in this
repository, so every change can be diffed against the original (one early server log file, which held an API
key, was removed from that history). The benchmark mailboxes come from the
[Enron email corpus](https://www.cs.cmu.edu/~enron/) (CMU). MIT licensed; see [LICENSE](LICENSE). To cite this
work, see [CITATION.cff](CITATION.cff).
