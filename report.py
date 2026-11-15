"""
Weekly teacher report.

    python report.py                 # latest week in the database
    python report.py --week 2026-W44
    python report.py --demo          # report of the last demo run

Writes data/reports/report_<week>.html and .csv, and prints a short summary.
The numbers are indicators from a camera and short spoken quizzes. They can be wrong.
Use them to start a conversation with a student, never as a grade or a punishment.
"""

import argparse
import csv
import html
import os
import sys
from collections import defaultdict
from datetime import date, timedelta

from core.config import Clock, make_settings
from core.db import Store
from core.scheduler import Scheduler

TIER_NAME = {1: "Tier 1 (confident)", 2: "Tier 2 (developing)", 3: "Tier 3 (needs support)"}


def pct(x):
    return "-" if x is None else f"{100 * x:.0f}%"


def build(store, sched, week):
    y, w = week.split("-W")
    monday = date.fromisocalendar(int(y), int(w), 1)
    sunday = monday + timedelta(days=6)
    students = store.students()
    tiers = store.tiers_get(week)
    nxt = sched.compute_tiers(students, sunday)
    plan = defaultdict(list)
    for r in store.plan_rows(week):
        plan[r["student"]].append(r)
    qs = defaultdict(list)
    for q in store.questions_in_week(week):
        qs[q["student"]].append(q)

    rows = []
    for s in students:
        t = store.totals(s, monday.isoformat(), sunday.isoformat())
        on = t["attentive_s"]
        off = t["sleepy_s"] + t["phone_s"] + t["away_s"]
        answered = [q for q in qs[s] if q["verdict"] in ("correct", "partial", "incorrect")]
        correct = sum(q["score"] or 0 for q in answered) / len(answered) if answered else None
        statuses = [p["status"] for p in plan[s]]
        rows.append({
            "student": s,
            "tier_now": tiers[s]["tier"] if s in tiers else 2,
            "tier_next": nxt[s][0],
            "score_now": nxt[s][1]["composite"],
            "confident": nxt[s][1]["confident"],
            "attention": on / (on + off) if on + off > 0 else None,
            "minutes": t["observed_s"] / 60,
            "phone_min": t["phone_s"] / 60,
            "sleepy_min": t["sleepy_s"] / 60,
            "away_min": t["away_s"] / 60,
            "planned": len(plan[s]),
            "answered": len(answered),
            "correct": correct,
            "no_answer": sum(1 for q in qs[s] if q["verdict"] == "no_answer"),
            "not_asked": sum(1 for x in statuses if x in ("pending", "missed")),
        })
    return monday, sunday, rows


def write_csv(path, rows):
    cols = list(rows[0].keys()) if rows else []
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow([round(v, 3) if isinstance(v, float) else v for v in (r[c] for c in cols)])


def write_html(path, week, monday, sunday, rows, summary):
    e = html.escape
    body = []
    for r in sorted(rows, key=lambda r: (-r["tier_now"], r["student"])):
        body.append(
            "<tr>"
            f"<td>{e(r['student'])}</td><td>{e(TIER_NAME[r['tier_now']])}</td>"
            f"<td>{e(TIER_NAME[r['tier_next']])}{'' if r['confident'] else ' *'}</td>"
            f"<td>{100 * r['score_now']:.0f}</td><td>{pct(r['attention'])}</td>"
            f"<td>{pct(r['correct'])}</td><td>{r['answered']}/{r['planned']}</td>"
            f"<td>{r['minutes']:.0f}</td><td>{r['phone_min']:.1f}</td>"
            f"<td>{r['sleepy_min']:.1f}</td><td>{r['away_min']:.1f}</td>"
            f"<td>{r['no_answer']}</td><td>{r['not_asked']}</td></tr>")
    support = [r["student"] for r in rows if r["tier_next"] == 3 and r["confident"]]
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>EduLink report {e(week)}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:24px;color:#1b1f24;background:#fff}}
h1{{font-size:22px}} h2{{font-size:16px;margin-top:28px}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{border-bottom:1px solid #d8dee4;padding:6px 8px;text-align:left}}
th{{background:#f4f6f8;position:sticky;top:0}}
.note{{background:#fff8e1;border:1px solid #f0d98a;padding:10px 12px;border-radius:6px;font-size:13px}}
.wrap{{overflow-x:auto}}
@media (prefers-color-scheme:dark){{body{{background:#14181d;color:#e6e9ec}}
th{{background:#1d232a}}th,td{{border-color:#2c343c}}.note{{background:#2a2412;border-color:#5d4f1e}}}}
</style></head><body>
<h1>EduLink weekly report: {e(week)} ({monday} to {sunday})</h1>
<p class="note">These numbers come from a camera and short spoken quizzes, so they can be wrong
(glasses, lighting, speech recognition mistakes). Use them to start a conversation with a student,
never as a grade or a punishment. * = not enough data yet, so this student stays in Tier 2.</p>
<h2>Summary</h2><p>{e(summary)}</p>
<h2>Suggested for extra support next week</h2>
<p>{e(', '.join(support)) if support else 'None yet.'}</p>
<h2>All students</h2><div class="wrap"><table>
<tr><th>Student</th><th>Tier this week</th><th>Tier next week</th><th>Score now (0-100)</th>
<th>Attention this week</th><th>Answers correct</th><th>Answered / planned</th>
<th>Minutes seen</th><th>Phone min</th><th>Sleepy min</th><th>Away min</th>
<th>No answer</th><th>Not asked</th></tr>
{''.join(body)}</table></div></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week")
    ap.add_argument("--demo", action="store_true")
    args = ap.parse_args()

    settings = make_settings(args.demo)
    if not os.path.exists(settings.db_path):
        print("No database yet:", settings.db_path, "- run main.py first.")
        sys.exit(1)
    store = Store(settings.db_path)
    sched = Scheduler(store, settings, Clock(settings))
    week = args.week or store.latest_week()
    if not week:
        print("The database has no weekly plan yet.")
        sys.exit(1)

    monday, sunday, rows = build(store, sched, week)
    if not rows:
        print("No students in the database.")
        sys.exit(1)

    total_planned = sum(r["planned"] for r in rows)
    total_answered = sum(r["answered"] for r in rows)
    covered = sum(1 for r in rows if r["answered"] >= 1)
    summary = (f"{len(rows)} students. Questions answered: {total_answered} of {total_planned} planned. "
               f"{covered} of {len(rows)} students answered at least one question this week.")

    os.makedirs("data/reports", exist_ok=True)
    hp = f"data/reports/report_{week}.html"
    cp = f"data/reports/report_{week}.csv"
    write_html(hp, week, monday, sunday, rows, summary)
    write_csv(cp, rows)

    print(f"\nEduLink report {week} ({monday} to {sunday})\n{summary}\n")
    print(f"{'Student':<14}{'Tier now':>9}{'Next':>6}{'Attn':>7}{'Correct':>9}{'Ans/Plan':>10}{'Min seen':>10}")
    for r in sorted(rows, key=lambda r: (-r["tier_now"], r["student"])):
        print(f"{r['student']:<14}{r['tier_now']:>9}{r['tier_next']:>6}{pct(r['attention']):>7}"
              f"{pct(r['correct']):>9}{str(r['answered']) + '/' + str(r['planned']):>10}{r['minutes']:>10.0f}")
    print(f"\nSaved: {hp}\n       {cp}")


if __name__ == "__main__":
    main()
