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
tasks (`*-watches.json`); nothing else was re-run.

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
| benchmark code | `9b1ead9b8da758f0` |
| data: beck.json.gz, texts.json, meetings.json, standalone.json | unchanged (as above) |
| all | `4382ef1c354b08ee` |

`python -m evals.bench.freeze` prints these for the code as it is.
