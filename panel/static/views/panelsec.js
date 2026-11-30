// Panel Security: audit, sessions, sign-in history, IP allow-lists, password + lockout policy, security headers.
// Also adds "Sessions & sign-ins" to every user's Settings page and prompts for an expired password.
(() => {
  const rel = (t) => { if (!t) return '-'; const s = Math.floor(Date.now() / 1000 - t); return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`; };
  const resTag = (r) => r.ok ? '<span class="tag ok">Success</span>' : `<span class="tag bad">Failed</span>${r.reason ? ` <small class="muted">${esc(r.reason.replace(/_/g, ' '))}</small>` : ''}`;
  const yes = (v) => v ? `<span class="tag ok">${ic('lock')}2FA</span>` : '<span class="muted">-</span>';

  // ------------------------------------------------------------------ shared: own sessions card
  function sessionsTable(rows, revokeUrl, showUser) {
    if (!rows.length) return empty('users', 'No active sessions');
    return `<table><tr>${showUser ? '<th>User</th>' : ''}<th>Device</th><th>IP address</th><th>Signed in</th><th>Last active</th><th></th></tr>${rows.map((s) => `<tr>
      ${showUser ? `<td><b>${esc(s.username)}</b> ${s.role === 'admin' ? '<span class="tag violet">admin</span>' : ''}</td>` : ''}
      <td><div class="name-cell"><span class="ni">${ic(/iPhone|Android|iPad/.test(s.device) ? 'cpu' : 'server')}</span><div><b>${esc(s.device)}</b>${s.current ? ' <span class="tag ok">This session</span>' : ''}${s.twofa ? ' <span class="tag blue">2FA</span>' : ''}</div></div></td>
      <td class="num">${esc(s.ip)}</td><td class="num">${fmtTime(s.created)}</td><td class="num">${rel(s.last_seen)}</td>
      <td class="acts">${s.current ? '' : `<button class="link red" data-rv="${esc(s.id)}" data-url="${esc(revokeUrl(s))}">Sign out</button>`}</td></tr>`).join('')}</table>`;
  }
  function loginsTable(rows, showUser) {
    if (!rows.length) return empty('lock', 'No sign-ins recorded yet');
    return `<table><tr><th>Time</th>${showUser ? '<th>User</th>' : ''}<th>IP address</th><th>Device</th><th>Result</th><th>2FA</th></tr>${rows.map((r) => `<tr>
      <td class="num">${fmtTime(r.time)}</td>${showUser ? `<td><b>${esc(r.username)}</b></td>` : ''}<td class="num">${esc(r.ip)}</td><td>${esc(r.device)}</td><td>${resTag(r)}</td><td>${yes(r.twofa)}</td></tr>`).join('')}</table>`;
  }
  function bindRevoke(root, after) {
    root.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-rv]'); if (!b) return;
      const j = await POST(b.dataset.url); toast(j.msg); after();
    });
  }
  function pwModal(policy, forced) {
    modal({title: forced ? 'Your password has expired' : 'Change password', okText: 'Change password', body: `
      ${forced ? '<div class="hero-note" style="margin-bottom:12px">' + ic('alert') + '<div>Your password is older than the allowed age. Choose a new one to continue.</div></div>' : ''}
      <label>Current password<input name="current" type="password" autocomplete="current-password"></label>
      <label>New password<input name="password" type="password" autocomplete="new-password"></label>
      <p class="muted" style="margin:0;font-size:12.5px">At least ${policy.min} characters, ${policy.classes} of: lowercase, uppercase, digits, symbols${policy.common ? '; not a common password' : ''}. Other sessions are signed out.</p>`,
    onOk: async (r) => { const j = await POST('/api/panelsec/my/password', formData(r)); toast(j.msg); if (location.hash.startsWith('#settings')) reload(); }});
  }

  async function mySecurityCard(host) {
    const card = document.createElement('div');
    card.className = 'card'; card.id = 'psec-my'; card.style.gridColumn = '1 / -1';
    host.appendChild(card);
    const draw = async () => {
      let d; try { d = await GET('/api/panelsec/my'); } catch (e) { card.remove(); return; }
      const lim = [d.idle_min ? `idle timeout ${d.idle_min} min` : '', d.max_hours ? `sessions end after ${d.max_hours} h` : ''].filter(Boolean).join(', ');
      card.innerHTML = `<h3>${ic('shield')}Sessions &amp; sign-ins<span class="sp"></span><button class="btn sm" id="ps-pw">${ic('key')}Change password</button><button class="btn sm danger" id="ps-out">Sign out other sessions</button></h3>
        <p class="muted" style="margin-top:0">You are connecting from <code>${esc(d.ip)}</code>. Password changed ${rel(d.pw_changed)}${d.pw_expires ? `, expires ${fmtDate(d.pw_expires)}` : ''}${d.pw_expired ? ' <span class="tag bad">expired</span>' : ''}.${lim ? ' Security: ' + esc(lim) + '.' : ''}</p>
        <div class="tbl-wrap">${sessionsTable(d.sessions, (s) => `/api/panelsec/my/sessions/${s.id}/revoke`, false)}</div>
        <h3 style="margin-top:16px">${ic('list')}Recent sign-ins<span class="sp"></span>${d.logins.length > 8 ? '<button class="link" id="ps-more">Show all</button>' : ''}</h3>
        <div class="tbl-wrap" id="ps-log">${loginsTable(d.logins.slice(0, 8), false)}</div>`;
      $('#ps-out', card).onclick = async () => { if (await confirmBox('Sign out every other browser and device that is signed in to your account?', 'Sign out')) { const j = await POST('/api/panelsec/my/signout-others'); toast(j.msg); draw(); } };
      $('#ps-pw', card).onclick = () => pwModal(d.policy, false);
      const more = $('#ps-more', card); if (more) more.onclick = () => { $('#ps-log', card).innerHTML = loginsTable(d.logins, false); more.remove(); };
    };
    bindRevoke(card, draw);
    draw();
  }

  // Settings page: append the per-user security card (views is app.js's global view registry)
  if (typeof views !== 'undefined' && views.settings) {
    const orig = views.settings;
    views.settings = async (el) => { await orig(el); const grid = $('.grid', el) || el; mySecurityCard(grid); };
  }
  // expired password prompt, once per page load
  document.addEventListener('DOMContentLoaded', () => setTimeout(async () => {
    try {
      const p = await GET('/api/panelsec/my/ping');
      if (p.pw_expired) { const d = await GET('/api/panelsec/my'); pwModal(d.policy, true); }
    } catch (e) { /* ignore */ }
  }, 1500));

  // ------------------------------------------------------------------ admin tabs
  async function auditTab(c) {
    const d = await GET('/api/panelsec/admin/audit');
    const col = d.score >= 80 ? 'var(--green)' : d.score >= 50 ? 'var(--orange)' : 'var(--red)';
    const R = 52, L = 2 * Math.PI * R;
    c.innerHTML = `<div class="grid g2"><div class="card ps-score"><svg viewBox="0 0 120 120" width="132" height="132" aria-hidden="true">
        <circle cx="60" cy="60" r="${R}" fill="none" stroke="var(--line-2)" stroke-width="10"/>
        <circle cx="60" cy="60" r="${R}" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${L}" stroke-dashoffset="${L * (1 - d.score / 100)}" transform="rotate(-90 60 60)"/>
        <text x="60" y="66" text-anchor="middle" font-size="28" font-weight="700" fill="currentColor">${d.score}</text></svg>
        <div><h3 style="margin-bottom:6px">${ic('lock')}Panel hardening</h3><p class="muted" style="margin:0">${d.items.filter((i) => i.ok).length} of ${d.items.length} checks passed. This audits the panel itself - the server is covered by the Security Center.</p></div></div>
      <div class="card"><h3>${ic('info')}Locked out?</h3><p class="muted" style="margin:0">On the server: <code>eclat allowlist-off</code> clears the IP allow-lists, <code>eclat unlock</code> clears login lockouts, <code>eclat 2fa-off</code> disables admin 2FA.
        Without the <code>eclat</code> wrapper run <code>python -m modules.panelsec clear-allowlist</code> in the panel folder.</p></div></div>
      <div class="card tbl-wrap"><table><tr><th>Check</th><th>Status</th><th>Details</th><th></th></tr>${d.items.map((i) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic(i.ok ? 'check' : 'alert')}</span><b>${esc(i.label)}</b></div></td>
        <td>${i.ok ? '<span class="tag ok">Passed</span>' : `<span class="tag ${i.weight >= 10 ? 'bad' : 'warn'}">Fix</span>`}</td>
        <td class="wrap muted">${esc(i.detail)}</td><td class="acts">${i.ok || !i.fix ? '' : `<a class="btn sm" href="${esc(i.fix)}" data-fix="${esc(i.fix)}">Fix</a>`}</td></tr>`).join('')}</table></div>`;
  }

  async function sessionsTab(c, d) {
    const k = d.conf;
    c.innerHTML = `<div class="card" id="lim"><h3>${ic('clock')}Session limits</h3>
        <div class="row3"><label>Idle timeout (minutes, 0 = off)<input name="idle_min" type="number" min="0" max="1440" value="${k.idle_min}"></label>
        <label>Absolute lifetime (hours, 0 = off)<input name="max_hours" type="number" min="0" max="720" value="${k.max_hours}"></label>
        <label style="align-self:end"><button class="btn primary" id="sv">Save</button></label></div>
        <p class="muted" style="margin:0;font-size:12.5px">Background refreshes (notification bell, dashboard graphs, live log tail) do not count as activity.</p></div>
      <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('users')}Users</h3><table><tr><th>User</th><th>2FA</th><th>Sessions</th><th>Last sign-in</th><th>Password age</th><th></th></tr>${d.users.map((u) => `<tr>
        <td><b>${esc(u.username)}</b> ${u.role === 'admin' ? '<span class="tag violet">admin</span>' : ''}${u.status === 'suspended' ? ' <span class="tag bad">suspended</span>' : ''}</td>
        <td>${u.totp_enabled ? '<span class="tag ok">On</span>' : '<span class="tag warn">Off</span>'}</td><td class="num">${u.sessions}</td>
        <td class="num">${u.last_login ? `${rel(u.last_login)}<br><small class="muted">${esc(u.last_ip)}</small>` : '<span class="muted">never</span>'}</td>
        <td class="num">${rel(u.pw_changed)}${u.pw_expired ? ' <span class="tag bad">expired</span>' : ''}</td>
        <td class="acts"><button class="link" data-hist="${u.id}">Sign-ins</button><button class="link red" data-all="${u.id}" data-name="${esc(u.username)}">Sign out everywhere</button></td></tr>`).join('')}</table></div>
      <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('server')}Active sessions</h3>${sessionsTable(d.sessions, (s) => `/api/panelsec/admin/sessions/${s.id}/revoke`, true)}</div>`;
    $('#sv', c).onclick = async () => { const j = await POST('/api/panelsec/admin/settings', formData($('#lim', c))); toast(j.msg); };
    bindRevoke(c, () => show('sessions'));
    c.onclick = async (e) => {
      const b = e.target.closest('[data-all],[data-hist]'); if (!b) return;
      if (b.dataset.hist) { sessionStorage.setItem('ps-user', b.dataset.hist); show('logins'); return; }
      if (await confirmBox(`Sign <b>${esc(b.dataset.name)}</b> out of every browser and device? They must sign in again.`, 'Sign out')) { const j = await POST(`/api/panelsec/admin/users/${b.dataset.all}/signout`); toast(j.msg); show('sessions'); }
    };
  }

  async function loginsTab(c, d0) {
    const uid = sessionStorage.getItem('ps-user') || '';
    sessionStorage.removeItem('ps-user');
    const d = uid ? await GET('/api/panelsec/admin/overview?user_id=' + encodeURIComponent(uid)) : d0;
    const now = d.now;
    c.innerHTML = `<div class="grid g3"><div class="card sc"><div class="sc-h"><span class="ico">${ic('check')}</span>Successful sign-ins (24 h)</div><div class="big">${d.stats.ok24}</div></div>
        <div class="card sc"><div class="sc-h"><span class="ico">${ic('ban')}</span>Failed sign-ins (24 h)</div><div class="big">${d.stats.failed24}</div></div>
        <div class="card sc"><div class="sc-h"><span class="ico">${ic('lock')}</span>Locked out now</div><div class="big">${d.lockouts.filter((l) => l.locked_until > now).length}</div></div></div>
      <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('ban')}Lockouts<span class="sp"></span>${d.lockouts.length ? '<button class="btn sm" id="unall">Clear all</button>' : ''}</h3>
        ${d.lockouts.length ? `<table><tr><th>Key</th><th>Failures</th><th>Backoff level</th><th>Locked until</th><th></th></tr>${d.lockouts.map((l) => `<tr><td><code>${esc(l.key)}</code></td><td class="num">${l.fails}</td><td class="num">${l.level}</td>
          <td class="num">${l.locked_until > now ? `<span class="tag bad">${fmtTime(l.locked_until)}</span>` : '<span class="muted">not locked</span>'}</td><td class="acts"><button class="link" data-un="${esc(l.key)}">Unlock</button></td></tr>`).join('')}</table>` : empty('check', 'Nobody is locked out')}</div>
      <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('list')}Sign-in history<span class="sp"></span><select id="uf" style="width:auto"><option value="">All users</option>${d0.users.map((u) => `<option value="${u.id}" ${String(u.id) === uid ? 'selected' : ''}>${esc(u.username)}</option>`).join('')}</select></h3>
        ${loginsTable(d.logins, true)}</div>`;
    $('#uf', c).onchange = (e) => { sessionStorage.setItem('ps-user', e.target.value); if (!e.target.value) sessionStorage.removeItem('ps-user'); show('logins'); };
    const ua = $('#unall', c); if (ua) ua.onclick = async () => { const j = await POST('/api/panelsec/admin/lockouts/clear', {}); toast(j.msg); show('logins'); };
    c.onclick = async (e) => { const b = e.target.closest('[data-un]'); if (!b) return; const j = await POST('/api/panelsec/admin/lockouts/clear', {key: b.dataset.un}); toast(j.msg); show('logins'); };
  }

  async function accessTab(c, d) {
    const k = d.conf;
    c.innerHTML = `<div class="hero-note">${ic('alert')}<div>Only addresses in a list may sign in (empty list = everyone). Your current IP is <code>${esc(d.you)}</code>.
        If you lock yourself out, run <code>eclat allowlist-off</code> on the server (or <code>python -m modules.panelsec clear-allowlist</code> in the panel folder).</div></div>
      <div class="grid g2" id="acc">
        <div class="card"><h3>${ic('shield')}Administrator allow-list</h3><label>IP addresses or CIDR ranges, one per line<textarea name="admin_allow" rows="6" class="code" placeholder="203.0.113.10&#10;198.51.100.0/24&#10;2001:db8::/48">${esc(k.admin_allow.join('\n'))}</textarea></label>
          <p class="muted" style="margin:0;font-size:12.5px">Also applies to sessions that are already signed in.</p></div>
        <div class="card"><h3>${ic('users')}Customer allow-list (optional)</h3><label>IP addresses or CIDR ranges, one per line<textarea name="customer_allow" rows="6" class="code" placeholder="Leave empty to let customers sign in from anywhere">${esc(k.customer_allow.join('\n'))}</textarea></label>
          <p class="muted" style="margin:0;font-size:12.5px">Useful for agencies whose clients work from a fixed office network.</p></div></div>
      <p><button class="btn primary" id="sv">Save access rules</button> <button class="btn" id="me">${ic('plus')}Add my IP to the admin list</button></p>`;
    $('#me', c).onclick = () => { const t = $('[name=admin_allow]', c); if (!t.value.split(/\s+/).includes(d.you)) t.value = (t.value.trim() + '\n' + d.you).trim(); };
    $('#sv', c).onclick = async () => {
      const body = formData($('#acc', c));
      const j = await POST('/api/panelsec/admin/access', body);
      if (j.data.lockout) {
        if (!await confirmBox(`<b>Warning:</b> your current IP <code>${esc(j.data.ip)}</code> is not in the admin allow-list. Saving will sign you out and you will only get back in from an allowed address (or with <code>eclat allowlist-off</code>). Save anyway?`, 'Save and lock')) return;
        const k2 = await POST('/api/panelsec/admin/access', {...body, confirm_lockout: true}); toast(k2.msg); setTimeout(() => location.reload(), 1200); return;
      }
      toast(j.msg);
    };
  }

  async function policyTab(c, d) {
    const k = d.conf, f = d.f2b;
    const chk = (n, l) => `<label class="chk"><input type="checkbox" name="${n}" ${k[n] ? 'checked' : ''}> ${l}</label>`;
    c.innerHTML = `<div class="grid g2">
      <div class="card" id="pw"><h3>${ic('key')}Password policy</h3>
        <div class="row2"><label>Minimum length<input name="pw_min" type="number" min="8" max="64" value="${k.pw_min}"></label>
        <label>Character classes required (1-4)<input name="pw_classes" type="number" min="1" max="4" value="${k.pw_classes}"></label></div>
        <label>Password expiry (days, 0 = never)<input name="pw_expiry_days" type="number" min="0" value="${k.pw_expiry_days}"></label>
        ${chk('pw_common', 'Block common passwords (bundled list)')}
        <p class="muted" style="margin:0 0 10px;font-size:12.5px">Enforced by the change-password dialog. Users with an expired password are asked to change it after signing in.</p>
        <button class="btn primary" data-save="pw">Save</button></div>
      <div class="card" id="bf"><h3>${ic('ban')}Brute-force protection</h3>
        ${chk('bf_enabled', 'Lock out after repeated failed sign-ins')}
        <div class="row2"><label>Failures per IP<input name="bf_max" type="number" min="3" max="50" value="${k.bf_max}"></label>
        <label>Within (minutes)<input name="bf_window" type="number" min="1" value="${k.bf_window}"></label></div>
        <div class="row2"><label>First lockout (minutes, doubles each time)<input name="bf_base" type="number" min="1" value="${k.bf_base}"></label>
        <label>Longest lockout (minutes)<input name="bf_cap" type="number" min="5" value="${k.bf_cap}"></label></div>
        <p class="muted" style="margin:0 0 10px;font-size:12.5px">A username is locked after twice as many failures from any IPs. Allow-listed admin IPs skip the username lock. Stored in the database, so a restart does not reset it.</p>
        ${chk('login_alerts', 'Alert users about sign-ins from a new IP address')}
        <p class="muted" style="margin:0 0 10px;font-size:12.5px">${d.mail ? 'Sent by email (to the account email) and to the notification bell.' : 'Mail is not configured (Monitoring &gt; Alerts): alerts go to the notification bell only.'}</p>
        <button class="btn primary" data-save="bf">Save</button></div>
      <div class="card" id="f2b"><h3>${ic('shield')}Fail2ban jail for the panel<span class="sp"></span>${f.installed ? (f.active ? '<span class="tag ok">Active</span>' : '<span class="tag warn">Installed</span>') : '<span class="tag">Not installed</span>'}</h3>
        <p class="muted" style="margin-top:0">Failed panel sign-ins are written to <code>${esc(f.log)}</code>. The <code>eclat-panel</code> jail bans repeat offenders on the panel port in the firewall.${f.f2b_present ? '' : ' Install Fail2ban in the Security Center first.'}</p>
        ${chk('f2b_log', 'Write failed sign-ins to the auth log')}
        <div class="row3"><label>Max retry<input name="maxretry" type="number" min="2" value="${f.maxretry}"></label><label>Find time (s)<input name="findtime" type="number" min="60" value="${f.findtime}"></label><label>Ban time (s)<input name="bantime" type="number" min="60" value="${f.bantime}"></label></div>
        ${f.banned.length ? `<p>Banned now: ${f.banned.map((ip) => `<span class="tag bad">${esc(ip)}</span>`).join(' ')}</p>` : ''}
        <button class="btn primary" id="f2i">${f.installed ? 'Update jail' : 'Install jail'}</button> ${f.installed ? '<button class="btn danger" id="f2r">Remove</button>' : ''}</div></div>`;
    $$('[data-save]', c).forEach((b) => b.onclick = async () => { const j = await POST('/api/panelsec/admin/settings', formData($('#' + b.dataset.save, c))); toast(j.msg); });
    $('#f2i', c).onclick = async () => {
      const v = formData($('#f2b', c));
      await POST('/api/panelsec/admin/settings', {f2b_log: v.f2b_log});
      const j = await POST('/api/panelsec/admin/fail2ban', v); toast(j.msg); show('policy');
    };
    const rm = $('#f2r', c); if (rm) rm.onclick = async () => { if (await confirmBox('Remove the eclat-panel fail2ban jail?', 'Remove')) { const j = await POST('/api/panelsec/admin/fail2ban', {remove: true}); toast(j.msg); show('policy'); } };
  }

  async function headersTab(c, d) {
    const k = d.conf;
    c.innerHTML = `<div class="grid g2"><div class="card" id="hd"><h3>${ic('lock')}Security headers</h3>
        <label>Content-Security-Policy<select name="csp_mode"><option value="enforce" ${k.csp_mode === 'enforce' ? 'selected' : ''}>Enforce</option><option value="report" ${k.csp_mode === 'report' ? 'selected' : ''}>Report only (never blocks)</option><option value="off" ${k.csp_mode === 'off' ? 'selected' : ''}>Off</option></select></label>
        <label class="chk"><input type="checkbox" name="csp_strict" ${k.csp_strict ? 'checked' : ''}> Strict scripts (no inline JavaScript except known hashes)</label>
        <label class="chk"><input type="checkbox" name="hsts" ${k.hsts ? 'checked' : ''}> HSTS when the panel is opened over HTTPS</label>
        <p class="muted" style="font-size:12.5px">Always sent: X-Frame-Options DENY, X-Content-Type-Options nosniff, Referrer-Policy same-origin, Permissions-Policy (camera, microphone, location, payment, USB off), Cross-Origin-Opener-Policy.
          In enforce mode without strict scripts the strict policy is also sent as report-only, so violations below show what strict mode would block. If the UI ever breaks, run <code>eclat csp-off</code>.</p>
        <button class="btn primary" id="sv">Save</button></div>
      <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('alert')}CSP violation reports<span class="sp"></span>${d.csp.length ? '<button class="btn sm" id="clr">Clear</button>' : ''}</h3>
        ${d.csp.length ? `<table><tr><th>Time</th><th>Directive</th><th>Blocked</th></tr>${d.csp.map((r) => `<tr><td class="num">${fmtTime(r.time)}</td><td><code>${esc(r.directive)}</code></td><td class="wrap">${esc(r.blocked)}</td></tr>`).join('')}</table>` : empty('check', 'No violations reported')}</div></div>`;
    $('#sv', c).onclick = async () => { const j = await POST('/api/panelsec/admin/settings', formData($('#hd', c))); toast(j.msg); };
    const cl = $('#clr', c); if (cl) cl.onclick = async () => { await POST('/api/panelsec/admin/csp/clear'); show('headers'); };
  }

  let show = () => {};
  EC.page({key: 'panel-security', crumb: 'Panel Security', heading: 'Panel <em>security.</em>', sub: 'Sessions, sign-in history, IP allow-lists, password and lockout policy, security headers',
    icon: 'lock', section: 'System', admin: true, after: 'firewall', view: async (el) => {
      const TABS = [['audit', 'Audit', auditTab, false], ['sessions', 'Sessions', sessionsTab, true], ['logins', 'Sign-ins', loginsTab, true],
        ['access', 'Access rules', accessTab, true], ['policy', 'Passwords & lockout', policyTab, true], ['headers', 'Headers', headersTab, true]];
      el.innerHTML = `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div><div id="ps-c"></div>`;
      show = async (k) => {
        const c0 = $('#ps-c', el); if (!c0) return;
        const c = c0.cloneNode(false); c0.replaceWith(c);   // drop listeners of the previous tab
        $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k));
        c.innerHTML = '<div class="empty">Loading…</div>';
        const t = TABS.find((x) => x[0] === k) || TABS[0];
        try { await t[2](c, t[3] ? await GET('/api/panelsec/admin/overview') : null); } catch (e) { c.innerHTML = empty('alert', esc(e.message)); }
      };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      el.addEventListener('click', (e) => {   // audit "Fix" links that point at a tab of this page
        const a = e.target.closest('[data-fix]'); const m = a && /^#panel-security\?tab=(\w+)/.exec(a.dataset.fix);
        if (m) { e.preventDefault(); show(m[1]); }
      });
      const want = (/[?&]tab=(\w+)/.exec(location.hash) || [])[1];
      show(TABS.some((t) => t[0] === want) ? want : 'audit');
    }});
})();
