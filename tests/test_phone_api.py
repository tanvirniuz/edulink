import os
import tempfile
import unittest
from starlette.testclient import TestClient
from core.web_app import create_app
from phone_server import load_token


class PhoneAPITest(unittest.TestCase):
    def test_authentication_required_for_all_records_and_assets(self):
        with tempfile.TemporaryDirectory() as folder:
            token = load_token(os.path.join(folder, 'phone.key'))
            self.assertEqual(token, load_token(os.path.join(folder, 'phone.key')))
            with TestClient(create_app(os.path.join(folder, 'test.db'), access_token=token,
                    allowed_hosts=['192.168.1.25']), base_url='http://192.168.1.25') as client:
                for path in ['/', '/api/state', '/assets/app.js']:
                    self.assertEqual(client.get(path).status_code, 401)
                self.assertEqual(client.get('/api/state', headers={'Authorization':'Bearer wrong'}).status_code,401)
                headers = {'Authorization':'Bearer '+token, 'X-Edulink-Client':'dashboard'}
                student = client.post('/api/students', json={'full_name':'Phone test'}, headers=headers)
                self.assertEqual(student.status_code, 200)
                self.assertEqual(client.get('/api/state', headers=headers).json()['students'][0]['full_name'],'Phone test')
                self.assertEqual(client.get('/api/state', headers={**headers,'Host':'untrusted.example'}).status_code,400)
                self.assertEqual(client.post('/api/students',json={'full_name':'Bad'},headers={**headers,'Origin':'https://untrusted.example'}).status_code,403)

    def test_short_access_key_is_refused(self):
        with self.assertRaises(ValueError):
            create_app(access_token='short')

    def test_windows_and_phone_share_students_sessions_and_attendance(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'shared.db')
            token = 't' * 40
            with TestClient(create_app(path), base_url='http://localhost') as windows:
                with TestClient(create_app(path, access_token=token), base_url='http://localhost') as phone:
                    local = {'X-Edulink-Client':'dashboard'}
                    remote = {**local, 'Authorization':'Bearer '+token}
                    student = windows.post('/api/students',json={'full_name':'Shared test'},headers=local).json()
                    self.assertEqual(phone.get('/api/state',headers=remote).json()['students'][0]['student_id'],student['student_id'])
                    session = phone.post('/api/sessions',json={'subject':'Science','topic':'Plants'},headers=remote).json()
                    for action in ['prepare','begin']:
                        self.assertEqual(phone.post(f"/api/sessions/{session['session_id']}/{action}",json={},headers=remote).status_code,200)
                    phone.post(f"/api/sessions/{session['session_id']}/attendance",json={'student_id':student['student_id'],'status':'present'},headers=remote)
                    snapshot = windows.get('/api/state').json()
                    self.assertEqual(snapshot['sessions'][0]['status'],'active')
                    self.assertEqual(snapshot['attendance'][0]['status'],'present')


if __name__ == '__main__':
    unittest.main()
