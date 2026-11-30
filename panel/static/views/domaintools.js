/* cPanel-style Domains page (main, addon, subdomains, aliases) + MIME types site tab */
'use strict';
(() => {
  const API = '/api/domaintools';
  const KIND = {main: ['Main domain', 'ok'], addon: ['Addon domain', 'blue'], sub: ['Subdomain', 'violet'], alias: ['Alias', 'warn']};
  const busy = async (btn, fn) => { if (btn) btn.disabled = true; try { await fn(); } catch (e) { /* toast shown */ } finally { if (btn) btn.disabled = false; } };
  const openSite = async (id, tab, done) => {
    const s = (await GET('/api/sites/')).find((x) => x.id === id);
    if (s && typeof siteSettings === 'function') siteSettings(s, done || (() => {}), tab);
  };
  window.ECDomainTools = {openSite};

  const sslTag = (d) => d.ssl === 'ok' ? `<span class="tag ok">${ic('lock')}${d.ssl_type === 'custom' ? 'Custom' : 'Secured'}</span>`
    : d.ssl === 'missing' ? '<span class="tag warn" title="The certificate does not cover this name yet">Not in certificate</span>' : '<span class="tag bad">No SSL</span>';
  const redirTag = (d) => {
    const r = d.redirect || {};
    if (r.to) return `<span class="tag violet" title="${esc(r.to)}">${ic('forward')}${r.code ? r.code + ' ' : ''}${esc(r.to.replace(/^https?:\/\//, '').slice(0, 30))}</span>`;
    if (d.kind !== 'alias' && r.www) return `<span class="tag">${r.www === 'to_www' ? 'to www.' : 'www. to root'}</span>`;
    return '<span class="muted">-</span>';
  };
  const typeOpts = (php, cur = 'php') => `<label>Type<select name="type"><option value="php" ${cur === 'php' ? 'selected' : ''}>PHP website</option><option value="static" ${cur === 'static' ? 'selected' : ''}>Static HTML</option></select></label>
    <label data-f="php">PHP version<select name="php">${php.slice().reverse().map((v) => `<option>${v}</option>`).join('') || '<option value="">None installed</option>'}</select></label>`;
  const bindType = (r) => { const sel = $('[name=type]', r); if (sel) sel.onchange = () => { $('[data-f=php]', r).hidden = sel.value !== 'php'; }; };

  async function addSub(data, done, parentId) {
    if (!data.sites.length) { toast('Create a website first', true); return; }
    const m = modal({title: 'Create subdomain', okText: 'Create subdomain', body: `
      <div class="dt-sub"><label>Subdomain<input name="label" placeholder="blog" autocomplete="off"></label><span class="dt-dot">.</span>
        <label>Domain<select name="parent_id">${data.sites.map((s) => `<option value="${s.id}" ${s.id === parentId ? 'selected' : ''}>${esc(s.domain)}</option>`).join('')}</select></label></div>
      <p class="muted dt-note" id="fq"></p>
      <label>Document root</label>
      <div class="dt-radios">
        <label class="chk"><input type="radio" name="root_mode" value="inside" checked> Folder inside the domain <code id="r-in"></code></label>
        <label class="chk"><input type="radio" name="root_mode" value="own"> Its own folder <code id="r-own"></code></label>
        <label class="chk"><input type="radio" name="root_mode" value="custom"> Custom folder</label></div>
      <label data-f="custom" hidden>Folder (relative to ${isAdmin() ? 'the web root' : 'your home'})<input name="root" placeholder="example.com/blog"></label>
      <div class="row2">${typeOpts(data.php)}</div>
      ${data.dns ? `<div class="hero-note">${ic('info')}<div>If the DNS zone of the domain is hosted here, the DNS record is created for you.</div></div>` : ''}`,
    onOk: async (r) => {
      const f = formData(r); f.root_mode = $('[name=root_mode]:checked', r).value;
      const j = await POST(`${API}/subdomain`, f); toast(j.msg); done();
    }});
    const r = m.root;
    const upd = () => {
      const p = data.sites.find((s) => s.id == $('[name=parent_id]', r).value) || {}, lb = $('[name=label]', r).value.trim().toLowerCase() || 'blog';
      $('#fq', r).textContent = `${lb}.${p.domain || ''}`;
      $('#r-in', r).textContent = `${p.root_rel || ''}/${lb}`; $('#r-own', r).textContent = `${lb}.${p.domain || ''}`;
      $('[data-f=custom]', r).hidden = $('[name=root_mode]:checked', r).value !== 'custom';
      const t = $('[name=type]', r); if (p.type && p.type !== 'proxy' && !t.dataset.touched) { t.value = p.type; t.onchange(); }
    };
    $('[name=type]', r).addEventListener('change', (e) => { if (e.isTrusted) e.target.dataset.touched = 1; });
    bindType(r);
    $$('input,select', r).forEach((i) => i.addEventListener('input', upd)); $$('[name=root_mode],[name=parent_id]', r).forEach((i) => i.addEventListener('change', upd));
    upd();
  }

  async function addAddon(data, done) {
    const own = await ownerField();
    const m = modal({title: 'Add addon domain', okText: 'Add domain', body: `
      <p class="muted dt-note" style="margin-top:0">An addon domain is a separate website on your account with its own folder.</p>
      <label>Domain<input name="domain" placeholder="another-site.com" autocomplete="off"></label>
      <label>Document root (folder relative to ${isAdmin() ? 'the web root' : 'your home'})<input name="root" placeholder="same as the domain"></label>
      <div class="row2">${typeOpts(data.php)}</div>${own}
      <label class="chk"><input type="checkbox" name="www" checked> Add the www. alias</label>`,
    onOk: async (r) => { const j = await POST(`${API}/addon`, formData(r)); toast(j.msg); done(); }});
    bindType(m.root);
    const dom = $('[name=domain]', m.root), root = $('[name=root]', m.root);
    dom.oninput = () => { root.placeholder = dom.value.trim().toLowerCase() || 'same as the domain'; };
  }

  function addAlias(data, done, siteId) {
    if (!data.sites.length) { toast('Create a website first', true); return; }
    modal({title: 'Add alias (parked domain)', okText: 'Add alias', body: `
      <p class="muted dt-note" style="margin-top:0">An alias shows the same website under another domain name, e.g. <code>example.net</code> or <code>www.example.com</code>.</p>
      <label>Alias domain<input name="domain" placeholder="example.net" autocomplete="off"></label>
      <label>Shows the website<select name="site_id">${data.sites.map((s) => `<option value="${s.id}" ${s.id === siteId ? 'selected' : ''}>${esc(s.domain)}</option>`).join('')}</select></label>
      <div class="hero-note">${ic('info')}<div>Point the alias domain's DNS (A record) to this server. If the website uses SSL, reissue the certificate afterwards so it covers the alias.</div></div>`,
    onOk: async (r) => { const j = await POST(`${API}/alias`, formData(r)); toast(j.msg); done(); }});
  }

  function docroot(d, done) {
    modal({title: `Document root of ${d.domain}`, okText: 'Change', body: `
      <label>Folder (relative to ${isAdmin() ? 'the web root' : 'your home'})<input name="root" value="${esc(d.root_rel)}"></label>
      <p class="muted dt-note">The folder is created if it does not exist. Files are not moved. Current: <code>${esc(d.root)}</code></p>`,
    onOk: async (r) => { const j = await POST(`${API}/${d.site_id}/docroot`, formData(r)); toast(j.msg); done(); }});
  }

  async function remove(d, done) {
    if (d.kind === 'alias') {
      if (await confirmBox(`Remove the alias <b>${esc(d.domain)}</b> from ${esc(d.site)}?`, 'Remove')) { const j = await POST(`${API}/alias/remove`, {site_id: d.site_id, domain: d.domain}); toast(j.msg); done(); }
      return;
    }
    modal({title: `Remove ${d.domain}`, okText: 'Delete', danger: true, body: `<p>Remove the ${esc(KIND[d.kind][0].toLowerCase())} <b>${esc(d.domain)}</b>? Its web server configuration and aliases are removed.</p>
      <label class="chk"><input type="checkbox" name="remove_files"> Also delete the files in ${esc(d.root)}</label>`,
    onOk: async (r) => { const j = await POST(`${API}/${d.site_id}/remove`, formData(r)); toast(j.msg); done(); }});
  }

  EC.page({key: 'domains', crumb: 'Domains', heading: 'Your <em>domains.</em>', sub: 'Main, addon and subdomains, aliases, document roots and HTTPS in one list',
    icon: 'globe', section: 'Hosting', after: 'sites', view: async (el) => {
      let data = {domains: [], sites: [], php: []}, kind = '';
      el.innerHTML = `<div class="toolbar dt-bar"><button class="btn primary" id="sub">${ic('plus')}Create subdomain</button><button class="btn" id="addon">${ic('globe')}Addon domain</button>
        <button class="btn" id="alias">${ic('tag')}Alias</button><span class="sp"></span>
        <div class="pills" id="kf"><button class="on" data-k="">All</button><button data-k="main">Main</button><button data-k="addon">Addon</button><button data-k="sub">Sub</button><button data-k="alias">Aliases</button></div>
        <input id="q" placeholder="Search domains…" class="dt-q"></div><div class="card tbl-wrap" id="tbl"></div>`;
      const render = () => {
        const q = $('#q', el).value.trim().toLowerCase();
        const list = data.domains.filter((d) => (!kind || d.kind === kind) && (!q || d.domain.includes(q) || d.root.toLowerCase().includes(q)));
        $('#tbl', el).innerHTML = list.length ? `<table><tr><th>Domain</th><th>Document root</th><th>SSL</th><th>Force HTTPS</th><th>Redirect</th><th>DNS</th><th>Actions</th></tr>${list.map((d) => {
          const idx = data.domains.indexOf(d), site = d.kind !== 'alias';
          return `<tr class="${site ? '' : 'dt-alias'}">
          <td><div class="name-cell"><span class="ni">${ic(d.kind === 'alias' ? 'tag' : d.kind === 'sub' ? 'branch' : 'globe')}</span><div>
            <a href="http${d.ssl === 'ok' ? 's' : ''}://${esc(d.domain.replace(/^\*\./, 'www.'))}" target="_blank" rel="noopener"><b>${esc(d.domain)}</b></a>
            <br><span class="tag ${KIND[d.kind][1]}">${KIND[d.kind][0]}</span>${d.parent ? ` <small class="muted">${d.kind === 'alias' ? 'of' : 'under'} ${esc(d.parent)}</small>` : ''}
            ${isAdmin() && d.owner ? ` <span class="tag">${ic('user')}${esc(d.owner)}</span>` : ''}${!d.enabled ? ' <span class="tag bad">Stopped</span>' : ''}</div></div></td>
          <td>${site ? `<button class="link dt-root" data-root="${idx}" title="Change document root"><code>${esc(d.root_rel)}</code></button>` : `<span class="muted">same as ${esc(d.site)}</span>`}</td>
          <td>${sslTag(d)}</td>
          <td>${site ? (d.ssl !== 'none' ? `<label class="dt-sw" title="Redirect HTTP to HTTPS"><input type="checkbox" data-https="${idx}" ${d.force_https ? 'checked' : ''}><i></i></label>` : '<span class="muted" title="Enable SSL first">-</span>') : `<span class="muted">${d.force_https ? 'On' : 'Off'} (site)</span>`}</td>
          <td>${redirTag(d)}</td>
          <td>${d.dns ? `<span class="tag blue" title="DNS zone ${esc(d.dns)} is hosted here">${ic('check')}Hosted</span>` : '<span class="muted" title="DNS is managed elsewhere">External</span>'}</td>
          <td class="acts">${site ? `<button class="link" data-man="${idx}">Manage</button>` : ''}${d.ssl === 'missing' && d.ssl_type === 'letsencrypt' ? `<button class="link" data-reissue="${idx}">Reissue SSL</button>` : ''}
            ${site && d.ssl === 'none' ? `<button class="link" data-ssl="${idx}">Enable SSL</button>` : ''}${site && d.site_type !== 'proxy' ? `<button class="link" data-subof="${idx}">Subdomain</button>` : ''}
            ${d.kind === 'main' && !isAdmin() ? '' : `<button class="link red" data-rm="${idx}">Remove</button>`}</td></tr>`;
        }).join('')}</table>` : empty('globe', data.domains.length ? 'No domains match' : 'No domains yet. Add a website or an addon domain.');
      };
      const load = async () => { data = await GET(`${API}/domains`); render(); };
      $('#q', el).oninput = render;
      $$('[data-k]', el).forEach((b) => b.onclick = () => { kind = b.dataset.k; $$('[data-k]', el).forEach((x) => x.classList.toggle('on', x === b)); render(); });
      $('#sub', el).onclick = () => addSub(data, load);
      $('#addon', el).onclick = () => addAddon(data, load);
      $('#alias', el).onclick = () => addAlias(data, load);
      $('#tbl', el).onclick = async (e) => {
        const b = e.target.closest('[data-root],[data-man],[data-reissue],[data-ssl],[data-subof],[data-rm]'); if (!b) return;
        const k = Object.keys(b.dataset)[0], d = data.domains[+b.dataset[k]];
        if (k === 'root') docroot(d, load);
        if (k === 'man') openSite(d.site_id, 'domain', load);
        if (k === 'ssl') openSite(d.site_id, 'ssl', load);
        if (k === 'subof') addSub(data, load, d.site_id);
        if (k === 'rm') remove(d, load);
        if (k === 'reissue' && await confirmBox(`Request a new Let's Encrypt certificate for <b>${esc(d.site)}</b> and all its aliases? Every name must already point to this server.`, 'Reissue')) {
          busy(b, async () => { const j = await POST(`/api/sites/${d.site_id}/ssl`, {type: 'letsencrypt', force_https: !!d.force_https}); toast(j.msg); await load(); });
        }
      };
      $('#tbl', el).onchange = async (e) => {
        const cb = e.target.closest('[data-https]'); if (!cb) return;
        const d = data.domains[+cb.dataset.https];
        try { const j = await POST(`${API}/${d.site_id}/https`, {on: cb.checked}); toast(j.msg); await load(); } catch (x) { cb.checked = !cb.checked; }
      };
      await load();
    }});

  // ------------------------------------------------------------------ MIME types (site tab)
  const COMMON = [['webmanifest', 'application/manifest+json'], ['avif', 'image/avif'], ['wasm', 'application/wasm'], ['mjs', 'text/javascript'],
    ['glb', 'model/gltf-binary'], ['gltf', 'model/gltf+json'], ['heic', 'image/heic'], ['md', 'text/markdown'], ['apk', 'application/vnd.android.package-archive'],
    ['vcf', 'text/vcard'], ['ics', 'text/calendar'], ['jsonld', 'application/ld+json']];
  EC.siteTab({key: 'dt-mime', label: 'MIME types', render: async (c, s) => {
    const d = await GET(`${API}/${s.id}/mime`);
    let rows = d.types.length ? d.types.slice() : [];
    const draw = () => {
      c.innerHTML = `<p class="muted dt-note" style="margin-top:0">Tell browsers what kind of file an extension is (Content-Type). These add to or override the server's standard list for this website.</p>
        <div class="card tbl-wrap"><table class="dt-mime"><tr><th>Extension</th><th>MIME type</th><th></th></tr>${rows.map((r, i) => `<tr>
          <td><input data-i="${i}" data-f="ext" value="${esc(r.ext)}" placeholder="webmanifest"></td>
          <td><input data-i="${i}" data-f="type" value="${esc(r.type)}" placeholder="application/manifest+json" list="dt-mime-list"></td>
          <td class="acts"><button class="link red" data-del="${i}">Remove</button></td></tr>`).join('') || `<tr><td colspan="3" class="muted">No custom types. The standard list applies.</td></tr>`}</table></div>
        <datalist id="dt-mime-list">${COMMON.map(([, t]) => `<option value="${t}">`).join('')}</datalist>
        <div class="toolbar"><button class="btn" id="add">${ic('plus')}Add type</button><select id="common" class="dt-common"><option value="">Add a common type…</option>${COMMON.map(([e, t]) => `<option value="${e}|${t}">.${e} - ${t}</option>`).join('')}</select>
          <span class="sp"></span><button class="btn primary" id="sv">Save & reload Nginx</button></div>`;
      $$('input[data-i]', c).forEach((i) => i.oninput = () => { rows[+i.dataset.i][i.dataset.f] = i.value; });
      $$('[data-del]', c).forEach((b) => b.onclick = () => { rows.splice(+b.dataset.del, 1); draw(); });
      $('#add', c).onclick = () => { rows.push({ext: '', type: ''}); draw(); const n = $$('input[data-f=ext]', c).pop(); if (n) n.focus(); };
      $('#common', c).onchange = (e) => { const [ext, type] = e.target.value.split('|'); if (ext && !rows.some((r) => r.ext === ext)) { rows.push({ext, type}); draw(); } };
      $('#sv', c).onclick = (e) => busy(e.currentTarget, async () => { const j = await POST(`${API}/${s.id}/mime`, {types: rows}); rows = j.data.types.slice(); toast(j.msg); draw(); });
    };
    draw();
  }});
})();
