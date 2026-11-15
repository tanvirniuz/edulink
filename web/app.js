'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let state = null;
let selectedSession = null;
let busy = false;
let liveSignature = '';
let sessionSignature = '';
let recording = null;
let pendingHardware = null;
let lastHardwareJob = null;

function notify(text) { $('message').textContent = text; $('message').hidden = !text; }
async function api(path, method, data) {
  const options = {method: method || 'GET', headers: {}};
  if (data !== undefined) {
    options.headers = {'Content-Type':'application/json','X-Edulink-Client':'dashboard'};
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Request failed');
  return result;
}
function showView(view) {
  document.querySelectorAll('.view').forEach(e => { e.hidden = e.id !== 'view-' + view; });
  document.querySelectorAll('nav button').forEach(e => e.classList.toggle('selected', e.dataset.view === view));
}
function date(value) { return value ? new Date(value).toLocaleString() : 'Not started'; }
function table(headers, rows) {
  return rows.length ? '<table><thead><tr>' + headers.map(h => '<th scope="col">'+esc(h)+'</th>').join('') +
    '</tr></thead><tbody>' + rows.map(r => '<tr>'+r.map(c => '<td>'+c+'</td>').join('')+'</tr>').join('') + '</tbody></table>' : '<p class="empty">No records yet.</p>';
}
function studentButton(s) { return '<button class="student-link" data-profile="'+esc(s.student_id)+'">'+esc(s.full_name)+'</button>'; }
function readinessHTML() {
  return state.readiness.map(r => '<div class="readiness-row"><div><strong>'+esc(r.name)+'</strong><p>'+esc(r.detail)+'</p></div><span class="badge">'+esc(r.status.toUpperCase())+'</span></div>').join('');
}
function sessionCard(s) {
  const resume = ['active','paused','prepared','draft'].includes(s.status);
  return '<article class="panel session-card"><div class="section-heading"><h3>'+esc(s.topic)+'</h3><span class="badge">'+esc(s.status.toUpperCase())+'</span></div><p>'+esc(s.subject)+' · '+s.duration_minutes+' minutes · '+esc(s.difficulty)+'</p><p>Created '+esc(date(s.created_at))+'</p><button data-session="'+esc(s.session_id)+'">'+(resume?'Open / resume':'View session')+'</button></article>';
}
function render() {
  const active = state.students.filter(s => s.enrollment_status === 'active');
  const live = state.sessions.find(s => ['active','paused'].includes(s.status));
  const present = live ? state.attendance.filter(a => a.session_id === live.session_id && a.status === 'present').length : 0;
  $('metrics').innerHTML = [['ENROLLED STUDENTS',active.length,'Active profiles'],['PRESENT THIS CLASS',present,live?'Manual check-in':'No active class'],['SAVED SESSIONS',state.sessions.length,'Persistent class history'],['TEACHING STATE',state.teaching_state,'Live classroom controller']].map(m => '<article class="metric"><span>'+esc(m[0])+'</span><strong>'+esc(m[1])+'</strong><small>'+esc(m[2])+'</small></article>').join('');
  $('current-class').innerHTML = live ? sessionCard(live) : '<p class="empty">Your classroom is ready for a fresh start.<br>Press START to prepare a lesson.</p>';
  $('student-table').innerHTML = table(['Student','Student ID','Device','Enrollment','Face consent',''], state.students.map(s => [studentButton(s),esc(s.student_id.slice(0,8)),esc(s.device_id || 'Not assigned'),esc(s.enrollment_status),s.face_consent?'Recorded':'Not granted','<button data-edit="'+s.student_id+'">Edit</button>']));
  $('performance-list').innerHTML = table(['Student','Support category','Teacher correction'],state.students.map(s => [studentButton(s),esc(s.category),'<button data-category="'+s.student_id+'">Review category</button>']));
  $('answer-review').innerHTML = '<h2>Answer evaluations</h2>'+table(['Student','Question','Answer','Verdict','Reason','Review'],(state.attempts||[]).map(a=>[esc(a.full_name),esc(a.question),esc(a.answer||'Awaiting response'),esc(a.verdict||'Pending'),esc(a.reason||''),'<button data-review="'+a.id+'">Correct evaluation</button>']));
  const schedule=state.schedule||[];
  const covered=schedule.filter(s=>s.opportunities>0).length;
  $('coverage-summary').innerHTML='<strong>Weekly opportunities: '+covered+' / '+schedule.length+'</strong><p>'+ (schedule.length?Math.round(100*covered/schedule.length):0)+'% coverage · An opportunity is separate from a correct answer.</p><p>Check students in as present before automatic selection. Unfinished students remain eligible.</p>';
  const coverage=state.coverage||{};
  $('coverage-summary').innerHTML+='<p>Present: '+(coverage.present||0)+' · Absent: '+(coverage.absent||0)+' · Not yet asked: '+(coverage.not_yet_asked||0)+' · Questions: '+(coverage.total_questions||0)+'</p>'+(coverage.capacity_warning?'<p class="warning">Estimated question capacity is '+coverage.estimated_capacity+'. '+coverage.needs_rescheduling+' present students still need an opportunity. Unfinished students remain due.</p>':'');
  $('schedule-table').innerHTML=table(['Student','Category','Planned date','Opportunities this week'],schedule.map(s=>[esc(s.full_name),esc(s.category),esc(s.planned_date),esc(s.opportunities)]));
  $('history-list').innerHTML = state.sessions.length ? state.sessions.map(sessionCard).join('') : '<p class="empty">No class sessions saved. Start your first class.</p>';
  $('readiness').innerHTML = readinessHTML();
  $('device-list').innerHTML = table(['Student','Device','Connection'],(state.hardware?.devices||[]).map(d=>[esc(d.name),esc(d.id),d.online?'ONLINE':'offline']));
  $('monitoring-events').innerHTML='<p>Camera: '+(state.hardware?.camera_fresh?'Fresh observations':state.hardware?.camera_running?'Starting / no fresh frames':'Off')+'</p>'+table(['When','Student','Observation','Review'],(state.events||[]).filter(e=>e.kind==='monitoring').map(e=>[esc(date(e.created_at)),esc(e.full_name),esc(e.detail),e.dismissed?'Dismissed':'<button data-dismiss="'+e.id+'">Dismiss</button>']));
  const form=$('settings-form');
  if(!form.contains(document.activeElement)) Object.entries(state.settings||{}).forEach(([k,v])=>{if(form.elements[k]){if(typeof v==='boolean')form.elements[k].checked=v;else form.elements[k].value=v;}});
  renderLive(live);
}

function renderLive(live) {
  const c=state.classroom||{},p=c.pending;
  const signature=JSON.stringify([c.state,c.last_text,c.error,p?.id,live?.status,state.hardware?.error,state.events?.[0]?.id]);
  if(signature===liveSignature)return;
  const savedAnswer=$('answer-text')?.value||'',savedChat=$('chat-text')?.value||'';
  const previousQuestion=$('answer-form')?.dataset.question;
  liveSignature=signature;
  $('live-content').innerHTML=(c.error?'<p class="warning">'+esc(c.error)+'</p>':'')+(state.hardware?.error?'<p class="warning">'+esc(state.hardware.error)+'</p>':'')+
    '<p><strong>'+esc(c.state||'IDLE')+'</strong> · '+esc(live?.topic||'No active class')+'</p><div class="outline">'+esc(c.last_text||'Prepare a lesson, check attendance, and press BEGIN CLASS.')+'</div>'+
    (p?'<h3>Question for '+esc(p.student)+'</h3><p>'+esc(p.question)+'</p><form id="answer-form"><label>Answer / confirmed transcript<textarea id="answer-text" required maxlength="4000"></textarea></label><div class="actions"><button type="button" data-record="answer">Record answer</button><button type="submit" class="primary">Submit answer</button></div></form>':'')+
    (live?.status==='active'?'<div class="actions"><button data-live-action="pause">Pause now</button><button data-live-action="end">End class</button><button data-ask="auto">Ask next eligible student</button></div><form id="chat-form"><label>Ask a question during the lesson<textarea id="chat-text" required maxlength="4000"></textarea></label><div class="actions"><button type="button" data-record="chat">Record question</button><button type="submit">Ask EduLink</button></div></form>':live?.status==='paused'?'<button data-live-action="resume" class="primary">Resume saved lesson</button>':'')+
    '<h3>Recent classroom activity</h3><div class="transcript">'+(state.events||[]).slice(0,8).map(e=>'<p><small>'+esc(date(e.created_at))+' · '+esc(e.kind)+'</small><br>'+esc(e.detail)+'</p>').join('')+'</div>';
  if($('answer-form'))$('answer-form').onsubmit=e=>run(async()=>{await api('/api/classroom/answer','POST',{session_id:c.session_id,question_id:p.id,student_id:p.student_id,text:$('answer-text').value});notify('Answer queued for evaluation.');await refresh();},e);
  if($('answer-form')){$('answer-form').dataset.question=String(p.id);if(previousQuestion===String(p.id))$('answer-text').value=savedAnswer;}
  if($('chat-text'))$('chat-text').value=savedChat;
  if($('chat-form'))$('chat-form').onsubmit=e=>run(async()=>{await api('/api/classroom/chat','POST',{session_id:c.session_id,text:$('chat-text').value});$('chat-text').value='';notify('Question queued. The lesson position is preserved.');},e);
}
async function refresh() {
  state = await api('/api/state');
  $('connection').textContent = 'LOCAL · CONNECTED';
  render();
  const jobs=state.hardware?.jobs||{};
  const newest=Object.keys(jobs).at(-1);
  if(!pendingHardware&&newest&&newest!==lastHardwareJob)pendingHardware=newest;
  if(pendingHardware){const job=jobs[pendingHardware];if(job){notify(job.message);if(['success','failed'].includes(job.status)){lastHardwareJob=pendingHardware;pendingHardware=null;}}}
  if(selectedSession){selectedSession=state.sessions.find(s=>s.session_id===selectedSession.session_id)||selectedSession;
    const sig=selectedSession.status+'|'+selectedSession.outline;
    if($('class-dialog').open && sig!==sessionSignature){sessionSignature=sig;renderSession();}}
}
function startWorkflow() {
  selectedSession = null;
  $('workflow-title').textContent = 'Your next classroom session';
  const unfinished = state.sessions.filter(s => s.status !== 'ended');
  $('workflow').innerHTML = '<p>Choose how you would like to start.</p><div class="actions"><button class="primary" id="choose-new">Start New Class</button><button id="choose-previous">View Previous Sessions</button></div><h3>Resume Previous Class</h3>' + (unfinished.length?unfinished.map(sessionCard).join(''):'<p class="empty">No unfinished sessions.</p>');
  $('class-dialog').showModal();
  $('choose-new').onclick = newClassForm;
  $('choose-previous').onclick = () => { $('class-dialog').close(); showView('history'); };
}
function newClassForm() {
  $('workflow-title').textContent = '1 / 3 · Select your lesson';
  $('workflow').innerHTML = '<form id="lesson-form"><div class="form-grid"><label>Subject<input name="subject" required maxlength="100" placeholder="Science"></label><label>Lesson topic<input name="topic" required maxlength="200" placeholder="Photosynthesis"></label></div><label>Subtopics<textarea name="subtopics" maxlength="2000" placeholder="Light, chlorophyll, and plant growth"></textarea></label><label>Learning objectives<textarea name="objectives" maxlength="4000" placeholder="What should students be able to explain?"></textarea></label><div class="form-grid"><label>Duration (minutes)<input name="duration_minutes" type="number" min="5" max="240" value="40" required></label><label>Difficulty<select name="difficulty"><option value="introductory">Introductory</option><option value="moderate" selected>Moderate</option><option value="advanced">Advanced</option></select></label></div><label>Lesson material (.txt, optional)<input id="material-file" type="file" accept=".txt,text/plain"></label><p class="muted">Plain text only, up to 50,000 characters. Material is stored locally with this session.</p><button type="submit" class="primary">Save & review preparation →</button></form>';
  $('lesson-form').onsubmit = event => run(async () => {
    const form = event.target;
    const data = Object.fromEntries(new FormData(form));
    data.duration_minutes = Number(data.duration_minutes);
    const file = $('material-file').files[0];
    if (file && file.size > 200000) throw new Error('Lesson material is too large. Use a short text file.');
    data.material = file ? await file.text() : '';
    if (data.material.length > 50000) throw new Error('Lesson material must be at most 50,000 characters.');
    selectedSession = await api('/api/sessions','POST',data);
    await refresh();
    renderSession();
  }, event);
}
function renderSession() {
  const s = selectedSession;
  $('workflow-title').textContent = s.status === 'draft' ? '2 / 3 · Prepare your classroom' : '3 / 3 · Class workspace';
  const attendance = state.attendance.filter(a => a.session_id === s.session_id);
  $('workflow').innerHTML = '<span class="badge">'+esc(s.status.toUpperCase())+'</span><h3>'+esc(s.topic)+'</h3><p>'+esc(s.subject)+' · '+s.duration_minutes+' minutes · '+esc(s.difficulty)+'</p>'+(s.objectives?'<p><strong>Objectives:</strong> '+esc(s.objectives)+'</p>':'')+
    (s.outline?'<h3>Lesson outline</h3><pre class="outline">'+esc(s.outline)+'</pre>':'')+
    (s.material?'<details><summary>Saved lesson material</summary><pre class="outline">'+esc(s.material)+'</pre></details>':'')+
    '<h3>Readiness checklist</h3>'+readinessHTML()+
    '<p class="phase-note">Prepare the AI lesson, check students in, then BEGIN CLASS. The live workspace shows explanations and accepts typed or recorded answers.</p>'+
    '<div class="actions">'+(s.status==='draft'?'<button class="primary" data-action="prepare">Prepare class</button>':'')+
    (s.status==='prepared'?'<button data-action="prepare">Prepare / retry AI outline</button><button class="primary" data-action="begin">BEGIN CLASS</button>':'')+
    (s.status==='active'?'<button data-action="pause">Pause class</button>':'')+
    (s.status==='paused'?'<button class="primary" data-action="resume">Resume class</button>':'')+
    (s.status!=='ended'?'<button data-action="end">End class</button>':'')+'</div><h3>Attendance · teacher check-in</h3>'+
    table(['Student','Status','Check in'],state.students.filter(p => p.enrollment_status==='active').map(p => {
      const record = attendance.find(a => a.student_id === p.student_id);
      return [esc(p.full_name),esc(record?record.status:'Not checked in'),s.status==='ended'?'Closed':['present','absent','excused'].map(status => '<button data-attend="'+p.student_id+'" data-status="'+status+'">'+status+'</button>').join('')];
    }))+'<button id="open-live" class="primary">Open live classroom</button>';
  $('open-live').onclick=()=>{$('class-dialog').close();showView('home');};
}
async function openProfile(id) {
  const s = await api('/api/students/'+encodeURIComponent(id));
  $('profile-content').innerHTML = '<h3>'+esc(s.full_name)+'</h3><p class="muted">ID: '+esc(s.student_id)+'</p><p>Support category: '+esc(s.category)+'</p><h3>Saved answer history</h3>'+table(['Topic','Question','Answer','Result','Score'],s.answers.map(a => [esc(a.topic),esc(a.question),esc(a.answer),esc(a.verdict),esc(a.score == null ? 'Not scored':a.score)]))+'<h3>Attendance</h3>'+table(['Lesson','Status','Recorded'],s.attendance.map(a => [esc(a.topic),esc(a.status),esc(date(a.checked_at))]));
  $('profile-content').innerHTML+='<h3>Classroom learning history</h3>'+table(['Topic','Answer','Result','Reason'],(s.learning||[]).map(a=>[esc(a.topic),esc(a.answer||''),esc(a.verdict||'Pending'),esc(a.reason||'')]))+'<h3>Category history</h3>'+table(['Category','Reason','Source'],(s.category_history||[]).map(h=>[esc(h.category),esc(h.reason),esc(h.source)]));
  if (!$('profile-dialog').open) $('profile-dialog').showModal();
}
function editStudent(id) {
  const s = id ? state.students.find(p => p.student_id === id) : {student_id:'',full_name:'',device_id:'',enrollment_status:'active',face_consent:0};
  const f = $('student-form');
  f.reset();
  ['student_id','full_name','device_id','enrollment_status'].forEach(k => f.elements[k].value = s[k] || '');
  f.elements.face_consent.checked = Boolean(s.face_consent);
  $('student-title').textContent = id?'Edit student':'Add student';
  $('student-dialog').showModal();
}
async function run(fn, event) {
  if (event) event.preventDefault();
  if (busy) return;
  busy = true;
  const submit = event && event.target.querySelector ? event.target.querySelector('[type="submit"]') : null;
  if (submit) submit.disabled = true;
  try { notify(''); await fn(); }
  catch(error) { notify(error.message); window.alert(error.message); }
  finally { busy = false; if (submit) submit.disabled = false; }
}
$('student-form').onsubmit = event => run(async () => {
  const f = event.target;
  const data = Object.fromEntries(new FormData(f));
  data.face_consent = f.elements.face_consent.checked;
  const id = data.student_id;
  delete data.student_id;
  await api('/api/students'+(id?'/'+encodeURIComponent(id):''),id?'PUT':'POST',data);
  $('student-dialog').close();
  await refresh();
  notify('Student saved. Learning history preserved.');
}, event);
document.addEventListener('click', event => {
  const b = event.target.closest('button');
  if (!b) return;
  if (b.dataset.close) $(b.dataset.close).close();
  if (b.dataset.view) showView(b.dataset.view);
  if (b.dataset.edit) editStudent(b.dataset.edit);
  if (b.dataset.profile) run(() => openProfile(b.dataset.profile));
  if(b.dataset.hardware)run(async()=>{const result=await api('/api/classroom/hardware','POST',{name:b.dataset.hardware});pendingHardware=result.job_id;notify('Waiting for '+b.dataset.hardware.replaceAll('_',' ')+'…');await refresh();});
  if(b.dataset.dismiss)run(async()=>{await api('/api/classroom/dismiss','POST',{event_id:Number(b.dataset.dismiss)});await refresh();});
  if(b.dataset.liveAction)run(async()=>{await api('/api/sessions/'+state.classroom.session_id+'/'+b.dataset.liveAction,'POST',{});await refresh();});
  if(b.dataset.ask)run(async()=>{await api('/api/classroom/ask','POST',{session_id:state.classroom.session_id});notify('Question selection queued.');});
  if(b.dataset.review)run(async()=>{const verdict=prompt('Verdict: correct, partial, incorrect, or unclear');if(!verdict)return;const reason=prompt('Reason for your correction');if(!reason)return;await api('/api/classroom/review','POST',{question_id:Number(b.dataset.review),verdict,reason});await refresh();});
  if(b.dataset.category)run(async()=>{const category=prompt('Category: GREEN, YELLOW, RED, or UNCLASSIFIED');if(!category)return;const reason=prompt('Reason for the category correction');if(!reason)return;await api('/api/classroom/category','POST',{student_id:b.dataset.category,category,reason});await refresh();});
  if(b.dataset.record)run(()=>recordAudio(b,b.dataset.record));
  if (b.dataset.session) {
    selectedSession = state.sessions.find(s => s.session_id === b.dataset.session);
    renderSession();
    if (!$('class-dialog').open) $('class-dialog').showModal();
  }
  if (b.dataset.action) run(async () => {
    selectedSession = await api('/api/sessions/'+selectedSession.session_id+'/'+b.dataset.action,'POST',{});
    await refresh(); renderSession();
  });
  if (b.dataset.attend) run(async () => {
    await api('/api/sessions/'+selectedSession.session_id+'/attendance','POST',{student_id:b.dataset.attend,status:b.dataset.status});
    await refresh(); renderSession();
  });
});
$('start').onclick = () => state && startWorkflow();
$('new-class').onclick = () => { startWorkflow(); newClassForm(); };
$('add-student').onclick = () => state && editStudent();
$('settings-form').onsubmit=e=>run(async()=>{const f=e.target;const data=Object.fromEntries(new FormData(f));for(const k of ['speech_enabled','monitoring_enabled'])data[k]=f.elements[k].checked;for(const k of ['segment_pause_s','answer_timeout_s','warning_cooldown_s','category_min_answers'])data[k]=Number(data[k]);await api('/api/classroom/settings','POST',data);notify('Settings saved.');await refresh();},e);

async function recordAudio(button,kind){
  if(recording){recording.stop();return;}
  if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder)throw new Error('Browser recording requires localhost or HTTPS and microphone permission. Typed answers remain available.');
  const stream=await navigator.mediaDevices.getUserMedia({audio:true});
  const mime=['audio/webm;codecs=opus','audio/mp4','audio/ogg'].find(t=>MediaRecorder.isTypeSupported(t));
  const rec=new MediaRecorder(stream,mime?{mimeType:mime}:undefined);const chunks=[];
  recording=rec;button.textContent='Stop recording';
  rec.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
  const timer=setTimeout(()=>{if(rec.state==='recording')rec.stop();},30000);
  rec.onstop=async()=>{clearTimeout(timer);recording=null;stream.getTracks().forEach(t=>t.stop());button.textContent='Record '+kind;
    try{const blob=new Blob(chunks,{type:rec.mimeType});const response=await fetch('/api/audio',{method:'POST',headers:{'X-Edulink-Client':'dashboard','Content-Type':blob.type},body:blob});const result=await response.json();if(!response.ok)throw new Error(result.error);const field=$(kind+'-text');if(field)field.value=result.text||'';notify(result.text?'Review the transcript, then submit.':'Nothing clear was heard. Please retry; no score was assigned.');}catch(e){notify(e.message);}};
  rec.start();
}
setInterval(()=>{if(!busy&&!recording)refresh().catch(e=>{$('connection').textContent='DISCONNECTED';notify('Connection lost: '+e.message);});},2000);
refresh().catch(error => { $('connection').textContent='DISCONNECTED'; notify('Cannot load classroom records: '+error.message); });
