// Help Center: searchable knowledge base with article view, table of contents, related articles and votes.
// Other views can link to an article with:  location.hash = ecDocsLink('ssl')   (or <a href="${ecDocsLink('ssl')}">)
(() => {
  EC.icon('book', '<path d="M4 4.5A2.5 2.5 0 0 1 6.5 2H20v17H6.5A2.5 2.5 0 0 0 4 21.5z"/><path d="M4 21.5V4.5M8 7h8M8 11h6"/>');
  const CAT_IC = {'Getting started': 'play', Websites: 'globe', 'Domains and DNS': 'dns', Email: 'mail', Files: 'folder', Databases: 'db', Apps: 'box',
    'Claude Code': 'spark', Backups: 'archive', Security: 'shield', Developers: 'api', 'Server administration': 'server', Troubleshooting: 'alert'};
  const catIc = (c) => ic(CAT_IC[c] || 'book');
  const KEY = 'docs-article';

  // #docs?a=<key> works with the router (it ignores everything after "?"); sessionStorage is a fallback
  window.ecDocsLink = (key) => { try { sessionStorage.setItem(KEY, key); } catch (e) { /* ignore */ } return '#docs?a=' + encodeURIComponent(key); };
  window.ecOpenDocs = (key) => { location.hash = window.ecDocsLink(key); };
  const hashKey = () => new URLSearchParams(location.hash.split('?')[1] || '').get('a');
  const takeStored = () => { try { const k = sessionStorage.getItem(KEY); sessionStorage.removeItem(KEY); return k; } catch (e) { return null; } };

  async function view(el) {
    const want = hashKey() || takeStored();
    takeStored();
    el.innerHTML = `<div class="doc-top"><div class="doc-search">${ic('search')}<input id="dq" placeholder="Search the help center, e.g. SSL, DKIM, cron, API token" autocomplete="off"></div>
      <span class="doc-admin-btns"></span></div><div id="dc"></div>`;
    const c = $('#dc', el), q = $('#dq', el);
    let list = null, timer = 0;

    const go = (key, push = true) => {
      if (push) history.pushState(null, '', key ? '#docs?a=' + encodeURIComponent(key) : '#docs');
      return key ? article(key) : home();
    };

    async function load() { if (!list) list = await GET('/api/docs/'); return list; }

    async function home() {
      const d = await load();
      const admin = d.admin;
      $('.doc-admin-btns', el).innerHTML = admin ? `<button class="btn" id="d-fb">${ic('activity')}Feedback</button><button class="btn primary" id="d-new">${ic('plus')}New article</button>` : '';
      if (admin) { $('#d-new', el).onclick = () => editor(null); $('#d-fb', el).onclick = feedback; }
      const pop = ['getting-started', 'websites', 'ssl', 'email', 'troubleshooting', 'claude-code'].map((k) => d.articles.find((a) => a.key === k)).filter(Boolean);
      c.innerHTML = `${pop.length ? `<div class="doc-pop">${pop.map((a) => `<a href="#docs?a=${esc(a.key)}" data-doc="${esc(a.key)}" class="doc-chip">${catIc(a.category)}${esc(a.title)}</a>`).join('')}</div>` : ''}
        <div class="doc-cats">${d.categories.map((cat) => {
          const items = d.articles.filter((a) => a.category === cat);
          return `<div class="card doc-cat"><h3><span class="doc-cat-ic">${catIc(cat)}</span>${esc(cat)}<span class="sp"></span><small class="muted">${items.length}</small></h3>
            ${items.map((a) => `<a class="doc-link" href="#docs?a=${esc(a.key)}" data-doc="${esc(a.key)}"><b>${esc(a.title)}</b>${a.admin ? '<span class="tag violet">Admin</span>' : ''}${a.custom && !a.builtin ? '<span class="tag blue">Custom</span>' : ''}
              <small>${esc(a.summary)}</small></a>`).join('')}</div>`;
        }).join('')}</div>`;
    }

    async function search(term) {
      const d = await GET('/api/docs/?q=' + encodeURIComponent(term));
      c.innerHTML = `<div class="card doc-results"><h3>${ic('search')}${d.articles.length} result${d.articles.length === 1 ? '' : 's'} for "${esc(term)}"<span class="sp"></span><button class="btn sm" id="d-clr">Clear</button></h3>
        ${d.articles.map((a) => `<a class="doc-link" href="#docs?a=${esc(a.key)}" data-doc="${esc(a.key)}"><span class="doc-res-cat">${catIc(a.category)}${esc(a.category)}</span><b>${esc(a.title)}</b>
          <small>${esc(a.snippet || a.summary)}</small></a>`).join('') || empty('search', 'Nothing found. Try another word, such as "domain", "email" or "backup".')}</div>`;
      $('#d-clr', c).onclick = () => { q.value = ''; home(); };
    }

    async function article(key) {
      c.innerHTML = '<div class="sk" style="height:320px"></div>';
      let a;
      try { a = await GET('/api/docs/a/' + encodeURIComponent(key)); } catch (e) { c.innerHTML = `<div class="card">${empty('book', 'This article does not exist or is not available for your account.')}<p style="text-align:center"><button class="btn" data-home>Back to the help center</button></p></div>`; return; }
      const d = await load().catch(() => ({admin: false}));
      document.title = `${a.title} · Help · Eclatrecon Panel`;
      const votes = (v) => `<span class="doc-q">Was this article helpful?</span>
        <button class="btn sm ${v.mine === true ? 'primary' : ''}" data-vote="1">${ic('check')}Yes</button>
        <button class="btn sm ${v.mine === false ? 'primary' : ''}" data-vote="0">${ic('ban')}No</button>
        ${v.mine === null ? '' : `<span class="muted doc-thanks">Thanks for the feedback.${v.mine === false ? ' Tell your provider what was missing so they can improve it.' : ''}</span>`}`;
      c.innerHTML = `<div class="doc-crumbs"><a href="#docs" data-home>${ic('book')}Help center</a>${ic('chev')}<span>${esc(a.category)}</span></div>
        <div class="doc-wrap"><article class="card doc-art">
          <div class="doc-head"><span class="doc-cat-ic">${catIc(a.category)}</span><div><h2>${esc(a.title)}</h2>${a.summary ? `<p class="muted">${esc(a.summary)}</p>` : ''}</div></div>
          ${a.admin ? `<div class="hero-note">${ic('lock')}<div>This article is only visible to the server administrator.</div></div>` : ''}
          <div class="doc-body">${a.html}</div>
          <div class="doc-vote">${votes(a.votes)}</div>
          ${d.admin ? `<div class="doc-edit"><button class="btn sm" data-edit>${ic('code')}Edit article</button>${a.custom ? `<button class="btn sm danger" data-del>${ic(a.builtin ? 'refresh' : 'trash')}${a.builtin ? 'Restore original' : 'Delete'}</button>` : ''}
            ${a.custom ? `<span class="muted" style="font-size:12px">${a.builtin ? 'Customised copy of a built-in article' : 'Custom article'}${a.updated ? ' &middot; updated ' + esc(fmtDate(a.updated)) : ''}</span>` : ''}</div>` : ''}
        </article>
        <aside class="doc-side">
          ${a.toc.length > 1 ? `<div class="card doc-toc"><b>On this page</b>${a.toc.map((t) => `<a href="#${esc(t.id)}" data-toc="${esc(t.id)}" class="lv${t.level}">${esc(t.title)}</a>`).join('')}</div>` : ''}
          ${a.related.length ? `<div class="card doc-rel"><b>Related articles</b>${a.related.map((r) => `<a href="#docs?a=${esc(r.key)}" data-doc="${esc(r.key)}">${catIc(r.category)}<span>${esc(r.title)}</span></a>`).join('')}</div>` : ''}
        </aside></div>`;
      const vb = $('.doc-vote', c);
      vb.onclick = async (e) => {
        const b = e.target.closest('[data-vote]'); if (!b) return;
        await POST(`/api/docs/a/${encodeURIComponent(key)}/vote`, {helpful: b.dataset.vote === '1'});
        const mine = b.dataset.vote === '1', prev = a.votes.mine;
        if (prev !== mine) { if (prev === true) a.votes.up--; if (prev === false) a.votes.down--; mine ? a.votes.up++ : a.votes.down++; }
        a.votes.mine = mine; vb.innerHTML = votes(a.votes);
      };
      const ed = $('[data-edit]', c); if (ed) ed.onclick = () => editor(key);
      const del = $('[data-del]', c);
      if (del) del.onclick = async () => {
        if (!await confirmBox(a.builtin ? `Restore the original text of <b>${esc(a.title)}</b>? Your changes are removed.` : `Delete the article <b>${esc(a.title)}</b>?`, a.builtin ? 'Restore' : 'Delete')) return;
        const j = await POST(`/api/docs/custom/${encodeURIComponent(key)}/delete`); toast(j.msg); list = null; go(j.data.restored ? key : null);
      };
      window.scrollTo({top: 0});
    }

    function editor(key) {
      (async () => {
        const src = key ? await GET('/api/docs/custom/' + encodeURIComponent(key)) : {key: '', title: '', category: 'Getting started', summary: '', tags: [], related: [], admin: false, body: '## First heading\n\nWrite the article here.\n'};
        const cats = (await load()).categories;
        const m = modal({title: key ? 'Edit article' : 'New article', wide: true, okText: 'Save article', body: `
          <div class="row2"><label>Title<input name="title" value="${esc(src.title)}" maxlength="120"></label>
            <label>Key (URL) <small class="muted">${key ? '' : '(optional)'}</small><input name="key" value="${esc(src.key)}" ${key ? 'readonly' : ''} placeholder="my-article" pattern="[a-z0-9-]+"></label></div>
          <div class="row2"><label>Category<input name="category" list="doc-cats" value="${esc(src.category)}"><datalist id="doc-cats">${cats.map((x) => `<option value="${esc(x)}">`).join('')}</datalist></label>
            <label>Related articles <small class="muted">(keys, comma separated)</small><input name="related" value="${esc((src.related || []).join(', '))}"></label></div>
          <label>Summary<input name="summary" value="${esc(src.summary)}" maxlength="240"></label>
          <label>Search tags <small class="muted">(comma separated)</small><input name="tags" value="${esc((src.tags || []).join(', '))}"></label>
          <label class="chk"><input type="checkbox" name="admin_only" ${src.admin ? 'checked' : ''}> Only visible to administrators</label>
          <div class="pills doc-ed-tabs"><button class="on" data-et="w">Write</button><button data-et="p">Preview</button></div>
          <textarea class="code doc-ed" name="body" rows="16" spellcheck="false">${esc(src.body)}</textarea><div class="doc-prev doc-body" hidden></div>
          <p class="muted doc-help">Formatting: <code>## Heading</code>, <code>**bold**</code>, <code>*italic*</code>, <code>\`code\`</code>, lists with <code>-</code> or <code>1.</code>,
            <code>&gt; note</code>, <code>[text](https://...)</code>, <code>[[article-key]]</code>, tables with <code>| a | b |</code>, code blocks with <code>\`\`\`</code>,
            and <code>:::admin</code> ... <code>:::</code> for text only administrators see. HTML is not allowed and is shown as text.</p>`,
        onOk: async (r) => {
          const f = formData(r);
          const j = await POST('/api/docs/custom', {...f, admin_only: !!f.admin_only});
          toast(j.msg); list = null; go(j.data.key);
        }});
        const ta = $('.doc-ed', m.root), pv = $('.doc-prev', m.root);
        $$('[data-et]', m.root).forEach((b) => b.onclick = async (e) => {
          e.preventDefault();
          $$('[data-et]', m.root).forEach((x) => x.classList.toggle('on', x === b));
          const p = b.dataset.et === 'p';
          if (p) { const j = await POST('/api/docs/preview', {body: ta.value}); pv.innerHTML = j.data.html || '<p class="muted">Nothing to preview</p>'; }
          ta.hidden = p; pv.hidden = !p;
        });
      })().catch(() => {});
    }

    async function feedback() {
      const rows = await GET('/api/docs/feedback');
      const m = modal({title: 'Article feedback', wide: true, cancelText: 'Close', body: rows.length ? `<div class="tbl-wrap"><table><tr><th>Article</th><th>Helpful</th><th>Not helpful</th><th>Last vote</th></tr>${rows.map((r) =>
        `<tr><td><a href="#docs?a=${esc(r.key)}" data-doc="${esc(r.key)}">${esc(r.title)}</a></td><td class="num"><span class="tag ok">${r.up || 0}</span></td><td class="num"><span class="tag ${r.down ? 'bad' : ''}">${r.down || 0}</span></td><td class="num">${fmtDate(r.last)}</td></tr>`).join('')}</table></div>`
        : empty('activity', 'No votes yet')});
      m.root.addEventListener('click', (e) => { const a = e.target.closest('[data-doc]'); if (a) { e.preventDefault(); m.close(); go(a.dataset.doc); } });
    }

    // links inside the page: articles, home, table of contents
    el.addEventListener('click', (e) => {
      const a = e.target.closest('a[data-doc], [data-home], a[data-toc]');
      if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      if (a.dataset.toc) { const t = document.getElementById(a.dataset.toc); if (t) t.scrollIntoView({behavior: 'smooth', block: 'start'}); return; }
      q.value = '';
      go(a.dataset.doc || null);
    });
    q.addEventListener('input', () => {
      clearTimeout(timer);
      timer = setTimeout(() => { const v = q.value.trim(); if (v.length >= 2) search(v); else if (!v) home(); }, 220);
    });
    q.addEventListener('keydown', (e) => { if (e.key === 'Escape') { q.value = ''; home(); } });

    if (want) {
      if (!hashKey()) history.replaceState(null, '', '#docs?a=' + encodeURIComponent(want));
      await article(want);
      load().then((d) => { $('.doc-admin-btns', el).innerHTML = d.admin ? `<button class="btn primary" id="d-new">${ic('plus')}New article</button>` : ''; const n = $('#d-new', el); if (n) n.onclick = () => editor(null); }).catch(() => {});
    } else await home();
  }

  EC.page({key: 'docs', crumb: 'Docs', heading: 'Help <em>center.</em>', sub: 'Step-by-step guides for every part of the panel', icon: 'book', section: 'System', view});
})();
