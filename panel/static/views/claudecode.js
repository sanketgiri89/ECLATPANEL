/* Claude Code: sign in with your own Claude account, then chat with Claude about a site's code or open the full terminal.
   Sandboxed runs, restore points with Undo, per-file diffs, project notes (CLAUDE.md), quick actions, admin policy. */
'use strict';
(() => {
  EC.icon('spark', '<path d="M12 3c.4 3.9 2.1 5.6 6 6-3.9.4-5.6 2.1-6 6-.4-3.9-2.1-5.6-6-6 3.9-.4 5.6-2.1 6-6z"/><path d="M19 15c.2 1.6.9 2.3 2.5 2.5-1.6.2-2.3.9-2.5 2.5-.2-1.6-.9-2.3-2.5-2.5 1.6-.2 2.3-.9 2.5-2.5z"/>');
  EC.icon('undo', '<path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>');

  const wsUrl = (q) => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/claude?${new URLSearchParams(q)}`;
  const ANSI = /\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)/g;
  const MODELS = [['', 'Default model'], ['sonnet', 'Sonnet (fast)'], ['opus', 'Opus (smartest)'], ['haiku', 'Haiku (quickest)']];
  const modelSel = (id) => `<select class="cc-model" ${id ? `id="${id}"` : ''} title="Claude model">${MODELS.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select>`;
  const QUICK = [
    ['eye', 'Explain this project', 'ask', 'Explain how this project is built: the main files, how pages are served, and anything I should know before changing it.'],
    ['shield', 'Find security problems', 'ask', 'Review this project for security problems (SQL injection, XSS, file upload holes, exposed secrets, outdated libraries). List each problem with the file, the risk and how to fix it.'],
    ['alert', 'Fix errors from the logs', 'edit', 'My website has errors. Read the error log lines below, find the cause in the code and fix it. Explain what you changed.', true],
    ['bolt', 'Make it faster', 'edit', 'Make this website load faster: optimise images references, caching headers in code, slow database queries and heavy scripts. Explain every change.'],
    ['grid', 'Make it phone friendly', 'edit', 'Make this website look and work well on phones. Fix layout, font sizes, menus and tap targets. Explain every change.'],
  ];

  // ---------------------------------------------------------------- terminal (xterm over WebSocket)
  function openTerm(box, q, {onUrl, onClose} = {}) {
    if (!window.Terminal) { box.innerHTML = '<p class="muted" style="padding:12px">Terminal library failed to load (no internet access to cdn.jsdelivr.net?).</p>'; return {send() {}, close() {}, fit() {}}; }
    const term = new Terminal({cursorBlink: true, fontSize: 13, fontFamily: '"JetBrains Mono", ui-monospace, Consolas, monospace',
      theme: {background: '#050507', cursor: '#ff4d4d', selectionBackground: '#3d0000'}});
    const fit = new FitAddon.FitAddon(); term.loadAddon(fit); term.open(box);
    try { fit.fit(); } catch (e) { /* hidden */ }
    const ws = new WebSocket(wsUrl(q));
    const send = (o) => ws.readyState === 1 && ws.send(JSON.stringify(o));
    let buf = '', seen = '';
    ws.onopen = () => { send({t: 'r', c: term.cols, r: term.rows}); term.focus(); };
    ws.onmessage = (e) => {
      term.write(e.data);
      if (onUrl) {
        buf = (buf + e.data.replace(ANSI, '')).slice(-6000);
        const urls = buf.match(/https:\/\/[^\s'"<>]+/g) || [];
        const u = urls.reverse().find((x) => /claude\.ai|anthropic\.com|oauth/i.test(x));
        if (u && u !== seen) { seen = u; onUrl(u); }
      }
    };
    ws.onclose = () => { term.write('\r\n\x1b[2m[session ended]\x1b[0m\r\n'); onClose && onClose(); };
    term.onData((d) => send({t: 'i', d}));
    const rs = () => { try { fit.fit(); send({t: 'r', c: term.cols, r: term.rows}); } catch (e) { /* hidden */ } };
    window.addEventListener('resize', rs);
    return {send: (text) => send({t: 'i', d: text}), fit: rs, close: () => { window.removeEventListener('resize', rs); try { ws.close(); } catch (e) { /* closed */ } term.dispose(); }};
  }

  function loginModal(done) {
    const m = modal({title: 'Sign in with Claude', wide: true, footer: false, body: `
      <ol class="cc-steps"><li>Press <b>Open Claude sign-in</b> when it appears and approve access with your Claude account (Pro, Max, Team or Enterprise).</li>
        <li>Copy the code Claude shows you.</li><li>Paste it below and press <b>Send code</b>.</li></ol>
      <div class="cc-url" hidden><a class="btn primary" target="_blank" rel="noopener noreferrer">${ic('arrow')}Open Claude sign-in</a><button class="btn sm" data-copy>Copy link</button></div>
      <div class="cc-term cc-term-sm"></div>
      <div class="cc-paste"><input placeholder="Paste the code from Claude" autocomplete="off" spellcheck="false"><button class="btn primary" data-send>Send code</button></div>
      <p class="muted" style="margin:8px 0 0;font-size:12px">${ic('lock')} The sign-in is saved on this server for your panel account only. Your websites can't read it.</p>`});
    let link = '';
    const t = openTerm($('.cc-term', m.root), {action: 'login'}, {
      onUrl: (u) => { link = u; const w = $('.cc-url', m.root); w.hidden = false; $('a', w).href = u; },
      onClose: () => setTimeout(() => { if (document.body.contains(m.root)) m.close(); }, 1200)});
    $('[data-copy]', m.root).onclick = () => copy(link);
    const inp = $('.cc-paste input', m.root);
    const sendCode = () => { if (!inp.value.trim()) return; t.send(inp.value.trim()); setTimeout(() => t.send('\r'), 80); inp.value = ''; };
    $('[data-send]', m.root).onclick = sendCode;
    inp.onkeydown = (e) => { if (e.key === 'Enter') sendCode(); };
    m.onClose = () => { t.close(); done && done(); };
  }

  // ---------------------------------------------------------------- admin policy
  async function policyModal() {
    const p = await GET('/api/claudecode/policy');
    const chk = (k, l, h) => `<label class="chk"><input type="checkbox" name="${k}" ${p[k] ? 'checked' : ''}> <span><b>${l}</b><br><small class="muted">${h}</small></span></label>`;
    modal({title: 'Claude Code policy', wide: true, okText: 'Save policy', body: `
      <div class="cc-pol">${chk('sandbox', 'Sandbox every run', 'Only the chosen project folder is writable; the rest of the server is read-only and private. Always on for customers.')}
      ${chk('snapshots', 'Restore points', 'Save the project before every "Edit files" run so it can be undone with one click.')}
      ${chk('customer_edit', 'Customers may let Claude edit files', 'When off, customers can only ask questions.')}
      ${chk('customer_bash', 'Customers may let Claude run commands', 'Commands run as the customer inside the sandbox. Dangerous commands (sudo, ssh, systemctl, rm of the system...) are always blocked.')}
      ${chk('web_tools', 'Allow web search and web pages', 'Claude may look things up online.')}
      ${chk('hide_secrets', 'Keep passwords private', 'Claude can never read or edit .env files, wp-config.php, keys and other secret files of customers.')}</div>
      <div class="row3"><label>Turns per request<input name="max_turns" type="number" min="1" max="500" value="${p.max_turns}"></label>
        <label>Time limit (minutes)<input name="timeout_min" type="number" min="1" max="240" value="${p.timeout_min}"></label>
        <label>Requests per customer per day<input name="daily_runs" type="number" min="0" value="${p.daily_runs}"></label>
        <label>RAM per run (MB)<input name="mem_mb" type="number" min="256" value="${p.mem_mb}"></label>
        <label>CPU cores per run<input name="cpu" type="number" min="0.1" step="0.1" value="${p.cpu}"></label></div>
      <p class="muted" style="margin:0;font-size:12px">A hosting plan can set its own daily request limit; 0 means this server-wide number is used.</p>`,
    onOk: async (r) => { const j = await POST('/api/claudecode/policy', formData(r)); toast(j.msg); }});
  }

  async function notesModal(project, name) {
    const n = await GET(`/api/claudecode/notes?project=${encodeURIComponent(project)}`);
    modal({title: `Project notes: ${name}`, wide: true, okText: 'Save notes', body: `
      <p class="muted" style="margin-top:0">Claude reads these notes (the <code>CLAUDE.md</code> file in the project) at the start of every conversation. Describe the project, coding rules, and things Claude must never change.</p>
      <textarea class="code" name="text" rows="16" placeholder="# About this site&#10;- Built with Laravel 11, PHP 8.3&#10;- Never edit files in /public/uploads&#10;- Use Tailwind classes for styling">${esc(n.text)}</textarea>`,
    onOk: async (r) => { const j = await POST('/api/claudecode/notes', {project, text: $('textarea', r).value}); toast(j.msg); }});
  }

  // ---------------------------------------------------------------- chat rendering
  function md(s) {
    const parts = String(s || '').split(/```/);
    return parts.map((p, i) => {
      if (i % 2) { const nl = p.indexOf('\n'); return `<pre class="cc-code">${esc(nl > -1 ? p.slice(nl + 1) : p)}</pre>`; }
      return esc(p).replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
        .replace(/^#{1,4} (.+)$/gm, '<b>$1</b>').replace(/^[-*] (.+)$/gm, '<span class="cc-li">$1</span>').replace(/\n/g, '<br>');
    }).join('');
  }
  const TOOL_IC = {Read: 'eye', Edit: 'code', MultiEdit: 'code', Write: 'file', Bash: 'term', Glob: 'search', Grep: 'search', LS: 'folder', WebFetch: 'globe', WebSearch: 'globe', TodoWrite: 'list', Task: 'layers'};
  function toolLine(b) {
    const i = b.input || {};
    const arg = i.file_path || i.path || i.pattern || i.command || i.url || i.query || i.description || '';
    return `<div class="cc-tool">${ic(TOOL_IC[b.name] || 'bolt')}<b>${esc(b.name)}</b><span>${esc(String(arg).slice(0, 160))}</span></div>`;
  }
  function changesCard(ch, rid, undone, snapshot) {
    if (!ch || !ch.total) return `<div class="cc-note">${ic('check')}No files were changed</div>`;
    const row = (k, l, cls) => (ch[k] || []).map((f) => `<button class="cc-file" data-diff="${esc(f)}" data-run="${rid}"><span class="tag ${cls}">${l}</span><code>${esc(f)}</code></button>`).join('');
    return `<div class="cc-changes" data-run-card="${rid}"><div class="cc-ch-h">${ic('file')}<b>${ch.total} file${ch.total === 1 ? '' : 's'} changed</b><span class="sp"></span>
      ${snapshot ? (undone ? '<span class="tag">Undone</span>' : `<button class="btn sm" data-undo="${rid}">${ic('undo')}Undo all</button>`) : ''}</div>
      ${row('added', 'New', 'ok')}${row('changed', 'Changed', 'warn')}${row('deleted', 'Deleted', 'bad')}</div>`;
  }
  function renderEvent(ev, ctx = {}) {
    switch (ev.type) {
      case 'panel_user': return `<div class="cc-msg me">${md(ev.text)}${ev.attached_logs ? `<div class="cc-att">${ic('list')}Error logs attached</div>` : ''}</div>`;
      case 'assistant': return (ev.message?.content || []).map((b) => b.type === 'text' && b.text.trim() ? `<div class="cc-msg ai">${md(b.text)}</div>`
        : b.type === 'tool_use' ? toolLine(b) : '').join('');
      case 'result': {
        const bad = ev.subtype && ev.subtype !== 'success';
        return `<div class="cc-done ${bad ? 'bad' : ''}">${ic(bad ? 'alert' : 'check')}${bad ? esc(ev.subtype === 'error_max_turns' ? 'Stopped: step limit reached' : 'Claude stopped with an error')
          : 'Done'}${ev.num_turns ? ` &middot; ${ev.num_turns} steps` : ''}${ev.duration_ms ? ` &middot; ${Math.round(ev.duration_ms / 1000)}s` : ''}</div>`;
      }
      case 'panel_changes': return changesCard(ev, ctx.rid, ctx.undone, ctx.snapshot !== false);
      case 'panel_info': return `<div class="cc-note">${ic('info')}${esc(ev.text)}</div>`;
      case 'panel_error': return `<div class="cc-done bad">${ic('alert')}${esc(ev.text)}</div>`;
      case 'panel_text': return ev.text.trim() ? `<pre class="cc-raw">${esc(ev.text)}</pre>` : '';
      default: return '';
    }
  }
  async function showDiff(rid, path) {
    const d = await GET(`/api/claudecode/runs/${rid}/diff?path=${encodeURIComponent(path)}`);
    const body = d.binary ? '<p class="muted">This is a binary or very large file, so no line-by-line view is shown.</p>'
      : `<pre class="cc-diff">${(d.diff || '(no differences)').split('\n').map((l) => `<span class="${l.startsWith('+++') || l.startsWith('---') ? 'h' : l[0] === '+' ? 'a' : l[0] === '-' ? 'd' : l.startsWith('@@') ? 'h' : ''}">${esc(l)}</span>`).join('\n')}</pre>`;
    modal({title: path, wide: true, footer: true, cancelText: 'Close', body});
  }

  // ---------------------------------------------------------------- page
  async function view(el) {
    let st;
    try { st = await GET('/api/claudecode/'); } catch (e) { el.innerHTML = `<div class="card">${empty('spark', esc(e.message || 'Claude Code is not available'))}</div>`; return; }
    const reload = () => view(el);

    if (!st.installed) {
      el.innerHTML = `<div class="card cc-hero">${ic('spark')}<h2>Claude Code is not installed yet</h2>
        <p class="muted">Claude Code is Anthropic's AI coding agent. Once installed, every user can sign in with their own Claude account and let Claude read, explain and edit their website's code.</p>
        ${st.admin ? `<button class="btn primary" id="inst">${ic('box')}Install from App Store</button>` : '<p class="muted">Ask your hosting provider to install Claude Code on the server.</p>'}</div>`;
      if (st.admin) $('#inst', el).onclick = () => { location.hash = 'apps'; };
      return;
    }
    if (!st.auth.logged_in) {
      el.innerHTML = `<div class="card cc-hero">${ic('spark')}<h2>Sign in with your Claude account</h2>
        <p class="muted">Use your Claude Pro, Max, Team or Enterprise subscription. No API key needed. Each panel user signs in to their own account.</p>
        <div class="toolbar" style="justify-content:center"><button class="btn primary" id="login">${ic('key')}Sign in with Claude</button>${st.admin ? `<button class="btn" id="pol">${ic('shield')}Policy</button>` : ''}</div>
        <div class="cc-feats"><div>${ic('code')}<b>Edit your code</b><small>Fix bugs, change styles, add pages</small></div>
          <div>${ic('undo')}<b>Undo anything</b><small>Every edit run saves a restore point</small></div>
          <div>${ic('lock')}<b>Sandboxed</b><small>Claude can only touch the project you choose</small></div>
          <div>${ic('term')}<b>Full terminal</b><small>The complete Claude Code on your server</small></div></div></div>`;
      $('#login', el).onclick = () => loginModal(reload);
      if (st.admin) $('#pol', el).onclick = policyModal;
      return;
    }

    const pre = sessionStorage.getItem('cc-project');
    const prefill = sessionStorage.getItem('cc-prefill') || ''; sessionStorage.removeItem('cc-prefill');
    let project = st.projects.find((p) => p.key === pre) ? pre : (st.projects[0] || {}).key || '';
    let mode = 'ask', sessionId = '', rid = 0, offset = 0, timer = 0, term = null, attach = false;
    const pname = () => (st.projects.find((p) => p.key === project) || {}).name || '';
    const who = st.auth.email || 'your Claude account';
    const usage = st.limit ? `${st.today} of ${st.limit} requests used today` : `${st.today} request${st.today === 1 ? '' : 's'} today`;
    el.innerHTML = `<div class="card cc-head"><div class="cc-who"><span class="cc-ic">${ic('spark')}</span><div><b>Signed in as ${esc(who)}</b>
        <small>${esc(st.auth.plan || (st.auth.method === 'claude.ai' ? 'Claude subscription' : st.auth.method || ''))} &middot; ${esc(usage)}${st.demo ? ' &middot; demo mode' : ''}</small></div></div>
        <div class="cc-hacts">${st.sandbox ? `<span class="tag ok" title="Claude can only write inside the chosen project folder">${ic('lock')}Sandboxed</span>` : '<span class="tag warn">Sandbox off</span>'}
        <button class="btn sm" id="notes">${ic('file')}Project notes</button>${st.admin ? `<button class="btn sm" id="pol">${ic('shield')}Policy</button>` : ''}<button class="btn sm" id="out">${ic('logout')}Sign out</button></div></div>
      <div class="toolbar cc-bar1"><label class="cc-proj">${ic('folder')}<select id="proj">${st.projects.map((p) => `<option value="${esc(p.key)}" ${p.key === project ? 'selected' : ''}>${esc(p.name)} (${esc(p.kind)})</option>`).join('')
        || '<option value="">No websites yet</option>'}</select></label>
        <div class="tabs cc-tabs"><button data-tab="chat" class="on">${ic('inbox')}Chat</button><button data-tab="term">${ic('term')}Terminal</button><button data-tab="hist">${ic('clock')}History</button></div></div>
      <div data-pane="chat"><div class="cc-quick">${QUICK.map(([i, l], n) => `<button class="cc-chip" data-q="${n}" ${QUICK[n][2] === 'edit' && !st.can_edit ? 'hidden' : ''}>${ic(i)}${l}</button>`).join('')}</div>
        <div class="card cc-log" id="log"></div>
        <div class="card cc-input"><textarea id="msg" rows="3" placeholder="Ask Claude about this project, or tell it what to change…  (Ctrl+Enter to send)">${esc(prefill)}</textarea>
          <div class="cc-row"><div class="pills" id="modes"><button data-mode="ask" class="on" title="Claude reads the code and answers, but changes nothing">${ic('eye')}Ask only</button>
            ${st.can_edit ? `<button data-mode="edit" title="Claude may create and edit files in this project">${ic('code')}Edit files</button>` : ''}</div>
            ${modelSel('model')}
            <label class="chk cc-opt"><input type="checkbox" id="logs"> Include error logs</label>
            ${st.can_bash ? '<label class="chk cc-opt cc-bash" hidden><input type="checkbox" id="bash"> Let Claude run commands</label>' : ''}
            ${st.admin ? '<label class="chk cc-opt"><input type="checkbox" id="secret" checked> Keep passwords private</label>' : ''}
            <span class="sp"></span>
            <button class="btn sm" id="new">${ic('plus')}New chat</button><button class="btn primary" id="send">${ic('forward')}Send</button></div></div></div>
      <div data-pane="term" hidden><div class="toolbar"><button class="btn primary" id="tnew">${ic('play')}Start Claude Code</button><button class="btn" id="tcont">${ic('refresh')}Continue last conversation</button>
        ${modelSel('tmodel')}${st.admin ? '<label class="chk cc-opt"><input type="checkbox" id="tfull"> Full server access (no sandbox)</label>' : ''}
        <span class="muted" style="font-size:12px">The full interactive Claude Code in this project folder. Best on a computer.</span></div><div class="cc-term" id="term"></div></div>
      <div data-pane="hist" hidden><div class="card tbl-wrap" id="hist"></div></div>`;

    const log = $('#log', el);
    const intro = () => { log.innerHTML = `<div class="cc-empty">${ic('spark')}<b>What should Claude do?</b><span>Pick a quick action above, or type your own request. In <b>Edit files</b> mode every run saves a restore point you can undo.</span></div>`; };
    intro();
    const append = (html) => { if ($('.cc-empty', log)) log.innerHTML = ''; log.insertAdjacentHTML('beforeend', html); log.scrollTop = log.scrollHeight; };
    const busy = (on) => {
      $('#send', el).innerHTML = on ? `${ic('stop')}Stop` : `${ic('forward')}Send`;
      $('#send', el).classList.toggle('danger', on); $('#send', el).classList.toggle('primary', !on);
      log.classList.toggle('working', on);
    };
    let ctx = {};
    const poll = async () => {
      try {
        const r = await GET(`/api/claudecode/runs/${rid}?offset=${offset}`);
        offset = r.offset; if (r.session_id) sessionId = r.session_id;
        ctx = {rid, undone: r.undone, snapshot: r.snapshot};
        const html = r.events.map((e) => renderEvent(e, ctx)).join(''); if (html) append(html);
        if (r.status === 'running') { timer = setTimeout(poll, 1000); return; }
        if (r.status === 'stopped') append(`<div class="cc-done bad">${ic('stop')}Stopped</div>`);
        busy(false); rid = 0;
      } catch (e) { busy(false); rid = 0; }
    };
    const setMode = (m) => {
      mode = m; $$('[data-mode]', el).forEach((x) => x.classList.toggle('on', x.dataset.mode === m));
      if ($('.cc-bash', el)) $('.cc-bash', el).hidden = m !== 'edit';
    };
    const send = async () => {
      if (rid) { await POST(`/api/claudecode/runs/${rid}/stop`); return; }
      const prompt = $('#msg', el).value.trim(); if (!prompt) return;
      const j = await POST('/api/claudecode/ask', {project, prompt, mode, session_id: sessionId, model: $('#model', el).value,
        attach_logs: $('#logs', el).checked, allow_bash: !!($('#bash', el) && $('#bash', el).checked && mode === 'edit'),
        hide_secrets: $('#secret', el) ? $('#secret', el).checked : true});
      $('#msg', el).value = ''; $('#logs', el).checked = false; rid = (j.data || j).id; offset = 0; busy(true); poll();
    };
    $('#send', el).onclick = send;
    $('#msg', el).onkeydown = (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) send(); };
    $('#new', el).onclick = () => { if (rid) return toast('Claude is still working - press Stop first', true); sessionId = ''; intro(); };
    $$('[data-mode]', el).forEach((b) => b.onclick = () => setMode(b.dataset.mode));
    $$('[data-q]', el).forEach((b) => b.onclick = () => {
      const [, , m, text, logs] = QUICK[+b.dataset.q];
      setMode(m); $('#msg', el).value = text; $('#logs', el).checked = !!logs; $('#msg', el).focus();
    });
    $('#proj', el).onchange = (e) => {
      project = e.target.value; sessionStorage.setItem('cc-project', project);
      if (!rid) { sessionId = ''; intro(); }
      if (term) { term.close(); term = null; $('#term', el).innerHTML = ''; }
    };
    $('#out', el).onclick = async () => { if (await confirmBox('Sign out of your Claude account on this server?', 'Sign out')) { await POST('/api/claudecode/logout'); reload(); } };
    $('#notes', el).onclick = () => project ? notesModal(project, pname()) : toast('Create a website first', true);
    if (st.admin) $('#pol', el).onclick = policyModal;
    // changes card actions (diff / undo) - delegated on the whole page
    if (!el.dataset.ccBound) el.dataset.ccBound = '1', el.addEventListener('click', async (e) => {
      const d = e.target.closest('[data-diff]');
      if (d) return showDiff(d.dataset.run, d.dataset.diff);
      const u = e.target.closest('[data-undo]');
      if (u && await confirmBox('Undo every change Claude made in this run? Files Claude changed go back to how they were, and files it created are removed. Changes you made to the same files afterwards are lost.', 'Undo')) {
        const j = await POST(`/api/claudecode/runs/${u.dataset.undo}/undo`); toast(j.msg);
        u.outerHTML = '<span class="tag">Undone</span>';
      }
    });

    const startTerm = (q) => {
      if (!project) return toast('Create a website first', true);
      if (term) term.close(); $('#term', el).innerHTML = '';
      term = openTerm($('#term', el), {project, model: $('#tmodel', el).value, full: $('#tfull', el)?.checked ? '1' : '', ...q});
    };
    $('#tnew', el).onclick = () => startTerm({});
    $('#tcont', el).onclick = () => startTerm({continue: '1'});

    const hist = async () => {
      const s = await GET('/api/claudecode/');
      const runs = s.runs;
      $('#hist', el).innerHTML = runs.length ? `<table><tr><th>Request</th><th>Project</th><th>Mode</th><th>Files</th><th>Status</th><th>When</th><th></th></tr>${runs.map((r) => `<tr>
        <td class="wrap">${esc(r.prompt.slice(0, 140))}</td><td>${esc(r.project_name)}</td><td><span class="tag ${r.mode === 'edit' ? 'warn' : 'blue'}">${r.mode === 'edit' ? 'Edit files' : 'Ask only'}</span></td>
        <td class="num">${r.changed ? `${r.changed}${r.undone ? ' (undone)' : ''}` : '-'}</td>
        <td>${pill(r.status === 'done', r.status === 'done' ? 'Done' : esc(r.status), esc(r.status))}</td><td class="num">${fmtTime(r.created)}</td>
        <td class="acts"><button class="link" data-open="${r.id}">Open</button><a class="link" href="/api/claudecode/runs/${r.id}/export">Export</a><button class="link red" data-del="${r.id}">Delete</button></td></tr>`).join('')}</table>`
        : empty('clock', 'No conversations yet');
    };
    $('#hist', el).onclick = async (e) => {
      const b = e.target.closest('[data-open],[data-del]'); if (!b) return;
      if (b.dataset.del) { if (await confirmBox('Delete this conversation and its restore point?', 'Delete')) { await POST(`/api/claudecode/runs/${b.dataset.del}/delete`); hist(); } return; }
      if (rid) return toast('Claude is still working - press Stop first', true);
      const r = await GET(`/api/claudecode/runs/${b.dataset.open}?offset=0`);
      project = r.project; $('#proj', el).value = project; sessionId = r.session_id || '';
      const c = {rid: +b.dataset.open, undone: r.undone, snapshot: r.snapshot};
      log.innerHTML = ''; append(r.events.map((ev) => renderEvent(ev, c)).join('') || '');
      append(`<div class="cc-note">${ic('refresh')}Send a message to continue this conversation</div>`);
      $('[data-tab=chat]', el).click();
      if (r.status === 'running') { rid = +b.dataset.open; offset = r.offset; busy(true); poll(); }
    };

    $$('.cc-tabs [data-tab]', el).forEach((b) => b.onclick = () => {
      $$('.cc-tabs [data-tab]', el).forEach((x) => x.classList.toggle('on', x === b));
      $$('[data-pane]', el).forEach((p) => { p.hidden = p.dataset.pane !== b.dataset.tab; });
      if (b.dataset.tab === 'hist') hist();
      if (b.dataset.tab === 'term' && term) term.fit();
    });
    onLeave(() => { clearTimeout(timer); if (term) term.close(); });
    if (prefill) { setMode(st.can_edit ? 'edit' : 'ask'); $('#msg', el).focus(); }
    const live = st.runs.find((r) => r.status === 'running');
    if (live) { rid = live.id; project = live.project; $('#proj', el).value = project; log.innerHTML = ''; offset = 0; busy(true); poll(); }
  }

  EC.page({key: 'claude', crumb: 'Claude Code', heading: 'Code with <em>Claude.</em>', sub: 'Sign in with your Claude account and let Claude work on your website code, safely',
    icon: 'spark', section: 'Hosting', after: 'installer', view});

  EC.siteTab({key: 'claude', label: 'Claude Code', render: async (c, site) => {
    c.innerHTML = `<div class="hero-note">${ic('spark')}<div><b>Work on ${esc(site.domain)} with Claude</b><br>
      <span class="muted">Ask Claude to explain this site, fix a bug or change the design. Claude works only in <code>${esc(site.root)}</code> using your own Claude account, and every edit can be undone.</span></div></div>
      <div class="toolbar" style="margin-top:12px"><button class="btn primary" data-go="chat">${ic('inbox')}Open Claude chat</button><button class="btn" data-go="fix">${ic('alert')}Fix errors from the logs</button><button class="btn" data-go="term">${ic('term')}Open Claude terminal</button></div>`;
    c.onclick = (e) => {
      const b = e.target.closest('[data-go]'); if (!b) return;
      sessionStorage.setItem('cc-project', `site:${site.id}`);
      if (b.dataset.go === 'fix') sessionStorage.setItem('cc-prefill', QUICK[2][3]);
      $$('.modal-bg').forEach((m) => m.remove());
      location.hash = 'claude';
      if (b.dataset.go === 'term') setTimeout(() => { const t = $('.cc-tabs [data-tab=term]'); if (t) t.click(); }, 600);
      if (b.dataset.go === 'fix') setTimeout(() => { const l = $('#logs'); if (l) l.checked = true; }, 600);
    };
  }});
  EC.create('spark', 'Ask Claude', () => { location.hash = 'claude'; });
})();
