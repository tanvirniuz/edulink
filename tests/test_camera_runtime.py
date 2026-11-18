import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
import os

from core.camera_runtime import save_runtime, worker_command, runtime_config


class CameraRuntimeTest(unittest.TestCase):
    def test_camera_setup_api_requires_teacher_request_and_hides_paths_from_display(self):
        from starlette.testclient import TestClient
        from core.web_app import create_app
        from core.classroom import Classroom
        from tests.test_classroom import FakeBrain, FakeSpeaker
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';(source/'core').mkdir(parents=True)
            (source/'camera_worker.py').write_text('# synthetic worker')
            (source/'core'/'vision.py').write_text('# synthetic vision')
            python=root/'python.exe';python.write_bytes(b'synthetic placeholder; never executed')
            factory=lambda store:Classroom(store,FakeBrain(),FakeSpeaker(),start_worker=False)
            with TestClient(create_app(str(root/'test.db'),runtime_enabled=True,
                                      classroom_factory=factory,workspace_root=root),base_url='http://localhost') as client:
                data={'python':str(python),'source_root':str(source)}
                self.assertEqual(client.post('/api/classroom/camera_setup',json=data).status_code,403)
                headers={'X-Edulink-Client':'dashboard'}
                self.assertEqual(client.post('/api/classroom/camera_setup',json=data,
                    headers={**headers,'Origin':'https://untrusted.example'}).status_code,403)
                self.assertEqual(client.post('/api/classroom/camera_setup',json=data,headers=headers).status_code,200)
                self.assertEqual(runtime_config(root),data)
                self.assertNotIn(str(source),client.get('/api/display').text)

    def test_external_worker_does_not_inherit_frozen_python_paths(self):
        from core.camera_runtime import launch_worker
        import ctypes
        with patch('core.camera_runtime.sys.frozen',True,create=True), \
                patch('core.camera_runtime.sys._MEIPASS','C:\\bundle',create=True), \
                patch.dict(os.environ,{'PYTHONHOME':'bundle','PYTHONPATH':'bundle'}), \
                patch('ctypes.windll.kernel32.SetDllDirectoryW') as dll, \
                patch('core.camera_runtime.subprocess.Popen') as launch:
            launch_worker(['python.exe','camera_worker.py'],'source',Mock())
            env=launch.call_args.kwargs['env']
            self.assertNotIn('PYTHONHOME',env)
            self.assertNotIn('PYTHONPATH',env)
            self.assertEqual(dll.call_args_list[0].args,(None,))
            self.assertEqual(dll.call_args_list[-1].args,('C:\\bundle',))

    def test_frozen_app_launches_configured_python_with_separate_workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            source=root/'source';(source/'core').mkdir(parents=True)
            (source/'camera_worker.py').write_text('# synthetic worker')
            (source/'core'/'vision.py').write_text('# synthetic engine')
            python=root/'python.exe';python.write_bytes(b'synthetic executable placeholder')
            workspace=root/'workspace'
            config=save_runtime(workspace,{'python':str(python),'source_root':str(source)})
            self.assertEqual(runtime_config(workspace),config)
            with patch('core.camera_runtime.sys.frozen',True,create=True), patch.dict('os.environ',{},clear=True):
                command,cwd=worker_command(workspace,workspace/'data'/'test.db',root/'control.json',root/'status.json')
            self.assertEqual(command[0],str(python))
            self.assertEqual(command[1],str(source/'camera_worker.py'))
            self.assertEqual(cwd,source)
            self.assertIn(str(workspace),command)
            self.assertIn('--workspace',command)

    def test_unconfigured_frozen_app_reports_setup_instead_of_relaunching_itself(self):
        with tempfile.TemporaryDirectory() as folder, patch('core.camera_runtime.sys.frozen',True,create=True), patch.dict('os.environ',{},clear=True):
            root=Path(folder)
            with self.assertRaisesRegex(ValueError,'Camera setup required'):
                worker_command(root,root/'test.db',root/'control.json',root/'status.json')

    def test_invalid_runtime_does_not_save_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with self.assertRaises(ValueError):save_runtime(root,{'python':'EduLink.exe','source_root':folder})
            self.assertFalse((root/'camera-runtime.json').exists())

    def test_worker_uses_workspace_for_state_and_consented_faces(self):
        import camera_worker
        fake=Mock()
        fake.run.return_value=True
        vision=Mock(VisionEngine=Mock(return_value=fake))
        store=Mock();store._q.return_value=[]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            args=['camera_worker.py','--db',str(root/'test.db'),'--workspace',str(root)]
            with patch('sys.argv',args), patch('camera_worker.Store',return_value=store), \
                    patch('camera_worker.load_dotenv'), patch.dict('sys.modules',{'core.vision':vision}):
                camera_worker.main()
            vision.VisionEngine.assert_called_once_with(data_file=str(root/'data'/'classroom_state.json'),
                                                       allowed_names=set(),faces_dir=str(root/'faces'))
            store.close.assert_called_once()
