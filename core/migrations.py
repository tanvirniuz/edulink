"""Additive control-center schema. Legacy prototype tables stay intact."""

MIGRATIONS = [(1, """
CREATE TABLE IF NOT EXISTS student_profiles (
    student_id TEXT PRIMARY KEY,
    legacy_name TEXT NOT NULL UNIQUE REFERENCES students(name),
    full_name TEXT NOT NULL,
    device_id TEXT UNIQUE,
    enrollment_status TEXT NOT NULL DEFAULT 'active'
        CHECK(enrollment_status IN ('active','inactive')),
    face_consent INTEGER NOT NULL DEFAULT 0 CHECK(face_consent IN (0,1)),
    category TEXT NOT NULL DEFAULT 'UNCLASSIFIED',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS class_sessions (
    session_id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    topic TEXT NOT NULL,
    subtopics TEXT NOT NULL DEFAULT '',
    objectives TEXT NOT NULL DEFAULT '',
    duration_minutes INTEGER NOT NULL CHECK(duration_minutes BETWEEN 5 AND 240),
    difficulty TEXT NOT NULL CHECK(difficulty IN ('introductory','moderate','advanced')),
    material TEXT NOT NULL DEFAULT '',
    outline TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft','prepared','active','paused','ended')),
    teaching_state TEXT NOT NULL DEFAULT 'IDLE',
    created_at TEXT NOT NULL,
    started_at TEXT,
    ended_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_class
    ON class_sessions((1)) WHERE status IN ('active','paused');
CREATE TABLE IF NOT EXISTS session_attendance (
    session_id TEXT NOT NULL REFERENCES class_sessions(session_id),
    student_id TEXT NOT NULL REFERENCES student_profiles(student_id),
    status TEXT NOT NULL CHECK(status IN ('present','absent','excused')),
    checked_at TEXT NOT NULL,
    PRIMARY KEY(session_id,student_id)
);
CREATE INDEX IF NOT EXISTS attendance_student ON session_attendance(student_id);
CREATE INDEX IF NOT EXISTS sessions_created ON class_sessions(created_at);
"""), (2, """
CREATE TABLE IF NOT EXISTS classroom_runtime (
 session_id TEXT PRIMARY KEY REFERENCES class_sessions(session_id), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS classroom_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT REFERENCES class_sessions(session_id),
 student_id TEXT REFERENCES student_profiles(student_id), kind TEXT NOT NULL,
 detail TEXT NOT NULL, created_at TEXT NOT NULL, dismissed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS learning_attempts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES class_sessions(session_id),
 student_id TEXT NOT NULL REFERENCES student_profiles(student_id), week TEXT NOT NULL,
 topic TEXT NOT NULL, question TEXT NOT NULL, expected_answer TEXT NOT NULL,
 answer TEXT, verdict TEXT, score REAL, reason TEXT, feedback TEXT,
 review_status TEXT NOT NULL DEFAULT 'pending', asked_at TEXT NOT NULL, answered_at TEXT
);
CREATE INDEX IF NOT EXISTS learning_student_week ON learning_attempts(student_id,week);
CREATE INDEX IF NOT EXISTS classroom_event_session ON classroom_events(session_id,id);
CREATE TABLE IF NOT EXISTS classroom_settings (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS category_history (
 id INTEGER PRIMARY KEY AUTOINCREMENT, student_id TEXT NOT NULL REFERENCES student_profiles(student_id),
 category TEXT NOT NULL, reason TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL
);
"""), (3, """
ALTER TABLE student_profiles ADD COLUMN student_code TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS student_code_unique
    ON student_profiles(student_code) WHERE student_code IS NOT NULL;
"""), (4, """
ALTER TABLE learning_attempts ADD COLUMN decision TEXT;
""")]


def migrate(conn):
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)")
    for version, sql in MIGRATIONS:
        if not conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
            # executescript commits before starting; explicitly wrap the entire migration.
            try:
                conn.executescript("BEGIN IMMEDIATE;\n" + sql +
                                   f"\nINSERT INTO schema_migrations VALUES ({version});\nCOMMIT;")
            except Exception:
                conn.rollback()
                raise
