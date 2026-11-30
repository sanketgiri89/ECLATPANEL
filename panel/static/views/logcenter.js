// Log Center: unified log viewer (search, filters, live tail, charts), saved searches, alert rules, retention
(() => {
  EC.icon('scroll', '<path d="M8 3h11a2 2 0 0 1 2 2v2h-4"/><path d="M17 7v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2h9"/><path d="M8 3a2 2 0 0 0-2 2v12"/><path d="M10 8h4M10 12h4"/>');
  const RANGES = [['', 'Any time'], ['15m', 'Last 15 min'], ['1h', 'Last hour'], ['6h', 'Last 6 hours'], ['24h', 'Last 24 hours'], ['7d', 'Last 7 days'], ['30d', 'Last 30 days'], ['custom', 'Custom…']];
  const LV_TAG = {error: 'bad', warn: 'warn', info: ''};
  const MAX_LINES = 3000;
  const ts = (t) => t ? new Date(t * 1000).toLocaleString(undefined, {month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit'}) : '';
  const stTag = (s) => `<span class="tag ${s >= 500 ? 'bad' : s >= 400 ? 'warn' : s >= 300 ? 'blue' : 'ok'}">${s}</span>`;
  const cssVar = (n, d) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || d;
  let groupsCache = null;

  function hl(msg, spans) {
    if (!spans || !spans.length) return esc(msg);
    let out = '', i = 0;
    spans.forEach(([a, b]) => { if (a < i) return; out += esc(msg.slice(i, a)) + `<mark>${esc(msg.slice(a, b))}</mark>`; i = b; });
    return out + esc(msg.slice(i));
  }
  function hlText(text, q) {   // client-side highlight of a plain search inside table cells
    text = String(text ?? '');
    if (!q) return esc(text);
    const low = text.toLowerCase(), n = q.toLowerCase(); let out = '', i = 0, j;
    while ((j = low.indexOf(n, i)) >= 0 && n) { out += esc(text.slice(i, j)) + `<mark>${esc(text.slice(j, j + n.length))}</mark>`; i = j + n.length; }
    return out + esc(text.slice(i));
  }
  const srcOptions = (groups, sel, withCustom = true) => groups.map((g) => `<optgroup label="${esc(g.group)}">${g.items.map((i) =>
    `<option value="${esc(i.id)}" ${i.id === sel ? 'selected' : ''}>${esc(i.label)}</option>`).join('')}${withCustom && g.custom ? `<option value="${g.custom}:*">Other ${g.custom === 'journal' ? 'unit' : 'container'}…</option>` : ''}</optgroup>`).join('');

  // ------------------------------------------------------------------ viewer
  async function viewerTab(c) {
    const d = await GET('/api/logcenter/sources');
    groupsCache = d.groups;
    const first = d.groups[0]?.items[0]?.id || 'panel';
    const st = {src: sessionStorage.getItem('lc-src') || first, lines: [], before: null, end: null, fmt: '', kind: '', live: null, level: '', busy: false};
    if (!d.groups.some((g) => g.items.some((i) => i.id === st.src))) st.src = first;
    c.innerHTML = `<div class="card lc-bar">
        <div class="lc-row">
          <label class="lc-src">Source<select id="src">${srcOptions(d.groups, st.src)}</select></label>
          <label id="cw" hidden>Unit / container name<input id="cust" placeholder="e.g. nginx" maxlength="100"></label>
          <label>Time range<select id="rng">${RANGES.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></label>
          <label id="fw" hidden>From<input type="datetime-local" id="from"></label><label id="tw" hidden>To<input type="datetime-local" id="to"></label>
          <label id="sw" hidden>HTTP status<select id="status"><option value="">Any</option>${['2xx', '3xx', '4xx', '5xx', '404', '500', '502'].map((s) => `<option>${s}</option>`).join('')}</select></label>
        </div>
        <div class="lc-row">
          <div class="pills" id="lvl"><button data-l="" class="on">All levels</button><button data-l="error">Errors</button><button data-l="warn">Warnings</button><button data-l="info">Info</button></div>
          <div class="lc-q"><input id="q" placeholder="Search text…" maxlength="200" aria-label="Search"><label class="chk"><input type="checkbox" id="rx"> Regex</label><label class="chk"><input type="checkbox" id="cs"> Case</label></div>
          <button class="btn primary" id="go">${ic('search')}Search</button>
        </div>
        <div class="lc-row">
          <button class="btn" id="live">${ic('play')}Live tail</button><label class="chk"><input type="checkbox" id="follow" checked> Follow</label>
          <span class="sp"></span>
          <select id="saved" class="lc-saved"><option value="">Saved searches…</option></select>
          <button class="btn sm" id="save">${ic('plus')}Save</button>
          <button class="btn sm" id="dl">${ic('down')}.log</button><button class="btn sm" id="dlc">${ic('down')}.csv</button>
        </div></div>
      <div class="card lc-chart"><h3>${ic('activity')}<span id="ch-t">Events per hour (24 h)</span><span class="sp"></span><span class="lc-legend"><i class="e"></i>Errors <i class="w"></i>Warnings <i class="n"></i>Other</span></h3><canvas id="cv"></canvas></div>
      <div class="card lc-out"><div class="lc-head"><span id="info" class="muted">Loading…</span><span class="sp"></span><button class="btn sm" id="older" hidden>${ic('up')}Load older</button></div>
        <div id="out" class="lc-log"></div></div>`;
    const $c = (s) => $(s, c), out = $c('#out');

    const params = () => {
      const p = {source: st.src, level: st.level, q: $c('#q').value.trim(), regex: $c('#rx').checked ? 1 : '', case: $c('#cs').checked ? 1 : '', status: $c('#sw').hidden ? '' : $c('#status').value};
      const r = $c('#rng').value;
      if (r === 'custom') {
        const f = $c('#from').value, t = $c('#to').value;
        if (f) p.from = Math.floor(new Date(f).getTime() / 1000);
        if (t) p.to = Math.floor(new Date(t).getTime() / 1000);
      } else if (r) p.range = r;
      return p;
    };
    const qs = (o) => Object.entries(o).filter(([, v]) => v !== '' && v != null).map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&');

    function rowHtml(x) {
      if (st.fmt === 'nginx' && x.c) {
        const q = $c('#rx').checked ? '' : $c('#q').value.trim();
        return `<tr class="lv-${x.lv}"><td class="num">${esc(ts(x.t))}</td><td class="num">${hlText(x.c.ip, q)}</td><td><b>${esc(x.c.method)}</b></td>
          <td class="wrap lc-path">${hlText(x.c.path, q)}</td><td>${stTag(x.c.status)}</td><td class="num">${fmtBytes(x.c.bytes)}</td><td class="wrap lc-ua">${hlText(x.c.ua, q)}</td></tr>`;
      }
      return `<div class="ll lv-${x.lv}"><span class="lt">${esc(ts(x.t))}</span><span class="lg ${LV_TAG[x.lv]}">${x.lv}</span><span class="lm">${hl(x.m, x.h)}</span></div>`;
    }
    function render(scrollEnd) {
      if (!st.lines.length) { out.innerHTML = empty('scroll', 'No matching log lines. Widen the time range or clear the search.'); return; }
      const body = st.lines.map(rowHtml).join('');
      out.innerHTML = st.fmt === 'nginx' ? `<table class="lc-tbl"><tr><th>Time</th><th>IP</th><th>Method</th><th>Path</th><th>Status</th><th>Bytes</th><th>User agent</th></tr>${body}</table>` : body;
      if (scrollEnd) out.scrollTop = out.scrollHeight;
    }
    function info(extra) {
      $c('#info').innerHTML = `${st.lines.length} line${st.lines.length === 1 ? '' : 's'}${extra ? ' · ' + extra : ''}${st.live ? ' · <span class="tag ok lc-pulse">live</span>' : ''}`;
      $c('#older').hidden = st.before == null;
    }
    async function load() {
      stopLive();
      st.busy = true; out.innerHTML = '<div class="empty">Reading log…</div>';
      try {
        const r = await GET('/api/logcenter/read?' + qs({...params(), limit: 300}));
        Object.assign(st, {lines: r.lines, before: r.before, end: r.end, fmt: r.fmt, kind: r.kind});
        render(true);
        info(r.missing ? 'log file does not exist yet' : r.partial ? 'scan limit reached - narrow the search or load older' : '');
        chart();
      } catch (e) { out.innerHTML = empty('alert', esc(e.message)); $c('#info').textContent = ''; }
      st.busy = false;
    }
    async function older() {
      if (st.before == null) return;
      const h = out.scrollHeight;
      const r = await GET('/api/logcenter/read?' + qs({...params(), limit: 300, before: st.before}));
      st.lines = r.lines.concat(st.lines).slice(0, MAX_LINES * 2); st.before = r.before;
      render(false); out.scrollTop = out.scrollHeight - h;
      info(r.partial ? 'scan limit reached' : '');
    }
    async function tick() {
      if (!st.live || st.busy) return;
      st.busy = true;
      try {
        const r = await GET('/api/logcenter/tail?' + qs({...params(), after: st.end ?? ''}));
        st.end = r.after;
        if (r.reset) toast('The log was rotated or truncated - following the new file');
        if (r.lines.length) {
          const atEnd = out.scrollHeight - out.scrollTop - out.clientHeight < 40;
          st.lines = st.lines.concat(r.lines).slice(-MAX_LINES);
          render($c('#follow').checked || atEnd);
          info('');
        }
      } catch (e) { stopLive(); }
      st.busy = false;
    }
    function stopLive() {
      if (st.live) { clearInterval(st.live); st.live = null; }
      const b = $c('#live'); if (b) { b.innerHTML = `${ic('play')}Live tail`; b.classList.remove('primary'); }
    }
    function startLive() {
      st.live = setInterval(tick, 2000); tick();
      $c('#live').innerHTML = `${ic('pause')}Stop`; $c('#live').classList.add('primary'); info('');
    }
    onLeave(stopLive);

    async function chart() {
      const cv = $c('#cv'); if (!cv) return;
      let s;
      try { s = await GET('/api/logcenter/stats?' + qs({...params(), range: '', from: '', to: '', hours: 24})); } catch (e) { return; }
      const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight; if (!w) return;
      cv.width = w * dpr; cv.height = h * dpr;
      const g = cv.getContext('2d'); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
      const B = s.buckets, max = Math.max(1, ...B.map((b) => b.error + b.warn + b.info));
      const bw = w / B.length, col = {error: cssVar('--red', '#ef4444'), warn: cssVar('--orange', '#f59e0b'), info: 'rgba(242,239,233,.22)'};
      B.forEach((b, i) => {
        let y = h - 14;
        ['error', 'warn', 'info'].forEach((k) => { const bh = b[k] / max * (h - 26); if (!bh) return; g.fillStyle = col[k]; g.fillRect(i * bw + 1, y - bh, Math.max(1, bw - 2), bh); y -= bh; });
      });
      g.fillStyle = cssVar('--muted', '#8d8a84'); g.font = '10px system-ui';
      [0, Math.floor(B.length / 2), B.length - 1].forEach((i) => { const t = new Date(B[i].t * 1000); g.fillText(`${String(t.getHours()).padStart(2, '0')}:00`, Math.min(i * bw, w - 30), h - 2); });
      g.fillText(String(max), 2, 10);
      const errs = B.reduce((a, b) => a + b.error, 0);
      $c('#ch-t').textContent = `Events per hour (24 h) · ${errs} error${errs === 1 ? '' : 's'}${s.partial ? ' (partial)' : ''}`;
    }

    async function loadSaved() {
      const rows = await GET('/api/logcenter/saved').catch(() => []);
      $c('#saved').innerHTML = `<option value="">Saved searches…</option>${rows.map((r) => `<option value="${r.id}">${esc(r.name)}</option>`).join('')}${rows.length ? '<option value="manage">Manage…</option>' : ''}`;
      $c('#saved').onchange = async (e) => {
        const v = e.target.value; e.target.value = '';
        if (v === 'manage') {
          const m = modal({title: 'Saved searches', footer: true, cancelText: 'Close', body: `<div class="tbl-wrap"><table>${rows.map((r) => `<tr><td><b>${esc(r.name)}</b><br><small class="muted">${esc(r.source)}${r.params.q ? ' · ' + esc(r.params.q) : ''}</small></td><td class="acts"><button class="link red" data-del="${r.id}">Delete</button></td></tr>`).join('')}</table></div>`});
          m.root.onclick = async (ev) => { const b = ev.target.closest('[data-del]'); if (!b) return; await POST(`/api/logcenter/saved/${b.dataset.del}/delete`); b.closest('tr').remove(); loadSaved(); };
          return;
        }
        const r = rows.find((x) => String(x.id) === v); if (!r) return;
        setSource(r.source);
        const p = r.params || {};
        $c('#q').value = p.q || ''; $c('#rx').checked = !!p.regex; $c('#cs').checked = !!p.case; $c('#status').value = p.status || '';
        $c('#rng').value = RANGES.some(([k]) => k === p.range) ? p.range : '';
        setLevel(p.level || ''); syncFields(); load();
      };
    }
    function setLevel(l) { st.level = l; $$('#lvl button', c).forEach((b) => b.classList.toggle('on', b.dataset.l === l)); }
    function setSource(id) {
      const sel = $c('#src');
      if (![...sel.options].some((o) => o.value === id)) {
        const m = /^(journal|docker):(.+)$/.exec(id);
        if (m) { sel.value = `${m[1]}:*`; $c('#cust').value = m[2]; }
      } else sel.value = id;
      st.src = id; syncFields();
    }
    function syncFields() {
      const v = $c('#src').value, custom = v.endsWith(':*');
      $c('#cw').hidden = !custom;
      if (custom) { const n = $c('#cust').value.trim(); st.src = n ? v.replace('*', n) : ''; } else st.src = v;
      $c('#sw').hidden = !/^nginx-access:/.test(st.src);
      const cus = $c('#rng').value === 'custom'; $c('#fw').hidden = !cus; $c('#tw').hidden = !cus;
      try { if (st.src) sessionStorage.setItem('lc-src', st.src); } catch (e) { /* ignore */ }
    }
    $c('#src').onchange = () => { syncFields(); if (st.src) load(); };
    $c('#cust').onkeydown = (e) => { if (e.key === 'Enter') { syncFields(); if (st.src) load(); } };
    $c('#rng').onchange = () => { syncFields(); if ($c('#rng').value !== 'custom') load(); };
    $c('#status').onchange = load;
    $$('#lvl button', c).forEach((b) => b.onclick = () => { setLevel(b.dataset.l); load(); });
    $c('#q').onkeydown = (e) => { if (e.key === 'Enter') load(); };
    $c('#go').onclick = () => { syncFields(); load(); };
    $c('#older').onclick = older;
    $c('#live').onclick = () => st.live ? (stopLive(), info('')) : startLive();
    const dl = (format) => { if (!st.src) return; const a = document.createElement('a'); a.href = '/api/logcenter/download?' + qs({...params(), format}); a.download = ''; document.body.appendChild(a); a.click(); a.remove(); };
    $c('#dl').onclick = () => dl('txt');
    $c('#dlc').onclick = () => dl('csv');
    $c('#save').onclick = () => modal({title: 'Save this search', okText: 'Save', body: `<label>Name<input name="name" maxlength="80" placeholder="e.g. 5xx on shop"></label>
      <p class="muted" style="margin:0;font-size:12.5px">Saves the source, search text, level, status and time range.</p>`,
    onOk: async (r) => { const p = params(); delete p.from; delete p.to; await POST('/api/logcenter/saved', {...p, range: $c('#rng').value === 'custom' ? '' : $c('#rng').value, name: formData(r).name}); toast('Search saved'); loadSaved(); }});
    syncFields(); loadSaved();
    if (st.src) load();
  }

  // ------------------------------------------------------------------ alerts
  async function alertsTab(c) {
    const d = await GET('/api/logcenter/alerts');
    if (!groupsCache) groupsCache = (await GET('/api/logcenter/sources')).groups;
    c.innerHTML = `<div class="toolbar"><div class="hero-note" style="flex:1;margin:0">${ic('bell')}<div>Rules are checked every minute. When a rule fires you get a notification in the bell${isAdmin() ? ', and optionally by email / webhook (configured under Monitoring &gt; Alerts)' : d.email ? `, and optionally by email to <b>${esc(d.email)}</b>` : ''}.</div></div>
      <button class="btn primary" id="add">${ic('plus')}New rule</button></div>
      <div class="card tbl-wrap" id="tbl"></div>`;
    $('#tbl', c).innerHTML = d.rules.length ? `<table><tr><th>Rule</th><th>Condition</th><th>Status</th><th>Last fired</th><th></th></tr>${d.rules.map((r) => `<tr>
      <td><div class="name-cell"><span class="ni">${ic('bell')}</span><div><b>${esc(r.name)}</b><br><small class="muted">${esc(r.label)}</small></div></div></td>
      <td class="wrap">${cond(r)}</td>
      <td>${r.last_error ? `<span class="tag bad" title="${esc(r.last_error)}">Error</span>` : pill(r.enabled, 'Active', 'Paused')}</td>
      <td class="num">${r.last_fired ? fmtTime(r.last_fired) + `<br><small class="muted">${r.fired_count} time${r.fired_count === 1 ? '' : 's'}</small>` : '<span class="muted">Never</span>'}</td>
      <td class="acts"><button class="link" data-test="${r.id}">Test</button><button class="link" data-edit="${r.id}">Edit</button><button class="link" data-tg="${r.id}">${r.enabled ? 'Pause' : 'Enable'}</button><button class="link red" data-del="${r.id}">Delete</button></td></tr>`).join('')}</table>`
      : empty('bell', 'No alert rules yet. Example: more than 10 HTTP 5xx responses in 5 minutes on your shop.');
    $('#add', c).onclick = () => edit(null);
    c.onclick = async (e) => {
      const b = e.target.closest('[data-test],[data-edit],[data-tg],[data-del]'); if (!b) return;
      const r = d.rules.find((x) => String(x.id) === (b.dataset.test || b.dataset.edit || b.dataset.tg || b.dataset.del));
      if (b.dataset.test) {
        const j = await POST(`/api/logcenter/alerts/${r.id}/test`, {});
        modal({title: `Test: ${r.name}`, okText: 'Send test notification', body: `<p style="margin-top:0">${esc(j.msg)}</p>${j.data.sample.length ? `<pre class="log">${esc(j.data.sample.join('\n'))}</pre>` : ''}`,
          onOk: async () => { const k = await POST(`/api/logcenter/alerts/${r.id}/test`, {notify: true}); toast(k.msg); }});
      }
      if (b.dataset.edit) edit(r);
      if (b.dataset.tg) { const j = await POST(`/api/logcenter/alerts/${r.id}/toggle`); toast(j.msg); alertsTab(c); }
      if (b.dataset.del && await confirmBox(`Delete the alert rule <b>${esc(r.name)}</b>?`, 'Delete')) { await POST(`/api/logcenter/alerts/${r.id}/delete`); alertsTab(c); }
    };
    function cond(r) {
      const what = [r.status ? `HTTP ${esc(r.status)}` : '', r.level ? `${esc(r.level)} lines` : '', r.match ? `${r.regex ? 'regex' : 'text'} <code>${esc(r.match)}</code>` : ''].filter(Boolean).join(' + ');
      return `${what || 'any line'} &gt; <b>${r.threshold}</b> in ${r.window} min<br><small class="muted">cooldown ${r.cooldown} min${r.email ? ' · email' : ''}${r.webhook ? ' · webhook' : ''}</small>`;
    }
    function edit(r) {
      const v = r || {name: '', source: '', match: '', regex: 0, level: '', status: '', threshold: 10, window: 5, cooldown: 30, email: 0, webhook: 0};
      const m = modal({title: r ? 'Edit alert rule' : 'New alert rule', wide: true, okText: r ? 'Save' : 'Create rule', body: `
        <div class="pills" style="margin-bottom:12px"><button type="button" data-pre="5xx">5xx spike on a site</button><button type="button" data-pre="err">Errors in a log</button><button type="button" data-pre="txt">Text appears</button></div>
        <div class="row2"><label>Name<input name="name" value="${esc(v.name)}" maxlength="80" placeholder="5xx on shop"></label>
        <label>Log source<select name="source">${srcOptions(groupsCache, v.source, false)}</select></label></div>
        <div class="row2"><label>Matching text (optional)<input name="match" value="${esc(v.match)}" maxlength="200" placeholder="e.g. Fatal error"></label>
        <label>Level<select name="level"><option value="">Any</option><option value="error" ${v.level === 'error' ? 'selected' : ''}>Errors</option><option value="warn" ${v.level === 'warn' ? 'selected' : ''}>Warnings</option><option value="error,warn" ${v.level === 'error,warn' ? 'selected' : ''}>Errors + warnings</option></select></label></div>
        <div class="row2"><label>HTTP status (nginx access logs)<select name="status"><option value="">Any</option>${['5xx', '4xx', '500', '502', '503', '504', '404', '403', '429'].map((s) => `<option ${v.status === s ? 'selected' : ''}>${s}</option>`).join('')}</select></label>
        <label class="chk" style="align-self:end"><input type="checkbox" name="regex" ${v.regex ? 'checked' : ''}> Matching text is a regular expression</label></div>
        <div class="row3"><label>Fire when more than (lines)<input name="threshold" type="number" min="0" value="${v.threshold}"></label>
        <label>Within (minutes)<input name="window" type="number" min="1" max="1440" value="${v.window}"></label>
        <label>Then wait (minutes)<input name="cooldown" type="number" min="1" value="${v.cooldown}"></label></div>
        <label class="chk"><input type="checkbox" name="email" ${v.email ? 'checked' : ''}> Also send an email</label>
        ${isAdmin() ? `<label class="chk"><input type="checkbox" name="webhook" ${v.webhook ? 'checked' : ''}> Also call the alert webhook</label>` : ''}`,
      onOk: async (root) => { const f = formData(root); const j = await POST(r ? `/api/logcenter/alerts/${r.id}/update` : '/api/logcenter/alerts', f); toast(j.msg); alertsTab(c); }});
      m.root.addEventListener('click', (e) => {
        const b = e.target.closest('[data-pre]'); if (!b) return;
        const set = (n, val) => { const i = $(`[name=${n}]`, m.root); if (i.type === 'checkbox') i.checked = !!val; else i.value = val; };
        if (b.dataset.pre === '5xx') { const s = $('[name=source]', m.root), o = [...s.options].find((x) => x.value.startsWith('nginx-access:')); if (o) s.value = o.value; set('status', '5xx'); set('level', ''); set('match', ''); set('threshold', 10); set('window', 5); if (!$('[name=name]', m.root).value) set('name', '5xx spike'); }
        if (b.dataset.pre === 'err') { set('level', 'error'); set('status', ''); set('threshold', 0); set('window', 5); }
        if (b.dataset.pre === 'txt') { set('level', ''); set('status', ''); set('threshold', 0); $('[name=match]', m.root).focus(); }
      });
    }
  }

  // ------------------------------------------------------------------ retention (admin)
  async function retentionTab(c) {
    const d = await GET('/api/logcenter/admin/retention'), k = d.conf;
    const age = (t) => t ? fmtDate(t) : '-';
    c.innerHTML = `<div class="grid g2">
      <div class="card" id="ret"><h3>${ic('archive')}Panel log retention</h3>
        <p class="muted" style="margin-top:0">The panel keeps its own logs in its database. Older rows are removed automatically every few hours (0 = keep forever).</p>
        <div class="row3"><label>Activity log (days)<input name="oplog_days" type="number" min="0" value="${k.oplog_days}"></label>
        <label>Sign-in history (days)<input name="logins_days" type="number" min="0" value="${k.logins_days}"></label>
        <label>Alert history (days)<input name="hits_days" type="number" min="0" value="${k.hits_days}"></label></div>
        <div class="mini"><span>Activity rows</span><span>${d.tables.oplog.n} (oldest ${age(d.tables.oplog.oldest)})</span><span>Sign-in rows</span><span>${d.tables.logins.n} (oldest ${age(d.tables.logins.oldest)})</span></div>
        <p style="margin-bottom:0"><button class="btn primary" id="sv">Save</button> <button class="btn" id="pr">${ic('trash')}Prune now</button></p></div>
      <div class="card" id="rot"><h3>${ic('refresh')}Log rotation<span class="sp"></span>${d.installed ? '<span class="tag ok">Installed</span>' : '<span class="tag warn">Not installed</span>'}</h3>
        <p class="muted" style="margin-top:0">Rotates website, cron, customer and panel auth logs with logrotate${d.logrotate ? '' : ' <span class="tag bad">logrotate missing</span>'}. Config: <code>${esc(d.conf_path)}</code></p>
        <div class="row3"><label>Frequency<select name="freq">${['daily', 'weekly', 'monthly'].map((f) => `<option ${k.freq === f ? 'selected' : ''}>${f}</option>`).join('')}</select></label>
        <label>Keep (rotations)<input name="keep" type="number" min="1" value="${k.keep}"></label>
        <label>Rotate above (MB)<input name="maxsize" type="number" min="1" value="${k.maxsize}"></label></div>
        <div class="mini">${Object.entries(d.confs).map(([n, on]) => `<span>${esc(n)}</span><span>${on ? '<span class="tag ok">present</span>' : '<span class="tag">none</span>'}</span>`).join('')}</div>
        <p style="margin-bottom:0"><button class="btn primary" id="inst">${d.installed ? 'Update' : 'Install'} rotation</button></p></div></div>
      <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('hdd')}Largest log files<span class="sp"></span><span class="muted" style="font-size:13px;font-weight:400">${fmtBytes(d.total)} total</span></h3>
        ${d.files.length ? `<table><tr><th>File</th><th>Size</th><th>Modified</th><th>Last rotated</th></tr>${d.files.map((f) => `<tr><td class="wrap"><code>${esc(f.path)}</code></td><td class="num">${fmtBytes(f.size)}</td><td class="num">${fmtTime(f.mtime)}</td><td class="num">${f.rotated ? fmtDate(f.rotated) : '<span class="muted">never</span>'}</td></tr>`).join('')}</table>` : empty('scroll', 'No log files yet')}</div>`;
    const save = () => POST('/api/logcenter/admin/retention', {...formData($('#ret', c)), ...formData($('#rot', c))});
    $('#sv', c).onclick = async () => { const j = await save(); toast(j.msg); };
    $('#pr', c).onclick = async () => { if (await confirmBox('Delete panel log rows older than the retention period now?', 'Delete')) { const j = await POST('/api/logcenter/admin/retention/prune'); toast(j.msg); retentionTab(c); } };
    $('#inst', c).onclick = async () => { await save(); const j = await POST('/api/logcenter/admin/rotation/install'); toast(j.msg); retentionTab(c); };
  }

  EC.page({key: 'logcenter', crumb: 'Log Center', heading: 'Every log, <em>one place.</em>', sub: 'Search, filter and live-tail website, PHP, mail, system and panel logs - with alerts',
    icon: 'scroll', section: 'System', after: 'logs', view: async (el) => {
      const TABS = [['view', 'Viewer', viewerTab], ['alerts', 'Alerts', alertsTab]].concat(isAdmin() ? [['ret', 'Retention & rotation', retentionTab]] : []);
      el.innerHTML = `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div><div id="lc-c"></div>`;
      const c = $('#lc-c', el);
      const show = (k) => { cleanups.forEach((f) => { try { f(); } catch (e) { /* ignore */ } }); $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k)); c.onclick = null; c.innerHTML = '<div class="empty">Loading…</div>'; TABS.find((t) => t[0] === k)[2](c); };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      const want = (/[?&]tab=(\w+)/.exec(location.hash) || [])[1];
      show(TABS.some((t) => t[0] === want) ? want : 'view');
    }});
})();
