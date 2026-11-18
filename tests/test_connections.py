import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.request import urlopen
from unittest.mock import patch

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.device_hub import ONLINE_SECONDS
from core.web_app import create_app
from tests.test_classroom import FakeBrain, FakeSpeaker


class ConnectionGateTest(unittest.TestCase):
    def test_audio_grace_requires_device_fetch_not_just_a_queued_command(self):
        from core.device_hub import DeviceHub
        hub=DeviceHub(0,{'dev1':'Synthetic device'})
        hub.start()
        try:
            hub.play_pcm('dev1',b'\0\0'*(16000*40))
            self.assertFalse(hub.connected('dev1'))
            token=next(iter(hub.audio))
            with urlopen(f'http://127.0.0.1:{hub.server.server_port}/dev/speech?id=dev1&token={token}',timeout=3) as response:
                response.read()
            stamp=hub.devices['dev1']['last']
            with patch('core.device_hub.time.time',return_value=stamp+31):
                self.assertTrue(hub.connected('dev1'))
            with patch('core.device_hub.time.time',return_value=stamp+51):
                self.assertFalse(hub.connected('dev1'))
        finally:
            hub.stop();hub.server.server_close()

    def app(self,root,devices):
        (root/'device-connections.json').write_text(json.dumps({'devices':devices,'port':0}))
        return create_app(str(root/'class.db'),runtime_enabled=True,require_devices=True,
            workspace_root=root,classroom_factory=lambda store:Classroom(store,FakeBrain(),FakeSpeaker(),start_worker=False))

    def heartbeat(self,client,dev):
        hub=client.app.state.classroom.hardware.hub
        with urlopen(f'http://127.0.0.1:{hub.server.server_port}/dev/poll?id={dev}',timeout=2) as response:
            self.assertEqual(response.status,200)

    def test_all_devices_required_before_entry_and_teacher_records_are_locked(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with TestClient(self.app(root,{'dev1':'First device','dev2':'Second device'}),base_url='http://localhost') as client:
                headers={'X-Edulink-Client':'dashboard'}
                state=client.get('/api/state').json()
                self.assertEqual(state['connection']['connected'],0)
                self.assertNotIn('students',state)
                self.assertEqual(client.post('/api/sessions',json={'subject':'S','topic':'T'},headers=headers).status_code,403)
                self.assertEqual(client.get('/api/export').status_code,403)
                self.heartbeat(client,'dev1')
                self.assertFalse(client.get('/api/state').json()['connection']['ready'])
                self.assertEqual(client.post('/api/classroom/enter',json={},headers=headers).status_code,400)
                self.heartbeat(client,'dev2')
                state=client.get('/api/state').json()
                self.assertTrue(state['connection']['ready'])
                self.assertNotIn('students',state) # Ready is distinct from teacher admission.
                with patch('core.llm.transcribe') as transcribe:
                    self.assertFalse(client.app.state.classroom.hardware.audio('dev1',b'synthetic recording'))
                    transcribe.assert_not_called()
                self.assertEqual(client.post('/api/classroom/enter',json={},headers=headers).status_code,200)
                self.assertIn('students',client.get('/api/state').json())
                # Connectivity does not auto-enroll the labels as student profiles.
                self.assertEqual(client.get('/api/state').json()['students'],[])

    def test_disconnect_pauses_class_and_reconnect_never_autoplays(self):
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(self.app(Path(folder),{'dev1':'Device'}),base_url='http://localhost') as client:
                headers={'X-Edulink-Client':'dashboard'}
                self.heartbeat(client,'dev1')
                client.post('/api/classroom/enter',json={},headers=headers)
                engine=client.app.state.classroom
                lesson=engine.sessions.create({'subject':'Science','topic':'Plants'})
                sid=lesson['session_id']
                engine.sessions.transition(sid,'prepare');engine.handle('prepare',sid)
                engine.sessions.transition(sid,'begin');engine.handle('begin',sid)
                engine.hardware.hub.devices['dev1']['last']=time.time()-ONLINE_SECONDS-1
                # Connection supervision must pause even if the teaching worker
                # is occupied speaking, rather than waiting for its next tick.
                client.app.state.connections.check_connection()
                self.assertEqual(engine.sessions.get(sid)['status'],'paused')
                self.assertTrue(engine.speaker.stopped)
                self.assertFalse(client.get('/api/state').json()['connection']['admitted'])
                self.assertEqual(client.get('/api/display').json()['title'],'Waiting for classroom devices.')
                self.heartbeat(client,'dev1')
                self.assertTrue(client.get('/api/state').json()['connection']['ready'])
                self.assertEqual(engine.sessions.get(sid)['status'],'paused')
                self.assertEqual(client.post(f'/api/sessions/{sid}/resume',json={},headers=headers).status_code,403)
                client.post('/api/classroom/enter',json={},headers=headers)
                self.assertEqual(engine.sessions.get(sid)['status'],'paused')

    def test_invalid_device_setup_is_rejected_before_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(self.app(Path(folder),{}),base_url='http://localhost') as client:
                headers={'X-Edulink-Client':'dashboard'}
                for data in ({'devices':{},'port':8080},{'devices':{'bad/id':'Device'},'port':8080},
                             {'devices':{'dev1':'Device'},'port':True}):
                    self.assertEqual(client.post('/api/classroom/connection_setup',json=data,headers=headers).status_code,400)
                self.assertFalse(client.get('/api/state').json()['connection']['ready'])
