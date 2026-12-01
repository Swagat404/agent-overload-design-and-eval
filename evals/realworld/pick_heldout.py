"""Choose the next held-out mailbox by a fixed rule, before anything in it is looked at.

    python -m evals.realworld.pick_heldout /path/to/maildir

The rule: among mailboxes not yet used, the one whose owner sent the most email inside the benchmark window (the
same window as every account). Only sent mail is counted, from headers alone, so nothing is read before the choice.
The account then needs at least 420 requests for its "now" (build.setup_for) and enough material for every one of
the 30 moments (5 of each kind); if the chosen one falls short, the next one on the list is taken. (mann-k, first on
the list after the first held-out account, had only 2 of the 5 meeting moments, so kaminski-v was used.)
"""

from __future__ import annotations

import email
import sys
from email.utils import parsedate_to_datetime
from pathlib import Path

from .build import WINDOW

USED = {"beck-s", "shackleton-s"}


def sent_in_window(box: Path) -> int:
    seen = set()  # the same message sits in several sent folders
    for folder in box.iterdir():
        if not folder.is_dir() or "sent" not in folder.name.lower():
            continue
        for path in folder.rglob("*"):
            if not path.is_file():
                continue
            try:
                with path.open("rb") as f:
                    head = email.message_from_binary_file(f, _class=email.message.Message)
                at = parsedate_to_datetime(head["Date"])
            except Exception:
                continue
            if WINDOW[0] <= at < WINDOW[1]:
                seen.add(head["Message-ID"] or str(path))
    return len(seen)


def main() -> None:
    root = Path(sys.argv[1])
    ranked = sorted(((sent_in_window(b), b.name) for b in root.iterdir() if b.is_dir() and b.name not in USED),
                    reverse=True)
    for n, name in ranked[:10]:
        print(f"{n:6d}  {name}")


if __name__ == "__main__":
    main()
