# Frozen for the final runs: `0a4efbc04135d073`

Recorded 2026-11-30 07:01 UTC. Recompute with `python -m evals.bench.freeze`.

| part | sha256 (first 16) |
|---|---|
| server (the systems under test) | `b385526b40bd4279` |
| benchmark code | `55200d9d1e0acf87` |
| data: beck.json.gz | `217ce47e74768f01` |
| data: texts.json | `da3eee9ddca45607` |
| data: meetings.json | `ba6bc02b4572f53c` |
| data: standalone.json | `ff60bc0ed5fce4cb` |

## After the freeze

One change was made to the benchmark code after this fingerprint, and none to the server (the systems under test):
an `EVAL_MAILBOX` switch so the same benchmark can be built from a held-out account (Sara Shackleton's mailbox),
never looked at while developing. It is additive. With the switch unset, the default account is read exactly as
before: `tests/test_bench_graders.py::test_default_account_is_the_frozen_one` pins the data files and "now", and
all 893 of the default account's instructions still match texts written before the freeze, so nothing the final
runs read changed. The server fingerprint above still matches the submitted code.

Two robustness fixes to the benchmark's own model calls followed, during the final runs: the judge and the text
writer now split a batch the model answered unusably and retry the halves, instead of crashing. The rubric, the
grading rules and every saved answer are unchanged. The judge fix let one crashed busy-hour episode be re-run;
the text writer fix let the held-out account's texts finish (the first held-out attempt, with 455 of 755 texts
missing, is kept locally, not in this repository, and not reported).

## The fixed-watcher baseline, and publication

After the final runs, a reviewer asked whether the gain over OpenPoke was just its email watcher. To answer it, a
fourth system was added: OpenPoke's persistent agents with the same email watches the other systems have
(`openpoke+watches`). This changed the server, behind a switch that is off by default
(`OPENPOKE_LEGACY_EMAIL_WATCHES`): the watch tool, the watcher's pass-through for an awaited email, and one line
in each prompt, for legacy mode only. It was run on the real gap, the held-out mailbox and the long gap at 400
tasks, and later, on the published code, on the busy hour and the long gap at 50 tasks (`*-watches.json`).
Nothing else was re-run.

The three original systems are unaffected, and this was checked two ways:

- The frozen server was rebuilt by undoing the change, and it hashes to the recorded `b385526b40bd4279` exactly.
- `evals/bench/arm_digest.py` hashes what each original system's model sees (the coordinator prompt, a job's
  prompt, the job tools, and the watcher's decision on an awaited, an unawaited and a flagged email). The rebuilt
  frozen server and the submitted one print the same digest.

For publication, comments and docstrings were reworded and the benchmark's adapter for a private assistant was
removed, along with the code paths that called it; none of this is read by a model or used in a run of the four
systems (the digest above is from the submitted code). `freeze.py` now prints unless given `--write`. The
fingerprint of the submitted code:

| part | sha256 (first 16) |
|---|---|
| server (the systems under test) | `c49a77c578098bae` |
| benchmark code | `11a5b2dcf4a1838f` |
| data: beck.json.gz, texts.json, meetings.json, standalone.json | unchanged (as above) |
| all | `f208d189d5f580a9` |

`python -m evals.bench.freeze` prints these for the code as it is.

The two later runs read the same summarized background histories as every other system. Those summaries are
cached under a hash of the summarizer's source, which changed only in comments and docstrings for publication
(its code, compared with comments and docstrings stripped, is identical to the frozen one, and
`prompt_builder.py` is byte-identical). The frozen caches (`bg50-702ac522`, `bg400-afad9815`) were copied to the
names the published code looks up, and checked byte for byte, so no history was summarized again.

## A second held-out mailbox

Three of held-out mailbox 1's thirty moments turned out to be flawed material (an FYI read as an invitation, a
rewritten text that turned the awaited person into an ambiguous "she", and a "16:00 GMT" invitation keyed without
its time zone). The fixes went into the material builders only: `realworld/meetings.py` now keys meeting times in
the owner's local time and rejects an FYI as an invitation, and `realworld/texts.py` keeps the awaited person's name.
No system, grader or saved result changed, and mailbox 1's material and results were left as they were.

A second held-out mailbox was then built with the fixed builders, chosen by the rule in `realworld/pick_heldout.py`
before any of its mail was read: mann-k came first but supplied only 2 of the 5 meeting moments, so kaminski-v
(Vince Kaminski) was used. All four systems were run on it once (`heldout2-mem-real.json`).

## OpenPoke's suggested fix: roster search

To test the fix OpenPoke's author sketched, a switch was added that is off by default
(`OPENPOKE_LEGACY_ROSTER_TOP_K`, `server/services/execution/roster_search.py`): in legacy mode, the coordinator is
shown only the k agents whose descriptions (name and first request) are most similar to the message, by
`openai/text-embedding-3-small` embeddings. With k = 5 and email watches on, it was run once on the busy hour and
the long gap (`busy-search.json`, `mem-long-search.json`). The long-gap run stopped at 147 of 180 runs when the
account ran out of credit; the remaining 33 were run after it was topped up, by the same command, which keeps
finished runs. No other system was re-run. `evals/bench/arm_digest.py` prints the same line for the previous
commit and for the code with the switch, so the four earlier systems are unchanged.
