/* SSH Access (keys, SFTP / SSH modes, connection info) and a browser terminal that runs as the customer */
'use strict';
(() => {
  const MODE_TXT = {off: 'Off', sftp: 'SFTP only', ssh: 'SSH shell'};
  const modeTag = (m) => `<span class="tag ${m === 'ssh' ? 'ok' : m === 'sftp' ? 'blue' : 'bad'}">${MODE_TXT[m] || esc(m)}</span>`;
  const wsUrl = (cid) => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/shell${cid ? `?cid=${encodeURIComponent(cid)}` : ''}`;

  // ---------------------------------------------------------------- xterm (same setup as views.terminal)
  function openShell(box, cid) {
    if (!window.Terminal) { box.innerHTML = '<p class="muted" style="padding:12px">Terminal library failed to load (no internet access to cdn.jsdelivr.net?).</p>'; return {close() {}, fit() {}}; }
    box.innerHTML = '';
    const term = new Terminal({cursorBlink: true, fontSize: 14, fontFamily: '"JetBrains Mono", ui-monospace, Consolas, monospace',
      theme: {background: '#050507', cursor: '#ff4d4d', selectionBackground: '#3d0000'}});
    const fit = new FitAddon.FitAddon(); term.loadAddon(fit); term.open(box);
    try { fit.fit(); } catch (e) { /* hidden */ }
    const ws = new WebSocket(wsUrl(cid));
    const send = (o) => ws.readyState === 1 && ws.send(JSON.stringify(o));
    ws.onopen = () => { send({t: 'r', c: term.cols, r: term.rows}); term.focus(); };
    ws.onmessage = (e) => term.write(e.data);
    ws.onclose = () => term.write('\r\n\x1b[2m[session ended]\x1b[0m\r\n');
    term.onData((d) => send({t: 'i', d}));
    const rs = () => { try { fit.fit(); send({t: 'r', c: term.cols, r: term.rows}); } catch (e) { /* hidden */ } };
    window.addEventListener('resize', rs);
    return {fit: rs, close: () => { window.removeEventListener('resize', rs); try { ws.close(); } catch (e) { /* closed */ } term.dispose(); }};
  }

  function download(name, text) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], {type: 'application/octet-stream'}));
    a.download = name; document.body.appendChild(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }

  // ---------------------------------------------------------------- one customer's SSH page (customer, or admin with cid)
  async function renderAccess(el, cid, opts = {}) {
    const q = cid ? `?cid=${cid}` : '';
    const withCid = (b = {}) => (cid ? {...b, cid} : b);
    let s = await GET('/api/ssh/' + q);
    let tab = opts.tab || 'access', term = null;
    const draw = () => {
      if (term) { term.close(); term = null; }
      const i = s.info;
      const blocked = !s.allowed ? `<div class="hero-note">${ic('lock')}<div><b>SSH access is not included${cid ? ' for this customer' : ' in your plan'}.</b> ${cid ? 'Allow it for the plan or this customer on the SSH Access admin page.' : 'Contact your hosting provider to upgrade.'}</div></div>` : '';
      el.innerHTML = `${blocked}
        <div class="tabs ssh-tabs"><button data-tab="access" class="${tab === 'access' ? 'on' : ''}">${ic('lock')}Access</button>
          <button data-tab="keys" class="${tab === 'keys' ? 'on' : ''}">${ic('key')}SSH keys <span class="tag">${s.keys.length}</span></button>
          <button data-tab="term" class="${tab === 'term' ? 'on' : ''}">${ic('term')}Terminal</button></div>
        <div id="ssh-body"></div>`;
      $$('.ssh-tabs button', el).forEach((b) => { b.onclick = () => { tab = b.dataset.tab; draw(); }; });
      const body = $('#ssh-body', el);
      if (tab === 'access') {
        body.innerHTML = `<div class="grid g2">
          <div class="card"><h3>${ic('shield')}Access mode<span class="sp"></span>${modeTag(s.effective)}</h3>
            <div class="ssh-modes">${['off', 'sftp', 'ssh'].map((m) => `<label class="ssh-mode ${s.mode === m ? 'on' : ''}"><input type="radio" name="mode" value="${m}" ${s.mode === m ? 'checked' : ''} ${s.allowed || isAdmin() ? '' : 'disabled'}>
              <b>${MODE_TXT[m]}</b><small>${m === 'off' ? 'No SSH or SFTP logins.' : m === 'sftp' ? 'Upload and download files securely. Locked to your home folder, no shell.' : 'Full command line as your own Linux user (includes SFTP, scp and rsync).'}</small></label>`).join('')}</div>
            ${s.mode !== s.effective ? `<p class="muted ssh-note">${ic('info')}Saved as ${MODE_TXT[s.mode]}, currently off${s.customer.status === 'suspended' ? ' (account suspended)' : ''}.</p>` : ''}
            <button class="btn primary" id="sv-mode" ${s.allowed || isAdmin() ? '' : 'disabled'}>Save mode</button></div>
          <div class="card"><h3>${ic('key')}Password login<span class="sp"></span>${pill(s.password_auth, 'Enabled', 'Off')}</h3>
            <p class="muted" style="margin-top:0">SSH keys are safer. Turn on password login only if your tool cannot use keys. This password is only for SSH/SFTP, not for the panel.</p>
            ${s.password_auth ? `<button class="btn danger" id="pw-off">Disable password login</button> <button class="btn" id="pw-on">Change password</button>` : `<button class="btn" id="pw-on" ${s.allowed || isAdmin() ? '' : 'disabled'}>Enable password login</button>`}</div>
          <div class="card ssh-conn"><h3>${ic('server')}Connection details</h3>
            <div class="kv"><span>Host</span><span><code class="copy" data-c="${esc(i.host)}">${esc(i.host)}</code></span>
              <span>Port</span><span><code class="copy" data-c="${esc(i.port)}">${esc(i.port)}</code></span>
              <span>Username</span><span><code class="copy" data-c="${esc(i.username)}">${esc(i.username)}</code></span>
              <span>Home folder</span><span><code class="copy" data-c="${esc(i.home)}">${esc(i.home)}</code></span></div>
            <p class="muted" style="margin-bottom:6px">Examples (click to copy):</p>
            <pre class="log ssh-cmd copy" data-c="${esc(i.sftp)}">${esc(i.sftp)}</pre>
            <pre class="log ssh-cmd copy" data-c="${esc(i.scp)}">${esc(i.scp)}</pre>
            ${s.effective === 'ssh' || s.mode === 'ssh' ? `<pre class="log ssh-cmd copy" data-c="${esc(i.ssh)}">${esc(i.ssh)}</pre><pre class="log ssh-cmd copy" data-c="${esc(i.rsync)}">${esc(i.rsync)}</pre>` : ''}</div>
          <div class="card"><h3>${ic('folder')}FileZilla / WinSCP</h3>
            <div class="kv"><span>Protocol</span><span>SFTP - SSH File Transfer Protocol</span><span>Host</span><span>${esc(i.host)}</span><span>Port</span><span>${esc(i.port)}</span>
              <span>Logon type</span><span>Key file${s.password_auth ? ' or Normal (password)' : ''}</span><span>User</span><span>${esc(i.username)}</span></div>
            <p class="muted" style="margin-bottom:0;font-size:12.5px">In FileZilla choose <b>Edit &gt; Settings &gt; SFTP &gt; Add key file</b> and select your private key; FileZilla offers to convert OpenSSH keys to its .ppk format. ${s.effective === 'sftp' ? 'In SFTP-only mode you land in your home folder and cannot leave it. rsync and ssh commands need the SSH shell mode.' : ''}</p></div></div>`;
        $$('.copy', body).forEach((c) => { c.onclick = () => copy(c.dataset.c); });
        $$('input[name=mode]', body).forEach((r) => { r.onchange = () => $$('.ssh-mode', body).forEach((l) => l.classList.toggle('on', $('input', l).checked)); });
        $('#sv-mode', body).onclick = async () => {
          const mode = ($('input[name=mode]:checked', body) || {}).value || 'off';
          const j = await POST('/api/ssh/mode', withCid({mode})); toast(j.msg); s = j.data; draw();
        };
        $('#pw-on', body).onclick = () => modal({title: s.password_auth ? 'Change SSH password' : 'Enable password login', okText: 'Save',
          body: `<label>SSH / SFTP password (10+ characters)<input name="password" value="${genPw()}" autocomplete="new-password"></label>
            <p class="muted" style="margin:0;font-size:12.5px">Copy it now. It is stored only as a system password hash.</p>`,
          onOk: async (r) => { const j = await POST('/api/ssh/password', withCid({enable: true, password: formData(r).password})); toast(j.msg); s = j.data; draw(); }});
        if ($('#pw-off', body)) $('#pw-off', body).onclick = async () => { const j = await POST('/api/ssh/password', withCid({enable: false})); toast(j.msg); s = j.data; draw(); };
      } else if (tab === 'keys') {
        body.innerHTML = `<div class="toolbar"><button class="btn primary" id="k-gen" ${s.allowed || isAdmin() ? '' : 'disabled'}>${ic('plus')}Generate key</button>
            <button class="btn" id="k-add" ${s.allowed || isAdmin() ? '' : 'disabled'}>${ic('upload')}Import public key</button><span class="sp"></span></div>
          <div class="card tbl-wrap">${s.keys.length ? `<table><tr><th>Name</th><th>Type</th><th>Fingerprint</th><th>Status</th><th>Added</th><th></th></tr>${s.keys.map((k) => `<tr>
            <td class="name-cell"><span class="ni">${ic('key')}</span><div><b>${esc(k.name)}</b>${k.comment ? `<small>${esc(k.comment)}</small>` : ''}</div></td>
            <td>${esc(k.type.replace('@openssh.com', ''))} <small class="muted">${k.bits}</small></td>
            <td><code class="ssh-fp">${esc(k.fingerprint)}</code></td>
            <td>${pill(k.authorized, 'Authorized', 'Not authorized')}</td><td class="num">${fmtDate(k.created)}</td>
            <td class="acts"><button class="link" data-auth="${k.id}" data-on="${k.authorized ? 0 : 1}">${k.authorized ? 'Deauthorize' : 'Authorize'}</button>
              <button class="link red" data-del="${k.id}">Delete</button></td></tr>`).join('')}</table>` : empty('key', 'No SSH keys yet. Generate one or import your existing public key.')}</div>
          <p class="muted" style="font-size:12.5px">Authorized keys are written to <code>~/.ssh/authorized_keys</code>. The panel manages that file: manual edits are replaced.</p>`;
        $('#k-add', body).onclick = () => {
          const m = modal({title: 'Import public key', wide: true, okText: 'Add key', body: `
            <label>Name<input name="name" placeholder="My laptop" maxlength="40"></label>
            <label>Public key (ssh-ed25519, ecdsa-sha2-* or ssh-rsa 2048+, from your .pub file)<textarea name="pubkey" class="code" rows="5" placeholder="ssh-ed25519 AAAAC3Nza... you@laptop"></textarea></label>
            <label>Or choose a .pub file<input type="file" name="file" accept=".pub,.txt,text/plain"></label>
            <label class="chk"><input type="checkbox" name="authorize" checked> Authorize immediately</label>`,
          onOk: async (r) => { const f = formData(r); const j = await POST('/api/ssh/keys', withCid({name: f.name, pubkey: f.pubkey, authorize: !!f.authorize})); toast(j.msg); s = j.data; draw(); }});
          $('input[type=file]', m.root).onchange = async (e) => {
            const file = e.target.files[0]; if (!file) return;
            if (file.size > 20000) { toast('That file is too large for a public key', true); return; }
            $('textarea', m.root).value = (await file.text()).trim();
            if (!$('[name=name]', m.root).value) $('[name=name]', m.root).value = file.name.replace(/\.pub$/, '').slice(0, 40);
          };
        };
        $('#k-gen', body).onclick = () => modal({title: 'Generate SSH key (ed25519)', okText: 'Generate', body: `
            <label>Name<input name="name" placeholder="laptop" maxlength="40"></label>
            <label>Passphrase (optional, 8+ characters)<input name="passphrase" type="password" autocomplete="new-password"></label>
            <p class="muted" style="margin:0;font-size:12.5px">The private key is shown once for download and is never stored on the server.</p>`,
        onOk: async (r) => {
          const j = await POST('/api/ssh/keys/generate', withCid(formData(r)));
          s = await GET('/api/ssh/' + q); draw();
          const k = j.data;
          const m = modal({title: 'Download your private key', wide: true, cancelText: 'I saved it', body: `
            <div class="hero-note">${ic('alert')}<div><b>This is the only time the private key is shown.</b> Download it now and keep it secret. The server does not keep a copy.</div></div>
            <p><button class="btn primary" data-dl>${ic('down')}Download ${esc(k.filename)}</button> <button class="btn" data-cp>Copy private key</button></p>
            <textarea class="code ssh-priv" rows="8" readonly>${esc(k.private_key)}</textarea>
            <p class="muted" style="font-size:12.5px">Save it as <code>~/.ssh/${esc(k.filename)}</code> and run <code>chmod 600 ~/.ssh/${esc(k.filename)}</code>. Fingerprint: <code>${esc(k.fingerprint)}</code></p>`});
          $('[data-dl]', m.root).onclick = () => download(k.filename, k.private_key);
          $('[data-cp]', m.root).onclick = () => copy(k.private_key);
        }});
        body.onclick = async (e) => {
          const b = e.target.closest('[data-auth],[data-del]'); if (!b) return;
          if (b.dataset.auth) { const j = await POST(`/api/ssh/keys/${b.dataset.auth}/authorize`, {on: b.dataset.on === '1'}); toast(j.msg); s = j.data; draw(); }
          if (b.dataset.del) {
            const k = s.keys.find((x) => x.id == b.dataset.del);
            if (await confirmBox(`Delete the key <b>${esc(k ? k.name : '')}</b>? It can no longer be used to log in.`, 'Delete')) {
              const j = await POST(`/api/ssh/keys/${b.dataset.del}/delete`); toast(j.msg); s = j.data; draw(); }
          }
        };
      } else {
        if (!s.terminal && !isAdmin() && !ME.impersonating) { body.innerHTML = `<div class="card">${empty('term', s.customer.status === 'suspended' ? 'This account is suspended.' : 'The terminal is available when SSH access is included in your plan.')}</div>`; return; }
        body.innerHTML = `<p class="muted ssh-note">${ic('info')}Runs as <b>${esc(s.customer.username)}</b> in <code>${esc(s.info.home)}</code> with your plan's resource limits. Closing this page ends the session.</p><div id="term" class="ssh-term"></div>`;
        term = openShell($('#term', body), cid);
      }
    };
    draw();
    return {close: () => { if (term) { term.close(); term = null; } }};
  }

  // ---------------------------------------------------------------- admin overview
  async function renderAdmin(el) {
    const d = await GET('/api/ssh/');
    const sv = d.server;
    const ovSel = (c) => `<select data-ov="${c.id}" class="ssh-sel"><option value="-1" ${c.override === -1 ? 'selected' : ''}>Plan (${c.plan_allows ? 'allowed' : 'not allowed'})</option>
      <option value="1" ${c.override === 1 ? 'selected' : ''}>Always allow</option><option value="0" ${c.override === 0 ? 'selected' : ''}>Always deny</option></select>`;
    const modeSel = (c) => `<select data-mode="${c.id}" class="ssh-sel">${['off', 'sftp', 'ssh'].map((m) => `<option value="${m}" ${c.mode === m ? 'selected' : ''}>${MODE_TXT[m]}</option>`).join('')}</select>`;
    el.innerHTML = `${!sv.installed ? `<div class="hero-note">${ic('alert')}<div><b>OpenSSH server is not installed.</b> Install <code>openssh-server</code> to give customers SSH/SFTP access.</div></div>` : ''}
      ${!sv.include_ok ? `<div class="hero-note">${ic('alert')}<div><b>/etc/ssh/sshd_config does not include sshd_config.d.</b> Add <code>Include /etc/ssh/sshd_config.d/*.conf</code> at the top of the file.</div></div>` : ''}
      <div class="grid g2">
        <div class="card"><h3>${ic('server')}SSH server</h3><div class="kv"><span>Host</span><span>${esc(sv.host)}</span><span>Port</span><span>${esc(sv.port)}</span>
          <span>Customer config</span><span><code>${esc(sv.dropin)}</code></span><span>SFTP jails</span><span><code>${esc(sv.jail_root)}/&lt;user&gt;</code></span></div>
          <p class="muted" style="font-size:12.5px">Root and admin SSH settings are never changed here (see Security for port, password and root login). Every change is validated with <code>sshd -t</code> and rolled back on error.</p>
          <button class="btn" id="reapply">${ic('refresh')}Re-apply all</button></div>
        <div class="card"><h3>${ic('tag')}Plans</h3><p class="muted" style="margin-top:0">Customers on these plans may turn on SSH / SFTP and use the browser terminal.</p>
          ${d.plans.map((p) => `<label class="chk"><input type="checkbox" data-plan="${p.id}" ${p.allow_ssh ? 'checked' : ''}> ${esc(p.name)}</label>`).join('') || '<p class="muted">No plans</p>'}</div></div>
      <div class="card tbl-wrap">${d.customers.length ? `<table><tr><th>Customer</th><th>Plan</th><th>SSH allowed</th><th>Mode</th><th>Active</th><th>Keys</th><th></th></tr>${d.customers.map((c) => `<tr>
        <td class="name-cell"><span class="ni">${ic('user')}</span><div><b>${esc(c.username)}</b>${c.status === 'suspended' ? '<small><span class="tag bad">Suspended</span></small>' : ''}</div></td>
        <td>${esc(c.plan)}</td><td>${ovSel(c)}</td><td>${modeSel(c)}</td><td>${modeTag(c.effective)}${c.password_auth ? ' <span class="tag warn">Password</span>' : ''}</td><td class="num">${c.keys}</td>
        <td class="acts"><button class="link" data-man="${c.id}">Manage</button><button class="link" data-sh="${c.id}">Shell</button></td></tr>`).join('')}</table>` : empty('users', 'No customers yet')}</div>`;
    const reload = () => renderAdmin(el);
    $('#reapply', el).onclick = async () => { const j = await POST('/api/ssh/admin/reapply'); toast(j.msg); reload(); };
    $$('[data-plan]', el).forEach((c) => { c.onchange = async () => { try { const j = await POST('/api/ssh/admin/plan', {plan_id: +c.dataset.plan, allow: c.checked}); toast(j.msg); } finally { reload(); } }; });
    $$('[data-ov]', el).forEach((sel) => { sel.onchange = async () => { try { const j = await POST('/api/ssh/admin/allow', {cid: +sel.dataset.ov, override: +sel.value}); toast(j.msg); } finally { reload(); } }; });
    $$('[data-mode]', el).forEach((sel) => { sel.onchange = async () => { try { const j = await POST('/api/ssh/mode', {cid: +sel.dataset.mode, mode: sel.value}); toast(j.msg); } finally { reload(); } }; });
    el.onclick = async (e) => {
      const b = e.target.closest('[data-man],[data-sh]'); if (!b) return;
      const c = d.customers.find((x) => x.id == (b.dataset.man || b.dataset.sh));
      const m = modal({title: `${b.dataset.sh ? 'Shell' : 'SSH access'}: ${c.username}`, wide: true, footer: false, body: '<div class="ssh-modal"></div>'});
      const box = $('.ssh-modal', m.root);
      const h = await renderAccess(box, c.id, {tab: b.dataset.sh ? 'term' : 'access'});
      m.onClose = () => { h.close(); reload(); };   // end the shell session with the modal
    };
  }

  EC.page({key: 'ssh', crumb: 'SSH Access', heading: 'SSH & SFTP <em>access.</em>', sub: 'Secure file transfer, SSH keys and a command line for your hosting account',
    icon: 'key', section: 'Hosting', view: async (el) => {
      if (isAdmin()) { await renderAdmin(el); return; }
      const h = await renderAccess(el, 0); onLeave(h.close);
    }});

  // customer-only "Terminal" page (the admin keeps the root Terminal at #terminal)
  EC.page({key: 'shell', crumb: 'Terminal', heading: 'Your <em>terminal.</em>', sub: 'A command line in your home folder, running as your own user',
    icon: 'term', section: 'Hosting', after: 'ssh', view: async (el) => {
      if (isAdmin()) { location.hash = 'ssh'; return; }
      const s = await GET('/api/ssh/');
      if (!s.terminal && !ME.impersonating) { el.innerHTML = `<div class="card">${empty('term', s.customer.status === 'suspended' ? 'This account is suspended.' : 'The terminal is available when SSH access is included in your plan.')}</div>`; return; }
      el.innerHTML = `<div id="term" class="ssh-term"></div>`;
      const t = openShell($('#term', el)); onLeave(t.close);
    }});
  fetch('/api/auth/me', {credentials: 'same-origin'}).then((r) => r.json()).then((j) => {
    if (j && j.data && j.data.role === 'admin') { const a = document.querySelector('#nav a[data-v="shell"]'); if (a) a.remove(); }
  }).catch(() => { /* ignore */ });
})();
