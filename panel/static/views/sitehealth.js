/* Site Health: connection check + overview for every website (page + "Health" tab in Websites > Manage) */
(() => {
  const API = '/api/sitehealth';
  EC.icon('pulse', '<path d="M3 12h4l2.5-6 4 12 2.5-6H21"/>');
  EC.icon('xcirc', '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>');
  EC.icon('dotc', '<circle cx="12" cy="12" r="4"/>');

  const ST = {ok: ['ok', 'Healthy', 'check'], warn: ['warn', 'Needs attention', 'alert'], fail: ['bad', 'Problem', 'xcirc'], info: ['', 'Info', 'info']};
  const GROUP_LABEL = {dns: 'DNS', http: 'Web', ssl: 'SSL', server: 'Server', apps: 'Apps'};
  const ago = (t) => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 60 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`; };
  const closeModals = () => $$('.modal-bg').forEach((x) => x.remove());

  // ------------------------------------------------------------------ fixes (existing endpoints where they exist)
  const FIX = {
    ssl: (s) => POST(`/api/sites/${s.id}/ssl`, {type: 'letsencrypt', force_https: true}),
    force_https: (s) => POST(`/api/domaintools/${s.id}/https`, {on: true}),
    start: (s) => POST(`/api/sites/${s.id}/toggle`),
    www: (s) => POST('/api/domaintools/alias', {site_id: s.id, domain: 'www.' + s.domain}),
    vhost: (s) => POST(`${API}/${s.id}/fix`, {action: 'vhost'}),
    php: (s) => POST(`${API}/${s.id}/fix`, {action: 'php'}),
    perms: (s) => POST(`${API}/${s.id}/fix`, {action: 'perms'}),
    mkroot: (s) => POST(`${API}/${s.id}/fix`, {action: 'mkroot'}),
  };
  const CONFIRM = {ssl: 'Request a free Let\'s Encrypt certificate for every domain of this site? The domains must point to this server.',
    perms: 'Reset the owner of the site folder and remove world-write (777) permissions?', php: 'Restart PHP for this site?'};

  const ring = (score, status, size = 92) => {
    const r = size / 2 - 7, c = 2 * Math.PI * r, col = status === 'ok' ? 'var(--green)' : status === 'warn' ? 'var(--orange)' : 'var(--red)';
    return `<div class="shl-ring" style="width:${size}px;height:${size}px"><svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--line-2)" stroke-width="7"/>
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${col}" stroke-width="7" stroke-linecap="round"
        stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${(c * (1 - score / 100)).toFixed(1)}" transform="rotate(-90 ${size / 2} ${size / 2})"/></svg>
      <div><b>${score}</b><small>score</small></div></div>`;
  };
  const dot = (st, title = '') => `<span class="shl-dot ${st || 'pending'}" title="${esc(title)}"></span>`;

  function itemHtml(it, gi, ii) {
    const [cls, , icon] = ST[it.status] || ST.info;
    const lk = it.link ? `<a class="btn sm" href="${esc(it.link.href)}" data-lk="${gi}:${ii}">${ic('right')}${esc(it.link.label)}</a>` : '';
    const fx = it.fix && FIX[it.fix.action] ? `<button class="btn sm primary" data-fx="${gi}:${ii}">${ic('bolt')}${esc(it.fix.label)}</button>` : '';
    return `<div class="shl-item ${it.status}"><span class="shl-ic ${cls}">${ic(icon)}</span><div class="shl-tx"><b>${esc(it.title)}</b>
      <p>${esc(it.msg)}</p>${it.detail ? `<pre class="log shl-pre">${esc(it.detail)}</pre>` : ''}${fx || lk ? `<div class="shl-acts">${fx}${lk}</div>` : ''}</div></div>`;
  }

  function extraHtml(g) {
    const d = g.data || {};
    if (g.key === 'dns' && d.records && d.records.length) {
      const own = new Set(d.server_ips || []);
      const ips = (a) => a.length ? a.map((ip) => `<span class="tag ${own.has(ip) ? 'ok' : 'bad'}">${esc(ip)}</span>`).join(' ') : '<span class="muted">none</span>';
      return `<details class="shl-more"><summary>DNS records${d.zone ? ` · zone <b>${esc(d.zone)}</b> hosted here` : ''}</summary>
        <p class="muted shl-note">This server: ${(d.server_ips || []).map((x) => `<code>${esc(x)}</code>`).join(' ') || 'unknown'} <span class="tag">${esc(d.ip_source)}</span>${d.nameservers && d.nameservers.length ? ` · Nameservers: ${d.nameservers.map(esc).join(', ')}` : ''}</p>
        <div class="tbl-wrap"><table><tr><th>Name</th><th>A at 1.1.1.1</th><th>A at 8.8.8.8</th><th>AAAA</th></tr>${d.records.map((r) => `<tr>
          <td><b>${esc(r.name)}</b></td><td>${ips(r.by['1.1.1.1'].A)}</td><td>${ips(r.by['8.8.8.8'].A)}</td><td>${ips(r.aaaa)}</td></tr>`).join('')}</table></div></details>`;
    }
    if (g.key === 'http' && d.probes) {
      const lbl = {direct_http: 'This server · http', direct_https: 'This server · https', public_http: 'Public DNS · http', public_https: 'Public DNS · https'};
      const rows = Object.entries(lbl).filter(([k]) => d.probes[k] && d.probes[k].chain && d.probes[k].chain.length).map(([k, l]) => {
        const p = d.probes[k];
        const chain = p.chain.map((h) => h.note ? `<span class="muted">${esc(h.url)} · ${esc(h.note)}</span>`
          : `<span class="shl-hop"><code>${esc(h.url)}</code> ${h.status ? `<span class="tag ${h.status < 400 ? (h.status < 300 ? 'ok' : 'blue') : 'bad'}">${h.status}</span>` : `<span class="tag bad">${esc(h.error || 'no answer')}</span>`}
            <small class="muted">${h.ms} ms${h.ip ? ' · ' + esc(h.ip) : ''}</small>${h.tls_error ? `<small class="shl-warn">${esc(h.tls_error)}</small>` : ''}</span>`).join(`<span class="shl-arrow">${ic('right')}</span>`);
        return `<tr><td><b>${l}</b></td><td><div class="shl-chain">${chain}</div></td></tr>`;
      });
      return rows.length ? `<details class="shl-more"><summary>Requests and redirects${d.server ? ` · server <b>${esc(d.server)}</b>` : ''}</summary>
        <div class="tbl-wrap"><table><tr><th>Path</th><th>Redirect chain</th></tr>${rows.join('')}</table></div></details>` : '';
    }
    if (g.key === 'ssl' && d.cert) {
      const c = d.cert;
      return `<details class="shl-more"><summary>Certificate details</summary><div class="kv">
        <span>Issued to</span><span>${esc(c.subject)}</span><span>Issuer</span><span>${esc(c.issuer)}${c.issuer_cn && c.issuer_cn !== c.issuer ? ' (' + esc(c.issuer_cn) + ')' : ''}</span>
        <span>Valid from</span><span>${fmtDate(c.not_before)}</span><span>Valid until</span><span>${fmtDate(c.not_after)}</span>
        <span>Covers</span><span>${(c.san || []).map(esc).join(', ') || '-'}</span></div></details>`;
    }
    if (g.key === 'server' && d.error_log && d.error_log.length) {
      return `<details class="shl-more"><summary>Last ${d.error_log.length} error log lines</summary><pre class="log shl-pre">${esc(d.error_log.join('\n'))}</pre></details>`;
    }
    return '';
  }

  function overviewHtml(r) {
    const o = r.overview || {}, s = r.site;
    const kv = [['Domain', `<b>${esc(s.domain)}</b>${s.aliases ? `<br><small class="muted">${esc(s.aliases)}</small>` : ''}`],
      ['Points to', (o.ip || []).map(esc).join(', ') || '<span class="muted">not resolving</span>'],
      ['Response', o.http_status ? `HTTP ${o.http_status} · ${o.ms} ms${o.http2 ? ' · HTTP/2' : ''}` : '<span class="muted">no answer</span>'],
      ['Web server', esc(o.server || '-')],
      ['Type', s.type === 'php' ? `PHP ${esc(s.php)}` : s.type === 'proxy' ? `Reverse proxy :${s.proxy_port}` : 'Static'],
      ['SSL', s.ssl ? (o.ssl_days != null ? `${esc(o.ssl_issuer)} · ${o.ssl_days} days left` : 'On') : '<span class="muted">off</span>'],
      ['Disk', o.disk && o.disk.total ? `${fmtBytes(o.disk.used)} of ${fmtBytes(o.disk.total)}` : '-'],
      ['Recent requests', o.requests != null ? `${o.requests} · ${o.errors5xx || 0} errors (5xx)` : '-']];
    if (isAdmin() && s.owner) kv.push(['Owner', esc(s.owner)]);
    kv.push(['Folder', `<code class="shl-root">${esc(s.root)}</code>`]);
    return `<div class="kv shl-kv">${kv.map(([a, b]) => `<span>${a}</span><span>${b}</span>`).join('')}</div>`;
  }

  // Renders a full report into `c`. opts: {site, onChange}
  async function showReport(c, siteId, fresh, opts = {}) {
    c.innerHTML = `<div class="shl-loading">${dot('pending')}<span>Checking DNS, web response, SSL and server… (up to 20 s)</span></div>`;
    let r;
    try { r = await GET(`${API}/${siteId}${fresh ? '?fresh=1' : ''}`); } catch (e) { c.innerHTML = empty('alert', 'The check could not run.'); return; }
    if (!c.isConnected) return;
    const [cls, label] = ST[r.status] || ST.info;
    c.innerHTML = `<div class="shl-head card"><div class="shl-score">${ring(r.score, r.status)}</div>
        <div class="shl-verdict"><span class="tag ${cls}">${ic((ST[r.status] || ST.info)[2])}${label}</span>
          <h3>${esc(r.verdict)}</h3><p class="muted">Checked ${ago(r.checked)} in ${(r.took_ms / 1000).toFixed(1)} s${r.demo ? ' · demo data' : ''}</p>
          <div class="shl-groups">${r.groups.map((g) => `<a href="#" data-jump="${g.key}" class="shl-gp">${dot(g.status)}${GROUP_LABEL[g.key] || esc(g.title)}</a>`).join('')}</div>
          <div class="toolbar shl-tb"><button class="btn sm" data-re>${ic('refresh')}Re-check</button>
            <a class="btn sm" href="http${r.site.ssl ? 's' : ''}://${esc(r.site.domain)}" target="_blank" rel="noopener">${ic('globe')}Open site</a></div></div></div>
      <div class="card shl-ov"><h3>${ic('info')}Overview</h3>${overviewHtml(r)}</div>
      ${r.groups.map((g, gi) => `<div class="card shl-group" id="shl-g-${g.key}"><h3>${ic(g.icon || 'list')}${esc(g.title)}<span class="sp"></span><span class="tag ${(ST[g.status] || ST.info)[0]}">${(ST[g.status] || ST.info)[1]}</span></h3>
        ${g.items.map((it, ii) => itemHtml(it, gi, ii)).join('')}${extraHtml(g)}</div>`).join('')}`;
    $('[data-re]', c).onclick = () => showReport(c, siteId, true, opts);
    $$('[data-jump]', c).forEach((a) => a.onclick = (e) => { e.preventDefault(); const t = $(`#shl-g-${a.dataset.jump}`, c); if (t) t.scrollIntoView({behavior: 'smooth', block: 'start'}); });
    $$('[data-lk]', c).forEach((a) => a.onclick = () => {
      const [gi, ii] = a.dataset.lk.split(':').map(Number), l = r.groups[gi].items[ii].link;
      try { if (l.fm) sessionStorage.setItem('fm_path', l.fm); if (l.lc) sessionStorage.setItem('lc-src', l.lc); } catch (e) { /* ignore */ }
      closeModals();
    });
    $$('[data-fx]', c).forEach((b) => b.onclick = async () => {
      const [gi, ii] = b.dataset.fx.split(':').map(Number), f = r.groups[gi].items[ii].fix;
      if (CONFIRM[f.action] && !await confirmBox(CONFIRM[f.action], f.label)) return;
      b.disabled = true; const t = b.lastChild.textContent; b.lastChild.textContent = 'Working…';
      try {
        const j = await FIX[f.action](r.site); toast(j.msg || 'Done');
        if (opts.onFixed) opts.onFixed(); else showReport(c, siteId, true, opts);
      } catch (e) { b.disabled = false; b.lastChild.textContent = t; }
    });
    if (opts.onDone) opts.onDone(r);
  }

  // ------------------------------------------------------------------ Websites > Manage > Health
  EC.siteTab({key: 'health', label: 'Health', render: async (c, site, refresh) => {
    c.innerHTML = '<div class="shl"></div>';
    // after a fix, reload the site row and this tab (the server re-checks because the site or its cache changed)
    showReport($('.shl', c), site.id, false, {onFixed: refresh});
  }});
  try { // show Health first among the feature tabs
    const i = SITE_TABS.findIndex((t) => t.key === 'health');
    if (i > 0) SITE_TABS.unshift(SITE_TABS.splice(i, 1)[0]);
  } catch (e) { /* SITE_TABS not reachable */ }

  // ------------------------------------------------------------------ Site Health page
  EC.page({key: 'sitehealth', crumb: 'Site Health', heading: 'Site <em>health.</em>', icon: 'pulse', section: 'Hosting', after: 'sites',
    sub: 'Is every website reachable, secure and working - and exactly what to fix if not',
    view: async (el) => {
      el.innerHTML = `<div class="toolbar"><button class="btn primary" id="shl-all">${ic('refresh')}Re-check all</button>
          ${isAdmin() ? `<button class="btn" id="shl-ips">${ic('server')}Server IPs</button>` : ''}
          <span class="sp"></span><div class="shl-count" id="shl-cnt"></div><input id="shl-q" placeholder="Search domain…" style="max-width:240px"></div>
        <div class="card tbl-wrap" id="shl-tbl"></div>`;
      let rows = [], alive = true;
      onLeave(() => { alive = false; });
      const counts = () => {
        const n = {ok: 0, warn: 0, fail: 0};
        rows.forEach((r) => { if (r.health) n[r.health.status] = (n[r.health.status] || 0) + 1; });
        $('#shl-cnt', el).innerHTML = `<span>${dot('ok')}${n.ok} healthy</span><span>${dot('warn')}${n.warn} attention</span><span>${dot('fail')}${n.fail} problem</span>`;
      };
      const rowHtml = (s) => {
        const h = s.health, busy = s.busy;
        const st = busy ? 'pending' : h ? h.status : 'pending';
        return `<td><div class="name-cell"><span class="ni shl-ni">${dot(st, h ? h.verdict : 'Not checked yet')}</span><div>
            <a href="#" data-open="${s.id}"><b>${esc(s.domain)}</b></a>${s.aliases ? `<br><small class="muted">${esc(s.aliases)}</small>` : ''}${isAdmin() && s.owner ? `<br><span class="tag" style="margin-top:4px">${ic('user')}${esc(s.owner)}</span>` : ''}</div></div></td>
          <td>${h && !busy ? `<span class="tag ${(ST[h.status] || ST.info)[0]}">${h.score}</span>` : '<span class="muted">-</span>'}</td>
          <td class="shl-vd">${busy ? '<span class="muted">Checking…</span>' : h ? esc(h.verdict) : '<span class="muted">Waiting…</span>'}</td>
          <td><div class="shl-mini">${['dns', 'http', 'ssl', 'server'].map((k) => `<span title="${GROUP_LABEL[k]}">${dot(h && !busy ? h.groups[k] : 'pending')}${GROUP_LABEL[k]}</span>`).join('')}</div></td>
          <td class="muted">${h && !busy ? ago(h.checked) : ''}</td>
          <td class="acts"><button class="link" data-open="${s.id}">Details</button><button class="link" data-re="${s.id}" ${busy ? 'disabled' : ''}>Re-check</button></td>`;
      };
      const render = () => {
        const q = $('#shl-q', el).value.trim().toLowerCase();
        const list = rows.filter((r) => !q || r.domain.includes(q) || (r.aliases || '').includes(q));
        $('#shl-tbl', el).innerHTML = list.length ? `<table><tr><th>Website</th><th>Score</th><th>Verdict</th><th>Checks</th><th>Checked</th><th>Actions</th></tr>
          ${list.map((s) => `<tr data-row="${s.id}">${rowHtml(s)}</tr>`).join('')}</table>` : empty('globe', rows.length ? 'No site matches.' : 'No websites yet. Add one under Websites.');
        counts();
      };
      const paint = (s) => { const tr = $(`tr[data-row="${s.id}"]`, el); if (tr) { tr.innerHTML = rowHtml(s); const heads = ['Website', 'Score', 'Verdict', 'Checks', 'Checked', 'Actions']; $$('td', tr).forEach((td, i) => { td.dataset.label = heads[i]; }); } counts(); };
      const check = async (s, fresh) => {
        s.busy = true; paint(s);
        try {
          const r = await GET(`${API}/${s.id}${fresh ? '?fresh=1' : ''}`);
          const n = {ok: 0, warn: 0, fail: 0}; r.groups.forEach((g) => g.items.forEach((i) => { n[i.status] = (n[i.status] || 0) + 1; }));
          s.health = {status: r.status, score: r.score, verdict: r.verdict, checked: r.checked, groups: Object.fromEntries(r.groups.map((g) => [g.key, g.status])), fails: n.fail, warns: n.warn};
        } catch (e) { /* toast shown */ }
        s.busy = false; if (alive) paint(s);
      };
      const runAll = async (list, fresh) => {  // 3 at a time
        const q = list.slice();
        const worker = async () => { while (q.length && alive) await check(q.shift(), fresh); };
        await Promise.all([worker(), worker(), worker()]);
      };
      const load = async () => {
        const d = await GET(`${API}/`); rows = d.sites; render();
        runAll(rows.filter((r) => !r.health || r.health.stale), false);
      };
      const details = (s) => {
        const m = modal({title: `Health of ${s.domain}`, wide: true, footer: false, body: '<div class="shl"></div>'});
        showReport($('.shl', m.root), s.id, false, {onDone: (r) => { s.health = {status: r.status, score: r.score, verdict: r.verdict, checked: r.checked, groups: Object.fromEntries(r.groups.map((g) => [g.key, g.status]))}; paint(s); }});
      };
      $('#shl-q', el).oninput = render;
      $('#shl-all', el).onclick = () => runAll(rows, true);
      if ($('#shl-ips', el)) $('#shl-ips', el).onclick = ipSettings;
      el.onclick = (e) => {
        const b = e.target.closest('[data-open],[data-re]'); if (!b) return;
        e.preventDefault();
        const s = rows.find((r) => r.id == (b.dataset.open || b.dataset.re)); if (!s) return;
        if (b.dataset.open) details(s); else if (!s.busy) check(s, true);
      };
      await load();
    }});

  async function ipSettings() {
    const d = await GET(`${API}/settings`);
    modal({title: 'Server public IPs', okText: 'Save', body: `
      <p class="muted" style="margin-top:0">Site Health compares DNS records with these addresses. They are detected automatically
        (${esc(d.source)}): ${(d.detected || []).map((x) => `<code>${esc(x)}</code>`).join(' ') || 'none found'}.</p>
      <label>Override (optional, one per line - leave empty to auto-detect)<textarea name="ips" rows="3" placeholder="203.0.113.10">${esc((d.override || []).join('\n'))}</textarea></label>
      <p class="muted" style="font-size:12.5px;margin-bottom:0">Local interface addresses: ${(d.local || []).map(esc).join(', ') || '-'}</p>`,
    onOk: async (r) => { const j = await POST(`${API}/settings`, formData(r)); toast(j.msg); }});
  }
})();
