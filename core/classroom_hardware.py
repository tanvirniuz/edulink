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
from core.camera_runtime import runtime_config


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
        self.enroll_lock = threading.Lock()
        self.enrollment = None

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
                'camera_runtime':runtime_config(self.root),
                'camera_phase':phase.get('phase','off'),'models_cached':self.camera is not None and self.camera.poll() is None,
                'devices':devices,'hub_running':bool(self.hub),'error':self.error,'jobs':dict(self.jobs),
                'visible':self.visible_people()}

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
                from core.camera_runtime import worker_command, launch_worker
                try:
                    command, source = worker_command(self.root,self.classroom.store.path,self.control_file,self.status_file)
                except ValueError as exc:
                    self.camera_requested=False
                    self.status_file.write_text(json.dumps({'phase':'failed','error':str(exc)}))
                    raise
                self.status_file.write_text(json.dumps({'phase':'loading','error':''}))
                with (self.root/'data'/'camera.log').open('a') as log:
                    self.camera=launch_worker(command,source,log)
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
                from core.device_hub import DeviceHub
                from core.connections import device_mapping, configuration
                mapping=device_mapping(self.root,self.classroom.store)
                if not mapping:
                    raise ValueError('Configure the required device IDs on the connection screen first')
                hub=DeviceHub(configuration(self.root)['port'],mapping)
                hub.on_audio=self.audio
                hub.on_button=self.button
                try:
                    self.device_url=hub.start()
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

    ATTEND_WINDOW_S = 30

    def _device_student(self, dev):
        name=self.hub.name_of(dev)
        rows=self.classroom.store._q("SELECT student_id,full_name FROM student_profiles WHERE (lower(legacy_name)=lower(?) OR device_id=?) AND enrollment_status='active' ORDER BY device_id=? DESC",(name,dev,dev))
        return rows[0] if rows else None

    def call_attendance(self, sid, window=None):
        """Ask every connected student device to press button 3 (the firmware ignores
        button 3 unless an attendance call is open)."""
        if not self.hub:
            raise ValueError('Connect the student devices first')
        session=self.classroom.sessions.get(sid)
        if session['status']=='ended':
            raise ValueError('Attendance is closed for this class')
        window=int(window or self.ATTEND_WINDOW_S)
        devices=[dev for dev in list(self.hub.devices) if self.hub.connected(dev) and self._device_student(dev)]
        self.attendance_call={'sid':sid,'start':time.time(),'window':window,'sent':devices,'pressed':{},'closed':False}
        for dev in devices:
            self.hub.send(dev,'attend',window)
        def announce():
            for dev in devices:
                try:self.hub.say(dev,'Attendance. Please press button 3 on your device.')
                except Exception as exc:self.error=str(exc)[:300]
        threading.Thread(target=announce,daemon=True).start()
        self.classroom.event('attendance_call',f'Attendance call sent to {len(devices)} device(s) for {window} seconds')
        return {'sent':len(devices),'window':window}

    def _attendance_tick(self, now):
        call=getattr(self,'attendance_call',None)
        if not call or call['closed'] or now-call['start']<=call['window']+2:
            return
        call['closed']=True
        missed=[dev for dev in call['sent'] if dev not in call['pressed']]
        for dev in missed:
            student=self._device_student(dev) if self.hub else None
            # Not marked absent automatically: a device problem is not an absence.
            self.classroom.event('attendance_missed',f'No button 3 press from {dev}; check attendance manually',
                                 student['student_id'] if student else None)

    def button(self, dev, button):
        if self.classroom.connection_check and not self.classroom.connection_check():
            return
        if button!=3:
            return
        call=getattr(self,'attendance_call',None)
        student=self._device_student(dev)
        if not student:
            self.hub.send(dev,'msg',text='This device is not linked to a student. Ask your teacher.')
            return
        sid=call['sid'] if call and not call['closed'] and time.time()-call['start']<=call['window']+2 else self.classroom.sid
        if not sid:
            self.hub.send(dev,'msg',text='No class is open yet. Ask your teacher.')
            return
        try:
            self.classroom.sessions.attendance(sid,{'student_id':student['student_id'],'status':'present'})
        except (ValueError,LookupError) as exc:
            self.hub.send(dev,'msg',text=str(exc)[:120])
            return
        if call and call['sid']==sid:
            call['pressed'][dev]=time.time()
        self.hub.send(dev,'present')
        self.classroom.event('attendance_present','Checked in with device button 3',student['student_id'])

    def audio(self, dev, body):
        if self.classroom.connection_check and not self.classroom.connection_check():
            return False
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
                student=self._device_student(dev)
                # The device waits in "Checking your answer..." until it receives
                # 'feedback'; every path below must end with one.
                if not text:
                    self.hub.send(dev,'feedback',text='Unclear recording. Please try again.');return
                if not self.classroom.running:
                    return
                if p and student and p['student_id']==student['student_id']:
                    self.classroom.enqueue('answer',self.classroom.sid,{'question_id':p['id'],'student_id':p['student_id'],'text':text})
                elif self.classroom.sid and self.classroom._active():
                    self.classroom.enqueue('chat',self.classroom.sid,{'text':text,'student_id':student['student_id'] if student else None,'device':dev})
                else:
                    self.hub.send(dev,'feedback',text='The class has not started yet. Ask again when the lesson begins.')
            except Exception as exc:
                self.error=str(exc)[:300]
                try:self.hub.send(dev,'feedback',text='Sorry, that recording could not be processed. Please try again.')
                except Exception:pass
            finally:
                self.audio_lock.release()
        threading.Thread(target=work,daemon=True).start()
        return True

    def _record_attention(self, now):
        """Daily attention seconds per recognised student, only while a class is active
        (same table and activity rules as the original main.py tracker)."""
        last, self._attn_last = getattr(self, '_attn_last', None), now
        if not hasattr(self, '_attn_acc'):
            self._attn_acc, self._attn_flushed = {}, now
        if last is not None and self.classroom._active():
            dt = min(max(0.0, now - last), 2.0)
            from core.config import CATEGORY_COLUMN, category_for
            from datetime import date
            day = date.today().isoformat()
            for key, info in self.observed.items():
                if not info.get('identified', not key.startswith('Student')):
                    continue
                columns = self._attn_acc.setdefault((day, key.split('_')[0]), {})
                for column in ('observed_s', CATEGORY_COLUMN[category_for(info.get('activity', ''))]):
                    columns[column] = columns.get(column, 0.0) + dt
        if now - self._attn_flushed >= 10:
            self.flush_attention()

    def flush_attention(self):
        pending, self._attn_acc = getattr(self, '_attn_acc', {}), {}
        self._attn_flushed = time.time()
        for (day, name), deltas in pending.items():
            self.classroom.store.add_stats(day, name, deltas)

    def observe(self):
        self._attendance_tick(time.time())
        if not self.camera_requested or not self.camera or self.camera.poll() is not None:
            self.observed={};self.frame_at=0;self._attn_last=None;return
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
        self._record_attention(now)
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
                    if dev:
                        self.hub.send(dev,'warn',10)
                        self.hub.say(dev,'Please return to the lesson. Let your teacher know if you need help.')

    # ---------------------------------------------------------- face photos
    FACE_TYPES = {'image/jpeg': ('.jpg', b'\xff\xd8\xff'), 'image/png': ('.png', b'\x89PNG\r\n\x1a\n')}

    @property
    def faces_dir(self):
        return self.root/'faces'

    def _face_profile(self, student_id):
        rows=self.classroom.store._q("SELECT legacy_name,face_consent,enrollment_status FROM student_profiles WHERE student_id=?",(student_id,))
        if not rows:
            raise LookupError('Student not found')
        name=rows[0]['legacy_name']
        # The camera matches files by "<name>.jpg" and treats "_" as a separator.
        if not name or any(c in name for c in '\\/:*?"<>|_') or name.strip()!=name or name in ('.','..'):
            raise ValueError('This student name cannot be used as a face-photo file name')
        return rows[0]

    def face_files(self, name):
        if not self.faces_dir.is_dir():
            return []
        return [p for p in self.faces_dir.iterdir() if p.is_file() and p.suffix.lower() in ('.jpg','.jpeg','.png')
                and p.stem.split('_')[0]==name]

    def save_face_photo(self, student_id, body, content_type):
        profile=self._face_profile(student_id)
        if profile['enrollment_status']!='active' or not profile['face_consent']:
            raise ValueError('Record face consent for this active student before adding a face photo')
        if content_type not in self.FACE_TYPES:
            raise ValueError('Use a JPEG or PNG face photo')
        suffix,magic=self.FACE_TYPES[content_type]
        if not body.startswith(magic):
            raise ValueError('The file is not a valid JPEG or PNG image')
        self.faces_dir.mkdir(parents=True,exist_ok=True)
        for old in self.face_files(profile['legacy_name']):
            old.unlink()
        target=self.faces_dir/(profile['legacy_name']+suffix)
        tmp=target.with_suffix(suffix+'.tmp');tmp.write_bytes(body);tmp.replace(target)
        return {'saved':True,'restart_camera':bool(self.camera_requested)}

    def remove_face_photos(self, student_id):
        try:profile=self._face_profile(student_id)
        except ValueError:return 0
        files=self.face_files(profile['legacy_name'])
        for path in files:path.unlink()
        return len(files)

    # ---------------------------------------------------------- live enrollment
    def enrollment_status(self):
        """Current/last live enrollment, committing a successful one exactly once."""
        with self.enroll_lock:
            return self._enrollment_status()

    def _enrollment_status(self):
        job = self.enrollment
        if not job:
            return None
        if job['phase'] in ('success', 'failed', 'cancelled', 'saved', 'cancelling'):
            return {k: v for k, v in job.items() if k not in ('process', 'data', 'paths')}
        try:
            live = json.loads(job['paths']['status'].read_text())
        except (OSError, ValueError):
            live = {}
        job.update({k: live[k] for k in ('steps', 'step', 'total', 'instruction', 'hint', 'error', 'camera') if k in live})
        phase = live.get('phase', 'loading')
        process = job['process']
        if phase in ('loading', 'running') and process.poll() is not None:
            phase = 'failed'
            job['error'] = job.get('error') or 'The enrollment window closed unexpectedly. See data/enroll.log.'
        if phase == 'success':
            self._commit_enrollment(job, live.get('samples') or [])
        elif phase in ('failed', 'cancelled'):
            job['phase'] = phase
            self._clean_staging(job)
        else:
            job['phase'] = phase
        return {k: v for k, v in job.items() if k not in ('process', 'data', 'paths')}

    def _clean_staging(self, job):
        import shutil
        shutil.rmtree(job['paths']['staging'], ignore_errors=True)
        for name in ('status', 'control'):
            try:job['paths'][name].unlink()
            except OSError:pass

    def _commit_enrollment(self, job, samples):
        from core.students import Students
        staging = job['paths']['staging']
        files = [staging/name for name in samples if (staging/name).is_file()]
        if not files:
            job.update(phase='failed', error='No face sample was captured. Please try again.')
            self._clean_staging(job);return
        try:
            student = Students(self.classroom.store).save({**job['data'], 'face_consent': True, 'enrollment_status': 'active'})
            profile = self._face_profile(student['student_id'])
            self.faces_dir.mkdir(parents=True, exist_ok=True)
            for old in self.face_files(profile['legacy_name']):
                old.unlink()
            for number, path in enumerate(files, 1):
                path.replace(self.faces_dir/f"{profile['legacy_name']}_{number}.jpg")
            job.update(phase='saved', student_id=student['student_id'], samples=len(files),
                       instruction=f"{student['full_name']} enrolled with {len(files)} live face samples.",
                       restart_camera=bool(self.camera_requested))
            self.classroom.event('enrollment', f"Live face enrollment completed ({len(files)} samples)", student['student_id'])
        except Exception as exc:
            job.update(phase='failed', error='Live check passed, but the student could not be saved: '+str(exc)[:300])
        finally:
            self._clean_staging(job)

    def enrollment_start(self, data):
        from core.students import check_new_student
        from core.camera_runtime import enroll_command, launch_worker
        import uuid
        current = self.enrollment_status()
        if current and current['phase'] in ('loading', 'running'):
            raise ValueError('A live enrollment is already in progress')
        if data.get('face_consent') is not True:
            raise ValueError('Record the student’s (or guardian’s) consent to face enrollment first')
        if self.status()['camera_running']:
            raise ValueError('Stop the classroom camera before enrolling (Classroom Monitoring → Stop camera)')
        clean = check_new_student(self.classroom.store, data)
        name = clean['full_name']
        import re
        if any(c in name for c in '\\/:*?"<>|_') or re.match(r'student\d', name.lower()):
            raise ValueError('Use a name without \\ / : * ? " < > | _ (and not "Student" followed by a number)')
        job_id = uuid.uuid4().hex[:12]
        data_dir = self.root/'data'
        data_dir.mkdir(parents=True, exist_ok=True)
        paths = {'staging': data_dir/f'enroll-{job_id}', 'status': data_dir/f'enroll-{job_id}.status.json',
                 'control': data_dir/f'enroll-{job_id}.control.json'}
        paths['control'].write_text(json.dumps({'desired': 'running'}))
        paths['status'].write_text(json.dumps({'phase': 'loading', 'instruction': 'Opening the camera…'}))
        try:
            command, source = enroll_command(self.root, paths['staging'], paths['control'], paths['status'], name)
            with (data_dir/'enroll.log').open('a') as log:
                process = launch_worker(command, source, log)
        except Exception:
            for key in ('status', 'control'):
                try:paths[key].unlink()
                except OSError:pass
            raise
        self.enrollment = {'id': job_id, 'phase': 'loading', 'name': name, 'student_code': clean['student_code'],
                           'instruction': 'Opening the camera window…', 'error': '', 'process': process,
                           'paths': paths, 'data': clean}
        return self.enrollment_status()

    def enrollment_cancel(self):
        with self.enroll_lock:
            job = self.enrollment
            if not job or job['phase'] not in ('loading', 'running'):
                return self._enrollment_status()
            job['phase'] = 'cancelling'
        job['paths']['control'].write_text(json.dumps({'desired': 'cancel'}))
        try:
            job['process'].wait(timeout=5)
        except Exception:
            job['process'].terminate()
        job.update(phase='cancelled', error='Enrollment was cancelled.')
        self._clean_staging(job)
        return self.enrollment_status()

    def visible_people(self):
        """Who the classroom camera sees right now: enrolled names and an unidentified count."""
        names = sorted(k for k, v in self.observed.items() if v.get('identified', not k.startswith('Student')))
        return {'identified': names, 'unidentified': sum(1 for k, v in self.observed.items()
                                                          if not v.get('identified', not k.startswith('Student')))}

    def warning_readiness(self):
        """Every condition the camera → device warning needs, with what is missing."""
        store=self.classroom.store
        consented=store._q("SELECT legacy_name,full_name FROM student_profiles WHERE face_consent=1 AND enrollment_status='active'")
        with_photo=[p for p in consented if self.face_files(p['legacy_name'])]
        phase=self._camera_phase()
        camera_on=self.status()['camera_running']
        recognisable=set(phase.get('recognisable') or [])
        mapped=[p for p in consented if self.hub and self.hub.dev_for(p['legacy_name'])]
        enabled=self.classroom.settings()['monitoring_enabled']
        def row(name,ok,detail):return {'name':name,'status':'ready' if ok else 'missing','detail':detail}
        rows=[row('Warnings enabled',enabled,'On' if enabled else 'Off. Tick “Enable private warning observations” in Settings.'),
              row('Students with face consent',bool(consented),f'{len(consented)} active student(s) with recorded consent.' if consented
                  else 'No student has face consent. Edit the student and tick face consent.'),
              row('Face photos in this app',bool(consented) and len(with_photo)==len(consented),
                  f'{len(with_photo)} of {len(consented)} consented students have a face photo in {self.faces_dir}.'),
              row('Camera recognises them',camera_on and bool(recognisable),
                  (f'Camera loaded faces for {len(recognisable)} student(s).' if recognisable else
                   'Camera is running but loaded no usable face. Use a clear, front-facing photo, then restart the camera.')
                  if camera_on else 'Start the camera (restart it after adding photos).'),
              row('Student device linked',bool(mapped),f'{len(mapped)} consented student(s) linked to a connected-device ID.' if mapped
                  else 'Give the student the Device ID of their ESP32 (for example dev1) under Student Management.'),
              row('Class running',self.classroom._active(),'Warnings are sent only while a class is active.')]
        return rows

    def close(self):
        try:self.flush_attention()
        except Exception as exc:self.error=str(exc)[:300]
        try:self.enrollment_cancel()
        except Exception as exc:self.error=str(exc)[:300]
        for name in ('camera_stop','devices_stop'):
            try:self.action(name)
            except Exception as exc:self.error=str(exc)[:300]
        if self.camera and self.camera.poll() is None:
            self._camera_control('shutdown')
            try:self.camera.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.camera.terminate();self.camera.wait(timeout=5)
