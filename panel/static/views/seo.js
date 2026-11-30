/* SEO studio: audit (crawler), on-site SEO tools, previews, content helper and response-time monitor.
   Page "SEO studio" (Hosting) with a site picker + "SEO" tab in Websites > Manage. */
(() => {
  const API = '/api/seo';
  EC.icon('seo', '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M20 20l-4.6-4.6M7.5 11.5l2 2 3.5-4"/>');
  EC.icon('gauge2', '<path d="M4 16a8 8 0 1 1 16 0"/><path d="M12 16l4-5"/><circle cx="12" cy="16" r="1.2"/>');

  const SEV = {critical: ['bad', 'Critical', 'alert'], warning: ['warn', 'Warning', 'info'], notice: ['blue', 'Notice', 'info']};
  const ms = (v) => v == null ? '-' : `${Math.round(v)} ms`;
  const pathOf = (u) => { try { const x = new URL(u); return (x.pathname + x.search) || '/'; } catch (e) { return u; } };
  const scoreCls = (s) => s >= 85 ? 'ok' : s >= 60 ? 'warn' : 'bad';
  const ago = (t) => t ? relTime(t) : 'never';
  const wait = (n) => new Promise((r) => setTimeout(r, n));

  function ring(score, size = 104) {
    const r = size / 2 - 8, c = 2 * Math.PI * r, s = score == null ? 0 : score;
    return `<div class="seo-ring ${score == null ? '' : scoreCls(s)}" style="width:${size}px;height:${size}px">
      <svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}"><circle class="bg" cx="${size / 2}" cy="${size / 2}" r="${r}"/>
      <circle class="fg" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${c.toFixed(1)}"
        data-off="${(c * (1 - s / 100)).toFixed(1)}" transform="rotate(-90 ${size / 2} ${size / 2})"/></svg>
      <div><b>${score == null ? '–' : s}</b><small>SEO score</small></div></div>`;
  }
  const animRings = (root) => requestAnimationFrame(() => $$('.seo-ring .fg', root).forEach((c) => { c.style.strokeDashoffset = c.dataset.off; }));

  // simple SVG line / area chart (no external libs)
  function svgChart(series, {h = 140, max, labels, fmt = (v) => Math.round(v), cls = ''} = {}) {
    const W = 600, pad = 4, all = series.flatMap((s) => s.values.filter((v) => v != null));
    if (all.length < 2) return '<div class="seo-nochart muted">Not enough data yet.</div>';
    const top = max || Math.max(...all) * 1.15 || 1, n = Math.max(...series.map((s) => s.values.length));
    const x = (i) => pad + i * (W - 2 * pad) / Math.max(1, n - 1), y = (v) => h - pad - (v / top) * (h - 2 * pad);
    const paths = series.map((s, si) => {
      let d = '', started = false;
      s.values.forEach((v, i) => { if (v == null) { started = false; return; } d += `${started ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`; started = true; });
      const pts = s.values.map((v, i) => [i, v]).filter((p) => p[1] != null);
      const area = si === 0 && pts.length ? `<path class="ar" d="M${x(pts[0][0]).toFixed(1)},${h - pad}${pts.map(([i, v]) => `L${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('')}L${x(pts[pts.length - 1][0]).toFixed(1)},${h - pad}Z"/>` : '';
      return `${area}<path class="ln s${si}" d="${d}"/>`;
    }).join('');
    const marks = (series[0].marks || []).map((i) => `<line class="mk" x1="${x(i).toFixed(1)}" x2="${x(i).toFixed(1)}" y1="0" y2="${h}"/>`).join('');
    const grid = [0.25, 0.5, 0.75].map((f) => `<line class="gd" x1="0" x2="${W}" y1="${(h * f).toFixed(1)}" y2="${(h * f).toFixed(1)}"/>`).join('');
    return `<div class="seo-chart ${cls}"><span class="seo-ymax">${esc(fmt(top))}</span><svg viewBox="0 0 ${W} ${h}" preserveAspectRatio="none" style="height:${h}px">${grid}${marks}${paths}</svg>
      ${labels ? `<div class="seo-xl"><span>${esc(labels[0])}</span><span>${esc(labels[1])}</span></div>` : ''}</div>`;
  }

  // ------------------------------------------------------------------ page
  EC.page({key: 'seo', crumb: 'SEO studio', heading: 'SEO <em>studio.</em>', sub: 'Audit, fix and monitor how search engines and visitors see your websites',
    icon: 'seo', section: 'Hosting', view: async (el) => {
      const list = await GET(`${API}/sites`);
      if (!list.length) { el.innerHTML = empty('globe', 'No websites yet. Create one under Websites, then come back to audit it.'); return; }
      let cur = 0;
      try { cur = +localStorage.getItem('ec_seo_site') || 0; } catch (e) { /* ignore */ }
      if (!list.some((s) => s.id === cur)) cur = list[0].id;
      el.innerHTML = `<div class="seo-pick"><label class="seo-sel">${ic('globe')}<select aria-label="Website">${list.map((s) =>
          `<option value="${s.id}" ${s.id === cur ? 'selected' : ''}>${esc(s.domain)}${isAdmin() && s.owner ? ` (${esc(s.owner)})` : ''}</option>`).join('')}</select></label>
        <div class="seo-chips">${list.slice(0, 8).map((s) => `<button class="seo-chip ${s.id === cur ? 'on' : ''}" data-sid="${s.id}">
          <span class="dot ${s.score == null ? '' : scoreCls(s.score)}"></span>${esc(s.domain)}<b>${s.score == null ? '–' : s.score}</b></button>`).join('')}</div></div>
        <div class="seo-body"></div>`;
      const body = $('.seo-body', el);
      const pick = (id) => {
        cur = +id; try { localStorage.setItem('ec_seo_site', cur); } catch (e) { /* ignore */ }
        $('select', el).value = cur; $$('.seo-chip', el).forEach((b) => b.classList.toggle('on', +b.dataset.sid === cur));
        mount(body, cur);
      };
      $('select', el).onchange = (e) => pick(e.target.value);
      $$('.seo-chip', el).forEach((b) => b.onclick = () => pick(b.dataset.sid));
      mount(body, cur);
    }});

  EC.siteTab({key: 'seo', label: 'SEO', render: async (c, site) => { c.classList.add('seo-in-modal'); await mount(c, site.id, {compact: true}); }});

  // ------------------------------------------------------------------ main view for one site
  async function mount(el, sid, opt = {}) {
    const token = (el._seoTok = (el._seoTok || 0) + 1);
    const alive = () => el._seoTok === token && el.isConnected;
    el.innerHTML = `<div class="sk" style="height:150px;margin-bottom:14px"></div><div class="sk sk-row"></div><div class="sk sk-row"></div>`;
    let ov;
    try { ov = await GET(`${API}/${sid}`); } catch (e) { el.innerHTML = empty('alert', 'Could not load this website.'); return; }
    if (!alive()) return;
    const S = {ov, tab: opt.tab || 'audit', report: null};
    const last = ov.history.find((h) => h.status === 'done');
    const trend = ov.history.filter((h) => h.status === 'done').slice().reverse();
    const delta = trend.length > 1 ? trend[trend.length - 1].score - trend[trend.length - 2].score : null;
    el.innerHTML = `
      <div class="card seo-head">
        ${ring(last ? last.score : null)}
        <div class="seo-hi">
          <div class="seo-dom"><b>${esc(ov.site.domain)}</b>${ov.site.ssl ? `<span class="tag ok">${ic('lock')}HTTPS</span>` : '<span class="tag warn">HTTP only</span>'}
            ${ov.wordpress ? '<span class="tag blue">WordPress</span>' : ''}${ov.demo ? '<span class="tag violet">Demo data</span>' : ''}</div>
          <p class="muted">${last ? `Last audit ${ago(last.created)} · ${last.pages} pages · <span class="seo-c bad">${last.counts.critical || 0} critical</span> · <span class="seo-c warn">${last.counts.warning || 0} warnings</span> · ${last.counts.notice || 0} notices${delta != null ? ` · <span class="seo-d ${delta >= 0 ? 'up' : 'down'}">${delta >= 0 ? '+' : ''}${delta} since previous</span>` : ''}` : 'No audit yet. Run one to get a score, a list of problems and how to fix each of them.'}</p>
          <div class="seo-run"><label class="seo-mp">Pages<select data-k="mp">${[25, 50, 100, 200].concat(isAdmin() ? [500] : []).map((n) => `<option ${n === 200 ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
            <button class="btn primary" data-act="audit">${ic('search')}Run SEO audit</button>
            ${last ? `<a class="btn" href="${API}/${sid}/audit/${last.id}/csv">${ic('down')}Pages CSV</a><a class="btn" href="${API}/${sid}/audit/${last.id}/csv?type=issues">${ic('down')}Issues CSV</a>` : ''}</div>
          <div class="seo-prog" hidden><div class="seo-bar"><i></i></div><small class="muted"></small></div>
        </div>
        <div class="seo-trend">${trend.length > 1 ? `<small class="muted">Score trend</small>${svgChart([{values: trend.map((h) => h.score)}], {h: 64, max: 100, cls: 'mini'})}` : ''}</div>
      </div>
      <div class="tabs seo-tabs">${[['audit', 'Audit'], ['tools', 'Tools'], ['preview', 'Preview'], ['content', 'Content'], ['speed', 'Speed']].map(([k, l]) =>
        `<button data-tab="${k}" class="${k === S.tab ? 'on' : ''}">${l}</button>`).join('')}</div>
      <div class="seo-tc"></div>`;
    animRings(el);
    const tc = $('.seo-tc', el);
    const show = (k) => { S.tab = k; $$('.seo-tabs [data-tab]', el).forEach((b) => b.classList.toggle('on', b.dataset.tab === k)); tc.classList.remove('seo-fade'); void tc.offsetWidth; tc.classList.add('seo-fade'); TABS[k](tc, S, sid, () => mount(el, sid, {...opt, tab: S.tab})); };
    $$('.seo-tabs [data-tab]', el).forEach((b) => b.onclick = () => show(b.dataset.tab));
    const prog = $('.seo-prog', el);
    const poll = async (rid) => {
      prog.hidden = false; $('[data-act=audit]', el).disabled = true;
      while (alive()) {
        let r;
        try { r = await GET(`${API}/${sid}/audit/${rid}`); } catch (e) { break; }
        $('.seo-bar i', prog).style.width = Math.max(3, r.progress) + '%';
        $('small', prog).textContent = r.status === 'running' ? `${r.progress}% · ${r.phase}` : r.phase;
        if (r.status !== 'running') {
          toast(r.status === 'done' ? `Audit finished: score ${r.score}` : `Audit failed: ${r.phase}`, r.status !== 'done');
          if (alive()) mount(el, sid, {...opt, tab: 'audit'});
          return;
        }
        await wait(1200);
      }
    };
    $('[data-act=audit]', el).onclick = async (e) => {
      e.currentTarget.disabled = true;
      try { const j = await POST(`${API}/${sid}/audit`, {max_pages: +$('[data-k=mp]', el).value}); poll(j.data.report); } catch (x) { e.currentTarget.disabled = false; }
    };
    if (ov.running) poll(ov.running.id);
    show(S.tab);
  }

  // ------------------------------------------------------------------ tabs
  const TABS = {audit: auditTab, tools: toolsTab, preview: previewTab, content: contentTab, speed: speedTab};

  async function auditTab(c, S, sid, reload) {
    const done = S.ov.history.filter((h) => h.status === 'done');
    if (!done.length) {
      c.innerHTML = `<div class="card">${empty('seo', 'No audit yet. Click <b>Run SEO audit</b> above: the crawler visits up to 200 pages of the site (it respects robots.txt) and checks titles, descriptions, links, images, speed and more.')}</div>${historyHtml(S, sid)}`;
      bindHistory(c, S, sid, reload); return;
    }
    const rid = S.viewRid || done[0].id;
    c.innerHTML = '<div class="sk sk-row"></div><div class="sk sk-row"></div><div class="sk sk-row"></div>';
    const r = await GET(`${API}/${sid}/audit/${rid}`);
    if (!c.isConnected) return;
    const d = r.data, sm = d.summary;
    let sev = 'all', q = '';
    c.innerHTML = `
      ${rid !== done[0].id ? `<div class="hero-note">${ic('clock')}<div>Showing the audit from <b>${fmtTime(r.created)}</b> (score ${r.score}). <a href="#" data-latest>Show the latest</a></div></div>` : ''}
      <div class="grid g4 seo-kpi">
        <div class="stat"><div class="num">${sm.pages}</div><div class="lbl">pages crawled${sm.truncated ? ' (limit reached)' : ''}</div></div>
        <div class="stat"><div class="num">${ms(sm.avg_ttfb)}</div><div class="lbl">average TTFB</div></div>
        <div class="stat"><div class="num">${fmtBytes(sm.avg_weight || 0)}</div><div class="lbl">average page weight</div></div>
        <div class="stat"><div class="num ${sm.broken ? 'seo-red' : ''}">${sm.broken}</div><div class="lbl">broken links / images</div></div>
      </div>
      ${d.info && d.info.note ? `<div class="hero-note">${ic('info')}<div>${esc(d.info.note)}</div></div>` : ''}
      <div class="card"><div class="seo-ih"><h3>Issues to fix</h3><div class="pills" data-sev>
        ${[['all', `All ${d.issues.length}`], ['critical', `Critical ${sm.critical}`], ['warning', `Warnings ${sm.warning}`], ['notice', `Notices ${sm.notice}`]].map(([k, l]) => `<button data-s="${k}" class="${k === 'all' ? 'on' : ''}">${l}</button>`).join('')}</div></div>
        <div class="seo-issues"></div></div>
      <div class="card"><div class="seo-ih"><h3>Pages</h3><input class="seo-q" placeholder="Filter by URL or title" aria-label="Filter pages"></div><div class="tbl-wrap seo-pages"></div></div>
      ${historyHtml(S, sid)}`;
    const drawIssues = () => {
      const list = d.issues.filter((i) => sev === 'all' || i.severity === sev);
      $('.seo-issues', c).innerHTML = list.length ? list.map((i, n) => {
        const [cls, label] = SEV[i.severity];
        return `<details class="seo-issue ${i.severity}" style="--i:${Math.min(n, 12)}"><summary><span class="tag ${cls}">${label}</span><b>${esc(i.title)}</b>
          <span class="seo-cnt">${i.site ? 'site-wide' : `${i.count} page${i.count === 1 ? '' : 's'}`}</span>${ic('chev', 'seo-chev')}</summary>
          <div class="seo-fix">${ic('bolt')}<p>${esc(i.fix)}</p></div>${i.detail ? `<p class="muted seo-det">${esc(i.detail)}</p>` : ''}
          ${i.urls.length ? `<ul class="seo-urls">${i.urls.slice(0, 60).map((u) => `<li><a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(pathOf(u))}</a>${i.details[u] ? `<small class="muted">${esc(i.details[u])}</small>` : ''}</li>`).join('')}
            ${i.urls.length > 60 ? `<li class="muted">… and ${i.urls.length - 60} more (export the issues CSV)</li>` : ''}</ul>` : ''}</details>`;
      }).join('') : empty('check', 'Nothing in this category. Nice work.');
    };
    const drawPages = () => {
      const rows = d.pages.filter((p) => !q || p.url.toLowerCase().includes(q) || (p.title || '').toLowerCase().includes(q)).slice(0, 300);
      $('.seo-pages', c).innerHTML = rows.length ? `<table><tr><th>URL</th><th>Status</th><th>Title</th><th>Words</th><th>TTFB</th><th>Weight</th></tr>${rows.map((p) => {
        const st = p.status >= 400 || !p.status ? 'bad' : p.status >= 300 || p.redirected ? 'blue' : 'ok';
        return `<tr data-u="${esc(p.url)}" class="seo-pr"><td><a href="#" data-pg="${esc(p.url)}">${esc(pathOf(p.url))}</a>${p.noindex ? ' <span class="tag warn">noindex</span>' : ''}</td>
          <td><span class="tag ${st}">${p.status || 'error'}</span>${p.redirected ? `<br><small class="muted">→ ${esc(pathOf(p.final))}</small>` : ''}</td>
          <td class="seo-tt">${p.html ? (p.title ? `${esc(p.title)} <small class="muted ${p.title_len > 60 ? 'seo-red' : ''}">${p.title_len}</small>` : '<span class="seo-red">missing</span>') : `<span class="muted">${esc(p.ctype || p.error || '-')}</span>`}</td>
          <td>${p.words ?? '-'}</td><td class="${p.ttfb > 800 ? 'seo-red' : ''}">${ms(p.ttfb)}</td><td>${p.weight ? fmtBytes(p.weight) : fmtBytes(p.wire)}</td></tr>`;
      }).join('')}</table>` : empty('search', 'No page matches.');
    };
    $$('[data-sev] button', c).forEach((b) => b.onclick = () => { sev = b.dataset.s; $$('[data-sev] button', c).forEach((x) => x.classList.toggle('on', x === b)); drawIssues(); });
    $('.seo-q', c).oninput = (e) => { q = e.target.value.trim().toLowerCase(); drawPages(); };
    $('.seo-pages', c).onclick = (e) => { const a = e.target.closest('[data-pg]'); if (!a) return; e.preventDefault(); pageModal(d.pages.find((p) => p.url === a.dataset.pg), d); };
    if ($('[data-latest]', c)) $('[data-latest]', c).onclick = (e) => { e.preventDefault(); S.viewRid = 0; auditTab(c, S, sid, reload); };
    drawIssues(); drawPages(); bindHistory(c, S, sid, reload);
  }

  function pageModal(p, d) {
    if (!p) return;
    const issues = d.issues.filter((i) => i.urls.includes(p.url));
    const row = (k, v) => `<span>${k}</span><span>${v}</span>`;
    modal({title: pathOf(p.url), wide: true, footer: false, body: `
      <div class="kv seo-kv">${row('URL', `<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.url)}</a>`)}
        ${row('Status', `${p.status || esc(p.error)}${p.chain && p.chain.length > 1 ? ' · ' + p.chain.map((h) => h.status).join(' → ') : ''}`)}
        ${row('Title', p.title ? `${esc(p.title)} <small class="muted">(${p.title_len} chars)</small>` : '<span class="seo-red">missing</span>')}
        ${row('Description', p.desc ? `${esc(p.desc)} <small class="muted">(${p.desc_len} chars)</small>` : '<span class="seo-red">missing</span>')}
        ${row('H1', p.h1 && p.h1.length ? p.h1.map(esc).join(' · ') : '<span class="seo-red">none</span>')}
        ${row('Canonical', esc(p.canonical || '-'))}${row('Robots', esc(p.robots || 'index, follow'))}
        ${row('Structured data', (p.jsonld || []).map(esc).join(', ') || '-')}${row('Open Graph', (p.og || []).map(esc).join(', ') || '-')}
        ${row('Twitter card', esc(p.tw || '-'))}${row('Language / hreflang', `${esc(p.lang || '-')} / ${p.hreflang || 0}`)}
        ${row('Words', p.words ?? '-')}${row('Images', `${p.imgs ?? 0}${p.imgs_no_alt ? ` (<span class="seo-red">${p.imgs_no_alt} without alt</span>)` : ''}`)}
        ${row('Links', `${p.links_int ?? 0} internal · ${p.links_ext ?? 0} external`)}
        ${row('Speed', `TTFB ${ms(p.ttfb)} · HTML ${fmtBytes(p.wire)}${p.enc ? ` (${esc(p.enc)})` : ' (uncompressed)'} · page ${fmtBytes(p.weight || p.wire)}`)}
        ${row('Linked from', (p.from || []).map((u) => esc(pathOf(u))).join(', ') || '-')}</div>
      ${issues.length ? `<h3 style="margin:18px 0 8px">Issues on this page</h3>${issues.map((i) => `<div class="seo-pi"><span class="tag ${SEV[i.severity][0]}">${SEV[i.severity][1]}</span><div><b>${esc(i.title)}</b>
        ${i.details[p.url] ? `<small class="muted"> · ${esc(i.details[p.url])}</small>` : ''}<p class="muted">${esc(i.fix)}</p></div></div>`).join('')}` : `<div class="hero-note">${ic('check')}<div>No issues on this page.</div></div>`}`});
  }

  function historyHtml(S, sid) {
    const h = S.ov.history;
    if (!h.length) return '';
    return `<div class="card"><h3>History</h3><div class="tbl-wrap"><table><tr><th>Date</th><th>Score</th><th>Pages</th><th>Issues</th><th>Actions</th></tr>${h.map((r) => `<tr>
      <td>${fmtTime(r.created)}</td><td>${r.status === 'done' ? `<span class="tag ${scoreCls(r.score)}">${r.score}</span>` : `<span class="tag ${r.status === 'running' ? 'blue' : 'bad'}">${esc(r.status)}</span>`}</td>
      <td>${r.pages || '-'}</td><td>${r.status === 'done' ? `<span class="seo-c bad">${r.counts.critical || 0}</span> / <span class="seo-c warn">${r.counts.warning || 0}</span> / ${r.counts.notice || 0}` : '-'}</td>
      <td class="acts">${r.status === 'done' ? `<button class="link" data-view="${r.id}">View</button><a href="${API}/${sid}/audit/${r.id}/csv">CSV</a>` : ''}${r.status !== 'running' ? `<button class="link red" data-del="${r.id}">Delete</button>` : ''}</td></tr>`).join('')}</table></div></div>`;
  }
  function bindHistory(c, S, sid, reload) {
    $$('[data-view]', c).forEach((b) => b.onclick = () => { S.viewRid = +b.dataset.view; auditTab(c, S, sid, reload); window.scrollTo({top: c.offsetTop - 80, behavior: 'smooth'}); });
    $$('[data-del]', c).forEach((b) => b.onclick = async () => { if (await confirmBox('Delete this audit report?', 'Delete')) { await POST(`${API}/${sid}/audit/${b.dataset.del}/delete`); reload(); } });
  }

  // ------------------------------------------------------------------ tools
  function toolsTab(c, S, sid, reload) {
    const ov = S.ov, st = ov.settings, cn = ov.canonical, pf = ov.perf, hd = st.headers;
    const chk = (name, on, label, dis) => `<label class="chk"><input type="checkbox" name="${name}" ${on ? 'checked' : ''} ${dis ? 'disabled' : ''}> ${label}</label>`;
    const tool = (key, icon, title, sub, inner) => `<div class="card seo-tool" data-tool="${key}"><div class="seo-th"><span class="seo-ti">${ic(icon)}</span><div><h3>${title}</h3><p class="muted">${sub}</p></div></div>${inner}</div>`;
    c.innerHTML = `<div class="seo-tools">
      ${tool('canon', 'globe', 'Canonical host', 'One address for the whole site: HTTPS and www or not.', `
        ${chk('https', cn.https, 'Force HTTPS (redirect http:// to https://)', !ov.site.ssl)}
        ${ov.site.ssl ? '' : '<p class="muted seo-note">Get an SSL certificate first (Websites > Manage > SSL).</p>'}
        <div class="pills seo-www" role="radiogroup">${[['', 'Both answer'], ['to_root', `${cn.apex_is_www ? cn.www_name : ov.site.domain} (no www)`], ['to_www', `www.${ov.site.domain}`]].map(([v, l]) =>
          `<button data-www="${v}" class="${cn.www === v ? 'on' : ''}" ${v && (!cn.www_alias || cn.apex_is_www) ? 'disabled' : ''}>${esc(l)}</button>`).join('')}</div>
        ${!cn.www_alias && !cn.apex_is_www ? `<p class="muted seo-note">Add <b>${esc(cn.www_name)}</b> as an alias of this site to choose www or non-www.</p>` : ''}
        <button class="btn primary" data-save="canon">Save</button>`)}
      ${tool('robots', 'file', 'robots.txt', 'Tell crawlers what to skip and where your sitemap is.', `
        <div class="seo-row"><select data-k="tpl" aria-label="Template"><option value="">Insert a template…</option>${ov.robots_templates.map((t) => `<option value="${t.key}">${esc(t.label)}</option>`).join('')}</select>
          <a class="btn sm" href="${esc(ov.base)}/robots.txt" target="_blank" rel="noopener noreferrer">${ic('eye')}Open</a></div>
        <textarea class="code seo-code" name="robots" spellcheck="false" placeholder="User-agent: *&#10;Disallow:">${esc(ov.robots || '')}</textarea>
        <div class="seo-val"></div>
        <div class="seo-row"><button class="btn" data-save="robots-validate">${ic('check')}Validate</button><button class="btn primary" data-save="robots">Save</button></div>`)}
      ${tool('sitemap', 'list', 'Sitemap', 'A list of your pages for Google and Bing.', `
        <label>Source<select name="mode"><option value="crawl" ${st.sitemap.mode !== 'wordpress' ? 'selected' : ''}>From the latest crawl (sitemap.xml)</option>
          ${ov.wordpress ? `<option value="wordpress" ${st.sitemap.mode === 'wordpress' ? 'selected' : ''}>WordPress built-in (wp-sitemap.xml)</option>` : ''}</select></label>
        ${chk('daily', st.sitemap.daily, 'Regenerate every day')}
        <p class="muted seo-note">${ov.sitemap_exists || st.sitemap.last ? `Last generated ${ago(st.sitemap.last)}${st.sitemap.urls ? ` with ${st.sitemap.urls} URLs` : ''} · <a href="${esc(ov.sitemap_url)}" target="_blank" rel="noopener noreferrer">${esc(pathOf(ov.sitemap_url))}</a>` : 'No sitemap generated yet.'}
          robots.txt gets a <code>Sitemap:</code> line automatically.</p>
        <div class="seo-row"><button class="btn primary" data-save="sitemap">${ic('refresh')}Generate now</button>${ov.sitemap_exists ? '<button class="btn danger" data-save="sitemap-del">Remove</button>' : ''}</div>`)}
      ${tool('verify', 'shield', 'Search engine verification', 'Prove you own the site in Google Search Console, Bing or Yandex.', `
        <div class="row2"><label>Search engine<select name="engine"><option value="google">Google</option><option value="bing">Bing</option><option value="yandex">Yandex</option></select></label>
          <label>Method<select name="method"><option value="file">HTML file</option><option value="code">Meta tag value</option></select></label></div>
        <label class="seo-vf">File name or file<input name="name" placeholder="google1234567890abcdef.html"></label>
        <label class="seo-vu">…or upload the file<input type="file" name="upload" accept=".html,.xml,.txt"></label>
        <label class="seo-vc" hidden>Meta tag or its content value<input name="code" placeholder='<meta name="google-site-verification" content="…">'></label>
        <button class="btn primary" data-save="verify">Publish</button>
        <ul class="seo-files">${ov.verification.map((v) => `<li><span class="tag">${esc(v.engine)}</span><a href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">${esc(v.name)}</a><button class="link red" data-vdel="${esc(v.name)}">Remove</button></li>`).join('')}
          ${st.gmeta ? `<li><span class="tag">google</span>meta tag on every page<button class="link red" data-vdel="google-meta">Remove</button></li>` : ''}</ul>`)}
      ${tool('indexnow', 'bolt', 'IndexNow', 'Tell Bing, Yandex, Seznam and Naver instantly when pages change.', `
        ${st.indexnow.key ? `<p class="seo-note">Key file: <a href="${esc(ov.indexnow_url)}" target="_blank" rel="noopener noreferrer"><code>${esc(st.indexnow.key)}.txt</code></a>
          ${st.indexnow.last ? `<br><span class="muted">Last submit ${ago(st.indexnow.last)}: ${st.indexnow.last_count} URLs · ${esc(st.indexnow.last_status)}</span>` : ''}</p>
          <div class="seo-row"><button class="btn primary" data-inx="changed" ${ov.changed ? '' : 'disabled'}>Submit ${ov.changed} changed page${ov.changed === 1 ? '' : 's'}</button><button class="btn" data-inx="all">Submit all crawled pages</button></div>
          <label>Or paste URLs (one per line)<textarea name="urls" rows="3" placeholder="${esc(ov.base)}/new-page/"></textarea></label>
          <div class="seo-row"><button class="btn" data-inx="custom">Submit these URLs</button><button class="link" data-save="inx-key">New key</button></div>`
          : `<p class="muted seo-note">Creates a random key file in the web root, then you can submit URLs. Changed pages are detected by comparing the last two audits.</p><button class="btn primary" data-save="inx-key">Create key</button>`}`)}
      ${tool('errors', 'alert', 'Custom error pages', 'Friendly 404 and 50x pages instead of the plain nginx ones.', `<div class="seo-err"><div class="sk sk-row"></div></div>`)}
      ${tool('headers', 'lock', 'Security headers', 'Browser protections that also count as quality signals.', `
        ${chk('on', hd.on, '<b>Send these headers</b>')}
        <div class="seo-sub">${chk('nosniff', hd.nosniff, 'X-Content-Type-Options: nosniff')}${chk('xfo', hd.xfo, 'X-Frame-Options: SAMEORIGIN (no framing by other sites)')}
          ${chk('permissions', hd.permissions, 'Permissions-Policy (no camera, microphone, location)')}
          <label>Referrer-Policy<select name="referrer">${['strict-origin-when-cross-origin', 'no-referrer', 'same-origin', 'strict-origin', 'no-referrer-when-downgrade'].map((v) => `<option ${hd.referrer === v ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
          <label>HSTS (HTTPS sites)<select name="hsts"><option value="default" ${hd.hsts === 'default' ? 'selected' : ''}>1 year (panel default)</option><option value="strong" ${hd.hsts === 'strong' ? 'selected' : ''}>2 years + subdomains + preload</option><option value="off" ${hd.hsts === 'off' ? 'selected' : ''}>Off</option></select></label></div>
        ${ov.siteext_headers ? '<p class="muted seo-note">The security headers switch in Site tools > Advanced is on; saving here replaces it so headers are not sent twice.</p>' : ''}
        <button class="btn primary" data-save="headers">Save</button>`)}
      ${tool('perf', 'gauge2', 'Compression and browser cache', 'Smaller downloads and repeat visits from the cache.', `
        ${chk('gzip', pf.gzip, 'gzip compression for HTML, CSS, JS, JSON, SVG')}
        ${chk('brotli', pf.brotli, 'Brotli compression (better than gzip)', !pf.brotli_available)}
        ${pf.brotli_available ? '' : '<p class="muted seo-note">Needs the nginx brotli module: <code>apt install libnginx-mod-http-brotli-filter libnginx-mod-http-brotli-static</code> (Ubuntu 24.04+ / Debian 12).</p>'}
        <label>Browser cache for images, CSS, JS and fonts<select name="expires">${pf.expires_options.map((v) => `<option ${v === pf.expires ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
        <button class="btn primary" data-save="perf">Save</button>`)}
      ${tool('images', 'box', 'Images to WebP', 'Convert JPG / PNG to WebP (25-50% smaller). Originals are kept.', `
        <label>Quality <b data-qv>${st.webp.quality || 80}</b><input type="range" name="quality" min="50" max="95" step="5" value="${st.webp.quality || 80}"></label>
        <div class="seo-est"></div>
        <div class="seo-row"><button class="btn" data-save="img-scan">${ic('search')}Estimate (dry run)</button><button class="btn primary" data-save="img-convert" ${ov.cwebp ? '' : 'disabled'}>Convert</button></div>
        ${ov.cwebp ? '' : '<p class="muted seo-note">Needs <code>cwebp</code>: <code>apt install webp</code>.</p>'}
        ${ov.site.type === 'proxy' ? '' : chk('serve', st.webp.serve, 'Serve the .webp copy automatically to browsers that support it (nginx rule)', ov.hotlink && !st.webp.serve)}
        ${ov.hotlink && !st.webp.serve ? '<p class="muted seo-note">Turn off hotlink protection to use automatic WebP serving.</p>' : ''}`)}
    </div>`;
    const card = (k) => $(`[data-tool="${k}"]`, c);
    const save = async (btn, fn) => { btn.disabled = true; try { await fn(); } catch (e) { /* toast shown */ } finally { btn.disabled = false; } };
    // canonical
    let www = cn.www;
    $$('[data-www]', card('canon')).forEach((b) => b.onclick = () => { www = b.dataset.www; $$('[data-www]', card('canon')).forEach((x) => x.classList.toggle('on', x === b)); });
    $('[data-save=canon]', c).onclick = (e) => save(e.currentTarget, async () => { const j = await POST(`${API}/${sid}/canonical`, {https: $('[name=https]', card('canon')).checked, www}); toast(j.msg); reload(); });
    // robots
    const rb = card('robots'), ta = $('[name=robots]', rb);
    $('[data-k=tpl]', rb).onchange = (e) => { const t = ov.robots_templates.find((x) => x.key === e.target.value); if (t) { ta.value = t.text; validate(); } e.target.value = ''; };
    const validate = async () => {
      const v = (await POST(`${API}/${sid}/robots/validate`, {content: ta.value})).data;
      $('.seo-val', rb).innerHTML = (v.ok && !v.warnings.length ? `<p class="seo-ok">${ic('check')}Looks good</p>` : '') +
        v.errors.map((x) => `<p class="seo-bad">${ic('alert')}${esc(x)}</p>`).join('') + v.warnings.map((x) => `<p class="seo-wrn">${ic('info')}${esc(x)}</p>`).join('');
      return v;
    };
    $('[data-save=robots-validate]', rb).onclick = (e) => save(e.currentTarget, validate);
    $('[data-save=robots]', rb).onclick = (e) => save(e.currentTarget, async () => { const j = await POST(`${API}/${sid}/robots`, {content: ta.value}); toast(j.msg); validate().catch(() => {}); });
    // sitemap
    const sm = card('sitemap');
    $('[data-save=sitemap]', sm).onclick = (e) => save(e.currentTarget, async () => {
      const j = await POST(`${API}/${sid}/sitemap`, {mode: $('[name=mode]', sm).value, daily: $('[name=daily]', sm).checked});
      if (j.data && j.data.task) watchTask(j.data.task, 'Sitemap', () => reload()); else toast(j.msg);
    });
    if ($('[data-save=sitemap-del]', sm)) $('[data-save=sitemap-del]', sm).onclick = async () => { if (await confirmBox('Remove sitemap.xml from the web root?', 'Delete')) { await POST(`${API}/${sid}/sitemap/delete`); reload(); } };
    // verification
    const vf = card('verify'), PH = {google: 'google1234567890abcdef.html', bing: 'BingSiteAuth.xml (or use the meta tag value)', yandex: 'yandex_0123456789abcdef.html'};
    const vSync = () => {
      const code = $('[name=method]', vf).value === 'code', eng = $('[name=engine]', vf).value;
      $('.seo-vf', vf).hidden = code || eng === 'bing'; $('.seo-vu', vf).hidden = code; $('.seo-vc', vf).hidden = !code;
      $('[name=name]', vf).placeholder = PH[eng];
      $('[name=code]', vf).placeholder = `<meta name="${eng === 'google' ? 'google-site-verification' : eng === 'bing' ? 'msvalidate.01' : 'yandex-verification'}" content="…">`;
    };
    $('[name=engine]', vf).onchange = vSync; $('[name=method]', vf).onchange = vSync; vSync();
    let upload = null;
    $('[name=upload]', vf).onchange = (e) => { const f = e.target.files[0]; upload = null; if (!f) return;
      if (f.size > 4096) { toast('That file is too large for a verification file', true); return; }
      const rd = new FileReader(); rd.onload = () => { upload = {name: f.name, content: rd.result}; $('[name=name]', vf).value = f.name; }; rd.readAsText(f); };
    $('[data-save=verify]', vf).onclick = (e) => save(e.currentTarget, async () => {
      const eng = $('[name=engine]', vf).value, code = $('[name=method]', vf).value === 'code';
      const body = {engine: eng};
      if (code) body.code = $('[name=code]', vf).value.trim();
      else { body.name = (upload && upload.name) || $('[name=name]', vf).value.trim(); if (upload) body.content = upload.content; if (eng === 'bing' && !upload) body.code = $('[name=name]', vf).value.trim(); if (eng === 'bing') delete body.name; }
      const j = await POST(`${API}/${sid}/verify`, body); toast(j.msg); reload();
    });
    $$('[data-vdel]', vf).forEach((b) => b.onclick = async () => { if (await confirmBox(`Remove ${esc(b.dataset.vdel)}? The search engine may un-verify the site.`, 'Delete')) { await POST(`${API}/${sid}/verify/delete`, {name: b.dataset.vdel}); reload(); } });
    // indexnow
    const ix = card('indexnow');
    $$('[data-save=inx-key]', ix).forEach((b) => b.onclick = (e) => save(e.currentTarget, async () => {
      if (st.indexnow.key && !(await confirmBox('Create a new IndexNow key? The old key file is removed.', 'Create'))) return;
      const j = await POST(`${API}/${sid}/indexnow/key`); toast(j.msg); reload(); }));
    $$('[data-inx]', ix).forEach((b) => b.onclick = (e) => save(e.currentTarget, async () => {
      const j = await POST(`${API}/${sid}/indexnow/submit`, {what: b.dataset.inx, urls: ($('[name=urls]', ix) || {}).value || ''}); toast(j.msg); }));
    // error pages (lazy)
    (async () => {
      const ep = await GET(`${API}/${sid}/errors`).catch(() => null), box = $('.seo-err', c);
      if (!ep || !box) return;
      box.innerHTML = [['404', 'Page not found (404)'], ['500', 'Server error (500, 502, 503)']].map(([k, l]) => `<div class="seo-ep" data-ep="${k}">
        ${chk('on' + k, ep[k].on, `<b>${l}</b>`)}<details ${ep[k].on ? '' : ''}><summary class="muted">Edit the HTML${ep[k].exists ? '' : ' (default design)'}</summary>
        <textarea class="code seo-code sm" name="html${k}" spellcheck="false">${esc(ep[k].html)}</textarea></details></div>`).join('') +
        `<p class="muted seo-note">Stored in <code>/eclat-errors/</code> of the web root. The 404 page applies to files nginx cannot find (your CMS may show its own).</p><button class="btn primary" data-save="errors">Save</button>`;
      $('[data-save=errors]', box).onclick = (e) => save(e.currentTarget, async () => {
        const v = (k) => ({on: $(`[name=on${k}]`, box).checked, html: $(`[name=html${k}]`, box).value});
        const j = await POST(`${API}/${sid}/errors`, {404: v('404'), 500: v('500')}); toast(j.msg);
      });
    })();
    // headers
    const hc = card('headers');
    const hSync = () => { $('.seo-sub', hc).classList.toggle('off', !$('[name=on]', hc).checked); };
    $('[name=on]', hc).onchange = hSync; hSync();
    $('[data-save=headers]', hc).onclick = (e) => save(e.currentTarget, async () => { const j = await POST(`${API}/${sid}/headers`, formData(hc)); toast(j.msg); reload(); });
    // perf
    const pc = card('perf');
    $('[data-save=perf]', pc).onclick = (e) => save(e.currentTarget, async () => { const j = await POST(`${API}/${sid}/perf`, formData(pc)); toast(j.msg); });
    // images
    const im = card('images'), qv = $('[name=quality]', im);
    qv.oninput = () => { $('[data-qv]', im).textContent = qv.value; };
    $('[data-save=img-scan]', im).onclick = (e) => save(e.currentTarget, async () => {
      $('.seo-est', im).innerHTML = '<div class="sk sk-row"></div>';
      const r = (await POST(`${API}/${sid}/images/scan`, {quality: +qv.value})).data;
      const pct = r.bytes ? Math.round(100 * r.saved / r.bytes) : 0;
      $('.seo-est', im).innerHTML = r.files ? `<div class="seo-estg"><div><b>${r.files}</b><small>images to convert</small></div><div><b>${fmtBytes(r.bytes)}</b><small>now</small></div>
        <div><b>${fmtBytes(r.after)}</b><small>as WebP</small></div><div><b class="seo-green">-${pct}%</b><small>saved ${fmtBytes(r.saved)}</small></div></div>
        <div class="seo-bar2"><i style="width:${100 - pct}%"></i></div><p class="muted seo-note">${r.already} of ${r.total} images already have a WebP copy · estimate: ${esc(r.method)}</p>`
        : `<p class="seo-ok">${ic('check')}Nothing to convert (${r.already} of ${r.total} images already have a WebP copy).</p>`;
    });
    $('[data-save=img-convert]', im).onclick = (e) => save(e.currentTarget, async () => {
      if (!(await confirmBox('Convert all JPG and PNG images of this site to WebP? A <code>.webp</code> copy is written next to each image; the originals are not changed.', 'Convert'))) return;
      const j = await POST(`${API}/${sid}/images/convert`, {quality: +qv.value}); watchTask(j.data.task, 'Convert images to WebP');
    });
    if ($('[name=serve]', im)) $('[name=serve]', im).onchange = async (e) => {
      try { const j = await POST(`${API}/${sid}/images/serve`, {on: e.target.checked}); toast(j.msg); } catch (x) { e.target.checked = !e.target.checked; }
    };
  }

  // ------------------------------------------------------------------ preview
  function previewTab(c, S, sid) {
    c.innerHTML = `<div class="card"><form class="seo-urlf"><input name="url" value="${esc(S.pvUrl || S.ov.base + '/')}" aria-label="URL" placeholder="${esc(S.ov.base)}/page/">
      <button class="btn primary">${ic('eye')}Preview</button></form><div class="seo-pv"></div></div>`;
    const f = $('form', c);
    f.onsubmit = async (e) => {
      e.preventDefault(); S.pvUrl = f.url.value.trim();
      const box = $('.seo-pv', c); box.innerHTML = '<div class="sk" style="height:220px"></div>';
      let d; try { d = (await POST(`${API}/${sid}/preview`, {url: S.pvUrl})).data; } catch (x) { box.innerHTML = ''; return; }
      const u = new URL(d.url), crumbs = [u.hostname, ...u.pathname.split('/').filter(Boolean)].join(' › ');
      const t = d.title || u.hostname, desc = d.desc || 'No description: Google will pick text from the page.';
      const cut = (s, n) => s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s;
      const ogt = d.og.title || d.title, ogd = d.og.description || d.desc, big = (d.twitter.card || '') !== 'summary';
      const img = d.image_data ? `<img src="${d.image_data}" alt="">` : `<div class="seo-noimg">${ic('file')}No image</div>`;
      box.innerHTML = `${d.warnings.length ? `<div class="seo-warns">${d.warnings.map((w) => `<p class="seo-wrn">${ic('info')}${esc(w)}</p>`).join('')}</div>` : `<p class="seo-ok">${ic('check')}Title, description and social image are all set.</p>`}
        <div class="seo-pvg">
          <div><small class="muted seo-lbl">Google result</small><div class="seo-g"><div class="seo-gu"><span class="seo-fav">${esc(u.hostname[0].toUpperCase())}</span><div><b>${esc(d.site_name)}</b><small>${esc(cut(crumbs, 70))}</small></div></div>
            <a class="seo-gt">${esc(cut(t, 60))}</a><p>${esc(cut(desc, 158))}</p></div></div>
          <div><small class="muted seo-lbl">Facebook / LinkedIn / WhatsApp</small><div class="seo-fb">${img}<div><small>${esc(u.hostname.toUpperCase())}</small><b>${esc(cut(ogt || '', 88))}</b><p>${esc(cut(ogd || '', 110))}</p></div></div></div>
          <div><small class="muted seo-lbl">X (Twitter) · ${esc(d.twitter.card || 'no card (falls back to Open Graph)')}</small><div class="seo-x ${big ? 'big' : 'small'}">${img}<div><b>${esc(cut(d.twitter.title || ogt || '', 70))}</b><small>${esc(u.hostname)}</small></div></div></div>
        </div>
        <details class="seo-tags"><summary>All tags found (${d.tags.filter((x) => x.v).length})</summary><div class="tbl-wrap"><table><tr><th>Tag</th><th>Value</th></tr>${d.tags.map((x) => `<tr><td><code>${esc(x.k)}</code></td><td class="seo-tt">${x.v ? esc(x.v) : '<span class="seo-red">missing</span>'}</td></tr>`).join('')}</table></div></details>`;
    };
    f.requestSubmit ? f.requestSubmit() : f.onsubmit(new Event('submit'));
  }

  // ------------------------------------------------------------------ content
  function contentTab(c, S, sid) {
    c.innerHTML = `<div class="card"><form class="seo-urlf"><input name="url" value="${esc(S.ctUrl || S.ov.base + '/')}" aria-label="URL"><input name="kw" value="${esc(S.ctKw || '')}" placeholder="Focus keyword (optional)" aria-label="Keyword">
      <button class="btn primary">${ic('search')}Analyse</button></form><div class="seo-ct"><p class="muted">Keyword density, readability (Flesch reading ease) and the heading outline of a page. Runs on this server, no external service.</p></div></div>`;
    const f = $('form', c);
    f.onsubmit = async (e) => {
      e.preventDefault(); S.ctUrl = f.url.value.trim(); S.ctKw = f.kw.value.trim();
      const box = $('.seo-ct', c); box.innerHTML = '<div class="sk" style="height:200px"></div>';
      let d; try { d = (await POST(`${API}/${sid}/content`, {url: S.ctUrl, keyword: S.ctKw})).data; } catch (x) { box.innerHTML = ''; return; }
      const rd = d.readability, k = d.keyword, maxN = d.top.length ? d.top[0].n : 1;
      const yes = (b, l) => `<li class="${b ? 'y' : 'n'}">${ic(b ? 'check' : 'alert')}${l}</li>`;
      box.innerHTML = `<div class="grid g3 seo-kpi">
          <div class="stat"><div class="num">${rd.flesch}</div><div class="lbl">Flesch reading ease · ${esc(rd.label)}</div><div class="seo-bar2 rd"><i style="width:${rd.flesch}%"></i></div></div>
          <div class="stat"><div class="num">${d.words}</div><div class="lbl">words · ${rd.reading_min} min read</div></div>
          <div class="stat"><div class="num">${rd.avg_sentence}</div><div class="lbl">words per sentence · grade ${rd.grade}</div></div></div>
        ${k ? `<div class="seo-kw"><h3>“${esc(k.keyword)}”: ${k.count}× · ${k.density}% density ${k.density > 3 ? '<span class="tag warn">possibly over-optimised</span>' : k.count ? '<span class="tag ok">OK</span>' : '<span class="tag bad">not found</span>'}</h3>
          <ul class="seo-chk">${yes(k.in_title, 'in the title')}${yes(k.in_desc, 'in the meta description')}${yes(k.in_h1, 'in the H1')}${yes(k.in_url, 'in the URL')}${yes(k.in_first100, 'in the first 100 words')}${yes(k.in_headings > 0, `in ${k.in_headings} sub-heading(s)`)}</ul></div>` : ''}
        <div class="grid g2"><div><h3>Top words</h3><div class="seo-bars">${d.top.map((w) => `<div><span>${esc(w.k)}</span><i style="--w:${(100 * w.n / maxN).toFixed(0)}%"></i><b>${w.n} · ${w.pct}%</b></div>`).join('') || '<p class="muted">No text found.</p>'}</div></div>
          <div><h3>Phrases</h3><div class="tbl-wrap"><table><tr><th>Phrase</th><th>Count</th></tr>${[...d.bigrams, ...d.trigrams].map((p) => `<tr><td>${esc(p.k)}</td><td>${p.n}</td></tr>`).join('') || '<tr><td colspan="2" class="muted">-</td></tr>'}</table></div></div></div>
        <h3>Heading outline</h3>${d.outline_issues.length ? d.outline_issues.map((x) => `<p class="seo-wrn">${ic('info')}${esc(x)}</p>`).join('') : `<p class="seo-ok">${ic('check')}Heading structure looks fine.</p>`}
        <ol class="seo-outline">${d.outline.map((h) => `<li style="--l:${h.level - 1}"><span class="tag ${h.level === 1 ? 'violet' : ''}">H${h.level}</span>${esc(h.text || '(empty)')}</li>`).join('') || '<li class="muted">No headings.</li>'}</ol>`;
    };
    if (S.ctUrl) f.requestSubmit ? f.requestSubmit() : f.onsubmit(new Event('submit'));
  }

  // ------------------------------------------------------------------ speed
  async function speedTab(c, S, sid) {
    const hours = S.hours || 48;
    c.innerHTML = '<div class="sk" style="height:260px"></div>';
    const d = await GET(`${API}/${sid}/timings?hours=${hours}`);
    if (!c.isConnected) return;
    const rows = d.rows, a = d.avg, tot = (a.dns + a.connect + a.tls + a.ttfb) || 1;
    const first = rows[0], lastR = d.last;
    c.innerHTML = `<div class="card">
        <div class="seo-ih"><div class="pills" data-h>${[[24, '24 h'], [48, '48 h'], [168, '7 days'], [720, '30 days']].map(([h, l]) => `<button data-h="${h}" class="${h === hours ? 'on' : ''}">${l}</button>`).join('')}</div>
          <div class="seo-row"><label class="chk"><input type="checkbox" data-mon ${d.monitor ? 'checked' : ''}> Measure every hour</label><button class="btn primary sm" data-now>${ic('refresh')}Measure now</button></div></div>
        <div class="grid g4 seo-kpi">
          <div class="stat"><div class="num ${d.uptime != null && d.uptime < 99 ? 'seo-red' : ''}">${d.uptime == null ? '-' : d.uptime + '%'}</div><div class="lbl">uptime (${d.count} checks)</div></div>
          <div class="stat"><div class="num">${ms(a.ttfb)}</div><div class="lbl">average TTFB</div></div>
          <div class="stat"><div class="num">${ms(d.p95_ttfb)}</div><div class="lbl">95th percentile TTFB</div></div>
          <div class="stat"><div class="num">${ms(a.total)}</div><div class="lbl">average full load (HTML)</div></div></div>
        <h3>Time to first byte and total</h3>
        ${svgChart([{values: rows.map((r) => r.up ? r.ttfb : null), marks: rows.map((r, i) => r.up ? -1 : i).filter((i) => i >= 0)}, {values: rows.map((r) => r.up ? r.total : null)}],
          {h: 170, fmt: (v) => Math.round(v) + ' ms', labels: first ? [fmtTime(first.t), fmtTime(lastR.t)] : null})}
        <div class="seo-leg"><span class="l0"></span>TTFB <span class="l1"></span>Total <span class="lm"></span>Down</div>
        <h3>Where the time goes (average)</h3>
        <div class="seo-phase">${[['dns', 'DNS'], ['connect', 'Connect'], ['tls', 'TLS'], ['ttfb', 'Server (TTFB)']].map(([k, l], i) => `<i class="p${i}" style="flex:${Math.max(a[k], tot * 0.02)}" title="${l} ${a[k]} ms"></i>`).join('')}</div>
        <div class="seo-pl">${[['dns', 'DNS'], ['connect', 'Connect'], ['tls', 'TLS'], ['ttfb', 'Server (TTFB)']].map(([k, l], i) => `<span><i class="p${i}"></i>${l} <b>${ms(a[k])}</b></span>`).join('')}</div>
        <p class="muted seo-note">Measured from this server for <code>${esc(d.url)}</code>. Good TTFB is under 200 ms; over 800 ms hurts rankings and conversions. Lab timing only (no browser rendering, so not full Core Web Vitals).</p>
        ${d.down.length ? `<h3>Recent failures</h3><div class="tbl-wrap"><table><tr><th>Time</th><th>Status</th><th>Error</th></tr>${d.down.slice().reverse().map((r) => `<tr><td>${fmtTime(r.t)}</td><td>${r.status || '-'}</td><td>${esc(r.error || 'HTTP ' + r.status)}</td></tr>`).join('')}</table></div>` : ''}
      </div>`;
    $$('[data-h] button', c).forEach((b) => b.onclick = () => { S.hours = +b.dataset.h; speedTab(c, S, sid); });
    $('[data-now]', c).onclick = async (e) => { e.currentTarget.disabled = true;
      try { const r = (await POST(`${API}/${sid}/timings/now`)).data; toast(r.up ? `TTFB ${r.ttfb} ms · total ${r.total} ms (HTTP ${r.status})` : `Down: ${r.error || 'HTTP ' + r.status}`, !r.up); speedTab(c, S, sid); } catch (x) { e.currentTarget.disabled = false; } };
    $('[data-mon]', c).onchange = async (e) => { const j = await POST(`${API}/${sid}/monitor`, {on: e.target.checked}); toast(j.msg); };
  }
})();
