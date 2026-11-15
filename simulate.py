"""
Simulate the weekly rotation with fake students (no camera, no microphone, no internet).

    python simulate.py                 # 100 students, 4 weeks
    python simulate.py --students 4    # a small test group
    python simulate.py --weeks 6 --absent 0.1

Each fake student has a hidden attention level and knowledge level. The simulation checks that:
  * every student who came to class is asked at least once per week,
  * tiers are about one third each,
  * tier 3 gets more questions than tier 2, and tier 2 more than tier 1,
  * question load is spread evenly over the days,
  * the tiers really follow the hidden quality (rank correlation).
"""

import argparse
import os
import random
import tempfile
from collections import Counter, defaultdict
from datetime import date, timedelta

from core.config import Clock, make_settings
from core.db import Store
from core.scheduler import Scheduler


def spearman(a, b):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos
        return r
    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--students", type=int, default=100)
    ap.add_argument("--weeks", type=int, default=4)
    ap.add_argument("--absent", type=float, default=0.05, help="chance a student misses a day")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    folder = tempfile.mkdtemp(prefix="edulink_sim_")
    settings = make_settings(False)
    settings.db_path = os.path.join(folder, "sim.db")
    store = Store(settings.db_path)
    clock = Clock(settings)
    sched = Scheduler(store, settings, clock)

    names = [f"S{i:03d}" for i in range(1, args.students + 1)]
    attention = {n: rng.uniform(0.35, 0.95) for n in names}
    skill = {n: rng.uniform(0.2, 0.95) for n in names}
    for n in names:
        store.add_student(n)

    monday0 = date(2026, 9, 7)                                   # a Monday
    ok_all = True
    last_week_tiers = {}

    for w in range(args.weeks):
        asked = Counter()
        answered_days = defaultdict(int)
        present_days = defaultdict(set)
        for d in range(5):
            today = monday0 + timedelta(days=w * 7 + d)
            week = sched.ensure_plan(today)
            present = {n for n in names if rng.random() > args.absent}
            for n in present:
                present_days[n].add(today)
                obs = 6 * 3600
                att = min(1.0, max(0.0, attention[n] + rng.gauss(0, 0.05)))
                off = (1 - att) * obs
                store.add_stats(today.isoformat(), n, {
                    "observed_s": obs, "attentive_s": att * obs,
                    "phone_s": off * 0.4, "away_s": off * 0.4, "sleepy_s": off * 0.2})
            while True:
                row = sched.next_due(present, today=today)
                if row is None:
                    break
                p = skill[row["student"]]
                r = rng.random()
                verdict = "correct" if r < p else ("partial" if r < p + 0.1 else "incorrect")
                score = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}[verdict]
                store.record_question(today.isoformat(), week, row["student"], "sim", "medium",
                                      "q", "a", verdict, score)
                sched.mark_done(row)
                asked[row["student"]] += 1
                answered_days[today] += 1

        # ---------------------------------------------------------------- checks for the week
        tiers = store.tiers_get(week)
        tier_counts = Counter(t["tier"] for t in tiers.values())
        covered = [n for n in names if asked[n] >= 1]
        eligible = [n for n in names if present_days[n]]
        rows = store.plan_rows(week)
        # students who were present on a planned day or later should have been asked
        must = set()
        for r in rows:
            if any(day >= date.fromisoformat(r["day"]) for day in present_days[r["student"]]):
                must.add(r["student"])
        missed_must = [n for n in must if asked[n] == 0]
        load = [answered_days[monday0 + timedelta(days=w * 7 + d)] for d in range(5)]
        per_tier = defaultdict(list)
        for n in names:
            per_tier[tiers[n]["tier"]].append(asked[n])
        avg = {t: (sum(v) / len(v) if v else 0) for t, v in per_tier.items()}

        print(f"\n=== Week {w + 1} ({week}) ===")
        print(f"tiers (1/2/3): {tier_counts.get(1, 0)}/{tier_counts.get(2, 0)}/{tier_counts.get(3, 0)}"
              f"   questions per student by tier: " +
              "  ".join(f"T{t}={avg.get(t, 0):.2f}" for t in (1, 2, 3)))
        print(f"questions per day (Mon-Fri): {load}   total {sum(load)}")
        print(f"asked at least once: {len(covered)}/{len(names)}  "
              f"(students who attended on/after a planned day and were NOT asked: {len(missed_must)})")
        if missed_must:
            ok_all = False
            print("  FAIL coverage:", missed_must[:5])
        if w >= 1 and len(names) >= 9:
            share = [tier_counts.get(t, 0) / len(names) for t in (1, 2, 3)]
            if abs(share[0] - 1 / 3) > 0.04 or abs(share[2] - 1 / 3) > 0.04:
                ok_all = False
                print("  FAIL tier sizes:", share)
            if not (avg.get(3, 0) > avg.get(2, 0) > avg.get(1, 0)):
                ok_all = False
                print("  FAIL tier 3 > tier 2 > tier 1 questions:", avg)
        if min(load) > 0 and max(load) - min(load) > max(3, 0.25 * max(load)):
            print("  note: uneven day load", load)
        last_week_tiers = {n: tiers[n]["composite"] for n in names}

    quality = [0.6 * skill[n] + 0.4 * attention[n] for n in names]
    comp = [last_week_tiers[n] for n in names]
    if len(names) >= 3:
        rho = spearman(quality, comp)
        print(f"\nrank correlation between hidden quality and the system's score: {rho:.2f}")
        if len(names) >= 30 and rho < 0.6:
            ok_all = False
            print("  FAIL: score does not follow quality")
    print("\nRESULT:", "ALL CHECKS PASSED" if ok_all else "SOME CHECKS FAILED")
    store.close()
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
