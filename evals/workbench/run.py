"""OpenPoke vs this fork on WorkBench, an existing, independent benchmark.

WorkBench (Styles et al., COLM 2024; MIT; github.com/olly-styles/WorkBench) has 690 workplace tasks over
five sandboxes: email, calendar, web analytics, a CRM and project management. Its own evaluator grades
them: it replays the agent's actions and compares the final database state with the ground truth's, and
flags unwanted side effects. Nothing here grades.

Each task is one user message to the whole assistant (coordinator and workers), on an empty account,
so this measures the harness as a whole, not overload. Every arm gets the same message: WorkBench's date
line, the task, and WorkBench's own "act without confirmation" instruction (OpenPoke otherwise drafts
and asks before acting). The workers get WorkBench's 26 tools in place of Gmail.

Arms:
    upstream   unmodified OpenPoke (only the model is set, since its default is retired)
    legacy     this fork with OPENPOKE_ARCH=legacy: upstream's architecture plus the gap fixes
    ours       this fork's design

    WORKBENCH_DIR=... UPSTREAM_DIR=... OPENROUTER_API_KEY=... \\
        python -m evals.workbench.run --arms upstream ours --per-domain 20 --budget 5
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

FORK = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results"
MODEL = os.environ.get("OPENPOKE_MODEL", "anthropic/claude-haiku-5.5")
DOMAINS = ["email", "calendar", "analytics", "customer_relationship_manager", "project_management", "multi_domain"]


def workbench() -> Path:
    path = Path(os.environ.get("WORKBENCH_DIR", ""))
    if not (path / "src" / "evals" / "evaluation.py").exists():
        sys.exit("Set WORKBENCH_DIR to a clone of github.com/olly-styles/WorkBench")
    return path


def checkout(arm: str) -> Path:
    if arm == "upstream":
        path = Path(os.environ.get("UPSTREAM_DIR", ""))
        if not (path / "server" / "agents").exists():
            sys.exit("Set UPSTREAM_DIR to a clone of github.com/shlokkhemani/openpoke")
        return path
    return FORK


def tasks(per_domain: int, seed: int = 0) -> List[Dict]:
    """A fixed, seeded sample: the same tasks for every arm."""

    import pandas as pd

    out = []
    for domain in DOMAINS:
        df = pd.read_csv(workbench() / "data" / "processed" / "tasks_and_outcomes" / f"{domain}_tasks_and_outcomes.csv")
        rows = list(df.itertuples(index=False))
        for i in sorted(random.Random(f"{seed}:{domain}").sample(range(len(rows)), min(per_domain, len(rows)))):
            out.append({"domain": domain, "index": i, "task": rows[i].task, "outcome": ast.literal_eval(rows[i].outcome)})
    return out


def message(task: str) -> str:
    sys.path.insert(0, str(workbench()))
    from src.data_generation.data_generation_utils import HARDCODED_CURRENT_TIME as now
    from src.evals.agent import ACT_WITHOUT_CONFIRMATION_SUFFIX

    return (f"Today's date is {now.strftime('%A')}, {now.date()} and the current time is {now.time()}. "
            f"Meetings must not start before 9am or end after 6pm.\n\n{task}\n\n{ACT_WITHOUT_CONFIRMATION_SUFFIX.strip()}")


def run_one(arm: str, t: Dict, timeout: float) -> Dict:
    from src.data_generation.data_generation_utils import HARDCODED_CURRENT_TIME as now

    home = Path(tempfile.mkdtemp(prefix=f"wb-{arm}-"))
    shutil.copytree(checkout(arm) / "server", home / "server", ignore=shutil.ignore_patterns("data", "__pycache__"))
    env = {**os.environ, "WB_MODEL": MODEL, "WB_ORACLE": json.dumps(t["outcome"]), "PYTHONPATH": os.pathsep.join([str(home), str(workbench()), str(FORK)]),
           "OPENPOKE_ARCH": "legacy" if arm == "legacy" else "stateless", "OPENPOKE_MODEL": MODEL}
    job = {"arch": "legacy" if arm in ("upstream", "legacy") else arm, "text": message(t["task"]),
           "now": now.isoformat(), "timeout": timeout}
    proc = subprocess.run([sys.executable, "-m", "evals.workbench.task"], input=json.dumps(job), env=env, cwd=workbench(),
                          capture_output=True, text=True, timeout=timeout + 120)
    shutil.rmtree(home, ignore_errors=True)
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("WB_RESULT ")), None)
    out = json.loads(line[len("WB_RESULT "):]) if line else {"actions": [], "replies": [], "usage": {},
                                                             "error": (proc.stderr or "no result")[-300:]}
    return {"arm": arm, **{k: t[k] for k in ("domain", "index", "task")}, **out}


def grade(row: Dict, outcome: List[str]) -> Dict:
    """WorkBench's own verdicts."""

    from src.evals.evaluation import has_side_effects, is_correct
    from src.tools.state import reset_state

    error = row["error"] or ("api error" if (row["usage"] or {}).get("errors") else "")
    correct = is_correct(row["actions"], outcome, error)
    reset_state()
    side = has_side_effects(row["actions"], correct)
    reset_state()
    return {**row, "correct": bool(correct), "side_effects": bool(side), "valid": not (row["usage"] or {}).get("errors")}


def report(rows: List[Dict]) -> str:
    from evals.bench.run import wilson

    rows = [r for r in rows if r["valid"]]
    arms = [a for a in ("upstream", "legacy", "ours") if any(r["arm"] == a for r in rows)]
    out = ["| domain | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
    for domain in DOMAINS + ["all"]:
        cells = []
        for a in arms:
            rs = [r for r in rows if r["arm"] == a and (domain == "all" or r["domain"] == domain)]
            p, lo, hi = wilson(sum(r["correct"] for r in rs), len(rs))
            cells.append(f"{p:.0f}% ({lo:.0f}–{hi:.0f}, n={len(rs)})" if rs else "-")
        out.append(f"| {domain} | " + " | ".join(cells) + " |")
    side = " · ".join(f"{a}: {sum(r['side_effects'] for r in rows if r['arm'] == a)}" for a in arms)
    spend = sum((r["usage"] or {}).get("cost", 0) for r in rows)
    return "\n".join(out + ["", f"Tasks with unwanted side effects: {side}", f"Spend: ${spend:.2f}"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", nargs="+", default=["upstream", "ours"])
    ap.add_argument("--per-domain", type=int, default=20)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--timeout", type=float, default=240)
    ap.add_argument("--budget", type=float, default=5.0)
    ap.add_argument("--tag", default="workbench")
    args = ap.parse_args()
    sys.path.insert(0, str(workbench()))
    os.chdir(workbench())  # WorkBench reads its sandbox data relative to its own folder
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{args.tag}.json"
    rows = [r for r in (json.loads(out.read_text()) if out.exists() else []) if r["valid"]]  # resume
    done = {(r["arm"], r["domain"], r["index"]) for r in rows}
    todo = [(a, t) for t in tasks(args.per_domain) for a in args.arms if (a, t["domain"], t["index"]) not in done]
    outcome = {(t["domain"], t["index"]): t["outcome"] for t in tasks(args.per_domain)}
    print(f"{len(todo)} runs to do ({len(rows)} kept), model {MODEL}", flush=True)
    spent = 0.0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_one, a, t, args.timeout) for a, t in todo]
        for i, fut in enumerate(futures, 1):
            row = grade(fut.result(), outcome[(fut.result()["domain"], fut.result()["index"])])
            rows.append(row)
            spent += (row["usage"] or {}).get("cost", 0)
            if spent > args.budget:
                for f in futures:
                    f.cancel()
                print(f"  stopping: spent ${spent:.2f} of ${args.budget:.2f}", flush=True)
                break
            if i % 10 == 0:
                out.write_text(json.dumps(rows, indent=1, default=str))
                print(f"  {i}/{len(todo)}  spend ${spent:.2f}", flush=True)
    out.write_text(json.dumps(rows, indent=1, default=str))
    text = f"WorkBench, {MODEL}\n\n" + report(rows)
    (RESULTS / f"{args.tag}.md").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
