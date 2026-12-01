"""Fingerprint of everything a benchmark result depends on: the server, the benchmark code and its data.

    python -m evals.bench.freeze            # prints the fingerprint of the code as it is now
    python -m evals.bench.freeze --write    # records it in results/FROZEN.md (done once, before the final runs)

Compare the printed fingerprint with the one recorded in FROZEN.md: where they differ, FROZEN.md says what changed
after the freeze and why.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PARTS = {
    "server (the systems under test)": ["server"],
    "benchmark code": ["evals/bench", "evals/mailbox.py", "evals/world.py", "evals/realworld"],
}
SKIP = {"__pycache__", "results", "cache", "data.before", "pong_support"}
DATA = ["evals/realworld/data/beck.json.gz", "evals/realworld/data/texts.json", "evals/realworld/data/meetings.json",
        "evals/realworld/data/standalone.json"]


def _files(paths):
    for p in paths:
        path = ROOT / p
        items = [path] if path.is_file() else sorted(path.rglob("*"))
        for f in items:
            if f.is_file() and not any(part in SKIP or part.startswith("data.before") for part in f.relative_to(ROOT).parts) \
                    and f.suffix in (".py", ".md") and "server/data" not in str(f.relative_to(ROOT)):
                yield f


def digest(files) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(str(f.relative_to(ROOT)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def main() -> None:
    import sys

    rows = [(name, digest(_files(paths))) for name, paths in PARTS.items()]
    rows += [(f"data: {Path(d).name}", digest([ROOT / d])) for d in DATA]
    total = hashlib.sha256("".join(h for _, h in rows).encode()).hexdigest()[:16]
    table = [f"| {n} | `{h}` |" for n, h in rows]
    if "--write" not in sys.argv[1:]:
        print("\n".join(["| part | sha256 (first 16) |", "|---|---|"] + table + [f"| all | `{total}` |"]))
        return
    out = ROOT / "evals" / "bench" / "results" / "FROZEN.md"
    out.write_text("\n".join([f"# Frozen for the final runs: `{total}`", "",
                              f"Recorded {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}. Recompute with "
                              "`python -m evals.bench.freeze`.", "", "| part | sha256 (first 16) |", "|---|---|"]
                             + [f"| {n} | `{h}` |" for n, h in rows]) + "\n")
    print(total)


if __name__ == "__main__":
    main()
