/* One-click web app installer (Softaculous style) with automatic setup and a Setup & settings screen per install */
(() => {
  EC.icon('install', '<path d="M12 3v11"/><path d="m7 9 5 5 5-5"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>');

  const appIcon = (a, size) => a.logo ? logo(a.logo, size) : ic(a.icon || 'box');
  const statusTag = (i) => i.status === 'installed' && !i.setup_done && i.setup_mode !== 'auto'
    ? '<span class="tag warn">Finish setup</span>'
    : `<span class="tag ${i.status === 'installed' ? 'ok' : i.status === 'failed' ? 'bad' : 'warn'}">${esc(i.status)}</span>`;
  const MODE = {auto: ['ok', 'check', 'Automatic setup', 'The panel creates the database, site name and admin account for you.'],
    browser: ['blue', 'list', 'Guided setup', 'Finish a short setup in the browser - the panel shows every value to type.'],
    manual: ['warn', 'info', 'Manual', 'Not installable automatically - see the guide.']};
  const modeTag = (m) => { const [c, i, l, t] = MODE[m] || MODE.browser; return `<span class="tag ${c}" title="${esc(t)}">${ic(i)}${l}</span>`; };
  // admin password that satisfies every app's rules: upper, lower, digit and a symbol, 16 chars
  const strongPw = () => {
    const sets = ['ABCDEFGHJKLMNPQRSTUVWXYZ', 'abcdefghijkmnpqrstuvwxyz', '23456789', '!#%*_-.'];
    const all = sets.join(''), rnd = (n) => crypto.getRandomValues(new Uint32Array(1))[0] % n;
    const out = sets.map((s) => s[rnd(s.length)]);
    while (out.length < 16) out.push(all[rnd(all.length)]);
    for (let i = out.length - 1; i > 0; i--) { const j = rnd(i + 1); [out[i], out[j]] = [out[j], out[i]]; }
    return out.join('');
  };
  const secret = (v) => v ? `<span class="ins-secret"><code data-v="${esc(v)}">••••••••••</code><button type="button" class="link" data-show>Show</button><button type="button" class="link" data-cp="${esc(v)}">Copy</button></span>` : '<span class="muted">not saved</span>';
  const copyable = (v) => v ? `<span class="ins-secret"><code>${esc(v)}</code><button type="button" class="link" data-cp="${esc(v)}">Copy</button></span>` : '<span class="muted">-</span>';
  const bindSecrets = (root) => root.addEventListener('click', (e) => {
    const s = e.target.closest('[data-show]');
    if (s) { const c = s.previousElementSibling; const shown = c.textContent === c.dataset.v; c.textContent = shown ? '••••••••••' : c.dataset.v; s.textContent = shown ? 'Show' : 'Hide'; }
    const c = e.target.closest('[data-cp]'); if (c) copy(c.dataset.cp);
  });

  async function installModal(app, done) {
    if (app.method === 'manual') {
      modal({title: `Install ${app.name}`, cancelText: 'Close', body: `<div class="hero-note">${ic('info')}<div>${esc(app.notes)}</div></div>
        ${isAdmin() && app.id === 'ghost' ? `<div class="toolbar" style="margin-top:12px"><button class="btn primary" id="go-docker">${ic('box')}Open Docker templates</button></div>` : ''}`});
      const g = $('#go-docker'); if (g) g.onclick = () => { $$('.modal-bg').forEach((m) => m.remove()); location.hash = 'docker'; };
      return;
    }
    if (app.missing.length) {
      modal({title: `Install ${app.name}`, cancelText: 'Close', body: `<div class="hero-note">${ic('alert')}<div><b>Missing on the server:</b> ${esc(app.missing.join(', '))}<br>${esc(app.missing_hint)}</div></div>`});
      return;
    }
    const sites = (await GET('/api/sites/')).filter((s) => s.type !== 'proxy');
    if (!sites.length) {
      const m = modal({title: `Install ${app.name}`, cancelText: 'Close', body: `${empty('globe', 'You need a website first.')}<div style="text-align:center"><button class="btn primary" id="ins-new">${ic('plus')}Create a new website</button></div>`});
      $('#ins-new', m.root).onclick = () => { m.close(); addSite(() => installModal(app, done)); };
      return;
    }
    let me = {}; try { me = (await GET('/api/accounts/me')).user || {}; } catch (e) { /* optional */ }
    const F = new Set(app.fields || []);
    const pw = strongPw();
    const opt = (s) => `<option value="${s.id}">${esc(s.domain)}${s.type === 'php' ? ` (PHP ${esc(s.php)})` : ' (static)'}${isAdmin() && s.owner ? ' - ' + esc(s.owner) : ''}</option>`;
    const m = modal({title: `Install ${app.name}`, okText: 'Install', wide: true, body: `
      <div class="name-cell" style="margin-bottom:14px"><span class="ni">${appIcon(app)}</span><div><b>${esc(app.name)}</b> <span class="tag blue">${esc(app.version)}</span> ${modeTag(app.setup_mode)}
        ${app.heavy ? `<span class="tag warn">${esc(app.heavy)}</span>` : ''}<br><small class="muted">${esc(app.desc)}</small></div></div>
      <div class="ins-sec"><b>1. Where</b></div>
      <div class="row2"><label>Website<select name="site_id">${sites.map(opt).join('')}</select></label>
        <label>Subfolder (optional)<input name="subdir" placeholder="leave empty for the site root, e.g. blog"></label></div>
      <div class="hero-note" id="ins-info">${ic('info')}<div id="ins-path"></div></div>
      <p class="muted" style="margin:-4px 0 14px;font-size:12.5px">No suitable website? <a href="#" id="ins-new">Create a new website first</a>.</p>
      ${F.size ? `<div class="ins-sec"><b>2. ${app.setup_mode === 'auto' ? 'Your site settings' : 'Settings you will use in the setup'}</b>
        <small class="muted">${app.setup_mode === 'auto' ? 'The panel sets these up for you - no setup wizard needed.' : 'Shown again later in Setup & settings, ready to copy.'}</small></div>` : ''}
      ${F.has('title') ? `<label>Site name<input name="title" value="${esc(app.id === 'static-starter' ? 'My new site' : 'My ' + app.name.split(' (')[0] + ' site')}" maxlength="80"></label>` : ''}
      ${F.has('admin_user') || F.has('admin_email') ? `<div class="row2">
        ${F.has('admin_user') ? `<label>Admin username<input name="admin_user" value="admin${genPw().slice(0, 4).toLowerCase().replace(/[^a-z0-9]/g, 'x')}" autocomplete="off"></label>` : ''}
        ${F.has('admin_email') ? `<label>Admin email<input name="admin_email" type="email" value="${esc(me.email || '')}" placeholder="you@example.com"></label>` : ''}</div>` : ''}
      ${F.has('admin_password') ? `<label>Admin password<span class="ins-pw"><input name="admin_password" value="${esc(pw)}" autocomplete="new-password" spellcheck="false">
        <button type="button" class="btn sm" id="ins-gen" title="Generate a new strong password">${ic('refresh')}</button><button type="button" class="btn sm" id="ins-cp">Copy</button></span></label>
        <p class="muted" style="margin:-6px 0 14px;font-size:12.5px">At least ${app.min_pw || 8} characters with upper and lower case letters and a number${app.symbol ? ' and a symbol' : ''}. Saved in Setup &amp; settings so you can find it later.</p>` : ''}
      <div class="ins-sec"><b>${F.size ? '3' : '2'}. Options</b></div>
      ${app.db ? `<label class="chk"><input type="checkbox" name="create_db" checked ${app.setup_mode === 'auto' ? 'disabled' : ''}> Create a MySQL database automatically</label>` : ''}
      <label class="chk"><input type="checkbox" name="overwrite"> Overwrite existing files in the target folder</label>`,
    onOk: async (r) => {
      const f = formData(r);
      if (app.db && $('[name=create_db]', r).disabled) f.create_db = true;
      const j = await POST('/api/installer/install', {app: app.id, ...f});
      const d = j.data;
      watchTask(d.task, `Install ${app.name}`, async (t) => { done && done(); if (t.status === 'success') settingsModal(d.id, done); });
    }});
    const sel = $('[name=site_id]', m.root), sub = $('[name=subdir]', m.root);
    const info = () => {
      const s = sites.find((x) => x.id == sel.value), p = sub.value.trim().replace(/^\/+|\/+$/g, '');
      const bad = p && (!/^[A-Za-z0-9._\-/]+$/.test(p) || p.split('/').some((x) => x === '..' || x === '.' || !x));
      const phpOk = !app.min_php || (s.type === 'php' && +s.php >= +app.min_php);
      $('#ins-path', m.root).innerHTML = bad ? '<b>Invalid subfolder</b> - letters, numbers, . _ - and / only, no ..'
        : `Installs to <b>${esc(s.domain)}/${esc(p)}</b> &middot; ${s.type === 'php' ? 'PHP ' + esc(s.php) : 'static site'}${app.min_php ? ` &middot; needs PHP ${esc(app.min_php)}+ ${phpOk ? '' : '<span class="tag bad">PHP too old - change it in Websites &gt; Manage &gt; Runtime</span>'}` : ''}${app.run_dir ? (p ? ` &middot; public folder <code>${esc(app.run_dir)}/</code> (in a subfolder you open it at /${esc(p)}/${esc(app.run_dir)}/)` : ` &middot; the website will serve <code>${esc(app.run_dir)}/</code> automatically`) : ''}`;
    };
    sel.onchange = info; sub.oninput = info; info();
    $('#ins-new', m.root).onclick = (e) => { e.preventDefault(); m.close(); addSite(() => installModal(app, done)); };
    const g = $('#ins-gen', m.root); if (g) g.onclick = () => { $('[name=admin_password]', m.root).value = strongPw(); };
    const c = $('#ins-cp', m.root); if (c) c.onclick = () => copy($('[name=admin_password]', m.root).value);
  }

  // ---------------------------------------------------------------- Setup & settings
  async function settingsModal(iid, refresh) {
    const i = await GET(`/api/installer/${iid}`);
    const needs = !i.setup_done && i.setup_mode !== 'auto' || (i.steps && i.steps.length && !i.setup_done);
    const fm = () => { sessionStorage.setItem('fm_path', i.file_path); $$('.modal-bg').forEach((x) => x.remove()); location.hash = 'files'; };
    const m = modal({title: `${i.name} - setup & settings`, wide: true, cancelText: 'Close', body: `
      <div class="ins-head">${needs ? `<div class="hero-note warn">${ic('alert')}<div><b>One more step:</b> finish the setup in your browser. Follow the steps below - every value you need is on this page.</div></div>`
        : `<div class="hero-note ok">${ic('check')}<div><b>${esc(i.name)} is ready.</b> ${i.admin_url ? 'Sign in to the admin area with the details below.' : 'Open your site to start.'}</div></div>`}</div>
      <div class="toolbar ins-acts"><a class="btn primary" href="${esc(i.url)}" target="_blank" rel="noopener">${ic('globe')}Open site</a>
        ${i.admin_url ? `<a class="btn" href="${esc(i.admin_url)}" target="_blank" rel="noopener">${ic('lock')}Open admin</a>` : ''}
        ${i.setup_url && needs ? `<a class="btn" href="${esc(i.setup_url)}" target="_blank" rel="noopener">${ic('play')}Open setup page</a>` : ''}
        <button class="btn" data-fm>${ic('folder')}Files</button><button class="btn" data-claude>${ic('spark')}Ask Claude</button>
        ${i.task_id ? `<button class="btn" data-log>${ic('list')}Install log</button>` : ''}</div>
      ${needs && i.steps.length ? `<div class="ins-card"><b>${ic('list')}Finish the setup</b><ol class="ins-steps">${i.steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ol>
        ${i.magento_cmd ? `<p class="muted" style="margin:8px 0 4px">Or run this on the server once OpenSearch is running:</p><pre class="log">${esc(i.magento_cmd)}</pre>` : ''}
        <button class="btn sm primary" data-done>${ic('check')}I finished the setup${i.secure ? ' - remove installer files' : ''}</button></div>` : ''}
      <div class="grid g2 ins-grid">
        <div class="ins-card"><b>${ic('user')}Admin login</b><div class="kv">
          <span>Admin page</span><span>${i.admin_url ? `<a href="${esc(i.admin_url)}" target="_blank" rel="noopener">${esc(i.admin_url)}</a>` : '<span class="muted">-</span>'}</span>
          <span>Username</span><span>${copyable(i.admin_user)}</span>
          ${i.admin_email ? `<span>Email</span><span>${copyable(i.admin_email)}</span>` : ''}
          <span>Password</span><span>${secret(i.admin_pass)}</span></div></div>
        <div class="ins-card"><b>${ic('db')}Database</b>${i.db_name ? `<div class="kv">
          <span>Database name</span><span>${copyable(i.db_name)}</span><span>Username</span><span>${copyable(i.db_user)}</span>
          <span>Password</span><span>${secret(i.db_pass)}</span><span>Host</span><span>${copyable('localhost')}</span><span>Port</span><span>3306</span></div>
          <div class="toolbar" style="margin-top:8px"><a class="btn sm" href="#databases" data-close>${ic('db')}Manage databases</a></div>` : '<p class="muted" style="margin:6px 0 0">This app does not use a database.</p>'}</div>
        <div class="ins-card"><b>${ic('globe')}Website</b><div class="kv">
          <span>Address</span><span><a href="${esc(i.url)}" target="_blank" rel="noopener">${esc(i.url)}</a></span>
          <span>Folder</span><span><code>${esc(i.path)}</code></span>
          ${i.run_dir ? `<span>Public folder</span><span><code>${esc(i.run_dir)}/</code></span>` : ''}
          <span>PHP</span><span>${esc(i.php || '-')}</span><span>Version</span><span>${esc(i.version || '-')}</span>
          <span>Installed</span><span>${fmtTime(i.created)}</span></div>
          <div class="toolbar" style="margin-top:8px"><a class="btn sm" href="#sites" data-close>${ic('gear')}Website settings (SSL, PHP, URL rules)</a></div></div>
        <div class="ins-card"><b>${ic('shield')}Good to know</b><ul class="ins-tips">
          ${i.notes || i.app_notes ? `<li>${esc(i.notes || i.app_notes)}</li>` : ''}
          <li>Turn on free SSL in Websites &gt; Manage &gt; SSL, then use the https:// address.</li>
          <li>Back up regularly in Account Backups, especially before updating the app.</li>
          <li>Keep the app and its plugins updated from its own admin page.</li></ul>
          ${i.admin_pass || i.db_pass ? `<button class="btn sm" data-forget>${ic('trash')}Remove saved passwords from the panel</button>` : ''}</div>
      </div>`});
    bindSecrets(m.root);
    m.root.addEventListener('click', async (e) => {
      if (e.target.closest('[data-close]')) m.close();
      if (e.target.closest('[data-fm]')) fm();
      if (e.target.closest('[data-log]')) watchTask(i.task_id, 'Install log');
      if (e.target.closest('[data-claude]')) {
        sessionStorage.setItem('cc-project', `site:${i.site_id}`);
        sessionStorage.setItem('cc-prefill', `This website runs ${i.name}${i.subdir ? ' in the /' + i.subdir + ' folder' : ''}. Explain how it is set up and check that it is configured securely.`);
        $$('.modal-bg').forEach((x) => x.remove()); location.hash = 'claude';
      }
      if (e.target.closest('[data-done]')) {
        const j = await POST(`/api/installer/${iid}/setup-done`); toast(j.msg); m.close(); refresh && refresh(); settingsModal(iid, refresh);
      }
      if (e.target.closest('[data-forget]') && await confirmBox('Remove the saved admin and database passwords from the panel? Make sure you have stored them somewhere safe.', 'Remove')) {
        const j = await POST(`/api/installer/${iid}/forget`); toast(j.msg); m.close(); settingsModal(iid, refresh);
      }
    });
  }

  window.ecInstallerSettings = (iid) => settingsModal(iid);   // used by Site Health and others

  function deleteModal(i, done) {
    modal({title: 'Delete installation', okText: 'Delete', danger: true, body: `<p style="margin-top:0">Delete <b>${esc(i.name)}</b> at <b>${esc(i.url)}</b>?</p>
      <label class="chk"><input type="checkbox" name="remove_files" checked> Delete all files in ${esc(i.subdir ? i.domain + '/' + i.subdir : i.domain + ' (site root)')}</label>
      ${i.db_name ? `<label class="chk"><input type="checkbox" name="drop_db"> Also drop the database <b>${esc(i.db_name)}</b> (cannot be undone)</label>` : ''}`,
    onOk: async (r) => { const j = await POST(`/api/installer/${i.id}/delete`, formData(r)); toast(j.msg); done(); }});
  }

  EC.page({key: 'installer', crumb: 'App Installer', heading: 'One-click <em>installs.</em>', icon: 'install', section: 'Hosting', after: 'sites',
    sub: 'WordPress, shops, forums, wikis, frameworks and more - installed and set up in your websites in one click.',
    view: async (el) => {
      el.innerHTML = `<div class="tabs" id="ins-tabs"><button data-tab="cat" class="on">App catalog</button><button data-tab="mine">My installations</button></div><div id="ins-body"></div>`;
      let tab = 'cat', cat = 'All', q = '', data = null;
      const body = $('#ins-body', el);

      const renderCat = () => {
        const cats = ['All', ...data.categories];
        const list = data.apps.filter((a) => (cat === 'All' || a.cat === cat) && (a.name + ' ' + a.desc + ' ' + a.cat).toLowerCase().includes(q));
        const miss = Object.entries(data.tools).filter(([k, v]) => !v && ['curl', 'unzip', 'composer', 'git', 'php'].includes(k)).map(([k]) => k);
        $('#ins-grid', body).innerHTML = list.map((a) => `<div class="app${a.hidden ? ' is-hidden' : ''}"><div class="meta"><div class="ic"${/^#[0-9a-fA-F]{6}$/.test(a.color || '') ? ` style="--c:${a.color}"` : ''}>${appIcon(a)}</div><div><b>${esc(a.name)}</b><small>${esc(a.cat)}</small></div></div>
          <p>${esc(a.desc)}</p>
          <div style="display:flex;gap:6px;flex-wrap:wrap">${modeTag(a.setup_mode)}${a.featured ? `<span class="tag ok">${ic('check')}Featured</span>` : ''}${a.hidden ? `<span class="tag warn" title="Hidden from customers in App Store Manager">${ic('eye')}Hidden</span>` : ''}${isAdmin() && a.plans_only && a.plans_only.length ? `<span class="tag violet" title="Only some hosting plans can install this">Plans only</span>` : ''}<span class="tag blue">${esc(a.version)}</span>${a.min_php ? `<span class="tag">PHP ${esc(a.min_php)}+</span>` : ''}${a.db ? '<span class="tag violet">MySQL</span>' : ''}${a.composer ? '<span class="tag">Composer</span>' : ''}${a.heavy ? `<span class="tag warn">${esc(a.heavy)}</span>` : ''}</div>
          <div class="ft">${a.missing.length ? `<span class="tag bad" title="${esc(a.missing_hint)}">Needs ${esc(a.missing.join(', '))}</span>` : '<span></span>'}
          <button class="btn sm ${a.method === 'manual' ? '' : 'primary'}" data-in="${a.id}">${a.method === 'manual' ? 'How to install' : 'Install'}</button></div></div>`).join('') || empty('search', 'No apps match');
        $('#ins-cats', body).innerHTML = cats.map((c) => `<button class="${c === cat ? 'on' : ''}" data-cat="${esc(c)}">${esc(c)}</button>`).join('');
        $('#ins-tools', body).innerHTML = miss.length ? `<div class="hero-note">${ic('info')}<div><b>Not installed on the server:</b> ${miss.map((m) => `<code>${esc(m)}</code>`).join(' ')}.
          ${isAdmin() ? 'Install Composer / Git / PHP from the App Store; unzip with <code>apt-get install -y unzip</code>.' : 'Some apps are unavailable until the server administrator installs these tools.'}</div></div>` : '';
      };

      const showCat = async () => {
        body.innerHTML = `<div id="ins-tools"></div><div class="toolbar"><div class="pills" id="ins-cats"></div><span class="sp"></span><input id="ins-q" placeholder="Search apps…" style="max-width:220px" value="${esc(q)}"></div><div class="apps" id="ins-grid"></div>`;
        data = data || await GET('/api/installer/catalog');
        $('#ins-q', body).oninput = (e) => { q = e.target.value.toLowerCase(); renderCat(); };
        renderCat();
      };

      let rows = [];
      const showMine = async () => {
        rows = await GET('/api/installer/');
        if (tab !== 'mine') return;
        body.innerHTML = `<div class="card tbl-wrap">${rows.length ? `<table><tr><th>App</th><th>Website</th><th>Path</th><th>Version</th><th>Database</th><th>Installed</th><th>Actions</th></tr>${rows.map((i) => `<tr>
          <td><div class="name-cell"><span class="ni">${ic('install')}</span><div><b>${esc(i.name)}</b><br>${statusTag(i)}</div></div></td>
          <td><a href="${esc(i.url)}" target="_blank" rel="noopener">${esc(i.domain)}</a>${isAdmin() && i.owner ? `<br><small class="muted">${esc(i.owner)}</small>` : ''}</td>
          <td><code>/${esc(i.subdir)}</code></td><td>${esc(i.version || '-')}</td><td>${i.db_name ? `<code>${esc(i.db_name)}</code>` : '<span class="muted">-</span>'}</td>
          <td class="num">${fmtDate(i.created)}</td>
          <td class="acts"><button class="link" data-set="${i.id}">${i.status === 'installed' && !i.setup_done && i.setup_mode !== 'auto' ? '<b>Finish setup</b>' : 'Setup &amp; settings'}</button>
            <a class="link" href="${esc(i.url)}" target="_blank" rel="noopener">Open</a>${i.admin_url ? `<a class="link" href="${esc(i.admin_url)}" target="_blank" rel="noopener">Admin</a>` : ''}
            ${i.task_id ? `<button class="link" data-log="${i.task_id}">Log</button>` : ''}${i.updatable ? `<button class="link" data-up="${i.id}">Update</button>` : ''}<button class="link red" data-del="${i.id}">Delete</button></td></tr>`).join('')}</table>`
          : empty('install', 'No apps installed yet - pick one from the catalog')}</div>`;
      };

      const show = () => { $$('#ins-tabs button', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === tab)); return tab === 'cat' ? showCat() : showMine(); };
      const goMine = () => { tab = 'mine'; show(); };

      el.onclick = async (e) => {
        const b = e.target.closest('[data-tab],[data-cat],[data-in],[data-del],[data-up],[data-log],[data-set]'); if (!b) return;
        const d = b.dataset;
        if (d.tab) { tab = d.tab; show(); }
        if (d.cat) { cat = d.cat; renderCat(); }
        if (d.in) installModal(data.apps.find((a) => a.id === d.in), goMine);
        if (d.log) watchTask(d.log, 'Install log');
        if (d.set) settingsModal(d.set, showMine);
        const i = rows.find((r) => r.id == (d.del || d.up));
        if (d.del && i) deleteModal(i, showMine);
        if (d.up && i && await confirmBox(`Update WordPress core at <b>${esc(i.url)}</b>? Take a backup first.`, 'Update')) {
          const j = await POST(`/api/installer/${i.id}/update`); watchTask(j.data.task, `Update ${i.name}`, showMine);
        }
      };
      show();
    }});
})();
