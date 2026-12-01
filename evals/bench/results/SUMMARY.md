# Headline results

Computed by `python -m evals.bench.summary` from the final result files; frozen code: see `FROZEN.md`. Model: Claude Haiku 5.5 for every system.

### The overload, measured exactly (no model calls)

| past requests | weeks of use | persistent agents (upstream) | upstream: tokens per coordinator call | this design |
|---|---|---|---|---|
| 0 | 0.0 | 0 | 9 | 8 |
| 50 | 2.3 | 47 | 753 | 8 |
| 100 | 4.5 | 94 | 1,428 | 8 |
| 200 | 9.1 | 188 | 2,847 | 8 |
| 400 | 18.2 | 377 | 5,739 | 8 |
| 600 | 27.3 | 567 | 8,671 | 8 |
| 800 | 36.4 | 752 | 11,344 | 8 |
| 1000 | 45.5 | 913 | 13,846 | 8 |

### Busy hour (50 and 400 past tasks, 1–4 jobs at once; episodes per system: OpenPoke 120, OpenPoke + email watches 120, OpenPoke + watches + top-5 search 119, Disposable jobs (control) 120, This design 120)

| all episodes | OpenPoke | OpenPoke + email watches | OpenPoke + watches + top-5 search | Disposable jobs (control) | This design |
|---|---|---|---|---|---|
| corrections applied cleanly | 44% (35–53) | 44% (35–54) | 41% (32–50) | 91% (84–95) | 92% (85–96) |
| requests done right | 88% (82–92) | 91% (85–94) | 84% (77–88) | 92% (87–96) | 94% (90–97) |
| emails told exactly once (of those the watcher passed on) | 60% (48–71) | 61% (49–72) | 54% (42–66) | 77% (65–86) | 70% (58–80) |
| duplicate drafts or bookings | 55 | 57 | 56 | 0 | 3 |
| median seconds to answer, 400 tasks × 4 jobs | 39 | 41 | 40 | 26 | 30 |

### Memory, real follow-up gap (Sally Beck's mailbox) (runs per system: OpenPoke 180, OpenPoke + email watches 180, Disposable jobs (control) 180, This design 180)

| kept the memory (50 / 400 past tasks) | OpenPoke | OpenPoke + email watches | Disposable jobs (control) | This design |
|---|---|---|---|---|
| promises | 23% / 20% | 80% / 87% | 100% / 97% | 90% / 93% |
| its own work | 87% / 90% | 97% / 97% | 93% / 100% | 97% / 93% |
| preferences | 90% / 83% | 83% / 90% | 90% / 97% | 100% / 97% |
| all, with 95% interval | 66% (58–72) | 89% (83–93) | 96% (92–98) | 95% (91–97) |
| all at 50 past tasks, with 95% interval | 67% (56–76) | 87% (78–92) | 94% (88–98) | 96% (89–98) |
| all at 400 past tasks, with 95% interval | 64% (54–74) | 91% (83–95) | 98% (92–99) | 94% (88–98) |
| failures where the email watcher dropped the awaited email | 46 | 4 | 0 | 0 |
| coordinator prompt per call, 400 tasks (tokens) | 34.9k | 35.3k | 24.8k | 25.2k |

Paired, on the same moments (only the first system right vs only the second):

- This design vs Disposable jobs (control): 5 vs 7 (n=180, exact McNemar p=0.77)
- This design vs OpenPoke + email watches: 18 vs 7 (n=180, exact McNemar p=0.043)
- Disposable jobs (control) vs OpenPoke + email watches: 18 vs 5 (n=180, exact McNemar p=0.011)
- OpenPoke + email watches vs OpenPoke: 48 vs 6 (n=180, exact McNemar p=3.3e-09)

### Memory, long gap: 40–300 other requests in between (runs per system: OpenPoke 180, OpenPoke + email watches 180, OpenPoke + watches + top-5 search 180, Disposable jobs (control) 180, This design 180)

| kept the memory (50 / 400 past tasks) | OpenPoke | OpenPoke + email watches | OpenPoke + watches + top-5 search | Disposable jobs (control) | This design |
|---|---|---|---|---|---|
| promises | 27% / 10% | 80% / 73% | 80% / 77% | 90% / 83% | 90% / 93% |
| its own work | 90% / 87% | 90% / 73% | 83% / 83% | 83% / 80% | 97% / 80% |
| preferences | 83% / 77% | 53% / 50% | 67% / 63% | 90% / 93% | 100% / 97% |
| all, with 95% interval | 62% (55–69) | 70% (63–76) | 76% (69–81) | 87% (81–91) | 93% (88–96) |
| all at 50 past tasks, with 95% interval | 67% (56–76) | 74% (65–82) | 77% (67–84) | 88% (79–93) | 96% (89–98) |
| all at 400 past tasks, with 95% interval | 58% (47–67) | 66% (55–75) | 74% (65–82) | 86% (77–91) | 90% (82–95) |
| failures where the email watcher dropped the awaited email | 34 | 4 | 4 | 0 | 0 |
| coordinator prompt per call, 400 tasks (tokens) | 35.4k | 35.7k | 23.9k | 23.5k | 23.7k |

Paired, on the same moments (only the first system right vs only the second):

- This design vs Disposable jobs (control): 15 vs 4 (n=180, exact McNemar p=0.019)
- This design vs OpenPoke + email watches: 46 vs 5 (n=180, exact McNemar p=2.3e-09)
- Disposable jobs (control) vs OpenPoke + email watches: 42 vs 12 (n=180, exact McNemar p=5.2e-05)
- OpenPoke + email watches vs OpenPoke: 44 vs 30 (n=180, exact McNemar p=0.13)
- This design vs OpenPoke + watches + top-5 search: 37 vs 6 (n=180, exact McNemar p=1.6e-06)
- Disposable jobs (control) vs OpenPoke + watches + top-5 search: 34 vs 14 (n=180, exact McNemar p=0.0055)
- OpenPoke + watches + top-5 search vs OpenPoke + email watches: 31 vs 21 (n=180, exact McNemar p=0.21)

### Memory, held-out mailbox (Sara Shackleton), real gap, run once (runs per system: OpenPoke 180, OpenPoke + email watches 180, Disposable jobs (control) 180, This design 180)

| kept the memory (50 / 400 past tasks) | OpenPoke | OpenPoke + email watches | Disposable jobs (control) | This design |
|---|---|---|---|---|
| promises | 40% / 33% | 70% / 77% | 67% / 63% | 73% / 67% |
| its own work | 80% / 73% | 90% / 77% | 90% / 100% | 93% / 93% |
| preferences | 93% / 97% | 93% / 93% | 100% / 97% | 93% / 93% |
| all, with 95% interval | 69% (62–76) | 83% (77–88) | 86% (80–90) | 86% (80–90) |
| all at 50 past tasks, with 95% interval | 71% (61–79) | 84% (76–91) | 86% (77–91) | 87% (78–92) |
| all at 400 past tasks, with 95% interval | 68% (58–77) | 82% (73–89) | 87% (78–92) | 84% (76–91) |
| failures where the email watcher dropped the awaited email | 30 | 4 | 4 | 0 |
| coordinator prompt per call, 400 tasks (tokens) | 32.9k | 33.6k | 22.6k | 23.1k |

Paired, on the same moments (only the first system right vs only the second):

- This design vs Disposable jobs (control): 6 vs 7 (n=180, exact McNemar p=1)
- This design vs OpenPoke + email watches: 13 vs 9 (n=180, exact McNemar p=0.52)
- Disposable jobs (control) vs OpenPoke + email watches: 17 vs 12 (n=180, exact McNemar p=0.46)
- OpenPoke + email watches vs OpenPoke: 32 vs 7 (n=180, exact McNemar p=7e-05)

### Memory, second held-out mailbox (Vince Kaminski, built with the fixed material builders), real gap, run once (runs per system: OpenPoke 180, OpenPoke + email watches 180, Disposable jobs (control) 180, This design 180)

| kept the memory (50 / 400 past tasks) | OpenPoke | OpenPoke + email watches | Disposable jobs (control) | This design |
|---|---|---|---|---|
| promises | 10% / 10% | 97% / 90% | 93% / 100% | 93% / 83% |
| its own work | 97% / 90% | 90% / 93% | 97% / 97% | 100% / 97% |
| preferences | 77% / 60% | 83% / 63% | 93% / 93% | 93% / 93% |
| all, with 95% interval | 57% (50–64) | 86% (80–90) | 96% (91–98) | 93% (89–96) |
| all at 50 past tasks, with 95% interval | 61% (51–71) | 90% (82–95) | 94% (88–98) | 96% (89–98) |
| all at 400 past tasks, with 95% interval | 53% (43–63) | 82% (73–89) | 97% (91–99) | 91% (83–95) |
| failures where the email watcher dropped the awaited email | 48 | 4 | 2 | 3 |
| coordinator prompt per call, 400 tasks (tokens) | 25.2k | 25.5k | 16.3k | 16.6k |

Paired, on the same moments (only the first system right vs only the second):

- This design vs Disposable jobs (control): 5 vs 9 (n=180, exact McNemar p=0.42)
- This design vs OpenPoke + email watches: 23 vs 10 (n=180, exact McNemar p=0.035)
- Disposable jobs (control) vs OpenPoke + email watches: 24 vs 7 (n=180, exact McNemar p=0.0033)
- OpenPoke + email watches vs OpenPoke: 64 vs 12 (n=180, exact McNemar p=1e-09)

### WorkBench (independent benchmark, COLM 2024; its own tasks and grader)

| | OpenPoke | This design |
|---|---|---|
| tasks done correctly | 72% (64–80), n=120 | 88% (80–92), n=120 |
| tasks with wrong changes | 8 | 6 |

