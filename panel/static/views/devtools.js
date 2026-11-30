/* Developer tools: "deploy anything" wizard, per-site Developer tab, network toolbox, client-side utilities and a
   request inspector. Backend: modules/devtools.py (/api/devtools/*, public /hook/deploy/<id> and /hook/<token>). */
'use strict';
(() => {
  EC.icon('rocket', '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0"/><path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/>');
  EC.icon('wrench', '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>');
  EC.icon('radar', '<path d="M19.07 4.93A10 10 0 0 0 6.99 3.34"/><path d="M4 6h.01"/><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35"/><path d="M16.24 7.76A6 6 0 1 0 8.23 16.67"/><path d="M12 18h.01"/><path d="M17.99 11.66A6 6 0 0 1 15.77 16.67"/><circle cx="12" cy="12" r="2"/><path d="m13.41 10.59 5.66-5.66"/>');
  EC.icon('webhook', '<path d="M18 16.98h-5.99c-1.1 0-1.95.94-2.48 1.9A4 4 0 0 1 2 17c.01-.7.2-1.4.57-2"/><path d="m6 17 3.13-5.78c.53-.97.1-2.18-.5-3.1a4 4 0 1 1 6.89-4.06"/><path d="m12 6 3.13 5.73C15.66 12.7 16.9 13 18 13a4 4 0 0 1 0 8"/>');

  const API = '/api/devtools';
  const lsGet = (k, d) => { try { return localStorage.getItem(k) || d; } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } };
  const KIND_TAG = {php: 'blue', static: 'ok', app: 'violet', docker: 'warn', compose: 'warn'};
  const KIND_LABEL = {php: 'PHP', static: 'Static', app: 'App process', docker: 'Docker', compose: 'Compose'};
  const ST_TAG = {success: 'ok', failed: 'bad', running: 'warn'};
  const relFmt = (r) => r && /^\d{14}$/.test(r) ? `${r.slice(0, 4)}-${r.slice(4, 6)}-${r.slice(6, 8)} ${r.slice(8, 10)}:${r.slice(10, 12)}:${r.slice(12, 14)}` : (r || '');
  const ago = (t) => { if (!t) return ''; const s = Math.floor(Date.now() / 1000 - t); return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`; };
  const hookUrl = (path) => location.origin + path;
  const busy = async (btn, fn) => { if (btn) btn.disabled = true; try { return await fn(); } finally { if (btn) btn.disabled = false; } };

  // ======================================================================= plan form (wizard + settings)
  const envRow = (e) => `<div class="dt-envrow"><input data-ek placeholder="KEY" value="${esc(e.key)}" autocomplete="off" spellcheck="false">
    <input data-ev placeholder="value" value="${esc(e.value)}" autocomplete="off" spellcheck="false"><button type="button" class="link red" data-env-del title="Remove" aria-label="Remove">${ic('trash')}</button></div>`;
  const readEnvRows = (root) => $$('.dt-envrow', root).map((r) => ({key: $('[data-ek]', r).value.trim(), value: $('[data-ev]', r).value})).filter((x) => x.key);
  const verOptions = (list, cur) => list.map((v) => typeof v === 'string' ? `<option ${v === cur ? 'selected' : ''}>${esc(v)}</option>`
    : `<option value="${esc(v.id)}" ${v.id === cur ? 'selected' : ''}>${esc(v.label)}</option>`).join('');

  function planForm(p, meta, source) {
    const V = meta.versions || {}, k = p.kind;
    const fw = (meta.frameworks || []).map((f) => `<option value="${f.key}" ${f.key === p.framework ? 'selected' : ''}>${esc(f.label)}</option>`).join('');
    const runtimeSel = k === 'app' && V[p.runtime] ? `<label>${esc({node: 'Node.js', python: 'Python', ruby: 'Ruby', go: 'Go', dotnet: '.NET'}[p.runtime] || p.runtime)} version
        <select name="version">${V[p.runtime].length ? verOptions(V[p.runtime], p.version) : '<option value="">Not installed</option>'}</select></label>` : '';
    const phpSel = k === 'php' ? `<label>PHP version<select name="php">${V.php.length ? verOptions(V.php, p.php) : '<option value="">No PHP installed</option>'}</select></label>` : '';
    const nodeSel = (p.node || p.runtime === 'node') && k !== 'app' ? `<label>Node.js for the build<select name="node">${V.node.length ? verOptions(V.node, p.node) : '<option value="">Not installed</option>'}</select></label>` : '';
    const presets = (meta.presets || []).map((x) => `<option value="${x}" ${x === p.preset ? 'selected' : ''}>${x || 'None'}</option>`).join('');
    return `<div class="dt-plan">
      <div class="row2"><label>Framework<select name="framework" data-fw>${fw}</select></label>${phpSel || runtimeSel || nodeSel || `<label>Type<input value="${esc(KIND_LABEL[k] || k)}" disabled></label>`}</div>
      ${phpSel && nodeSel ? `<div class="row2">${nodeSel}<span></span></div>` : ''}
      ${runtimeSel && phpSel ? runtimeSel : ''}
      ${k !== 'docker' && k !== 'compose' ? `<label>Install dependencies<input name="install" value="${esc(p.install)}" placeholder="(none)" spellcheck="false" class="mono"></label>
      <label>Build command<input name="build" value="${esc(p.build)}" placeholder="(none)" spellcheck="false" class="mono"></label>` : ''}
      ${k === 'app' ? `<label>Start command <small class="muted">($PORT and HOST=127.0.0.1 are set for you)</small><input name="start" value="${esc(p.start)}" spellcheck="false" class="mono"></label>` : ''}
      ${k === 'php' || k === 'static' ? `<div class="row2"><label>${k === 'static' && p.build ? 'Build output folder' : 'Document root (inside the code)'}<input name="docroot" value="${esc(p.docroot)}" placeholder="(project root)" spellcheck="false" class="mono"></label>
        <label>URL rewrite preset<select name="preset">${presets}</select></label></div>` : ''}
      ${k === 'docker' ? `<label>Container port (EXPOSE)<input name="container_port" type="number" value="${esc(p.container_port || '')}"></label>` : ''}
      ${k === 'compose' ? `<label>Host port the compose file publishes on 127.0.0.1<input name="port" type="number" value="${esc(p.port || '')}" placeholder="8080"></label>` : ''}
      ${k === 'app' || k === 'docker' || k === 'compose' ? `<label>Health check path<input name="health" value="${esc(p.health || '/')}" spellcheck="false" class="mono"></label>` : ''}
      ${k !== 'static' ? `<label>Migration command <small class="muted">(runs when "Run migrations" is ticked)</small><input name="migrate" value="${esc(p.migrate)}" placeholder="(none)" spellcheck="false" class="mono"></label>` : ''}
      ${source === 'git' ? `<label>Shared paths <small class="muted">(kept between releases, comma separated)</small><input name="shared" value="${esc((p.shared || []).join(', '))}" placeholder="storage, wp-content/uploads" spellcheck="false" class="mono"></label>` : ''}
      <div class="dt-sec">${ic('key')}Environment variables <small class="muted">written to .env (shared between releases)</small></div>
      <div class="dt-env">${(p.env || []).map(envRow).join('')}</div>
      <button type="button" class="btn sm" data-env-add>${ic('plus')}Add variable</button>
      ${(p.notes || []).length ? `<div class="hero-note dt-notes">${ic('info')}<div>${p.notes.map(esc).join('<br>')}</div></div>` : ''}
    </div>`;
  }
  function bindPlanForm(root, onFw) {
    root.addEventListener('click', (e) => {
      if (e.target.closest('[data-env-add]')) { $('.dt-env', root).insertAdjacentHTML('beforeend', envRow({key: '', value: ''})); $('.dt-env .dt-envrow:last-child [data-ek]', root).focus(); }
      const del = e.target.closest('[data-env-del]'); if (del) del.parentElement.remove();
    });
    const f = $('[data-fw]', root); if (f && onFw) f.onchange = () => onFw(f.value);
  }
  function readPlan(root, base) {
    const p = {...base, env: readEnvRows(root)};
    $$('.dt-plan [name]', root).forEach((i) => { p[i.name] = i.value; });
    if ('shared' in p && typeof p.shared === 'string') p.shared = p.shared.split(',').map((x) => x.trim()).filter(Boolean);
    if (p.kind === 'app' && p.runtime === 'node') p.node = p.version;
    if (p.kind === 'app' && p.runtime === 'python') p.python = p.version;
    return p;
  }

  // ======================================================================= deploy wizard
  async function deployWizard(opts = {}) {
    const [meta, keys] = await Promise.all([GET(`${API}/meta`), GET(`${API}/keys`)]);
    const owner = opts.site_id ? '' : await ownerField();
    const free = meta.sites.filter((s) => !s.recipe);
    const m = modal({title: 'Deploy a website', wide: true, footer: false, body: '<div class="dt-wiz"></div>'});
    const box = $('.dt-wiz', m.root);
    const st = {source: lsGet('dt-src', 'git'), target: opts.site_id ? 'site' : 'new', key_id: '', plan: null, det: null};
    const steps = (n) => `<div class="dt-steps">${['Source', 'Review plan', 'Deploy'].map((l, i) => `<span class="${i < n ? 'done' : i === n ? 'on' : ''}"><i>${i + 1}</i>${l}</span>`).join('')}</div>`;
    const keyOpts = (list) => `<option value="">None (public repository or https token)</option>${list.map((k) => `<option value="${k.id}">${esc(k.name)} - ${esc(k.fingerprint.slice(0, 22))}…</option>`).join('')}<option value="new">+ Generate a new deploy key</option>`;

    function step1() {
      box.innerHTML = `${steps(0)}
        <div class="pills dt-pills" data-g="src"><button type="button" data-v="git">${ic('branch')}Git repository</button><button type="button" data-v="folder">${ic('folder')}Existing folder</button></div>
        <div data-src="git"><div class="row2"><label>Repository URL<input name="repo" placeholder="https://github.com/you/app.git" spellcheck="false" autocomplete="off"></label>
          <label>Branch<input name="branch" value="main" spellcheck="false"></label></div>
          <label>Deploy key <small class="muted">(private repositories over SSH)</small><select name="key_id">${keyOpts(keys)}</select></label>
          <div class="dt-keybox" hidden></div></div>
        <div data-src="folder" hidden><label>Folder on the server<input name="folder" placeholder="${meta.admin ? '/www/wwwroot/example.com' : '~/example.com'}" spellcheck="false"></label>
          <p class="muted dt-small">Builds run in place (no releases, so no rollback). Use a Git repository for release-based deploys with rollback.</p></div>
        <div class="dt-sec">${ic('globe')}Where should it run?</div>
        ${opts.site_id ? `<div class="hero-note">${ic('globe')}<div>Deploying to <b>${esc((meta.sites.find((s) => s.id === opts.site_id) || {}).domain || 'this website')}</b></div></div>`
          : `<div class="pills dt-pills" data-g="tgt"><button type="button" data-v="new">New website</button><button type="button" data-v="site">Existing website</button></div>
        <div data-tgt="new"><div class="row2"><label>Domain<input name="domain" placeholder="app.example.com" spellcheck="false" autocomplete="off"></label>${owner || '<span></span>'}</div>
          <label class="chk"><input type="checkbox" name="www" checked> Also answer on www. (for a top-level domain)</label></div>
        <div data-tgt="site" hidden>${free.length ? `<label>Website<select name="site_id">${free.map((s) => `<option value="${s.id}">${esc(s.domain)} (${esc(s.type)})</option>`).join('')}</select></label>
          <p class="muted dt-small">The website's type (PHP, static, proxy) and document root are changed to match the plan.</p>` : `<p class="muted">Every website already has a deployment.</p>`}</div>`}
        <div class="dt-foot"><button class="btn" data-x2>Cancel</button><button class="btn primary" data-next>${ic('search')}Detect framework</button></div>`;
      const pick = (g, v) => {
        $$(`[data-g="${g}"] [data-v]`, box).forEach((b) => b.classList.toggle('on', b.dataset.v === v));
        $$(`[data-${g}]`, box).forEach((x) => { x.hidden = x.dataset[g] !== v; });
      };
      pick('src', st.source); if (!opts.site_id) pick('tgt', st.target);
      $$('[data-g] [data-v]', box).forEach((b) => b.onclick = () => { const g = b.parentElement.dataset.g; if (g === 'src') st.source = b.dataset.v; else st.target = b.dataset.v; pick(g, b.dataset.v); });
      $('[data-x2]', box).onclick = () => m.close();
      const ks = $('[name=key_id]', box);
      ks.onchange = async () => {
        const kb = $('.dt-keybox', box);
        if (ks.value !== 'new') { kb.hidden = true; return; }
        const j = await POST(`${API}/keys`, {name: 'deploy key', owner_id: $('[name=owner_id]', box)?.value || ''}).catch(() => null);
        if (!j) { ks.value = ''; return; }
        keys.unshift({id: j.data.id, name: j.data.name, fingerprint: j.data.fingerprint});
        ks.innerHTML = keyOpts(keys); ks.value = String(j.data.id);
        kb.hidden = false;
        kb.innerHTML = `<div class="hero-note">${ic('key')}<div><b>Add this read-only deploy key to the repository</b> (GitHub: Settings > Deploy keys; GitLab: Settings > Repository > Deploy keys), then use the <code>git@…</code> URL.
          <pre class="dt-pub">${esc(j.data.pubkey)}</pre><button type="button" class="btn sm" data-cp>${ic('check')}Copy public key</button></div></div>`;
        $('[data-cp]', kb).onclick = () => copy(j.data.pubkey);
      };
      $('[data-next]', box).onclick = (e) => busy(e.currentTarget, async () => {
        const f = formData(box);
        lsSet('dt-src', st.source);
        st.form = {source: st.source, repo: f.repo, branch: f.branch, key_id: ks.value === 'new' ? '' : ks.value, folder: f.folder,
          target: st.target, domain: f.domain, www: f.www, owner_id: f.owner_id || '', site_id: opts.site_id || f.site_id || ''};
        if (st.target === 'new' && !opts.site_id && !st.form.domain) { toast('Enter the domain for the new website', true); return; }
        const site = st.form.target === 'site' ? meta.sites.find((s) => String(s.id) === String(st.form.site_id)) : null;
        const j = await POST(`${API}/detect`, {...st.form, domain: site ? site.domain : st.form.domain});
        st.det = j.data; st.plan = j.data.plan; meta.versions = j.data.versions || meta.versions;
        step2();
      });
    }

    function step2() {
      const d = st.det;
      box.innerHTML = `${steps(1)}
        <div class="dt-detect">${ic('check')}<div><b>${esc(d.plan.label)}</b> detected <span class="tag ${KIND_TAG[d.plan.kind] || ''}">${esc(KIND_LABEL[d.plan.kind] || d.plan.kind)}</span>
          <div class="muted dt-small">${d.count} files${d.head && d.head.sha ? ` · commit <code>${esc(d.head.sha)}</code> ${esc(d.head.message || '')}` : ''}</div></div></div>
        <details class="dt-files"><summary>Files found</summary><div>${d.files.map((f) => `<code>${esc(f)}</code>`).join(' ')}</div></details>
        <div class="dt-planbox">${planForm(st.plan, meta, st.form.source)}</div>
        <div class="dt-sec">${ic('gear')}Options</div>
        <div class="dt-opts">
          ${st.plan.migrate !== undefined && st.plan.kind !== 'static' ? '<label class="chk"><input type="checkbox" name="migrate"> Run migrations on every deploy</label>' : ''}
          <label class="chk"><input type="checkbox" name="create_db"> Create a MySQL database and add DB_* variables</label>
          ${st.form.source === 'git' ? `<label class="chk"><input type="checkbox" name="auto" checked> Deploy automatically on push (webhook)</label>
          <label class="dt-keep">Releases to keep<input type="number" name="keep" value="5" min="2" max="20"></label>` : ''}
        </div>
        <div class="dt-foot"><button class="btn" data-back>${ic('chevl')}Back</button><button class="btn primary" data-go>${ic('rocket')}Deploy now</button></div>`;
      bindPlanForm($('.dt-planbox', box), async (fw) => {
        const j = await GET(`${API}/meta`).then(() => POST(`${API}/plan`, {framework: fw, domain: st.form.domain}));
        st.plan = j.data; step2();
      });
      $('[data-back]', box).onclick = step1;
      $('[data-go]', box).onclick = (e) => busy(e.currentTarget, async () => {
        const plan = readPlan($('.dt-planbox', box), st.plan);
        const o = formData($('.dt-opts', box));
        const j = await POST(`${API}/deploy/`, {...st.form, plan, migrate: o.migrate, create_db: o.create_db, auto: o.auto !== false, keep: o.keep});
        m.close();
        if (j.data.db) toast(`Database ${j.data.db.name} created - credentials are in the site's .env`);
        watchTask(j.data.task, `Deploy ${plan.label}`, () => { opts.done && opts.done(); if (location.hash.startsWith('#devtools')) reload(); });
      });
    }
    step1();
  }

  // ======================================================================= deployment detail (history, rollback, webhook)
  function logModal(rid, did, title) {
    const m = modal({title, wide: true, body: '<pre class="log">Loading…</pre>', cancelText: 'Close'});
    const pre = $('pre', m.root); let stop = false; m.onClose = () => { stop = true; };
    (async function poll() {
      if (stop) return;
      const d = await GET(`${API}/deploy/${rid}/log/${did}`).catch(() => null); if (!d) return;
      pre.textContent = d.log || '(empty)'; pre.scrollTop = pre.scrollHeight;
      if (d.status === 'running') setTimeout(poll, 1500);
    })();
  }

  async function settingsModal(r, done) {
    const meta = await GET(`${API}/meta`);
    const m = modal({title: `Deployment settings · ${r.domain}`, wide: true, okText: 'Save', body: `
      ${r.source === 'git' ? `<div class="row2"><label>Repository URL<input name="repo" value="${esc(r.repo.includes('***') ? '' : r.repo)}" placeholder="${esc(r.repo)} (unchanged)" spellcheck="false"></label>
      <label>Branch<input name="branch" value="${esc(r.branch)}"></label></div>` : ''}
      <div class="dt-planbox">${planForm(r.plan, {...meta, versions: meta.versions}, r.source)}</div>
      <div class="dt-opts"><label class="chk"><input type="checkbox" name="migrate" ${r.migrate ? 'checked' : ''}> Run migrations on every deploy</label>
      ${r.source === 'git' ? `<label class="chk"><input type="checkbox" name="auto" ${r.auto ? 'checked' : ''}> Deploy automatically on push</label>
      <label class="dt-keep">Releases to keep<input type="number" name="keep" value="${r.keep}" min="2" max="20"></label>` : ''}</div>`,
    onOk: async (root) => {
      const plan = readPlan($('.dt-planbox', root), r.plan);
      const o = formData($('.dt-opts', root));
      const body = {plan, migrate: o.migrate, auto: o.auto, keep: o.keep};
      const repo = $('[name=repo]', root)?.value.trim(); if (repo) body.repo = repo;
      if ($('[name=branch]', root)) body.branch = $('[name=branch]', root).value.trim();
      const j = await POST(`${API}/deploy/${r.id}/update`, body); toast(j.msg); done && done();
    }});
    bindPlanForm($('.dt-planbox', m.root));
  }

  async function deployDetail(rid, done) {
    const m = modal({title: 'Deployment', wide: true, footer: false, body: '<div class="dt-detail"><div class="sk" style="height:220px"></div></div>'});
    const box = $('.dt-detail', m.root);
    const draw = async () => {
      const r = await GET(`${API}/deploy/${rid}`);
      $('.modal-h b', m.root).textContent = `Deployment · ${r.domain}`;
      const hook = hookUrl(r.webhook);
      const canRb = r.source === 'git' && r.history.some((h) => h.available && h.release !== r.current);
      box.innerHTML = `<div class="dt-dhead">
          <div class="kv"><span>Framework</span><span>${esc(r.label)} <span class="tag ${KIND_TAG[r.kind] || ''}">${esc(KIND_LABEL[r.kind] || r.kind)}</span></span>
            <span>Source</span><span>${r.source === 'git' ? `${ic('branch')} <code>${esc(r.repo)}</code> @ <b>${esc(r.branch)}</b>` : `<code>${esc(r.folder)}</code>`}</span>
            <span>Live release</span><span>${r.current ? `<b>${esc(relFmt(r.current))}</b>` : '-'}${r.kind === 'app' && r.slot ? ` · slot <b>${r.slot === 'a' ? 'blue' : 'green'}</b>` : ''}</span>
            <span>Last deploy</span><span>${r.last ? `<span class="tag ${ST_TAG[r.last.status] || ''}">${esc(r.last.status)}</span> ${esc(ago(r.last.started))}` : '-'}</span></div>
          <div class="dt-dacts"><button class="btn primary" data-rd>${ic('rocket')}Redeploy</button>
            ${canRb ? `<button class="btn" data-rb>${ic('refresh')}Roll back</button>` : ''}
            <button class="btn" data-set>${ic('gear')}Settings</button><button class="btn danger" data-del>${ic('trash')}Remove</button></div></div>
        ${r.source === 'git' ? `<div class="dt-hook"><div class="dt-sec">${ic('webhook')}Deploy on push <span class="tag ${r.auto ? 'ok' : ''}">${r.auto ? 'On' : 'Off'}</span></div>
          <div class="dt-copyrow"><span>Payload URL</span><code data-c="${esc(hook)}">${esc(hook)}</code></div>
          <div class="dt-copyrow"><span>Secret</span><code data-sec>${'•'.repeat(24)}</code><button class="btn sm" data-show>${ic('eye')}Show</button><button class="btn sm" data-rot>${ic('refresh')}New secret</button></div>
          <p class="muted dt-small">GitHub: content type <b>application/json</b>, paste the secret, event <b>push</b> (signature checked with HMAC SHA-256). GitLab: paste the secret as <b>Secret token</b>, tick <b>Push events</b>. Gitea / Forgejo: secret as well. Pushes to other branches are ignored.</p></div>` : ''}
        <div class="dt-sec">${ic('clock')}History</div>
        ${r.history.length ? `<div class="tbl-wrap"><table><tr><th>When</th><th>Release</th><th>Commit</th><th>Trigger</th><th>Status</th><th></th></tr>${r.history.map((h) => `<tr>
          <td>${esc(fmtTime(h.started))}</td><td>${h.release ? `<code>${esc(relFmt(h.release))}</code>${h.release === r.current ? ' <span class="tag ok">live</span>' : ''}` : '-'}</td>
          <td>${h.commit_sha ? `<code>${esc(h.commit_sha.slice(0, 7))}</code> ${esc(h.message || '')}` : esc(h.message || '')}</td><td>${esc(h.via)}</td>
          <td><span class="tag ${ST_TAG[h.status] || ''}">${esc(h.status)}</span></td>
          <td class="acts">${h.task_id ? `<button class="link" data-log="${h.id}">Log</button>` : ''}${h.available && h.release !== r.current ? `<button class="link" data-rbto="${esc(h.release)}">Roll back here</button>` : ''}</td></tr>`).join('')}</table></div>` : empty('clock', 'No deploys yet')}`;
      $('[data-rd]', box).onclick = (e) => busy(e.currentTarget, async () => { const j = await POST(`${API}/deploy/${rid}/redeploy`); toast(j.msg); if (j.data.task) watchTask(j.data.task, `Deploy ${r.domain}`, () => { draw(); done && done(); }); });
      const rb = async (rel) => { if (!(await confirmBox(`Switch <b>${esc(r.domain)}</b> back to release <b>${esc(relFmt(rel) || 'the previous one')}</b>?`, 'Roll back'))) return;
        const j = await POST(`${API}/deploy/${rid}/rollback`, {release: rel || ''}); watchTask(j.data.task, `Rollback ${r.domain}`, () => { draw(); done && done(); }); };
      if ($('[data-rb]', box)) $('[data-rb]', box).onclick = () => rb('');
      $$('[data-rbto]', box).forEach((b) => b.onclick = () => rb(b.dataset.rbto));
      $$('[data-log]', box).forEach((b) => b.onclick = () => logModal(rid, b.dataset.log, `Deploy log · ${r.domain}`));
      $('[data-set]', box).onclick = () => settingsModal(r, draw);
      $('[data-del]', box).onclick = async () => { if (!(await confirmBox(`Remove the deployment of <b>${esc(r.domain)}</b>? The website and its live release keep running; the webhook stops working.`, 'Remove'))) return;
        const j = await POST(`${API}/deploy/${rid}/delete`); toast(j.msg); m.close(); done && done(); };
      $$('[data-c]', box).forEach((c) => c.onclick = () => copy(c.dataset.c));
      if ($('[data-show]', box)) {
        $('[data-show]', box).onclick = () => { const c = $('[data-sec]', box); c.textContent = r.secret; c.onclick = () => copy(r.secret); };
        $('[data-rot]', box).onclick = async () => { if (await confirmBox('Create a new webhook secret? Update it in GitHub / GitLab afterwards.', 'New secret')) { await POST(`${API}/deploy/${rid}/secret`); draw(); } };
      }
    };
    await draw();
  }

  // ======================================================================= Developer tools page
  const PAGE_TABS = [['deploy', 'rocket', 'Deployments'], ['net', 'radar', 'Network tools'], ['util', 'wrench', 'Utilities'], ['insp', 'webhook', 'Request inspector']];
  EC.page({key: 'devtools', crumb: 'Developer tools', heading: 'Developer <em>tools.</em>', icon: 'wrench', section: 'Software',
    sub: 'Deploy any framework from Git, inspect DNS, SSL and HTTP, debug webhooks and use everyday developer utilities',
    view: async (el) => {
      const want = (location.hash.split('?')[1] || '').match(/tab=(\w+)/);
      let cur = want ? want[1] : lsGet('dt-tab', 'deploy');
      if (!PAGE_TABS.some((t) => t[0] === cur)) cur = 'deploy';
      el.innerHTML = `<div class="tabs dt-tabs">${PAGE_TABS.map(([k, i, l]) => `<button data-tab="${k}">${ic(i)}<span>${l}</span></button>`).join('')}</div><div class="dt-body"></div>`;
      const body = $('.dt-body', el);
      let stopper = null;
      onLeave(() => stopper && stopper());
      const show = async (k) => {
        if (stopper) { stopper(); stopper = null; }
        cur = k; lsSet('dt-tab', k);
        $$('.dt-tabs [data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k));
        body.innerHTML = '<div class="sk sk-row"></div><div class="sk sk-row"></div>';
        body.classList.remove('dt-in'); void body.offsetWidth; body.classList.add('dt-in');
        stopper = await TAB_VIEWS[k](body) || null;
      };
      $$('.dt-tabs [data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      await show(cur);
    }});
  EC.create('rocket', 'Deploy from Git', () => deployWizard({done: () => { if (location.hash.startsWith('#devtools')) reload(); }}));

  const TAB_VIEWS = {
    async deploy(c) {
      const list = await GET(`${API}/deploy/`);
      c.innerHTML = `<div class="toolbar"><button class="btn primary" data-new>${ic('rocket')}Deploy a website</button><button class="btn" data-keys>${ic('key')}Deploy keys</button>
          <span class="sp"></span><span class="muted dt-small">Laravel · Symfony · WordPress · Next.js · Nuxt · Django · FastAPI · Rails · Go · .NET · static builds${isAdmin() ? ' · Docker' : ''}</span></div>
        ${list.length ? `<div class="tbl-wrap"><table><tr><th>Website</th><th>Framework</th><th>Source</th><th>Live release</th><th>Last deploy</th><th></th></tr>${list.map((r) => `<tr>
          <td><div class="name-cell"><span class="ni">${ic(r.kind === 'app' ? 'cpu' : r.kind === 'php' ? 'code' : r.kind === 'static' ? 'file' : 'box')}</span><div><b>${esc(r.domain)}</b>${r.auto && r.source === 'git' ? '<div class="muted dt-small">auto deploy on push</div>' : ''}</div></div></td>
          <td>${esc(r.label)} <span class="tag ${KIND_TAG[r.kind] || ''}">${esc(KIND_LABEL[r.kind] || r.kind)}</span></td>
          <td class="dt-src">${r.source === 'git' ? `<code>${esc(r.repo.replace(/^https:\/\/(www\.)?/, '').replace(/\.git$/, ''))}</code> @ ${esc(r.branch)}` : `<code>${esc(r.folder)}</code>`}</td>
          <td>${r.current ? esc(relFmt(r.current)) : '-'}</td>
          <td>${r.last ? `<span class="tag ${ST_TAG[r.last.status] || ''}">${esc(r.last.status)}</span> <span class="muted">${esc(ago(r.last.started))}</span>` : '-'}</td>
          <td class="acts"><button class="link" data-rd="${r.id}">Redeploy</button><button class="link" data-open="${r.id}">History</button></td></tr>`).join('')}</table></div>`
        : `<div class="card dt-hero"><div>${ic('rocket')}</div><h3>Host anything, push to deploy</h3><p class="muted">Point at a Git repository or a folder. The panel detects the framework, installs dependencies, builds, sets the document root or starts the app process, and switches traffic only when the new release is healthy.</p><button class="btn primary" data-new>${ic('rocket')}Deploy your first site</button></div>`}`;
      $$('[data-new]', c).forEach((b) => b.onclick = () => deployWizard({done: () => TAB_VIEWS.deploy(c)}));
      $('[data-keys]', c).onclick = () => keysModal();
      $$('[data-open]', c).forEach((b) => b.onclick = () => deployDetail(+b.dataset.open, () => TAB_VIEWS.deploy(c)));
      $$('[data-rd]', c).forEach((b) => b.onclick = () => busy(b, async () => { const j = await POST(`${API}/deploy/${b.dataset.rd}/redeploy`); toast(j.msg); if (j.data.task) watchTask(j.data.task, 'Deploy', () => TAB_VIEWS.deploy(c)); }));
    },
    net: (c) => netTools(c),
    util: (c) => utilities(c),
    insp: (c) => inspector(c),
  };

  async function keysModal() {
    const draw = async (m) => {
      const keys = await GET(`${API}/keys`);
      $('.modal-b', m.root).innerHTML = `<p class="muted" style="margin-top:0">Read-only SSH keys for private repositories. Add the public key to GitHub / GitLab as a <b>deploy key</b>; the private key stays on the server, readable only by ${isAdmin() ? 'the site user' : 'your account'}.</p>
        <div class="toolbar"><button class="btn primary" data-gen>${ic('plus')}Generate key</button></div>
        ${keys.length ? keys.map((k) => `<div class="dt-key"><div><b>${esc(k.name)}</b> <span class="muted dt-small">${esc(k.fingerprint)} · ${esc(fmtDate(k.created))}</span><pre class="dt-pub">${esc(k.pubkey)}</pre></div>
          <div class="acts"><button class="link" data-cp="${esc(k.pubkey)}">Copy</button><button class="link red" data-del="${k.id}">Delete</button></div></div>`).join('') : empty('key', 'No deploy keys yet')}`;
      $('[data-gen]', m.root).onclick = async () => { await POST(`${API}/keys`, {name: 'deploy key'}); draw(m); };
      $$('[data-cp]', m.root).forEach((b) => b.onclick = () => copy(b.dataset.cp));
      $$('[data-del]', m.root).forEach((b) => b.onclick = async () => { if (await confirmBox('Delete this deploy key?', 'Delete')) { await POST(`${API}/keys/${b.dataset.del}/delete`); draw(m); } });
    };
    const m = modal({title: 'Deploy keys', wide: true, footer: false, body: ''});
    draw(m);
  }

  // ======================================================================= network tools
  const DNS_TYPES = ['A', 'AAAA', 'CNAME', 'MX', 'TXT', 'NS', 'SOA', 'CAA', 'SRV', 'PTR', 'DS', 'DNSKEY', 'HTTPS', 'ANY'];
  const NET = [
    {k: 'dns', l: 'DNS lookup', i: 'globe', f: `<input name="name" placeholder="example.com" spellcheck="false"><select name="type">${DNS_TYPES.map((t) => `<option>${t}</option>`).join('')}</select>`,
      r: (d) => `<div class="tbl-wrap"><table><tr><th>Type</th><th>Records</th><th>TTL</th><th>Time</th></tr>${d.results.map((x) => `<tr><td><span class="tag blue">${x.type}</span></td>
        <td class="dt-recs">${x.records.length ? x.records.map((v) => `<code>${esc(v)}</code>`).join('') : `<span class="muted">${esc(x.error || 'no records')}</span>`}</td><td>${x.ttl || '-'}</td><td>${x.ms} ms</td></tr>`).join('')}</table></div>`},
    {k: 'propagation', l: 'Propagation', i: 'radar', f: `<input name="name" placeholder="example.com" spellcheck="false"><select name="type">${['A', 'AAAA', 'CNAME', 'MX', 'NS', 'TXT', 'CAA'].map((t) => `<option>${t}</option>`).join('')}</select>`,
      r: (d) => { const cnt = {}; d.results.forEach((x) => { const s = x.records.slice().sort().join(' '); cnt[s] = (cnt[s] || 0) + 1; });
        const major = Object.entries(cnt).sort((a, b) => b[1] - a[1])[0]?.[0] || '';
        const same = d.results.filter((x) => x.records.slice().sort().join(' ') === major && x.records.length).length;
        return `<div class="dt-prop-sum"><b>${same}/${d.results.length}</b> resolvers agree${same === d.results.length ? ` <span class="tag ok">Propagated</span>` : ` <span class="tag warn">Still propagating</span>`}</div>
        <div class="dt-prop">${d.results.map((x) => { const okk = x.records.length && x.records.slice().sort().join(' ') === major;
          return `<div class="dt-res ${okk ? 'ok' : x.records.length ? 'warn' : 'bad'}"><div><b>${esc(x.resolver)}</b><span class="muted">${esc(x.ip)}</span></div>
          <div>${x.records.length ? x.records.map((v) => `<code>${esc(v)}</code>`).join(' ') : `<span class="muted">${esc(x.error || 'no answer')}</span>`}</div><small>${x.ms} ms</small></div>`; }).join('')}</div>`; }},
    {k: 'whois', l: 'WHOIS', i: 'search', f: '<input name="name" placeholder="example.com or 8.8.8.8" spellcheck="false">',
      r: (d) => `${d.summary.length ? `<div class="kv dt-kv">${d.summary.map(([k, v]) => `<span>${esc(k)}</span><span>${esc(v)}</span>`).join('')}</div>` : ''}
        <details class="dt-raw" ${d.summary.length ? '' : 'open'}><summary>Raw WHOIS</summary><pre class="log">${esc(d.raw)}</pre></details>`},
    {k: 'ssl', l: 'SSL certificate', i: 'lock', f: '<input name="host" placeholder="example.com" spellcheck="false"><input name="port" type="number" value="443" class="dt-port" aria-label="Port">',
      r: (d) => `<div class="dt-sslhead ${d.trusted ? 'ok' : 'bad'}">${ic(d.trusted ? 'lock' : 'alert')}<div><b>${d.trusted ? 'Trusted and valid for ' + esc(d.host) : 'Not trusted'}</b>
        <div class="muted dt-small">${esc(d.ip)}:${d.port} · ${esc(d.protocol || '?')} · ${esc(d.cipher || '')}${d.verify_error ? ' · ' + esc(d.verify_error) : ''}</div></div></div>
        <div class="dt-chain">${d.chain.map((x, i) => `<div class="dt-cert"><div class="dt-certh"><span class="tag ${i ? 'violet' : 'blue'}">${i ? (i === d.chain.length - 1 ? 'Intermediate / root' : 'Intermediate') : 'Leaf'}</span>
          ${x.days != null ? `<span class="tag ${x.days < 0 ? 'bad' : x.days < 15 ? 'warn' : 'ok'}">${x.days < 0 ? 'Expired' : x.days + ' days left'}</span>` : ''}</div>
          <div class="kv dt-kv"><span>Subject</span><span>${esc(x.subject)}</span><span>Issuer</span><span>${esc(x.issuer)}</span><span>Valid</span><span>${esc(x.not_before)} → ${esc(x.not_after)}</span>
          ${x.san.length ? `<span>Names</span><span>${x.san.map(esc).join(', ')}</span>` : ''}<span>SHA-256</span><span class="mono dt-small">${esc(x.sha256)}</span></div></div>`).join('') || '<p class="muted">No certificate chain returned.</p>'}</div>`},
    {k: 'http', l: 'HTTP headers', i: 'arrow', f: '<input name="url" placeholder="https://example.com/path" spellcheck="false"><select name="method"><option>HEAD</option><option>GET</option></select>',
      r: (d) => `<div class="dt-hops">${d.hops.map((h, i) => `<details class="dt-hop" ${i === d.hops.length - 1 ? 'open' : ''}><summary><span class="tag ${h.status >= 500 || !h.status ? 'bad' : h.status >= 400 ? 'warn' : h.status >= 300 ? 'violet' : 'ok'}">${h.status || 'ERR'}</span>
        <code>${esc(h.url)}</code><small class="muted">${h.ms} ms · ${esc(h.ip)}</small></summary>${h.headers.length ? `<div class="kv dt-kv">${h.headers.map(([k, v]) => `<span>${esc(k)}</span><span>${esc(v)}</span>`).join('')}</div>` : `<p class="muted">${esc(h.reason)}</p>`}</details>`).join('<div class="dt-hoparrow">' + ic('down') + '</div>')}</div>
        ${(() => { const last = d.hops[d.hops.length - 1]; if (!last || !last.headers.length) return ''; const hs = Object.fromEntries(last.headers.map(([k, v]) => [k.toLowerCase(), v]));
          const sec = [['strict-transport-security', 'HSTS'], ['content-security-policy', 'CSP'], ['x-frame-options', 'X-Frame-Options'], ['x-content-type-options', 'X-Content-Type-Options'], ['referrer-policy', 'Referrer-Policy'], ['permissions-policy', 'Permissions-Policy']];
          return `<div class="dt-sec">${ic('shield')}Security headers</div><div class="dt-chips">${sec.map(([h, l]) => `<span class="tag ${hs[h] ? 'ok' : 'bad'}">${ic(hs[h] ? 'check' : 'alert')}${l}</span>`).join('')}</div>`; })()}`},
    {k: 'port', l: 'Port check', i: 'server', f: '<input name="host" placeholder="example.com" spellcheck="false"><input name="ports" placeholder="22, 80, 443" class="dt-ports">',
      r: (d) => `<p class="muted dt-small">${esc(d.host)} → ${esc(d.ip)} (checked from this server)</p><div class="dt-portgrid">${d.results.map((x) => `<div class="dt-res ${x.open ? 'ok' : 'bad'}"><b>${x.port}</b><span class="tag ${x.open ? 'ok' : 'bad'}">${x.open ? 'Open' : 'Closed'}</span><small class="muted">${x.open ? x.ms + ' ms' : esc(x.error)}</small></div>`).join('')}</div>`},
    {k: 'ping', l: 'Ping', i: 'activity', f: '<input name="host" placeholder="example.com" spellcheck="false">',
      r: (d) => `${d.loss != null ? `<div class="dt-chips"><span class="tag ${d.loss ? (d.loss === 100 ? 'bad' : 'warn') : 'ok'}">${d.loss}% loss</span>${d.avg != null ? `<span class="tag blue">avg ${d.avg} ms</span>` : ''}</div>` : ''}<pre class="log">${esc(d.output)}</pre>`},
    {k: 'traceroute', l: 'Traceroute', i: 'branch', f: '<input name="host" placeholder="example.com" spellcheck="false">', r: (d) => `<pre class="log">${esc(d.output)}</pre>`},
  ];
  function netTools(c) {
    let cur = lsGet('dt-net', 'dns'); if (!NET.some((t) => t.k === cur)) cur = 'dns';
    c.innerHTML = `<div class="dt-split"><nav class="dt-side">${NET.map((t) => `<button data-t="${t.k}">${ic(t.i)}<span>${t.l}</span></button>`).join('')}</nav><div class="card dt-pane"></div></div>`;
    const pane = $('.dt-pane', c);
    const show = (k) => {
      cur = k; lsSet('dt-net', k);
      const t = NET.find((x) => x.k === k);
      $$('[data-t]', c).forEach((b) => b.classList.toggle('on', b.dataset.t === k));
      pane.innerHTML = `<h3 class="dt-h">${ic(t.i)}${t.l}</h3><form class="dt-form" autocomplete="off">${t.f}<button class="btn primary">${ic('search')}Run</button></form><div class="dt-out"></div>
        <p class="muted dt-small dt-fine">Runs from this server with timeouts and rate limits${isAdmin() ? '' : ' · internal addresses are blocked'}.</p>`;
      const out = $('.dt-out', pane), form = $('form', pane);
      const last = lsGet('dt-net-q', ''); const first = $('input', form); if (last && first && !first.value) first.value = last;
      form.onsubmit = (e) => { e.preventDefault(); const b = $('button', form);
        busy(b, async () => {
          const fd = formData(form); lsSet('dt-net-q', fd.name || fd.host || fd.url || '');
          out.innerHTML = '<div class="dt-spin"><i></i><i></i><i></i></div>';
          try { const j = await POST(`${API}/net/${k}`, fd); out.innerHTML = `<div class="dt-in">${t.r(j.data)}</div>`; } catch (x) { out.innerHTML = ''; }
        }); };
      first && first.focus();
    };
    $$('[data-t]', c).forEach((b) => b.onclick = () => show(b.dataset.t));
    show(cur);
  }

  // ======================================================================= request inspector
  async function inspector(c) {
    let bins = await GET(`${API}/bins`), sel = +lsGet('dt-bin', 0), lastId = 0, reqs = [], open = 0, timer = null;
    const stop = () => { if (timer) clearInterval(timer); timer = null; };
    const draw = () => {
      if (!bins.some((b) => b.id === sel)) sel = bins[0]?.id || 0;
      const b = bins.find((x) => x.id === sel);
      c.innerHTML = `<div class="toolbar"><button class="btn primary" data-new>${ic('plus')}New inspector URL</button>${bins.length > 1 ? `<select data-bin class="dt-binsel">${bins.map((x) => `<option value="${x.id}" ${x.id === sel ? 'selected' : ''}>${esc(x.name)} (${x.n})</option>`).join('')}</select>` : ''}<span class="sp"></span>
        ${b ? `<button class="btn" data-clear>${ic('trash')}Clear</button><button class="btn danger" data-del>Delete</button>` : ''}</div>
        ${b ? `<div class="card dt-binurl"><div class="dt-copyrow"><span>${esc(b.name)}</span><code data-c="${esc(hookUrl('/hook/' + b.token))}">${esc(hookUrl('/hook/' + b.token))}</code><span class="tag ${b.status < 400 ? 'ok' : 'warn'}">responds ${b.status}</span></div>
          <p class="muted dt-small">Send any method to this URL (or any sub-path). Requests appear below live; the last 100 are kept. <code class="dt-curl" data-c="curl -X POST ${esc(hookUrl('/hook/' + b.token))} -H 'Content-Type: application/json' -d '{&quot;hello&quot;:&quot;world&quot;}'">curl -X POST … -d '{"hello":"world"}'</code> <span class="dt-live"><i></i>listening</span></p></div>
          <div class="dt-insp"><div class="dt-reqs"></div><div class="dt-req card"></div></div>` : `<div class="card dt-hero"><div>${ic('webhook')}</div><h3>Catch and inspect webhooks</h3><p class="muted">Create a unique URL, point Stripe, GitHub, a form or your own code at it, and see every request's method, headers and body in real time.</p><button class="btn primary" data-new>${ic('plus')}Create inspector URL</button></div>`}`;
      $$('[data-new]', c).forEach((x) => x.onclick = () => modal({title: 'New inspector URL', okText: 'Create', body: `<label>Name<input name="name" value="Webhook test"></label>
        <label>Response status<select name="status">${[200, 201, 202, 204, 400, 401, 403, 404, 429, 500, 503].map((s) => `<option>${s}</option>`).join('')}</select></label>`,
      onOk: async (root) => { const j = await POST(`${API}/bins`, formData(root)); sel = j.data.id; lsSet('dt-bin', sel); bins = await GET(`${API}/bins`); lastId = 0; reqs = []; draw(); }}));
      if (!b) return;
      if ($('[data-bin]', c)) $('[data-bin]', c).onchange = (e) => { sel = +e.target.value; lsSet('dt-bin', sel); lastId = 0; reqs = []; open = 0; draw(); };
      $$('[data-c]', c).forEach((x) => x.onclick = () => copy(x.dataset.c));
      $('[data-clear]', c).onclick = async () => { await POST(`${API}/bins/${sel}/clear`); reqs = []; lastId = 0; open = 0; list(); };
      $('[data-del]', c).onclick = async () => { if (!(await confirmBox('Delete this inspector URL and its requests?', 'Delete'))) return; await POST(`${API}/bins/${sel}/delete`); bins = await GET(`${API}/bins`); reqs = []; lastId = 0; draw(); };
      list(); poll();
    };
    const list = () => {
      const box = $('.dt-reqs', c); if (!box) return;
      box.innerHTML = reqs.length ? reqs.map((r) => `<button class="dt-reqi ${r.id === open ? 'on' : ''} ${r.id > (window.__dtSeen || 0) ? 'new' : ''}" data-r="${r.id}"><span class="dt-m m-${esc(r.method)}">${esc(r.method)}</span>
        <span class="dt-rp">${esc(r.path.replace(/^\/hook\/[a-f0-9]{32}/, '') || '/')}${r.query ? '?' + esc(r.query) : ''}</span><small class="muted">${esc(ago(r.time))} · ${fmtBytes(r.size)}</small></button>`).join('')
        : `<div class="dt-wait">${ic('webhook')}<span>Waiting for the first request…</span></div>`;
      $$('[data-r]', box).forEach((x) => x.onclick = () => { open = +x.dataset.r; list(); detail(); });
      if (!open && reqs.length) { open = reqs[0].id; detail(); $$('[data-r]', box)[0]?.classList.add('on'); }
    };
    const detail = () => {
      const r = reqs.find((x) => x.id === open), box = $('.dt-req', c); if (!box) return;
      if (!r) { box.innerHTML = '<p class="muted">Select a request.</p>'; return; }
      let body = r.body || '', pretty = false;
      try { if (body && /json/.test(r.ctype || '') || /^\s*[{[]/.test(body)) { body = JSON.stringify(JSON.parse(body), null, 2); pretty = true; } } catch (e) { /* not JSON */ }
      if (!pretty && /x-www-form-urlencoded/.test(r.ctype || '')) body = body.split('&').map((kv) => kv.split('=').map((x) => { try { return decodeURIComponent(x.replace(/\+/g, ' ')); } catch (e) { return x; } }).join(' = ')).join('\n');
      box.innerHTML = `<div class="dt-reqh"><span class="dt-m m-${esc(r.method)}">${esc(r.method)}</span><code>${esc(r.path)}${r.query ? '?' + esc(r.query) : ''}</code></div>
        <div class="kv dt-kv"><span>Received</span><span>${esc(fmtTime(r.time))}</span><span>From</span><span>${esc(r.ip)}</span><span>Size</span><span>${fmtBytes(r.size)}${r.size > 65536 ? ' (first 64 KB stored)' : ''}</span>${r.ctype ? `<span>Content-Type</span><span>${esc(r.ctype)}</span>` : ''}</div>
        <div class="dt-sec">Headers</div><div class="kv dt-kv dt-hdrs">${r.headers.map(([k, v]) => `<span>${esc(k)}</span><span>${esc(v)}</span>`).join('')}</div>
        <div class="dt-sec">Body <button class="btn sm" data-cpb>Copy</button></div><pre class="log dt-body-pre">${esc(body) || '<span class="muted">(empty)</span>'}</pre>`;
      $('[data-cpb]', box).onclick = () => copy(r.body || '');
    };
    const poll = () => {
      stop();
      const tick = async () => {
        if (!$('.dt-reqs', c)) { stop(); return; }
        const d = await GET(`${API}/bins/${sel}/requests?since=${lastId}`).catch(() => null); if (!d) return;
        if (d.requests.length) {
          window.__dtSeen = lastId; reqs = d.requests.concat(reqs).slice(0, 100); lastId = reqs[0].id;
          const bi = bins.find((x) => x.id === sel); if (bi) bi.n = reqs.length;
          list();
        }
      };
      tick(); timer = setInterval(tick, 3000);
    };
    draw();
    return stop;
  }

  // ======================================================================= site tab: Developer
  EC.siteTab({key: 'devtools', label: 'Developer', render: async (c, site, refresh) => {
    const info = await GET(`${API}/site/${site.id}`);
    const subs = [['overview', 'Overview'], ['env', 'Environment'], ['cmd', 'Commands'], ['redis', 'Redis'], ['staging', 'Staging'], ['errors', 'Error log']];
    let cur = lsGet('dt-sub', 'overview'); if (!subs.some((s) => s[0] === cur)) cur = 'overview';
    c.innerHTML = `<div class="pills dt-subs">${subs.map(([k, l]) => `<button data-s="${k}">${l}</button>`).join('')}</div><div class="dt-subc"></div>`;
    const box = $('.dt-subc', c);
    let stopErr = null;
    const show = (k) => { cur = k; lsSet('dt-sub', k); if (stopErr) { stopErr(); stopErr = null; } $$('[data-s]', c).forEach((b) => b.classList.toggle('on', b.dataset.s === k)); box.classList.remove('dt-in'); void box.offsetWidth; box.classList.add('dt-in'); SUB[k](); };
    const again = async () => { Object.assign(info, await GET(`${API}/site/${site.id}`)); show(cur); };
    const SUB = {
      overview() {
        const r = info.recipe;
        box.innerHTML = `<div class="dt-vers">
            <div><small>PHP</small><b>${esc(info.php || '-')}</b></div><div><small>Node.js</small><b>${esc((info.node || '-').replace(/ \(managed\)/, ''))}</b></div>
            <div><small>Runs as</small><b>${esc(info.owner)}</b></div><div><small>Type</small><b>${esc(info.site.type)}${info.site.type === 'proxy' ? ' :' + info.site.proxy_port : ''}</b></div></div>
          <div class="kv dt-kv"><span>Code folder</span><span><code>${esc(info.workdir)}</code></span><span>.env</span><span><code>${esc(info.env_path)}</code></span>
          ${info.apps.length ? `<span>App slots</span><span>${info.apps.map((a) => `<span class="tag ${a.state === 'running' ? 'ok' : ''}">${esc(a.name)} :${a.port}</span>`).join(' ')}</span>` : ''}</div>
          ${r ? `<div class="card dt-depcard"><div><b>${ic('rocket')} ${esc(r.label)}</b> <span class="tag ${KIND_TAG[r.kind] || ''}">${esc(KIND_LABEL[r.kind] || r.kind)}</span>
              <div class="muted dt-small">${r.source === 'git' ? `${esc(r.repo)} @ ${esc(r.branch)}` : esc(r.folder)} · live ${esc(relFmt(r.current) || '-')}${r.last ? ` · last deploy <span class="tag ${ST_TAG[r.last.status] || ''}">${esc(r.last.status)}</span> ${esc(ago(r.last.started))}` : ''}</div></div>
              <div class="toolbar"><button class="btn primary sm" data-rd>${ic('rocket')}Redeploy</button><button class="btn sm" data-hist>${ic('clock')}History &amp; rollback</button>${r.kind === 'app' ? `<button class="btn sm" data-rs>${ic('refresh')}Restart app</button>` : ''}</div></div>`
            : `<div class="card dt-depcard"><div><b>${ic('rocket')} Not deployed from Git</b><div class="muted dt-small">Connect a repository: framework detection, builds, zero-downtime releases, webhook and rollback.</div></div>
              <div class="toolbar"><button class="btn primary sm" data-wiz>${ic('branch')}Deploy from Git</button></div></div>`}`;
        if ($('[data-wiz]', box)) $('[data-wiz]', box).onclick = () => deployWizard({site_id: site.id, done: () => { refresh(); }});
        if ($('[data-rd]', box)) $('[data-rd]', box).onclick = (e) => busy(e.currentTarget, async () => { const j = await POST(`${API}/deploy/${r.id}/redeploy`); toast(j.msg); if (j.data.task) watchTask(j.data.task, `Deploy ${site.domain}`, again); });
        if ($('[data-hist]', box)) $('[data-hist]', box).onclick = () => deployDetail(r.id, again);
        if ($('[data-rs]', box)) $('[data-rs]', box).onclick = (e) => busy(e.currentTarget, async () => { const j = await POST(`${API}/site/${site.id}/restart`); toast(j.msg); });
      },
      async env() {
        const d = await GET(`${API}/site/${site.id}/env`);
        const row = (i) => `<div class="dt-envrow" data-orig="${esc(i.key)}"><input data-ek value="${esc(i.key)}" spellcheck="false" autocomplete="off">
          <input data-ev ${i.secret ? `placeholder="${esc(i.masked)}" data-masked="1"` : `value="${esc(i.masked)}"`} spellcheck="false" autocomplete="off" ${i.secret ? 'type="password"' : ''}>
          <span class="dt-envb">${i.secret ? `<button type="button" class="link" data-rev title="Reveal" aria-label="Reveal">${ic('eye')}</button>` : ''}<button type="button" class="link red" data-env-del title="Remove" aria-label="Remove">${ic('trash')}</button></span></div>`;
        box.innerHTML = `<p class="muted dt-small" style="margin-top:0">${ic('key')} <code>${esc(d.path)}</code> ${d.exists ? '' : '<span class="tag warn">will be created</span>'} · secrets are masked; leave a masked field empty to keep its value. The file is written as the site user (mode 640).</p>
          <div class="dt-env dt-envedit">${d.items.map(row).join('')}</div>
          <div class="toolbar"><button type="button" class="btn sm" data-add>${ic('plus')}Add variable</button><button type="button" class="btn sm" data-bulk>${ic('file')}Paste .env</button><span class="sp"></span>
          ${info.recipe && info.recipe.kind === 'app' ? '<label class="chk dt-inl"><input type="checkbox" data-restart checked> Restart app</label>' : ''}<button class="btn primary" data-save>Save</button></div>`;
        const list = $('.dt-env', box);
        box.onclick = async (e) => {
          if (e.target.closest('[data-env-del]')) e.target.closest('.dt-envrow').remove();
          const rv = e.target.closest('[data-rev]');
          if (rv) { const rowEl = rv.closest('.dt-envrow'), inp = $('[data-ev]', rowEl); const j = await GET(`${API}/site/${site.id}/env/reveal?key=${encodeURIComponent(rowEl.dataset.orig)}`); inp.value = j.value; inp.type = 'text'; delete inp.dataset.masked; rv.remove(); }
        };
        $('[data-add]', box).onclick = () => { list.insertAdjacentHTML('beforeend', row({key: '', masked: '', secret: false})); $('.dt-envrow:last-child [data-ek]', list).focus(); };
        $('[data-bulk]', box).onclick = () => modal({title: 'Paste .env lines', okText: 'Add', body: '<textarea class="code" style="min-height:220px" placeholder="KEY=value"></textarea>', onOk: (root) => {
          $('textarea', root).value.split(/\r?\n/).forEach((l) => { const mm = l.match(/^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*=\s*(.*)$/); if (!mm) return;
            let v = mm[2].trim(); if (/^(["']).*\1$/.test(v)) v = v.slice(1, -1);
            const ex = $$('.dt-envrow', list).find((r) => $('[data-ek]', r).value === mm[1]);
            if (ex) { const iv = $('[data-ev]', ex); iv.value = v; iv.type = 'text'; delete iv.dataset.masked; } else list.insertAdjacentHTML('beforeend', row({key: mm[1], masked: v, secret: false})); }); }});
        $('[data-save]', box).onclick = (e) => busy(e.currentTarget, async () => {
          const items = $$('.dt-envrow', list).map((r) => { const k = $('[data-ek]', r).value.trim(), iv = $('[data-ev]', r);
            const keep = iv.dataset.masked && !iv.value && k === r.dataset.orig; return {key: k, value: keep ? null : iv.value}; }).filter((x) => x.key);
          const j = await POST(`${API}/site/${site.id}/env`, {items, restart: $('[data-restart]', box) ? $('[data-restart]', box).checked : true}); toast(j.msg); SUB.env();
        });
      },
      cmd() {
        const tools = info.tools;
        if (!tools.length) { box.innerHTML = empty('term', 'No composer.json, package.json, artisan, WordPress or manage.py found in the code folder'); return; }
        let tool = tools.includes(lsGet('dt-tool', '')) ? lsGet('dt-tool', '') : tools[0];
        const draw = () => {
          const cmds = info.commands[tool];
          box.innerHTML = `<div class="pills dt-toolp">${tools.map((t) => `<button data-tl="${t}" class="${t === tool ? 'on' : ''}">${esc(info.labels[t])}</button>`).join('')}</div>
            <div class="dt-cmdrow"><select data-cmd>${cmds.map((x) => `<option>${esc(x)}</option>`).join('')}</select><span data-argw></span><button class="btn primary" data-run>${ic('play')}Run</button></div>
            <p class="muted dt-small">Runs as <b>${esc(info.owner)}</b> in <code>${esc(info.workdir)}</code>${info.php ? ` with PHP ${esc(info.php)}` : ''}. Only the listed commands are allowed; output streams live.</p>
            <div class="dt-quick">${cmds.filter((x) => !x.includes('<')).slice(0, 8).map((x) => `<button class="btn sm" data-q="${esc(x)}">${esc(x)}</button>`).join('')}</div>`;
          const sel = $('[data-cmd]', box), argw = $('[data-argw]', box);
          const syncArg = () => { const v = sel.value; argw.innerHTML = !v.includes('<') ? '' : v.includes('<script>') && info.scripts.length
            ? `<select data-arg>${info.scripts.map((s) => `<option>${esc(s)}</option>`).join('')}</select>` : `<input data-arg placeholder="${esc(v.match(/<(\w+)>/)[1])}" spellcheck="false">`; };
          sel.onchange = syncArg; syncArg();
          const run = (cmd, arg) => busy($('[data-run]', box), async () => { const j = await POST(`${API}/site/${site.id}/run`, {tool, cmd, arg}); watchTask(j.data.task, `${info.labels[tool]} ${cmd.replace(/<\w+>/, arg || '')}`); });
          $('[data-run]', box).onclick = () => run(sel.value, $('[data-arg]', box)?.value || '');
          $$('[data-q]', box).forEach((b) => b.onclick = () => run(b.dataset.q, ''));
          $$('[data-tl]', box).forEach((b) => b.onclick = () => { tool = b.dataset.tl; lsSet('dt-tool', tool); draw(); });
        };
        draw();
      },
      redis() {
        const r = info.redis;
        box.innerHTML = `${r.installed ? '' : `<div class="hero-note">${ic('info')}<div>Redis is not installed on this server${isAdmin() ? ' - install it from the App Store.' : ' - ask the administrator.'}</div></div>`}
          <div class="dt-redis">${[['', 'Off', 'No Redis for this website'],
            ['dedicated', 'Dedicated instance', 'Own redis-server running as the site user on a private unix socket, with a memory cap. Fully isolated.'],
            ...(r.shared_allowed ? [['shared', 'Shared server Redis', 'A separate database index on the server instance (127.0.0.1:6379). Not isolated from other admin sites.']] : [])]
            .map(([v, l, d]) => `<label class="dt-opt ${r.mode === v ? 'on' : ''}"><input type="radio" name="rmode" value="${v}" ${r.mode === v ? 'checked' : ''}><div><b>${l}</b><small class="muted">${d}</small></div></label>`).join('')}</div>
          <div class="row2 dt-rmem" ${r.mode === 'dedicated' ? '' : 'hidden'}><label>Memory limit (MB)<input type="number" name="maxmemory" value="64" min="16" max="1024"></label><span></span></div>
          ${r.mode ? `<div class="kv dt-kv"><span>Status</span><span>${r.mode === 'dedicated' ? `<span class="tag ${r.status === 'active' ? 'ok' : 'bad'}">${esc(r.status)}</span>` : `<span class="tag ok">database ${r.db}</span>`}</span>
            ${r.socket ? `<span>Socket</span><span><code>${esc(r.socket)}</code></span>` : ''}<span>.env</span><span>REDIS_URL, REDIS_HOST, REDIS_PORT${r.mode === 'dedicated' ? ', REDIS_SCHEME, REDIS_PATH' : ', REDIS_DB, REDIS_PASSWORD'}</span></div>` : ''}
          <div class="toolbar" style="margin-top:14px"><button class="btn primary" data-apply ${r.installed ? '' : 'disabled'}>Apply</button></div>`;
        $$('[name=rmode]', box).forEach((i) => i.onchange = () => { $$('.dt-opt', box).forEach((o) => o.classList.toggle('on', $('input', o).checked)); $('.dt-rmem', box).hidden = i.value !== 'dedicated'; });
        $('[data-apply]', box).onclick = (e) => busy(e.currentTarget, async () => {
          const mode = $('[name=rmode]:checked', box)?.value || '';
          const j = await POST(`${API}/site/${site.id}/redis`, {mode, maxmemory: $('[name=maxmemory]', box).value}); toast(j.msg); info.redis = j.data; SUB.redis();
        });
      },
      staging() {
        const s = info.staging;
        if (info.is_staging) { box.innerHTML = `<div class="hero-note">${ic('info')}<div>This website is a staging copy. Manage it from the live website's Developer tab.</div></div>`; return; }
        if (!['php', 'static'].includes(info.site.type)) { box.innerHTML = `<div class="hero-note">${ic('info')}<div>Staging copies are available for PHP and static websites. For app processes, deploy a second branch to a staging domain with <b>Deploy from Git</b>.</div></div>`; return; }
        box.innerHTML = s.id ? `<div class="card dt-stg"><div class="dt-stgflow"><div><small class="muted">Staging</small><b><a href="http://${esc(s.domain)}" target="_blank" rel="noopener">${esc(s.domain)}</a></b>${s.db ? `<small class="muted">db ${esc(s.db)}</small>` : ''}</div>
            <span class="dt-flow">${ic('right')}</span><div><small class="muted">Live</small><b>${esc(site.domain)}</b>${s.live_db ? `<small class="muted">db ${esc(s.live_db)}</small>` : ''}</div></div>
            <label class="chk"><input type="checkbox" data-pf checked> Push files (wp-config.php and .env on live are kept)</label>
            <label class="chk"><input type="checkbox" data-pd ${s.db ? '' : 'disabled'}> Push database${s.db ? ' (replaces the live database; URLs are rewritten for WordPress)' : ' - no staging database'}</label>
            <div class="toolbar"><button class="btn primary" data-push>${ic('upload')}Push staging to live</button><span class="sp"></span><button class="btn danger" data-sdel>${ic('trash')}Delete staging</button></div>
            <p class="muted dt-small">A backup of the live files${s.live_db ? ' and database' : ''} is taken first (Backups). Release-based sites get a new release, so you can roll back.</p></div>`
          : `<div class="card dt-hero"><div>${ic('archive')}</div><h3>Try changes on a copy first</h3><p class="muted">Creates <b>${esc(s.name)}</b> with a copy of the files${isAdmin() || true ? ' and database' : ''}. WordPress URLs are search-replaced, search engines are told not to index it. Point a DNS record for it at this server.</p>
            <label class="chk dt-inl"><input type="checkbox" data-cdb checked> Copy the database too</label><div><button class="btn primary" data-mk>${ic('plus')}Create staging copy</button></div></div>`;
        if ($('[data-mk]', box)) $('[data-mk]', box).onclick = (e) => busy(e.currentTarget, async () => { const j = await POST(`${API}/site/${site.id}/staging/create`, {copy_db: $('[data-cdb]', box).checked}); watchTask(j.data.task, `Staging for ${site.domain}`, again); });
        if ($('[data-push]', box)) {
          $('[data-push]', box).onclick = async () => {
            const files = $('[data-pf]', box).checked, db = $('[data-pd]', box).checked;
            if (!files && !db) { toast('Choose files and/or database', true); return; }
            if (!(await confirmBox(`Overwrite <b>${esc(site.domain)}</b> with the staging ${[files && 'files', db && 'database'].filter(Boolean).join(' and ')}? A backup is taken first.`, 'Push to live'))) return;
            const j = await POST(`${API}/site/${site.id}/staging/push`, {files, db}); watchTask(j.data.task, `Push staging to ${site.domain}`, again);
          };
          $('[data-sdel]', box).onclick = async () => { if (!(await confirmBox(`Delete <b>${esc(s.domain)}</b>, its files${s.db ? ' and database ' + esc(s.db) : ''}? This cannot be undone.`, 'Delete'))) return;
            const j = await POST(`${API}/site/${site.id}/staging/delete`, {drop_db: true}); toast(j.msg); again(); refresh(); };
        }
      },
      async errors() {
        let src = 'nginx', timer = null, follow = false;
        const load = async () => {
          const d = await GET(`${API}/site/${site.id}/errors?src=${src}&lines=300`).catch(() => null); if (!d) return;
          if (!$('.dt-errs', box)) {
            box.innerHTML = `<div class="toolbar"><div class="pills dt-errs">${d.sources.map((x) => `<button data-src="${x}">${{nginx: 'Nginx / PHP', app: 'App process', laravel: 'Laravel', wordpress: 'WordPress debug.log'}[x] || x}</button>`).join('')}</div><span class="sp"></span>
              <label class="chk dt-inl"><input type="checkbox" data-follow> Follow</label><button class="btn sm" data-ref>${ic('refresh')}Refresh</button></div><p class="muted dt-small dt-path"></p><pre class="log dt-errlog"></pre>`;
            $$('[data-src]', box).forEach((b) => b.onclick = () => { src = b.dataset.src; load(); });
            $('[data-ref]', box).onclick = load;
            $('[data-follow]', box).onchange = (e) => { follow = e.target.checked; clearInterval(timer); if (follow) timer = setInterval(load, 3000); };
          }
          $$('[data-src]', box).forEach((b) => b.classList.toggle('on', b.dataset.src === src));
          $('.dt-path', box).textContent = d.path || '';
          const pre = $('.dt-errlog', box);
          pre.innerHTML = d.log ? esc(d.log).replace(/^(.*(?:error|fatal|exception|critical|emerg).*)$/gim, '<span class="dt-lerr">$1</span>').replace(/^(.*(?:warn|deprecated|notice).*)$/gim, '<span class="dt-lwarn">$1</span>') : '<span class="muted">(empty - no errors logged)</span>';
          pre.scrollTop = pre.scrollHeight;
        };
        stopErr = () => clearInterval(timer);
        await load();
      },
    };
    $$('[data-s]', c).forEach((b) => b.onclick = () => show(b.dataset.s));
    show(cur);
  }});

  // ======================================================================= client-side utilities
  const enc = new TextEncoder(), dec = new TextDecoder();
  const hex = (b) => [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  const b64 = (b) => { let s = ''; b.forEach((x) => { s += String.fromCharCode(x); }); return btoa(s); };
  const unb64 = (s) => { s = s.replace(/-/g, '+').replace(/_/g, '/').replace(/\s+/g, ''); while (s.length % 4) s += '='; const bin = atob(s); return Uint8Array.from(bin, (ch) => ch.charCodeAt(0)); };
  const cat = (...a) => { const out = new Uint8Array(a.reduce((n, x) => n + x.length, 0)); let o = 0; a.forEach((x) => { out.set(x, o); o += x.length; }); return out; };

  function md5(bytes) {
    const S = [7, 12, 17, 22, 5, 9, 14, 20, 4, 11, 16, 23, 6, 10, 15, 21];
    const K = new Int32Array(64); for (let i = 0; i < 64; i++) K[i] = Math.floor(Math.abs(Math.sin(i + 1)) * 4294967296) | 0;
    const len = bytes.length, nb = ((len + 8) >> 6) + 1, w = new Int32Array(nb * 16);
    for (let i = 0; i < len; i++) w[i >> 2] |= bytes[i] << ((i % 4) * 8);
    w[len >> 2] |= 0x80 << ((len % 4) * 8);
    w[nb * 16 - 2] = (len * 8) | 0; w[nb * 16 - 1] = Math.floor(len / 536870912);
    let a0 = 0x67452301, b0 = 0xefcdab89 | 0, c0 = 0x98badcfe | 0, d0 = 0x10325476;
    for (let o = 0; o < w.length; o += 16) {
      let A = a0, B = b0, C = c0, D = d0;
      for (let i = 0; i < 64; i++) {
        let F, g;
        if (i < 16) { F = (B & C) | (~B & D); g = i; } else if (i < 32) { F = (D & B) | (~D & C); g = (5 * i + 1) % 16; } else if (i < 48) { F = B ^ C ^ D; g = (3 * i + 5) % 16; } else { F = C ^ (B | ~D); g = (7 * i) % 16; }
        const s = S[(i >> 4) * 4 + (i % 4)];
        F = (F + A + K[i] + w[o + g]) | 0; A = D; D = C; C = B; B = (B + ((F << s) | (F >>> (32 - s)))) | 0;
      }
      a0 = (a0 + A) | 0; b0 = (b0 + B) | 0; c0 = (c0 + C) | 0; d0 = (d0 + D) | 0;
    }
    const out = new Uint8Array(16); [a0, b0, c0, d0].forEach((v, i) => { for (let j = 0; j < 4; j++) out[i * 4 + j] = (v >>> (j * 8)) & 255; });
    return out;
  }
  const be = (words) => { const out = new Uint8Array(words.length * 4); words.forEach((v, i) => { for (let j = 0; j < 4; j++) out[i * 4 + j] = (v >>> (24 - j * 8)) & 255; }); return out; };
  function pad64(bytes) {
    const len = bytes.length, nb = ((len + 8) >> 6) + 1, w = new Int32Array(nb * 16);
    for (let i = 0; i < len; i++) w[i >> 2] |= bytes[i] << (24 - (i % 4) * 8);
    w[len >> 2] |= 0x80 << (24 - (len % 4) * 8);
    w[nb * 16 - 1] = (len * 8) | 0; w[nb * 16 - 2] = Math.floor(len / 536870912);
    return w;
  }
  function sha1(bytes) {
    const w = pad64(bytes), W = new Int32Array(80);
    let h0 = 0x67452301, h1 = 0xefcdab89 | 0, h2 = 0x98badcfe | 0, h3 = 0x10325476, h4 = 0xc3d2e1f0 | 0;
    for (let o = 0; o < w.length; o += 16) {
      for (let t = 0; t < 16; t++) W[t] = w[o + t];
      for (let t = 16; t < 80; t++) { const x = W[t - 3] ^ W[t - 8] ^ W[t - 14] ^ W[t - 16]; W[t] = (x << 1) | (x >>> 31); }
      let a = h0, b = h1, c = h2, d = h3, e = h4;
      for (let t = 0; t < 80; t++) {
        let f, k;
        if (t < 20) { f = (b & c) | (~b & d); k = 0x5a827999; } else if (t < 40) { f = b ^ c ^ d; k = 0x6ed9eba1; } else if (t < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8f1bbcdc | 0; } else { f = b ^ c ^ d; k = 0xca62c1d6 | 0; }
        const tmp = (((a << 5) | (a >>> 27)) + f + e + k + W[t]) | 0; e = d; d = c; c = (b << 30) | (b >>> 2); b = a; a = tmp;
      }
      h0 = (h0 + a) | 0; h1 = (h1 + b) | 0; h2 = (h2 + c) | 0; h3 = (h3 + d) | 0; h4 = (h4 + e) | 0;
    }
    return be([h0, h1, h2, h3, h4]);
  }
  const K256 = [0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2].map((x) => x | 0);
  function sha256(bytes) {
    const w = pad64(bytes), W = new Int32Array(64);
    const H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19].map((x) => x | 0);
    const ror = (x, n) => (x >>> n) | (x << (32 - n));
    for (let o = 0; o < w.length; o += 16) {
      for (let t = 0; t < 16; t++) W[t] = w[o + t];
      for (let t = 16; t < 64; t++) {
        const s0 = ror(W[t - 15], 7) ^ ror(W[t - 15], 18) ^ (W[t - 15] >>> 3), s1 = ror(W[t - 2], 17) ^ ror(W[t - 2], 19) ^ (W[t - 2] >>> 10);
        W[t] = (W[t - 16] + s0 + W[t - 7] + s1) | 0;
      }
      let [a, b, c, d, e, f, g, h] = H;
      for (let t = 0; t < 64; t++) {
        const t1 = (h + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K256[t] + W[t]) | 0;
        const t2 = ((ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      [a, b, c, d, e, f, g, h].forEach((v, i) => { H[i] = (H[i] + v) | 0; });
    }
    return be(H);
  }
  function apr1(pw, salt) {
    const P = enc.encode(pw), Sa = enc.encode(salt), M = enc.encode('$apr1$');
    let fin = md5(cat(P, Sa, P));
    const parts = [P, M, Sa];
    for (let pl = P.length; pl > 0; pl -= 16) parts.push(fin.slice(0, Math.min(16, pl)));
    for (let i = P.length; i; i >>= 1) parts.push((i & 1) ? new Uint8Array([0]) : P.slice(0, 1));
    fin = md5(cat(...parts));
    for (let i = 0; i < 1000; i++) {
      const c = [(i & 1) ? P : fin]; if (i % 3) c.push(Sa); if (i % 7) c.push(P); c.push((i & 1) ? fin : P);
      fin = md5(cat(...c));
    }
    const it = './0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz';
    const to64 = (v, n) => { let s = ''; while (n--) { s += it[v & 0x3f]; v >>= 6; } return s; };
    const f = fin;
    return '$apr1$' + salt + '$' + to64((f[0] << 16) | (f[6] << 8) | f[12], 4) + to64((f[1] << 16) | (f[7] << 8) | f[13], 4) + to64((f[2] << 16) | (f[8] << 8) | f[14], 4)
      + to64((f[3] << 16) | (f[9] << 8) | f[15], 4) + to64((f[4] << 16) | (f[10] << 8) | f[5], 4) + to64(f[11], 2);
  }
  const rand = (n) => crypto.getRandomValues(new Uint8Array(n));
  const randInt = (max) => { const lim = Math.floor(4294967296 / max) * max; for (;;) { const x = crypto.getRandomValues(new Uint32Array(1))[0]; if (x < lim) return x % max; } };

  // ----- minimal YAML (block maps / sequences, flow collections, quoted and block scalars, comments)
  function yamlParse(src) {
    const lines = src.replace(/\r\n?/g, '\n').split('\n').map((raw, i) => {
      const ind = raw.match(/^ */)[0].length;
      const blank = /^\s*(#.*)?$/.test(raw) || /^(---|\.\.\.)(\s.*)?$/.test(raw);
      if (!blank && raw[ind] === '\t') throw new Error(`Line ${i + 1}: tabs are not allowed for indentation`);
      return {ind, text: raw.slice(ind), raw, n: i + 1, blank};
    });
    let p = 0;
    const fail = (L, msg) => new Error(`Line ${L.n}: ${msg}`);
    const skip = () => { while (p < lines.length && lines[p].blank) p++; };
    const isSeq = (t) => t === '-' || t.startsWith('- ');
    function strip(s) {
      let q = null;
      for (let i = 0; i < s.length; i++) {
        const ch = s[i];
        if (q) { if (ch === q) { if (q === "'" && s[i + 1] === "'") { i++; continue; } q = null; } else if (ch === '\\' && q === '"') i++; continue; }
        if ((ch === '"' || ch === "'") && (i === 0 || /[\s[{,:]/.test(s[i - 1]))) q = ch;
        else if (ch === '#' && (i === 0 || /\s/.test(s[i - 1]))) return s.slice(0, i).trimEnd();
      }
      return s.trimEnd();
    }
    function scalar(s) {
      s = s.trim();
      if (s === '' || s === '~' || /^(null|Null|NULL)$/.test(s)) return null;
      if (/^(true|True|TRUE)$/.test(s)) return true;
      if (/^(false|False|FALSE)$/.test(s)) return false;
      if (/^[-+]?(0|[1-9][0-9]*)$/.test(s)) return parseInt(s, 10);
      if (/^0x[0-9a-fA-F]+$/.test(s)) return parseInt(s, 16);
      if (/^0o[0-7]+$/.test(s)) return parseInt(s.slice(2), 8);
      if (/^[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?$/.test(s)) return parseFloat(s);
      if (/^[-+]?\.(inf|Inf|INF)$/.test(s)) return s[0] === '-' ? -Infinity : Infinity;
      if (/^\.(nan|NaN|NAN)$/.test(s)) return NaN;
      if (s[0] === '"') { try { return JSON.parse(s.replace(/\\'/g, "'").replace(/\t/g, '\\t')); } catch (e) { throw new Error('Bad double-quoted string: ' + s); } }
      if (s[0] === "'") { if (s[s.length - 1] !== "'") throw new Error('Unterminated string: ' + s); return s.slice(1, -1).replace(/''/g, "'"); }
      if (s[0] === '[' || s[0] === '{') return flow(s);
      if (/^[&!*]/.test(s)) return scalar(s.replace(/^[&!]\S*\s*/, ''));
      return s;
    }
    function flow(s) {
      let i = 0;
      const ws = () => { while (i < s.length && /\s/.test(s[i])) i++; };
      const quoted = () => { const q = s[i]; let j = i + 1; for (; j < s.length; j++) { if (q === '"' && s[j] === '\\') { j++; continue; } if (s[j] === q) { if (q === "'" && s[j + 1] === "'") { j++; continue; } break; } } const t = s.slice(i, j + 1); i = j + 1; return scalar(t); };
      function val(stops) {
        ws();
        if (s[i] === '[') { i++; const a = []; ws(); if (s[i] === ']') { i++; return a; }
          for (;;) { a.push(val(',]')); ws(); if (s[i] === ',') { i++; ws(); if (s[i] === ']') { i++; return a; } continue; } if (s[i] === ']') { i++; return a; } throw new Error('Bad flow sequence: ' + s); } }
        if (s[i] === '{') { i++; const o = {}; ws(); if (s[i] === '}') { i++; return o; }
          for (;;) { ws(); const k = (s[i] === '"' || s[i] === "'") ? String(quoted()) : (() => { let j = i; while (j < s.length && !/[:,}]/.test(s[j])) j++; const t = s.slice(i, j).trim(); i = j; return t; })();
            ws(); let v = null; if (s[i] === ':') { i++; v = val(',}'); } o[k] = v; ws();
            if (s[i] === ',') { i++; ws(); if (s[i] === '}') { i++; return o; } continue; } if (s[i] === '}') { i++; return o; } throw new Error('Bad flow mapping: ' + s); } }
        if (s[i] === '"' || s[i] === "'") return quoted();
        let j = i; while (j < s.length && !stops.includes(s[j])) j++; const t = s.slice(i, j); i = j; return scalar(t);
      }
      const v = val(''); ws(); if (i < s.length) throw new Error('Unexpected text in ' + s); return v;
    }
    function splitKV(t) {
      let q = null;
      if (t[0] === '[' || t[0] === '{') return null;
      for (let i = 0; i < t.length; i++) {
        const ch = t[i];
        if (q) { if (ch === q) q = null; else if (ch === '\\' && q === '"') i++; continue; }
        if ((ch === '"' || ch === "'") && i === 0) { q = ch; continue; }
        if (ch === ':' && (i === t.length - 1 || t[i + 1] === ' ')) return [t.slice(0, i).trim(), t.slice(i + 1).trim()];
      }
      return null;
    }
    const keyOf = (k) => (k[0] === '"' || k[0] === "'") ? String(scalar(k)) : k;
    function block(h, parent) {
      const fold = h[0] === '>', chomp = h.includes('-') ? 'strip' : h.includes('+') ? 'keep' : 'clip';
      const out = []; let bi = -1;
      while (p < lines.length) {
        const raw = lines[p].raw;
        if (/^\s*$/.test(raw)) { out.push(''); p++; continue; }
        const ri = raw.match(/^ */)[0].length;
        if (ri <= parent || (bi >= 0 && ri < bi)) break;
        if (bi < 0) bi = ri;
        out.push(raw.slice(bi)); p++;
      }
      let trail = 0; while (out.length && out[out.length - 1] === '') { out.pop(); trail++; }
      const s = fold ? out.reduce((acc, l, i) => i === 0 ? l : acc + ((l === '' || out[i - 1] === '' || /^\s/.test(l)) ? '\n' : ' ') + l, '') : out.join('\n');
      return chomp === 'strip' ? s : chomp === 'keep' ? s + '\n'.repeat(trail + 1) : s + '\n';
    }
    function node() {
      skip(); if (p >= lines.length) return null;
      const L = lines[p];
      if (isSeq(L.text)) return seq(L.ind);
      if (splitKV(strip(L.text))) return map(L.ind);
      p++; return scalar(strip(L.text));
    }
    function seq(ind) {
      const arr = [];
      for (;;) {
        skip(); if (p >= lines.length) break; const L = lines[p];
        if (L.ind < ind || !isSeq(L.text)) break; if (L.ind > ind) throw fail(L, 'bad indentation');
        const rest = L.text === '-' ? '' : L.text.slice(2), rt = strip(rest).trim();
        if (!rt) { p++; skip(); arr.push(p < lines.length && lines[p].ind > ind ? node() : null); continue; }
        if (/^[|>][-+0-9]*$/.test(rt)) { p++; arr.push(block(rt, ind)); continue; }
        const extra = rest.match(/^ */)[0].length;
        lines[p] = {ind: ind + 2 + extra, text: rest.slice(extra), raw: L.raw, n: L.n};
        arr.push(node());
      }
      return arr;
    }
    function map(ind) {
      const obj = {};
      for (;;) {
        skip(); if (p >= lines.length) break; const L = lines[p];
        if (L.ind < ind) break; if (L.ind > ind) throw fail(L, 'bad indentation');
        if (isSeq(L.text)) break;
        const kv = splitKV(strip(L.text)); if (!kv) throw fail(L, 'expected "key: value"');
        const k = keyOf(kv[0]), v = kv[1]; p++;
        if (k === '<<') { const base = v ? scalar(v) : node(); if (base && typeof base === 'object') Object.assign(obj, base); continue; }
        if (v === '' || /^[&!]\S*$/.test(v)) { skip(); obj[k] = p < lines.length && (lines[p].ind > ind || (lines[p].ind === ind && isSeq(lines[p].text))) ? node() : null; }
        else if (/^[|>][-+0-9]*$/.test(v)) obj[k] = block(v, ind);
        else obj[k] = scalar(v);
      }
      return obj;
    }
    const v = node(); skip();
    if (p < lines.length) throw fail(lines[p], 'unexpected content (multiple documents are not supported)');
    return v;
  }
  function yamlDump(v, ind = 0) {
    const pad = ' '.repeat(ind);
    const sc = (x) => {
      if (x === null || x === undefined) return 'null';
      if (typeof x === 'number') return Number.isNaN(x) ? '.nan' : !Number.isFinite(x) ? (x < 0 ? '-.inf' : '.inf') : String(x);
      if (typeof x === 'boolean') return String(x);
      const s = String(x);
      if (s === '' || /^[\s]|[\s]$|\n|: | #|^[-?:,[\]{}#&*!|>'"%@`]|^(true|false|null|yes|no|on|off|~)$/i.test(s) || /^[-+]?(\d|\.\d)/.test(s)) return JSON.stringify(s);
      return s;
    };
    const key = (k) => /^[A-Za-z_][\w.-]*$/.test(k) ? k : JSON.stringify(k);
    const empty = (x) => Array.isArray(x) ? !x.length : !Object.keys(x).length;
    if (Array.isArray(v)) return v.length ? v.map((x) => (x && typeof x === 'object' && !empty(x)) ? pad + '- ' + yamlDump(x, ind + 2).trimStart() : pad + '- ' + (x && typeof x === 'object' ? (Array.isArray(x) ? '[]' : '{}') : sc(x))).join('\n') : pad + '[]';
    if (v && typeof v === 'object') return Object.keys(v).length ? Object.keys(v).map((k) => { const x = v[k];
      return (x && typeof x === 'object' && !empty(x)) ? `${pad}${key(k)}:\n${yamlDump(x, ind + 2)}` : `${pad}${key(k)}: ${x && typeof x === 'object' ? (Array.isArray(x) ? '[]' : '{}') : sc(x)}`; }).join('\n') : pad + '{}';
    return pad + sc(v);
  }

  // ----- cron
  const MON = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], DOW = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];
  const MONN = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'], DOWN = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const MACRO = {'@yearly': '0 0 1 1 *', '@annually': '0 0 1 1 *', '@monthly': '0 0 1 * *', '@weekly': '0 0 * * 0', '@daily': '0 0 * * *', '@midnight': '0 0 * * *', '@hourly': '0 * * * *'};
  function cronField(f, lo, hi, names) {
    const set = new Set();
    f.toLowerCase().split(',').forEach((part) => {
      const m = part.match(/^(\*|[a-z0-9]+(?:-[a-z0-9]+)?)(?:\/(\d+))?$/); if (!m) throw new Error(`Invalid field "${f}"`);
      const num = (x) => { const i = names ? names.indexOf(x) : -1; const n = i >= 0 ? i + (lo === 1 ? 1 : 0) : parseInt(x, 10); if (Number.isNaN(n) || !/^\d+$|^[a-z]{3}$/.test(x)) throw new Error(`Invalid value "${x}"`); return n; };
      let a = lo, b = hi;
      if (m[1] !== '*') { const r = m[1].split('-'); a = num(r[0]); b = r[1] !== undefined ? num(r[1]) : (m[2] ? hi : a); }
      const step = m[2] ? parseInt(m[2], 10) : 1;
      if (a < lo || b > hi || a > b || step < 1) throw new Error(`Out of range in "${f}" (${lo}-${hi})`);
      for (let i = a; i <= b; i += step) set.add(i === 7 && hi === 7 ? 0 : i);
    });
    return set;
  }
  function cronParse(expr) {
    const e = MACRO[expr.trim().toLowerCase()] || expr.trim();
    if (e.toLowerCase() === '@reboot') return {reboot: true};
    const f = e.split(/\s+/); if (f.length !== 5) throw new Error('A cron expression has 5 fields: minute hour day-of-month month day-of-week');
    return {f, min: cronField(f[0], 0, 59), hour: cronField(f[1], 0, 23), dom: cronField(f[2], 1, 31), mon: cronField(f[3], 1, 12, MON), dow: cronField(f[4], 0, 7, DOW), domStar: f[2] === '*', dowStar: f[4] === '*'};
  }
  function cronDescribe(c) {
    if (c.reboot) return 'Once, when the server boots.';
    const [fm, fh, , fmo] = c.f;
    const list = (s, fn) => {   // collapse consecutive values: "Monday to Friday", "9 to 17"
      const v = [...s].sort((a, b) => a - b), out = [];
      for (let i = 0; i < v.length; i++) { let j = i; while (j + 1 < v.length && v[j + 1] === v[j] + 1) j++;
        out.push(j - i >= 2 ? `${fn(v[i])} to ${fn(v[j])}` : v.slice(i, j + 1).map(fn).join(', ')); i = j; }
      return out.join(', ');
    };
    let t;
    const two = (n) => String(n).padStart(2, '0');
    const hours = () => { if (fh === '*') return ''; if (/^\*\/\d+$/.test(fh)) return `, every ${fh.slice(2)} hours`;
      const v = [...c.hour].sort((a, b) => a - b);
      return v.length > 1 && v[v.length - 1] - v[0] === v.length - 1 ? `, between ${two(v[0])}:00 and ${two(v[v.length - 1])}:59` : `, during hour ${list(c.hour, two)}`; };
    if (fm === '*' && fh === '*') t = 'Every minute';
    else if (/^\*\/\d+$/.test(fm)) t = `Every ${fm.slice(2)} minutes${hours()}`;
    else if (fm === '*') t = `Every minute${hours()}`;
    else if (c.min.size === 1 && c.hour.size === 1) t = `At ${two([...c.hour][0])}:${two([...c.min][0])}`;
    else if (c.min.size === 1 && fh === '*') t = `At minute ${[...c.min][0]} of every hour`;
    else if (c.min.size === 1 && /^\*\/\d+$/.test(fh)) t = `At minute ${[...c.min][0]}, every ${fh.slice(2)} hours`;
    else if (c.min.size === 1 && c.hour.size <= 6) t = `At ${list(c.hour, (h) => two(h) + ':' + two([...c.min][0]))}`;
    else t = `At minute ${fm === '*' ? 'every' : list(c.min, String)} past hour ${fh === '*' ? 'every' : list(c.hour, String)}`;
    const parts = [t];
    if (!c.domStar) parts.push(`on day ${list(c.dom, String)} of the month`);
    if (!c.dowStar) parts.push(`${c.domStar ? 'on' : 'or on'} ${list(c.dow, (d) => DOWN[d])}`);
    if (fmo !== '*') parts.push(`in ${list(c.mon, (m) => MONN[m - 1])}`);
    return parts.join(' ') + '.';
  }
  function cronNext(c, n = 6) {
    if (c.reboot) return [];
    const out = [], d = new Date(); d.setSeconds(0, 0); d.setMinutes(d.getMinutes() + 1);
    for (let i = 0; i < 527040 && out.length < n; i++) {
      const dm = c.dom.has(d.getDate()), dw = c.dow.has(d.getDay());
      const day = c.domStar && c.dowStar ? true : c.domStar ? dw : c.dowStar ? dm : (dm || dw);
      if (c.min.has(d.getMinutes()) && c.hour.has(d.getHours()) && c.mon.has(d.getMonth() + 1) && day) out.push(new Date(d));
      d.setMinutes(d.getMinutes() + 1);
    }
    return out;
  }

  // ----- line diff (LCS)
  function diffLines(a, b) {
    const A = a.split('\n'), B = b.split('\n');
    if (A.length * B.length > 4e6) throw new Error('Texts are too large to compare here (max about 2000 x 2000 lines)');
    const n = A.length, m = B.length, T = new Uint32Array((n + 1) * (m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) T[i * (m + 1) + j] = A[i] === B[j] ? T[(i + 1) * (m + 1) + j + 1] + 1 : Math.max(T[(i + 1) * (m + 1) + j], T[i * (m + 1) + j + 1]);
    const out = []; let i = 0, j = 0;
    while (i < n && j < m) { if (A[i] === B[j]) { out.push([' ', A[i]]); i++; j++; } else if (T[(i + 1) * (m + 1) + j] >= T[i * (m + 1) + j + 1]) out.push(['-', A[i++]]); else out.push(['+', B[j++]]); }
    while (i < n) out.push(['-', A[i++]]); while (j < m) out.push(['+', B[j++]]);
    return out;
  }

  // ----- color
  function parseColor(s) {
    s = s.trim().toLowerCase(); let m;
    if ((m = s.match(/^#?([0-9a-f]{3,8})$/))) { let h = m[1]; if (h.length === 3 || h.length === 4) h = [...h].map((x) => x + x).join(''); if (h.length !== 6 && h.length !== 8) return null;
      return {r: parseInt(h.slice(0, 2), 16), g: parseInt(h.slice(2, 4), 16), b: parseInt(h.slice(4, 6), 16), a: h.length === 8 ? +(parseInt(h.slice(6, 8), 16) / 255).toFixed(3) : 1}; }
    if ((m = s.match(/^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)(?:[\s,/]+([\d.]+%?))?\s*\)$/))) return {r: +m[1], g: +m[2], b: +m[3], a: m[4] ? (m[4].endsWith('%') ? parseFloat(m[4]) / 100 : +m[4]) : 1};
    if ((m = s.match(/^hsla?\(\s*([\d.]+)(?:deg)?[\s,]+([\d.]+)%[\s,]+([\d.]+)%(?:[\s,/]+([\d.]+%?))?\s*\)$/))) {
      const h = +m[1] / 360, sa = +m[2] / 100, l = +m[3] / 100;
      const f = (n) => { const k = (n + h * 12) % 12, a = sa * Math.min(l, 1 - l); return Math.round(255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)))); };
      return {r: f(0), g: f(8), b: f(4), a: m[4] ? (m[4].endsWith('%') ? parseFloat(m[4]) / 100 : +m[4]) : 1};
    }
    return null;
  }
  function toHsl({r, g, b}) {
    r /= 255; g /= 255; b /= 255; const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2; let h = 0, s = 0;
    if (mx !== mn) { const d = mx - mn; s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn); h = mx === r ? (g - b) / d + (g < b ? 6 : 0) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4; h *= 60; }
    return [Math.round(h), Math.round(s * 100), Math.round(l * 100)];
  }

  const UTIL = [
    {k: 'json', l: 'JSON formatter', i: 'code', h: `<textarea class="code dt-ta" data-in placeholder='{"paste": "JSON here"}' spellcheck="false"></textarea>
      <div class="toolbar"><button class="btn primary" data-a="fmt">Format</button><button class="btn" data-a="min">Minify</button><button class="btn" data-a="sort">Sort keys</button><button class="btn" data-a="cp">Copy</button><span data-msg></span></div>`,
      bind(b) { const ta = $('[data-in]', b), msg = $('[data-msg]', b);
        const sortK = (v) => Array.isArray(v) ? v.map(sortK) : v && typeof v === 'object' ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, sortK(v[k])])) : v;
        const run = (a) => { if (a === 'cp') { copy(ta.value); return; } try { let v = JSON.parse(ta.value); if (a === 'sort') v = sortK(v); ta.value = a === 'min' ? JSON.stringify(v) : JSON.stringify(v, null, 2); msg.innerHTML = `<span class="tag ok">${ic('check')}Valid JSON</span>`; }
          catch (e) { const pos = +(e.message.match(/position (\d+)/) || [])[1]; let where = ''; if (!Number.isNaN(pos)) { const pre = ta.value.slice(0, pos); where = ` (line ${pre.split('\n').length}, column ${pos - pre.lastIndexOf('\n')})`; ta.focus(); ta.setSelectionRange(pos, pos + 1); }
            msg.innerHTML = `<span class="tag bad">${ic('alert')}${esc(e.message)}${esc(where)}</span>`; } };
        $$('[data-a]', b).forEach((x) => x.onclick = () => run(x.dataset.a)); }},
    {k: 'yaml', l: 'YAML ↔ JSON', i: 'list', h: `<div class="dt-2col"><label>YAML<textarea class="code dt-ta" data-y spellcheck="false" placeholder="server:\n  port: 8080\n  hosts:\n    - a.example.com"></textarea></label>
      <label>JSON<textarea class="code dt-ta" data-j spellcheck="false" placeholder='{"server": {"port": 8080}}'></textarea></label></div>
      <div class="toolbar"><button class="btn primary" data-a="y2j">YAML → JSON</button><button class="btn primary" data-a="j2y">JSON → YAML</button><span data-msg></span></div>`,
      bind(b) { const y = $('[data-y]', b), j = $('[data-j]', b), msg = $('[data-msg]', b);
        $$('[data-a]', b).forEach((x) => x.onclick = () => { try { if (x.dataset.a === 'y2j') j.value = JSON.stringify(yamlParse(y.value), null, 2); else y.value = yamlDump(JSON.parse(j.value)) + '\n'; msg.innerHTML = `<span class="tag ok">${ic('check')}Converted</span>`; }
          catch (e) { msg.innerHTML = `<span class="tag bad">${ic('alert')}${esc(e.message)}</span>`; } }); }},
    {k: 'b64', l: 'Base64', i: 'file', h: `<textarea class="code dt-ta dt-sm" data-in placeholder="Text or Base64" spellcheck="false"></textarea>
      <div class="toolbar"><button class="btn primary" data-a="e">Encode</button><button class="btn primary" data-a="d">Decode</button><label class="chk dt-inl"><input type="checkbox" data-url> URL-safe</label><span data-msg></span></div><pre class="log dt-outp" data-out></pre>`,
      bind(b) { const ta = $('[data-in]', b), out = $('[data-out]', b), msg = $('[data-msg]', b);
        $$('[data-a]', b).forEach((x) => x.onclick = () => { msg.innerHTML = ''; try { if (x.dataset.a === 'e') { let s = b64(enc.encode(ta.value)); if ($('[data-url]', b).checked) s = s.replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); out.textContent = s; }
          else out.textContent = new TextDecoder('utf-8', {fatal: true}).decode(unb64(ta.value)); } catch (e) { msg.innerHTML = `<span class="tag bad">${ic('alert')}Not valid Base64 / UTF-8</span>`; } });
        out.onclick = () => copy(out.textContent); }},
    {k: 'url', l: 'URL encode', i: 'globe', h: `<textarea class="code dt-ta dt-sm" data-in placeholder="https://example.com/search?q=hello world&amp;lang=en" spellcheck="false"></textarea>
      <div class="toolbar"><button class="btn primary" data-a="e">Encode</button><button class="btn primary" data-a="d">Decode</button><button class="btn" data-a="p">Parse URL</button><span data-msg></span></div><div data-out></div>`,
      bind(b) { const ta = $('[data-in]', b), out = $('[data-out]', b), msg = $('[data-msg]', b);
        $$('[data-a]', b).forEach((x) => x.onclick = () => { msg.innerHTML = ''; try {
          if (x.dataset.a === 'e') out.innerHTML = `<pre class="log dt-outp">${esc(encodeURIComponent(ta.value))}</pre>`;
          else if (x.dataset.a === 'd') out.innerHTML = `<pre class="log dt-outp">${esc(decodeURIComponent(ta.value.replace(/\+/g, ' ')))}</pre>`;
          else { const u = new URL(ta.value.trim()); out.innerHTML = `<div class="kv dt-kv"><span>Protocol</span><span>${esc(u.protocol)}</span><span>Host</span><span>${esc(u.hostname)}</span><span>Port</span><span>${esc(u.port || '(default)')}</span><span>Path</span><span>${esc(decodeURIComponent(u.pathname))}</span>${u.hash ? `<span>Fragment</span><span>${esc(u.hash)}</span>` : ''}${[...u.searchParams].map(([k, v]) => `<span>?${esc(k)}</span><span>${esc(v)}</span>`).join('')}</div>`; }
          $$('pre', out).forEach((p) => { p.onclick = () => copy(p.textContent); }); } catch (e) { msg.innerHTML = `<span class="tag bad">${ic('alert')}${esc(e.message)}</span>`; } }); }},
    {k: 'jwt', l: 'JWT decoder', i: 'key', h: `<textarea class="code dt-ta dt-sm" data-in placeholder="eyJhbGciOi..." spellcheck="false"></textarea><div data-out></div>`,
      bind(b) { const ta = $('[data-in]', b), out = $('[data-out]', b);
        const run = () => { const t = ta.value.trim(); if (!t) { out.innerHTML = ''; return; }
          try { const [h, p, s] = t.split('.'); if (!p) throw new Error('A JWT has three dot-separated parts');
            const H = JSON.parse(dec.decode(unb64(h))), P = JSON.parse(dec.decode(unb64(p))), now = Date.now() / 1000;
            const tm = (k) => P[k] ? `<span>${k}</span><span>${esc(new Date(P[k] * 1000).toLocaleString())} <span class="muted">(${esc(ago(P[k]).replace('just now', 'now'))}${P[k] > now ? ' - in the future' : ''})</span></span>` : '';
            out.innerHTML = `<div class="dt-chips">${P.exp ? `<span class="tag ${P.exp < now ? 'bad' : 'ok'}">${P.exp < now ? 'Expired' : 'Not expired'}</span>` : '<span class="tag warn">No expiry</span>'}<span class="tag blue">${esc(H.alg || '?')}</span><span class="tag">signature ${s ? 'present (not verified)' : 'missing'}</span></div>
              <div class="kv dt-kv">${tm('iat')}${tm('nbf')}${tm('exp')}</div><div class="dt-2col"><div><div class="dt-sec">Header</div><pre class="log dt-outp">${esc(JSON.stringify(H, null, 2))}</pre></div><div><div class="dt-sec">Payload</div><pre class="log dt-outp">${esc(JSON.stringify(P, null, 2))}</pre></div></div>`;
          } catch (e) { out.innerHTML = `<span class="tag bad">${ic('alert')}${esc(e.message)}</span>`; } };
        ta.oninput = run; }},
    {k: 'hash', l: 'Hash', i: 'shield', h: `<textarea class="code dt-ta dt-sm" data-in placeholder="Text to hash" spellcheck="false"></textarea><div class="dt-hashes" data-out></div>`,
      bind(b) { const ta = $('[data-in]', b), out = $('[data-out]', b);
        const run = () => { const by = enc.encode(ta.value); out.innerHTML = [['MD5', hex(md5(by))], ['SHA-1', hex(sha1(by))], ['SHA-256', hex(sha256(by))], ['SHA-256 (Base64)', b64(sha256(by))]]
          .map(([l, v]) => `<div class="dt-copyrow"><span>${l}</span><code data-c="${v}">${v}</code></div>`).join(''); $$('[data-c]', out).forEach((c) => c.onclick = () => copy(c.dataset.c)); };
        ta.oninput = run; run(); }},
    {k: 'uuid', l: 'UUID', i: 'tag', h: `<div class="dt-inline"><label>How many<input type="number" data-n value="5" min="1" max="100"></label><label class="chk dt-inl"><input type="checkbox" data-up> Uppercase</label><label class="chk dt-inl"><input type="checkbox" data-nd> No dashes</label><button class="btn primary" data-a>Generate</button></div><pre class="log dt-outp" data-out></pre>`,
      bind(b) { const out = $('[data-out]', b);
        const one = () => { const r = rand(16); r[6] = (r[6] & 0x0f) | 0x40; r[8] = (r[8] & 0x3f) | 0x80; const h = hex(r); let s = `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`; if ($('[data-nd]', b).checked) s = s.replace(/-/g, ''); return $('[data-up]', b).checked ? s.toUpperCase() : s; };
        const run = () => { out.textContent = Array.from({length: Math.max(1, Math.min(100, +$('[data-n]', b).value || 1))}, one).join('\n'); };
        $('[data-a]', b).onclick = run; out.onclick = () => copy(out.textContent); run(); }},
    {k: 'pw', l: 'Password generator', i: 'lock', h: `<div class="dt-inline"><label>Length <b data-lv>24</b><input type="range" data-len min="8" max="128" value="24"></label><label>How many<input type="number" data-n value="5" min="1" max="50"></label></div>
      <div class="dt-inline">${[['u', 'A-Z', 1], ['l', 'a-z', 1], ['d', '0-9', 1], ['s', '!@#$…', 1], ['x', 'No look-alikes (Il1O0)', 0]].map(([k, l, on]) => `<label class="chk dt-inl"><input type="checkbox" data-${k} ${on ? 'checked' : ''}> ${l}</label>`).join('')}</div>
      <div class="toolbar"><button class="btn primary" data-a>Generate</button><span data-ent class="muted"></span></div><pre class="log dt-outp" data-out></pre>`,
      bind(b) { const out = $('[data-out]', b);
        const run = () => { let cs = ''; if ($('[data-u]', b).checked) cs += 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'; if ($('[data-l]', b).checked) cs += 'abcdefghijklmnopqrstuvwxyz'; if ($('[data-d]', b).checked) cs += '0123456789'; if ($('[data-s]', b).checked) cs += '!@#$%^&*()-_=+[]{};:,.?/~';
          if ($('[data-x]', b).checked) cs = cs.replace(/[Il1O0o]/g, ''); if (!cs) { out.textContent = 'Pick at least one character set'; return; }
          const len = +$('[data-len]', b).value; $('[data-lv]', b).textContent = len;
          out.textContent = Array.from({length: Math.max(1, Math.min(50, +$('[data-n]', b).value || 1))}, () => Array.from({length: len}, () => cs[randInt(cs.length)]).join('')).join('\n');
          $('[data-ent]', b).textContent = `≈ ${Math.round(len * Math.log2(cs.length))} bits of entropy`; };
        $('[data-a]', b).onclick = run; $('[data-len]', b).oninput = run; $$('input[type=checkbox]', b).forEach((x) => { x.onchange = run; }); out.onclick = () => copy(out.textContent.split('\n')[0]); run(); }},
    {k: 'regex', l: 'Regex tester', i: 'search', h: `<div class="dt-rx"><span>/</span><input data-p placeholder="(\\w+)@(\\w+)\\.com" spellcheck="false"><span>/</span><input data-f value="g" class="dt-flags" spellcheck="false" aria-label="Flags"></div>
      <textarea class="code dt-ta dt-sm" data-t spellcheck="false" placeholder="Test text">alice@example.com, bob@test.com</textarea><div data-msg></div><pre class="log dt-outp dt-hl" data-out></pre><div data-g></div>`,
      bind(b) { const P = $('[data-p]', b), F = $('[data-f]', b), T = $('[data-t]', b), out = $('[data-out]', b), msg = $('[data-msg]', b), G = $('[data-g]', b);
        const run = () => { msg.innerHTML = ''; G.innerHTML = ''; if (!P.value) { out.textContent = T.value; return; }
          let re; try { const fl = F.value.replace(/[^dgimsuy]/g, ''); re = new RegExp(P.value, fl.includes('g') ? fl : fl + 'g'); } catch (e) { msg.innerHTML = `<span class="tag bad">${ic('alert')}${esc(e.message)}</span>`; out.textContent = T.value; return; }
          const txt = T.value, ms = []; let m, guard = 0;
          while ((m = re.exec(txt)) && guard++ < 2000) { ms.push(m); if (m[0] === '') re.lastIndex++; }
          let html = '', at = 0; ms.forEach((x) => { html += esc(txt.slice(at, x.index)) + `<mark>${esc(x[0]) || '<i class="dt-zw"></i>'}</mark>`; at = x.index + x[0].length; }); html += esc(txt.slice(at));
          out.innerHTML = html; msg.innerHTML = `<span class="tag ${ms.length ? 'ok' : 'warn'}">${ms.length} match${ms.length === 1 ? '' : 'es'}</span>`;
          if (ms.length && ms[0].length > 1) G.innerHTML = `<div class="tbl-wrap"><table><tr><th>#</th><th>Match</th>${ms[0].slice(1).map((_, i) => `<th>Group ${i + 1}</th>`).join('')}</tr>${ms.slice(0, 50).map((x, i) => `<tr><td>${i + 1}</td><td><code>${esc(x[0])}</code></td>${x.slice(1).map((g) => `<td><code>${esc(g ?? '')}</code></td>`).join('')}</tr>`).join('')}</table></div>`; };
        [P, F, T].forEach((x) => { x.oninput = run; }); run(); }},
    {k: 'cron', l: 'Cron explainer', i: 'clock', h: `<input data-in value="*/15 9-17 * * mon-fri" class="mono dt-big" spellcheck="false"><div class="dt-chips dt-cronex">${['*/5 * * * *', '0 2 * * *', '0 3 * * 0', '30 4 1 * *', '0 */6 * * *', '@hourly'].map((x) => `<button class="btn sm" data-x="${x}">${x}</button>`).join('')}</div><div data-out></div>`,
      bind(b) { const inp = $('[data-in]', b), out = $('[data-out]', b);
        const run = () => { try { const c = cronParse(inp.value); const nx = cronNext(c);
          out.innerHTML = `<div class="dt-cronsay">${esc(cronDescribe(c))}</div>${c.f ? `<div class="dt-cronf">${['minute', 'hour', 'day (month)', 'month', 'day (week)'].map((l, i) => `<div><code>${esc(c.f[i])}</code><small>${l}</small></div>`).join('')}</div>` : ''}
            ${nx.length ? `<div class="dt-sec">Next runs (your local time)</div><ol class="dt-next">${nx.map((d) => `<li>${esc(d.toLocaleString(undefined, {weekday: 'short', year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}))}</li>`).join('')}</ol>` : ''}`; }
          catch (e) { out.innerHTML = `<span class="tag bad">${ic('alert')}${esc(e.message)}</span>`; } };
        inp.oninput = run; $$('[data-x]', b).forEach((x) => x.onclick = () => { inp.value = x.dataset.x; run(); }); run(); }},
    {k: 'chmod', l: 'chmod calculator', i: 'lock', h: `<div class="dt-chmod">${['Owner', 'Group', 'Others'].map((w, i) => `<div><b>${w}</b>${['Read', 'Write', 'Execute'].map((p, j) => `<label class="chk"><input type="checkbox" data-b="${i * 3 + j}"> ${p}</label>`).join('')}</div>`).join('')}</div>
      <div class="dt-inline"><label>Octal<input data-o value="755" class="mono dt-big" maxlength="4"></label><label>Symbolic<input data-s readonly class="mono dt-big"></label></div><pre class="log dt-outp" data-out></pre>`,
      bind(b) { const o = $('[data-o]', b), s = $('[data-s]', b), out = $('[data-out]', b), boxes = $$('[data-b]', b);
        const fromBits = () => { let v = 0; boxes.forEach((x) => { if (x.checked) v |= 1 << (8 - +x.dataset.b); }); o.value = v.toString(8).padStart(3, '0'); show(v); };
        const show = (v) => { s.value = [...'rwxrwxrwx'].map((ch, i) => (v >> (8 - i)) & 1 ? ch : '-').join(''); out.textContent = `chmod ${o.value} file\nchmod u=${s.value.slice(0, 3).replace(/-/g, '')},g=${s.value.slice(3, 6).replace(/-/g, '')},o=${s.value.slice(6).replace(/-/g, '')} file`; };
        const fromOct = () => { if (!/^[0-7]{3,4}$/.test(o.value)) return; const v = parseInt(o.value.slice(-3), 8); boxes.forEach((x) => { x.checked = !!((v >> (8 - +x.dataset.b)) & 1); }); show(v); };
        boxes.forEach((x) => { x.onchange = fromBits; }); o.oninput = fromOct; out.onclick = () => copy(out.textContent.split('\n')[0]); fromOct(); }},
    {k: 'time', l: 'Timestamp', i: 'cal', h: `<div class="dt-inline"><input data-in class="mono dt-big" placeholder="1735689600 or 2025-01-01T00:00:00Z" spellcheck="false"><button class="btn" data-now>Now</button></div><div data-out></div>`,
      bind(b) { const inp = $('[data-in]', b), out = $('[data-out]', b);
        const run = () => { const v = inp.value.trim(); if (!v) { out.innerHTML = ''; return; } let d;
          if (/^-?\d+(\.\d+)?$/.test(v)) { const n = +v; d = new Date(Math.abs(n) > 1e11 ? n : n * 1000); } else d = new Date(v);
          if (Number.isNaN(d.getTime())) { out.innerHTML = `<span class="tag bad">${ic('alert')}Unrecognised date</span>`; return; }
          const rows = [['Unix seconds', Math.floor(d.getTime() / 1000)], ['Unix milliseconds', d.getTime()], ['ISO 8601 (UTC)', d.toISOString()], ['UTC', d.toUTCString()], ['Local', d.toLocaleString(undefined, {dateStyle: 'full', timeStyle: 'long'})], ['Relative', ago(Math.floor(d.getTime() / 1000)) || 'in the future']];
          out.innerHTML = rows.map(([l, x]) => `<div class="dt-copyrow"><span>${l}</span><code data-c="${esc(x)}">${esc(x)}</code></div>`).join(''); $$('[data-c]', out).forEach((c) => c.onclick = () => copy(c.dataset.c)); };
        inp.oninput = run; $('[data-now]', b).onclick = () => { inp.value = String(Math.floor(Date.now() / 1000)); run(); }; inp.value = String(Math.floor(Date.now() / 1000)); run(); }},
    {k: 'diff', l: 'Diff checker', i: 'list', h: `<div class="dt-2col"><label>Original<textarea class="code dt-ta" data-a spellcheck="false"></textarea></label><label>Changed<textarea class="code dt-ta" data-b spellcheck="false"></textarea></label></div>
      <div class="toolbar"><button class="btn primary" data-go>Compare</button><label class="chk dt-inl"><input type="checkbox" data-ws> Ignore trailing whitespace</label><span data-msg></span></div><pre class="log dt-diff" data-out></pre>`,
      bind(b) { const out = $('[data-out]', b), msg = $('[data-msg]', b);
        $('[data-go]', b).onclick = () => { try { const norm = (t) => $('[data-ws]', b).checked ? t.split('\n').map((l) => l.trimEnd()).join('\n') : t;
          const d = diffLines(norm($('[data-a]', b).value), norm($('[data-b]', b).value)); const add = d.filter((x) => x[0] === '+').length, del = d.filter((x) => x[0] === '-').length;
          msg.innerHTML = add || del ? `<span class="tag ok">+${add}</span> <span class="tag bad">-${del}</span>` : `<span class="tag ok">${ic('check')}Identical</span>`;
          out.innerHTML = d.map(([t, l]) => `<span class="dt-d${t === '+' ? 'a' : t === '-' ? 'd' : ''}">${t} ${esc(l)}</span>`).join('\n'); } catch (e) { msg.innerHTML = `<span class="tag bad">${esc(e.message)}</span>`; } }; }},
    {k: 'htpasswd', l: 'htpasswd', i: 'user', h: `<div class="row2"><label>Username<input data-u value="admin" spellcheck="false" autocomplete="off"></label><label>Password<input data-p type="text" spellcheck="false" autocomplete="off"></label></div>
      <div class="toolbar"><button class="btn primary" data-go>Generate</button><button class="btn" data-gen>Random password</button></div><div data-out></div>
      <p class="muted dt-small">Generated in your browser; nothing is sent to the server. Nginx and Apache accept the APR1 (MD5) format.</p>`,
      bind(b) { const out = $('[data-out]', b), U = $('[data-u]', b), P = $('[data-p]', b);
        $('[data-gen]', b).onclick = () => { P.value = genPw(); };
        $('[data-go]', b).onclick = () => { if (!U.value || /[:\s]/.test(U.value)) { toast('Username without spaces or colons', true); return; } if (!P.value) { toast('Enter a password', true); return; }
          const it = './0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz', salt = Array.from({length: 8}, () => it[randInt(64)]).join('');
          const rows = [['APR1 (MD5)', `${U.value}:${apr1(P.value, salt)}`], ['SHA-1', `${U.value}:{SHA}${b64(sha1(enc.encode(P.value)))}`]];
          out.innerHTML = rows.map(([l, x]) => `<div class="dt-copyrow"><span>${l}</span><code data-c="${esc(x)}">${esc(x)}</code></div>`).join(''); $$('[data-c]', out).forEach((c) => c.onclick = () => copy(c.dataset.c)); }; }},
    {k: 'color', l: 'Color converter', i: 'eye', h: `<div class="dt-inline"><input type="color" data-pick value="#e60000" aria-label="Pick a color"><input data-in value="#e60000" class="mono dt-big" spellcheck="false"></div><div class="dt-swatch" data-sw></div><div data-out></div>`,
      bind(b) { const inp = $('[data-in]', b), pick = $('[data-pick]', b), out = $('[data-out]', b), sw = $('[data-sw]', b);
        const run = () => { const c = parseColor(inp.value); if (!c) { out.innerHTML = `<span class="tag bad">${ic('alert')}Use #hex, rgb() or hsl()</span>`; return; }
          const hx = '#' + [c.r, c.g, c.b].map((x) => Math.max(0, Math.min(255, x)).toString(16).padStart(2, '0')).join(''), [h, s, l] = toHsl(c);
          pick.value = hx; sw.style.background = `rgba(${c.r},${c.g},${c.b},${c.a})`;
          const lum = [c.r, c.g, c.b].map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }), L = 0.2126 * lum[0] + 0.7152 * lum[1] + 0.0722 * lum[2];
          const rows = [['HEX', hx + (c.a < 1 ? Math.round(c.a * 255).toString(16).padStart(2, '0') : '')], ['RGB', c.a < 1 ? `rgba(${c.r}, ${c.g}, ${c.b}, ${c.a})` : `rgb(${c.r}, ${c.g}, ${c.b})`], ['HSL', c.a < 1 ? `hsla(${h}, ${s}%, ${l}%, ${c.a})` : `hsl(${h}, ${s}%, ${l}%)`],
            ['Contrast on white', (1.05 / (L + 0.05)).toFixed(2) + ':1'], ['Contrast on black', ((L + 0.05) / 0.05).toFixed(2) + ':1']];
          out.innerHTML = rows.map(([lb, x]) => `<div class="dt-copyrow"><span>${lb}</span><code data-c="${esc(x)}">${esc(x)}</code></div>`).join(''); $$('[data-c]', out).forEach((cc) => cc.onclick = () => copy(cc.dataset.c)); };
        inp.oninput = run; pick.oninput = () => { inp.value = pick.value; run(); }; run(); }},
  ];
  function utilities(c) {
    let cur = lsGet('dt-util', 'json'); if (!UTIL.some((u) => u.k === cur)) cur = 'json';
    c.innerHTML = `<div class="dt-split"><nav class="dt-side dt-side-u">${UTIL.map((u) => `<button data-u="${u.k}">${ic(u.i)}<span>${u.l}</span></button>`).join('')}</nav><div class="card dt-pane"></div></div>`;
    const pane = $('.dt-pane', c);
    const show = (k) => { cur = k; lsSet('dt-util', k); const u = UTIL.find((x) => x.k === k);
      $$('[data-u]', c).forEach((b) => b.classList.toggle('on', b.dataset.u === k));
      pane.innerHTML = `<h3 class="dt-h">${ic(u.i)}${u.l}<small class="muted">runs in your browser</small></h3><div class="dt-util dt-in">${u.h}</div>`;
      u.bind($('.dt-util', pane)); };
    $$('[data-u]', c).forEach((b) => b.onclick = () => show(b.dataset.u));
    show(cur);
  }

  // exposed for tests / other views
  window.ECDevtools = {md5, sha1, sha256, apr1, hex, yamlParse, yamlDump, cronParse, cronDescribe, cronNext, diffLines, parseColor, deployWizard};
})();
