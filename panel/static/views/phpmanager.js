/* Eclatrecon Panel - PHP Manager (replaces views.php from app.js) + customer "PHP" page.
 * Admin: versions (install / uninstall / default CLI / FPM service), extensions per version and SAPI with bundles,
 * php.ini editor (form + raw, validation, backups, restore, apply to all versions), FPM pool defaults,
 * per-customer PHP-FPM masters, FPM status + OPcache, phpinfo viewer, PHP version of every website.
 * Customer: PHP version of each own site, PHP settings (.user.ini), own PHP service status + restart,
 * enabled extensions and phpinfo of their own pool.
 * Backend: modules/php.py (/api/php/*, admin only) and modules/myphp.py (/api/myphp/*).
 */
(() => {
  'use strict';
  EC.icon('pm-sliders', '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>');
  EC.icon('pm-undo', '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>');
  EC.icon('pm-gauge', '<path d="M12 14l4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>');
  EC.icon('pm-puzzle', '<path d="M19.44 12.06a2.5 2.5 0 1 0-3.5-3.5V5H12a2.5 2.5 0 1 0-5 0H4v3.56a2.5 2.5 0 1 1 0 4.88V17h3.06a2.5 2.5 0 1 1 4.88 0H16v-4.94a2.5 2.5 0 0 0 3.44 0z"/>');

  if (typeof PAGES !== 'undefined' && PAGES.php) PAGES.php = ['PHP Manager', 'Multi-version <em>PHP.</em>', 'Versions, extensions, php.ini, FPM pools, OPcache and the PHP version of every website'];

  const API = '/api/php';
  const TABS = [['overview', 'Overview', 'info'], ['ext', 'Extensions', 'pm-puzzle'], ['ini', 'php.ini', 'pm-sliders'], ['pool', 'FPM pool', 'server'],
    ['status', 'Status & OPcache', 'pm-gauge'], ['info', 'phpinfo', 'list'], ['sites', 'Websites', 'globe'], ['masters', 'Customer PHP', 'users']];
  const GLOBAL_TABS = new Set(['sites', 'masters']);
  let zones = [];
  try { zones = Intl.supportedValuesOf ? Intl.supportedValuesOf('timeZone') : []; } catch (e) { zones = []; }
  const tzList = () => `<datalist id="pm-tz">${['UTC', ...zones].map((z) => `<option value="${esc(z)}">`).join('')}</datalist>`;
  const store = {get(k, d) { try { return sessionStorage.getItem('pm-' + k) || d; } catch (e) { return d; } },
    set(k, v) { try { sessionStorage.setItem('pm-' + k, v); } catch (e) { /* ignore */ } }};
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const stateTag = (st) => st === 'active' ? '<span class="tag ok">Running</span>' : st === 'cli-only' ? '<span class="tag">CLI only</span>'
    : st ? `<span class="tag bad">${esc(st === 'inactive' ? 'Stopped' : st)}</span>` : '<span class="tag">Not installed</span>';
  const ago = (t) => { const s = Math.max(0, Date.now() / 1000 - t); return s < 3600 ? `${Math.round(s / 60)} min` : s < 86400 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} d`; };
  const num = (n) => Number(n || 0).toLocaleString();

  let _sites = null;
  async function siteRow(id) {
    if (!_sites) _sites = await GET('/api/sites/').catch(() => []);
    return _sites.find((s) => s.id === id);
  }
  async function openSiteSettings(id, done) {
    _sites = null;
    const s = await siteRow(id);
    if (!s) return toast('Website not found', true);
    if (typeof siteSettings === 'function') siteSettings(s, done || (() => {}), 'phpini');
  }

  // ---------------------------------------------------------------- phpinfo renderer (shared)
  function phpinfoView(box, sections, note) {
    box.innerHTML = `<div class="toolbar pm-info-bar"><input type="search" placeholder="Filter directives and modules" class="pm-q">
        <span class="sp"></span><span class="muted pm-small">${plural(sections.length, 'section')}</span></div>
      ${note ? `<div class="hero-note">${ic('info')}<div>${note}</div></div>` : ''}
      <div class="pm-chips pm-jump">${sections.map((s, i) => `<button class="pm-chip" data-j="${i}">${esc(s.name)}</button>`).join('')}</div>
      <div class="pm-info">${sections.map((s, i) => `<details class="pm-sec" data-i="${i}" ${i < 2 ? 'open' : ''}><summary>${esc(s.name)}<span class="muted">${s.rows.length}</span></summary>
        <div class="pm-info-t">${s.rows.map((r) => `<div class="pm-ir${r.length > 2 ? ' three' : ''}">${r.map((x, k) => `<span class="${k ? 'v' : 'k'}">${esc(x)}</span>`).join('')}</div>`).join('')}</div></details>`).join('')}</div>`;
    const q = $('.pm-q', box);
    q.oninput = () => {
      const t = q.value.trim().toLowerCase();
      $$('.pm-sec', box).forEach((d) => {
        const secHit = d.querySelector('summary').textContent.toLowerCase().includes(t);
        let any = false;
        $$('.pm-ir', d).forEach((r) => { const hit = !t || secHit || r.textContent.toLowerCase().includes(t); r.hidden = !hit; any = any || hit; });
        d.hidden = !!t && !any; if (t && any) d.open = true;
      });
    };
    $$('[data-j]', box).forEach((b) => b.onclick = () => { const d = $(`.pm-sec[data-i="${b.dataset.j}"]`, box); d.open = true; d.scrollIntoView({behavior: 'smooth', block: 'start'}); });
  }

  // ================================================================= admin PHP Manager
  views.php = async (el) => {
    const S = {v: store.get('v', ''), tab: store.get('tab', 'overview'), ov: null, legacy: false, timer: null};
    el.innerHTML = `<div class="pm-cards" id="pm-cards"></div>
      <div class="card pm-main"><div class="pm-head"><h3 id="pm-title"></h3><span class="sp"></span>
        <label class="pm-vpick">Version<select id="pm-vsel"></select></label></div>
        <div class="tabs pm-tabs" id="pm-tabs">${TABS.map(([k, l, i]) => `<button data-tab="${k}">${ic(i)}<span>${l}</span></button>`).join('')}</div>
        <div id="pm-body"></div></div>`;
    const body = $('#pm-body', el);
    const stopTimer = () => { if (S.timer) { clearInterval(S.timer); S.timer = null; } };
    onLeave(stopTimer);

    async function loadOverview() {
      S.ov = await GET(API + '/');
      const inst = S.ov.versions.filter((x) => x.installed || x.cli).map((x) => x.version);
      if (!inst.includes(S.v)) S.v = S.ov.versions.find((x) => x.default && (x.installed || x.cli))?.version || inst[0] || '';
      drawCards();
    }
    function drawCards() {
      const vs = S.ov.versions.filter((x) => x.installed || x.cli || S.legacy || !x.legacy);
      const hidden = S.ov.versions.filter((x) => !(x.installed || x.cli) && x.legacy).length;
      $('#pm-cards', el).innerHTML = vs.map((x) => {
        const has = x.installed || x.cli;
        return `<div class="pm-card ${x.version === S.v ? 'on' : ''} ${has ? '' : 'off'}" ${has ? `data-sel="${x.version}" tabindex="0" role="button"` : ''}>
          <div class="pm-card-top">${stateTag(x.state)}${x.default ? '<span class="tag blue">CLI default</span>' : ''}</div>
          <div class="pm-ver">${logo('php', 30)}<b>${x.version}</b></div>
          <div class="pm-card-meta">${has ? `<span>${plural(x.sites, 'site')}</span>` : `<span>${x.legacy ? 'Legacy' : 'Available'}</span>`}
            ${x.eol_passed ? `<span class="tag warn" title="Security support ended ${esc(x.eol)}">End of life</span>` : `<span class="muted pm-small" title="Security support until">until ${esc(x.eol.slice(0, 4))}</span>`}</div>
          ${has ? '' : x.task ? `<button class="btn sm" data-log="${x.task}">${ic('activity')}Installing…</button>` : `<button class="btn sm ${x.legacy || x.eol_passed ? '' : 'primary'}" data-inst="${x.version}">${ic('down')}Install</button>`}
        </div>`;
      }).join('') + (hidden && !S.legacy ? `<button class="pm-card pm-more" id="pm-legacy">${ic('plus')}<span>Show ${hidden} older versions<br><small class="muted">5.6 - 7.3, end of life</small></span></button>` : '');
      const sel = $('#pm-vsel', el);
      sel.innerHTML = S.ov.versions.filter((x) => x.installed || x.cli).map((x) => `<option ${x.version === S.v ? 'selected' : ''}>${x.version}</option>`).join('');
      sel.onchange = () => select(sel.value);
    }
    function select(v) { S.v = v; store.set('v', v); drawCards(); show(GLOBAL_TABS.has(S.tab) ? 'overview' : S.tab); }
    $('#pm-cards', el).onclick = async (e) => {
      const b = e.target.closest('[data-inst],[data-log],#pm-legacy,[data-sel]'); if (!b) return;
      if (b.id === 'pm-legacy') { S.legacy = true; drawCards(); return; }
      if (b.dataset.log) { watchTask(+b.dataset.log, 'Installing PHP', refreshAll); return; }
      if (b.dataset.inst) {
        const x = S.ov.versions.find((r) => r.version === b.dataset.inst);
        const warn = x.eol_passed ? `<br><br><span class="tag warn">End of life</span> PHP ${esc(x.version)} no longer gets security fixes. Use it only for old applications.` : '';
        if (await confirmBox(`Install PHP ${esc(x.version)} (FPM, CLI and common extensions) from the ondrej/php repository? This runs in the background and takes a few minutes.${warn}`, 'Install')) {
          const j = await POST(`${API}/${x.version}/install`); watchTask(j.data.task, `Install PHP ${x.version}`, refreshAll);
        }
        return;
      }
      if (b.dataset.sel) select(b.dataset.sel);
    };
    $('#pm-cards', el).onkeydown = (e) => { const b = e.target.closest('[data-sel]'); if (b && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); select(b.dataset.sel); } };
    async function refreshAll() { await loadOverview(); show(S.tab); }

    function show(tab) {
      stopTimer();
      if (!S.v && !GLOBAL_TABS.has(tab)) tab = 'sites';
      S.tab = tab; store.set('tab', tab);
      $$('#pm-tabs [data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === tab));
      const glob = GLOBAL_TABS.has(tab);
      $('#pm-title', el).innerHTML = glob ? `${ic(tab === 'sites' ? 'globe' : 'users')}${tab === 'sites' ? 'PHP version of every website' : 'Customer PHP services'}`
        : `${logo('php', 22)}PHP ${esc(S.v)}`;
      $('.pm-vpick', el).hidden = glob || !S.v;
      const c = document.createElement('div');   // fresh node per tab: no stale delegated listeners
      c.innerHTML = '<div class="sk sk-row"></div><div class="sk sk-row"></div>';
      body.replaceChildren(c);
      R[tab](c).catch((e) => { c.innerHTML = empty('alert', esc(e.message || 'Could not load')); });
    }
    $$('#pm-tabs [data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));

    const R = {
      // ------------------------------------------------------------ overview of one version
      async overview(c) {
        const x = S.ov.versions.find((r) => r.version === S.v);
        if (!x) { c.innerHTML = empty('code', 'No PHP version installed yet. Click Install on a version above.'); return; }
        const fpm = x.installed, inUse = x.sites + x.customers.length;
        c.innerHTML = `<div class="grid g2">
          <div class="pm-box"><h4>${ic('server')}Service</h4>
            <div class="kv"><span>FPM service</span><span>${fpm ? `<code>php${esc(x.version)}-fpm</code> ${stateTag(x.state)}` : '<span class="muted">not installed (CLI only)</span>'}</span>
              <span>CLI binary</span><span>${x.cli ? `<code>/usr/bin/php${esc(x.version)}</code>` : '<span class="muted">not installed</span>'}</span>
              <span>Default CLI</span><span>${x.default ? '<span class="tag blue">Yes</span> <code>php</code> runs this version' : 'No'}</span>
              <span>Security support</span><span>${x.eol_passed ? `<span class="tag warn">ended ${esc(x.eol)}</span>` : `until ${esc(x.eol)}`}</span></div>
            <div class="pm-btns">${fpm ? `${x.state === 'active' ? `<button class="btn sm" data-svc="reload" title="Graceful: running requests finish">${ic('refresh')}Reload</button>
              <button class="btn sm" data-svc="restart">${ic('pm-undo')}Restart</button><button class="btn sm danger" data-svc="stop">${ic('stop')}Stop</button>`
              : `<button class="btn sm primary" data-svc="start">${ic('play')}Start</button>`}` : ''}
              ${x.cli && !x.default ? `<button class="btn sm" id="pm-def">${ic('term')}Make CLI default</button>` : ''}</div></div>
          <div class="pm-box"><h4>${ic('globe')}Used by<span class="sp"></span><span class="tag ${inUse ? 'blue' : ''}">${plural(x.sites, 'website')}</span></h4>
            ${x.site_list.length ? `<div class="pm-chips">${x.site_list.map((s) => `<button class="pm-chip" data-site="${s.id}" title="PHP settings of ${esc(s.domain)}">${esc(s.domain)}${s.owner ? `<small>${esc(s.owner)}</small>` : ''}</button>`).join('')}</div>`
              : '<p class="muted pm-small">No website uses this version.</p>'}
            ${x.customers.length ? `<p class="muted pm-small">Customer PHP services: ${x.customers.map((u) => `<code>${esc(u)}</code>`).join(' ')}</p>` : ''}
            <div class="pm-btns"><button class="btn sm danger" id="pm-un" ${inUse ? 'disabled' : ''} title="${inUse ? 'Switch every website to another version first' : ''}">${ic('trash')}Uninstall PHP ${esc(x.version)}</button></div>
            ${inUse ? '<p class="muted pm-small">Uninstall is blocked while websites or customer services use this version. Switch them in the Websites tab first.</p>' : ''}</div></div>
          <div class="hero-note pm-note">${ic('info')}<div>Customer websites run in their own PHP-FPM process per customer and version (<code>eclat-php-&lt;user&gt;-${esc(x.version)}</code>), inside the customer's resource limits.
            They use this version's <b>FPM php.ini</b> and extensions; the <b>FPM pool</b> tab only tunes the shared pool used by the administrator's own websites.</div></div>`;
        $$('[data-svc]', c).forEach((b) => b.onclick = async () => {
          const a = b.dataset.svc;
          if (a === 'stop' && !(await confirmBox(`Stop PHP ${esc(x.version)} FPM? Administrator websites on this version go offline until it is started again. Customer PHP services are not affected.`, 'Stop'))) return;
          b.disabled = true;
          try { const j = await POST(`${API}/${x.version}/service/${a}`); toast(j.msg); } finally { refreshAll(); }
        });
        if ($('#pm-def', c)) $('#pm-def', c).onclick = async () => { const j = await POST(API + '/default', {version: x.version}); toast(j.msg); refreshAll(); };
        $('#pm-un', c).onclick = async () => {
          if (!(await confirmBox(`Uninstall PHP ${esc(x.version)} and all of its extensions (apt purge php${esc(x.version)}-*)? Its php.ini changes are removed too.`, 'Uninstall'))) return;
          const j = await POST(`${API}/${x.version}/uninstall`); watchTask(j.data.task, `Uninstall PHP ${x.version}`, refreshAll);
        };
        $$('[data-site]', c).forEach((b) => b.onclick = () => openSiteSettings(+b.dataset.site, refreshAll));
      },

      // ------------------------------------------------------------ extensions
      async ext(c) {
        const d = await GET(`${API}/${S.v}/extensions`);
        let filter = store.get('extf', 'installed'), q = '';
        const picked = new Set();
        const sw = (m, sapi) => `<button class="pm-sw ${m[sapi] ? 'on' : ''}" data-mod="${esc(m.name)}" data-sapi="${sapi}" role="switch" aria-checked="${m[sapi]}" title="${m[sapi] ? 'Disable' : 'Enable'} ${esc(m.name)} for ${sapi.toUpperCase()}"><i></i>${sapi.toUpperCase()}</button>`;
        const modLine = (m) => `<div class="pm-mod"><code>${esc(m.name)}</code><span class="pm-sws">${d.fpm ? sw(m, 'fpm') : ''}${sw(m, 'cli')}</span></div>`;
        const draw = () => {
          const list = d.packages.filter((p) => (filter === 'all' || (filter === 'installed' ? p.installed : !p.installed && p.available))
            && (!q || (p.name + ' ' + p.desc).toLowerCase().includes(q)));
          const nInst = d.packages.filter((p) => p.installed).length;
          $('#pm-ext-list', c).innerHTML = list.length ? `<table><tr><th>Package</th><th>Modules (FPM / CLI)</th><th>Status</th><th></th></tr>
            ${list.map((p) => `<tr><td class="wrap"><div class="pm-pkgrow">${!p.installed && p.available ? `<input type="checkbox" data-pick="${esc(p.name)}" ${picked.has(p.name) ? 'checked' : ''} aria-label="Select ${esc(p.name)}">` : ''}
                <div class="pm-pkg"><b>${esc(p.ext)}</b><small class="muted">${esc(p.desc || p.name)}</small></div></div></td>
              <td class="wrap pm-modcell">${p.installed ? (p.modules.length ? (p.modules.length > 4 ? `<details class="pm-many"><summary>${p.modules.length} modules · ${p.modules.filter((m) => m.fpm).length} on for FPM</summary>${p.modules.map(modLine).join('')}</details>` : p.modules.map(modLine).join('')) : `<span class="muted pm-small">${p.core ? 'PHP runtime' : 'no module ini'}</span>`) : '<span class="muted pm-small">-</span>'}</td>
              <td>${p.installed ? '<span class="tag ok">Installed</span>' : '<span class="tag">Available</span>'}</td>
              <td class="acts">${p.core ? '' : p.installed ? `<button class="link red" data-rm="${esc(p.name)}">Remove</button>` : `<button class="link" data-in="${esc(p.name)}">Install</button>`}</td></tr>`).join('')}</table>`
            : empty('pm-puzzle', q ? 'No package matches your search' : 'Nothing here');
          $('#pm-ext-count', c).textContent = `${nInst} installed · ${d.packages.length} packages`;
          $('#pm-bulk', c).hidden = !picked.size; $('#pm-bulk', c).innerHTML = `${ic('down')}Install selected (${picked.size})`;
          $$('[data-f]', c).forEach((b) => b.classList.toggle('on', b.dataset.f === filter));
        };
        const bundles = Object.entries(d.bundles);
        c.innerHTML = `<div class="pm-bundles">${bundles.map(([k, b]) => `<div class="pm-bundle"><div><b>${esc(b.label)}</b><small class="muted">${b.exts.map(esc).join(', ')}</small></div>
            ${b.missing.length ? `<button class="btn sm primary" data-bundle="${k}">${ic('down')}Add ${b.missing.length}</button>` : '<span class="tag ok">Ready</span>'}</div>`).join('')}</div>
          <div class="toolbar pm-ext-tools"><div class="pills"><button data-f="installed">Installed</button><button data-f="available">Available</button><button data-f="all">All</button></div>
            <input type="search" id="pm-ext-q" placeholder="Search extensions"><span class="sp"></span><span class="muted pm-small" id="pm-ext-count"></span>
            <button class="btn sm primary" id="pm-bulk" hidden></button></div>
          <div class="tbl-wrap" id="pm-ext-list"></div>
          ${d.others.length ? `<div class="pm-box"><h4>${ic('pm-puzzle')}Other modules<span class="sp"></span><small class="muted">PECL or manually added .ini files in mods-available</small></h4>${d.others.map(modLine).join('')}</div>` : ''}
          <div class="pm-box"><h4>${ic('box')}Compiled in<span class="sp"></span><small class="muted">always on</small></h4><div class="pm-chips">${d.builtin.map((m) => `<span class="pm-chip static">${esc(m)}</span>`).join('') || '<span class="muted">-</span>'}</div></div>
          <div class="hero-note pm-note">${ic('info')}<div>Packages come from the ondrej/php repository (<code>apt</code>). Enable and disable use <code>phpenmod</code> / <code>phpdismod</code> per SAPI and reload PHP-FPM gracefully (customer services too).
            An extension that is not packaged can be built with <code>pecl install name</code> in the Terminal; add <code>/etc/php/${esc(S.v)}/mods-available/name.ini</code> and it appears under Other modules.</div></div>`;
        $$('[data-f]', c).forEach((b) => b.onclick = () => { filter = b.dataset.f; store.set('extf', filter); draw(); });
        $('#pm-ext-q', c).oninput = (e) => { q = e.target.value.trim().toLowerCase(); if (q && filter === 'installed' && !d.packages.some((p) => p.installed && p.name.includes(q))) filter = 'all'; draw(); };
        const task = async (body, title) => { const j = await POST(`${API}/${S.v}/packages`, body); watchTask(j.data.task, title, () => show('ext')); };
        c.onclick = async (e) => {
          const b = e.target.closest('[data-in],[data-rm],[data-bundle],[data-mod],#pm-bulk,[data-pick]'); if (!b) return;
          if (b.dataset.pick) { b.checked ? picked.add(b.dataset.pick) : picked.delete(b.dataset.pick); draw(); return; }
          if (b.id === 'pm-bulk') return task({action: 'install', packages: [...picked]}, `Install ${picked.size} packages for PHP ${S.v}`);
          if (b.dataset.in) return task({action: 'install', packages: [b.dataset.in]}, `Install ${b.dataset.in}`);
          if (b.dataset.rm) {
            if (await confirmBox(`Remove <b>${esc(b.dataset.rm)}</b>? Websites that need it will show errors.`, 'Uninstall')) task({action: 'remove', packages: [b.dataset.rm]}, `Remove ${b.dataset.rm}`);
            return;
          }
          if (b.dataset.bundle) {
            const bd = d.bundles[b.dataset.bundle];
            if (await confirmBox(`Install the ${esc(bd.label)} bundle for PHP ${esc(S.v)}: <code>${bd.missing.map(esc).join(' ')}</code>?`, 'Install')) {
              const j = await POST(`${API}/${S.v}/bundle/${b.dataset.bundle}`); watchTask(j.data.task, `${bd.label} bundle`, () => show('ext'));
            }
            return;
          }
          if (b.dataset.mod) {
            const on = !b.classList.contains('on');
            b.disabled = true;
            try {
              const j = await POST(`${API}/${S.v}/modules`, {module: b.dataset.mod, sapi: b.dataset.sapi, enable: on});
              toast(j.msg);
              $$(`[data-mod="${CSS.escape(b.dataset.mod)}"]`, c).forEach((x) => { const v = j.data[x.dataset.sapi]; x.classList.toggle('on', v); x.setAttribute('aria-checked', v); });
              d.packages.forEach((p) => p.modules.forEach((m) => { if (m.name === b.dataset.mod) Object.assign(m, j.data); }));
              d.others.forEach((m) => { if (m.name === b.dataset.mod) Object.assign(m, j.data); });
            } finally { b.disabled = false; }
          }
        };
        draw();
      },

      // ------------------------------------------------------------ php.ini
      async ini(c) {
        const sapi = store.get('sapi', 'fpm'), mode = store.get('inimode', 'basic');
        const d = await GET(`${API}/${S.v}/ini?sapi=${sapi}`);
        const F = Object.fromEntries(d.fields.map((f) => [f.key, f]));
        const groups = [...new Set(d.fields.map((f) => f.group))];
        const errSel = (f) => {
          const custom = f.value && !(f.value in d.error_presets);
          return `<select data-k="${f.key}" data-err>${`<option value="">Not set (PHP default)</option>`}${Object.entries(d.error_presets).map(([k, l]) => `<option value="${esc(k)}" ${f.value === k ? 'selected' : ''}>${esc(l)}</option>`).join('')}
            <option value="__custom" ${custom ? 'selected' : ''}>Custom expression</option></select><input data-k="${f.key}" data-errc value="${esc(custom ? f.value : '')}" placeholder="E_ALL & ~E_NOTICE" ${custom ? '' : 'hidden'}>`;
        };
        const input = (f) => {
          const v = f.value ?? '';
          if (f.kind === 'bool') return `<select data-k="${f.key}"><option value="">Not set (default ${esc(f.default)})</option>${['On', 'Off'].map((o) => `<option ${['on', '1', 'true', 'yes'].includes(String(v).toLowerCase()) === (o === 'On') && v !== '' ? 'selected' : ''}>${o}</option>`).join('')}</select>`;
          if (f.kind === 'choice') return `<select data-k="${f.key}"><option value="">Not set (default ${esc(f.default)})</option>${f.choices.map((o) => `<option ${v === o ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>`;
          if (f.kind === 'errlevel') return errSel(f);
          if (f.kind === 'tz') return `<input data-k="${f.key}" value="${esc(v)}" placeholder="Not set (UTC)" list="pm-tz" autocomplete="off">`;
          if (f.kind === 'funclist') return `<textarea data-k="${f.key}" rows="3" placeholder="Nothing disabled">${esc(v)}</textarea>
            <span class="pm-presets">${Object.entries(d.disable_presets).map(([k, p]) => `<button type="button" class="pm-chip" data-preset="${esc(p.value)}">${esc(p.label)}</button>`).join('')}</span>`;
          return `<input data-k="${f.key}" value="${esc(v)}" placeholder="Not set (default ${esc(f.default)})" ${f.kind === 'int' ? 'inputmode="numeric"' : ''}>`;
        };
        c.innerHTML = `<div class="toolbar"><div class="pills" id="pm-sapi">${d.sapis.map((s) => `<button data-sapi="${s}" class="${s === sapi ? 'on' : ''}">${s === 'fpm' ? 'PHP-FPM (websites)' : 'CLI (cron, terminal)'}</button>`).join('')}</div>
            <div class="pills" id="pm-mode"><button data-m="basic" class="${mode === 'basic' ? 'on' : ''}">Basic</button><button data-m="editor" class="${mode === 'editor' ? 'on' : ''}">Editor</button></div>
            <span class="sp"></span><button class="btn sm" id="pm-bk">${ic('archive')}Backups (${d.backups.length})</button></div>
          <div id="pm-ini"></div><p class="muted pm-small">File: <code>${esc(d.path)}</code>. Every save is checked by PHP first, the previous file is kept as a backup${sapi === 'fpm' ? ' and PHP-FPM is reloaded gracefully (including customer services)' : ''}.
            Per-website overrides live in each site's PHP settings (.user.ini).</p>`;
        const box = $('#pm-ini', c);
        $$('#pm-sapi [data-sapi]', c).forEach((b) => b.onclick = () => { store.set('sapi', b.dataset.sapi); show('ini'); });
        $$('#pm-mode [data-m]', c).forEach((b) => b.onclick = () => { store.set('inimode', b.dataset.m); show('ini'); });
        $('#pm-bk', c).onclick = () => backups(d, sapi);
        if (mode === 'editor') {
          box.innerHTML = `<textarea class="code pm-raw" spellcheck="false">${esc(d.raw)}</textarea>
            <div class="toolbar pm-save"><button class="btn primary" id="pm-rsave">${ic('check')}Check & save</button><button class="btn" id="pm-rval">Check only</button>
            <span class="muted pm-small" id="pm-rinfo"></span></div>`;
          const ta = $('textarea', box), info = $('#pm-rinfo', box);
          const count = () => { info.textContent = `${ta.value.split('\n').length} lines`; };
          ta.oninput = count; count();
          ta.onkeydown = (e) => { if (e.key === 'Tab') { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText('    ', s, ta.selectionEnd, 'end'); } };
          $('#pm-rval', box).onclick = async () => { const j = await POST(`${API}/${S.v}/ini/validate`, {text: ta.value}); j.data.ok ? toast('No syntax problems found') : modal({title: 'php.ini problems', body: `<pre class="log">${esc(j.data.problems.join('\n'))}</pre>`, cancelText: 'Close'}); };
          $('#pm-rsave', box).onclick = async (e) => {
            e.currentTarget.disabled = true;
            try { const j = await POST(`${API}/${S.v}/ini/raw`, {sapi, text: ta.value}); toast(j.msg); show('ini'); } catch (x) { e.currentTarget.disabled = false; }
          };
          return;
        }
        box.innerHTML = groups.map((g) => `<div class="pm-box"><h4>${esc(g)}</h4><div class="pm-grid">${d.fields.filter((f) => f.group === g).map((f) =>
          `<label class="pm-f ${f.kind === 'funclist' ? 'wide' : ''}" data-field="${f.key}"><span class="pm-fl">${esc(f.label)}<button type="button" class="pm-reset" data-reset="${f.key}" title="Remove from php.ini (use the PHP default)">${ic('pm-undo')}</button></span>
            ${input(f)}<small class="muted">${esc(f.help)} <code>${esc(f.key)}</code></small></label>`).join('')}</div></div>`).join('') + tzList() +
          `<div class="toolbar pm-save pm-sticky"><button class="btn primary" id="pm-isave">${ic('check')}Save php.ini</button>
            <label class="chk"><input type="checkbox" id="pm-all"> Apply to all installed versions (${sapi.toUpperCase()})</label><span class="sp"></span><span class="muted pm-small" id="pm-dirty"></span></div>`;
        const orig = {};
        const read = (k) => {
          const f = F[k];
          if (f.kind === 'errlevel') { const s = $(`select[data-k="${k}"]`, box).value; return s === '__custom' ? $(`input[data-k="${k}"]`, box).value.trim() : s; }
          return $(`[data-k="${k}"]`, box).value.trim();
        };
        d.fields.forEach((f) => { orig[f.key] = read(f.key); });
        const dirty = () => d.fields.filter((f) => read(f.key) !== orig[f.key]).map((f) => f.key);
        const mark = () => {
          const ks = dirty();
          $$('.pm-f', box).forEach((l) => l.classList.toggle('dirty', ks.includes(l.dataset.field)));
          $('#pm-dirty', box).textContent = ks.length ? `${plural(ks.length, 'unsaved change')}` : '';
          const up = read('upload_max_filesize'), post = read('post_max_size');
          const b = (s) => { const m = /^(\d+)([KMG]?)$/i.exec(s || ''); return m ? +m[1] * ({'': 1, K: 1024, M: 1048576, G: 1073741824})[m[2].toUpperCase()] : null; };
          const bad = b(up) && b(post) && b(post) < b(up);
          $('[data-field="post_max_size"]', box).classList.toggle('bad', !!bad);
        };
        box.addEventListener('input', mark); box.addEventListener('change', (e) => {
          if (e.target.matches('[data-err]')) $(`input[data-k="${e.target.dataset.k}"]`, box).hidden = e.target.value !== '__custom';
          mark();
        });
        box.addEventListener('click', (e) => {
          const p = e.target.closest('[data-preset]'); if (p) { e.preventDefault(); const ta = $('textarea[data-k="disable_functions"]', box); ta.value = p.dataset.preset; mark(); return; }
          const r = e.target.closest('[data-reset]');
          if (r) {
            e.preventDefault(); const k = r.dataset.reset;
            $$(`[data-k="${k}"]`, box).forEach((i) => { i.value = ''; if (i.matches('[data-errc]')) i.hidden = true; });
            mark();
          }
        });
        $('#pm-isave', box).onclick = async (e) => {
          const ks = dirty();
          if (!ks.length) return toast('Nothing changed');
          const values = Object.fromEntries(ks.map((k) => [k, read(k) === '' && F[k].kind !== 'funclist' ? null : read(k)]));
          const all = $('#pm-all', box).checked;
          if (all && !(await confirmBox(`Apply ${plural(ks.length, 'change')} to the ${sapi.toUpperCase()} php.ini of every installed PHP version?`, 'Apply'))) return;
          e.currentTarget.disabled = true;
          try { const j = await POST(`${API}/${S.v}/ini`, {sapi, values, apply_all: all}); toast(j.msg, j.data.failed.length > 0); show('ini'); } catch (x) { e.currentTarget.disabled = false; }
        };
      },

      // ------------------------------------------------------------ FPM pool
      async pool(c) {
        if (!S.ov.versions.find((r) => r.version === S.v)?.installed) { c.innerHTML = empty('server', `PHP-FPM is not installed for PHP ${esc(S.v)}`); return; }
        const d = await GET(`${API}/${S.v}/pool`);
        const v = d.values, m = d.mem;
        const rec = m.avg_worker ? Math.max(2, Math.floor(m.available * 0.8 / m.avg_worker)) : 0;
        const inp = (k, label, help, ph = '') => `<label data-pk="${k}">${label}<input name="${k}" value="${esc(v[k] || '')}" placeholder="${esc(ph)}" inputmode="numeric"><small class="muted">${help}</small></label>`;
        c.innerHTML = `<div class="grid g2"><div class="pm-box"><h4>${ic('server')}Process manager<span class="sp"></span><code class="pm-small">${esc(d.path)}</code></h4>
            <label>Mode<select name="pm">${[['dynamic', 'dynamic - keeps spare workers ready'], ['ondemand', 'ondemand - starts workers on demand, saves RAM'], ['static', 'static - fixed number of workers']]
              .map(([o, l]) => `<option value="${o}" ${v.pm === o ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
            <div class="pm-grid">${inp('pm.max_children', 'Max children', 'Most PHP requests handled at the same time')}
              ${inp('pm.start_servers', 'Start servers', 'Workers started with FPM')}${inp('pm.min_spare_servers', 'Min spare', 'Idle workers kept at least')}
              ${inp('pm.max_spare_servers', 'Max spare', 'Idle workers kept at most')}${inp('pm.process_idle_timeout', 'Idle timeout', 'Stop idle workers after (e.g. 10s)', '10s')}
              ${inp('pm.max_requests', 'Max requests', 'Recycle a worker after N requests (stops memory leaks). 0 = never', '0')}</div></div>
          <div class="pm-box"><h4>${ic('clock')}Timeouts and monitoring</h4>
            <div class="pm-grid">${inp('request_terminate_timeout', 'Kill requests after', 'Hard limit, e.g. 300s. 0 = off', '0')}
              ${inp('request_slowlog_timeout', 'Slow log after', 'Log a stack trace of requests slower than this, e.g. 5s. 0 = off', '0')}</div>
            <label class="chk"><input type="checkbox" name="status" ${v['pm.status_path'] === d.status_path ? 'checked' : ''}> FPM status page (used by Status & OPcache; only reachable through the panel)</label>
            <div class="pm-ram"><div class="kv"><span>Server RAM</span><span>${fmtBytes(m.total)} (${fmtBytes(m.available)} free)</span>
              <span>Avg. worker size</span><span>${m.avg_worker ? `${fmtBytes(m.avg_worker)} over ${plural(m.workers, 'worker')}` : 'no workers running'}</span>
              <span>Suggested max children</span><span>${rec ? `<b>${rec}</b> <button class="link" id="pm-use">Use</button>` : '-'}</span></div></div></div></div>
          <div class="toolbar pm-save"><button class="btn primary" id="pm-psave">${ic('check')}Save & reload</button></div>
          <div class="hero-note pm-note">${ic('info')}<div>This is the shared <code>www</code> pool used by the administrator's own websites. Customer PHP services use <b>ondemand</b> with the PHP worker limit of their plan
            (set in Resources); see the Customer PHP tab.</div></div>`;
        const sync = () => {
          const mode = $('[name=pm]', c).value;
          const showK = {dynamic: ['pm.start_servers', 'pm.min_spare_servers', 'pm.max_spare_servers'], ondemand: ['pm.process_idle_timeout'], static: []};
          ['pm.start_servers', 'pm.min_spare_servers', 'pm.max_spare_servers', 'pm.process_idle_timeout'].forEach((k) => { $(`[data-pk="${k}"]`, c).hidden = !showK[mode].includes(k); });
        };
        $('[name=pm]', c).onchange = sync; sync();
        if ($('#pm-use', c)) $('#pm-use', c).onclick = () => { $('[name="pm.max_children"]', c).value = rec; };
        $('#pm-psave', c).onclick = async (e) => {
          const vals = {pm: $('[name=pm]', c).value, 'pm.status_path': $('[name=status]', c).checked ? d.status_path : ''};
          $$('[data-pk]', c).forEach((l) => { if (!l.hidden) { const i = $('input', l); if (i.value.trim() !== (v[i.name] || '')) vals[i.name] = i.value.trim(); } });
          vals['pm.max_children'] = $('[name="pm.max_children"]', c).value.trim();
          e.currentTarget.disabled = true;
          try { const j = await POST(`${API}/${S.v}/pool`, {values: vals}); toast(j.msg); show('pool'); } catch (x) { e.currentTarget.disabled = false; }
        };
      },

      // ------------------------------------------------------------ status & OPcache
      async status(c) {
        if (!S.ov.versions.find((r) => r.version === S.v)?.installed) { c.innerHTML = empty('pm-gauge', `PHP-FPM is not installed for PHP ${esc(S.v)}`); return; }
        c.innerHTML = `<div class="toolbar"><button class="btn sm" id="pm-sref">${ic('refresh')}Refresh</button><label class="chk"><input type="checkbox" id="pm-auto"> Auto refresh (5 s)</label>
          <span class="sp"></span><button class="btn sm" id="pm-occ" title="Graceful reload of PHP-FPM: empties OPcache without dropping requests">${ic('trash')}Clear OPcache</button></div><div id="pm-st"></div>`;
        const st = $('#pm-st', c);
        const tile = (label, val, cls = '', sub = '') => `<div class="pm-tile ${cls}"><small>${label}</small><b>${val}</b>${sub ? `<span class="muted">${sub}</span>` : ''}</div>`;
        const load = async () => {
          const d = await GET(`${API}/${S.v}/status`);
          const f = d.fpm, o = d.opcache;
          let fh;
          if (f.error === 'status_disabled') {
            fh = `<div class="hero-note">${ic('info')}<div>The FPM status page is off for this version. Turn it on to see workers, queue and slow requests (it is only reachable through the panel). <button class="btn sm primary" id="pm-sen">Enable status page</button></div></div>`;
          } else if (f.error) fh = `<div class="hero-note">${ic('alert')}<div>${esc(f.error)}</div></div>`;
          else {
            const busy = f['max children reached'] > 0;
            fh = `<div class="pm-tiles">${tile('Active', num(f['active processes']), '', `of ${num(f['total processes'])} workers`)}${tile('Idle', num(f['idle processes']))}
              ${tile('Accepted', num(f['accepted conn']), '', `since ${ago(Date.now() / 1000 - f['start since'])}`)}${tile('Listen queue', num(f['listen queue']), f['listen queue'] > 0 ? 'warn' : '', `max ${num(f['max listen queue'])}`)}
              ${tile('Max children reached', num(f['max children reached']), busy ? 'bad' : 'ok', busy ? 'raise pm.max_children' : 'never')}${tile('Slow requests', num(f['slow requests']), f['slow requests'] ? 'warn' : '')}</div>
              ${busy ? `<div class="hero-note pm-warn">${ic('alert')}<div>PHP-FPM ran out of workers ${f['max children reached']} times. Requests had to wait. Raise <b>Max children</b> in the FPM pool tab if RAM allows.</div></div>` : ''}
              ${(f.processes || []).length ? `<div class="tbl-wrap"><table><tr><th>PID</th><th>State</th><th>Requests</th><th>Current / last request</th><th>Duration</th><th>Memory</th></tr>
                ${f.processes.map((p) => `<tr><td>${p.pid}</td><td>${p.state === 'Idle' ? '<span class="tag">Idle</span>' : `<span class="tag ok">${esc(p.state)}</span>`}</td><td class="num">${num(p.requests)}</td>
                  <td class="wrap"><code>${esc(p['request method'])} ${esc(p['request uri'])}</code></td><td class="num">${p['request duration'] ? (p['request duration'] / 1000).toFixed(0) + ' ms' : '-'}</td>
                  <td class="num">${p['last request memory'] ? fmtBytes(p['last request memory']) : '-'}</td></tr>`).join('')}</table></div>` : ''}`;
          }
          let oh;
          if (o.error) oh = `<div class="hero-note">${ic('info')}<div>${esc(o.error)}</div></div>`;
          else {
            const tot = o.used + o.free + o.wasted || 1, pct = (x) => (x / tot * 100).toFixed(1);
            oh = `<div class="pm-oc"><div class="pm-ring" style="--p:${o.hit_rate}"><b>${o.hit_rate.toFixed(1)}%</b><small>hit rate</small></div>
              <div class="pm-oc-r"><div class="pm-membar"><i class="u" style="width:${pct(o.used)}%"></i><i class="w" style="width:${pct(o.wasted)}%"></i></div>
                <div class="pm-legend"><span><i class="u"></i>Used ${fmtBytes(o.used)}</span><span><i class="w"></i>Wasted ${fmtBytes(o.wasted)}</span><span><i></i>Free ${fmtBytes(o.free)}</span></div>
                <div class="pm-tiles sm">${tile('Cached scripts', num(o.scripts))}${tile('Keys', `${num(o.keys)}`, o.max_keys && o.keys / o.max_keys > 0.9 ? 'warn' : '', `of ${num(o.max_keys)}`)}
                  ${tile('Hits', num(o.hits))}${tile('Misses', num(o.misses))}${tile('Restarts', num(o.restarts), o.restarts ? 'warn' : '')}${tile('JIT', o.jit ? 'On' : 'Off')}</div></div></div>
              ${o.full ? `<div class="hero-note pm-warn">${ic('alert')}<div>OPcache is full. Raise <b>opcache.memory_consumption</b> or <b>max_accelerated_files</b> in php.ini.</div></div>` : ''}`;
          }
          st.innerHTML = `<div class="pm-box"><h4>${ic('activity')}PHP-FPM status<span class="sp"></span>${stateTag(d.state)}</h4>${fh}</div>
            <div class="pm-box"><h4>${ic('bolt')}OPcache<span class="sp"></span><small class="muted">shared pool of PHP ${esc(S.v)}</small></h4>${oh}</div>
            <div class="pm-box"><h4>${ic('clock')}Slow log</h4>${d.slowlog ? `<pre class="log pm-slow">${esc(d.slowlog)}</pre>` : '<p class="muted pm-small">Empty. Set "Slow log after" in the FPM pool tab to record slow requests with a stack trace.</p>'}</div>`;
          if ($('#pm-sen', st)) $('#pm-sen', st).onclick = async () => { const j = await POST(`${API}/${S.v}/status/enable`); toast(j.msg); load(); };
        };
        $('#pm-sref', c).onclick = load;
        $('#pm-auto', c).onchange = (e) => { stopTimer(); if (e.target.checked) S.timer = setInterval(() => { if (document.hidden) return; load().catch(() => {}); }, 5000); };
        $('#pm-occ', c).onclick = async () => { if (await confirmBox(`Clear OPcache of PHP ${esc(S.v)}? PHP-FPM reloads gracefully (customer services too); scripts are compiled again on their next request.`, 'Clear')) { const j = await POST(`${API}/${S.v}/opcache/clear`); toast(j.msg); load(); } };
        await load();
      },

      // ------------------------------------------------------------ phpinfo
      async info(c) {
        const x = S.ov.versions.find((r) => r.version === S.v);
        let sapi = store.get('infosapi', 'fpm');
        if (!x.installed) sapi = 'cli';
        c.innerHTML = `<div class="toolbar"><div class="pills">${x.installed ? `<button data-is="fpm" class="${sapi === 'fpm' ? 'on' : ''}">PHP-FPM</button>` : ''}${x.cli ? `<button data-is="cli" class="${sapi === 'cli' ? 'on' : ''}">CLI</button>` : ''}</div>
          <span class="sp"></span><span class="muted pm-small">Run privately through the panel - no public phpinfo URL is created.</span></div><div id="pm-pi">${'<div class="sk sk-row"></div>'.repeat(3)}</div>`;
        $$('[data-is]', c).forEach((b) => b.onclick = () => { store.set('infosapi', b.dataset.is); show('info'); });
        try {
          const d = await GET(`${API}/${S.v}/phpinfo?sapi=${sapi}`);
          phpinfoView($('#pm-pi', c), d.sections);
        } catch (e) { $('#pm-pi', c).innerHTML = empty('alert', esc(e.message)); }
      },

      // ------------------------------------------------------------ websites
      async sites(c) {
        const d = await GET(API + '/sites');
        let vf = '', q = '';
        const eol = Object.fromEntries(S.ov.versions.map((x) => [x.version, x.eol_passed]));
        const counts = d.sites.reduce((a, s) => { a[s.php] = (a[s.php] || 0) + 1; return a; }, {});
        const draw = () => {
          const list = d.sites.filter((s) => (!vf || s.php === vf) && (!q || (s.domain + ' ' + s.owner).toLowerCase().includes(q)));
          $('#pm-sl', c).innerHTML = list.length ? `<table><tr><th>Website</th><th>Owner</th><th>PHP version</th><th>Settings</th><th></th></tr>
            ${list.map((s) => `<tr><td><div class="name-cell"><span class="ni">${logo('php')}</span><div><b>${esc(s.domain)}</b>${s.enabled ? '' : '<br><span class="tag">Stopped</span>'}</div></div></td>
              <td>${s.owner ? `<span class="tag violet">${esc(s.owner)}</span>` : '<span class="muted">admin</span>'}</td>
              <td><select data-ver="${s.id}" aria-label="PHP version of ${esc(s.domain)}">${[...new Set([...d.versions, s.php])].map((v) => `<option value="${esc(v)}" ${v === s.php ? 'selected' : ''} ${d.versions.includes(v) ? '' : 'disabled'}>PHP ${esc(v)}${eol[v] ? ' (EOL)' : ''}</option>`).join('')}</select>
                ${eol[s.php] ? '<span class="tag warn" title="This PHP version gets no security fixes">EOL</span>' : ''}</td>
              <td>${s.user_ini ? '<span class="tag blue">Custom .user.ini</span>' : '<span class="muted pm-small">Server defaults</span>'}</td>
              <td class="acts"><button class="link" data-set="${s.id}">PHP settings</button></td></tr>`).join('')}</table>` : empty('globe', d.sites.length ? 'No website matches' : 'No PHP websites yet');
        };
        c.innerHTML = `<div class="toolbar"><div class="pills"><button data-vf="" class="on">All (${d.sites.length})</button>${Object.keys(counts).sort().map((v) => `<button data-vf="${esc(v)}">PHP ${esc(v)} (${counts[v]})</button>`).join('')}</div>
          <span class="sp"></span><input type="search" id="pm-sq" placeholder="Search websites or owners"></div><div class="tbl-wrap" id="pm-sl"></div>
          <p class="muted pm-small">Switching a version rewrites the website's Nginx config (tested before reload) and starts the owner's PHP service for that version. The site's .user.ini settings are kept.</p>`;
        $$('[data-vf]', c).forEach((b) => b.onclick = () => { vf = b.dataset.vf; $$('[data-vf]', c).forEach((x) => x.classList.toggle('on', x === b)); draw(); });
        $('#pm-sq', c).oninput = (e) => { q = e.target.value.trim().toLowerCase(); draw(); };
        c.addEventListener('change', async (e) => {
          const s = e.target.closest('[data-ver]'); if (!s) return;
          const row = d.sites.find((x) => x.id === +s.dataset.ver), old = row.php;
          s.disabled = true;
          try { const j = await POST(`${API}/sites/${row.id}/version`, {version: s.value}); toast(j.msg); row.php = s.value; _sites = null; loadOverview(); } catch (x) { s.value = old; } finally { s.disabled = false; draw(); }
        });
        c.addEventListener('click', (e) => { const b = e.target.closest('[data-set]'); if (b) openSiteSettings(+b.dataset.set); });
        draw();
      },

      // ------------------------------------------------------------ customer masters
      async masters(c) {
        const list = await GET(API + '/masters');
        c.innerHTML = list.length ? `<div class="tbl-wrap"><table><tr><th>Customer</th><th>PHP</th><th>Service</th><th>State</th><th>Workers</th><th>Memory</th><th>Websites</th><th></th></tr>
          ${list.map((m) => `<tr><td><div class="name-cell"><span class="ni">${ic('user')}</span><div><b>${esc(m.username)}</b>${m.status === 'suspended' ? '<br><span class="tag bad">Suspended</span>' : ''}</div></div></td>
            <td><span class="tag blue">PHP ${esc(m.version)}</span></td><td><code class="pm-small">${esc(m.service)}</code></td><td>${stateTag(m.state)}</td>
            <td class="num">${m.workers ?? '-'} / ${m.max_children || '-'}</td><td class="num">${m.memory ? fmtBytes(m.memory) : '-'}</td>
            <td class="wrap pm-small">${m.sites.map(esc).join(', ') || '-'}</td>
            <td class="acts"><button class="link" data-rs="${esc(m.service)}">Restart</button></td></tr>`).join('')}</table></div>
          <p class="muted pm-small">Each customer has one PHP-FPM master per PHP version, running as their Linux user inside <code>eclat-&lt;user&gt;.slice</code>. Workers = running PHP processes / the plan's PHP worker limit (Resources).</p>`
          : empty('users', 'No customer PHP services yet. They are created when a customer has a PHP website.');
        $$('[data-rs]', c).forEach((b) => b.onclick = async () => {
          if (!(await confirmBox(`Restart <code>${esc(b.dataset.rs)}</code>? Running requests of this customer are cut off.`, 'Restart'))) return;
          b.disabled = true;
          try { const j = await POST(API + '/masters/restart', {service: b.dataset.rs}); toast(j.msg); show('masters'); } finally { b.disabled = false; }
        });
      },
    };

    async function backups(d, sapi) {
      const m = modal({title: `php.ini backups - PHP ${S.v} ${sapi.toUpperCase()}`, wide: true, cancelText: 'Close', body: d.backups.length
        ? `<div class="tbl-wrap"><table><tr><th>Saved</th><th>Size</th><th></th></tr>${d.backups.map((b) => `<tr><td>${esc(fmtTime(b.time))}<br><small class="muted">${esc(b.name)}</small></td><td class="num">${fmtBytes(b.size)}</td>
          <td class="acts"><button class="link" data-cmp="${esc(b.name)}">Compare</button><button class="link" data-rst="${esc(b.name)}">Restore</button></td></tr>`).join('')}</table></div><div id="pm-cmp"></div>`
        : empty('archive', 'No backups yet. One is made automatically before every save.')});
      const parse = (t) => { const o = {}; t.split('\n').forEach((l) => { const s = l.trim(); if (!s || ';#['.includes(s[0]) || !s.includes('=')) return; const i = s.indexOf('='); o[s.slice(0, i).trim()] = s.slice(i + 1).trim(); }); return o; };
      m.root.addEventListener('click', async (e) => {
        const b = e.target.closest('[data-cmp],[data-rst]'); if (!b) return;
        if (b.dataset.cmp) {
          const bk = await GET(`${API}/${S.v}/ini/backup?sapi=${sapi}&name=${encodeURIComponent(b.dataset.cmp)}`);
          const a = parse(bk.text), cur = parse(d.raw), keys = [...new Set([...Object.keys(a), ...Object.keys(cur)])].filter((k) => a[k] !== cur[k]).sort();
          $('#pm-cmp', m.root).innerHTML = `<h4 class="pm-cmp-h">Differences: backup ${esc(bk.name)} vs current</h4>${keys.length ? `<div class="pm-diff">${keys.map((k) => `<div><code>${esc(k)}</code><span class="old">${esc(a[k] ?? '(not set)')}</span>${ic('arrow')}<span class="new">${esc(cur[k] ?? '(not set)')}</span></div>`).join('')}</div>`
            : '<p class="muted">Same directives (only comments or layout differ).</p>'}`;
        }
        if (b.dataset.rst && await confirmBox(`Restore php.ini from <b>${esc(b.dataset.rst)}</b>? The current file is backed up first.`, 'Restore')) {
          const j = await POST(`${API}/${S.v}/ini/restore`, {sapi, name: b.dataset.rst}); toast(j.msg); m.close(); show('ini');
        }
      });
    }

    await loadOverview();
    show(S.tab in R ? S.tab : 'overview');
  };

  // ================================================================= customer PHP page
  async function myPhp(el) {
    const draw = async () => {
      const d = await GET('/api/myphp/');
      const eol = (v) => d.eol[v] && d.eol[v] < d.today;
      el.innerHTML = `${!d.customer ? `<div class="hero-note">${ic('info')}<div>You are the administrator: server-wide PHP lives in the <a href="#php">PHP Manager</a>. This page shows what customers see.</div></div>` : ''}
        <div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('globe')}Your websites<span class="sp"></span></h3>
          ${d.sites.length ? `<table><tr><th>Website</th><th>PHP version</th><th>PHP settings</th><th></th></tr>${d.sites.map((s) => `<tr>
            <td><div class="name-cell"><span class="ni">${logo('php')}</span><b>${esc(s.domain)}</b></div></td>
            <td><select data-ver="${s.id}" aria-label="PHP version of ${esc(s.domain)}">${[...new Set([...d.versions, s.php])].map((v) => `<option value="${esc(v)}" ${v === s.php ? 'selected' : ''} ${d.versions.includes(v) ? '' : 'disabled'}>PHP ${esc(v)}${eol(v) ? ' (end of life)' : ''}</option>`).join('')}</select>
              ${eol(s.php) ? '<span class="tag warn" title="No security fixes any more - upgrade when your app supports it">EOL</span>' : ''}</td>
            <td>${s.user_ini ? '<span class="tag blue">Customised</span>' : '<span class="muted pm-small">Defaults</span>'}</td>
            <td class="acts"><button class="link" data-set="${s.id}">PHP settings</button></td></tr>`).join('')}</table>` : empty('globe', 'You have no PHP websites yet.')}</div>
        ${d.services.length ? `<div class="grid g2 pm-mysvc">${d.services.map((m) => `<div class="card"><h3>${logo('php', 22)}PHP ${esc(m.version)}<span class="sp"></span>${stateTag(m.state)}</h3>
            <div class="kv"><span>Service</span><span><code class="pm-small">${esc(m.service)}</code></span><span>PHP workers</span><span>${m.workers ?? '-'} running, up to ${m.max_children || '-'}</span>
              <span>Memory</span><span>${m.memory ? fmtBytes(m.memory) : '-'}</span><span>Websites</span><span>${m.sites.map(esc).join(', ') || '-'}</span></div>
            <div class="pm-btns"><button class="btn sm" data-rs="${esc(m.version)}">${ic('pm-undo')}Restart PHP</button><button class="btn sm" data-pi="${esc(m.version)}">${ic('list')}phpinfo</button></div>
            <details class="pm-ext-ro"><summary>${plural((d.extensions[m.version] || []).length, 'extension')} enabled</summary><div class="pm-chips">${(d.extensions[m.version] || []).map((x) => `<span class="pm-chip static">${esc(x)}</span>`).join('')}</div></details></div>`).join('')}</div>`
          : (d.customer ? `<div class="card">${empty('code', 'Your PHP service starts automatically when you have a PHP website.')}</div>` : '')}
        <p class="muted pm-small">Need an extension that is not listed? Ask support - extensions are installed server-wide by the administrator.</p>`;
      el.onchange = async (e) => {
        const s = e.target.closest('[data-ver]'); if (!s) return;
        const site = d.sites.find((x) => x.id === +s.dataset.ver);
        if (!(await confirmBox(`Switch <b>${esc(site.domain)}</b> from PHP ${esc(site.php)} to PHP ${esc(s.value)}? Test your website afterwards; you can switch back any time.`, 'Switch'))) { s.value = site.php; return; }
        s.disabled = true;
        try { const j = await POST(`/api/myphp/site/${site.id}/version`, {version: s.value}); toast(j.msg); draw(); } catch (x) { s.value = site.php; s.disabled = false; }
      };
      el.onclick = async (e) => {
        const b = e.target.closest('[data-set],[data-rs],[data-pi]'); if (!b) return;
        if (b.dataset.set) return openSiteSettings(+b.dataset.set, draw);
        if (b.dataset.rs) {
          if (!(await confirmBox(`Restart PHP ${esc(b.dataset.rs)} for your websites? Requests running right now are cut off.`, 'Restart'))) return;
          b.disabled = true;
          try { const j = await POST('/api/myphp/restart', {version: b.dataset.rs}); toast(j.msg); draw(); } catch (x) { b.disabled = false; }
          return;
        }
        if (b.dataset.pi) {
          const m = modal({title: `phpinfo - PHP ${b.dataset.pi}`, wide: true, cancelText: 'Close', body: '<div class="sk sk-row"></div>'});
          try {
            const r = await GET(`/api/myphp/phpinfo?version=${encodeURIComponent(b.dataset.pi)}`);
            phpinfoView($('.modal-b', m.root), r.sections, r.mode === 'fallback' ? 'Full phpinfo is not available right now, showing the version and enabled extensions.' : '');
          } catch (x) { m.close(); }
        }
      };
    };
    await draw();
  }

  EC.page({key: 'phpsites', crumb: 'PHP', heading: 'Your <em>PHP.</em>', sub: 'PHP version, settings and service of your websites', icon: 'code', section: 'Hosting', after: 'sites', view: myPhp});
  // administrators have the full PHP Manager: hide the customer entry from their sidebar once the role is known
  (function hideForAdmin(n) {
    if (typeof ME !== 'undefined' && ME && ME.role) { if (ME.role === 'admin') $$('#nav a[data-v="phpsites"]').forEach((a) => a.remove()); return; }
    if (n > 0) setTimeout(() => hideForAdmin(n - 1), 150);
  })(200);
})();
