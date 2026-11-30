// Monitoring: uptime checks (all users, own sites) + resource alerts (admin)
(() => {
  const pct = (v) => v == null ? '-' : (v >= 99.995 ? '100' : v.toFixed(2)) + '%';
  const pctCls = (v) => v == null ? '' : v >= 99.5 ? 'ok' : v >= 97 ? 'warn' : 'bad';

  // inline SVG sparkline of response times; failed probes drawn as red ticks
  function sparkSvg(rs, w = 160, h = 34) {
    if (!rs || rs.length < 2) return '<span class="muted" style="font-size:12px">collecting…</span>';
    const max = Math.max(...rs.map((r) => r.ms), 50) * 1.1, step = w / (rs.length - 1);
    const pts = rs.map((r, i) => `${(i * step).toFixed(1)},${(h - 2 - (r.ms / max) * (h - 6)).toFixed(1)}`);
    const fails = rs.map((r, i) => r.ok ? '' : `<line x1="${(i * step).toFixed(1)}" x2="${(i * step).toFixed(1)}" y1="0" y2="${h}" stroke="var(--red)" stroke-width="2" opacity=".8"/>`).join('');
    return `<svg class="mon-spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" preserveAspectRatio="none" aria-hidden="true">
      <polygon points="0,${h} ${pts.join(' ')} ${w},${h}" fill="var(--green)" opacity=".12"/>
      <polyline points="${pts.join(' ')}" fill="none" stroke="var(--green)" stroke-width="1.6" stroke-linejoin="round"/>${fails}</svg>`;
  }
  // 7-day hourly availability bar
  function uptimeBar(hourly) {
    const now = Math.floor(Date.now() / 3600000), map = Object.fromEntries(hourly.map((x) => [x.hour, x]));
    const cells = [];
    for (let i = 167; i >= 0; i--) {
      const x = map[now - i], p = x && x.total ? x.up / x.total : null;
      cells.push(`<i class="${p == null ? '' : p >= 0.999 ? 'ok' : p >= 0.95 ? 'warn' : 'bad'}" title="${new Date((now - i) * 3600000).toLocaleString()}: ${p == null ? 'no data' : (p * 100).toFixed(1) + '%'}"></i>`);
    }
    return `<div class="mon-bar">${cells.join('')}</div>`;
  }

  async function checkModal(c, hosts, done) {
    const own = c ? '' : await ownerField();
    modal({title: c ? `Edit check: ${c.name}` : 'Add uptime check', body: `
      <label>URL<input name="url" value="${esc(c?.url || '')}" placeholder="https://${esc(hosts?.[0] || 'example.com')}/" ${hosts ? 'list="mon-hosts"' : ''}></label>
      ${hosts ? `<datalist id="mon-hosts">${hosts.map((h) => `<option value="https://${esc(h)}/">`).join('')}</datalist><p class="muted" style="font-size:12.5px;margin-top:-6px">You can monitor your own websites: ${esc(hosts.join(', ') || 'none yet')}</p>` : ''}
      <label>Name<input name="name" value="${esc(c?.name || '')}" placeholder="defaults to the host name"></label>
      <div class="row3"><label>Check every<select name="interval">${[1, 5, 15].map((n) => `<option value="${n}" ${(c?.interval || 5) === n ? 'selected' : ''}>${n} minute${n > 1 ? 's' : ''}</option>`).join('')}</select></label>
      <label>Expected status<input name="expect" type="number" value="${c?.expect || 200}"></label>
      <label>Timeout (s)<input name="timeout" type="number" min="2" max="60" value="${c?.timeout || 10}"></label></div>
      <label>Keyword that must appear (optional)<input name="keyword" value="${esc(c?.keyword || '')}" placeholder="e.g. Add to cart"></label>${own}`,
    onOk: async (r) => { const j = await POST(c ? `/api/monitor/${c.id}/update` : '/api/monitor/', formData(r)); toast(j.msg); done(); }});
  }

  async function historyModal(id) {
    const h = await GET(`/api/monitor/${id}/history`);
    modal({title: `History: ${h.name}`, wide: true, cancelText: 'Close', body: `
      <div class="grid g3"><div class="stat"><div class="num">${pct(h.uptime24)}</div><div class="lbl">Uptime 24 h</div></div><div class="stat"><div class="num">${pct(h.uptime7)}</div><div class="lbl">Uptime 7 days</div></div>
      <div class="stat"><div class="num">${h.avg_ms == null ? '-' : h.avg_ms + ' ms'}</div><div class="lbl">Avg response</div></div></div>
      <p class="muted" style="margin:14px 0 6px;font-size:12.5px">Availability, last 7 days (hourly)</p>${uptimeBar(h.hourly)}
      <p class="muted" style="margin:14px 0 6px;font-size:12.5px">Response time, last ${h.recent.length} checks</p><div class="mon-big">${sparkSvg(h.recent, 800, 90)}</div>
      <h4 style="margin:16px 0 6px">Recent failures</h4>${h.incidents.length ? `<table><tr><th>Time</th><th>Status</th><th>Error</th></tr>${h.incidents.map((x) => `<tr><td class="num">${fmtTime(x.time)}</td><td>${x.code || '-'}</td><td class="wrap">${esc(x.error)}</td></tr>`).join('')}</table>` : empty('check', 'No failures recorded')}`});
  }

  let refreshT = null;
  async function checksTab(c) {
    const d = await GET('/api/monitor/');
    const up = d.checks.filter((x) => x.enabled && x.status === 'up').length, down = d.checks.filter((x) => x.enabled && x.status === 'down').length;
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="add">${ic('plus')}Add check</button><button class="btn" id="rf">${ic('refresh')}Refresh</button><span class="sp"></span>
      <span class="tag ok">${up} up</span>${down ? `<span class="tag bad">${down} down</span>` : ''}</div>
      <div class="card tbl-wrap">${d.checks.length ? `<table><tr><th>Check</th><th>Status</th><th>Response</th><th>Uptime 24h / 7d</th><th>SSL</th><th>Actions</th></tr>${d.checks.map((x) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('activity')}</span><div><b>${esc(x.name)}</b>${x.owner ? ` <span class="tag violet">${esc(x.owner)}</span>` : ''}<br><small class="muted">${esc(x.url)} · every ${x.interval} min${x.keyword ? ' · keyword' : ''}</small></div></div></td>
        <td>${!x.enabled ? '<span class="tag">Paused</span>' : x.suspended ? '<span class="tag warn">Suspended</span>' : x.status === 'up' ? '<span class="tag ok">Up</span>' : x.status === 'down' ? `<span class="tag bad" title="${esc(x.last_error)}">Down</span>` : '<span class="tag blue">Pending</span>'}
          ${x.last_check ? `<br><small class="muted">${relTime(x.last_check)}</small>` : ''}</td>
        <td>${sparkSvg(x.recent)}<br><small class="muted">${x.last_ms ? x.last_ms + ' ms' : ''}${x.avg_ms ? ` · avg ${x.avg_ms} ms` : ''}</small></td>
        <td><span class="tag ${pctCls(x.uptime24)}">${pct(x.uptime24)}</span> <span class="tag ${pctCls(x.uptime7)}">${pct(x.uptime7)}</span></td>
        <td>${x.url.startsWith('https://') ? (x.ssl_days == null ? '<span class="muted">-</span>' : `<span class="tag ${x.ssl_days < 7 ? 'bad' : x.ssl_days < 21 ? 'warn' : 'ok'}">${x.ssl_days} days</span>`) : '<span class="muted">http</span>'}</td>
        <td class="acts"><button class="link" data-run="${x.id}">Run</button><button class="link" data-hist="${x.id}">History</button><button class="link" data-ed="${x.id}">Edit</button>
          <button class="link" data-tg="${x.id}">${x.enabled ? 'Pause' : 'Resume'}</button><button class="link red" data-del="${x.id}">Delete</button></td></tr>`).join('')}</table>`
        : empty('activity', 'No uptime checks yet. Add your website URL to get alerted when it goes down.')}</div>`;
    $('#add', c).onclick = () => checkModal(null, d.hosts, () => checksTab(c));
    $('#rf', c).onclick = () => checksTab(c);
    c.onclick = async (e) => {
      const b = e.target.closest('[data-run],[data-hist],[data-ed],[data-tg],[data-del]'); if (!b) return;
      const ds = b.dataset, x = d.checks.find((r) => r.id == (ds.run || ds.hist || ds.ed || ds.tg || ds.del));
      if (ds.run) { b.disabled = true; try { const j = await POST(`/api/monitor/${x.id}/run`); toast(j.msg, !j.data.ok); } finally { checksTab(c); } }
      if (ds.hist) historyModal(x.id);
      if (ds.ed) checkModal(x, d.hosts, () => checksTab(c));
      if (ds.tg) { await POST(`/api/monitor/${x.id}/toggle`); checksTab(c); }
      if (ds.del && await confirmBox(`Delete check <b>${esc(x.name)}</b> and its history?`, 'Delete')) { await POST(`/api/monitor/${x.id}/delete`); checksTab(c); }
    };
    clearTimeout(refreshT);   // auto-refresh once a minute while this tab is open (postponed while a dialog is open)
    const tick = () => { if (!document.body.contains(c)) return; if ($('.modal-bg')) refreshT = setTimeout(tick, 15000); else checksTab(c); };
    refreshT = setTimeout(tick, 60000);
  }

  async function alertsTab(c) {
    const d = await GET('/api/monitor/alerts'), s = d.settings, cur = d.current;
    const meterRow = (label, v, thr, unit = '%', max = 100) => `<div><div class="mini" style="margin:0"><span>${label}</span><span>${v}${unit}${thr ? ` <small class="muted">/ alert at ${thr}${unit}</small>` : ''}</span></div>
      <div class="${barCls(v / max * 100)}"><div style="width:${Math.min(100, v / max * 100)}%"></div></div></div>`;
    c.innerHTML = `<div class="grid g2"><div class="card" id="al"><h3>${ic('bell')}Resource alerts<span class="sp"></span>${pill(s.enabled, 'On', 'Off')}</h3>
        <label class="chk"><input type="checkbox" name="enabled" ${s.enabled ? 'checked' : ''}> Send alerts when a threshold is crossed</label>
        <div class="row2"><label>CPU % (0 = off)<input type="number" name="cpu" min="0" max="100" value="${s.cpu}"></label><label>RAM %<input type="number" name="ram" min="0" max="100" value="${s.ram}"></label></div>
        <div class="row2"><label>Disk %<input type="number" name="disk" min="0" max="100" value="${s.disk}"></label><label>Load average (1 min)<input type="number" step="0.1" name="load" min="0" value="${s.load}" placeholder="e.g. ${cur.cores * 2}"></label></div>
        <div class="row2"><label>Alert after (consecutive minutes)<input type="number" name="duration" min="1" max="30" value="${s.duration}"></label><label>Cooldown between alerts (minutes)<input type="number" name="cooldown" min="1" value="${s.cooldown}"></label></div>
        <h3 style="margin-top:8px">${ic('mail')}Notification channels</h3>
        <label>Email to<input name="email" type="email" value="${esc(s.email)}" placeholder="ops@yourcompany.com"></label>
        <label>Webhook URL (Slack, Discord, Telegram bot API…)<input name="webhook" value="${esc(s.webhook)}" placeholder="https://hooks.slack.com/services/..."></label>
        <label>Telegram chat id (only for the Telegram sendMessage URL)<input name="telegram_chat" value="${esc(s.telegram_chat)}" placeholder="-1001234567890"></label>
        <label class="chk"><input type="checkbox" name="notify_checks" ${s.notify_checks ? 'checked' : ''}> Also notify when an admin uptime check goes down / up</label>
        <details><summary class="muted" style="cursor:pointer;margin:6px 0 10px">SMTP server (optional, otherwise local sendmail is used)</summary>
          <div class="row2"><label>SMTP host<input name="smtp_host" value="${esc(s.smtp_host)}" placeholder="smtp.gmail.com"></label><label>Port<input type="number" name="smtp_port" value="${s.smtp_port}"></label></div>
          <div class="row2"><label>Username<input name="smtp_user" value="${esc(s.smtp_user)}" autocomplete="off"></label><label>Password<input type="password" name="smtp_pass" value="${esc(s.smtp_pass)}" autocomplete="new-password"></label></div>
          <label>From address<input name="smtp_from" value="${esc(s.smtp_from)}" placeholder="alerts@yourdomain.com"></label></details>
        <div class="toolbar" style="margin:0"><button class="btn primary" id="sv">Save</button><button class="btn" id="ts">${ic('bolt')}Send test</button></div></div>
      <div class="card"><h3>${ic('cpu')}Right now</h3>${meterRow('CPU', cur.cpu, s.cpu)}${meterRow('Memory', cur.ram, s.ram)}${meterRow('Disk', cur.disk, s.disk)}
        ${meterRow('Load', cur.load, s.load || 0, '', Math.max(cur.cores, s.load || 0, cur.load))}
        <p class="muted" style="font-size:12.5px;margin-bottom:0">${cur.cores} CPU cores. Alerts are also written to the panel <a href="#logs">Logs</a>.</p></div></div>
      <div class="card tbl-wrap"><h3>${ic('list')}Alert log<span class="sp"></span>${d.log.length ? '<button class="btn sm" id="clr">Clear</button>' : ''}</h3>${d.log.length ? `<table><tr><th>Time</th><th>Metric</th><th>Message</th><th>Sent via</th></tr>${d.log.map((l) => `<tr>
        <td class="num">${fmtTime(l.time)}</td><td><span class="tag bad">${esc(l.metric)}</span></td><td class="wrap">${esc(l.message)}</td><td class="wrap muted">${esc(l.sent || '-')}</td></tr>`).join('')}</table>` : empty('bell', 'No alerts sent')}</div>`;
    const box = $('#al', c);
    $('#sv', c).onclick = async () => { const j = await POST('/api/monitor/alerts', formData(box)); toast(j.msg); alertsTab(c); };
    $('#ts', c).onclick = async () => { await POST('/api/monitor/alerts', formData(box)); const j = await POST('/api/monitor/alerts/test'); toast(j.msg); };
    if ($('#clr', c)) $('#clr', c).onclick = async () => { if (await confirmBox('Clear the alert log?', 'Clear')) { await POST('/api/monitor/alerts/log/clear'); alertsTab(c); } };
  }

  EC.page({key: 'monitor', crumb: 'Monitoring', heading: 'Uptime <em>monitoring.</em>', sub: 'Website uptime checks, response times, SSL expiry and server alerts',
    icon: 'activity', section: 'System', after: 'firewall', view: async (el) => {
      const TABS = [['checks', 'Uptime checks', checksTab]];
      if (isAdmin()) TABS.push(['alerts', 'Resource alerts', alertsTab]);
      el.innerHTML = `${TABS.length > 1 ? `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div>` : ''}<div id="mon-c"></div>`;
      const c = $('#mon-c', el);
      const show = (k) => { clearTimeout(refreshT); $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k)); c.onclick = null; c.innerHTML = '<div class="empty">Loading…</div>'; TABS.find((t) => t[0] === k)[2](c); };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      onLeave(() => clearTimeout(refreshT));
      show('checks');
    }});
})();
