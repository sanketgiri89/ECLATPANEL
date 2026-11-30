/* Eclatrecon Panel - advanced File Manager (replaces views.files from app.js)
 * Tree + tabs + list/grid, multi-select, context menu, keyboard shortcuts, drag and drop moves,
 * chunked resumable uploads (files and folders), code editor (Monaco, textarea fallback) with versions,
 * previews and image tools, trash, permissions, archives, search, checksums, duplicates, diff and share links.
 * Backend: modules/files.py (/api/files/*, public /share/<token>).
 */
(() => {
  'use strict';
  const MONACO = 'https://cdn.jsdelivr.net/npm/monaco-editor@0.52.2/min/vs';

  // ------------------------------------------------------------------ icons
  [['copy', '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'],
    ['cut', '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.12 15.88M14.47 14.48 20 20M8.12 8.12 12 12"/>'],
    ['paste', '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'],
    ['pencil', '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>'],
    ['link', '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>'],
    ['star', '<path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z"/>'],
    ['x', '<path d="M18 6 6 18M6 6l12 12"/>'],
    ['dots', '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>'],
    ['image', '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.09-3.09a2 2 0 0 0-2.82 0L6 21"/>'],
    ['columns', '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 3v18"/>'],
    ['hash', '<path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18"/>'],
    ['sidebar', '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>'],
    ['film', '<rect x="2" y="2" width="20" height="20" rx="2.18"/><path d="M7 2v20M17 2v20M2 12h20M2 7h5M2 17h5M17 17h5M17 7h5"/>'],
    ['music', '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>'],
    ['undo', '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>'],
    ['save', '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><path d="M17 21v-8H7v8M7 3v5h8"/>'],
    ['minimize', '<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/>'],
    ['spark', '<path d="M12 3c.4 3.9 2.1 5.6 6 6-3.9.4-5.6 2.1-6 6-.4-3.9-2.1-5.6-6-6 3.9-.4 5.6-2.1 6-6z"/><path d="M19 15c.2 1.6.9 2.3 2.5 2.5-1.6.2-2.3.9-2.5 2.5-.2-1.6-.9-2.3-2.5-2.5 1.6-.2 2.3-.9 2.5-2.5z"/>'],
    ['folderplus', '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/><path d="M12 11v6M9 14h6"/>'],
    ['fileplus', '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M12 18v-6M9 15h6"/>'],
  ].forEach(([n, p]) => EC.icon(n, p));

  // ------------------------------------------------------------------ small helpers
  const user = () => (typeof ME !== 'undefined' && ME.username) || 'u';
  const store = (area) => ({
    get(k, d) { try { const v = area.getItem(`fm:${user()}:${k}`); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { area.setItem(`fm:${user()}:${k}`, JSON.stringify(v)); } catch (e) { /* storage unavailable */ } },
    del(k) { try { area.removeItem(`fm:${user()}:${k}`); } catch (e) { /* ignore */ } },
  });
  const LS = store(window.localStorage), SS = store(window.sessionStorage);
  const enc = encodeURIComponent;
  const jp = (dir, name) => (dir === '/' ? '' : dir.replace(/\/$/, '')) + '/' + name;
  const parentOf = (p) => p.replace(/\/[^/]+\/?$/, '') || '/';
  const baseOf = (p) => p.split('/').filter(Boolean).pop() || '/';
  const extOf = (n) => { const m = /\.([^./]+)$/.exec(n.toLowerCase()); return m ? m[1] : ''; };
  const isArchive = (n) => /\.(zip|tar|tgz|tar\.gz|tar\.bz2|tbz2|tar\.xz|txz|7z)$/i.test(n);
  const narrow = () => matchMedia('(max-width: 900px)').matches;
  const IMG = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'ico', 'svg', 'avif']);
  const VID = new Set(['mp4', 'webm', 'ogv', 'mov']), AUD = new Set(['mp3', 'ogg', 'oga', 'wav', 'flac', 'm4a', 'aac', 'opus']);
  const CODE = new Set(['js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'php', 'py', 'rb', 'go', 'rs', 'java', 'c', 'h', 'cpp', 'cs', 'sh', 'bash', 'css', 'scss', 'less',
    'html', 'htm', 'vue', 'svelte', 'json', 'xml', 'yml', 'yaml', 'toml', 'ini', 'conf', 'sql', 'lua', 'pl', 'swift', 'kt', 'dart', 'env', 'htaccess', 'twig', 'blade']);
  const TEXT = new Set(['txt', 'md', 'markdown', 'log', 'csv', 'tsv', 'cfg', 'lock', 'gitignore', 'dockerfile', 'properties', 'rst', 'svg']);
  function kindOf(f) {
    if (f.dir) return 'dir';
    const e = extOf(f.name);
    if (IMG.has(e)) return 'image';
    if (VID.has(e)) return 'video';
    if (AUD.has(e)) return 'audio';
    if (e === 'pdf') return 'pdf';
    if (e === 'md' || e === 'markdown') return 'md';
    if (isArchive(f.name)) return 'archive';
    if (CODE.has(e)) return 'code';
    if (TEXT.has(e) || !e || f.name.startsWith('.')) return 'text';
    return 'other';
  }
  const KIND_ICON = {dir: 'folder', image: 'image', video: 'film', audio: 'music', pdf: 'file', md: 'file', archive: 'archive', code: 'code', text: 'file', other: 'file'};
  const editable = (f) => ['code', 'text', 'md'].includes(kindOf(f)) && f.size <= 3 * 1024 * 1024;
  const fmtMode = (m) => { m = parseInt(m, 8) || 0; return [6, 3, 0].map((s) => ['r', 'w', 'x'].map((c, i) => (m >> (s + 2 - i)) & 1 ? c : '-').join('')).join(''); };

  async function rawPost(url, body) {
    const r = await fetch(url, {method: 'POST', headers: {'X-Requested-With': 'EclatPanel', 'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    if (r.status === 401) { location.href = '/'; throw new Error('logged out'); }
    return r.json().catch(() => ({status: false, msg: `Server error (${r.status})`}));
  }
  const task = (j, title, done) => { if (j.data && j.data.task) watchTask(j.data.task, title, done); else { toast(j.msg); done && done(); } };

  // ------------------------------------------------------------------ shared state (survives page changes)
  const FM = {refresh: null, clip: null, info: null, sites: null};
  const refreshIf = (dir) => { if (FM.refresh) FM.refresh(dir); };
  const addRecent = (p) => { const r = LS.get('recent', []).filter((x) => x !== p); r.unshift(p); LS.set('recent', r.slice(0, 15)); };

  // ------------------------------------------------------------------ dialogs used everywhere
  function diffHtml(lines) {
    if (!lines || !lines.length) return `<div class="muted" style="padding:12px">No differences.</div>`;
    return `<pre class="fm-diff">${lines.map((l) => `<span class="${l.startsWith('@@') ? 'h' : l.startsWith('+++') || l.startsWith('---') ? 'f' : l[0] === '+' ? 'a' : l[0] === '-' ? 'd' : ''}">${esc(l)}</span>`).join('\n')}</pre>`;
  }
  // tiny line diff (LCS) for comparing unsaved editor text with the file on disk
  function lineDiff(a, b, na = 'disk', nb = 'yours') {
    const A = a.split('\n'), B = b.split('\n');
    if (A.length * B.length > 4e6) return ['@@ files too large for an in-browser diff @@'];
    const n = A.length, m = B.length, L = Array.from({length: n + 1}, () => new Uint32Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    const out = [`--- ${na}`, `+++ ${nb}`]; let i = 0, j = 0;
    while (i < n || j < m) {
      if (i < n && j < m && A[i] === B[j]) { out.push(' ' + A[i]); i++; j++; } else if (j < m && (i >= n || L[i][j + 1] >= L[i + 1][j])) { out.push('+' + B[j]); j++; } else { out.push('-' + A[i]); i++; }
    }
    return out.filter((l, k, arr) => l[0] !== ' ' || arr.slice(Math.max(0, k - 3), k + 4).some((x) => x[0] === '+' || x[0] === '-'));
  }

  async function askClaude(path) {
    if (!FM.sites) FM.sites = await GET('/api/sites/').catch(() => []);
    let best = null;
    for (const s of FM.sites) {
      const r = s.root_v;
      if (r && r !== '/' && (path === r || path.startsWith(r + '/')) && (!best || r.length > best.root_v.length)) best = s;
    }
    let project = '', rel = path;
    if (best) { project = `site:${best.id}`; rel = path.slice(best.root_v.length).replace(/^\//, '') || '.'; } else if (!isAdmin()) { project = 'home'; rel = path.replace(/^\//, ''); }
    if (project) sessionStorage.setItem('cc-project', project);
    sessionStorage.setItem('cc-prefill', `Please look at the file \`${rel}\`${!project ? ` (server path ${path})` : ''} and explain what it does. Point out any bugs or security problems you notice.`);
    ED.minimize();
    location.hash = 'claude';
  }

  function versionsDialog(path, after) {
    const m = modal({title: `Versions of ${baseOf(path)}`, wide: true, cancelText: 'Close', body: '<div class="fm-vers">Loading…</div>'});
    const box = $('.fm-vers', m.root);
    const draw = async () => {
      const vs = await GET('/api/files/versions?path=' + enc(path)).catch(() => []);
      box.innerHTML = vs.length ? `<p class="muted" style="margin-top:0">The last 10 saves made in the editor are kept. Restoring keeps the current content as a new version.</p>
        <div class="fm-vlist">${vs.map((v) => `<div class="fm-vrow"><span>${ic('clock')}${fmtTime(v.created)}</span><span class="muted">${fmtBytes(v.size)}</span>
          <span class="acts"><button class="link" data-diff="${v.id}">Compare with current</button><button class="link" data-res="${v.id}">Restore</button></span></div>`).join('')}</div><div class="fm-vout"></div>`
        : empty('clock', 'No saved versions yet. Versions are created every time you save this file in the editor.');
    };
    box.onclick = async (e) => {
      const b = e.target.closest('[data-diff],[data-res]'); if (!b) return;
      if (b.dataset.diff) { const d = await GET(`/api/files/version/diff?path=${enc(path)}&id=${b.dataset.diff}`); $('.fm-vout', box).innerHTML = diffHtml(d.diff); }
      if (b.dataset.res && await confirmBox('Restore this version? The current content is kept as a version too.', 'Restore')) {
        const j = await POST('/api/files/version/restore', {path, id: +b.dataset.res}); toast(j.msg); m.close(); after && after();
      }
    };
    draw();
  }

  // ------------------------------------------------------------------ code editor (Monaco, textarea fallback)
  let monacoP = null;
  function loadMonaco() {
    if (monacoP) return monacoP;
    monacoP = new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error('timeout')), 15000);
      const s = document.createElement('script');
      s.src = MONACO + '/loader.js'; s.crossOrigin = 'anonymous';
      s.onerror = () => { clearTimeout(t); rej(new Error('load failed')); };
      s.onload = () => {
        try {
          // a blob: worker (the panel CSP allows worker-src blob:) that pulls the worker code from the CDN
          let wurl = '';
          window.MonacoEnvironment = {getWorkerUrl: () => wurl || (wurl = URL.createObjectURL(new Blob([`self.MonacoEnvironment={baseUrl:'${MONACO}/../'};importScripts('${MONACO}/base/worker/workerMain.js');`], {type: 'text/javascript'})))};
          window.require.config({paths: {vs: MONACO}});
          window.require(['vs/editor/editor.main'], () => {
            clearTimeout(t);
            // keep later UMD scripts from registering as AMD modules
            try { if (window.define) delete window.define.amd; } catch (e) { /* ignore */ }
            res(window.monaco);
          }, (e) => { clearTimeout(t); rej(e); });
        } catch (e) { clearTimeout(t); rej(e); }
      };
      document.head.appendChild(s);
    }).catch((e) => { monacoP = Promise.reject(e); monacoP.catch(() => {}); throw e; });
    return monacoP;
  }
  const light = () => document.documentElement.dataset.tone === 'light';

  const ED = {
    root: null, files: [], cur: -1, mon: null, editor: null, ta: null, fallback: false, pill: null,
    dirty(f) { return this.mon ? f.model.getAlternativeVersionId() !== f.saved : f.text !== f.savedText; },
    anyDirty() { return this.files.some((f) => this.dirty(f)); },
    value(f) { return this.mon ? f.model.getValue() : f.text; },
    async open(path) {
      addRecent(path);
      const have = this.files.findIndex((f) => f.path === path);
      this.ui();
      if (have >= 0) { this.show(have); return; }
      const d = await GET('/api/files/read?path=' + enc(path));
      if (this.mon === null && !this.fallback) {
        $('.fm-ed-body', this.root).innerHTML = `<div class="fm-ed-load">${ic('code')}Loading editor…</div>`;
        try { this.mon = await loadMonaco(); this.mkMonaco(); } catch (e) { this.fallback = true; this.mon = null; this.mkFallback(); toast('Code editor could not load - using the basic editor', true); }
      }
      const f = {path: d.path, hash: d.hash, writable: d.writable};
      if (this.mon) {
        const uri = this.mon.Uri.from({scheme: 'file', path: '/' + Math.random().toString(36).slice(2) + d.path});
        f.model = this.mon.editor.createModel(d.content, undefined, uri);
        f.saved = f.model.getAlternativeVersionId();
        f.model.onDidChangeContent(() => this.tabs());
        f.view = null;
      } else { f.text = d.content; f.savedText = d.content; }
      this.files.push(f);
      this.show(this.files.length - 1);
    },
    ui() {
      if (this.root) { this.root.hidden = false; if (this.pill) this.pill.hidden = true; document.body.classList.add('fm-ed-open'); return; }
      const r = document.createElement('div');
      r.className = 'fm-ed';
      r.innerHTML = `<div class="fm-ed-h"><div class="fm-ed-tabs"></div>
          <div class="fm-ed-acts"><button class="btn sm primary" data-a="save" title="Save (Ctrl+S)">${ic('save')}<span>Save</span></button>
          <button class="btn sm" data-a="find" title="Find (Ctrl+F)">${ic('search')}<span>Find</span></button>
          <button class="btn sm" data-a="replace" title="Replace (Ctrl+H)">${ic('refresh')}<span>Replace</span></button>
          <button class="btn sm" data-a="wrap" title="Toggle word wrap">${ic('list')}<span>Wrap</span></button>
          <button class="btn sm" data-a="versions" title="Saved versions">${ic('clock')}<span>Versions</span></button>
          <button class="btn sm" data-a="claude" title="Ask Claude about this file">${ic('spark')}<span>Ask Claude</span></button>
          <button class="btn sm" data-a="min" title="Minimise (keeps your files open)">${ic('minimize')}</button>
          <button class="btn sm" data-a="close" title="Close editor">${ic('x')}</button></div></div>
        <div class="fm-ed-find" hidden><input data-f="q" placeholder="Find"><input data-f="r" placeholder="Replace with"><button class="btn sm" data-a="fnext">Next</button>
          <button class="btn sm" data-a="frep">Replace</button><button class="btn sm" data-a="fall">Replace all</button><label class="chk"><input type="checkbox" data-f="case"> Match case</label><span class="sp"></span><button class="btn sm" data-a="fclose">${ic('x')}</button></div>
        <div class="fm-ed-body"></div><div class="fm-ed-st"><span data-s="path"></span><span class="sp"></span><span data-s="pos"></span><span data-s="state"></span></div>`;
      document.body.appendChild(r);
      this.root = r;
      document.body.classList.add('fm-ed-open');
      r.addEventListener('click', (e) => {
        const b = e.target.closest('[data-a]'); if (b) return this.act(b.dataset.a);
        const t = e.target.closest('[data-t]'); if (!t) return;
        if (e.target.closest('[data-tx]')) this.close(+t.dataset.t); else this.show(+t.dataset.t);
      });
      r.addEventListener('auxclick', (e) => { const t = e.target.closest('[data-t]'); if (t && e.button === 1) this.close(+t.dataset.t); });
      r.addEventListener('keydown', (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); this.save(); }
        if (this.fallback && (e.ctrlKey || e.metaKey) && ['f', 'h'].includes(e.key.toLowerCase())) { e.preventDefault(); this.act('find'); }
        if (e.key === 'Escape' && !$('.modal-bg')) { if (!$('.fm-ed-find', r).hidden) this.act('fclose'); }
      });
      window.addEventListener('beforeunload', (e) => { if (this.anyDirty()) { e.preventDefault(); e.returnValue = ''; } });
      window.addEventListener('hashchange', () => { if (this.root && !this.root.hidden) this.minimize(); });
    },
    mkMonaco() {
      const body = $('.fm-ed-body', this.root); body.innerHTML = '';
      this.mon.editor.defineTheme('eclat-dark', {base: 'vs-dark', inherit: true, rules: [], colors: {'editor.background': '#050507', 'editorGutter.background': '#050507'}});
      this.editor = this.mon.editor.create(body, {theme: light() ? 'vs' : 'eclat-dark', automaticLayout: true, fontSize: 13, minimap: {enabled: !narrow()},
        fontFamily: 'JetBrains Mono, ui-monospace, Consolas, monospace', scrollBeyondLastLine: false, wordWrap: 'off', tabSize: 4, renderWhitespace: 'selection'});
      this.editor.addCommand(this.mon.KeyMod.CtrlCmd | this.mon.KeyCode.KeyS, () => this.save());
      this.editor.onDidChangeCursorPosition((e) => { $('[data-s=pos]', this.root).textContent = `Ln ${e.position.lineNumber}, Col ${e.position.column}`; });
    },
    mkFallback() {
      const body = $('.fm-ed-body', this.root);
      body.innerHTML = `<div class="fm-ta"><pre class="fm-ta-g"></pre><textarea class="code" spellcheck="false" wrap="off"></textarea></div>`;
      const ta = $('textarea', body), g = $('.fm-ta-g', body);
      this.ta = ta;
      const gut = () => { const n = ta.value.split('\n').length; if (+g.dataset.n !== n) { g.dataset.n = n; g.textContent = Array.from({length: n}, (_, i) => i + 1).join('\n'); } g.scrollTop = ta.scrollTop; };
      ta.addEventListener('input', () => { const f = this.files[this.cur]; if (f) { f.text = ta.value; this.tabs(); } gut(); });
      ta.addEventListener('scroll', () => { g.scrollTop = ta.scrollTop; });
      ta.addEventListener('keyup', () => { const v = ta.value.slice(0, ta.selectionStart).split('\n'); $('[data-s=pos]', this.root).textContent = `Ln ${v.length}, Col ${v[v.length - 1].length + 1}`; });
      ta.addEventListener('keydown', (e) => { if (e.key === 'Tab') { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText('    ', s, ta.selectionEnd, 'end'); ta.dispatchEvent(new Event('input')); } });
      this.gutter = gut;
    },
    show(i) {
      const prev = this.files[this.cur];
      if (this.mon && prev && this.editor) prev.view = this.editor.saveViewState();
      this.cur = i;
      const f = this.files[i]; if (!f) return;
      if (this.mon) { this.editor.setModel(f.model); if (f.view) this.editor.restoreViewState(f.view); this.editor.focus(); } else { this.ta.value = f.text; this.gutter(); this.ta.focus(); }
      $('[data-s=path]', this.root).textContent = f.path + (f.writable === false ? '  (read only for the panel)' : '');
      this.tabs();
    },
    tabs() {
      if (!this.root) return;
      $('.fm-ed-tabs', this.root).innerHTML = this.files.map((f, i) => `<div class="fm-ed-tab ${i === this.cur ? 'on' : ''} ${this.dirty(f) ? 'dirty' : ''}" data-t="${i}" title="${esc(f.path)}">
        <span>${esc(baseOf(f.path))}</span><i class="dot"></i><button data-tx aria-label="Close tab">${ic('x')}</button></div>`).join('');
      const f = this.files[this.cur];
      $('[data-s=state]', this.root).textContent = f ? (this.dirty(f) ? 'Unsaved changes' : 'Saved') : '';
      if (this.pill) this.pill.querySelector('span').textContent = `Editor · ${this.files.length} file${this.files.length === 1 ? '' : 's'}${this.anyDirty() ? ' · unsaved' : ''}`;
    },
    async save(force) {
      const f = this.files[this.cur]; if (!f) return;
      const content = this.value(f);
      const j = await rawPost('/api/files/save', {path: f.path, content, hash: f.hash, force: !!force});
      if (j.conflict) return this.conflict(f, content);
      if (!j.status) return toast(j.msg, true);
      f.hash = j.data.hash;
      if (this.mon) f.saved = f.model.getAlternativeVersionId(); else f.savedText = content;
      this.tabs(); toast('Saved'); refreshIf(parentOf(f.path));
    },
    conflict(f, mine) {
      const m = modal({title: 'File changed on disk', wide: true, footer: false, body: `<p style="margin-top:0">Someone (or something) changed <b>${esc(f.path)}</b> after you opened it. Saving now would overwrite those changes.</p>
        <div class="toolbar"><button class="btn" data-c="diff">${ic('columns')}Show differences</button><button class="btn" data-c="reload">${ic('undo')}Load the disk version</button>
        <button class="btn danger" data-c="force">${ic('save')}Overwrite with mine</button><span class="sp"></span><button class="btn" data-c="x">Cancel</button></div><div class="fm-cout"></div>`});
      m.root.onclick = async (e) => {
        const b = e.target.closest('[data-c]'); if (!b) return;
        const c = b.dataset.c;
        if (c === 'x') m.close();
        if (c === 'diff') { const d = await GET('/api/files/read?path=' + enc(f.path)); $('.fm-cout', m.root).innerHTML = diffHtml(lineDiff(d.content, mine)); }
        if (c === 'force') { m.close(); this.save(true); }
        if (c === 'reload') {
          const d = await GET('/api/files/read?path=' + enc(f.path)); f.hash = d.hash;
          if (this.mon) { f.model.setValue(d.content); f.saved = f.model.getAlternativeVersionId(); } else { f.text = d.content; f.savedText = d.content; this.ta.value = d.content; this.gutter(); }
          this.tabs(); m.close();
        }
      };
    },
    async close(i) {
      const f = this.files[i]; if (!f) return;
      if (this.dirty(f) && !await confirmBox(`Discard unsaved changes to <b>${esc(baseOf(f.path))}</b>?`, 'Discard')) return;
      if (f.model) f.model.dispose();
      this.files.splice(i, 1);
      if (!this.files.length) { this.cur = -1; this.hide(); return; }
      this.cur = -1; this.show(Math.min(i, this.files.length - 1));
    },
    hide() {
      if (!this.root) return;
      this.root.hidden = true; document.body.classList.remove('fm-ed-open');
      if (this.pill) this.pill.hidden = true;
    },
    minimize() {
      if (!this.root || this.root.hidden) return;
      this.root.hidden = true; document.body.classList.remove('fm-ed-open');
      if (!this.files.length) return;
      if (!this.pill) {
        this.pill = document.createElement('button');
        this.pill.className = 'fm-ed-pill'; this.pill.innerHTML = `${ic('code')}<span></span>`;
        this.pill.onclick = () => { this.ui(); this.show(this.cur); };
        document.body.appendChild(this.pill);
      }
      this.pill.hidden = false; this.tabs();
    },
    async act(a) {
      const f = this.files[this.cur];
      if (a === 'save') return this.save();
      if (a === 'min') return this.minimize();
      if (a === 'close') {
        const dirty = this.files.filter((x) => this.dirty(x));
        if (dirty.length && !await confirmBox(`Discard unsaved changes in ${dirty.length} file(s)?`, 'Discard')) return;
        this.files.forEach((x) => x.model && x.model.dispose()); this.files = []; this.cur = -1; this.hide(); return;
      }
      if (a === 'wrap') {
        if (this.mon) { const on = this.editor.getOption(this.mon.editor.EditorOption.wordWrap) !== 'on'; this.editor.updateOptions({wordWrap: on ? 'on' : 'off'}); } else this.ta.wrap = this.ta.wrap === 'off' ? 'soft' : 'off';
        return;
      }
      if (!f) return;
      if (a === 'versions') return versionsDialog(f.path, async () => {
        const d = await GET('/api/files/read?path=' + enc(f.path)); f.hash = d.hash;
        if (this.mon) { f.model.setValue(d.content); f.saved = f.model.getAlternativeVersionId(); } else { f.text = f.savedText = d.content; this.ta.value = d.content; this.gutter(); }
        this.tabs();
      });
      if (a === 'claude') { if (this.dirty(f)) toast('Tip: save first so Claude sees your latest changes'); return askClaude(f.path); }
      if (this.mon && (a === 'find' || a === 'replace')) { this.editor.focus(); this.editor.getAction(a === 'find' ? 'actions.find' : 'editor.action.startFindReplaceAction').run(); return; }
      const bar = $('.fm-ed-find', this.root), q = $('[data-f=q]', bar), rp = $('[data-f=r]', bar);
      if (a === 'find' || a === 'replace') { bar.hidden = false; rp.hidden = false; q.focus(); return; }
      if (a === 'fclose') { bar.hidden = true; this.ta.focus(); return; }
      const cs = $('[data-f=case]', bar).checked, ta = this.ta, needle = q.value; if (!needle) return;
      const norm = (s) => cs ? s : s.toLowerCase();
      if (a === 'fnext' || a === 'frep') {
        if (a === 'frep' && norm(ta.value.slice(ta.selectionStart, ta.selectionEnd)) === norm(needle)) { ta.setRangeText(rp.value, ta.selectionStart, ta.selectionEnd, 'end'); ta.dispatchEvent(new Event('input')); }
        let at = norm(ta.value).indexOf(norm(needle), ta.selectionEnd); if (at < 0) at = norm(ta.value).indexOf(norm(needle));
        if (at < 0) return toast('Not found', true);
        ta.focus(); ta.setSelectionRange(at, at + needle.length);
        ta.scrollTop = Math.max(0, (ta.value.slice(0, at).split('\n').length - 5) * 20.8);
      }
      if (a === 'fall') {
        const re = new RegExp(needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), cs ? 'g' : 'gi'); const n = (ta.value.match(re) || []).length;
        ta.value = ta.value.replace(re, () => rp.value); ta.dispatchEvent(new Event('input')); toast(`Replaced ${n} match(es)`);
      }
    },
  };
  window.EclatEditor = ED;   // other views may open files: EclatEditor.open('/path')

  // ------------------------------------------------------------------ uploads (chunked, resumable, cancellable)
  const UP = {jobs: [], running: 0, max: 3, panel: null, seq: 0};
  function upPanel() {
    if (UP.panel) { UP.panel.hidden = false; return UP.panel; }
    const p = document.createElement('div');
    p.className = 'fm-up';
    p.innerHTML = `<div class="fm-up-h"><b>Uploads</b><span class="sp"></span><button class="link" data-u="clear">Clear finished</button><button class="fm-x" data-u="hide" aria-label="Hide">${ic('x')}</button></div><div class="fm-up-l"></div>`;
    p.onclick = (e) => {
      const b = e.target.closest('[data-u],[data-cancel]'); if (!b) return;
      if (b.dataset.cancel) return cancelJob(UP.jobs.find((j) => j.id === +b.dataset.cancel));
      if (b.dataset.u === 'clear') { UP.jobs = UP.jobs.filter((j) => ['queued', 'up'].includes(j.state)); drawUp(); }
      if (b.dataset.u === 'hide') { if (UP.jobs.some((j) => ['queued', 'up'].includes(j.state))) return toast('Uploads still running - cancel them first', true); p.hidden = true; }
    };
    document.body.appendChild(p);
    UP.panel = p;
    return p;
  }
  let upRaf = 0;
  function drawUp() {
    if (upRaf) return;
    upRaf = requestAnimationFrame(() => {
      upRaf = 0;
      const p = upPanel(), act = UP.jobs.filter((j) => ['queued', 'up'].includes(j.state)).length;
      $('.fm-up-h b', p).textContent = act ? `Uploading ${act} file${act === 1 ? '' : 's'}` : 'Uploads';
      $('.fm-up-l', p).innerHTML = UP.jobs.slice(-200).reverse().map((j) => {
        const pct = j.file.size ? Math.floor(j.sent / j.file.size * 100) : (j.state === 'done' ? 100 : 0);
        const st = {queued: 'Waiting', up: `${pct}% · ${fmtBytes(j.sent)} of ${fmtBytes(j.file.size)}${j.speed ? ` · ${fmtBytes(j.speed)}/s` : ''}`, done: j.note || 'Done', err: j.note || 'Failed', cancel: 'Cancelled'}[j.state];
        return `<div class="fm-up-it ${j.state}"><div class="fm-up-n"><span title="${esc(j.dir + '/' + j.rel)}">${esc(j.rel)}</span>
          ${['queued', 'up'].includes(j.state) ? `<button class="fm-x" data-cancel="${j.id}" aria-label="Cancel">${ic('x')}</button>` : ''}</div>
          <div class="fm-up-b"><i style="width:${j.state === 'done' ? 100 : pct}%"></i></div><small>${esc(st)}</small></div>`;
      }).join('');
    });
  }
  function enqueue(dir, entries, conflict) {
    if (!entries.length) return;
    entries.forEach(({file, rel}) => UP.jobs.push({id: ++UP.seq, dir, file, rel: rel || file.name, conflict, sent: 0, state: 'queued'}));
    drawUp(); pump();
  }
  function pump() {
    while (UP.running < UP.max) {
      const j = UP.jobs.find((x) => x.state === 'queued'); if (!j) break;
      UP.running++; j.state = 'up';
      runJob(j).catch((e) => { if (j.state !== 'cancel') { j.state = 'err'; j.note = e.message || 'Failed'; } })
        .finally(() => { UP.running--; drawUp(); pump(); clearTimeout(UP.rt); UP.rt = setTimeout(() => refreshIf(j.dir), 700); });
    }
  }
  function chunkXhr(j, off, blob) {
    return new Promise((res, rej) => {
      const x = new XMLHttpRequest(); j.xhr = x;
      const t0 = performance.now();
      x.open('POST', `/api/files/upload/chunk?id=${j.upid}&offset=${off}`);
      x.setRequestHeader('X-Requested-With', 'EclatPanel'); x.setRequestHeader('Content-Type', 'application/octet-stream');
      x.upload.onprogress = (e) => { j.sent = off + e.loaded; const dt = (performance.now() - t0) / 1000; if (dt > 0.3) j.speed = e.loaded / dt; drawUp(); };
      x.onload = () => { let r; try { r = JSON.parse(x.responseText); } catch (e) { return rej(new Error(`Server error (${x.status})`)); } if (x.status === 401) location.href = '/'; return r.status ? res(r.data) : rej(Object.assign(new Error(r.msg), {fatal: true})); };
      x.onerror = () => rej(new Error('Network error'));
      x.onabort = () => rej(new Error('Cancelled'));
      x.send(blob);
    });
  }
  async function runJob(j) {
    const key = 'up:' + [j.dir, j.rel, j.file.size, j.file.lastModified].join('|');
    const r = await rawPost('/api/files/upload/init', {dir: j.dir, name: j.rel, size: j.file.size, conflict: j.conflict, id: LS.get(key, undefined)});
    if (!r.status) throw new Error(r.msg);
    if (r.data.skipped) { j.state = 'done'; j.note = 'Skipped (already exists)'; return; }
    j.upid = r.data.id; LS.set(key, j.upid);
    let off = r.data.received, tries = 0;
    const cs = r.data.chunk || (8 << 20);
    j.sent = off;
    while (off < j.file.size) {
      if (j.state === 'cancel') return;
      try {
        const d = await chunkXhr(j, off, j.file.slice(off, off + cs));
        off = d.received; j.sent = off; tries = 0;
      } catch (e) {
        if (j.state === 'cancel') return;
        if (e.fatal || ++tries > 4) throw e;
        await new Promise((ok) => setTimeout(ok, 1000 * tries));
        const s = await GET(`/api/files/upload/status?id=${j.upid}`).catch(() => null);
        if (s) off = s.received;
      }
      drawUp();
    }
    const f = await rawPost('/api/files/upload/finish', {id: j.upid});
    LS.del(key);
    if (!f.status) throw new Error(f.msg);
    j.state = 'done'; j.note = f.data && f.data.skipped ? 'Skipped (already exists)' : 'Done';
  }
  function cancelJob(j) {
    if (!j || !['queued', 'up'].includes(j.state)) return;
    const was = j.state; j.state = 'cancel';
    if (j.xhr) j.xhr.abort();
    if (was === 'up' && j.upid) { POST('/api/files/upload/cancel', {id: j.upid}).catch(() => {}); LS.del('up:' + [j.dir, j.rel, j.file.size, j.file.lastModified].join('|')); }
    drawUp();
  }
  async function walkEntry(entry, prefix, out) {
    if (entry.isFile) { const file = await new Promise((res, rej) => entry.file(res, rej)); out.push({file, rel: prefix + file.name}); return; }
    if (!entry.isDirectory) return;
    const rd = entry.createReader();
    for (;;) {
      const batch = await new Promise((res, rej) => rd.readEntries(res, rej));
      if (!batch.length) break;
      for (const e of batch) await walkEntry(e, prefix + entry.name + '/', out);
    }
  }
  async function droppedEntries(dt) {
    const items = [...(dt.items || [])].filter((i) => i.kind === 'file');
    const ents = items.map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null));
    if (ents.length && ents.every(Boolean)) { const out = []; for (const e of ents) await walkEntry(e, '', out); return out; }
    return [...dt.files].map((file) => ({file, rel: file.name}));
  }
  window.addEventListener('beforeunload', (e) => { if (UP.jobs.some((j) => j.state === 'up')) { e.preventDefault(); e.returnValue = ''; } });

  // ------------------------------------------------------------------ markdown (escaped first, so no HTML gets through)
  function md(src) {
    const blocks = [], out = [];
    src = String(src).replace(/\r\n?/g, '\n').replace(/```[^\n]*\n([\s\S]*?)```/g, (_, c) => { blocks.push(`<pre class="log">${esc(c)}</pre>`); return `\u0000${blocks.length - 1}\u0000`; });
    const inline = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/(^|\W)\*([^*]+)\*/g, '$1<i>$2</i>')
      .replace(/!?\[([^\]]*)\]\(([^)\s]+)[^)]*\)/g, (m, t, u) => { const url = u.replace(/&amp;/g, '&'); return /^(https?:\/\/|#|\/(?!\/)|\.{0,2}\/|[\w-]+\.)/i.test(url) && !/^\s*javascript:/i.test(url) ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${t || esc(url)}</a>` : t; });
    let list = null, para = [];
    const flush = () => { if (para.length) { out.push(`<p>${para.map(inline).join(' ')}</p>`); para = []; } if (list) { out.push(`</${list}>`); list = null; } };
    for (const line of src.split('\n')) {
      let m;
      if (/^\u0000\d+\u0000$/.test(line.trim())) { flush(); out.push(blocks[+line.trim().slice(1, -1)]); continue; }
      if (!line.trim()) { flush(); continue; }
      if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) { flush(); out.push(`<h${m[1].length + 1 > 6 ? 6 : m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1 > 6 ? 6 : m[1].length + 1}>`); continue; }
      if (/^(\*{3,}|-{3,}|_{3,})$/.test(line.trim())) { flush(); out.push('<hr>'); continue; }
      if ((m = /^>\s?(.*)$/.exec(line))) { flush(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); continue; }
      if ((m = /^\s*([-*+]|\d+\.)\s+(.*)$/.exec(line))) {
        const t = /\d/.test(m[1]) ? 'ol' : 'ul';
        if (para.length) { out.push(`<p>${para.map(inline).join(' ')}</p>`); para = []; }
        if (list !== t) { if (list) out.push(`</${list}>`); out.push(`<${t}>`); list = t; }
        out.push(`<li>${inline(m[2])}</li>`); continue;
      }
      if (list) { out.push(`</${list}>`); list = null; }
      para.push(line);
    }
    flush();
    return out.join('');
  }

  // ------------------------------------------------------------------ the view
  views.files = async (el) => {
    FM.info = FM.info || await GET('/api/files/info').catch(() => ({admin: isAdmin(), pillow: false, sevenzip: false}));
    FM.sites = null;
    const info = FM.info;
    let tabs = SS.get('tabs', null);
    if (!Array.isArray(tabs) || !tabs.length) tabs = [{path: '/'}];
    let active = Math.min(SS.get('tab', 0), tabs.length - 1);
    const hand = sessionStorage.getItem('fm_path');     // set by Websites > root folder link
    if (hand && hand !== tabs[active].path) tabs[active].path = hand;
    const S = {path: tabs[active].path, items: [], sel: new Set(), anchor: null, focus: null, view: LS.get('view', 'list'),
      sort: LS.get('sort', {k: 'name', d: 1}), hidden: LS.get('hidden', false), filter: '', search: null, tree: new Map(), open: new Set(LS.get('treeopen', ['/'])), disk: null};

    el.innerHTML = `<div class="fm">
      <div class="fm-tabs" id="fmtabs"></div>
      <div class="fm-bar">
        <button class="fm-ib" data-act="side" title="Folders">${ic('sidebar')}</button>
        <button class="fm-ib" data-act="up" title="Up one folder (Backspace)">${ic('up')}</button>
        <button class="fm-ib" data-act="refresh" title="Refresh">${ic('refresh')}</button>
        <div class="fm-crumbs" id="fmcr" title="Click empty space to type a path"></div>
        <div class="fm-search">${ic('search')}<input id="fmq" placeholder="Filter, or Enter to search sub folders" autocomplete="off">
          <select id="fmqm" title="Search mode"><option value="name">Names</option><option value="content">Contents</option></select></div>
      </div>
      <div class="fm-tools" id="fmtools">
        <div class="dd" id="fmnew"><button class="btn primary sm" data-dd>${ic('plus')}New</button><div class="dd-menu">
          <button data-act="newfile">${ic('fileplus')}File</button><button data-act="newdir">${ic('folderplus')}Folder</button></div></div>
        <div class="dd" id="fmupl"><button class="btn sm" data-dd>${ic('upload')}Upload</button><div class="dd-menu">
          <button data-act="upfiles">${ic('file')}Files</button><button data-act="updir">${ic('folder')}Folder</button><button data-act="upurl">${ic('link')}From URL</button>
          <div class="fm-ddsep"></div><label class="fm-ddopt">If a file exists<select id="fmconf"><option value="rename">Keep both</option><option value="overwrite">Replace</option><option value="skip">Skip</option></select></label></div></div>
        <span class="fm-sep"></span>
        <button class="btn sm" data-act="copy" data-need="1" title="Copy (Ctrl+C)">${ic('copy')}<span>Copy</span></button>
        <button class="btn sm" data-act="cut" data-need="1" title="Cut (Ctrl+X)">${ic('cut')}<span>Cut</span></button>
        <button class="btn sm" data-act="paste" id="fmpaste" title="Paste (Ctrl+V)">${ic('paste')}<span>Paste</span></button>
        <button class="btn sm" data-act="rename" data-need="one" title="Rename (F2)">${ic('pencil')}<span>Rename</span></button>
        <button class="btn sm" data-act="compress" data-need="1">${ic('archive')}<span>Compress</span></button>
        <button class="btn sm" data-act="perms" data-need="1">${ic('lock')}<span>Permissions</span></button>
        <button class="btn sm" data-act="share" data-need="one">${ic('link')}<span>Share</span></button>
        <button class="btn sm danger" data-act="trash" data-need="1" title="Move to trash (Del)">${ic('trash')}<span>Delete</span></button>
        <div class="dd" id="fmmore"><button class="btn sm" data-dd>${ic('dots')}<span>More</span></button><div class="dd-menu">
          <button data-act="compare" data-need="two">${ic('columns')}Compare two files</button><button data-act="props" data-need="one">${ic('info')}Properties and checksum</button>
          <button data-act="dupes">${ic('copy')}Find duplicate files</button><button data-act="shares">${ic('link')}Shared links</button>
          <button data-act="bookmark">${ic('star')}Bookmark this folder</button><button data-act="trashview">${ic('trash')}Open trash</button></div></div>
        <span class="sp"></span>
        <label class="chk fm-hid"><input type="checkbox" id="fmhid"> Hidden</label>
        <select id="fmsort" class="fm-sort" title="Sort by"><option value="name">Name</option><option value="size">Size</option><option value="mtime">Modified</option><option value="type">Type</option></select>
        <div class="pills fm-vt"><button data-view="list" title="List view">${ic('list')}</button><button data-view="grid" title="Grid view">${ic('grid')}</button></div>
      </div>
      <div class="fm-body"><aside class="fm-side" id="fmside"></aside><div class="fm-scrim" data-act="side"></div>
        <main class="fm-main card" id="fmmain" tabindex="0"><div class="fm-list" id="fmlist"></div><div class="fm-drop">${ic('upload')}<b>Drop files or folders to upload</b></div></main></div>
      <div class="fm-status" id="fmst"></div>
      <div class="fm-mbar" id="fmmbar"></div>
      <input type="file" id="fmf" multiple hidden><input type="file" id="fmd" webkitdirectory multiple hidden>
    </div>`;
    const root = $('.fm', el), main = $('#fmmain', el), list = $('#fmlist', el);
    list.addEventListener('error', (e) => { if (e.target.tagName === 'IMG') e.target.outerHTML = ic('image'); }, true);
    $('#fmhid', el).checked = S.hidden; $('#fmsort', el).value = S.sort.k; $('#fmconf', el).value = LS.get('conflict', 'rename');

    // ---------------- data
    const cur = () => tabs[active];
    const saveTabs = () => { SS.set('tabs', tabs.map((t) => ({path: t.path}))); SS.set('tab', active); };
    const itemPath = (f) => f.path || jp(S.path, f.name);
    const byPath = (p) => S.items.find((f) => itemPath(f) === p);
    const selItems = () => S.items.filter((f) => S.sel.has(itemPath(f)));
    function visible() {
      const q = S.search ? '' : S.filter.toLowerCase();
      const v = S.items.filter((f) => (S.hidden || !f.name.startsWith('.') || S.search) && (!q || f.name.toLowerCase().includes(q)));
      const {k, d} = S.sort;
      const cmp = {name: (a, b) => a.name.localeCompare(b.name, undefined, {numeric: true, sensitivity: 'base'}), size: (a, b) => a.size - b.size,
        mtime: (a, b) => a.mtime - b.mtime, type: (a, b) => extOf(a.name).localeCompare(extOf(b.name)) || a.name.localeCompare(b.name)}[k];
      return v.sort((a, b) => (b.dir - a.dir) || cmp(a, b) * d);
    }

    async function load(p = S.path, keep) {
      const d = await GET('/api/files/list?path=' + enc(p));
      const same = d.path === S.path;
      S.path = d.path; S.items = d.items; S.disk = d.disk; S.search = null; S.truncated = d.truncated;
      if (!same) { S.filter = ''; $('#fmq', el).value = ''; }
      if (!(keep && same)) { S.sel.clear(); S.anchor = null; S.focus = null; } else { const have = new Set(S.items.map(itemPath)); [...S.sel].forEach((x) => have.has(x) || S.sel.delete(x)); }
      cur().path = S.path; saveTabs(); sessionStorage.setItem('fm_path', S.path);
      draw(); drawTabs(); drawCrumbs(); expandTo(S.path);
    }
    FM.refresh = (dir) => { if (!dir || dir === S.path || parentOf(dir) === S.path || dir.startsWith(S.path + '/')) load(S.path, true).catch(() => {}); };
    onLeave(() => { FM.refresh = null; closeMenu(); document.removeEventListener('keydown', onKey); document.removeEventListener('click', docClick); });

    // ---------------- rendering
    function draw() {
      const v = visible();
      root.classList.toggle('grid', S.view === 'grid');
      $$('[data-view]', el).forEach((b) => b.classList.toggle('on', b.dataset.view === S.view));
      const head = S.search ? `<div class="fm-res"><button class="btn sm" data-act="endsearch">${ic('chevl')}Back to folder</button><span>${S.search.results.length} result(s) for <b>${esc(S.search.q)}</b> in ${esc(S.path)}${S.search.partial ? ' (stopped early - refine the search)' : ''}</span></div>` : '';
      const arrow = (k) => S.sort.k === k ? `<i class="fm-ar">${ic(S.sort.d > 0 ? 'up' : 'down')}</i>` : '';
      if (!v.length) {
        list.innerHTML = head + empty(S.search ? 'search' : 'folder', S.search ? 'Nothing found' : (S.filter ? 'No matches' : 'This folder is empty. Drop files here to upload.'));
      } else if (S.view === 'grid') {
        list.innerHTML = head + `<div class="fm-grid">${v.map((f) => {
          const p = itemPath(f), k = kindOf(f), on = S.sel.has(p);
          const th = k === 'image' && f.size < 40 * 1024 * 1024 ? `<img loading="lazy" alt="" src="/api/files/thumb?path=${enc(p)}&t=${f.mtime}">` : ic(KIND_ICON[k]);
          return `<div class="fm-cell ${on ? 'on' : ''} ${f.name.startsWith('.') ? 'hid' : ''} ${S.focus === p ? 'focus' : ''}" data-p="${esc(p)}" data-dir="${f.dir ? 1 : 0}" draggable="true">
            <input type="checkbox" class="fm-ck" ${on ? 'checked' : ''} tabindex="-1" aria-label="Select"><div class="fm-th k-${k}">${th}</div>
            <div class="fm-cn" title="${esc(f.name)}">${esc(f.name)}</div><small>${f.dir ? '' : fmtBytes(f.size)}</small></div>`;
        }).join('')}</div>`;
      } else {
        list.innerHTML = head + `<div class="fm-row fm-hd"><span class="fm-c0"><input type="checkbox" class="fm-all" ${v.length && v.every((f) => S.sel.has(itemPath(f))) ? 'checked' : ''} aria-label="Select all"></span>
          <span class="fm-c1" data-sort="name">Name${arrow('name')}</span><span class="fm-c2" data-sort="size">Size${arrow('size')}</span><span class="fm-c3" data-sort="mtime">Modified${arrow('mtime')}</span>
          <span class="fm-c4">Permissions</span><span class="fm-c5">Owner</span></div>` + v.map((f) => {
          const p = itemPath(f), k = kindOf(f), on = S.sel.has(p);
          const hits = f.hits ? `<div class="fm-hits">${f.hits.map((h) => `<div><b>${h.line}</b> ${esc(h.text)}</div>`).join('')}</div>` : '';
          return `<div class="fm-row ${on ? 'on' : ''} ${f.name.startsWith('.') ? 'hid' : ''} ${S.focus === p ? 'focus' : ''}" data-p="${esc(p)}" data-dir="${f.dir ? 1 : 0}" draggable="true">
            <span class="fm-c0"><input type="checkbox" class="fm-ck" ${on ? 'checked' : ''} tabindex="-1" aria-label="Select"></span>
            <span class="fm-c1"><span class="fm-ic k-${k}">${ic(KIND_ICON[k])}</span><span class="fm-nm"><span class="fm-tx">${esc(S.search ? p : f.name)}</span>
              ${f.link ? `<span class="tag" title="Link to ${esc(f.target)}">link</span>` : ''}${hits}</span></span>
            <span class="fm-c2">${f.dir ? '' : fmtBytes(f.size)}</span><span class="fm-c3">${fmtTime(f.mtime)}</span>
            <span class="fm-c4"><code title="${f.mode || ''}">${f.mode ? fmtMode(f.mode) : ''}</code></span><span class="fm-c5">${esc(f.owner || '')}</span></div>`;
        }).join('');
      }
      drawState();
    }
    function drawState() {
      const v = visible(), sel = selItems(), n = sel.length;
      $$('[data-p]', list).forEach((r) => { const on = S.sel.has(r.dataset.p); r.classList.toggle('on', on); r.classList.toggle('focus', S.focus === r.dataset.p); const c = $('.fm-ck', r); if (c) c.checked = on; });
      const all = $('.fm-all', list); if (all) all.checked = v.length > 0 && v.every((f) => S.sel.has(itemPath(f)));
      $$('[data-need]', el).forEach((b) => { const nd = b.dataset.need; b.disabled = nd === '1' ? !n : nd === 'one' ? n !== 1 : nd === 'two' ? !(n === 2 && sel.every((f) => !f.dir)) : false; });
      $('#fmpaste', el).disabled = !FM.clip;
      const size = sel.reduce((a, f) => a + (f.dir ? 0 : f.size), 0);
      const q = info.quota_total ? ` · plan: ${fmtBytes(Math.max(0, info.quota_total - (info.quota_left || 0)))} of ${fmtBytes(info.quota_total)} used` : '';
      $('#fmst', el).innerHTML = `<span>${v.length} item${v.length === 1 ? '' : 's'}${S.truncated ? ' (first 10000 shown)' : ''}</span>${n ? `<span>${n} selected${size ? ` · ${fmtBytes(size)}` : ''}</span>` : ''}
        ${FM.clip ? `<span class="tag blue">${FM.clip.paths.length} ${FM.clip.move ? 'cut' : 'copied'}</span>` : ''}<span class="sp"></span><span class="muted">${S.disk ? `Free ${fmtBytes(S.disk.free)}` : ''}${q}</span>`;
      const mb = $('#fmmbar', el);
      mb.classList.toggle('show', n > 0 || !!FM.clip);
      mb.innerHTML = n ? `<button data-act="copy">${ic('copy')}<span>Copy</span></button><button data-act="cut">${ic('cut')}<span>Move</span></button>
        ${n === 1 ? `<button data-act="rename">${ic('pencil')}<span>Rename</span></button><button data-act="share">${ic('link')}<span>Share</span></button>` : `<button data-act="compress">${ic('archive')}<span>Zip</span></button>`}
        <button data-act="trash" class="red">${ic('trash')}<span>Delete</span></button><button data-act="menu">${ic('dots')}<span>More</span></button>`
        : FM.clip ? `<button data-act="paste">${ic('paste')}<span>Paste ${FM.clip.paths.length} here</span></button><button data-act="clearclip">${ic('x')}<span>Cancel</span></button>` : '';
    }
    function drawTabs() {
      $('#fmtabs', el).innerHTML = tabs.map((t, i) => `<div class="fm-tab ${i === active ? 'on' : ''}" data-tab="${i}" title="${esc(t.path)}">${ic('folder')}<span>${esc(baseOf(t.path))}</span>
        ${tabs.length > 1 ? `<button data-tabx="${i}" aria-label="Close tab">${ic('x')}</button>` : ''}</div>`).join('') + `<button class="fm-tab-new" data-act="newtab" title="New tab">${ic('plus')}</button>`;
    }
    function drawCrumbs() {
      const parts = S.path.split('/').filter(Boolean);
      $('#fmcr', el).innerHTML = `<a href="#" data-go="/" data-drop="/">${ic('hdd')}</a>` + parts.map((x, i) => {
        const p = '/' + parts.slice(0, i + 1).join('/');
        return `<span class="fm-cs">${ic('chev')}</span><a href="#" data-go="${esc(p)}" data-drop="${esc(p)}">${esc(x)}</a>`;
      }).join('') + `<span class="fm-cfill"></span>`;
    }
    function editCrumbs() {
      const cr = $('#fmcr', el);
      cr.innerHTML = `<input class="fm-pathin" value="${esc(S.path)}" spellcheck="false">`;
      const i = $('input', cr); i.focus(); i.select();
      let done = false;
      const end = (go) => { if (done) return; done = true; if (go) load(i.value.trim() || '/').catch(() => drawCrumbs()); else drawCrumbs(); };
      i.onkeydown = (e) => { if (e.key === 'Enter') end(true); if (e.key === 'Escape') end(false); e.stopPropagation(); };
      i.onblur = () => end(false);
    }

    // ---------------- sidebar: favourites, recent, tree
    async function treeLoad(p) { if (!S.tree.has(p)) { const d = await GET('/api/files/tree?path=' + enc(p)).catch(() => ({dirs: []})); S.tree.set(p, d.dirs); } return S.tree.get(p); }
    async function expandTo(p) {
      const parts = p.split('/').filter(Boolean);
      for (let i = 0; i <= parts.length; i++) { const q = '/' + parts.slice(0, i).join('/'); if (i < parts.length) S.open.add(q); await treeLoad(q); }
      drawSide();
    }
    function treeHtml(p, depth) {
      const kids = S.tree.get(p) || [];
      return kids.filter((d) => S.hidden || !d.name.startsWith('.')).map((d) => {
        const cp = jp(p, d.name), open = S.open.has(cp);
        return `<div class="fm-tn ${cp === S.path ? 'on' : ''}" data-tp="${esc(cp)}" data-drop="${esc(cp)}" style="--d:${depth}">
          <button class="fm-tw ${d.sub ? '' : 'none'} ${open ? 'open' : ''}" data-tw="${esc(cp)}" aria-label="Expand">${ic('chev')}</button>${ic('folder')}<span>${esc(d.name)}</span></div>
          ${open && S.tree.has(cp) ? treeHtml(cp, depth + 1) : ''}`;
      }).join('');
    }
    function drawSide() {
      const bm = LS.get('bm', []), rec = LS.get('recent', []);
      $('#fmside', el).innerHTML = `
        <div class="fm-sh">Favourites</div>
        <div class="fm-tn ${S.path === '/' ? 'on' : ''}" data-tp="/" data-drop="/">${ic('hdd')}<span>${isAdmin() ? 'Server root' : 'Home'}</span></div>
        ${isAdmin() && info.home && info.home !== '/' ? `<div class="fm-tn" data-tp="${esc(info.home)}" data-drop="${esc(info.home)}">${ic('globe')}<span>Websites</span></div>` : ''}
        ${bm.map((b) => `<div class="fm-tn" data-tp="${esc(b)}" data-drop="${esc(b)}" title="${esc(b)}">${ic('star')}<span>${esc(baseOf(b))}</span><button class="fm-x" data-unbm="${esc(b)}" aria-label="Remove bookmark">${ic('x')}</button></div>`).join('')}
        <div class="fm-tn" data-act="trashview">${ic('trash')}<span>Trash</span></div>
        ${rec.length ? `<div class="fm-sh">Recent files</div>${rec.slice(0, 8).map((r) => `<div class="fm-tn" data-rec="${esc(r)}" title="${esc(r)}">${ic('file')}<span>${esc(baseOf(r))}</span></div>`).join('')}` : ''}
        <div class="fm-sh">Folders</div><div class="fm-tree">${treeHtml('/', 0)}</div>`;
    }

    // ---------------- selection + open
    function select(p, e) {
      const v = visible().map(itemPath);
      if (e && e.shiftKey && S.anchor && v.includes(S.anchor)) {
        const a = v.indexOf(S.anchor), b = v.indexOf(p);
        if (!(e.ctrlKey || e.metaKey)) S.sel.clear();
        v.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => S.sel.add(x));
      } else if (e && (e.ctrlKey || e.metaKey || e.toggle)) { S.sel.has(p) ? S.sel.delete(p) : S.sel.add(p); S.anchor = p; } else { S.sel.clear(); S.sel.add(p); S.anchor = p; }
      S.focus = p; drawState();
    }
    async function openItem(p) {
      const f = byPath(p); if (!f) return;
      if (f.dir) return load(p);
      const k = kindOf(f);
      if (k === 'archive') return extractDialog(p);
      if (['code', 'text'].includes(k) && editable(f)) return ED.open(p);
      preview(f, p);
    }

    // ---------------- actions
    const conflictPref = () => $('#fmconf', el).value;
    async function pasteTo(paths, dest, move) {
      let j = await rawPost('/api/files/copy', {paths, dest, move, conflict: 'error'});
      if (!j.status && /already exists/.test(j.msg)) {
        const choice = await new Promise((res) => {
          const m = modal({title: 'Some items already exist', footer: false, body: `<p style="margin-top:0">${esc(j.msg)}. What should happen with items that already exist in <b>${esc(dest)}</b>?</p>
            <div class="toolbar" style="margin:0"><button class="btn primary" data-c="rename">Keep both</button><button class="btn danger" data-c="overwrite">Replace</button><button class="btn" data-c="skip">Skip them</button><span class="sp"></span><button class="btn" data-c="">Cancel</button></div>`});
          m.onClose = () => res('');
          m.root.onclick = (e) => { const b = e.target.closest('[data-c]'); if (b) { m.onClose = null; m.close(); res(b.dataset.c); } };
        });
        if (!choice) return false;
        j = await rawPost('/api/files/copy', {paths, dest, move, conflict: choice});
      }
      if (!j.status) { toast(j.msg, true); return false; }
      toast(j.msg); S.tree.clear(); load(S.path, true); return true;
    }
    function newItem(type) {
      modal({title: type === 'dir' ? 'New folder' : 'New file', okText: 'Create', body: `<label>Name<input name="name" placeholder="${type === 'dir' ? 'images' : 'index.php'}" autocomplete="off"></label>`,
        onOk: async (r) => { const j = await POST('/api/files/create', {dir: S.path, name: formData(r).name.trim(), type}); if (type === 'dir') S.tree.delete(S.path); await load(S.path, true); const p = j.data.path; S.sel = new Set([p]); S.focus = p; drawState(); if (type !== 'dir') ED.open(p); }});
    }
    function renameDlg(p) {
      const n = baseOf(p);
      const m = modal({title: 'Rename', okText: 'Rename', body: `<label>New name<input name="name" value="${esc(n)}" autocomplete="off"></label>`,
        onOk: async (r) => { const j = await POST('/api/files/rename', {path: p, name: formData(r).name.trim()}); S.tree.clear(); await load(S.path, true); S.sel = new Set([j.data.path]); drawState(); }});
      const i = $('input', m.root), dot = n.lastIndexOf('.'); i.setSelectionRange(0, dot > 0 ? dot : n.length);
    }
    async function trash(paths, permanent) {
      if (!paths.length) return;
      if (permanent) {
        if (!await confirmBox(`Permanently delete <b>${paths.length}</b> item(s)? This cannot be undone.`, 'Delete')) return;
        const j = await POST('/api/files/delete', {paths}); toast(j.msg);
      } else {
        const j = await POST('/api/files/trash', {paths});
        toast(`${j.msg} - open Trash to restore`);
      }
      S.tree.clear(); load(S.path, true);
    }
    function setClip(move) { const s = [...S.sel]; if (!s.length) return toast('Select files first', true); FM.clip = {paths: s, move, from: S.path}; toast(`${s.length} item(s) ${move ? 'cut - paste in the destination folder' : 'copied'}`); drawState(); }
    async function paste() {
      if (!FM.clip) return toast('Nothing to paste', true);
      const c = FM.clip;
      if (await pasteTo(c.paths, S.path, c.move) && c.move) { FM.clip = null; drawState(); }
    }
    function compressDlg(paths) {
      const n = paths.length === 1 ? baseOf(paths[0]).replace(/\.[^.]+$/, '') : `archive_${new Date().toISOString().slice(0, 10)}`;
      modal({title: `Compress ${paths.length} item(s)`, okText: 'Create archive', body: `<div class="row2"><label>Archive name<input name="name" value="${esc(n)}"></label>
        <label>Format<select name="format"><option value="zip">ZIP (.zip)</option><option value="tar.gz">Tar gzip (.tar.gz)</option>${info.sevenzip ? '<option value="7z">7-Zip (.7z)</option>' : ''}</select></label></div>
        <p class="muted" style="margin:0;font-size:12.5px">Large folders are compressed in the background with a progress log. Symbolic links are not followed.</p>`,
        onOk: async (r) => { const f = formData(r); const j = await POST('/api/files/compress', {dir: S.path, paths, name: f.name, format: f.format}); task(j, 'Compress', () => load(S.path, true)); }});
    }
    async function extractDlg(p) {
      const d = await GET(`/api/files/archive?path=${enc(p)}&dest=${enc(S.path)}`);
      const stem = baseOf(p).replace(/\.(zip|tar|tgz|tar\.gz|tar\.bz2|tbz2|tar\.xz|txz|7z)$/i, '');
      const m = modal({title: `Extract ${baseOf(p)}`, wide: true, okText: d.unsafe.length ? 'Cannot extract' : 'Extract',
        body: `<div class="fm-kv"><span>${d.count} entries</span><span>${fmtBytes(d.total)} uncompressed</span>${d.conflicts ? `<span class="tag warn">${d.conflicts} already exist here</span>` : ''}
          ${d.links ? `<span class="tag">${d.links} links skipped</span>` : ''}${d.unsafe.length ? `<span class="tag bad">${d.unsafe.length} unsafe paths</span>` : ''}</div>
          ${d.unsafe.length ? `<div class="hero-note" style="margin:10px 0">${ic('alert')}This archive contains paths that try to escape the destination folder (zip-slip), for example <code>${esc(d.unsafe[0])}</code>. It will not be extracted.</div>` : ''}
          <div class="fm-alist">${d.items.slice(0, 400).map((x) => `<div>${ic(x.dir ? 'folder' : x.link ? 'link' : 'file')}<span>${esc(x.name)}</span><small>${x.dir ? '' : fmtBytes(x.size)}</small></div>`).join('')}${d.count > 400 ? `<div class="muted">… and ${d.count - 400} more</div>` : ''}</div>
          <div class="row2" style="margin-top:14px"><label>Extract to<input name="dest" value="${esc(S.path)}"></label>
          <label>If a file already exists<select name="conflict"><option value="overwrite">Replace it</option><option value="skip">Keep the existing file</option><option value="rename">Keep both (rename)</option></select></label></div>
          <label class="chk"><input type="checkbox" name="sub"> Extract into a new folder named <b>${esc(stem)}</b></label>`,
        onOk: async (r) => {
          if (d.unsafe.length) return false;
          const f = formData(r); let dest = f.dest.trim() || S.path;
          if (f.sub) { await rawPost('/api/files/create', {dir: dest, name: stem, type: 'dir'}); dest = jp(dest, stem); }
          const j = await POST('/api/files/extract', {path: p, dest, conflict: f.conflict}); S.tree.clear(); task(j, 'Extract', () => load(S.path, true));
        }});
      if (d.unsafe.length) $('[data-ok]', m.root).disabled = true;
    }
    const extractDialog = extractDlg;

    function matrix(name, mode) {
      const m = parseInt(mode, 8) || 0;
      return `<div class="fm-mx" data-mx="${name}"><span></span><b>Read</b><b>Write</b><b>Execute</b>
        ${['Owner', 'Group', 'Public'].map((who, wi) => `<span>${who}</span>${[4, 2, 1].map((bit) => `<input type="checkbox" data-bit="${bit << (3 * (2 - wi))}" ${m & (bit << (3 * (2 - wi))) ? 'checked' : ''} aria-label="${who} ${bit}">`).join('')}`).join('')}
        <span>Octal</span><input class="fm-oct" name="${name}" value="${mode}" maxlength="4"></div>`;
    }
    function bindMatrix(r) {
      $$('.fm-mx', r).forEach((mx) => {
        const oct = $('.fm-oct', mx), boxes = $$('[data-bit]', mx);
        const fromBoxes = () => { const v = boxes.reduce((a, b) => a | (b.checked ? +b.dataset.bit : 0), 0); const hi = oct.value.length === 4 ? oct.value[0] : ''; oct.value = hi + v.toString(8).padStart(3, '0'); };
        boxes.forEach((b) => b.onchange = fromBoxes);
        oct.oninput = () => { if (/^[0-7]{3,4}$/.test(oct.value)) { const v = parseInt(oct.value.slice(-3), 8); boxes.forEach((b) => b.checked = !!(v & +b.dataset.bit)); } };
      });
    }
    function permsDlg(paths) {
      const items = paths.map(byPath).filter(Boolean);
      const f1 = items.find((f) => !f.dir), d1 = items.find((f) => f.dir);
      const hasDir = !!d1;
      const m = modal({title: `Permissions (${paths.length} item${paths.length === 1 ? '' : 's'})`, okText: 'Apply', body: `<div class="fm-perm">
          <div><label class="chk"><input type="checkbox" name="do_f" ${f1 || hasDir ? 'checked' : ''}> Files</label>${matrix('file_mode', f1 ? f1.mode.padStart(3, '0') : '644')}</div>
          <div><label class="chk"><input type="checkbox" name="do_d" ${hasDir ? 'checked' : ''}> Folders</label>${matrix('dir_mode', d1 ? d1.mode.padStart(3, '0') : '755')}</div></div>
        ${hasDir ? `<label class="chk"><input type="checkbox" name="recursive"> Apply to everything inside the selected folders</label>` : ''}
        ${info.admin ? `<div class="row2" style="margin-top:10px"><label>Owner (optional)<input name="user" placeholder="www-data"></label><label>Group<input name="group" placeholder="same as owner"></label></div>` : ''}
        <p class="muted" style="margin:0;font-size:12.5px">Typical: files 644, folders 755. Never use 777 on a website. Symbolic links are skipped.</p>`,
        onOk: async (r) => {
          const f = formData(r);
          const body = {paths, recursive: !!f.recursive};
          if (f.do_f) body.file_mode = f.file_mode; if (f.do_d) body.dir_mode = f.dir_mode;
          if (body.file_mode || body.dir_mode) { const j = await POST('/api/files/chmod', body); toast(j.msg); }
          if (info.admin && f.user && f.user.trim()) { const j = await POST('/api/files/chown', {paths, user: f.user.trim(), group: (f.group || '').trim(), recursive: !!f.recursive}); toast(j.msg); }
          load(S.path, true);
        }});
      bindMatrix(m.root);
    }
    function shareDlg(p) {
      const m = modal({title: `Share ${baseOf(p)}`, okText: 'Create link', body: `<div class="row2"><label>Expires<select name="hours"><option value="1">in 1 hour</option><option value="24">in 1 day</option>
          <option value="168" selected>in 7 days</option><option value="720">in 30 days</option><option value="0">never</option></select></label>
          <label>Download limit<input name="max_downloads" type="number" min="0" placeholder="unlimited"></label></div>
          <label>Password (optional)<input name="password" type="text" autocomplete="off" placeholder="Leave empty for no password"></label>
          <p class="muted" style="margin:0 0 10px;font-size:12.5px">Anyone with the link can download${byPath(p) && byPath(p).dir ? ' the files in this folder (read only)' : ' this file'}. Links can be revoked at any time.</p>
          <div class="fm-shout"></div><div class="fm-shl"></div>`,
        onOk: async (r) => {
          const f = formData(r);
          const j = await POST('/api/files/share', {path: p, hours: +f.hours, max_downloads: +f.max_downloads || 0, password: f.password});
          const url = location.origin + j.data.url;
          $('.fm-shout', r).innerHTML = `<div class="fm-link"><input readonly value="${esc(url)}"><button class="btn sm primary" data-copy>${ic('copy')}Copy</button></div>
            <p class="muted" style="font-size:12px;margin:6px 0 12px">Copy it now - for security the link is stored hashed and cannot be shown again.</p>`;
          $('[data-copy]', r).onclick = () => copy(url);
          listShares(r); return false;
        }});
      listShares(m.root);
      async function listShares(r) {
        const rows = await GET('/api/files/shares?path=' + enc(p)).catch(() => []);
        $('.fm-shl', r).innerHTML = rows.length ? `<div class="fm-sh">Active links for this item</div>${rows.map(shareRow).join('')}` : '';
        $('.fm-shl', r).onclick = async (e) => { const b = e.target.closest('[data-revoke]'); if (b) { await POST('/api/files/share/revoke', {id: +b.dataset.revoke}); toast('Link revoked'); listShares(r); } };
      }
    }
    const shareRow = (s) => `<div class="fm-vrow"><span>${ic(s.is_dir ? 'folder' : 'file')}<span title="${esc(s.vpath)}">${esc(s.vpath)}</span></span>
      <span class="muted">${s.expired ? '<span class="tag bad">expired</span>' : s.expires ? `until ${fmtDate(s.expires)}` : 'no expiry'} · ${s.downloads}${s.max_dl ? `/${s.max_dl}` : ''} downloads${s.has_pw ? ' · password' : ''}</span>
      <span class="acts"><button class="link red" data-revoke="${s.id}">Revoke</button></span></div>`;
    async function sharesDlg() {
      const m = modal({title: 'Shared links', wide: true, cancelText: 'Close', body: '<div class="fm-shl">Loading…</div>'});
      const draw2 = async () => { const rows = await GET('/api/files/shares'); $('.fm-shl', m.root).innerHTML = rows.length ? rows.map(shareRow).join('') : empty('link', 'No active share links. Select a file or folder and choose Share.'); };
      $('.fm-shl', m.root).onclick = async (e) => { const b = e.target.closest('[data-revoke]'); if (b) { await POST('/api/files/share/revoke', {id: +b.dataset.revoke}); toast('Link revoked'); draw2(); } };
      draw2();
    }
    async function trashDlg() {
      const m = modal({title: 'Trash', wide: true, footer: false, body: '<div class="fm-tr">Loading…</div>'});
      const box = $('.fm-tr', m.root);
      const draw2 = async () => {
        const d = await GET('/api/files/trash/list');
        box.innerHTML = d.items.length ? `<div class="toolbar"><button class="btn sm primary" data-t="restore">${ic('undo')}Restore selected</button><button class="btn sm danger" data-t="del">${ic('trash')}Delete selected forever</button>
          <span class="sp"></span><span class="muted">${d.items.length} item(s) · ${fmtBytes(d.total)}</span><button class="btn sm danger" data-t="empty">Empty trash</button></div>
          <div class="fm-vlist">${d.items.map((t) => `<label class="fm-vrow fm-trow"><span><input type="checkbox" data-id="${t.id}">${ic(t.is_dir ? 'folder' : 'file')}<span title="${esc(t.orig)}">${esc(t.orig)}</span></span>
          <span class="muted">${t.exists ? fmtBytes(t.size) : 'missing'} · deleted ${fmtTime(t.deleted)}</span></label>`).join('')}</div>`
          : empty('trash', 'Trash is empty. Deleted files go here first so you can restore them.');
      };
      box.onclick = async (e) => {
        const b = e.target.closest('[data-t]'); if (!b) return;
        const ids = $$('[data-id]:checked', box).map((i) => +i.dataset.id);
        if (b.dataset.t === 'restore') { if (!ids.length) return toast('Select items first', true); const j = await POST('/api/files/trash/restore', {ids}); toast(j.msg); S.tree.clear(); load(S.path, true); }
        if (b.dataset.t === 'del') { if (!ids.length) return toast('Select items first', true); if (!await confirmBox(`Permanently delete ${ids.length} item(s)?`, 'Delete')) return; toast((await POST('/api/files/trash/delete', {ids})).msg); }
        if (b.dataset.t === 'empty') { if (!await confirmBox('Permanently delete everything in the trash?', 'Delete')) return; toast((await POST('/api/files/trash/empty', {})).msg); }
        draw2();
      };
      draw2();
    }
    async function compareDlg(a, b) {
      const d = await GET(`/api/files/diff?a=${enc(a)}&b=${enc(b)}`);
      modal({title: `Compare ${baseOf(a)} and ${baseOf(b)}`, wide: true, cancelText: 'Close', body: d.same ? empty('check', 'The files are identical.') : diffHtml(d.diff)});
    }
    async function propsDlg(p) {
      const f = byPath(p); if (!f) return;
      const m = modal({title: f.name, cancelText: 'Close', body: `<div class="kv fm-props">
          <span>Location</span><b>${esc(parentOf(p))}</b><span>Type</span><b>${f.dir ? 'Folder' : (extOf(f.name).toUpperCase() || 'File')}${f.link ? ` (link to ${esc(f.target)})` : ''}</b>
          <span>Size</span><b id="fmpsz">${f.dir ? '<button class="link" data-calc>Calculate</button>' : `${fmtBytes(f.size)} (${f.size.toLocaleString()} bytes)`}</b>
          <span>Modified</span><b>${fmtTime(f.mtime)}</b><span>Permissions</span><b><code>${f.mode} ${fmtMode(f.mode)}</code></b><span>Owner</span><b>${esc(f.owner)}</b></div>
        ${f.dir ? '' : `<div class="fm-sh" style="margin-top:14px">Checksum</div><div class="toolbar" style="margin-bottom:8px">${['md5', 'sha1', 'sha256'].map((a) => `<button class="btn sm" data-sum="${a}">${a.toUpperCase()}</button>`).join('')}</div><div class="fm-sum"></div>`}`});
      m.root.onclick = async (e) => {
        if (e.target.closest('[data-calc]')) { $('#fmpsz', m.root).textContent = 'Calculating…'; const d = await GET('/api/files/size?path=' + enc(p)); $('#fmpsz', m.root).textContent = `${fmtBytes(d.size)} · ${d.files} files · ${d.dirs} folders${d.partial ? ' (partial - stopped after 15 s)' : ''}`; }
        const b = e.target.closest('[data-sum]');
        if (b) { const out = $('.fm-sum', m.root); out.textContent = 'Hashing…'; const d = await GET(`/api/files/checksum?path=${enc(p)}&algo=${b.dataset.sum}`); out.innerHTML = `<div class="fm-link"><input readonly value="${esc(d.hash)}"><button class="btn sm" data-cp="${esc(d.hash)}">${ic('copy')}</button></div>`; }
        const c = e.target.closest('[data-cp]'); if (c) copy(c.dataset.cp);
      };
    }
    async function dupesDlg() {
      const m = modal({title: `Duplicate files in ${S.path}`, wide: true, cancelText: 'Close', body: `<div class="fm-dup">${ic('refresh')} Scanning (files with the same size are hashed)…</div>`});
      const d = await GET('/api/files/duplicates?path=' + enc(S.path)).catch(() => null); if (!d) return m.close();
      const box = $('.fm-dup', m.root);
      box.innerHTML = d.groups.length ? `<p class="muted" style="margin-top:0">${d.groups.length} group(s) · ${fmtBytes(d.wasted)} could be freed${d.partial ? ' · scan stopped early' : ''}</p>
        ${d.groups.map((g) => `<div class="fm-dg"><div class="fm-sh">${fmtBytes(g.size)} each · <code>${g.hash.slice(0, 12)}</code></div>${g.paths.map((x) => `<div class="fm-vrow"><span>${ic('file')}<span>${esc(x)}</span></span><span class="acts"><button class="link" data-show="${esc(x)}">Show</button><button class="link red" data-dt="${esc(x)}">Trash</button></span></div>`).join('')}</div>`).join('')}`
        : empty('check', 'No duplicate files found.');
      box.onclick = async (e) => {
        const s = e.target.closest('[data-show]'); if (s) { m.close(); await load(parentOf(s.dataset.show)); S.sel = new Set([s.dataset.show]); S.focus = s.dataset.show; drawState(); }
        const t = e.target.closest('[data-dt]'); if (t) { await POST('/api/files/trash', {paths: [t.dataset.dt]}); t.closest('.fm-vrow').remove(); toast('Moved to trash'); }
      };
    }
    function urlDlg() {
      modal({title: 'Upload from URL', okText: 'Download to server', body: `<label>File URL (https only)<input name="url" placeholder="https://example.com/file.zip" autocomplete="off"></label>
        <label>Save as (optional)<input name="name" placeholder="keep the original name"></label><p class="muted" style="margin:0;font-size:12.5px">The server downloads the file into <b>${esc(S.path)}</b>. Private and local network addresses are blocked.</p>`,
        onOk: async (r) => { const f = formData(r); const j = await POST('/api/files/fetch', {url: f.url.trim(), name: f.name.trim(), dir: S.path}); watchTask(j.data.task, 'Upload from URL', () => load(S.path, true)); }});
    }
    function imageTools(p, box, after) {
      const forms = {
        resize: `<div class="row2"><label>Width (px)<input name="width" type="number" min="1"></label><label>Height (px)<input name="height" type="number" min="1"></label></div><label class="chk"><input type="checkbox" name="keep" checked> Keep aspect ratio</label>`,
        rotate: `<label>Rotate<select name="angle"><option value="90">90 degrees clockwise</option><option value="270">90 degrees counter-clockwise</option><option value="180">180 degrees</option></select></label>`,
        flip: `<label>Flip<select name="dir"><option value="h">Horizontally</option><option value="v">Vertically</option></select></label>`,
        convert: `<label>Format<select name="format"><option value="webp">WebP</option><option value="jpeg">JPEG</option><option value="png">PNG</option><option value="gif">GIF</option><option value="bmp">BMP</option></select></label>`,
        compress: `<label>Quality (10-95)<input name="quality" type="number" min="10" max="95" value="75"></label>`};
      box.innerHTML = `<div class="pills fm-itool">${Object.keys(forms).map((k) => `<button data-op="${k}">${k[0].toUpperCase() + k.slice(1)}</button>`).join('')}</div><div class="fm-iform"></div>`;
      box.onclick = (e) => {
        const b = e.target.closest('[data-op]'); if (!b) return;
        $$('[data-op]', box).forEach((x) => x.classList.toggle('on', x === b));
        const op = b.dataset.op;
        $('.fm-iform', box).innerHTML = `${forms[op]}<label class="chk"><input type="checkbox" name="copy" checked> Save as a copy (keep the original)</label><button class="btn primary sm" data-go>Apply</button>`;
        $('[data-go]', box).onclick = async () => {
          const f = formData($('.fm-iform', box)), body = {path: p, op, copy: f.copy};
          Object.entries(f).forEach(([k, v]) => { if (k !== 'copy') body[k] = k === 'keep' ? v : (v === '' ? 0 : isNaN(+v) ? v : +v); });
          const j = await POST('/api/files/image', body); toast(`Saved ${baseOf(j.data.path)}`); after && after(j.data.path);
        };
      };
    }
    async function preview(f, p) {
      addRecent(p);
      const k = kindOf(f), src = `/api/files/raw?path=${enc(p)}&t=${f.mtime}`;
      let body = '';
      if (k === 'image') body = `<div class="fm-pv-img"><img src="${src}" alt=""></div><div class="fm-pv-meta"><span data-dim></span><span>${fmtBytes(f.size)}</span></div>${info.pillow && extOf(f.name) !== 'svg' ? '<div class="fm-itools"></div>' : ''}`;
      else if (k === 'video') body = `<video class="fm-pv-media" controls preload="metadata" src="${src}"></video>`;
      else if (k === 'audio') body = `<audio class="fm-pv-aud" controls preload="metadata" src="${src}"></audio>`;
      else if (k === 'pdf') body = `<iframe class="fm-pv-pdf" src="${src}" title="PDF preview"></iframe>`;
      else if (k === 'md' || ((k === 'code' || k === 'text') && f.size <= 3 * 1024 * 1024)) body = '<div class="fm-pv-text">Loading…</div>';
      else body = empty('file', `No preview for this file type (${fmtBytes(f.size)}).`);
      const m = modal({title: f.name, wide: true, footer: false, body: `${body}<div class="toolbar fm-pv-acts"><a class="btn sm" href="/api/files/download?path=${enc(p)}">${ic('down')}Download</a>
        ${editable(f) ? `<button class="btn sm" data-pv="edit">${ic('pencil')}Edit</button>` : ''}${['image', 'video', 'audio', 'pdf'].includes(k) || k === 'text' ? `<a class="btn sm" href="${src}" target="_blank" rel="noopener">${ic('eye')}Open in new tab</a>` : ''}
        <button class="btn sm" data-pv="share">${ic('link')}Share</button><button class="btn sm" data-pv="props">${ic('info')}Properties</button>${editable(f) ? `<button class="btn sm" data-pv="claude">${ic('spark')}Ask Claude</button>` : ''}</div>`});
      m.root.addEventListener('click', (e) => {
        const b = e.target.closest('[data-pv]'); if (!b) return;
        const a = b.dataset.pv; m.close();
        if (a === 'edit') ED.open(p); if (a === 'share') shareDlg(p); if (a === 'props') propsDlg(p); if (a === 'claude') askClaude(p);
      });
      if (k === 'image') {
        const img = $('.fm-pv-img img', m.root);
        img.onload = () => { $('[data-dim]', m.root).textContent = `${img.naturalWidth} x ${img.naturalHeight} px`; };
        const t = $('.fm-itools', m.root); if (t) imageTools(p, t, () => load(S.path, true));
      }
      const box = $('.fm-pv-text', m.root);
      if (box) {
        const d = await GET('/api/files/read?path=' + enc(p)).catch(() => null);
        if (!d) { box.innerHTML = empty('file', 'This file cannot be shown as text.'); return; }
        if (k === 'md') {
          box.innerHTML = `<div class="pills" style="margin-bottom:10px"><button class="on" data-md="r">Rendered</button><button data-md="s">Source</button></div><div class="fm-md">${md(d.content)}</div>`;
          box.onclick = (e) => { const b = e.target.closest('[data-md]'); if (!b) return; $$('[data-md]', box).forEach((x) => x.classList.toggle('on', x === b)); $('.fm-md', box).innerHTML = b.dataset.md === 'r' ? md(d.content) : `<pre class="log">${esc(d.content)}</pre>`; };
        } else box.innerHTML = `<pre class="log fm-pre">${esc(d.content)}</pre>`;
      }
    }
    function bookmark(p) {
      const bm = LS.get('bm', []);
      if (bm.includes(p)) { toast('Already in favourites'); return; }
      bm.push(p); LS.set('bm', bm.slice(-30)); drawSide(); toast('Added to favourites');
    }
    async function runSearch(q) {
      const mode = $('#fmqm', el).value;
      list.innerHTML = `<div class="fm-loading">${ic('search')}Searching ${esc(S.path)}…</div>`;
      const d = await GET(`/api/files/search?path=${enc(S.path)}&q=${enc(q)}&mode=${mode}`).catch(() => null);
      if (!d) return draw();
      S.search = {q, mode, results: d.results, partial: d.partial};
      S.items = d.results.map((r) => ({...r, mtime: r.mtime || 0, mode: r.mode || '', owner: r.owner || ''}));
      S.sel.clear(); draw();
    }

    // menus ----------------------------------------------------------------
    function actionsFor(paths) {
      const items = paths.map(byPath).filter(Boolean), one = items.length === 1 ? items[0] : null, p = paths[0];
      const A = [];
      if (one) {
        A.push({i: one.dir ? 'folder' : 'eye', l: 'Open', k: 'Enter', f: () => openItem(p)});
        if (!one.dir && editable(one)) A.push({i: 'pencil', l: 'Edit', f: () => ED.open(p)});
        if (!one.dir && kindOf(one) !== 'code' && kindOf(one) !== 'text') A.push({i: 'eye', l: 'Preview', f: () => preview(one, p)});
        if (one.dir) A.push({i: 'folder', l: 'Open in new tab', f: () => { tabs.push({path: p}); active = tabs.length - 1; load(p); }});
        if (!one.dir) A.push({i: 'down', l: 'Download', f: () => { location.href = '/api/files/download?path=' + enc(p); }});
        A.push({sep: 1});
      }
      A.push({i: 'copy', l: 'Copy', k: 'Ctrl+C', f: () => setClip(false)}, {i: 'cut', l: 'Cut', k: 'Ctrl+X', f: () => setClip(true)});
      if (FM.clip && one && one.dir) A.push({i: 'paste', l: 'Paste into folder', f: () => pasteTo(FM.clip.paths, p, FM.clip.move).then((ok2) => { if (ok2 && FM.clip.move) FM.clip = null; drawState(); })});
      A.push({i: 'copy', l: 'Duplicate', f: () => pasteTo(paths, S.search ? parentOf(p) : S.path, false)});
      A.push({i: 'forward', l: 'Move to…', f: () => modal({title: 'Move to folder', okText: 'Move', body: `<label>Destination folder<input name="dest" value="${esc(S.path)}"></label>`, onOk: async (r) => { await pasteTo(paths, formData(r).dest.trim(), true); }})});
      if (one) A.push({i: 'pencil', l: 'Rename', k: 'F2', f: () => renameDlg(p)});
      A.push({sep: 1}, {i: 'archive', l: 'Compress…', f: () => compressDlg(paths)});
      if (one && !one.dir && isArchive(one.name)) A.push({i: 'archive', l: 'Extract…', f: () => extractDlg(p)});
      if (items.length === 2 && items.every((x) => !x.dir)) A.push({i: 'columns', l: 'Compare', f: () => compareDlg(paths[0], paths[1])});
      A.push({sep: 1}, {i: 'lock', l: 'Permissions…', f: () => permsDlg(paths)});
      if (one) A.push({i: 'info', l: 'Properties and checksum', f: () => propsDlg(p)});
      if (one && !one.dir && editable(one)) A.push({i: 'clock', l: 'Versions', f: () => versionsDialog(p, () => load(S.path, true))}, {i: 'spark', l: 'Ask Claude about this file', f: () => askClaude(p)});
      if (one) A.push({i: 'link', l: 'Share link…', f: () => shareDlg(p)});
      if (one && one.dir) A.push({i: 'star', l: 'Add to favourites', f: () => bookmark(p)});
      if (S.search && one) A.push({i: 'folder', l: 'Show in folder', f: async () => { await load(parentOf(p)); S.sel = new Set([p]); S.focus = p; drawState(); }});
      A.push({sep: 1}, {i: 'trash', l: 'Move to trash', k: 'Del', d: 1, f: () => trash(paths)}, {i: 'trash', l: 'Delete permanently', k: 'Shift+Del', d: 1, f: () => trash(paths, true)});
      return A;
    }
    const folderActions = () => [{i: 'fileplus', l: 'New file', f: () => newItem('file')}, {i: 'folderplus', l: 'New folder', f: () => newItem('dir')},
      {i: 'upload', l: 'Upload files', f: () => $('#fmf', el).click()}, {i: 'folder', l: 'Upload folder', f: () => $('#fmd', el).click()},
      ...(FM.clip ? [{i: 'paste', l: `Paste ${FM.clip.paths.length} item(s)`, k: 'Ctrl+V', f: paste}] : []), {sep: 1},
      {i: 'check', l: 'Select all', k: 'Ctrl+A', f: () => { visible().forEach((f) => S.sel.add(itemPath(f))); drawState(); }},
      {i: 'refresh', l: 'Refresh', f: () => load(S.path, true)}, {i: 'star', l: 'Bookmark this folder', f: () => bookmark(S.path)},
      {i: 'lock', l: 'Folder permissions…', f: () => S.path !== '/' && permsDlgPath(S.path)}, {i: 'info', l: 'Folder size', f: async () => { const d = await GET('/api/files/size?path=' + enc(S.path)); toast(`${S.path}: ${fmtBytes(d.size)} in ${d.files} files`); }}];
    const permsDlgPath = (p) => { S.items.push({name: baseOf(p), path: p, dir: true, mode: '755', size: 0, mtime: 0}); permsDlg([p]); S.items.pop(); };
    let menuEl = null;
    function closeMenu() { if (menuEl) { menuEl.remove(); menuEl = null; } }
    function showMenu(acts, x, y) {
      closeMenu();
      const sheet = narrow();
      menuEl = document.createElement('div');
      menuEl.className = 'fm-menu' + (sheet ? ' sheet' : '');
      menuEl.innerHTML = acts.map((a, i) => a.sep ? '<div class="fm-msep"></div>' : `<button data-mi="${i}" class="${a.d ? 'red' : ''}">${ic(a.i)}<span>${esc(a.l)}</span>${a.k && !sheet ? `<kbd>${a.k}</kbd>` : ''}</button>`).join('')
        .replace(/^(<div class="fm-msep"><\/div>)+|(<div class="fm-msep"><\/div>)+$/g, '');
      document.body.appendChild(menuEl);
      if (!sheet) {
        const r = menuEl.getBoundingClientRect();
        menuEl.style.left = Math.max(6, Math.min(x, innerWidth - r.width - 6)) + 'px';
        menuEl.style.top = Math.max(6, Math.min(y, innerHeight - r.height - 6)) + 'px';
      }
      menuEl.addEventListener('click', (e) => { e.stopPropagation(); const b = e.target.closest('[data-mi]'); if (!b) return; closeMenu(); acts[+b.dataset.mi].f(); });
      menuEl.addEventListener('contextmenu', (e) => e.preventDefault());
    }
    const docClick = (e) => { if (menuEl && !menuEl.contains(e.target)) closeMenu(); };
    document.addEventListener('click', docClick);

    // ---------------- toolbar / sidebar / tabs events
    async function act(a) {
      const paths = [...S.sel];
      switch (a) {
        case 'side': if (narrow()) root.classList.toggle('side-open'); else { root.classList.toggle('side-off'); LS.set('sideoff', root.classList.contains('side-off')); } break;
        case 'up': if (S.search) { S.search = null; load(S.path); } else if (S.path !== '/') load(parentOf(S.path)); break;
        case 'refresh': S.tree.clear(); load(S.path, true); break;
        case 'newfile': newItem('file'); break;
        case 'newdir': newItem('dir'); break;
        case 'upfiles': $('#fmf', el).click(); break;
        case 'updir': $('#fmd', el).click(); break;
        case 'upurl': urlDlg(); break;
        case 'copy': setClip(false); break;
        case 'cut': setClip(true); break;
        case 'paste': paste(); break;
        case 'clearclip': FM.clip = null; drawState(); break;
        case 'rename': if (paths.length === 1) renameDlg(paths[0]); break;
        case 'compress': if (paths.length) compressDlg(paths); break;
        case 'perms': if (paths.length) permsDlg(paths); break;
        case 'share': if (paths.length === 1) shareDlg(paths[0]); break;
        case 'trash': trash(paths); break;
        case 'compare': if (paths.length === 2) compareDlg(paths[0], paths[1]); break;
        case 'props': if (paths.length === 1) propsDlg(paths[0]); break;
        case 'dupes': dupesDlg(); break;
        case 'shares': sharesDlg(); break;
        case 'bookmark': bookmark(S.path); break;
        case 'trashview': trashDlg(); break;
        case 'endsearch': S.search = null; load(S.path); break;
        case 'newtab': tabs.push({path: S.path}); active = tabs.length - 1; saveTabs(); drawTabs(); break;
        case 'menu': { const r = $('#fmmbar', el).getBoundingClientRect(); showMenu(actionsFor(paths), r.right, r.top); break; }
        default:
      }
    }
    if (LS.get('sideoff', false)) root.classList.add('side-off');
    el.addEventListener('click', (e) => {
      const dd = e.target.closest('[data-dd]');
      if (dd) { e.stopPropagation(); const box = dd.parentElement; const was = box.classList.contains('open'); $$('.dd.open').forEach((d) => d.classList.remove('open')); if (!was) box.classList.add('open'); return; }
      if (e.target.closest('.dd-menu label, .dd-menu select')) { e.stopPropagation(); return; }
      const a = e.target.closest('[data-act]');
      if (a && !a.disabled) { $$('.dd.open').forEach((d) => d.classList.remove('open')); if (narrow() && a.closest('.fm-side')) root.classList.remove('side-open'); return act(a.dataset.act); }
      const go = e.target.closest('[data-go]'); if (go) { e.preventDefault(); return load(go.dataset.go); }
      if (e.target.closest('.fm-cfill') || e.target.id === 'fmcr') return editCrumbs();
      const tx = e.target.closest('[data-tabx]');
      if (tx) { const i = +tx.dataset.tabx; tabs.splice(i, 1); if (active >= i && active > 0) active--; saveTabs(); return load(tabs[active].path); }
      const tb = e.target.closest('[data-tab]'); if (tb) { active = +tb.dataset.tab; saveTabs(); return load(tabs[active].path); }
      const ub = e.target.closest('[data-unbm]'); if (ub) { e.stopPropagation(); LS.set('bm', LS.get('bm', []).filter((x) => x !== ub.dataset.unbm)); return drawSide(); }
      const tw = e.target.closest('[data-tw]');
      if (tw) { const p = tw.dataset.tw; if (S.open.has(p)) S.open.delete(p); else S.open.add(p); LS.set('treeopen', [...S.open].slice(-200)); return treeLoad(p).then(drawSide); }
      const rec = e.target.closest('[data-rec]');
      if (rec) { const p = rec.dataset.rec; GET('/api/files/read?path=' + enc(p)).then(() => ED.open(p)).catch(() => load(parentOf(p)).then(() => { S.sel = new Set([p]); drawState(); })); return; }
      const tn = e.target.closest('[data-tp]'); if (tn) { if (narrow()) root.classList.remove('side-open'); return load(tn.dataset.tp); }
      const so = e.target.closest('[data-sort]');
      if (so) { const k = so.dataset.sort; S.sort = {k, d: S.sort.k === k ? -S.sort.d : 1}; LS.set('sort', S.sort); $('#fmsort', el).value = k; return draw(); }
      const vw = e.target.closest('[data-view]'); if (vw) { S.view = vw.dataset.view; LS.set('view', S.view); return draw(); }
    });
    el.addEventListener('auxclick', (e) => { const t = e.target.closest('[data-tab]'); if (t && e.button === 1 && tabs.length > 1) { const i = +t.dataset.tab; tabs.splice(i, 1); if (active >= i && active > 0) active--; saveTabs(); load(tabs[active].path); } });
    $('#fmhid', el).onchange = (e) => { S.hidden = e.target.checked; LS.set('hidden', S.hidden); draw(); drawSide(); };
    $('#fmsort', el).onchange = (e) => { S.sort = {k: e.target.value, d: 1}; LS.set('sort', S.sort); draw(); };
    $('#fmconf', el).onchange = (e) => LS.set('conflict', e.target.value);
    const q = $('#fmq', el);
    q.oninput = () => { S.filter = q.value; if (!S.search) draw(); };
    q.onkeydown = (e) => { if (e.key === 'Enter' && q.value.trim()) runSearch(q.value.trim()); if (e.key === 'Escape') { q.value = ''; S.filter = ''; if (S.search) { S.search = null; load(S.path); } else draw(); q.blur(); } e.stopPropagation(); };
    $('#fmf', el).onchange = (e) => { enqueue(S.path, [...e.target.files].map((file) => ({file, rel: file.name})), conflictPref()); e.target.value = ''; };
    $('#fmd', el).onchange = (e) => { enqueue(S.path, [...e.target.files].map((file) => ({file, rel: file.webkitRelativePath || file.name})), conflictPref()); e.target.value = ''; };

    // ---------------- list interaction: click, double click, context menu, long press
    let pType = 'mouse', lp = null, lpFired = false;
    list.addEventListener('pointerdown', (e) => {
      pType = e.pointerType; lpFired = false;
      const row = e.target.closest('[data-p]');
      if (e.pointerType === 'touch' && row) {
        const sx = e.clientX, sy = e.clientY;
        lp = {t: setTimeout(() => { lpFired = true; if (!S.sel.has(row.dataset.p)) select(row.dataset.p, {toggle: true}); if (navigator.vibrate) navigator.vibrate(15); showMenu(actionsFor([...S.sel]), sx, sy); }, 520), sx, sy};
      }
    });
    const cancelLp = () => { if (lp) { clearTimeout(lp.t); lp = null; } };
    list.addEventListener('pointermove', (e) => { if (lp && Math.hypot(e.clientX - lp.sx, e.clientY - lp.sy) > 10) cancelLp(); });
    list.addEventListener('pointerup', cancelLp); list.addEventListener('pointercancel', cancelLp);
    list.addEventListener('click', (e) => {
      if (lpFired) { lpFired = false; return; }
      if (e.target.closest('.fm-all')) { const v = visible().map(itemPath); if (e.target.checked) v.forEach((x) => S.sel.add(x)); else S.sel.clear(); return drawState(); }
      if (e.target.closest('[data-act],[data-sort]')) return;
      const row = e.target.closest('[data-p]');
      if (!row) { if (!e.ctrlKey && !e.shiftKey) { S.sel.clear(); drawState(); } return; }
      const p = row.dataset.p;
      if (e.target.closest('.fm-ck')) return select(p, {toggle: true, shiftKey: e.shiftKey});
      if (pType === 'touch') { if (S.sel.size) return select(p, {toggle: true}); return openItem(p); }
      select(p, e);
    });
    list.addEventListener('dblclick', (e) => { const row = e.target.closest('[data-p]'); if (row && !e.target.closest('.fm-ck') && pType !== 'touch') openItem(row.dataset.p); });
    main.addEventListener('contextmenu', (e) => {
      if (e.target.closest('input')) return;
      e.preventDefault();
      if (pType === 'touch') { if (lpFired) return; cancelLp(); lpFired = true; }
      const row = e.target.closest('[data-p]');
      if (row) { if (!S.sel.has(row.dataset.p)) select(row.dataset.p); showMenu(actionsFor([...S.sel]), e.clientX, e.clientY); } else { S.sel.clear(); drawState(); showMenu(folderActions(), e.clientX, e.clientY); }
    });

    // ---------------- drag and drop: move between folders, upload from desktop
    const DT = 'application/x-eclat-fm';
    let dragPaths = null;
    el.addEventListener('dragstart', (e) => {
      const row = e.target.closest('[data-p]'); if (!row) return;
      if (!S.sel.has(row.dataset.p)) select(row.dataset.p);
      dragPaths = [...S.sel];
      e.dataTransfer.setData(DT, JSON.stringify(dragPaths)); e.dataTransfer.setData('text/plain', dragPaths.join('\n'));
      e.dataTransfer.effectAllowed = 'copyMove';
    });
    el.addEventListener('dragend', () => { dragPaths = null; $$('.drop-on', el).forEach((x) => x.classList.remove('drop-on')); root.classList.remove('dropping'); });
    const dropTarget = (e) => {
      const t = e.target.closest('[data-p][data-dir="1"], [data-drop]');
      if (!t) return null;
      const p = t.dataset.drop || t.dataset.p;
      return dragPaths && dragPaths.includes(p) ? null : {el: t, path: p};
    };
    el.addEventListener('dragover', (e) => {
      const types = [...(e.dataTransfer.types || [])];
      $$('.drop-on', el).forEach((x) => x.classList.remove('drop-on'));
      if (types.includes(DT) || dragPaths) {
        const t = dropTarget(e); if (!t) return;
        e.preventDefault(); e.dataTransfer.dropEffect = e.ctrlKey || e.altKey ? 'copy' : 'move'; t.el.classList.add('drop-on');
      } else if (types.includes('Files')) {
        e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; root.classList.add('dropping');
        const t = dropTarget(e); if (t) t.el.classList.add('drop-on');
      }
    });
    el.addEventListener('dragleave', (e) => { if (!el.contains(e.relatedTarget)) root.classList.remove('dropping'); });
    el.addEventListener('drop', async (e) => {
      e.preventDefault(); root.classList.remove('dropping');
      const t = dropTarget(e); $$('.drop-on', el).forEach((x) => x.classList.remove('drop-on'));
      const raw = e.dataTransfer.getData(DT);
      if (raw || dragPaths) {
        const paths = raw ? JSON.parse(raw) : dragPaths; dragPaths = null;
        if (!t || paths.some((x) => parentOf(x) === t.path && !(e.ctrlKey || e.altKey))) return;
        return pasteTo(paths, t.path, !(e.ctrlKey || e.altKey));
      }
      if (e.dataTransfer.types && [...e.dataTransfer.types].includes('Files')) {
        const ents = await droppedEntries(e.dataTransfer);
        enqueue(t ? t.path : S.path, ents, conflictPref());
      }
    });

    // ---------------- keyboard shortcuts
    function onKey(e) {
      if (!document.body.contains(el) || $('.modal-bg') || (ED.root && !ED.root.hidden) || $('.cmdk-bg')) return;
      const t = e.target;
      if (/INPUT|TEXTAREA|SELECT/.test(t.tagName) || t.isContentEditable) return;
      const k = e.key, mod = e.ctrlKey || e.metaKey, paths = [...S.sel];
      if (k === 'Escape') { if (menuEl) return closeMenu(); S.sel.clear(); return drawState(); }
      if (mod && k.toLowerCase() === 'a') { e.preventDefault(); visible().forEach((f) => S.sel.add(itemPath(f))); return drawState(); }
      if (mod && k.toLowerCase() === 'c' && paths.length) { e.preventDefault(); return setClip(false); }
      if (mod && k.toLowerCase() === 'x' && paths.length) { e.preventDefault(); return setClip(true); }
      if (mod && k.toLowerCase() === 'v' && FM.clip) { e.preventDefault(); return paste(); }
      if (k === 'Delete' && paths.length) { e.preventDefault(); return trash(paths, e.shiftKey); }
      if (k === 'F2' && paths.length === 1) { e.preventDefault(); return renameDlg(paths[0]); }
      if (k === 'Enter' && (S.focus || paths.length === 1)) { e.preventDefault(); return openItem(S.focus || paths[0]); }
      if (k === 'Backspace') { e.preventDefault(); return act('up'); }
      if (k === 'ArrowDown' || k === 'ArrowUp' || (S.view === 'grid' && (k === 'ArrowLeft' || k === 'ArrowRight'))) {
        e.preventDefault();
        const v = visible().map(itemPath); if (!v.length) return;
        let step = k === 'ArrowDown' || k === 'ArrowRight' ? 1 : -1;
        if (S.view === 'grid' && (k === 'ArrowDown' || k === 'ArrowUp')) { const g = $('.fm-grid', list); const cols = g ? getComputedStyle(g).gridTemplateColumns.split(' ').length : 1; step *= cols; }
        const i = Math.max(0, Math.min(v.length - 1, (S.focus ? v.indexOf(S.focus) : -1) + step));
        select(v[i], e.shiftKey ? {shiftKey: true} : null);
        $(`[data-p="${CSS.escape(v[i])}"]`, list)?.scrollIntoView({block: 'nearest'});
      }
    }
    document.addEventListener('keydown', onKey);

    drawTabs(); drawSide();
    try { await load(S.path); } catch (e) { await load('/'); }
    main.focus({preventScroll: true});
  };
})();
