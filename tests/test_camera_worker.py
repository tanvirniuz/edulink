"""Camera startup failures are visible without touching cameras or real records."""
import builtins
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import camera_worker


class CameraWorkerTest(unittest.TestCase):
    def test_missing_vision_dependency_reports_failed_status(self):
        original_import = builtins.__import__

        def missing_vision(name, *args, **kwargs):
            if name == 'core.vision':
                raise ModuleNotFoundError('Missing test vision dependency')
            return original_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            status = Path(folder) / 'status.json'
            args = ['camera_worker.py', '--db', str(Path(folder) / 'test.db'),
                    '--status-file', str(status)]
            with patch('sys.argv', args), patch('camera_worker.load_dotenv'), \
                    patch('builtins.__import__', side_effect=missing_vision), \
                    patch('camera_worker.Store') as store:
                with self.assertRaises(ModuleNotFoundError):
                    camera_worker.main()
                store.assert_not_called()
            result = json.loads(status.read_text())
            self.assertEqual(result['phase'], 'failed')
            self.assertIn('Missing test vision dependency', result['error'])


if __name__ == '__main__':
    unittest.main()
