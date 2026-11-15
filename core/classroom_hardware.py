"""Opt-in camera/device ownership for the web app. Existing main.py stays usable."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


class ClassroomHardware:
    def __init__(self, classroom, root):
        self.classroom, self.root = classroom, Path(root)
        self.camera = None
        self.camera_requested=False
        suffix=hashlib.sha256(str(Path(classroom.store.path).resolve()).encode()).hexdigest()[:12]
        self.control_file=self.root/'data'/('camera_control_'+suffix+'.json')
        self.status_file=self.root/'data'/('camera_status_'+suffix+'.json')
        self.hub = None
        self.error = ''
        self.last_warning = {}
        self.observed = {}
        self.evidence_since={}
        self.camera_started_at=0
        self.frame_at=0
        self.jobs={}
        self.audio_lock = threading.Lock()

    def status(self):
        phase=self._camera_phase()
        phase_stopped=phase.get('phase')=='stopped' and time.time()-self.camera_started_at>1
        camera_running = self.camera_requested and self.camera is not None and self.camera.poll() is None and phase.get('phase')!='failed' and not phase_stopped
        fresh=camera_running and 0<=time.time()-self.frame_at<=3
        for job in list(self.jobs.values()):
            if job['name']=='camera_start' and job['status']=='starting':
                if fresh:
                    job.update(status='success',message='Camera is ready and producing fresh frames. Visible faces: '+str(len(self.observed)))
                elif not camera_running:
                    self.error=phase.get('error') or 'Camera stopped before producing frames. Check data/camera.log for the camera/model error.'
                    job.update(status='failed',message=self.error)
                else:
                    elapsed=int(time.time()-self.camera_started_at)
                    job['message']=f'Camera is loading vision models / waiting for frames ({elapsed}s). First startup can take a while.'
        devices=[]
        if self.hub:
            devices=[{'id':dev,'name':d['name'],'online':self.hub.connected(dev)} for dev,d in self.hub.devices.items()]
        return {'camera_running':camera_running,'camera_fresh':fresh,'visible_faces':len(self.observed),
                'camera_phase':phase.get('phase','off'),'models_cached':self.camera is not None and self.camera.poll() is None,
                'devices':devices,'hub_running':bool(self.hub),'error':self.error,'jobs':dict(self.jobs)}

    def _camera_phase(self):
        try:return json.loads(self.status_file.read_text())
        except (OSError,ValueError):return {}

    def _camera_control(self,desired):
        self.control_file.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.control_file.with_suffix('.tmp')
        tmp.write_text(json.dumps({'desired':desired}));tmp.replace(self.control_file)

    def execute_job(self,name,job_id):
        job=self.jobs.setdefault(job_id,{'name':name,'status':'queued','message':'Waiting for the classroom worker.'})
        job.update(status='running',message='Running '+name.replace('_',' ')+'…')
        try:
            self.action(name)
            messages={'camera_stop':'Camera stopped.','devices_start':'Device hub started. Waiting for student devices to connect.',
                      'devices_stop':'Device hub disconnected.','speaker_test':'Windows completed the speaker test. Confirm that you heard it.',
                      'ai_test':'AI connection test passed.'}
            if name=='camera_start':
                job.update(status='starting',message='Camera process started; waiting for fresh frames.')
            else:job.update(status='success',message=messages[name])
        except Exception as exc:
            self.error=str(exc)[:600]
            job.update(status='failed',message=self.error)

    def action(self, name):
        self.error=''
        if name=='camera_start':
            if self.camera_requested and self.camera and self.camera.poll() is None and self._camera_phase().get('phase') not in ('stopped','failed'):
                return self.status()
            self.camera_requested=True
            self.camera_started_at=time.time();self.frame_at=0
            self.status_file.parent.mkdir(parents=True,exist_ok=True)
            self.status_file.write_text(json.dumps({'phase':'requested','error':''}))
            self._camera_control('running')
            if not self.camera or self.camera.poll() is not None:
                if getattr(sys,'frozen',False):
                    raise ValueError('Start camera from the Python web app; the current EXE does not bundle vision models')
                self.status_file.write_text(json.dumps({'phase':'loading','error':''}))
                with (self.root/'data'/'camera.log').open('a') as log:
                    self.camera=subprocess.Popen([sys.executable,str(self.root/'camera_worker.py'),
                        '--db',str(Path(self.classroom.store.path).resolve()),
                        '--control-file',str(self.control_file),'--status-file',str(self.status_file)],cwd=self.root,
                        env=dict(os.environ,PYTHONUNBUFFERED='1'),stdout=log,stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        elif name=='camera_stop':
            self.camera_requested=False;self._camera_control('stopped')
            # Wait for release before accepting a subsequent queued Start.
            deadline=time.monotonic()+3
            while self.camera and self.camera.poll() is None and time.monotonic()<deadline:
                if self._camera_phase().get('phase') in ('stopped','failed','loading'):
                    break
                time.sleep(.05)
            self.observed={};self.frame_at=0;self.evidence_since={}
        elif name=='devices_start':
            if not self.hub:
                from core.device_hub import DeviceHub, parse_devices
                mapping=parse_devices(os.getenv('EDULINK_DEVICES',''))
                profiles=self.classroom.store._q("SELECT * FROM student_profiles WHERE enrollment_status='active'")
                for p in profiles:
                    if p['device_id']:
                        mapping[p['device_id']]=p['legacy_name']
                allowed={p['legacy_name'] for p in profiles}
                mapping={k:v for k,v in mapping.items() if v in allowed}
                if not mapping:
                    raise ValueError('Assign a device ID to an enrolled student first')
                hub=DeviceHub(int(os.getenv('EDULINK_ESP_PORT','8080')),mapping)
                hub.on_audio=self.audio
                hub.on_button=self.button
                try:
                    hub.start()
                except OSError as exc:
                    raise ValueError('Device port is busy. Stop main.py before connecting devices here.') from exc
                self.hub=hub
        elif name=='devices_stop':
            if self.hub:
                self.hub.stop();self.hub.server.server_close();self.hub=None
        elif name=='speaker_test':
            self.classroom.speaker.say('EduLink speaker test. Your classroom voice is ready.')
        elif name=='ai_test':
            reply=self.classroom.brain.complete('Reply with the word Ready only.')
            self.classroom.event('ai_test',reply)
        else:
            raise ValueError('Unknown hardware action')
        return self.status()

    def button(self, dev, button):
        if button!=3 or not self.classroom.sid:
            return
        name=self.hub.name_of(dev)
        profiles=self.classroom.store._q("SELECT student_id FROM student_profiles WHERE legacy_name=? AND enrollment_status='active'",(name,))
        if profiles:
            self.classroom.sessions.attendance(self.classroom.sid,{'student_id':profiles[0]['student_id'],'status':'present'})
            self.hub.send(dev,'present')

    def audio(self, dev, body):
        if not self.audio_lock.acquire(blocking=False):
            return False
        def work():
            import tempfile
            try:
                from core.llm import transcribe
                with tempfile.TemporaryDirectory() as folder:
                    path=Path(folder)/'answer.wav';path.write_bytes(body)
                    text=transcribe(str(path))
                p=self.classroom.snapshot().get('pending')
                name=self.hub.name_of(dev)
                profiles=self.classroom.store._q("SELECT student_id FROM student_profiles WHERE legacy_name=?",(name,))
                if not text:
                    self.hub.send(dev,'feedback',text='Unclear recording. Please try again.');return
                if not self.classroom.running:
                    return
                if p and profiles and p['student_id']==profiles[0]['student_id']:
                    self.classroom.enqueue('answer',self.classroom.sid,{'question_id':p['id'],'student_id':p['student_id'],'text':text})
                elif self.classroom.sid and self.classroom._active():
                    self.classroom.enqueue('chat',self.classroom.sid,{'text':text})
                else:
                    self.hub.send(dev,'msg',text='Begin a classroom session first.')
            except Exception as exc:
                self.error=str(exc)[:300]
            finally:
                self.audio_lock.release()
        threading.Thread(target=work,daemon=True).start()
        return True

    def observe(self):
        if not self.camera_requested or not self.camera or self.camera.poll() is not None:
            self.observed={};self.frame_at=0;return
        try:
            path=self.root/'data'/'classroom_state.json'
            state=json.loads(path.read_text())
            modified=path.stat().st_mtime
            if modified>=self.camera_started_at:
                self.frame_at=modified
        except (OSError,ValueError):
            return
        now=time.time()
        self.observed={k:v for k,v in state.items() if isinstance(v,dict) and isinstance(v.get('timestamp'),(float,int)) and 0<=now-v['timestamp']<=3}
        if not self.classroom.settings()['monitoring_enabled'] or not self.classroom._active():
            return
        profiles=self.classroom.store._q("SELECT * FROM student_profiles WHERE face_consent=1 AND enrollment_status='active'")
        visible={p['student_id'] for p in profiles if p['legacy_name'] in self.observed}
        self.evidence_since={k:v for k,v in self.evidence_since.items() if k in visible}
        for p in profiles:
            d=self.observed.get(p['legacy_name'])
            if not d:
                continue
            activity=str(d.get('activity','')).lower()
            reason='possible phone near student' if 'phone' in activity else 'sustained head/gaze deviation' if 'looking away' in activity else 'prolonged eye closure' if d.get('is_sleepy') else None
            key=p['student_id']
            if not reason:
                self.evidence_since.pop(key,None);continue
            previous=self.evidence_since.get(key)
            if not previous or previous[0]!=reason:
                self.evidence_since[key]=(reason,now);continue
            if now-previous[1]<3:
                continue
            if reason and now-self.last_warning.get(key,0)>=self.classroom.settings()['warning_cooldown_s']:
                self.last_warning[key]=now
                self.classroom.event('monitoring',reason+'; uncertain camera observation; teacher review required',key)
                self.classroom.runtime['warning_target']=key
                if self.hub:
                    dev=self.hub.dev_for(p['legacy_name'])
                    if dev:self.hub.send(dev,'warn',10)

    def close(self):
        for name in ('camera_stop','devices_stop'):
            try:self.action(name)
            except Exception as exc:self.error=str(exc)[:300]
        if self.camera and self.camera.poll() is None:
            self._camera_control('shutdown')
            try:self.camera.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.camera.terminate();self.camera.wait(timeout=5)
