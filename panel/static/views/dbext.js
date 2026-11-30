// PostgreSQL databases (per owner) and Redis administration (admin)
(() => {
  async function pgAdd(done) {
    const own = await ownerField();
    modal({title: 'Add PostgreSQL database', okText: 'Create database', body: `
      <label>Database name<input name="name" placeholder="mydb"></label>
      <div class="row2"><label>Username<input name="username" placeholder="same as database"></label><label>Password<input name="password" value="${genPw()}"></label></div>
      ${own}<label>Note<input name="note"></label>
      <p class="muted" style="font-size:12.5px;margin-bottom:0">Lowercase letters, numbers and _ only.${isAdmin() ? '' : ' Your account name is added as a prefix automatically.'}</p>`,
    onOk: async (r) => {
      const j = await POST('/api/dbext/pg', formData(r)); toast(j.msg); done();
      const d = j.data;
      modal({title: 'Connection details', cancelText: 'Close', body: `<div class="kv"><span>Host</span><span>${esc(d.host)}</span><span>Port</span><span>${d.port}</span>
        <span>Database</span><span>${esc(d.name)}</span><span>Username</span><span>${esc(d.username)}</span><span>Password</span><span><code>${esc(d.password)}</code></span></div>
        <p class="muted" style="font-size:12.5px">Connection URL: <code>postgresql://${esc(d.username)}:${esc(encodeURIComponent(d.password))}@${esc(d.host)}:${d.port}/${esc(d.name)}</code></p>`});
    }});
  }

  async function pgBackups(d) {
    const m = modal({title: `Backups: ${d.name}`, wide: true, cancelText: 'Close', body: '<div id="pgb"></div>'});
    const c = $('#pgb', m.root);
    const load = async () => {
      const list = await GET(`/api/dbext/pg/${d.id}/backups`);
      c.innerHTML = `<div class="toolbar"><button class="btn primary" id="bk">Back up now</button><span class="muted" style="font-size:12.5px">pg_dump, gzip compressed</span></div>
        ${list.length ? `<table><tr><th>File</th><th>Size</th><th>Time</th><th></th></tr>${list.map((b) => `<tr><td>${esc(b.file)}</td><td>${fmtBytes(b.size)}</td><td>${fmtTime(b.time)}</td>
        <td class="acts"><a href="/api/dbext/pg/backup/download?file=${encodeURIComponent(b.file)}">Download</a><button class="link red" data-f="${esc(b.file)}">Delete</button></td></tr>`).join('')}</table>` : empty('hdd', 'No backups yet')}`;
      $('#bk', c).onclick = async (e) => { e.target.disabled = true; try { const j = await POST(`/api/dbext/pg/${d.id}/backup`); toast(j.msg); } finally { load(); } };
      $$('[data-f]', c).forEach((b) => b.onclick = async () => { if (await confirmBox('Delete this backup?', 'Delete')) { await POST('/api/dbext/pg/backup/delete', {file: b.dataset.f}); load(); } });
    };
    load();
  }

  async function pgTab(c) {
    const s = await GET('/api/dbext/pg');
    const lim = s.limit ? `<span class="tag ${s.limit.used >= s.limit.max ? 'warn' : 'blue'}">${s.limit.used} / ${s.limit.max} databases (MySQL + PostgreSQL)</span>` : '';
    c.innerHTML = `${s.installed ? '' : `<div class="hero-note">${ic('info')}<div>PostgreSQL is not installed. ${isAdmin() ? 'Install it from the <a href="#apps">App Store</a>.' : 'Ask your provider to enable it.'}</div></div>`}
      <div class="toolbar"><button class="btn primary" id="add" ${s.installed ? '' : 'disabled'}>${ic('plus')}Add database</button><button class="btn" id="adm">${ic('db')}Adminer</button><span class="sp"></span>${lim}</div>
      <div class="card tbl-wrap">${s.dbs.length ? `<table><tr><th>Database</th><th>Username</th><th>Password</th>${isAdmin() ? '<th>Owner</th>' : ''}<th>Size</th><th>Actions</th></tr>${s.dbs.map((d) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('db')}</span><div><b>${esc(d.name)}</b>${d.note ? `<br><small class="muted">${esc(d.note)}</small>` : ''}</div></div></td>
        <td>${esc(d.username)}</td><td><button class="link" data-show="${d.id}">••••••••</button></td>${isAdmin() ? `<td>${d.owner ? `<span class="tag violet">${esc(d.owner)}</span>` : '<span class="muted">admin</span>'}</td>` : ''}
        <td class="num">${fmtBytes(d.size)}</td>
        <td class="acts"><button class="link" data-bk="${d.id}">Backups</button><button class="link" data-pw="${d.id}">Password</button><button class="link red" data-del="${d.id}">Delete</button></td></tr>`).join('')}</table>`
        : empty('db', 'No PostgreSQL databases yet')}</div>`;
    $('#add', c).onclick = () => pgAdd(() => pgTab(c));
    $('#adm', c).onclick = () => s.adminer ? window.open(`http://${location.hostname}:889/?pgsql=localhost`, '_blank', 'noopener') : toast('Adminer is not installed (App Store)', true);
    c.onclick = async (e) => {
      const b = e.target.closest('[data-show],[data-pw],[data-del],[data-bk]'); if (!b) return;
      const d = s.dbs.find((r) => r.id == (b.dataset.show || b.dataset.pw || b.dataset.del || b.dataset.bk));
      if (b.dataset.show) { b.textContent = d.password; copy(d.password); }
      if (b.dataset.bk) pgBackups(d);
      if (b.dataset.pw) modal({title: `Change password: ${d.username}`, body: `<label>New password<input name="password" value="${genPw()}"></label>
        <p class="muted" style="font-size:12.5px;margin-bottom:0">Applies to every database owned by this user. Update your app's config afterwards.</p>`,
        onOk: async (r) => { const j = await POST(`/api/dbext/pg/${d.id}/password`, formData(r)); toast(j.msg); pgTab(c); }});
      if (b.dataset.del && await confirmBox(`Delete PostgreSQL database <b>${esc(d.name)}</b> and all its data? This cannot be undone.`, 'Delete')) { await POST(`/api/dbext/pg/${d.id}/delete`); toast('Deleted'); pgTab(c); }
    };
  }

  const POLICIES = [['noeviction', 'noeviction - return errors when full'], ['allkeys-lru', 'allkeys-lru - evict least recently used (cache)'], ['allkeys-lfu', 'allkeys-lfu - evict least frequently used'],
    ['allkeys-random', 'allkeys-random'], ['volatile-lru', 'volatile-lru - only keys with a TTL'], ['volatile-lfu', 'volatile-lfu'], ['volatile-random', 'volatile-random'], ['volatile-ttl', 'volatile-ttl - shortest TTL first']];

  async function redisTab(c) {
    const r = await GET('/api/dbext/redis');
    if (!r.installed) { c.innerHTML = `<div class="card">${empty('bolt', 'Redis is not installed')}<p style="text-align:center"><a class="btn primary" href="#apps">${ic('box')}Open App Store</a></p></div>`; return; }
    const keys = r.keyspace.reduce((a, k) => a + k.keys, 0);
    const stat = (v, l) => `<div class="stat"><div class="num">${v}</div><div class="lbl">${l}</div></div>`;
    c.innerHTML = `${r.running ? '' : `<div class="hero-note">${ic('alert')}<div>Redis is not responding: ${esc(r.error)}</div></div>`}
      <div class="grid g4">${stat(fmtBytes(r.memory), 'Memory used')}${stat(keys, 'Keys')}${stat(r.clients, 'Clients')}${stat(r.hit_rate == null ? '-' : r.hit_rate + '%', 'Hit rate')}</div>
      <div class="grid g2"><div class="card"><h3>${ic('bolt')}Server<span class="sp"></span>${pill(r.running, 'Running', 'Down')}</h3><div class="mini" style="margin-top:0">
        <span>Version</span><span>${esc(r.version || '-')}</span><span>Uptime</span><span>${r.uptime ? fmtUptime(r.uptime) : '-'}</span><span>Peak memory</span><span>${esc(r.memory_peak || '-')}</span>
        <span>Commands processed</span><span>${r.commands.toLocaleString()}</span><span>Evicted keys</span><span>${r.evicted}</span><span>Config file</span><span><code>${esc(r.conf_file)}</code></span></div></div>
      <div class="card tbl-wrap"><h3>${ic('db')}Keyspace<span class="sp"></span><button class="btn sm danger" data-flush="all">Flush all</button></h3>${r.keyspace.length ? `<table><tr><th>DB</th><th>Keys</th><th>With TTL</th><th></th></tr>${r.keyspace.map((k) => `<tr>
        <td><b>db${k.db}</b></td><td class="num">${k.keys}</td><td class="num">${k.expires}</td><td class="acts"><button class="link red" data-flush="${k.db}">Flush</button></td></tr>`).join('')}</table>` : empty('db', 'All databases are empty')}</div></div>
      <div class="card" id="rcfg"><h3>${ic('gear')}Settings</h3>
        <div class="row2"><label>Max memory (0 = unlimited, e.g. 256mb, 1gb)<input name="maxmemory" value="${esc(r.config.maxmemory)}"></label>
        <label>Eviction policy<select name="policy">${POLICIES.map(([v, l]) => `<option value="${v}" ${v === r.config.policy ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
        <div class="row2"><label>Password (requirepass) ${r.config.has_password ? '<span class="tag ok">set</span>' : '<span class="tag warn">none</span>'}<input name="password" type="text" placeholder="leave empty to keep" autocomplete="off"></label>
        <label class="chk" style="align-self:end"><input type="checkbox" name="clear_password"> Remove password</label></div>
        <div class="toolbar" style="margin:0"><button class="btn primary" id="rsv">Save & restart Redis</button><button class="btn" id="rgen">Generate password</button></div>
        <p class="muted" style="font-size:12.5px;margin-bottom:0">Redis listens on localhost only. Setting a password means every app (WordPress object cache, Laravel…) must be updated with it.</p></div>`;
    const box = $('#rcfg', c);
    $('#rgen', c).onclick = () => { $('[name=password]', box).value = genPw() + genPw().slice(0, 8); };
    $('#rsv', c).onclick = async () => {
      const f = formData(box); if (!f.password) delete f.password;
      if (await confirmBox('Save Redis settings and restart Redis? Connected apps reconnect automatically.', 'Restart')) { const j = await POST('/api/dbext/redis/config', f); toast(j.msg); redisTab(c); }
    };
    c.onclick = async (e) => {
      const b = e.target.closest('[data-flush]'); if (!b) return;
      const all = b.dataset.flush === 'all';
      if (await confirmBox(all ? 'Delete <b>every key in every Redis database</b>? This cannot be undone.' : `Delete all keys in <b>db${esc(b.dataset.flush)}</b>? This cannot be undone.`, 'Clear')) {
        const j = await POST('/api/dbext/redis/flush', {db: b.dataset.flush, confirm: true}); toast(j.msg); redisTab(c);
      }
    };
  }

  EC.page({key: 'db-tools', crumb: 'PostgreSQL & Redis', heading: 'PostgreSQL <em>&amp; Redis.</em>', sub: 'PostgreSQL databases and users, Redis cache settings',
    icon: 'db', section: 'Hosting', after: 'databases', view: async (el) => {
      const TABS = [['pg', 'PostgreSQL', pgTab]];
      if (isAdmin()) TABS.push(['redis', 'Redis', redisTab]);
      el.innerHTML = `${TABS.length > 1 ? `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div>` : ''}<div id="dbx-c"></div>`;
      const c = $('#dbx-c', el);
      const show = (k) => { $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k)); c.onclick = null; c.innerHTML = '<div class="empty">Loading…</div>'; TABS.find((t) => t[0] === k)[2](c); };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      show('pg');
    }});
})();
