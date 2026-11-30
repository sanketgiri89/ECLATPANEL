// Resource limits (LVE-style): admin "Resources" page, customer "Resource usage" page, Websites > Manage > Limits tab
(() => {
  const MB = 1048576, GB = 1073741824;
  const LIM = [['disk_mb', 'Disk space', 'MB'], ['inodes', 'Inodes (files)', ''], ['mem_mb', 'RAM', 'MB'], ['cpu_cores', 'CPU cores', ''],
    ['max_procs', 'Processes', ''], ['io_mbps', 'Disk I/O', 'MB/s'], ['bandwidth_gb', 'Bandwidth / month', 'GB'], ['php_workers', 'PHP workers', '']];
  const KIND = {memory: ['RAM limit', 'bad'], cpu: ['CPU limit', 'warn'], procs: ['Process limit', 'bad'], io: ['Disk I/O limit', 'warn'],
    disk: ['Disk quota', 'bad'], inodes: ['File limit', 'bad'], bandwidth: ['Bandwidth', 'bad']};
  const num = (n) => Math.round(+n || 0).toLocaleString();
  const pctOf = (u, m) => m ? Math.min(100, u / m * 100) : 0;
  const unl = '<span class="muted">unlimited</span>';
  const limText = (k, v) => {
    if (!v) return 'unlimited';
    if (k === 'disk_mb' || k === 'mem_mb') return fmtBytes(v * MB);
    if (k === 'bandwidth_gb') return v + ' GB';
    if (k === 'cpu_cores') return `${v} core${v == 1 ? '' : 's'} (${Math.round(v * 100)}%)`;
    if (k === 'io_mbps') return v + ' MB/s';
    return num(v);
  };
  // every metric: [label, icon, used(u), max(l), formatter]
  const METRICS = [
    ['RAM', 'cpu', (u) => u.mem, (l) => l.mem_mb * MB, fmtBytes],
    ['CPU', 'activity', (u) => u.cpu, (l) => l.cpu_cores * 100, (v) => (+v).toFixed(v >= 100 ? 0 : 1) + '%'],
    ['Processes', 'list', (u) => u.procs, (l) => l.max_procs, num],
    ['Disk I/O', 'hdd', (u) => Math.max(u.io_r, u.io_w), (l) => l.io_mbps * 1e6, (v) => fmtBytes(v) + '/s'],
    ['Disk space', 'hdd', (u) => u.disk, (l) => l.disk_mb * MB, fmtBytes],
    ['Inodes', 'file', (u) => u.inodes, (l) => l.inodes, num],
    ['Bandwidth', 'globe', (u) => u.bw, (l) => l.bandwidth_gb * GB, fmtBytes],
  ];
  const heavy = (c) => Math.max(...METRICS.map(([, , f, m]) => pctOf(f(c.usage), m(c.limits))));

  function bar(used, max, fmt) {
    const p = pctOf(used, max);
    return `<div class="${barCls(p)} rs-bar"><div style="width:${max ? p : 0}%"></div></div><small class="muted">${fmt(used)}${max ? ` / ${fmt(max)}` : ' / unlimited'}</small>`;
  }
  function cards(d) {
    return `<div class="grid rs-cards">${METRICS.map(([l, i, f, m, fmt]) => {
      const used = f(d.usage), max = m(d.limits), p = pctOf(used, max);
      return `<div class="card rs-card"><div class="rs-ch">${ic(i)}<span>${l}</span>${max ? `<b class="${p > 90 ? 'rs-bad' : p > 70 ? 'rs-warn' : ''}">${Math.round(p)}%</b>` : ''}</div>
        <div class="rs-big">${fmt(used)}</div>${bar(used, max, fmt)}${l === 'Disk I/O' ? `<small class="muted rs-io">read ${fmtBytes(d.usage.io_r)}/s · write ${fmtBytes(d.usage.io_w)}/s</small>` : ''}</div>`;
    }).join('')}</div>`;
  }

  // ---- SVG line chart with limit line + hover read-out
  function chart(pts, key, peakKey, limit, fmt, title) {
    const W = 600, H = 150, P = 4;
    if (!pts.length) return `<div class="card rs-chart"><div class="rs-ct">${title}</div>${empty('activity', 'Collecting data - samples are taken every minute')}</div>`;
    const vals = pts.map((p) => +p[key] || 0), peaks = peakKey ? pts.map((p) => +p[peakKey] || 0) : vals;
    const top = Math.max(limit || 0, ...peaks, 1) * 1.08;
    const x = (i) => P + i * (W - 2 * P) / Math.max(1, pts.length - 1), y = (v) => H - P - v / top * (H - 2 * P);
    const line = (arr) => arr.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length, mx = Math.max(...peaks);
    return `<div class="card rs-chart" data-key="${key}"><div class="rs-ct">${title}<span class="muted">avg ${fmt(avg)} · peak ${fmt(mx)}${limit ? ` · limit ${fmt(limit)}` : ''}</span></div>
      <div class="rs-plot"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
        <polygon points="${x(0)},${H - P} ${line(vals)} ${x(vals.length - 1)},${H - P}" fill="var(--accent)" opacity=".14"/>
        ${peakKey ? `<polyline points="${line(peaks)}" fill="none" stroke="var(--orange)" stroke-width="1" opacity=".55" vector-effect="non-scaling-stroke"/>` : ''}
        <polyline points="${line(vals)}" fill="none" stroke="var(--accent)" stroke-width="1.8" vector-effect="non-scaling-stroke"/>
        ${limit ? `<line x1="0" x2="${W}" y1="${y(limit)}" y2="${y(limit)}" stroke="var(--red)" stroke-dasharray="6 5" stroke-width="1.2" vector-effect="non-scaling-stroke"/>` : ''}
      </svg><i class="rs-cur"></i><div class="rs-tip"></div></div>
      <div class="rs-axis"><span>${fmtTime(pts[0].t)}</span><span>${fmtTime(pts[pts.length - 1].t)}</span></div></div>`;
  }
  function bindCharts(root, pts, defs) {
    $$('.rs-chart[data-key]', root).forEach((c) => {
      const def = defs[c.dataset.key], plot = $('.rs-plot', c), tip = $('.rs-tip', c), cur = $('.rs-cur', c);
      if (!plot || !def) return;
      plot.onmousemove = (e) => {
        const r = plot.getBoundingClientRect(), f = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
        const i = Math.round(f * (pts.length - 1)), p = pts[i];
        cur.style.left = tip.style.left = (f * 100) + '%';
        tip.classList.toggle('flip', f > 0.6);
        tip.innerHTML = `<b>${def.fmt(+p[c.dataset.key] || 0)}</b>${def.peak ? ` <span class="muted">peak ${def.fmt(+p[def.peak] || 0)}</span>` : ''}<br><small>${fmtTime(p.t)}</small>`;
        plot.classList.add('hov');
      };
      plot.onmouseleave = () => plot.classList.remove('hov');
    });
  }
  function charts(d) {
    const pts = d.history.points, l = d.limits;
    const defs = {mem: {fmt: fmtBytes, peak: 'mem_max'}, cpu: {fmt: (v) => (+v).toFixed(1) + '%', peak: 'cpu_max'}, procs: {fmt: num}, io_r: {fmt: (v) => fmtBytes(v) + '/s'}};
    const html = `<div class="grid g2 rs-charts">${chart(pts, 'mem', 'mem_max', l.mem_mb * MB, fmtBytes, 'RAM')}
      ${chart(pts, 'cpu', 'cpu_max', l.cpu_cores * 100, defs.cpu.fmt, 'CPU (100% = 1 core)')}
      ${chart(pts, 'procs', null, l.max_procs, num, 'Processes')}
      ${chart(pts, 'io_r', null, l.io_mbps * 1e6, defs.io_r.fmt, 'Disk reads')}</div>`;
    return [html, (root) => bindCharts(root, pts, defs)];
  }
  function eventsTable(evs) {
    if (!evs.length) return empty('check', 'No limits were reached in this period');
    return `<div class="tbl-wrap"><table><tr><th>Time</th><th>Limit</th><th>What happened</th></tr>${evs.slice(0, 100).map((e) => {
      const [l, c] = KIND[e.kind] || [e.kind, 'blue'];
      return `<tr><td class="num">${fmtTime(e.t)}</td><td><span class="tag ${c}">${esc(l)}</span></td><td class="wrap">${esc(e.detail)}</td></tr>`;
    }).join('')}</table></div>`;
  }
  function warnings(d, own) {
    const out = [], h = d.hits24 || {};
    Object.entries(h).forEach(([k, n]) => {
      const [l] = KIND[k] || [k];
      out.push(`${esc(l)} reached ${n} time${n > 1 ? 's' : ''} in the last 24 hours`);
    });
    METRICS.forEach(([l, , f, m]) => { const max = m(d.limits), p = pctOf(f(d.usage), max); if (max && p >= 90) out.push(`${l} is at ${Math.round(p)}% of the limit`); });
    if (d.bw_blocked && d.bw_blocked.length) out.push(`Websites suspended for exceeding the monthly bandwidth: ${d.bw_blocked.map(esc).join(', ')}`);
    if (!out.length) return '';
    const tip = own ? ' When a limit is reached your sites slow down or show errors (for example 503 or "out of memory"). Upgrade your plan or optimise the site to stay below it.' : '';
    return `<div class="hero-note rs-warnbox">${ic('alert')}<div><b>Limit reached</b><br>${out.join('<br>')}<small class="muted">${tip}</small></div></div>`;
  }
  const RANGES = [[1, '1 hour'], [24, '24 hours'], [168, '7 days']];
  const rangePills = (h) => `<div class="pills rs-range">${RANGES.map(([v, l]) => `<button data-h="${v}" class="${v === h ? 'on' : ''}">${l}</button>`).join('')}</div>`;

  function usageBody(d, own) {
    const [ch, bind] = charts(d);
    const lims = `<div class="kv rs-kv">${LIM.map(([k, l]) => `<span>${l}</span><span>${esc(limText(k, d.limits[k]))}${!own && d.overrides && d.overrides[k] != null ? ' <span class="tag violet">custom</span>' : ''}</span>`).join('')}</div>`;
    const sites = d.sites.length ? `<div class="tbl-wrap"><table><tr><th>Website</th><th>Bandwidth (${esc(d.month)})</th><th>PHP workers</th></tr>${d.sites.map((s) =>
      `<tr><td><b>${esc(s.domain)}</b>${d.bw_blocked.includes(s.domain) ? ' <span class="tag bad">bandwidth exceeded</span>' : ''}</td><td>${fmtBytes(s.bw)}</td>
      <td>${s.type === 'php' ? (s.php_workers ? `${s.php_workers} (own pool)` : `shared (${d.limits.php_workers})`) : '<span class="muted">-</span>'}</td></tr>`).join('')}</table></div>` : empty('globe', 'No websites yet');
    const apps = d.apps.length ? `<div class="tbl-wrap"><table><tr><th>App</th><th>State</th><th>RAM cap</th><th>CPU cap</th></tr>${d.apps.map((a) =>
      `<tr><td><b>${esc(a.name)}</b> <small class="muted">${esc(a.runtime)}</small></td><td>${pill(a.state === 'running', 'Running', 'Stopped')}</td>
      <td>${a.mem_mb ? fmtBytes(a.mem_mb * MB) : 'account limit'}</td><td>${a.cpu_cores ? a.cpu_cores + ' cores' : 'account limit'}</td></tr>`).join('')}</table></div>` : '';
    const html = `${warnings(d, own)}${cards(d)}
      <div class="toolbar rs-tb"><h3 style="margin:0">${ic('activity')}History</h3><span class="sp"></span>${rangePills(d._hours || 24)}</div>${ch}
      <div class="grid g2"><div class="card"><h3>${ic('gear')}${own ? 'Your limits' : 'Effective limits'}</h3>${lims}
        <p class="muted rs-note">${d.quota_mode === 'quota' ? 'Disk space and files are enforced by filesystem quotas.' : 'Disk space is checked by the panel: new websites and uploads are blocked when you are over the quota.'}
        RAM, CPU, processes and disk I/O apply to everything the account runs together (PHP, apps, cron jobs).</p></div>
        <div class="card"><h3>${ic('alert')}Limit events<span class="sp"></span><small class="muted">last ${d._hours > 24 ? '7 days' : '24 hours'}</small></h3>${eventsTable(d.events)}</div></div>
      <div class="card"><h3>${ic('globe')}Websites</h3>${sites}${apps ? `<h4 class="rs-h4">Applications</h4>${apps}` : ''}</div>`;
    return [html, bind];
  }

  // ------------------------------------------------------------ customer page
  async function customerView(el) {
    let hours = 24, timer = null;
    const load = async () => {
      const d = await GET(`/api/resources/me?hours=${hours}`);
      if (d.admin) { location.hash = 'resources'; return; }
      d._hours = hours;
      const [html, bind] = usageBody(d, true);
      el.innerHTML = `<div class="toolbar"><span class="tag blue">${ic('tag')}${esc(d.user.plan)} plan</span><span class="sp"></span>
        <small class="muted">Live, updates every 30 seconds</small><button class="btn sm" id="rs-rf">${ic('refresh')}Refresh</button></div>${html}`;
      bind(el);
      $('#rs-rf', el).onclick = load;
      $$('.rs-range button', el).forEach((b) => b.onclick = () => { hours = +b.dataset.h; load(); });
    };
    await load();
    timer = setInterval(() => { if (!$('.modal-bg') && document.contains(el)) load().catch(() => {}); }, 30000);
    onLeave(() => clearInterval(timer));
  }

  // ------------------------------------------------------------ admin page
  function editLimits(cid, done) {
    GET(`/api/resources/customer/${cid}?hours=1`).then((d) => {
      modal({title: `Limits for ${d.user.username}`, wide: true, okText: 'Save & apply', body: `
        <p class="muted" style="margin-top:0">Leave a field empty to use the <b>${esc(d.user.plan)}</b> plan value (shown as placeholder). 0 = unlimited.</p>
        <div class="row3">${LIM.map(([k, l, u]) => `<label>${l}${u ? ` (${u})` : ''}<input name="${k}" type="number" min="0" step="${k === 'cpu_cores' ? '0.05' : '1'}"
          value="${d.overrides[k] ?? ''}" placeholder="plan: ${esc(d.plan_limits[k])}"></label>`).join('')}</div>
        <p class="muted rs-note">Applied live: the systemd slice <code>${esc(d.slice)}</code> is updated with <code>systemctl set-property</code>, the disk quota is set
        and the customer's PHP-FPM masters are reloaded with the new worker count.</p>`,
      onOk: async (r) => { const j = await POST(`/api/resources/customer/${cid}/limits`, formData(r)); toast(j.msg); done && done(); }});
    });
  }
  async function customerModal(cid, reload) {
    let hours = 24;
    const m = modal({title: 'Resource usage', wide: true, cancelText: 'Close', body: '<div class="sk" style="height:320px"></div>'});
    const box = $('.modal-b', m.root);
    $('.modal', m.root).classList.add('rs-modal');
    const load = async () => {
      const d = await GET(`/api/resources/customer/${cid}?hours=${hours}`);
      d._hours = hours;
      $('.modal-h b', m.root).textContent = `Resource usage: ${d.user.username}`;
      const [html, bind] = usageBody(d, false);
      box.innerHTML = `<div class="toolbar"><span class="tag blue">${esc(d.user.plan)}</span>${d.user.status !== 'active' ? '<span class="tag warn">suspended</span>' : ''}
        <span class="sp"></span><button class="btn sm primary" id="rs-ed">${ic('gear')}Edit limits</button><button class="btn sm" id="rs-ap">${ic('refresh')}Re-apply</button></div>${html}
        <div class="card"><h3>${ic('code')}systemd slice<span class="sp"></span><small class="muted">${esc(d.slice)}</small></h3><pre class="log rs-unit">${esc(d.slice_unit)}</pre>
        <p class="muted rs-note">${esc(d.quota.reason)}</p></div>`;
      bind(box);
      $$('.rs-range button', box).forEach((b) => b.onclick = () => { hours = +b.dataset.h; load(); });
      $('#rs-ed', box).onclick = () => editLimits(cid, () => { load(); reload(); });
      $('#rs-ap', box).onclick = async () => { const j = await POST(`/api/resources/customer/${cid}/apply`); toast(j.msg); load(); };
    };
    load();
  }
  const SORTS = [['heavy', 'Heaviest first'], ['mem', 'RAM'], ['cpu', 'CPU'], ['disk', 'Disk'], ['bw', 'Bandwidth'], ['name', 'Name']];
  async function adminView(el) {
    let sort = 'heavy', q = '', timer = null;
    const draw = (d) => {
      const by = {heavy: heavy, mem: (c) => pctOf(c.usage.mem, c.limits.mem_mb * MB), cpu: (c) => c.usage.cpu, disk: (c) => c.usage.disk, bw: (c) => c.usage.bw};
      let rows = d.customers.filter((c) => !q || c.username.includes(q) || (c.plan || '').toLowerCase().includes(q));
      rows = sort === 'name' ? rows.sort((a, b) => a.username.localeCompare(b.username)) : rows.sort((a, b) => by[sort](b) - by[sort](a));
      $('#rs-tbl', el).innerHTML = rows.length ? `<table class="rs-table"><tr><th>Customer</th><th>RAM</th><th>CPU</th><th>Processes</th><th>Disk</th><th>Bandwidth</th><th>Limit hits 24h</th><th>Actions</th></tr>${rows.map((c) => {
        const u = c.usage, l = c.limits, hits = Object.entries(c.hits24 || {});
        return `<tr data-id="${c.id}" class="rs-row"><td><div class="name-cell"><span class="ni">${ic('user')}</span><div><b>${esc(c.username)}</b><br><small class="muted">${esc(c.plan)}</small>
            ${c.custom ? ' <span class="tag violet">custom</span>' : ''}${c.status !== 'active' ? ' <span class="tag warn">suspended</span>' : ''}</div></div></td>
          <td>${bar(u.mem, l.mem_mb * MB, fmtBytes)}</td><td>${bar(u.cpu, l.cpu_cores * 100, (v) => Math.round(v) + '%')}</td>
          <td>${bar(u.procs, l.max_procs, num)}</td><td>${bar(u.disk, l.disk_mb * MB, fmtBytes)}</td><td>${bar(u.bw, l.bandwidth_gb * GB, fmtBytes)}</td>
          <td>${hits.length ? hits.map(([k, n]) => `<span class="tag ${(KIND[k] || [0, 'blue'])[1]}">${esc((KIND[k] || [k])[0])} ${n}</span>`).join(' ') : '<span class="tag ok">none</span>'}</td>
          <td class="acts"><button class="link" data-view="${c.id}">Usage</button><button class="link" data-edit="${c.id}">Edit limits</button></td></tr>`;
      }).join('')}</table>` : empty('users', d.customers.length ? 'No customer matches' : 'No customers yet - create one under Customers');
    };
    const load = async (first) => {
      const d = await GET('/api/resources/overview');
      if (first) {
        const qi = d.quota;
        el.innerHTML = `<div class="hero-note">${ic(qi.available ? 'check' : 'info')}<div><b>Disk quotas: ${qi.available ? 'enforced by the filesystem' : 'checked by the panel'}</b><br>
            <small class="muted">${esc(qi.reason)}${qi.available ? '' : ` (${esc(qi.mount)} · ${esc(qi.device)} · ${esc(qi.fstype)})`}</small></div></div>
          <div class="toolbar rs-tb"><input id="rs-q" placeholder="Search customers" class="rs-search"><label class="rs-inline">Sort<select id="rs-sort">${SORTS.map(([k, l]) => `<option value="${k}">${l}</option>`).join('')}</select></label>
            <span class="sp"></span><label class="rs-inline">Over bandwidth<select id="rs-bw"><option value="warn">Warn only</option><option value="suspend">Suspend websites</option></select></label>
            <button class="btn sm" id="rs-scan">${ic('refresh')}Update now</button></div>
          <div class="card tbl-wrap" id="rs-tbl"></div>
          <p class="muted rs-note">Every customer runs in its own systemd slice <code>eclat-&lt;username&gt;.slice</code> (cgroup v2): PHP-FPM, apps and cron jobs share the RAM, CPU, process and disk I/O limits of the plan. Usage is sampled every minute and kept for 7 days. Click a customer for charts and limit events.</p>`;
        $('#rs-bw', el).value = d.bw_action;
        $('#rs-sort', el).onchange = (e) => { sort = e.target.value; draw(el._d); };
        $('#rs-q', el).oninput = (e) => { q = e.target.value.toLowerCase().trim(); draw(el._d); };
        $('#rs-bw', el).onchange = async (e) => { const j = await POST('/api/resources/settings', {bw_action: e.target.value}); toast(j.msg); };
        $('#rs-scan', el).onclick = async () => { const j = await POST('/api/resources/settings/scan'); toast(j.msg); load(); };
        $('#rs-tbl', el).onclick = (e) => {
          const ed = e.target.closest('[data-edit]'); if (ed) { editLimits(+ed.dataset.edit, () => load()); return; }
          const row = e.target.closest('[data-view],.rs-row'); if (row) customerModal(+(row.dataset.view || row.dataset.id), () => load());
        };
      }
      el._d = d;
      draw(d);
    };
    await load(true);
    timer = setInterval(() => { if (!$('.modal-bg') && document.contains(el)) load().catch(() => {}); }, 30000);
    onLeave(() => clearInterval(timer));
  }

  EC.page({key: 'resources', crumb: 'Resources', heading: 'Resource <em>limits.</em>', icon: 'cpu', admin: true, after: 'customers',
    sub: 'RAM, CPU, processes, disk I/O, disk space and bandwidth per customer, enforced on the server', view: adminView});
  EC.page({key: 'usage', crumb: 'Resource usage', heading: 'Resource <em>usage.</em>', icon: 'activity', section: 'Hosting',
    sub: 'How much RAM, CPU, disk and bandwidth your hosting account uses compared to your plan', view: (el) => (isAdmin() ? adminView(el) : customerView(el))});
  // the customer page is not shown in the administrator's menu (admins use Resources)
  (function hideForAdmin(n) {
    if (ME && ME.role) { if (ME.role === 'admin') $('#nav a[data-v="usage"]')?.remove(); return; }
    if (n < 100) setTimeout(() => hideForAdmin(n + 1), 150);
  })(0);

  // ------------------------------------------------------------ Websites > Manage > Limits
  EC.siteTab({key: 'limits', label: 'Limits', render: async (c, site) => {
    const d = await GET(`/api/resources/site/${site.id}`);
    if (!d.owner) {
      c.innerHTML = `<div class="hero-note">${ic('info')}<div>This website belongs to the administrator and is not resource-limited. Its PHP runs in the shared <code>php${esc(d.php || '')}-fpm</code> pool.
        <br><small class="muted">Bandwidth this month (${esc(d.month)}): ${fmtBytes(d.bw)}</small></div></div>`;
      return;
    }
    const L = d.account_limits, ed = d.can_edit;
    const appRows = d.apps.map((a) => `<tr><td><b>${esc(a.name)}</b> <small class="muted">${esc(a.runtime)}</small></td><td>${pill(a.state === 'active', 'Running', 'Stopped')}</td>
      <td>${fmtBytes(a.mem)} · ${a.cpu}%</td>
      <td>${ed ? `<input type="number" min="0" step="16" name="mem_mb" data-app="${a.id}" value="${a.mem_mb || ''}" placeholder="account (${L.mem_mb || 'unlimited'})" class="rs-in">` : (a.mem_mb ? fmtBytes(a.mem_mb * MB) : 'account limit')}</td>
      <td>${ed ? `<input type="number" min="0" step="0.05" name="cpu_cores" data-app="${a.id}" value="${a.cpu_cores || ''}" placeholder="account (${L.cpu_cores || 'unlimited'})" class="rs-in">` : (a.cpu_cores ? a.cpu_cores + ' cores' : 'account limit')}</td>
      ${ed ? `<td class="acts"><button class="link" data-save-app="${a.id}">Save</button></td>` : ''}</tr>`).join('');
    c.innerHTML = `${d.bw_blocked ? `<div class="hero-note rs-warnbox">${ic('alert')}<div><b>Bandwidth limit exceeded</b><br>Visitors see a "bandwidth limit exceeded" page until next month or until the plan is upgraded.</div></div>` : ''}
      <div class="grid g2"><div class="card"><h3>${ic('code')}PHP workers</h3>
        ${d.type !== 'php' ? '<p class="muted">This website does not run PHP.</p>' : `<div class="kv"><span>Account (${esc(d.owner)})</span><span>${L.php_workers} workers shared by all PHP ${esc(d.php)} sites</span>
          <span>This website</span><span>${d.php_workers ? `${d.php_workers} workers in its own pool` : 'uses the shared account pool'}</span></div>
          ${ed ? `<div class="toolbar" style="margin-top:12px"><label class="rs-inline">Own worker limit<input type="number" min="0" max="1000" id="rs-pw" value="${d.php_workers || ''}" placeholder="shared" class="rs-in"></label>
            <button class="btn sm primary" id="rs-pws">Save</button></div><p class="muted rs-note">Gives this website its own PHP-FPM pool with this many workers (empty or 0 = share the account pool). It still counts against the account's RAM and CPU limits.</p>` : ''}`}</div>
      <div class="card"><h3>${ic('globe')}Account limits</h3><div class="kv"><span>RAM</span><span>${esc(limText('mem_mb', L.mem_mb))}</span><span>CPU</span><span>${esc(limText('cpu_cores', L.cpu_cores))}</span>
        <span>Processes</span><span>${esc(limText('max_procs', L.max_procs))}</span><span>Bandwidth</span><span>${fmtBytes(d.bw)} of ${esc(limText('bandwidth_gb', L.bandwidth_gb))} (${esc(d.month)}, this site)</span></div>
        <p class="muted rs-note">Shared by everything the account ${esc(d.owner)} runs.${ed ? ' Change them under Resources.' : ''}</p></div></div>
      <div class="card"><h3>${ic('box')}Applications on this website</h3>${d.apps.length ? `<div class="tbl-wrap"><table><tr><th>App</th><th>State</th><th>Now</th><th>RAM cap (MB)</th><th>CPU cap (cores)</th>${ed ? '<th></th>' : ''}</tr>${appRows}</table></div>
        <p class="muted rs-note">Optional caps for a single app inside the account limits (empty = only the account limit applies).</p>` : empty('box', 'No Node.js / Python / other app is linked to this website')}</div>`;
    const pws = $('#rs-pws', c);
    if (pws) pws.onclick = async () => { const j = await POST(`/api/resources/site/${site.id}`, {php_workers: $('#rs-pw', c).value}); toast(j.msg); };
    $$('[data-save-app]', c).forEach((b) => b.onclick = async () => {
      const id = b.dataset.saveApp, v = (n) => $(`[data-app="${id}"][name="${n}"]`, c).value;
      const j = await POST(`/api/resources/app/${id}`, {mem_mb: v('mem_mb'), cpu_cores: v('cpu_cores')}); toast(j.msg);
    });
  }});
})();
