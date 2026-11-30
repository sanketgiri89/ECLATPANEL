// Email Pro: webmail, deliverability center, catch-all / alias domains / plus addressing, quotas and send limits,
// mailing lists, Sieve filters, IMAP migration, client setup and mail log search. Backend: modules/mailpro.py
(() => {
  EC.icon('mpfilter', '<path d="M3 5h18l-7 8v6l-4 2v-8z"/>');
  EC.icon('mpsend', '<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/>');
  EC.icon('mplist', '<circle cx="9" cy="8" r="3"/><circle cx="17" cy="9" r="2.4"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6"/><path d="M15 14.5c3 0 6 1.8 6 5.5"/>');

  const API = '/api/mailpro';
  const enc = encodeURIComponent;
  const store = {get: (k, d) => { try { return localStorage.getItem('mp-' + k) || d; } catch (e) { return d; } },
    set: (k, v) => { try { localStorage.setItem('mp-' + k, v); } catch (e) { /* private mode */ } }};
  const dot = (s) => `<span class="mp-dot ${s}"></span>`;
  const STATUS_TAG = {ok: 'ok', warn: 'warn', fail: 'bad', info: 'violet'};
  const STATUS_TXT = {ok: 'Pass', warn: 'Check', fail: 'Fail', info: 'Optional'};
  const MSG_TAG = {sent: 'ok', deferred: 'warn', bounced: 'bad', rejected: 'bad', queued: 'blue', expired: 'bad'};
  const ago = (t) => { const s = Math.max(1, Date.now() / 1000 - t); return s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`; };
  const bar = (pct, cls = '') => `<span class="mp-bar ${cls} ${pct > 90 ? 'bad' : pct > 70 ? 'warn' : ''}"><i style="width:${Math.min(100, Math.max(0, pct)).toFixed(1)}%"></i></span>`;
  const sw = (name, on, label, sub = '') => `<label class="mp-sw"><input type="checkbox" name="${name}" ${on ? 'checked' : ''}><span class="mp-sw-t"></span><span><b>${label}</b>${sub ? `<small>${sub}</small>` : ''}</span></label>`;
  const recLine = (r) => `<div class="mp-rec"><span class="tag blue">${esc(r.type)}</span><code class="mp-copy" data-c="${esc(r.name)}">${esc(r.name)}</code>${r.priority ? `<span class="muted">prio ${r.priority}</span>` : ''}<code class="mp-copy mp-val" data-c="${esc(r.value)}">${esc(r.value || '(generate the key first)')}</code></div>`;
  const wireCopy = (root) => $$('.mp-copy', root).forEach((x) => { x.title = 'Click to copy'; x.onclick = () => copy(x.dataset.c); });

  // ------------------------------------------------------------------ Mailboxes
  async function boxSettings(b, reload) {
    modal({title: `Mailbox settings: ${b.email}`, wide: true, okText: 'Save settings', body: `
      <div class="row2"><label>Quota (MB)<input type="number" name="quota_mb" min="10" value="${b.quota_mb}"></label>
      <label>Send limit (recipients per hour)<input type="number" name="rate_hour" min="0" value="${b.rate_hour || ''}" placeholder="${b.rate_effective ? 'Default: ' + b.rate_effective : 'Unlimited'}"></label></div>
      <p class="muted mp-small">${b.rate_cap ? `Your plan allows up to <b>${b.rate_cap}</b> recipients per hour per mailbox. ` : ''}Leave empty to use the default. Counted for mail sent with this login (mail apps and webmail).</p>
      <div class="mp-sws">${sw('suspend_login', b.suspend_login, 'Suspend login', 'IMAP, POP3, SMTP and webmail logins are refused')}
      ${sw('suspend_in', b.suspend_in, 'Suspend incoming', 'Senders get "mailbox not accepting mail"')}
      ${sw('suspend_out', b.suspend_out, 'Suspend outgoing', 'The account can read mail but not send')}</div>`,
    onOk: async (r) => { const f = formData(r); const j = await POST(`${API}/mailboxes/${b.id}`, f); toast(j.msg); reload(); }});
  }

  async function clientModal(bid) {
    const i = await GET(`${API}/client/${bid}`);
    const row = (k, v) => `<span>${k}</span><span>${v}</span>`;
    const m = modal({title: `Connect a mail app: ${i.email}`, wide: true, cancelText: 'Close', body: `
      <div class="grid g2 mp-client">
        <div><h4>${ic('inbox')}Incoming</h4><div class="kv">${row('Username', `<code class="mp-copy" data-c="${esc(i.username)}">${esc(i.username)}</code>`)}${row('IMAP', `${esc(i.imap.host)} : <b>993</b> SSL/TLS`)}${row('IMAP (alt)', `${esc(i.host)} : 143 STARTTLS`)}${row('POP3', `${esc(i.pop3.host)} : <b>995</b> SSL/TLS`)}</div></div>
        <div><h4>${ic('mpsend')}Outgoing</h4><div class="kv">${row('SMTP', `${esc(i.smtp.host)} : <b>465</b> SSL/TLS`)}${row('SMTP (alt)', `${esc(i.host)} : 587 STARTTLS`)}${row('Auth', 'Normal password, same login')}${row('Filters', `ManageSieve ${esc(i.host)} : 4190`)}</div></div>
      </div>
      <div class="mp-dl">
        <a class="btn" href="${API}/client/${bid}/mobileconfig">${ic('down')}iPhone / iPad / Mac profile</a>
        <a class="btn" href="${API}/client/${bid}/autoconfig.xml">${ic('down')}Thunderbird config</a>
        ${i.webmail ? `<a class="btn primary" target="_blank" rel="noopener" href="${esc(i.webmail)}?_user=${enc(i.email)}">${ic('mail')}Open webmail</a>` : ''}
      </div>
      <div class="hero-note">${ic('info')}<div>${i.autoconfig
        ? `Auto-setup is on for <b>${esc(i.site)}</b>: Thunderbird, Outlook and most phone apps find these settings by themselves from just the email address and password.`
        : 'Turn on <b>Mail app auto-setup</b> for this domain on the Domains tab so apps configure themselves.'} The iPhone profile does not contain the password: iOS asks for it when you install it (Settings &gt; Profile Downloaded).</div></div>`});
    wireCopy(m.root);
  }

  async function boxesTab(c, o, go) {
    const rows = await GET(`${API}/mailboxes`);
    if (!rows.length) { c.innerHTML = `<div class="card">${empty('inbox', 'No mailboxes yet. Create one on the <a href="#mail">Email</a> page.')}</div>`; return; }
    const q = store.get('bq', '');
    c.innerHTML = `<div class="toolbar"><input id="bq" placeholder="Filter mailboxes" value="${esc(q)}" style="max-width:280px"><span class="sp"></span>
      <span class="muted mp-small">${rows.length} mailbox${rows.length > 1 ? 'es' : ''} · send counts are for the last hour</span></div>
      <div class="mp-grid" id="bl">${rows.map((b, n) => {
        const qp = b.limit ? b.used / b.limit * 100 : 0, sp = b.rate_effective ? b.sent_hour / b.rate_effective * 100 : 0;
        const flags = [b.enabled ? '' : '<span class="tag bad">Disabled</span>', b.suspend_login ? '<span class="tag bad">Login off</span>' : '',
          b.suspend_in ? '<span class="tag warn">Incoming off</span>' : '', b.suspend_out ? '<span class="tag warn">Sending off</span>' : ''].join('');
        return `<div class="card mp-box mp-in" style="--d:${Math.min(n, 12) * 35}ms" data-e="${esc(b.email)}">
          <div class="mp-box-h"><span class="ni">${ic('inbox')}</span><div class="mp-box-t"><b>${esc(b.email)}</b><div class="mp-flags">${flags || '<span class="tag ok">Active</span>'}</div></div></div>
          <div class="mp-meter"><div><span>Storage</span><span>${fmtBytes(b.used)} / ${fmtBytes(b.limit)}</span></div>${bar(qp)}</div>
          <div class="mp-meter"><div><span>Sent this hour</span><span>${b.sent_hour}${b.rate_effective ? ' / ' + b.rate_effective : ' (no limit)'}</span></div>${bar(b.rate_effective ? sp : 0, 'thin')}</div>
          <div class="mp-acts">
            ${b.webmail ? `<a class="btn sm primary" target="_blank" rel="noopener" href="${esc(b.webmail)}?_user=${enc(b.email)}">${ic('mail')}Webmail</a>` : ''}
            <button class="btn sm" data-set="${b.id}">${ic('gear')}Settings</button><button class="btn sm" data-cl="${b.id}">${ic('cpu')}Connect app</button>
            <button class="btn sm" data-fl="${esc(b.email)}">${ic('mpfilter')}Filters</button><button class="btn sm" data-im="${esc(b.email)}">${ic('down')}Import</button>
          </div></div>`; }).join('')}</div>`;
    const filt = () => { const v = $('#bq', c).value.trim().toLowerCase(); store.set('bq', v); $$('.mp-box', c).forEach((x) => { x.hidden = v && !x.dataset.e.includes(v); }); };
    $('#bq', c).oninput = filt; filt();
    c.onclick = (e) => {
      const b = e.target.closest('[data-set],[data-cl],[data-fl],[data-im]'); if (!b) return;
      if (b.dataset.set) boxSettings(rows.find((x) => x.id === +b.dataset.set), () => go('boxes'));
      if (b.dataset.cl) clientModal(b.dataset.cl);
      if (b.dataset.fl) { store.set('fbox', b.dataset.fl); go('filters'); }
      if (b.dataset.im) { store.set('mbox', b.dataset.im); go('migrate'); }
    };
  }

  // ------------------------------------------------------------------ Domains
  async function domainsTab(c, o, go) {
    const [doms, boxes] = await Promise.all([GET(`${API}/domains`), GET('/api/mail/mailboxes')]);
    if (!doms.length) { c.innerHTML = `<div class="card">${empty('globe', 'No mail domains yet. Add one on the <a href="#mail">Email</a> page.')}</div>`; return; }
    c.innerHTML = `<datalist id="mp-boxes">${boxes.map((b) => `<option value="${esc(b.email)}">`).join('')}</datalist>
      <div class="mp-grid wide">${doms.map((d, n) => `<div class="card mp-in" style="--d:${n * 40}ms" data-d="${esc(d.domain)}">
        <h3>${ic('globe')}${esc(d.domain)}<span class="sp"></span>${d.zone ? '<span class="tag ok">DNS hosted here</span>' : '<span class="tag">External DNS</span>'}</h3>
        ${d.legacy_catchall ? `<div class="hero-note">${ic('alert')}<div>A catch-all forwarder <b>@${esc(d.domain)} &rarr; ${esc(d.legacy_catchall)}</b> exists on the Email page and takes priority. Remove it there to use the setting below.</div></div>` : ''}
        <label>Catch-all: deliver mail for unknown addresses to<input name="catchall" list="mp-boxes" placeholder="Off - unknown addresses bounce" value="${esc(d.catchall)}"></label>
        <div class="mp-sws">${sw('plus', d.plus, 'Plus addressing', `name+anything@${esc(d.domain)} is delivered to name@${esc(d.domain)}`)}
        ${sw('autoconfig', d.autoconfig, 'Mail app auto-setup', d.site ? `Thunderbird autoconfig and Outlook autodiscover served by ${esc(d.site)}` : 'Needs a website for this domain')}</div>
        <label>MTA-STS (require TLS from sending servers)<select name="mta_sts"><option value="">Off</option>
          ${['testing', 'enforce', 'none'].map((m) => `<option value="${m}" ${d.mta_sts === m ? 'selected' : ''}>${m === 'testing' ? 'Testing (report only)' : m === 'enforce' ? 'Enforce' : 'None (withdraw policy)'}</option>`).join('')}</select></label>
        <div class="mp-alias"><div class="mp-sub">${ic('forward')}Alias domains <span class="muted">mail to @alias goes to the same mailboxes</span></div>
          ${d.aliases.length ? d.aliases.map((a) => `<span class="mp-chip">${esc(a.alias)}<button class="link red" data-da="${a.id}" aria-label="Remove ${esc(a.alias)}">${ic('trash')}</button></span>`).join('') : '<span class="muted mp-small">None</span>'}
          <div class="mp-inline"><input data-na placeholder="alias-domain.com"><button class="btn sm" data-aa>${ic('plus')}Add</button></div></div>
        <div class="mp-acts end"><button class="btn primary" data-save>${ic('check')}Save</button></div></div>`).join('')}</div>`;
    c.onclick = async (e) => {
      const card = e.target.closest('[data-d]'); if (!card) return;
      const dom = card.dataset.d;
      if (e.target.closest('[data-save]')) { const j = await POST(`${API}/domains/${enc(dom)}`, formData(card)); toast(j.msg); go('domains'); }
      if (e.target.closest('[data-aa]')) { const v = $('[data-na]', card).value.trim(); if (!v) return; const j = await POST(`${API}/aliases`, {alias: v, domain: dom}); toast(j.msg); go('domains'); }
      const da = e.target.closest('[data-da]');
      if (da && await confirmBox('Remove this alias domain? Mail to it will bounce.', 'Remove')) { const j = await POST(`${API}/aliases/${da.dataset.da}/delete`); toast(j.msg); go('domains'); }
    };
  }

  // ------------------------------------------------------------------ Deliverability
  function ring(score) {
    const r = 46, cf = 2 * Math.PI * r, col = score >= 85 ? 'var(--green)' : score >= 60 ? 'var(--orange)' : 'var(--red)';
    return `<div class="mp-ring"><svg width="112" height="112" viewBox="0 0 112 112"><circle cx="56" cy="56" r="${r}" fill="none" stroke="var(--line-2)" stroke-width="9"/>
      <circle class="mp-ring-v" cx="56" cy="56" r="${r}" fill="none" stroke="${col}" stroke-width="9" stroke-linecap="round" stroke-dasharray="${cf}" stroke-dashoffset="${cf}" data-off="${cf * (1 - score / 100)}" transform="rotate(-90 56 56)"/></svg>
      <div><b>${score}</b><small>score</small></div></div>`;
  }

  function dmarcCard(dom, cur, zone) {
    const g = (k, d) => (cur.match(new RegExp(`\\b${k}=([^;\\s]+)`)) || [0, d])[1];
    const strip = (v) => v.replace(/mailto:/g, '');
    return `<div class="card mp-in"><h3>${ic('shield')}DMARC policy builder</h3><div id="dm">
      <div class="row3"><label>Policy<select name="p">${['none', 'quarantine', 'reject'].map((p) => `<option ${g('p', 'quarantine') === p ? 'selected' : ''}>${p}</option>`).join('')}</select></label>
      <label>Subdomains<select name="sp"><option value="">same as policy</option>${['none', 'quarantine', 'reject'].map((p) => `<option ${g('sp', '') === p ? 'selected' : ''}>${p}</option>`).join('')}</select></label>
      <label>Apply to % of mail<input type="number" name="pct" min="1" max="100" value="${esc(g('pct', '100'))}"></label></div>
      <div class="row2"><label>Aggregate reports to<input name="rua" value="${esc(strip(g('rua', 'postmaster@' + dom)))}"></label>
      <label>Failure reports to (optional)<input name="ruf" value="${esc(strip(g('ruf', '')))}"></label></div>
      <div class="row2"><label>DKIM alignment<select name="adkim"><option value="r">relaxed</option><option value="s" ${g('adkim', 'r') === 's' ? 'selected' : ''}>strict</option></select></label>
      <label>SPF alignment<select name="aspf"><option value="r">relaxed</option><option value="s" ${g('aspf', 'r') === 's' ? 'selected' : ''}>strict</option></select></label></div>
      <div class="mp-rec"><span class="tag blue">TXT</span><code>_dmarc.${esc(dom)}</code><code class="mp-val" id="dmv"></code></div>
      <div class="mp-acts end"><button class="btn" id="dmc">Copy</button>${zone ? `<button class="btn primary" id="dma">${ic('check')}Publish to DNS zone</button>` : ''}</div>
      <p class="muted mp-small">Start with <b>none</b> while you watch the reports, then move to quarantine and reject.</p></div></div>`;
  }

  function dmarcPreview(root, dom) {
    const f = formData($('#dm', root));
    const p = ['v=DMARC1', `p=${f.p}`];
    if (f.sp) p.push(`sp=${f.sp}`);
    if (+f.pct && +f.pct !== 100) p.push(`pct=${+f.pct}`);
    ['rua', 'ruf'].forEach((k) => { const v = f[k].trim(); if (v) p.push(`${k}=` + v.split(',').map((a) => 'mailto:' + a.trim()).join(',')); });
    if (f.adkim === 's') p.push('adkim=s');
    if (f.aspf === 's') p.push('aspf=s');
    if (f.ruf.trim()) p.push('fo=1');
    $('#dmv', root).textContent = p.join('; ');
    return f;
  }

  async function rblRun(box, fresh) {
    box.innerHTML = `<div class="mp-load">${ic('refresh', 'mp-spin')}Querying 15 blacklists…</div>`;
    const d = await GET(`${API}/rbl${fresh ? '?fresh=1' : ''}`);
    if (d.note) { box.innerHTML = `<p class="muted">${esc(d.note)}</p>`; return; }
    box.innerHTML = `<p class="mp-small">${d.listed ? `<span class="tag bad">Listed on ${d.listed}</span>` : '<span class="tag ok">Not listed</span>'} <span class="muted">Server IP ${esc(d.ip)}</span></p>
      <div class="mp-rbl">${d.results.map((r, n) => `<div class="mp-in ${r.status}" style="--d:${n * 25}ms">${dot(r.status === 'clean' ? 'ok' : r.status === 'listed' ? 'fail' : 'info')}<span><b>${esc(r.name)}</b><small>${esc(r.zone)}${r.status === 'error' ? ' · could not query' : r.answer ? ' · ' + esc(r.answer) : ''}</small></span>
        ${r.status === 'listed' && r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">Delist</a>` : ''}</div>`).join('')}</div>`;
  }

  async function deliverTab(c, o, go) {
    if (!o.domains.length) { c.innerHTML = `<div class="card">${empty('globe', 'No mail domains yet')}</div>`; return; }
    const dom0 = o.domains.includes(store.get('ddom')) ? store.get('ddom') : o.domains[0];
    c.innerHTML = `<div class="toolbar"><select id="dd" style="width:auto">${o.domains.map((d) => `<option ${d === dom0 ? 'selected' : ''}>${esc(d)}</option>`).join('')}</select>
      <button class="btn primary" id="rr">${ic('refresh')}Re-check</button><span class="sp"></span><span class="muted mp-small" id="dip"></span></div><div id="dv"></div>`;
    const run = async () => {
      const dom = $('#dd', c).value; store.set('ddom', dom);
      const v = $('#dv', c);
      v.innerHTML = `<div class="card mp-load">${ic('refresh', 'mp-spin')}Looking up DNS for ${esc(dom)}…</div>`;
      const d = await GET(`${API}/deliver/${enc(dom)}`);
      $('#dip', c).textContent = `Server ${d.ip} · HELO ${d.helo}`;
      const fails = d.checks.filter((x) => x.status === 'fail').length;
      const sendFrom = o.mailboxes.filter((b) => b.domain === dom);
      v.innerHTML = `<div class="card mp-head mp-in">${ring(d.score)}<div class="mp-verdict"><h3>${d.score >= 85 ? 'Mail from this domain should land in the inbox.' : d.score >= 60 ? 'Mostly fine - a few records need attention.' : 'Mail from this domain is likely to be rejected or marked as spam.'}</h3>
        <p class="muted">${fails ? `${fails} check${fails > 1 ? 's' : ''} failing.` : 'All required checks pass.'} ${d.zone ? 'The DNS zone is hosted on this panel, so <b>Fix</b> writes the record for you.' : 'DNS is hosted elsewhere: copy the expected records to your DNS provider.'}</p>
        <div class="pills">${d.checks.map((x) => `<a class="mp-pill" href="#mp-${x.key}">${dot(x.status)}${esc(x.label)}</a>`).join('')}</div></div></div>
        <div class="card mp-in"><h3>${ic('list')}DNS records</h3>${d.checks.map((x, n) => `<div class="mp-check mp-in" id="mp-${x.key}" style="--d:${n * 40}ms">
          <div class="mp-check-h">${dot(x.status)}<b>${esc(x.label)}</b><span class="tag ${STATUS_TAG[x.status]}">${STATUS_TXT[x.status]}</span><span class="sp"></span>
          ${x.status !== 'ok' && x.fixable && d.zone && (x.key !== 'DKIM' || d.dkim) ? `<button class="btn sm primary" data-fix="${x.key}">${ic('bolt')}Fix</button>` : ''}
          ${x.key === 'BIMI' && d.zone ? `<button class="btn sm" data-bimi>${ic('plus')}Set logo</button>` : ''}</div>
          <p class="muted mp-small">${esc(x.tip)}</p><div class="mp-found"><span>Found</span><code>${esc(x.found)}</code></div>
          ${x.key !== 'PTR' ? recLine(x.expected) + (x.expected.extra ? recLine(x.expected.extra) : '') + (x.expected.note ? `<p class="muted mp-small">${esc(x.expected.note)}</p>` : '') : `<div class="mp-found"><span>Expected</span><code>${esc(x.expected.name)} &rarr; ${esc(x.expected.value)}</code></div>`}</div>`).join('')}</div>
        <div class="grid g2 mp-cols">
          <div class="card mp-in"><h3>${ic('key')}DKIM signing key</h3><p class="muted mp-small">${d.dkim ? 'Outgoing mail is signed with the <code>default</code> selector. Rotating creates a new 2048-bit key; publish it right away (done for you when DNS is hosted here). The old key is kept on the server.' : 'No key yet. Generate one, then publish the TXT record.'}</p>
            <div class="mp-acts"><button class="btn ${d.dkim ? '' : 'primary'}" id="dk">${ic('key')}${d.dkim ? 'Rotate key' : 'Generate key'}</button></div><div id="dkr"></div></div>
          ${dmarcCard(dom, d.dmarc, d.zone)}
          <div class="card mp-in"><h3>${ic('ban')}Blacklist check<span class="sp"></span><button class="btn sm" id="rb">${ic('refresh')}Check now</button></h3><div id="rbl"><p class="muted mp-small">Checks the server IP against 15 common DNS blacklists (Spamhaus, SpamCop, Barracuda, SORBS, UCEPROTECT and more).</p></div></div>
          <div class="card mp-in"><h3>${ic('mpsend')}Send a test message</h3>
            <p class="muted mp-small">Send to your own Gmail/Outlook, or to the address shown on <a href="https://www.mail-tester.com/" target="_blank" rel="noopener">mail-tester.com</a> for a spam score. The SMTP log for that message appears below.</p>
            <div class="row2"><label>From<select id="tf">${sendFrom.length ? sendFrom.map((b) => `<option>${esc(b.email)}</option>`).join('') : `<option>postmaster@${esc(dom)}</option>`}</select></label>
            <label>To<input id="tt" type="email" placeholder="test-abc123@srv1.mail-tester.com"></label></div>
            <div class="mp-acts"><button class="btn primary" id="ts">${ic('mpsend')}Send test</button></div><pre class="log mp-tlog" id="tl" hidden></pre></div>
        </div>`;
      requestAnimationFrame(() => setTimeout(() => $$('.mp-ring-v', v).forEach((r) => r.style.strokeDashoffset = r.dataset.off), 30));
      wireCopy(v);
      const dmRoot = v; const upd = () => dmarcPreview(dmRoot, dom);
      $$('#dm input, #dm select', v).forEach((x) => { x.oninput = upd; x.onchange = upd; }); upd();
      $('#dmc', v).onclick = () => copy($('#dmv', v).textContent);
      if ($('#dma', v)) $('#dma', v).onclick = async () => { const f = upd(); const j = await POST(`${API}/deliver/${enc(dom)}/fix`, {key: 'DMARC', dmarc: f}); toast(j.msg); run(); };
      $('#dk', v).onclick = async () => {
        if (d.dkim && !await confirmBox('Rotate the DKIM key? Mail signed after this needs the new DNS record to verify.', 'Rotate key')) return;
        const j = await POST(`${API}/dkim/${enc(dom)}`); toast(j.msg);
        $('#dkr', v).innerHTML = recLine({type: 'TXT', name: j.data.name, value: j.data.record}); wireCopy($('#dkr', v));
      };
      $('#rb', v).onclick = () => rblRun($('#rbl', v), true);
      $('#ts', v).onclick = async () => {
        const to = $('#tt', v).value.trim(); if (!to) { toast('Enter the destination address', true); return; }
        const btn = $('#ts', v); btn.disabled = true;
        try {
          const j = await POST(`${API}/test/send`, {from: $('#tf', v).value, to}); toast(j.msg);
          const pre = $('#tl', v); pre.hidden = false; pre.textContent = `Message-ID ${j.data.mid}\nWaiting for log lines…`;
          for (let i = 0; i < 20; i++) {
            await new Promise((r) => setTimeout(r, 2000));
            if (!document.body.contains(pre)) return;
            const l = await GET(`${API}/test/log?mid=${enc(j.data.mid)}`);
            pre.innerHTML = l.lines.length ? l.lines.map((x) => esc(x).replace(/status=(sent|deferred|bounced)/, (m, s) => `<b class="mp-s-${s}">${m}</b>`)).join('\n') : 'Waiting for log lines…';
            if (l.done) break;
          }
        } finally { btn.disabled = false; }
      };
      v.onclick = async (e) => {
        const fx = e.target.closest('[data-fix]');
        if (fx) {
          const names = {MX: 'replace the MX records', A: 'point the mail host to this server', SPF: 'update the SPF record', DKIM: 'publish the DKIM key', DMARC: 'publish a DMARC record', MTASTS: 'publish MTA-STS (testing mode)', TLSRPT: 'publish a TLS-RPT record'};
          if (!await confirmBox(`This will ${names[fx.dataset.fix] || 'write the record'} in the ${esc(dom)} DNS zone.`, 'Fix it')) return;
          fx.disabled = true;
          try { const j = await POST(`${API}/deliver/${enc(dom)}/fix`, {key: fx.dataset.fix}); toast(j.msg); run(); } finally { fx.disabled = false; }
        }
        if (e.target.closest('[data-bimi]')) modal({title: 'BIMI brand logo', okText: 'Publish', body: `<label>Logo URL (https, SVG Tiny-PS)<input name="bimi" placeholder="https://${esc(dom)}/logo.svg"></label><p class="muted mp-small">Gmail also needs a Verified Mark Certificate; Apple Mail and Yahoo show the logo without one when DMARC is quarantine or reject.</p>`,
          onOk: async (r) => { const j = await POST(`${API}/deliver/${enc(dom)}/fix`, {key: 'BIMI', bimi: formData(r).bimi}); toast(j.msg); run(); }});
      };
    };
    $('#dd', c).onchange = run; $('#rr', c).onclick = run;
    run();
  }

  // ------------------------------------------------------------------ Mailing lists
  function listModal(o, l, done) {
    modal({title: l ? `Mailing list: ${l.address}` : 'New mailing list', wide: true, okText: 'Save list', body: `
      ${l ? '' : `<div class="row2"><label>List address<input name="local" placeholder="team"></label><label>Domain<select name="domain">${o.domains.map((d) => `<option>${esc(d)}</option>`).join('')}</select></label></div>`}
      <label>Name (optional)<input name="name" maxlength="80" value="${esc(l ? l.name : '')}" placeholder="Sales team"></label>
      <label>Members (one address per line)<textarea name="members" rows="7" placeholder="alice@example.com&#10;bob@gmail.com">${esc(l ? l.members.split(' ').join('\n') : '')}</textarea></label>
      <div class="row2"><label>Who can post<select name="posting">${[['members', 'Members and owners'], ['owner', 'Owners only (announcements)'], ['open', 'Anyone']].map(([v, t]) => `<option value="${v}" ${(l ? l.posting : 'members') === v ? 'selected' : ''}>${t}</option>`).join('')}</select></label>
      <label>Owners (one per line)<textarea name="owners" rows="2">${esc(l ? l.owners.split(' ').join('\n') : '')}</textarea></label></div>
      <p class="muted mp-small">Messages to the list are copied to every member by the mail server. Posting rights are checked against the sender address of the message.</p>`,
    onOk: async (r) => { const f = formData(r); if (l) f.id = l.id; const j = await POST(`${API}/lists`, f); toast(j.msg); done(); }});
  }

  async function listsTab(c, o, go) {
    const rows = await GET(`${API}/lists`);
    const POST_TXT = {members: 'Members', owner: 'Owners only', open: 'Anyone'};
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="nl" ${o.domains.length ? '' : 'disabled'}>${ic('plus')}New mailing list</button></div>
      <div class="card tbl-wrap">${rows.length ? `<table><tr><th>List</th><th>Members</th><th>Who can post</th><th>Created</th><th>Actions</th></tr>${rows.map((l) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('mplist')}</span><div><b>${esc(l.address)}</b>${l.name ? `<br><small class="muted">${esc(l.name)}</small>` : ''}</div></div></td>
        <td class="num">${l.count}</td><td><span class="tag ${l.posting === 'open' ? 'warn' : 'blue'}">${POST_TXT[l.posting]}</span></td><td class="num">${fmtDate(l.created)}</td>
        <td class="acts"><button class="link" data-ed="${l.id}">Edit</button><button class="link red" data-del="${l.id}" data-a="${esc(l.address)}">Delete</button></td></tr>`).join('')}</table>`
        : empty('mplist', 'No mailing lists. A list is one address that delivers to many people.')}</div>`;
    $('#nl', c).onclick = () => listModal(o, null, () => go('lists'));
    c.onclick = async (e) => {
      const b = e.target.closest('[data-ed],[data-del]'); if (!b) return;
      if (b.dataset.ed) listModal(o, rows.find((x) => x.id === +b.dataset.ed), () => go('lists'));
      if (b.dataset.del && await confirmBox(`Delete the list <b>${esc(b.dataset.a)}</b>? Mail to it will bounce.`, 'Delete')) { const j = await POST(`${API}/lists/${b.dataset.del}/delete`); toast(j.msg); go('lists'); }
    };
  }

  // ------------------------------------------------------------------ Filters
  const FIELDS = [['from', 'From'], ['to', 'To / Cc'], ['subject', 'Subject'], ['reply-to', 'Reply-To'], ['list-id', 'List-Id'], ['sender', 'Sender']];
  const OPS = [['contains', 'contains'], ['not_contains', 'does not contain'], ['is', 'is exactly'], ['begins', 'begins with'], ['ends', 'ends with']];
  const ACTS = [['move', 'Move to folder'], ['move_read', 'Move to folder and mark read'], ['forward', 'Forward (no copy kept)'], ['forward_copy', 'Forward and keep a copy'], ['read', 'Mark as read'], ['flag', 'Flag / star'], ['discard', 'Delete silently']];
  const condRow = (cd = {}) => `<div class="mp-cond"><select data-k="field">${FIELDS.map(([v, t]) => `<option value="${v}" ${cd.field === v ? 'selected' : ''}>${t}</option>`).join('')}</select>
    <select data-k="op">${OPS.map(([v, t]) => `<option value="${v}" ${cd.op === v ? 'selected' : ''}>${t}</option>`).join('')}</select>
    <input data-k="value" value="${esc(cd.value || '')}" placeholder="text"><button class="link red" data-rm aria-label="Remove condition">${ic('trash')}</button></div>`;

  function filterModal(email, f, done) {
    f = f || {match: 'all', conds: [{field: 'from', op: 'contains'}], action: 'move', stop: 1, enabled: 1};
    const m = modal({title: f.id ? 'Edit filter' : `New filter for ${email}`, wide: true, okText: 'Save filter', body: `
      <label>Filter name<input name="name" value="${esc(f.name || '')}" placeholder="Invoices to their folder"></label>
      <div class="mp-inline"><span>If</span><select name="match" style="width:auto"><option value="all">all</option><option value="any" ${f.match === 'any' ? 'selected' : ''}>any</option></select><span>of these are true:</span></div>
      <div id="conds">${f.conds.map(condRow).join('')}</div><button class="btn sm" id="ac">${ic('plus')}Add condition</button>
      <div class="row2" style="margin-top:14px"><label>Then<select name="action">${ACTS.map(([v, t]) => `<option value="${v}" ${f.action === v ? 'selected' : ''}>${t}</option>`).join('')}</select></label>
      <label id="tg">Folder / address<input name="target" value="${esc(f.target || '')}"></label></div>
      <div class="mp-sws">${sw('stop', f.stop, 'Stop here', 'Do not run later filters, spam rules or the autoresponder')}${sw('enabled', f.enabled, 'Enabled')}</div>`,
    onOk: async (r) => {
      const conds = $$('.mp-cond', r).map((x) => ({field: $('[data-k=field]', x).value, op: $('[data-k=op]', x).value, value: $('[data-k=value]', x).value}));
      const fd = formData(r); delete fd.value; delete fd.field; delete fd.op;
      const j = await POST(`${API}/filters`, {...fd, conds, email, id: f.id}); toast(j.msg); done();
    }});
    const r = m.root;
    const tg = () => { const a = $('[name=action]', r).value; const t = $('#tg', r); t.hidden = !/move|forward/.test(a); t.firstChild.textContent = /forward/.test(a) ? 'Forward to address' : 'Folder (use . for subfolders, e.g. Clients.Acme)'; };
    $('[name=action]', r).onchange = tg; tg();
    $('#ac', r).onclick = () => { if ($$('.mp-cond', r).length < 5) $('#conds', r).insertAdjacentHTML('beforeend', condRow()); };
    $('#conds', r).onclick = (e) => { if (e.target.closest('[data-rm]') && $$('.mp-cond', r).length > 1) e.target.closest('.mp-cond').remove(); };
  }

  async function filtersTab(c, o, go) {
    if (!o.mailboxes.length) { c.innerHTML = `<div class="card">${empty('mpfilter', 'Create a mailbox on the Email page first')}</div>`; return; }
    const em = o.mailboxes.some((b) => b.email === store.get('fbox')) ? store.get('fbox') : o.mailboxes[0].email;
    c.innerHTML = `${o.components.sieve ? '' : `<div class="hero-note">${ic('info')}<div>Dovecot Sieve is not installed yet, so filters are saved but not applied. ${o.admin ? 'Run <b>Setup</b> on this page.' : 'Ask your provider to enable it.'}</div></div>`}
      <div class="toolbar"><select id="fb" style="width:auto;max-width:100%">${o.mailboxes.map((b) => `<option ${b.email === em ? 'selected' : ''}>${esc(b.email)}</option>`).join('')}</select>
      <button class="btn primary" id="nf">${ic('plus')}New filter</button><span class="sp"></span><button class="btn" id="sv">${ic('code')}View script</button></div><div id="fl"></div>`;
    const load = async () => {
      const email = $('#fb', c).value; store.set('fbox', email);
      const d = await GET(`${API}/filters?email=${enc(email)}`);
      const opTxt = Object.fromEntries(OPS), fTxt = Object.fromEntries(FIELDS), aTxt = Object.fromEntries(ACTS);
      $('#fl', c).innerHTML = d.filters.length ? `<div class="mp-filters">${d.filters.map((f, n) => `<div class="card mp-filter mp-in ${f.enabled ? '' : 'off'}" style="--d:${n * 35}ms">
        <div class="mp-fn"><span class="mp-num">${n + 1}</span><b>${esc(f.name)}</b>${f.enabled ? '' : '<span class="tag">Off</span>'}<span class="sp"></span>
          <button class="link" data-up="${f.id}" ${n ? '' : 'disabled'} aria-label="Move up">${ic('up')}</button><button class="link" data-dn="${f.id}" ${n < d.filters.length - 1 ? '' : 'disabled'} aria-label="Move down">${ic('down')}</button>
          <button class="link" data-ed="${f.id}">Edit</button><button class="link red" data-del="${f.id}">Delete</button></div>
        <div class="mp-fx"><span class="muted">If ${f.conds.length > 1 ? (f.match === 'any' ? 'any' : 'all') + ':' : ''}</span>${f.conds.map((x) => `<span class="mp-chip">${esc(fTxt[x.field])} ${esc(opTxt[x.op])} <b>${esc(x.value)}</b></span>`).join('')}
          <span class="muted">then</span><span class="mp-chip act">${esc(aTxt[f.action])}${f.target ? ` <b>${esc(f.target)}</b>` : ''}</span>${f.stop ? '<span class="muted mp-small">and stop</span>' : ''}</div></div>`).join('')}</div>`
        : `<div class="card">${empty('mpfilter', 'No filters for this mailbox. Filters sort, forward or delete mail as it arrives, before spam rules and the autoresponder.')}</div>`;
      $('#nf', c).onclick = () => filterModal(email, null, load);
      $('#sv', c).onclick = () => modal({title: `Sieve script: ${email}`, wide: true, cancelText: 'Close', body: `<pre class="log">${esc(d.script)}</pre>`});
      $('#fl', c).onclick = async (e) => {
        const b = e.target.closest('[data-up],[data-dn],[data-ed],[data-del]'); if (!b) return;
        if (b.dataset.up || b.dataset.dn) { await POST(`${API}/filters/${b.dataset.up || b.dataset.dn}/move`, {dir: b.dataset.up ? 'up' : 'down'}); load(); }
        if (b.dataset.ed) filterModal(email, d.filters.find((x) => x.id === +b.dataset.ed), load);
        if (b.dataset.del && await confirmBox('Delete this filter?', 'Delete')) { await POST(`${API}/filters/${b.dataset.del}/delete`); toast('Filter deleted'); load(); }
      };
    };
    $('#fb', c).onchange = load;
    load();
  }

  // ------------------------------------------------------------------ Migration
  const PRESETS = [['', 'Other server'], ['imap.gmail.com', 'Gmail / Google Workspace'], ['outlook.office365.com', 'Outlook / Microsoft 365'], ['imap.mail.yahoo.com', 'Yahoo'],
    ['imap.zoho.com', 'Zoho'], ['imap.titan.email', 'Titan (Hostinger)'], ['imap.secureserver.net', 'GoDaddy']];

  async function migrateTab(c, o, go) {
    const d = await GET(`${API}/migrations`);
    const em = o.mailboxes.some((b) => b.email === store.get('mbox')) ? store.get('mbox') : (o.mailboxes[0] || {}).email;
    c.innerHTML = `<div class="grid g2 mp-cols"><div class="card mp-in"><h3>${ic('down')}Import mail from another server</h3>
      ${d.imapsync ? '' : `<div class="hero-note">${ic('alert')}<div>imapsync is not installed. ${o.admin ? 'Run <b>Setup</b> on this page.' : 'Ask your provider to enable migrations.'}</div></div>`}
      ${o.mailboxes.length ? `<div id="mf"><label>Copy into mailbox<select name="email">${o.mailboxes.map((b) => `<option ${b.email === em ? 'selected' : ''}>${esc(b.email)}</option>`).join('')}</select></label>
      <label>Old provider<select id="pre">${PRESETS.map(([h, t]) => `<option value="${h}">${t}</option>`).join('')}</select></label>
      <div class="row3"><label>IMAP server<input name="host" placeholder="mail.oldhost.com"></label><label>Port<input name="port" type="number" value="993"></label>
      <label>Security<select name="security"><option value="ssl">SSL/TLS</option><option value="tls">STARTTLS</option><option value="none">None</option></select></label></div>
      <div class="row2"><label>Username on the old server<input name="user" autocomplete="off"></label><label>Password<input name="password" type="password" autocomplete="new-password"></label></div>
      <p class="muted mp-small">Gmail and Microsoft accounts need an <b>app password</b>. The password is used only by this import task: it is passed in a temporary file readable by root, never saved and masked in the log. Existing mail is kept; running it again copies only new messages.</p>
      <div class="mp-acts end"><button class="btn primary" id="mg" ${d.imapsync ? '' : 'disabled'}>${ic('play')}Start import</button></div></div>` : empty('inbox', 'Create a mailbox first')}</div>
      <div class="card tbl-wrap mp-in"><h3 style="padding:8px 4px 0">${ic('clock')}Recent imports</h3>${d.migrations.length ? `<table><tr><th>Mailbox</th><th>From</th><th>Status</th><th></th></tr>${d.migrations.map((m) => `<tr>
        <td><b>${esc(m.email)}</b><br><small class="muted">${fmtTime(m.created)}</small></td><td class="wrap">${esc(m.remote_user)}<br><small class="muted">${esc(m.host)}:${m.port}</small></td>
        <td><span class="tag ${m.status === 'success' ? 'ok' : m.status === 'running' ? 'blue' : 'bad'}">${esc(m.status)}</span></td><td class="acts"><button class="link" data-log="${m.task_id}">Log</button></td></tr>`).join('')}</table>` : empty('clock', 'No imports yet')}</div></div>`;
    if ($('#pre', c)) $('#pre', c).onchange = (e) => { if (e.target.value) { $('[name=host]', c).value = e.target.value; $('[name=port]', c).value = 993; $('[name=security]', c).value = 'ssl'; } };
    if ($('#mg', c)) $('#mg', c).onclick = async () => {
      const f = formData($('#mf', c)); delete f[''];
      const j = await POST(`${API}/migrate`, f); $('[name=password]', c).value = ''; toast(j.msg);
      watchTask(j.data.task, `Import into ${f.email}`, () => go('migrate'));
    };
    c.onclick = (e) => { const b = e.target.closest('[data-log]'); if (b) watchTask(+b.dataset.log, 'Mail import log'); };
  }

  // ------------------------------------------------------------------ Mail logs
  function msgRow(m, n) {
    const t = m.rcpts[0] || {};
    return `<div class="mp-msg mp-in" style="--d:${Math.min(n, 15) * 20}ms"><button class="mp-msg-h" aria-expanded="false">
      <span class="tag ${MSG_TAG[m.status] || 'blue'}">${esc(m.status)}</span>
      <span class="mp-msg-a"><b>${esc(m.from || '(bounce)')}</b> ${ic('right')} ${esc(m.rcpts.map((r) => r.addr).join(', ') || '-')}</span>
      <span class="muted mp-small mp-msg-t">${m.time ? fmtTime(m.time) : ''}</span>${ic('chev', 'mp-chev')}</button>
      <div class="mp-msg-b">${t.explain ? `<div class="hero-note">${ic('info')}<div><b>${esc(t.explain)}</b>${t.reason ? `<br><small class="muted">${esc(t.reason)}</small>` : ''}</div></div>` : ''}
        <div class="kv mp-kv"><span>Queue ID</span><span><code>${esc(m.qid || '-')}</code></span><span>Message-ID</span><span><code>${esc(m.msgid || '-')}</code></span>
        ${m.client ? `<span>Client</span><span>${esc(m.client)}</span>` : ''}${m.size ? `<span>Size</span><span>${fmtBytes(m.size)}</span>` : ''}
        ${m.rcpts.map((r) => `<span>${esc(r.addr)}</span><span><span class="tag ${MSG_TAG[r.status] || 'blue'}">${esc(r.status)}</span> ${r.dsn ? `<code>${esc(r.dsn)}</code>` : ''} <small class="muted">${esc(r.relay || '')}</small></span>`).join('')}</div>
        <ol class="mp-tl">${m.events.map((e) => `<li><span class="mp-tl-t">${e.t ? new Date(e.t * 1000).toLocaleTimeString() : ''}</span><b>${esc(e.svc)}</b><span>${esc(e.text)}</span></li>`).join('')}</ol></div></div>`;
  }

  async function logsTab(c, o) {
    const st = store.get('lst', '');
    c.innerHTML = `<div class="toolbar mp-logbar"><input id="lq" list="mp-addr" placeholder="${o.admin ? 'Address, domain, Message-ID or queue ID' : 'Address, Message-ID or queue ID'}" value="${esc(store.get('lq', ''))}">
      <datalist id="mp-addr">${[...o.domains, ...o.mailboxes.map((b) => b.email)].map((x) => `<option value="${esc(x)}">`).join('')}</datalist>
      <div class="pills" id="lp">${[['', 'All'], ['sent', 'Delivered'], ['deferred', 'Deferred'], ['bounced', 'Bounced'], ['rejected', 'Rejected']].map(([v, t]) => `<button data-s="${v}" class="${st === v ? 'on' : ''}">${t}</button>`).join('')}</div>
      <button class="btn primary" id="lg">${ic('search')}Search</button></div><div id="lo"></div>`;
    let status = st;
    const run = async () => {
      const q = $('#lq', c).value.trim(); store.set('lq', q); store.set('lst', status);
      $('#lo', c).innerHTML = `<div class="card mp-load">${ic('refresh', 'mp-spin')}Reading the mail log…</div>`;
      const d = await GET(`${API}/logs?q=${enc(q)}&status=${enc(status)}`);
      const cnt = Object.entries(d.counts).map(([k, v]) => `<span class="tag ${MSG_TAG[k] || 'blue'}">${v} ${esc(k)}</span>`).join(' ');
      $('#lo', c).innerHTML = d.messages.length ? `<p class="mp-small muted">${cnt} <span>· newest first · source ${esc(d.source)}</span></p><div class="card mp-msgs">${d.messages.map(msgRow).join('')}</div>`
        : `<div class="card">${empty('search', 'No messages match. The log only covers recent days (log rotation).')}</div>`;
    };
    $('#lp', c).onclick = (e) => { const b = e.target.closest('[data-s]'); if (!b) return; status = b.dataset.s; $$('#lp button', c).forEach((x) => x.classList.toggle('on', x === b)); run(); };
    $('#lg', c).onclick = run;
    $('#lq', c).onkeydown = (e) => { if (e.key === 'Enter') run(); };
    c.onclick = (e) => { const h = e.target.closest('.mp-msg-h'); if (!h) return; const m = h.parentElement; const on = m.classList.toggle('open'); h.setAttribute('aria-expanded', on); };
    run();
  }

  // ------------------------------------------------------------------ Webmail
  async function webmailTab(c, o, go) {
    const d = await GET(`${API}/webmail`);
    c.innerHTML = `<div class="card mp-in mp-wm"><div class="mp-wm-h">${logo('roundcube', 40)}<div><h3 style="margin:0">Roundcube webmail</h3>
        <p class="muted mp-small" style="margin:4px 0 0">${d.installed ? `Installed${d.db ? ` · ${d.db === 'mysql' ? 'MariaDB' : 'SQLite'} database` : ''}${d.php ? ` · PHP ${esc(d.php)}` : ''}. Turn it on per domain to serve it at <code>https://your-domain/webmail/</code> with that site's SSL certificate.` : 'Not installed yet.'}</p></div><span class="sp"></span>
        ${d.installed ? '<span class="tag ok">Installed</span>' : d.admin ? `<button class="btn primary" id="wi">${ic('down')}Install webmail</button>` : '<span class="tag warn">Ask your provider</span>'}</div></div>
      <div class="card tbl-wrap mp-in">${d.domains.length ? `<table><tr><th>Mail domain</th><th>Served by website</th><th>Webmail</th><th></th></tr>${d.domains.map((w) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('globe')}</span><b>${esc(w.domain)}</b></div></td>
        <td>${w.site ? `${esc(w.site)} ${w.ssl ? '<span class="tag ok">SSL</span>' : '<span class="tag warn">No SSL</span>'}` : '<span class="muted">No website for this domain</span>'}</td>
        <td>${w.enabled ? `<a href="${esc(w.url)}" target="_blank" rel="noopener">${esc(w.url)}</a>` : '<span class="muted">Off</span>'}</td>
        <td class="acts">${w.site && d.installed ? `<button class="link ${w.enabled ? 'red' : ''}" data-wm="${esc(w.domain)}" data-on="${w.enabled ? '' : '1'}">${w.enabled ? 'Turn off' : 'Turn on'}</button>` : ''}</td></tr>`).join('')}</table>` : empty('mail', 'No mail domains yet')}</div>
      ${d.port8090 ? `<p class="muted mp-small">The App Store webmail on port 8090 also works: <a href="http://${esc(location.hostname)}:8090/" target="_blank" rel="noopener">http://${esc(location.hostname)}:8090/</a></p>` : ''}
      ${d.domains.some((w) => w.enabled && !w.ssl) ? `<div class="hero-note">${ic('lock')}<div>Issue an SSL certificate for the website before people log in, so passwords are not sent unencrypted.</div></div>` : ''}`;
    if ($('#wi', c)) $('#wi', c).onclick = async () => { const j = await POST(`${API}/webmail/install`); watchTask(j.data.task, 'Install Roundcube webmail', () => go('webmail')); };
    c.onclick = async (e) => {
      const b = e.target.closest('[data-wm]'); if (!b) return; b.disabled = true;
      try { const j = await POST(`${API}/webmail/${enc(b.dataset.wm)}`, {enabled: !!b.dataset.on}); toast(j.msg); go('webmail'); } finally { b.disabled = false; }
    };
  }

  // ------------------------------------------------------------------ Setup (admin)
  async function setupTab(c, o, go) {
    const d = await GET(`${API}/setup`);
    const C = d.components;
    const items = [['mail', 'Mail server (Postfix + Dovecot)', 'App Store item "Mail Server"'], ['integrated', 'Email Pro wired into Postfix/Dovecot', 'virtual maps, policy check, deny/master passdb'],
      ['policy', 'Policy daemon (eclat-mailpolicy)', 'send limits, suspensions, list posting, plus-addressing'], ['sync', 'Map sync watcher', 'rebuilds alias maps when mailboxes change'],
      ['sieve', 'Dovecot Sieve', 'filters, autoresponders, spam rules'], ['opendkim', 'OpenDKIM tools', 'DKIM keys'], ['imapsync', 'imapsync', 'IMAP migration'],
      ['doveadm', 'doveadm', 'quota usage, kick sessions'], ['dnspython', 'dnspython', 'DNS and blacklist checks'], ['roundcube', 'Roundcube', 'webmail']];
    c.innerHTML = `<div class="grid g2 mp-cols"><div class="card mp-in"><h3>${ic('server')}Components<span class="sp"></span><button class="btn primary" id="su">${ic('bolt')}${C.integrated && C.policy ? 'Re-run setup' : 'Set up Email Pro'}</button></h3>
      <div class="mp-comp">${items.map(([k, t, s], n) => `<div class="mp-in" style="--d:${n * 30}ms">${dot(C[k] ? 'ok' : 'fail')}<span><b>${t}</b><small>${s}</small></span></div>`).join('')}</div>
      <p class="muted mp-small">Setup installs <code>${esc(d.packages)}</code>, writes the policy daemon, systemd units and Dovecot/Postfix settings. It is safe to run again.</p></div>
      <div class="card mp-in" id="sf"><h3>${ic('gear')}Defaults</h3>
        <label>Default send limit per mailbox (recipients per hour, 0 = unlimited)<input type="number" name="rate_default" min="0" value="${d.rate_default}"></label>
        <label>Mail server host name shown to mail apps (empty = Postfix myhostname)<input name="client_host" value="${esc(d.client_host)}" placeholder="mail.example.com"></label>
        <p class="muted mp-small">Customer plans may cap the limit with a <code>mail_send_hour</code> plan value; customers can only lower it.</p>
        <div class="mp-acts end"><button class="btn primary" id="ss">Save</button></div></div></div>`;
    $('#su', c).onclick = async () => { const j = await POST(`${API}/setup`); watchTask(j.data.task, 'Set up Email Pro', () => go('setup')); };
    $('#ss', c).onclick = async () => { const j = await POST(`${API}/settings`, formData($('#sf', c))); toast(j.msg); };
  }

  // ------------------------------------------------------------------ page
  EC.page({key: 'mailpro', crumb: 'Email Pro', heading: 'Email <em>pro.</em>', sub: 'Webmail, deliverability, lists, filters, migration and mail logs',
    icon: 'mail', section: 'Hosting', after: 'mail', view: async (el) => {
      const o = await GET(`${API}/`);
      const TABS = [['boxes', 'Mailboxes', 'inbox', boxesTab], ['domains', 'Domains', 'globe', domainsTab], ['deliver', 'Deliverability', 'shield', deliverTab],
        ['lists', 'Mailing lists', 'mplist', listsTab], ['filters', 'Filters', 'mpfilter', filtersTab], ['migrate', 'Migration', 'down', migrateTab],
        ['logs', 'Mail logs', 'search', logsTab], ['webmail', 'Webmail', 'mail', webmailTab]];
      if (o.admin) TABS.push(['setup', 'Setup', 'gear', setupTab]);
      const warn = !o.components.mail ? `Install the <b>Mail Server</b> from the <a href="#apps">App Store</a> first.`
        : !o.components.integrated ? (o.admin ? 'Email Pro is not wired into the mail server yet: open <b>Setup</b> and click <b>Set up Email Pro</b>. Settings are saved meanwhile.' : 'Some features are not active on this server yet. Your provider can enable them.') : '';
      el.innerHTML = `${warn ? `<div class="hero-note">${ic('info')}<div>${warn}</div></div>` : ''}
        <div class="mp-stats">${[['globe', 'Domains', o.domains.length], ['inbox', 'Mailboxes', o.mailboxes.length], ['forward', 'Alias domains', o.aliases.length], ['mplist', 'Mailing lists', o.lists]]
          .map(([i, t, v], n) => `<div class="mp-stat mp-in" style="--d:${n * 50}ms">${ic(i)}<span><b>${v}</b><small>${t}</small></span></div>`).join('')}</div>
        <div class="tabs mp-tabs" role="tablist">${TABS.map(([k, l, i]) => `<button data-tab="${k}" role="tab">${ic(i)}<span>${l}</span></button>`).join('')}</div><div id="mp-c" class="mp-c"></div>`;
      const c = $('#mp-c', el);
      let seq = 0;
      const go = async (k) => {
        if (!TABS.some((t) => t[0] === k)) k = 'boxes';
        store.set('tab', k); const my = ++seq;
        $$('.mp-tabs [data-tab]', el).forEach((b) => { const on = b.dataset.tab === k; b.classList.toggle('on', on); b.setAttribute('aria-selected', on); if (on && b.scrollIntoView) b.scrollIntoView({block: 'nearest', inline: 'nearest'}); });
        c.onclick = null; c.innerHTML = `<div class="mp-load">${ic('refresh', 'mp-spin')}Loading…</div>`;
        const oo = ['filters', 'deliver', 'logs', 'migrate', 'lists'].includes(k) ? await GET(`${API}/`) : o;
        if (my !== seq) return;
        try { await TABS.find((t) => t[0] === k)[3](c, oo, go); } catch (e) { if (my === seq) c.innerHTML = `<div class="card">${empty('alert', esc(e.message || 'Could not load'))}</div>`; }
      };
      $$('.mp-tabs [data-tab]', el).forEach((b) => b.onclick = () => go(b.dataset.tab));
      go(store.get('tab', 'boxes'));
    }});
})();
