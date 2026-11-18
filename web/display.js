'use strict';
const el = id => document.getElementById(id);
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
let signature = '';
let pointsKey = '';
let diagramSource = null;
let wantedNode = '';
let renderSeq = 0;
let lastData = null;

if (window.mermaid) {
  // strict: AI-written diagram text is sanitised and cannot add links or scripts.
  window.mermaid.initialize({startOnLoad: false, securityLevel: 'strict', theme: 'base',
    flowchart: {htmlLabels: false}, class: {htmlLabels: false},
    themeVariables: {fontFamily: 'Segoe UI, system-ui, sans-serif', fontSize: '17px', primaryColor: '#eef0ff',
      primaryBorderColor: '#4f46e5', primaryTextColor: '#111733', lineColor: '#6366f1', secondaryColor: '#f5f3ff',
      tertiaryColor: '#ffffff', mainBkg: '#eef0ff', nodeBorder: '#4f46e5', clusterBkg: '#f8f9fd',
      actorBkg: '#eef0ff', actorBorder: '#4f46e5', noteBkgColor: '#fff4e0', noteBorderColor: '#f6d79c'}});
}

function renderDisplay(data) {
  const next = JSON.stringify(data);
  if (next === signature) return;
  signature = next;
  lastData = data;
  el('stage').dataset.mode = data.mode;
  el('subject').textContent = data.subject || 'CLASSROOM';
  el('topic').textContent = data.mode === 'idle' ? '' : data.topic;
  el('title').textContent = data.title;
  const question = data.mode === 'question';
  el('student').hidden = !question;
  el('student').textContent = question ? (data.student ? data.student + ', take your time.' : 'Take your time.') : '';
  const key = JSON.stringify(data.points || []);
  if (key !== pointsKey) {
    pointsKey = key;
    const list = el('points');
    list.replaceChildren();
    for (const point of data.points || []) {
      const item = document.createElement('li');
      const text = document.createElement('span');
      text.className = 'point-text';
      text.textContent = String(point).replace(/^\s*(?:\d{1,2}[.)]|[-•*])\s+/, '') || point;
      item.append(text);
      list.append(item);
    }
  }
  el('example-card').hidden = !data.example;
  el('example').textContent = data.example || '';
  el('eyebrow').textContent = question ? 'LET’S THINK TOGETHER' : data.mode === 'complete' ? 'TODAY’S IDEAS' : data.mode === 'idle' ? 'WELCOME TO YOUR NEXT DISCOVERY' : 'ONE IDEA AT A TIME';
  el('chapter-number').textContent = data.total ? 'CHAPTER ' + String(data.section).padStart(2,'0') : '';
  el('page').textContent = data.total ? String(data.section).padStart(2,'0') + ' / ' + String(data.total).padStart(2,'0') : '—';
  el('progress').style.width = (data.total ? 100 * data.section / data.total : 0) + '%';
  el('lesson-status').textContent = data.status === 'paused' ? 'LESSON PAUSED' : question ? 'YOUR TURN TO EXPLORE' : data.mode === 'complete' ? 'UNTIL NEXT TIME' : 'LEARN · QUESTION · DISCOVER';
  const note = el('note');
  note.hidden = Boolean((data.points && data.points.length) || data.example) && !question;
  note.textContent = data.mode === 'idle' ? 'Your lesson will appear when your teacher prepares the class.' : data.mode === 'preparing' ? 'Putting the ideas in order. Your lesson will appear here when it is ready.' : question ? 'Use your EduLink device to answer. Ask for help whenever you need it.' : 'Your teacher will guide you through this section.';
  renderDiagram(data.diagram || '', data.diagram_focus || '');
  applyFocus(data);
  updateLayout();
}

function updateLayout() {
  el('slide').classList.toggle('has-side', !el('diagram-card').hidden || !el('example-card').hidden);
  el('slide').classList.toggle('has-diagram', !el('diagram-card').hidden);
}

// ---------------------------------------------------------------- pointer + marker
function applyFocus(data) {
  const items = [...el('points').children];
  const focus = data.focus;
  const pointing = typeof focus === 'number';
  items.forEach((item, index) => {
    item.classList.toggle('focus', pointing && index === focus);
    item.classList.toggle('done', (pointing && index < focus) || focus === 'example');
    item.classList.toggle('upcoming', pointing && index > focus);
  });
  el('example-card').classList.toggle('focus', focus === 'example');
  movePointer(el('pointer'), pointing ? items[focus] : null, el('pointer').parentElement);
}

function movePointer(pointer, target, frame) {
  if (!target || !frame) { pointer.classList.remove('on'); return; }
  const box = frame.getBoundingClientRect();
  const rect = target.getBoundingClientRect();
  pointer.style.setProperty('--x', (rect.left - box.left) + 'px');
  pointer.style.setProperty('--y', (rect.top - box.top + Math.min(rect.height / 2, 28)) + 'px');
  pointer.classList.add('on');
}

// ---------------------------------------------------------------- diagram
async function renderDiagram(source, focusNode) {
  wantedNode = focusNode;
  if (source !== diagramSource) {
    diagramSource = source;
    const sequence = ++renderSeq;
    el('diagram').replaceChildren();
    el('diagram-card').hidden = true;
    el('diagram-pointer').classList.remove('on');
    if (source && window.mermaid) {
      try {
        if (!(await window.mermaid.parse(source, {suppressErrors: true}))) throw new Error('Diagram syntax not understood');
        const {svg} = await window.mermaid.render('edl-diagram-' + sequence, source);
        if (sequence !== renderSeq) return;
        el('diagram').innerHTML = svg;
        el('diagram-card').hidden = false;
        updateLayout();
        animateDiagram(el('diagram').querySelector('svg'));
      } catch (error) {
        // A diagram the AI got wrong is skipped; the slide still teaches.
        document.querySelectorAll('[id^="dedl-diagram-"],[id^="edl-diagram-"]').forEach(node => { if (!el('diagram').contains(node)) node.remove(); });
        el('diagram-card').hidden = true;
        updateLayout();
        console.warn('Diagram skipped:', error && error.message);
      }
    }
  }
  highlightNode(wantedNode);
}

function animateDiagram(svg) {
  if (!svg || reducedMotion) return;
  const shapes = [...svg.querySelectorAll('path, line, polyline, polygon, rect, circle, ellipse')];
  shapes.forEach((shape, index) => {
    let length = 0;
    try { length = shape.getTotalLength(); } catch (_) { length = 0; }
    if (!length || length > 8000) return;
    const delay = Math.min(index * 70, 2600);
    shape.style.strokeDasharray = length;
    shape.style.strokeDashoffset = length;
    shape.style.fillOpacity = '0';
    requestAnimationFrame(() => requestAnimationFrame(() => {
      shape.style.transition = `stroke-dashoffset 900ms ease ${delay}ms, fill-opacity 500ms ease ${delay + 600}ms`;
      shape.style.strokeDashoffset = '0';
      shape.style.fillOpacity = '';
    }));
    setTimeout(() => { shape.style.strokeDasharray = ''; shape.style.strokeDashoffset = ''; shape.style.transition = ''; }, delay + 1700);
  });
  svg.querySelectorAll('text, foreignObject').forEach((label, index) => {
    label.style.opacity = '0';
    requestAnimationFrame(() => requestAnimationFrame(() => {
      label.style.transition = `opacity 500ms ease ${500 + Math.min(index * 60, 2600)}ms`;
      label.style.opacity = '1';
    }));
  });
}

function findNode(svg, id) {
  const candidates = [...svg.querySelectorAll('g[id], [name]')];
  return candidates.find(node => node.id && node.id.split('-').includes(id)) ||
    candidates.find(node => node.getAttribute('name') === id) ||
    [...svg.querySelectorAll('g.node, g.classGroup, g.actor, g[class*="node"]')].find(node => node.textContent.trim().split(/\s+/)[0] === id) || null;
}

function highlightNode(id) {
  const svg = el('diagram').querySelector('svg');
  const pointer = el('diagram-pointer');
  if (!svg) { pointer.classList.remove('on'); return; }
  svg.querySelectorAll('.diagram-focus').forEach(node => node.classList.remove('diagram-focus'));
  let node = id ? findNode(svg, id) : null;
  if (node && node.tagName.toLowerCase() !== 'g') node = node.closest('g') || node;
  svg.classList.toggle('has-focus', Boolean(node));
  if (!node) { pointer.classList.remove('on'); return; }
  node.classList.add('diagram-focus');
  const card = el('diagram-card').getBoundingClientRect();
  const rect = node.getBoundingClientRect();
  pointer.style.setProperty('--x', (rect.left - card.left) + 'px');
  pointer.style.setProperty('--y', (rect.top - card.top + rect.height / 2) + 'px');
  pointer.classList.add('on');
}

window.addEventListener('resize', () => { if (lastData) { applyFocus(lastData); highlightNode(wantedNode); } });

async function poll() {
  try {
    const response = await fetch('/api/display', {cache:'no-store'});
    if (!response.ok) throw new Error('Display unavailable');
    renderDisplay(await response.json());
    el('connection').textContent = 'Connected';
    el('connection-dot').className = 'live';
    el('notice').hidden = true;
  } catch (_) {
    el('connection').textContent = 'Reconnecting';
    el('connection-dot').className = '';
    el('notice').textContent = 'Display disconnected. Waiting to reconnect; the screen may be out of date.';
    el('notice').hidden = false;
  } finally { window.setTimeout(poll, 400); }
}
el('fullscreen').addEventListener('click', async () => {
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.toggle_display_fullscreen) {
      await window.pywebview.api.toggle_display_fullscreen(); return;
    }
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch (_) {
    el('notice').textContent = 'Full screen is unavailable here. Open the display in your browser and press F11.';
    el('notice').hidden = false;
  }
});
poll();
