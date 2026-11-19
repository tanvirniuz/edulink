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


KEEP = object()


def student_code(data):
    """School-issued student ID / roll number: optional, unique, simple characters."""
    import re
    code = text_field(data, "student_code", 40)
    if code and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ./_-]*", code):
        raise ValueError("Student ID may contain letters, numbers, spaces and . / _ -")
    return code or None


def check_new_student(store, data):
    """Validate a new enrollment before the camera is opened. Nothing is written."""
    name = text_field(data, "full_name", 100, True)
    device = text_field(data, "device_id", 80) or None
    code = student_code(data)
    if store._q("SELECT 1 FROM student_profiles WHERE lower(full_name)=lower(?) OR lower(legacy_name)=lower(?)", (name, name)):
        raise ValueError("A student with this name already exists")
    if device and store._q("SELECT 1 FROM student_profiles WHERE device_id=?", (device,)):
        raise ValueError("This device ID is already assigned to another student")
    if code and store._q("SELECT 1 FROM student_profiles WHERE student_code=?", (code,)):
        raise ValueError("This student ID is already registered")
    return {"full_name": name, "device_id": device or "", "student_code": code or ""}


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
        code = student_code(data) if "student_code" in data else KEEP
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
                if code is not KEEP and code and self.store.conn.execute(
                        "SELECT 1 FROM student_profiles WHERE student_code=? AND student_id<>?", (code, sid)).fetchone():
                    raise ValueError("This student ID is already registered")
                if old:
                    self.store.conn.execute(
                        "UPDATE student_profiles SET full_name=?,device_id=?,enrollment_status=?,face_consent=? "
                        "WHERE student_id=?", (name, device, status, int(consent), sid))
                    if code is not KEEP:
                        self.store.conn.execute("UPDATE student_profiles SET student_code=? WHERE student_id=?", (code, sid))
                else:
                    self.store.conn.execute("INSERT INTO students(name,created) VALUES(?,?)", (name, timestamp()))
                    self.store.conn.execute(
                        "INSERT INTO student_profiles(student_id,legacy_name,full_name,device_id,"
                        "enrollment_status,face_consent,created_at) VALUES(?,?,?,?,?,?,?)",
                        (sid, name, name, device, status, int(consent), timestamp()))
                    if code is not KEEP:
                        self.store.conn.execute("UPDATE student_profiles SET student_code=? WHERE student_id=?", (code, sid))
        except sqlite3.IntegrityError as exc:
            raise ValueError("This name or device is already registered") from exc
        return self.detail(sid)

    def delete(self, sid, confirm_name):
        """Permanently remove one student and every record about them. Irreversible;
        setting enrollment to inactive is the history-preserving alternative."""
        with self.store.lock, self.store.conn:
            row = self.store.conn.execute(
                "SELECT legacy_name,full_name FROM student_profiles WHERE student_id=?", (sid,)).fetchone()
            if not row:
                raise LookupError("Student not found")
            legacy, full = row[0], row[1]
            if not isinstance(confirm_name, str) or confirm_name.strip() != full:
                raise ValueError("Type the student's full name exactly to confirm permanent deletion")
            for table in ("session_attendance", "learning_attempts", "category_history", "classroom_events"):
                self.store.conn.execute(f"DELETE FROM {table} WHERE student_id=?", (sid,))
            self.store.conn.execute("DELETE FROM student_profiles WHERE student_id=?", (sid,))
            # Legacy main.py tables are keyed by name; the name list must go too,
            # or sync_legacy() would re-create this student on the next start.
            for table in ("daily_stats", "questions", "plan", "tiers"):
                self.store.conn.execute(f"DELETE FROM {table} WHERE student=?", (legacy,))
            self.store.conn.execute("DELETE FROM students WHERE name=?", (legacy,))
        return {"deleted": True, "full_name": full}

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
        # Camera attention per class day (recorded, not used for categories).
        from core.adaptive import mastery
        learned = mastery(self.store, sid)
        profile['mastery'] = [{'topic': topic, **{k: v for k, v in t.items() if k != 'total'}}
                              for topic, t in sorted(learned['topics'].items(), key=lambda item: item[1]['mastery'])]
        profile['attention_days'] = self.store._q(
            "SELECT day,observed_s,attentive_s,sleepy_s,phone_s,away_s FROM daily_stats WHERE student=? "
            "AND observed_s>0 ORDER BY day DESC LIMIT 14", (profile["legacy_name"],))
        return profile
