"""
Activity tracker: every second it reads data/classroom_state.json (written by the vision
engine) and adds the seconds each student spent attentive / sleepy / on the phone /
looking away to the database. It also remembers who is currently present.
"""

import json
import threading
import time
from collections import defaultdict

from core.config import CATEGORY_COLUMN, category_for


class ActivityTracker:
    def __init__(self, store, settings, clock, state_file="data/classroom_state.json",
                 flush_every=10.0):
        self.store = store
        self.s = settings
        self.clock = clock
        self.state_file = state_file
        self.flush_every = flush_every
        self.running = True
        self._lock = threading.Lock()
        self._acc = {}                  # (day, student) -> {column: seconds}
        self._seen = {}                 # student -> last time seen
        self._known = set(store.students())
        self._last_flush = time.time()

    # ------------------------------------------------------------ reading
    def _read(self):
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    def tick(self, now, dt):
        state = self._read()
        day = self.clock.today().isoformat()
        for key, d in state.items():
            ts = d.get("timestamp")
            if ts is None or now - ts > 3.0:
                continue                                   # stale data
            name = key.split("_")[0]
            if name.startswith("Student"):                 # unrecognised face
                continue
            if name not in self._known:
                self.store.add_student(name)
                self._known.add(name)
            col = CATEGORY_COLUMN[category_for(d.get("activity", ""))]
            with self._lock:
                self._seen[name] = now
                acc = self._acc.setdefault((day, name), defaultdict(float))
                acc["observed_s"] += dt
                acc[col] += dt

    def run(self):
        last = time.time()
        while self.running:
            time.sleep(1.0)
            now = time.time()
            dt = min(now - last, 2.0)
            last = now
            try:
                self.tick(now, dt)
                if now - self._last_flush >= self.flush_every:
                    self.flush()
            except Exception as e:                         # never let logging kill the thread
                print("[tracker] error:", type(e).__name__, e)
                time.sleep(1.0)
        self.flush()

    # ------------------------------------------------------------ output
    def flush(self):
        with self._lock:
            snapshot, self._acc = self._acc, {}
        for (day, name), deltas in snapshot.items():
            self.store.add_stats(day, name, dict(deltas))
        self._last_flush = time.time()

    def present_names(self, within=None):
        within = within if within is not None else self.s.present_within_s
        now = time.time()
        with self._lock:
            return {n for n, t in self._seen.items() if now - t <= within}

    def stop(self):
        self.running = False
        self.flush()
