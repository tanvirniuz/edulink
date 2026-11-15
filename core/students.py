"""Explicit enrollment with stable IDs; no face images are collected here."""
import sqlite3
import uuid
from datetime import datetime, timezone


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def text_field(data, key, limit=200, required=False):
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise ValueError(f"{key} must contain {'1' if required else '0'}–{limit} characters")
    return value


class Students:
    def __init__(self, store):
        self.store = store
        self.sync_legacy()

    def sync_legacy(self):
        """Existing names gain profiles without granting biometric consent."""
        with self.store.lock, self.store.conn:
            for name in self.store.students():
                self.store.conn.execute(
                    "INSERT OR IGNORE INTO student_profiles "
                    "(student_id,legacy_name,full_name,created_at) VALUES(?,?,?,?)",
                    (str(uuid.uuid4()), name, name, timestamp()))

    def list(self):
        self.sync_legacy()
        return self.store._q("SELECT * FROM student_profiles ORDER BY full_name")

    def save(self, data, student_id=None):
        name = text_field(data, "full_name", 100, True)
        device = text_field(data, "device_id", 80) or None
        status = data.get("enrollment_status", "active")
        consent = data.get("face_consent", False)
        if status not in ("active", "inactive") or type(consent) is not bool:
            raise ValueError("Invalid enrollment status or consent")
        sid = student_id or str(uuid.uuid4())
        try:
            with self.store.lock, self.store.conn:
                old = self.store.conn.execute(
                    "SELECT legacy_name FROM student_profiles WHERE student_id=?", (sid,)).fetchone()
                if student_id and not old:
                    raise LookupError("Student not found")
                duplicate = self.store.conn.execute(
                    "SELECT student_id FROM student_profiles WHERE lower(full_name)=lower(?) AND student_id<>?",
                    (name, sid)).fetchone()
                if duplicate:
                    raise ValueError("A student with this name already exists")
                if old:
                    self.store.conn.execute(
                        "UPDATE student_profiles SET full_name=?,device_id=?,enrollment_status=?,face_consent=? "
                        "WHERE student_id=?", (name, device, status, int(consent), sid))
                else:
                    self.store.conn.execute("INSERT INTO students(name,created) VALUES(?,?)", (name, timestamp()))
                    self.store.conn.execute(
                        "INSERT INTO student_profiles(student_id,legacy_name,full_name,device_id,"
                        "enrollment_status,face_consent,created_at) VALUES(?,?,?,?,?,?,?)",
                        (sid, name, name, device, status, int(consent), timestamp()))
        except sqlite3.IntegrityError as exc:
            raise ValueError("This name or device is already registered") from exc
        return self.detail(sid)

    def detail(self, sid):
        rows = self.store._q("SELECT * FROM student_profiles WHERE student_id=?", (sid,))
        if not rows:
            raise LookupError("Student not found")
        profile = rows[0]
        profile["answers"] = self.store._q(
            "SELECT * FROM questions WHERE student=? ORDER BY id DESC LIMIT 100", (profile["legacy_name"],))
        profile["attendance"] = self.store._q(
            "SELECT a.*,s.topic FROM session_attendance a JOIN class_sessions s USING(session_id) "
            "WHERE student_id=? ORDER BY checked_at DESC LIMIT 100", (sid,))
        profile['learning'] = self.store._q("SELECT * FROM learning_attempts WHERE student_id=? ORDER BY id DESC LIMIT 100", (sid,))
        profile['category_history'] = self.store._q("SELECT * FROM category_history WHERE student_id=? ORDER BY id DESC LIMIT 100", (sid,))
        return profile
