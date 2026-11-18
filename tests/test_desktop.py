"""Desktop server lifecycle without opening a window or using real records."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from desktop import DesktopServer, workspace_path


class DesktopTest(unittest.TestCase):
    def test_installed_app_records_are_separate_from_binaries(self):
        with tempfile.TemporaryDirectory() as folder, patch('desktop.sys.frozen', True, create=True), \
                patch.dict('os.environ', {'LOCALAPPDATA':folder}):
            self.assertEqual(workspace_path(), Path(folder)/'EduLink')
            self.assertEqual(workspace_path(folder), Path(folder).resolve())

    def test_explicit_workspace_does_not_depend_on_current_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(workspace_path(folder), Path(folder).resolve())

    def test_server_owns_free_port_and_persists_records_after_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'test.db'
            server = DesktopServer(db, workspace_root=Path(folder), require_devices=False)
            try:
                url = server.start()
                self.assertEqual(server.server.config.app.state.classroom.hardware.root, Path(folder))
                with urlopen(url + '/api/state', timeout=3) as response:
                    self.assertEqual(json.load(response)['teaching_state'], 'IDLE')
                with urlopen(url, timeout=3) as response:
                    self.assertIn(b'AI Classroom Control Center', response.read())
            finally:
                server.stop()
            self.assertFalse(server.thread.is_alive())
            self.assertTrue(db.exists())
            server = DesktopServer(db,require_devices=False)
            try:
                with urlopen(server.start() + '/api/state', timeout=3) as response:
                    self.assertEqual(response.status, 200)
            finally:
                server.stop()


if __name__ == '__main__':
    unittest.main()
