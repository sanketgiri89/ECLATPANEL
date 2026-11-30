/* Sofia: the panel's AI assistant. Floating button + slide-over chat on every page, and a full page with history.
   She works through the panel's own API as the signed-in user; every change waits for an Approve click. */
'use strict';
(() => {
  EC.icon('sofia', '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/><path d="M12 7.6c.3 2 1.3 3 3.3 3.3-2 .3-3 1.3-3.3 3.3-.3-2-1.3-3-3.3-3.3 2-.3 3-1.3 3.3-3.3z"/>');
  EC.icon('send', '<path d="M5 12h13"/><path d="m12 5 7 7-7 7"/>');
  EC.icon('hist', '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>');
  EC.icon('expand', '<path d="M15 3h6v6"/><path d="M9 21H3v-6"/><path d="m21 3-7 7"/><path d="m3 21 7-7"/>');
  EC.icon('x', '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>');

  const MODELS = [['', 'Default model'], ['opus', 'Opus - smartest'], ['sonnet', 'Sonnet - balanced'], ['haiku', 'Haiku - fastest']];
  const SUGGEST = [
    ['globe', 'Create a WordPress site', 'Create a new WordPress site for me. Ask me for the domain first if you need it.'],
    ['activity', 'Why is my site slow?', 'One of my websites feels slow. Check its health, logs and my resource usage and tell me why.'],
    ['mail', 'Add an email account', 'Add an email account for me. Ask me which address I want if you need to.'],
    ['cpu', 'Show my resource usage', 'Show my resource usage and tell me if anything is close to its limit.'],
  ];
  const TOOL_LABEL = {
    list_sites: 'Looked at your websites', get_site: 'Opened website details', site_logs: 'Read the website log', site_health: 'Ran a health check',
    list_php_versions: 'Checked PHP versions', list_databases: 'Listed databases', list_mail_domains: 'Listed email domains', list_mailboxes: 'Listed mailboxes',
    mail_dns_records: 'Checked email DNS records', list_dns_zones: 'Listed DNS zones', list_dns_records: 'Read DNS records', list_cron_jobs: 'Listed cron jobs',
    cron_job_log: 'Read a cron log', list_files: 'Listed files', read_file: 'Read a file', list_backups: 'Listed backups', list_site_backups: 'Listed website backups',
    list_app_catalog: 'Browsed the app catalog', list_installed_apps: 'Listed installed apps', resource_usage: 'Checked resource usage', log_sources: 'Listed log sources',
    search_logs: 'Searched logs', search_docs: 'Searched the help', read_doc: 'Read a help article', services_status: 'Checked services', firewall_rules: 'Checked the firewall',
  };
  const TOOL_IC = {sites: 'globe', site: 'globe', ssl: 'lock', database: 'db', mail: 'mail', dns: 'tag', cron: 'clock', file: 'file', backup: 'archive',
    app: 'box', resource: 'cpu', log: 'list', doc: 'info', service: 'server', firewall: 'shield', php: 'code', health: 'activity'};
  const toolIcon = (n) => TOOL_IC[Object.keys(TOOL_IC).find((k) => n.includes(k))] || 'bolt';
  const RISK = {read: ['Read only', 'blue'], write: ['Change', 'warn'], destructive: ['Destructive', 'bad']};
  const reduced = () => window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ------------------------------------------------------------------ avatar (gradient orb with a spark, no emoji)
  function ensureDefs() {
    if (document.getElementById('sf-defs')) return;
    const d = document.createElement('div');
    d.id = 'sf-defs';
    d.innerHTML = '<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs><linearGradient id="sf-grad" x1="0" y1="0" x2="1" y2="1">' +
      '<stop offset="0" class="sf-s1"/><stop offset="1" class="sf-s2"/></linearGradient></defs></svg>';
    document.body.appendChild(d);
  }
  const avatar = (cls = '') => `<svg class="sf-av ${cls}" viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="19" fill="url(#sf-grad)"/>
    <circle cx="20" cy="20" r="18.5" class="sf-av-ring"/><path class="sf-av-spark" d="M20 9.5c.75 5.9 3.6 8.75 9.5 9.5-5.9.75-8.75 3.6-9.5 9.5-.75-5.9-3.6-8.75-9.5-9.5 5.9-.75 8.75-3.6 9.5-9.5z"/>
    <circle class="sf-av-dot" cx="29.5" cy="11" r="1.8"/></svg>`;

  // ------------------------------------------------------------------ helpers
  async function quiet(url) {   // GET without error toasts (used for background probes)
    try {
      const r = await fetch(url, {headers: {'X-Requested-With': 'EclatPanel'}});
      const j = await r.json();
      return j.status ? j.data : null;
    } catch (e) { return null; }
  }
  function md(s) {   // safe Markdown subset: everything is escaped first, links are shown as text
    const parts = String(s || '').split(/```/);
    return parts.map((p, i) => {
      if (i % 2) { const nl = p.indexOf('\n'); return `<pre class="sf-code">${esc(nl > -1 ? p.slice(nl + 1) : p).replace(/\n$/, '')}</pre>`; }
      const lines = esc(p).split('\n');
      let html = '', list = '';
      const close = () => { if (list) { html += `</${list}>`; list = ''; } };
      for (const raw of lines) {
        let l = raw.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
          .replace(/(^|[\s(])\*([^*\s][^*]*)\*(?=[\s).,!?:;]|$)/g, '$1<i>$2</i>')
          .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '$1 <span class="sf-url">($2)</span>');
        let m;
        if ((m = l.match(/^\s*[-*] (.+)$/))) { if (list !== 'ul') { close(); html += '<ul>'; list = 'ul'; } html += `<li>${m[1]}</li>`; continue; }
        if ((m = l.match(/^\s*\d+[.)] (.+)$/))) { if (list !== 'ol') { close(); html += '<ol>'; list = 'ol'; } html += `<li>${m[1]}</li>`; continue; }
        close();
        if ((m = l.match(/^#{1,4} (.+)$/))) { html += `<p class="sf-h">${m[1]}</p>`; continue; }
        if (!l.trim()) { html += '<br class="sf-gap">'; continue; }
        html += `<p>${l}</p>`;
      }
      close();
      return html;
    }).join('').replace(/^(<br class="sf-gap">)+|(<br class="sf-gap">)+$/g, '');
  }
  const briefArgs = (o) => Object.entries(o || {}).filter(([, v]) => v !== '' && v !== null && typeof v !== 'object')
    .map(([k, v]) => `${k}: ${String(v).slice(0, 40)}`).join(', ');
  const ago = (t) => { const s = Date.now() / 1000 - t; return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : fmtDate(t); };
  const loginNow = (after) => { if (typeof window.ccLoginModal === 'function') window.ccLoginModal(after); else { closePanel(); location.hash = 'claude'; } };

  // ------------------------------------------------------------------ chat controller (used by the slide-over and the page)
  function Chat(root, {onChange} = {}) {
    const C = {cid: 0, offset: 0, running: false, actions: {}, tools: {}, timer: null, dead: false, st: null, model: ''};
    root.classList.add('sf-chat');
    root.innerHTML = `<div class="sf-log" role="log" aria-live="polite" aria-label="Conversation with Sofia"></div>
      <div class="sf-gate" hidden></div>
      <form class="sf-composer" autocomplete="off">
        <textarea rows="1" maxlength="8000" placeholder="Ask Sofia to do something..." aria-label="Message for Sofia"></textarea>
        <button type="submit" class="sf-send" aria-label="Send">${ic('send')}</button>
      </form>
      <div class="sf-foot"><select class="sf-model" aria-label="Claude model">${MODELS.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select>
        <label class="chk sf-auto" hidden><input type="checkbox"> Auto-approve safe changes</label><span class="sf-quota"></span></div>`;
    const log = $('.sf-log', root), ta = $('textarea', root), form = $('form', root), sendBtn = $('.sf-send', root), gate = $('.sf-gate', root);
    const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 120;
    const toBottom = (force) => { if (force || nearBottom()) log.scrollTo({top: log.scrollHeight, behavior: reduced() ? 'auto' : 'smooth'}); };
    const autosize = () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 180) + 'px'; };
    ta.addEventListener('input', autosize);
    ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); } });
    form.onsubmit = (e) => { e.preventDefault(); if (C.running) stop(); else send(ta.value); };
    $('.sf-model', root).onchange = (e) => { C.model = e.target.value; POST('/api/sofia/prefs', {model: C.model}).catch(() => {}); };
    $('.sf-auto input', root).onchange = async (e) => {
      try { await POST('/api/sofia/prefs', {auto_approve: e.target.checked}); toast(e.target.checked ? 'Safe changes will run without asking. Destructive ones still need you.' : 'Sofia will ask before every change'); }
      catch (x) { e.target.checked = !e.target.checked; }
    };

    function setRunning(on) {
      C.running = on;
      root.classList.toggle('busy', on);
      sendBtn.innerHTML = on ? ic('stop') : ic('send');
      sendBtn.setAttribute('aria-label', on ? 'Stop Sofia' : 'Send');
      sendBtn.classList.toggle('stop', on);
      let t = $('.sf-typing', log);
      if (on && !t) { log.insertAdjacentHTML('beforeend', `<div class="sf-typing">${avatar('sf-sm')}<span><i></i><i></i><i></i></span></div>`); toBottom(); }
      if (!on && t) t.remove();
      else if (on && t) log.appendChild(t);   // keep the indicator last
    }
    function welcome() {
      const n = (ME && ME.username) || '';
      log.innerHTML = `<div class="sf-hello">${avatar('sf-lg')}<b>Hi${n ? ' ' + esc(n) : ''}, I'm Sofia.</b>
        <p>I can create websites, set up email, fix SSL, read logs and more. I always ask before I change anything.</p>
        <div class="sf-sugs">${SUGGEST.map(([i, l, p], k) => `<button type="button" class="sf-sug" data-k="${k}" style="--d:${k * 60}ms">${ic(i)}<span>${l}</span></button>`).join('')}</div></div>`;
      $$('.sf-sug', log).forEach((b) => b.onclick = () => send(SUGGEST[b.dataset.k][2]));
    }
    function showGate(html) { gate.hidden = !html; gate.innerHTML = html || ''; form.hidden = !!html; $('.sf-foot', root).hidden = !!html; }

    async function refreshStatus() {
      const st = await quiet('/api/sofia/');
      C.st = st;
      if (!st) { showGate(`<div class="sf-gatebox">${ic('alert')}<b>Sofia is not available right now.</b></div>`); return st; }
      if (!st.enabled) { showGate(`<div class="sf-gatebox">${ic('lock')}<b>Sofia is not available</b><p>${esc(st.reason)}</p></div>`); return st; }
      if (!st.installed) {
        showGate(`<div class="sf-gatebox">${avatar('sf-lg')}<b>Sofia needs Claude Code on the server</b><p>${st.admin ? 'Install Claude Code from the App Store, then sign in with your Claude account.' : 'Ask your hosting provider to install Claude Code.'}</p>
          ${st.admin ? `<a class="btn primary" href="#apps">${ic('box')}Open App Store</a>` : ''}</div>`);
        return st;
      }
      if (!st.auth.logged_in) {
        showGate(`<div class="sf-gatebox">${avatar('sf-lg')}<b>Sign in with Claude to talk to Sofia</b>
          <p>Sofia uses your own Claude account (the same sign-in as Claude Code). No API key needed.</p>
          <button class="btn primary sf-login">${ic('key')}Sign in with Claude</button></div>`);
        $('.sf-login', gate).onclick = () => loginNow(() => refreshStatus());
        return st;
      }
      showGate('');
      C.model = C.model || st.prefs.model || '';
      $('.sf-model', root).value = C.model;
      const auto = $('.sf-auto', root);
      auto.hidden = !st.auto_approve_allowed;
      $('input', auto).checked = !!st.prefs.auto_approve;
      $('.sf-quota', root).textContent = st.limit ? `${st.today}/${st.limit} today` : '';
      return st;
    }

    // ---------------- events
    function toolCard(b) {
      const name = String(b.name || '').replace(/^mcp__sofia__/, '');
      const known = !!TOOL_LABEL[name];
      const el = document.createElement('div');
      el.className = 'sf-tool run';
      el.innerHTML = `<span class="sf-ti">${ic(toolIcon(name))}</span><span class="sf-tl"><b></b><small></small></span><span class="sf-ts" aria-label="running"></span>`;
      $('b', el).textContent = known ? TOOL_LABEL[name] : 'Prepared: ' + name.replace(/_/g, ' ');
      $('small', el).textContent = briefArgs(b.input);
      if (b.id) C.tools[b.id] = el;
      return el;
    }
    function toolDone(b) {
      const el = C.tools[b.tool_use_id];
      if (!el) return;
      const txt = String(b.content || '');
      el.classList.remove('run');
      el.classList.add(/^Awaiting user approval/.test(txt) ? 'wait' : b.is_error ? 'err' : 'ok');
      $('.sf-ts', el).setAttribute('aria-label', el.classList.contains('err') ? 'failed' : 'done');
      if (b.is_error) el.title = txt.replace(/^Error: /, '');
    }
    function bubble(cls, html) {
      const d = document.createElement('div');
      d.className = 'sf-msg ' + cls;
      d.innerHTML = cls === 'ai' ? `${avatar('sf-sm')}<div class="sf-bub">${html}</div>` : `<div class="sf-bub">${html}</div>`;
      return d;
    }
    function note(text, cls = '') { const d = document.createElement('div'); d.className = 'sf-note ' + cls; d.textContent = text; return d; }
    function addEvent(ev) {
      const out = [];
      switch (ev.type) {
        case 'sofia_user': out.push(bubble('me', md(ev.text))); break;
        case 'assistant':
          for (const b of (ev.message && ev.message.content) || []) {
            if (b.type === 'text' && b.text && b.text.trim()) out.push(bubble('ai', md(b.text)));
            else if (b.type === 'tool_use') out.push(toolCard(b));
          }
          break;
        case 'user': for (const b of (ev.message && ev.message.content) || []) if (b.type === 'tool_result') toolDone(b); break;
        case 'sofia_action': { const d = document.createElement('div'); d.className = 'sf-act'; d.dataset.aid = ev.id; out.push(d); break; }
        case 'sofia_note': out.push(note(ev.text)); break;
        case 'sofia_error': out.push(note(ev.text, 'bad')); break;
        case 'sofia_text': out.push(note(ev.text, 'raw')); break;
        case 'result': if (ev.subtype && ev.subtype !== 'success') out.push(note(ev.subtype === 'error_max_turns' ? 'Sofia reached her step limit for this message.' : 'Sofia stopped with an error.', 'bad')); break;
        case 'sofia_done': if (ev.status === 'stopped') out.push(note('Stopped')); else if (ev.status === 'failed') out.push(note('Sofia could not finish. Try again in a moment.', 'bad')); break;
        default: break;
      }
      const typing = $('.sf-typing', log);
      out.forEach((n) => { n.classList.add('sf-in'); typing ? log.insertBefore(n, typing) : log.appendChild(n); });
    }

    // ---------------- approval cards
    function kv(obj) {
      return Object.entries(obj || {}).map(([k, v]) => {
        const s = typeof v === 'object' ? JSON.stringify(v) : String(v);
        return k === 'content' || s.length > 90 ? `<div class="sf-kv-l"><span>${esc(k)}</span><pre>${esc(s)}</pre></div>`
          : `<div class="sf-kv"><span>${esc(k)}</span><b>${esc(s)}</b></div>`;
      }).join('');
    }
    function renderAction(a) {
      const el = $(`.sf-act[data-aid="${a.id}"]`, log);
      if (!el) return;
      const key = a.status + JSON.stringify(a.result || {});
      if (el.dataset.key === key) return;
      el.dataset.key = key;
      const [rl, rc] = RISK[a.risk] || RISK.write;
      el.className = `sf-act sf-in risk-${a.risk} st-${a.status}`;
      const show = (a.result && a.result.show) || {};
      const st = {pending: '', running: `<div class="sf-act-st run"><span class="sf-spin"></span>Working on it...</div>`,
        done: `<div class="sf-act-st ok">${ic('check')}${esc((a.result && a.result.msg) || 'Done')}${a.auto ? ' <span class="muted">(auto-approved)</span>' : ''}</div>`,
        failed: `<div class="sf-act-st bad">${ic('alert')}${esc((a.result && a.result.msg) || 'Failed')}</div>`,
        rejected: `<div class="sf-act-st muted">${ic('ban')}You rejected this.</div>`, expired: `<div class="sf-act-st muted">${ic('clock')}This request expired.</div>`}[a.status] || '';
      el.innerHTML = `<div class="sf-act-h">${ic(a.risk === 'destructive' ? 'alert' : 'shield')}<b>${a.status === 'pending' ? 'Sofia asks for your approval' : 'Requested change'}</b><span class="tag ${rc}">${rl}</span></div>
        <div class="sf-act-sum">${esc(a.summary)}</div>
        <details class="sf-act-d"><summary>Exact details</summary><div class="sf-kv"><span>action</span><b>${esc(a.tool)}</b></div>${kv(a.args)}</details>
        ${Object.keys(show).length ? `<div class="sf-creds"><small>${ic('key')}Save these now. Sofia never sees them.</small>${Object.entries(show).map(([k, v]) =>
          `<div class="sf-kv"><span>${esc(k)}</span><b class="mono">${esc(v)}</b><button class="btn sm" data-copy="${esc(v)}" aria-label="Copy ${esc(k)}">Copy</button></div>`).join('')}</div>` : ''}
        ${a.result && a.result.task ? `<button class="btn sm sf-task">${ic('list')}View progress</button>` : ''}
        ${a.status === 'pending' ? `<div class="sf-act-btns"><button class="btn" data-no>${ic('ban')}Reject</button>
          <button class="btn ${a.risk === 'destructive' ? 'danger' : 'primary'}" data-yes>${ic('check')}${a.risk === 'destructive' ? 'Approve and delete' : 'Approve'}</button></div>` : st}`;
      $$('[data-copy]', el).forEach((b) => b.onclick = () => copy(b.dataset.copy));
      const tb = $('.sf-task', el); if (tb) tb.onclick = () => watchTask(a.result.task, a.summary);
      const yes = $('[data-yes]', el), no = $('[data-no]', el);
      if (yes) yes.onclick = async () => {
        if (a.risk === 'destructive' && !(await confirmBox(`<b>${esc(a.summary)}</b><br><br>This can't be undone.`, 'Delete'))) return;
        yes.disabled = no.disabled = true;
        try { await POST(`/api/sofia/actions/${a.id}/approve`); a.status = 'running'; renderAction(a); poll(true); }
        catch (e) { yes.disabled = no.disabled = false; }
      };
      if (no) no.onclick = async () => {
        yes.disabled = no.disabled = true;
        try { await POST(`/api/sofia/actions/${a.id}/reject`); a.status = 'rejected'; renderAction(a); onChange && onChange(); }
        catch (e) { yes.disabled = no.disabled = false; }
      };
    }

    // ---------------- polling
    async function poll(force) {
      clearTimeout(C.timer);
      if (C.dead || !C.cid) return;
      const cid = C.cid;
      let d;
      try { d = await GET(`/api/sofia/convs/${cid}?offset=${C.offset}`); } catch (e) { return; }
      if (cid !== C.cid || C.dead) return;
      const wasBottom = nearBottom();
      d.events.forEach(addEvent);
      C.offset = d.offset;
      d.actions.forEach((a) => { C.actions[a.id] = a; renderAction(a); });
      setRunning(d.running);
      if (d.events.length || force) toBottom(wasBottom || force);
      const busy = d.running || d.actions.some((a) => a.status === 'running');
      if (busy) C.timer = setTimeout(poll, 700);
      else if (onChange) onChange();
    }
    async function load(cid) {
      clearTimeout(C.timer);
      Object.assign(C, {cid: +cid || 0, offset: 0, actions: {}, tools: {}});
      log.innerHTML = '';
      setRunning(false);
      if (!C.cid) { welcome(); return; }
      await poll(true);
      toBottom(true);
    }
    async function send(text) {
      text = String(text || '').trim();
      if (!text || C.running) return;
      if (!C.cid) log.innerHTML = '';
      ta.value = ''; autosize();
      const tmp = bubble('me sf-in sf-pending', md(text));
      log.appendChild(tmp); setRunning(true); toBottom(true);
      try {
        const r = await POST('/api/sofia/ask', {prompt: text, conv_id: C.cid || 0, model: C.model, page: location.hash.slice(1, 60)});
        tmp.remove();
        if (r.data.conv_id !== C.cid) { C.cid = r.data.conv_id; C.offset = 0; log.innerHTML = ''; }
        poll(true);
        onChange && onChange(C.cid);
        refreshStatus();
      } catch (e) { tmp.remove(); setRunning(false); ta.value = text; autosize(); if (!C.cid) welcome(); }
    }
    async function stop() { if (!C.cid) return; try { await POST(`/api/sofia/convs/${C.cid}/stop`); } catch (e) { /* toast shown */ } poll(true); }

    return {
      root, refreshStatus, load, send, stop, poll,
      get cid() { return C.cid; },
      focus() { if (!form.hidden) ta.focus({preventScroll: true}); },
      destroy() { C.dead = true; clearTimeout(C.timer); },
      prefill(t) { ta.value = t; autosize(); ta.focus(); },
    };
  }

  // ------------------------------------------------------------------ history list
  function renderHistory(box, convs, current, {onPick, onDelete}) {
    if (!convs || !convs.length) { box.innerHTML = `<div class="sf-hempty">${ic('hist')}No conversations yet</div>`; return; }
    box.innerHTML = convs.map((c) => `<div class="sf-hi ${c.id === current ? 'on' : ''}" data-id="${c.id}">
      <button class="sf-hpick" data-id="${c.id}"><b>${esc(c.title || 'Conversation')}</b><small>${ago(c.updated)}${c.running ? ' · working' : ''}</small></button>
      ${c.pending ? `<span class="tag warn" title="Waiting for your approval">${c.pending}</span>` : ''}
      <button class="sf-hdel" data-del="${c.id}" aria-label="Delete conversation">${ic('trash')}</button></div>`).join('');
    $$('.sf-hpick', box).forEach((b) => b.onclick = () => onPick(+b.dataset.id));
    $$('.sf-hdel', box).forEach((b) => b.onclick = async () => {
      if (!(await confirmBox('Delete this conversation? Pending approvals in it are cancelled.', 'Delete'))) return;
      await POST(`/api/sofia/convs/${b.dataset.del}/delete`);
      onDelete(+b.dataset.del);
    });
  }

  // ------------------------------------------------------------------ floating button + slide-over
  let fab, panel, scrim, chat, hist, lastFocus;
  function buildPanel() {
    ensureDefs();
    scrim = document.createElement('div');
    scrim.className = 'sf-scrim';
    scrim.onclick = closePanel;
    panel = document.createElement('aside');
    panel.className = 'sf-panel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'false');
    panel.setAttribute('aria-label', 'Sofia AI assistant');
    panel.innerHTML = `<header class="sf-ph">${avatar()}<div class="sf-pt"><b>Sofia</b><small>AI assistant · asks before changing anything</small></div>
      <button class="sf-ib" data-act="hist" aria-label="Conversation history" title="History">${ic('hist')}</button>
      <button class="sf-ib" data-act="new" aria-label="New chat" title="New chat">${ic('plus')}</button>
      <button class="sf-ib" data-act="full" aria-label="Open full page" title="Open full page">${ic('expand')}</button>
      <button class="sf-ib" data-act="close" aria-label="Close Sofia" title="Close">${ic('x')}</button></header>
      <div class="sf-hist" hidden><div class="sf-hist-h"><b>Conversations</b><button class="btn sm" data-act="hclose">Back to chat</button></div><div class="sf-hist-l"></div></div>
      <div class="sf-pbody"></div>`;
    document.body.append(scrim, panel);
    hist = $('.sf-hist', panel);
    chat = Chat($('.sf-pbody', panel), {onChange: (cid) => { if (cid) sessionStorage.setItem('sf-cid', cid); updateFab(); }});
    $$('[data-act]', panel).forEach((b) => b.onclick = () => ({
      close: closePanel, full: () => { closePanel(); location.hash = 'sofia'; },
      new: () => { hist.hidden = true; sessionStorage.removeItem('sf-cid'); chat.load(0); chat.focus(); },
      hist: () => toggleHist(), hclose: () => { hist.hidden = true; },
    })[b.dataset.act]());
    panel.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !document.querySelector('.modal-bg')) closePanel(); });
  }
  async function toggleHist() {
    if (!hist.hidden) { hist.hidden = true; return; }
    hist.hidden = false;
    const st = await quiet('/api/sofia/');
    renderHistory($('.sf-hist-l', hist), st && st.convs, chat.cid, {
      onPick: (id) => { hist.hidden = true; sessionStorage.setItem('sf-cid', id); chat.load(id); },
      onDelete: (id) => { if (id === chat.cid) { sessionStorage.removeItem('sf-cid'); chat.load(0); } hist.hidden = true; toggleHist(); },
    });
  }
  async function openPanel(prefill) {
    if (!panel) buildPanel();
    lastFocus = document.activeElement;
    document.body.classList.add('sf-open');
    requestAnimationFrame(() => panel.classList.add('open'));
    const st = await chat.refreshStatus();
    if (st && st.enabled && st.auth && st.auth.logged_in) {
      const want = +sessionStorage.getItem('sf-cid') || 0;
      if (want !== chat.cid || !chat.cid) await chat.load(want);
    }
    if (prefill) chat.prefill(prefill); else chat.focus();
  }
  function closePanel() {
    if (!panel) return;
    panel.classList.remove('open');
    document.body.classList.remove('sf-open');
    if (lastFocus && lastFocus.focus) lastFocus.focus({preventScroll: true});
    updateFab();
  }
  async function updateFab() {
    const st = await quiet('/api/sofia/?light=1');
    if (!fab) {
      if (!st || !st.enabled) return;
      ensureDefs();
      fab = document.createElement('button');
      fab.className = 'sf-fab';
      fab.setAttribute('aria-label', 'Ask Sofia, the AI assistant');
      fab.innerHTML = `${avatar()}<span class="sf-fab-l">Ask Sofia</span><span class="sf-badge" hidden></span>`;
      fab.onclick = () => openPanel();
      document.body.appendChild(fab);
      requestAnimationFrame(() => fab.classList.add('in'));
    }
    fab.hidden = !st || !st.enabled || location.hash.slice(1) === 'sofia';
    const b = $('.sf-badge', fab), n = (st && st.pending) || 0;
    b.hidden = !n; b.textContent = n;
    fab.setAttribute('aria-label', n ? `Ask Sofia - ${n} change(s) waiting for approval` : 'Ask Sofia, the AI assistant');
  }
  window.addEventListener('hashchange', () => { if (location.hash.slice(1) === 'sofia') closePanel(); if (fab) fab.hidden = location.hash.slice(1) === 'sofia'; });
  document.addEventListener('keydown', (e) => { if (e.key === '.' && (e.ctrlKey || e.metaKey) && fab && !fab.hidden) { e.preventDefault(); panel && panel.classList.contains('open') ? closePanel() : openPanel(); } });
  window.Sofia = {open: openPanel, close: closePanel};   // other views may call Sofia.open('Fix my SSL for example.com')
  setTimeout(updateFab, 400);

  // ------------------------------------------------------------------ admin policy + activity
  async function policyModal() {
    const d = await GET('/api/sofia/policy'), p = d.policy;
    modal({title: 'Sofia policy', wide: true, okText: 'Save policy', body: `
      <label class="chk"><input type="checkbox" name="enabled" ${p.enabled ? 'checked' : ''}> Customers can use Sofia (needs AI in their plan)</label>
      <label class="chk"><input type="checkbox" name="auto_approve_allowed" ${p.auto_approve_allowed ? 'checked' : ''}> Users may turn on "Auto-approve safe changes" (destructive actions always ask)</label>
      <div class="row2"><label>Messages per customer per day (0 = unlimited; a plan's AI daily runs overrides)<input type="number" name="daily_messages" min="0" value="${p.daily_messages}"></label>
        <label>Max tool steps per message<input type="number" name="max_turns" min="1" max="200" value="${p.max_turns}"></label></div>
      <label>Default model<select name="default_model">${MODELS.map(([v, l]) => `<option value="${v}" ${v === p.default_model ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <p class="mini" style="margin:12px 0 6px">Tools customers may use</p>
      <div class="sf-cats">${Object.entries(d.categories).filter(([k]) => k !== 'system').map(([k, l]) =>
        `<label class="chk"><input type="checkbox" data-cat="${k}" ${p.categories.includes(k) ? 'checked' : ''}> ${esc(l)}</label>`).join('')}</div>
      <p class="hero-note" style="margin-top:10px">${ic('shield')} Sofia acts with the user's own permissions through the panel API. Server administration tools are never offered to customers.</p>`,
    onOk: async (root) => {
      const f = formData(root);
      const body = {enabled: f.enabled, auto_approve_allowed: f.auto_approve_allowed, daily_messages: f.daily_messages, max_turns: f.max_turns,
        default_model: f.default_model, categories: $$('[data-cat]', root).filter((c) => c.checked).map((c) => c.dataset.cat).concat(['system'])};
      await POST('/api/sofia/policy', body); toast('Sofia policy saved');
    }});
  }
  async function activityModal(all) {
    const rows = await GET('/api/sofia/audit' + (all ? '?all=1' : ''));
    modal({title: 'Sofia activity', wide: true, footer: true, cancelText: 'Close', body: rows.length ? `<div class="tbl-wrap"><table><thead><tr><th>Time</th>${all ? '<th>User</th>' : ''}<th>Tool</th><th>Type</th><th>Status</th><th>Details</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td>${fmtTime(r.time)}</td>${all ? `<td>${esc(r.username)}</td>` : ''}<td><code>${esc(r.tool)}</code></td><td><span class="tag ${(RISK[r.risk] || RISK.write)[1]}">${esc(r.risk)}</span></td>
        <td>${esc(r.status)}</td><td class="sf-audit-d">${esc(r.result || r.args)}</td></tr>`).join('')}</tbody></table></div>` : empty('list', 'Nothing yet')});
  }

  // ------------------------------------------------------------------ full page
  EC.page({key: 'sofia', crumb: 'Sofia AI', heading: 'Ask <em>Sofia.</em>', sub: 'Your AI assistant runs the panel for you, and asks before changing anything',
    icon: 'sofia', section: 'Hosting', view: async (el) => {
      ensureDefs();
      el.innerHTML = `<div class="sf-page">
        <aside class="sf-side card"><div class="sf-side-h"><b>Conversations</b><button class="btn sm primary" id="sf-new">${ic('plus')}New</button></div>
          <div class="sf-side-l"></div>
          <div class="sf-side-f"><button class="link" id="sf-activity">${ic('list')}Activity log</button>${isAdmin() ? `<button class="link" id="sf-all">${ic('users')}All users</button><button class="link" id="sf-pol">${ic('shield')}Policy</button>` : ''}</div></aside>
        <section class="sf-main card"><div class="sf-main-h">${avatar()}<div><b>Sofia</b><small>Works through the panel with your permissions. Changes need your approval.</small></div>
          <button class="btn sm sf-hbtn" id="sf-hist">${ic('hist')}History</button></div><div class="sf-pchat"></div></section></div>`;
      const side = $('.sf-side', el), list = $('.sf-side-l', el);
      const pc = Chat($('.sf-pchat', el), {onChange: (cid) => { if (cid) sessionStorage.setItem('sf-cid', cid); refreshList(); updateFab(); }});
      onLeave(() => pc.destroy());
      async function refreshList() {
        const st = await quiet('/api/sofia/');
        renderHistory(list, st && st.convs, pc.cid, {
          onPick: (id) => { sessionStorage.setItem('sf-cid', id); side.classList.remove('show'); pc.load(id).then(refreshList); },
          onDelete: (id) => { if (id === pc.cid) { sessionStorage.removeItem('sf-cid'); pc.load(0); } refreshList(); },
        });
      }
      $('#sf-new', el).onclick = () => { sessionStorage.removeItem('sf-cid'); side.classList.remove('show'); pc.load(0); refreshList(); pc.focus(); };
      $('#sf-hist', el).onclick = () => side.classList.toggle('show');
      $('#sf-activity', el).onclick = () => activityModal(false);
      if (isAdmin()) { $('#sf-all', el).onclick = () => activityModal(true); $('#sf-pol', el).onclick = policyModal; }
      const st = await pc.refreshStatus();
      if (st && st.enabled) {
        await pc.load(st.auth && st.auth.logged_in ? (+sessionStorage.getItem('sf-cid') || 0) : 0);
        refreshList();
        const pre = sessionStorage.getItem('sf-prefill');
        if (pre) { sessionStorage.removeItem('sf-prefill'); pc.prefill(pre); }
      } else list.innerHTML = '';
    }});
})();
