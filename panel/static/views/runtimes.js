/* Applications: Node.js / Python / Java / Go / Ruby / .NET / Bun / Deno / custom apps as systemd services */
'use strict';
(() => {
  EC.icon('layers', '<path d="M12 3 2 8l10 5 10-5-10-5z"/><path d="m2 13 10 5 10-5"/><path d="m2 17.5 10 5 10-5" opacity=".5"/>');
  const RT_ICON = {ruby: ['code', '#e0115f'], dotnet: ['cpu', '#7c5cff'], bun: ['bolt', '#f2d8b5'], deno: ['term', '#70ffaf'], custom: ['layers', '#f2efe9']};
  const rtLogo = (k) => ({node: 'nodejs', python: 'python', java: 'java', go: 'go'}[k] ? logo({node: 'nodejs', python: 'python', java: 'java', go: 'go'}[k])
    : `<svg class="i" style="color:${(RT_ICON[k] || RT_ICON.custom)[1]}"><use href="#i-${(RT_ICON[k] || RT_ICON.custom)[0]}"/></svg>`);
  const ST = {active: ['ok', 'Running'], activating: ['warn', 'Starting'], deactivating: ['warn', 'Stopping'], reloading: ['warn', 'Reloading'], failed: ['bad', 'Failed'], inactive: ['bad', 'Stopped']};
  const stTag = (s) => { const [c, l] = ST[s] || ['', s || 'Unknown']; return `<span class="tag ${c}">${esc(l)}</span>`; };

  const envRows = (list) => `<div class="rt-env">${(list.length ? list : [{key: '', value: ''}]).map(envRow).join('')}</div>
    <button type="button" class="btn sm" data-env-add>${ic('plus')}Add variable</button>`;
  const envRow = (e) => `<div class="rt-envrow"><input data-ek placeholder="KEY" value="${esc(e.key)}" autocomplete="off"><input data-ev placeholder="value" value="${esc(e.value)}" autocomplete="off"><button type="button" class="link red" data-env-del title="Remove">${ic('trash')}</button></div>`;
  const bindEnv = (root) => {
    root.addEventListener('click', (e) => {
      if (e.target.closest('[data-env-add]')) $('.rt-env', root).insertAdjacentHTML('beforeend', envRow({key: '', value: ''}));
      const del = e.target.closest('[data-env-del]'); if (del) del.parentElement.remove();
    });
  };
  const readEnv = (root) => $$('.rt-envrow', root).map((r) => ({key: $('[data-ek]', r).value.trim(), value: $('[data-ev]', r).value})).filter((x) => x.key || x.value);

  const presetSel = (rt, cur) => `<select data-preset><option value="">Presets…</option>${rt.presets.map(([l, c]) => `<option value="${esc(c)}" ${c === cur ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  const verSel = (rt, cur) => rt.versions.length ? `<select name="version">${rt.versions.map((v) => `<option value="${esc(v.id)}" ${v.id === cur ? 'selected' : ''}>${esc(v.label)}</option>`).join('')}</select>`
    : `<select name="version" disabled><option value="">Not installed</option></select>`;

  function domainBlock(sites, cur) {
    const opts = sites.filter((s) => !s.app || s.app === cur).map((s) => `<option value="${s.id}">${esc(s.domain)}${s.type !== 'proxy' ? ` (${esc(s.type)} - becomes a proxy)` : ''}</option>`).join('');
    return `<div class="pills rt-dm" style="margin-bottom:10px"><button type="button" class="on" data-dm="none">No domain</button><button type="button" data-dm="site">Existing website</button><button type="button" data-dm="new">New website</button></div>
      <div data-dp="site" hidden>${opts ? `<label>Website<select name="site_id">${opts}</select></label>` : '<p class="muted" style="margin:0 0 10px">No free websites for this account. Create a new one instead.</p>'}</div>
      <div data-dp="new" hidden><label>Domain<input name="domain" placeholder="app.example.com"></label><label class="chk"><input type="checkbox" name="www" checked> Add www. alias</label></div>`;
  }
  const bindDomain = (root) => {
    $$('[data-dm]', root).forEach((b) => b.onclick = () => {
      $$('[data-dm]', root).forEach((x) => x.classList.toggle('on', x === b));
      $$('[data-dp]', root).forEach((p) => { p.hidden = p.dataset.dp !== b.dataset.dm; });
    });
  };
  const readDomain = (root) => {
    const mode = $('[data-dm].on', root)?.dataset.dm || 'none';
    const o = {domain_mode: mode};
    if (mode === 'site') o.site_id = $('[name=site_id]', root)?.value || '';
    if (mode === 'new') { o.domain = $('[name=domain]', root).value; o.www = $('[name=www]', root).checked; }
    return o;
  };

  // ------------------------------------------------------------- create
  async function createApp(done) {
    const meta = await GET('/api/runtimes/meta');
    const own = await ownerField();
    let rt = meta.runtimes[0];
    const m = modal({title: 'Create application', wide: true, okText: 'Create app', body: `
      <div class="rt-grid">${meta.runtimes.map((r, i) => `<button type="button" class="rt-card ${i ? '' : 'on'}" data-rt="${r.key}"><span class="rt-ic">${rtLogo(r.key)}</span><b>${esc(r.name)}</b><small>${r.versions.length ? esc(r.versions.length + ' installed') : 'not installed'}</small></button>`).join('')}</div>
      <div class="row2"><label>App name<input name="name" placeholder="my-api" autocomplete="off"></label>
        <label>Runtime version<span data-ver>${verSel(rt)}</span></label></div>
      ${own}
      <label>App folder<input name="root" placeholder="${isAdmin() ? `${esc(meta.base)}/apps/<name>  (or the customer's ~/apps/<name>)` : '~/apps/<name>'}"></label>
      <div class="row2"><label>Startup command<span class="rt-cmd"><span data-pre>${presetSel(rt)}</span><input name="command" value="${esc(rt.presets[0][1])}" class="code" autocomplete="off"></span></label>
        <label>Port<input name="port" type="number" min="1024" max="65535" value="${esc(meta.port)}"></label></div>
      <div class="row2"><label>Mode<select name="mode"><option value="production">Production</option><option value="development">Development</option></select></label>
        <label class="chk" style="align-self:end"><input type="checkbox" name="start" checked> Start after creating (if the folder has code)</label></div>
      <div class="rt-sec">${ic('key')}Environment variables <small class="muted">PORT, HOST and NODE_ENV are set automatically</small></div>
      ${envRows([])}
      <div class="rt-sec">${ic('globe')}Domain</div>
      <div data-dom>${domainBlock(meta.sites)}</div>
      <div class="hero-note" style="margin-top:12px">${ic('info')}<div>The app runs as a systemd service under ${isAdmin() ? 'www-data (or the customer’s user)' : 'your account user'} and must listen on <code>127.0.0.1:$PORT</code>. Output goes to <code>logs/app.log</code> in the app folder.</div></div>`,
    onOk: async (r) => {
      const f = formData(r);
      const body = {runtime: rt.key, name: f.name, version: f.version || '', root: f.root, command: f.command, port: f.port, mode: f.mode,
        start: f.start, env: readEnv(r), owner_id: f.owner_id || '', ...readDomain($('[data-dom]', r))};
      const j = await POST('/api/runtimes/', body);
      toast(j.msg);
      done();
    }});
    const R = m.root;
    bindEnv(R); bindDomain(R);
    const pick = (key) => {
      rt = meta.runtimes.find((x) => x.key === key);
      $$('[data-rt]', R).forEach((b) => b.classList.toggle('on', b.dataset.rt === key));
      $('[data-ver]', R).innerHTML = verSel(rt);
      $('[data-pre]', R).innerHTML = presetSel(rt);
      $('[name=command]', R).value = rt.presets[0][1];
    };
    $$('[data-rt]', R).forEach((b) => b.onclick = () => pick(b.dataset.rt));
    R.addEventListener('change', (e) => { if (e.target.matches('[data-preset]') && e.target.value) $('[name=command]', R).value = e.target.value; });
    const ownSel = $('[name=owner_id]', R);
    if (ownSel) ownSel.onchange = () => {
      const list = (meta.sites_by_owner || {})[ownSel.value || '0'] || [];
      $('[data-dom]', R).innerHTML = domainBlock(list); bindDomain($('[data-dom]', R));
    };
  }

  // ------------------------------------------------------------- edit
  async function editApp(a, done) {
    const meta = await GET('/api/runtimes/meta');
    const rt = meta.runtimes.find((x) => x.key === a.runtime);
    const sites = isAdmin() ? ((meta.sites_by_owner || {})[String(a.owner_id)] || []) : meta.sites;
    const m = modal({title: `Edit ${a.name}`, wide: true, footer: false, body: `
      <div class="tabs"><button data-tab="set" class="on">Settings</button><button data-tab="dom">Domain</button><button data-tab="unit">Service file</button></div>
      <div data-p="set">
        <div class="row2"><label>Runtime version${verSel(rt, a.version)}</label><label>Port<input name="port" type="number" value="${a.port}"></label></div>
        <label>Startup command<span class="rt-cmd">${presetSel(rt, a.command)}<input name="command" value="${esc(a.command)}" class="code"></span></label>
        <label>Mode<select name="mode"><option value="production">Production</option><option value="development" ${a.mode === 'development' ? 'selected' : ''}>Development</option></select></label>
        <div class="rt-sec">${ic('key')}Environment variables</div>${envRows(a.env)}
        <div style="margin-top:14px"><button class="btn primary" data-save>Save & restart</button></div></div>
      <div data-p="dom" hidden>
        <p class="muted" style="margin-top:0">${a.domain ? `Currently published at <b>${esc(a.domain)}</b>. Choosing “No domain” unlinks it; the website itself is kept.` : 'Not published on a domain yet.'}</p>
        ${domainBlock(sites, a.name)}<button class="btn primary" data-dsave>Apply</button></div>
      <div data-p="unit" hidden><pre class="log" data-unit>Loading…</pre></div>`});
    const R = m.root;
    bindEnv(R); bindDomain($('[data-p=dom]', R));
    R.addEventListener('change', (e) => { if (e.target.matches('[data-preset]') && e.target.value) $('[name=command]', R).value = e.target.value; });
    $$('[data-tab]', R).forEach((b) => b.onclick = async () => {
      $$('[data-tab]', R).forEach((x) => x.classList.toggle('on', x === b));
      $$('[data-p]', R).forEach((p) => { p.hidden = p.dataset.p !== b.dataset.tab; });
      if (b.dataset.tab === 'unit') { const u = await GET(`/api/runtimes/${a.id}/unit`); $('[data-unit]', R).textContent = `# ${u.path}\n${u.unit}`; }
    });
    $('[data-save]', R).onclick = async () => {
      const p = $('[data-p=set]', R), f = formData(p);
      const j = await POST(`/api/runtimes/${a.id}/update`, {version: f.version, port: f.port, command: f.command, mode: f.mode, env: readEnv(p)});
      toast(j.msg); m.close(); done();
    };
    $('[data-dsave]', R).onclick = async () => {
      const j = await POST(`/api/runtimes/${a.id}/domain`, readDomain($('[data-p=dom]', R)));
      toast(j.msg); m.close(); done();
    };
  }

  // ------------------------------------------------------------- logs
  function showLogs(a) {
    let type = 'app';
    const m = modal({title: `Logs: ${a.name}`, wide: true, footer: false, body: `
      <div class="toolbar" style="margin-bottom:10px"><div class="pills"><button class="on" data-lt="app">App output</button><button data-lt="journal">systemd journal</button></div><span class="sp"></span>
        <button class="btn sm" data-lr>${ic('refresh')}Refresh</button><button class="btn sm" data-lc>${ic('trash')}Clear</button></div>
      <pre class="log" data-log>Loading…</pre>`});
    const R = m.root, pre = $('[data-log]', R);
    const load = async () => { const t = await GET(`/api/runtimes/${a.id}/logs?type=${type}`); pre.textContent = t || '(empty)'; pre.scrollTop = pre.scrollHeight; };
    $$('[data-lt]', R).forEach((b) => b.onclick = () => { type = b.dataset.lt; $$('[data-lt]', R).forEach((x) => x.classList.toggle('on', x === b)); $('[data-lc]', R).hidden = type !== 'app'; load(); });
    $('[data-lr]', R).onclick = load;
    $('[data-lc]', R).onclick = async () => { await POST(`/api/runtimes/${a.id}/logs/clear`); toast('Log cleared'); load(); };
    load();
  }

  function installDeps(a, done) {
    const build = ['node', 'bun'].includes(a.runtime);
    const what = {python: 'create a virtualenv in <code>venv/</code> and run <code>pip install -r requirements.txt</code>', node: 'run <code>npm ci</code> (or <code>npm install</code> without a lockfile)',
      go: 'run <code>go build -o app .</code>', ruby: 'run <code>bundle install</code>', dotnet: 'run <code>dotnet publish -c Release -o publish</code>', bun: 'run <code>bun install</code>'}[a.runtime];
    modal({title: `${a.install}: ${a.name}`, okText: 'Run', body: `<p style="margin-top:0">This will ${what} in <code>${esc(a.root_v)}</code> as ${a.owner ? esc(a.owner) : 'root (files are then given to www-data)'}.</p>
      ${build ? '<label class="chk"><input type="checkbox" name="build"> Also run the build script (<code>npm run build</code>)</label>' : ''}
      <label class="chk"><input type="checkbox" name="restart" checked> Restart the app afterwards if it is running</label>`,
    onOk: async (r) => { const j = await POST(`/api/runtimes/${a.id}/install`, formData(r)); watchTask(j.data.task, `${a.install}: ${a.name}`, done); }});
  }

  function delApp(a, done) {
    modal({title: 'Delete app', okText: 'Delete', danger: true, body: `<p style="margin-top:0">Stop and delete <b>${esc(a.name)}</b>? Its systemd service is removed.</p>
      ${a.domain ? `<div class="hero-note">${ic('alert')}<div>The website <b>${esc(a.domain)}</b> is kept and will show a 502 error until you change its type or delete it in Websites.</div></div>` : ''}
      <label class="chk"><input type="checkbox" name="remove_files"> Also delete the app folder ${esc(a.root_v)}</label>`,
    onOk: async (r) => { const j = await POST(`/api/runtimes/${a.id}/delete`, formData(r)); toast(j.msg); done(); }});
  }

  // ------------------------------------------------------------- Node.js versions (admin)
  async function nodeVersions() {
    const m = modal({title: 'Node.js versions', wide: true, footer: false, body: '<div data-nv>Loading…</div>'});
    const box = $('[data-nv]', m.root);
    const load = async () => {
      const d = await GET('/api/runtimes/node');
      const have = new Set(d.installed.map((x) => x.major));
      box.innerHTML = `<p class="muted" style="margin-top:0">Official builds from nodejs.org (checksum verified) are installed side by side in <code>/www/server/nodejs/&lt;major&gt;</code>. Each app picks its own version.${d.system ? ` System: ${esc(d.system)}.` : ''}</p>
        <div class="tbl-wrap"><table><tr><th>Version</th><th>Path</th><th>Used by</th><th>Actions</th></tr>${d.installed.map((x) => `<tr>
          <td><div class="name-cell"><span class="ni">${logo('nodejs')}</span><b>${esc(x.version)}</b></div></td><td class="muted">${esc(x.path)}</td>
          <td>${x.used_by.length ? x.used_by.map((n) => `<span class="tag">${esc(n)}</span>`).join(' ') : '<span class="muted">-</span>'}</td>
          <td class="acts"><button class="link red" data-rm="${x.major}">Remove</button></td></tr>`).join('') || `<tr><td colspan="4" class="muted">No managed versions yet.</td></tr>`}</table></div>
        <div class="rt-sec">${ic('plus')}Install a version</div>
        <div class="pills">${d.available.map((v) => `<button data-in="${v}" ${have.has(v) ? 'title="Reinstall / update to the latest patch"' : ''}>Node.js ${v}${have.has(v) ? ' (update)' : ''}</button>`).join('')}</div>`;
    };
    box.onclick = async (e) => {
      const b = e.target.closest('[data-in],[data-rm]'); if (!b) return;
      if (b.dataset.in) { const j = await POST('/api/runtimes/node/install', {major: b.dataset.in}); watchTask(j.data.task, `Install Node.js ${b.dataset.in}`, load); }
      if (b.dataset.rm && await confirmBox(`Remove Node.js ${esc(b.dataset.rm)}?`, 'Remove')) { const j = await POST('/api/runtimes/node/remove', {major: b.dataset.rm}); toast(j.msg); load(); }
    };
    load();
  }

  // ------------------------------------------------------------- page
  EC.page({key: 'runtimes', crumb: 'Applications', heading: 'Run any <em>app.</em>', icon: 'layers', section: 'Hosting', after: 'sites',
    sub: 'Host Node.js, Python, Java, Go, Ruby, .NET, Bun, Deno or any custom app as an always-on service with its own domain.',
    view: async (el) => {
      el.innerHTML = `<div class="toolbar"><button class="btn primary" id="rt-add">${ic('plus')}New app</button>
        ${isAdmin() ? `<button class="btn" id="rt-node">${logo('nodejs')}Node.js versions</button>` : ''}<span class="sp"></span>
        <input id="rt-q" placeholder="Search apps…" style="max-width:240px"></div><div class="card tbl-wrap" id="rt-tbl"></div>`;
      let rows = [];
      const render = () => {
        const q = $('#rt-q', el).value.toLowerCase();
        const list = rows.filter((a) => (a.name + ' ' + a.domain + ' ' + a.runtime_name).toLowerCase().includes(q));
        $('#rt-tbl', el).innerHTML = list.length ? `<table><tr><th>App</th><th>Runtime</th><th>Domain</th><th>Port</th><th>Status</th><th>CPU / RAM</th><th>Actions</th></tr>${list.map((a) => {
          const on = a.status === 'active' || a.status === 'activating';
          return `<tr>
          <td><div class="name-cell"><span class="ni">${rtLogo(a.runtime)}</span><div><b>${esc(a.name)}</b><br><small class="muted">${esc(a.root_v)}</small>${isAdmin() && a.owner ? `<br><span class="tag" style="margin-top:4px">${ic('user')}${esc(a.owner)}</span>` : ''}</div></div></td>
          <td><span class="tag blue">${esc(a.runtime_name)}</span><br><small class="muted">${esc(a.version_label)}</small></td>
          <td>${a.domain ? `<a href="http${a.ssl ? 's' : ''}://${esc(a.domain)}" target="_blank" rel="noopener">${esc(a.domain)}</a>` : `<button class="link" data-dom="${a.id}">Add domain</button>`}</td>
          <td><code>:${a.port}</code></td>
          <td>${stTag(a.status)}${a.mode === 'development' ? ' <span class="tag warn">dev</span>' : ''}</td>
          <td class="num">${on ? `${a.cpu}% · ${fmtBytes(a.mem)}` : '<span class="muted">-</span>'}</td>
          <td class="acts">${on ? `<button class="link" data-act="stop" data-id="${a.id}">Stop</button><button class="link" data-act="restart" data-id="${a.id}">Restart</button>`
            : `<button class="link" data-act="start" data-id="${a.id}">Start</button>`}<button class="link" data-log="${a.id}">Logs</button>
            ${a.install ? `<button class="link" data-inst="${a.id}">${esc(a.install)}</button>` : ''}<button class="link" data-ed="${a.id}">Edit</button><button class="link red" data-del="${a.id}">Delete</button></td></tr>`;
        }).join('')}</table>`
          : empty('layers', rows.length ? 'No apps match your search.' : 'No applications yet. Click “New app” to run a Node.js, Python, Java, Go or any other app.');
      };
      const load = async () => { rows = await GET('/api/runtimes/'); render(); };
      $('#rt-q', el).oninput = render;
      $('#rt-add', el).onclick = () => createApp(load);
      if (isAdmin()) $('#rt-node', el).onclick = nodeVersions;
      el.onclick = async (e) => {
        const b = e.target.closest('[data-act],[data-log],[data-inst],[data-ed],[data-del],[data-dom]'); if (!b) return;
        const d = b.dataset, a = rows.find((r) => r.id == (d.id || d.log || d.inst || d.ed || d.del || d.dom));
        if (!a) return;
        if (d.act) {
          if (d.act === 'stop' && !await confirmBox(`Stop <b>${esc(a.name)}</b>? It will not start again on reboot until you start it.`, 'Stop')) return;
          b.disabled = true;
          try { const j = await POST(`/api/runtimes/${a.id}/${d.act}`); toast(j.msg); } finally { load(); }
        }
        if (d.log) showLogs(a);
        if (d.inst) installDeps(a, load);
        if (d.ed || d.dom) editApp(a, load).then(() => { if (d.dom) $('.modal-bg:last-child [data-tab=dom]')?.click(); });
        if (d.del) delApp(a, load);
      };
      await load();
      const t = setInterval(() => { if (!document.hidden && !$('.modal-bg')) load().catch(() => {}); }, 5000);
      onLeave(() => clearInterval(t));
    }});
  EC.create('layers', 'Application', () => { location.hash = 'runtimes'; setTimeout(() => $('#rt-add')?.click(), 300); });
})();
