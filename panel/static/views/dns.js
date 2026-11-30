/* DNS Zone Editor (BIND9) */
'use strict';
(() => {
  EC.icon('dns', '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z"/><circle cx="12" cy="12" r="1.6"/>');

  const TYPES = ['A', 'AAAA', 'CNAME', 'MX', 'TXT', 'SRV', 'CAA', 'NS'];
  const TCOL = {A: 'ok', AAAA: 'ok', CNAME: 'blue', MX: 'violet', TXT: 'warn', SRV: 'blue', CAA: 'bad', NS: 'violet'};
  const HINT = {A: 'IPv4 address, e.g. 203.0.113.10', AAAA: 'IPv6 address, e.g. 2001:db8::1', CNAME: 'Target host, e.g. example.net (or www)',
    MX: 'Mail server host, e.g. mail.example.com', TXT: 'Text, e.g. v=spf1 mx ~all', SRV: 'Target host, e.g. sip.example.com',
    CAA: '0 issue "letsencrypt.org"', NS: 'Nameserver host, e.g. ns1.example.net'};
  const fmtVal = (r) => r.type === 'MX' ? `<span class="muted">${r.priority}</span> ${esc(r.value)}` :
    r.type === 'SRV' ? `<span class="muted">${r.priority} ${r.weight} ${r.port}</span> ${esc(r.value)}` : esc(r.value);

  EC.page({
    key: 'dns', crumb: 'DNS Zones', heading: 'DNS zone <em>editor.</em>', sub: 'Host the DNS of your domains on this server',
    icon: 'dns', section: 'Hosting', after: 'mail',
    view: async (el) => {
      const {zones, info} = await GET('/api/dns/');
      el.innerHTML = `${info.bind ? '' : `<div class="hero-note">${ic('info')}<div><b>The DNS server (BIND9) is not installed.</b> ${isAdmin() ? 'Install it in the settings card below or from the App Store.' : 'Zones are saved but not served until the administrator installs it.'}</div></div>`}
        <div class="hero-note">${ic('globe')}<div>To use these zones, set your domain's nameservers at the registrar to
          <b>${esc(info.ns1 || 'ns1.<your domain>')}</b> and <b>${esc(info.ns2 || 'ns2.<your domain>')}</b>. Server IP: <code>${esc(info.ip)}</code></div></div>
        <div class="toolbar"><button class="btn primary" id="add">${ic('plus')}Add zone</button><span class="sp"></span><input id="q" placeholder="Search zones…" style="max-width:240px"></div>
        <div class="card tbl-wrap" id="tbl"></div>${isAdmin() ? '<div id="dset"></div>' : ''}`;
      const render = () => {
        const q = $('#q', el).value.toLowerCase(), list = zones.filter((z) => z.domain.includes(q));
        $('#tbl', el).innerHTML = list.length ? `<table><tr><th>Domain</th>${isAdmin() ? '<th>Owner</th>' : ''}<th>Records</th><th>Serial</th><th>Actions</th></tr>${list.map((z) => `<tr>
          <td><div class="name-cell"><span class="ni">${ic('dns')}</span><b>${esc(z.domain)}</b></div></td>${isAdmin() ? `<td>${esc(z.owner || 'admin')}</td>` : ''}
          <td class="num">${z.records}</td><td class="num"><code>${z.serial}</code></td>
          <td class="acts"><button class="link" data-ed="${z.id}">Manage records</button><button class="link" data-ck="${z.id}">Check DNS</button><button class="link red" data-del="${z.id}">Delete</button></td></tr>`).join('')}</table>`
          : empty('dns', zones.length ? 'No zones match' : 'No DNS zones yet. Add one for a domain you host here.');
      };
      render();
      $('#q', el).oninput = render;
      $('#add', el).onclick = async () => {
        const of = await ownerField();
        modal({title: 'Add DNS zone', okText: 'Create zone', body: `
          <label>Domain<input name="domain" list="dns-sug" placeholder="example.com"><datalist id="dns-sug">${(info.suggest || []).map((d) => `<option value="${esc(d)}">`).join('')}</datalist></label>${of}
          <p class="muted" style="font-size:12.5px;margin-bottom:0">Default records are created: SOA, NS, A for @ / www / mail pointing to ${esc(info.ip)}, MX, SPF${isAdmin() ? '' : ' (only domains of your websites can be added)'} and DKIM/DMARC when the domain has email here.</p>`,
        onOk: async (r) => { const j = await POST('/api/dns/', formData(r)); toast(j.msg); route(); }});
      };
      el.onclick = async (e) => {
        const b = e.target.closest('[data-ed],[data-ck],[data-del]'); if (!b) return;
        const z = zones.find((x) => x.id == (b.dataset.ed || b.dataset.ck || b.dataset.del));
        if (b.dataset.ed) zoneEditor(z.id, route);
        if (b.dataset.ck) checkDns(z);
        if (b.dataset.del && await confirmBox(`Delete the DNS zone <b>${esc(z.domain)}</b> and all its records? The domain stops resolving if it uses this server's nameservers.`, 'Delete')) {
          const j = await POST(`/api/dns/${z.id}/delete`); toast(j.msg); route();
        }
      };
      if (isAdmin()) settingsCard($('#dset', el));
    },
  });

  async function checkDns(z) {
    const m = modal({title: `Check DNS: ${z.domain}`, cancelText: 'Close', body: '<p class="muted">Querying public DNS…</p>'});
    try {
      const r = await GET(`/api/dns/${z.id}/check`);
      $('.modal-b', m.root).innerHTML = `<div class="hero-note">${ic(r.ns_ok && r.a_ok ? 'check' : 'alert')}<div>${esc(r.msg)}</div></div>
        <div class="kv"><span>Nameservers (public)</span><span>${r.ns.length ? r.ns.map(esc).join('<br>') : '<span class="muted">none found</span>'} ${pill(r.ns_ok, 'OK', 'Not ours')}</span>
        <span>Expected nameservers</span><span>${r.want_ns.map(esc).join('<br>')}</span>
        <span>A record (public)</span><span>${r.a.length ? r.a.map(esc).join(', ') : '<span class="muted">none</span>'} ${pill(r.a_ok, 'Points here', 'Elsewhere')}</span>
        <span>This server</span><span>${esc(r.ip)}</span></div>`;
    } catch (e) { m.close(); }
  }

  function recordForm(r, ip) {
    const t = r?.type || 'A';
    return `<div class="row2"><label>Type<select name="type">${TYPES.map((x) => `<option ${x === t ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
      <label>Name<input name="name" value="${esc(r?.name ?? '')}" placeholder="@ for the domain itself, or www, blog, _dmarc…"></label></div>
      <div class="row2" data-f="prio"><label>Priority<input type="number" name="priority" value="${r?.priority ?? 10}" min="0" max="65535"></label>
        <label data-f="srv">Weight<input type="number" name="weight" value="${r?.weight ?? 5}" min="0" max="65535"></label></div>
      <div data-f="srv"><label>Port<input type="number" name="port" value="${r?.port || ''}" min="1" max="65535" placeholder="5060"></label></div>
      <label>Value<input name="value" value="${esc(r?.value ?? (t === 'A' ? ip : ''))}"></label>
      <label>TTL (seconds)<select name="ttl">${[[300, '5 minutes'], [900, '15 minutes'], [3600, '1 hour'], [14400, '4 hours'], [86400, '1 day']].map(([v, l]) =>
        `<option value="${v}" ${(r?.ttl || 3600) == v ? 'selected' : ''}>${l}</option>`).join('')}${r && ![300, 900, 3600, 14400, 86400].includes(+r.ttl) ? `<option value="${r.ttl}" selected>${r.ttl}s</option>` : ''}</select></label>`;
  }
  function bindRecordForm(root) {
    const sel = $('[name=type]', root), val = $('[name=value]', root);
    const upd = () => {
      const t = sel.value;
      $$('[data-f=prio]', root).forEach((x) => x.style.display = t === 'MX' || t === 'SRV' ? '' : 'none');
      $$('[data-f=srv]', root).forEach((x) => x.style.display = t === 'SRV' ? '' : 'none');
      val.placeholder = HINT[t] || '';
    };
    sel.onchange = upd; upd();
  }

  async function zoneEditor(zid, refresh) {
    const m = modal({title: 'DNS records', wide: true, cancelText: 'Close', body: '<p class="muted">Loading…</p>'});
    m.onClose = refresh;
    const body = $('.modal-b', m.root);
    let filter = 'All';
    const load = async () => {
      const d = await GET(`/api/dns/${zid}`), z = d.zone, s = d.soa;
      $('.modal-h b', m.root).textContent = `DNS records: ${z.domain}`;
      const recs = d.records.filter((r) => filter === 'All' || r.type === filter);
      body.innerHTML = `<div class="toolbar"><button class="btn primary" id="radd">${ic('plus')}Add record</button>
        <div class="pills">${['All', ...TYPES].map((t) => `<button class="${t === filter ? 'on' : ''}" data-ft="${t}">${t}</button>`).join('')}</div><span class="sp"></span>
        <button class="btn sm" id="rfile">${ic('file')}Zone file</button><button class="btn sm" id="rreset">${ic('refresh')}Reset to defaults</button></div>
        <div class="mini" style="margin:0 0 14px"><span>SOA primary / contact</span><span>${esc(s.primary)} · ${esc(s.email)}</span>
          <span>Serial · refresh · retry · expire · min TTL</span><span>${s.serial} · ${s.refresh} · ${s.retry} · ${s.expire} · ${s.minimum}</span></div>
        <div class="tbl-wrap">${recs.length ? `<table><tr><th>Name</th><th>Type</th><th>Value</th><th>TTL</th><th>Actions</th></tr>${recs.map((r) => `<tr>
          <td><b>${esc(r.name === '@' ? z.domain : r.name + '.' + z.domain)}</b></td><td><span class="tag ${TCOL[r.type] || ''}">${r.type}</span></td>
          <td class="wrap"><code style="word-break:break-all">${fmtVal(r)}</code></td><td class="num">${r.ttl}</td>
          <td class="acts"><button class="link" data-re="${r.id}">Edit</button><button class="link red" data-rd="${r.id}">Delete</button></td></tr>`).join('')}</table>` : empty('dns', 'No records of this type')}</div>`;
      const edit = (r) => {
        const fm = modal({title: r ? 'Edit record' : 'Add record', okText: r ? 'Save' : 'Add record', body: recordForm(r, d.ip),
          onOk: async (root) => {
            const j = await POST(r ? `/api/dns/${zid}/records/${r.id}/update` : `/api/dns/${zid}/records`, formData(root));
            toast(j.msg); load();
          }});
        bindRecordForm(fm.root);
      };
      $('#radd', body).onclick = () => edit(null);
      $('#rfile', body).onclick = async () => { const t = await GET(`/api/dns/${zid}/file`); modal({title: `${z.domain}.db`, wide: true, cancelText: 'Close', body: `<pre class="log">${esc(t)}</pre>`}); };
      $('#rreset', body).onclick = async () => {
        if (await confirmBox(`Replace <b>all</b> records of ${esc(z.domain)} with the default template?`, 'Reset')) { const j = await POST(`/api/dns/${zid}/reset`); toast(j.msg); load(); }
      };
      body.onclick = async (e) => {
        const b = e.target.closest('[data-ft],[data-re],[data-rd]'); if (!b) return;
        if (b.dataset.ft) { filter = b.dataset.ft; load(); return; }
        const r = d.records.find((x) => x.id == (b.dataset.re || b.dataset.rd));
        if (b.dataset.re) edit(r);
        if (b.dataset.rd && await confirmBox(`Delete the ${r.type} record <b>${esc(r.name)}</b> → ${esc(r.value)}?`, 'Delete')) {
          const j = await POST(`/api/dns/${zid}/records/${r.id}/delete`); toast(j.msg); load();
        }
      };
    };
    load();
  }

  async function settingsCard(box) {
    const s = await GET('/api/dns/settings');
    box.innerHTML = `<div class="grid g2" style="margin-top:18px"><div class="card" id="dnsf"><h3>${ic('gear')}DNS server settings<span class="sp"></span>${pill(s.bind, 'BIND running', 'Not installed')}</h3>
        <div class="row2"><label>Nameserver 1<input name="ns1" value="${esc(s.ns1)}" placeholder="ns1.yourhost.com"></label>
          <label>Nameserver 2<input name="ns2" value="${esc(s.ns2)}" placeholder="ns2.yourhost.com"></label></div>
        <label>Server public IP<input name="server_ip" value="${esc(s.server_ip)}" placeholder="${esc(s.detected_ip)} (detected)"></label>
        <button class="btn primary" id="dsv">Save</button> ${s.bind ? `<button class="btn" id="drb">${ic('refresh')}Rebuild all zones</button>` : `<button class="btn" id="dinst">${ic('down')}Install BIND</button>`}</div>
      <div class="card"><h3>${ic('info')}Using your own nameservers</h3>
        <p class="muted" style="margin-top:0">Leave the nameservers empty to use <code>ns1/ns2.&lt;each domain&gt;</code>. To use shared names such as <b>ns1.yourhost.com</b>:</p>
        <p class="muted">1. At the registrar of <b>yourhost.com</b>, register <b>glue records</b> (child nameservers / host records) ns1 and ns2 pointing to <code>${esc(s.server_ip || s.detected_ip)}</code>. A second server IP is recommended for ns2.</p>
        <p class="muted">2. Add a zone here for yourhost.com with A records for ns1 and ns2.</p>
        <p class="muted" style="margin-bottom:0">3. Customers then set their domains' nameservers to ns1/ns2.yourhost.com. Port 53 (TCP and UDP) must be open. Zone files: <code>${esc(s.zone_dir)}</code></p></div></div>`;
    $('#dsv', box).onclick = async () => { const j = await POST('/api/dns/settings', formData($('#dnsf', box))); toast(j.msg); };
    const rb = $('#drb', box); if (rb) rb.onclick = async () => { const j = await POST('/api/dns/rebuild'); toast(j.msg); };
    const ins = $('#dinst', box);
    if (ins) ins.onclick = async () => {
      if (!await confirmBox('Install the BIND9 DNS server and open port 53?', 'Install')) return;
      const j = await POST('/api/apps/bind9/install'); watchTask(j.data.task, 'Install BIND9', () => route());
    };
  }
})();
