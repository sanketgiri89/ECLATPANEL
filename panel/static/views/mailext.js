// Email Tools: autoresponders, spam filter, deliverability check, delivery tracking, mail queue (admin)
(() => {
  const ago = (s) => s < 3600 ? `${Math.max(1, Math.round(s / 60))} min` : s < 86400 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} d`;

  function arModal(o, email, done) {
    const a = o.autoresponders.find((x) => x.email === email) || {};
    modal({title: a.email ? `Autoresponder: ${email}` : 'New autoresponder', wide: true, okText: 'Save autoresponder', body: `
      <label>Mailbox<select name="email" ${a.email ? 'disabled' : ''}>${o.mailboxes.map((b) => `<option ${b.email === email ? 'selected' : ''}>${esc(b.email)}</option>`).join('')}</select></label>
      <label>Subject<input name="subject" maxlength="200" value="${esc(a.subject || 'Out of office')}"></label>
      <label>Message<textarea name="body" rows="6">${esc(a.body || 'Thank you for your email. I am currently away and will reply when I return.')}</textarea></label>
      <div class="row3"><label>Start date (optional)<input type="date" name="start_date" value="${esc(a.start_date || '')}"></label>
      <label>End date (optional)<input type="date" name="end_date" value="${esc(a.end_date || '')}"></label>
      <label>Reply to the same sender every<select name="days">${[1, 3, 7, 14].map((n) => `<option value="${n}" ${+a.days === n ? 'selected' : ''}>${n} day${n > 1 ? 's' : ''}</option>`).join('')}</select></label></div>
      <label class="chk"><input type="checkbox" name="enabled" ${a.enabled === 0 ? '' : 'checked'}> Active</label>`,
    onOk: async (r) => { const f = formData(r); f.email = email || f.email; const j = await POST('/api/mailext/autoresponder', f); toast(j.msg); done(); }});
  }

  async function arTab(c, o, reload) {
    c.innerHTML = `${o.sieve ? '' : `<div class="hero-note">${ic('info')}<div>Dovecot Sieve (Pigeonhole) is not installed, so autoresponders and spam rules are saved but not applied yet. ${o.admin ? 'Install it from the <a href="#apps">App Store</a>.' : 'Ask your provider to enable it.'}</div></div>`}
      <div class="toolbar"><button class="btn primary" id="add" ${o.mailboxes.length ? '' : 'disabled'}>${ic('plus')}Add autoresponder</button></div>
      <div class="card tbl-wrap">${o.autoresponders.length ? `<table><tr><th>Mailbox</th><th>Subject</th><th>Active period</th><th>Status</th><th>Actions</th></tr>${o.autoresponders.map((a) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('mail')}</span><b>${esc(a.email)}</b></div></td><td class="wrap">${esc(a.subject)}</td>
        <td class="num">${a.start_date || a.end_date ? `${esc(a.start_date || '…')} → ${esc(a.end_date || '…')}` : 'Always'}</td><td>${pill(a.enabled, 'Active', 'Off')}</td>
        <td class="acts"><button class="link" data-ed="${esc(a.email)}">Edit</button><button class="link" data-sv="${esc(a.email)}">Sieve</button><button class="link red" data-del="${esc(a.email)}">Remove</button></td></tr>`).join('')}</table>`
        : empty('mail', o.mailboxes.length ? 'No autoresponders. Add one to send an automatic reply while you are away.' : 'Create a mailbox on the Email page first')}</div>`;
    $('#add', c).onclick = () => arModal(o, '', reload);
    c.onclick = async (e) => {
      const b = e.target.closest('[data-ed],[data-del],[data-sv]'); if (!b) return;
      if (b.dataset.ed) arModal(o, b.dataset.ed, reload);
      if (b.dataset.sv) { const s = await GET('/api/mailext/sieve?email=' + encodeURIComponent(b.dataset.sv)); modal({title: `Sieve script: ${b.dataset.sv}`, wide: true, cancelText: 'Close', body: `<pre class="log">${esc(s)}</pre>`}); }
      if (b.dataset.del && await confirmBox(`Remove the autoresponder for <b>${esc(b.dataset.del)}</b>?`, 'Remove')) { await POST('/api/mailext/autoresponder/delete', {email: b.dataset.del}); toast('Removed'); reload(); }
    };
  }

  function spamModal(o, target, done) {
    const s = o.spam.find((x) => x.target === target) || {};
    modal({title: target ? `Spam filter: ${target}` : 'New spam filter', wide: true, body: `
      <label>Apply to<select name="target" ${target ? 'disabled' : ''}>${o.domains.map((d) => `<option value="${esc(d)}" ${d === target ? 'selected' : ''}>Whole domain: ${esc(d)}</option>`).join('')}
        ${o.mailboxes.map((b) => `<option value="${esc(b.email)}" ${b.email === target ? 'selected' : ''}>Mailbox: ${esc(b.email)}</option>`).join('')}</select></label>
      <div class="row2"><label>Spam score threshold (lower = stricter)<input type="number" name="threshold" min="1" max="20" value="${s.threshold || 5}"></label>
      <label>Spam messages<select name="move_junk"><option value="1" ${s.move_junk === 0 ? '' : 'selected'}>Move to the Junk folder</option><option value="" ${s.move_junk === 0 ? 'selected' : ''}>Keep in Inbox (tag only)</option></select></label></div>
      <div class="row2"><label>Always allow (one per line: user@domain or @domain)<textarea name="allow" rows="5" placeholder="boss@company.com&#10;@partner.org">${esc(s.allow || '')}</textarea></label>
      <label>Always block (to Junk)<textarea name="deny" rows="5" placeholder="@spammy.example">${esc(s.deny || '')}</textarea></label></div>
      <label class="chk"><input type="checkbox" name="enabled" ${s.enabled === 0 ? '' : 'checked'}> Filter enabled</label>
      <p class="muted" style="font-size:12.5px;margin-bottom:0">A mailbox filter overrides its domain filter. Scores come from ${o.global.engine === 'rspamd' ? 'Rspamd' : 'SpamAssassin'}${o.global.enabled ? '' : ' (server-wide scanning is currently off, so only allow/block lists apply)'}.</p>`,
    onOk: async (r) => { const f = formData(r); f.target = target || f.target; f.move_junk = !!f.move_junk; const j = await POST('/api/mailext/spam', f); toast(j.msg); done(); }});
  }

  async function spamTab(c, o, reload) {
    const g = o.global;
    c.innerHTML = `${o.admin ? `<div class="card"><h3>${ic('shield')}Server spam scanning<span class="sp"></span>${pill(g.enabled, 'On', 'Off')}</h3>
        <div class="toolbar" style="margin:0"><select id="eng" style="width:auto"><option value="spamassassin" ${g.engine === 'spamassassin' ? 'selected' : ''}>SpamAssassin ${o.engines.spamassassin ? '' : '(not installed)'}</option>
        <option value="rspamd" ${g.engine === 'rspamd' ? 'selected' : ''}>Rspamd ${o.engines.rspamd ? '' : '(not installed)'}</option></select>
        <button class="btn ${g.enabled ? 'danger' : 'primary'}" id="gt">${g.enabled ? 'Turn off' : 'Turn on'}</button><a class="btn" href="#apps">${ic('box')}Install engines</a></div>
        <p class="muted" style="font-size:12.5px;margin-bottom:0">Adds the spam engine as a Postfix milter so every incoming message gets a spam score header. Per-domain rules below decide what happens to spam.</p></div>` : ''}
      <div class="toolbar"><button class="btn primary" id="add" ${o.domains.length ? '' : 'disabled'}>${ic('plus')}Add spam filter</button></div>
      <div class="card tbl-wrap">${o.spam.length ? `<table><tr><th>Applies to</th><th>Threshold</th><th>Action</th><th>Allow / block</th><th>Status</th><th>Actions</th></tr>${o.spam.map((s) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic(s.kind === 'domain' ? 'globe' : 'mail')}</span><div><b>${esc(s.target)}</b><br><small class="muted">${s.kind === 'domain' ? 'all mailboxes' : 'mailbox'}</small></div></div></td>
        <td class="num">${s.threshold}</td><td>${s.move_junk ? 'Move to Junk' : 'Tag only'}</td>
        <td class="num">${s.allow.split(/\s+/).filter(Boolean).length} / ${s.deny.split(/\s+/).filter(Boolean).length}</td><td>${pill(s.enabled, 'On', 'Off')}</td>
        <td class="acts"><button class="link" data-ed="${esc(s.target)}">Edit</button><button class="link red" data-del="${esc(s.target)}">Remove</button></td></tr>`).join('')}</table>`
        : empty('shield', 'No spam filters yet')}</div>`;
    if ($('#gt', c)) $('#gt', c).onclick = async () => { const j = await POST('/api/mailext/global', {enabled: !g.enabled, engine: $('#eng', c).value}); toast(j.msg); reload(); };
    $('#add', c).onclick = () => spamModal(o, '', reload);
    c.onclick = async (e) => {
      const b = e.target.closest('[data-ed],[data-del]'); if (!b) return;
      if (b.dataset.ed) spamModal(o, b.dataset.ed, reload);
      if (b.dataset.del && await confirmBox(`Remove the spam filter for <b>${esc(b.dataset.del)}</b>?`, 'Remove')) { await POST('/api/mailext/spam/delete', {target: b.dataset.del}); toast('Removed'); reload(); }
    };
  }

  async function dnsTab(c, o) {
    c.innerHTML = o.domains.length ? `<div class="toolbar"><select id="dom" style="width:auto">${o.domains.map((d) => `<option>${esc(d)}</option>`).join('')}</select>
      <button class="btn primary" id="go">${ic('search')}Check DNS</button><span class="sp"></span><span class="muted" id="sc"></span></div><div class="card tbl-wrap" id="out">${empty('globe', 'Pick a domain and run the check')}</div>`
      : `<div class="card">${empty('globe', 'No mail domains yet')}</div>`;
    if (!o.domains.length) return;
    const run = async () => {
      $('#out', c).innerHTML = '<div class="empty">Looking up DNS records…</div>';
      const d = await GET('/api/mailext/check/' + encodeURIComponent($('#dom', c).value));
      $('#sc', c).innerHTML = `<span class="tag ${d.score === d.total ? 'ok' : d.score >= d.total - 2 ? 'warn' : 'bad'}">${d.score} / ${d.total} passing</span>`;
      $('#out', c).innerHTML = `<table><tr><th>Record</th><th>Status</th><th>Found</th><th>Expected</th></tr>${d.checks.map((x) => `<tr>
        <td><b>${esc(x.type)}</b><br><small class="muted">${esc(x.tip)}</small></td><td>${x.ok ? '<span class="tag ok">OK</span>' : '<span class="tag bad">Problem</span>'}</td>
        <td class="wrap"><code>${esc(x.found)}</code></td><td class="wrap"><code>${esc(x.expected)}</code></td></tr>`).join('')}</table>
        <p class="muted" style="font-size:12.5px">The exact records to create are listed on the <a href="#mail">Email</a> page (domain → DNS). DNS changes can take up to a few hours to appear.</p>`;
    };
    $('#go', c).onclick = run;
  }

  async function trackTab(c, o) {
    c.innerHTML = `<div class="toolbar"><input id="addr" list="mx-addrs" placeholder="${o.admin ? 'Email address or domain (empty = everything)' : 'Your email address or domain'}" style="max-width:340px">
      <datalist id="mx-addrs">${[...o.domains, ...o.mailboxes.map((b) => b.email)].map((x) => `<option value="${esc(x)}">`).join('')}</datalist>
      <select id="ln" style="width:auto"><option>200</option><option>500</option><option>1000</option></select><button class="btn primary" id="go">${ic('search')}Search mail log</button></div>
      <pre class="log" id="out">${o.admin ? 'Search for an address, or leave empty to see the latest log lines.' : 'Enter one of your addresses to see recent deliveries (sent, deferred, bounced).'}</pre>`;
    const colour = (t) => esc(t).replace(/status=(sent|deferred|bounced|expired)/g, (m, s) => `<b class="mx-${s}">${m}</b>`);
    $('#go', c).onclick = async () => {
      const t = await GET(`/api/mailext/log?address=${encodeURIComponent($('#addr', c).value.trim())}&lines=${$('#ln', c).value}`);
      $('#out', c).innerHTML = t ? colour(t) : '(no matching log lines)';
    };
  }

  async function queueTab(c) {
    const rows = await GET('/api/mailext/queue');
    const deferred = rows.filter((r) => r.queue === 'deferred').length;
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="fl">${ic('refresh')}Retry delivery (flush)</button><button class="btn danger" id="da" ${deferred ? '' : 'disabled'}>${ic('trash')}Delete all deferred (${deferred})</button>
      <span class="sp"></span><span class="muted">${rows.length} message(s) in queue</span></div>
      <div class="card tbl-wrap">${rows.length ? `<table><tr><th>Queue ID</th><th>From</th><th>To</th><th>Size</th><th>Age</th><th>Reason</th><th></th></tr>${rows.map((r) => `<tr>
        <td><code>${esc(r.id)}</code><br><span class="tag ${r.queue === 'deferred' ? 'warn' : r.queue === 'hold' ? 'bad' : 'blue'}">${esc(r.queue)}</span></td>
        <td class="wrap">${esc(r.from)}</td><td class="wrap">${esc(r.to.join(', '))}</td><td class="num">${fmtBytes(r.size)}</td><td class="num">${ago(r.age)}</td>
        <td class="wrap muted" style="font-size:12.5px">${esc(r.reason || '-')}</td><td class="acts"><button class="link red" data-del="${esc(r.id)}">Delete</button></td></tr>`).join('')}</table>`
        : empty('inbox', 'The mail queue is empty')}</div>`;
    $('#fl', c).onclick = async () => { const j = await POST('/api/mailext/queue/flush'); toast(j.msg); queueTab(c); };
    $('#da', c).onclick = async () => { if (await confirmBox(`Delete all ${deferred} deferred messages? They will not be delivered.`, 'Delete')) { const j = await POST('/api/mailext/queue/delete', {all_deferred: true}); toast(j.msg); queueTab(c); } };
    c.onclick = async (e) => { const b = e.target.closest('[data-del]'); if (b && await confirmBox(`Delete message <code>${esc(b.dataset.del)}</code> from the queue?`, 'Delete')) { const j = await POST('/api/mailext/queue/delete', {id: b.dataset.del}); toast(j.msg); queueTab(c); } };
  }

  EC.page({key: 'mail-tools', crumb: 'Email Tools', heading: 'Email <em>tools.</em>', sub: 'Autoresponders, spam filtering, DNS checks and delivery tracking',
    icon: 'inbox', section: 'Hosting', after: 'mail', view: async (el) => {
      const TABS = [['ar', 'Autoresponders', arTab], ['spam', 'Spam filter', spamTab], ['dns', 'Deliverability', dnsTab], ['track', 'Track delivery', trackTab]];
      if (isAdmin()) TABS.push(['queue', 'Mail queue', queueTab]);
      el.innerHTML = `<div class="tabs">${TABS.map(([k, l]) => `<button data-tab="${k}">${l}</button>`).join('')}</div><div id="mx-c"></div>`;
      const c = $('#mx-c', el);
      let cur = 'ar';
      const show = async (k) => {
        cur = k; $$('[data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k)); c.onclick = null;
        c.innerHTML = '<div class="empty">Loading…</div>';
        const o = k === 'queue' ? null : await GET('/api/mailext/');
        TABS.find((t) => t[0] === k)[2](c, o, () => show(cur));
      };
      $$('[data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
      show('ar');
    }});
})();
