"""Final exam: 60 simulated shops never used while building the model, run in parallel.

    uv run python -m evaluation.holdout
"""

from __future__ import annotations

import statistics
import sys
from concurrent.futures import ProcessPoolExecutor

from evaluation.simulate import compare

SHOPS, SEED, WARMUP, DAYS = 20, 9000, 45, 45


def one(job: tuple[str, int]):
    kind, seed = job
    return kind, compare(kind, seed, WARMUP, DAYS, ["habit", "old", "new", "perfect"])


def main() -> None:
    jobs = [(k, SEED + i) for k in ("vendor", "kirana", "pharmacy") for i in range(SHOPS)]
    with ProcessPoolExecutor(max_workers=8) as pool:
        done = list(pool.map(one, jobs))
    print(f"{SHOPS} unseen shops per type, {WARMUP} days of history, then {DAYS} days measured. Per shop per month.\n")
    print(f"{'type':10}{'profit: habit':>14}{'old model':>11}{'new model':>11}{'perfect':>9}"
          f"{'waste: habit':>14}{'new':>7}{'7-day error':>13}{'plain avg':>11}{'range ok':>10}")
    k = 30 / DAYS / SHOPS
    for kind in ("vendor", "kirana", "pharmacy"):
        rows = [r for kd, r in done if kd == kind]
        n = [r["new"] for r in rows]
        act = sum(x.actual for x in n)
        p = {q: sum(r[q].profit for r in rows) * k for q in rows[0]}
        print(f"{kind:10}{p['habit']:14.0f}{p['old']:11.0f}{p['new']:11.0f}{p['perfect']:9.0f}"
              f"{sum(r['habit'].waste for r in rows) * k:14.0f}{sum(x.waste for x in n) * k:7.0f}"
              f"{sum(x.abs_err for x in n) / act:13.1%}{sum(x.avg_err for x in n) / act:11.1%}"
              f"{sum(x.inside for x in n) / sum(x.checked for x in n):10.0%}")
    rows = [r for _, r in done]
    gains = sorted(r["new"].profit / r["habit"].profit - 1 for r in rows if r["habit"].profit > 0)
    print(f"\nnew beats old in {sum(r['new'].profit > r['old'].profit for r in rows)}/{len(rows)} shops, "
          f"beats buying by habit in {sum(r['new'].profit > r['habit'].profit for r in rows)}/{len(rows)}")
    print(f"profit vs habit: worst {gains[0]:+.0%}, median {statistics.median(gains):+.0%}, best {gains[-1]:+.0%}")


if __name__ == "__main__":
    sys.exit(main())
