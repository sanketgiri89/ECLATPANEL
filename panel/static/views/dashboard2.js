/* Eclatrecon Panel - customizable home page (replaces views.dashboard from app.js)
 * Per-user widget layouts on a 12-column grid: drag to reorder (pointer events, touch too), S/M/L/Full sizes,
 * a widget library, per-widget settings, admin default layouts (admins, customers, per plan) and a customer
 * announcement banner. Only visible widgets poll, polling pauses while the tab is hidden, and every timer is
 * cleared on route change. Backend: modules/homepage.py (/api/homepage/*).
 */
(() => {
  'use strict';

  [['hp-grip', '<circle cx="9" cy="6" r="1"/><circle cx="15" cy="6" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="18" r="1"/><circle cx="15" cy="18" r="1"/>'],
    ['hp-x', '<path d="M18 6 6 18M6 6l12 12"/>'],
    ['hp-layout', '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>'],
    ['hp-note', '<path d="M4 4h16v12l-4 4H4z"/><path d="M16 20v-4h4M8 9h8M8 13h5"/>'],
    ['hp-link', '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'],
    ['hp-spark', '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>'],
    ['hp-mega', '<path d="M3 11v2a1 1 0 0 0 1 1h2l5 4V6L6 10H4a1 1 0 0 0-1 1z"/><path d="M15 9a4 4 0 0 1 0 6M18 6a8 8 0 0 1 0 12"/>'],
    ['hp-help', '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 4.9.7c0 1.7-2.4 2.3-2.4 3.8M12 17h.01"/>'],
    ['hp-pin', '<path d="M12 17v5M9 3h6l-1 6 3 3H7l3-3z"/>']].forEach(([n, p]) => EC.icon(n, p));

  // ------------------------------------------------------------------ data helpers (no toasts: widgets show their own errors)
  const cache = new Map();
  function jget(url, maxAge = 0) {
    const now = Date.now(), c = cache.get(url);
    if (c && (c.pending || now - c.t < maxAge)) return c.p;
    const ent = {t: now, pending: true};
    ent.p = fetch(url, {headers: {'X-Requested-With': 'EclatPanel', 'X-EC-Poll': maxAge ? '1' : '0'}, credentials: 'same-origin'}).then(async (r) => {
      if (r.status === 401) { location.href = '/'; throw new Error('Signed out'); }
      const j = await r.json().catch(() => null);
      if (!j) throw new Error(`Server error (${r.status})`);
      if (!j.status) throw new Error(j.msg || 'Request failed');
      return j.data;
    });
    cache.set(url, ent);
    ent.p.then(() => { ent.pending = false; ent.t = Date.now(); }, () => { if (cache.get(url) === ent) cache.delete(url); });
    return ent.p;
  }
  const cssVar = (n, d) => (getComputedStyle(document.documentElement).getPropertyValue(n) || '').trim() || d;
  const ink = () => cssVar('--ink', '242, 239, 233');
  const colors = () => ({accent: cssVar('--accent', '#E60000'), violet: cssVar('--violet', '#a78bfa'), green: cssVar('--green', '#22c55e'),
    orange: cssVar('--orange', '#f59e0b'), red: cssVar('--red', '#ef4444'), muted: cssVar('--muted', '#8d8a84')});
  const pct = (a, b) => (b ? Math.min(100, Math.max(0, a / b * 100)) : 0);
  const lvl = (p) => (p > 90 ? 'bad' : p > 70 ? 'warn' : '');            // usage: high is bad
  const score = (p) => (p < 50 ? 'bad' : p < 76 ? 'warn' : '');          // scores: low is bad
  const bar = (p) => `<div class="hp-bar-m ${lvl(p)}"><i style="width:${Math.min(100, Math.max(0, p)).toFixed(1)}%"></i></div>`;
  const ago = (t) => (t ? relTime(t) : 'never');
  const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const hashOk = (h) => typeof h === 'string' && /^#[a-z0-9-]+(\?[\w=&%.-]*)?$/i.test(h);
  const greeting = () => { const h = new Date().getHours(); return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'; };
  // "Good morning, sam" -> "Good morning, <em>sam.</em>" (brand heading style)
  const brandTitle = (txt) => {
    let t = String(txt || '').trim(); if (!t) return '';
    if (!/[.!?]$/.test(t)) t += '.';
    const i = t.lastIndexOf(' ');
    return i < 0 ? `<em>${esc(t)}</em>` : `${esc(t.slice(0, i + 1))}<em>${esc(t.slice(i + 1))}</em>`;
  };
  // markdown-lite on already-escaped text: headings, lists, bold, italic, code, https links
  function mdLite(src) {
    const inline = (s) => s.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/(^|[^*])\*([^*]+)\*/g, '$1<i>$2</i>')
      .replace(/\[([^\]]+)\]\((https:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    let html = '', list = false;
    esc(src).split('\n').forEach((line) => {
      const li = line.match(/^\s*[-*]\s+(.*)$/);
      if (li) { if (!list) { html += '<ul>'; list = true; } html += `<li>${inline(li[1])}</li>`; return; }
      if (list) { html += '</ul>'; list = false; }
      const h = line.match(/^(#{1,3})\s+(.*)$/);
      if (h) html += `<h4>${inline(h[2])}</h4>`;
      else if (line.trim()) html += `<p>${inline(line)}</p>`;
    });
    return html + (list ? '</ul>' : '');
  }

  // ------------------------------------------------------------------ shared live server stats (history survives route changes)
  const RANGE_N = {'1m': 20, '5m': 100, '15m': 300};
  const feed = {s: null, h: {cpu: [], mem: [], disk: [], load: [], up: [], dn: [], rd: [], wr: []}};
  const push = (a, v) => { a.push(v); if (a.length > 300) a.shift(); };
  const rootDisk = (s) => s.disks.find((d) => d.mount === '/') || s.disks[0] || {percent: 0, used: 0, total: 0, mount: '/'};
  async function stats() {
    const s = await jget('/api/dashboard/stats', 2500);
    if (s && s.cpu && s !== feed.s) {
      const p = feed.s, h = feed.h;
      if (!p || s.time > p.time) {
        push(h.cpu, s.cpu.percent); push(h.mem, s.mem.percent); push(h.disk, rootDisk(s).percent);
        push(h.load, s.cpu.load[0] / Math.max(1, s.cpu.cores) * 100);
        if (p) {
          const dt = Math.max(0.5, s.time - p.time);
          push(h.up, Math.max(0, (s.net.sent - p.net.sent) / dt)); push(h.dn, Math.max(0, (s.net.recv - p.net.recv) / dt));
          push(h.rd, Math.max(0, (s.io.read - p.io.read) / dt)); push(h.wr, Math.max(0, (s.io.write - p.io.write) / dt));
        }
        feed.s = s;
      }
    }
    return s;
  }
  const health = (s) => {
    const root = rootDisk(s), load = Math.min(100, s.cpu.load[0] / Math.max(1, s.cpu.cores) * 100);
    return Math.max(0, Math.round(100 - Math.max(0, s.cpu.percent - 50) * 0.6 - Math.max(0, s.mem.percent - 60) * 0.7 -
      Math.max(0, root.percent - 70) * 1.2 - Math.max(0, load - 70) * 0.4));
  };

  // theme-aware canvas drawing (colors come from CSS variables, so every theme works)
  function prep(cv) {
    const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
    if (!w || !h) return null;
    cv.width = w * dpr; cv.height = h * dpr;
    const g = cv.getContext('2d'); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
    return {g, w, h};
  }
  function lines(cv, series, cols, {max, grid, label} = {}) {
    const c = prep(cv); if (!c) return;
    const {g, w, h} = c, top = Math.max(1, max || Math.max(1, ...series.flat()));
    if (grid) {
      g.strokeStyle = `rgba(${ink()}, .1)`; g.lineWidth = 1;
      for (let i = 1; i < 4; i++) { g.beginPath(); g.moveTo(0, Math.round(h * i / 4) + 0.5); g.lineTo(w, Math.round(h * i / 4) + 0.5); g.stroke(); }
    }
    series.forEach((d, k) => {
      if (d.length < 2) return;
      const pts = d.map((v, i) => [i / (d.length - 1) * w, h - 3 - Math.min(v, top) / top * (h - 10)]);
      g.beginPath(); g.moveTo(pts[0][0], h); pts.forEach(([x, y]) => g.lineTo(x, y)); g.lineTo(w, h); g.closePath();
      const grad = g.createLinearGradient(0, 0, 0, h); grad.addColorStop(0, cols[k]); grad.addColorStop(1, 'transparent');
      g.globalAlpha = 0.28; g.fillStyle = grad; g.fill(); g.globalAlpha = 1;
      g.beginPath(); pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.strokeStyle = cols[k]; g.lineWidth = 2; g.lineJoin = 'round'; g.stroke();
    });
    if (label) { g.fillStyle = cssVar('--muted', '#8d8a84'); g.font = '11px system-ui, sans-serif'; g.fillText(label(top), 4, 12); }
  }
  const ring = (id, p, cls = '') => {
    const c = 2 * Math.PI * 48;
    return `<svg width="112" height="112" viewBox="0 0 112 112" class="hp-ring ${cls}" aria-hidden="true"><circle cx="56" cy="56" r="48" class="trk"/>
      <circle cx="56" cy="56" r="48" class="val ${score(p)}" id="${id}" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${(c * (1 - Math.min(100, p) / 100)).toFixed(1)}"/></svg>`;
  };
  const setRing = (node, p, invert) => {
    if (!node) return;
    const c = 2 * Math.PI * 48; node.style.strokeDashoffset = c * (1 - Math.min(100, Math.max(0, p)) / 100);
    node.setAttribute('class', 'val ' + (invert ? lvl(p) : score(p)));
  };
  const list = (rows, emptyIcon, emptyText) => (rows.length ? `<div class="hp-list">${rows.join('')}</div>` : `<div class="hp-empty">${ic(emptyIcon)}<span>${emptyText}</span></div>`);

  // ------------------------------------------------------------------ quick actions catalog
  function actionCatalog(role) {
    const out = [];
    CREATE.forEach(([icon, label, fn]) => {
      if (label === 'Install app' && role !== 'admin') return;
      out.push({key: 'create:' + slug(label), icon, label: label === 'Install app' ? label : 'New ' + label.toLowerCase(), run: fn});
    });
    $$('#nav a[data-v]').forEach((a) => {
      const k = a.dataset.v; if (k === 'dashboard' || (role !== 'admin' && ADMIN_PAGES.has(k))) return;
      out.push({key: 'page:' + k, icon: NAV_ICON[k] || 'chev', label: a.dataset.label || a.textContent.trim(), run: () => { location.hash = k; }});
    });
    return out;
  }
  const QA_DEFAULT = {admin: ['create:website', 'create:database', 'create:mailbox', 'create:ftp-account', 'page:apps', 'page:terminal'],
    customer: ['create:website', 'create:database', 'create:mailbox', 'page:files', 'create:ftp-account', 'page:backups']};

  // next run of an acctbackup schedule (dow: Monday = 0, like Python's tm_wday)
  function nextRun(s) {
    const [hh, mm] = String(s.at || '02:30').split(':').map(Number), now = new Date();
    for (let i = 0; i < 62; i++) {
      const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + i, hh || 0, mm || 0);
      if (d <= now) continue;
      if (s.freq === 'weekly' && (d.getDay() + 6) % 7 !== +s.dow) continue;
      if (s.freq === 'monthly' && d.getDate() !== +s.dom) continue;
      return d.getTime() / 1000;
    }
    return 0;
  }

  // ------------------------------------------------------------------ widget library
  // def: {name, desc, icon, admin (admin only), only ('customer'), size, every (s), chrome (false = no card header),
  //       pv (preview kind), link [hash, label], fields [...settings], defaults(role), run(ctx)}
  const W = {};
  const sk = (n = 3) => `<div class="hp-skel">${'<div class="sk"></div>'.repeat(n)}</div>`;

  W.welcome = {name: 'Welcome', desc: 'Greeting with your server health score (admin) or disk usage (customers). Title, subtitle and background are yours to change.',
    icon: 'hp-spark', size: 'full', every: 3, chrome: false, pv: 'hero',
    fields: [{k: 'greeting', label: 'Title (use {greeting} and {name})', type: 'text', ph: '{greeting}, {name}'},
      {k: 'subtitle', label: 'Subtitle (empty = live status)', type: 'text', ph: 'Live status line'},
      {k: 'bg', label: 'Background', type: 'select', opts: [['gradient', 'Gradient'], ['brand', 'Brand color'], ['none', 'None (plain card)']]},
      {k: 'show_health', label: 'Show the score ring', type: 'bool'}],
    defaults: () => ({bg: 'gradient', show_health: true}),
    every_fn: () => (isAdmin() ? 3 : 60),
    async run(c) {
      const s = c.s, b = c.body, gid = 'hr-' + c.w.id;
      const title = (s.greeting || '{greeting}, {name}').replace(/\{greeting\}/g, greeting()).replace(/\{name\}/g, ME.username);
      if (!c.state.built) {
        b.innerHTML = `<div class="hero hp-hero bg-${esc(s.bg || 'gradient')}"><div class="hp-hero-t"><span class="live" data-live></span>
          <h2>${brandTitle(title)}</h2><p data-sub>${esc(s.subtitle || '')}</p></div>
          ${s.show_health !== false ? `<div class="health">${ring(gid, 0)}<div class="hv"><div><b data-hv>0</b><small data-hl>Health</small></div></div></div>` : ''}</div>`;
        c.state.built = true;
      }
      if (isAdmin()) {
        const st = await stats(), hv = health(st);
        $('[data-live]', b).textContent = 'Live · updating every 3s';
        if (!s.subtitle) $('[data-sub]', b).textContent = `${st.hostname} · ${st.os} · up ${fmtUptime(st.uptime)} - ${hv > 75 ? 'everything is running smoothly' : hv > 50 ? 'resources are getting busy' : 'server is under heavy load'}.`;
        const n = $('[data-hv]', b); if (n) { countUp(n, hv); setRing($('#' + gid, b), hv); }
      } else {
        const a = await jget('/api/accounts/me', 20000), p = a.plan || {}, u = a.usage || {};
        const dp = p.disk_mb ? pct(u.disk || 0, p.disk_mb * 1048576) : 0;
        $('[data-live]', b).textContent = `${p.name || 'No'} plan${p.price ? ' · ' + p.price : ''}`;
        if (!s.subtitle) $('[data-sub]', b).textContent = 'Everything for your websites, email and files in one place.';
        const n = $('[data-hv]', b); if (n) { n.textContent = Math.round(dp) + '%'; $('[data-hl]', b).textContent = 'Disk'; setRing($('#' + gid, b), dp, true); }
      }
    }};

  W.announce = {name: 'Customer announcement', desc: 'Write a message shown at the top of every customer home page, with a level and an optional expiry.',
    icon: 'hp-mega', admin: true, size: 'm', every: 0, pv: 'banner', link: null,
    async run(c) {
      const a = c.home.ann;
      c.body.innerHTML = `${a ? `<div class="hp-ann ${a.level === 'warn' ? 'warn' : ''} ${a.expired ? 'off' : ''}">${ic(a.level === 'warn' ? 'alert' : 'info')}<div>${mdLite(a.text)}</div></div>
        <div class="hp-meta">${a.expired ? '<span class="tag">Expired</span>' : '<span class="tag ok">Live for all customers</span>'}
          <span class="tag ${a.level === 'warn' ? 'warn' : 'blue'}">${a.level === 'warn' ? 'Warning' : 'Info'}</span>
          <span class="muted">${a.expires ? (a.expired ? 'Expired ' : 'Until ') + esc(fmtTime(a.expires)) : 'No expiry'}</span></div>`
        : `<div class="hp-empty">${ic('hp-mega')}<span>No announcement. Customers see nothing extra on their home page.</span></div>`}
        <div class="hp-row-btns"><button class="btn sm primary" data-ed>${ic('hp-mega')}${a ? 'Edit' : 'Write announcement'}</button>${a ? '<button class="btn sm" data-rm>Remove</button>' : ''}</div>`;
      $('[data-ed]', c.body).onclick = () => editAnnouncement(c);
      const rm = $('[data-rm]', c.body);
      if (rm) rm.onclick = async () => { if (!await confirmBox('Remove the announcement from every customer home page?', 'Remove')) return;
        await POST('/api/homepage/announcement', {text: ''}); c.home.ann = null; toast('Announcement removed'); c.rerun(); };
    }};
  function editAnnouncement(c) {
    const a = c.home.ann || {}, exp = a.expires && !a.expired ? new Date((a.expires - new Date().getTimezoneOffset() * 60) * 1000).toISOString().slice(0, 16) : '';
    modal({title: 'Customer announcement', okText: 'Publish', body: `<p class="muted" style="margin-top:0">Shown at the top of every customer home page. Supports **bold**, *italic*, \`code\`, lists and [links](https://example.com).</p>
      <label>Message<textarea name="text" rows="5" maxlength="1000" placeholder="Scheduled maintenance on Sunday 02:00-03:00 UTC.">${esc(a.text || '')}</textarea></label>
      <div class="row2"><label>Level<select name="level"><option value="info">Info</option><option value="warn" ${a.level === 'warn' ? 'selected' : ''}>Warning (cannot be dismissed)</option></select></label>
      <label>Expires (optional)<input type="datetime-local" name="expires" value="${exp}"></label></div>`,
    onOk: async (r) => {
      const f = formData(r), t = f.expires ? Math.floor(new Date(f.expires).getTime() / 1000) : 0;
      const j = await POST('/api/homepage/announcement', {text: f.text, level: f.level, expires: t});
      c.home.ann = j.data; toast(j.msg); c.rerun();
    }});
  }

  W.quick = {name: 'Quick actions', desc: 'Shortcuts you choose: create a website, database or mailbox, or jump to any page in the panel.',
    icon: 'bolt', size: 'full', every: 0, pv: 'tiles',
    fields: [{k: 'actions', label: 'Shortcuts', type: 'checks', opts: (c) => actionCatalog(c.role).map((x) => [x.key, x.label])},
      {k: 'style', label: 'Style', type: 'select', opts: [['tiles', 'Tiles'], ['list', 'Compact list']]}],
    defaults: (role) => ({actions: QA_DEFAULT[role] || QA_DEFAULT.customer, style: 'tiles'}),
    async run(c) {
      const cat = actionCatalog(c.role), items = c.s.actions.map((k) => cat.find((x) => x.key === k)).filter(Boolean);
      c.body.innerHTML = items.length ? `<div class="${c.s.style === 'list' ? 'hp-qlist' : 'qa-row hp-qa'}">${items.map((x, i) =>
        `<button class="qa" data-qa="${i}"><span class="qi">${ic(x.icon)}</span><span>${esc(x.label)}</span></button>`).join('')}</div>`
        : `<div class="hp-empty">${ic('bolt')}<span>No shortcuts picked. Open the widget settings to choose some.</span></div>`;
      $$('[data-qa]', c.body).forEach((btn) => { btn.onclick = () => { if (!c.home.edit) items[btn.dataset.qa].run(); }; });
    }};

  const METRICS = {cpu: ['cpu', 'CPU'], mem: ['activity', 'Memory'], disk: ['hdd', 'Disk'], load: ['server', 'Load'], net: ['arrow', 'Network']};
  W.stats = {name: 'Server stats', desc: 'Live CPU, memory, disk, load and network with sparklines, updated every 3 seconds.',
    icon: 'cpu', admin: true, size: 'full', every: 3, pv: 'spark',
    fields: [{k: 'metrics', label: 'Show', type: 'checks', opts: Object.entries(METRICS).map(([k, v]) => [k, v[1]])},
      {k: 'range', label: 'Chart time range', type: 'select', opts: [['1m', 'Last minute'], ['5m', 'Last 5 minutes'], ['15m', 'Last 15 minutes']]}],
    defaults: () => ({metrics: ['cpu', 'mem', 'disk', 'load', 'net'], range: '1m'}),
    async run(c) {
      const s = await stats(), h = feed.h, n = RANGE_N[c.s.range] || 20, col = colors(), ms = c.s.metrics.filter((m) => METRICS[m]);
      if (!c.state.built) {
        c.body.innerHTML = ms.length ? `<div class="hp-tiles">${ms.map((m) => `<div class="hp-tile"><div class="hp-tile-h">${ic(METRICS[m][0])}${METRICS[m][1]}<span class="sp"></span><small data-x="${m}"></small></div>
          <div class="hp-big"><span data-v="${m}">0</span><small data-u="${m}"></small></div><small class="muted hp-sub" data-s="${m}"></small><canvas class="hp-spark" data-c="${m}"></canvas></div>`).join('')}</div>`
          : `<div class="hp-empty">${ic('cpu')}<span>No metrics picked.</span></div>`;
        c.state.built = true;
      }
      const root = rootDisk(s), q = (a, m) => $(`[data-${a}="${m}"]`, c.body), set = (a, m, t) => { const e = q(a, m); if (e) e.textContent = t; };
      const up = h.up.slice(-1)[0] || 0, dn = h.dn.slice(-1)[0] || 0;
      const vals = {cpu: [Math.round(s.cpu.percent), '%', `${s.cpu.cores} cores`, `Load ${s.cpu.load.map((x) => x.toFixed(2)).join(' · ')}`],
        mem: [Math.round(s.mem.percent), '%', fmtBytes(s.mem.total), `${fmtBytes(s.mem.used)} used`],
        disk: [Math.round(root.percent), '%', root.mount, `${fmtBytes(root.used)} of ${fmtBytes(root.total)}`],
        load: [s.cpu.load[0].toFixed(2), '', `${s.cpu.cores} cores`, `${Math.round(s.cpu.load[0] / Math.max(1, s.cpu.cores) * 100)}% of capacity`],
        net: [fmtBytes(dn).split(' ')[0], fmtBytes(dn).split(' ')[1] + '/s down', '', `${fmtBytes(up)}/s up`]};
      ms.forEach((m) => {
        const [v, u, x, sub] = vals[m]; set('v', m, v); set('u', m, u); set('x', m, x); set('s', m, sub);
        const cv = q('c', m); if (!cv) return;
        if (m === 'net') lines(cv, [h.dn.slice(-n), h.up.slice(-n)], [col.accent, col.violet]);
        else lines(cv, [h[m].slice(-n)], [{cpu: col.accent, mem: col.violet, disk: col.orange, load: col.green}[m]], {max: 100});
      });
    }};

  W.traffic = {name: 'Network and disk I/O', desc: 'Live network and disk throughput charts.', icon: 'activity', admin: true, size: 'm', every: 3, pv: 'spark',
    fields: [{k: 'show', label: 'Charts', type: 'select', opts: [['both', 'Network and disk I/O'], ['net', 'Network only'], ['io', 'Disk I/O only']]},
      {k: 'range', label: 'Time range', type: 'select', opts: [['1m', 'Last minute'], ['5m', 'Last 5 minutes'], ['15m', 'Last 15 minutes']]}],
    defaults: () => ({show: 'both', range: '5m'}),
    async run(c) {
      await stats();
      const h = feed.h, n = RANGE_N[c.s.range] || 100, col = colors(), sh = c.s.show;
      if (!c.state.built) {
        c.body.innerHTML = `${sh !== 'io' ? `<div class="hp-chart"><div class="hp-chart-h"><b>Network</b><span data-nv></span></div><canvas class="hp-cv" data-net></canvas></div>` : ''}
          ${sh !== 'net' ? `<div class="hp-chart"><div class="hp-chart-h"><b>Disk I/O</b><span data-iv></span></div><canvas class="hp-cv" data-io></canvas></div>` : ''}`;
        c.state.built = true;
      }
      const lab = (m) => fmtBytes(m) + '/s', last = (a) => a.slice(-1)[0] || 0;
      const nv = $('[data-nv]', c.body), iv = $('[data-iv]', c.body);
      if (nv) { nv.innerHTML = `<span class="hp-k a">${ic('down')}${fmtBytes(last(h.dn))}/s</span><span class="hp-k v">${ic('up')}${fmtBytes(last(h.up))}/s</span>`;
        lines($('[data-net]', c.body), [h.dn.slice(-n), h.up.slice(-n)], [col.accent, col.violet], {grid: true, label: lab}); }
      if (iv) { iv.innerHTML = `<span class="hp-k g">R ${fmtBytes(last(h.rd))}/s</span><span class="hp-k o">W ${fmtBytes(last(h.wr))}/s</span>`;
        lines($('[data-io]', c.body), [h.rd.slice(-n), h.wr.slice(-n)], [col.green, col.orange], {grid: true, label: lab}); }
    }};

  W.sysinfo = {name: 'System info', desc: 'Hostname, operating system, kernel, processor, uptime and swap.', icon: 'server', admin: true, size: 's', every: 30, pv: 'kv',
    async run(c) {
      const s = await stats();
      c.body.innerHTML = `<div class="kv hp-kv"><span>Hostname</span><span>${esc(s.hostname)}</span><span>System</span><span>${esc(s.os)}</span>
        <span>Kernel</span><span>${esc(s.kernel)}</span><span>Processor</span><span>${esc(s.cpu.model)} x ${s.cpu.cores}</span>
        <span>Uptime</span><span>${fmtUptime(s.uptime)}</span><span>Memory</span><span>${fmtBytes(s.mem.total)}</span>
        <span>Swap</span><span>${fmtBytes(s.swap.used)} / ${fmtBytes(s.swap.total)}</span></div>`;
    }};

  W.storage = {name: 'Storage', desc: 'Usage of every mounted disk.', icon: 'hdd', admin: true, size: 's', every: 30, pv: 'bars',
    async run(c) {
      const s = await stats();
      c.body.innerHTML = s.disks.length ? s.disks.map((d) => `<div class="hp-meter"><div class="hp-meter-h"><b>${esc(d.mount)}</b><span class="muted">${fmtBytes(d.used)} / ${fmtBytes(d.total)}</span></div>${bar(d.percent)}</div>`).join('')
        : `<div class="hp-empty">${ic('hdd')}<span>No disks reported.</span></div>`;
    }};

  W.counts = {name: 'At a glance', desc: 'Websites running and stopped, SSL coverage, databases, mailboxes, FTP and cron counts.', icon: 'grid', size: 's', every: 30, pv: 'kv', link: ['#sites', 'Websites'],
    async run(c) {
      const s = await jget('/api/dashboard/stats', 2500), n = s.counts;
      let svc = '';
      if (isAdmin()) {
        const sv = await jget('/api/services/', 60000).catch(() => null);
        if (sv) svc = `<span>Services running</span><span>${sv.filter((x) => x.state === 'active').length} of ${sv.length}</span>`;
      }
      c.body.innerHTML = `<div class="hp-duo"><div><b>${n.running}</b><small>${ic('play')}Running</small></div><div><b>${n.stopped}</b><small>${ic('pause')}Stopped</small></div></div>
        <div class="mini"><span>Websites</span><span>${n.sites}</span><span>SSL secured</span><span>${n.ssl} of ${n.sites}</span><span>Databases</span><span>${n.databases}</span>
        <span>Mailboxes</span><span>${n.mailboxes}</span><span>FTP accounts</span><span>${n.ftp}</span><span>Cron jobs</span><span>${n.cron}</span>
        ${isAdmin() ? `<span>Firewall rules</span><span>${n.firewall}</span><span>Customers</span><span>${n.customers}</span>${svc}` : ''}</div>`;
    }};

  W.procs = {name: 'Top processes', desc: 'The busiest processes by memory or CPU.', icon: 'list', admin: true, size: 'l', every: 10, pv: 'list',
    fields: [{k: 'count', label: 'Rows', type: 'number', min: 3, max: 25}, {k: 'sort', label: 'Sort by', type: 'select', opts: [['mem', 'Memory'], ['cpu', 'CPU']]}],
    defaults: () => ({count: 8, sort: 'mem'}),
    async run(c) {
      const p = (await jget('/api/dashboard/processes', 4000)).slice().sort((a, b) => b[c.s.sort] - a[c.s.sort]).slice(0, c.s.count);
      c.body.innerHTML = `<div class="tbl-wrap hp-tbl"><table><tr><th>PID</th><th>Name</th><th>User</th><th>CPU</th><th>Memory</th></tr>${p.map((x) =>
        `<tr><td class="num">${x.pid}</td><td><b>${esc(x.name)}</b></td><td class="muted">${esc(x.user)}</td><td>${segBar(x.cpu)}</td><td>${fmtBytes(x.mem)}</td></tr>`).join('')}</table></div>`;
    }};

  const PLAN_ITEMS = {sites: ['globe', 'Websites', 'sites', 'max_sites'], dbs: ['db', 'Databases', 'dbs', 'max_dbs'], mail: ['inbox', 'Mailboxes', 'mail', 'max_mail'],
    ftp: ['upload', 'FTP accounts', 'ftp', 'max_ftp'], cron: ['clock', 'Cron jobs', 'cron', 'max_cron'], disk: ['hdd', 'Disk space']};
  W.plan = {name: 'Plan usage', desc: 'Websites, databases, mailboxes, FTP, cron and disk used against your hosting plan.', icon: 'tag', only: 'customer', size: 'full', every: 60, pv: 'bars',
    fields: [{k: 'show', label: 'Show', type: 'checks', opts: Object.entries(PLAN_ITEMS).map(([k, v]) => [k, v[1]])}],
    defaults: () => ({show: ['sites', 'dbs', 'mail', 'ftp', 'cron', 'disk']}),
    async run(c) {
      let p, u;
      if (isAdmin()) { p = {max_sites: 10, max_dbs: 20, max_mail: 50, max_ftp: 10, max_cron: 10, disk_mb: 51200}; u = {sites: 3, dbs: 7, mail: 12, ftp: 2, cron: 4, disk: 18e9}; }
      else { const a = await jget('/api/accounts/me', 20000); p = a.plan || {}; u = a.usage || {}; }
      c.body.innerHTML = `${isAdmin() ? '<div class="hp-note-s">Preview with sample numbers: each customer sees their own plan.</div>' : ''}<div class="hp-plan">${c.s.show.filter((k) => PLAN_ITEMS[k]).map((k) => {
        const [icon, label, uk, mk] = PLAN_ITEMS[k];
        const used = k === 'disk' ? u.disk || 0 : u[uk] || 0, max = k === 'disk' ? (p.disk_mb || 0) * 1048576 : p[mk] || 0, f = k === 'disk' ? fmtBytes : (x) => x;
        return `<div class="hp-pl"><div class="hp-pl-h"><span class="ico">${ic(icon)}</span>${label}</div><div class="hp-big">${k === 'disk' ? fmtBytes(used) : used}<small>of ${f(max)}</small></div>${bar(pct(used, max))}</div>`;
      }).join('')}</div>`;
    }};

  W.resources = {name: 'Resource usage', desc: 'CPU, memory, processes, bandwidth and inodes against your limits (admins: busiest customers).', icon: 'activity', size: 'm', every: 30, pv: 'bars', link: ['#resources', 'Details'],
    fields: [{k: 'count', label: 'Customers to list (admin)', type: 'number', min: 3, max: 20}],
    defaults: () => ({count: 5}),
    async run(c) {
      const col = colors();
      if (isAdmin()) {
        const o = await jget('/api/resources/overview', 20000);
        const rows = (o.customers || []).slice().sort((a, b) => (b.usage?.cpu || 0) - (a.usage?.cpu || 0)).slice(0, c.s.count);
        c.body.innerHTML = list(rows.map((r) => {
          const l = r.limits || {}, u = r.usage || {}, mp = pct(u.mem || 0, (l.mem_mb || 0) * 1048576), cp = pct(u.cpu || 0, (l.cpu_cores || 1) * 100);
          return `<div class="hp-li"><span class="hp-ico">${ic('user')}</span><div class="hp-li-m"><b>${esc(r.username)}</b><small class="muted">${esc(r.plan || '')}${r.hits24 && (r.hits24.cpu || r.hits24.memory) ? ' · limits hit today' : ''}</small>
            <div class="hp-two"><span>CPU ${Math.round(cp)}%</span>${bar(cp)}<span>RAM ${Math.round(mp)}%</span>${bar(mp)}</div></div></div>`;
        }), 'users', 'No customers yet.');
        return;
      }
      const r = await jget('/api/resources/me', 20000), l = r.limits || {}, u = r.usage || {};
      const items = [['CPU', pct(u.cpu || 0, (l.cpu_cores || 1) * 100), `${(u.cpu || 0).toFixed(1)}% of ${l.cpu_cores || 1} core${l.cpu_cores === 1 ? '' : 's'}`],
        ['Memory', pct(u.mem || 0, (l.mem_mb || 0) * 1048576), `${fmtBytes(u.mem || 0)} of ${fmtBytes((l.mem_mb || 0) * 1048576)}`],
        ['Processes', pct(u.procs || 0, l.max_procs || 0), `${u.procs || 0} of ${l.max_procs || 0}`]];
      if (l.bandwidth_gb) items.push(['Bandwidth', pct(u.bw || 0, l.bandwidth_gb * 1073741824), `${fmtBytes(u.bw || 0)} of ${l.bandwidth_gb} GB this month`]);
      if (l.inodes) items.push(['Files (inodes)', pct(u.inodes || 0, l.inodes), `${(u.inodes || 0).toLocaleString()} of ${l.inodes.toLocaleString()}`]);
      c.body.innerHTML = `${items.map(([k, p, t]) => `<div class="hp-meter"><div class="hp-meter-h"><b>${k}</b><span class="muted">${esc(t)}</span></div>${bar(p)}</div>`).join('')}
        <canvas class="hp-spark tall" data-rc></canvas>${(r.events || []).length ? `<div class="hp-note-s warn">${ic('alert')}${esc(r.events[0].detail)}</div>` : ''}`;
      const pts = (r.history?.points || []).slice(-60);
      lines($('[data-rc]', c.body), [pts.map((x) => x.cpu)], [col.accent], {max: Math.max(100, ...pts.map((x) => x.cpu))});
    }};

  W.sites = {name: 'My websites', desc: 'Your websites with status, SSL and a link to each site.', icon: 'globe', size: 'l', every: 60, pv: 'list', link: ['#sites', 'Manage'],
    fields: [{k: 'count', label: 'Rows', type: 'number', min: 3, max: 50}, {k: 'filter', label: 'Show', type: 'select', opts: [['all', 'All websites'], ['active', 'Active only'], ['stopped', 'Stopped only'], ['nossl', 'Without SSL']]}],
    defaults: () => ({count: 8, filter: 'all'}),
    async run(c) {
      const f = c.s.filter, all = await jget('/api/sites/', 15000);
      const rows = all.filter((s) => f === 'all' || (f === 'active' && s.enabled) || (f === 'stopped' && !s.enabled) || (f === 'nossl' && !s.ssl)).slice(0, c.s.count);
      const hl = views.sitehealth ? (s) => `#sitehealth?site=${s.id}` : null;
      c.body.innerHTML = rows.length ? `<div class="tbl-wrap hp-tbl"><table><tr><th>Website</th><th>Type</th><th>SSL</th><th>Status</th><th></th></tr>${rows.map((s) => `<tr>
        <td><div class="name-cell"><span class="ni">${s.type === 'php' ? logo('php') : s.type === 'proxy' ? logo('nodejs') : ic('globe')}</span><div>
          <a href="http${s.ssl ? 's' : ''}://${esc(s.domain)}" target="_blank" rel="noopener noreferrer"><b>${esc(s.domain)}</b></a>${isAdmin() && s.owner ? `<br><small class="muted">${esc(s.owner)}</small>` : ''}</div></div></td>
        <td>${s.type === 'php' ? `<span class="tag blue">PHP ${esc(s.php)}</span>` : s.type === 'proxy' ? '<span class="tag violet">App</span>' : '<span class="tag">Static</span>'}</td>
        <td>${s.ssl ? `<span class="tag ok">${ic('lock')}Secured</span>` : '<span class="tag warn">No SSL</span>'}</td>
        <td>${pill(s.enabled, 'Active', 'Stopped')}</td><td class="acts">${hl ? `<a class="link" href="${hl(s)}">Health</a>` : '<a class="link" href="#sites">Manage</a>'}</td></tr>`).join('')}</table></div>`
        : `<div class="hp-empty">${ic('globe')}<span>${all.length ? 'No websites match this filter.' : 'No websites yet. Use Create new to add your first site.'}</span></div>`;
    }};

  W.installs = {name: 'Recent installs', desc: 'Apps installed with the App Installer and their status.', icon: 'box', size: 'm', every: 60, pv: 'list', link: ['#installer', 'Installer'],
    fields: [{k: 'count', label: 'Rows', type: 'number', min: 3, max: 20}], defaults: () => ({count: 5}),
    async run(c) {
      const rows = (await jget('/api/installer/', 15000)).slice(0, c.s.count);
      c.body.innerHTML = list(rows.map((r) => `<div class="hp-li"><span class="hp-ico">${ic('box')}</span><div class="hp-li-m"><b>${esc(r.name || r.app)}</b>
        <small class="muted">${r.url && /^https?:\/\//.test(r.url) ? `<a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">${esc(r.url)}</a>` : esc(r.domain || '')} · ${esc(ago(r.created))}</small></div>
        <span class="tag ${r.status === 'installed' ? 'ok' : r.status === 'failed' ? 'bad' : 'warn'}">${esc(r.status)}</span></div>`), 'box', 'No apps installed yet.');
    }};

  W.monitors = {name: 'Uptime monitors', desc: 'Status, response time and recent checks of your uptime monitors.', icon: 'activity', size: 'm', every: 30, pv: 'list', link: ['#monitor', 'Monitors'],
    fields: [{k: 'ids', label: 'Monitors (none ticked = all)', type: 'checks', opts: async () => ((await jget('/api/monitor/', 10000)).checks || []).map((m) => [m.id, m.name])},
      {k: 'count', label: 'At most', type: 'number', min: 3, max: 30}],
    defaults: () => ({ids: [], count: 6}),
    async run(c) {
      const d = await jget('/api/monitor/', 10000), ids = c.s.ids;
      const rows = (d.checks || []).filter((m) => !ids.length || ids.includes(m.id)).slice(0, c.s.count);
      const up = rows.filter((m) => m.status === 'up').length;
      c.body.innerHTML = rows.length ? `<div class="hp-meta"><span class="tag ${up === rows.length ? 'ok' : 'bad'}">${up} of ${rows.length} up</span></div>` + list(rows.map((m) => `<div class="hp-li">
        <span class="hp-dot ${m.status === 'up' ? 'ok' : m.status === 'down' ? 'bad' : ''}"></span><div class="hp-li-m"><b>${esc(m.name)}</b>
        <small class="muted">${m.uptime24 != null ? m.uptime24 + '% 24h · ' : ''}${m.last_ms ? m.last_ms + ' ms' : 'not checked yet'}${m.ssl_days ? ` · SSL ${m.ssl_days} d` : ''}</small></div>
        <span class="hp-hist">${(m.recent || []).slice(-24).map((r) => `<i class="${r.ok ? 'ok' : 'bad'}" title="${esc(fmtTime(r.time))}: ${r.code || 'error'}"></i>`).join('')}</span></div>`), 'activity', '')
        : `<div class="hp-empty">${ic('activity')}<span>No monitors yet. Add one on the Uptime page.</span></div>`;
    }};

  W.security = {name: 'Security score', desc: 'Server security checklist and panel hardening scores with the most important fixes.', icon: 'shield', admin: true, size: 's', every: 300, pv: 'ring', link: ['#security-center', 'Open'],
    fields: [{k: 'source', label: 'Score', type: 'select', opts: [['both', 'Server and panel'], ['server', 'Server checklist'], ['panel', 'Panel security']]}],
    defaults: () => ({source: 'both'}),
    async run(c) {
      const src = c.s.source, parts = [];
      if (src !== 'panel') parts.push(['Server', await jget('/api/secext/checklist', 60000).catch(() => null)]);
      if (src !== 'server') parts.push(['Panel', await jget('/api/panelsec/admin/audit', 60000).catch(() => null)]);
      const ok = parts.filter(([, d]) => d);
      if (!ok.length) throw new Error('Security checks are not available');
      const fails = ok.flatMap(([, d]) => d.items.filter((i) => !i.ok)).sort((a, b) => b.weight - a.weight).slice(0, 3);
      c.body.innerHTML = `<div class="hp-rings">${ok.map(([l, d], i) => `<div class="health sm">${ring(`sr-${c.w.id}-${i}`, d.score)}<div class="hv"><div><b>${d.score}</b><small>${l}</small></div></div></div>`).join('')}</div>
        ${fails.length ? list(fails.map((f) => `<div class="hp-li"><span class="hp-dot bad"></span><div class="hp-li-m"><b>${esc(f.label)}</b><small class="muted">${esc(f.detail)}</small></div>${hashOk(f.fix) ? `<a class="link" href="${esc(f.fix)}">Fix</a>` : ''}</div>`), 'shield', '')
          : `<div class="hp-empty">${ic('check')}<span>Every check passes.</span></div>`}`;
    }};

  W.backups = {name: 'Backups', desc: 'When the last backup ran and when the next scheduled one runs.', icon: 'archive', size: 's', every: 120, pv: 'kv', link: ['#acctbackup', 'Backups'],
    async run(c) {
      const [ab, sch, bk] = await Promise.all([jget('/api/acctbackup/', 30000).catch(() => null), jget('/api/acctbackup/schedules', 30000).catch(() => []),
        jget('/api/backups/', 30000).catch(() => null)]);
      if (!ab && !bk) throw new Error('Backups are not available');
      const arch = (ab?.archives || []).slice().sort((a, b) => b.created - a.created)[0];
      const item = (bk?.items || [])[0];
      const last = Math.max(arch?.created || 0, item?.time || 0);
      const nexts = (sch || []).filter((s) => s.enabled).map((s) => [nextRun(s), `${s.kind_label || s.kind} · ${s.freq}`]);
      if (isAdmin() && bk?.conf?.enabled) nexts.push([nextRun({freq: bk.conf.freq, at: bk.conf.time, dow: 6}), `Sites and databases · ${bk.conf.freq}`]);
      const nx = nexts.filter((x) => x[0]).sort((a, b) => a[0] - b[0])[0];
      const stale = !last || Date.now() / 1000 - last > 7 * 86400;
      c.body.innerHTML = `<div class="hp-duo"><div><b class="${stale ? 'hp-bad' : ''}">${last ? esc(relTime(last)) : 'Never'}</b><small>${ic('archive')}Last backup</small></div>
        <div><b>${nx ? esc(fmtDate(nx[0])) : 'None'}</b><small>${ic('clock')}Next scheduled</small></div></div>
        <div class="mini"><span>Last archive</span><span>${arch ? esc(arch.kind_label || arch.kind) + ' · ' + fmtBytes(arch.size) : 'none'}</span>
        <span>Next run</span><span>${nx ? esc(fmtTime(nx[0]).replace(/:\d\d$/, '')) : 'no schedule'}</span>${nx ? `<span>Schedule</span><span>${esc(nx[1])}</span>` : ''}
        <span>Stored</span><span>${fmtBytes((ab?.total || 0) + (bk?.total || 0))}</span></div>
        ${stale ? `<div class="hp-note-s warn">${ic('alert')}${last ? 'No backup in the last 7 days.' : 'No backups yet.'} <a href="#acctbackup">Set up a schedule</a></div>` : ''}`;
    }};

  const logRow = (l, unread) => `<div class="hp-li ${unread ? 'unread' : ''}"><span class="hp-dot ${/fail|delete|down|denied|error|limit|suspend/.test(l.action) ? 'bad' : /create|add|install|enable|up$|login$/.test(l.action) ? 'ok' : ''}"></span>
    <div class="hp-li-m"><b>${esc(l.action.replace(/_/g, ' '))}</b><small class="muted">${esc(l.detail)}</small></div><small class="muted hp-when">${esc(relTime(l.time))}</small></div>`;
  W.activity = {name: 'Recent activity', desc: 'The newest entries of the activity log.', icon: 'list', size: 'm', every: 30, pv: 'list', link: ['#logs', 'All'],
    fields: [{k: 'count', label: 'Rows', type: 'number', min: 3, max: 30}, {k: 'filter', label: 'Only actions containing (optional)', type: 'text', ph: 'site, login, backup'}],
    defaults: () => ({count: 8, filter: ''}),
    async run(c) {
      const q = (c.s.filter || '').toLowerCase(), logs = (await jget('/api/settings/logs', 10000)).filter((l) => !q || (l.action + ' ' + l.detail).toLowerCase().includes(q));
      c.body.innerHTML = list(logs.slice(0, c.s.count).map((l) => logRow(l)), 'list', 'No activity yet.');
    }};
  const ALERT_RE = /fail|down|denied|limit|alert|suspend|error|new_ip|warn|expire|blocked|ban/;
  W.notifs = {name: 'Notifications', desc: 'Alerts such as failed logins, monitors going down and limits reached, with unread markers.', icon: 'bell', size: 's', every: 30, pv: 'list',
    fields: [{k: 'count', label: 'Rows', type: 'number', min: 3, max: 20}], defaults: () => ({count: 6}),
    async run(c) {
      const seen = (() => { try { return +localStorage.getItem('ec_seen') || 0; } catch (e) { return 0; } })();
      const logs = (await jget('/api/settings/logs', 10000)).filter((l) => ALERT_RE.test(l.action)).slice(0, c.s.count);
      const unread = logs.filter((l) => l.time > seen).length;
      c.body.innerHTML = `<div class="hp-meta">${unread ? `<span class="tag bad">${unread} new</span><button class="link" data-read>Mark all read</button>` : '<span class="tag ok">All caught up</span>'}</div>` +
        list(logs.map((l) => logRow(l, l.time > seen)), 'bell', 'No alerts. Everything looks fine.');
      const r = $('[data-read]', c.body);
      if (r) r.onclick = () => { try { localStorage.setItem('ec_seen', Math.max(...logs.map((l) => l.time))); } catch (e) { /* ignore */ } $('#bell-btn .badge')?.remove(); c.rerun(); };
    }};

  W.email = {name: 'Email', desc: 'Mail domains, mailboxes, DKIM and storage at a glance.', icon: 'mail', size: 's', every: 120, pv: 'kv', link: ['#mail', 'Email'],
    async run(c) {
      const [doms, boxes] = await Promise.all([jget('/api/mail/domains', 30000), jget('/api/mail/mailboxes', 30000)]);
      const used = boxes.reduce((a, b) => a + (b.used || 0), 0), quota = boxes.reduce((a, b) => a + (b.quota_mb || 0) * 1048576, 0);
      c.body.innerHTML = `<div class="hp-duo"><div><b>${doms.length}</b><small>${ic('globe')}Domains</small></div><div><b>${boxes.length}</b><small>${ic('inbox')}Mailboxes</small></div></div>
        ${quota ? `<div class="hp-meter"><div class="hp-meter-h"><b>Storage</b><span class="muted">${fmtBytes(used)} of ${fmtBytes(quota)}</span></div>${bar(pct(used, quota))}</div>` : ''}
        ${list(doms.slice(0, 5).map((d) => `<div class="hp-li"><span class="hp-ico">${ic('mail')}</span><div class="hp-li-m"><b>${esc(d.domain)}</b><small class="muted">${d.mailboxes} mailbox${d.mailboxes === 1 ? '' : 'es'}</small></div>${d.dkim ? '<span class="tag ok">DKIM</span>' : '<span class="tag warn">No DKIM</span>'}</div>`), 'mail', 'No mail domains yet.')}`;
    }};

  W.disk = {name: 'Disk usage', desc: 'The folders taking the most space.', icon: 'folder', size: 'm', every: 300, pv: 'bars', link: ['#disk-usage', 'Explore'],
    fields: [{k: 'count', label: 'Folders', type: 'number', min: 3, max: 15}], defaults: () => ({count: 6}),
    async run(c) {
      const d = await jget('/api/domaintools/disk', 120000), rows = (d.children || []).slice().sort((a, b) => b.size - a.size).slice(0, c.s.count);
      c.body.innerHTML = rows.length ? rows.map((r) => `<div class="hp-meter"><div class="hp-meter-h"><b>${ic(r.dir ? 'folder' : 'file')}${esc(r.name)}</b><span class="muted">${fmtBytes(r.size)} · ${r.pct}%</span></div>
        <div class="hp-bar-m"><i style="width:${Math.min(100, +r.pct || 0)}%"></i></div></div>`).join('') + `<small class="muted">${(d.files || 0).toLocaleString()} files in ${(d.dirs || 0).toLocaleString()} folders</small>`
        : `<div class="hp-empty">${ic('folder')}<span>Nothing here yet.</span></div>`;
    }};

  W.claude = {name: 'Claude Code', desc: 'Recent Claude conversations and an Ask Claude box that opens a new request.', icon: 'hp-spark', size: 'm', every: 60, pv: 'text', link: ['#claude', 'Open'],
    fields: [{k: 'count', label: 'Recent conversations', type: 'number', min: 1, max: 10}], defaults: () => ({count: 4}),
    async run(c) {
      const d = await jget('/api/claudecode/', 20000), runs = (d.runs || []).slice(0, c.s.count), projects = d.projects || [];
      const keep = $('[data-ask]', c.body)?.value || '', keepP = $('[data-proj]', c.body)?.value;
      c.body.innerHTML = `<div class="hp-ask"><textarea data-ask rows="2" placeholder="Ask Claude to fix, build or explain something…">${esc(keep)}</textarea>
          <div class="hp-ask-f">${projects.length ? `<select data-proj>${projects.map((p) => `<option value="${esc(p.key)}">${esc(p.name)}</option>`).join('')}</select>` : ''}
          <button class="btn sm primary" data-go>${ic('arrow')}Ask Claude</button></div></div>
        ${!d.installed ? `<div class="hp-note-s warn">${ic('alert')}Claude Code is not installed yet.</div>` : ''}
        ${list(runs.map((r) => `<a class="hp-li" href="#claude"><span class="hp-dot ${r.status === 'done' || r.status === 'success' ? 'ok' : r.status === 'error' || r.status === 'failed' ? 'bad' : ''}"></span>
          <div class="hp-li-m"><b>${esc((r.prompt || '').slice(0, 90))}</b><small class="muted">${esc(r.project_name || r.project || '')} · ${esc(ago(r.created))}</small></div></a>`), 'hp-spark', 'No conversations yet.')}`;
      const ps = $('[data-proj]', c.body);
      if (ps) { const pre = keepP || (() => { try { return sessionStorage.getItem('cc-project'); } catch (e) { return ''; } })(); if (pre && projects.some((p) => p.key === pre)) ps.value = pre; }
      const go = () => {
        const t = $('[data-ask]', c.body).value.trim(); if (!t) { $('[data-ask]', c.body).focus(); return; }
        try { if (ps) sessionStorage.setItem('cc-project', ps.value); sessionStorage.setItem('cc-prefill', t); } catch (e) { /* ignore */ }
        location.hash = 'claude';
      };
      $('[data-go]', c.body).onclick = go;
      $('[data-ask]', c.body).onkeydown = (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) go(); };
    }};

  W.docs = {name: 'Help and docs', desc: 'Shortcuts to the help articles you choose.', icon: 'hp-help', size: 's', every: 0, pv: 'list', link: ['#docs', 'Help center'],
    fields: [{k: 'keys', label: 'Articles (none ticked = getting started)', type: 'checks', opts: async () => ((await jget('/api/docs/', 60000)).articles || []).map((a) => [a.key, a.title])}],
    defaults: () => ({keys: []}),
    async run(c) {
      const arts = (await jget('/api/docs/', 60000)).articles || [];
      const pick = c.s.keys.length ? c.s.keys.map((k) => arts.find((a) => a.key === k)).filter(Boolean) : arts.slice(0, 5);
      c.body.innerHTML = list(pick.map((a) => `<a class="hp-li" href="#docs?a=${encodeURIComponent(a.key)}"><span class="hp-ico">${ic('hp-help')}</span><div class="hp-li-m"><b>${esc(a.title)}</b><small class="muted">${esc(a.summary || a.category || '')}</small></div></a>`),
        'hp-help', 'No articles.');
    }};

  W.note = {name: 'Note', desc: 'Your own note with simple formatting: **bold**, *italic*, `code`, lists and https links.', icon: 'hp-note', size: 's', every: 0, pv: 'text',
    fields: [{k: 'text', label: 'Text', type: 'textarea', rows: 8, max: 4000}, {k: 'tone', label: 'Style', type: 'select', opts: [['plain', 'Plain'], ['info', 'Info'], ['warn', 'Warning']]}],
    defaults: () => ({text: '', tone: 'plain'}),
    async run(c) {
      c.body.innerHTML = c.s.text ? `<div class="hp-md tone-${esc(c.s.tone)}">${mdLite(c.s.text)}</div>`
        : `<div class="hp-empty">${ic('hp-note')}<span>Empty note. Open the widget settings to write something.</span></div>`;
    }};

  W.links = {name: 'Bookmarks', desc: 'Your own links to other sites (https only).', icon: 'hp-link', size: 's', every: 0, pv: 'list',
    fields: [{k: 'links', label: 'One link per line: Title | https://address', type: 'links'}], defaults: () => ({links: []}),
    async run(c) {
      const ls = c.s.links.filter((l) => /^https:\/\//.test(l.url));
      c.body.innerHTML = list(ls.map((l) => `<a class="hp-li" href="${esc(l.url)}" target="_blank" rel="noopener noreferrer"><span class="hp-ico">${ic('hp-link')}</span>
        <div class="hp-li-m"><b>${esc(l.title)}</b><small class="muted">${esc(l.url.replace(/^https:\/\//, '').slice(0, 60))}</small></div>${ic('forward')}</a>`), 'hp-link', 'No bookmarks yet. Add some in the widget settings.');
    }};

  W.clock = {name: 'Clock', desc: 'Your local time, another time zone and the server clock.', icon: 'clock', size: 's', every: 1, pv: 'clock', noRefresh: true,
    fields: [{k: 'tz', label: 'Time zone (empty = this device)', type: 'tz'}, {k: 'seconds', label: 'Show seconds', type: 'bool'}, {k: 'server', label: 'Show the server clock (UTC)', type: 'bool'}],
    defaults: () => ({tz: '', seconds: false, server: true}),
    every_fn: (s) => (s.seconds ? 1 : 15),
    async run(c) {
      const now = new Date(), opt = {hour: '2-digit', minute: '2-digit', ...(c.s.seconds ? {second: '2-digit'} : {})};
      let tz = c.s.tz || undefined, t, dt;
      try { t = now.toLocaleTimeString([], {...opt, timeZone: tz}); dt = now.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long', timeZone: tz}); } catch (e) { tz = undefined; t = now.toLocaleTimeString([], opt); dt = now.toLocaleDateString(); }
      const srv = new Date(now.getTime() + c.home.skew * 1000);
      c.body.innerHTML = `<div class="hp-clock"><b>${esc(t)}</b><span>${esc(dt)}</span><small class="muted">${esc(tz || Intl.DateTimeFormat().resolvedOptions().timeZone || 'Local time')}</small></div>
        ${c.s.server ? `<div class="mini"><span>Server (UTC)</span><span>${esc(srv.toLocaleTimeString([], {...opt, timeZone: 'UTC'}))}</span><span>Clock difference</span><span>${Math.abs(c.home.skew) < 2 ? 'in sync' : Math.round(c.home.skew) + ' s'}</span></div>` : ''}`;
    }};

  const ORDER = ['welcome', 'announce', 'quick', 'stats', 'traffic', 'sysinfo', 'storage', 'counts', 'procs', 'plan', 'resources', 'sites', 'installs', 'monitors',
    'security', 'backups', 'activity', 'notifs', 'email', 'disk', 'claude', 'docs', 'note', 'links', 'clock'];
  const allowed = (type, role) => W[type] && !(W[type].admin && role !== 'admin') && !(W[type].only && W[type].only !== role);
  const PV = {
    hero: '<rect x="4" y="6" width="112" height="44" rx="8" class="f"/><rect x="12" y="16" width="50" height="7" rx="3" class="s"/><rect x="12" y="29" width="66" height="5" rx="2" class="m"/><circle cx="96" cy="28" r="13" class="r"/>',
    banner: '<rect x="4" y="16" width="112" height="28" rx="7" class="f"/><circle cx="18" cy="30" r="5" class="s"/><rect x="30" y="25" width="70" height="5" rx="2" class="m"/><rect x="30" y="33" width="44" height="4" rx="2" class="m"/>',
    tiles: '<rect x="4" y="10" width="34" height="18" rx="5" class="f"/><rect x="43" y="10" width="34" height="18" rx="5" class="f"/><rect x="82" y="10" width="34" height="18" rx="5" class="f"/><rect x="4" y="33" width="34" height="18" rx="5" class="f"/><rect x="43" y="33" width="34" height="18" rx="5" class="f"/><rect x="82" y="33" width="34" height="18" rx="5" class="f"/>',
    spark: '<path d="M4 46 L20 38 L34 41 L50 24 L64 30 L80 16 L96 26 L116 12 L116 54 L4 54 Z" class="a"/><path d="M4 46 L20 38 L34 41 L50 24 L64 30 L80 16 L96 26 L116 12" class="l"/>',
    bars: '<rect x="6" y="12" width="108" height="6" rx="3" class="f"/><rect x="6" y="12" width="70" height="6" rx="3" class="s"/><rect x="6" y="27" width="108" height="6" rx="3" class="f"/><rect x="6" y="27" width="40" height="6" rx="3" class="s"/><rect x="6" y="42" width="108" height="6" rx="3" class="f"/><rect x="6" y="42" width="92" height="6" rx="3" class="s"/>',
    list: '<circle cx="12" cy="14" r="4" class="s"/><rect x="22" y="11" width="70" height="6" rx="3" class="m"/><circle cx="12" cy="30" r="4" class="s"/><rect x="22" y="27" width="84" height="6" rx="3" class="m"/><circle cx="12" cy="46" r="4" class="s"/><rect x="22" y="43" width="56" height="6" rx="3" class="m"/>',
    kv: '<rect x="6" y="11" width="40" height="5" rx="2" class="m"/><rect x="66" y="11" width="48" height="5" rx="2" class="s"/><rect x="6" y="25" width="34" height="5" rx="2" class="m"/><rect x="74" y="25" width="40" height="5" rx="2" class="s"/><rect x="6" y="39" width="44" height="5" rx="2" class="m"/><rect x="60" y="39" width="54" height="5" rx="2" class="s"/>',
    ring: '<circle cx="34" cy="30" r="18" class="t"/><path d="M34 12 A18 18 0 1 1 17 36" class="rl"/><rect x="64" y="20" width="50" height="5" rx="2" class="m"/><rect x="64" y="32" width="36" height="5" rx="2" class="m"/>',
    text: '<rect x="6" y="10" width="100" height="5" rx="2" class="m"/><rect x="6" y="21" width="108" height="5" rx="2" class="m"/><rect x="6" y="32" width="80" height="5" rx="2" class="m"/><rect x="6" y="43" width="94" height="5" rx="2" class="m"/>',
    clock: '<circle cx="60" cy="30" r="22" class="t"/><path d="M60 30 L60 16 M60 30 L70 36" class="l"/>',
  };
  const preview = (k) => `<svg viewBox="0 0 120 60" class="hp-pv" aria-hidden="true">${PV[k] || PV.text}</svg>`;

  // ------------------------------------------------------------------ the view
  views.dashboard = async (el) => {
    const H = {layout: null, role: isAdmin() ? 'admin' : 'customer', myRole: isAdmin() ? 'admin' : 'customer', target: 'me', source: 'builtin', ann: null,
      skew: 0, edit: false, insts: new Map(), saveT: null, status: '', dragging: false, defaults: null, alive: true};
    el.innerHTML = `<div class="hp"><div class="hp-annbox"></div><div class="hp-bar" hidden></div><div class="hp-grid">
      <div class="hp-w full"><div class="sk" style="height:170px;border-radius:20px"></div></div>${'<div class="hp-w s"><div class="sk" style="height:150px"></div></div>'.repeat(3)}</div></div>`;
    let me;
    try { me = await jget('/api/homepage/me'); } catch (e) {
      el.innerHTML = `<div class="card hp-err">${ic('alert')}<div><b>Could not load your home page</b><small>${esc(e.message)}</small></div><button class="btn sm" id="hp-retry">Retry</button></div>`;
      $('#hp-retry', el).onclick = () => route(); return;
    }
    H.layout = me.layout; H.source = me.source; H.ann = me.announcement; H.skew = me.server_time - Date.now() / 1000; H.maxW = me.max_widgets || 40;
    const grid = $('.hp-grid', el), barEl = $('.hp-bar', el), annBox = $('.hp-annbox', el);

    // ---- polling: only visible widgets, never while the tab is hidden
    const io = new IntersectionObserver((ents) => ents.forEach((e) => {
      const it = H.insts.get(e.target.dataset.id); if (!it) return;
      it.visible = e.isIntersecting;
      if (it.visible && !it.loaded && !it.busy && !document.hidden) runInst(it);
    }), {rootMargin: '120px'});
    const every = (it) => (it.def.every_fn ? it.def.every_fn(it.ctx.s) : (it.ctx.s.refresh || it.def.every || 0));
    async function runInst(it) {
      if (it.busy || !H.alive) return;
      it.busy = true;
      try {
        await it.def.run(it.ctx);
        it.loaded = true; it.failed = false;
        it.next = Date.now() + every(it) * 1000;
      } catch (e) {
        it.ctx.state = {}; it.loaded = true; it.failed = true;
        it.next = Date.now() + Math.max(30, every(it)) * 1000;
        it.body.innerHTML = `<div class="hp-err">${ic('alert')}<div><b>Could not load</b><small>${esc(e.message || 'Error')}</small></div><button class="btn sm" data-retry>${ic('refresh')}Retry</button></div>`;
        $('[data-retry]', it.body).onclick = () => { it.ctx.state = {}; it.body.innerHTML = sk(3); runInst(it); };
      } finally { it.busy = false; }
    }
    const tick = () => {
      if (document.hidden || H.dragging || !H.alive) return;
      const now = Date.now();
      H.insts.forEach((it) => {
        if (!it.loaded && !it.visible) it.visible = inView(it.node);   // safety net for nodes observed while detached
        if (it.visible && !it.busy && (!it.loaded || (every(it) > 0 && now >= it.next))) runInst(it);
      });
    };
    const inView = (n) => { if (!n.isConnected) return false; const r = n.getBoundingClientRect(); return r.bottom > -120 && r.top < innerHeight + 120 && r.width > 0; };
    const timer = setInterval(tick, 1000);
    const onVis = () => { if (!document.hidden) tick(); };
    document.addEventListener('visibilitychange', onVis);
    let rsT; const onResize = () => { clearTimeout(rsT); rsT = setTimeout(() => H.insts.forEach((it) => { if (it.visible && it.loaded && it.def.every && it.def.every <= 3) runInst(it); }), 200); };
    window.addEventListener('resize', onResize);
    onLeave(() => {
      H.alive = false; clearInterval(timer); clearTimeout(rsT); io.disconnect();
      document.removeEventListener('visibilitychange', onVis); window.removeEventListener('resize', onResize);
      if (H.saveT) { clearTimeout(H.saveT); flush(); }
      $('#hp-edit-btn')?.remove();
    });

    // ---- mount
    const settingsOf = (w) => ({...(W[w.type].defaults ? W[w.type].defaults(H.role) : {}), ...w.settings});
    function mountOne(w) {
      const def = W[w.type];
      const node = document.createElement('div');
      node.className = `hp-w ${w.size}${def.chrome === false ? ' bare' : ''}`; node.dataset.id = w.id;
      const title = w.settings.title || def.name;
      node.innerHTML = `${def.chrome === false ? '<div class="hp-b"></div>'
        : `<div class="card hp-card"><h3 class="hp-h">${ic(def.icon)}<span class="hp-t">${esc(title)}</span>${def.admin && H.myRole === 'admin' ? '<span class="tag violet hp-adm">Admin</span>' : ''}<span class="sp"></span>
          ${def.link ? `<a class="btn sm hp-act" href="${def.link[0]}">${esc(def.link[1])}</a>` : ''}</h3><div class="hp-b"></div></div>`}
        <div class="hp-tools" role="toolbar" aria-label="${esc(title)} widget">
          <button class="hp-grip" title="Drag to move (arrow keys move too)" aria-label="Move ${esc(title)}">${ic('hp-grip')}</button>
          <span class="hp-sz">${[['s', 'S'], ['m', 'M'], ['l', 'L'], ['full', 'Full']].map(([k, l]) => `<button data-sz="${k}" class="${w.size === k ? 'on' : ''}" title="Size ${l}">${l}</button>`).join('')}</span>
          <button data-set title="Settings" aria-label="Settings">${ic('gear')}</button><button data-rm title="Remove" aria-label="Remove">${ic('hp-x')}</button></div>`;
      const body = $('.hp-b', node);
      body.innerHTML = def.chrome === false ? '<div class="sk" style="height:170px;border-radius:20px"></div>' : sk(3);
      const it = {w, def, node, body, visible: false, loaded: false, busy: false, next: 0};
      it.ctx = {w, body, s: settingsOf(w), state: {}, role: H.role, home: H, rerun: () => { it.ctx.state = {}; runInst(it); }};
      H.insts.set(w.id, it);
      bindTools(it);
      io.observe(node);
      return node;
    }
    function mountAll() {
      H.insts.forEach((it) => io.unobserve(it.node)); H.insts.clear();
      grid.innerHTML = '';
      const ws = H.layout.widgets.filter((w) => allowed(w.type, H.role));
      if (!ws.length) grid.innerHTML = `<div class="hp-w full hp-blank"><div class="card hp-empty big">${ic('hp-layout')}<span>Your home page is empty.</span><button class="btn primary" data-add>${ic('plus')}Add a widget</button></div></div>`;
      ws.forEach((w) => grid.appendChild(mountOne(w)));
      const a = $('[data-add]', grid); if (a) a.onclick = () => { if (!H.edit) toggleEdit(true); library(); };
      grid.classList.toggle('editing', H.edit);
      renderAnn(); renderBar();
    }
    function remount(id) {
      const it = H.insts.get(id); if (!it) return;
      io.unobserve(it.node); const n = mountOne(it.w); it.node.replaceWith(n);
    }

    // ---- announcement banner for customers (and admins previewing a customer layout)
    function renderAnn() {
      const a = H.ann;
      let dismissed = 0; try { dismissed = +localStorage.getItem('hp-ann-x') || 0; } catch (e) { /* ignore */ }
      const show = a && !a.expired && H.role === 'customer' && (a.level === 'warn' || dismissed !== a.id || H.myRole === 'admin');
      annBox.innerHTML = show ? `<div class="hp-ann ${a.level === 'warn' ? 'warn' : ''}" role="status">${ic(a.level === 'warn' ? 'alert' : 'info')}<div>${mdLite(a.text)}</div>
        ${a.level !== 'warn' && H.myRole !== 'admin' ? '<button class="hp-ann-x" aria-label="Dismiss">' + ic('hp-x') + '</button>' : ''}</div>` : '';
      const x = $('.hp-ann-x', annBox);
      if (x) x.onclick = () => { try { localStorage.setItem('hp-ann-x', a.id); } catch (e) { /* ignore */ } annBox.innerHTML = ''; };
    }

    // ---- toolbar (edit button lives in the page header next to "Create new")
    const TARGETS = () => [['me', 'My home page'], ['admin', 'Default for admins'], ['customer', 'Default for customers'],
      ...((H.defaults?.plan_list) || []).map((p) => ['plan:' + p.id, `Default for plan: ${p.name}`])];
    function renderBar() {
      const ph = el.closest('#view')?.querySelector('.page-h');
      let eb = $('#hp-edit-btn');
      if (!eb) {
        eb = document.createElement('button'); eb.id = 'hp-edit-btn'; eb.className = 'btn';
        if (ph) { const cn = $('#cnew', ph); cn ? cn.before(eb) : ph.appendChild(eb); } else barEl.appendChild(eb);
        eb.onclick = () => toggleEdit(!H.edit);
      }
      eb.innerHTML = H.edit ? `${ic('check')}Done` : `${ic('hp-layout')}Edit home`;
      eb.classList.toggle('primary', H.edit);
      if (!H.edit) { barEl.innerHTML = ''; barEl.hidden = true; return; }
      barEl.hidden = false;
      const tgt = H.target, isMe = tgt === 'me';
      barEl.innerHTML = `<div class="card hp-edit-bar">
        <div class="hp-eb-l">${ic('hp-layout')}<div><b>Customizing ${isMe ? 'your home page' : esc((TARGETS().find((t) => t[0] === tgt) || ['', 'a default'])[1].toLowerCase())}</b>
          <small class="muted" data-st>${esc(H.status || (isMe ? 'Drag widgets by the handle, pick a size, or open a widget\'s settings. Changes save automatically.'
            : 'Changes save to this default automatically. People who customized their own home page keep it.'))}</small></div></div>
        <div class="hp-eb-r">${H.myRole === 'admin' ? `<select data-tgt aria-label="Layout to edit">${TARGETS().map(([k, l]) => `<option value="${esc(k)}" ${k === tgt ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>` : ''}
          <button class="btn sm primary" data-lib>${ic('plus')}Add widget</button>
          <button class="btn sm" data-reset>${ic('refresh')}${isMe ? 'Reset to default' : 'Clear this default'}</button>
          ${H.myRole === 'admin' && isMe ? `<button class="btn sm" data-share>${ic('users')}Use as default for all customers</button>` : ''}
          <button class="btn sm" data-done>${ic('check')}Done</button></div></div>
        ${!isMe && H.role === 'customer' ? `<div class="hp-note-s">${ic('info')}Preview with your admin data: each customer sees only their own websites, mail and usage.</div>` : ''}`;
      $('[data-lib]', barEl).onclick = library;
      $('[data-done]', barEl).onclick = () => toggleEdit(false);
      $('[data-reset]', barEl).onclick = resetLayout;
      const sh = $('[data-share]', barEl); if (sh) sh.onclick = shareDefault;
      const ts = $('[data-tgt]', barEl); if (ts) ts.onchange = () => switchTarget(ts.value);
    }
    const setStatus = (t) => { H.status = t; const n = $('[data-st]', barEl); if (n) n.textContent = t; };
    async function toggleEdit(on) {
      if (!on && H.saveT) { clearTimeout(H.saveT); await flush(); }
      H.edit = on;
      if (on && H.myRole === 'admin' && !H.defaults) H.defaults = await jget('/api/homepage/defaults').catch(() => null);
      if (!on && H.target !== 'me') { await switchTarget('me'); }
      grid.classList.toggle('editing', on);
      H.status = ''; renderBar();
      H.insts.forEach((it) => { if (it.w.type === 'quick') it.ctx.rerun(); });
    }

    // ---- saving (debounced) to my layout or to an admin default
    function queueSave() { setStatus('Saving…'); clearTimeout(H.saveT); H.saveT = setTimeout(flush, 700); }
    async function flush() {
      H.saveT = null;
      const layout = {v: 1, widgets: H.layout.widgets};
      try {
        if (H.target === 'me') { await api('POST', '/api/homepage/me', {layout}); H.source = 'own'; }
        else {
          await api('POST', '/api/homepage/defaults', {target: H.target, layout});
          if (H.defaults) { if (H.target.startsWith('plan:')) H.defaults.plans[H.target.slice(5)] = layout; else H.defaults[H.target] = layout; }
        }
        setStatus('All changes saved');
      } catch (e) { setStatus('Not saved: ' + e.message); }
    }
    async function switchTarget(t) {
      if (H.saveT) { clearTimeout(H.saveT); await flush(); }
      if (t !== 'me' && !H.defaults) H.defaults = await jget('/api/homepage/defaults').catch(() => null);
      H.target = t;
      if (t === 'me') { const m = await jget('/api/homepage/me'); H.layout = m.layout; H.role = H.myRole; }
      else {
        const d = H.defaults;
        H.role = t === 'admin' ? 'admin' : 'customer';
        H.layout = clone((t.startsWith('plan:') ? d.plans[t.slice(5)] : d[t]) || (t.startsWith('plan:') && d.customer) || d.builtin[H.role]);
      }
      H.status = ''; mountAll();
    }
    const clone = (o) => JSON.parse(JSON.stringify(o));
    async function resetLayout() {
      if (H.target === 'me') {
        if (!await confirmBox('Reset your home page to the default layout? Your widgets and their settings are replaced.', 'Reset')) return;
        if (H.saveT) clearTimeout(H.saveT), H.saveT = null;
        const j = await POST('/api/homepage/me', {reset: true}); H.layout = j.data.layout; H.source = j.data.source; toast(j.msg);
      } else {
        if (!await confirmBox('Clear this default? It falls back to the next default (plan, then role, then the built-in layout).', 'Clear')) return;
        if (H.saveT) clearTimeout(H.saveT), H.saveT = null;
        const j = await POST('/api/homepage/defaults', {target: H.target, layout: null}); toast(j.msg);
        H.defaults = await jget('/api/homepage/defaults').catch(() => H.defaults);
        await switchTarget(H.target); return;
      }
      mountAll();
    }
    function shareDefault() {
      const ws = H.layout.widgets.filter((w) => allowed(w.type, 'customer')), dropped = H.layout.widgets.length - ws.length;
      const n = H.defaults?.customized || 0;
      modal({title: 'Default for all customers', okText: 'Use as default', body: `<p style="margin-top:0">New customers, and customers who never changed their home page, will see this layout.</p>
        ${dropped ? `<div class="hp-note-s warn">${ic('alert')}${dropped} admin-only widget${dropped === 1 ? ' is' : 's are'} left out.</div>` : ''}
        ${!ws.some((w) => w.type === 'plan') ? `<label class="chk"><input type="checkbox" name="plan" checked> Add the Plan usage widget</label>` : ''}
        <label class="chk"><input type="checkbox" name="replace"> Also replace the home page of customers who customized it (${n})</label>`,
      onOk: async (r) => {
        const f = formData(r), list2 = clone(ws);
        if (f.plan) list2.splice(Math.min(1, list2.length), 0, {id: newId(), type: 'plan', size: 'full', settings: {}});
        const j = await POST('/api/homepage/defaults', {target: 'customer', layout: {v: 1, widgets: list2}, replace_existing: !!f.replace});
        toast(j.msg + (j.data.replaced ? ` (${j.data.replaced} reset)` : ''));
        H.defaults = await jget('/api/homepage/defaults').catch(() => H.defaults); renderBar();
      }});
    }
    const newId = () => 'w' + Math.random().toString(36).slice(2, 9);

    // ---- per-widget tools: size, settings, remove, drag
    function bindTools(it) {
      const t = $('.hp-tools', it.node);
      $$('[data-sz]', t).forEach((b) => { b.onclick = () => {
        it.w.size = b.dataset.sz; it.node.className = it.node.className.replace(/\b(s|m|l|full)\b/, it.w.size);
        $$('[data-sz]', t).forEach((x) => x.classList.toggle('on', x === b)); queueSave();
        if (it.def.every && it.def.every <= 3) setTimeout(() => runInst(it), 60);
      }; });
      $('[data-set]', t).onclick = () => settingsModal(it);
      $('[data-rm]', t).onclick = async () => {
        if ((it.w.type === 'note' && it.w.settings.text) || (it.w.type === 'links' && (it.w.settings.links || []).length)) {
          if (!await confirmBox(`Remove the <b>${esc(it.w.settings.title || it.def.name)}</b> widget and its content?`, 'Remove')) return;
        }
        H.layout.widgets = H.layout.widgets.filter((w) => w !== it.w);
        io.unobserve(it.node); it.node.remove(); H.insts.delete(it.w.id); queueSave();
        if (!H.layout.widgets.length) mountAll();
      };
      const grip = $('.hp-grip', t);
      grip.addEventListener('pointerdown', (e) => startDrag(e, it));
      grip.addEventListener('keydown', (e) => {
        const back = e.key === 'ArrowUp' || e.key === 'ArrowLeft', fwd = e.key === 'ArrowDown' || e.key === 'ArrowRight';
        if (!back && !fwd) return;
        e.preventDefault();
        const sib = back ? it.node.previousElementSibling : it.node.nextElementSibling;
        if (!sib || !sib.dataset.id) return;
        back ? sib.before(it.node) : sib.after(it.node);
        syncOrder(); grip.focus();
      });
    }
    function syncOrder() {
      const ids = $$('.hp-w[data-id]', grid).map((n) => n.dataset.id), by = new Map(H.layout.widgets.map((w) => [w.id, w]));
      const hidden = H.layout.widgets.filter((w) => !ids.includes(w.id));
      H.layout.widgets = [...ids.map((i) => by.get(i)).filter(Boolean), ...hidden];
      queueSave();
    }

    // ---- drag and drop with pointer events (mouse, pen and touch)
    function startDrag(e, it) {
      if (e.button !== 0 || !H.edit) return;
      e.preventDefault();
      // tall widgets collapse while dragged so the drop targets stay in reach (phones especially)
      const node = it.node, r = node.getBoundingClientRect(), ph = document.createElement('div'), gh = Math.min(r.height, 220);
      ph.className = `hp-w hp-ph ${it.w.size}`; ph.style.height = Math.min(r.height, 180) + 'px';
      node.before(ph);
      const ox = e.clientX - r.left, oy = Math.min(e.clientY - r.top, gh - 16);
      Object.assign(node.style, {width: r.width + 'px', height: gh + 'px', left: r.left + 'px', top: (e.clientY - oy) + 'px'});
      node.classList.add('hp-drag'); document.body.appendChild(node); document.body.classList.add('hp-dragging');
      H.dragging = true;
      let lx = e.clientX, ly = e.clientY, raf = 0;
      const place = () => {
        node.style.left = (lx - ox) + 'px'; node.style.top = (ly - oy) + 'px';
        const hit = document.elementFromPoint(lx, ly), tgt = hit && hit.closest('.hp-w');
        if (tgt && tgt !== ph && grid.contains(tgt)) {
          const tr = tgt.getBoundingClientRect(), gr = grid.getBoundingClientRect();
          const before = tr.width < gr.width * 0.9 ? lx < tr.left + tr.width / 2 : ly < tr.top + tr.height / 2;
          if (before && tgt.previousElementSibling !== ph) tgt.before(ph);
          else if (!before && tgt.nextElementSibling !== ph) tgt.after(ph);
        } else if (hit && (hit === grid) && ly > (grid.lastElementChild?.getBoundingClientRect().bottom || 0)) grid.appendChild(ph);
      };
      const scroll = () => {
        const edge = 70, sp = ly < edge ? -14 : ly > innerHeight - edge ? 14 : 0;
        if (sp) { window.scrollBy(0, sp); place(); }
        raf = H.dragging ? requestAnimationFrame(scroll) : 0;
      };
      raf = requestAnimationFrame(scroll);
      const move = (ev) => { lx = ev.clientX; ly = ev.clientY; place(); };
      const end = () => {
        document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', end); document.removeEventListener('pointercancel', end);
        cancelAnimationFrame(raf); H.dragging = false;
        node.classList.remove('hp-drag'); document.body.classList.remove('hp-dragging');
        Object.assign(node.style, {width: '', height: '', left: '', top: ''});
        ph.replaceWith(node); syncOrder();
        if (it.def.every && it.def.every <= 3) runInst(it);
      };
      document.addEventListener('pointermove', move); document.addEventListener('pointerup', end); document.addEventListener('pointercancel', end);
    }

    // ---- widget library
    function library() {
      if (H.layout.widgets.length >= H.maxW) { toast(`At most ${H.maxW} widgets on the home page`, true); return; }
      const types = ORDER.filter((k) => allowed(k, H.role)), count = (k) => H.layout.widgets.filter((w) => w.type === k).length;
      const m = modal({title: 'Add a widget', wide: true, cancelText: 'Close', body: `<input class="hp-lib-q" placeholder="Search widgets…" aria-label="Search widgets">
        <div class="hp-lib">${types.map((k) => { const d = W[k]; return `<button class="hp-lib-it" data-k="${k}" data-q="${esc((d.name + ' ' + d.desc).toLowerCase())}">
          ${preview(d.pv)}<div class="hp-lib-t">${ic(d.icon)}<b>${esc(d.name)}</b>${d.admin ? '<span class="tag violet">Admin</span>' : ''}${count(k) ? `<span class="tag ok">On home${count(k) > 1 ? ' x' + count(k) : ''}</span>` : ''}</div>
          <small>${esc(d.desc)}</small></button>`; }).join('')}</div>`});
      const q = $('.hp-lib-q', m.root);
      q.oninput = () => $$('.hp-lib-it', m.root).forEach((b) => { b.hidden = !b.dataset.q.includes(q.value.toLowerCase().trim()); });
      $$('.hp-lib-it', m.root).forEach((b) => { b.onclick = () => {
        const k = b.dataset.k, w = {id: newId(), type: k, size: W[k].size || 'm', settings: {}};
        H.layout.widgets.push(w); m.close();
        if (grid.querySelector('.hp-blank')) grid.innerHTML = '';
        const n = mountOne(w); grid.appendChild(n); queueSave();
        n.scrollIntoView({behavior: 'smooth', block: 'center'}); n.classList.add('hp-new'); setTimeout(() => n.classList.remove('hp-new'), 1400);
        if (['note', 'links'].includes(k)) setTimeout(() => settingsModal(H.insts.get(w.id)), 350);
      }; });
    }

    // ---- per-widget settings
    async function settingsModal(it) {
      const d = it.def, s = it.ctx.s, fields = [{k: 'title', label: 'Widget title', type: 'text', ph: d.name, max: 60}, ...(d.fields || [])];
      if (d.every && !d.noRefresh && !d.every_fn) fields.push({k: 'refresh', label: 'Refresh every', type: 'select', num: true, opts: [[0, `Default (${d.every < 60 ? d.every + ' s' : d.every / 60 + ' min'})`], [5, '5 seconds'], [10, '10 seconds'], [30, '30 seconds'], [60, '1 minute'], [300, '5 minutes'], [900, '15 minutes']]});
      const opts = {};
      for (const f of fields) if (f.opts) { try { opts[f.k] = typeof f.opts === 'function' ? await f.opts(it.ctx) : f.opts; } catch (e) { opts[f.k] = []; } }
      const val = (f) => (f.k === 'title' ? it.w.settings.title || '' : s[f.k]);
      const tzs = (() => { try { return Intl.supportedValuesOf('timeZone'); } catch (e) { return []; } })();
      const field = (f) => {
        const v = val(f);
        if (f.type === 'text') return `<label>${esc(f.label)}<input name="${f.k}" value="${esc(v ?? '')}" placeholder="${esc(f.ph || '')}" maxlength="${f.max || 200}"></label>`;
        if (f.type === 'tz') return `<label>${esc(f.label)}<input name="${f.k}" value="${esc(v ?? '')}" list="hp-tz" placeholder="Europe/London"><datalist id="hp-tz">${tzs.map((z) => `<option value="${esc(z)}">`).join('')}</datalist></label>`;
        if (f.type === 'textarea') return `<label>${esc(f.label)}<textarea name="${f.k}" rows="${f.rows || 5}" maxlength="${f.max || 4000}">${esc(v ?? '')}</textarea></label>`;
        if (f.type === 'number') return `<label>${esc(f.label)}<input name="${f.k}" type="number" min="${f.min}" max="${f.max}" value="${esc(v ?? '')}"></label>`;
        if (f.type === 'bool') return `<label class="chk"><input type="checkbox" name="${f.k}" ${v !== false && v ? 'checked' : ''}> ${esc(f.label)}</label>`;
        if (f.type === 'select') return `<label>${esc(f.label)}<select name="${f.k}">${opts[f.k].map(([o, l]) => `<option value="${esc(o)}" ${String(o) === String(v ?? 0) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></label>`;
        if (f.type === 'checks') return `<div class="hp-fs"><b>${esc(f.label)}</b><div class="hp-checks">${opts[f.k].length ? opts[f.k].map(([o, l]) =>
          `<label class="chk"><input type="checkbox" data-ck="${f.k}" value="${esc(o)}" ${(v || []).map(String).includes(String(o)) ? 'checked' : ''}> ${esc(l)}</label>`).join('') : '<span class="muted">Nothing to choose from yet.</span>'}</div></div>`;
        if (f.type === 'links') return `<label>${esc(f.label)}<textarea name="${f.k}" rows="6" placeholder="Status page | https://status.example.com">${esc((v || []).map((l) => `${l.title} | ${l.url}`).join('\n'))}</textarea></label>`;
        return '';
      };
      modal({title: `${d.name} settings`, wide: (d.fields || []).some((f) => f.type === 'checks' || f.type === 'textarea'), body: fields.map(field).join(''),
        onOk: async (r) => {
          const out = {};
          for (const f of fields) {
            if (f.type === 'checks') {
              const raw = $$(`[data-ck="${f.k}"]:checked`, r).map((c) => c.value);
              out[f.k] = f.k === 'ids' ? raw.map(Number) : raw;
              continue;
            }
            const inp = $(`[name="${f.k}"]`, r); if (!inp) continue;
            if (f.type === 'bool') out[f.k] = inp.checked;
            else if (f.type === 'number') { const n = parseInt(inp.value, 10); if (!Number.isNaN(n)) out[f.k] = Math.min(f.max, Math.max(f.min, n)); }
            else if (f.type === 'select') out[f.k] = f.num ? +inp.value : inp.value;
            else if (f.type === 'links') {
              const ls = [];
              for (const line of inp.value.split('\n').map((x) => x.trim()).filter(Boolean)) {
                const i = line.lastIndexOf('|'), title = i >= 0 ? line.slice(0, i).trim() : '', url = (i >= 0 ? line.slice(i + 1) : line).trim();
                if (!/^https:\/\/[^\s<>"']+$/.test(url)) { toast(`Links must start with https:// (${url.slice(0, 40)})`, true); return false; }
                ls.push({title: title.slice(0, 60), url});
              }
              if (ls.length > 20) { toast('At most 20 links', true); return false; }
              out[f.k] = ls;
            } else if (f.type === 'tz') {
              const z = inp.value.trim();
              if (z) { try { new Intl.DateTimeFormat([], {timeZone: z}); } catch (e) { toast('Unknown time zone', true); return false; } }
              out[f.k] = z;
            } else out[f.k] = inp.value;
          }
          if (out.title === '' || out.title === d.name) delete out.title;
          if (out.refresh === 0) delete out.refresh;
          it.w.settings = out; queueSave(); remount(it.w.id);
        }});
    }

    mountAll();
  };
})();
