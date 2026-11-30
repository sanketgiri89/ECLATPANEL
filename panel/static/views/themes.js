/* Appearance: per-user themes, layouts, density, fonts, accent colour + admin branding.
   Backend: modules/themes.py (/api/themes/*). Styles: views/themes.css (driven by data-* attributes on <html>). */
(() => {
  const D = document.documentElement;
  const LS_KEY = 'ec_theme', LS_DARK = 'ec_theme_dark';
  const HEX = /^#[0-9a-f]{6}$/i;
  const META = {
    dark: ['Eclatrecon Dark', 'Ink black, cream and brand red'],
    light: ['Eclatrecon Light', 'Warm paper, ink text, brand red'],
    system: ['System', 'Follows your device, dark or light'],
    midnight: ['Midnight Blue', 'Deep navy with a blue accent'],
    graphite: ['Graphite', 'Neutral grey, low saturation'],
    emerald: ['Emerald', 'Dark green with a jade accent'],
    violet: ['Violet', 'Dusky purple with violet'],
    contrast: ['High Contrast', 'Black, white and yellow, solid borders'],
  };
  const LAYOUTS = {
    sidebar: ['Sidebar', 'Full menu on the left'],
    compact: ['Compact sidebar', 'Icons only, labels on hover'],
    top: ['Top navigation', 'Menus across the top (desktop)'],
  };
  const OPTS = {
    density: {comfortable: 'Comfortable', compact: 'Compact'},
    radius: {rounded: 'Rounded', sharp: 'Sharp'},
    font: {instrument: 'Instrument Sans', inter: 'Inter', system: 'System UI', atkinson: 'Atkinson Hyperlegible (easier reading)'},
    scale: {90: 'Small', 100: 'Default', 110: 'Large', 120: 'Larger'},
  };
  const FONT_URL = {
    inter: 'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap',
    atkinson: 'https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible:ital,wght@0,400;0,700;1,400&display=swap',
  };
  const FONT_FAMILY = {instrument: '"Instrument Sans", system-ui, sans-serif', inter: '"Inter", system-ui, sans-serif',
    system: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif', atkinson: '"Atkinson Hyperlegible", Verdana, sans-serif'};
  const SWATCHES = ['#e60000', '#2563eb', '#047857', '#7c3aed', '#c2410c', '#db2777', '#0e7490', '#475569'];
  const SEC_ICON = {Hosting: 'globe', Business: 'users', Software: 'box', System: 'gear'};
  const ACCENT_KEYS = ['--accent', '--accent-2', '--accent-hover', '--acc', '--accent-soft', '--accent-glow', '--accent-text', '--on-accent'];
  const DEFAULTS = {theme: 'dark', layout: 'sidebar', density: 'comfortable', radius: 'rounded', font: 'instrument', accent: '', scale: 100, reduce_motion: false};

  const lsGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode / blocked storage */ } };
  const h = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const icon = (n, cls = '') => `<svg class="i ${cls}"><use href="#i-${n}"/></svg>`;

  // keep only known keys with valid values (localStorage and server data both pass through here)
  function clean(p) {
    const o = {};
    if (!p || typeof p !== 'object') return o;
    if (META[p.theme]) o.theme = p.theme;
    if (LAYOUTS[p.layout]) o.layout = p.layout;
    ['density', 'radius', 'font'].forEach((k) => { if (OPTS[k][p[k]]) o[k] = p[k]; });
    if (OPTS.scale[+p.scale]) o.scale = +p.scale;
    if (p.accent === '' || HEX.test(p.accent || '')) o.accent = (p.accent || '').toLowerCase();
    if ('reduce_motion' in p) o.reduce_motion = !!p.reduce_motion;
    return o;
  }

  let prefs = Object.assign({}, DEFAULTS);
  try { Object.assign(prefs, clean(JSON.parse(lsGet(LS_KEY) || 'null'))); } catch (e) { /* corrupt cache */ }
  let server = null;          // last /api/themes/me payload
  let appliedLayout = null;   // layout currently applied (null before the first apply)

  // ------------------------------------------------------------------ colour maths (accent picker)
  const hexRgb = (x) => [1, 3, 5].map((i) => parseInt(x.slice(i, i + 2), 16));
  const rgbHex = (c) => '#' + c.map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join('');
  const mix = (a, b, t) => { const x = hexRgb(a), y = hexRgb(b); return rgbHex(x.map((v, i) => v + (y[i] - v) * t)); };
  const lum = (x) => { const [r, g, b] = hexRgb(x).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const contrast = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const tokenHex = (name, fallback) => { const v = getComputedStyle(D).getPropertyValue(name).trim().toLowerCase(); return HEX.test(v) ? v : fallback; };

  // custom accent -> full token set; text/hover variants are pushed until they reach WCAG AA on this theme's surfaces
  function accentVars(hex) {
    const light = D.getAttribute('data-tone') === 'light';
    const surfaces = [tokenHex('--bg', light ? '#f6f4f0' : '#060608'), tokenHex('--panel-solid', light ? '#ffffff' : '#0c0c10')];
    const target = light ? '#000000' : '#ffffff';
    let text = hex, t = 0;
    while (t < 1 && Math.min(...surfaces.map((s) => contrast(text, s))) < 4.5) { t += 0.05; text = mix(hex, target, t); }
    const cw = contrast(hex, '#ffffff'), cb = contrast(hex, '#000000');
    const [r, g, b] = hexRgb(hex);
    return {
      '--accent': hex, '--accent-2': mix(hex, '#000000', 0.18), '--accent-hover': mix(hex, light ? '#000000' : '#ffffff', 0.12),
      '--acc': `${r}, ${g}, ${b}`, '--accent-soft': `rgba(${r}, ${g}, ${b}, ${light ? 0.1 : 0.14})`,
      '--accent-glow': `rgba(${r}, ${g}, ${b}, ${light ? 0.24 : 0.35})`, '--accent-text': text,
      '--on-accent': cw >= 4.5 || cw >= cb ? '#ffffff' : '#0a0a0a',
    };
  }

  // ------------------------------------------------------------------ apply
  const mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
  const resolve = (t) => (t === 'system' ? (mq && mq.matches ? 'light' : 'dark') : (META[t] ? t : 'dark'));

  function loadFont(f) {
    if (!FONT_URL[f] || document.getElementById('th-font-' + f)) return;
    const l = document.createElement('link');
    l.id = 'th-font-' + f; l.rel = 'stylesheet'; l.href = FONT_URL[f];
    document.head.appendChild(l);
  }

  function apply(p) {
    const t = resolve(p.theme);
    D.setAttribute('data-theme', t);
    D.setAttribute('data-tone', t === 'light' ? 'light' : 'dark');
    D.setAttribute('data-theme-pref', p.theme);
    D.setAttribute('data-layout', p.layout);
    D.setAttribute('data-density', p.density);
    D.setAttribute('data-radius', p.radius);
    D.setAttribute('data-font', p.font);
    D.setAttribute('data-scale', String(p.scale));
    if (p.reduce_motion) D.setAttribute('data-motion', 'reduce'); else D.removeAttribute('data-motion');
    ACCENT_KEYS.forEach((k) => D.style.removeProperty(k));
    let vars = null;
    if (HEX.test(p.accent || '')) {
      vars = accentVars(p.accent.toLowerCase());
      Object.entries(vars).forEach(([k, v]) => D.style.setProperty(k, v));
    }
    if (vars) D.setAttribute('data-accent', 'custom'); else D.removeAttribute('data-accent');
    loadFont(p.font);
    const body = document.body;
    if (body) {   // "Compact sidebar" reuses app.css's collapsible sidebar (body.collapsed)
      if (p.layout === 'compact') { body.classList.add('collapsed'); lsSet('ec_collapsed', '1'); }
      else if (p.layout === 'sidebar' && appliedLayout && appliedLayout !== 'sidebar') { body.classList.remove('collapsed'); lsSet('ec_collapsed', '0'); }
    }
    appliedLayout = p.layout;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', tokenHex('--bg', '#060608'));
    lsSet(LS_KEY, JSON.stringify(Object.assign({}, p, {vars})));
    updateQuick();
  }

  // ------------------------------------------------------------------ save (debounced, partial)
  let pending = {}, saveTimer = null;
  function status(text, bad) {
    const s = document.getElementById('th-st'); if (!s) return;
    s.innerHTML = text ? `${bad ? '' : icon('tick')}${h(text)}` : '';
  }
  function setPref(k, v) {
    prefs[k] = v;
    apply(prefs);
    pending[k] = v;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(flush, 350);
    status('Saving...');
    refreshMarks();
  }
  async function flush() {
    const body = pending; pending = {};
    if (!Object.keys(body).length) return;
    try {
      const j = await POST('/api/themes/me', body);
      server = j.data; status('Saved');
    } catch (e) {
      status('Not saved', true);
      sync();   // put the UI back to what the server has
    }
  }

  // quiet JSON fetch (no error toasts) for background syncs
  async function getQuiet(url) {
    const r = await fetch(url, {headers: {'X-Requested-With': 'EclatPanel'}, credentials: 'same-origin'});
    const j = await r.json();
    if (!j.status) throw new Error(j.msg);
    return j.data;
  }
  async function sync() {
    let d;
    try { d = await getQuiet('/api/themes/me'); } catch (e) { return; }
    server = d;
    prefs = Object.assign({}, DEFAULTS, clean(d.prefs));
    apply(prefs);
    applyBrand(d.brand);
    refreshMarks();
  }

  // ------------------------------------------------------------------ branding (customers)
  let brand = null;
  function applyBrand(b) {
    brand = b && b.custom_name ? b : null;
    if (!brand) return;
    document.querySelectorAll('.wordmark').forEach((w) => {
      if (w.dataset.thBrand === brand.name) return;
      w.textContent = brand.name.toUpperCase();
      const i = document.createElement('i'); i.textContent = '.'; w.appendChild(i);
      w.dataset.thBrand = brand.name;
    });
    document.querySelectorAll('#side .brand img').forEach((im) => { im.alt = brand.name; });
    fixTitle(); fixEyebrow();
  }
  function fixTitle() {
    if (brand && document.title.indexOf('Eclatrecon Panel') >= 0) document.title = document.title.replace('Eclatrecon Panel', brand.name + ' Panel');
  }
  function fixEyebrow() {
    if (!brand) return;
    const s = document.querySelector('#view .eyebrow > span:first-child');
    if (s && /^Eclatrecon ·/.test(s.textContent)) s.textContent = s.textContent.replace(/^Eclatrecon/, brand.name);
  }
  const titleEl = document.querySelector('title');
  if (titleEl) new MutationObserver(fixTitle).observe(titleEl, {childList: true, characterData: true, subtree: true});
  const viewEl = document.getElementById('view');
  if (viewEl) new MutationObserver(fixEyebrow).observe(viewEl, {childList: true});

  // ------------------------------------------------------------------ quick light/dark toggle in the top bar
  let quickBtn = null;
  function updateQuick() {
    if (!quickBtn) return;
    const light = D.getAttribute('data-tone') === 'light';
    quickBtn.innerHTML = icon(light ? 'moon' : 'sun');
    quickBtn.title = light ? 'Switch to a dark theme' : 'Switch to the light theme';
    quickBtn.setAttribute('aria-label', quickBtn.title);
    quickBtn.style.display = server && server.locked && server.locked.theme ? 'none' : '';
  }
  function mountQuick() {
    const top = document.getElementById('top');
    if (!top || document.getElementById('th-quick')) return;
    quickBtn = document.createElement('button');
    quickBtn.type = 'button'; quickBtn.id = 'th-quick'; quickBtn.className = 'top-btn sq';
    const bell = document.getElementById('bell');
    if (bell && bell.parentNode === top) top.insertBefore(quickBtn, bell); else top.appendChild(quickBtn);
    quickBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (server && server.locked && server.locked.theme) return;
      if (D.getAttribute('data-tone') === 'light') {
        setPref('theme', META[lsGet(LS_DARK)] && lsGet(LS_DARK) !== 'light' ? lsGet(LS_DARK) : 'dark');
      } else {
        if (prefs.theme !== 'system') lsSet(LS_DARK, prefs.theme);
        setPref('theme', 'light');
      }
    });
    updateQuick();
  }

  // ------------------------------------------------------------------ top navigation layout (built from #nav)
  function closeMenus(except) {
    document.querySelectorAll('#topnav .tn-dd.open').forEach((d) => {
      if (d === except) return;
      d.classList.remove('open'); const b = d.querySelector('.tn-btn'); if (b) b.setAttribute('aria-expanded', 'false');
    });
  }
  const cloneLink = (a) => { const c = a.cloneNode(true); c.classList.remove('on'); c.removeAttribute('id'); return c; };
  function markTop() {
    const tn = document.getElementById('topnav'); if (!tn) return;
    const v = (location.hash.slice(1) || 'dashboard').split('?')[0];
    tn.querySelectorAll('a[data-v]').forEach((a) => a.classList.toggle('on', a.dataset.v === v));
    tn.querySelectorAll('.tn-dd').forEach((d) => d.querySelector('.tn-btn').classList.toggle('on', !!d.querySelector('a.on')));
  }
  function buildTopnav() {
    const nav = document.getElementById('nav'), top = document.getElementById('top');
    if (!nav || !top) return;
    let tn = document.getElementById('topnav');
    if (!tn) {
      tn = document.createElement('nav');
      tn.id = 'topnav'; tn.setAttribute('aria-label', 'Main navigation');
      top.insertBefore(tn, top.querySelector('.crumb') || top.firstChild);
      tn.addEventListener('click', (e) => { if (e.target.closest('a')) closeMenus(); });
    }
    const loose = [], groups = [];
    let g = null;
    Array.from(nav.children).forEach((n) => {
      if (n.classList.contains('nav-sec')) { g = {label: n.textContent.trim(), items: []}; groups.push(g); }
      else if (n.tagName === 'A') (g ? g.items : loose).push(n);
    });
    tn.textContent = '';
    const br = document.createElement('div');
    br.className = 'tn-brand';
    const img = document.querySelector('#side .brand img'), wm = document.querySelector('#side .wordmark');
    if (img) br.appendChild(img.cloneNode(true));
    if (wm) br.appendChild(wm.cloneNode(true));
    tn.appendChild(br);
    loose.forEach((a) => tn.appendChild(cloneLink(a)));
    groups.filter((x) => x.items.length).forEach((grp) => {
      const dd = document.createElement('div'); dd.className = 'tn-dd';
      const btn = document.createElement('button');
      btn.type = 'button'; btn.className = 'tn-btn';
      btn.setAttribute('aria-haspopup', 'true'); btn.setAttribute('aria-expanded', 'false');
      btn.innerHTML = `${icon(SEC_ICON[grp.label] || 'grid')}<span>${h(grp.label)}</span>${icon('chev', 'tn-chev')}`;
      const menu = document.createElement('div'); menu.className = 'tn-menu';
      grp.items.forEach((a) => menu.appendChild(cloneLink(a)));
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const open = !dd.classList.contains('open');
        closeMenus(dd);
        dd.classList.toggle('open', open); btn.setAttribute('aria-expanded', String(open));
      });
      dd.append(btn, menu);
      tn.appendChild(dd);
    });
    markTop();
  }
  let navTimer = null;
  const navEl = document.getElementById('nav');
  if (navEl) new MutationObserver(() => { clearTimeout(navTimer); navTimer = setTimeout(buildTopnav, 30); }).observe(navEl, {childList: true});
  document.addEventListener('click', () => closeMenus());
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenus(); });
  window.addEventListener('hashchange', () => { closeMenus(); markTop(); });

  // keep the layout preference in sync with app.css's collapse button
  const collapseBtn = document.getElementById('collapse');
  if (collapseBtn) collapseBtn.addEventListener('click', () => setTimeout(() => {
    if (prefs.layout === 'top') return;
    const want = document.body.classList.contains('collapsed') ? 'compact' : 'sidebar';
    if (want !== prefs.layout) { appliedLayout = want; setPref('layout', want); }
  }, 0));

  // follow the OS when the theme is "System"
  if (mq) {
    const onScheme = () => { if (prefs.theme === 'system') apply(prefs); };
    if (mq.addEventListener) mq.addEventListener('change', onScheme); else if (mq.addListener) mq.addListener(onScheme);
  }

  // ------------------------------------------------------------------ Appearance page
  EC.icon('palette', '<path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.8-.8 1.8-1.7 0-.5-.2-.9-.5-1.2-.3-.3-.5-.7-.5-1.2 0-1 .8-1.7 1.8-1.7H17a4 4 0 0 0 4-4C21 6.6 17 3 12 3z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10" cy="7" r="1"/><circle cx="15" cy="7.5" r="1"/>');
  EC.icon('sun', '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M4.6 4.6l1.4 1.4M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4 6 18M18 6l1.4-1.4"/>');
  EC.icon('moon', '<path d="M20.5 13.2A8.5 8.5 0 1 1 10.8 3.5a6.6 6.6 0 0 0 9.7 9.7z"/>');
  EC.icon('layout', '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16M9 9.5h12"/>');
  EC.icon('type', '<path d="M4 7V5h16v2M12 5v14M9 19h6"/>');
  EC.icon('tick', '<path d="m5 12.5 4.5 4.5L19 7.5"/>');

  const mock = (p) => `<div class="th-prev" data-p="${p}"><div class="tp-side"><i class="tp-logo"></i><i class="tp-nav on"></i><i class="tp-nav"></i><i class="tp-nav"></i><i class="tp-nav"></i></div>
    <div class="tp-main"><i class="tp-top"></i><div class="tp-hr"><i class="tp-h"></i><i class="tp-em"></i></div>
    <div class="tp-row"><div class="tp-card"><i class="tp-l"></i><i class="tp-l s"></i><i class="tp-btn"></i></div><div class="tp-card"><i class="tp-l"></i><i class="tp-l s"></i><i class="tp-tag"></i></div></div></div></div>`;
  const tick = `<span class="th-tick">${icon('tick')}</span>`;
  const themeCard = (k, locked) => `<button type="button" class="th-card" data-pick-theme="${k}" ${locked ? 'disabled' : ''} aria-pressed="false">
    ${k === 'system' ? `<div class="th-prev tp-split">${mock('dark')}${mock('light')}</div>` : mock(k)}
    <div class="th-name"><div><b>${h(META[k][0])}</b><small>${h(META[k][1])}</small></div>${tick}</div></button>`;
  const layoutCard = (k) => `<button type="button" class="th-card" data-pick-layout="${k}" aria-pressed="false">
    <div class="ly-prev" data-l="${k}">${k === 'top' ? '<div class="ly-t"><i></i><i></i><i></i><i></i></div>' : '<div class="ly-s"><i></i><i></i><i></i><i></i><i></i></div>'}
    <div class="ly-m"><b></b><b></b><b></b><b></b></div></div>
    <div class="th-name"><div><b>${h(LAYOUTS[k][0])}</b><small>${h(LAYOUTS[k][1])}</small></div>${tick}</div></button>`;
  const pills = (key, label, opts, disabled) => `<div class="th-opt"><span>${label}</span><div class="pills">${Object.entries(opts).map(([v, l]) =>
    `<button type="button" data-pref="${key}" data-val="${v}" ${disabled ? 'disabled' : ''}>${h(l)}</button>`).join('')}</div></div>`;

  function refreshMarks() {
    const root = document.getElementById('th-page'); if (!root) return;
    root.querySelectorAll('[data-pick-theme]').forEach((b) => { const on = b.dataset.pickTheme === prefs.theme; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
    root.querySelectorAll('[data-pick-layout]').forEach((b) => { const on = b.dataset.pickLayout === prefs.layout; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
    root.querySelectorAll('[data-pref]').forEach((b) => b.classList.toggle('on', String(prefs[b.dataset.pref]) === b.dataset.val));
    const f = root.querySelector('#th-font'); if (f) f.value = prefs.font;
    const fp = root.querySelector('#th-fontprev'); if (fp) fp.style.fontFamily = FONT_FAMILY[prefs.font];
    const m = root.querySelector('#th-motion'); if (m) m.checked = !!prefs.reduce_motion;
    const acc = (prefs.accent || '').toLowerCase();
    root.querySelectorAll('[data-sw]').forEach((b) => b.classList.toggle('on', b.dataset.sw === acc));
    const hx = root.querySelector('#th-hex'); if (hx && document.activeElement !== hx) { hx.value = acc; hx.removeAttribute('aria-invalid'); hx.style.borderColor = ''; }
    const col = root.querySelector('#th-color'); if (col) col.value = acc || tokenHex('--accent', '#e60000');
    const demo = root.querySelector('#th-acc-demo');
    if (demo) {
      const a = tokenHex('--accent', '#e60000'), on = tokenHex('--on-accent', '#ffffff'), at = tokenHex('--accent-text', a), bg = tokenHex('--bg', '#060608');
      demo.innerHTML = `<span class="sw2" style="background:var(--accent)" title="Accent"></span><span class="sw2" style="background:var(--accent-soft);border:1px solid var(--line-2)" title="Soft"></span>
        <span class="sw2" style="background:var(--accent);box-shadow:0 0 16px var(--accent-glow)" title="Glow"></span>
        <button type="button" class="btn primary sm" tabindex="-1">Primary</button><em class="s" style="font-size:18px">Heading.</em>
        <span>Button text <b>${contrast(a, on).toFixed(1)}:1</b> · accent text on background <b>${contrast(at, bg).toFixed(1)}:1</b>${acc ? '' : ' · theme default'}</span>`;
    }
  }

  function adminCard(a) {
    const s = a.settings, th = Object.keys(META);
    const sel = (name, list, cur, extra = '') => `<select name="${name}">${extra}${list.map((k) => `<option value="${k}" ${k === cur ? 'selected' : ''}>${h((META[k] || LAYOUTS[k])[0])}</option>`).join('')}</select>`;
    return `<div class="card" id="th-admin"><h3>${icon('shield')}Branding and defaults<span class="sp"></span><span class="tag">Administrator</span></h3>
      <p class="muted" style="margin:-4px 0 16px;font-size:13px">Panel name and accent are shown to customer accounts and on the sign-in page. Defaults apply to everyone who has not picked their own appearance yet.</p>
      <div class="row2"><label>Panel name for customers<input name="name" maxlength="40" placeholder="Eclatrecon" value="${h(s.name)}"></label>
        <label>Brand accent for customers<input name="accent" maxlength="7" placeholder="#e60000 - blank uses the theme colour" value="${h(s.accent)}"></label></div>
      <div class="row2"><label>Default theme for new users${sel('default_theme', th, s.default_theme)}</label>
        <label>Default layout for new users${sel('default_layout', Object.keys(LAYOUTS), s.default_layout)}</label></div>
      <div class="row2"><label>Sign-in page theme${sel('login_theme', th, s.login_theme, `<option value="device" ${s.login_theme === 'device' ? 'selected' : ''}>Last theme used on that device</option>`)}</label>
        <label>Force one theme for all customers (white-label)${sel('force_theme', th, s.force_theme, `<option value="" ${s.force_theme ? '' : 'selected'}>Off - customers choose their own</option>`)}</label></div>
      <div class="toolbar" style="margin:0"><button type="button" class="btn primary" id="th-asave">${icon('check')}Save branding</button>
        <span class="muted" style="font-size:12.5px">${a.customers_with_prefs} customer${a.customers_with_prefs === 1 ? ' has' : 's have'} their own appearance saved.</span></div></div>`;
  }

  async function renderPage(el) {
    const d = await GET('/api/themes/me');
    server = d;
    prefs = Object.assign({}, DEFAULTS, clean(d.prefs));
    apply(prefs);
    const adm = d.admin ? await GET('/api/themes/admin').catch(() => null) : null;
    const L = d.locked || {};
    const osReduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.innerHTML = `<div id="th-page">
      ${L.theme ? `<div class="hero-note">${icon('info')}<div>Your hosting provider has set the panel theme${L.accent ? ' and accent colour' : ''}. You can still change the layout, density, corners, font and text size.</div></div>` : ''}
      <div class="card"><h3>${icon('palette')}Theme<span class="sp"></span><span class="th-status" id="th-st" aria-live="polite"></span></h3>
        <div class="th-grid">${Object.keys(META).map((k) => themeCard(k, L.theme)).join('')}</div></div>
      <div class="card"><h3>${icon('layout')}Layout</h3><div class="th-grid">${Object.keys(LAYOUTS).map(layoutCard).join('')}</div>
        <p class="muted" style="margin:12px 0 0;font-size:12.5px">On phones and small tablets every layout uses the slide-out menu and bottom tab bar.</p></div>
      <div class="card"><h3>${icon('type')}Display</h3><div class="th-opts">
        ${pills('density', 'Density', OPTS.density)}
        ${pills('radius', 'Corners', OPTS.radius)}
        ${pills('scale', 'Text size', OPTS.scale)}
        <div class="th-opt"><span>Font</span><select id="th-font" aria-label="Font">${Object.entries(OPTS.font).map(([k, l]) => `<option value="${k}">${h(l)}</option>`).join('')}</select>
          <div class="th-fontprev" id="th-fontprev">Sphinx of black quartz, judge my vow. 0123456789</div></div>
        <div class="th-opt"><span>Motion</span><label class="chk" style="margin:0"><input type="checkbox" id="th-motion"> Reduce motion and animations</label>
          <small class="muted">Your device's own reduced-motion setting is ${osReduce ? 'on, so animations are already reduced' : 'off'}.</small></div>
      </div></div>
      <div class="card"><h3>${icon('tag')}Accent colour</h3>
        <div class="th-acc">${SWATCHES.map((c) => `<button type="button" class="th-swatch" style="--sw:${c}" data-sw="${c}" title="${c}" aria-label="Accent ${c}" ${L.accent ? 'disabled' : ''}></button>`).join('')}
          <input type="color" id="th-color" aria-label="Pick a custom accent colour" ${L.accent ? 'disabled' : ''}>
          <input class="th-hex" id="th-hex" maxlength="7" placeholder="#e60000" aria-label="Accent colour hex code" spellcheck="false" ${L.accent ? 'disabled' : ''}>
          <button type="button" class="btn sm" id="th-acc-reset" ${L.accent ? 'disabled' : ''}>${icon('refresh')}Theme default</button></div>
        <div class="th-acc-demo" id="th-acc-demo"></div>
        <p class="muted" style="margin:10px 0 0;font-size:12.5px">Soft and glow shades are worked out for you, and link and heading shades are adjusted until they are readable on the current theme.</p></div>
      <div class="th-actions" style="margin-bottom:18px"><button type="button" class="btn" id="th-reset">${icon('refresh')}Reset to defaults</button><span class="sp"></span>
        <span class="muted" style="font-size:12.5px">Changes apply instantly and are saved to your account, so they follow you to any device.</span></div>
      ${adm ? adminCard(adm) : ''}</div>`;
    const root = el.querySelector('#th-page');
    root.querySelectorAll('[data-pick-theme]').forEach((b) => { b.onclick = () => { if (!b.disabled) setPref('theme', b.dataset.pickTheme); }; });
    root.querySelectorAll('[data-pick-layout]').forEach((b) => { b.onclick = () => setPref('layout', b.dataset.pickLayout); });
    root.querySelectorAll('[data-pref]').forEach((b) => { b.onclick = () => setPref(b.dataset.pref, b.dataset.pref === 'scale' ? +b.dataset.val : b.dataset.val); });
    root.querySelector('#th-font').onchange = (e) => setPref('font', e.target.value);
    root.querySelector('#th-motion').onchange = (e) => setPref('reduce_motion', e.target.checked);
    root.querySelectorAll('[data-sw]').forEach((b) => { b.onclick = () => setPref('accent', b.dataset.sw); });
    root.querySelector('#th-color').oninput = (e) => { root.querySelector('#th-hex').value = e.target.value; setPref('accent', e.target.value.toLowerCase()); };
    const hex = root.querySelector('#th-hex');
    hex.oninput = () => {
      let v = hex.value.trim().toLowerCase();
      if (v && v[0] !== '#') v = '#' + v;
      const good = v === '' || HEX.test(v);
      hex.setAttribute('aria-invalid', String(!good));
      hex.style.borderColor = good ? '' : 'var(--red)';
      if (good && v !== (prefs.accent || '')) setPref('accent', v);
    };
    hex.onblur = () => refreshMarks();
    root.querySelector('#th-acc-reset').onclick = () => setPref('accent', '');
    root.querySelector('#th-reset').onclick = async () => {
      clearTimeout(saveTimer); pending = {};
      const j = await POST('/api/themes/me', {reset: true});
      toast(j.msg);
      server = j.data; prefs = Object.assign({}, DEFAULTS, clean(j.data.prefs));
      if (prefs.layout !== 'compact') { document.body.classList.remove('collapsed'); lsSet('ec_collapsed', '0'); }
      apply(prefs); refreshMarks();
    };
    const as = root.querySelector('#th-asave');
    if (as) as.onclick = async () => {
      const f = formData(root.querySelector('#th-admin'));
      const j = await POST('/api/themes/admin', f);
      toast(j.msg);
      sync();
    };
    refreshMarks();
  }

  EC.page({key: 'appearance', crumb: 'Appearance', heading: 'Make it <em>yours.</em>',
    sub: 'Theme, layout, density, font and accent colour, saved to your account', icon: 'palette', section: 'System', view: renderPage});

  // ------------------------------------------------------------------ boot: cached prefs now, server prefs as soon as they arrive
  apply(prefs);
  mountQuick();
  buildTopnav();
  sync();
})();
