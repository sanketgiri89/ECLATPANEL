/* Eclatrecon Panel - single page frontend (no build step) */
'use strict';

// ------------------------------------------------------------------ helpers
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const ic = (n, cls = '') => `<svg class="i ${cls}"><use href="#i-${n}"/></svg>`;
// brand logos downloaded from Simple Icons (CC0) into /static/icons, recoloured via CSS mask
const BRAND = {nginx: ['nginx', '#009639'], mariadb: ['mariadb', '#c0765a'], phpmyadmin: ['phpmyadmin', '#f89c0e'], certbot: ['letsencrypt', '#ffa400'],
  redis: ['redis', '#ff4438'], nodejs: ['nodedotjs', '#5fa04e'], python: ['python', '#4b8bbe'], composer: ['composer', '#c08a5a'], docker: ['docker', '#2496ed'],
  postgresql: ['postgresql', '#6b8fe8'], go: ['go', '#00add8'], java: ['openjdk', '#ed8b00'], git: ['git', '#f05032'], netdata: ['netdata', '#00ab44'],
  roundcube: ['roundcube', '#37beff'], php: ['php', '#8f93d1'], wordpress: ['wordpress', '#3d9fd1'], mysql: ['mysql', '#4f8ac0'], ubuntu: ['ubuntu', '#e95420'], linux: ['linux', '#f2efe9']};
const GENERIC = {mailserver: ['mail', '#ff4d4d'], memcached: ['bolt', '#06b6d4'], adminer: ['db', '#f59e0b'], fail2ban: ['shield', '#ef4444'], clamav: ['shield', '#22c55e'],
  supervisor: ['activity', '#a78bfa'], pureftpd: ['upload', '#f2efe9'], varnish: ['bolt', '#8b5cf6']};
function logo(key, size) {
  if (/^php\d+$/.test(key)) key = 'php';
  const b = BRAND[key];
  if (b) return `<span class="lg" style="--u:url(/static/icons/${b[0]}.svg);--c:${b[1]}${size ? `;width:${size}px;height:${size}px` : ''}"></span>`;
  const g = GENERIC[key] || ['box', '#f2efe9'];
  return `<svg class="i" style="color:${g[1]}"><use href="#i-${g[0]}"/></svg>`;
}
const logoColor = (key) => (BRAND[/^php\d+$/.test(key) ? 'php' : key] || GENERIC[key] || [0, '#f2efe9'])[1];
const fmtBytes = (b) => { b = +b || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (b >= 1024 && i < 4) { b /= 1024; i++; } return (i ? b.toFixed(1) : b) + ' ' + u[i]; };
const fmtTime = (t) => t ? new Date(t * 1000).toLocaleString() : '';
const fmtDate = (t) => t ? new Date(t * 1000).toLocaleDateString(undefined, {day: '2-digit', month: 'short', year: 'numeric'}) : '';
const fmtUptime = (s) => { const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return `${d}d ${h}h ${m}m`; };
// empty(icon, text[, action]) - action: {label, icon, click: '<selector of a button in the same view>'} or {label, icon, href: '#page'}
const empty = (icon, text, act) => `<div class="empty"><span class="empty-ic">${ic(icon)}</span><div class="empty-t">${text}</div>${act ? (act.href
  ? `<a class="btn primary" href="${esc(act.href)}">${act.icon ? ic(act.icon) : ''}${esc(act.label)}</a>`
  : `<button class="btn primary" data-empty-click="${esc(act.click)}">${ic(act.icon || 'plus')}${esc(act.label)}</button>`) : ''}</div>`;
const reducedMotion = () => document.documentElement.dataset.motion === 'reduce' || matchMedia('(prefers-reduced-motion: reduce)').matches;
const isPhone = () => matchMedia('(max-width: 900px)').matches;
const isTouch = () => matchMedia('(pointer: coarse)').matches;
const pill = (on, a = 'Active', b = 'Stopped') => `<span class="tag ${on ? 'ok' : 'bad'}">${on ? a : b}</span>`;
let cleanups = [];
const onLeave = (fn) => cleanups.push(fn);

async function api(method, url, body, isForm) {
  const opt = {method, headers: {'X-Requested-With': 'EclatPanel'}};
  if (body !== undefined) {
    if (isForm) opt.body = body;
    else { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  }
  let r;
  try { r = await fetch(url, opt); } catch (e) { setOffline(!navigator.onLine); toast(navigator.onLine ? 'Network error: ' + e.message : 'You are offline. Check your connection and try again.', true); throw e; }
  if (r.status === 401) { location.href = '/'; throw new Error('logged out'); }
  const j = await r.json().catch(() => ({status: false, msg: `Server error (${r.status})`}));
  if (!j.status) { toast(j.msg, true); throw new Error(j.msg); }
  return j;
}
const GET = (u) => api('GET', u).then((j) => j.data);
const POST = (u, b = {}) => api('POST', u, b);

function toast(msg, bad) {
  const t = document.createElement('div'), ms = bad ? 7000 : 3200;
  t.className = 'toast' + (bad ? ' bad' : ''); t.setAttribute('role', bad ? 'alert' : 'status');
  t.innerHTML = `${ic(bad ? 'alert' : 'check')}<span></span><i class="tbar" style="animation-duration:${ms}ms"></i>`;
  t.querySelector('span').textContent = msg;
  $('#toasts').appendChild(t);
  let gone = false;
  const kill = () => { if (gone) return; gone = true; t.classList.add('out'); setTimeout(() => t.remove(), reducedMotion() ? 0 : 260); };
  t.onclick = kill;
  setTimeout(kill, ms);
}

// animated number ticker
function countUp(node, to, dur = 900) {
  if (!node) return;
  const from = +node.dataset.v || 0; node.dataset.v = to;
  if (from === to || reducedMotion()) { node.textContent = to; return; }
  const t0 = performance.now();
  const step = (t) => { const p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
    node.textContent = Math.round(from + (to - from) * e); if (p < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}

// small area sparkline
function spark(cv, data, color, max = 100) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  if (!w || data.length < 2) return;
  cv.width = w * dpr; cv.height = h * dpr;
  const g = cv.getContext('2d'); g.scale(dpr, dpr);
  const pts = data.map((v, i) => [i / (data.length - 1) * w, h - 3 - (Math.min(v, max) / max) * (h - 8)]);
  const grad = g.createLinearGradient(0, 0, 0, h); grad.addColorStop(0, color + '66'); grad.addColorStop(1, color + '00');
  g.beginPath(); g.moveTo(pts[0][0], h); pts.forEach(([x, y]) => g.lineTo(x, y)); g.lineTo(w, h); g.closePath(); g.fillStyle = grad; g.fill();
  g.beginPath(); pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.strokeStyle = color; g.lineWidth = 2; g.lineJoin = 'round'; g.stroke();
  const [lx, ly] = pts[pts.length - 1]; g.beginPath(); g.arc(lx - 2, ly, 3, 0, 7); g.fillStyle = color; g.fill();
}

function modal({title, body, wide, okText = 'Save', cancelText = 'Cancel', onOk, footer = true, danger}) {
  const bg = document.createElement('div');
  bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal ${wide ? 'wide' : ''}" role="dialog" aria-modal="true" tabindex="-1"><div class="modal-h"><b>${esc(title)}</b><button data-x aria-label="Close">&times;</button></div>
    <div class="modal-b">${body}</div>${footer ? `<div class="modal-f"><button class="btn" data-x>${esc(cancelText)}</button>${onOk ? `<button class="btn ${danger ? 'danger' : 'primary'}" data-ok>${esc(okText)}</button>` : ''}</div>` : ''}</div>`;
  let closed = false;
  const close = () => {
    if (closed) return; closed = true;
    if (reducedMotion() || !bg.isConnected) bg.remove();
    else { bg.classList.add('closing'); setTimeout(() => bg.remove(), 170); }
    m.onClose && m.onClose();
  };
  const m = {root: bg, close, onClose: null};
  $$('[data-x]', bg).forEach((b) => b.onclick = close);
  bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(); });
  bg.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !e.defaultPrevented) { e.stopPropagation(); close(); } });
  sheetDrag(bg, close);
  if (onOk) {
    const okBtn = $('[data-ok]', bg);
    const run = async () => {
      if (okBtn.disabled) return;
      formError(bg, '');
      if (!validateForm($('.modal-b', bg))) return;
      okBtn.disabled = true; okBtn.classList.add('busy');
      try { if ((await onOk(bg, m)) !== false) close(); } catch (e) { formError(bg, e && e.message); } finally { okBtn.disabled = false; okBtn.classList.remove('busy'); }
    };
    okBtn.onclick = run;
    $$('input', bg).forEach((i) => i.addEventListener('keydown', (e) => { if (e.key === 'Enter') run(); }));
  }
  $('#modal-root').appendChild(bg);
  const f = $('input:not([type=checkbox]),textarea,select', bg);
  if (f && !isTouch()) f.focus(); else $('.modal', bg).focus({preventScroll: true});   // phones: don't pop the keyboard over a fresh sheet
  return m;
}
const confirmBox = (msg, okText = 'Confirm') => new Promise((res) => {
  let done = false;
  const danger = /delete|remove|stop|reboot|clear|uninstall|disable|revoke|suspend|reset|drop|kill|terminate|destroy/i.test(okText);
  const m = modal({title: danger ? 'Are you sure?' : 'Please confirm', okText, danger,
    body: `<div class="confirm-b ${danger ? 'bad' : ''}"><span class="confirm-ic">${ic(danger ? 'alert' : 'info')}</span><div class="confirm-t">${msg}</div></div>`,
    onOk: () => { done = true; res(true); }});
  m.root.classList.add('is-confirm');
  m.onClose = () => { if (!done) res(false); };
});
const formData = (root) => { const o = {}; $$('[name]', root).forEach((i) => { o[i.name] = i.type === 'checkbox' ? i.checked : i.value; }); return o; };
const genPw = () => { const a = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'; return [...crypto.getRandomValues(new Uint8Array(16))].map((x) => a[x % a.length]).join(''); };
// copy(text): clipboard API on secure origins, textarea fallback on plain-http panels; flashes the element that was tapped
let _lastTap = null;
document.addEventListener('pointerdown', (e) => { _lastTap = e.target.closest?.('button, a, .copy, code, [data-copy]') || null; }, true);
const copy = (t) => {
  const src = _lastTap, ok = () => {
    toast('Copied to clipboard');
    if (src && src.isConnected) { src.classList.remove('copied'); void src.offsetWidth; src.classList.add('copied'); setTimeout(() => src.classList.remove('copied'), 1300); }
  };
  const fallback = () => {
    const ta = document.createElement('textarea'); ta.value = t; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;top:-1000px;opacity:0';
    document.body.appendChild(ta); ta.select(); let done = false;
    try { done = document.execCommand('copy'); } catch (e) { /* ignore */ }
    ta.parentNode.removeChild(ta);
    if (done) ok(); else toast('Copy failed - select the text and copy it manually', true);
  };
  return navigator.clipboard && window.isSecureContext ? navigator.clipboard.writeText(t).then(ok).catch(fallback) : Promise.resolve(fallback());
};
// inline form validation for modals: native constraints (required, pattern, type=email, min/max) shown under each field
function validateForm(root) {
  if (!root) return true;
  let first = null;
  $$('input, select, textarea', root).forEach((i) => {
    if (!i.willValidate || i.checkValidity()) return;
    fieldError(i, i.validationMessage || 'Please check this field'); first = first || i;
  });
  if (first) { first.focus(); first.scrollIntoView({block: 'center', behavior: reducedMotion() ? 'auto' : 'smooth'}); }
  return !first;
}
// fieldError(input, msg): show a message under one field (cleared as soon as the user edits it). Feature views may call it.
function fieldError(i, msg) {
  i.classList.add('is-invalid'); i.setAttribute('aria-invalid', 'true');
  const host = i.closest('label') || i.parentElement;
  let s = $(':scope > .field-err', host);
  if (!s) { s = document.createElement('small'); s.className = 'field-err'; host.appendChild(s); }
  s.textContent = msg;
  const clear = () => { i.classList.remove('is-invalid'); i.removeAttribute('aria-invalid'); if (s.parentNode) s.parentNode.removeChild(s); i.removeEventListener('input', clear); i.removeEventListener('change', clear); };
  i.addEventListener('input', clear); i.addEventListener('change', clear);
}
function formError(bg, msg) {
  const b = $('.modal-b', bg); if (!b) return;
  const old = $(':scope > .form-err', b); if (old) old.parentNode.removeChild(old);
  if (!msg) return;
  b.insertAdjacentHTML('afterbegin', `<div class="form-err" role="alert">${ic('alert')}<span></span></div>`);
  $('.form-err span', b).textContent = msg; b.scrollTop = 0;
  $$('#toasts .toast.bad').forEach((t) => { if (t.textContent.trim() === String(msg).trim()) t.click(); });   // shown inline instead
}
// bottom sheets (phones): drag the sheet header down to dismiss
function sheetDrag(bg, close) {
  const sheet = () => $('.modal', bg);
  let y0 = null, dy = 0;
  bg.addEventListener('touchstart', (e) => {
    if (!isPhone() || !e.target.closest('.modal-h') || e.target.closest('button')) return;
    y0 = e.touches[0].clientY; dy = 0; sheet().style.transition = 'none';
  }, {passive: true});
  bg.addEventListener('touchmove', (e) => { if (y0 === null) return; dy = Math.max(0, e.touches[0].clientY - y0); sheet().style.transform = `translateY(${dy}px)`; }, {passive: true});
  bg.addEventListener('touchend', () => {
    if (y0 === null) return; y0 = null; const s = sheet(); s.style.transition = '';
    if (dy > Math.min(140, s.offsetHeight * .3)) { s.style.transform = 'translateY(100%)'; close(); } else s.style.transform = '';
  });
}

function watchTask(tid, title, done) {
  const m = modal({title, wide: true, body: '<pre class="log">Starting…</pre>', cancelText: 'Close'});
  const pre = $('pre', m.root);
  let stop = false;
  m.onClose = () => { stop = true; };
  (async function poll() {
    if (stop) return;
    try {
      const t = await GET('/api/apps/tasks/' + tid);
      pre.textContent = t.log || '…';
      pre.scrollTop = pre.scrollHeight;
      if (t.status !== 'running') { toast(`${title}: ${t.status}`, t.status !== 'success'); done && done(t); return; }
    } catch (e) { return; }
    setTimeout(poll, 1500);
  })();
}

const gauge = (pct, label, sub) => {
  const r = 50, c = 2 * Math.PI * r, p = Math.min(100, Math.max(0, pct));
  const col = p > 90 ? '#ef4444' : p > 70 ? '#f59e0b' : 'url(#gg)';
  return `<div class="card"><div class="gauge"><svg width="118" height="118"><defs><linearGradient id="gg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ff9a8f"/><stop offset="1" stop-color="#c20000"/></linearGradient></defs>
    <circle cx="59" cy="59" r="${r}" fill="none" stroke="rgba(242, 239, 233,.12)" stroke-width="9"/>
    <circle cx="59" cy="59" r="${r}" fill="none" stroke="${col}" stroke-width="9" stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - p / 100)}" style="transition:stroke-dashoffset .6s"/></svg>
    <div class="v">${p.toFixed(0)}%</div></div><div class="gauge-l"><b>${esc(label)}</b><br>${esc(sub)}</div></div>`;
};
const barCls = (p) => p > 90 ? 'bar bad' : p > 70 ? 'bar warn' : 'bar';
const segBar = (p) => `<span class="seg"><span class="s ${p > 90 ? 'bad' : p > 70 ? 'warn' : ''}"><i style="width:${Math.min(100, p)}%"></i></span>${Math.round(p)}%</span>`;

function drawChart(cv, series, colors) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  if (!w) return;
  cv.width = w * dpr; cv.height = h * dpr;
  const g = cv.getContext('2d'); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
  const max = Math.max(1, ...series.flat());
  g.strokeStyle = 'rgba(242, 239, 233,.1)'; g.lineWidth = 1;
  for (let i = 1; i < 4; i++) { g.beginPath(); g.moveTo(0, h * i / 4); g.lineTo(w, h * i / 4); g.stroke(); }
  series.forEach((s, k) => {
    if (s.length < 2) return;
    const pts = s.map((v, i) => [i / 59 * w, h - (v / max) * (h - 14) - 2]);
    const grad = g.createLinearGradient(0, 0, 0, h); grad.addColorStop(0, colors[k] + '55'); grad.addColorStop(1, colors[k] + '00');
    g.beginPath(); pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y));
    g.lineTo(pts[pts.length - 1][0], h); g.lineTo(pts[0][0], h); g.closePath(); g.fillStyle = grad; g.fill();
    g.strokeStyle = colors[k]; g.lineWidth = 2; g.beginPath(); pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.stroke();
  });
  g.fillStyle = '#8d8a84'; g.font = '11px Inter, system-ui'; g.fillText(fmtBytes(max) + '/s', 4, 12);
}

// ------------------------------------------------------------------ create-new menu
const reload = () => route();
const CREATE = [
  ['globe', 'Website', () => addSite(reload)], ['db', 'Database', () => addDb(reload)], ['mail', 'Mailbox', () => addMailbox(reload)],
  ['upload', 'FTP account', () => addFtp(reload)], ['clock', 'Cron job', () => cronEdit(null, reload)], ['box', 'Install app', () => { location.hash = 'apps'; }],
];
function createMenu() {
  const list = CREATE.filter((x) => isAdmin() || x[1] !== 'Install app');
  return `<div class="dd" id="cnew"><button class="btn primary" id="cnew-btn">Create new<span class="chip">${ic('arrow')}</span></button>
    <div class="dd-menu">${list.map(([i, l]) => `<button data-cn="${CREATE.findIndex((x) => x[1] === l)}">${ic(i)}${l}</button>`).join('')}</div></div>`;
}
function bindCreate(root) {
  const dd = $('#cnew', root); if (!dd) return;
  $('#cnew-btn', dd).onclick = (e) => { e.stopPropagation(); dd.classList.toggle('open'); };
  $$('[data-cn]', dd).forEach((b) => b.onclick = () => { dd.classList.remove('open'); CREATE[b.dataset.cn][2](); });
}
document.addEventListener('click', () => $$('.dd.open').forEach((d) => d.classList.remove('open')));

// ------------------------------------------------------------------ views
const views = {};
// ---- extension API used by /static/views/*.js feature files
const SITE_TABS = [];
const EC = {
  // EC.page({key, crumb, heading, sub, icon, section: 'Hosting'|'Business'|'Software'|'System', admin, after, view: async (el) => {}})
  page(p) {
    views[p.key] = p.view;
    PAGES[p.key] = [p.crumb, p.heading, p.sub];
    NAV_ICON[p.key] = p.icon;
    if (p.admin) ADMIN_PAGES.add(p.key);
    const a = document.createElement('a');
    a.href = '#' + p.key; a.dataset.v = p.key; a.dataset.label = p.crumb;
    if (p.admin) a.setAttribute('data-admin', '');
    a.innerHTML = `${ic(p.icon)}${esc(p.crumb)}`;
    const nav = $('#nav'), after = p.after && $(`#nav a[data-v="${p.after}"]`);
    if (after) { after.after(a); return; }
    const secs = $$('.nav-sec', nav), i = secs.findIndex((s) => s.textContent.trim() === (p.section || 'Hosting'));
    let at = i >= 0 ? secs[i] : null;
    if (at) { let n = at.nextElementSibling; while (n && n.tagName === 'A') { at = n; n = n.nextElementSibling; } at.after(a); } else nav.appendChild(a);
  },
  // EC.siteTab({key, label, render: async (c, site, refresh) => {}})  - adds a tab to Websites > Manage
  siteTab(t) { SITE_TABS.push(t); },
  // EC.icon('name', '<path d="..."/>')  - adds an icon to the sprite (24x24 viewBox, stroke style)
  icon(name, inner) {
    if (document.getElementById('i-' + name)) return;
    const sym = document.createElementNS('http://www.w3.org/2000/svg', 'symbol');
    sym.id = 'i-' + name; sym.setAttribute('viewBox', '0 0 24 24'); sym.innerHTML = inner;
    $('#sprite').appendChild(sym);
  },
  // EC.create(icon, label, fn) - adds an entry to the "Create new" menu
  create(icon, label, fn) { CREATE.push([icon, label, fn]); },
};
window.EC = EC;

views.dashboard = async (el) => {
  if (!isAdmin()) return customerDash(el);
  const hr = new Date().getHours(), greet = hr < 12 ? 'Good morning' : hr < 17 ? 'Good afternoon' : 'Good evening';
  const QA = [['globe', 'Add website', () => addSite(reload)], ['db', 'New database', () => addDb(reload)], ['mail', 'New mailbox', () => addMailbox(reload)],
    ['upload', 'FTP account', () => addFtp(reload)], ['box', 'App Store', () => { location.hash = 'apps'; }], ['term', 'Terminal', () => { location.hash = 'terminal'; }]];
  el.innerHTML = `<div class="hero"><div style="position:relative;z-index:1"><span class="live">Live · updating every 3s</span>
      <h2>${greet}, <em>${esc(ME.username)}.</em></h2><p id="hero-sub">Loading server status…</p>
      <div class="qa-row">${QA.map(([i, l], k) => `<button class="qa" data-qa="${k}"><span class="qi">${ic(i)}</span>${l}</button>`).join('')}</div></div>
      <div class="health" title="Server health score"><svg width="112" height="112" viewBox="0 0 112 112"><defs><linearGradient id="hg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#86efac"/><stop offset="1" stop-color="#22c55e"/></linearGradient></defs>
        <circle cx="56" cy="56" r="48" fill="none" stroke="rgba(255,255,255,.1)" stroke-width="9"/>
        <circle id="h-ring" cx="56" cy="56" r="48" fill="none" stroke="url(#hg)" stroke-width="9" stroke-linecap="round" stroke-dasharray="301.6" stroke-dashoffset="301.6" style="transition:stroke-dashoffset 1s, stroke .5s"/></svg>
        <div class="hv"><div><b class="num-anim" id="h-val">0</b><small>Health</small></div></div></div></div>
    <div class="grid g4">
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('cpu')}</span>CPU<span class="sp"></span><span class="tag blue" id="c-cores"></span></div>
        <div class="big"><span class="num-anim" id="c-cpu">0</span><small>%</small></div><div class="trend" id="c-load"></div><canvas class="spark" id="sp-cpu"></canvas></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('activity')}</span>Memory<span class="sp"></span><span class="tag violet" id="c-memt"></span></div>
        <div class="big"><span class="num-anim" id="c-mem">0</span><small>%</small></div><div class="trend" id="c-memu"></div><canvas class="spark" id="sp-mem"></canvas></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('bolt')}</span>Running<span class="sp"></span><a class="btn sm" href="#sites">View</a></div>
        <div class="big"><span class="num-anim" id="c-run">0</span><small>sites</small></div><div class="trend" id="c-ssl"></div><span class="badge-ico g">${ic('play')}</span></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('pause')}</span>Stopped<span class="sp"></span><a class="btn sm" href="#sites">View</a></div>
        <div class="big"><span class="num-anim" id="c-stop">0</span><small>sites</small></div><div class="trend" id="c-svc"></div><span class="badge-ico r">${ic('stop')}</span></div>
    </div>
    <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('globe')}Active Websites<span class="sp"></span><button class="btn sm" id="dn-add">${ic('plus')}Add site</button></h3><div id="act"></div></div>
    <div class="grid g2"><div class="card"><h3>${ic('activity')}Network<span class="sp"></span><span class="muted" id="netv" style="font-size:12px;font-weight:500"></span></h3><canvas class="chart" id="netc"></canvas></div>
      <div class="card"><h3>${ic('hdd')}Disk I/O<span class="sp"></span><span class="muted" id="iov" style="font-size:12px;font-weight:500"></span></h3><canvas class="chart" id="ioc"></canvas></div></div>
    <div class="grid g3"><div class="card lift"><h3>${ic('box')}Resources</h3><div class="mini" id="res" style="margin-top:0"></div></div>
      <div class="card lift"><h3>${ic('cpu')}System</h3><div class="kv" id="sys"></div></div>
      <div class="card lift"><h3>${ic('hdd')}Storage</h3><div id="disks"></div></div></div>
    <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('list')}Top processes<span class="sp"></span><button class="btn sm" id="procs">${ic('refresh')}Refresh</button></h3><div id="ptbl"></div></div>`;
  $('#dn-add', el).onclick = () => addSite(reload);
  $$('[data-qa]', el).forEach((b) => b.onclick = () => QA[b.dataset.qa][2]());
  let last = null; const net = [[], []], io = [[], []], cpuH = [], memH = [];
  const push = (a, v, n = 60) => { a.push(v); if (a.length > n) a.shift(); };
  async function tick() {
    const s = await GET('/api/dashboard/stats').catch(() => null); if (!s) return;
    const c = s.counts;
    $('#res', el).innerHTML = `<span>Websites</span><span>${c.sites}</span><span>Databases</span><span>${c.databases}</span><span>Mailboxes</span><span>${c.mailboxes}</span>
      <span>FTP accounts</span><span>${c.ftp}</span><span>SSL secured</span><span>${c.ssl}</span><span>Cron jobs</span><span>${c.cron}</span><span>Firewall rules</span><span>${c.firewall}</span>`;
    countUp($('#c-run', el), c.running); countUp($('#c-stop', el), c.stopped);
    $('#c-ssl', el).textContent = `${c.ssl} of ${c.sites} secured with SSL`;
    const root = s.disks.find((d) => d.mount === '/') || s.disks[0] || {percent: 0, used: 0, total: 0, mount: '/'};
    countUp($('#c-cpu', el), Math.round(s.cpu.percent), 600); countUp($('#c-mem', el), Math.round(s.mem.percent), 600);
    $('#c-cores', el).textContent = `${s.cpu.cores} cores`; $('#c-memt', el).textContent = fmtBytes(s.mem.total);
    $('#c-load', el).textContent = `Load ${s.cpu.load.map((x) => x.toFixed(2)).join(' · ')}`;
    $('#c-memu', el).textContent = `${fmtBytes(s.mem.used)} used`;
    push(cpuH, s.cpu.percent, 40); push(memH, s.mem.percent, 40);
    spark($('#sp-cpu', el), cpuH, '#ff4d4d'); spark($('#sp-mem', el), memH, '#a78bfa');
    const load = Math.min(100, s.cpu.load[0] / s.cpu.cores * 100);
    const health = Math.max(0, Math.round(100 - Math.max(0, s.cpu.percent - 50) * .6 - Math.max(0, s.mem.percent - 60) * .7 - Math.max(0, root.percent - 70) * 1.2 - Math.max(0, load - 70) * .4));
    countUp($('#h-val', el), health);
    const ring = $('#h-ring', el); ring.style.strokeDashoffset = 301.6 * (1 - health / 100);
    ring.style.stroke = health > 75 ? 'url(#hg)' : health > 50 ? '#f59e0b' : '#ef4444';
    $('#hero-sub', el).textContent = `${s.hostname} · ${s.os} · up ${fmtUptime(s.uptime)} — ${health > 75 ? 'everything is running smoothly' : health > 50 ? 'resources are getting busy' : 'server is under heavy load'}.`;
    $('#sys', el).innerHTML = `<span>Hostname</span><span>${esc(s.hostname)}</span><span>Operating system</span><span>${esc(s.os)}</span>
      <span>Kernel</span><span>${esc(s.kernel)}</span><span>Processor</span><span>${esc(s.cpu.model)} × ${s.cpu.cores}</span>
      <span>Uptime</span><span>${fmtUptime(s.uptime)}</span><span>Swap</span><span>${fmtBytes(s.swap.used)} / ${fmtBytes(s.swap.total)}</span>`;
    $('#disks', el).innerHTML = s.disks.map((d) => `<div style="font-size:13px"><b>${esc(d.mount)}</b> <span class="muted">${fmtBytes(d.used)} / ${fmtBytes(d.total)} (${d.percent}%)</span>
      <div class="${barCls(d.percent)}"><div style="width:${d.percent}%"></div></div></div>`).join('');
    if (last) {
      const dt = s.time - last.time || 1;
      const up = (s.net.sent - last.net.sent) / dt, dn = (s.net.recv - last.net.recv) / dt;
      const rd = (s.io.read - last.io.read) / dt, wr = (s.io.write - last.io.write) / dt;
      push(net[0], up); push(net[1], dn); push(io[0], rd); push(io[1], wr);
      $('#netv', el).innerHTML = `<span style="color:#a78bfa;display:inline-flex;align-items:center;gap:3px">${ic('up')} ${fmtBytes(up)}/s</span> &nbsp; <span style="color:#ff4d4d;display:inline-flex;align-items:center;gap:3px">${ic('down')} ${fmtBytes(dn)}/s</span>`;
      $('#iov', el).innerHTML = `<span style="color:#22c55e">R ${fmtBytes(rd)}/s</span> &nbsp; <span style="color:#f59e0b">W ${fmtBytes(wr)}/s</span>`;
      drawChart($('#netc', el), net, ['#a78bfa', '#ff4d4d']); drawChart($('#ioc', el), io, ['#22c55e', '#f59e0b']);
    }
    last = s;
  }
  async function sites() {
    const rows = await GET('/api/sites/');
    $('#act', el).innerHTML = rows.length ? `<table><tr><th>No</th><th>Website</th><th>Type</th><th>SSL</th><th>Created</th><th>Status</th></tr>${rows.slice(0, 8).map((s, i) => `<tr>
      <td class="num">${String(i + 1).padStart(2, '0')}</td>
      <td><div class="name-cell"><span class="ni">${s.type === 'php' ? logo('php') : s.type === 'proxy' ? logo('nodejs') : ic('globe')}</span><div><b>${esc(s.domain)}</b>${s.aliases ? `<br><small class="muted">${esc(s.aliases)}</small>` : ''}</div></div></td>
      <td>${s.type === 'php' ? `<span class="tag blue">PHP ${esc(s.php)}</span>` : s.type === 'proxy' ? `<span class="tag violet">Proxy :${s.proxy_port}</span>` : '<span class="tag">Static</span>'}</td>
      <td>${s.ssl ? `<span class="tag ok">${ic('lock')}Secured</span>` : '<span class="tag warn">No SSL</span>'}</td>
      <td class="num">${fmtDate(s.created)}</td><td>${pill(s.enabled, 'Active', 'Paused')}</td></tr>`).join('')}</table>` : empty('globe', 'No websites yet. Add your first site to get started.', {label: 'Add website', click: '#dn-add'});
  }
  async function procs() {
    const p = await GET('/api/dashboard/processes');
    const maxMem = Math.max(1, ...p.map((x) => x.mem));
    $('#ptbl', el).innerHTML = `<table><tr><th>PID</th><th>Name</th><th>CPU</th><th>Memory</th></tr>${p.slice(0, 8).map((x) =>
      `<tr><td class="num">${x.pid}</td><td>${esc(x.name)}</td><td>${segBar(x.cpu)}</td><td>${fmtBytes(x.mem)}</td></tr>`).join('')}</table>`;
  }
  $('#procs', el).onclick = procs;
  GET('/api/services/').then((s) => { const a = s.filter((x) => x.state === 'active').length; $('#c-svc', el).textContent = `${a} of ${s.length} services running`; }).catch(() => {});
  await tick(); sites(); procs();
  const t = setInterval(tick, 3000); onLeave(() => clearInterval(t));
};

// ---------------------------------------------------------------- websites
views.sites = async (el) => {
  el.innerHTML = `<div class="toolbar"><button class="btn primary" id="add">${ic('plus')}Add website</button><span class="sp"></span>
    <input id="q" placeholder="Search domain…" style="max-width:260px"></div><div class="card tbl-wrap" id="tbl"></div>`;
  let rows = [];
  const render = () => {
    const q = $('#q', el).value.toLowerCase();
    const list = rows.filter((r) => r.domain.includes(q) || r.aliases.includes(q));
    $('#tbl', el).innerHTML = list.length ? `<table><tr><th>Website</th><th>Status</th><th>Type</th><th>SSL</th><th>Root</th><th>Actions</th></tr>${list.map((s) => `<tr>
      <td><div class="name-cell"><span class="ni">${s.type === 'php' ? logo('php') : s.type === 'proxy' ? logo('nodejs') : ic('globe')}</span><div>
        <a href="http${s.ssl ? 's' : ''}://${esc(s.domain)}" target="_blank" rel="noopener"><b>${esc(s.domain)}</b></a>${s.aliases ? `<br><small class="muted">${esc(s.aliases)}</small>` : ''}${s.note ? `<br><small class="muted">${esc(s.note)}</small>` : ''}${isAdmin() && s.owner ? `<br><span class="tag" style="margin-top:4px">${ic('user')}${esc(s.owner)}</span>` : ''}</div></div></td>
      <td><button class="link" data-toggle="${s.id}" title="Click to ${s.enabled ? 'stop' : 'start'}">${pill(s.enabled, 'Active', 'Stopped')}</button></td>
      <td>${s.type === 'php' ? `<span class="tag blue">PHP ${esc(s.php)}</span>` : s.type === 'proxy' ? `<span class="tag violet">Proxy :${s.proxy_port}</span>` : '<span class="tag">Static</span>'}</td>
      <td>${s.ssl ? `<span class="tag ok" title="${esc(s.ssl_expiry)}">${ic('lock')}${s.ssl_type === 'custom' ? 'Custom' : "Let's Encrypt"}</span>` : `<button class="link" data-ssl="${s.id}"><span class="tag warn">Enable SSL</span></button>`}</td>
      <td><a href="#files" data-root="${esc(s.root_v)}" class="muted">${esc(s.root)}</a></td>
      <td class="acts"><button class="link" data-set="${s.id}">Manage</button><button class="link" data-wp="${s.id}">WordPress</button><button class="link red" data-del="${s.id}">Delete</button></td></tr>`).join('')}</table>`
      : empty('globe', 'No websites yet. Create your first one in under a minute.', {label: 'Add website', click: '#add'});
  };
  const load = async () => { rows = await GET('/api/sites/'); render(); };
  $('#q', el).oninput = render;
  $('#add', el).onclick = () => addSite(load);
  el.onclick = async (e) => {
    const b = e.target.closest('[data-toggle],[data-set],[data-del],[data-wp],[data-ssl],[data-root]'); if (!b) return;
    const d = b.dataset, s = rows.find((r) => r.id == (d.toggle || d.set || d.del || d.wp || d.ssl));
    if (d.root) { sessionStorage.setItem('fm_path', d.root); return; }
    if (d.toggle) { await POST(`/api/sites/${s.id}/toggle`); load(); }
    if (d.set) siteSettings(s, load);
    if (d.ssl) siteSettings(s, load, 'ssl');
    if (d.del) delSite(s, load);
    if (d.wp && await confirmBox(`Install WordPress into <b>${esc(s.domain)}</b>? Existing files with the same names will be replaced and a new database will be created.`, 'Install')) {
      const j = await POST(`/api/sites/${s.id}/wordpress`);
      watchTask(j.data.task, 'Install WordPress', () => {
        modal({title: 'WordPress database', body: `<p>Use these if the WordPress setup asks:</p><div class="kv"><span>Database</span><span>${esc(j.data.db)}</span><span>User</span><span>${esc(j.data.db)}</span><span>Password</span><span><code>${esc(j.data.db_password)}</code></span><span>Host</span><span>localhost</span></div>`, cancelText: 'Close'});
        load();
      });
    }
  };
  load();
};

async function addSite(done) {
  const php = await GET('/api/sites/php');
  const m = modal({title: 'Add website', okText: 'Create website', body: `
    <label>Domain<input name="domain" placeholder="example.com"></label>
    <label>Extra domains / aliases (one per line, optional)<textarea name="aliases" rows="2" placeholder="shop.example.com"></textarea></label>
    <div class="row2"><label>Type<select name="type"><option value="php">PHP website</option><option value="static">Static HTML</option><option value="proxy">Node.js / Python app (reverse proxy)</option></select></label>
    <label data-f="php">PHP version<select name="php">${php.slice().reverse().map((v) => `<option>${v}</option>`).join('') || '<option value="">None installed</option>'}</select></label>
    <label data-f="proxy" hidden>App port<input name="proxy_port" type="number" placeholder="3000"></label></div>
    ${await ownerField()}
    <label>Note<input name="note" placeholder="optional"></label>
    <label class="chk"><input type="checkbox" name="www" checked> Add www. alias automatically</label>
    <label class="chk"><input type="checkbox" name="create_db"> Also create a MySQL database</label>`,
  onOk: async (r) => {
    const f = formData(r);
    if (f.www && f.domain && !f.domain.trim().startsWith('www.')) f.aliases = `www.${f.domain.trim()}\n${f.aliases}`;
    const j = await POST('/api/sites/', f);
    toast(j.msg);
    if (j.data.db) modal({title: 'Database created', body: `<div class="kv"><span>Database</span><span>${esc(j.data.db.name)}</span><span>User</span><span>${esc(j.data.db.username)}</span><span>Password</span><span><code>${esc(j.data.db.password)}</code></span></div>`, cancelText: 'Close'});
    done();
  }});
  const sel = $('[name=type]', m.root);
  sel.onchange = () => { $('[data-f=php]', m.root).hidden = sel.value !== 'php'; $('[data-f=proxy]', m.root).hidden = sel.value !== 'proxy'; };
}

function delSite(s, done) {
  modal({title: 'Delete website', okText: 'Delete', danger: true, body: `<p>Delete <b>${esc(s.domain)}</b>?</p>
    <label class="chk"><input type="checkbox" name="remove_files"> Also delete the website files in ${esc(s.root)}</label>`,
  onOk: async (r) => { const j = await POST(`/api/sites/${s.id}/delete`, formData(r)); toast(j.msg); done(); }});
}

async function siteSettings(s, done, startTab = 'domain') {
  const php = await GET('/api/sites/php');
  const m = modal({title: `Manage ${s.domain}`, wide: true, footer: false, body: `
    <div class="tabs">${[['domain', 'Domains'], ['run', 'Runtime'], ['ssl', 'SSL'], ...SITE_TABS.map((t) => [t.key, t.label]), ['git', 'Git deploy'], ['conf', 'Nginx config'], ['logs', 'Logs'], ['backup', 'Backups']]
      .map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div><div id="tabc"></div>`});
  const c = $('#tabc', m.root);
  const tabs = {
    domain() {
      c.innerHTML = `<label>Aliases (one per line)<textarea name="aliases" rows="5">${esc(s.aliases.split(' ').join('\n'))}</textarea></label>
        <label>Note<input name="note" value="${esc(s.note)}"></label><button class="btn primary" id="sv">Save</button>`;
      $('#sv', c).onclick = async () => { await POST(`/api/sites/${s.id}/update`, formData(c)); toast('Saved'); refresh(); };
    },
    run() {
      c.innerHTML = `<div class="row2"><label>Type<select name="type">${[['php', 'PHP'], ['static', 'Static'], ['proxy', 'Reverse proxy']].map(([t, l]) => `<option value="${t}" ${t === s.type ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label>PHP version<select name="php">${php.map((v) => `<option ${v === s.php ? 'selected' : ''}>${v}</option>`).join('')}</select></label></div>
        <label>Proxy app port (for reverse proxy)<input name="proxy_port" type="number" value="${s.proxy_port || ''}"></label>
        <button class="btn primary" id="sv">Save</button>`;
      $('#sv', c).onclick = async () => { await POST(`/api/sites/${s.id}/update`, formData(c)); toast('Saved'); refresh(); };
    },
    ssl() {
      c.innerHTML = s.ssl ? `<div class="hero-note">${ic('lock')}<div><b>SSL is active</b> — ${esc(s.ssl_type === 'custom' ? 'custom certificate' : "Let's Encrypt, renews automatically")} ${s.ssl_expiry ? '· expires ' + esc(s.ssl_expiry) : ''}</div></div>
        <label class="chk"><input type="checkbox" name="force_https" ${s.force_https ? 'checked' : ''}> Force HTTPS (redirect HTTP to HTTPS)</label>
        <button class="btn primary" id="fh">Save</button> <button class="btn danger" id="off">Disable SSL</button>`
        : `<div class="pills" style="margin-bottom:16px"><button class="on" data-k="le">Let's Encrypt (free)</button><button data-k="cu">Custom certificate</button></div>
        <div data-p="le"><div class="hero-note">${ic('info')}<div>The domain and all aliases must point (DNS A record) to this server, and port 80 must be open.</div></div>
        <label class="chk"><input type="checkbox" id="fh1" checked> Force HTTPS</label><button class="btn primary" id="le">${ic('lock')}Get free certificate</button></div>
        <div data-p="cu" hidden><label>Certificate (PEM, full chain)<textarea name="cert" class="code" style="min-height:120px"></textarea></label>
        <label>Private key (PEM)<textarea name="key" class="code" style="min-height:120px"></textarea></label><button class="btn primary" id="cu">Save certificate</button></div>`;
      if (s.ssl) {
        $('#fh', c).onclick = async () => { await POST(`/api/sites/${s.id}/update`, {force_https: $('[name=force_https]', c).checked}); toast('Saved'); refresh(); };
        $('#off', c).onclick = async () => { if (await confirmBox('Disable SSL for this site?', 'Disable')) { await POST(`/api/sites/${s.id}/ssl/remove`); refresh(); } };
      } else {
        $$('[data-k]', c).forEach((b) => b.onclick = () => { $$('[data-k]', c).forEach((x) => x.classList.toggle('on', x === b)); $('[data-p=le]', c).hidden = b.dataset.k !== 'le'; $('[data-p=cu]', c).hidden = b.dataset.k !== 'cu'; });
        $('#le', c).onclick = async (e) => { const b = e.currentTarget; b.disabled = true; b.lastChild.textContent = 'Requesting…';
          try { await POST(`/api/sites/${s.id}/ssl`, {type: 'letsencrypt', force_https: $('#fh1', c).checked}); toast('SSL enabled'); refresh(); } catch (x) { b.disabled = false; b.lastChild.textContent = 'Get free certificate'; } };
        $('#cu', c).onclick = async () => { await POST(`/api/sites/${s.id}/ssl`, {type: 'custom', cert: $('[name=cert]', c).value, key: $('[name=key]', c).value}); toast('SSL enabled'); refresh(); };
      }
    },
    async git() {
      const g = await GET(`/api/sites/${s.id}/git`);
      const hook = g.token ? `${location.origin}/hook/git/${s.id}/${g.token}` : '';
      c.innerHTML = `${g.installed ? '' : `<div class="hero-note">${ic('info')}<div>Install <b>Git</b> from the App Store first.</div></div>`}
        <div class="row2"><label>Repository URL<input name="repo" value="${esc(g.repo || '')}" placeholder="https://github.com/you/site.git"></label>
        <label>Branch<input name="branch" value="${esc(g.branch || 'main')}"></label></div>
        <label>Build command after deploy (optional, runs in the site folder)<input name="after" value="${esc(g.after || '')}" placeholder="composer install --no-dev  or  npm ci && npm run build"></label>
        <div class="toolbar"><button class="btn primary" id="dep">${ic('branch')}Save & deploy now</button><button class="btn" id="sv">Save only</button></div>
        ${hook ? `<div class="hero-note">${ic('bolt')}<div><b>Auto-deploy on push:</b> add this URL as a webhook (POST) in GitHub / GitLab.<br><code class="copy" id="hk" style="word-break:break-all">${esc(hook)}</code></div></div>` : ''}
        <p class="muted" style="font-size:12.5px;margin-bottom:0">Private repo? Use an https URL with a personal access token, or add the server's SSH key as a deploy key.</p>`;
      const save = async (deploy) => { const j = await POST(`/api/sites/${s.id}/git`, {...formData(c), deploy}); toast(j.msg); if (j.data.task) watchTask(j.data.task, 'Git deploy'); tabs.git(); };
      $('#dep', c).onclick = () => save(true); $('#sv', c).onclick = () => save(false);
      if ($('#hk', c)) $('#hk', c).onclick = () => copy(hook);
    },
    async conf() {
      const txt = await GET(`/api/sites/${s.id}/conf`);
      c.innerHTML = `<p class="muted" style="margin-top:0">Tested with <code>nginx -t</code> and reverted if invalid. Changing site settings regenerates this file.</p>
        <textarea class="code" id="cf" spellcheck="false" ${isAdmin() ? '' : 'readonly'}>${esc(txt)}</textarea>${isAdmin() ? '<p><button class="btn primary" id="sv">Save & reload Nginx</button></p>' : '<p class="muted">Read-only. Contact support for custom server rules.</p>'}`;
      if ($('#sv', c)) $('#sv', c).onclick = async () => { const j = await POST(`/api/sites/${s.id}/conf`, {content: $('#cf', c).value}); toast(j.msg); };
    },
    async logs() {
      c.innerHTML = `<div class="pills" style="margin-bottom:12px"><button class="on" data-l="access">Access log</button><button data-l="error">Error log</button></div><pre class="log" id="lg">Loading…</pre>`;
      const show = async (t) => { $$('[data-l]', c).forEach((x) => x.classList.toggle('on', x.dataset.l === t)); $('#lg', c).textContent = (await GET(`/api/sites/${s.id}/logs?type=${t}`)) || '(empty)'; };
      $$('[data-l]', c).forEach((b) => b.onclick = () => show(b.dataset.l)); show('access');
    },
    async backup() {
      const list = await GET(`/api/sites/${s.id}/backups`);
      c.innerHTML = `<div class="toolbar"><button class="btn primary" id="bk">Back up now</button></div>${list.length ? `<table><tr><th>File</th><th>Size</th><th>Time</th><th></th></tr>${list.map((b) =>
        `<tr><td>${esc(b.file)}</td><td>${fmtBytes(b.size)}</td><td>${fmtTime(b.time)}</td><td class="acts"><a href="/api/sites/backup/download?file=${encodeURIComponent(b.file)}">Download</a><button class="link red" data-f="${esc(b.file)}">Delete</button></td></tr>`).join('')}</table>` : empty('hdd', 'No backups yet')}`;
      $('#bk', c).onclick = async (e) => { e.target.disabled = true; await POST(`/api/sites/${s.id}/backup`).catch(() => {}); tabs.backup(); };
      $$('[data-f]', c).forEach((b) => b.onclick = async () => { if (await confirmBox('Delete this backup?', 'Delete')) { await POST('/api/sites/backup/delete', {file: b.dataset.f}); tabs.backup(); } });
    },
  };
  SITE_TABS.forEach((t) => { tabs[t.key] = () => t.render(c, s, refresh); });
  let cur = startTab;
  const show = (k) => { cur = k; $$('[data-tab]', m.root).forEach((b) => b.classList.toggle('on', b.dataset.tab === k)); tabs[k](); };
  const refresh = async () => { s = (await GET('/api/sites/')).find((x) => x.id === s.id) || s; done(); show(cur); };
  $$('[data-tab]', m.root).forEach((b) => b.onclick = () => show(b.dataset.tab));
  show(startTab);
}

// ---------------------------------------------------------------- databases
async function addDb(done) {
  const own = await ownerField();
  modal({title: 'Add database', okText: 'Create database', body: `
    <label>Database name<input name="name" placeholder="mydb"></label>
    <div class="row2"><label>Username<input name="username" placeholder="same as database"></label><label>Password<input name="password" value="${genPw()}"></label></div>
    ${own}
    <label>Access permission<select name="host"><option value="localhost">Local server only (localhost)</option><option value="%">Everyone (%)</option></select></label>
    <label>Note<input name="note"></label>`,
  onOk: async (r) => { const j = await POST('/api/databases/', formData(r)); toast(j.msg); done(); }});
}
views.databases = async (el) => {
  el.innerHTML = `<div class="toolbar"><button class="btn primary" id="add">${ic('plus')}Add database</button><button class="btn" id="pma">${ic('db')}phpMyAdmin</button><span class="sp"></span><span class="muted" id="st"></span></div><div class="card tbl-wrap" id="tbl"></div>`;
  let rows = [];
  const st = await GET('/api/databases/status');
  if (!st.installed) $('#st', el).innerHTML = 'MariaDB is not installed — <a href="#apps">install it from the App Store</a>';
  $('#pma', el).onclick = () => st.pma ? window.open(`http://${location.hostname}:888/`, '_blank', 'noopener') : toast('Install phpMyAdmin from the App Store first', true);
  const load = async () => {
    rows = await GET('/api/databases/');
    $('#tbl', el).innerHTML = rows.length ? `<table><tr><th>Database</th><th>Username</th><th>Password</th><th>Access</th><th>Size</th><th>Actions</th></tr>${rows.map((d) => `<tr>
      <td><div class="name-cell"><span class="ni">${ic('db')}</span><div><b>${esc(d.name)}</b>${d.note ? `<br><small class="muted">${esc(d.note)}</small>` : ''}</div></div></td><td>${esc(d.username)}</td>
      <td><button class="link" data-show="${d.id}">••••••••</button></td><td><span class="tag">${esc(d.host)}</span></td><td>${fmtBytes(d.size)}</td>
      <td class="acts"><button class="link" data-bk="${d.id}">Backup / Import</button><button class="link" data-pw="${d.id}">Password</button><button class="link red" data-del="${d.id}">Delete</button></td></tr>`).join('')}</table>`
      : empty('db', 'No databases yet', {label: 'Add database', click: '#add'});
  };
  $('#add', el).onclick = () => addDb(load);
  el.onclick = async (e) => {
    const b = e.target.closest('[data-show],[data-pw],[data-del],[data-bk]'); if (!b) return;
    const d = rows.find((r) => r.id == (b.dataset.show || b.dataset.pw || b.dataset.del || b.dataset.bk));
    if (b.dataset.show) { b.textContent = d.password; copy(d.password); }
    if (b.dataset.pw) modal({title: `Change password: ${d.username}`, body: `<label>New password<input name="password" value="${genPw()}"></label>`,
      onOk: async (r) => { const j = await POST(`/api/databases/${d.id}/password`, formData(r)); toast(j.msg); load(); }});
    if (b.dataset.del && await confirmBox(`Delete database <b>${esc(d.name)}</b> and all its data? This cannot be undone.`, 'Delete')) { await POST(`/api/databases/${d.id}/delete`); toast('Deleted'); load(); }
    if (b.dataset.bk) dbBackups(d);
  };
  load();
};

async function dbBackups(d) {
  const m = modal({title: `Backups: ${d.name}`, wide: true, cancelText: 'Close', body: '<div id="bc"></div>'});
  const c = $('#bc', m.root);
  const load = async () => {
    const list = await GET(`/api/databases/${d.id}/backups`);
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="bk">Back up now</button><label class="btn" style="margin:0">${ic('upload')}Import .sql / .sql.gz<input type="file" id="up" accept=".sql,.gz" hidden></label></div>
      ${list.length ? `<table><tr><th>File</th><th>Size</th><th>Time</th><th></th></tr>${list.map((b) => `<tr><td>${esc(b.file)}</td><td>${fmtBytes(b.size)}</td><td>${fmtTime(b.time)}</td>
      <td class="acts"><a href="/api/databases/backup/download?file=${encodeURIComponent(b.file)}">Download</a><button class="link" data-r="${esc(b.file)}">Restore</button><button class="link red" data-f="${esc(b.file)}">Delete</button></td></tr>`).join('')}</table>` : empty('hdd', 'No backups yet')}`;
    $('#bk', c).onclick = async () => { await POST(`/api/databases/${d.id}/backup`); load(); };
    $('#up', c).onchange = async (e) => { const fd = new FormData(); fd.append('file', e.target.files[0]); const j = await api('POST', `/api/databases/${d.id}/import`, fd, true); toast(j.msg); };
    $$('[data-r]', c).forEach((b) => b.onclick = async () => { if (await confirmBox(`Restore <b>${esc(b.dataset.r)}</b> into ${esc(d.name)}? Existing tables may be overwritten.`, 'Restore')) { const j = await POST(`/api/databases/${d.id}/import`, {file: b.dataset.r}); toast(j.msg); } });
    $$('[data-f]', c).forEach((b) => b.onclick = async () => { if (await confirmBox('Delete this backup?', 'Delete')) { await POST('/api/databases/backup/delete', {file: b.dataset.f}); load(); } });
  };
  load();
}

// ---------------------------------------------------------------- email
async function addMailbox(done, domain) {
  const domains = await GET('/api/mail/domains');
  if (!domains.length) { toast('Add a mail domain first (Email > Domains)', true); location.hash = 'mail'; return; }
  modal({title: 'Create mailbox', okText: 'Create mailbox', body: `
    <label>Email address<div style="display:flex;gap:8px;align-items:center;margin-top:6px"><input name="local" placeholder="info" style="flex:1">
      <span class="muted">@</span><select name="domain" style="flex:1">${domains.map((d) => `<option ${d.domain === domain ? 'selected' : ''}>${esc(d.domain)}</option>`).join('')}</select></div></label>
    <div class="row2"><label>Password<input name="password" value="${genPw()}"></label><label>Quota (MB)<input name="quota_mb" type="number" value="2048"></label></div>
    <p class="muted" style="margin:0">Save the password now — it is stored only as a secure hash.</p>`,
  onOk: async (r) => { const f = formData(r); const j = await POST('/api/mail/mailboxes', f); toast(`${j.data.email} created`); done(); }});
}
views.mail = async (el) => {
  const st = await GET('/api/mail/status');
  el.innerHTML = `${st.installed ? '' : `<div class="hero-note">${ic('info')}<div><b>Mail server is not installed.</b> Install <b>Mail Server</b> (and <b>Roundcube Webmail</b>) from the <a href="#apps">App Store</a> to host email.</div></div>`}
    <div class="grid g4">
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('globe')}</span>Mail domains</div><div class="big">${st.counts.domains}</div></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('inbox')}</span>Mailboxes</div><div class="big">${st.counts.mailboxes}</div></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('forward')}</span>Forwarders</div><div class="big">${st.counts.forwards}</div></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('mail')}</span>Webmail</div><div style="margin-top:16px">${st.webmail
        ? `<a class="btn primary" href="#mailpro">${ic('mail')}Open webmail</a>` : '<a class="btn" href="#apps">Install Roundcube</a>'}</div></div>
    </div>
    <div class="card" style="margin-top:18px"><div class="tabs" id="mt"><button data-t="boxes" class="on">Mailboxes</button><button data-t="domains">Domains & DNS</button><button data-t="fwd">Forwarders</button><button data-t="cfg">Settings & clients</button></div><div id="mc"></div></div>`;
  const c = $('#mc', el);
  const tabs = {
    async boxes() {
      const rows = await GET('/api/mail/mailboxes');
      c.innerHTML = `<div class="toolbar"><button class="btn primary" id="ab">${ic('plus')}Create mailbox</button></div><div class="tbl-wrap">${rows.length ? `<table><tr><th>Email</th><th>Usage</th><th>Quota</th><th>Status</th><th>Created</th><th>Actions</th></tr>${rows.map((b) => {
        const pct = b.quota_mb ? b.used / (b.quota_mb * 1048576) * 100 : 0;
        return `<tr><td><div class="name-cell"><span class="ni">${ic('inbox')}</span><b>${esc(b.email)}</b></div></td><td>${segBar(pct)} <small class="muted">${fmtBytes(b.used)}</small></td>
        <td>${b.quota_mb >= 1024 ? (b.quota_mb / 1024).toFixed(1) + ' GB' : b.quota_mb + ' MB'}</td><td><button class="link" data-en="${b.id}" data-v="${b.enabled}">${pill(b.enabled, 'Active', 'Disabled')}</button></td><td class="num">${fmtDate(b.created)}</td>
        <td class="acts"><button class="link" data-pw="${b.id}">Password</button><button class="link" data-q="${b.id}" data-qv="${b.quota_mb}">Quota</button><button class="link red" data-del="${b.id}" data-e="${esc(b.email)}">Delete</button></td></tr>`; }).join('')}</table>` : empty('inbox', 'No mailboxes yet')}</div>`;
      $('#ab', c).onclick = () => addMailbox(() => tabs.boxes());
      c.onclick = async (e) => {
        const b = e.target.closest('[data-en],[data-pw],[data-q],[data-del]'); if (!b) return;
        const d = b.dataset;
        if (d.en) { await POST(`/api/mail/mailboxes/${d.en}/update`, {enabled: d.v !== '1'}); tabs.boxes(); }
        if (d.pw) modal({title: 'Change mailbox password', body: `<label>New password<input name="password" value="${genPw()}"></label>`, onOk: async (r) => { await POST(`/api/mail/mailboxes/${d.pw}/update`, formData(r)); toast('Password changed'); }});
        if (d.q) modal({title: 'Change quota', body: `<label>Quota (MB)<input name="quota_mb" type="number" value="${d.qv}"></label>`, onOk: async (r) => { await POST(`/api/mail/mailboxes/${d.q}/update`, formData(r)); tabs.boxes(); }});
        if (d.del) modal({title: 'Delete mailbox', okText: 'Delete', danger: true, body: `<p>Delete <b>${esc(d.e)}</b>?</p><label class="chk"><input type="checkbox" name="remove_mail"> Also delete all stored emails</label>`,
          onOk: async (r) => { await POST(`/api/mail/mailboxes/${d.del}/delete`, formData(r)); tabs.boxes(); }});
      };
    },
    async domains() {
      const rows = await GET('/api/mail/domains');
      c.innerHTML = `<div class="toolbar"><input id="nd" placeholder="example.com" style="max-width:280px"><button class="btn primary" id="ad">${ic('plus')}Add mail domain</button></div><div class="tbl-wrap">${rows.length ? `<table><tr><th>Domain</th><th>Mailboxes</th><th>DKIM</th><th>Added</th><th>Actions</th></tr>${rows.map((d) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('globe')}</span><b>${esc(d.domain)}</b></div></td><td>${d.mailboxes}</td><td>${d.dkim ? '<span class="tag ok">Signed</span>' : '<span class="tag warn">Off</span>'}</td><td class="num">${fmtDate(d.created)}</td>
        <td class="acts"><button class="link" data-dns="${d.id}" data-d="${esc(d.domain)}">DNS records</button><button class="link" data-nb="${esc(d.domain)}">Add mailbox</button><button class="link red" data-del="${d.id}" data-d="${esc(d.domain)}">Delete</button></td></tr>`).join('')}</table>` : empty('globe', 'Add a domain to start receiving email')}</div>`;
      $('#ad', c).onclick = async () => { await POST('/api/mail/domains', {domain: $('#nd', c).value}); toast('Mail domain added'); tabs.domains(); };
      c.onclick = async (e) => {
        const b = e.target.closest('[data-dns],[data-nb],[data-del]'); if (!b) return;
        if (b.dataset.nb) addMailbox(() => tabs.domains(), b.dataset.nb);
        if (b.dataset.del) modal({title: 'Delete mail domain', okText: 'Delete', danger: true, body: `<p>Delete <b>${esc(b.dataset.d)}</b> with all its mailboxes and forwarders?</p><label class="chk"><input type="checkbox" name="remove_mail"> Also delete all stored emails</label>`,
          onOk: async (r) => { await POST(`/api/mail/domains/${b.dataset.del}/delete`, formData(r)); tabs.domains(); }});
        if (b.dataset.dns) {
          const r = await GET(`/api/mail/domains/${b.dataset.dns}/dns`);
          const mm = modal({title: `DNS records for ${b.dataset.d}`, wide: true, cancelText: 'Close', body: `<p class="muted" style="margin-top:0">Add these at your domain's DNS provider. Click a value to copy it.</p>
            ${r.records.map((x) => `<div class="dns-row"><span class="tag blue">${x.type}</span><span><b>${esc(x.name)}</b> <span class="muted">— ${esc(x.note)}${x.priority ? ' · priority ' + x.priority : ''}</span></span><span></span><span class="v copy" data-c="${esc(x.value)}">${esc(x.value)}</span></div>`).join('')}
            <div class="hero-note">${ic('info')}<div>${esc(r.ptr)}. Also ask them to unblock outgoing port 25 if it is blocked.</div></div>`});
          $$('[data-c]', mm.root).forEach((x) => x.onclick = () => copy(x.dataset.c));
        }
      };
    },
    async fwd() {
      const rows = await GET('/api/mail/forwards');
      c.innerHTML = `<div class="toolbar"><input id="fs" placeholder="sales@example.com or @example.com (catch-all)" style="max-width:300px"><span class="muted">${ic('right')}</span><input id="fd" placeholder="someone@gmail.com" style="max-width:260px"><button class="btn primary" id="af">${ic('plus')}Add forwarder</button></div>
        <div class="tbl-wrap">${rows.length ? `<table><tr><th>From</th><th>Forward to</th><th>Added</th><th></th></tr>${rows.map((f) => `<tr><td><b>${esc(f.source)}</b></td><td>${esc(f.dest)}</td><td class="num">${fmtDate(f.created)}</td><td><button class="link red" data-del="${f.id}">Delete</button></td></tr>`).join('')}</table>` : empty('forward', 'No forwarders')}</div>`;
      $('#af', c).onclick = async () => { await POST('/api/mail/forwards', {source: $('#fs', c).value, dest: $('#fd', c).value}); toast('Forwarder added'); tabs.fwd(); };
      c.onclick = async (e) => { const b = e.target.closest('[data-del]'); if (b && await confirmBox('Delete this forwarder?', 'Delete')) { await POST(`/api/mail/forwards/${b.dataset.del}/delete`); tabs.fwd(); } };
    },
    async cfg() {
      const sites = (await GET('/api/sites/')).filter((s) => s.ssl);
      c.innerHTML = `<div class="grid g2">${st.admin ? `<div><h3>${ic('gear')}Server settings</h3>
        <label>Mail hostname (should match the PTR record)<input name="hostname" value="${esc(st.hostname)}" placeholder="mail.example.com"></label>
        <label>Use SSL certificate from website<select name="site_id"><option value="">Keep current certificate</option>${sites.map((s) => `<option value="${s.id}">${esc(s.domain)}</option>`).join('')}</select></label>
        <button class="btn primary" id="sv">Save</button></div>` : ''}
        <div><h3>${ic('info')}Email client settings</h3><div class="kv">
          <span>Username</span><span>Full email address</span><span>IMAP</span><span>${esc(st.hostname)} · 993 (SSL)</span><span>POP3</span><span>${esc(st.hostname)} · 995 (SSL)</span>
          <span>SMTP</span><span>${esc(st.hostname)} · 465 (SSL) or 587 (STARTTLS)</span><span>Webmail</span><span>https://your-domain/webmail/ (turn on in Email pro)</span><span>Server IP</span><span>${esc(st.ip)}</span></div></div></div>`;
      if ($('#sv', c)) $('#sv', c).onclick = async () => { const f = formData(c); if (!f.site_id) delete f.site_id; const j = await POST('/api/mail/settings', f); toast(j.msg); };
    },
  };
  $$('#mt button', el).forEach((b) => b.onclick = () => { $$('#mt button', el).forEach((x) => x.classList.toggle('on', x === b)); c.onclick = null; tabs[b.dataset.t](); });
  tabs.boxes();
};

// ---------------------------------------------------------------- ftp
async function addFtp(done) {
  const sites = await GET('/api/sites/');
  modal({title: 'Create FTP account', okText: 'Create account', body: `
    <label>Username<input name="username" placeholder="shop_ftp"></label>
    <label>Password<input name="password" value="${genPw()}"></label>
    ${await ownerField()}
    <label>Folder (the user is locked inside it)<select name="home">${sites.map((s) => `<option value="${esc(s.root)}">${esc(s.root)}</option>`).join('')}<option value="">${isAdmin() ? 'Entire web root' : 'My whole account folder'}</option></select></label>
    <label>Note<input name="note"></label>`,
  onOk: async (r) => { const j = await POST('/api/ftp/', formData(r)); toast(j.msg); done(); }});
}
views.ftp = async (el) => {
  el.innerHTML = `<div id="fn"></div><div class="toolbar"><button class="btn primary" id="add">${ic('plus')}Create FTP account</button><span class="sp"></span><span class="muted">Host: <code>${esc(location.hostname)}</code> · Port 21 · FTPS supported</span></div><div class="card tbl-wrap" id="tbl"></div>`;
  const load = async () => {
    const d = await GET('/api/ftp/');
    $('#fn', el).innerHTML = d.installed ? '' : `<div class="hero-note">${ic('info')}<div>Install <b>Pure-FTPd</b> from the <a href="#apps">App Store</a> to enable FTP accounts.</div></div>`;
    $('#tbl', el).innerHTML = d.users.length ? `<table><tr><th>Username</th><th>Folder</th><th>Note</th><th>Created</th><th>Actions</th></tr>${d.users.map((u) => `<tr>
      <td><div class="name-cell"><span class="ni">${ic('user')}</span><b>${esc(u.username)}</b></div></td><td class="muted">${esc(u.home)}</td><td>${esc(u.note)}</td><td class="num">${fmtDate(u.created)}</td>
      <td class="acts"><button class="link" data-pw="${u.id}">Password</button><button class="link red" data-del="${u.id}" data-u="${esc(u.username)}">Delete</button></td></tr>`).join('')}</table>` : empty('upload', 'No FTP accounts yet', {label: 'Create FTP account', click: '#add'});
  };
  $('#add', el).onclick = () => addFtp(load);
  el.onclick = async (e) => {
    const b = e.target.closest('[data-pw],[data-del]'); if (!b) return;
    if (b.dataset.pw) modal({title: 'Change FTP password', body: `<label>New password<input name="password" value="${genPw()}"></label>`, onOk: async (r) => { const j = await POST(`/api/ftp/${b.dataset.pw}/password`, formData(r)); toast(j.msg); }});
    if (b.dataset.del && await confirmBox(`Delete FTP account <b>${esc(b.dataset.u)}</b>? Files are kept.`, 'Delete')) { await POST(`/api/ftp/${b.dataset.del}/delete`); load(); }
  };
  load();
};

// ---------------------------------------------------------------- backups
views.backups = async (el) => {
  const load = async () => {
    const d = await GET('/api/backups/'), c = d.conf;
    el.innerHTML = `<div class="grid g3">
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('archive')}</span>Backups stored</div><div class="big">${d.items.length}<small>files</small></div><div class="trend">${fmtBytes(d.total)} in ${esc(d.dir)}</div></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('cal')}</span>Schedule</div><div class="big" style="font-size:24px">${c.enabled ? `${c.freq === 'weekly' ? 'Weekly' : 'Daily'} ${esc(c.time)}` : 'Off'}</div><div class="trend">${c.enabled ? `Keeps the last ${c.keep} of each` : 'Turn on automatic backups below'}</div>
        <span class="badge-ico ${c.enabled ? 'g' : 'o'}">${ic(c.enabled ? 'check' : 'alert')}</span></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('clock')}</span>Last backup</div><div class="big" style="font-size:24px">${d.items[0] ? relTime(d.items[0].time) : 'Never'}</div><div class="trend">${d.items[0] ? esc(d.items[0].file) : 'Run your first backup now'}</div></div></div>
      ${d.admin ? `<div class="card" id="sched"><h3>${ic('cal')}Automatic backups<span class="sp"></span><button class="btn" id="run">${ic('archive')}Back up everything now</button></h3>
        <div class="row3"><label>Frequency<select name="freq"><option value="daily" ${c.freq === 'daily' ? 'selected' : ''}>Every day</option><option value="weekly" ${c.freq === 'weekly' ? 'selected' : ''}>Every week (Sunday)</option></select></label>
        <label>Time (server time, 24h)<input name="time" value="${esc(c.time)}" placeholder="03:00"></label><label>Copies to keep of each item<input name="keep" type="number" min="1" value="${c.keep}"></label></div>
        <div class="toolbar"><label class="chk" style="margin:0"><input type="checkbox" name="enabled" ${c.enabled ? 'checked' : ''}> Enable automatic backups</label>
        <label class="chk" style="margin:0"><input type="checkbox" name="sites" ${c.sites ? 'checked' : ''}> Websites</label>
        <label class="chk" style="margin:0"><input type="checkbox" name="dbs" ${c.dbs ? 'checked' : ''}> Databases</label><span class="sp"></span><button class="btn primary" id="sv">Save schedule</button></div></div>` : ''}
      <div class="card tbl-wrap">${d.items.length ? `<table><tr><th>Item</th><th>Type</th><th>Size</th><th>Created</th><th>Actions</th></tr>${d.items.map((b) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic(b.type === 'site' ? 'globe' : 'db')}</span><div><b>${esc(b.name)}</b><br><small class="muted">${esc(b.file)}</small></div></div></td>
        <td><span class="tag ${b.type === 'site' ? 'blue' : 'violet'}">${b.type === 'site' ? 'Website' : 'Database'}</span></td><td>${fmtBytes(b.size)}</td><td class="num">${fmtTime(b.time)}</td>
        <td class="acts"><a class="link" href="/api/${b.type === 'site' ? 'sites' : 'databases'}/backup/download?file=${encodeURIComponent(b.file)}">Download</a>
        <button class="link" data-rs="${esc(b.file)}" data-t="${b.type}" data-n="${esc(b.name)}">Restore</button><button class="link red" data-del="${esc(b.file)}" data-t="${b.type}">Delete</button></td></tr>`).join('')}</table>` : empty('archive', 'No backups yet')}</div>`;
    if (!d.admin) return;
    $('#sv', el).onclick = async () => { const j = await POST('/api/backups/settings', formData($('#sched', el))); toast(j.msg); load(); };
    $('#run', el).onclick = async () => { const j = await POST('/api/backups/run'); watchTask(j.data.task, 'Backing up everything', load); };
  };
  el.onclick = async (e) => {
    const b = e.target.closest('[data-rs],[data-del]'); if (!b) return;
    if (b.dataset.rs && await confirmBox(`Restore <b>${esc(b.dataset.n)}</b> from this backup? Current ${b.dataset.t === 'site' ? 'files' : 'tables'} will be overwritten.`, 'Restore')) {
      const j = await POST('/api/backups/restore', {type: b.dataset.t, file: b.dataset.rs}); toast(j.msg); }
    if (b.dataset.del && await confirmBox('Delete this backup file?', 'Delete')) { await POST('/api/backups/delete', {type: b.dataset.t, file: b.dataset.del}); load(); }
  };
  load();
};

// ---------------------------------------------------------------- php manager
views.php = async (el) => {
  el.innerHTML = `<div class="phpv" id="pv"></div><div class="card" style="margin-top:18px" id="pd"></div>`;
  let sel = null;
  const load = async () => {
    const d = await GET('/api/php/');
    const inst = d.versions.filter((v) => v.installed);
    if (!sel || !inst.find((v) => v.version === sel)) sel = inst[0]?.version || null;
    $('#pv', el).innerHTML = d.versions.map((v) => `<div class="pv ${v.version === sel ? 'on' : ''}">
      <div class="row"><span class="tag ${v.installed ? (v.state === 'active' ? 'ok' : 'bad') : ''}">${v.installed ? (v.state === 'active' ? 'Running' : esc(v.state || 'stopped')) : 'Not installed'}</span>${d.default_cli === v.version ? '<span class="tag blue">CLI default</span>' : ''}</div>
      <div class="ver">${logo('php', 34)}${v.version}</div>
      <div class="row"><span>${v.installed ? `${v.sites} site${v.sites === 1 ? '' : 's'}` : '&nbsp;'}</span>
      ${v.installed ? `<button class="btn sm" data-sel="${v.version}">Manage</button>` : `<button class="btn sm primary" data-inst="${v.version}">Install</button>`}</div></div>`).join('');
    detail(d);
  };
  async function detail(d) {
    const pd = $('#pd', el);
    if (!sel) { pd.innerHTML = empty('code', 'No PHP installed yet. Click Install on a version above.'); return; }
    pd.innerHTML = `<h3>${ic('code')}PHP ${sel}<span class="sp"></span>${d.default_cli !== sel ? `<button class="btn sm" id="mkdef">Make CLI default</button>` : ''}
      <button class="btn sm" id="rst">${ic('refresh')}Restart FPM</button></h3>
      <div class="tabs"><button data-t="ext" class="on">Extensions</button><button data-t="ini">php.ini settings</button><button data-t="pool">FPM pool</button></div><div id="pc"></div>`;
    const c = $('#pc', pd);
    const tabs = {
      async ext() {
        const x = await GET(`/api/php/${sel}/extensions`);
        c.innerHTML = `<div class="ext-grid">${x.extensions.map((e) => `<div class="ext"><span>${e.installed ? '<span class="dot ok"></span>' : '<span class="dot"></span>'}${esc(e.name)}</span>
          ${e.installed ? `<button class="link red" data-un="${e.name}">Remove</button>` : `<button class="link" data-in="${e.name}">Install</button>`}</div>`).join('')}</div>
          <p class="muted" style="font-size:12px;margin-bottom:0">Loaded modules: ${esc(x.loaded.join(', '))}</p>`;
        $$('[data-in],[data-un]', c).forEach((b) => b.onclick = async () => {
          const name = b.dataset.in || b.dataset.un, act = b.dataset.in ? 'install' : 'uninstall';
          const j = await POST(`/api/php/${sel}/extensions/${name}/${act}`); watchTask(j.data.task, `${act} php${sel}-${name}`, () => tabs.ext());
        });
      },
      async ini() {
        const x = await GET('/api/services/php/' + sel);
        c.innerHTML = `<div class="row2">${x.keys.map((k) => `<label>${k}<input name="${k}" value="${esc(x.values[k] || '')}" placeholder="(default)"></label>`).join('')}</div><button class="btn primary" id="sv">Save & restart</button>`;
        $('#sv', c).onclick = async () => { const vals = Object.fromEntries(Object.entries(formData(c)).filter(([, v]) => v !== '')); const j = await POST('/api/services/php/' + sel, {values: vals}); toast(j.msg); };
      },
      async pool() {
        const x = await GET(`/api/php/${sel}/pool`);
        c.innerHTML = `<div class="row3">${x.keys.map((k) => `<label>${k}${k === 'pm' ? `<select name="pm">${['dynamic', 'static', 'ondemand'].map((o) => `<option ${x.values.pm === o ? 'selected' : ''}>${o}</option>`).join('')}</select>` : `<input name="${k}" value="${esc(x.values[k] || '')}">`}</label>`).join('')}</div>
          <p class="muted" style="margin-top:0">Rule of thumb: max_children ≈ free RAM (MB) ÷ 60.</p><button class="btn primary" id="sv">Save & restart</button>`;
        $('#sv', c).onclick = async () => { const vals = Object.fromEntries(Object.entries(formData(c)).filter(([, v]) => v !== '')); const j = await POST(`/api/php/${sel}/pool`, {values: vals}); toast(j.msg); };
      },
    };
    $$('.tabs button', pd).forEach((b) => b.onclick = () => { $$('.tabs button', pd).forEach((x) => x.classList.toggle('on', x === b)); tabs[b.dataset.t](); });
    if ($('#mkdef', pd)) $('#mkdef', pd).onclick = async () => { const j = await POST('/api/php/default', {version: sel}); toast(j.msg); load(); };
    $('#rst', pd).onclick = async () => { const j = await POST(`/api/services/php${sel}-fpm/restart`); toast(j.msg); };
    tabs.ext();
  }
  $('#pv', el).onclick = async (e) => {
    const b = e.target.closest('[data-sel],[data-inst]'); if (!b) return;
    if (b.dataset.sel) { sel = b.dataset.sel; load(); }
    if (b.dataset.inst && await confirmBox(`Install PHP ${b.dataset.inst} with common extensions?`, 'Install')) {
      const j = await POST(`/api/apps/php${b.dataset.inst.replace('.', '')}/install`); watchTask(j.data.task, `Install PHP ${b.dataset.inst}`, load);
    }
  };
  load();
};

// ---------------------------------------------------------------- files
views.files = async (el) => {
  let path = sessionStorage.getItem('fm_path') || '/';
  let clip = null;
  el.innerHTML = `<div class="toolbar"><button class="btn" id="up1">${ic('up')}Up</button><div class="crumbs" id="cr"></div><button class="btn" id="rf">${ic('refresh')}Refresh</button></div>
    <div class="toolbar"><button class="btn primary" id="nf">${ic('plus')}New file</button><button class="btn" id="nd">${ic('folder')}New folder</button>
    <label class="btn" style="margin:0">${ic('upload')}Upload<input type="file" id="upl" multiple hidden></label>
    <button class="btn" id="cp">Copy</button><button class="btn" id="mv">Cut</button><button class="btn" id="ps" disabled>Paste</button>
    <button class="btn" id="zip">Compress</button><button class="btn danger" id="dl">${ic('trash')}Delete</button><span class="sp"></span><span class="muted" id="disk"></span></div>
    <div class="card tbl-wrap" id="tbl"></div>`;
  const join = (n) => (path === '/' ? '' : path) + '/' + n;
  const selected = () => $$('input[data-sel]:checked', el).map((i) => join(i.dataset.sel));
  async function load(p = path) {
    const d = await GET('/api/files/list?path=' + encodeURIComponent(p));
    path = d.path; sessionStorage.setItem('fm_path', path);
    const parts = path.split('/').filter(Boolean);
    $('#cr', el).innerHTML = `<a href="#" data-go="/">/</a>` + parts.map((x, i) => `<a href="#" data-go="/${parts.slice(0, i + 1).map(encodeURIComponent).join('/')}">${esc(x)}</a>/`).join('');
    $('#disk', el).textContent = `Free: ${fmtBytes(d.disk.free)} of ${fmtBytes(d.disk.total)}`;
    $('#tbl', el).innerHTML = `<table><tr><th style="width:30px"><input type="checkbox" id="all"></th><th>Name</th><th>Size</th><th>Permissions</th><th>Owner</th><th>Modified</th><th>Actions</th></tr>
      ${d.items.map((f) => `<tr><td><input type="checkbox" data-sel="${esc(f.name)}"></td>
      <td class="fname" data-open="${esc(f.name)}" data-dir="${f.dir ? 1 : 0}"><span class="ficon ${f.dir ? 'd' : 'f'}">${ic(f.dir ? 'folder' : 'file')}</span>${esc(f.name)}${f.link ? ' <span class="tag">link</span>' : ''}</td>
      <td>${f.dir ? '' : fmtBytes(f.size)}</td><td><button class="link" data-chmod="${esc(f.name)}" data-mode="${f.mode}">${f.mode}</button></td><td class="muted">${esc(f.owner)}</td><td class="num">${fmtTime(f.mtime)}</td>
      <td class="acts">${f.dir ? '' : `<button class="link" data-edit="${esc(f.name)}">Edit</button><a href="/api/files/download?path=${encodeURIComponent(join(f.name))}">Download</a>`}
      ${/\.(zip|tar|tgz|tar\.gz|tar\.bz2|tar\.xz)$/.test(f.name) ? `<button class="link" data-ex="${esc(f.name)}">Extract</button>` : ''}
      <button class="link" data-ren="${esc(f.name)}">Rename</button><button class="link red" data-rm="${esc(f.name)}">Delete</button></td></tr>`).join('') || `<tr><td colspan="7">${empty('folder', 'Empty folder')}</td></tr>`}</table>`;
    $('#all', el).onchange = (e) => $$('input[data-sel]', el).forEach((i) => i.checked = e.target.checked);
  }
  $('#up1', el).onclick = () => load(path.replace(/\/[^/]+$/, '') || '/');
  $('#rf', el).onclick = () => load();
  const create = (type) => modal({title: type === 'dir' ? 'New folder' : 'New file', okText: 'Create', body: '<label>Name<input name="name"></label>',
    onOk: async (r) => { await POST('/api/files/create', {dir: path, name: formData(r).name, type}); load(); }});
  $('#nf', el).onclick = () => create('file');
  $('#nd', el).onclick = () => create('dir');
  $('#upl', el).onchange = async (e) => {
    const fd = new FormData(); fd.append('dir', path); [...e.target.files].forEach((f) => fd.append('files', f));
    toast('Uploading…'); const j = await api('POST', '/api/files/upload', fd, true); toast(j.msg); e.target.value = ''; load();
  };
  const setClip = (move) => { const s = selected(); if (!s.length) return toast('Select files first', true); clip = {paths: s, move}; $('#ps', el).disabled = false; toast(`${s.length} item(s) ${move ? 'cut' : 'copied'}`); };
  $('#cp', el).onclick = () => setClip(false);
  $('#mv', el).onclick = () => setClip(true);
  $('#ps', el).onclick = async () => { await POST('/api/files/copy', {...clip, dest: path}); if (clip.move) { clip = null; $('#ps', el).disabled = true; } load(); };
  $('#zip', el).onclick = () => { const s = selected(); if (!s.length) return toast('Select files first', true);
    modal({title: 'Compress', okText: 'Create zip', body: `<label>Archive name<input name="name" value="archive.zip"></label>`, onOk: async (r) => { await POST('/api/files/compress', {dir: path, paths: s, name: formData(r).name}); load(); }}); };
  $('#dl', el).onclick = async () => { const s = selected(); if (!s.length) return toast('Select files first', true);
    if (await confirmBox(`Permanently delete ${s.length} item(s)?`, 'Delete')) { await POST('/api/files/delete', {paths: s}); load(); } };
  el.onclick = async (e) => {
    const go = e.target.closest('[data-go]'); if (go) { e.preventDefault(); return load(decodeURIComponent(go.dataset.go)); }
    const b = e.target.closest('[data-open],[data-edit],[data-ren],[data-rm],[data-chmod],[data-ex]'); if (!b) return;
    const d = b.dataset;
    if (d.open !== undefined) return d.dir === '1' ? load(join(d.open)) : editFile(join(d.open));
    if (d.edit) editFile(join(d.edit));
    if (d.ren) modal({title: 'Rename', body: `<label>New name<input name="name" value="${esc(d.ren)}"></label>`, onOk: async (r) => { await POST('/api/files/rename', {path: join(d.ren), name: formData(r).name}); load(); }});
    if (d.rm && await confirmBox(`Delete <b>${esc(d.rm)}</b>?`, 'Delete')) { await POST('/api/files/delete', {paths: [join(d.rm)]}); load(); }
    if (d.ex && await confirmBox(`Extract <b>${esc(d.ex)}</b> here?`, 'Extract')) { await POST('/api/files/extract', {path: join(d.ex)}); toast('Extracted'); load(); }
    if (d.chmod) modal({title: `Permissions: ${d.chmod}`, body: `<div class="row2"><label>Mode<input name="mode" value="${esc(d.mode)}"></label><label>Owner (optional)<input name="owner" placeholder="www-data"></label></div>
      <label class="chk"><input type="checkbox" name="recursive"> Apply owner recursively</label>`, onOk: async (r) => { await POST('/api/files/chmod', {path: join(d.chmod), ...formData(r)}); load(); }});
  };
  load().catch(() => load('/'));
};

async function editFile(p) {
  const d = await GET('/api/files/read?path=' + encodeURIComponent(p));
  const m = modal({title: p, wide: true, okText: 'Save (Ctrl+S)', body: `<textarea class="code" spellcheck="false" style="min-height:62vh">${esc(d.content)}</textarea>`,
    onOk: async (r) => { await POST('/api/files/save', {path: p, content: $('textarea', r).value}); toast('Saved'); return false; }});
  const ta = $('textarea', m.root);
  ta.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); $('[data-ok]', m.root).click(); }
    if (e.key === 'Tab') { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText('    ', s, ta.selectionEnd, 'end'); }
  });
}

// ---------------------------------------------------------------- app store
const APP_COLORS = {'Web server': ['#22c55e', '#15803d'], Database: ['#f59e0b', '#b45309'], Runtime: ['#8b5cf6', '#5b21b6'], Email: ['#ec4899', '#9d174d'],
  Security: ['#ef4444', '#991b1b'], Cache: ['#06b6d4', '#0e7490'], Tools: ['#64748b', '#334155'], Monitoring: ['#10b981', '#047857']};
views.apps = async (el) => {
  el.innerHTML = `<div class="toolbar"><div class="pills" id="cats"></div><span class="sp"></span><input id="q" placeholder="Search apps…" style="max-width:220px"><button class="btn" id="tasks">${ic('list')}Task history</button></div><div class="apps" id="list"></div>`;
  let apps = [], cat = 'All';
  const render = () => {
    const cats = ['All', 'Installed', ...new Set(apps.map((a) => a.cat))];
    $('#cats', el).innerHTML = cats.map((c) => `<button class="${c === cat ? 'on' : ''}" data-cat="${esc(c)}">${esc(c)}</button>`).join('');
    const q = $('#q', el).value.toLowerCase();
    const list = apps.filter((a) => (cat === 'All' || (cat === 'Installed' ? a.installed : a.cat === cat)) && (a.name + a.desc).toLowerCase().includes(q));
    $('#list', el).innerHTML = list.map((a) => {
      return `<div class="app"><div class="meta"><div class="ic" style="--c:${logoColor(a.key)}">${logo(a.key)}</div><div><b>${esc(a.name)}</b><small>${esc(a.cat)}</small></div></div><p>${esc(a.desc)}</p>
      <div class="ft">${a.installed ? `<span class="tag ok">${ic('check')}Installed</span>` : '<span class="muted" style="font-size:12.5px">Not installed</span>'}
      ${a.task ? `<button class="btn sm" data-task="${a.task}">Running… view log</button>` : a.installed ? (a.removable ? `<button class="btn sm danger" data-un="${a.key}">Uninstall</button>` : '') : `<button class="btn sm primary" data-in="${a.key}">Install</button>`}</div></div>`; }).join('') || empty('box', 'No apps match');
  };
  const load = async () => { apps = await GET('/api/apps/'); render(); };
  $('#q', el).oninput = render;
  el.onclick = async (e) => {
    const b = e.target.closest('[data-cat],[data-in],[data-un],[data-task]'); if (!b) return;
    if (b.dataset.cat) { cat = b.dataset.cat; render(); }
    if (b.dataset.task) watchTask(b.dataset.task, 'Task log', load);
    const key = b.dataset.in || b.dataset.un; if (!key) return;
    const a = apps.find((x) => x.key === key), act = b.dataset.in ? 'install' : 'uninstall';
    if (!await confirmBox(`${act === 'install' ? 'Install' : 'Uninstall'} <b>${esc(a.name)}</b>?`, act === 'install' ? 'Install' : 'Uninstall')) return;
    const j = await POST(`/api/apps/${key}/${act}`);
    watchTask(j.data.task, `${act} ${a.name}`, load); load();
  };
  $('#tasks', el).onclick = async () => {
    const t = await GET('/api/apps/tasks');
    const m = modal({title: 'Task history', wide: true, cancelText: 'Close', body: t.length ? `<table><tr><th>#</th><th>Task</th><th>Status</th><th>Started</th><th></th></tr>${t.map((x) =>
      `<tr><td class="num">${x.id}</td><td>${esc(x.name)}</td><td><span class="tag ${x.status === 'success' ? 'ok' : x.status === 'failed' ? 'bad' : 'warn'}">${x.status}</span></td><td class="num">${fmtTime(x.created)}</td><td><button class="link" data-t="${x.id}">Log</button></td></tr>`).join('')}</table>` : empty('list', 'No tasks yet')});
    $$('[data-t]', m.root).forEach((b) => b.onclick = () => watchTask(b.dataset.t, 'Task #' + b.dataset.t));
  };
  load();
};

// ---------------------------------------------------------------- services
views.services = async (el) => {
  el.innerHTML = `<div class="card tbl-wrap" id="tbl"></div>`;
  const load = async () => {
    const s = await GET('/api/services/');
    $('#tbl', el).innerHTML = `<table><tr><th>Service</th><th>Description</th><th>Status</th><th>Actions</th></tr>${s.map((x) => `<tr>
      <td><div class="name-cell"><span class="ni">${ic('server')}</span><div><b>${esc(x.title)}</b><br><small class="muted">${esc(x.name)}</small></div></div></td><td class="muted">${esc(x.desc)}</td>
      <td>${pill(x.state === 'active', 'Running', esc(x.state))}</td>
      <td class="acts">${x.state === 'active' ? `<button class="link" data-a="restart" data-n="${x.name}">Restart</button><button class="link" data-a="reload" data-n="${x.name}">Reload</button><button class="link red" data-a="stop" data-n="${x.name}">Stop</button>`
        : `<button class="link" data-a="start" data-n="${x.name}">Start</button>`}<button class="link" data-log="${x.name}">Logs</button></td></tr>`).join('')}</table>`;
  };
  el.onclick = async (e) => {
    const b = e.target.closest('[data-a],[data-log]'); if (!b) return;
    if (b.dataset.a) {
      if (b.dataset.a === 'stop' && !await confirmBox(`Stop <b>${esc(b.dataset.n)}</b>?`, 'Stop')) return;
      const j = await POST(`/api/services/${b.dataset.n}/${b.dataset.a}`); toast(j.msg); load();
    }
    if (b.dataset.log) { const t = await GET(`/api/services/${b.dataset.log}/log`); modal({title: `Logs: ${b.dataset.log}`, wide: true, cancelText: 'Close', body: `<pre class="log">${esc(t)}</pre>`}); }
  };
  load();
};

// ---------------------------------------------------------------- firewall
views.firewall = async (el) => {
  el.innerHTML = `<div class="card"><h3>${ic('shield')}Firewall<span class="sp"></span><span id="state"></span><button class="btn sm" id="tg"></button></h3>
    <p class="muted" id="info" style="margin-top:0"></p>
    <div class="toolbar"><select id="act" style="width:auto"><option value="allow">Allow</option><option value="deny">Deny</option></select>
    <input id="port" placeholder="Port e.g. 80 or 8000:8100" style="max-width:220px"><select id="proto" style="width:auto"><option>tcp</option><option>udp</option><option value="both">tcp+udp</option></select>
    <input id="src" placeholder="Source IP (optional)" style="max-width:200px"><input id="note" placeholder="Note" style="max-width:180px"><button class="btn primary" id="add">${ic('plus')}Add rule</button></div>
    <p class="muted" style="margin-bottom:0;font-size:12.5px">Tip: to block an IP completely, choose Deny, leave the port empty and enter the IP.</p></div>
    <div class="card tbl-wrap" id="tbl"></div>
    <div class="card" id="ssh"><h3>${ic('key')}SSH access</h3><div class="empty" style="padding:20px">Loading…</div></div>`;
  const loadSsh = async () => {
    const s = await GET('/api/firewall/ssh'), box = $('#ssh', el);
    box.innerHTML = `<h3>${ic('key')}SSH access<span class="sp"></span>${s.has_key ? '<span class="tag ok">SSH key found</span>' : '<span class="tag warn">No SSH key</span>'}</h3>
      <div class="row3"><label>SSH port<input name="port" type="number" value="${esc(s.port)}"></label>
      <label>Root login<select name="root_login">${[['yes', 'Allowed'], ['prohibit-password', 'Key only'], ['no', 'Blocked']].map(([v, l]) => `<option value="${v}" ${s.root_login === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <label>Password login<select name="password_auth"><option value="1" ${s.password_auth ? 'selected' : ''}>Allowed</option><option value="" ${s.password_auth ? '' : 'selected'}>Disabled (keys only)</option></select></label></div>
      <p class="muted" style="font-size:12.5px;margin-top:0">Changing the port opens it in the firewall automatically. Keep your current session open until you confirm the new login works.</p>
      <button class="btn primary" id="ssv">Save SSH settings</button>`;
    $('#ssv', box).onclick = async () => { const f = formData(box); f.password_auth = !!f.password_auth;
      if (await confirmBox('Apply SSH changes and restart the SSH service?', 'Apply')) { const j = await POST('/api/firewall/ssh', f); toast(j.msg); loadSsh(); load(); } };
  };
  loadSsh();
  const load = async () => {
    const d = await GET('/api/firewall/');
    $('#state', el).innerHTML = pill(d.active, 'Active', 'Inactive');
    $('#tg', el).textContent = d.active ? 'Disable' : 'Enable';
    $('#info', el).innerHTML = d.installed ? `SSH port: <b>${esc(d.ssh_port)}</b>. The SSH and panel ports always stay open when the firewall is enabled.` : 'UFW is not installed.';
    $('#tbl', el).innerHTML = d.rules.length ? `<table><tr><th>Action</th><th>Port</th><th>Protocol</th><th>Source</th><th>Note</th><th>Added</th><th></th></tr>${d.rules.map((r) => `<tr>
      <td><span class="tag ${r.action === 'allow' ? 'ok' : 'bad'}">${r.action}</span></td><td><b>${esc(r.port || 'all')}</b></td><td>${esc(r.proto)}</td><td>${esc(r.source || 'anywhere')}</td><td class="muted">${esc(r.note)}</td><td class="num">${fmtDate(r.created)}</td>
      <td><button class="link red" data-del="${r.id}">Delete</button></td></tr>`).join('')}</table>` : empty('shield', 'No custom rules');
  };
  $('#tg', el).onclick = async () => { const j = await POST('/api/firewall/toggle'); toast(j.msg); load(); };
  $('#add', el).onclick = async () => {
    await POST('/api/firewall/', {action: $('#act', el).value, port: $('#port', el).value, proto: $('#proto', el).value, source: $('#src', el).value, note: $('#note', el).value});
    toast('Rule added'); ['#port', '#src', '#note'].forEach((s) => $(s, el).value = ''); load();
  };
  el.onclick = async (e) => { const b = e.target.closest('[data-del]'); if (b && await confirmBox('Delete this rule?', 'Delete')) { await POST(`/api/firewall/${b.dataset.del}/delete`); load(); } };
  load();
};

// ---------------------------------------------------------------- cron
const CRON_PRESETS = [['Every minute', '* * * * *'], ['Every 5 minutes', '*/5 * * * *'], ['Every hour', '0 * * * *'], ['Every day at 02:00', '0 2 * * *'], ['Every Sunday 03:00', '0 3 * * 0'], ['Monthly (1st, 04:00)', '0 4 1 * *'], ['At reboot', '@reboot']];
async function cronEdit(j, done) {
  const own = j ? '' : await ownerField();
  const m = modal({title: j ? 'Edit cron job' : 'Add cron job', body: `<label>Name<input name="name" value="${esc(j?.name || '')}"></label>
    <div class="row2"><label>Preset<select id="pre"><option value="">Custom…</option>${CRON_PRESETS.map(([l, v]) => `<option value="${v}">${l}</option>`).join('')}</select></label>
    <label>Schedule (min hour day month weekday)<input name="schedule" value="${esc(j?.schedule || '0 2 * * *')}"></label></div>
    ${own}
    <label>Command (${isAdmin() ? 'runs as root, or as the owner' : 'runs as your account user'})<textarea name="command" rows="3" class="code" style="min-height:80px" placeholder="php /www/wwwroot/example.com/artisan schedule:run">${esc(j?.command || '')}</textarea></label>`,
  onOk: async (r) => { await POST(j ? `/api/cron/${j.id}/update` : '/api/cron/', formData(r)); toast('Saved'); done(); }});
  $('#pre', m.root).onchange = (e) => { if (e.target.value) $('[name=schedule]', m.root).value = e.target.value; };
}
views.cron = async (el) => {
  el.innerHTML = `<div class="toolbar"><button class="btn primary" id="add">${ic('plus')}Add cron job</button></div><div class="card tbl-wrap" id="tbl"></div>`;
  let rows = [];
  const load = async () => {
    rows = await GET('/api/cron/');
    $('#tbl', el).innerHTML = rows.length ? `<table><tr><th>Name</th><th>Schedule</th><th>Command</th><th>Status</th><th>Actions</th></tr>${rows.map((j) => `<tr>
      <td><div class="name-cell"><span class="ni">${ic('clock')}</span><b>${esc(j.name)}</b></div></td><td><code>${esc(j.schedule)}</code></td><td class="wrap"><code>${esc(j.command)}</code></td>
      <td><button class="link" data-tg="${j.id}">${pill(j.enabled, 'Enabled', 'Paused')}</button></td>
      <td class="acts"><button class="link" data-run="${j.id}">Run now</button><button class="link" data-log="${j.id}">Log</button><button class="link" data-ed="${j.id}">Edit</button><button class="link red" data-del="${j.id}">Delete</button></td></tr>`).join('')}</table>`
      : empty('clock', 'No cron jobs yet', {label: 'Add cron job', click: '#add'});
  };
  $('#add', el).onclick = () => cronEdit(null, load);
  el.onclick = async (e) => {
    const b = e.target.closest('[data-tg],[data-run],[data-log],[data-ed],[data-del]'); if (!b) return;
    const d = b.dataset, j = rows.find((r) => r.id == (d.tg || d.run || d.log || d.ed || d.del));
    if (d.tg) { await POST(`/api/cron/${j.id}/toggle`); load(); }
    if (d.run) { const r = await POST(`/api/cron/${j.id}/run`); watchTask(r.data.task, `Run: ${j.name}`); }
    if (d.ed) cronEdit(j, load);
    if (d.del && await confirmBox(`Delete cron job <b>${esc(j.name)}</b>?`, 'Delete')) { await POST(`/api/cron/${j.id}/delete`); load(); }
    if (d.log) { const t = await GET(`/api/cron/${j.id}/log`); modal({title: `Log: ${j.name}`, wide: true, okText: 'Clear log', body: `<pre class="log">${esc(t || '(empty)')}</pre>`, onOk: async () => { await POST(`/api/cron/${j.id}/log/clear`); toast('Cleared'); }}); }
  };
  load();
};

// ---------------------------------------------------------------- terminal
views.terminal = async (el) => {
  el.innerHTML = `<div id="term"></div>`;
  if (!window.Terminal) { el.innerHTML = '<div class="card">Terminal library failed to load (no internet access to cdn.jsdelivr.net?).</div>'; return; }
  const term = new Terminal({cursorBlink: true, fontSize: 14, fontFamily: '"JetBrains Mono", ui-monospace, Consolas, monospace', theme: {background: '#050507', cursor: '#ff4d4d', selectionBackground: '#3d0000'}});
  const fit = new FitAddon.FitAddon(); term.loadAddon(fit); term.open($('#term', el)); fit.fit();
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/terminal`);
  const send = (o) => ws.readyState === 1 && ws.send(JSON.stringify(o));
  ws.onopen = () => { send({t: 'r', c: term.cols, r: term.rows}); term.focus(); };
  ws.onmessage = (e) => term.write(e.data);
  ws.onclose = () => term.write('\r\n\x1b[31m[connection closed]\x1b[0m\r\n');
  term.onData((d) => send({t: 'i', d}));
  const rs = () => { fit.fit(); send({t: 'r', c: term.cols, r: term.rows}); };
  window.addEventListener('resize', rs);
  onLeave(() => { window.removeEventListener('resize', rs); ws.close(); term.dispose(); });
};

// ---------------------------------------------------------------- logs
views.logs = async (el) => {
  el.innerHTML = `<div class="toolbar"><span class="sp"></span><button class="btn danger" id="clr">${ic('trash')}Clear logs</button></div><div class="card tbl-wrap" id="tbl"></div>`;
  const load = async () => {
    const l = await GET('/api/settings/logs');
    $('#tbl', el).innerHTML = l.length ? `<table><tr><th>Time</th>${isAdmin() ? '<th>User</th>' : ''}<th>Action</th><th>Detail</th></tr>${l.map((x) => `<tr><td class="num">${fmtTime(x.time)}</td>${isAdmin() ? `<td>${esc(x.user)}</td>` : ''}<td><span class="tag ${/fail|delete/.test(x.action) ? 'bad' : /create|add|install|enable/.test(x.action) ? 'ok' : 'blue'}">${esc(x.action)}</span></td><td class="wrap">${esc(x.detail)}</td></tr>`).join('')}</table>` : empty('list', 'No logs');
  };
  $('#clr', el).onclick = async () => { if (await confirmBox('Clear all operation logs?', 'Clear')) { await POST('/api/settings/logs/clear'); load(); } };
  load();
};

// ---------------------------------------------------------------- settings
views.settings = async (el) => {
  const s = await GET('/api/settings/');
  const acct = isAdmin() ? null : await GET('/api/accounts/me');
  el.innerHTML = `<div class="grid g2">${isAdmin() ? `
    <div class="card" id="pset"><h3>${ic('gear')}Panel</h3>
      <label>Panel port<input name="port" type="number" value="${esc(s.port)}"></label>
      <label>Security entrance (secret login path)<input name="entry" value="${esc(s.entry)}"></label>
      <label>Email for Let's Encrypt notices<input name="ssl_email" value="${esc(s.ssl_email)}" placeholder="admin@example.com"></label>
      <p class="muted">Login URL: <code>${esc(location.protocol)}//${esc(location.hostname)}:${esc(s.port)}/${esc(s.entry)}</code></p>
      <button class="btn primary" id="sv">Save</button> <button class="btn" id="rs">${ic('refresh')}Restart panel</button></div>` : `
    <div class="card"><h3>${ic('tag')}Your plan<span class="sp"></span><span class="tag blue">${esc(acct.plan?.name || 'None')}</span></h3>
      <div class="mini" style="margin-top:0"><span>Price</span><span>${esc(acct.plan?.price || '-')}</span><span>Websites</span><span>${acct.usage.sites} / ${acct.plan?.max_sites ?? 0}</span>
      <span>Databases</span><span>${acct.usage.dbs} / ${acct.plan?.max_dbs ?? 0}</span><span>Mailboxes</span><span>${acct.usage.mail} / ${acct.plan?.max_mail ?? 0}</span>
      <span>Disk</span><span>${fmtBytes(acct.usage.disk)} / ${fmtBytes((acct.plan?.disk_mb || 0) * 1048576)}</span><span>Home folder</span><span>${esc(acct.home)}</span></div>
      <p class="muted" style="margin-bottom:0;font-size:12.5px">Need more? Contact your hosting provider to upgrade.</p></div>`}
    <div class="card" id="acc"><h3>${ic('user')}Account</h3>
      <label>Username<input name="username" value="${esc(s.username)}" ${isAdmin() ? '' : 'readonly'}></label>
      <label>Email<input name="email" value="${esc(s.email || '')}" placeholder="you@example.com"></label>
      <label>New password (leave empty to keep)<input name="password" type="password" autocomplete="new-password"></label>
      <label>Current password<input name="current" type="password" autocomplete="current-password"></label>
      <button class="btn primary" id="sa">Update account</button></div>
    <div class="card"><h3>${ic('lock')}Two-factor login (2FA)<span class="sp"></span>${pill(s.totp, 'Enabled', 'Off')}</h3>
      <p class="muted" style="margin-top:0">Require a 6-digit code from Google Authenticator, Authy or Microsoft Authenticator when signing in.</p>
      <button class="btn ${s.totp ? 'danger' : 'primary'}" id="tfa">${s.totp ? 'Disable 2FA' : 'Set up 2FA'}</button>
      <p class="muted" style="font-size:12px;margin-bottom:0">${isAdmin() ? 'Locked out? Run <code>eclat 2fa-off</code> on the server.' : 'Lost your phone? Ask support to reset it.'}</p></div>
    ${isAdmin() ? `<div class="card"><h3>${ic('info')}About</h3><div class="kv"><span>Version</span><span>${esc(s.version)}</span><span>Website root</span><span>${esc(s.www_root)}</span><span>Backups</span><span>${esc(s.backup_dir)}</span>
      <span>Mode</span><span>${s.demo ? '<span class="tag warn">Demo</span>' : '<span class="tag ok">Production</span>'}</span></div>
      <p style="margin-bottom:0"><button class="btn danger" id="rb">Reboot server</button></p></div>` : ''}</div>`;
  if (!isAdmin()) { bindAccount(el, s); return; }
  $('#sv', el).onclick = async () => { const j = await POST('/api/settings/', formData($('#pset', el))); toast(j.msg); };
  $('#rs', el).onclick = async () => { if (await confirmBox('Restart the panel service?', 'Restart')) { const j = await POST('/api/settings/restart'); toast(j.msg); setTimeout(() => location.reload(), 4000); } };
  $('#rb', el).onclick = async () => { if (await confirmBox('Reboot the whole server now? All sites will be offline for a minute or two.', 'Reboot')) { const j = await POST('/api/settings/reboot'); toast(j.msg); } };
  bindAccount(el, s);
};
function bindAccount(el, s) {
  $('#sa', el).onclick = async () => { const j = await POST('/api/settings/account', formData($('#acc', el))); toast(j.msg); $('[name=current]', el).value = ''; $('[name=password]', el).value = ''; };
  $('#tfa', el).onclick = async () => {
    if (s.totp) {
      modal({title: 'Disable 2FA', okText: 'Disable', danger: true, body: '<label>Current 6-digit code<input name="code" inputmode="numeric" maxlength="6"></label>',
        onOk: async (r) => { const j = await POST('/api/settings/2fa', {enable: false, code: formData(r).code}); toast(j.msg); reload(); }});
      return;
    }
    const t = await GET('/api/settings/2fa');
    const m = modal({title: 'Set up two-factor login', okText: 'Enable 2FA', body: `<p class="muted" style="margin-top:0">1. Scan this QR code with your authenticator app.</p><div class="qr" id="qr"></div>
      <p class="muted">Or enter this key manually: <code class="copy" id="sec">${esc(t.secret)}</code></p>
      <label>2. Enter the 6-digit code shown in the app<input name="code" inputmode="numeric" maxlength="6" placeholder="123456"></label>`,
    onOk: async (r) => { const j = await POST('/api/settings/2fa', {enable: true, code: formData(r).code}); toast(j.msg); reload(); }});
    if (window.QRCode) new QRCode($('#qr', m.root), {text: t.uri, width: 180, height: 180}); else $('#qr', m.root).remove();
    $('#sec', m.root).onclick = () => copy(t.secret);
  };
};

// ---------------------------------------------------------------- multi-user SaaS: helpers
const isAdmin = () => ME.role === 'admin';
const ADMIN_PAGES = new Set(['customers', 'plans', 'php', 'apps', 'services', 'firewall', 'terminal']);
let _custCache = null;
async function ownerField() {
  if (!isAdmin()) return '';
  if (!_custCache) _custCache = await GET('/api/accounts/customers').catch(() => []);
  if (!_custCache.length) return '';
  return `<label>Owner<select name="owner_id"><option value="">Me (administrator)</option>${_custCache.map((c) =>
    `<option value="${c.id}">${esc(c.username)}${c.email ? ' - ' + esc(c.email) : ''}</option>`).join('')}</select></label>`;
}
const meter = (used, max, fmt = (x) => x) => {
  const pct = max ? Math.min(100, used / max * 100) : 0;
  return `<div class="${barCls(pct)}" style="margin:6px 0 2px"><div style="width:${pct}%"></div></div><small class="muted">${fmt(used)} of ${fmt(max)}</small>`;
};

// ---------------------------------------------------------------- customer dashboard
async function customerDash(el) {
  const a = await GET('/api/accounts/me'), p = a.plan || {}, u = a.usage || {};
  const hr = new Date().getHours(), greet = hr < 12 ? 'Good morning' : hr < 17 ? 'Good afternoon' : 'Good evening';
  const QA = [['globe', 'Add website', () => addSite(reload)], ['db', 'New database', () => addDb(reload)], ['mail', 'New mailbox', () => addMailbox(reload)],
    ['folder', 'File Manager', () => { location.hash = 'files'; }], ['upload', 'FTP account', () => addFtp(reload)], ['archive', 'Backups', () => { location.hash = 'backups'; }]];
  const items = [['globe', 'Websites', u.sites, p.max_sites], ['db', 'Databases', u.dbs, p.max_dbs], ['inbox', 'Mailboxes', u.mail, p.max_mail],
    ['upload', 'FTP accounts', u.ftp, p.max_ftp], ['clock', 'Cron jobs', u.cron, p.max_cron]];
  const diskPct = p.disk_mb ? u.disk / (p.disk_mb * 1048576) * 100 : 0;
  el.innerHTML = `<div class="hero"><div style="position:relative;z-index:1"><span class="live">${esc(p.name || 'No')} plan${p.price ? ' · ' + esc(p.price) : ''}</span>
      <h2>${greet}, <em>${esc(ME.username)}.</em></h2><p>Everything for your websites, email and files in one place.</p>
      <div class="qa-row">${QA.map(([i, l], k) => `<button class="qa" data-qa="${k}"><span class="qi">${ic(i)}</span>${l}</button>`).join('')}</div></div>
      <div class="health" title="Disk used"><svg width="112" height="112" viewBox="0 0 112 112"><circle cx="56" cy="56" r="48" fill="none" stroke="rgba(255,255,255,.1)" stroke-width="9"/>
        <circle cx="56" cy="56" r="48" fill="none" stroke="${diskPct > 90 ? '#ef4444' : diskPct > 70 ? '#f59e0b' : '#E60000'}" stroke-width="9" stroke-linecap="round" stroke-dasharray="301.6" stroke-dashoffset="${301.6 * (1 - Math.min(100, diskPct) / 100)}" style="transition:stroke-dashoffset 1s"/></svg>
        <div class="hv"><div><b>${Math.round(diskPct)}%</b><small>Disk</small></div></div></div></div>
    <div class="grid g3">${items.map(([i, l, used, max]) => `<div class="card sc"><div class="sc-h"><span class="ico">${ic(i)}</span>${l}</div>
      <div class="big">${used ?? 0}<small>of ${max ?? 0}</small></div>${meter(used || 0, max || 0)}</div>`).join('')}
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('hdd')}</span>Disk space</div><div class="big">${fmtBytes(u.disk)}</div>${meter(u.disk || 0, (p.disk_mb || 0) * 1048576, fmtBytes)}</div></div>
    <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('globe')}Your websites<span class="sp"></span><a class="btn sm" href="#sites">Manage</a></h3><div id="act"></div></div>`;
  $$('[data-qa]', el).forEach((b) => b.onclick = () => QA[b.dataset.qa][2]());
  const rows = await GET('/api/sites/');
  $('#act', el).innerHTML = rows.length ? `<table><tr><th>Website</th><th>Type</th><th>SSL</th><th>Status</th></tr>${rows.map((s) => `<tr>
    <td><div class="name-cell"><span class="ni">${s.type === 'php' ? logo('php') : s.type === 'proxy' ? logo('nodejs') : ic('globe')}</span><b>${esc(s.domain)}</b></div></td>
    <td>${s.type === 'php' ? `<span class="tag blue">PHP ${esc(s.php)}</span>` : s.type === 'proxy' ? `<span class="tag violet">Node app</span>` : '<span class="tag">Static</span>'}</td>
    <td>${s.ssl ? `<span class="tag ok">${ic('lock')}Secured</span>` : '<span class="tag warn">No SSL</span>'}</td><td>${pill(s.enabled, 'Active', 'Paused')}</td></tr>`).join('')}</table>`
    : empty('globe', 'You have no websites yet. Launch your first one now.', {label: 'Add website', click: '[data-qa="0"]'});
}

// ---------------------------------------------------------------- admin: customers
views.customers = async (el) => {
  const [rows, plans] = await Promise.all([GET('/api/accounts/customers'), GET('/api/accounts/plans')]);
  _custCache = rows;
  const act = rows.filter((r) => r.status === 'active').length;
  el.innerHTML = `<div class="grid g3">
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('users')}</span>Customers</div><div class="big">${rows.length}<small>accounts</small></div><span class="badge-ico b">${ic('users')}</span></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('check')}</span>Active</div><div class="big">${act}</div><span class="badge-ico g">${ic('play')}</span></div>
      <div class="card sc"><div class="sc-h"><span class="ico">${ic('ban')}</span>Suspended</div><div class="big">${rows.length - act}</div><span class="badge-ico r">${ic('stop')}</span></div></div>
    <div class="toolbar"><button class="btn primary" id="add">${ic('plus')}New customer</button><span class="sp"></span><input id="q" placeholder="Search customers…" style="max-width:260px"></div>
    <div class="card tbl-wrap" id="tbl"></div>`;
  const render = () => {
    const q = $('#q', el).value.toLowerCase();
    const list = rows.filter((r) => (r.username + r.email + r.plan).toLowerCase().includes(q));
    $('#tbl', el).innerHTML = list.length ? `<table><tr><th>Customer</th><th>Plan</th><th>Websites</th><th>Disk</th><th>Status</th><th>Since</th><th>Actions</th></tr>${list.map((c) => {
      const diskPct = c.disk_mb ? c.usage.disk / (c.disk_mb * 1048576) * 100 : 0;
      return `<tr><td><div class="name-cell"><span class="ni">${ic('user')}</span><div><b>${esc(c.username)}</b>${c.email ? `<br><small class="muted">${esc(c.email)}</small>` : ''}</div></div></td>
      <td><span class="tag blue">${esc(c.plan)}</span></td><td>${c.usage.sites} <small class="muted">· ${c.usage.dbs} DB · ${c.usage.mail} mail</small></td>
      <td>${segBar(diskPct)} <small class="muted">${fmtBytes(c.usage.disk)}</small></td>
      <td>${pill(c.status === 'active', 'Active', 'Suspended')}</td><td class="num">${fmtDate(c.created)}</td>
      <td class="acts"><button class="link" data-imp="${c.id}">Log in as</button><button class="link" data-ed="${c.id}">Edit</button>
        <button class="link" data-sus="${c.id}">${c.status === 'active' ? 'Suspend' : 'Reactivate'}</button><button class="link red" data-del="${c.id}">Delete</button></td></tr>`; }).join('')}</table>`
      : empty('users', 'No customers yet. Create your first hosting account.', {label: 'New customer', click: '#add'});
  };
  $('#q', el).oninput = render;
  render();
  const planOpts = (sel) => plans.map((p) => `<option value="${p.id}" ${p.id === sel ? 'selected' : ''}>${esc(p.name)}${p.price ? ' - ' + esc(p.price) : ''}</option>`).join('');
  $('#add', el).onclick = () => modal({title: 'New customer', okText: 'Create account', body: `
    <div class="row2"><label>Username (also their Linux user)<input name="username" placeholder="acme"></label><label>Email<input name="email" placeholder="owner@acme.com"></label></div>
    <div class="row2"><label>Password<input name="password" value="${genPw()}"></label><label>Hosting plan<select name="plan_id">${planOpts(plans[0]?.id)}</select></label></div>
    <label>Note<input name="note" placeholder="optional"></label>`,
  onOk: async (r) => {
    const j = await POST('/api/accounts/customers', formData(r));
    modal({title: 'Customer created', cancelText: 'Done', body: `<p class="muted" style="margin-top:0">Send these login details to your customer:</p>
      <div class="kv"><span>Panel URL</span><span><code>${esc(location.origin)}/</code></span><span>Username</span><span><code>${esc(j.data.username)}</code></span>
      <span>Password</span><span><code>${esc(j.data.password)}</code></span></div>`});
    reload();
  }});
  el.onclick = async (e) => {
    const b = e.target.closest('[data-imp],[data-ed],[data-sus],[data-del]'); if (!b) return;
    const c = rows.find((r) => r.id == (b.dataset.imp || b.dataset.ed || b.dataset.sus || b.dataset.del));
    if (b.dataset.imp) { await POST(`/api/accounts/customers/${c.id}/impersonate`); location.hash = 'dashboard'; location.reload(); }
    if (b.dataset.ed) modal({title: `Edit ${c.username}`, body: `<label>Hosting plan<select name="plan_id">${planOpts(c.plan_id)}</select></label>
      <label>Email<input name="email" value="${esc(c.email)}"></label><label>New password (leave empty to keep)<input name="password" placeholder="unchanged"></label>
      <label>Note<input name="note" value="${esc(c.note)}"></label>`,
    onOk: async (r) => { const f = formData(r); if (!f.password) delete f.password; const j = await POST(`/api/accounts/customers/${c.id}/update`, f); toast(j.msg); reload(); }});
    if (b.dataset.sus && await confirmBox(c.status === 'active' ? `Suspend <b>${esc(c.username)}</b>? Their websites go offline, mailboxes stop and they cannot log in.` : `Reactivate <b>${esc(c.username)}</b>?`, c.status === 'active' ? 'Suspend' : 'Reactivate')) {
      const j = await POST(`/api/accounts/customers/${c.id}/suspend`); toast(j.msg); reload(); }
    if (b.dataset.del) modal({title: 'Delete customer', okText: 'Delete everything', danger: true, body: `<p style="margin-top:0">This permanently deletes <b>${esc(c.username)}</b> with all websites, databases, email, FTP accounts and files. It cannot be undone.</p>
      <label>Type <b>${esc(c.username)}</b> to confirm<input name="confirm" autocomplete="off"></label>`,
    onOk: async (r) => { const j = await POST(`/api/accounts/customers/${c.id}/delete`, formData(r)); toast(j.msg); reload(); }});
  };
};

// ---------------------------------------------------------------- admin: hosting plans
const PLAN_FIELDS = [['max_sites', 'Websites'], ['max_dbs', 'Databases'], ['max_mail', 'Mailboxes'], ['max_ftp', 'FTP accounts'], ['max_cron', 'Cron jobs'],
  ['disk_mb', 'Disk space (MB)'], ['php_workers', 'PHP workers'], ['mem_mb', 'RAM (MB)', 1024], ['cpu_cores', 'CPU cores', 1], ['max_procs', 'Processes', 100],
  ['io_mbps', 'Disk I/O MB/s (0 = unlimited)', 0], ['inodes', 'Inodes (0 = unlimited)', 0], ['bandwidth_gb', 'Bandwidth GB/month (0 = unlimited)', 0]];
const PLAN_FLAGS = [['allow_ssl', 'Free SSL'], ['allow_git', 'Git deploy'], ['allow_wp', 'WordPress installer'], ['allow_ai', 'Claude Code'], ['allow_ssh', 'SSH access'], ['allow_publish', 'Publish apps']];
const FLAGS_OFF = new Set(['allow_ssh', 'allow_publish']);
function planForm(p = {}) {
  return `<div class="row2"><label>Plan name<input name="name" value="${esc(p.name || '')}" placeholder="Business"></label><label>Price label<input name="price" value="${esc(p.price || '')}" placeholder="499/mo"></label></div>
    <div class="row3">${PLAN_FIELDS.map(([k, l, d]) => `<label>${l}<input name="${k}" type="number" min="0" step="${k === 'cpu_cores' ? '0.05' : '1'}" value="${p[k] ?? d ?? ''}"></label>`).join('')}</div>
    <div class="toolbar">${PLAN_FLAGS.map(([k, l]) => `<label class="chk" style="margin:0"><input type="checkbox" name="${k}" ${p[k] === 1 || (p[k] === undefined && !FLAGS_OFF.has(k)) ? 'checked' : ''}> ${l}</label>`).join('')}</div>`;
}
views.plans = async (el) => {
  const plans = await GET('/api/accounts/plans');
  el.innerHTML = `<div class="toolbar"><button class="btn primary" id="add">${ic('plus')}New plan</button></div>
    <div class="apps">${plans.map((p) => `<div class="app"><div class="meta"><div class="ic" style="--c:#E60000">${ic('tag')}</div><div><b>${esc(p.name)}</b><small>${p.customers} customer${p.customers === 1 ? '' : 's'}</small></div></div>
      <div style="font-family:var(--head);font-size:30px;font-weight:600;letter-spacing:-1px">${esc(p.price || 'Free')}</div>
      <div class="mini" style="margin-top:4px"><span>Websites</span><span>${p.max_sites}</span><span>Databases</span><span>${p.max_dbs}</span><span>Mailboxes</span><span>${p.max_mail}</span>
        <span>FTP accounts</span><span>${p.max_ftp}</span><span>Cron jobs</span><span>${p.max_cron}</span><span>Disk</span><span>${p.disk_mb >= 1024 ? (p.disk_mb / 1024).toFixed(0) + ' GB' : p.disk_mb + ' MB'}</span>
        <span>PHP workers</span><span>${p.php_workers}</span></div>
      <div class="pills" style="margin-top:6px">${PLAN_FLAGS.map(([k, l]) => `<span class="tag ${p[k] ? 'ok' : ''}">${ic(p[k] ? 'check' : 'ban')}${l}</span>`).join('')}</div>
      <div class="ft"><button class="btn sm" data-ed="${p.id}">Edit</button><button class="btn sm danger" data-del="${p.id}">Delete</button></div></div>`).join('') || empty('tag', 'No plans yet', {label: 'New plan', click: '#add'})}</div>`;
  $('#add', el).onclick = () => modal({title: 'New hosting plan', wide: true, okText: 'Create plan',
    body: planForm({max_sites: 1, max_dbs: 2, max_mail: 5, max_ftp: 1, max_cron: 2, disk_mb: 5120, php_workers: 4}),
    onOk: async (r) => { const j = await POST('/api/accounts/plans', formData(r)); toast(j.msg); reload(); }});
  el.onclick = async (e) => {
    const b = e.target.closest('[data-ed],[data-del]'); if (!b) return;
    const p = plans.find((x) => x.id == (b.dataset.ed || b.dataset.del));
    if (b.dataset.ed) modal({title: `Edit ${p.name}`, wide: true, body: planForm(p),
      onOk: async (r) => { const j = await POST(`/api/accounts/plans/${p.id}/update`, formData(r)); toast(j.msg); reload(); }});
    if (b.dataset.del && await confirmBox(`Delete the <b>${esc(p.name)}</b> plan?`, 'Delete')) { await POST(`/api/accounts/plans/${p.id}/delete`); reload(); }
  };
};

// ------------------------------------------------------------------ router
// [crumb title, heading html (serif accent in <em>), subtitle]
const PAGES = {
  dashboard: ['Overview', 'Server <em>overview.</em>', 'Live status of your server, websites and services'],
  sites: ['Websites', 'Your <em>websites.</em>', 'Create sites, connect domains and secure them with free SSL'],
  databases: ['Databases', 'Data, <em>organised.</em>', 'MySQL / MariaDB databases, users and backups'],
  mail: ['Email', 'Business <em>email.</em>', 'Mail domains, mailboxes, forwarders, DKIM and webmail'],
  files: ['File Manager', 'Every <em>file.</em>', 'Browse, edit, upload and compress files on the server'],
  ftp: ['FTP Accounts', 'FTP <em>access.</em>', 'Give a developer access to just one website folder'],
  backups: ['Backups', 'Always <em>backed up.</em>', 'Automatic schedules, one-click restore and downloads'],
  customers: ['Customers', 'Your <em>customers.</em>', 'Hosting accounts, plans, usage, suspension and support login'],
  plans: ['Hosting Plans', 'Hosting <em>plans.</em>', 'Packages with limits and features you sell to customers'],
  php: ['PHP Manager', 'Multi-version <em>PHP.</em>', 'Run 7.4 to 8.4 side by side, with extensions and tuning'],
  apps: ['App Store', 'One-click <em>apps.</em>', 'Install web servers, databases, runtimes and tools'],
  services: ['Services', 'System <em>services.</em>', 'Start, stop and restart everything running on the server'],
  firewall: ['Security', 'Locked <em>down.</em>', 'Firewall rules, port access and IP blocking'],
  cron: ['Cron Jobs', 'On <em>schedule.</em>', 'Run commands and scripts automatically'],
  terminal: ['Terminal', 'Root <em>shell.</em>', 'A full terminal in your browser'],
  logs: ['Activity Logs', 'Activity <em>log.</em>', 'Everything done in the panel, newest first'],
  settings: ['Settings', 'Panel <em>settings.</em>', 'Port, security entrance, account and two-factor login'],
};
const NAV_ICON = {dashboard: 'grid', sites: 'globe', databases: 'db', mail: 'mail', files: 'folder', ftp: 'upload', backups: 'archive', customers: 'users', plans: 'tag', php: 'code', apps: 'box',
  services: 'server', firewall: 'shield', cron: 'clock', terminal: 'term', logs: 'list', settings: 'gear'};
let ME = {username: '', hostname: ''};

const SK_TILES = new Set(['apps', 'plans', 'market', 'appmanager', 'php', 'appearance', 'installer', 'docs', 'runtimes']);
function skeleton(name) {
  const row = (i) => `<div class="sk-line" style="--d:${i * 60}ms"><span class="sk sk-av"></span><span class="sk sk-tx" style="width:${38 + (i * 17) % 30}%"></span><span class="sk sk-tx sk-sm"></span><span class="sk sk-pill"></span></div>`;
  if (name === 'dashboard') return `<div class="sk" style="height:190px;margin-bottom:18px"></div><div class="sk-grid">${'<div class="sk"></div>'.repeat(4)}</div>
    <div class="sk-card">${[0, 1, 2, 3].map(row).join('')}</div>`;
  if (SK_TILES.has(name)) return `<div class="sk sk-bar"></div><div class="sk-tiles">${[0, 1, 2, 3, 4, 5].map((i) => `<div class="sk-tile" style="--d:${i * 50}ms"><span class="sk sk-av"></span><span class="sk sk-tx"></span><span class="sk sk-tx sk-sm"></span></div>`).join('')}</div>`;
  return `<div class="sk sk-bar"></div><div class="sk-card">${[0, 1, 2, 3, 4, 5].map(row).join('')}</div>`;
}
const viewError = (e) => `<div class="card view-err">${empty('alert', `<b>This page could not be loaded.</b><br><span class="muted">${esc((e && e.message) || 'Unexpected error')}</span>`)}
  <div style="text-align:center;margin-top:-28px;padding-bottom:20px"><button class="btn primary" data-retry>${ic('refresh')}Try again</button></div></div>`;

async function route() {
  cleanups.forEach((f) => { try { f(); } catch (e) { /* ignore */ } }); cleanups = [];
  $('#modal-root').innerHTML = '';
  const v = (location.hash.slice(1) || 'dashboard').split('?')[0];
  const name = views[v] && (isAdmin() || !ADMIN_PAGES.has(v)) ? v : 'dashboard';
  $$('#nav a').forEach((a) => a.classList.toggle('on', a.dataset.v === name));
  let [crumb, heading, sub] = PAGES[name];
  if (name === 'dashboard' && !isAdmin()) { heading = 'Your <em>hosting.</em>'; sub = 'Your websites, email, files and plan usage at a glance'; }
  $('#title').textContent = crumb;
  document.title = `${crumb} · Eclatrecon Panel`;
  setNav(false);
  document.body.classList.toggle('can-back', name !== 'dashboard'); $('#back').hidden = name === 'dashboard';
  document.body.dataset.route = name;
  const el = $('#view');
  el.innerHTML = `<div class="eyebrow"><span>Eclatrecon · ${esc(isAdmin() ? (ME.hostname || 'Server') : ME.username)}</span><span class="st">All systems live</span></div>
    <div class="page-h"><div style="flex:1;min-width:240px"><h1>${heading}</h1><p>${esc(sub)}</p></div>${name === 'terminal' ? '' : createMenu()}</div>
    <div id="vc">${skeleton(name)}</div>`;
  bindCreate(el);
  const vc = $('#vc', el);
  if (!reducedMotion()) { el.classList.remove('v-enter'); void el.offsetWidth; el.classList.add('v-enter'); }
  window.scrollTo({top: 0});
  const gen = ++routeGen; UX.routeAt = Date.now(); UX.route = name;
  vc.setAttribute('aria-busy', 'true');
  try { await views[name](vc); } catch (e) {
    console.error(e);
    if (gen === routeGen && vc.isConnected && $('.sk', vc)) { vc.innerHTML = viewError(e); $('[data-retry]', vc).onclick = () => route(); }
  } finally { vc.removeAttribute('aria-busy'); }
}
let routeGen = 0;

async function sideDisk() {
  if (!isAdmin()) {
    const a = await GET('/api/accounts/me').catch(() => null); if (!a || !a.plan) return;
    const max = a.plan.disk_mb * 1048576, pct = max ? Math.min(100, a.usage.disk / max * 100) : 0;
    $('#sc-txt').textContent = `${fmtBytes(a.usage.disk)} of ${fmtBytes(max)} used`;
    $('#sc-bar').style.width = pct + '%';
    return;
  }
  const s = await GET('/api/dashboard/stats').catch(() => null); if (!s) return;
  const d = s.disks.find((x) => x.mount === '/') || s.disks[0]; if (!d) return;
  $('#sc-txt').textContent = `${fmtBytes(d.used)} of ${fmtBytes(d.total)} used`;
  $('#sc-bar').style.width = d.percent + '%';
}

// ------------------------------------------------------------------ command palette (Ctrl+K)
function paletteItems() {
  const items = Object.entries(PAGES).filter(([k]) => isAdmin() || !ADMIN_PAGES.has(k)).map(([k, p]) => ({g: 'Go to', icon: NAV_ICON[k], label: p[0], hint: p[2], run: () => { location.hash = k; }}));
  CREATE.forEach(([i, l, fn]) => items.push({g: 'Create', icon: i, label: `New ${l.toLowerCase()}`, hint: '', run: fn}));
  [['wp', 'Install WordPress', () => { location.hash = 'sites'; toast('Click “WordPress” next to a site to install it'); }],
    ['lock', 'Issue free SSL certificate', () => { location.hash = 'sites'; toast('Click “Enable SSL” next to a site'); }],
    ['code', 'Install a PHP version', () => { location.hash = 'php'; }], ['mail', 'Open webmail', () => { location.hash = 'mailpro'; }],
    ['db', 'Open phpMyAdmin', () => window.open(`http://${location.hostname}:888/`, '_blank', 'noopener')],
    ...(isAdmin() ? [['refresh', 'Restart Nginx', async () => { const j = await POST('/api/services/nginx/restart'); toast(j.msg); }],
      ['users', 'New customer', () => { location.hash = 'customers'; }]] : []),
    ['lock', 'Set up two-factor login', () => { location.hash = 'settings'; }],
    ['info', 'Keyboard shortcuts', () => shortcutsHelp()], ['play', 'Take the product tour', () => startTour(true)],
    ['logout', 'Log out', async () => { await POST('/api/auth/logout'); location.href = '/'; }]]
    .forEach(([i, l, fn]) => items.push({g: 'Actions', icon: i, label: l, hint: '', run: fn}));
  return items;
}
function openPalette() {
  if ($('.cmdk-bg')) return;
  const all = paletteItems();
  const bg = document.createElement('div');
  bg.className = 'cmdk-bg';
  bg.innerHTML = `<div class="cmdk"><div class="cmdk-in">${ic('search')}<input placeholder="Search pages and actions…" autocomplete="off"><kbd>Esc</kbd></div>
    <div class="cmdk-list"></div><div class="cmdk-ft"><span><kbd>Up</kbd> <kbd>Down</kbd> navigate</span><span><kbd>Enter</kbd> open</span><span><kbd>Ctrl K</kbd> toggle</span></div></div>`;
  document.body.appendChild(bg);
  const input = $('input', bg), list = $('.cmdk-list', bg);
  let shown = [], idx = 0;
  const close = () => bg.remove();
  const draw = () => {
    const q = input.value.toLowerCase().trim();
    shown = all.filter((x) => !q || (x.label + ' ' + x.hint + ' ' + x.g).toLowerCase().includes(q));
    idx = Math.min(idx, Math.max(0, shown.length - 1));
    let g = '', html = '';
    shown.forEach((x, i) => {
      if (x.g !== g) { g = x.g; html += `<div class="cmdk-grp">${g}</div>`; }
      html += `<div class="cmdk-it ${i === idx ? 'on' : ''}" data-i="${i}"><span class="ci">${ic(x.icon)}</span>${esc(x.label)}<small>${esc(x.hint)}</small></div>`;
    });
    list.innerHTML = html || empty('search', 'No matches');
    $('.cmdk-it.on', list)?.scrollIntoView({block: 'nearest'});
  };
  const go = (i) => { const x = shown[i]; if (!x) return; close(); x.run(); };
  input.oninput = () => { idx = 0; draw(); };
  input.onkeydown = (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); idx = Math.min(idx + 1, shown.length - 1); draw(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); idx = Math.max(idx - 1, 0); draw(); }
    if (e.key === 'Enter') go(idx);
    if (e.key === 'Escape') close();
  };
  list.onmousemove = (e) => { const it = e.target.closest('[data-i]'); if (it && +it.dataset.i !== idx) { idx = +it.dataset.i; $$('.cmdk-it', list).forEach((n) => n.classList.toggle('on', +n.dataset.i === idx)); } };
  list.onclick = (e) => { const it = e.target.closest('[data-i]'); if (it) go(+it.dataset.i); };
  bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(); });
  draw(); input.focus();
}
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('.cmdk-bg') ? $('.cmdk-bg').remove() : openPalette(); }
  else if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && !$('.modal-bg')) { e.preventDefault(); openPalette(); }
});

// ------------------------------------------------------------------ notifications
const relTime = (t) => { const s = Math.floor(Date.now() / 1000 - t); return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`; };
const lastSeen = () => { try { return +localStorage.getItem('ec_seen') || 0; } catch (e) { return 0; } };
async function loadNotifs(open) {
  const logs = await GET('/api/settings/logs').catch(() => []);
  const unseen = logs.filter((l) => l.time > lastSeen()).length;
  const btn = $('#bell-btn'); $('.badge', btn)?.remove();
  if (unseen && !open) btn.insertAdjacentHTML('beforeend', `<span class="badge">${unseen > 9 ? '9+' : unseen}</span>`);
  $('#notif').innerHTML = `<div class="notif-h">Activity<a href="#logs" style="font-size:12px;font-weight:500">View all</a></div>${logs.slice(0, 10).map((l) =>
    `<div class="notif-it"><span class="nd ${/fail|delete/.test(l.action) ? 'bad' : /create|add|install|enable|login$/.test(l.action) ? 'ok' : ''}"></span><div>${esc(l.action.replace(/_/g, ' '))} <span class="muted">${esc(l.detail)}</span><small>${relTime(l.time)}</small></div></div>`).join('') || '<div class="notif-it muted">No activity yet</div>'}`;
  if (open && logs[0]) { try { localStorage.setItem('ec_seen', logs[0].time); } catch (e) { /* ignore */ } }
}

// ------------------------------------------------------------------ micro-interactions
document.addEventListener('pointerdown', (e) => {
  const b = e.target.closest('.btn, .qa'); if (!b || b.disabled || reducedMotion()) return;
  const r = b.getBoundingClientRect(), s = Math.max(r.width, r.height), sp = document.createElement('span');
  sp.className = 'rip'; sp.style.cssText = `width:${s}px;height:${s}px;left:${e.clientX - r.left - s / 2}px;top:${e.clientY - r.top - s / 2}px`;
  b.appendChild(sp); setTimeout(() => sp.remove(), 600);
});
document.addEventListener('pointermove', (e) => {
  const c = e.target.closest?.('.card'); if (!c) return;
  const r = c.getBoundingClientRect(); c.style.setProperty('--mx', `${e.clientX - r.left}px`); c.style.setProperty('--my', `${e.clientY - r.top}px`);
}, {passive: true});

// ------------------------------------------------------------------ phone: tab bar, drawer, card tables
function labelTables(root) {
  $$('table', root).forEach((t) => {
    const heads = $$('tr:first-child th', t).map((th) => th.textContent.trim());
    if (!heads.length) return;
    $$('tr', t).forEach((tr) => $$('td', tr).forEach((td, i) => { if (heads[i] && !td.dataset.label) td.dataset.label = heads[i]; }));
  });
}
new MutationObserver(() => { labelTables($('#view')); labelTables($('#modal-root')); })
  .observe(document.body, {childList: true, subtree: true});
function syncTabbar() {
  const v = (location.hash.slice(1) || 'dashboard').split('?')[0];
  $$('#tabbar a').forEach((a) => a.classList.toggle('on', a.dataset.v === v));
}
$('#scrim').onclick = () => setNav(false);
$('#tab-more').onclick = (e) => { e.stopPropagation(); setNav(true); };
$('#tab-new').onclick = () => {
  const m = modal({title: 'Create new', cancelText: 'Close', body: `<div class="qa-row" style="margin:0;grid-template-columns:1fr 1fr">${CREATE.map(([i, l], k) =>
    `<button class="qa" data-k="${k}"><span class="qi">${ic(i)}</span>${l}</button>`).join('')}</div>`});
  $$('[data-k]', m.root).forEach((b) => b.onclick = () => { m.close(); CREATE[b.dataset.k][2](); });
};
window.addEventListener('hashchange', syncTabbar);
syncTabbar();


// ================================================================== UX layer: drawer, header, shortcuts, tour, offline, pull-to-refresh
const UX = {route: '', routeAt: 0, depth: 0};
// shell elements added in UX v2; created here too so a server still serving a cached older index.html keeps working
(() => {
  if (!$('#back')) $('#menu').insertAdjacentHTML('afterend', `<button id="back" class="icon-btn" aria-label="Back" hidden>${ic('chevl')}</button>`);
  if (!$('#kb-help')) $('#logout').insertAdjacentHTML('beforebegin', `<button id="kb-help">${ic('info')}Keyboard shortcuts<kbd>?</kbd></button><button id="tour-start">${ic('play')}Take the tour</button>`);
  if (!$('#offline')) document.body.insertAdjacentHTML('beforeend', `<div id="offline" role="status" hidden>${ic('alert')}<span>You are offline. Changes will not be saved until the connection is back.</span></div>`);
  if (!$('#ptr')) document.body.insertAdjacentHTML('beforeend', `<div id="ptr" aria-hidden="true">${ic('refresh')}</div>`);
  $('#menu').setAttribute('aria-controls', 'side'); $('#menu').setAttribute('aria-expanded', 'false');
})();
const lsGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } };
function setNav(open) {
  document.body.classList.toggle('nav-open', open);
  const m = $('#menu'); if (m) m.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open) setTimeout(() => $('#nav a.on, #nav a')?.focus({preventScroll: true}), 50);
}
// in-app back button (phones/tablets): history.back() when we navigated inside the panel, else Overview
window.addEventListener('hashchange', () => { UX.depth++; });
$('#back').onclick = () => { if (UX.depth > 0 && history.length > 1) { UX.depth -= 2; history.back(); } else location.hash = 'dashboard'; };

// drawer: swipe left to close, Escape to close
(() => {
  const side = $('#side'); let x0 = null, y0 = 0, dx = 0, horiz = null;
  side.addEventListener('touchstart', (e) => { if (!document.body.classList.contains('nav-open')) return; x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; dx = 0; horiz = null; }, {passive: true});
  side.addEventListener('touchmove', (e) => {
    if (x0 === null) return;
    const ddx = e.touches[0].clientX - x0, ddy = e.touches[0].clientY - y0;
    if (horiz === null && (Math.abs(ddx) > 8 || Math.abs(ddy) > 8)) horiz = Math.abs(ddx) > Math.abs(ddy);
    if (!horiz) return;
    dx = Math.min(0, ddx); side.style.transition = 'none'; side.style.transform = `translateX(${dx}px)`;
  }, {passive: true});
  side.addEventListener('touchend', () => {
    if (x0 === null) return; x0 = null; side.style.transition = ''; side.style.transform = '';
    if (horiz && dx < -70) setNav(false);
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && document.body.classList.contains('nav-open')) setNav(false); });
})();

// header condenses once the page scrolls; phone tab bar hides while scrolling down
(() => {
  let lastY = 0, ticking = false;
  const upd = () => {
    ticking = false;
    const y = window.scrollY, b = document.body;
    if (y > 24) b.classList.add('scrolled'); else if (y < 4) b.classList.remove('scrolled');
    if (isPhone() && !b.classList.contains('nav-open')) b.classList.toggle('tb-hide', y > lastY + 4 && y > 120 ? true : y < lastY - 4 ? false : b.classList.contains('tb-hide'));
    lastY = y;
  };
  window.addEventListener('scroll', () => { if (!ticking) { ticking = true; requestAnimationFrame(upd); } }, {passive: true});
})();

// offline banner
function setOffline(off) {
  const b = $('#offline'); if (!b) return;
  if (off === b.hidden) { b.hidden = !off; document.body.classList.toggle('is-offline', off); }
}
window.addEventListener('offline', () => setOffline(true));
window.addEventListener('online', () => { if (!$('#offline').hidden) { setOffline(false); toast('Back online'); } });
if (!navigator.onLine) setOffline(true);

// empty-state primary actions click the matching toolbar button of the same view
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-empty-click]'); if (!b) return;
  const root = b.closest('#vc, .modal-b') || document, t = $(b.dataset.emptyClick, root) || $(b.dataset.emptyClick);
  if (t && t !== b) t.click();
});

// tabs: sliding indicator, fade edges when they scroll, remember the last tab per page
const tabKey = (b) => b.dataset.tab || b.dataset.t || b.dataset.k || b.textContent.trim();
function inkTabs(root = document) {
  $$('.tabs', root).forEach((t) => {
    const on = $(':scope > button.on, :scope > a.on', t);
    if (!on || !on.offsetWidth) { t.classList.remove('has-ink'); return; }
    t.classList.add('has-ink');
    t.style.setProperty('--ink-x', on.offsetLeft + 'px'); t.style.setProperty('--ink-w', on.offsetWidth);
    fadeEdges(t);
  });
  $$('.pills', root).forEach(fadeEdges);
}
function fadeEdges(t) {
  const over = t.scrollWidth > t.clientWidth + 2;
  t.classList.toggle('fade-l', over && t.scrollLeft > 4);
  t.classList.toggle('fade-r', over && t.scrollLeft + t.clientWidth < t.scrollWidth - 4);
  if (over && !t._fe) { t._fe = 1; t.addEventListener('scroll', () => fadeEdges(t), {passive: true}); }
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('.tabs > button, .tabs > a, .pills > button'); if (!b) return;
  requestAnimationFrame(() => {
    inkTabs(b.closest('.modal, #vc, body') || document);
    if (b.scrollIntoView && b.parentElement.scrollWidth > b.parentElement.clientWidth) b.scrollIntoView({block: 'nearest', inline: 'center', behavior: reducedMotion() ? 'auto' : 'smooth'});
  });
  const t = b.closest('#vc .tabs');
  if (t && e.isTrusted) { const i = $$('#vc .tabs').indexOf(t); lsSet(`ec_tab:${UX.route}:${i}`, tabKey(b)); }
});
function restoreTabs(vc) {
  if (Date.now() - UX.routeAt > 4000) return;
  $$('.tabs', vc).forEach((t, i) => {
    if (t._ux) return; t._ux = 1;
    const want = lsGet(`ec_tab:${UX.route}:${i}`); if (!want) return;
    const b = $$(':scope > button', t).find((x) => tabKey(x) === want);
    if (b && !b.classList.contains('on') && !b.disabled && !b.hidden) setTimeout(() => { if (b.isConnected) b.click(); }, 0);
  });
}

// count-up for static stat numbers (".sc .big" / ".stat .num"); stops if a view rewrites the number itself
const _counted = new WeakSet();
function countStats(root) {
  if (reducedMotion() || Date.now() - UX.routeAt > 2500) return;
  $$('.sc .big, .stat .num', root).forEach((n) => {
    if (_counted.has(n) || $('.num-anim', n)) return; _counted.add(n);
    const tn = [...n.childNodes].find((c) => c.nodeType === 3 && c.nodeValue.trim()); if (!tn) return;
    const m = /^(\s*)(\d{1,6})(\s*)$/.exec(tn.nodeValue); if (!m || +m[2] < 2) return;
    const to = +m[2], t0 = performance.now(), dur = Math.min(900, 400 + to * 8);
    let cur = tn.nodeValue;
    const step = (t) => {
      if (tn.nodeValue !== cur) return;                      // someone else updated it: stop
      const p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      cur = tn.nodeValue = m[1] + Math.round(to * e) + m[3];
      if (p < 1) requestAnimationFrame(step);
    };
    cur = tn.nodeValue = m[1] + '0' + m[3]; requestAnimationFrame(step);
  });
}
let _enhQ = false;
function enhance() {
  if (_enhQ) return; _enhQ = true;
  requestAnimationFrame(() => {
    _enhQ = false;
    const vc = $('#vc'); if (vc) { restoreTabs(vc); countStats(vc); }
    inkTabs();
  });
}
new MutationObserver(enhance).observe(document.body, {childList: true, subtree: true});
window.addEventListener('resize', () => inkTabs(), {passive: true});

// pull to refresh (touch screens, list pages)
(() => {
  const NO_PTR = new Set(['terminal', 'files', 'claude', 'shell', 'ssh', 'logcenter']);
  const ind = $('#ptr'); let y0 = null, dy = 0, armed = false;
  const allowed = () => isTouch() && window.scrollY <= 0 && !NO_PTR.has(UX.route) && !$('.modal-bg, .cmdk-bg, .tour') && !document.body.classList.contains('nav-open');
  document.addEventListener('touchstart', (e) => {
    if (!allowed() || e.touches.length > 1 || e.target.closest('textarea, input, select, pre, .xterm, [contenteditable], #tabbar, #side, .no-ptr')) { y0 = null; return; }
    y0 = e.touches[0].clientY; dy = 0; armed = false;
  }, {passive: true});
  document.addEventListener('touchmove', (e) => {
    if (y0 === null) return;
    if (window.scrollY > 0) { y0 = null; ind.style.transform = ''; ind.classList.remove('show'); return; }
    dy = e.touches[0].clientY - y0; if (dy <= 0) { ind.classList.remove('show'); return; }
    const d = Math.min(90, dy * .5); armed = d > 62;
    ind.classList.add('show'); ind.classList.toggle('armed', armed);
    ind.style.transform = `translate(-50%, ${d}px) rotate(${d * 4}deg)`;
  }, {passive: true});
  document.addEventListener('touchend', () => {
    if (y0 === null) return; y0 = null;
    if (armed) {
      ind.classList.add('spin'); ind.style.transform = 'translate(-50%, 56px)';
      Promise.resolve(route()).finally(() => setTimeout(() => { ind.classList.remove('spin', 'show', 'armed'); ind.style.transform = ''; }, 250));
    } else { ind.classList.remove('show', 'armed'); ind.style.transform = ''; }
  });
})();

// keyboard shortcuts: ? help, g + letter to jump
const GO_KEYS = [['d', 'dashboard'], ['s', 'sites'], ['b', 'databases'], ['m', 'mail'], ['f', 'files'], ['c', 'cron'], ['k', 'backups'], ['l', 'logs'], ['t', 'settings'],
  ['u', 'customers'], ['a', 'apps'], ['e', 'services']];
const canGo = (k) => views[k] && PAGES[k] && (isAdmin() || !ADMIN_PAGES.has(k));
function shortcutsHelp() {
  if ($('.modal-bg.kb')) return;
  const row = (k, l) => `<div class="kb-row"><span>${l}</span><span>${k}</span></div>`;
  const m = modal({title: 'Keyboard shortcuts', cancelText: 'Close', body: `<div class="kb-grid"><div><h4>General</h4>
    ${row('<kbd>Ctrl</kbd> <kbd>K</kbd>', 'Search or jump to')}${row('<kbd>/</kbd>', 'Search')}${row('<kbd>?</kbd>', 'This help')}${row('<kbd>Esc</kbd>', 'Close dialog or menu')}
    ${row('<kbd>Enter</kbd>', 'Save the open dialog')}</div>
    <div><h4>Go to</h4>${GO_KEYS.filter(([, v]) => canGo(v)).map(([k, v]) => row(`<kbd>G</kbd> <kbd>${k.toUpperCase()}</kbd>`, esc(PAGES[v][0]))).join('')}</div></div>`});
  m.root.classList.add('kb');
}
(() => {
  let g = 0;
  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || document.activeElement.isContentEditable
      || document.activeElement.closest?.('.xterm')) return;
    if ($('.modal-bg:not(.closing), .cmdk-bg, .tour')) return;
    if (e.key === '?') { e.preventDefault(); shortcutsHelp(); return; }
    if (e.key === 'g') { g = Date.now(); return; }
    if (g && Date.now() - g < 1200) {
      const hit = GO_KEYS.find(([k]) => k === e.key.toLowerCase()); g = 0;
      if (hit && canGo(hit[1])) { e.preventDefault(); location.hash = hit[1]; }
    }
  });
})();
$('#kb-help').onclick = shortcutsHelp;

// first-login welcome tour (stored per user)
const TOUR_KEY = () => 'ec_tour:' + (ME.username || 'user');
function tourSteps() {
  const ph = isPhone(), vis = (sel) => { const n = $(sel); return n && n.offsetWidth ? sel : null; };
  return [
    {t: `Welcome to your panel, ${esc(ME.username)}.`, d: 'A quick look around: four short steps. You can skip at any time and restart this tour from the account menu.'},
    {el: ph ? vis('#tab-more') || vis('#menu') : vis('#nav') || vis('#topnav'), t: 'Everything in one menu', d: ph ? 'Tap More to open the full menu. Swipe it to the left to close it again.' : 'Every tool lives in the sidebar, grouped into Hosting, Business, Software and System.'},
    {el: vis('#search-btn'), t: 'Search or jump anywhere', d: ph ? 'Tap search to find any page or action by name.' : 'Press Ctrl K (or /) to find any page or action. Press ? to see every keyboard shortcut.'},
    {el: ph ? vis('#tab-new') : vis('#cnew-btn'), t: 'Create something new', d: 'Add a website, database, mailbox, FTP account or cron job from here in a couple of taps.'},
    {el: vis('#bell-btn'), t: 'Stay in the loop', d: 'Recent activity and alerts show up here. Your account menu next to it has settings, two-factor login and this tour.'},
  ].filter((s, i) => i === 0 || s.el);
}
function startTour(force) {
  if ($('.tour')) return;
  if (!force && (lsGet(TOUR_KEY()) || lsGet('ec_tour_off') || ME.impersonating)) return;
  const steps = tourSteps(); let i = 0;
  const wrap = document.createElement('div'); wrap.className = 'tour'; wrap.setAttribute('role', 'dialog'); wrap.setAttribute('aria-modal', 'true');
  wrap.innerHTML = `<div class="tour-spot"></div><div class="tour-card" tabindex="-1"><div class="tour-dots"></div><b class="tour-t"></b><p class="tour-d"></p>
    <div class="tour-f"><button class="btn sm" data-skip>Skip tour</button><span class="sp"></span><button class="btn sm" data-prev>Back</button><button class="btn sm primary" data-next>Next</button></div></div>`;
  document.body.appendChild(wrap);
  const spot = $('.tour-spot', wrap), card = $('.tour-card', wrap);
  const end = () => { lsSet(TOUR_KEY(), '1'); wrap.classList.add('out'); setTimeout(() => wrap.parentNode && wrap.parentNode.removeChild(wrap), reducedMotion() ? 0 : 200); document.removeEventListener('keydown', key, true); window.removeEventListener('resize', draw); };
  const draw = () => {
    const s = steps[i], n = s.el && $(s.el);
    $('.tour-t', wrap).innerHTML = s.t; $('.tour-d', wrap).textContent = s.d;
    $('.tour-dots', wrap).innerHTML = steps.map((x, k) => `<i class="${k === i ? 'on' : ''}"></i>`).join('');
    $('[data-prev]', wrap).hidden = i === 0; $('[data-next]', wrap).textContent = i === steps.length - 1 ? 'Done' : 'Next';
    const vw = innerWidth, vh = innerHeight, cw = Math.min(340, vw - 24);
    card.style.width = cw + 'px';
    if (!n) { spot.style.opacity = 0; card.style.left = (vw - cw) / 2 + 'px'; card.style.top = Math.max(16, vh / 2 - 110) + 'px'; card.focus({preventScroll: true}); return; }
    const r = n.getBoundingClientRect(), pad = 6;
    const big = r.height > vh * .6;   // tall targets (sidebar): spotlight it, card beside it
    spot.style.opacity = 1;
    spot.style.transform = `translate(${r.left - pad}px, ${r.top - pad}px)`; spot.style.width = r.width + pad * 2 + 'px'; spot.style.height = r.height + pad * 2 + 'px';
    const ch = card.offsetHeight || 170;
    let left, top;
    if (big && r.right + 16 + cw < vw) { left = r.right + 16; top = Math.min(vh - ch - 16, Math.max(16, r.top + 80)); }
    else {
      left = Math.min(vw - cw - 12, Math.max(12, r.left + r.width / 2 - cw / 2));
      top = r.bottom + 14 + ch < vh ? r.bottom + 14 : Math.max(12, r.top - ch - 14);
    }
    card.style.left = left + 'px'; card.style.top = top + 'px'; card.focus({preventScroll: true});
  };
  const go = (d) => { i += d; if (i >= steps.length) return end(); i = Math.max(0, i); draw(); };
  const key = (e) => { if (e.key === 'Escape') { e.stopPropagation(); end(); } else if (e.key === 'ArrowRight' || e.key === 'Enter') { e.preventDefault(); go(1); } else if (e.key === 'ArrowLeft') go(-1); };
  $('[data-skip]', wrap).onclick = end; $('[data-prev]', wrap).onclick = () => go(-1); $('[data-next]', wrap).onclick = () => go(1);
  document.addEventListener('keydown', key, true); window.addEventListener('resize', draw);
  draw();
}
$('#tour-start').onclick = () => { $('#acct').classList.remove('open'); setNav(false); startTour(true); };

// ------------------------------------------------------------------ boot
$$('#nav a').forEach((a) => a.dataset.label = a.textContent.trim());
try { if (localStorage.getItem('ec_collapsed') === '1') document.body.classList.add('collapsed'); } catch (e) { /* ignore */ }
$('#collapse').onclick = () => { const on = document.body.classList.toggle('collapsed'); try { localStorage.setItem('ec_collapsed', on ? '1' : '0'); } catch (e) { /* ignore */ } };
window.addEventListener('hashchange', route);
$('#menu').onclick = (e) => { e.stopPropagation(); setNav(!document.body.classList.contains('nav-open')); };
$('#acct-btn').onclick = (e) => { e.stopPropagation(); $('#bell').classList.remove('open'); $('#acct').classList.toggle('open'); };
$('#bell-btn').onclick = (e) => { e.stopPropagation(); $('#acct').classList.remove('open'); const open = $('#bell').classList.toggle('open'); if (open) loadNotifs(true); };
$('#notif').onclick = (e) => e.stopPropagation();
$('#search-btn').onclick = openPalette;
$('#logout').onclick = async () => { await POST('/api/auth/logout'); location.href = '/'; };
document.addEventListener('DOMContentLoaded', async () => {
  $$('#nav a').forEach((a) => { a.dataset.label = a.dataset.label || a.textContent.trim(); });
  ME = await GET('/api/auth/me');
  $('#host').textContent = ME.username;
  if (!isAdmin()) $$('[data-admin]').forEach((n) => n.remove());
  if (ME.impersonating) {
    $('#imp-bar').hidden = false; $('#imp-name').textContent = ME.username;
    $('#imp-stop').onclick = async () => { await POST('/api/accounts/stop-impersonate'); location.hash = 'customers'; location.reload(); };
  }
  if (ME.status === 'suspended') toast('This account is suspended. Please contact support.', true);
  await route(); sideDisk(); loadNotifs(false);
  setTimeout(() => startTour(false), 700);
  setInterval(sideDisk, 60000); setInterval(() => loadNotifs(false), 30000);
});
