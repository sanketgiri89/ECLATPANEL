// API page: personal API tokens, generated API reference with examples + "Try it", call log, webhooks
(() => {
  EC.icon('api', '<path d="M8 8l-4 4 4 4"/><path d="M16 8l4 4-4 4"/><path d="M13.5 5l-3 14"/>');
  const ORIGIN = location.origin;
  const ago = (t) => { if (!t) return 'never'; const s = Math.floor(Date.now() / 1000 - t); return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`; };
  const stTag = (c) => `<span class="tag ${c < 300 ? 'ok' : c === 429 || c >= 500 || c === 0 ? 'bad' : 'warn'}">${c || 'failed'}</span>`;
  const mTag = (m) => `<span class="api-m api-m-${esc(m.toLowerCase())}">${esc(m)}</span>`;
  const codeBox = (text, lang) => `<div class="api-code"><button class="btn sm api-copy" data-copy title="Copy">${ic('file')}Copy</button><pre class="log" data-lang="${esc(lang || '')}">${esc(text)}</pre></div>`;
  const bindCopy = (root) => $$('[data-copy]', root).forEach((b) => b.onclick = (e) => { e.stopPropagation(); copy($('pre', b.parentNode).textContent); });
  const docsLink = (k, label) => `<a href="${window.ecDocsLink ? window.ecDocsLink(k) : '#docs'}">${esc(label)}</a>`;
  const remember = (k) => { try { sessionStorage.setItem('api-tab', k); } catch (e) { /* ignore */ } };
  const recall = () => { try { return sessionStorage.getItem('api-tab'); } catch (e) { return null; } };

  // ---------------------------------------------------------------- tokens
  function curlFor(token, path = '/api/sites/') {
    return `curl -s -H "Authorization: Bearer ${token}" \\\n  "${ORIGIN}${path}"`;
  }

  async function tokensTab(c) {
    const d = await GET('/api/tokens/');
    const areaLabel = Object.fromEntries(d.areas.map((a) => [a.key, a.label]));
    const rows = d.tokens.map((t) => `<tr>
      <td><div class="name-cell"><span class="ni">${ic('key')}</span><div><b>${esc(t.name)}</b><br><code class="api-hint">${esc(t.hint)}</code>
        ${d.admin && t.user_id !== d.me ? `<br><span class="tag" style="margin-top:4px">${ic('user')}${esc(t.owner)}</span>` : ''}</div></div></td>
      <td><span class="tag ${t.access === 'full' ? 'warn' : 'blue'}">${t.access === 'full' ? 'Full access' : 'Read only'}</span></td>
      <td class="wrap">${t.areas.includes('*') ? '<span class="tag violet">All areas</span>' : t.areas.map((a) => `<span class="tag">${esc(areaLabel[a] || a)}</span>`).join(' ')}
        ${t.ips.length ? `<br><small class="muted">${ic('lock')}IP: ${t.ips.map(esc).join(', ')}</small>` : ''}</td>
      <td>${t.expires ? `<span title="${esc(fmtTime(t.expires))}">${fmtDate(t.expires)}</span>` : '<span class="muted">Never</span>'}</td>
      <td>${t.last_used ? `${ago(t.last_used)}<br><small class="muted">${esc(t.last_ip)} &middot; ${t.uses} calls</small>` : '<span class="muted">Never used</span>'}</td>
      <td>${t.state === 'active' ? '<span class="tag ok">Active</span>' : t.state === 'expired' ? '<span class="tag warn">Expired</span>' : '<span class="tag bad">Revoked</span>'}</td>
      <td class="acts"><button class="link" data-log="${t.id}">Log</button>${t.state === 'active' ? `<button class="link red" data-revoke="${t.id}" data-n="${esc(t.name)}">Revoke</button>` : `<button class="link red" data-del="${t.id}" data-n="${esc(t.name)}">Delete</button>`}</td></tr>`).join('');
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="tk-new">${ic('plus')}New token</button><span class="sp"></span>
        <span class="muted">${ic('activity')} ${d.rate_limit} requests per minute per token</span></div>
      <div class="card tbl-wrap">${d.tokens.length ? `<table><tr><th>Token</th><th>Access</th><th>Areas</th><th>Expires</th><th>Last used</th><th>Status</th><th>Actions</th></tr>${rows}</table>`
        : empty('key', 'No API tokens yet. Create one to manage your hosting from scripts, CI or other apps.')}</div>
      <div class="grid g2"><div class="card"><h3>${ic('info')}How tokens work</h3>
          <p class="muted" style="margin-top:0">A token acts as your account${d.admin ? '' : ', inside your own websites, email and files'}. Send it in the <code>Authorization</code> header:</p>
          ${codeBox(curlFor('ecl_<id>_<secret>'), 'bash')}
          <p class="muted" style="margin-bottom:0">The full token is shown only once. Revoke it if it might have leaked. See ${docsLink('api-tokens', 'API tokens help')}.</p></div>
        <div class="card"><h3>${ic('shield')}Keep tokens safe</h3><ul class="api-list muted">
          <li>Use one token per script or integration, so you can revoke it alone.</li>
          <li>Give the smallest access that works: <b>Read only</b> and only the areas needed.</li>
          <li>Set an expiry date and, for servers with a fixed IP, an IP allow-list.</li>
          <li>Never commit tokens to Git. Use environment variables or a secret store.</li>
          <li>Tokens can't log in, change passwords or 2FA, or create other tokens.</li></ul></div></div>`;
    bindCopy(c);
    $('#tk-new', c).onclick = () => newToken(d, () => tokensTab(c));
    c.onclick = async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.revoke && await confirmBox(`Revoke the token <b>${esc(b.dataset.n)}</b>? Scripts using it stop working immediately.`, 'Revoke')) {
        const j = await POST(`/api/tokens/${b.dataset.revoke}/revoke`); toast(j.msg); tokensTab(c);
      } else if (b.dataset.del && await confirmBox(`Delete the token <b>${esc(b.dataset.n)}</b> from the list?`, 'Delete')) {
        const j = await POST(`/api/tokens/${b.dataset.del}/delete`); toast(j.msg); tokensTab(c);
      } else if (b.dataset.log) { show('log', {token: b.dataset.log}); }
    };
  }

  function newToken(d, done) {
    const areas = d.areas.map((a) => `<label class="chk"><input type="checkbox" data-area="${esc(a.key)}" disabled> ${esc(a.label)}</label>`).join('');
    const m = modal({title: 'New API token', okText: 'Create token', wide: true, body: `
      <label>Name<input name="name" maxlength="48" placeholder="e.g. deploy script, billing system"></label>
      <div class="row2"><label>Access<select name="access"><option value="read">Read only (GET requests)</option><option value="full">Full access (read and change)</option></select></label>
        <label>Expires<select name="expires_days"><option value="7">In 7 days</option><option value="30">In 30 days</option><option value="90" selected>In 90 days</option><option value="365">In 1 year</option><option value="0">Never</option></select></label></div>
      <div class="api-areas"><b>Areas</b><label class="chk"><input type="checkbox" id="all-areas" checked> All areas you can use</label>
        <div class="api-area-grid">${areas}</div></div>
      <label>IP allow-list <small class="muted">(optional, one IP or range per line)</small><textarea name="ips" rows="2" placeholder="203.0.113.7&#10;10.0.0.0/24"></textarea></label>
      <p class="muted" style="margin:0;font-size:12.5px">${ic('info')} The token is shown once after you create it.</p>`,
    onOk: async (r) => {
      const f = formData(r);
      const all = $('#all-areas', r).checked;
      const sel = $$('[data-area]', r).filter((x) => x.checked).map((x) => x.dataset.area);
      if (!all && !sel.length) { toast('Choose at least one area', true); return false; }
      const j = await POST('/api/tokens/', {name: f.name, access: f.access, expires_days: +f.expires_days, ips: f.ips, areas: all ? ['*'] : sel});
      showToken(j.data.token); done();
    }});
    $('#all-areas', m.root).onchange = (e) => $$('[data-area]', m.root).forEach((x) => { x.disabled = e.target.checked; });
  }

  function showToken(token) {
    const m = modal({title: 'Your new API token', wide: true, cancelText: 'Done', body: `
      <div class="hero-note">${ic('alert')}<div><b>Copy this token now.</b> For your security it is never shown again. If you lose it, revoke it and create a new one.</div></div>
      ${codeBox(token, 'token')}
      <p class="muted" style="margin:14px 0 6px">Try it:</p>${codeBox(curlFor(token, '/api/auth/me'), 'bash')}`});
    bindCopy(m.root);
  }

  // ---------------------------------------------------------------- reference
  function examples(ep, method, vals) {
    const path = ep.path.replace(/\{(\w+)\}/g, (x, k) => (vals[k] ? encodeURIComponent(vals[k]) : x));
    const url = ORIGIN + path, get = method === 'GET';
    const body = '{"key": "value"}';
    return {
      curl: get ? `curl -s -H "Authorization: Bearer $ECLAT_TOKEN" \\\n  "${url}"`
        : `curl -s -X ${method} -H "Authorization: Bearer $ECLAT_TOKEN" \\\n  -H "Content-Type: application/json" \\\n  -d '${body}' \\\n  "${url}"`,
      python: `import os, requests\n\nr = requests.${method.toLowerCase()}(\n    "${url}",\n    headers={"Authorization": "Bearer " + os.environ["ECLAT_TOKEN"]},${get ? '' : '\n    json={"key": "value"},'}\n    timeout=30,\n)\nprint(r.status_code, r.json())`,
      javascript: `const r = await fetch("${url}", {\n  method: "${method}",\n  headers: {Authorization: \`Bearer \${process.env.ECLAT_TOKEN}\`${get ? '' : ', "Content-Type": "application/json"'}},${get ? '' : '\n  body: JSON.stringify({key: "value"}),'}\n});\nconsole.log(r.status, await r.json());`,
    };
  }

  function epDetail(box, ep) {
    const method = ep.methods.includes('GET') ? 'GET' : ep.methods[0];
    const vals = {};
    let lang = 'curl';
    box.innerHTML = `<div class="api-ep-d">
      ${ep.params.length ? `<div class="api-params">${ep.params.map((p) => `<label>${esc(p)}<input data-p="${esc(p)}" placeholder="${esc(p)}" autocomplete="off"></label>`).join('')}</div>` : ''}
      <div class="pills api-langs">${['curl', 'python', 'javascript'].map((l) => `<button data-lang="${l}" class="${l === lang ? 'on' : ''}">${l === 'curl' ? 'curl' : l === 'python' ? 'Python' : 'JavaScript'}</button>`).join('')}</div>
      <div class="api-ex"></div>
      ${ep.token ? '' : `<p class="muted" style="margin:6px 0 0">${ic('lock')} This endpoint needs a normal panel login and can't be called with an API token.</p>`}
      ${method === 'GET' ? `<div class="api-try"><div class="toolbar" style="margin:10px 0 8px"><input class="api-q" placeholder="Optional query string, e.g. limit=10" style="max-width:320px">
        <button class="btn primary sm" data-try>${ic('play')}Try it</button><span class="muted" style="font-size:12px">Runs with your current login, not a token.</span></div><div class="api-out"></div></div>` : ''}</div>`;
    const draw = () => { $('.api-ex', box).innerHTML = codeBox(examples(ep, method, vals)[lang], lang); bindCopy(box); };
    $$('[data-p]', box).forEach((i) => i.oninput = () => { vals[i.dataset.p] = i.value.trim(); draw(); });
    $$('[data-lang]', box).forEach((b) => b.onclick = (e) => { e.stopPropagation(); lang = b.dataset.lang; $$('[data-lang]', box).forEach((x) => x.classList.toggle('on', x === b)); draw(); });
    box.onclick = (e) => e.stopPropagation();
    const t = $('[data-try]', box);
    if (t) t.onclick = async () => {
      const miss = ep.params.filter((p) => !vals[p]);
      if (miss.length) { toast(`Fill in: ${miss.join(', ')}`, true); return; }
      const q = $('.api-q', box).value.trim().replace(/^\?/, '');
      const url = ep.path.replace(/\{(\w+)\}/g, (x, k) => encodeURIComponent(vals[k])) + (q ? '?' + q : '');
      const out = $('.api-out', box);
      out.innerHTML = '<div class="empty">Sending…</div>';
      const t0 = performance.now();
      try {
        const r = await fetch(url, {headers: {'X-Requested-With': 'EclatPanel'}, credentials: 'same-origin'});
        const ms = Math.round(performance.now() - t0);
        const ct = r.headers.get('content-type') || '';
        let text = ct.includes('json') ? JSON.stringify(await r.json(), null, 2) : `(${ct || 'binary'} response, ${fmtBytes(+r.headers.get('content-length') || 0)})`;
        if (text.length > 30000) text = text.slice(0, 30000) + '\n… (truncated)';
        out.innerHTML = `<div class="api-res-h">${stTag(r.status)}<span class="muted">GET ${esc(url)} &middot; ${ms} ms</span></div><pre class="log api-res">${esc(text)}</pre>`;
      } catch (err) { out.innerHTML = `<div class="hero-note">${ic('alert')}<div>${esc(err.message)}</div></div>`; }
    };
    draw();
  }

  async function refTab(c) {
    const d = await GET('/api/tokens/reference');
    const all = [];
    d.groups.forEach((g) => g.endpoints.forEach((e) => { e.i = all.length; all.push(e); }));
    c.innerHTML = `<div class="card api-intro"><div class="kv">
        <span>Base URL</span><span><code>${esc(ORIGIN)}</code></span>
        <span>Authentication</span><span><code>Authorization: Bearer ecl_&lt;id&gt;_&lt;secret&gt;</code> &middot; create tokens in the Tokens tab</span>
        <span>Requests</span><span>JSON bodies (<code>Content-Type: application/json</code>), path parameters in <code>{braces}</code></span>
        <span>Responses</span><span><code>{"status": true, "msg": "...", "data": ...}</code>; errors have <code>status: false</code> and HTTP 400/401/403/404/429</span>
        <span>Rate limit</span><span>${d.rate_limit} requests per minute per token</span></div></div>
      <div class="toolbar"><div class="api-search">${ic('search')}<input id="ref-q" placeholder="Filter ${all.length} endpoints, e.g. ssl, mailboxes, POST"></div><span class="sp"></span>
        <span class="muted" id="ref-n"></span></div><div id="ref-list"></div>`;
    const list = $('#ref-list', c);
    const draw = () => {
      const q = $('#ref-q', c).value.toLowerCase().trim();
      let n = 0;
      list.innerHTML = d.groups.map((g) => {
        const eps = g.endpoints.filter((e) => !q || `${g.group} ${e.path} ${e.summary} ${e.methods.join(' ')} ${d.areas[e.area] || ''}`.toLowerCase().includes(q));
        n += eps.length;
        if (!eps.length) return '';
        return `<div class="card api-group"><h3>${ic('code')}${esc(g.group)}<span class="sp"></span><code class="muted">${esc(g.prefix)}</code></h3>${eps.map((e) => `
          <div class="api-ep" data-ep="${e.i}">
            <div class="api-ep-h"><span class="api-ms">${e.methods.map(mTag).join('')}</span><code class="api-path">${esc(e.path)}</code>
              <span class="api-sum">${esc(e.summary)}</span>
              <span class="api-tags">${e.area ? `<span class="tag">${esc(d.areas[e.area])}</span>` : ''}${e.admin ? '<span class="tag violet">Admin</span>' : ''}${e.token ? '' : '<span class="tag warn">Login only</span>'}</span></div>
            <div class="api-ep-b" hidden></div></div>`).join('')}</div>`;
      }).join('') || empty('search', 'No endpoints match');
      $('#ref-n', c).textContent = `${n} endpoint${n === 1 ? '' : 's'}`;
    };
    $('#ref-q', c).oninput = draw;
    list.onclick = (e) => {
      const row = e.target.closest('.api-ep'); if (!row || e.target.closest('.api-ep-b')) return;
      const b = $('.api-ep-b', row);
      b.hidden = !b.hidden; row.classList.toggle('open', !b.hidden);
      if (!b.hidden && !b.dataset.done) { b.dataset.done = 1; epDetail(b, all[+row.dataset.ep]); }
    };
    draw();
  }

  // ---------------------------------------------------------------- log
  async function logTab(c, opts = {}) {
    const [d, tk] = await Promise.all([GET('/api/tokens/log?limit=300' + (opts.token ? '&token=' + encodeURIComponent(opts.token) : '')), GET('/api/tokens/')]);
    c.innerHTML = `<div class="toolbar"><select id="lg-t" style="width:auto;min-width:200px"><option value="">All tokens</option>${tk.tokens.map((t) =>
      `<option value="${t.id}" ${String(t.id) === String(opts.token || '') ? 'selected' : ''}>${esc(t.name)}${tk.admin && t.user_id !== tk.me ? ` (${esc(t.owner)})` : ''}</option>`).join('')}</select>
      <button class="btn" id="lg-r">${ic('refresh')}Refresh</button><span class="sp"></span><button class="btn danger" id="lg-c">${ic('trash')}Clear log</button></div>
      <div class="card tbl-wrap">${d.length ? `<table><tr><th>Time</th><th>Token</th>${tk.admin ? '<th>User</th>' : ''}<th>Request</th><th>Status</th><th>IP</th></tr>${d.map((l) => `<tr>
        <td class="num" title="${esc(fmtTime(l.time))}">${ago(l.time)}</td><td>${l.token_name ? esc(l.token_name) : `<span class="muted">#${l.token_id || '?'}</span>`}</td>
        ${tk.admin ? `<td>${esc(l.username || '-')}</td>` : ''}<td class="wrap">${mTag(l.method)} <code>${esc(l.path)}</code></td><td>${stTag(l.status)}</td><td class="muted">${esc(l.ip)}</td></tr>`).join('')}</table>`
        : empty('list', 'No API calls yet')}</div>`;
    $('#lg-t', c).onchange = (e) => logTab(c, {token: e.target.value});
    $('#lg-r', c).onclick = () => logTab(c, opts);
    $('#lg-c', c).onclick = async () => { if (await confirmBox('Clear the API call log?', 'Clear')) { await POST('/api/tokens/log/clear'); logTab(c); } };
  }

  // ---------------------------------------------------------------- webhooks
  function hookForm(d, h) {
    return `${h ? '' : `<label>Payload URL<input name="url" placeholder="https://example.com/hooks/eclat"></label>
      <label>Secret <small class="muted">(optional, generated if empty)</small><input name="secret" autocomplete="off"></label>`}
      <b style="display:block;margin:4px 0 6px">Events</b><div class="api-area-grid">${Object.entries(d.events).map(([k, l]) =>
        `<label class="chk"><input type="checkbox" data-ev="${esc(k)}" ${h && h.events.includes(k) ? 'checked' : ''}> ${esc(l)}</label>`).join('')}</div>
      ${d.admin ? `<label class="chk" style="margin-top:8px"><input type="checkbox" name="all_owners" ${h && h.all_owners ? 'checked' : ''}> Also send customers' events (all accounts)</label>` : ''}`;
  }
  const evs = (r) => $$('[data-ev]', r).filter((x) => x.checked).map((x) => x.dataset.ev);

  async function hooksTab(c) {
    const d = await GET('/api/tokens/webhooks');
    const urlOf = Object.fromEntries(d.hooks.map((h) => [h.id, h.url]));
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="wh-new">${ic('plus')}Add webhook</button><span class="sp"></span>
        <span class="muted">HTTPS only &middot; signed with HMAC-SHA256 &middot; ${docsLink('webhooks', 'how to verify')}</span></div>
      <div class="card tbl-wrap">${d.hooks.length ? `<table><tr><th>URL</th><th>Events</th><th>Status</th><th>Last delivery</th><th>Actions</th></tr>${d.hooks.map((h) => `<tr>
        <td class="wrap"><div class="name-cell"><span class="ni">${ic('forward')}</span><div><b class="api-url">${esc(h.url)}</b><br><small class="muted">secret ${esc(h.secret)}${h.all_owners ? ' &middot; all accounts' : ''}</small></div></div></td>
        <td class="wrap">${h.events.map((e) => `<span class="tag">${esc(d.events[e] || e)}</span>`).join(' ')}</td>
        <td>${pill(h.enabled, 'Enabled', 'Paused')}</td>
        <td>${h.last_time ? `${stTag(h.last_status)} <small class="muted">${ago(h.last_time)}</small>` : '<span class="muted">none yet</span>'}</td>
        <td class="acts"><button class="link" data-test="${h.id}">Test</button><button class="link" data-edit="${h.id}">Events</button>
          <button class="link" data-toggle="${h.id}" data-on="${h.enabled}">${h.enabled ? 'Pause' : 'Enable'}</button><button class="link red" data-del="${h.id}">Delete</button></td></tr>`).join('')}</table>`
        : empty('forward', 'No webhooks. Add one to get an HTTPS call when sites are created, SSL is issued, backups finish and more.')}</div>
      ${d.deliveries.length ? `<div class="card tbl-wrap"><h3 style="padding:10px 4px 0">${ic('activity')}Recent deliveries<span class="sp"></span><button class="btn sm" id="wh-r">${ic('refresh')}Refresh</button></h3>
        <table><tr><th>Time</th><th>Event</th><th>URL</th><th>Result</th><th>Attempts</th></tr>${d.deliveries.map((l) => `<tr>
        <td class="num">${ago(l.time)}</td><td><code>${esc(l.event)}</code></td><td class="wrap muted">${esc(urlOf[l.hook_id] || '')}</td>
        <td>${l.attempts ? stTag(l.status) : '<span class="tag">pending</span>'} <small class="muted">${esc(l.error)}</small></td><td class="num">${l.attempts}</td></tr>`).join('')}</table></div>` : ''}`;
    $('#wh-new', c).onclick = () => modal({title: 'Add webhook', okText: 'Add webhook', wide: true, body: hookForm(d), onOk: async (r) => {
      const f = formData(r);
      const j = await POST('/api/tokens/webhooks', {url: f.url, secret: f.secret, events: evs(r), all_owners: !!f.all_owners});
      const m = modal({title: 'Webhook signing secret', cancelText: 'Done', body: `<div class="hero-note">${ic('alert')}<div><b>Copy the secret now.</b> Use it to verify the <code>X-Eclat-Signature</code> header. It is not shown in full again.</div></div>${codeBox(j.data.secret, 'secret')}`});
      bindCopy(m.root); hooksTab(c);
    }});
    const r = $('#wh-r', c); if (r) r.onclick = () => hooksTab(c);
    c.onclick = async (e) => {
      const b = e.target.closest('button[data-test],button[data-edit],button[data-toggle],button[data-del]'); if (!b) return;
      const h = d.hooks.find((x) => String(x.id) === (b.dataset.test || b.dataset.edit || b.dataset.toggle || b.dataset.del));
      if (b.dataset.test) { const j = await POST(`/api/tokens/webhooks/${h.id}/test`); toast(j.msg); setTimeout(() => hooksTab(c), 1500); }
      else if (b.dataset.toggle) { await POST(`/api/tokens/webhooks/${h.id}/update`, {enabled: !h.enabled}); hooksTab(c); }
      else if (b.dataset.edit) modal({title: 'Webhook events', wide: true, body: hookForm(d, h), onOk: async (m) => {
        await POST(`/api/tokens/webhooks/${h.id}/update`, {events: evs(m), all_owners: !!formData(m).all_owners}); toast('Webhook saved'); hooksTab(c); }});
      else if (b.dataset.del && await confirmBox(`Delete the webhook to <b>${esc(h.url)}</b>?`, 'Delete')) { await POST(`/api/tokens/webhooks/${h.id}/delete`); hooksTab(c); }
    };
  }

  // ---------------------------------------------------------------- page
  const TABS = [['tokens', 'Tokens', 'key', tokensTab], ['ref', 'Reference', 'code', refTab], ['log', 'Log', 'list', logTab], ['hooks', 'Webhooks', 'forward', hooksTab]];
  let show = () => {};
  EC.page({key: 'api', crumb: 'API', heading: 'API <em>access.</em>', sub: 'Personal API tokens, a live API reference, call log and webhooks',
    icon: 'api', section: 'System', view: async (el) => {
      el.innerHTML = `<div class="tabs">${TABS.map(([k, l, i]) => `<button data-tab="${k}">${ic(i)}${l}</button>`).join('')}</div><div id="api-c"></div>`;
      const c = $('#api-c', el);
      show = (k, opts) => {
        remember(k);
        $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k));
        c.onclick = null; c.innerHTML = '<div class="empty">Loading…</div>';
        TABS.find((t) => t[0] === k)[3](c, opts).catch(() => { c.innerHTML = empty('alert', 'Could not load this tab'); });
      };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      const want = new URLSearchParams(location.hash.split('?')[1] || '').get('tab') || recall();
      show(TABS.some((t) => t[0] === want) ? want : 'tokens');
    }});
})();
