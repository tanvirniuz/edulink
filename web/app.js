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
  const item=document.querySelector('nav button[data-view="'+view+'"]');
  if(item)$('page-title').textContent=item.textContent.trim();
}
// Colour every status badge by meaning, wherever it is rendered.
const BADGE_TONES=[[/^(READY|CONNECTED|ONLINE|ACTIVE|INSTALLED|CONFIGURED|OBSERVING|LOCAL · CONNECTED|AI LESSON: READY)$/,'good'],
  [/(FAILED|OFFLINE|MISSING|DISCONNECTED|ERROR)/,'bad'],[/(PREPARING|PAUSED|WAITING|STARTED|CHECKING|WARNING|QUEUED|NOT PREPARED|PREPARED|DRAFT)/,'wait']];
function toneBadges(root){
  (root.querySelectorAll?root:document).querySelectorAll('.badge:not([data-tone-lock])').forEach(b=>{
    const text=b.textContent.trim().toUpperCase();
    const tone=(BADGE_TONES.find(([re])=>re.test(text))||[])[1]||'neutral';
    if(b.dataset.tone!==tone)b.dataset.tone=tone;
  });
}
new MutationObserver(()=>toneBadges(document)).observe(document.body,{subtree:true,childList:true,characterData:true});
const human = value => { const t=String(value||'IDLE').replace(/_/g,' ').toLowerCase(); return t.charAt(0).toUpperCase()+t.slice(1); };
function date(value) { return value ? new Date(value).toLocaleString() : 'Not started'; }
function table(headers, rows) {
  return rows.length ? '<table><thead><tr>' + headers.map(h => '<th scope="col">'+esc(h)+'</th>').join('') +
    '</tr></thead><tbody>' + rows.map(r => '<tr>'+r.map(c => '<td>'+c+'</td>').join('')+'</tr>').join('') + '</tbody></table>' : '<p class="empty">No records yet.</p>';
}
// Stored as GREEN/YELLOW/RED; shown as the teacher's bands A/B/C (answers only).
const CATEGORY_LABELS={GREEN:['A','good','Category A · 70–100%'],YELLOW:['B','wait','Category B · 35–69%'],RED:['C','bad','Category C · 0–34%'],UNCLASSIFIED:['—','neutral','Not enough answers yet']};
function categoryBadge(c){const [short,tone,title]=CATEGORY_LABELS[c]||CATEGORY_LABELS.UNCLASSIFIED;return '<span class="badge" data-tone-lock data-tone="'+tone+'" title="'+esc(title)+'">'+(short==='—'?'NOT YET':'CATEGORY '+short)+'</span>';}
function pct(v){return v==null?'—':v+'%';}
// Adaptive Teaching Engine: every automated question carries its action and reason.
const ACTIONS={standard:['STANDARD','neutral'],challenge:['CHALLENGE','good'],supportive:['SUPPORTIVE','wait'],revisit:['FOLLOW-UP','wait']};
function decision(raw){try{const d=JSON.parse(raw||'null');return d&&ACTIONS[d.action]?d:null;}catch(_){return null;}}
function actionBadge(action){const [label,tone]=ACTIONS[action]||ACTIONS.standard;return '<span class="badge" data-tone-lock data-tone="'+tone+'">'+label+'</span>';}
function studentButton(s) { return '<button class="student-link" data-profile="'+esc(s.student_id)+'">'+esc(s.full_name)+'</button>'; }
function readinessHTML() {
  return state.readiness.map(r => '<div class="readiness-row"><div><strong>'+esc(r.name)+'</strong><p>'+esc(r.detail)+'</p></div><span class="badge">'+esc(r.status.toUpperCase())+'</span></div>').join('');
}
const PREP_LABELS={not_prepared:'NOT PREPARED',queued:'PREPARING',preparing:'PREPARING',ready:'READY',failed:'FAILED'};
function prepOf(sid){return (state&&state.preparation||{})[sid]||null;}
function prepBadge(prep){return prep?'<span class="badge prep-'+esc(prep.status)+'">AI LESSON: '+esc(PREP_LABELS[prep.status]||prep.status.toUpperCase())+'</span>':'';}
function prepPanel(s){
  const prep=prepOf(s.session_id);
  if(!prep)return s.outline?'<h3>Lesson outline</h3><pre class="outline">'+esc(s.outline)+'</pre>':'';
  const when=prep.updated_at?' · '+esc(date(prep.updated_at)):'';
  let body='<p>'+esc(prep.message||'')+when+'</p>';
  if(prep.status==='failed')body+='<p class="prep-error" role="alert"><strong>Current error:</strong> '+esc(prep.error||'Unknown failure')+'</p><p class="muted">Fix the cause (for example the provider key in the workspace .env, then restart EduLink) and press Retry preparation.</p>';
  if(prep.status==='queued'||prep.status==='preparing')body+='<p class="muted">The AI is generating the outline and one slide per section. This page updates automatically.</p>';
  if(prep.status==='ready'&&prep.sections.length)body+='<ol class="outline prep-sections">'+prep.sections.map((t,i)=>'<li>'+esc(t)+(prep.slide_titles[i]?' <small class="muted">· slide: '+esc(prep.slide_titles[i])+'</small>':'')+'</li>').join('')+'</ol>';
  return '<div class="panel prep-panel prep-'+esc(prep.status)+'" aria-live="polite"><div class="section-heading"><h3>AI lesson preparation</h3>'+prepBadge(prep)+'</div>'+body+'</div>';
}
function sessionCard(s) {
  const resume = ['active','paused','prepared','draft'].includes(s.status);
  const prep=['draft','prepared'].includes(s.status)?prepOf(s.session_id):null;
  return '<article class="panel session-card"><div class="section-heading"><h3>'+esc(s.topic)+'</h3><span><span class="badge">'+esc(s.status.toUpperCase())+'</span> '+prepBadge(prep)+'</span></div><p>'+esc(s.subject)+' · '+s.duration_minutes+' minutes · '+esc(s.difficulty)+'</p>'+(prep&&prep.status==='failed'?'<p class="prep-error">Preparation failed: '+esc(prep.error)+'</p>':'')+'<p>Created '+esc(date(s.created_at))+'</p><button data-session="'+esc(s.session_id)+'">'+(resume?'Open / resume':'View session')+'</button></article>';
}
function render() {
  const active = state.students.filter(s => s.enrollment_status === 'active');
  const live = state.sessions.find(s => ['active','paused'].includes(s.status));
  const present = live ? state.attendance.filter(a => a.session_id === live.session_id && a.status === 'present').length : 0;
  $('metrics').innerHTML = [['ENROLLED STUDENTS',active.length,'Active profiles'],['PRESENT THIS CLASS',present,live?'Manual check-in':'No active class'],['SAVED SESSIONS',state.sessions.length,'Persistent class history'],['TEACHING STATE',human(state.teaching_state),'Live classroom controller']].map(m => '<article class="metric"><span>'+esc(m[0])+'</span><strong>'+esc(m[1])+'</strong><small>'+esc(m[2])+'</small></article>').join('');
  $('current-class').innerHTML = live ? sessionCard(live) : '<p class="empty">Your classroom is ready for a fresh start.<br>Press “Start a class” to prepare a lesson.</p>';
  $('current-state').textContent = live ? live.status.toUpperCase() : 'IDLE';
  $('student-table').innerHTML = table(['Student','Student ID','Device','Enrollment','Face consent',''], state.students.map(s => [studentButton(s),esc(s.student_code || '—'),esc(s.device_id || 'Not assigned'),esc(s.enrollment_status),s.face_consent?'Recorded':'Not granted','<button data-edit="'+s.student_id+'">Edit</button>']));
  const seen=state.hardware?.visible;
  $('visible-now').innerHTML=state.hardware?.camera_running&&seen?'<div class="visible-now"><strong>In view now:</strong> '+(seen.identified.length?seen.identified.map(n=>'<span class="badge" data-tone-lock data-tone="good">'+esc(n)+'</span>').join(' '):'<span class="muted">no enrolled student</span>')+(seen.unidentified?' <span class="badge" data-tone-lock data-tone="wait">'+seen.unidentified+' UNIDENTIFIED</span>':'')+'</div>':'';
  renderEnrollment();
  const perf=state.performance||{};
  $('performance-list').innerHTML = table(['Student','Category','Answer average','Attentive this week','Teacher correction'],state.students.filter(s=>s.enrollment_status==='active').map(s => {const p=perf[s.student_id]||{};return [studentButton(s),categoryBadge(s.category),esc(pct(p.answer_pct))+(p.scored?' <small class="muted">('+p.scored+' scored)</small>':''),esc(pct(p.attentive_week_pct))+(p.observed_week_min?' <small class="muted">of '+p.observed_week_min+' min seen</small>':''),'<button data-category="'+s.student_id+'">Review category</button>'];}));
  $('answer-review').innerHTML = '<h2>Answer evaluations</h2>'+table(['Student','Question','Why asked','Answer','Verdict','Reason','Review'],(state.attempts||[]).map(a=>{const d=decision(a.decision);return [esc(a.full_name),esc(a.question),d?actionBadge(d.action)+'<br><small class="muted">'+esc(d.selected+' '+d.reason)+'</small>':'<small class="muted">Before adaptive engine</small>',esc(a.answer||'Awaiting response'),esc(a.verdict||'Pending'),esc(a.reason||''),'<button data-review="'+a.id+'">Correct evaluation</button>'];}));
  const schedule=state.schedule||[];
  const covered=schedule.filter(s=>s.opportunities>0).length;
  $('coverage-summary').innerHTML='<strong>Weekly opportunities: '+covered+' / '+schedule.length+'</strong><p>'+ (schedule.length?Math.round(100*covered/schedule.length):0)+'% coverage · An opportunity is separate from a correct answer.</p><p>Check students in as present before automatic selection. Unfinished students remain eligible.</p>';
  const coverage=state.coverage||{};
  $('coverage-summary').innerHTML+='<p>Present: '+(coverage.present||0)+' · Absent: '+(coverage.absent||0)+' · Not yet asked: '+(coverage.not_yet_asked||0)+' · Questions: '+(coverage.total_questions||0)+'</p>'+(coverage.capacity_warning?'<p class="warning">Estimated question capacity is '+coverage.estimated_capacity+'. '+coverage.needs_rescheduling+' present students still need an opportunity. Unfinished students remain due.</p>':'');
  $('schedule-table').innerHTML=table(['Student','Category','Planned date','Opportunities this week'],schedule.map(s=>[esc(s.full_name),categoryBadge(s.category),esc(s.planned_date),esc(s.opportunities)]));
  $('history-list').innerHTML = state.sessions.length ? state.sessions.map(sessionCard).join('') : '<p class="empty">No class sessions saved. Start your first class.</p>';
  $('readiness').innerHTML = readinessHTML();
  $('device-list').innerHTML = table(['Student','Device','Connection'],(state.hardware?.devices||[]).map(d=>[esc(d.name),esc(d.id),d.online?'ONLINE':'offline']));
  $('warning-readiness').innerHTML=(state.warning_readiness||[]).map(r=>'<div class="readiness-row"><div><strong>'+esc(r.name)+'</strong><p>'+esc(r.detail)+'</p></div><span class="badge '+(r.status==='ready'?'prep-ready':'prep-failed')+'">'+esc(r.status.toUpperCase())+'</span></div>').join('');
  $('monitoring-events').innerHTML='<p>Camera: '+(state.hardware?.camera_fresh?'Fresh observations':state.hardware?.camera_running?'Starting / no fresh frames':'Off')+'</p>'+table(['When','Student','Observation','Review'],(state.events||[]).filter(e=>e.kind==='monitoring').map(e=>[esc(date(e.created_at)),esc(e.full_name),esc(e.detail),e.dismissed?'Dismissed':'<button data-dismiss="'+e.id+'">Dismiss</button>']));
  const form=$('settings-form');
  if(!form.contains(document.activeElement)) Object.entries(state.settings||{}).forEach(([k,v])=>{if(form.elements[k]){if(typeof v==='boolean')form.elements[k].checked=v;else form.elements[k].value=v;}});
  renderLive(live);
}

function renderConnection(connection) {
  const c=connection||{required:false,admitted:true,ready:true};
  const locked=c.required&&(!c.ready||!c.admitted);
  $('connection-gate').hidden=!locked;
  $('workspace-shell').hidden=locked;
  if(!locked)return true;
  document.querySelectorAll('dialog[open]').forEach(dialog=>dialog.close());
  $('gate-count').textContent=(c.connected||0)+' / '+(c.total||0)+' required devices connected';
  $('gate-status').textContent=c.ready?'READY':'WAITING';
  $('enter-classroom').disabled=!c.ready;
  $('gate-devices').innerHTML='<div class="readiness-row"><div><strong>Laptop device hub</strong><p>'+(c.hub_running?'Listening for ESP32 devices':'Not listening yet')+'</p></div><span class="badge">'+(c.hub_running?'READY':'OFFLINE')+'</span></div>'+
    ((c.devices||[]).length?(c.devices||[]).map(d=>'<div class="readiness-row"><div><strong>'+esc(d.name)+'</strong><p>'+esc(d.id)+(d.last_seen_seconds==null?' · Waiting for first contact':' · Last seen '+Math.round(d.last_seen_seconds)+' seconds ago')+'</p></div><span class="badge '+(d.online?'online':'')+'">'+(d.online?'CONNECTED':'OFFLINE')+'</span></div>').join(''):'<p class="empty">No required devices configured. Add the IDs from your ESP32 firmware below.</p>');
  $('gate-address').textContent=c.server_url?'ESP32 SERVER should use '+c.server_url:'';
  $('gate-error').textContent=c.error||(!c.ready?'Keep devices powered on. Classroom access will remain locked until every required device is connected.':'All required devices are reachable. You can enter the classroom.');
  if(!$('connection-form').contains(document.activeElement)){
    $('connection-port').value=c.port||8080;
    $('connection-mapping').value=(c.devices||[]).map(d=>d.id+'='+d.name).join('\n');
  }
  return false;
}

function renderLive(live) {
  const c=state.classroom||{},p=c.pending;
  const prep=c.session_id&&!live?prepOf(c.session_id):null;
  const signature=JSON.stringify([c.state,c.last_text,c.error,p?.id,live?.status,state.hardware?.error,state.events?.[0]?.id,prep]);
  if(signature===liveSignature)return;
  const savedAnswer=$('answer-text')?.value||'',savedChat=$('chat-text')?.value||'';
  const previousQuestion=$('answer-form')?.dataset.question;
  liveSignature=signature;
  const prepLine=prep?'<p>'+prepBadge(prep)+' '+esc(prep.message||'')+(prep.status==='failed'?'</p><p class="prep-error" role="alert">'+esc(prep.error):'')+'</p>':'';
  $('live-content').innerHTML=prepLine+(c.error&&!(prep&&prep.status==='failed')?'<p class="warning">'+esc(c.error)+'</p>':'')+(state.hardware?.error?'<p class="warning">'+esc(state.hardware.error)+'</p>':'')+
    '<p><span class="badge">'+esc(human(c.state).toUpperCase())+'</span> '+esc(live?.topic||'No active class')+'</p><div class="outline">'+esc(c.last_text||'Prepare a lesson, check attendance, and press BEGIN CLASS.')+'</div>'+
    (p?'<h3>Question for '+esc(p.student)+'</h3><p>'+esc(p.question)+'</p>'+(p.reason?'<p class="decision-why">'+actionBadge(p.action)+' '+esc(p.reason)+'</p>':'')+'<form id="answer-form"><label>Answer / confirmed transcript<textarea id="answer-text" required maxlength="4000"></textarea></label><div class="actions"><button type="button" data-record="answer">Record answer</button><button type="submit" class="primary">Submit answer</button></div></form>':'')+
    (live?.status==='active'?'<div class="actions"><button data-live-action="pause">Pause now</button><button data-live-action="end">End class</button><button data-ask="auto">Ask next eligible student</button></div><form id="chat-form"><label>Ask a question during the lesson<textarea id="chat-text" required maxlength="4000"></textarea></label><div class="actions"><button type="button" data-record="chat">Record question</button><button type="submit">Ask EduLink</button></div></form>':live?.status==='paused'?'<button data-live-action="resume" class="primary">Resume saved lesson</button>':'')+
    '<h3>Recent classroom activity</h3><div class="transcript">'+(state.events||[]).slice(0,8).map(e=>'<p><small>'+esc(date(e.created_at))+' · '+esc(e.kind)+'</small><br>'+esc(e.detail)+'</p>').join('')+'</div>';
  if($('answer-form'))$('answer-form').onsubmit=e=>run(async()=>{await api('/api/classroom/answer','POST',{session_id:c.session_id,question_id:p.id,student_id:p.student_id,text:$('answer-text').value});notify('Answer queued for evaluation.');await refresh();},e);
  if($('answer-form')){$('answer-form').dataset.question=String(p.id);if(previousQuestion===String(p.id))$('answer-text').value=savedAnswer;}
  if($('chat-text'))$('chat-text').value=savedChat;
  if($('chat-form'))$('chat-form').onsubmit=e=>run(async()=>{await api('/api/classroom/chat','POST',{session_id:c.session_id,text:$('chat-text').value});$('chat-text').value='';notify('Question queued. The lesson position is preserved.');},e);
}
async function refresh() {
  state = await api('/api/state');
  if(!renderConnection(state.connection))return;
  $('connection').textContent = 'LOCAL · CONNECTED';
  render();
  const jobs=state.hardware?.jobs||{};
  const newest=Object.keys(jobs).at(-1);
  if(!pendingHardware&&newest&&newest!==lastHardwareJob)pendingHardware=newest;
  if(pendingHardware){const job=jobs[pendingHardware];if(job){notify(job.message);if(['success','failed'].includes(job.status)){lastHardwareJob=pendingHardware;pendingHardware=null;}}}
  if(selectedSession){selectedSession=state.sessions.find(s=>s.session_id===selectedSession.session_id)||selectedSession;
    const sig=selectedSession.status+'|'+selectedSession.outline+'|'+JSON.stringify(prepOf(selectedSession.session_id));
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
    prepPanel(s)+
    (s.material?'<details><summary>Saved lesson material</summary><pre class="outline">'+esc(s.material)+'</pre></details>':'')+
    '<h3>Readiness checklist</h3>'+readinessHTML()+
    '<p class="phase-note">Prepare the AI lesson, check students in, then BEGIN CLASS. The live workspace shows explanations and accepts typed or recorded answers.</p>'+
    '<div class="actions">'+prepareButtons(s)+
    (s.status==='active'?'<button data-action="pause">Pause class</button>':'')+
    (s.status==='paused'?'<button class="primary" data-action="resume">Resume class</button>':'')+
    (s.status!=='ended'?'<button data-action="end">End class</button>':'')+'</div><div class="section-heading attendance-heading"><h3>Attendance · teacher check-in</h3>'+(s.status!=='ended'?'<button type="button" data-attendance-call="'+esc(s.session_id)+'">Call attendance on devices (button 3)</button>':'')+'</div>'+
    table(['Student','Status','Check in'],state.students.filter(p => p.enrollment_status==='active').map(p => {
      const record = attendance.find(a => a.student_id === p.student_id);
      return [esc(p.full_name),esc(record?record.status:'Not checked in'),s.status==='ended'?'Closed':['present','absent','excused'].map(status => '<button data-attend="'+p.student_id+'" data-status="'+status+'">'+status+'</button>').join('')];
    }))+'<button id="open-live" class="primary">Open live classroom</button>';
  $('open-live').onclick=()=>{$('class-dialog').close();showView('home');};
}
function prepareButtons(s){
  if(!['draft','prepared'].includes(s.status))return '';
  const prep=prepOf(s.session_id);
  const status=prep?prep.status:(s.status==='prepared'?'ready':'not_prepared');
  const working=status==='queued'||status==='preparing';
  const prepare='<button data-action="prepare"'+(working?' disabled':'')+(status==='ready'?'':' class="primary"')+'>'+(working?'Preparing…':status==='failed'?'Retry preparation':status==='ready'?'Prepare again':'Prepare class')+'</button>';
  const reason=status==='ready'?'':working?'Wait for preparation to finish.':status==='failed'?'Preparation failed. Retry it first.':'Prepare the AI lesson first.';
  return prepare+'<button data-action="begin"'+(status==='ready'?' class="primary"':' disabled title="'+esc(reason)+'"')+'>BEGIN CLASS</button>'+(reason?'<span class="muted begin-note">'+esc(reason)+'</span>':'');
}
async function openProfile(id) {
  const s = await api('/api/students/'+encodeURIComponent(id));
  $('profile-content').innerHTML = '<h3>'+esc(s.full_name)+'</h3><p class="muted">ID: '+esc(s.student_id)+'</p><p>Support category: '+categoryBadge(s.category)+'</p><h3>Saved answer history</h3>'+table(['Topic','Question','Answer','Result','Score'],s.answers.map(a => [esc(a.topic),esc(a.question),esc(a.answer),esc(a.verdict),esc(a.score == null ? 'Not scored':a.score)]))+'<h3>Attendance</h3>'+table(['Lesson','Status','Recorded'],s.attendance.map(a => [esc(a.topic),esc(a.status),esc(date(a.checked_at))]));
  $('profile-content').innerHTML+='<h3>Classroom learning history</h3>'+table(['Topic','Answer','Result','Reason'],(s.learning||[]).map(a=>[esc(a.topic),esc(a.answer||''),esc(a.verdict||'Pending'),esc(a.reason||'')]))+'<h3>Category history</h3>'+table(['Category','Reason','Source'],(s.category_history||[]).map(h=>[categoryBadge(h.category),esc(h.reason),esc(h.source)]))+
    '<h3>Topic mastery (from scored answers)</h3>'+table(['Topic','Scored answers','Mastery','Last result'],(s.mastery||[]).map(m=>[esc(m.topic),esc(m.scored),esc(Math.round(m.mastery*100)+'%'),esc(m.last_verdict||'')]))+
    '<h3>Daily attention (camera, not used for categories)</h3>'+table(['Day','Seen in class','Attentive','Sleepy','Phone','Looking away'],(s.attention_days||[]).map(d=>{const m=v=>Math.round(v/60*10)/10+' min';const share=v=>d.observed_s?Math.round(100*v/d.observed_s)+'%':'—';return [esc(d.day),esc(m(d.observed_s)),esc(share(d.attentive_s)),esc(share(d.sleepy_s)),esc(share(d.phone_s)),esc(share(d.away_s))];}));
  if (!$('profile-dialog').open) $('profile-dialog').showModal();
}
// Device IDs come from the connection setup (the DEVICE_ID in each board's firmware).
function fillDeviceSelect(select, current, studentId) {
  const boards = state?.connection?.devices || [];
  const taken = new Map((state?.students || []).filter(p => p.device_id && p.student_id !== studentId).map(p => [p.device_id, p.full_name]));
  const options = [['', 'Not assigned']].concat(boards.map(b => [b.id, b.id + ' · ' + (b.online ? 'connected' : 'offline') + (taken.has(b.id) ? ' · already assigned' : '')]));
  if (current && !boards.some(b => b.id === current)) options.push([current, current + ' · not a configured board — choose another']);
  select.innerHTML = options.map(([value, label]) => '<option value="' + esc(value) + '">' + esc(label) + '</option>').join('');
  select.value = current || '';
}
function editStudent(id) {
  const s = id ? state.students.find(p => p.student_id === id) : {student_id:'',full_name:'',device_id:'',enrollment_status:'active',face_consent:0};
  const f = $('student-form');
  f.reset();
  fillDeviceSelect(f.elements.device_id, s.device_id || '', s.student_id);
  ['student_id','full_name','device_id','enrollment_status','student_code'].forEach(k => f.elements[k].value = s[k] || '');
  f.elements.face_consent.checked = Boolean(s.face_consent);
  $('student-title').textContent = id?'Edit student':'Add student';
  $('danger-zone').hidden = !id;
  $('delete-student').dataset.student = id || '';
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
  const saved=await api('/api/students'+(id?'/'+encodeURIComponent(id):''),id?'PUT':'POST',data);
  const photo=$('face-photo').files[0];
  let photoNote='';
  if(photo){
    if(!data.face_consent)throw new Error('Student saved, but a face photo needs recorded face consent.');
    const response=await fetch('/api/students/'+encodeURIComponent(saved.student_id)+'/face',{method:'POST',headers:{'X-Edulink-Client':'dashboard','Content-Type':photo.type},body:photo});
    const result=await response.json();
    if(!response.ok)throw new Error('Student saved, but the face photo was not: '+result.error);
    photoNote=result.restart_camera?' Face photo saved; stop and start the camera to use it.':' Face photo saved.';
  }
  $('student-dialog').close();
  await refresh();
  notify('Student saved. Learning history preserved.'+photoNote);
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
  if(b.dataset.liveAction)run(async()=>{await api('/api/sessions/'+state.classroom.session_id+'/'+b.dataset.liveAction,'POST',{});if(b.dataset.liveAction==='resume')openDisplay();await refresh();});
  if(b.dataset.ask)run(async()=>{await api('/api/classroom/ask','POST',{session_id:state.classroom.session_id});notify('Question selection queued.');});
  if(b.dataset.review)run(async()=>{const verdict=prompt('Verdict: correct, partial, incorrect, or unclear');if(!verdict)return;const reason=prompt('Reason for your correction');if(!reason)return;await api('/api/classroom/review','POST',{question_id:Number(b.dataset.review),verdict,reason});await refresh();});
  if(b.dataset.category)run(async()=>{const answer=prompt('Category: A (70–100%), B (35–69%), C (0–34%), or NONE');if(!answer)return;const category={A:'GREEN',B:'YELLOW',C:'RED',NONE:'UNCLASSIFIED'}[answer.trim().toUpperCase()];if(!category)throw new Error('Type A, B, C or NONE');const reason=prompt('Reason for the category correction');if(!reason)return;await api('/api/classroom/category','POST',{student_id:b.dataset.category,category,reason});await refresh();});
  if(b.dataset.record)run(()=>recordAudio(b,b.dataset.record));
  if (b.dataset.session) {
    selectedSession = state.sessions.find(s => s.session_id === b.dataset.session);
    renderSession();
    if (!$('class-dialog').open) $('class-dialog').showModal();
  }
  if (b.dataset.action) run(async () => {
    selectedSession = await api('/api/sessions/'+selectedSession.session_id+'/'+b.dataset.action,'POST',{});
    if(['begin','resume'].includes(b.dataset.action))openDisplay();
    await refresh(); renderSession();
  });
  if (b.dataset.attendanceCall) run(async () => {
    const r = await api('/api/classroom/attendance_call','POST',{session_id:b.dataset.attendanceCall});
    notify(r.sent ? 'Attendance call sent to '+r.sent+' device(s). Students have '+r.window+' seconds to press button 3.' : 'No connected device is linked to a student. Set each student’s Device ID in Student Management.');
    await refresh(); if ($('class-dialog').open) renderSession();
  });
  if (b.dataset.attend) run(async () => {
    await api('/api/sessions/'+selectedSession.session_id+'/attendance','POST',{student_id:b.dataset.attend,status:b.dataset.status});
    await refresh(); renderSession();
  });
});
// Desktop app: a dedicated EduLink window. Browser: the link opens a tab.
async function openDisplay(){
  try{if(window.pywebview&&window.pywebview.api&&window.pywebview.api.open_display){await window.pywebview.api.open_display();return true;}}catch(_){}
  return false;
}
$('open-display').onclick=event=>{if(window.pywebview&&window.pywebview.api){event.preventDefault();openDisplay();}};
$('start').onclick = () => state && startWorkflow();
$('enter-classroom').onclick=()=>run(async()=>{await api('/api/classroom/enter','POST',{});await refresh();});
$('retry-connection').onclick=()=>run(async()=>{await api('/api/classroom/connection_retry','POST',{});await refresh();});
$('connection-form').onsubmit=e=>run(async()=>{
  const devices={};
  for(const line of $('connection-mapping').value.split(/\r?\n/).filter(line=>line.trim())){
    const split=line.indexOf('=');
    if(split<1)throw new Error('Use one device ID and label per line: dev1=Student device 1');
    const id=line.slice(0,split).trim(),label=line.slice(split+1).trim();
    if(Object.prototype.hasOwnProperty.call(devices,id))throw new Error('Each device ID must be unique');
    Object.defineProperty(devices,id,{value:label,enumerable:true});
  }
  await api('/api/classroom/connection_setup','POST',{devices,port:Number($('connection-port').value)});await refresh();
},e);
$('new-class').onclick = () => { startWorkflow(); newClassForm(); };
$('add-student').onclick = () => state && editStudent();
$('delete-student').onclick = () => run(async () => {
  const s = state.students.find(p => p.student_id === $('delete-student').dataset.student);
  if (!s) return;
  const typed = prompt('Permanently delete '+s.full_name+' and ALL their records and face photos?\n\nThis cannot be undone. To keep history, cancel and set Enrollment to Inactive.\n\nType the full name exactly to confirm:');
  if (typed === null) return;
  const result = await api('/api/students/'+encodeURIComponent(s.student_id)+'/delete','POST',{confirm_name: typed});
  $('student-dialog').close();
  await refresh();
  notify(result.full_name+' was permanently deleted'+(result.face_photos_removed?' with '+result.face_photos_removed+' face photo(s)':'')+'.'+(result.restart_camera?' Stop and start the camera so it forgets this face.':''));
});

// ---------------------------------------------------------------- live enrollment
let enrollTimer=null;
const ENROLL_ACTIVE=['loading','running','cancelling'];
function renderEnrollment(){
  const job=state&&state.enrollment;
  if(!$('enroll-dialog').open||!job||$('enroll-progress').hidden)return;
  const active=ENROLL_ACTIVE.includes(job.phase);
  const steps=job.steps||[];
  const tone=job.phase==='saved'?'good':active?'wait':'bad';
  const title=job.phase==='saved'?'Enrolled':job.phase==='loading'?'Opening camera':job.phase==='running'?'Verifying':job.phase==='cancelling'?'Cancelling':job.phase==='cancelled'?'Cancelled':'Not verified';
  const message=active?(job.instruction||'Follow the instructions in the camera window.'):(job.phase==='saved'?job.instruction:(job.error||job.instruction||''));
  $('enroll-progress').innerHTML='<div class="enroll-card enroll-'+tone+'"><div class="section-heading"><div><span class="eyebrow">'+esc(job.name)+(job.student_code?' · '+esc(job.student_code):'')+'</span><h3>'+esc(title)+'</h3></div><span class="badge" data-tone-lock data-tone="'+tone+'">'+esc(job.phase==='saved'?'VERIFIED':job.phase.toUpperCase())+'</span></div>'+
    '<p class="enroll-instruction">'+esc(message||'')+'</p>'+
    (active&&job.hint?'<p class="enroll-hint">'+esc(job.hint)+'</p>':'')+
    (steps.length?'<ol class="enroll-steps">'+steps.map((st,i)=>'<li class="'+(st.done?'done':active&&i===(job.step||1)-1?'current':'')+'">'+esc(st.label)+'</li>').join('')+'</ol>':'')+
    (job.phase==='saved'&&job.restart_camera?'<p class="muted">Stop and start the classroom camera to recognise this student.</p>':'')+
    '<div class="actions">'+(active?'<button type="button" id="enroll-cancel">Cancel enrollment</button><span class="muted">The camera window is open on this computer.</span>':
      job.phase==='saved'?'<button type="button" class="primary" id="enroll-another">Enroll another student</button><button type="button" data-close="enroll-dialog">Done</button>':
      '<button type="button" class="primary" id="enroll-retry">Try again</button><button type="button" data-close="enroll-dialog">Close</button>')+'</div></div>';
  if($('enroll-cancel'))$('enroll-cancel').onclick=()=>run(async()=>{await api('/api/classroom/enroll_cancel','POST',{});await refresh();});
  if($('enroll-retry'))$('enroll-retry').onclick=()=>{$('enroll-progress').hidden=true;$('enroll-form').hidden=false;};
  if($('enroll-another'))$('enroll-another').onclick=()=>{$('enroll-form').reset();fillDeviceSelect($('enroll-form').elements.device_id,'',null);$('enroll-progress').hidden=true;$('enroll-form').hidden=false;};
  if(active&&!enrollTimer)enrollTimer=setInterval(()=>{if(!busy)refresh().catch(()=>{});},700);
  if(!active&&enrollTimer){clearInterval(enrollTimer);enrollTimer=null;}
}
$('enroll-student').onclick=()=>{
  if(!state)return;
  const job=state.enrollment;
  const active=Boolean(job&&ENROLL_ACTIVE.includes(job.phase));
  $('enroll-form').hidden=active;$('enroll-progress').hidden=!active;
  if(!active){$('enroll-form').reset();fillDeviceSelect($('enroll-form').elements.device_id,'',null);}
  $('enroll-dialog').showModal();renderEnrollment();
};
$('enroll-form').onsubmit=e=>run(async()=>{
  const f=e.target;
  const data={full_name:f.elements.full_name.value,student_code:f.elements.student_code.value,device_id:f.elements.device_id.value,face_consent:f.elements.face_consent.checked};
  await api('/api/classroom/enroll_start','POST',data);
  f.hidden=true;$('enroll-progress').hidden=false;
  await refresh();renderEnrollment();
},e);
$('enroll-dialog').addEventListener('close',()=>{if(enrollTimer&&!(state&&state.enrollment&&ENROLL_ACTIVE.includes(state.enrollment.phase))){clearInterval(enrollTimer);enrollTimer=null;}});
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

$('configure-camera').onclick=()=>{const config=state?.hardware?.camera_runtime||{};$('camera-python').value=config.python||'';$('camera-source').value=config.source_root||'';$('camera-dialog').showModal();};
$('camera-form').onsubmit=e=>run(async()=>{await api('/api/classroom/camera_setup','POST',{python:$('camera-python').value.trim(),source_root:$('camera-source').value.trim()});$('camera-dialog').close();notify('Camera runtime saved. Start camera when ready.');await refresh();},e);
