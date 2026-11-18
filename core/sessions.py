"""Persistent class workflow; autonomous teaching is connected in Phase 3."""
import sqlite3
import uuid
from core.students import text_field, timestamp


class Sessions:
    TRANSITIONS = {"prepare": ({"draft", "prepared"}, "prepared"),
                   "begin": ({"prepared"}, "active"),
                   "pause": ({"active"}, "paused"),
                   "resume": ({"paused"}, "active"),
                   "end": ({"active", "paused", "prepared", "draft"}, "ended")}

    def __init__(self, store):
        self.store = store

    def list(self):
        return self.store._q("SELECT * FROM class_sessions ORDER BY created_at DESC LIMIT 200")

    def get(self, sid):
        rows = self.store._q("SELECT * FROM class_sessions WHERE session_id=?", (sid,))
        if not rows:
            raise LookupError("Class session not found")
        return rows[0]

    def create(self, data):
        subject = text_field(data, "subject", 100, True)
        topic = text_field(data, "topic", 200, True)
        subtopics = text_field(data, "subtopics", 2000)
        objectives = text_field(data, "objectives", 4000)
        material = text_field(data, "material", 50000)
        duration = data.get("duration_minutes", 40)
        difficulty = data.get("difficulty", "moderate")
        if type(duration) is not int or not 5 <= duration <= 240:
            raise ValueError("Duration must be 5–240 whole minutes")
        if difficulty not in ("introductory", "moderate", "advanced"):
            raise ValueError("Invalid difficulty")
        sid = str(uuid.uuid4())
        self.store._x("INSERT INTO class_sessions(session_id,subject,topic,subtopics,objectives,"
                      "duration_minutes,difficulty,material,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                      (sid, subject, topic, subtopics, objectives, duration, difficulty, material, timestamp()))
        return self.get(sid)

    def transition(self, sid, action, placeholder_outline=True):
        # With the AI teaching runtime the real outline is written only after a
        # successful preparation; a placeholder would look like a ready lesson.
        if action not in self.TRANSITIONS:
            raise ValueError("Unknown class action")
        allowed, target = self.TRANSITIONS[action]
        try:
            with self.store.lock, self.store.conn:
                row = self.get(sid)
                if row["status"] not in allowed:
                    raise ValueError(f"Cannot {action} a {row['status']} class")
                outline = row["outline"]
                if action == "prepare" and placeholder_outline:
                    concepts = row["subtopics"] or row["topic"]
                    outline = f"Welcome and objectives\nExplore: {concepts}\nUnderstanding check\nRecap and next steps"
                elif action == "prepare":
                    outline = ""
                self.store.conn.execute(
                    "UPDATE class_sessions SET status=?,outline=?,"
                    "started_at=CASE WHEN ?='active' THEN COALESCE(started_at,?) ELSE started_at END,"
                    "ended_at=CASE WHEN ?='ended' THEN ? ELSE ended_at END WHERE session_id=?",
                    (target, outline, target, timestamp(), target, timestamp(), sid))
        except sqlite3.IntegrityError as exc:
            raise ValueError("End the current active or paused class before beginning another") from exc
        return self.get(sid)

    def attendance(self, sid, data):
        student = text_field(data, "student_id", 80, True)
        status = data.get("status")
        if status not in ("present", "absent", "excused"):
            raise ValueError("Invalid attendance status")
        with self.store.lock, self.store.conn:
            if self.get(sid)["status"] == "ended":
                raise ValueError("Attendance is closed for this class")
            if not self.store.conn.execute(
                    "SELECT 1 FROM student_profiles WHERE student_id=? AND enrollment_status='active'",
                    (student,)).fetchone():
                raise ValueError("Choose an active enrolled student")
            self.store.conn.execute(
                "INSERT INTO session_attendance VALUES(?,?,?,?) ON CONFLICT(session_id,student_id) "
                "DO UPDATE SET status=excluded.status,checked_at=excluded.checked_at",
                (sid, student, status, timestamp()))
        return self.store._q("SELECT * FROM session_attendance WHERE session_id=?", (sid,))
