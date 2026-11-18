"""Read the current app lesson without starting another teaching controller."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3


def active_lesson_topic(db_path):
    path = Path(db_path).resolve()
    if not path.is_file():
        return None
    try:
        # Read-only: never create a database or run migrations from the robot.
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)) as conn:
            row = conn.execute(
                "SELECT session_id,subject,topic FROM class_sessions "
                "WHERE status='active' ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            topic = f'{row[1]}: {row[2]}'
            runtime = conn.execute(
                'SELECT payload FROM classroom_runtime WHERE session_id=?', (row[0],)
            ).fetchone()
            if runtime:
                try:
                    saved = json.loads(runtime[0])
                    parts = saved.get('sections', [])
                    cursor = saved.get('cursor', 0)
                    if parts and isinstance(cursor, int):
                        section = parts[max(0, min(len(parts)-1, cursor-1))]
                        if isinstance(section, str):
                            topic += f'. Current section: {section}'
                except (ValueError, TypeError, AttributeError):
                    pass
            return topic
    except sqlite3.Error:
        return None
