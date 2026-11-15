"""SQLite storage: students, daily attention totals, questions, weekly plan, weekly tiers."""

import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    name TEXT PRIMARY KEY,
    created TEXT
);
CREATE TABLE IF NOT EXISTS daily_stats (
    day TEXT, student TEXT,
    observed_s REAL DEFAULT 0, attentive_s REAL DEFAULT 0, sleepy_s REAL DEFAULT 0,
    phone_s REAL DEFAULT 0, away_s REAL DEFAULT 0, laugh_s REAL DEFAULT 0,
    eyes_s REAL DEFAULT 0, other_s REAL DEFAULT 0,
    PRIMARY KEY (day, student)
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT, day TEXT, week TEXT, student TEXT, topic TEXT, difficulty TEXT,
    question TEXT, answer TEXT, verdict TEXT, score REAL, source TEXT
);
CREATE TABLE IF NOT EXISTS plan (
    week TEXT, student TEXT, day TEXT,
    status TEXT DEFAULT 'pending',          -- pending | asked | done | no_answer | missed
    attempts INTEGER DEFAULT 0,
    PRIMARY KEY (week, student, day)
);
CREATE TABLE IF NOT EXISTS tiers (
    week TEXT, student TEXT, tier INTEGER, composite REAL, perf REAL, attention REAL,
    confident INTEGER,
    PRIMARY KEY (week, student)
);
"""

STAT_COLS = ("observed_s", "attentive_s", "sleepy_s", "phone_s", "away_s",
             "laugh_s", "eyes_s", "other_s")


class Store:
    def __init__(self, path):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            from core.migrations import migrate
            migrate(self.conn)

    # ------------------------------------------------------------ low level
    def _x(self, sql, params=()):
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def _q(self, sql, params=()):
        with self.lock:
            cur = self.conn.execute(sql, params)
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def close(self):
        with self.lock:
            self.conn.close()

    # ------------------------------------------------------------ students
    def add_student(self, name):
        self._x("INSERT OR IGNORE INTO students(name, created) VALUES(?, ?)",
                (name, time.strftime("%Y-%m-%d %H:%M:%S")))

    def students(self):
        return [r["name"] for r in self._q("SELECT name FROM students ORDER BY name")]

    # ------------------------------------------------------------ attention
    def add_stats(self, day, student, deltas):
        cols = [c for c in STAT_COLS if deltas.get(c)]
        if not cols:
            return
        names = ",".join(cols)
        marks = ",".join("?" * len(cols))
        upd = ",".join(f"{c}={c}+excluded.{c}" for c in cols)
        self._x(
            f"INSERT INTO daily_stats(day, student, {names}) VALUES(?, ?, {marks}) "
            f"ON CONFLICT(day, student) DO UPDATE SET {upd}",
            (day, student, *[deltas[c] for c in cols]))

    def totals(self, student, start_day, end_day):
        sums = ",".join(f"COALESCE(SUM({c}),0) AS {c}" for c in STAT_COLS)
        rows = self._q(
            f"SELECT {sums} FROM daily_stats WHERE student=? AND day BETWEEN ? AND ?",
            (student, start_day, end_day))
        return rows[0]

    # ------------------------------------------------------------ questions
    def record_question(self, day, week, student, topic, difficulty, question,
                        answer, verdict, score, source="scheduled"):
        self._x(
            "INSERT INTO questions(ts, day, week, student, topic, difficulty, question, "
            "answer, verdict, score, source) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S"), day, week, student, topic, difficulty,
             question, answer, verdict, score, source))

    def perf(self, student, start_day, end_day):
        """(sum of scores, number of answered scheduled questions)"""
        r = self._q(
            "SELECT COALESCE(SUM(score),0) AS s, COUNT(*) AS n FROM questions "
            "WHERE student=? AND source='scheduled' "
            "AND verdict IN ('correct','partial','incorrect') AND day BETWEEN ? AND ?",
            (student, start_day, end_day))[0]
        return float(r["s"]), int(r["n"])

    def questions_in_week(self, week):
        return self._q("SELECT * FROM questions WHERE week=? AND source='scheduled' ORDER BY id", (week,))

    # ------------------------------------------------------------ plan
    def plan_students(self, week):
        return {r["student"] for r in self._q("SELECT DISTINCT student FROM plan WHERE week=?", (week,))}

    def plan_load(self, week):
        return {r["day"]: r["c"] for r in
                self._q("SELECT day, COUNT(*) AS c FROM plan WHERE week=? GROUP BY day", (week,))}

    def plan_add(self, week, student, day):
        self._x("INSERT OR IGNORE INTO plan(week, student, day) VALUES(?,?,?)", (week, student, day))

    def plan_rows(self, week):
        return self._q(
            "SELECT p.week, p.student, p.day, p.status, p.attempts, COALESCE(t.tier, 2) AS tier "
            "FROM plan p LEFT JOIN tiers t ON t.week=p.week AND t.student=p.student "
            "WHERE p.week=? ORDER BY p.day, p.student", (week,))

    def plan_due(self, week, today_iso):
        return self._q(
            "SELECT p.week, p.student, p.day, p.attempts, COALESCE(t.tier, 2) AS tier "
            "FROM plan p LEFT JOIN tiers t ON t.week=p.week AND t.student=p.student "
            "WHERE p.week=? AND p.status='pending' AND p.day<=?", (week, today_iso))

    def plan_claim(self, week, student, day):
        cur = self._x(
            "UPDATE plan SET status='asked', attempts=attempts+1 "
            "WHERE week=? AND student=? AND day=? AND status='pending'", (week, student, day))
        return cur.rowcount == 1

    def plan_set(self, week, student, day, status, attempts_delta=0):
        self._x("UPDATE plan SET status=?, attempts=MAX(0, attempts+?) "
                "WHERE week=? AND student=? AND day=?",
                (status, attempts_delta, week, student, day))

    def plan_missed(self, current_week):
        self._x("UPDATE plan SET status='missed' WHERE week<? AND status IN ('pending','asked')",
                (current_week,))

    # ------------------------------------------------------------ tiers
    def tiers_get(self, week):
        return {r["student"]: r for r in self._q("SELECT * FROM tiers WHERE week=?", (week,))}

    def tier_set(self, week, student, tier, composite, perf, attention, confident):
        self._x("INSERT OR REPLACE INTO tiers(week, student, tier, composite, perf, attention, confident) "
                "VALUES(?,?,?,?,?,?,?)",
                (week, student, tier, composite, perf, attention, 1 if confident else 0))

    def latest_week(self):
        r = self._q("SELECT MAX(week) AS w FROM plan")[0]["w"]
        return r
