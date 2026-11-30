/* Docker manager (admin): containers, images, compose projects, volumes/networks, one-click templates */
'use strict';
(() => {
  EC.icon('container', '<path d="M3 8l9-5 9 5v8l-9 5-9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/><path d="M7.5 5.5l9 5"/>');

  // App Store logos for catalog items added alongside this module (app.js maps keys -> logo)
  try {
    Object.assign(BRAND, {wpcli: ['wordpress', '#3d9fd1'], tomcat: ['openjdk', '#f8dc75']});
    Object.assign(GENERIC, {bind9: ['globe', '#4f9cf9'], ruby: ['code', '#e0115f'], dotnet: ['code', '#7b5cff'], bun: ['bolt', '#fbf0df'],
      deno: ['term', '#70ffaf'], spamassassin: ['shield', '#f59e0b'], sieve: ['inbox', '#38bdf8'], rspamd: ['shield', '#f97316'],
      mongodb: ['db', '#47a248'], zip: ['archive', '#eab308'], imagemagick: ['file', '#c084fc'], ffmpeg: ['play', '#22c55e']});
  } catch (e) { /* logo maps unavailable */ }

  const stateTag = (s) => `<span class="tag ${s === 'running' ? 'ok' : s === 'paused' || s === 'restarting' ? 'warn' : 'bad'}">${esc(s || 'unknown')}</span>`;
  const logBox = (title, text) => modal({title, wide: true, cancelText: 'Close', body: `<pre class="log">${esc(text || '(empty)')}</pre>`});

  EC.page({
    key: 'docker', crumb: 'Docker', heading: 'Docker <em>containers.</em>', sub: 'Containers, images, compose projects and one-click apps',
    icon: 'container', section: 'Software', admin: true,
    view: async (el) => {
      const st = await GET('/api/docker/');
      if (!st.installed) {
        el.innerHTML = `<div class="card"><div class="empty">${logo('docker', 40)}<b>Docker is not installed</b>
          <p class="muted">Install Docker Engine with the compose plugin from the App Store to run containers and one-click apps.</p>
          <button class="btn primary" id="inst">${ic('box')}Install Docker</button></div></div>`;
        $('#inst', el).onclick = async () => {
          const j = await POST('/api/apps/docker/install');
          watchTask(j.data.task, 'Install Docker', () => route());
        };
        return;
      }
      el.innerHTML = `${st.demo ? `<div class="hero-note">${ic('info')}<div>Demo mode: sample containers are shown and actions are simulated.</div></div>` : ''}
        <div class="grid g4">
          <div class="card sc"><div class="sc-h"><span class="ico">${ic('play')}</span>Running</div><div class="big">${st.running}<small>of ${st.containers}</small></div></div>
          <div class="card sc"><div class="sc-h"><span class="ico">${ic('archive')}</span>Images</div><div class="big">${st.images}</div></div>
          <div class="card sc"><div class="sc-h"><span class="ico">${ic('container')}</span>Engine</div><div class="big" style="font-size:22px">${esc(st.version || '-')}</div></div>
          <div class="card sc"><div class="sc-h"><span class="ico">${ic('list')}</span>Compose</div><div class="big" style="font-size:22px">${esc(st.compose || 'missing')}</div></div></div>
        <div class="card" style="margin-top:18px"><div class="tabs" id="dt">${[['ct', 'Containers'], ['img', 'Images'], ['cmp', 'Compose'], ['vol', 'Volumes & networks'], ['tpl', 'One-click apps']]
          .map(([k, l], i) => `<button data-t="${k}" class="${i ? '' : 'on'}">${l}</button>`).join('')}</div><div id="dc"></div></div>`;
      const c = $('#dc', el);
      const tabs = {ct: containers, img: images, cmp: compose, vol: volumes, tpl: templates};
      let cur = 'ct';
      const show = (k) => { cur = k; $$('#dt [data-t]', el).forEach((b) => b.classList.toggle('on', b.dataset.t === k)); c.onclick = null; c.innerHTML = '<p class="muted">Loading…</p>'; tabs[k](c); };
      $$('#dt [data-t]', el).forEach((b) => b.onclick = () => show(b.dataset.t));
      show(cur);
    },
  });

  // ------------------------------------------------------------ containers
  async function containers(c) {
    const rows = await GET('/api/docker/containers');
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="run">${ic('plus')}Run container</button><span class="sp"></span>
      <button class="btn" id="rf">${ic('refresh')}Refresh</button><button class="btn" id="prc">${ic('trash')}Remove stopped</button></div>
      <div class="tbl-wrap">${rows.length ? `<table><tr><th>Name</th><th>Image</th><th>Status</th><th>Ports</th><th>CPU / Memory</th><th>Created</th><th>Actions</th></tr>${rows.map((r) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('container')}</span><div><b>${esc(r.name)}</b>${r.project ? `<br><small class="muted">compose: ${esc(r.project)}</small>` : ''}</div></div></td>
        <td class="wrap"><code>${esc(r.image)}</code></td><td>${stateTag(r.state)}<br><small class="muted">${esc(r.status)}</small></td>
        <td class="wrap"><small>${esc(r.ports || '-')}</small></td>
        <td class="num">${r.cpu ? `${esc(r.cpu)}<br><small class="muted">${esc(r.mem)}</small>` : '<span class="muted">-</span>'}</td>
        <td class="num"><small>${esc(r.created)}</small></td>
        <td class="acts">${r.state === 'running' ? `<button class="link" data-a="stop" data-id="${esc(r.name)}">Stop</button><button class="link" data-a="restart" data-id="${esc(r.name)}">Restart</button>`
          : `<button class="link" data-a="start" data-id="${esc(r.name)}">Start</button>`}
          <button class="link" data-log="${esc(r.name)}">Logs</button><button class="link" data-ins="${esc(r.name)}">Inspect</button>
          <button class="link red" data-a="remove" data-id="${esc(r.name)}">Remove</button></td></tr>`).join('')}</table>` : empty('container', 'No containers yet. Run one or install a one-click app.')}</div>`;
    const again = () => containers(c);
    $('#rf', c).onclick = again;
    $('#run', c).onclick = () => runForm(again);
    $('#prc', c).onclick = async () => { if (await confirmBox('Remove all stopped containers?', 'Remove')) { const j = await POST('/api/docker/prune', {what: 'containers'}); toast(j.msg); again(); } };
    c.onclick = async (e) => {
      const b = e.target.closest('[data-a],[data-log],[data-ins]'); if (!b) return;
      if (b.dataset.log) return logBox(`Logs: ${b.dataset.log}`, await GET(`/api/docker/containers/${encodeURIComponent(b.dataset.log)}/logs`));
      if (b.dataset.ins) return logBox(`Inspect: ${b.dataset.ins}`, await GET(`/api/docker/containers/${encodeURIComponent(b.dataset.ins)}/inspect`));
      const a = b.dataset.a, id = b.dataset.id;
      if ((a === 'remove' || a === 'stop') && !await confirmBox(`${a === 'remove' ? 'Remove (force)' : 'Stop'} container <b>${esc(id)}</b>?`, a === 'remove' ? 'Delete' : 'Stop')) return;
      b.disabled = true;
      try { const j = await POST(`/api/docker/containers/${encodeURIComponent(id)}/${a}`); toast(j.msg); } finally { again(); }
    };
  }

  function runForm(done) {
    modal({title: 'Run a container', wide: true, okText: 'Run', body: `
      <div class="row2"><label>Image<input name="image" placeholder="nginx:alpine"></label><label>Container name (optional)<input name="name" placeholder="my-app"></label></div>
      <div class="row2"><label>Port mappings (one per line, host:container)<textarea name="ports" rows="3" placeholder="8080:80&#10;127.0.0.1:6380:6379"></textarea></label>
        <label>Environment variables (KEY=value per line)<textarea name="env" rows="3" placeholder="TZ=UTC"></textarea></label></div>
      <div class="row2"><label>Volumes (one per line)<textarea name="volumes" rows="3" placeholder="app_data:/data&#10;/www/server/docker/files:/files:ro"></textarea></label>
        <label>Restart policy<select name="restart"><option value="unless-stopped">Unless stopped</option><option value="always">Always</option><option value="on-failure">On failure</option><option value="no">Never</option></select></label></div>
      <p class="muted" style="font-size:12.5px;margin-bottom:0">The image is pulled automatically if it is not on the server yet. Bind ports to 127.0.0.1 and use a reverse-proxy website to publish them with SSL.</p>`,
    onOk: async (r) => { const j = await POST('/api/docker/containers/run', formData(r)); watchTask(j.data.task, 'Run container', done); }});
  }

  // ------------------------------------------------------------ images
  async function images(c) {
    const rows = await GET('/api/docker/images');
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="pull">${ic('down')}Pull image</button><span class="sp"></span><button class="btn" id="prune">${ic('trash')}Remove unused</button></div>
      <div class="tbl-wrap">${rows.length ? `<table><tr><th>Repository</th><th>Tag</th><th>Image ID</th><th>Size</th><th>Created</th><th>Actions</th></tr>${rows.map((r) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('archive')}</span><b>${esc(r.repo)}</b></div></td><td><span class="tag blue">${esc(r.tag)}</span></td>
        <td><code>${esc(r.id)}</code></td><td class="num">${esc(r.size)}</td><td class="num">${esc(r.created)}</td>
        <td class="acts"><button class="link red" data-rm="${esc(r.repo !== '<none>' ? r.repo + ':' + r.tag : r.id)}">Remove</button></td></tr>`).join('')}</table>` : empty('archive', 'No images')}</div>`;
    const again = () => images(c);
    $('#pull', c).onclick = () => modal({title: 'Pull image', okText: 'Pull', body: '<label>Image (name:tag)<input name="image" placeholder="redis:7-alpine"></label>',
      onOk: async (r) => { const j = await POST('/api/docker/images/pull', formData(r)); watchTask(j.data.task, 'Pull image', again); }});
    $('#prune', c).onclick = async () => { if (await confirmBox('Remove all images not used by a container?', 'Remove')) { const j = await POST('/api/docker/images/prune'); toast(j.msg); again(); } };
    c.onclick = async (e) => {
      const b = e.target.closest('[data-rm]'); if (!b) return;
      if (!await confirmBox(`Remove image <b>${esc(b.dataset.rm)}</b>?`, 'Delete')) return;
      const j = await POST('/api/docker/images/remove', {id: b.dataset.rm}); toast(j.msg); again();
    };
  }

  // ------------------------------------------------------------ compose
  async function compose(c) {
    const rows = await GET('/api/docker/compose');
    c.innerHTML = `<div class="toolbar"><button class="btn primary" id="new">${ic('plus')}New project</button><span class="sp"></span><span class="muted" style="font-size:12.5px">Stored in /www/server/docker/&lt;name&gt;/docker-compose.yml</span></div>
      <div class="tbl-wrap">${rows.length ? `<table><tr><th>Project</th><th>Status</th><th>Domain / ports</th><th>Actions</th></tr>${rows.map((r) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('list')}</span><div><b>${esc(r.name)}</b>${r.template ? `<br><small class="muted">template: ${esc(r.template)}</small>` : ''}</div></div></td>
        <td>${r.running ? `<span class="tag ok">${esc(r.status)}</span>` : `<span class="tag ${/exited|not started/.test(r.status) ? 'bad' : 'warn'}">${esc(r.status)}</span>`}</td>
        <td class="wrap">${r.domain ? `<a href="https://${esc(r.domain)}" target="_blank" rel="noopener">${esc(r.domain)}</a><br>` : ''}<small class="muted">${Object.entries(r.ports || {}).map(([k, v]) => `${esc(k)}: ${esc(v)}`).join(' · ')}</small></td>
        <td class="acts"><button class="link" data-act="up" data-p="${esc(r.name)}">Up</button><button class="link" data-act="down" data-p="${esc(r.name)}">Down</button>
          <button class="link" data-act="restart" data-p="${esc(r.name)}">Restart</button><button class="link" data-act="update" data-p="${esc(r.name)}">Pull &amp; update</button>
          <button class="link" data-logs="${esc(r.name)}">Logs</button><button class="link" data-ed="${esc(r.name)}">Edit</button><button class="link red" data-del="${esc(r.name)}">Delete</button></td></tr>`).join('')}</table>`
        : empty('list', 'No compose projects. Create one or install a one-click app.')}</div>`;
    const again = () => compose(c);
    $('#new', c).onclick = () => modal({title: 'New compose project', wide: true, okText: 'Create & start', body: `
      <label>Project name<input name="name" placeholder="my-stack"></label>
      <label>docker-compose.yml<textarea class="code" name="yml" spellcheck="false" style="min-height:300px">services:\n  web:\n    image: nginx:alpine\n    restart: unless-stopped\n    ports:\n      - "127.0.0.1:8088:80"\n</textarea></label>`,
    onOk: async (r) => { const j = await POST('/api/docker/compose', {...formData(r), start: true}); toast(j.msg); if (j.data?.task) watchTask(j.data.task, 'Compose up', again); else again(); }});
    c.onclick = async (e) => {
      const b = e.target.closest('[data-act],[data-logs],[data-ed],[data-del]'); if (!b) return;
      const d = b.dataset;
      if (d.act) {
        if (d.act === 'down' && !await confirmBox(`Stop and remove the containers of <b>${esc(d.p)}</b>? Volumes are kept.`, 'Stop')) return;
        const j = await POST(`/api/docker/compose/${encodeURIComponent(d.p)}/action`, {action: d.act}); watchTask(j.data.task, `Compose ${d.act}: ${d.p}`, again);
      }
      if (d.logs) logBox(`Logs: ${d.logs}`, await GET(`/api/docker/compose/${encodeURIComponent(d.logs)}/logs`));
      if (d.ed) {
        const p = await GET(`/api/docker/compose/${encodeURIComponent(d.ed)}`);
        modal({title: `Edit ${p.name}`, wide: true, okText: 'Save', body: `<p class="muted" style="margin-top:0"><code>${esc(p.path)}</code></p><textarea class="code" name="yml" spellcheck="false">${esc(p.yml)}</textarea>`,
          onOk: async (r) => { const j = await POST(`/api/docker/compose/${encodeURIComponent(p.name)}/save`, formData(r)); toast(j.msg); }});
      }
      if (d.del) modal({title: 'Delete project', okText: 'Delete', danger: true, body: `<p>Run <code>docker compose down</code> and delete the folder of <b>${esc(d.del)}</b>?</p>
        <label class="chk"><input type="checkbox" name="volumes"> Also delete its volumes (all data)</label>`,
      onOk: async (r) => { const j = await POST(`/api/docker/compose/${encodeURIComponent(d.del)}/delete`, formData(r)); watchTask(j.data.task, `Delete ${d.del}`, again); }});
    };
  }

  // ------------------------------------------------------------ volumes & networks
  async function volumes(c) {
    const v = await GET('/api/docker/volumes');
    c.innerHTML = `<div class="toolbar"><b>Volumes</b><span class="sp"></span><button class="btn" id="pv">${ic('trash')}Prune unused volumes</button></div>
      <div class="tbl-wrap">${v.volumes.length ? `<table><tr><th>Name</th><th>Driver</th><th>Mountpoint</th><th>In use</th><th>Actions</th></tr>${v.volumes.map((x) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('hdd')}</span><b>${esc(x.name)}</b></div></td><td>${esc(x.driver)}</td><td class="wrap"><small><code>${esc(x.mount)}</code></small></td>
        <td>${pill(x.used, 'In use', 'Unused')}</td><td class="acts">${x.used ? '' : `<button class="link red" data-vol="${esc(x.name)}">Remove</button>`}</td></tr>`).join('')}</table>` : empty('hdd', 'No volumes')}</div>
      <div class="toolbar" style="margin-top:18px"><b>Networks</b><span class="sp"></span><button class="btn" id="pn">${ic('trash')}Prune unused networks</button></div>
      <div class="tbl-wrap"><table><tr><th>Name</th><th>Driver</th><th>Scope</th><th>ID</th><th>Actions</th></tr>${v.networks.map((x) => `<tr>
        <td><div class="name-cell"><span class="ni">${ic('globe')}</span><b>${esc(x.name)}</b></div></td><td>${esc(x.driver)}</td><td>${esc(x.scope)}</td><td><code>${esc(x.id)}</code></td>
        <td class="acts">${x.system ? '<span class="muted">built-in</span>' : `<button class="link red" data-net="${esc(x.name)}">Remove</button>`}</td></tr>`).join('')}</table></div>`;
    const again = () => volumes(c);
    $('#pv', c).onclick = async () => { if (await confirmBox('Delete every volume not used by a container? Their data is lost.', 'Delete')) { const j = await POST('/api/docker/prune', {what: 'volumes'}); toast(j.msg); again(); } };
    $('#pn', c).onclick = async () => { const j = await POST('/api/docker/prune', {what: 'networks'}); toast(j.msg); again(); };
    c.onclick = async (e) => {
      const b = e.target.closest('[data-vol],[data-net]'); if (!b) return;
      if (b.dataset.vol && await confirmBox(`Delete volume <b>${esc(b.dataset.vol)}</b> and its data?`, 'Delete')) { const j = await POST('/api/docker/volumes/remove', {name: b.dataset.vol}); toast(j.msg); again(); }
      if (b.dataset.net && await confirmBox(`Remove network <b>${esc(b.dataset.net)}</b>?`, 'Delete')) { const j = await POST('/api/docker/networks/remove', {name: b.dataset.net}); toast(j.msg); again(); }
    };
  }

  // ------------------------------------------------------------ one-click templates
  async function templates(c) {
    const list = await GET('/api/docker/templates');
    c.innerHTML = `<div class="apps">${list.map((t) => `<div class="app"><div class="meta"><div class="ic">${ic(t.icon)}</div><div><b>${esc(t.name)}</b><small>${t.heavy ? 'Heavy' : 'Docker compose'}</small></div></div>
      <p>${esc(t.desc)}</p><div class="ft">${t.heavy ? `<span class="tag warn">${ic('alert')}Needs 4 GB+ RAM</span>` : `<span class="muted" style="font-size:12.5px">Port ${t.ports.map((p) => p.default).join(', ')}</span>`}
      <button class="btn sm primary" data-k="${esc(t.key)}">Install</button></div></div>`).join('')}</div>`;
    c.onclick = (e) => {
      const b = e.target.closest('[data-k]'); if (!b) return;
      const t = list.find((x) => x.key === b.dataset.k);
      const m = modal({title: `Install ${t.name}`, okText: 'Install', body: `
        ${t.note ? `<div class="hero-note">${ic(t.heavy ? 'alert' : 'info')}<div>${esc(t.note)}</div></div>` : ''}
        <label>Project name<input name="name" value="${esc(t.key)}" ${t.key === 'appwrite' ? 'readonly' : ''}></label>
        <div class="row2">${t.ports.map((p) => `<label>${esc(p.label)} port<input type="number" name="port_${esc(p.key)}" value="${p.default}" min="1024" max="65535"></label>`).join('')}</div>
        <label>Domain (optional - creates a reverse-proxy website)<input name="domain" placeholder="app.example.com"></label>
        <label class="chk"><input type="checkbox" name="public" checked> Also reachable at http://server-ip:port (uncheck to listen on 127.0.0.1 only)</label>`,
      onOk: async (r) => {
        const f = formData(r), ports = {};
        t.ports.forEach((p) => { ports[p.key] = f['port_' + p.key]; });
        const j = await POST(`/api/docker/templates/${t.key}/install`, {name: f.name, domain: f.domain, public: f.public, ports});
        const d = j.data;
        watchTask(d.task, `Install ${t.name}`, () => {
          modal({title: `${t.name} installed`, cancelText: 'Close', body: `<div class="kv"><span>Open</span><span><a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.url)}</a></span>
            <span>Project</span><span>${esc(d.project)}</span>${(d.creds || []).map((x) => `<span>${esc(x.label)}</span><span><code class="copy" data-cp="${esc(x.value)}">${esc(x.value)}</code></span>`).join('')}</div>
            ${d.site_id ? '<p class="muted">A reverse-proxy website was created. Enable SSL for it under Websites.</p>' : ''}${d.creds?.length ? '<p class="muted" style="font-size:12.5px">Credentials are also saved in credentials.txt inside the project folder.</p>' : ''}`});
          $$('[data-cp]').forEach((x) => x.onclick = () => copy(x.dataset.cp));
        });
      }});
      const dom = $('[name=domain]', m.root), pub = $('[name=public]', m.root);
      dom.addEventListener('input', () => { pub.checked = !dom.value.trim(); });
    };
  }
})();
