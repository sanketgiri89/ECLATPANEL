/* Claude Code: a desktop-style chat with the real `claude` CLI on the server, signed in with the user's own Claude account.
   Sessions list, live streaming (WebSocket /ws/claude-chat, polling fallback), markdown, thinking, tool cards with diffs,
   todo list, model / effort / permission mode pickers, @file mentions, image attachments, slash commands,
   per-turn Changes review (accept / revert all / revert one file), code Review, project notes, admin policy, terminal. */
'use strict';
(() => {
  EC.icon('spark', '<path d="M12 3c.4 3.9 2.1 5.6 6 6-3.9.4-5.6 2.1-6 6-.4-3.9-2.1-5.6-6-6 3.9-.4 5.6-2.1 6-6z"/><path d="M19 15c.2 1.6.9 2.3 2.5 2.5-1.6.2-2.3.9-2.5 2.5-.2-1.6-.9-2.3-2.5-2.5 1.6-.2 2.3-.9 2.5-2.5z"/>');
  EC.icon('undo', '<path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>');
  EC.icon('image', '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/>');
  EC.icon('at', '<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/>');
  EC.icon('x', '<path d="M18 6 6 18M6 6l12 12"/>');
  EC.icon('panel', '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>');
  EC.icon('brain', '<path d="M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V5a2 2 0 0 0-3-1z"/><path d="M15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1"/>');
  EC.icon('sliders', '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>');
  EC.icon('send', '<path d="M12 19V5M5 12l7-7 7 7"/>');
  EC.icon('copy', '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>');

  const API = '/api/claudecode';
  const wsUrl = (path, q) => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${path}?${new URLSearchParams(q)}`;
  const ANSI = /\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)/g;
  const MODELS = [['', 'Default model'], ['opus', 'Opus'], ['sonnet', 'Sonnet'], ['haiku', 'Haiku']];
  const EFFORTS = [['', 'Auto effort'], ['low', 'Low effort'], ['medium', 'Medium effort'], ['high', 'High effort'], ['max', 'Max effort']];
  const MODES = {
    default: ['Ask before edits', 'Review after: Claude edits, then you accept or revert each file', 'eye'],
    acceptEdits: ['Auto-accept edits', 'Claude edits files directly (still undoable)', 'code'],
    plan: ['Plan mode', 'Read only: Claude explores and plans, changes nothing', 'list'],
    bypass: ['Bypass permissions', 'Admin only: every tool allowed except the blocked commands', 'alert'],
  };
  const SLASH = [
    ['review', 'Review the changes in this chat (or the whole project)', 'eye'],
    ['init', 'Create or improve CLAUDE.md for this project', 'file'],
    ['compact', 'Summarize and continue in a fresh chat', 'archive'],
    ['clear', 'Start a new chat', 'plus'],
    ['model', 'Switch model: /model opus | sonnet | haiku | default', 'cpu'],
    ['effort', 'Set effort: /effort low | medium | high | max | auto', 'brain'],
    ['cost', 'Show cost and tokens of this chat', 'activity'],
    ['help', 'List the commands', 'info'],
  ];
  const QUICK = [
    ['eye', 'Explain this project', 'plan', 'Explain how this project is built: the main files, how pages are served, and anything I should know before changing it.'],
    ['shield', 'Find security problems', 'plan', 'Review this project for security problems (SQL injection, XSS, file upload holes, exposed secrets, outdated libraries). List each problem with the file, the risk and how to fix it.'],
    ['alert', 'Fix errors from the logs', 'default', 'My website has errors. Read the error log lines below, find the cause in the code and fix it. Explain what you changed.', true],
    ['bolt', 'Make it faster', 'default', 'Make this website load faster: optimise image references, caching headers in code, slow database queries and heavy scripts. Explain every change.'],
    ['grid', 'Make it phone friendly', 'default', 'Make this website look and work well on phones. Fix layout, font sizes, menus and tap targets. Explain every change.'],
  ];
  const TOOL_IC = {Read: 'eye', Edit: 'code', MultiEdit: 'code', Write: 'file', NotebookEdit: 'code', Bash: 'term', BashOutput: 'term', Glob: 'search', Grep: 'search', LS: 'folder',
    WebFetch: 'globe', WebSearch: 'globe', TodoWrite: 'list', Task: 'users', ExitPlanMode: 'check'};
  const store = {get: (k, d = '') => { try { return localStorage.getItem(k) ?? d; } catch (e) { return d; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } }};
  const sel = (id, opts, val) => `<select id="${id}" class="cc-sel">${opts.map(([v, l]) => `<option value="${v}" ${v === val ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;

  // ---------------------------------------------------------------- markdown (safe: everything is escaped first)
  function inline(s) {
    const codes = [];
    let h = esc(s).replace(/`([^`\n]+)`/g, (m, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    h = h.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+|mailto:[^\s)]+)\)/g, (m, t, u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${t}</a>`)
      .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>').replace(/__([^_\n]+)__/g, '<b>$1</b>')
      .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, '$1<i>$2</i>').replace(/(^|[^_\w])_([^_\n]+)_(?!\w)/g, '$1<i>$2</i>')
      .replace(/~~([^~\n]+)~~/g, '<s>$1</s>');
    return h.replace(/\u0000(\d+)\u0000/g, (m, i) => `<code>${codes[+i]}</code>`);
  }
  function mdBlocks(text) {
    const lines = text.split('\n'), out = [];
    let i = 0, para = [];
    const flush = () => { if (para.length) { out.push(`<p>${para.map(inline).join('<br>')}</p>`); para = []; } };
    while (i < lines.length) {
      const l = lines[i];
      let m;
      if (!l.trim()) { flush(); i++; continue; }
      if ((m = l.match(/^(#{1,6})\s+(.*)$/))) { flush(); const n = Math.min(6, m[1].length + 2); out.push(`<h${n}>${inline(m[2])}</h${n}>`); i++; continue; }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { flush(); out.push('<hr>'); i++; continue; }
      if (/^\s*>/.test(l)) { flush(); const q = []; while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, '')); out.push(`<blockquote>${mdBlocks(q.join('\n'))}</blockquote>`); continue; }
      if (l.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1])) {
        flush();
        const cells = (r) => r.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
        const head = cells(l); i += 2; const rows = [];
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(cells(lines[i++]));
        out.push(`<div class="cc-tbl"><table><tr>${head.map((c) => `<th>${inline(c)}</th>`).join('')}</tr>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join('')}</tr>`).join('')}</table></div>`);
        continue;
      }
      if (/^\s*([-*+]|\d+[.)])\s+/.test(l)) {
        flush();
        const ordered = /^\s*\d/.test(l), items = [];
        while (i < lines.length && (m = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/)) && (m[1].length >= 2 || /^\d/.test(m[2]) === ordered)) {
          let body = m[3];
          const task = body.match(/^\[([ xX])\]\s+(.*)$/);
          body = task ? `<span class="cc-task ${task[1] === ' ' ? '' : 'on'}"></span>${inline(task[2])}` : inline(body);
          items.push(`<li class="${m[1].length >= 2 ? 'sub' : ''}">${body}</li>`); i++;
          while (i < lines.length && lines[i].trim() && /^\s{2,}\S/.test(lines[i]) && !/^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) items[items.length - 1] = items[items.length - 1].replace(/<\/li>$/, `<br>${inline(lines[i++].trim())}</li>`);
        }
        out.push(ordered ? `<ol>${items.join('')}</ol>` : `<ul>${items.join('')}</ul>`);
        continue;
      }
      para.push(l); i++;
    }
    flush();
    return out.join('');
  }
  function md(src) {
    const s = String(src || '').replace(/\r\n/g, '\n');
    const out = [];
    const re = /```([^\n`]*)\n?([\s\S]*?)(?:```|$)/g;
    let last = 0, m;
    while ((m = re.exec(s))) {
      if (m.index > last) out.push(mdBlocks(s.slice(last, m.index)));
      const lang = m[1].trim().slice(0, 20);
      out.push(`<div class="cc-codeb"><div class="cc-codeh"><span>${esc(lang || 'code')}</span><button class="cc-copy" data-copy title="Copy">${ic('copy')}Copy</button></div><pre><code>${esc(m[2].replace(/\n$/, ''))}</code></pre></div>`);
      last = re.lastIndex;
      if (m[0].length === 0) break;
    }
    if (last < s.length) out.push(mdBlocks(s.slice(last)));
    return out.join('');
  }

  // ---------------------------------------------------------------- line diff (LCS for small inputs)
  function lineDiff(a, b) {
    const A = String(a || '').split('\n'), B = String(b || '').split('\n');
    if (!a) return B.map((l) => ['a', l]);
    if (A.length * B.length > 90000) return [...A.map((l) => ['d', l]), ...B.map((l) => ['a', l])];
    const n = A.length, m = B.length, T = Array.from({length: n + 1}, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) T[i][j] = A[i] === B[j] ? T[i + 1][j + 1] + 1 : Math.max(T[i + 1][j], T[i][j + 1]);
    const out = []; let i = 0, j = 0;
    while (i < n && j < m) { if (A[i] === B[j]) { out.push(['', A[i]]); i++; j++; } else if (T[i + 1][j] >= T[i][j + 1]) out.push(['d', A[i++]]); else out.push(['a', B[j++]]); }
    while (i < n) out.push(['d', A[i++]]);
    while (j < m) out.push(['a', B[j++]]);
    return out;
  }
  const diffHtml = (rows, max = 80) => `<pre class="cc-diff">${rows.slice(0, max).map(([k, l]) => `<span class="${k}">${k === 'a' ? '+' : k === 'd' ? '-' : ' '} ${esc(l)}</span>`).join('')}${rows.length > max ? `<span class="h">... ${rows.length - max} more lines</span>` : ''}</pre>`;
  const unifiedHtml = (text) => `<pre class="cc-diff">${(text || '(no differences)').split('\n').map((l) => `<span class="${l.startsWith('+++') || l.startsWith('---') || l.startsWith('@@') ? 'h' : l[0] === '+' ? 'a' : l[0] === '-' ? 'd' : ''}">${esc(l)}</span>`).join('')}</pre>`;

  // ---------------------------------------------------------------- terminal (xterm over WebSocket)
  function openTerm(box, q, {onUrl, onClose} = {}) {
    if (!window.Terminal) { box.innerHTML = '<p class="muted" style="padding:12px">Terminal library failed to load (no internet access to cdn.jsdelivr.net?).</p>'; return {send() {}, close() {}, fit() {}}; }
    const term = new Terminal({cursorBlink: true, fontSize: 13, fontFamily: '"JetBrains Mono", ui-monospace, Consolas, monospace',
      theme: {background: '#050507', cursor: '#ff4d4d', selectionBackground: '#3d0000'}});
    const fit = new FitAddon.FitAddon(); term.loadAddon(fit); term.open(box);
    try { fit.fit(); } catch (e) { /* hidden */ }
    const ws = new WebSocket(wsUrl('/ws/claude', q));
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

  window.ccLoginModal = (d) => loginModal(d);
  function loginModal(done) {
    const m = modal({title: 'Sign in with Claude', wide: true, footer: false, body: `
      <ol class="cc-steps"><li>Press <b>Open Claude sign-in</b> when it appears and approve access with your Claude account (Pro, Max, Team or Enterprise).</li>
        <li>Copy the code Claude shows you.</li><li>Paste it below and press <b>Send code</b>.</li></ol>
      <div class="cc-url" hidden><a class="btn primary" target="_blank" rel="noopener noreferrer">${ic('arrow')}Open Claude sign-in</a><button class="btn sm" data-copyl>Copy link</button></div>
      <div class="cc-term cc-term-sm"></div>
      <div class="cc-paste"><input placeholder="Paste the code from Claude" autocomplete="off" spellcheck="false"><button class="btn primary" data-send>Send code</button></div>
      <p class="muted" style="margin:8px 0 0;font-size:12px">${ic('lock')} The sign-in is saved on this server for your panel account only. Your websites can't read it.</p>`});
    let link = '';
    const t = openTerm($('.cc-term', m.root), {action: 'login'}, {
      onUrl: (u) => { link = u; const w = $('.cc-url', m.root); w.hidden = false; $('a', w).href = u; },
      onClose: () => setTimeout(() => { if (document.body.contains(m.root)) m.close(); }, 1200)});
    $('[data-copyl]', m.root).onclick = () => copy(link);
    const inp = $('.cc-paste input', m.root);
    const sendCode = () => { if (!inp.value.trim()) return; t.send(inp.value.trim()); setTimeout(() => t.send('\r'), 80); inp.value = ''; };
    $('[data-send]', m.root).onclick = sendCode;
    inp.onkeydown = (e) => { if (e.key === 'Enter') sendCode(); };
    m.onClose = () => { t.close(); done && done(); };
  }

  // ---------------------------------------------------------------- admin policy / notes
  async function policyModal() {
    const p = await GET(`${API}/policy`);
    const chk = (k, l, h) => `<label class="chk"><input type="checkbox" name="${k}" ${p[k] ? 'checked' : ''}> <span><b>${l}</b><br><small class="muted">${h}</small></span></label>`;
    modal({title: 'Claude Code policy', wide: true, okText: 'Save policy', body: `
      <div class="cc-pol">${chk('sandbox', 'Sandbox every run', 'Only the chosen project folder is writable; the rest of the server is read-only and private. Always on for customers.')}
      ${chk('snapshots', 'Restore points', 'Save the project before every editing run so it can be reviewed and undone. Always on in "Ask before edits".')}
      ${chk('customer_edit', 'Customers may let Claude edit files', 'When off, customers only get Plan mode (read only).')}
      ${chk('customer_bash', 'Customers may let Claude run commands', 'Commands run as the customer inside the sandbox. Dangerous commands (sudo, ssh, systemctl...) are always blocked.')}
      ${chk('web_tools', 'Allow web search and web pages', 'Claude may look things up online.')}
      ${chk('hide_secrets', 'Keep passwords private', 'Claude can never read or edit .env files, wp-config.php, keys and other secret files of customers.')}
      ${chk('allow_bypass', 'Allow "Bypass permissions" for the administrator', 'Shows the bypass mode to the admin only. Runs still stay inside the sandbox and the blocked-command list.')}</div>
      <div class="row3"><label>Turns per request<input name="max_turns" type="number" min="1" max="500" value="${p.max_turns}"></label>
        <label>Time limit (minutes)<input name="timeout_min" type="number" min="1" max="240" value="${p.timeout_min}"></label>
        <label>Requests per customer per day<input name="daily_runs" type="number" min="0" value="${p.daily_runs}"></label>
        <label>RAM per run (MB)<input name="mem_mb" type="number" min="256" value="${p.mem_mb}"></label>
        <label>CPU cores per run<input name="cpu" type="number" min="0.1" step="0.1" value="${p.cpu}"></label></div>
      <p class="muted" style="margin:0;font-size:12px">A hosting plan can set its own daily request limit; 0 means this server-wide number is used.</p>`,
    onOk: async (r) => { const j = await POST(`${API}/policy`, formData(r)); toast(j.msg); }});
  }

  async function notesModal(project, name) {
    const n = await GET(`${API}/notes?project=${encodeURIComponent(project)}`);
    modal({title: `Project notes: ${name}`, wide: true, okText: 'Save notes', body: `
      <p class="muted" style="margin-top:0">Claude reads these notes (the <code>CLAUDE.md</code> file in the project) at the start of every conversation. Describe the project, coding rules, and things Claude must never change. Tip: type <code>/init</code> in the chat to let Claude write it.</p>
      <textarea class="code" name="text" rows="16" placeholder="# About this site&#10;- Built with Laravel 11, PHP 8.3&#10;- Never edit files in /public/uploads">${esc(n.text)}</textarea>`,
    onOk: async (r) => { const j = await POST(`${API}/notes`, {project, text: $('textarea', r).value}); toast(j.msg); }});
  }

  // ---------------------------------------------------------------- tool cards
  const rel = (p, cwd) => { p = String(p || ''); return cwd && p.startsWith(cwd + '/') ? p.slice(cwd.length + 1) : cwd && p.startsWith(cwd + '\\') ? p.slice(cwd.length + 1) : p; };
  function todoHtml(todos) {
    const done = todos.filter((t) => t.status === 'completed').length;
    return `<div class="cc-todos"><div class="cc-todos-h">${ic('list')}<b>Tasks</b><span class="muted">${done} of ${todos.length} done</span></div>
      ${todos.map((t) => `<div class="cc-todo ${esc(t.status)}"><span class="cc-tick">${t.status === 'completed' ? ic('check') : ''}</span><span>${esc(t.status === 'in_progress' ? (t.activeForm || t.content) : t.content)}</span></div>`).join('')}</div>`;
  }
  function toolCard(b, cwd) {
    const i = b.input || {}, name = b.name || 'Tool';
    const file = i.file_path || i.notebook_path || i.path || '';
    let arg = '', body = '', open = false;
    switch (name) {
      case 'Read': arg = rel(file, cwd) + (i.offset ? ` (from line ${i.offset})` : ''); break;
      case 'Edit': arg = rel(file, cwd); body = diffHtml(lineDiff(i.old_string, i.new_string)); open = true; break;
      case 'MultiEdit': arg = rel(file, cwd); body = (i.edits || []).map((e) => diffHtml(lineDiff(e.old_string, e.new_string), 40)).join(''); open = true; break;
      case 'Write': arg = rel(file, cwd); body = diffHtml(lineDiff('', i.content), 40); open = true; break;
      case 'Bash': arg = i.description || i.command; body = `<pre class="cc-cmd">$ ${esc(i.command || '')}</pre>`; open = true; break;
      case 'Grep': arg = `${i.pattern || ''}${i.path ? ' in ' + rel(i.path, cwd) : ''}${i.glob ? ' (' + i.glob + ')' : ''}`; break;
      case 'Glob': arg = i.pattern || ''; break;
      case 'WebFetch': arg = i.url || ''; break;
      case 'WebSearch': arg = i.query || ''; break;
      case 'Task': arg = i.description || ''; body = i.prompt ? `<div class="cc-tnote">${esc(String(i.prompt).slice(0, 600))}</div>` : ''; break;
      case 'ExitPlanMode': arg = 'Plan ready'; body = `<div class="cc-md">${md(i.plan || '')}</div>`; open = true; break;
      default: arg = file ? rel(file, cwd) : ''; body = `<pre class="cc-out">${esc(JSON.stringify(i, null, 2).slice(0, 2000))}</pre>`;
    }
    return `<details class="cc-tool pend" data-tool="${esc(b.id || '')}" data-name="${esc(name)}" ${open ? 'open' : ''}>
      <summary>${ic(TOOL_IC[name] || 'bolt')}<b>${esc(name)}</b><code>${esc(String(arg).slice(0, 200))}</code><span class="cc-tst"></span></summary>
      <div class="cc-tbody">${body}<div class="cc-tres"></div></div></details>`;
  }
  function fillResult(card, r) {
    if (!card) return;
    card.classList.remove('pend');
    card.classList.toggle('err', !!r.is_error);
    const name = card.dataset.name, txt = String(r.content || ''), box = $('.cc-tres', card);
    const lines = txt ? txt.split('\n').length : 0;
    if (r.is_error) { box.innerHTML = `<pre class="cc-out bad">${esc(txt.slice(0, 3000))}</pre>`; card.open = true; return; }
    if (name === 'Read') { $('.cc-tst', card).textContent = `${lines} lines`; return; }
    if (['Edit', 'MultiEdit', 'Write', 'TodoWrite'].includes(name)) return;
    if (['Grep', 'Glob'].includes(name)) $('.cc-tst', card).textContent = txt.trim() ? `${lines} result${lines === 1 ? '' : 's'}` : 'no results';
    if (txt.trim()) box.innerHTML = `<pre class="cc-out">${esc(txt.slice(0, 4000))}</pre>`;
  }

  // ---------------------------------------------------------------- changes (review) card
  function changesCard(rid, ch, meta = {}) {
    if (!ch || !ch.total) return `<div class="cc-note">${ic('check')}No files were changed</div>`;
    const reverted = new Set(meta.reverted || []), undone = meta.undone, snap = meta.snapshot !== false;
    const review = undone ? 'reverted' : (meta.review || ch.review || '');
    const tag = review === 'pending' ? '<span class="tag warn">Needs review</span>' : review === 'accepted' ? '<span class="tag ok">Accepted</span>' : review === 'reverted' ? '<span class="tag bad">Reverted</span>' : '';
    const row = (k, l, cls) => (ch[k] || []).map((f) => {
      const gone = undone || reverted.has(f);
      return `<div class="cc-frow ${gone ? 'gone' : ''}" data-path="${esc(f)}"><span class="tag ${gone ? '' : cls}">${gone ? 'Reverted' : l}</span><code title="${esc(f)}">${esc(f)}</code>
        ${snap ? `<button class="cc-mini" data-diffp>${ic('eye')}<span>Diff</span></button>${gone ? '' : `<button class="cc-mini" data-revf title="Put this file back as it was">${ic('undo')}<span>Revert</span></button>`}` : ''}</div><div class="cc-fdiff" hidden></div>`;
    }).join('');
    return `<div class="cc-changes ${review}" data-run="${rid}"><div class="cc-ch-h">${ic('file')}<b>${ch.total} file${ch.total === 1 ? '' : 's'} changed</b>${tag}<span class="sp"></span>
      ${snap && !undone && review !== 'reverted' ? `${review === 'pending' ? `<button class="btn sm primary" data-acc>${ic('check')}Accept all</button>` : ''}<button class="btn sm" data-revall>${ic('undo')}Revert all</button>` : ''}</div>
      ${row('added', 'New', 'ok')}${row('changed', 'Changed', 'warn')}${row('deleted', 'Deleted', 'bad')}</div>`;
  }

  // ---------------------------------------------------------------- page
  async function view(el) {
    let st;
    try { st = await GET(`${API}/`); } catch (e) { el.innerHTML = `<div class="card">${empty('spark', esc(e.message || 'Claude Code is not available'))}</div>`; return; }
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
          <div>${ic('eye')}<b>Review every change</b><small>Accept or revert each file Claude touched</small></div>
          <div>${ic('lock')}<b>Sandboxed</b><small>Claude can only touch the project you choose</small></div>
          <div>${ic('term')}<b>Full terminal</b><small>The complete Claude Code on your server</small></div></div></div>`;
      $('#login', el).onclick = () => loginModal(reload);
      if (st.admin) $('#pol', el).onclick = policyModal;
      return;
    }

    // ---- state
    const pre = sessionStorage.getItem('cc-project');
    const prefill = sessionStorage.getItem('cc-prefill') || ''; sessionStorage.removeItem('cc-prefill');
    const preLogs = sessionStorage.getItem('cc-logs') === '1'; sessionStorage.removeItem('cc-logs');
    let project = st.projects.find((p) => p.key === pre) ? pre : (st.projects[0] || {}).key || '';
    let chatId = 0, chats = [], term = null, today = st.today;
    let files = [], images = [], logsOn = preLogs, bashOn = false, secretOn = true;
    const live = new Map();   // run id -> {ws, timer, turn}
    const touch = matchMedia('(pointer: coarse)').matches;
    const pick = (k, list, d) => { const v = store.get(k, d); return list.includes(v) ? v : d; };
    let mode = pick('cc-mode', st.modes, st.modes.includes('default') ? 'default' : 'plan');
    const pname = () => (st.projects.find((p) => p.key === project) || {}).name || '';
    const who = st.auth.email || 'your Claude account';
    const usage = () => st.limit ? `${today} of ${st.limit} requests used today` : `${today} request${today === 1 ? '' : 's'} today`;

    el.innerHTML = `<div class="card cc-head"><div class="cc-who"><span class="cc-ic">${ic('spark')}</span><div><b>Signed in as ${esc(who)}</b>
        <small><span>${esc(st.auth.plan || (st.auth.method === 'claude.ai' ? 'Claude subscription' : st.auth.method || ''))}</span> &middot; <span id="usage">${esc(usage())}</span>${st.demo ? ' &middot; demo mode' : ''}${st.cli_version && !st.demo ? ` &middot; ${esc(st.cli_version)}` : ''}</small></div></div>
        <div class="cc-hacts">${st.sandbox ? `<span class="tag ok" title="Claude can only write inside the chosen project folder">${ic('lock')}Sandboxed</span>` : '<span class="tag warn">Sandbox off</span>'}
        <button class="btn sm" id="notes">${ic('file')}Project notes</button>${st.admin ? `<button class="btn sm" id="pol">${ic('shield')}Policy</button>` : ''}<button class="btn sm" id="out">${ic('logout')}Sign out</button></div></div>
      <div class="toolbar cc-bar1"><label class="cc-proj">${ic('folder')}<select id="proj" aria-label="Project">${st.projects.map((p) => `<option value="${esc(p.key)}" ${p.key === project ? 'selected' : ''}>${esc(p.name)} (${esc(p.kind)})</option>`).join('')
        || '<option value="">No websites yet</option>'}</select></label>
        <div class="tabs cc-tabs"><button data-tab="chat" class="on">${ic('inbox')}Chat</button><button data-tab="term">${ic('term')}Terminal</button></div></div>
      <div data-pane="chat" class="cc-app" id="app">
        <aside class="cc-side" id="cc-side">
          <div class="cc-side-h"><button class="btn primary sm" id="newchat">${ic('plus')}New chat</button><button class="cc-ib cc-only-narrow" id="sideclose" aria-label="Close chats">${ic('x')}</button></div>
          <input type="search" id="chatq" class="cc-search" placeholder="Search chats" aria-label="Search chats">
          <div class="cc-chats" id="chats"></div>
        </aside>
        <div class="cc-scrim" id="scrim"></div>
        <section class="cc-main" id="drop">
          <div class="cc-top"><button class="cc-ib" id="sidebtn" title="Chats" aria-label="Show chats">${ic('panel')}</button>
            <div class="cc-ttl"><b id="title">New chat</b><small id="meta" class="muted"></small></div>
            <button class="btn sm cc-chbtn" id="chbtn" hidden>${ic('file')}<span></span></button>
            <button class="btn sm" id="revbtn" title="Ask Claude to review the changes (read only)">${ic('eye')}<span>Review</span></button>
            <div class="cc-more"><button class="cc-ib" id="morebtn" aria-label="Chat actions">${ic('menu')}</button>
              <div class="cc-menu" id="moremenu" hidden><button data-act="rename">${ic('tag')}Rename</button><button data-act="export">${ic('down')}Export as Markdown</button><button data-act="cost">${ic('activity')}Cost and tokens</button><button data-act="delete" class="red">${ic('trash')}Delete chat</button></div></div></div>
          <div class="cc-log" id="log" aria-live="polite"></div>
          <div class="cc-pinned" id="pinned" hidden></div>
          <div class="cc-composer" id="composer">
            <div class="cc-pop" id="pop" hidden role="listbox"></div>
            <div class="cc-chips" id="chips"></div>
            <textarea id="msg" rows="2" placeholder="Ask Claude to do something...  @ adds a file, / shows commands" aria-label="Message">${esc(prefill)}</textarea>
            <div class="cc-crow">
              <button class="cc-ib" id="imgbtn" title="Attach images (or paste / drop them)" aria-label="Attach images">${ic('image')}</button>
              <button class="cc-ib" id="atbtn" title="Add a file from the project" aria-label="Add file">${ic('at')}</button>
              <div class="cc-more"><button class="cc-ib" id="optbtn" title="Options" aria-label="Options">${ic('sliders')}</button>
                <div class="cc-menu up" id="optmenu" hidden>
                  <label class="chk"><input type="checkbox" id="o-logs" ${logsOn ? 'checked' : ''}> Attach error logs</label>
                  ${st.can_bash ? '<label class="chk"><input type="checkbox" id="o-bash"> Let Claude run commands</label>' : ''}
                  ${st.admin ? '<label class="chk"><input type="checkbox" id="o-secret" checked> Keep passwords private</label>' : ''}
                  <div class="cc-quick">${QUICK.map(([i, l], n) => `<button data-q="${n}" ${QUICK[n][2] !== 'plan' && !st.can_edit ? 'hidden' : ''}>${ic(i)}${l}</button>`).join('')}</div>
                </div></div>
              ${sel('mode', st.modes.map((m) => [m, MODES[m][0]]), mode)}
              ${sel('model', MODELS, pick('cc-model', MODELS.map((x) => x[0]), ''))}
              ${sel('effort', EFFORTS, pick('cc-effort', EFFORTS.map((x) => x[0]), ''))}
              <span class="sp"></span>
              <button class="cc-send" id="send" title="Send (Enter)" aria-label="Send">${ic('send')}</button>
            </div>
            <div class="cc-hint" id="hint"></div>
            <input type="file" id="imgfile" accept="image/png,image/jpeg,image/gif,image/webp" multiple hidden>
          </div>
        </section>
      </div>
      <div data-pane="term" hidden><div class="toolbar"><button class="btn primary" id="tnew">${ic('play')}Start Claude Code</button><button class="btn" id="tcont">${ic('refresh')}Continue last conversation</button>
        ${sel('tmodel', MODELS, '')}${st.admin ? '<label class="chk cc-opt"><input type="checkbox" id="tfull"> Full server access (no sandbox)</label>' : ''}
        <span class="muted" style="font-size:12px">The full interactive Claude Code in this project folder. Best on a computer.</span></div><div class="cc-term" id="term"></div></div>`;

    const log = $('#log', el), msg = $('#msg', el), pop = $('#pop', el), app = $('#app', el);
    const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 160;
    const scroll = (force) => { if (force || nearBottom()) log.scrollTop = log.scrollHeight; };
    const runningHere = () => [...live.values()].find((x) => x.chat === chatId);

    // ---- composer helpers
    const setHint = () => {
      const m = MODES[mode];
      $('#hint', el).innerHTML = `${ic(m[2])}<span>${esc(m[1])}${st.effort_native || !$('#effort', el).value ? '' : ' &middot; effort sets the thinking budget'}</span>`;
    };
    setHint();
    const autosize = () => { msg.style.height = 'auto'; msg.style.height = Math.min(msg.scrollHeight, 260) + 'px'; };
    msg.addEventListener('input', autosize);
    const renderChips = () => {
      $('#chips', el).innerHTML = [
        ...files.map((f, n) => `<span class="cc-chip">${ic(f.endsWith('/') ? 'folder' : 'file')}<span>${esc(f)}</span><button data-rmf="${n}" aria-label="Remove">${ic('x')}</button></span>`),
        ...images.map((im, n) => `<span class="cc-chip img ${im.id ? '' : 'up'}"><img src="${im.url}" alt=""><span>${esc(im.name)}</span><button data-rmi="${n}" aria-label="Remove">${ic('x')}</button></span>`),
        logsOn ? `<span class="cc-chip">${ic('list')}<span>Error logs</span><button data-rml aria-label="Remove">${ic('x')}</button></span>` : '',
      ].join('');
    };
    renderChips();
    $('#chips', el).onclick = async (e) => {
      const f = e.target.closest('[data-rmf]'), i = e.target.closest('[data-rmi]'), l = e.target.closest('[data-rml]');
      if (f) files.splice(+f.dataset.rmf, 1);
      if (i) { const im = images.splice(+i.dataset.rmi, 1)[0]; if (im) { URL.revokeObjectURL(im.url); if (im.id) POST(`${API}/upload/${im.id}/delete`).catch(() => {}); } }
      if (l) { logsOn = false; $('#o-logs', el).checked = false; }
      renderChips();
    };
    const addImages = async (list) => {
      for (const f of [...list]) {
        if (!/^image\/(png|jpeg|gif|webp)$/.test(f.type)) { toast(`${f.name || 'File'}: only PNG, JPEG, GIF and WebP images`, true); continue; }
        if (f.size > st.image_max) { toast(`${f.name}: images can be at most 5 MB`, true); continue; }
        if (images.length >= st.max_images) { toast(`At most ${st.max_images} images per message`, true); break; }
        const im = {name: f.name || 'pasted image', url: URL.createObjectURL(f), id: ''};
        images.push(im); renderChips();
        const fd = new FormData(); fd.append('file', f, im.name);
        try { const j = await api('POST', `${API}/upload`, fd, true); im.id = j.data.id; } catch (e) { images.splice(images.indexOf(im), 1); URL.revokeObjectURL(im.url); }
        renderChips();
      }
    };
    $('#imgbtn', el).onclick = () => $('#imgfile', el).click();
    $('#imgfile', el).onchange = (e) => { addImages(e.target.files); e.target.value = ''; };
    msg.addEventListener('paste', (e) => { const fl = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith('image/')); if (fl.length) { e.preventDefault(); addImages(fl); } });
    const drop = $('#drop', el);
    drop.addEventListener('dragover', (e) => { if ([...(e.dataTransfer?.types || [])].includes('Files')) { e.preventDefault(); drop.classList.add('drag'); } });
    drop.addEventListener('dragleave', (e) => { if (!drop.contains(e.relatedTarget)) drop.classList.remove('drag'); });
    drop.addEventListener('drop', (e) => { drop.classList.remove('drag'); if (e.dataTransfer?.files?.length) { e.preventDefault(); addImages(e.dataTransfer.files); } });

    // ---- @ files and / commands popup
    let popItems = [], popIdx = 0, popKind = '', popTimer = 0, popSeq = 0;
    const closePop = () => { pop.hidden = true; popItems = []; popKind = ''; };
    const drawPop = () => {
      if (!popItems.length) { pop.innerHTML = `<div class="cc-pop-empty">${popKind === 'file' ? 'No matching files' : 'No such command'}</div>`; pop.hidden = false; return; }
      pop.innerHTML = popItems.map((it, n) => `<button class="${n === popIdx ? 'on' : ''}" data-pi="${n}" role="option">${ic(it.icon)}<b>${esc(it.label)}</b>${it.sub ? `<small>${esc(it.sub)}</small>` : ''}</button>`).join('');
      pop.hidden = false;
      const on = $('.on', pop); if (on) on.scrollIntoView({block: 'nearest'});
    };
    const tokenAt = () => {
      const before = msg.value.slice(0, msg.selectionStart);
      let m = before.match(/(^|\s)@([^\s@]*)$/);
      if (m) return {kind: 'file', q: m[2], start: before.length - m[2].length - 1};
      m = before.match(/^\/(\w*)$/);
      if (m) return {kind: 'cmd', q: m[1], start: 0};
      return null;
    };
    const updatePop = () => {
      const t = tokenAt();
      if (!t) return closePop();
      popKind = t.kind;
      if (t.kind === 'cmd') {
        popItems = SLASH.filter(([c]) => c.startsWith(t.q.toLowerCase())).map(([c, d, i]) => ({label: '/' + c, sub: d, icon: i, value: c}));
        popIdx = 0; drawPop(); return;
      }
      clearTimeout(popTimer);
      popTimer = setTimeout(async () => {
        if (!project) return;
        const seq = ++popSeq;
        try {
          const r = await GET(`${API}/files?project=${encodeURIComponent(project)}&q=${encodeURIComponent(t.q)}`);
          if (seq !== popSeq || popKind !== 'file') return;
          popItems = r.files.map((f) => ({label: f, icon: f.endsWith('/') ? 'folder' : 'file', value: f})); popIdx = 0; drawPop();
        } catch (e) { closePop(); }
      }, 120);
    };
    const choosePop = (n) => {
      const it = popItems[n], t = tokenAt(); if (!it || !t) return closePop();
      const after = msg.value.slice(msg.selectionStart);
      if (t.kind === 'file') {
        if (!files.includes(it.value) && files.length < 30) files.push(it.value);
        msg.value = msg.value.slice(0, t.start) + after.replace(/^\S*/, ''); msg.selectionStart = msg.selectionEnd = t.start;
        renderChips();
        if (it.value.endsWith('/')) { /* keep browsing inside the folder */ }
      } else {
        msg.value = '/' + it.value + ' '; msg.selectionStart = msg.selectionEnd = msg.value.length;
      }
      closePop(); msg.focus(); autosize();
    };
    pop.addEventListener('mousedown', (e) => { const b = e.target.closest('[data-pi]'); if (b) { e.preventDefault(); choosePop(+b.dataset.pi); } });
    msg.addEventListener('input', updatePop);
    msg.addEventListener('click', updatePop);
    msg.addEventListener('blur', () => setTimeout(closePop, 150));
    msg.addEventListener('keydown', (e) => {
      if (!pop.hidden && popItems.length) {
        if (e.key === 'ArrowDown') { e.preventDefault(); popIdx = (popIdx + 1) % popItems.length; return drawPop(); }
        if (e.key === 'ArrowUp') { e.preventDefault(); popIdx = (popIdx + popItems.length - 1) % popItems.length; return drawPop(); }
        if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); return choosePop(popIdx); }
      }
      if (e.key === 'Escape') return closePop();
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && (!touch || e.ctrlKey || e.metaKey)) { e.preventDefault(); sendMsg(); }
    });
    $('#atbtn', el).onclick = () => {
      const p = msg.selectionStart, v = msg.value;
      const ins = (p && !/\s/.test(v[p - 1]) ? ' @' : '@');
      msg.value = v.slice(0, p) + ins + v.slice(p); msg.focus(); msg.selectionStart = msg.selectionEnd = p + ins.length; updatePop();
    };

    // ---- menus
    const toggleMenu = (btn, menu) => { const open = menu.hidden; $$('.cc-menu', el).forEach((m) => { m.hidden = true; }); menu.hidden = !open; };
    $('#optbtn', el).onclick = (e) => { e.stopPropagation(); toggleMenu(e.currentTarget, $('#optmenu', el)); };
    $('#morebtn', el).onclick = (e) => { e.stopPropagation(); toggleMenu(e.currentTarget, $('#moremenu', el)); };
    const docClick = (e) => { if (!e.target.closest('.cc-more')) $$('.cc-menu', el).forEach((m) => { m.hidden = true; }); };
    document.addEventListener('click', docClick);
    $('#o-logs', el).onchange = (e) => { logsOn = e.target.checked; renderChips(); };
    if ($('#o-bash', el)) $('#o-bash', el).onchange = (e) => { bashOn = e.target.checked; };
    if ($('#o-secret', el)) $('#o-secret', el).onchange = (e) => { secretOn = e.target.checked; };
    $$('[data-q]', el).forEach((b) => b.onclick = () => {
      const [, , m, text, logs] = QUICK[+b.dataset.q];
      if (st.modes.includes(m)) { $('#mode', el).value = m; $('#mode', el).onchange(); }
      msg.value = text; logsOn = !!logs; $('#o-logs', el).checked = logsOn; renderChips(); autosize(); $('#optmenu', el).hidden = true; msg.focus();
    });
    $('#mode', el).onchange = (e) => { mode = $('#mode', el).value; store.set('cc-mode', mode); setHint(); };
    $('#model', el).onchange = () => store.set('cc-model', $('#model', el).value);
    $('#effort', el).onchange = () => { store.set('cc-effort', $('#effort', el).value); setHint(); };

    // ---- sidebar (chats)
    const sideOpen = (on) => app.classList.toggle('side-open', on);
    $('#sidebtn', el).onclick = () => { if (matchMedia('(max-width: 1024px)').matches) sideOpen(!app.classList.contains('side-open')); else app.classList.toggle('side-hide'); };
    $('#sideclose', el).onclick = () => sideOpen(false);
    $('#scrim', el).onclick = () => sideOpen(false);
    const ago = (t) => { const s = Date.now() / 1000 - t; return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : fmtDate(t); };
    const drawChats = () => {
      const q = $('#chatq', el).value.trim().toLowerCase();
      const list = chats.filter((c) => !q || c.title.toLowerCase().includes(q));
      $('#chats', el).innerHTML = list.length ? list.map((c) => `<button class="cc-citem ${c.id === chatId ? 'on' : ''}" data-chat="${c.id}">
          <span class="cc-cdot ${c.running ? 'run' : c.pending ? 'pend' : ''}"></span><span class="cc-ct"><b>${esc(c.title)}</b><small>${ago(c.updated)}${c.messages ? ` &middot; ${c.messages} msg` : ''}${c.pending ? ` &middot; ${c.pending} to review` : ''}</small></span></button>`).join('')
        : `<div class="cc-cempty">${q ? 'No chats match' : 'No chats yet for this project'}</div>`;
    };
    const loadChats = async () => {
      if (!project) { chats = []; return drawChats(); }
      try { chats = await GET(`${API}/chats?project=${encodeURIComponent(project)}`); } catch (e) { chats = []; }
      drawChats(); topBar();
    };
    $('#chatq', el).oninput = drawChats;
    $('#chats', el).onclick = (e) => { const b = e.target.closest('[data-chat]'); if (b) { openChat(+b.dataset.chat); sideOpen(false); } };

    // ---- top bar
    const topBar = () => {
      const c = chats.find((x) => x.id === chatId);
      $('#title', el).textContent = c ? c.title : 'New chat';
      $('#meta', el).innerHTML = c ? `${esc(pname())} &middot; ${c.messages} message${c.messages === 1 ? '' : 's'}${c.cost ? ` &middot; $${c.cost.toFixed(4)}` : ''}` : esc(pname());
      const pend = $$('.cc-changes.pending', log).length;
      const b = $('#chbtn', el); b.hidden = !pend; $('span', b).textContent = `${pend} to review`;
      $('#morebtn', el).parentElement.hidden = !c;
    };
    $('#chbtn', el).onclick = () => { const c = $('.cc-changes.pending', log); if (c) { c.scrollIntoView({behavior: 'smooth', block: 'center'}); c.classList.add('flash'); setTimeout(() => c.classList.remove('flash'), 1200); } };
    $('#revbtn', el).onclick = () => sendMsg('/review');
    $('#moremenu', el).onclick = async (e) => {
      const b = e.target.closest('[data-act]'); if (!b || !chatId) return;
      $('#moremenu', el).hidden = true;
      const c = chats.find((x) => x.id === chatId) || {};
      if (b.dataset.act === 'rename') {
        modal({title: 'Rename chat', okText: 'Rename', body: `<label>Name<input name="title" maxlength="80" value="${esc(c.title || '')}"></label>`,
          onOk: async (r) => { await POST(`${API}/chats/${chatId}/rename`, {title: $('input', r).value}); await loadChats(); }});
      } else if (b.dataset.act === 'export') {
        location.href = `${API}/chats/${chatId}/export`;
      } else if (b.dataset.act === 'cost') {
        showCost();
      } else if (b.dataset.act === 'delete') {
        if (runningHere()) return toast('Stop Claude first', true);
        if (await confirmBox('Delete this chat, its history and its restore points? Files are not changed.', 'Delete')) {
          await POST(`${API}/chats/${chatId}/delete`); newChat(); loadChats();
        }
      }
    };

    // ---- turns and events
    const intro = () => {
      log.innerHTML = `<div class="cc-empty">${ic('spark')}<b>What should Claude do in ${esc(pname() || 'this project')}?</b>
        <span>Claude works with the files of this project only. Type <code>@</code> to add a file, <code>/</code> for commands, or paste a screenshot.</span>
        <div class="cc-starters">${QUICK.filter((q) => q[2] === 'plan' || st.can_edit).map(([i, l]) => `<button data-start="${esc(l)}">${ic(i)}${esc(l)}</button>`).join('')}</div></div>`;
    };
    log.addEventListener('click', (e) => {
      const s = e.target.closest('[data-start]'); if (!s) return;
      const q = QUICK.find((x) => x[1] === s.dataset.start); if (!q) return;
      if (st.modes.includes(q[2])) { $('#mode', el).value = q[2]; $('#mode', el).onchange(); }
      msg.value = q[3]; logsOn = !!q[4]; $('#o-logs', el).checked = logsOn; renderChips(); autosize(); msg.focus();
    });
    const newTurn = (rid) => {
      if ($('.cc-empty', log)) log.innerHTML = '';
      const d = document.createElement('div'); d.className = 'cc-turn'; d.dataset.run = rid; log.appendChild(d);
      return {el: d, rid, cwd: '', cards: {}, ltext: null, lthink: null, raw: '', rawThink: '', raf: 0, meta: {}};
    };
    const add = (turn, html) => { turn.el.insertAdjacentHTML('beforeend', html); return turn.el.lastElementChild; };
    const paintLive = (turn) => {
      if (turn.raf) return;
      turn.raf = requestAnimationFrame(() => {
        turn.raf = 0;
        if (turn.ltext) $('.cc-md', turn.ltext).innerHTML = md(turn.raw);
        if (turn.lthink) $('.cc-thk', turn.lthink).textContent = turn.rawThink;
        scroll();
      });
    };
    const setTodos = (todos) => {
      const p = $('#pinned', el);
      const active = todos && todos.length && todos.some((t) => t.status !== 'completed');
      p.hidden = !active; p.innerHTML = active ? todoHtml(todos) : '';
    };
    function handle(turn, ev, isLive) {
      switch (ev.type) {
        case 'panel_user': {
          const meta = [ev.mode && MODES[ev.mode] ? MODES[ev.mode][0] : '', ev.model ? ev.model[0].toUpperCase() + ev.model.slice(1) : '', ev.effort ? `${ev.effort} effort` : ''].filter(Boolean).join(' · ');
          const atts = [...(ev.files || []).map((f) => `<span class="cc-att">${ic('file')}${esc(f)}</span>`), ...(ev.images || []).map((f) => `<span class="cc-att">${ic('image')}${esc(f)}</span>`),
            ev.attached_logs ? `<span class="cc-att">${ic('list')}Error logs</span>` : ''].join('');
          add(turn, `<div class="cc-msg me"><div class="cc-md">${/^\/(review|init|compact)\b/.test(ev.text || '') ? `<span class="cc-cmdtag">${esc(ev.text)}</span>` : md(ev.text)}</div>${atts ? `<div class="cc-atts">${atts}</div>` : ''}${meta ? `<div class="cc-umeta">${esc(meta)}</div>` : ''}</div>`);
          if (isLive) add(turn, `<div class="cc-working">${ic('spark')}<span>Claude is working</span><i></i><i></i><i></i></div>`);
          break;
        }
        case 'system': if (ev.subtype === 'init') turn.cwd = ev.cwd || ''; break;
        case 'delta':
          if (ev.k === 'text') {
            if (!turn.ltext) { turn.raw = ''; turn.ltext = add(turn, '<div class="cc-msg ai live"><div class="cc-md"></div></div>'); }
            turn.raw += ev.t;
          } else {
            if (!turn.lthink) { turn.rawThink = ''; turn.lthink = add(turn, `<details class="cc-think live"><summary>${ic('brain')}<span>Thinking</span></summary><div class="cc-thk"></div></details>`); }
            turn.rawThink += ev.t;
          }
          paintLive(turn); break;
        case 'assistant':
          for (const b of (ev.message?.content || [])) {
            if (b.type === 'text') {
              if (!b.text.trim()) continue;
              const html = `<div class="cc-md">${md(b.text)}</div>`;
              if (turn.ltext) { turn.ltext.innerHTML = html; turn.ltext.classList.remove('live'); turn.ltext = null; } else add(turn, `<div class="cc-msg ai">${html}</div>`);
            } else if (b.type === 'thinking' || b.type === 'redacted_thinking') {
              const t = b.thinking || '(hidden)';
              if (turn.lthink) { $('.cc-thk', turn.lthink).textContent = t; turn.lthink.classList.remove('live'); turn.lthink = null; } else if (t.trim()) add(turn, `<details class="cc-think"><summary>${ic('brain')}<span>Thinking</span></summary><div class="cc-thk">${esc(t)}</div></details>`);
            } else if (b.type === 'tool_use') {
              if (turn.ltext) { turn.ltext.classList.remove('live'); turn.ltext = null; }
              if (b.name === 'TodoWrite') { add(turn, todoHtml(b.input?.todos || [])); if (isLive) setTodos(b.input?.todos); continue; }
              const card = add(turn, toolCard(b, turn.cwd)); if (b.id) turn.cards[b.id] = card;
            }
          }
          break;
        case 'user':
          for (const b of (ev.message?.content || [])) if (b.type === 'tool_result') fillResult(turn.cards[b.tool_use_id], b);
          break;
        case 'result': {
          if (turn.ltext) { turn.ltext.classList.remove('live'); turn.ltext = null; }
          if (turn.lthink) { turn.lthink.classList.remove('live'); turn.lthink = null; }
          const bad = ev.is_error || (ev.subtype && ev.subtype !== 'success');
          const why = ev.subtype === 'error_max_turns' ? 'Stopped: step limit reached' : ev.subtype === 'error_during_execution' ? 'Claude stopped with an error' : bad ? (String(ev.result || '').slice(0, 300) || 'Claude stopped with an error') : 'Done';
          const u = ev.usage || {}, tok = (u.input_tokens || 0) + (u.cache_read_input_tokens || 0) + (u.cache_creation_input_tokens || 0);
          add(turn, `<div class="cc-done ${bad ? 'bad' : ''}">${ic(bad ? 'alert' : 'check')}<span>${esc(why)}</span>${ev.num_turns ? `<span>${ev.num_turns} turn${ev.num_turns === 1 ? '' : 's'}</span>` : ''}${ev.duration_ms ? `<span>${(ev.duration_ms / 1000).toFixed(1)}s</span>` : ''}${tok ? `<span>${(tok / 1000).toFixed(1)}k in / ${((u.output_tokens || 0) / 1000).toFixed(1)}k out</span>` : ''}${ev.total_cost_usd ? `<span>$${(+ev.total_cost_usd).toFixed(4)}</span>` : ''}</div>`);
          if (isLive) setTodos(null);
          break;
        }
        case 'panel_changes': add(turn, changesCard(turn.rid, ev, turn.meta)); break;
        case 'panel_info': add(turn, `<div class="cc-note">${ic('info')}${esc(ev.text)}</div>`); break;
        case 'panel_error': add(turn, `<div class="cc-done bad">${ic('alert')}<span>${esc(ev.text)}</span></div>`); break;
        case 'panel_text': if (String(ev.text || '').trim()) add(turn, `<pre class="cc-raw">${esc(ev.text)}</pre>`); break;
        case 'panel_compact': add(turn, `<div class="cc-note">${ic('archive')}<span>Conversation compacted.</span><button class="link" data-openchat="${ev.chat_id}">Continue in the new chat</button></div>`);
          if (isLive) setTimeout(() => { loadChats().then(() => openChat(ev.chat_id)); }, 600);
          break;
        default: break;
      }
    }
    const finishTurn = (turn, status) => {
      $$('.cc-working', turn.el).forEach((w) => w.remove());
      $$('.cc-tool.pend', turn.el).forEach((c) => { c.classList.remove('pend'); if (status !== 'done') c.classList.add('cut'); });
      if (turn.ltext) { turn.ltext.classList.remove('live'); turn.ltext = null; }
      if (status === 'stopped') add(turn, `<div class="cc-done bad">${ic('stop')}<span>Stopped</span></div>`);
      if (status === 'failed' && !$('.cc-done', turn.el)) add(turn, `<div class="cc-done bad">${ic('alert')}<span>Claude Code exited with an error</span></div>`);
    };
    const moveWorking = (turn) => { const w = $('.cc-working', turn.el); if (w && w !== turn.el.lastElementChild) turn.el.appendChild(w); };

    // ---- streaming
    function stream(rid, turn, chat, offset = 0) {
      const L = {turn, chat, offset, ws: null, timer: 0, done: false};
      live.set(rid, L); busy();
      const apply = (r) => {
        if (chatId === L.chat && L.turn.el.isConnected) { r.events.forEach((e) => handle(L.turn, e, true)); moveWorking(L.turn); scroll(); }
        L.offset = r.offset;
        if (r.status && r.status !== 'running') end(r.status);
      };
      const end = (status) => {
        if (L.done) return; L.done = true;
        clearTimeout(L.timer); try { L.ws && L.ws.close(); } catch (e) { /* closed */ }
        live.delete(rid);
        if (L.turn.el.isConnected) finishTurn(L.turn, status);
        setTodos(null); busy(); loadChats(); topBar();
      };
      const poll = async () => {
        if (L.done) return;
        try { const r = await GET(`${API}/runs/${rid}?offset=${L.offset}`); apply(r); } catch (e) { end('failed'); return; }
        if (!L.done) L.timer = setTimeout(poll, 900);
      };
      try {
        const ws = new WebSocket(wsUrl('/ws/claude-chat', {run: rid, offset}));
        L.ws = ws; let got = false;
        ws.onmessage = (e) => { got = true; let d; try { d = JSON.parse(e.data); } catch (x) { return; } if (d.error) { toast(d.error, true); return end('failed'); } apply(d); };
        ws.onclose = () => { if (!L.done) { L.ws = null; L.timer = setTimeout(poll, got ? 300 : 0); } };
      } catch (e) { poll(); }
      L.stop = () => { if (L.ws && L.ws.readyState === 1) L.ws.send(JSON.stringify({t: 'stop'})); POST(`${API}/runs/${rid}/stop`).catch(() => {}); };
      return L;
    }
    const busy = () => {
      const on = !!runningHere(), b = $('#send', el);
      b.classList.toggle('stop', on); b.innerHTML = on ? ic('stop') : ic('send'); b.title = on ? 'Stop Claude' : 'Send (Enter)';
      b.setAttribute('aria-label', on ? 'Stop' : 'Send');
      $('#revbtn', el).disabled = on;
    };

    // ---- open / new chat
    function newChat() {
      chatId = 0; setTodos(null); intro(); topBar(); drawChats(); busy(); msg.focus();
    }
    async function openChat(id) {
      let d;
      try { d = await GET(`${API}/chats/${id}`); } catch (e) { return; }
      chatId = id; log.innerHTML = '';
      if (d.chat.project !== project && st.projects.some((p) => p.key === d.chat.project)) { project = d.chat.project; $('#proj', el).value = project; sessionStorage.setItem('cc-project', project); loadChats(); }
      if (d.chat.model !== undefined && MODELS.some((m) => m[0] === d.chat.model)) $('#model', el).value = d.chat.model;
      if (EFFORTS.some((m) => m[0] === d.chat.effort)) $('#effort', el).value = d.chat.effort;
      if (st.modes.includes(d.chat.mode)) { $('#mode', el).value = d.chat.mode; mode = d.chat.mode; setHint(); }
      if (!d.runs.length) intro();
      if (d.chat.seeded && !d.chat.session) log.insertAdjacentHTML('beforeend', `<div class="cc-note">${ic('archive')}<span>This chat continues a compacted conversation; Claude gets its summary with your first message.</span></div>`);
      for (const r of d.runs) {
        const turn = newTurn(r.id); turn.meta = r;
        if (r.status === 'running') {
          const old = live.get(r.id);   // re-attach from the start so the new view gets every event
          if (old) { old.done = true; clearTimeout(old.timer); try { old.ws && old.ws.close(); } catch (e) { /* closed */ } live.delete(r.id); }
          stream(r.id, turn, id, 0); continue;
        }
        r.events.forEach((e) => handle(turn, e, false));
        finishTurn(turn, r.status);
      }
      drawChats(); topBar(); busy(); scroll(true);
    }

    // ---- send
    async function showCost() {
      if (!chatId) return toast('Nothing spent in this chat yet');
      const d = await GET(`${API}/chats/${chatId}`);
      const s = d.runs.reduce((a, r) => ({cost: a.cost + (r.cost || 0), turns: a.turns + (r.turns || 0), tin: a.tin + (r.in_tokens || 0), tout: a.tout + (r.out_tokens || 0), ms: a.ms + (r.duration_ms || 0)}), {cost: 0, turns: 0, tin: 0, tout: 0, ms: 0});
      const turn = newTurn(0);
      add(turn, `<div class="cc-note cc-cost">${ic('activity')}<span><b>This chat:</b> ${d.runs.length} messages &middot; ${s.turns} turns &middot; ${(s.tin / 1000).toFixed(1)}k tokens in &middot; ${(s.tout / 1000).toFixed(1)}k out &middot; ${(s.ms / 1000).toFixed(0)}s &middot; $${s.cost.toFixed(4)} (reported by Claude Code; on a subscription this counts against your usage limits, not money)</span></div>`);
      scroll(true);
    }
    const localNote = (html) => { const t = newTurn(0); add(t, `<div class="cc-note">${html}</div>`); scroll(true); };
    async function sendMsg(forced) {
      const L = runningHere();
      if (L && !forced) { L.stop(); return; }
      if (L) return toast('Claude is still working in this chat', true);
      if (!project) return toast('Create a website first', true);
      let text = (forced || msg.value).trim(), command = '';
      const m = text.match(/^\/(\w+)\s*([\s\S]*)$/);
      if (m) {
        const [, c, arg] = m, a = arg.trim().toLowerCase();
        if (c === 'clear' || c === 'new') { msg.value = ''; return newChat(); }
        if (c === 'help') { msg.value = ''; return localNote(`${ic('info')}<span>${SLASH.map(([s, d]) => `<code>/${s}</code> ${esc(d)}`).join('<br>')}</span>`); }
        if (c === 'cost') { msg.value = ''; return showCost(); }
        if (c === 'model') {
          const v = a === 'default' ? '' : a; if (!MODELS.some((x) => x[0] === v)) return toast('Use /model opus, sonnet, haiku or default', true);
          $('#model', el).value = v; $('#model', el).onchange(); msg.value = ''; return toast(`Model: ${v || 'default'}`);
        }
        if (c === 'effort') {
          const v = a === 'auto' ? '' : a; if (!EFFORTS.some((x) => x[0] === v)) return toast('Use /effort low, medium, high, max or auto', true);
          $('#effort', el).value = v; $('#effort', el).onchange(); msg.value = ''; return toast(`Effort: ${v || 'auto'}`);
        }
        if (['review', 'init', 'compact'].includes(c)) { command = c; text = arg.trim(); }
        else return toast(`Unknown command /${c}. Type / to see the commands.`, true);
        if (command === 'compact' && !chatId) return toast('Nothing to compact yet', true);
      }
      if (!text && !command && !images.length) return;
      if (images.some((i) => !i.id)) return toast('Wait for the images to finish uploading', true);
      const body = {project, chat_id: chatId, prompt: text, command, mode, model: $('#model', el).value, effort: $('#effort', el).value,
        files, images: images.map((i) => i.id), attach_logs: logsOn, allow_bash: bashOn, hide_secrets: secretOn};
      let j;
      try { j = await POST(`${API}/send`, body); } catch (e) { return; }
      const {id, chat_id: cid} = j.data;
      const wasNew = !chatId; chatId = cid;
      if (!forced) msg.value = '';
      images.forEach((i) => URL.revokeObjectURL(i.url)); files = []; images = []; logsOn = false; $('#o-logs', el).checked = false; renderChips(); autosize(); closePop();
      today++; $('#usage', el).textContent = usage();
      const turn = newTurn(id);
      stream(id, turn, cid, 0); scroll(true);
      if (wasNew) loadChats(); else topBar();
    }
    $('#send', el).onclick = () => sendMsg();
    $('#newchat', el).onclick = () => { newChat(); sideOpen(false); };

    // ---- changes card actions, copy buttons, compact link (delegated)
    log.addEventListener('click', async (e) => {
      const cp = e.target.closest('[data-copy]');
      if (cp) { copy($('pre', cp.closest('.cc-codeb')).textContent); return; }
      const oc = e.target.closest('[data-openchat]');
      if (oc) { await loadChats(); openChat(+oc.dataset.openchat); return; }
      const card = e.target.closest('.cc-changes'); if (!card) return;
      const rid = card.dataset.run, row = e.target.closest('.cc-frow');
      if (e.target.closest('[data-diffp]') && row) {
        const box = row.nextElementSibling;
        if (!box.hidden) { box.hidden = true; return; }
        try { const d = await GET(`${API}/runs/${rid}/diff?path=${encodeURIComponent(row.dataset.path)}`); box.innerHTML = d.binary ? '<p class="muted">Binary or very large file: no line view.</p>' : unifiedHtml(d.diff); box.hidden = false; } catch (x) { /* toast */ }
        return;
      }
      const refresh = async () => { try { const r = await GET(`${API}/runs/${rid}?offset=999999`); card.outerHTML = changesCard(rid, r.changes, r); } catch (x) { /* toast */ } topBar(); loadChats(); };
      if (e.target.closest('[data-revf]') && row) {
        if (!await confirmBox(`Put <code>${esc(row.dataset.path)}</code> back the way it was before this message? Newer edits to this file are lost.`, 'Revert file')) return;
        try { const j = await POST(`${API}/runs/${rid}/revert`, {path: row.dataset.path}); toast(j.msg); } catch (x) { return; }
        return refresh();
      }
      if (e.target.closest('[data-revall]')) {
        if (!await confirmBox('Revert every change Claude made in this message? Changed files go back to how they were and new files are removed. Edits you made to them afterwards are lost.', 'Revert all')) return;
        try { const j = await POST(`${API}/runs/${rid}/undo`); toast(j.msg); } catch (x) { return; }
        return refresh();
      }
      if (e.target.closest('[data-acc]')) { try { const j = await POST(`${API}/runs/${rid}/accept`); toast(j.msg); } catch (x) { return; } return refresh(); }
    });

    // ---- header actions
    $('#proj', el).onchange = (e) => {
      project = e.target.value; sessionStorage.setItem('cc-project', project);
      files = []; renderChips(); newChat(); loadChats();
      if (term) { term.close(); term = null; $('#term', el).innerHTML = ''; }
    };
    $('#out', el).onclick = async () => { if (await confirmBox('Sign out of your Claude account on this server?', 'Sign out')) { await POST(`${API}/logout`); reload(); } };
    $('#notes', el).onclick = () => project ? notesModal(project, pname()) : toast('Create a website first', true);
    if (st.admin) $('#pol', el).onclick = policyModal;

    // ---- terminal tab
    const startTerm = (q) => {
      if (!project) return toast('Create a website first', true);
      if (term) term.close(); $('#term', el).innerHTML = '';
      term = openTerm($('#term', el), {project, model: $('#tmodel', el).value, full: $('#tfull', el)?.checked ? '1' : '', ...q});
    };
    $('#tnew', el).onclick = () => startTerm({});
    $('#tcont', el).onclick = () => startTerm({continue: '1'});
    $$('.cc-tabs [data-tab]', el).forEach((b) => b.onclick = () => {
      $$('.cc-tabs [data-tab]', el).forEach((x) => x.classList.toggle('on', x === b));
      $$('[data-pane]', el).forEach((p) => { p.hidden = p.dataset.pane !== b.dataset.tab; });
      if (b.dataset.tab === 'term' && term) term.fit();
    });
    if (sessionStorage.getItem('cc-tab') === 'term') { sessionStorage.removeItem('cc-tab'); $('.cc-tabs [data-tab=term]', el).click(); }

    onLeave(() => {
      document.removeEventListener('click', docClick);
      live.forEach((L) => { L.done = true; clearTimeout(L.timer); try { L.ws && L.ws.close(); } catch (e) { /* closed */ } });
      if (term) term.close();
      images.forEach((i) => URL.revokeObjectURL(i.url));
    });

    // ---- start
    intro(); topBar(); autosize();
    await loadChats();
    const running = st.runs.find((r) => r.project === project) || st.runs[0];
    if (running && running.chat_id) await openChat(running.chat_id);
    if (prefill) { if (st.modes.includes('default')) { $('#mode', el).value = 'default'; $('#mode', el).onchange(); } msg.focus(); autosize(); }
    if (preLogs) renderChips();
  }

  EC.page({key: 'claude', crumb: 'Claude Code', heading: 'Code with <em>Claude.</em>', sub: 'Chat with Claude Code on your server, signed in with your own Claude account',
    icon: 'spark', section: 'Hosting', after: 'installer', view});

  EC.siteTab({key: 'claude', label: 'Claude Code', render: async (c, site) => {
    c.innerHTML = `<div class="hero-note">${ic('spark')}<div><b>Work on ${esc(site.domain)} with Claude</b><br>
      <span class="muted">Ask Claude to explain this site, fix a bug or change the design. Claude works only in <code>${esc(site.root)}</code> using your own Claude account, and you review every change.</span></div></div>
      <div class="toolbar" style="margin-top:12px"><button class="btn primary" data-go="chat">${ic('inbox')}Open Claude chat</button><button class="btn" data-go="fix">${ic('alert')}Fix errors from the logs</button><button class="btn" data-go="term">${ic('term')}Open Claude terminal</button></div>`;
    c.onclick = (e) => {
      const b = e.target.closest('[data-go]'); if (!b) return;
      sessionStorage.setItem('cc-project', `site:${site.id}`);
      if (b.dataset.go === 'fix') { sessionStorage.setItem('cc-prefill', QUICK[2][3]); sessionStorage.setItem('cc-logs', '1'); }
      if (b.dataset.go === 'term') sessionStorage.setItem('cc-tab', 'term');
      $$('.modal-bg').forEach((m) => m.remove());
      location.hash = 'claude';
    };
  }});
  EC.create('spark', 'Ask Claude', () => { location.hash = 'claude'; });
})();
