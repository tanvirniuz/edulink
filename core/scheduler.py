"""
Weekly question scheduler and tier engine.

Every week:
  1. Students are ranked by a combined score (answer quality + attention) into three tiers:
     top third = tier 1, middle = tier 2, bottom third = tier 3.
     Students without enough evidence yet stay in tier 2 ("not enough data").
  2. Each student gets a weekly quota by tier (default 1 / 2 / 3 questions).
  3. Their question days are spread over the school week so every day carries a similar load.
  4. During the day the robot asks whoever is due and present. Missed students carry over
     to the next day until the week ends.

Nothing here talks to a camera or microphone, so it can be tested with fake data
(see simulate.py).
"""

import itertools
import random
from collections import Counter
from datetime import date, timedelta


class Scheduler:
    def __init__(self, store, settings, clock):
        self.store = store
        self.s = settings
        self.clock = clock

    # ------------------------------------------------------------ calendar helpers
    @staticmethod
    def week_key(d):
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"

    @staticmethod
    def monday_of(d):
        return d - timedelta(days=d.weekday())

    def _remaining_days(self, today):
        monday = self.monday_of(today)
        out = []
        for wd in self.s.school_weekdays:
            day = monday + timedelta(days=wd)
            if day >= today:
                out.append(day.isoformat())
        return out

    def quota(self, tier):
        return int(self.s.questions_per_week.get(tier, 1))

    # ------------------------------------------------------------ scoring
    def scores(self, student, today):
        start = (today - timedelta(days=self.s.lookback_days)).isoformat()
        end = today.isoformat()
        t = self.store.totals(student, start, end)
        on = t["attentive_s"]
        off = t["sleepy_s"] + t["phone_s"] + t["away_s"]
        att_obs = on + off                                   # neutral seconds are ignored
        attention = (on + self.s.prior_att * self.s.prior_att_seconds) / (att_obs + self.s.prior_att_seconds)
        total, n = self.store.perf(student, start, end)
        perf = (total + self.s.prior_perf * self.s.prior_perf_weight) / (n + self.s.prior_perf_weight)
        composite = self.s.w_performance * perf + self.s.w_attention * attention
        confident = att_obs >= self.s.min_observed_s and n >= self.s.min_answered
        return {"perf": perf, "attention": attention, "composite": composite,
                "observed_s": att_obs, "answered": n, "confident": confident}

    def compute_tiers(self, students, today):
        scored = {s: self.scores(s, today) for s in students}
        ranked = sorted((s for s in students if scored[s]["confident"]),
                        key=lambda s: (-scored[s]["composite"], s))
        m = len(ranked)
        k = int(round(m * self.s.tier_share)) if m >= 3 else 0
        tiers = {s: 2 for s in students}
        for s in ranked[:k]:
            tiers[s] = 1
        for s in (ranked[m - k:] if k else []):
            tiers[s] = 3
        return {s: (tiers[s], scored[s]) for s in students}

    # ------------------------------------------------------------ weekly plan
    def _choose_days(self, student, week, q, days, load):
        rng = random.Random(f"{week}|{student}")
        best = None
        for combo in itertools.combinations(days, q):
            spacing = 0
            if q > 1:
                ords = [date.fromisoformat(d).toordinal() for d in combo]
                spacing = min(b - a for a, b in zip(ords, ords[1:]))
            score = sum(load[d] for d in combo) - 0.3 * spacing + rng.random() * 0.01
            if best is None or score < best[0]:
                best = (score, combo)
        return best[1]

    def ensure_plan(self, today=None):
        """Idempotent: call as often as you like. Creates this week's tiers and plan once,
        and adds late-joining students to the remaining days."""
        today = today or self.clock.today()
        week = self.week_key(today)
        self.store.plan_missed(week)
        days = self._remaining_days(today)
        students = self.store.students()
        if not days or not students:
            return week

        tiers = self.store.tiers_get(week)
        if not tiers:                                         # first call this week: rank everybody
            for s, (tier, sc) in self.compute_tiers(students, today).items():
                self.store.tier_set(week, s, tier, sc["composite"], sc["perf"], sc["attention"], sc["confident"])
            tiers = self.store.tiers_get(week)
        for s in students:                                    # late joiners: provisional tier 2
            if s not in tiers:
                sc = self.scores(s, today)
                self.store.tier_set(week, s, 2, sc["composite"], sc["perf"], sc["attention"], False)
        tiers = self.store.tiers_get(week)

        planned = self.store.plan_students(week)
        missing = [s for s in students if s not in planned]
        if not missing:
            return week
        load = Counter(self.store.plan_load(week))
        # heavy quotas first, so they get the emptiest days
        for s in sorted(missing, key=lambda x: (-self.quota(tiers[x]["tier"]), x)):
            q = min(self.quota(tiers[s]["tier"]), len(days))
            for d in self._choose_days(s, week, q, days, load):
                self.store.plan_add(week, s, d)
                load[d] += 1
        return week

    # ------------------------------------------------------------ during the day
    def due(self, today=None):
        today = today or self.clock.today()
        week = self.week_key(today)
        rows = self.store.plan_due(week, today.isoformat())
        return sorted(rows, key=lambda r: (r["day"], -r["tier"], r["student"]))

    def next_due(self, present, prefer=(), exclude=(), today=None):
        """Claim and return the next student to ask (or None).
        Order: oldest unanswered first, then distracted students (a question brings them back),
        then higher tier, then name."""
        today = today or self.clock.today()
        rows = [r for r in self.due(today) if r["student"] in present and r["student"] not in exclude]
        rows.sort(key=lambda r: (r["day"], r["student"] not in prefer, -r["tier"], r["student"]))
        for r in rows:
            if self.store.plan_claim(r["week"], r["student"], r["day"]):
                r = dict(r)
                r["attempts"] += 1
                return r
        return None

    def mark_done(self, row):
        self.store.plan_set(row["week"], row["student"], row["day"], "done")

    def mark_no_answer(self, row):
        if row["attempts"] >= self.s.max_attempts:
            self.store.plan_set(row["week"], row["student"], row["day"], "no_answer")
        else:
            self.store.plan_set(row["week"], row["student"], row["day"], "pending")

    def release(self, row):
        """Question could not be generated (for example the AI was offline): try again later."""
        self.store.plan_set(row["week"], row["student"], row["day"], "pending", attempts_delta=-1)

    # ------------------------------------------------------------ reporting helpers
    def week_summary(self, week):
        rows = self.store.plan_rows(week)
        per_day = Counter(r["day"] for r in rows)
        per_status = Counter(r["status"] for r in rows)
        return {"per_day": dict(sorted(per_day.items())), "per_status": dict(per_status), "rows": rows}
