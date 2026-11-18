import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from core.lesson_context import active_lesson_topic
from core.voice import VoiceAgent


class LessonContextTest(unittest.TestCase):
    def test_live_topic_changes_and_ended_lesson_is_not_reused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'lesson.db'
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute('CREATE TABLE class_sessions(session_id,subject,topic,status,created_at)')
                conn.execute('CREATE TABLE classroom_runtime(session_id,payload)')
                conn.execute("INSERT INTO class_sessions VALUES('one','Physics','Electricity','active','1')")
                conn.execute('INSERT INTO classroom_runtime VALUES(?,?)', ('one',json.dumps(
                    {'sections':['Voltage','Current'], 'cursor':2})))
            agent = VoiceAgent.__new__(VoiceAgent)
            agent.context_db = path
            agent.lesson_topic = 'Stale fallback'
            self.assertEqual(agent._topic(), 'Physics: Electricity. Current section: Current')
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("UPDATE class_sessions SET subject='Math',topic='Fractions'")
            self.assertIn('Math: Fractions', agent._topic())
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("UPDATE class_sessions SET status='ended'")
            self.assertIsNone(active_lesson_topic(path))

    def test_old_file_is_only_used_when_explicitly_enabled(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'lesson.txt'
            file.write_text('Old photosynthesis lesson')
            agent = VoiceAgent.__new__(VoiceAgent)
            agent.lesson_file = file
            self.assertEqual(agent._topic(), '')
            agent.use_lesson_file = True
            self.assertEqual(agent._topic(), 'Old photosynthesis lesson')

    def test_missing_context_never_calls_ai_for_quiz(self):
        agent = VoiceAgent.__new__(VoiceAgent)
        agent._difficulty_for = Mock(return_value='easy')
        agent._log = Mock()
        agent.scheduler = Mock()
        agent.llm = Mock()
        row = {'student':'Synthetic student','tier':2}
        agent.ask_question(row)
        agent.llm.chat.assert_not_called()
        agent.scheduler.release.assert_called_once_with(row)

    def test_missing_database_is_not_created(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'missing.db'
            self.assertIsNone(active_lesson_topic(path))
            self.assertFalse(path.exists())
