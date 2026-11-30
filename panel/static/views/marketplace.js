/* App marketplace (user-published applications) + App Store Manager (admin catalog management) */
(() => {
  EC.icon('store', '<path d="M3 9l1.5-5h15L21 9"/><path d="M3 9h18v2a3 3 0 0 1-6 0 3 3 0 0 1-6 0 3 3 0 0 1-6 0z"/><path d="M5 13v7h14v-7"/><path d="M10 20v-4h4v4"/>');
  EC.icon('star', '<path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z"/>');

  const COLOR_OK = /^#[0-9a-fA-F]{6}$/;
  const STATUS_CLS = {published: 'ok', approved: 'ok', installed: 'ok', submitted: 'warn', installing: 'warn', updating: 'warn',
    draft: '', rejected: 'bad', failed: 'bad', unpublished: 'bad'};
  const statusTag = (s) => `<span class="tag ${STATUS_CLS[s] || ''}">${esc(s || '-')}</span>`;
  const icoOf = (a, cls = '') => a.icon_url ? `<img class="mk-img ${cls}" src="${esc(a.icon_url)}" alt="">` : ic(a.icon || 'box');
  const icStyle = (c) => COLOR_OK.test(c || '') ? ` style="--c:${c}"` : '';
  const stars = (r, n) => `<span class="mk-stars" title="${(+r || 0).toFixed(1)} / 5">${[1, 2, 3, 4, 5].map((i) =>
    `<svg class="i ${r >= i - 0.25 ? 'on' : r >= i - 0.75 ? 'half' : ''}"><use href="#i-star"/></svg>`).join('')}${n !== undefined ? `<small>${n ? (+r).toFixed(1) + ' (' + n + ')' : 'no ratings'}</small>` : ''}</span>`;
  const fmtN = (n) => n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n || 0);
  const RT_TAG = {static: '', php: 'violet', node: 'ok', python: 'blue', docker: 'warn'};
  const rtTag = (a) => `<span class="tag ${RT_TAG[a.runtime] || ''}">${esc(a.runtime_name || a.runtime)}${a.runtime === 'php' && a.php_version ? ' ' + esc(a.php_version) + '+' : ''}</span>`;
  let META = null;
  const meta = async (force) => (META && !force) ? META : (META = await GET('/api/market/meta'));

  // markdown-lite: everything is escaped first, then a few safe inline/block rules are applied
  function mdLite(src) {
    const inline = (t) => esc(t)
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/(^|[\s(])\*([^*\s][^*]*)\*/g, '$1<i>$2</i>')
      .replace(/\[([^\]]{1,120})\]\((https:\/\/[^\s)"'<>]{1,300})\)/g, '<a href="$2" target="_blank" rel="noopener nofollow ugc">$1</a>');
    const out = []; let list = null, para = [];
    const flush = () => { if (para.length) { out.push(`<p>${para.map(inline).join('<br>')}</p>`); para = []; } if (list) { out.push(`<ul>${list.join('')}</ul>`); list = null; } };
    String(src || '').split('\n').forEach((l) => {
      const h = l.match(/^(#{1,3})\s+(.*)$/), li = l.match(/^\s*[-*]\s+(.*)$/);
      if (h) { flush(); out.push(`<h4>${inline(h[2])}</h4>`); } else if (li) { if (para.length) { const p = para; para = []; out.push(`<p>${p.map(inline).join('<br>')}</p>`); } (list = list || []).push(`<li>${inline(li[1])}</li>`); } else if (!l.trim()) flush(); else { if (list) { out.push(`<ul>${list.join('')}</ul>`); list = null; } para.push(l); }
    });
    flush();
    return `<div class="mk-md">${out.join('') || '<p class="muted">No description.</p>'}</div>`;
  }

  // ------------------------------------------------------------------ manifest (what the installer does)
  function manifestHtml(m, opts = {}) {
    if (!m) return empty('info', 'No version');
    const env = m.env || [], cmds = m.post_cmds || [];
    const src = m.runtime === 'docker' ? 'Docker compose file (below)' : m.source_type === 'git'
      ? `Git: <code>${esc(m.git_url)}</code> @ <code>${esc(m.git_ref)}</code>`
      : `Uploaded archive <code>${esc(m.archive_name || '-')}</code> (${fmtBytes(m.archive_size)}, ${esc(m.archive_files)} files)${m.archive_sha ? `<br><small class="muted">sha256 ${esc(m.archive_sha)}</small>` : ''}`;
    return `<div class="kv mk-kv"><span>Version</span><span>${esc(m.version)} ${opts.status ? statusTag(m.status) : ''}</span>
      <span>Runtime</span><span>${esc(m.runtime_name)}${m.php_version ? ' (PHP ' + esc(m.php_version) + '+)' : ''}</span>
      <span>Source</span><span>${src}</span>
      ${m.docroot ? `<span>Document root</span><span><code>${esc(m.docroot)}/</code></span>` : ''}
      <span>Database</span><span>${m.db === 'none' ? 'none' : esc(m.db === 'mysql' ? 'MySQL / MariaDB (created automatically)' : 'PostgreSQL (created automatically)')}</span>
      ${m.start_cmd ? `<span>Start command</span><span><code>${esc(m.start_cmd)}</code>${m.port ? ` (preferred port ${esc(m.port)})` : ''}</span>` : ''}
      ${m.runtime === 'docker' && m.port ? `<span>Default port</span><span>${esc(m.port)}</span>` : ''}</div>
      ${env.length ? `<h4 class="mk-h">Environment variables</h4><div class="tbl-wrap"><table><tr><th>Variable</th><th>Default</th><th>Asked</th></tr>${env.map((e) =>
        `<tr><td><code>${esc(e.key)}</code>${e.label ? `<br><small class="muted">${esc(e.label)}</small>` : ''}</td><td>${e.secret ? '<span class="muted">(secret)</span>' : `<code>${esc(e.default) || '-'}</code>`}</td><td>${e.ask ? '<span class="tag blue">asked</span>' : ''}</td></tr>`).join('')}</table></div>` : ''}
      ${cmds.length ? `<h4 class="mk-h">Post-install commands</h4><p class="muted mk-note">Run in the install folder as the installing account's own Linux user - never as root.</p><pre class="log mk-pre">${esc(cmds.join('\n'))}</pre>` : ''}
      ${m.runtime === 'docker' ? `<h4 class="mk-h">docker-compose.yml</h4>${(m.warnings || []).length ? `<div class="hero-note mk-warn">${ic('alert')}<div><b>Review carefully:</b> ${m.warnings.map(esc).join('; ')}</div></div>` : ''}<pre class="log mk-pre">${esc(m.compose)}</pre>` : ''}`;
  }

  // ------------------------------------------------------------------ detail modal
  async function openDetail(id, refresh) {
    const a = await GET(`/api/market/apps/${id}`);
    const m = modal({title: a.name, wide: true, cancelText: 'Close', body: `
      <div class="mk-hero"><div class="mk-ic"${icStyle(a.color)}>${icoOf(a)}</div><div class="mk-hero-t"><b>${esc(a.name)}</b>
        <div class="mk-sub">${a.trusted ? `<span class="tag ok">${ic('shield')}By your host</span>` : `<span class="muted">by ${esc(a.publisher)}</span>`} ${rtTag(a)} <span class="tag blue">v${esc(a.version)}</span>
        ${a.featured ? `<span class="tag ok">${ic('star')}Featured</span>` : ''}${a.hidden ? `<span class="tag warn">${ic('eye')}Hidden</span>` : ''}${a.owner_view ? statusTag(a.status) : ''}</div>
        <div class="mk-sub">${stars(a.rating, a.ratings)} <span class="muted">${fmtN(a.installs)} installs</span></div></div>
        <div class="mk-hero-a">${a.live || a.owner_view ? `<button class="btn primary" id="mk-inst">${ic('install')}${a.live ? 'Install' : 'Test install'}</button>` : ''}</div></div>
      ${a.unpublished ? `<div class="hero-note mk-warn">${ic('alert')}<div>Unpublished${a.unpublished_by === 'admin' ? ' by the administrator' : ''}${a.unpublish_reason ? ': ' + esc(a.unpublish_reason) : ''}. Existing installations keep working.</div></div>` : ''}
      <div class="tabs" id="mk-dt"><button data-dt="ov" class="on">Overview</button><button data-dt="mf">What gets installed</button><button data-dt="rv">Reviews (${a.reviews.length})</button>${a.owner_view && a.versions ? '<button data-dt="vs">Versions</button>' : ''}</div>
      <div id="mk-db"></div>`});
    const body = $('#mk-db', m.root);
    const tabs = {
      ov: () => `${a.summary ? `<p class="mk-lead">${esc(a.summary)}</p>` : ''}${a.shots.length ? `<div class="mk-shots">${a.shots.map((s) => `<a href="${esc(s)}" target="_blank" rel="noopener"><img src="${esc(s)}" alt="Screenshot" loading="lazy"></a>`).join('')}</div>` : ''}
        ${mdLite(a.description)}<div class="kv mk-kv"><span>Category</span><span>${esc(a.category)}</span><span>License</span><span>${esc(a.license || '-')}</span>
        ${a.homepage ? `<span>Homepage</span><span><a href="${esc(a.homepage)}" target="_blank" rel="noopener nofollow">${esc(a.homepage)}</a></span>` : ''}<span>Active installs</span><span>${esc(a.active)}</span><span>Updated</span><span>${fmtDate(a.updated)}</span></div>`,
      mf: () => `${a.owner_view && a.live_manifest && a.manifest && a.live_manifest.id !== a.manifest.id ? `<p class="muted mk-note">Showing your latest version ${esc(a.manifest.version)} (${esc(a.manifest.status)}). Live: ${esc(a.live_manifest.version)}.</p>` : ''}${manifestHtml(a.manifest, {status: a.owner_view})}`,
      rv: () => `${a.can_review ? `<div class="card mk-rform"><b>${a.my_review ? 'Update your review' : 'Rate this app'}</b><div class="mk-rate" id="mk-rate">${[1, 2, 3, 4, 5].map((i) => `<button type="button" data-r="${i}" class="${(a.my_review?.rating || 0) >= i ? 'on' : ''}" aria-label="${i} stars">${ic('star')}</button>`).join('')}</div>
          <textarea id="mk-rbody" rows="2" maxlength="500" placeholder="Short review (optional)">${esc(a.my_review?.body || '')}</textarea><div style="text-align:right;margin-top:8px"><button class="btn primary sm" id="mk-rsend">Submit review</button></div></div>` : ''}
        ${a.reviews.map((r) => `<div class="mk-rev"><div>${stars(r.rating)} <b>${esc(r.username)}</b> <small class="muted">${fmtDate(r.updated)}</small>${r.mine || isAdmin() ? ` <button class="link red" data-rdel="${r.id}">Delete</button>` : ''}</div>${r.body ? `<p>${esc(r.body)}</p>` : ''}</div>`).join('') || empty('star', 'No reviews yet')}`,
      vs: () => `<div class="tbl-wrap"><table><tr><th>Version</th><th>Status</th><th>Submitted</th><th>Reviewed</th></tr>${(a.versions || []).map((v) => `<tr><td><b>${esc(v.version)}</b>${v.live ? ' <span class="tag ok">live</span>' : ''}</td><td>${statusTag(v.status)}${v.reject_reason ? `<br><small class="muted">${esc(v.reject_reason)}</small>` : ''}</td><td class="num">${fmtDate(v.submitted)}</td><td class="num">${fmtDate(v.reviewed)}</td></tr>`).join('')}</table></div>`,
    };
    let rating = a.my_review?.rating || 0;
    const show = (t) => {
      $$('#mk-dt button', m.root).forEach((b) => b.classList.toggle('on', b.dataset.dt === t));
      body.innerHTML = tabs[t]();
    };
    m.root.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-dt],[data-r],#mk-rsend,[data-rdel],#mk-inst'); if (!b) return;
      if (b.dataset.dt) show(b.dataset.dt);
      if (b.dataset.r) { rating = +b.dataset.r; $$('#mk-rate button', m.root).forEach((x) => x.classList.toggle('on', +x.dataset.r <= rating)); }
      if (b.id === 'mk-rsend') {
        if (!rating) { toast('Pick 1 to 5 stars', true); return; }
        const j = await POST(`/api/market/apps/${a.id}/reviews`, {rating, body: $('#mk-rbody', m.root).value}); toast(j.msg); m.close(); openDetail(id, refresh);
      }
      if (b.dataset.rdel && await confirmBox('Delete this review?', 'Delete')) { const j = await POST(`/api/market/ratings/${b.dataset.rdel}/delete`); toast(j.msg); m.close(); openDetail(id, refresh); }
      if (b.id === 'mk-inst') { m.close(); installModal(a, !a.live, refresh); }
    });
    show('ov');
  }

  // ------------------------------------------------------------------ install
  async function installModal(a, test, done) {
    const M = await meta(true);
    const det = a.manifest ? a : await GET(`/api/market/apps/${a.id}`);
    const mf = test ? det.manifest : (det.live_manifest || det.manifest);
    const rt = mf.runtime;
    if (rt === 'docker' && !M.admin) { modal({title: `Install ${a.name}`, cancelText: 'Close', body: `<div class="hero-note">${ic('info')}<div>Docker applications can only be installed by the server administrator. Ask your host to install it for you.</div></div>`}); return; }
    const sites = M.sites.filter((s) => rt === 'php' ? s.type === 'php' : rt === 'static' ? s.type !== 'proxy' : true);
    const asked = (mf.env || []).filter((e) => e.ask);
    const siteOpt = (s) => `<option value="${s.id}">${esc(s.domain)}${s.type === 'php' ? ` (PHP ${esc(s.php)})` : ` (${esc(s.type)})`}${M.admin && s.owner ? ' - ' + esc(s.owner) : ''}</option>`;
    const ownerSel = M.admin && M.customers.length ? `<label data-sm="new none">Owner<select name="owner_id"><option value="">Me (administrator)</option>${M.customers.map((c) => `<option value="${c.id}">${esc(c.username)}</option>`).join('')}</select></label>` : '';
    const modes = rt === 'docker' ? '' : `<div class="pills mk-modes" id="mk-modes">${sites.length ? '<button type="button" data-mode="existing" class="on">Existing website</button>' : ''}<button type="button" data-mode="new" class="${sites.length ? '' : 'on'}">New website</button>${['node', 'python'].includes(rt) ? '<button type="button" data-mode="none">No domain (port only)</button>' : ''}</div>`;
    const m = modal({title: `${test ? 'Test install' : 'Install'} ${a.name} ${mf.version}`, okText: 'Install', wide: true, body: `
      <div class="name-cell" style="margin-bottom:14px"><span class="ni"${icStyle(a.color)}>${icoOf(a)}</span><div><b>${esc(a.name)}</b> <span class="tag blue">v${esc(mf.version)}</span> ${rtTag({runtime: rt, runtime_name: mf.runtime_name, php_version: mf.php_version})}<br><small class="muted">${esc(a.summary || '')}</small></div></div>
      ${test ? `<div class="hero-note">${ic('info')}<div>Test install of your latest version (${esc(mf.status)}). It runs as the website owner's account like a normal install.</div></div>` : ''}
      ${modes}<input type="hidden" name="site_mode" value="${rt === 'docker' ? 'none' : sites.length ? 'existing' : 'new'}">
      ${rt === 'docker' ? `<div class="row2"><label>Project name<input name="project" value="${esc(a.slug.replace(/[^a-z0-9_-]/g, '').slice(0, 30))}"></label><label>Host port<input name="port" type="number" min="1024" max="65535" value="${esc(mf.port || 8080)}"></label></div>
        <label>Domain (optional - creates a reverse-proxy website)<input name="domain" placeholder="app.example.com"></label>
        <label class="chk"><input type="checkbox" name="public" checked> Also reachable at http://server-ip:port</label>
        <div class="hero-note mk-warn">${ic('alert')}<div>Docker containers run with root-level access to this server. Only install compose files you reviewed (see "What gets installed").</div></div>` : `
      <label data-sm="existing">Website<select name="site_id">${sites.map(siteOpt).join('')}</select></label>
      <div class="row2" data-sm="new"><label>New domain<input name="domain" placeholder="app.example.com"></label>${rt === 'php' ? `<label>PHP version<select name="php">${M.php_versions.slice().reverse().map((v) => `<option>${esc(v)}</option>`).join('') || '<option value="">none installed</option>'}</select></label>` : '<span></span>'}</div>
      ${ownerSel}
      ${['static', 'php'].includes(rt) ? `<label>Subfolder (optional)<input name="subdir" placeholder="leave empty for the site root"></label>
        <label class="chk"><input type="checkbox" name="overwrite"> Overwrite existing files in the target folder</label>` : `<div class="hero-note" data-sm="existing">${ic('info')}<div>The chosen website is switched to a reverse proxy for this ${esc(mf.runtime_name)} app.</div></div>
        <p class="muted mk-note">The app runs as a managed ${esc(mf.runtime_name)} service (Runtime apps page) and must listen on <code>$PORT</code>.</p>`}`}
      ${asked.length ? `<h4 class="mk-h">Settings</h4><div class="mk-grid2">${asked.map((e) => `<label>${esc(e.label || e.key)}<input name="env_${esc(e.key)}" ${e.secret ? 'type="password" autocomplete="new-password"' : ''} value="${e.secret ? '' : esc(e.default)}" placeholder="${e.secret ? 'leave empty for the default' : ''}"></label>`).join('')}</div>` : ''}
      ${mf.db !== 'none' ? `<p class="muted mk-note">${ic('db')} A ${mf.db === 'mysql' ? 'MySQL' : 'PostgreSQL'} database is created for this app (counts toward your plan).</p>` : ''}
      ${(mf.post_cmds || []).length ? `<details class="mk-det"><summary>${mf.post_cmds.length} post-install command(s) run as the website owner's account</summary><pre class="log mk-pre">${esc(mf.post_cmds.join('\n'))}</pre></details>` : ''}`,
    onOk: async (r) => {
      const f = formData(r), env = {};
      asked.forEach((e) => { const v = f['env_' + e.key]; if (v !== '' || !e.secret) env[e.key] = v; delete f['env_' + e.key]; });
      const j = await POST(`/api/market/apps/${a.id}/install`, {...f, env, test});
      const d = j.data;
      watchTask(d.task, `Install ${a.name}`, done);
      if (d.db) modal({title: `${a.name} - keep these details`, cancelText: 'Close', body: `<div class="kv"><span>URL</span><span><a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.url)}</a></span>
        <span>Database</span><span>${esc(d.db.name)}</span><span>DB user</span><span>${esc(d.db.username)}</span><span>DB password</span><span><code>${esc(d.db.password)}</code></span><span>DB host</span><span>localhost</span></div>`});
    }});
    const setMode = (mode) => {
      $('[name=site_mode]', m.root).value = mode;
      $$('#mk-modes button', m.root).forEach((b) => b.classList.toggle('on', b.dataset.mode === mode));
      $$('[data-sm]', m.root).forEach((x) => { x.hidden = !x.dataset.sm.split(' ').includes(mode); });
      const dom = $('[data-sm="new"] [name=domain]', m.root); if (dom && mode === 'none') dom.value = '';
    };
    $$('#mk-modes button', m.root).forEach((b) => b.onclick = () => setMode(b.dataset.mode));
    if (rt !== 'docker') setMode($('[name=site_mode]', m.root).value);
  }

  // ------------------------------------------------------------------ publisher editor
  async function newAppModal(done) {
    const M = await meta();
    const m = modal({title: 'Publish a new application', okText: 'Create draft', body: `
      <p class="muted" style="margin-top:0">Start with the basics - you fill in the source, runtime and listing next. ${M.admin ? 'Your apps are trusted and go live when you submit them.' : 'Every version is reviewed by the administrator before anyone else can see it.'}</p>
      <div class="row2"><label>Name<input name="name" maxlength="60" placeholder="My App"></label><label>Slug (URL id)<input name="slug" maxlength="40" placeholder="my-app"></label></div>
      <div class="row2"><label>Runtime<select name="runtime">${Object.entries(M.runtimes).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></label>
      <label>Category<select name="category">${M.categories.map((c) => `<option>${esc(c)}</option>`).join('')}</select></label></div>`,
    onOk: async (r) => {
      const f = formData(r);
      if (!f.slug) f.slug = f.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
      const j = await POST('/api/market/apps', f); toast(j.msg); done && done(); editVersion(j.data.version_id, done);
    }});
    const nm = $('[name=name]', m.root), sl = $('[name=slug]', m.root);
    if (nm && sl) nm.addEventListener('input', () => { if (!sl.dataset.t) sl.value = nm.value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40); });
    if (sl) sl.addEventListener('input', () => { sl.dataset.t = '1'; });
  }

  async function editVersion(vid, done) {
    const M = await meta();
    const d = await GET(`/api/market/versions/${vid}`), v = d.version;
    const locked = !['draft', 'rejected'].includes(v.status);
    const envRow = (e = {}) => `<div class="mk-env"><input data-k="key" placeholder="KEY" value="${esc(e.key || '')}"><input data-k="default" placeholder="default (supports {{DB_NAME}}, {{RANDOM}}...)" value="${esc(e.default || '')}"><input data-k="label" placeholder="Label shown to installer" value="${esc(e.label || '')}">
      <label class="chk"><input type="checkbox" data-k="ask" ${e.ask ? 'checked' : ''}>Ask</label><label class="chk"><input type="checkbox" data-k="secret" ${e.secret ? 'checked' : ''}>Secret</label><button type="button" class="link red" data-envdel>Remove</button></div>`;
    const m = modal({title: `${d.app.slug} - version ${v.version}`, wide: true, okText: locked ? 'Close' : 'Save draft', cancelText: locked ? 'Close' : 'Cancel', body: `
      ${locked ? `<div class="hero-note">${ic('lock')}<div>This version is <b>${esc(v.status)}</b> and cannot be edited. Create a new version to make changes.</div></div>` : ''}
      ${v.reject_reason ? `<div class="hero-note mk-warn">${ic('alert')}<div><b>Rejected:</b> ${esc(v.reject_reason)}</div></div>` : ''}
      <div class="tabs" id="mk-et"><button data-et="li" class="on">Listing</button><button data-et="so">Source &amp; runtime</button><button data-et="en">Environment</button><button data-et="md">Icon &amp; screenshots</button></div>
      <fieldset id="mk-ef" ${locked ? 'disabled' : ''} class="mk-fs">
      <div data-ep="li"><div class="row2"><label>Name<input name="name" maxlength="60" value="${esc(v.name)}"></label><label>Version<input name="version" maxlength="32" value="${esc(v.version)}"></label></div>
        <label>Short description<input name="summary" maxlength="200" value="${esc(v.summary)}"></label>
        <div class="row2"><label>Category<select name="category">${M.categories.map((c) => `<option ${c === v.category ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select></label><label>License<input name="license" maxlength="40" value="${esc(v.license)}" placeholder="MIT"></label></div>
        <label>Homepage / repository URL<input name="homepage" maxlength="300" value="${esc(v.homepage)}" placeholder="https://github.com/you/app"></label>
        <label>Description (markdown-lite: # heading, - list, **bold**, *italic*, \`code\`, [link](https://...))<textarea name="description" rows="8" maxlength="20000">${esc(v.description)}</textarea></label>
        <label>Changelog for this version<textarea name="changelog" rows="2" maxlength="4000">${esc(v.changelog)}</textarea></label></div>
      <div data-ep="so" hidden><div class="row2"><label>Runtime<select name="runtime">${Object.entries(M.runtimes).map(([k, n]) => `<option value="${k}" ${k === v.runtime ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label>
        <label data-rt="php">Minimum PHP version<input name="php_version" maxlength="5" value="${esc(v.php_version)}" placeholder="8.1"></label>
        <label data-rt="node python">Start command (listen on $PORT)<input name="start_cmd" maxlength="500" value="${esc(v.start_cmd)}" placeholder="node server.js"></label></div>
        <div class="row2"><label data-rt="static php">Document root inside the package (optional)<input name="docroot" value="${esc(v.docroot)}" placeholder="public"></label>
        <label data-rt="static php node python">Database<select name="db">${[['none', 'None'], ['mysql', 'MySQL / MariaDB'], ['postgresql', 'PostgreSQL']].map(([k, n]) => `<option value="${k}" ${k === v.db ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
        <label data-rt="node python docker">Preferred port<input name="port" type="number" min="0" max="65535" value="${esc(v.port || '')}"></label></div>
        <div data-rt="static php node python"><div class="pills" id="mk-src"><button type="button" data-src="git" class="${v.source_type === 'git' ? 'on' : ''}">Public Git repository</button><button type="button" data-src="upload" class="${v.source_type === 'upload' ? 'on' : ''}">Upload .zip / .tar.gz</button></div><input type="hidden" name="source_type" value="${esc(v.source_type)}">
          <div class="row2 mk-mt" data-st="git"><label>Git URL (https only)<input name="git_url" maxlength="300" value="${esc(v.git_url)}" placeholder="https://github.com/you/app.git"></label><label>Branch or tag<input name="git_ref" maxlength="100" value="${esc(v.git_ref || 'main')}"></label></div>
          <div class="mk-mt" data-st="upload"><div class="kv mk-kv"><span>Current archive</span><span id="mk-arc">${v.archive_name ? `${esc(v.archive_name)} (${fmtBytes(v.archive_size)}, ${esc(v.archive_files)} files)<br><small class="muted">sha256 ${esc(v.archive_sha)}</small>` : '<span class="muted">none uploaded</span>'}</span></div>
            <label>Upload archive (max ${fmtBytes(M.limits.archive)}; checked for unsafe paths and symlinks)<input type="file" id="mk-arcf" accept=".zip,.tar.gz,.tgz,application/zip,application/gzip"></label></div></div>
        <label data-rt="docker">docker-compose.yml (placeholders: {{PORT}} host port, {{BIND}}, {{DOMAIN}}, {{URL}}, {{S1}}..{{S4}} random secrets; env vars go to .env)<textarea name="compose" class="code mk-code" rows="14" spellcheck="false">${esc(v.compose)}</textarea></label>
        <label data-rt="static php node python">Post-install commands (one per line; run inside the install folder as the installing account - never as root)<textarea name="post_cmds" class="code mk-code" rows="5" spellcheck="false" placeholder="composer install --no-dev">${esc((v.post_cmds || []).join('\n'))}</textarea></label></div>
      <div data-ep="en" hidden><p class="muted mk-note" style="margin-top:0">Written to <code>.env</code> (mode 600) in the install folder. Placeholders: {{APP_URL}} {{DOMAIN}} {{PORT}} {{DB_HOST}} {{DB_PORT}} {{DB_NAME}} {{DB_USER}} {{DB_PASSWORD}} {{RANDOM}}. Tick <b>Ask</b> to let the installer fill it in.</p>
        <div id="mk-envs">${(v.env || []).map(envRow).join('')}</div><button type="button" class="btn sm" id="mk-envadd">${ic('plus')}Add variable</button></div>
      <div data-ep="md" hidden><div class="mk-icrow"><div class="mk-ic big" id="mk-icprev"${icStyle(v.color)}>${(() => { const i = (v.media || []).find((x) => x.kind === 'icon'); return i ? `<img class="mk-img" src="${esc(i.url)}" alt="">` : ic(v.icon); })()}</div>
        <div><label>Colour<input type="color" name="color" value="${esc(COLOR_OK.test(v.color) ? v.color : '#e60000')}"></label>
        <label>Upload icon (PNG or SVG, max ${fmtBytes(M.limits.icon)}; SVGs with scripts are rejected)<input type="file" id="mk-icf" accept="image/png,image/svg+xml"></label></div></div>
        <input type="hidden" name="icon" value="${esc(v.icon)}"><div class="mk-iconpick" id="mk-ip">${M.icons.map((i) => `<button type="button" data-ic="${i}" class="${i === v.icon ? 'on' : ''}" title="${i}">${ic(i)}</button>`).join('')}</div>
        <h4 class="mk-h">Screenshots (PNG / JPEG / WebP, max ${fmtBytes(M.limits.shot)} each, up to ${M.limits.shots})</h4>
        <div class="mk-shots" id="mk-shots">${(v.media || []).filter((x) => x.kind === 'shot').map((x) => `<div class="mk-shot"><img src="${esc(x.url)}" alt=""><button type="button" class="link red" data-mdel="${x.id}">Remove</button></div>`).join('')}</div>
        <label>Add screenshot<input type="file" id="mk-shf" accept="image/png,image/jpeg,image/webp"></label></div>
      </fieldset>
      ${locked ? '' : `<label class="chk mk-mt"><input type="checkbox" name="_submit"> ${M.admin && !d.app.owner_id ? 'Publish after saving (your apps are trusted)' : 'Submit for review after saving'}</label>`}`,
    onOk: locked ? null : async (r) => {
      const f = formData($('#mk-ef', r));
      const env = $$('.mk-env', r).map((row) => { const o = {}; $$('[data-k]', row).forEach((i) => { o[i.dataset.k] = i.type === 'checkbox' ? i.checked : i.value; }); return o; }).filter((e) => e.key);
      f.env = env; f.post_cmds = f.post_cmds || '';
      await POST(`/api/market/versions/${vid}/update`, f);
      if ($('[name=_submit]', r).checked) { const j = await POST(`/api/market/versions/${vid}/submit`); toast(j.msg); } else toast('Draft saved');
      done && done();
    }});
    const R = m.root;
    const pane = (t) => { $$('#mk-et button', R).forEach((b) => b.classList.toggle('on', b.dataset.et === t)); $$('[data-ep]', R).forEach((p) => { p.hidden = p.dataset.ep !== t; }); };
    const rtSync = () => { const rt = $('[name=runtime]', R).value; $$('[data-rt]', R).forEach((x) => { x.hidden = !x.dataset.rt.split(' ').includes(rt); }); };
    const stSync = () => { const st = $('[name=source_type]', R).value; $$('[data-st]', R).forEach((x) => { x.hidden = x.dataset.st !== st; }); $$('#mk-src button', R).forEach((b) => b.classList.toggle('on', b.dataset.src === st)); };
    $('[name=runtime]', R).onchange = rtSync; rtSync(); stSync();
    const upload = async (file, url, extra = {}) => { const fd = new FormData(); fd.append('file', file); Object.entries(extra).forEach(([k, x]) => fd.append(k, x)); return api('POST', url, fd, true); };
    R.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-et],[data-src],[data-ic],#mk-envadd,[data-envdel],[data-mdel]'); if (!b) return;
      if (b.dataset.et) pane(b.dataset.et);
      if (locked) return;
      if (b.dataset.src) { $('[name=source_type]', R).value = b.dataset.src; stSync(); }
      if (b.dataset.ic) { $('[name=icon]', R).value = b.dataset.ic; $$('#mk-ip button', R).forEach((x) => x.classList.toggle('on', x === b)); if (!$('#mk-icprev img', R)) $('#mk-icprev', R).innerHTML = ic(b.dataset.ic); }
      if (b.id === 'mk-envadd') $('#mk-envs', R).insertAdjacentHTML('beforeend', envRow({}));
      if (b.dataset.envdel !== undefined) b.closest('.mk-env').remove();
      if (b.dataset.mdel) { await POST(`/api/market/media/${b.dataset.mdel}/delete`); b.closest('.mk-shot').remove(); }
    });
    $('[name=color]', R).oninput = (e) => $('#mk-icprev', R).style.setProperty('--c', e.target.value);
    if (!locked) {
      $('#mk-arcf', R).onchange = async (e) => { const f = e.target.files[0]; if (!f) return; $('#mk-arc', R).textContent = 'Uploading and scanning...';
        try { const j = await upload(f, `/api/market/versions/${vid}/source`); toast(j.msg); $('#mk-arc', R).innerHTML = `${esc(f.name)} (${fmtBytes(j.data.size)}, ${j.data.files} files)<br><small class="muted">sha256 ${esc(j.data.sha256)}</small>`; $('[name=source_type]', R).value = 'upload'; stSync(); } catch (x) { $('#mk-arc', R).textContent = 'Upload failed'; } e.target.value = ''; };
      $('#mk-icf', R).onchange = async (e) => { const f = e.target.files[0]; if (!f) return; try { const j = await upload(f, `/api/market/versions/${vid}/media`, {kind: 'icon'}); $('#mk-icprev', R).innerHTML = `<img class="mk-img" src="${esc(j.data.url)}" alt="">`; toast('Icon uploaded'); } catch (x) { /* toast shown */ } e.target.value = ''; };
      $('#mk-shf', R).onchange = async (e) => { const f = e.target.files[0]; if (!f) return; try { const j = await upload(f, `/api/market/versions/${vid}/media`, {kind: 'shot'}); $('#mk-shots', R).insertAdjacentHTML('beforeend', `<div class="mk-shot"><img src="${esc(j.data.url)}" alt=""><button type="button" class="link red" data-mdel="${j.data.id}">Remove</button></div>`); } catch (x) { /* toast shown */ } e.target.value = ''; };
    }
  }

  // ------------------------------------------------------------------ marketplace page
  const card = (a) => `<div class="app mk-card${a.hidden ? ' is-hidden' : ''}" data-open="${a.id}"><div class="meta"><div class="ic"${icStyle(a.color)}>${icoOf(a)}</div><div><b>${esc(a.name)}</b><small>${esc(a.category)}</small></div></div>
    <p>${esc(a.summary)}</p>
    <div class="mk-tags">${a.featured ? `<span class="tag ok">${ic('star')}Featured</span>` : ''}${a.hidden ? `<span class="tag warn">${ic('eye')}Hidden</span>` : ''}${rtTag(a)}${a.db !== 'none' ? `<span class="tag">${a.db === 'mysql' ? 'MySQL' : 'PostgreSQL'}</span>` : ''}</div>
    <div class="ft">${stars(a.rating, a.ratings)}<span class="muted mk-small">${fmtN(a.installs)} installs</span></div>
    <div class="ft mk-by"><span class="muted mk-small">${a.trusted ? `${ic('shield')}By your host` : 'by ' + esc(a.publisher)} &middot; v${esc(a.version)}</span><button class="btn sm primary" data-inst="${a.id}">Install</button></div></div>`;

  EC.page({key: 'market', crumb: 'Marketplace', heading: 'App <em>marketplace.</em>', icon: 'store', section: 'Hosting', after: 'installer',
    sub: 'Applications published by your host and the community - reviewed, rated and installed into your websites in one click.',
    view: async (el) => {
      const M = await meta(true);
      el.innerHTML = `<div class="tabs" id="mk-tabs"><button data-tab="browse" class="on">Browse</button>${M.can_publish ? '<button data-tab="mine">My apps</button>' : ''}<button data-tab="inst">Installed</button></div><div id="mk-body"></div>`;
      const body = $('#mk-body', el);
      let tab = 'browse', cat = 'All', q = '', sort = 'popular', data = null, mine = null, inst = [];

      const renderBrowse = () => {
        let list = data.apps.filter((a) => (cat === 'All' || (cat === 'Featured' ? a.featured : a.category === cat)) &&
          (a.name + ' ' + a.summary + ' ' + a.category + ' ' + a.publisher).toLowerCase().includes(q));
        const by = {popular: (x, y) => (y.featured - x.featured) || (y.installs - x.installs), rating: (x, y) => (y.rating - x.rating) || (y.ratings - x.ratings),
          newest: (x, y) => y.updated - x.updated, name: (x, y) => x.name.localeCompare(y.name)};
        list = list.slice().sort(by[sort]);
        const feat = data.apps.filter((a) => a.featured);
        $('#mk-feat', body).innerHTML = cat === 'All' && !q && feat.length ? `<div class="mk-feat">${feat.slice(0, 3).map((a) => `<div class="mk-fcard" data-open="${a.id}"${icStyle(a.color)}><div class="mk-ic">${icoOf(a)}</div><div><small>Featured</small><b>${esc(a.name)}</b><p>${esc(a.summary)}</p>${stars(a.rating, a.ratings)}</div></div>`).join('')}</div>` : '';
        $('#mk-cats', body).innerHTML = ['All', ...(feat.length ? ['Featured'] : []), ...data.categories].map((c) => `<button class="${c === cat ? 'on' : ''}" data-cat="${esc(c)}">${esc(c)}</button>`).join('');
        $('#mk-grid', body).innerHTML = list.map(card).join('') || empty('store', q ? 'No applications match your search' : 'No applications published yet');
      };
      const showBrowse = async () => {
        body.innerHTML = `<div id="mk-feat"></div><div class="toolbar"><div class="pills" id="mk-cats"></div><span class="sp"></span>
          <select id="mk-sort" style="max-width:150px"><option value="popular">Most installed</option><option value="rating">Top rated</option><option value="newest">Recently updated</option><option value="name">Name</option></select>
          <input id="mk-q" placeholder="Search applications..." style="max-width:220px" value="${esc(q)}"></div><div class="apps" id="mk-grid"></div>`;
        $('#mk-sort', body).value = sort;
        data = await GET('/api/market/');
        $('#mk-q', body).oninput = (e) => { q = e.target.value.toLowerCase(); renderBrowse(); };
        $('#mk-sort', body).onchange = (e) => { sort = e.target.value; renderBrowse(); };
        renderBrowse();
      };

      const showMine = async () => {
        mine = await GET('/api/market/mine');
        if (tab !== 'mine') return;
        body.innerHTML = `<div class="toolbar"><div class="hero-note mk-flex">${ic('info')}<div>${M.admin ? 'Apps you publish as administrator are trusted and go live as soon as you submit them.' : 'Each version you submit is reviewed by the administrator. Install commands of your app always run as the installing account, never as root.'}</div></div>
          ${mine.can_publish ? `<button class="btn primary" id="mk-new">${ic('plus')}New application</button>` : ''}</div>
          ${mine.apps.length ? `<div class="card tbl-wrap"><table><tr><th>Application</th><th>Status</th><th>Live</th><th>Latest</th><th>Installs</th><th>Rating</th><th>Actions</th></tr>${mine.apps.map((a) => {
            const lt = a.latest_status, editable = ['draft', 'rejected'].includes(lt);
            return `<tr><td><div class="name-cell"><span class="ni"${icStyle(a.color)}>${icoOf(a)}</span><div><b>${esc(a.name)}</b><br><small class="muted">${esc(a.slug)}</small></div></div></td>
            <td>${statusTag(a.status)}${a.unpublish_reason ? `<br><small class="muted">${esc(a.unpublish_reason)}</small>` : ''}</td><td>${a.live_version ? 'v' + esc(a.live_version) : '<span class="muted">-</span>'}</td>
            <td>v${esc(a.latest_version)} ${statusTag(lt)}${a.reject_reason && lt === 'rejected' ? `<br><small class="mk-red">${esc(a.reject_reason)}</small>` : ''}</td>
            <td class="num">${fmtN(a.installs)} <small class="muted">(${a.active} active)</small></td><td>${stars(a.rating, a.ratings)}</td>
            <td class="acts"><button class="link" data-edit="${a.latest_id}">${editable ? 'Edit' : 'View'}</button>${editable ? `<button class="link" data-submit="${a.latest_id}">${M.admin && a.trusted ? 'Publish' : 'Submit'}</button>` : ''}${lt === 'submitted' ? `<button class="link" data-withdraw="${a.latest_id}">Withdraw</button>` : ''}
              ${lt === 'approved' ? `<button class="link" data-newver="${a.id}">New version</button>` : ''}<button class="link" data-open="${a.id}">Preview</button><button class="link" data-test="${a.id}">Test install</button>
              ${a.live && !a.unpublished ? `<button class="link" data-unpub="${a.id}">Unpublish</button>` : ''}${a.unpublished && (M.admin || a.unpublished_by !== 'admin') ? `<button class="link" data-pub="${a.id}">Publish</button>` : ''}
              ${editable && a.status !== 'published' ? `<button class="link red" data-vdel="${a.latest_id}">Delete draft</button>` : ''}<button class="link red" data-adel="${a.id}" data-slug="${esc(a.slug)}">Delete app</button></td></tr>`; }).join('')}</table></div>`
          : empty('store', 'You have not published any application yet')}`;
      };

      const showInst = async () => {
        inst = await GET('/api/market/installs');
        if (tab !== 'inst') return;
        body.innerHTML = `<div class="card tbl-wrap">${inst.length ? `<table><tr><th>Application</th><th>Where</th><th>Version</th><th>Database</th><th>Installed</th><th>Actions</th></tr>${inst.map((i) => `<tr>
          <td><div class="name-cell"><span class="ni">${ic('store')}</span><div><b>${esc(i.name)}</b><br>${statusTag(i.status)} <span class="tag">${esc(i.runtime)}</span></div></div></td>
          <td>${i.url ? `<a href="${esc(i.url)}" target="_blank" rel="noopener">${esc(i.domain || i.url)}</a>` : '-'}${i.subdir ? `<br><code>/${esc(i.subdir)}</code>` : ''}${i.project ? `<br><small class="muted">project ${esc(i.project)}</small>` : ''}${isAdmin() && i.owner ? `<br><small class="muted">${esc(i.owner)}</small>` : ''}</td>
          <td>v${esc(i.version)}${i.update_available ? `<br><span class="tag ok">v${esc(i.latest)} available</span>` : ''}</td>
          <td>${i.db_name ? `<code>${esc(i.db_name)}</code><br><small class="muted">${esc(i.db_kind)}</small>` : '<span class="muted">-</span>'}</td><td class="num">${fmtDate(i.created)}</td>
          <td class="acts">${i.url ? `<a class="link" href="${esc(i.url)}" target="_blank" rel="noopener">Open</a>` : ''}${i.task_id ? `<button class="link" data-log="${i.task_id}">Log</button>` : ''}${i.update_available ? `<button class="link" data-up="${i.id}">Update</button>` : ''}<button class="link red" data-idel="${i.id}">Delete</button></td></tr>`).join('')}</table>`
          : empty('install', 'Nothing installed from the marketplace yet')}</div>`;
      };

      const show = () => { $$('#mk-tabs button', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === tab)); return {browse: showBrowse, mine: showMine, inst: showInst}[tab](); };
      const again = () => show();
      const goInst = () => { tab = 'inst'; show(); };

      el.onclick = async (e) => {
        const b = e.target.closest('[data-tab],[data-cat],[data-inst],[data-open],#mk-new,[data-edit],[data-submit],[data-withdraw],[data-newver],[data-test],[data-unpub],[data-pub],[data-vdel],[data-adel],[data-log],[data-up],[data-idel]');
        if (!b) return;
        const d = b.dataset;
        if (d.tab) { tab = d.tab; show(); return; }
        if (d.cat) { cat = d.cat; renderBrowse(); return; }
        if (d.inst) { e.stopPropagation(); const a = data.apps.find((x) => x.id == d.inst); installModal(a, false, goInst); return; }
        if (b.id === 'mk-new') return newAppModal(again);
        if (d.edit) return editVersion(d.edit, again);
        if (d.submit) { const j = await POST(`/api/market/versions/${d.submit}/submit`); toast(j.msg); return again(); }
        if (d.withdraw) { const j = await POST(`/api/market/versions/${d.withdraw}/withdraw`); toast(j.msg); return again(); }
        if (d.newver) {
          return modal({title: 'New version', okText: 'Create draft', body: '<p class="muted" style="margin-top:0">Starts from the current version; every change is reviewed again before it goes live.</p><label>Version number<input name="version" placeholder="1.1.0"></label>',
            onOk: async (r) => { const j = await POST(`/api/market/apps/${d.newver}/versions`, formData(r)); toast(j.msg); again(); editVersion(j.data.version_id, again); }});
        }
        if (d.test) { const a = mine.apps.find((x) => x.id == d.test); return installModal({...a}, true, goInst); }
        if (d.unpub) {
          return modal({title: 'Unpublish application', okText: 'Unpublish', danger: true, body: '<p class="muted" style="margin-top:0">It disappears from the marketplace. Existing installations keep working.</p><label>Reason (optional)<input name="reason" maxlength="300"></label>',
            onOk: async (r) => { const j = await POST(`/api/market/apps/${d.unpub}/unpublish`, formData(r)); toast(j.msg); again(); }});
        }
        if (d.pub) { const j = await POST(`/api/market/apps/${d.pub}/publish`); toast(j.msg); return again(); }
        if (d.vdel && await confirmBox('Delete this draft version?', 'Delete')) { const j = await POST(`/api/market/versions/${d.vdel}/delete`); toast(j.msg); return again(); }
        if (d.adel) {
          return modal({title: 'Delete application', okText: 'Delete', danger: true, body: `<p style="margin-top:0">This removes the listing, all versions, uploads and reviews. Installations keep working. Type <b>${esc(d.slug)}</b> to confirm.</p><label>Slug<input name="confirm"></label>`,
            onOk: async (r) => { const j = await POST(`/api/market/apps/${d.adel}/delete`, formData(r)); toast(j.msg); again(); }});
        }
        if (d.open) return openDetail(d.open, again);
        if (d.log) return watchTask(d.log, 'Install log');
        const i = inst.find((x) => x.id == (d.up || d.idel));
        if (d.up && i) {
          return modal({title: `Update ${i.name}`, okText: 'Update', body: `<p style="margin-top:0">Update <b>${esc(i.name)}</b> from v${esc(i.version)} to <b>v${esc(i.latest)}</b>? New files are copied over the installation; your <code>.env</code> and uploads are kept. Take a backup first.</p>
            <label class="chk"><input type="checkbox" name="rerun"> Run the post-install commands again</label>`,
          onOk: async (r) => { const j = await POST(`/api/market/installs/${i.id}/update`, formData(r)); watchTask(j.data.task, `Update ${i.name}`, showInst); }});
        }
        if (d.idel && i) {
          return modal({title: 'Delete installation', okText: 'Delete', danger: true, body: `<p style="margin-top:0">Delete <b>${esc(i.name)}</b>${i.url ? ` at <b>${esc(i.url)}</b>` : ''}?</p>
            ${i.runtime === 'docker' ? '<label class="chk"><input type="checkbox" name="volumes"> Also delete the Docker volumes (data)</label>' : '<label class="chk"><input type="checkbox" name="remove_files" checked> Delete the installed files</label>'}
            ${i.db_name ? `<label class="chk"><input type="checkbox" name="drop_db"> Also drop the database <b>${esc(i.db_name)}</b> (cannot be undone)</label>` : ''}`,
          onOk: async (r) => { const j = await POST(`/api/market/installs/${i.id}/delete`, formData(r)); toast(j.msg); showInst(); }});
        }
      };
      show();
    }});

  // ================================================================== App Store Manager (admin)
  const SRC_ICON = {installer: 'install', appstore: 'box', docker: 'container', market: 'store'};

  function overrideModal(src, it, C, done) {
    const cats = [...C.categories[src].builtin, ...C.categories[src].custom.map((c) => c.name)];
    modal({title: `${it.orig_name} - catalog settings`, wide: true, okText: 'Save', body: `
      <div class="row2"><label class="chk"><input type="checkbox" name="enabled" ${it.enabled ? 'checked' : ''}> Visible to customers</label><label class="chk"><input type="checkbox" name="featured" ${it.featured ? 'checked' : ''}> Featured (pinned first)</label></div>
      <div class="row2"><label>Display name<input name="name" maxlength="80" value="${esc(it.o_name)}" placeholder="${esc(it.orig_name)}"></label><label>Sort order (lower first)<input name="sort" type="number" min="-1000" max="1000" value="${esc(it.sort)}"></label></div>
      <label>Description<input name="desc" maxlength="300" value="${esc(it.o_desc)}" placeholder="${esc(it.orig_desc)}"></label>
      <div class="row2"><label>Category<select name="cat"><option value="">Default (${esc(it.orig_cat)})</option>${cats.map((c) => `<option ${c === it.o_cat ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select></label>
      <label>Icon<select name="icon"><option value="">Default</option>${C.icons.map((i) => `<option ${i === it.o_icon ? 'selected' : ''}>${esc(i)}</option>`).join('')}</select></label></div>
      <div class="row2"><label>Icon colour<input type="color" name="color" value="${esc(COLOR_OK.test(it.o_color) ? it.o_color : '#f2efe9')}"></label><label class="chk"><input type="checkbox" name="color_on" ${it.o_color ? 'checked' : ''}> Use custom colour</label></div>
      <h4 class="mk-h">Hosting plans that may install it</h4><p class="muted mk-note">Leave all unticked to allow every plan.${src === 'appstore' || src === 'docker' ? ' (This catalog is admin-only; plans are informational.)' : ''}</p>
      <div class="mk-plans">${C.plans.map((p) => `<label class="chk"><input type="checkbox" data-plan="${p.id}" ${it.plans.includes(p.id) ? 'checked' : ''}> ${esc(p.name)}</label>`).join('')}</div>`,
    onOk: async (r) => {
      const f = formData(r);
      const body = {source: src, key: it.key, enabled: f.enabled, featured: f.featured, name: f.name, desc: f.desc, cat: f.cat, icon: f.icon,
        color: f.color_on ? f.color : '', sort: f.sort || 0, plans: $$('[data-plan]', r).filter((x) => x.checked).map((x) => +x.dataset.plan)};
      const j = await POST('/api/market/admin/override', body); toast(j.msg); done();
    }});
  }

  const ovBody = (src, it, patch) => ({source: src, key: it.key, enabled: it.enabled, featured: it.featured, name: it.o_name, desc: it.o_desc, cat: it.o_cat,
    icon: it.o_icon, color: it.o_color, sort: it.sort, plans: it.plans, ...patch});

  function reviewModal(item, done) {
    const mf = item.manifest;
    const m = modal({title: `Review ${mf.name} ${mf.version}`, wide: true, cancelText: 'Close', body: `
      <div class="mk-hero"><div class="mk-ic"${icStyle(mf.color)}>${(() => { const i = mf.media.find((x) => x.kind === 'icon'); return i ? `<img class="mk-img" src="${esc(i.url)}" alt="">` : ic(mf.icon); })()}</div>
        <div class="mk-hero-t"><b>${esc(mf.name)}</b><div class="mk-sub"><span class="muted">${esc(item.slug)} by <b>${esc(item.publisher)}</b></span> <span class="tag blue">v${esc(mf.version)}</span>${item.live_version ? ` <span class="muted">(live: v${esc(item.live_version)})</span>` : ' <span class="tag violet">new app</span>'}</div>
        <div class="mk-sub muted">Submitted ${fmtTime(mf.submitted)} &middot; ${esc(mf.category)} &middot; ${esc(mf.license || 'no license')}</div></div></div>
      <div class="hero-note">${ic('shield')}<div>Installs of customer apps run as the installing account (never root). Docker apps can only be installed by you and run with root-level access - check the compose file.</div></div>
      <p class="mk-lead">${esc(mf.summary)}</p>${mf.homepage ? `<p class="mk-small"><a href="${esc(mf.homepage)}" target="_blank" rel="noopener nofollow">${esc(mf.homepage)}</a></p>` : ''}
      ${mf.media.filter((x) => x.kind === 'shot').length ? `<div class="mk-shots">${mf.media.filter((x) => x.kind === 'shot').map((x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener"><img src="${esc(x.url)}" alt=""></a>`).join('')}</div>` : ''}
      <details class="mk-det"><summary>Description</summary>${mdLite(mf.description)}</details>${mf.changelog ? `<details class="mk-det" open><summary>Changelog</summary><pre class="log mk-pre">${esc(mf.changelog)}</pre></details>` : ''}
      <h4 class="mk-h">Source manifest</h4>${manifestHtml(mf)}
      <label class="mk-mt">Rejection reason (shown to the publisher)<textarea id="mk-rj" rows="3" maxlength="1000"></textarea></label>
      <div class="mk-actions"><button class="btn danger" id="mk-rej">Reject</button><button class="btn primary" id="mk-app">${ic('check')}Approve and publish</button></div>`});
    $('#mk-app', m.root).onclick = async () => { if (!await confirmBox(`Approve <b>${esc(mf.name)} ${esc(mf.version)}</b> and publish it to every customer allowed to see it?`, 'Approve')) return; const j = await POST(`/api/market/review/${mf.id}/approve`); toast(j.msg); m.close(); done(); };
    $('#mk-rej', m.root).onclick = async () => { const reason = $('#mk-rj', m.root).value.trim(); if (!reason) { toast('Enter a reason for the publisher', true); return; } const j = await POST(`/api/market/review/${mf.id}/reject`, {reason}); toast(j.msg); m.close(); done(); };
  }

  function softwareModal(s, S, done) {
    s = s || {};
    modal({title: s.id ? `Edit ${s.name}` : 'Add custom server software', wide: true, okText: 'Save', body: `
      <div class="hero-note mk-warn">${ic('alert')}<div><b>These scripts run as root on this server</b> when you click Install / Uninstall in the App Store. Only paste commands you trust. Customers never see or run them.</div></div>
      <div class="row2"><label>Name<input name="name" maxlength="60" value="${esc(s.name || '')}"></label><label>Key<input name="slug" maxlength="40" value="${esc(s.slug || '')}" placeholder="my-tool"></label></div>
      <label>Description<input name="desc" maxlength="300" value="${esc(s.descr || '')}"></label>
      <div class="row2"><label>Category<select name="cat">${S.appstore_categories.map((c) => `<option ${c === (s.category || 'Tools') ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select></label>
      <label>Installed when this path exists<input name="detect" maxlength="250" value="${esc(s.detect || '')}" placeholder="/usr/bin/mytool"></label></div>
      <label>Install script (bash, runs as root)<textarea name="install" class="code mk-code" rows="8" spellcheck="false" placeholder="apt-get install -y mytool">${esc(s.install || '')}</textarea></label>
      <label>Uninstall script (optional, runs as root)<textarea name="uninstall" class="code mk-code" rows="4" spellcheck="false">${esc(s.uninstall || '')}</textarea></label>
      <label class="chk"><input type="checkbox" name="confirm_root"> I understand these commands run as root</label>`,
    onOk: async (r) => { const j = await POST('/api/market/admin/software', {id: s.id || 0, ...formData(r)}); toast(j.msg); done(); }});
  }

  function dockerModal(t, S, done) {
    t = t || {ports: [{key: 'web', label: 'Web UI', default: 8080}]};
    const prow = (p = {}) => `<div class="mk-env mk-port"><input data-k="key" placeholder="web" value="${esc(p.key || '')}"><input data-k="label" placeholder="Label" value="${esc(p.label || '')}"><input data-k="default" type="number" min="1024" max="65535" placeholder="8080" value="${esc(p.default || '')}"><button type="button" class="link red" data-pdel>Remove</button></div>`;
    const m = modal({title: t.id ? `Edit ${t.name}` : 'Add Docker template', wide: true, okText: 'Save', body: `
      <div class="row2"><label>Name<input name="name" maxlength="60" value="${esc(t.name || '')}"></label><label>Key<input name="slug" maxlength="40" value="${esc(t.slug || '')}" placeholder="my-app"></label></div>
      <div class="row2"><label>Description<input name="desc" maxlength="300" value="${esc(t.descr || '')}"></label><label>Icon<select name="icon">${S.icons.map((i) => `<option ${i === (t.icon || 'box') ? 'selected' : ''}>${esc(i)}</option>`).join('')}</select></label></div>
      <label>Note shown before install (optional)<input name="note" maxlength="300" value="${esc(t.note || '')}"></label>
      <h4 class="mk-h">Ports (one must have the key <code>web</code>) - used as {{P_key}} in the file</h4><div id="mk-ports">${(t.ports || []).map(prow).join('')}</div><button type="button" class="btn sm" id="mk-padd">${ic('plus')}Add port</button>
      <label class="mk-mt">docker-compose.yml (placeholders: {{BIND}} {{P_web}} {{S1}}..{{S4}} {{DOMAIN}} {{URL}} {{DIR}})<textarea name="yml" class="code mk-code" rows="14" spellcheck="false">${esc(t.yml || 'services:\n  app:\n    image: nginx:alpine\n    restart: unless-stopped\n    ports:\n      - "{{BIND}}{{P_web}}:80"\n')}</textarea></label>`,
    onOk: async (r) => {
      const f = formData(r);
      const ports = $$('.mk-port', r).map((row) => { const o = {}; $$('[data-k]', row).forEach((i) => { o[i.dataset.k] = i.value; }); return o; }).filter((p) => p.key);
      const j = await POST('/api/market/admin/docker', {id: t.id || 0, name: f.name, slug: f.slug, desc: f.desc, icon: f.icon, note: f.note, yml: f.yml, ports});
      toast(j.msg); if (j.data.warnings?.length) toast('Check: ' + j.data.warnings.join('; '), true); done();
    }});
    m.root.addEventListener('click', (e) => { if (e.target.id === 'mk-padd') $('#mk-ports', m.root).insertAdjacentHTML('beforeend', prow()); if (e.target.dataset.pdel !== undefined) e.target.closest('.mk-port').remove(); });
  }

  EC.page({key: 'appmanager', crumb: 'App Store Manager', heading: 'App Store <em>manager.</em>', icon: 'store', section: 'Software', admin: true,
    sub: 'Curate every catalog: hide or feature apps, rename them, limit them to plans, review marketplace submissions and add your own software.',
    view: async (el) => {
      el.innerHTML = `<div class="tabs" id="am-tabs"><button data-tab="cat" class="on">Catalog</button><button data-tab="rev">Review queue <span class="mk-badge" id="am-qn"></span></button><button data-tab="cats">Categories</button><button data-tab="sw">Custom software</button></div><div id="am-body"></div>`;
      const body = $('#am-body', el);
      let tab = 'cat', src = 'installer', q = '', filt = 'all', C = null, R = null, S = null;
      GET('/api/market/review').then((r) => { const n = r.queue.length; $('#am-qn', el).textContent = n ? n : ''; }).catch(() => {});

      const renderCat = () => {
        const all = C.sources[src];
        const list = all.filter((it) => (filt === 'all' || (filt === 'hidden' && !it.enabled) || (filt === 'featured' && it.featured) || (filt === 'custom' && it.overridden) || (filt === 'plans' && it.plans.length)) &&
          (it.name + ' ' + it.key + ' ' + it.orig_name + ' ' + (it.o_name || '') + ' ' + it.cat).toLowerCase().includes(q));
        const planName = (id) => (C.plans.find((p) => p.id === id) || {}).name || '#' + id;
        $('#am-list', body).innerHTML = list.length ? `<table><tr><th>Item</th><th>Category</th><th>Status</th><th class="num">Order</th><th>Actions</th></tr>${list.map((it) => `<tr class="${it.enabled ? '' : 'mk-dim'}">
          <td><div class="name-cell"><span class="ni"${icStyle(it.o_color || it.color)}>${it.o_icon ? ic(it.o_icon) : it.logo && src !== 'market' ? logo(it.logo) : ic(it.icon || SRC_ICON[src])}</span><div><b>${esc(it.o_name || it.orig_name)}</b>${it.o_name ? `<br><small class="muted">was: ${esc(it.orig_name)}</small>` : ''}<br><small class="muted"><code>${esc(it.key)}</code>${it.publisher ? ' &middot; by ' + esc(it.publisher) : ''}</small></div></div></td>
          <td>${esc(it.o_cat || it.orig_cat)}</td>
          <td>${it.enabled ? '<span class="tag ok">Visible</span>' : `<span class="tag warn">${ic('eye')}Hidden</span>`} ${it.featured ? `<span class="tag ok">${ic('star')}Featured</span>` : ''} ${it.plans.length ? `<span class="tag violet">${it.plans.map(planName).map(esc).join(', ')}</span>` : ''} ${it.custom ? '<span class="tag blue">Custom</span>' : ''}${it.unpublished ? ' <span class="tag bad">unpublished</span>' : ''}</td>
          <td class="num">${esc(it.sort)}</td>
          <td class="acts"><button class="link" data-tog="${esc(it.key)}">${it.enabled ? 'Hide' : 'Show'}</button><button class="link" data-feat="${esc(it.key)}">${it.featured ? 'Unfeature' : 'Feature'}</button><button class="link" data-ov="${esc(it.key)}">Edit</button>${it.overridden ? `<button class="link red" data-reset="${esc(it.key)}">Reset</button>` : ''}</td></tr>`).join('')}</table>` : empty('search', 'Nothing matches');
        $('#am-src', body).innerHTML = Object.keys(C.sources).map((s) => `<button class="${s === src ? 'on' : ''}" data-src="${s}">${esc(C.labels[s])} <small>${C.sources[s].length}</small></button>`).join('');
      };
      const showCat = async () => {
        body.innerHTML = `<div class="toolbar"><div class="pills" id="am-src"></div><span class="sp"></span>
          <select id="am-f" style="max-width:160px"><option value="all">All items</option><option value="hidden">Hidden</option><option value="featured">Featured</option><option value="plans">Plan-limited</option><option value="custom">Customized</option></select>
          <input id="am-q" placeholder="Search..." style="max-width:200px" value="${esc(q)}"></div>
          <p class="muted mk-note" style="margin-top:-6px">Hidden items disappear for customers (they cannot install them either); you still see them with a Hidden tag. Server software and Docker templates are admin-only catalogs.</p>
          <div class="card tbl-wrap" id="am-list"></div>`;
        $('#am-f', body).value = filt;
        C = await GET('/api/market/admin/catalog');
        $('#am-q', body).oninput = (e) => { q = e.target.value.toLowerCase(); renderCat(); };
        $('#am-f', body).onchange = (e) => { filt = e.target.value; renderCat(); };
        renderCat();
      };

      const showRev = async () => {
        R = await GET('/api/market/review');
        if (tab !== 'rev') return;
        $('#am-qn', el).textContent = R.queue.length || '';
        body.innerHTML = `<div class="card mk-pubcard"><b>Who can publish applications</b><p class="muted mk-note">Customers on these plans see the "My apps" tab in the Marketplace and can submit apps for review.</p>
          <div class="mk-plans">${R.plans.map((p) => `<label class="chk"><input type="checkbox" data-pp="${p.id}" ${p.allow_publish ? 'checked' : ''}> ${esc(p.name)}</label>`).join('')}</div></div>
          <h4 class="mk-h">Waiting for review (${R.queue.length})</h4>
          ${R.queue.length ? `<div class="apps">${R.queue.map((it, k) => { const mf = it.manifest; return `<div class="app"><div class="meta"><div class="ic"${icStyle(mf.color)}>${(() => { const i = mf.media.find((x) => x.kind === 'icon'); return i ? `<img class="mk-img" src="${esc(i.url)}" alt="">` : ic(mf.icon); })()}</div><div><b>${esc(mf.name)} <span class="muted">v${esc(mf.version)}</span></b><small>by ${esc(it.publisher)}</small></div></div>
            <p>${esc(mf.summary)}</p><div class="mk-tags">${rtTag(mf)}${it.live_version ? `<span class="tag">update from v${esc(it.live_version)}</span>` : '<span class="tag violet">new app</span>'}${mf.warnings.length ? `<span class="tag bad">${ic('alert')}${mf.warnings.length} warning(s)</span>` : ''}${mf.post_cmds.length ? `<span class="tag">${mf.post_cmds.length} command(s)</span>` : ''}</div>
            <div class="ft"><span class="muted mk-small">${fmtTime(mf.submitted)}</span><button class="btn sm primary" data-rv="${k}">Review</button></div></div>`; }).join('')}</div>` : empty('check', 'Nothing to review')}
          ${R.recent.length ? `<h4 class="mk-h">Recent decisions</h4><div class="card tbl-wrap"><table><tr><th>App</th><th>Version</th><th>Decision</th><th>By</th><th>When</th></tr>${R.recent.map((x) => `<tr><td><b>${esc(x.name)}</b><br><small class="muted">${esc(x.slug)}</small></td><td>v${esc(x.version)}</td><td>${statusTag(x.status)}${x.reject_reason ? `<br><small class="muted">${esc(x.reject_reason)}</small>` : ''}</td><td>${esc(x.reviewer)}</td><td class="num">${fmtTime(x.reviewed)}</td></tr>`).join('')}</table></div>` : ''}`;
      };

      const showCats = async () => {
        C = C || await GET('/api/market/admin/catalog');
        if (tab !== 'cats') return;
        body.innerHTML = `<div class="card"><b>Add a category</b><div class="mk-addcat"><select id="ac-src">${Object.keys(C.labels).map((s) => `<option value="${s}">${esc(C.labels[s])}</option>`).join('')}</select><input id="ac-name" maxlength="40" placeholder="Category name"><input id="ac-sort" type="number" placeholder="Order" style="max-width:100px"><button class="btn primary" id="ac-add">${ic('plus')}Add</button></div>
          <p class="muted mk-note">Custom categories can be assigned to any item in the Catalog tab (Edit) and, for the Marketplace, are offered to publishers.</p></div>
          <div class="grid g2 mk-mt">${Object.keys(C.labels).map((s) => `<div class="card"><b>${ic(SRC_ICON[s])} ${esc(C.labels[s])}</b><div class="mk-catlist">${C.categories[s].builtin.map((c) => `<span class="tag">${esc(c)}</span>`).join('')}
            ${C.categories[s].custom.map((c) => `<span class="tag blue">${esc(c.name)}<button class="mk-x" data-cdel="${c.id}" title="Remove" aria-label="Remove">&times;</button></span>`).join('')}</div></div>`).join('')}</div>`;
        $('#ac-add', body).onclick = async () => { const j = await POST('/api/market/admin/categories', {source: $('#ac-src', body).value, name: $('#ac-name', body).value, sort: $('#ac-sort', body).value}); toast(j.msg); C = null; showCats(); };
      };

      const showSw = async () => {
        S = await GET('/api/market/admin/software');
        if (tab !== 'sw') return;
        body.innerHTML = `<div class="toolbar"><b>Server software (App Store)</b><span class="sp"></span><button class="btn primary" id="sw-add">${ic('plus')}Add software</button></div>
          <div class="hero-note mk-warn">${ic('alert')}<div>Custom software install / uninstall scripts run <b>as root</b> from the App Store. They are admin-only and never visible to customers.</div></div>
          <div class="card tbl-wrap">${S.software.length ? `<table><tr><th>Software</th><th>Category</th><th>Detect path</th><th>Updated</th><th>Actions</th></tr>${S.software.map((s) => `<tr><td><div class="name-cell"><span class="ni">${ic('box')}</span><div><b>${esc(s.name)}</b><br><small class="muted"><code>custom-${esc(s.slug)}</code></small></div></div></td><td>${esc(s.category)}</td><td><code>${esc(s.detect)}</code></td><td class="num">${fmtDate(s.updated)}</td>
            <td class="acts"><button class="link" data-swe="${s.id}">Edit</button><button class="link red" data-swd="${s.id}">Delete</button></td></tr>`).join('')}</table>` : empty('box', 'No custom software yet')}</div>
          <div class="toolbar mk-mt"><b>Docker templates</b><span class="sp"></span><button class="btn primary" id="dk-add">${ic('plus')}Add template</button></div>
          <div class="card tbl-wrap">${S.docker.length ? `<table><tr><th>Template</th><th>Ports</th><th>Updated</th><th>Actions</th></tr>${S.docker.map((t) => `<tr><td><div class="name-cell"><span class="ni">${ic(t.icon || 'box')}</span><div><b>${esc(t.name)}</b><br><small class="muted"><code>custom-${esc(t.slug)}</code></small></div></div></td><td>${t.ports.map((p) => `<span class="tag">${esc(p.key)} ${esc(p.default)}</span>`).join(' ')}</td><td class="num">${fmtDate(t.updated)}</td>
            <td class="acts"><button class="link" data-dke="${t.id}">Edit</button><button class="link red" data-dkd="${t.id}">Delete</button></td></tr>`).join('')}</table>` : empty('container', 'No custom Docker templates yet')}</div>`;
      };

      const show = () => { $$('#am-tabs button', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === tab)); return {cat: showCat, rev: showRev, cats: showCats, sw: showSw}[tab](); };

      el.onclick = async (e) => {
        const b = e.target.closest('[data-tab],[data-src],[data-tog],[data-feat],[data-ov],[data-reset],[data-rv],[data-cdel],#sw-add,#dk-add,[data-swe],[data-swd],[data-dke],[data-dkd]'); if (!b) return;
        const d = b.dataset;
        if (d.tab) { tab = d.tab; show(); return; }
        if (d.src) { src = d.src; renderCat(); return; }
        const it = C && (d.tog || d.feat || d.ov || d.reset) ? C.sources[src].find((x) => x.key === (d.tog || d.feat || d.ov || d.reset)) : null;
        if (d.tog && it) { const j = await POST('/api/market/admin/override', ovBody(src, it, {enabled: !it.enabled})); toast(j.msg); return showCat(); }
        if (d.feat && it) { const j = await POST('/api/market/admin/override', ovBody(src, it, {featured: !it.featured})); toast(j.msg); return showCat(); }
        if (d.ov && it) return overrideModal(src, it, C, showCat);
        if (d.reset && it && await confirmBox(`Reset <b>${esc(it.orig_name)}</b> to its default name, category, visibility and plans?`, 'Reset')) { const j = await POST('/api/market/admin/override/reset', {source: src, key: it.key}); toast(j.msg); return showCat(); }
        if (d.rv !== undefined) return reviewModal(R.queue[+d.rv], showRev);
        if (d.cdel && await confirmBox('Remove this category? Items using it fall back to their default category.', 'Delete')) { const j = await POST(`/api/market/admin/categories/${d.cdel}/delete`); toast(j.msg); C = null; return showCats(); }
        if (b.id === 'sw-add') return softwareModal(null, S, showSw);
        if (b.id === 'dk-add') return dockerModal(null, S, showSw);
        if (d.swe) return softwareModal(S.software.find((x) => x.id == d.swe), S, showSw);
        if (d.dke) return dockerModal(S.docker.find((x) => x.id == d.dke), S, showSw);
        if (d.swd && await confirmBox('Remove this software from the App Store? Installed files are left in place.', 'Delete')) { const j = await POST(`/api/market/admin/software/${d.swd}/delete`); toast(j.msg); return showSw(); }
        if (d.dkd && await confirmBox('Remove this Docker template? Running projects are left in place.', 'Delete')) { const j = await POST(`/api/market/admin/docker/${d.dkd}/delete`); toast(j.msg); return showSw(); }
      };
      el.onchange = async (e) => {
        const p = e.target.closest('[data-pp]'); if (!p) return;
        try { const j = await POST(`/api/market/review/plans/${p.dataset.pp}`, {allow: p.checked}); toast(j.msg); } catch (x) { p.checked = !p.checked; }
      };
      show();
    }});
})();
