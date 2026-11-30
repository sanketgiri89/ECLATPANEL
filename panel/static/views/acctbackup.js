// Full account backups (Backup Wizard / JetBackup style): archives, restore wizard, schedules, remote destinations
(() => {
  EC.icon('cloud', '<path d="M17.5 19H8a5 5 0 1 1 .9-9.92A6 6 0 0 1 20.5 11a4 4 0 0 1-3 8z"/>');

  const API = '/api/acctbackup';
  const KIND = {
    full: ['archive', 'Full account', 'Home files, databases, email, DNS, cron, website + SSL settings and apps'],
    home: ['folder', 'Home files', 'Website files and everything else in the home folder'],
    databases: ['db', 'Databases', 'Every MySQL and PostgreSQL database'],
    email: ['mail', 'Email', 'Mailboxes with all messages, forwarders, filters and DKIM keys'],
  };
  const PART = {home: 'Files', mysql: 'MySQL', pgsql: 'PostgreSQL', mail: 'Email', dns: 'DNS', cron: 'Cron', sites: 'Websites', ssl: 'SSL', apps: 'Apps'};
  const GROUPS = [['sites', 'Websites', 'globe', 'Site settings, nginx rules, SSL and their files'], ['mysql', 'MySQL databases', 'db', ''],
    ['pgsql', 'PostgreSQL databases', 'db', ''], ['mail', 'Mailboxes', 'mail', 'Messages, password, forwarders and filters'],
    ['dns', 'DNS zones', 'server', ''], ['apps', 'Runtime apps', 'box', 'Service definition; app files come with Home files']];
  const DOW = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  let OV = {customers: [], plans: [], conf: {}};

  const acctName = (a) => a === 'admin' ? 'Administrator' : a;
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const sel = (name, opts, cur) => `<select name="${name}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(cur) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  const accountOpts = () => [['0', 'Administrator (my own items)'], ...OV.customers.map((c) => [c.id, c.username + (c.status === 'suspended' ? ' (suspended)' : '')])];
  const invText = (v) => [v.sites.length && plural(v.sites.length, 'website'), v.mysql.length && plural(v.mysql.length, 'MySQL database'),
    v.pgsql.length && plural(v.pgsql.length, 'PostgreSQL database'), v.mail.length && plural(v.mail.length, 'mailbox').replace('mailboxs', 'mailboxes'),
    v.dns.length && plural(v.dns.length, 'DNS zone'), v.cron && plural(v.cron, 'cron job'), v.apps.length && plural(v.apps.length, 'app'),
    v.ssl.length && plural(v.ssl.length, 'SSL certificate')].filter(Boolean).join(' · ') || 'No hosting items yet - only the home folder';
  const sched = (s) => s.freq === 'weekly' ? `Every ${DOW[s.dow]} at ${s.at}` : s.freq === 'monthly' ? `Monthly on day ${s.dom} at ${s.at}` : `Daily at ${s.at}`;

  // ------------------------------------------------------------------ archives
  async function archivesTab(c, st) {
    const d = await GET(API + '/' + (st.uid !== '' ? `?uid=${encodeURIComponent(st.uid)}` : ''));
    OV = {...OV, ...d};
    const last = d.archives[0];
    const enc = d.archives.filter((a) => a.encrypted).length;
    c.innerHTML = `${d.demo ? `<div class="hero-note">${ic('info')}<div>Demo mode: dumps and remote uploads are simulated, but the archives are real files you can download and inspect.</div></div>` : ''}
      <div class="grid g3">
        <div class="card sc"><div class="sc-h"><span class="ico">${ic('archive')}</span>Archives</div><div class="big">${d.archives.length}<small>${fmtBytes(d.total)}</small></div>
          <div class="trend">${d.admin ? 'Every account on this server' : d.limits ? `${d.limits.archives} of ${d.limits.max_archives} manual backups used` : ''}</div></div>
        <div class="card sc"><div class="sc-h"><span class="ico">${ic('clock')}</span>Last backup</div><div class="big" style="font-size:24px">${last ? fmtDate(last.created) : 'Never'}</div>
          <div class="trend">${last ? esc(last.kind_label) + (d.admin ? ' · ' + esc(acctName(last.account)) : '') : 'Create your first full backup'}</div></div>
        <div class="card sc"><div class="sc-h"><span class="ico">${ic('lock')}</span>Encrypted</div><div class="big">${enc}<small>of ${d.archives.length}</small></div>
          <div class="trend">AES-256, passphrase never stored</div></div></div>
      <div class="toolbar"><button class="btn primary" id="ab-new">${ic('plus')}Back up now</button>
        ${d.admin ? `<select id="ab-uid" class="ab-filter"><option value="">All accounts</option><option value="0" ${st.uid === '0' ? 'selected' : ''}>Administrator</option>
          ${d.customers.map((u) => `<option value="${u.id}" ${String(st.uid) === String(u.id) ? 'selected' : ''}>${esc(u.username)}</option>`).join('')}</select>
          <button class="btn" id="ab-imp">${ic('upload')}Upload archive</button>` : ''}
        <span class="sp"></span><button class="btn" id="ab-rf">${ic('refresh')}Refresh</button></div>
      <div class="card tbl-wrap">${d.archives.length ? `<table><tr><th>Archive</th>${d.admin ? '<th>Account</th>' : ''}<th>Contents</th><th>Size</th><th>Created</th><th>Location</th><th>Actions</th></tr>
        ${d.archives.map((a) => row(a, d.admin)).join('')}</table>` : empty('archive', 'No account backups yet. Click "Back up now" to create one.')}</div>`;
    $('#ab-new', c).onclick = () => backupWizard(() => archivesTab(c, st));
    $('#ab-rf', c).onclick = () => archivesTab(c, st);
    if (d.admin) {
      $('#ab-uid', c).onchange = (e) => { st.uid = e.target.value; archivesTab(c, st); };
      $('#ab-imp', c).onclick = () => importArchive(() => archivesTab(c, st));
    }
    c.onclick = async (e) => {
      const b = e.target.closest('[data-act]'); if (!b) return;
      const a = d.archives.find((x) => x.id == b.dataset.id); if (!a) return;
      if (b.dataset.act === 'restore') restoreWizard(a, () => archivesTab(c, st));
      if (b.dataset.act === 'upload') uploadArchive(a, () => archivesTab(c, st));
      if (b.dataset.act === 'delete') deleteArchive(a, () => archivesTab(c, st));
    };
  }

  function row(a, admin) {
    const k = KIND[a.kind] || KIND.full;
    const parts = a.parts.filter((p) => PART[p]).map((p) => `<span class="tag">${PART[p]}</span>`).join('');
    const cnt = a.counts || {};
    const sub = [cnt.sites && plural(cnt.sites, 'site'), (cnt.mysql || 0) + (cnt.pgsql || 0) ? plural((cnt.mysql || 0) + (cnt.pgsql || 0), 'db') : '',
      cnt.mail && plural(cnt.mail, 'mailbox').replace('mailboxs', 'mailboxes')].filter(Boolean).join(', ');
    const loc = [`<span class="tag ${a.exists ? 'ok' : 'bad'}">${a.exists ? 'Local' : 'File missing'}</span>`,
      a.remote_status === 'uploaded' ? `<span class="tag blue">${ic('cloud')}${esc(a.dest_name || 'Remote')}</span>` : '',
      a.remote_status === 'failed' ? '<span class="tag bad">Upload failed</span>' : ''].join('');
    return `<tr><td><div class="name-cell"><span class="ni">${ic(k[0])}</span><div><b>${esc(k[1])}</b>${a.encrypted ? ` <span class="tag violet" title="${esc(a.hint ? 'Hint: ' + a.hint : 'Encrypted')}">${ic('lock')}Encrypted</span>` : ''}
        ${a.signed ? '' : ' <span class="tag warn" title="Not made by this panel for this account">Unsigned</span>'}
        <br><small class="muted ab-file">${esc(a.file)}</small>${a.note ? `<br><small class="muted">${esc(a.note)}</small>` : ''}</div></div></td>
      ${admin ? `<td>${a.account === 'admin' ? '<span class="muted">Administrator</span>' : `<span class="tag violet">${esc(a.account)}</span>`}
        ${a.expires ? `<br><span class="tag warn">Owner deleted - removed ${fmtDate(a.expires)}</span>` : ''}</td>` : ''}
      <td><div class="ab-parts">${parts || '<span class="muted">-</span>'}</div>${sub ? `<small class="muted">${sub}</small>` : ''}</td>
      <td class="num">${fmtBytes(a.size)}</td><td class="num">${fmtTime(a.created)}${a.schedule_id ? '<br><small class="muted">scheduled</small>' : a.origin !== 'local' ? `<br><small class="muted">${esc(a.origin)}</small>` : ''}</td>
      <td><div class="ab-parts">${loc}</div></td>
      <td class="acts"><button class="link" data-act="restore" data-id="${a.id}" ${a.exists ? '' : 'disabled'}>Restore</button>
        ${a.exists ? `<a class="link" href="${API}/${a.id}/download">Download</a>` : ''}
        <button class="link" data-act="upload" data-id="${a.id}" ${a.exists ? '' : 'disabled'}>Upload</button>
        <button class="link red" data-act="delete" data-id="${a.id}">Delete</button></td></tr>`;
  }

  // ------------------------------------------------------------------ backup wizard
  async function backupWizard(done) {
    const dl = await GET(API + '/dests');
    const m = modal({title: 'Back up now', wide: true, okText: 'Start backup', body: `
      ${isAdmin() ? `<label>Account${sel('uid', accountOpts(), '0')}</label>` : ''}
      <input type="hidden" name="kind" value="full">
      <div class="ab-kinds">${Object.entries(KIND).map(([k, [i, t, s]]) => `<button type="button" class="ab-kind ${k === 'full' ? 'on' : ''}" data-kind="${k}">
        <span class="ab-kic">${ic(i)}</span><b>${t}</b><small>${s}</small></button>`).join('')}</div>
      <div class="ab-inv" id="ab-inv">${ic('info')}<span>Loading account contents…</span></div>
      <label class="chk"><input type="checkbox" name="encrypt" id="ab-enc"> Encrypt the archive with a passphrase (AES-256)</label>
      <div class="row2" id="ab-encf" hidden><label>Passphrase (8+ characters, keep it safe)<input name="passphrase" type="password" autocomplete="new-password"></label>
        <label>Hint (optional, stored by the panel)<input name="hint" maxlength="100" placeholder="e.g. the office safe"></label></div>
      <label>Also copy to a remote destination${sel('dest_id', [['0', 'Keep on this server only'], ...dl.dests.map((x) => [x.id, `${x.name} (${x.type_label})`])], '0')}</label>
      <label>Note (optional)<input name="note" maxlength="200" placeholder="before WordPress upgrade"></label>`,
    onOk: async (r) => {
      const f = formData(r);
      if (f.encrypt && f.passphrase.length < 8) { toast('The passphrase must have at least 8 characters', true); return false; }
      const j = await POST(API + '/backup', f);
      watchTask(j.data.task, 'Account backup', done);
    }});
    const r = m.root;
    $$('.ab-kind', r).forEach((b) => b.onclick = () => { $$('.ab-kind', r).forEach((x) => x.classList.toggle('on', x === b)); $('[name=kind]', r).value = b.dataset.kind; });
    $('#ab-enc', r).onchange = (e) => { $('#ab-encf', r).hidden = !e.target.checked; };
    const inv = async () => {
      const uid = isAdmin() ? $('[name=uid]', r).value : '';
      try { const v = await GET(`${API}/inventory?uid=${encodeURIComponent(uid)}`); $('#ab-inv', r).innerHTML = `${ic('info')}<span><b>${esc(acctName(v.account))}:</b> ${esc(invText(v))}</span>`; } catch (e) { /* toast shown */ }
    };
    if (isAdmin()) $('[name=uid]', r).onchange = inv;
    inv();
  }

  // ------------------------------------------------------------------ restore wizard
  function restoreWizard(a, done) {
    const m = modal({title: `Restore: ${a.kind_label}`, wide: true, okText: 'Start restore', body: '<div id="abr"></div>', onOk: (r) => submit(r)});
    const box = $('#abr', m.root);
    let items = a.items || {}, pw = '';
    const hasItems = () => items && (items.home || Object.keys(items).some((k) => Array.isArray(items[k]) && items[k].length) || items.cron);

    function picker() {
      if (!hasItems()) return `<div class="ab-inv">${ic('info')}<span>${a.encrypted ? 'Enter the passphrase to unlock the list of contents.' : 'Click Verify to read the archive contents.'}</span></div>`;
      const top = [items.home ? `<label class="chk"><input type="checkbox" data-one="home" checked> <b>Home files</b> <small class="muted">(everything in the home folder${isAdmin() && a.account === 'admin' ? ': admin site + app folders' : ''})</small></label>` : '',
        items.cron ? `<label class="chk"><input type="checkbox" data-one="cron" checked> <b>Cron jobs</b> <small class="muted">(${plural(items.cron, 'job')})</small></label>` : ''].join('');
      const groups = GROUPS.filter(([k]) => (items[k] || []).length).map(([k, t, i, hint]) => `<div class="ab-grp"><div class="ab-gh">${ic(i)}<b>${t}</b>
        <label class="chk ab-all"><input type="checkbox" data-all="${k}" checked> all</label></div>${hint ? `<small class="muted">${hint}</small>` : ''}
        <div class="ab-items">${items[k].map((x) => `<label class="chk"><input type="checkbox" data-g="${k}" value="${esc(x)}" checked> ${esc(x)}</label>`).join('')}</div></div>`).join('');
      return `<div class="ab-top">${top}</div><div class="ab-grps">${groups}</div>`;
    }

    function render() {
      const admin = isAdmin();
      box.innerHTML = `<div class="kv ab-kv"><span>File</span><span><code>${esc(a.file)}</code></span><span>Account</span><span>${esc(acctName(a.account))}</span>
          <span>Created</span><span>${fmtTime(a.created)}</span><span>Signature</span><span>${a.signed ? '<span class="tag ok">Made by this panel</span>' : '<span class="tag warn">Not signed by this panel</span>'}</span></div>
        ${a.encrypted ? `<div class="row2 ab-unlock"><label>Passphrase${a.hint ? ` <small class="muted">(hint: ${esc(a.hint)})</small>` : ''}<input type="password" id="ab-pw" value="${esc(pw)}" autocomplete="off"></label>
          <div style="align-self:end"><button class="btn" id="ab-insp" type="button">${ic('key')}Unlock and verify</button></div></div>`
          : `<div class="toolbar" style="margin:4px 0 0"><button class="btn sm" id="ab-insp" type="button">${ic('check')}Verify checksums</button><span class="muted" style="font-size:12.5px">Checksums are always verified again before restoring.</span></div>`}
        <h4 class="ab-h">What to restore</h4>${picker()}
        ${admin ? `<h4 class="ab-h">Restore into</h4><div class="pills ab-mode"><label class="chk"><input type="radio" name="ab-mode" value="same" checked> ${a.account === 'admin' ? 'My own (administrator) items' : `The same account (${esc(a.account)})`}</label>
          <label class="chk"><input type="radio" name="ab-mode" value="new"> A new customer account</label></div>
          <div id="ab-newf" hidden><div class="row2"><label>Username<input name="username" placeholder="3-16 lowercase letters/numbers" value="${a.account !== 'admin' ? esc(a.account) : ''}"></label>
            <label>Plan${sel('plan_id', OV.plans.map((p) => [p.id, p.name]), OV.plans[0] && OV.plans[0].id)}</label></div>
            <div class="row2"><label>Email (optional)<input name="email"></label><label>Password<input name="password" value="${genPw()}"></label></div>
            <p class="muted" style="font-size:12.5px;margin-top:0">Database names get the new username as prefix. Items whose domain already exists on this server are skipped.</p></div>
          <label class="chk"><input type="checkbox" name="trust"> Trust this archive even if it is not signed by this panel (restores nginx rules and DKIM keys; required for unsigned archives going into administrator items)</label>` : ''}
        <div class="hero-note ab-warn">${ic('alert')}<div>Files, databases and mailboxes with the same names are <b>overwritten</b>. Websites, DNS zones and mail domains that belong to another account are never touched.</div></div>`;
      const ins = $('#ab-insp', box);
      ins.onclick = async () => {
        if (a.encrypted) pw = $('#ab-pw', box).value;
        ins.disabled = true;
        try { const j = await POST(`${API}/${a.id}/inspect`, {passphrase: pw}); items = j.data.items; a.signed = j.data.signed; toast(`${j.msg}: ${j.data.parts} parts OK`); render(); } catch (e) { ins.disabled = false; }
      };
      $$('[data-all]', box).forEach((x) => x.onchange = () => $$(`[data-g="${x.dataset.all}"]`, box).forEach((i) => { i.checked = x.checked; }));
      $$('[name=ab-mode]', box).forEach((x) => x.onchange = () => { $('#ab-newf', box).hidden = x.value !== 'new' || !x.checked; });
    }

    async function submit(r) {
      if (a.encrypted) pw = $('#ab-pw', box).value;
      if (a.encrypted && !pw) { toast('Enter the passphrase', true); return false; }
      if (!hasItems()) { toast(a.encrypted ? 'Unlock the archive first' : 'Verify the archive first', true); return false; }
      const parts = {home: !!$('[data-one=home]:checked', box), cron: !!$('[data-one=cron]:checked', box)};
      GROUPS.forEach(([k]) => { parts[k] = $$(`[data-g="${k}"]:checked`, box).map((i) => i.value); });
      if (!parts.home && !parts.cron && !GROUPS.some(([k]) => parts[k].length)) { toast('Select at least one item', true); return false; }
      const body = {parts, passphrase: pw};
      if (isAdmin()) {
        const mode = ($('[name=ab-mode]:checked', box) || {}).value || 'same';
        body.mode = mode; body.trust = $('[name=trust]', box).checked;
        if (mode === 'new') body.new = formData($('#ab-newf', box));
      }
      if (!await confirmBox(body.mode === 'new' ? `Create customer <b>${esc(body.new.username)}</b> and restore the selected items into it?`
        : 'Restore the selected items? Existing data with the same names will be overwritten.', 'Restore')) return false;
      const j = await POST(`${API}/${a.id}/restore`, body);
      watchTask(j.data.task, 'Restoring account backup', done);
      if (j.data.customer) {
        const u = j.data.customer;
        modal({title: 'New customer created', cancelText: 'Close', body: `<div class="kv"><span>Username</span><span><code>${esc(u.username)}</code></span><span>Password</span><span><code>${esc(u.password)}</code></span></div>
          <p class="muted" style="font-size:12.5px">Save these login details now; the restore keeps running in the background.</p>`});
      }
    }
    render();
  }

  async function uploadArchive(a, done) {
    const dl = await GET(API + '/dests');
    if (!dl.dests.length) { toast('Add a remote destination first (Destinations tab)', true); return; }
    modal({title: 'Upload to remote', okText: 'Upload', body: `<p class="muted" style="margin-top:0"><code>${esc(a.file)}</code> (${fmtBytes(a.size)})</p>
      <label>Destination${sel('dest_id', dl.dests.map((x) => [x.id, `${x.name} (${x.type_label})`]), a.dest_id || dl.dests[0].id)}</label>`,
    onOk: async (r) => { const j = await POST(`${API}/${a.id}/upload`, formData(r)); watchTask(j.data.task, 'Uploading backup', done); }});
  }

  function deleteArchive(a, done) {
    modal({title: 'Delete backup', okText: 'Delete', danger: true, body: `<p style="margin-top:0">Delete <code>${esc(a.file)}</code> from this server? This cannot be undone.</p>
      ${a.remote_status === 'uploaded' ? `<label class="chk"><input type="checkbox" name="remote"> Also delete the copy on ${esc(a.dest_name || 'the remote destination')}</label>` : ''}`,
    onOk: async (r) => { const j = await POST(`${API}/${a.id}/delete`, formData(r)); toast(j.msg); done(); }});
  }

  function importArchive(done) {
    modal({title: 'Upload an archive', okText: 'Upload', body: `<p class="muted" style="margin-top:0">An account backup made by Eclatrecon Panel, e.g. downloaded from another server.
      Archives from another server are not signed by this panel: tick "Trust this archive" when restoring them.</p>
      <label>Archive file (<code>account_full_YYYYmmdd_HHMMSS.tar</code> or <code>.tar.enc</code>)<input type="file" name="file" accept=".tar,.enc"></label>`,
    onOk: async (r) => {
      const f = $('[name=file]', r).files[0];
      if (!f) { toast('Choose a file', true); return false; }
      const fd = new FormData(); fd.append('file', f);
      const j = await api('POST', API + '/import', fd, true); toast(j.msg); done();
    }});
  }

  // ------------------------------------------------------------------ schedules
  async function schedulesTab(c) {
    const [list, dl] = await Promise.all([GET(API + '/schedules'), GET(API + '/dests')]);
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="ab-sadd">${ic('plus')}Add schedule</button><span class="sp"></span>
        <span class="muted" style="font-size:12.5px">Checked every 10 minutes by cron, server time. Each archive is complete on its own (no incremental chains).</span></div>
      <div class="card tbl-wrap">${list.length ? `<table><tr><th>Schedule</th>${isAdmin() ? '<th>Accounts</th>' : ''}<th>Type</th><th>Keep</th><th>Remote copy</th><th>Last run</th><th>Actions</th></tr>${list.map((s) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('cal')}</span><div><b>${esc(sched(s))}</b><br><small class="muted">${s.encrypt ? `${ic('lock')} encrypted${s.has_key ? '' : ' - passphrase missing'}` : 'not encrypted'}</small></div></div></td>
        ${isAdmin() ? `<td>${s.scope === 'server' ? '<span class="tag blue">Server-wide (every account)</span>' : s.owner ? `<span class="tag violet">${esc(s.owner)}</span>` : '<span class="muted">Administrator</span>'}</td>` : ''}
        <td>${esc(s.kind_label)}</td><td class="num">${s.keep} local${s.dest_id ? `<br><small class="muted">${s.keep_remote || 'all'} remote</small>` : ''}</td>
        <td>${s.dest_id ? `<span class="tag blue">${ic('cloud')}${esc(s.dest_name || '#' + s.dest_id)}</span>` : '<span class="muted">-</span>'}</td>
        <td>${s.last_status ? `${s.last_status === 'ok' ? '<span class="tag ok">OK</span>' : `<span class="tag bad" title="${esc(s.last_status)}">Failed</span>`}<br><small class="muted">${fmtTime(s.last_run)}</small>` : '<span class="muted">Not run yet</span>'}
          ${s.enabled ? '' : '<br><span class="tag warn">Paused</span>'}</td>
        <td class="acts"><button class="link" data-run="${s.id}">Run now</button><button class="link" data-edit="${s.id}">Edit</button>
          <button class="link" data-tog="${s.id}">${s.enabled ? 'Pause' : 'Resume'}</button><button class="link red" data-del="${s.id}">Delete</button></td></tr>`).join('')}</table>`
        : empty('cal', 'No backup schedules yet')}</div>`;
    const reload = () => schedulesTab(c);
    $('#ab-sadd', c).onclick = () => editSchedule(null, dl, reload);
    c.onclick = async (e) => {
      const b = e.target.closest('[data-run],[data-edit],[data-tog],[data-del]'); if (!b) return;
      const id = b.dataset.run || b.dataset.edit || b.dataset.tog || b.dataset.del;
      const s = list.find((x) => x.id == id);
      if (b.dataset.run) { const j = await POST(`${API}/schedules/${id}/run`); watchTask(j.data.task, 'Scheduled backup', reload); }
      if (b.dataset.edit) editSchedule(s, dl, reload);
      if (b.dataset.tog) { await POST(`${API}/schedules/${id}/toggle`); reload(); }
      if (b.dataset.del && await confirmBox('Delete this schedule? Archives it already made are kept.', 'Delete')) { const j = await POST(`${API}/schedules/${id}/delete`); toast(j.msg); reload(); }
    };
  }

  function editSchedule(s, dl, done) {
    s = s || {kind: 'full', freq: 'daily', at: '02:30', dow: 6, dom: 1, keep: 7, keep_remote: 7, dest_id: 0, encrypt: 0, hint: '', enabled: 1, scope: 'account', owner_id: 0};
    const who = isAdmin() ? `<label>Accounts${sel('who', [['server', 'Server-wide: every account, one archive each'], ...accountOpts().map(([v, l]) => ['u' + v, l])],
      s.scope === 'server' ? 'server' : 'u' + (s.owner_id || 0))}</label>` : '';
    const m = modal({title: s.id ? 'Edit backup schedule' : 'New backup schedule', wide: true, okText: 'Save schedule', body: `${who}
      <div class="row3"><label>Back up${sel('kind', Object.entries(KIND).map(([k, v]) => [k, v[1]]), s.kind)}</label>
        <label>Frequency${sel('freq', [['daily', 'Every day'], ['weekly', 'Every week'], ['monthly', 'Every month']], s.freq)}</label>
        <label>Time (24h)<input name="at" value="${esc(s.at)}" placeholder="02:30"></label></div>
      <div class="row2"><label data-f="weekly">Day of week${sel('dow', DOW.map((d, i) => [i, d]), s.dow)}</label>
        <label data-f="monthly">Day of month (1-28)<input name="dom" type="number" min="1" max="28" value="${s.dom}"></label></div>
      <div class="row3"><label>Keep on this server<input name="keep" type="number" min="1" max="100" value="${s.keep}"></label>
        <label>Remote copy${sel('dest_id', [['0', 'None'], ...dl.dests.map((x) => [x.id, `${x.name} (${x.type_label})`])], s.dest_id)}</label>
        <label>Keep on remote (0 = all)<input name="keep_remote" type="number" min="0" max="100" value="${s.keep_remote}"></label></div>
      <label class="chk"><input type="checkbox" name="encrypt" ${s.encrypt ? 'checked' : ''}> Encrypt archives (AES-256)</label>
      <div id="ab-sencf" ${s.encrypt ? '' : 'hidden'}><div class="row2"><label>Passphrase${s.id && s.encrypt ? ' (leave empty to keep)' : ''}<input name="passphrase" type="password" autocomplete="new-password"></label>
        <label>Hint (optional)<input name="hint" maxlength="100" value="${esc(s.hint)}"></label></div>
        <p class="muted" style="font-size:12.5px;margin-top:0">Unattended backups need the passphrase, so it is kept in a root-only key file on this server (never shown again). Keep your own copy: without it the archives cannot be restored.</p></div>
      <label class="chk"><input type="checkbox" name="enabled" ${s.enabled ? 'checked' : ''}> Enabled</label>`,
    onOk: async (r) => {
      const f = formData(r);
      if (s.id) f.id = s.id;
      if (isAdmin()) { f.scope = f.who === 'server' ? 'server' : 'account'; f.uid = f.who === 'server' ? 0 : f.who.slice(1); }
      const j = await POST(API + '/schedules', f); toast(j.msg); done();
    }});
    const r = m.root;
    const vis = () => { const fq = $('[name=freq]', r).value; $$('[data-f]', r).forEach((x) => { x.style.display = x.dataset.f === fq ? '' : 'none'; }); };
    $('[name=freq]', r).onchange = vis; vis();
    $('[name=encrypt]', r).onchange = (e) => { $('#ab-sencf', r).hidden = !e.target.checked; };
  }

  // ------------------------------------------------------------------ destinations
  const FIELDS = {
    sftp: [['host', 'Host'], ['port', 'Port', '22'], ['user', 'User'], ['pass', 'Password', '', 1], ['key_pem', 'Private key (PEM, instead of a password)', '', 2], ['path', 'Folder', 'backups']],
    ftp: [['host', 'Host'], ['port', 'Port', '21'], ['user', 'User'], ['pass', 'Password', '', 1], ['path', 'Folder', 'backups'], ['tls', 'Use explicit TLS (FTPS)', '', 3]],
    s3: [['provider', 'Provider', '', 4], ['bucket', 'Bucket'], ['region', 'Region', 'us-east-1'], ['endpoint', 'Endpoint URL (not needed for AWS)'],
      ['access_key_id', 'Access key ID', '', 1], ['secret_access_key', 'Secret access key', '', 1], ['path', 'Folder inside the bucket', 'eclat-backups']],
    drive: [['token', 'Token JSON from: rclone authorize "drive"', '', 2], ['client_id', 'OAuth client ID (optional)'], ['client_secret', 'OAuth client secret (optional)', '', 1],
      ['root_folder_id', 'Root folder ID (optional)'], ['path', 'Folder', 'eclat-backups']],
    dropbox: [['token', 'Token JSON from: rclone authorize "dropbox"', '', 2], ['client_id', 'App key (optional)'], ['client_secret', 'App secret (optional)', '', 1], ['path', 'Folder', 'eclat-backups']],
  };
  const ENDPOINT_HINT = {aws: '', b2: 'leave empty: built from the region (e.g. us-west-004)', wasabi: 'leave empty: built from the region',
    r2: 'https://<account id>.r2.cloudflarestorage.com', minio: 'https://minio.example.com:9000', other: 'https://s3.example.com'};

  async function destsTab(c) {
    const dl = await GET(API + '/dests');
    c.innerHTML = `${dl.rclone ? '' : `<div class="hero-note">${ic('alert')}<div><b>rclone is not installed.</b> ${isAdmin() ? 'Install it from the App Store or run <code>curl -fsSL https://rclone.org/install.sh | bash</code>.' : 'Ask your provider to install it.'}</div></div>`}
      <div class="toolbar">${dl.can_add ? `<button class="btn primary" id="ab-dadd">${ic('plus')}Add destination</button>` : '<span class="muted">Your plan does not include your own remote destinations. Destinations shared by your host are listed below.</span>'}
        <span class="sp"></span><span class="muted" style="font-size:12.5px">SFTP · FTP · S3 (AWS, B2, Wasabi, R2, MinIO) · Google Drive · Dropbox</span></div>
      <div class="card tbl-wrap">${dl.dests.length ? `<table><tr><th>Destination</th><th>Target</th>${isAdmin() ? '<th>Owner</th>' : ''}<th>Last test</th><th>Actions</th></tr>${dl.dests.map((x) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic(x.type === 's3' ? 'cloud' : x.type === 'sftp' || x.type === 'ftp' ? 'server' : 'cloud')}</span><div><b>${esc(x.name)}</b><br><small class="muted">${esc(x.type_label)}</small></div></div></td>
        <td><small>${esc(x.summary)}</small>${x.shared ? ' <span class="tag blue">Shared with customers</span>' : ''}</td>
        ${isAdmin() ? `<td>${x.owner ? `<span class="tag violet">${esc(x.owner)}</span>` : '<span class="muted">Administrator</span>'}</td>` : ''}
        <td>${x.last_test ? `${x.last_ok ? '<span class="tag ok">OK</span>' : `<span class="tag bad" title="${esc(x.last_msg || '')}">Failed</span>`}<br><small class="muted">${fmtTime(x.last_test)}</small>` : '<span class="muted">Never</span>'}</td>
        <td class="acts">${x.mine ? `<button class="link" data-test="${x.id}">Test</button>` : ''}<button class="link" data-browse="${x.id}">Browse</button>
          ${x.mine ? `<button class="link" data-edit="${x.id}">Edit</button><button class="link red" data-del="${x.id}">Delete</button>` : ''}</td></tr>`).join('')}</table>`
        : empty('cloud', 'No remote destinations yet')}</div>
      <p class="muted" style="font-size:12.5px">Each destination gets its own rclone config file readable only by root. Passwords, keys and tokens are never sent back to the browser.
      Archives are stored in <code>&lt;folder&gt;/&lt;account&gt;/</code> on the remote.</p>`;
    const reload = () => destsTab(c);
    if (dl.can_add) $('#ab-dadd', c).onclick = () => editDest(null, dl, reload);
    c.onclick = async (e) => {
      const b = e.target.closest('[data-test],[data-browse],[data-edit],[data-del]'); if (!b) return;
      const id = b.dataset.test || b.dataset.browse || b.dataset.edit || b.dataset.del;
      const x = dl.dests.find((d) => d.id == id);
      if (b.dataset.test) { b.disabled = true; try { const j = await POST(`${API}/dests/${id}/test`); toast(j.msg); } finally { reload(); } }
      if (b.dataset.browse) browseDest(x);
      if (b.dataset.edit) editDest(x, dl, reload);
      if (b.dataset.del && await confirmBox(`Remove destination <b>${esc(x.name)}</b>? Files already uploaded stay on the remote.`, 'Delete')) { const j = await POST(`${API}/dests/${id}/delete`); toast(j.msg); reload(); }
    };
  }

  function editDest(x, dl, done) {
    const cur = x ? {...x.conf} : {};
    const secrets = x ? x.secrets : {};
    const field = (t, [k, label, ph, kind]) => {
      const v = cur[k] ?? '';
      if (kind === 3) return `<label class="chk"><input type="checkbox" name="${k}" ${v ? 'checked' : ''}> ${label}</label>`;
      if (kind === 4) return `<label>${label}${sel(k, Object.entries(dl.providers), v || 'aws')}</label>`;
      const set = secrets[k];
      const php = set ? `${set} saved - leave empty to keep` : (ph || '');
      if (kind === 2) return `<label>${label}<textarea class="code" name="${k}" rows="4" placeholder="${esc(php)}" spellcheck="false"></textarea>
        ${set && k !== 'token' ? `<label class="chk"><input type="checkbox" data-clear="${k}"> Remove the saved value</label>` : ''}</label>`;
      if (kind === 1) return `<label>${label}<input name="${k}" type="password" autocomplete="new-password" placeholder="${esc(php)}"></label>`;
      return `<label>${label}<input name="${k}" value="${esc(v)}" placeholder="${esc(ph || '')}"></label>`;
    };
    const m = modal({title: x ? `Edit ${x.name}` : 'Add remote destination', wide: true, okText: 'Save', body: `
      <div class="row2"><label>Name<input name="name" value="${esc(x ? x.name : '')}" placeholder="Offsite backups"></label>
        <label>Type${x ? `<input value="${esc(x.type_label)}" disabled>` : sel('type', Object.entries(dl.types), 'sftp')}</label></div>
      <div id="ab-df" class="ab-df"></div>
      ${isAdmin() ? `<label class="chk"><input type="checkbox" name="shared" ${x && x.shared ? 'checked' : ''}> Let customers use this destination for their own backups (they only see their own folder)</label>` : ''}
      <p class="muted" style="font-size:12.5px;margin-bottom:0">Google Drive and Dropbox: run <code>rclone authorize "drive"</code> (or <code>"dropbox"</code>) on a computer with a browser and paste the JSON token it prints.</p>`,
    onOk: async (r) => {
      const f = formData(r);
      if (x) f.id = x.id;
      f.clear = $$('[data-clear]:checked', r).map((i) => i.dataset.clear);
      const j = await POST(API + '/dests', f); toast(j.msg); done();
    }});
    const r = m.root;
    const draw = () => {
      const t = x ? x.type : $('[name=type]', r).value;
      const fs = FIELDS[t];
      $('#ab-df', r).innerHTML = fs.map((f) => field(t, f)).join('');
      const pv = $('[name=provider]', r);
      if (pv) { const hint = () => { $('[name=endpoint]', r).placeholder = ENDPOINT_HINT[pv.value] || ''; }; pv.onchange = hint; hint(); }
    };
    if (!x) $('[name=type]', r).onchange = draw;
    draw();
  }

  async function browseDest(x) {
    const m = modal({title: `Remote files: ${x.name}`, wide: true, cancelText: 'Close', body: `${isAdmin() ? `<div class="toolbar"><label style="margin:0;flex:1">Account${sel('acct', [['admin', 'Administrator'], ...OV.customers.map((u) => [u.username, u.username])], 'admin')}</label></div>` : ''}<div id="ab-rf"></div>`});
    const box = $('#ab-rf', m.root);
    const load = async () => {
      box.innerHTML = '<div class="empty">Loading…</div>';
      const account = isAdmin() ? $('[name=acct]', m.root).value : '';
      let d;
      try { d = await GET(`${API}/dests/${x.id}/files?account=${encodeURIComponent(account)}`); } catch (e) { box.innerHTML = empty('alert', 'Could not list the remote folder'); return; }
      box.innerHTML = d.files.length ? `<table><tr><th>Archive</th><th>Size</th><th>Created</th><th></th></tr>${d.files.map((f) => `<tr>
        <td><b>${esc((KIND[f.kind] || KIND.full)[1])}</b>${f.encrypted ? ` <span class="tag violet">${ic('lock')}Encrypted</span>` : ''}<br><small class="muted ab-file">${esc(f.file)}</small></td>
        <td class="num">${fmtBytes(f.size)}</td><td class="num">${fmtTime(f.time)}</td>
        <td class="acts">${f.local ? '<span class="tag ok">Also local</span>' : `<button class="link" data-fetch="${esc(f.file)}">Fetch to server</button>`}
          ${x.mine ? `<button class="link red" data-rm="${esc(f.file)}">Delete</button>` : ''}</td></tr>`).join('')}</table>
        <p class="muted" style="font-size:12.5px">Fetch an archive to restore it or download it to your computer from the Archives tab.</p>`
        : empty('cloud', `No archives of ${esc(acctName(d.account))} on this destination yet`);
      $$('[data-fetch]', box).forEach((b) => b.onclick = async () => {
        const j = await POST(`${API}/dests/${x.id}/fetch`, {file: b.dataset.fetch, account: d.account});
        watchTask(j.data.task, 'Fetching backup', () => { load(); const t = $('.tabs [data-tab=archives]'); if (t) t.click(); });
      });
      $$('[data-rm]', box).forEach((b) => b.onclick = async () => {
        if (await confirmBox(`Delete <code>${esc(b.dataset.rm)}</code> from ${esc(x.name)}? This cannot be undone.`, 'Delete')) {
          const j = await POST(`${API}/dests/${x.id}/remove`, {file: b.dataset.rm, account: d.account}); toast(j.msg); load(); }
      });
    };
    if (isAdmin()) $('[name=acct]', m.root).onchange = load;
    load();
  }

  // ------------------------------------------------------------------ settings (admin)
  async function settingsTab(c) {
    const s = await GET(API + '/settings');
    c.innerHTML = `<div class="card" id="ab-set"><h3>${ic('gear')}Account backup settings</h3>
      <div class="row2"><label>Customers may add their own remote destinations${sel('customer_dests', [['off', 'No (only destinations I share)'], ['all', 'Yes, every plan'], ['plans', 'Only the plans ticked below']], s.customer_dests)}</label>
        <label>Manual backups each customer can keep<input name="max_archives" type="number" min="1" max="100" value="${s.max_archives}"></label></div>
      <div class="ab-plans" id="ab-plans">${OV.plans.map((p) => `<label class="chk"><input type="checkbox" data-plan="${p.id}" ${s.plans.includes(p.id) ? 'checked' : ''}> ${esc(p.name)}</label>`).join('')}</div>
      <div class="row3"><label>When a customer is deleted${sel('on_delete', [['keep', 'Keep their archives for a while'], ['delete', 'Delete their archives immediately']], s.on_delete)}</label>
        <label>Keep for (days)<input name="keep_days" type="number" min="1" max="365" value="${s.keep_days}"></label>
        <label>Schedules per customer<input name="max_schedules" type="number" min="0" max="20" value="${s.max_schedules}"></label></div>
      <p class="muted" style="font-size:12.5px">Kept archives of deleted customers stay visible to you only, marked with the removal date, and can be restored as a new customer.
      A plan column <code>allow_remote_backup</code> (if present) also allows own destinations.</p>
      <button class="btn primary" id="ab-sv">Save settings</button></div>`;
    const box = $('#ab-set', c);
    const vis = () => { $('#ab-plans', c).style.display = $('[name=customer_dests]', box).value === 'plans' ? '' : 'none'; };
    $('[name=customer_dests]', box).onchange = vis; vis();
    $('#ab-sv', c).onclick = async () => {
      const f = formData(box);
      f.plans = $$('[data-plan]:checked', box).map((i) => +i.dataset.plan);
      const j = await POST(API + '/settings', f); toast(j.msg);
    };
  }

  // ------------------------------------------------------------------ page
  EC.page({key: 'acctbackup', crumb: 'Account Backups', heading: 'Full <em>backups.</em>', section: 'Hosting', after: 'backups', icon: 'archive',
    sub: 'Complete account archives with files, databases, email and settings - restore everything or just what you pick',
    view: async (el) => {
      const st = {uid: ''};
      const TABS = [['archives', 'Archives', (c) => archivesTab(c, st)], ['schedules', 'Schedules', schedulesTab], ['dests', 'Destinations', destsTab]];
      if (isAdmin()) TABS.push(['settings', 'Settings', async (c) => { if (!OV.plans.length) { try { OV = {...OV, ...(await GET(API + '/'))}; } catch (e) { /* toast */ } } settingsTab(c); }]);
      el.innerHTML = `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div><div id="ab-c"></div>`;
      const c = $('#ab-c', el);
      const show = async (k) => {
        $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k));
        c.onclick = null; c.innerHTML = '<div class="empty">Loading…</div>';
        if (k !== 'archives' && !OV.archives) { try { OV = {...OV, ...(await GET(API + '/'))}; } catch (e) { /* toast */ } }
        TABS.find((t) => t[0] === k)[2](c);
      };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      show('archives');
    }});
})();
