/* Log viewer (site tab), Metrics page (bandwidth + errors per site) and Disk Usage explorer */
'use strict';
(() => {
  const API = '/api/domaintools';
  EC.icon('chart', '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>');
  EC.icon('pie', '<path d="M12 3a9 9 0 1 0 9 9h-9z"/><path d="M15 3.5A9 9 0 0 1 20.5 9H15z"/>');
  const stTag = (k) => `<span class="tag ${k < '300' ? 'ok' : k < '400' ? 'blue' : k < '500' ? 'warn' : 'bad'}">${esc(k)}</span>`;
  const lvlCls = (l) => ({emerg: 'bad', alert: 'bad', crit: 'bad', error: 'bad', warn: 'warn', notice: 'blue'}[l] || '');
  const num = (n) => (+n || 0).toLocaleString();
  const closeModals = () => $$('.modal-bg').forEach((m) => m.remove());

  // ------------------------------------------------------------------ Ask Claude
  async function askClaude(s) {
    const pick = async (type) => (await GET(`${API}/${s.id}/logs?type=${type}&lines=40`).catch(() => ({entries: []}))).entries.map((e) => e.raw);
    let lines = await pick('error');
    if (s.owner_id) lines = lines.concat(await pick('php'));
    const access = (await GET(`${API}/${s.id}/logs?type=access&status=5xx&lines=15`).catch(() => ({entries: []}))).entries
      .map((e) => `${e.t} ${e.m} ${e.path} -> ${e.st}`);
    const tail = lines.slice(-50).map((l) => l.slice(0, 600)).join('\n');
    const text = `My website ${s.domain} is showing errors. These are the latest lines from its error logs:\n\n\`\`\`\n${tail || '(the error log is empty)'}\n\`\`\`\n` +
      (access.length ? `\nRecent requests that failed with a 5xx status:\n\`\`\`\n${access.join('\n')}\n\`\`\`\n` : '') +
      `\nPlease find the cause in the site code (${s.root}), fix it, and explain what you changed. Do not change files outside the site folder.`;
    try { sessionStorage.setItem('cc-project', `site:${s.id}`); sessionStorage.setItem('cc-prefill', text); } catch (e) { /* private mode */ }
    closeModals();
    location.hash = 'claude';
  }
  window.ECDomainTools = Object.assign(window.ECDomainTools || {}, {askClaude});

  // ------------------------------------------------------------------ Log viewer (site tab)
  EC.siteTab({key: 'dt-logs', label: 'Log viewer', render: async (c, s) => {
    const kinds = [['access', 'Access log'], ['error', 'Error log'], ...(s.owner_id ? [['php', 'PHP errors']] : [])];
    let kind = 'access', live = false, offset = null, entries = [], timer = 0;
    c.innerHTML = `<div class="toolbar dt-logbar"><div class="pills" id="lk">${kinds.map(([k, l]) => `<button data-k="${k}" class="${k === kind ? 'on' : ''}">${l}</button>`).join('')}</div>
        <span class="sp"></span><button class="btn sm" id="live">${ic('play')}Live</button><button class="btn sm" id="rf">${ic('refresh')}Refresh</button>
        <a class="btn sm" id="dl" href="#">${ic('down')}Download .gz</a><button class="btn sm primary" id="ai">${ic('spark')}Ask Claude to fix this</button></div>
      <div class="dt-filters" id="flt"></div><div id="lv" class="dt-logview"></div><p class="muted dt-note" id="lmeta"></p>`;
    const lv = $('#lv', c), token = document.createElement('i'); lv.appendChild(token);
    const alive = () => token.isConnected || lv.isConnected;
    const filters = () => {
      $('#flt', c).innerHTML = kind === 'access'
        ? `<select name="status"><option value="">Any status</option>${['2xx', '3xx', '4xx', '404', '5xx', 'err'].map((x) => `<option value="${x}">${x === 'err' ? 'All errors (4xx + 5xx)' : x}</option>`).join('')}</select>
           <input name="ip" placeholder="IP address"><input name="path" placeholder="Path contains, e.g. /wp-login"><input name="q" placeholder="Search anything…">`
        : `<select name="level"><option value="">Any level</option>${['crit', 'error', 'warn', 'notice'].map((x) => `<option>${x}</option>`).join('')}</select>
           <input name="ip" placeholder="Client IP"><input name="q" placeholder="Search text…">`;
      let deb = 0;
      $$('input,select', $('#flt', c)).forEach((i) => i.addEventListener(i.tagName === 'SELECT' ? 'change' : 'input', () => { clearTimeout(deb); deb = setTimeout(() => load(), 300); }));
    };
    const qs = (extra = {}) => { const p = new URLSearchParams({type: kind, lines: 300, ...extra}); $$('[name]', $('#flt', c)).forEach((i) => { if (i.value.trim()) p.set(i.name, i.value.trim()); }); return p.toString(); };
    const row = (e) => kind === 'access'
      ? `<tr><td class="num">${esc(e.t.replace(':', ' '))}</td><td><code>${esc(e.ip)}</code></td><td class="dt-path"><b>${esc(e.m)}</b> <span title="${esc(e.path)}">${esc(e.path)}</span></td>
         <td>${stTag(e.st)}</td><td class="num">${fmtBytes(e.sz)}</td><td>${e.bot ? '<span class="tag">Bot</span>' : '<span class="tag ok">Human</span>'}</td></tr>`
      : `<div class="dt-ll ${lvlCls(e.level)}">${e.level ? `<span class="tag ${lvlCls(e.level)}">${esc(e.level)}</span>` : ''}<span>${esc(e.raw)}</span></div>`;
    const paint = (d) => {
      if (kind === 'access') lv.innerHTML = entries.length ? `<div class="tbl-wrap"><table><tr><th>Time</th><th>IP</th><th>Request</th><th>Status</th><th>Size</th><th>Client</th></tr>${entries.slice().reverse().map(row).join('')}</table></div>` : empty('list', 'No matching requests');
      else lv.innerHTML = entries.length ? `<div class="dt-errlog">${entries.slice().reverse().map(row).join('')}</div>` : empty('check', 'No matching lines - nice.');
      lv.appendChild(token);
      $('#lmeta', c).innerHTML = `${num(entries.length)} lines shown${d && d.matched > entries.length ? ` of ${num(d.matched)} matches in the last 2 MB` : ''} · newest first · <code>${esc(d ? d.path : '')}</code>${live ? ' · live, refreshing every 3 s' : ''}`;
    };
    const load = async () => {
      const d = await GET(`${API}/${s.id}/logs?${qs()}`).catch(() => null); if (!d || !alive()) return;
      entries = d.entries; offset = d.offset; paint(d);
    };
    const poll = async () => {
      if (!alive()) { clearInterval(timer); return; }
      const d = await GET(`${API}/${s.id}/logs?${qs({after: offset ?? ''})}`).catch(() => null); if (!d || !alive()) return;
      const rotated = d.offset < offset;   // log was rotated: the server sent a fresh tail
      entries = rotated ? d.entries : entries.concat(d.entries).slice(-500);
      offset = d.offset;
      if (rotated || d.entries.length) paint(d);
    };
    const setLive = (on) => {
      live = on; clearInterval(timer);
      $('#live', c).innerHTML = `${ic(on ? 'pause' : 'play')}${on ? 'Pause' : 'Live'}`; $('#live', c).classList.toggle('primary', on);
      if (on) timer = setInterval(poll, 3000);
    };
    $$('[data-k]', $('#lk', c)).forEach((b) => b.onclick = () => { kind = b.dataset.k; $$('[data-k]', $('#lk', c)).forEach((x) => x.classList.toggle('on', x === b)); filters(); load(); });
    $('#live', c).onclick = () => setLive(!live);
    $('#rf', c).onclick = () => load();
    $('#dl', c).onclick = (e) => { e.preventDefault(); location.href = `${API}/${s.id}/logs/download?type=${kind}`; };
    $('#ai', c).onclick = (e) => { e.currentTarget.disabled = true; askClaude(s); };
    filters(); await load();
  }});

  // ------------------------------------------------------------------ charts
  const sparkSvg = (vals) => {
    const max = Math.max(1, ...vals), w = 120, h = 28;
    const pts = vals.map((v, i) => `${(i / Math.max(1, vals.length - 1) * w).toFixed(1)},${(h - 2 - v / max * (h - 4)).toFixed(1)}`).join(' ');
    return `<svg class="dt-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline points="${pts}"/></svg>`;
  };
  const bwChart = (daily) => {
    const W = 760, H = 200, pad = 26, n = daily.length, bw = (W - pad) / n;
    const max = Math.max(1, ...daily.map((d) => d.bytes));
    const bars = daily.map((d, i) => {
      const x = pad + i * bw, hh = d.bytes / max * (H - 34), hb = d.bot_bytes / max * (H - 34);
      return `<g><title>${d.day}: ${fmtBytes(d.bytes)} (${fmtBytes(d.bot_bytes)} bots) · ${num(d.hits)} hits · ${d.e4} 4xx · ${d.e5} 5xx</title>
        <rect class="dt-b1" x="${x + 1}" y="${H - 18 - hh}" width="${Math.max(1, bw - 2)}" height="${hh}" rx="2"/>
        <rect class="dt-b2" x="${x + 1}" y="${H - 18 - hb}" width="${Math.max(1, bw - 2)}" height="${hb}" rx="2"/>
        ${d.e5 ? `<circle class="dt-e5" cx="${x + bw / 2}" cy="${H - 22 - hh}" r="2.5"/>` : ''}
        ${n <= 31 && (i % Math.ceil(n / 10) === 0) ? `<text class="dt-lbl" x="${x + bw / 2}" y="${H - 4}" text-anchor="middle">${d.day.slice(5)}</text>` : ''}</g>`;
    }).join('');
    return `<svg class="dt-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
      ${[0.25, 0.5, 0.75].map((f) => `<line class="dt-gl" x1="${pad}" x2="${W}" y1="${H - 18 - f * (H - 34)}" y2="${H - 18 - f * (H - 34)}"/>`).join('')}
      <text class="dt-lbl" x="2" y="12">${fmtBytes(max)}</text>${bars}</svg>`;
  };
  const list = (title, icon, rows, fmt = esc, val = (r) => num(r.n), sub) => {
    const max = Math.max(1, ...rows.map((r) => r.n));
    return `<div class="card dt-sec"><h3>${ic(icon)}${esc(title)}</h3>${rows.length ? `<div class="dt-list">${rows.map((r) =>
      `<div class="dt-li"><span class="dt-k" title="${esc(r.k)}">${fmt(r.k)}</span><b>${val(r)}${sub ? ` <small class="muted">${sub(r)}</small>` : ''}</b><i style="width:${(r.n / max * 100).toFixed(1)}%"></i></div>`).join('')}</div>`
      : '<p class="muted" style="margin:0">No data</p>'}</div>`;
  };

  async function siteDetail(el, s, days, back) {
    el.innerHTML = '<p class="muted">Analysing access logs…</p>';
    const d = await GET(`${API}/${s.id}/metrics?days=${days}`);
    const t = d.total, errs = d.daily.reduce((a, x) => a + x.e5, 0), e4 = d.daily.reduce((a, x) => a + x.e4, 0);
    const cls = ['2xx', '3xx', '4xx', '5xx'].map((k) => [k, d.classes[k] || 0]), ctot = Math.max(1, cls.reduce((a, [, v]) => a + v, 0));
    el.innerHTML = `<div class="toolbar"><button class="btn sm" id="bk">${ic('chevl')}All sites</button><b class="dt-title">${esc(s.domain)}</b><span class="sp"></span>
        <div class="pills">${[7, 30, 90].map((n) => `<button data-d="${n}" class="${n === days ? 'on' : ''}">${n} days</button>`).join('')}</div>
        <button class="btn sm" id="st">${ic('eye')}Visitor statistics</button><button class="btn sm" id="lg">${ic('list')}Log viewer</button></div>
      <div class="grid g4 dt-kpi">${[['Bandwidth', fmtBytes(t.bytes)], ['Requests', num(t.hits)], ['Human visitors (IPs)', num(t.visitors)],
        ['Bot traffic', `${Math.round(100 * t.bot_hits / Math.max(1, t.hits))}%`]].map(([l, v]) => `<div class="stat"><div class="num">${v}</div><div class="lbl">${l}</div></div>`).join('')}</div>
      <div class="card dt-sec"><h3>${ic('chart')}Bandwidth per day<span class="dt-legend"><i class="a"></i>All traffic <i class="b"></i>Bots <i class="c"></i>Had 5xx errors</span></h3>${bwChart(d.daily)}</div>
      <div class="grid g2">
        <div class="card dt-sec"><h3>${ic('cal')}Bandwidth per month</h3><table class="dt-mini"><tr><th>Month</th><th>Requests</th><th>Bandwidth</th></tr>${d.monthly.map((m) =>
          `<tr><td>${esc(m.month)}</td><td class="num">${num(m.hits)}</td><td class="num">${fmtBytes(m.bytes)}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">No data</td></tr>'}</table>
          <p class="muted dt-note">From ${d.files.map((f) => `<code>${esc(f)}</code>`).join(', ') || 'no log files'}${d.demo ? ' · demo data' : ''}. Older months need older rotated logs.</p></div>
        <div class="card dt-sec"><h3>${ic('pie')}Responses</h3><div class="dt-stack">${cls.map(([k, v]) => `<i class="s${k[0]}" style="width:${(v / ctot * 100).toFixed(2)}%" title="${k}: ${num(v)}"></i>`).join('')}</div>
          <div class="dt-classes">${cls.map(([k, v]) => `<span>${stTag(k)} ${num(v)} <small class="muted">${(v / ctot * 100).toFixed(1)}%</small></span>`).join('')}</div>
          <div class="dt-botbar"><span>Humans <b>${num(t.hits - t.bot_hits)}</b> · ${fmtBytes(t.bytes - t.bot_bytes)}</span><span>Bots <b>${num(t.bot_hits)}</b> · ${fmtBytes(t.bot_bytes)}</span></div>
          <div class="dt-stack"><i class="sh" style="width:${(100 - 100 * t.bot_hits / Math.max(1, t.hits)).toFixed(1)}%"></i><i class="sb" style="flex:1"></i></div></div>
      </div>
      <div class="card dt-sec dt-errsum"><h3>${ic('alert')}Errors summary<span class="sp"></span><button class="btn sm primary" id="ai">${ic('spark')}Ask Claude to fix this</button></h3>
        <div class="grid g4">${[['5xx server errors', num(errs), errs ? 'bad' : ''], ['4xx client errors', num(e4), ''], ['Error log lines (24 h)', num(Object.values(d.error_levels).reduce((a, b) => a + b, 0)), ''],
          ['Critical (24 h)', num((d.error_levels.crit || 0) + (d.error_levels.alert || 0) + (d.error_levels.emerg || 0)), (d.error_levels.crit ? 'bad' : '')]].map(([l, v, c]) => `<div class="stat ${c}"><div class="num">${v}</div><div class="lbl">${l}</div></div>`).join('')}</div>
        ${d.recent_errors.length ? `<pre class="log dt-recent">${esc(d.recent_errors.join('\n'))}</pre>` : '<p class="muted">No error log entries in the last 24 hours.</p>'}</div>
      <div class="grid g2">${list('Top URLs', 'file', d.top_urls, esc, (r) => num(r.n), (r) => fmtBytes(r.b))}${list('Most bandwidth', 'down', d.top_bw_urls.map((r) => ({...r, n: r.b, h: r.n})), esc, (r) => fmtBytes(r.n), (r) => num(r.h) + ' hits')}</div>
      <div class="grid g2">${list('Top IPs', 'globe', d.top_ips, esc, (r) => num(r.n), (r) => fmtBytes(r.b))}${list('Bots and crawlers', 'cpu', d.bots)}</div>
      <div class="grid g2">${list('Not found (404)', 'alert', d.not_found)}${list('Server errors (5xx) by URL', 'alert', d.server_errors)}</div>
      ${list('Status codes', 'list', d.status, stTag)}`;
    $('#bk', el).onclick = back;
    $$('[data-d]', el).forEach((b) => b.onclick = () => siteDetail(el, s, +b.dataset.d, back));
    $('#st', el).onclick = () => siteSettings(s, () => {}, 'sx-stats');
    $('#lg', el).onclick = () => siteSettings(s, () => {}, 'dt-logs');
    $('#ai', el).onclick = (e) => { e.currentTarget.disabled = true; askClaude(s); };
  }

  EC.page({key: 'metrics', crumb: 'Metrics', heading: 'Traffic <em>metrics.</em>', sub: 'Bandwidth, errors, top URLs and bots for each website, from the Nginx access logs',
    icon: 'chart', section: 'Hosting', after: 'domains', view: async (el) => {
      const [d, all] = await Promise.all([GET(`${API}/metrics`), GET('/api/sites/')]);
      const overview = () => {
        const tot = d.sites.reduce((a, s) => a + s.bytes, 0);
        el.innerHTML = `<div class="grid g4 dt-kpi">${[['Bandwidth (30 days)', fmtBytes(tot)], ['Requests (30 days)', num(d.sites.reduce((a, s) => a + s.hits, 0))],
            ['Today', fmtBytes(d.sites.reduce((a, s) => a + s.today, 0))], ['5xx errors (30 days)', num(d.sites.reduce((a, s) => a + s.e5, 0))]]
            .map(([l, v]) => `<div class="stat"><div class="num">${v}</div><div class="lbl">${l}</div></div>`).join('')}</div>
          <div class="card tbl-wrap">${d.sites.length ? `<table><tr><th>Website</th><th>Last 14 days</th><th>Bandwidth (30 d)</th><th>Today</th><th>Requests</th><th>Bots</th><th>Errors</th><th></th></tr>${d.sites.map((s) => `<tr>
            <td><div class="name-cell"><span class="ni">${ic('globe')}</span><b>${esc(s.domain)}</b></div></td><td>${sparkSvg(s.spark)}</td>
            <td class="num">${fmtBytes(s.bytes)}<div class="bar"><div style="width:${(s.bytes / Math.max(1, tot) * 100).toFixed(1)}%"></div></div></td>
            <td class="num">${fmtBytes(s.today)}</td><td class="num">${num(s.hits)}</td><td class="num">${s.bot_pct}%</td>
            <td>${s.e5 ? `<span class="tag bad">${num(s.e5)} 5xx</span>` : '<span class="tag ok">No 5xx</span>'} <span class="tag ${s.e4 ? 'warn' : ''}">${num(s.e4)} 4xx</span></td>
            <td class="acts"><button class="link" data-open="${s.id}">Details</button></td></tr>`).join('')}</table>` : empty('chart', 'No websites yet.')}</div>
          <p class="muted dt-note">Parsed from the access logs (current + rotated), cached until the logs change.${d.demo ? ' Demo mode: sample traffic.' : ''}</p>`;
        $$('[data-open]', el).forEach((b) => b.onclick = () => { const s = all.find((x) => x.id === +b.dataset.open); if (s) siteDetail(el, s, 30, overview); });
      };
      overview();
    }});

  // ------------------------------------------------------------------ Disk usage
  EC.page({key: 'disk-usage', crumb: 'Disk Usage', heading: 'Disk <em>usage.</em>', sub: 'See which folders and files take up your space',
    icon: 'pie', section: 'Hosting', after: 'files', view: async (el) => {
      const show = async (path, refresh) => {
        el.innerHTML = `<p class="muted">${ic('refresh')} Measuring folders…</p>`;
        const d = await GET(`${API}/disk?${new URLSearchParams({...(path ? {path} : {}), ...(refresh ? {refresh: 1} : {})})}`);
        const crumbs = d.path.split('/').filter(Boolean);
        const q = d.quota, qp = q && q.limit ? Math.min(100, q.used / q.limit * 100) : 0;
        el.innerHTML = `${q ? `<div class="card dt-quota"><div><b>${fmtBytes(q.used)}</b> used${q.limit ? ` of ${fmtBytes(q.limit)}` : ''}</div>${q.limit ? `<div class="${barCls(qp)}"><div style="width:${qp}%"></div></div>` : ''}</div>` : ''}
          <div class="toolbar"><div class="dt-crumbs"><button class="link" data-p="/">${ic('hdd')}${isAdmin() ? 'root' : 'home'}</button>${crumbs.map((c, i) => `<span>/</span><button class="link" data-p="/${esc(crumbs.slice(0, i + 1).join('/'))}">${esc(c)}</button>`).join('')}</div>
            <span class="sp"></span><button class="btn sm" id="fm">${ic('folder')}Open in File Manager</button><button class="btn sm" id="rf">${ic('refresh')}Rescan</button></div>
          <div class="grid g4 dt-kpi">${[['This folder', fmtBytes(d.total)], ['Files', num(d.files)], ['Folders', num(d.dirs)], ['Scan time', d.secs + ' s']]
            .map(([l, v]) => `<div class="stat"><div class="num">${v}</div><div class="lbl">${l}</div></div>`).join('')}</div>
          ${d.partial ? `<div class="hero-note dt-warn">${ic('alert')}<div>This folder is very large; the scan stopped early and the sizes are incomplete. Open a sub folder for exact numbers.</div></div>` : ''}
          <div class="card tbl-wrap">${d.children.length ? `<table><tr><th>Folder</th><th>Size</th><th>Share</th><th>Files</th></tr>${d.parent ? `<tr><td colspan="4"><button class="link" data-p="${esc(d.parent)}">${ic('chevl')}Up one level</button></td></tr>` : ''}${d.children.map((c) => `<tr>
              <td><div class="name-cell"><span class="ni">${ic(c.dir ? 'folder' : 'file')}</span>${c.dir ? `<button class="link" data-p="${esc(c.path)}"><b>${esc(c.name)}</b></button>` : `<span class="muted">${esc(c.name)}</span>`}</div></td>
              <td class="num">${fmtBytes(c.size)}</td><td class="dt-share"><div class="bar"><div style="width:${c.pct}%"></div></div><small class="muted">${c.pct}%</small></td><td class="num">${c.dir ? num(c.files) : ''}</td></tr>`).join('')}</table>` : empty('folder', 'This folder is empty')}</div>
          <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('file')}Largest files</h3>${d.largest.length ? `<table><tr><th>File</th><th>Size</th><th>Modified</th></tr>${d.largest.map((f) => `<tr>
            <td class="dt-path"><button class="link" data-file="${esc(f.path)}" title="Show in File Manager">${esc(f.path)}</button></td><td class="num">${fmtBytes(f.size)}</td><td class="num">${fmtDate(f.mtime)}</td></tr>`).join('')}</table>` : '<p class="muted">No files</p>'}</div>`;
        el.onclick = (e) => {
          const b = e.target.closest('[data-p],[data-file]'); if (!b) return;
          if (b.dataset.p) show(b.dataset.p);
          else { sessionStorage.setItem('fm_path', b.dataset.file.replace(/\/[^/]*$/, '') || '/'); location.hash = 'files'; }
        };
        $('#rf', el).onclick = () => show(d.path, true);
        $('#fm', el).onclick = () => { sessionStorage.setItem('fm_path', d.path); location.hash = 'files'; };
      };
      await show('');
    }});
})();
