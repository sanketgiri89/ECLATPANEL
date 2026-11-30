// Security Center: checklist score, Fail2ban, malware scanner, SSH login history
(() => {
  const fmtSecs = (s) => s >= 86400 ? `${Math.round(s / 86400)} d` : s >= 3600 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 60)} min`;
  const short = (p) => { const s = String(p).replace(/\\/g, '/'); return s.length > 70 ? '…' + s.slice(-68) : s; };

  async function checklistTab(c) {
    const d = await GET('/api/secext/checklist');
    const col = d.score >= 80 ? 'var(--green)' : d.score >= 50 ? 'var(--orange)' : 'var(--red)';
    const R = 52, L = 2 * Math.PI * R;
    c.innerHTML = `<div class="grid g2 sec-top"><div class="card sec-score"><svg viewBox="0 0 120 120" width="132" height="132" aria-hidden="true">
        <circle cx="60" cy="60" r="${R}" fill="none" stroke="var(--line-2)" stroke-width="10"/>
        <circle cx="60" cy="60" r="${R}" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${L}" stroke-dashoffset="${L * (1 - d.score / 100)}" transform="rotate(-90 60 60)"/>
        <text x="60" y="66" text-anchor="middle" font-size="28" font-weight="700" fill="currentColor">${d.score}</text></svg>
        <div><h3 style="margin-bottom:6px">${ic('shield')}Security score</h3><p class="muted" style="margin:0">${d.items.filter((i) => i.ok).length} of ${d.items.length} checks passed.
        ${d.score >= 80 ? 'This server is well hardened.' : 'Fix the items marked below to harden this server.'}</p></div></div>
      <div class="card"><h3>${ic('info')}How it works</h3><p class="muted" style="margin:0">Each check is weighted by impact. Login protection (2FA, SSH keys, firewall, Fail2ban) counts most. Use the buttons to jump to the page where each item is fixed.</p></div></div>
      <div class="card tbl-wrap"><table><tr><th>Check</th><th>Status</th><th>Details</th><th></th></tr>${d.items.map((i) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic(i.ok ? 'check' : 'alert')}</span><b>${esc(i.label)}</b></div></td>
        <td>${i.ok ? '<span class="tag ok">Passed</span>' : `<span class="tag ${i.weight >= 10 ? 'bad' : 'warn'}">Fix</span>`}</td>
        <td class="wrap muted">${esc(i.detail)}</td>
        <td class="acts">${i.ok ? '' : i.action === 'auto_updates' ? '<button class="btn sm primary" data-auto>Enable</button>' : i.fix ? `<a class="btn sm" href="${esc(i.fix)}">Fix</a>` : ''}</td></tr>`).join('')}</table></div>`;
    const a = $('[data-auto]', c);
    if (a) a.onclick = async () => { const j = await POST('/api/secext/auto-updates'); watchTask(j.data.task, 'Automatic security updates', () => checklistTab(c)); };
  }

  async function f2bTab(c) {
    const d = await GET('/api/secext/fail2ban');
    if (!d.installed) {
      c.innerHTML = `<div class="card">${empty('shield', 'Fail2ban is not installed. It watches log files and bans IPs that keep failing to log in.')}
        <p style="text-align:center"><button class="btn primary" id="inst">${ic('plus')}Install Fail2ban</button></p></div>`;
      $('#inst', c).onclick = async () => { const j = await POST('/api/secext/fail2ban/install'); watchTask(j.data.task, 'Install Fail2ban', () => f2bTab(c)); };
      return;
    }
    c.innerHTML = `<div class="card"><h3>${ic('shield')}Fail2ban<span class="sp"></span>${pill(d.running, 'Running', 'Stopped')}
        <button class="btn sm" data-svc="${d.running ? 'restart' : 'start'}">${d.running ? 'Restart' : 'Start'}</button>${d.running ? '<button class="btn sm" data-svc="stop">Stop</button>' : ''}</h3>
        <div class="toolbar" style="margin:0"><input id="bip" placeholder="IP address to ban" style="max-width:220px"><select id="bj" style="width:auto">${d.jails.filter((j) => j.active).map((j) => `<option>${esc(j.name)}</option>`).join('')}</select>
        <button class="btn danger" id="ban">${ic('ban')}Ban IP</button><span class="sp"></span><span class="muted" style="font-size:12px">Config: <code>${esc(d.file)}</code></span></div></div>
      <div class="card tbl-wrap"><table><tr><th>Jail</th><th>Status</th><th>Max retry</th><th>Find time</th><th>Ban time</th><th>Banned IPs</th><th>Actions</th></tr>${d.jails.map((j) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('lock')}</span><div><b>${esc(j.name)}</b><br><small class="muted">${esc(j.label)}</small></div></div></td>
        <td>${j.enabled ? (j.active ? '<span class="tag ok">Active</span>' : '<span class="tag warn">Enabled</span>') : '<span class="tag">Off</span>'}</td>
        <td class="num">${j.maxretry}</td><td class="num">${fmtSecs(j.findtime)}</td><td class="num">${fmtSecs(j.bantime)}</td>
        <td class="wrap">${j.banned.length ? j.banned.map((ip) => `<span class="tag bad sec-ip">${esc(ip)}<button class="link" title="Unban" data-unban="${esc(ip)}" data-jail="${esc(j.name)}">&times;</button></span>`).join(' ') : '<span class="muted">none</span>'}</td>
        <td class="acts"><button class="link" data-edit="${esc(j.name)}">Settings</button><button class="link ${j.enabled ? 'red' : ''}" data-tg="${esc(j.name)}">${j.enabled ? 'Disable' : 'Enable'}</button></td></tr>`).join('')}</table></div>`;
    const jail = (n) => d.jails.find((j) => j.name === n);
    $('#ban', c).onclick = async () => { const ip = $('#bip', c).value.trim(); if (!ip) return; const j = await POST('/api/secext/fail2ban/ban', {ip, jail: $('#bj', c).value || 'sshd'}); toast(j.msg); f2bTab(c); };
    c.onclick = async (e) => {
      const b = e.target.closest('[data-svc],[data-unban],[data-edit],[data-tg]'); if (!b) return;
      if (b.dataset.svc) { const j = await POST('/api/secext/fail2ban/service', {action: b.dataset.svc}); toast(j.msg); f2bTab(c); }
      if (b.dataset.unban) { const j = await POST('/api/secext/fail2ban/unban', {ip: b.dataset.unban, jail: b.dataset.jail}); toast(j.msg); f2bTab(c); }
      if (b.dataset.tg) { const j0 = jail(b.dataset.tg); const j = await POST('/api/secext/fail2ban/jail', {name: j0.name, enabled: !j0.enabled}); toast(j.msg); f2bTab(c); }
      if (b.dataset.edit) {
        const j0 = jail(b.dataset.edit);
        modal({title: `Jail: ${j0.name}`, body: `<p class="muted" style="margin-top:0">${esc(j0.label)}. An IP is banned for <b>ban time</b> after <b>max retry</b> failures within <b>find time</b>.</p>
          <div class="row3"><label>Max retry<input name="maxretry" type="number" min="1" max="100" value="${j0.maxretry}"></label>
          <label>Find time (seconds)<input name="findtime" type="number" min="60" value="${j0.findtime}"></label>
          <label>Ban time (seconds)<input name="bantime" type="number" min="60" value="${j0.bantime}"></label></div>
          <label class="chk"><input type="checkbox" name="enabled" ${j0.enabled ? 'checked' : ''}> Jail enabled</label>`,
        onOk: async (r) => { const j = await POST('/api/secext/fail2ban/jail', {name: j0.name, ...formData(r)}); toast(j.msg); f2bTab(c); }});
      }
    };
  }

  async function malwareTab(c) {
    const d = await GET('/api/secext/malware');
    c.innerHTML = `<div class="card"><h3>${ic('search')}Scan websites</h3>
        <div class="toolbar" style="margin:0"><select id="site" style="width:auto"><option value="all">All websites</option>${d.sites.map((s) => `<option value="${s.id}">${esc(s.domain)}</option>`).join('')}</select>
        <button class="btn primary" id="sh">${ic('bolt')}Quick webshell scan</button><button class="btn" id="sc" ${d.clamav ? '' : 'disabled'}>${ic('shield')}ClamAV full scan</button>
        ${d.clamav ? '' : '<span class="muted" style="font-size:12.5px">ClamAV not installed — <a href="#apps">App Store</a></span>'}</div>
        <p class="muted" style="font-size:12.5px;margin-bottom:0">The quick scan checks PHP files for common backdoor patterns (eval(base64_decode), gzinflate, assert($_POST), preg_replace /e, shell exec of request data…) and works without ClamAV. Review findings before deleting — some plugins use these functions legitimately.</p></div>
      <div class="card tbl-wrap" id="scans"></div><div id="res"></div>
      <div class="card tbl-wrap"><h3>${ic('archive')}Quarantine</h3>${d.quarantine.length ? `<table><tr><th>Original file</th><th>Reason</th><th>Time</th><th></th></tr>${d.quarantine.map((q) => `<tr>
        <td class="wrap"><code title="${esc(q.path)}">${esc(short(q.path))}</code></td><td class="wrap muted">${esc(q.sig)}</td><td class="num">${fmtTime(q.time)}</td>
        <td class="acts">${q.missing ? '' : `<button class="link" data-qr="${esc(q.id)}">Restore</button>`}<button class="link red" data-qd="${esc(q.id)}">Delete</button></td></tr>`).join('')}</table>` : empty('archive', 'Quarantine is empty')}</div>`;
    $('#scans', c).innerHTML = d.scans.length ? `<table><tr><th>Scan</th><th>Target</th><th>Status</th><th>Files</th><th>Threats</th><th>Started</th><th></th></tr>${d.scans.map((s) => `<tr>
      <td><div class="name-cell"><span class="ni">${ic(s.engine === 'clamav' ? 'shield' : 'bolt')}</span><b>${s.engine === 'clamav' ? 'ClamAV' : 'Webshell heuristics'}</b></div></td>
      <td>${esc(s.target)}</td><td>${s.status === 'running' ? '<span class="tag blue">Running</span>' : s.status === 'done' ? '<span class="tag ok">Done</span>' : '<span class="tag bad">Failed</span>'}</td>
      <td class="num">${s.files || '-'}</td><td>${s.infected ? `<span class="tag bad">${s.infected}</span>` : '<span class="tag ok">0</span>'}</td><td class="num">${fmtTime(s.created)}</td>
      <td class="acts"><button class="link" data-view="${s.id}">Results</button>${s.task_id ? `<button class="link" data-log="${s.task_id}">Log</button>` : ''}</td></tr>`).join('')}</table>` : empty('search', 'No scans yet');
    const start = async (engine) => { const j = await POST('/api/secext/malware/scan', {engine, site: $('#site', c).value});
      watchTask(j.data.task, engine === 'clamav' ? 'ClamAV scan' : 'Webshell scan', async () => { await malwareTab(c); showRes(c, j.data.scan); }); };
    $('#sh', c).onclick = () => start('heuristic');
    $('#sc', c).onclick = () => start('clamav');
    c.onclick = async (e) => {
      const b = e.target.closest('[data-view],[data-log],[data-qr],[data-qd],[data-act]'); if (!b) return;
      const ds = b.dataset;
      if (ds.view) showRes(c, ds.view);
      if (ds.log) watchTask(ds.log, 'Scan log');
      if (ds.qr && await confirmBox('Restore this file to its original location?', 'Restore')) { await POST(`/api/secext/malware/quarantine/${ds.qr}/restore`); toast('Restored'); malwareTab(c); }
      if (ds.qd && await confirmBox('Permanently delete this quarantined file?', 'Delete')) { await POST(`/api/secext/malware/quarantine/${ds.qd}/delete`); toast('Deleted'); malwareTab(c); }
      if (ds.act) {
        if (ds.act === 'delete' && !await confirmBox(`Delete <code>${esc(short(ds.path))}</code> permanently?`, 'Delete')) return;
        const j = await POST('/api/secext/malware/action', {scan: +ds.scan, path: ds.path, action: ds.act}); toast(j.msg);
        await malwareTab(c); showRes(c, ds.scan);
      }
    };
  }
  async function showRes(c, sid) {
    const s = await GET(`/api/secext/malware/${sid}`), box = $('#res', c);
    box.innerHTML = `<div class="card tbl-wrap"><h3>${ic('alert')}Results: ${esc(s.engine === 'clamav' ? 'ClamAV' : 'Webshell heuristics')} · ${esc(s.target)}<span class="sp"></span><span class="muted" style="font-size:12px">${fmtTime(s.created)}</span></h3>
      ${s.findings.length ? `<table><tr><th>File</th><th>Detection</th><th>State</th><th>Actions</th></tr>${s.findings.map((f) => {
        const st = f.state || 'found';
        return `<tr><td class="wrap"><code title="${esc(f.path)}">${esc(short(f.path))}</code></td><td class="wrap"><span class="tag ${f.engine === 'clamav' ? 'bad' : 'warn'}">${esc(f.sig)}</span></td>
        <td>${st === 'found' ? '<span class="tag bad">Found</span>' : `<span class="tag">${esc(st)}</span>`}</td>
        <td class="acts">${st === 'found' ? ['quarantine', 'delete', 'ignore'].map((a) => `<button class="link ${a === 'delete' ? 'red' : ''}" data-act="${a}" data-scan="${s.id}" data-path="${esc(f.path)}">${a[0].toUpperCase() + a.slice(1)}</button>`).join('') : ''}</td></tr>`; }).join('')}</table>`
        : empty('check', s.status === 'running' ? 'Scan still running…' : 'No threats found')}</div>`;
    box.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  }

  async function sshTab(c) {
    const d = await GET('/api/secext/ssh-logins');
    c.innerHTML = `<div class="grid g2">
      <div class="card tbl-wrap"><h3>${ic('check')}Successful logins<span class="sp"></span><span class="muted" style="font-size:12px">Your IP: ${esc(d.you)}</span></h3>${d.success.length ? `<table><tr><th>User</th><th>From</th><th>When</th><th></th></tr>${d.success.map((s) => `<tr>
        <td><b>${esc(s.user)}</b>${s.method ? ` <small class="muted">${esc(s.method)}</small>` : ''}</td><td><code>${esc(s.ip)}</code></td><td class="num">${s.time ? fmtTime(s.time) : ''}</td>
        <td>${s.still ? '<span class="tag ok">Online</span>' : ''}</td></tr>`).join('')}</table>` : empty('user', 'No login records')}</div>
      <div class="card tbl-wrap"><h3>${ic('alert')}Failed logins by IP</h3>${d.failed.length ? `<table><tr><th>IP</th><th>Attempts</th><th>Usernames tried</th><th>Last</th><th></th></tr>${d.failed.map((f) => `<tr>
        <td><code>${esc(f.ip)}</code></td><td><span class="tag ${f.count > 100 ? 'bad' : 'warn'}">${f.count}</span></td><td class="wrap muted">${esc(f.users.join(', '))}</td>
        <td class="num">${f.last ? relTime(f.last) : ''}</td>
        <td class="acts">${f.blocked ? '<span class="tag">Blocked</span>' : f.ip === d.you ? '<span class="tag blue">You</span>' : `<button class="btn sm danger" data-block="${esc(f.ip)}">${ic('ban')}Block</button>`}${f.banned ? '<span class="tag warn">Banned</span>' : ''}</td></tr>`).join('')}</table>` : empty('shield', 'No failed logins found')}</div></div>`;
    c.onclick = async (e) => {
      const b = e.target.closest('[data-block]'); if (!b) return;
      if (await confirmBox(`Block <b>${esc(b.dataset.block)}</b> in the firewall? The rule appears on the Firewall page.`, 'Block')) { const j = await POST('/api/secext/block-ip', {ip: b.dataset.block}); toast(j.msg); sshTab(c); }
    };
  }

  EC.page({key: 'security-center', crumb: 'Security Center', heading: 'Security <em>center.</em>', sub: 'Security score, Fail2ban, malware scanning and SSH login history',
    icon: 'shield', section: 'System', admin: true, after: 'firewall', view: async (el) => {
      const TABS = [['check', 'Checklist', checklistTab], ['f2b', 'Fail2ban', f2bTab], ['mal', 'Malware scan', malwareTab], ['ssh', 'SSH logins', sshTab]];
      el.innerHTML = `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div><div id="sc-c"></div>`;
      const c = $('#sc-c', el);
      const show = (k) => { $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k)); c.onclick = null; c.innerHTML = '<div class="empty">Loading…</div>'; TABS.find((t) => t[0] === k)[2](c); };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      show('check');
    }});
})();
