# Agent overload: design and evaluation

[![tests](https://github.com/Swagat404/agent-overload-design-and-eval/actions/workflows/tests.yml/badge.svg)](https://github.com/Swagat404/agent-overload-design-and-eval/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Multi-agent assistants that keep a persistent sub-agent per task accumulate a roster that grows with every
request. Every message to the coordinator carries the whole roster, and every follow-up ("actually, make it
Thursday") has to be routed to the right agent by guessing. This is **agent overload**.

This repository removes its cause rather than managing it, in [OpenPoke](https://github.com/shlokkhemani/OpenPoke),
an open-source assistant in the style of Poke: workers are disposable jobs, and memory lives on the ids of the
things work touched (an email thread, a draft, a calendar event), not inside agents. It is evaluated against the
original, a disposable-jobs control and the original with its email watcher fixed, on real mailboxes from the
public Enron corpus, a held-out mailbox and an independent benchmark.

**Read:** [the article](https://swagat404.github.io/agent-overload-design-and-eval/) (the story, in plain words) ·
[the design](docs/design.md) (every decision, its precedent and its evidence) ·
[all results](evals/bench/results/SUMMARY.md)

## Results

Claude Haiku 5.5 for every system. Brackets are 95% intervals.

| | OpenPoke | OpenPoke + email watches | Disposable jobs (control) | This design |
|---|---|---|---|---|
| tokens the agent roster adds to every coordinator call, 400 past requests | 5,739 | 5,739 | 8 | 8 |
| corrections applied cleanly, 1–4 jobs at once (120 episodes) | 44% (35–53) | not run | 91% (84–95) | 92% (85–96) |
| duplicate drafts or bookings left behind (120 episodes) | 55 | not run | 0 | 3 |
| memory kept, real follow-up gap (180 moments) | 66% (58–72) | 89% (83–93) | 96% (92–98) | 95% (91–97) |
| memory kept, held-out mailbox (180 moments) | 69% (62–76) | 83% (77–88) | 86% (80–90) | 86% (80–90) |
| memory kept, 40–300 requests later, 400 past tasks (90 moments) | 58% (47–67) | 66% (55–75) | 86% (77–91) | 90% (82–95) |
| WorkBench, tasks done correctly (120 tasks) | 72% (64–80) | – | – | 88% (80–92) |

What the evidence supports, in order of confidence:

1. **Disposable jobs fix the overload.** Corrections reach the work they correct and nothing is left behind twice;
   the coordinator's prompt no longer grows with history.
2. **Most of OpenPoke's broken promises were a separate bug**: its email watcher judged an awaited reply routine
   and dropped it. Email watches fix that on their own (66% → 89%).
3. **With the watcher fixed on both sides, persistent agents still fall behind once the chat has forgotten**
   (66% against 86–90%). That gap is disposable jobs and the coordinator's rules together.
4. **Notes and the user profile help only after the chat has forgotten** (15 to 4 against the control on the
   same moments, p ≈ 0.02); they tie everywhere else, including on the held-out mailbox.

How it was tested, and its limits, are in [the design document](docs/design.md#how-it-was-tested).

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
