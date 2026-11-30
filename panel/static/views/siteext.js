/* Per-website tools: Rewrite, Redirects, Protection, Advanced, Statistics (Websites > Manage tabs) */
'use strict';
(() => {
  const T = {};
  const API = (s, p = '') => `/api/siteext/${s.id}${p}`;
  const load = (s) => GET(API(s));
  const sec = (title, icon, body, note = '') => `<div class="card sx-sec"><h3>${ic(icon)}${esc(title)}</h3>${note ? `<p class="muted sx-note">${note}</p>` : ''}${body}</div>`;
  const chk = (name, on, label) => `<label class="chk"><input type="checkbox" name="${name}" ${on ? 'checked' : ''}> ${label}</label>`;
  const val = (c, n) => { const e = $(`[name="${n}"]`, c); return e ? (e.type === 'checkbox' ? e.checked : e.value) : undefined; };
  const busy = async (btn, fn) => { btn.disabled = true; try { await fn(); } catch (e) { /* toast shown */ } finally { btn.disabled = false; } };

  // ------------------------------------------------------------------ Rewrite
  EC.siteTab({key: 'sx-rewrite', label: 'Rewrite', render: async (c, s) => {
    if (s.type === 'proxy') { c.innerHTML = `<div class="hero-note">${ic('info')}<div>URL rewrite presets apply to PHP and static sites. This site is a reverse proxy; your app handles routing.</div></div>`; return; }
    const d = await load(s), r = d.cfg.rewrite, P = Object.fromEntries(d.presets.map((p) => [p.key, p]));
    c.innerHTML = `<div class="row2"><label>Preset<select name="preset"><option value="">Panel default (no custom rules)</option>${d.presets.map((p) =>
      `<option value="${p.key}" ${p.key === r.preset ? 'selected' : ''}>${esc(p.label)}</option>`).join('')}</select></label>
      <label>Run directory (optional sub folder used as web root)<input name="rundir" value="${esc(r.rundir || '')}" placeholder="e.g. public"></label></div>
      <p class="muted sx-note" id="rdh"></p>
      <label>Rules <span class="muted" id="rmode"></span><textarea class="code sx-rules" name="custom" spellcheck="false"></textarea></label>
      <div class="toolbar"><button class="btn primary" id="sv">${ic('check')}Save &amp; reload Nginx</button></div>
      <p class="muted sx-note">Rules are Nginx directives placed inside the server block and replace the default <code>location /</code>. PHP files are still handled by the site's PHP-FPM.</p>`;
    const sel = $('[name=preset]', c), ta = $('[name=custom]', c), rd = $('[name=rundir]', c);
    const sync = () => {
      const k = sel.value, p = P[k];
      ta.readOnly = k !== 'custom';
      $('#rmode', c).textContent = k === 'custom' ? '(editable)' : '(preview)';
      ta.value = k === 'custom' ? (r.custom || (r.preset && r.preset !== 'custom' ? P[r.preset].rules : '') || 'location / { try_files $uri $uri/ /index.php?$query_string; }')
        : k ? p.rules : 'location / { try_files $uri $uri/ /index.php?$query_string; }   # built-in default';
      $('#rdh', c).innerHTML = p && p.rundir ? `${ic('info')} ${esc(p.label)} usually serves from <code>/${esc(p.rundir)}</code>. <button class="link" id="use">Use /${esc(p.rundir)}</button>` : '';
      const u = $('#use', c); if (u) u.onclick = () => { rd.value = p.rundir; };
    };
    sel.onchange = sync; sync();
    $('#sv', c).onclick = (e) => busy(e.currentTarget, async () => {
      const j = await POST(API(s, '/rewrite'), {preset: sel.value, custom: ta.value, rundir: rd.value});
      toast(j.msg);
    });
  }});

  // ------------------------------------------------------------------ Redirects
  EC.siteTab({key: 'sx-redirects', label: 'Redirects', render: async (c, s) => {
    const d = await load(s), rd = d.cfg.redirects;
    let rules = rd.rules.slice();
    const draw = () => {
      c.innerHTML = `${sec('www redirect', 'globe', `<div class="row2"><label>Canonical host<select name="www">
          <option value="">No redirect</option><option value="to_root" ${rd.www === 'to_root' ? 'selected' : ''}>www.${esc(s.domain)} → ${esc(s.domain)}</option>
          <option value="to_www" ${rd.www === 'to_www' ? 'selected' : ''}>${esc(s.domain)} → www.${esc(s.domain)}</option></select></label><div></div></div>`,
          'Both names must be on this site (add <code>www.' + esc(s.domain) + '</code> as an alias in the Domains tab).')}
        ${sec('Redirect rules', 'forward', `${rules.length ? `<div class="tbl-wrap"><table><tr><th>Source</th><th>Target</th><th>Type</th><th>Keep path</th><th></th></tr>${rules.map((r, i) =>
          `<tr><td><code>${r.src ? esc(r.src) : 'whole domain'}</code></td><td style="word-break:break-all">${esc(r.target)}</td><td><span class="tag ${r.code === 301 ? 'blue' : 'violet'}">${r.code}</span></td>
          <td>${r.keep ? 'Yes' : 'No'}</td><td class="acts"><button class="link red" data-del="${i}">Remove</button></td></tr>`).join('')}</table></div>` : empty('forward', 'No redirects yet')}
          <div class="sx-add"><div class="row2"><label>Source path (empty = whole domain)<input name="src" placeholder="/old-page"></label>
          <label>Target URL<input name="target" placeholder="https://example.com/new-page"></label></div>
          <div class="row2"><label>Type<select name="code"><option value="301">301 Permanent</option><option value="302">302 Temporary</option></select></label>
          <div>${chk('keep', false, 'Keep path (append the rest of the URL to the target)')}</div></div>
          <button class="btn" id="add">${ic('plus')}Add rule</button></div>`)}
        <div class="toolbar"><button class="btn primary" id="sv">${ic('check')}Save redirects</button></div>`;
      $$('[data-del]', c).forEach((b) => b.onclick = () => { rules.splice(+b.dataset.del, 1); rd.www = val(c, 'www'); draw(); });
      $('#add', c).onclick = () => {
        const t = val(c, 'target').trim();
        if (!/^https?:\/\//.test(t)) { toast('Target must be a full http(s):// URL', true); return; }
        rules.push({src: val(c, 'src').trim(), target: t, code: +val(c, 'code'), keep: val(c, 'keep')});
        rd.www = val(c, 'www'); draw();
      };
      $('#sv', c).onclick = (e) => busy(e.currentTarget, async () => {
        const j = await POST(API(s, '/redirects'), {www: val(c, 'www'), rules}); toast(j.msg); rd.www = val(c, 'www'); rd.rules = rules.slice();
      });
    };
    draw();
  }});

  // ------------------------------------------------------------------ Protection
  EC.siteTab(T.protect = {key: 'sx-protect', label: 'Protection', render: async (c, s) => {
    const d = await load(s), p = d.cfg.protect;
    c.innerHTML = `${sec('Directory privacy', 'lock', `${p.dirs.length ? `<div class="tbl-wrap"><table><tr><th>Folder</th><th>Users</th><th></th></tr>${p.dirs.map((x) =>
        `<tr><td><code>${esc(x.path)}</code></td><td>${x.users.map((u) => `<span class="tag">${esc(u)} <button class="link red" data-du="${esc(u)}" data-dp="${esc(x.path)}" title="Remove user">&times;</button></span>`).join(' ')}</td>
        <td class="acts"><button class="link red" data-dd="${esc(x.path)}">Unprotect</button></td></tr>`).join('')}</table></div>` : ''}
        <div class="row3"><label>Folder<input name="dpath" placeholder="/admin"></label><label>Username<input name="duser" autocomplete="off"></label>
        <label>Password<input name="dpw" type="text" autocomplete="new-password"></label></div>
        <div class="toolbar"><button class="btn" id="dadd">${ic('lock')}Protect / add user</button><button class="btn sm" id="dgen">Generate password</button></div>`,
        'Visitors must log in (HTTP basic auth) to open the folder. Passwords are stored as hashes only.')}
      <form id="pf" onsubmit="return false">
      ${sec('Hotlink protection', 'ban', `${chk('hl_on', p.hotlink.on, 'Block other websites from embedding these files')}
        <div class="row2"><label>File extensions<input name="hl_exts" value="${esc(p.hotlink.exts)}"></label>
        <label>Also allowed domains (space separated)<input name="hl_domains" value="${esc(p.hotlink.domains)}" placeholder="partner.com *.cdn.com"></label></div>`,
        'Requests with an empty referrer and from this site\'s own names are always allowed.')}
      ${sec('IP access rules', 'shield', `<div class="row2"><label>Mode<select name="ip_mode"><option value="deny">Block the listed IPs</option>
        <option value="allow" ${p.ip.mode === 'allow' ? 'selected' : ''}>Allow only the listed IPs</option></select></label><div></div></div>
        <label>IPs or CIDR ranges (one per line)<textarea name="ip_list" rows="4" class="code" placeholder="203.0.113.7&#10;198.51.100.0/24">${esc(p.ip.list.join('\n'))}</textarea></label>`)}
      ${sec('Bad bots', 'users', `${chk('bot_on', p.bots.on, 'Block these user agents (403)')}
        <label>User agent keywords (one per line)<textarea name="bot_list" rows="5" class="code">${esc(p.bots.list.join('\n'))}</textarea></label>`)}
      ${sec('Firewall', 'bolt', `${chk('waf', p.waf, 'Basic WAF: block SQL injection, XSS and path traversal patterns, and access to sensitive files (.env, .git, composer.json, *.sql, wp-config backups)')}
        ${chk('rate_on', p.rate.on, 'Rate limit requests per visitor IP')}
        <div class="row2"><label>Requests per second<input name="rate_rps" type="number" min="1" value="${p.rate.rps}"></label>
        <label>Burst (extra queued requests)<input name="rate_burst" type="number" min="0" value="${p.rate.burst}"></label></div>`,
        'Excess requests get HTTP 429.')}
      </form>
      <div class="toolbar"><button class="btn primary" id="sv">${ic('check')}Save protection</button></div>`;
    $('#dgen', c).onclick = () => { $('[name=dpw]', c).value = genPw(); };
    $('#dadd', c).onclick = (e) => busy(e.currentTarget, async () => {
      const j = await POST(API(s, '/protect/dir'), {path: val(c, 'dpath'), user: val(c, 'duser'), password: val(c, 'dpw')});
      toast(j.msg); T.protect.render(c, s);
    });
    $$('[data-du]', c).forEach((b) => b.onclick = async () => {
      if (!(await confirmBox(`Remove user <b>${esc(b.dataset.du)}</b> from ${esc(b.dataset.dp)}?`, 'Remove'))) return;
      await POST(API(s, '/protect/dir/delete'), {path: b.dataset.dp, user: b.dataset.du}); T.protect.render(c, s);
    });
    $$('[data-dd]', c).forEach((b) => b.onclick = async () => {
      if (!(await confirmBox(`Remove password protection from <b>${esc(b.dataset.dd)}</b>?`, 'Remove'))) return;
      await POST(API(s, '/protect/dir/delete'), {path: b.dataset.dd}); T.protect.render(c, s);
    });
    $('#sv', c).onclick = (e) => busy(e.currentTarget, async () => {
      const lines = (n) => val(c, n).split('\n').map((x) => x.trim()).filter(Boolean);
      const j = await POST(API(s, '/protect'), {
        hotlink: {on: val(c, 'hl_on'), exts: val(c, 'hl_exts'), domains: val(c, 'hl_domains')},
        ip: {mode: val(c, 'ip_mode'), list: lines('ip_list')},
        bots: {on: val(c, 'bot_on'), list: lines('bot_list')},
        waf: val(c, 'waf'),
        rate: {on: val(c, 'rate_on'), rps: val(c, 'rate_rps'), burst: val(c, 'rate_burst')},
      });
      toast(j.msg);
    });
  }});

  // ------------------------------------------------------------------ Advanced
  EC.siteTab(T.advanced = {key: 'sx-advanced', label: 'Advanced', render: async (c, s) => {
    const d = await load(s), a = d.cfg.adv, isPhp = s.type === 'php';
    const defIdx = isPhp ? 'index.php index.html index.htm' : 'index.html index.htm';
    const exp = [['off', 'Off'], ['1h', '1 hour'], ['12h', '12 hours'], ['1d', '1 day'], ['7d', '7 days'], ['30d', '30 days (default)'], ['90d', '90 days'], ['365d', '1 year'], ['max', 'Max']];
    c.innerHTML = `${sec('Index documents', 'file', `<label>Order (space separated)<input name="index" value="${esc(a.index)}" placeholder="${defIdx}"></label>`, s.type === 'proxy' ? 'Not used by reverse proxy sites.' : '')}
      ${sec('Custom error pages', 'alert', `<div class="sx-errs">${['404', '403', '500', '502', '503'].map((k) =>
        `<label>${k}<input name="err_${k}" value="${esc(a.errors[k] || '')}" placeholder="/${k}.html"></label>`).join('')}</div>`, 'Path of a file inside the site, for example <code>/errors/404.html</code>. Leave empty for the Nginx default.')}
      ${sec('Traffic limit', 'activity', `${chk('lim_on', a.limit.on, 'Limit bandwidth and connections')}
        <div class="row2"><label>Speed per connection (KB/s, 0 = unlimited)<input name="lim_rate" type="number" min="0" value="${a.limit.rate_kb}"></label>
        <label>Concurrent connections per IP (0 = unlimited)<input name="lim_conn" type="number" min="0" value="${a.limit.conn}"></label></div>`)}
      ${sec('Headers', 'shield', `${chk('cors_on', a.cors.on, 'Enable CORS headers')}
        <label>Allowed origin<input name="cors_origin" value="${esc(a.cors.origin)}" placeholder="* or https://app.example.com"></label>
        ${chk('sec_headers', a.sec_headers, 'Security headers (X-Frame-Options, X-Content-Type-Options, Referrer-Policy, Permissions-Policy)')}`)}
      ${sec('Performance', 'bolt', `${chk('gzip', a.gzip, 'Gzip compression for text, CSS, JS, JSON and SVG')}
        <div class="row2"><label>Browser cache for static files<select name="expires">${exp.map(([v, l]) => `<option value="${v}" ${v === a.expires ? 'selected' : ''}>${l}</option>`).join('')}</select></label><div></div></div>
        ${isPhp ? `${chk('fc_on', a.fcgi.on, 'PHP FastCGI micro cache (skips POST, query strings, logged-in cookies and admin URLs)')}
        <div class="row2"><label>Cache successful pages for (seconds)<input name="fc_valid" type="number" min="1" value="${a.fcgi.valid}"></label>
        <div class="sx-end"><button class="btn" id="purge" ${a.fcgi.on ? '' : 'disabled'}>${ic('trash')}Purge cache</button></div></div>` : ''}`)}
      <div class="toolbar"><button class="btn primary" id="sv">${ic('check')}Save &amp; reload Nginx</button></div>`;
    $('#sv', c).onclick = (e) => busy(e.currentTarget, async () => {
      const errors = {}; ['404', '403', '500', '502', '503'].forEach((k) => { errors[k] = val(c, 'err_' + k); });
      const body = {index: val(c, 'index'), errors, limit: {on: val(c, 'lim_on'), rate_kb: val(c, 'lim_rate'), conn: val(c, 'lim_conn')},
        cors: {on: val(c, 'cors_on'), origin: val(c, 'cors_origin')}, sec_headers: val(c, 'sec_headers'), gzip: val(c, 'gzip'), expires: val(c, 'expires')};
      if (isPhp) body.fcgi = {on: val(c, 'fc_on'), valid: val(c, 'fc_valid')};
      const j = await POST(API(s, '/advanced'), body); toast(j.msg); T.advanced.render(c, s);
    });
    const pb = $('#purge', c);
    if (pb) pb.onclick = (e) => busy(e.currentTarget, async () => { const j = await POST(API(s, '/cache/purge')); toast(j.msg); });
  }});

  // ------------------------------------------------------------------ Statistics
  const bars = (daily) => {
    const max = Math.max(1, ...daily.map((x) => x.hits)), W = 640, H = 170, n = daily.length, bw = W / n;
    const lbl = (k) => { const [, m, dd] = k.split('-'); return `${+dd}/${+m}`; };
    return `<svg class="sx-chart" viewBox="0 0 ${W} ${H + 22}" preserveAspectRatio="none" role="img" aria-label="Hits per day">
      ${[0.25, 0.5, 0.75, 1].map((f) => `<line x1="0" x2="${W}" y1="${H - f * H + 0.5}" y2="${H - f * H + 0.5}" class="sx-grid"/>`).join('')}
      ${daily.map((x, i) => { const h = Math.max(1, x.hits / max * (H - 8)), v = x.visitors / max * (H - 8);
        return `<g><title>${x.day}: ${x.hits} hits, ${x.visitors} visitors, ${fmtBytes(x.bytes)}</title>
        <rect x="${i * bw + bw * 0.14}" y="${H - h}" width="${bw * 0.72}" height="${h}" rx="3" class="sx-bar"/>
        <rect x="${i * bw + bw * 0.3}" y="${H - v}" width="${bw * 0.4}" height="${v}" rx="2" class="sx-bar2"/>
        ${n <= 16 || i % Math.ceil(n / 16) === 0 ? `<text x="${i * bw + bw / 2}" y="${H + 16}" text-anchor="middle" class="sx-lbl">${lbl(x.day)}</text>` : ''}</g>`; }).join('')}
    </svg>`;
  };
  const list = (title, icon, rows, fmt = (x) => esc(x)) => {
    const max = Math.max(1, ...rows.map((r) => r.n));
    return `<div class="card sx-sec"><h3>${ic(icon)}${esc(title)}</h3>${rows.length ? `<div class="sx-list">${rows.map((r) =>
      `<div class="sx-li"><span class="sx-k" title="${esc(r.k)}">${fmt(r.k)}</span><b>${r.n.toLocaleString()}</b><i style="width:${(r.n / max * 100).toFixed(1)}%"></i></div>`).join('')}</div>`
      : '<p class="muted" style="margin:0">No data</p>'}</div>`;
  };
  const stTag = (k) => `<span class="tag ${k < '300' ? 'ok' : k < '400' ? 'blue' : k < '500' ? 'warn' : 'bad'}">${esc(k)}</span>`;
  EC.siteTab(T.stats = {key: 'sx-stats', label: 'Statistics', render: async (c, s, _r, days = 14) => {
    c.innerHTML = '<p class="muted">Analysing access log…</p>';
    const d = await GET(API(s, `/stats?days=${days}`));
    c.innerHTML = `<div class="toolbar"><div class="pills">${[7, 14, 30].map((n) => `<button data-d="${n}" class="${n === days ? 'on' : ''}">${n} days</button>`).join('')}</div>
        <span class="sp"></span><button class="btn sm" id="rf">${ic('refresh')}Refresh</button></div>
      <div class="grid g4 sx-kpi">${[['Hits', d.hits.toLocaleString()], ['Unique visitors', d.visitors.toLocaleString()], ['Page views', d.pages.toLocaleString()], ['Bandwidth', fmtBytes(d.bytes)]]
        .map(([l, v]) => `<div class="stat"><div class="num">${v}</div><div class="lbl">${l}</div></div>`).join('')}</div>
      <div class="card sx-sec"><h3>${ic('activity')}Hits per day <span class="sx-legend"><i class="a"></i>Hits <i class="b"></i>Visitors</span></h3>${bars(d.daily)}</div>
      <div class="grid g2">${list('Top pages', 'file', d.top_pages)}${list('Top referrers', 'forward', d.top_refs)}</div>
      <div class="grid g2">${list('Top visitor IPs', 'globe', d.top_ips)}${list('Status codes', 'list', d.status, stTag)}</div>
      <div class="grid g2">${list('Browsers', 'eye', d.browsers)}${list('Not found (404)', 'alert', d.not_found)}</div>
      ${list('Top user agents', 'users', d.top_uas)}
      <p class="muted sx-note">Source: <code>${esc(d.log)}</code> (and the rotated <code>.log.1</code>).${d.demo ? ' Demo mode: sample traffic generated.' : ''}</p>`;
    const again = (n) => T.stats.render(c, s, null, n);
    $$('[data-d]', c).forEach((b) => b.onclick = () => again(+b.dataset.d));
    $('#rf', c).onclick = () => again(days);
  }});

})();
