/* MultiPHP INI editor (Websites > Manage > PHP settings): per-site .user.ini, basic form + validated editor */
'use strict';
(() => {
  const API = (s) => `/api/domaintools/${s.id}/phpini`;
  let zones = [];
  try { zones = Intl.supportedValuesOf ? Intl.supportedValuesOf('timeZone') : []; } catch (e) { zones = []; }
  const LEVEL_LABEL = {all: 'All errors (development)', production: 'All except deprecated (production)', no_notice: 'Errors and warnings, no notices', errors: 'Only errors', none: 'Nothing'};

  function field(f, v, d) {
    const ph = esc(f.default), val = esc(v ?? '');
    let inp;
    if (f.kind === 'bool') inp = `<select name="${f.key}"><option value="">PHP default (${ph})</option>${['On', 'Off'].map((o) => `<option ${v === o ? 'selected' : ''}>${o}</option>`).join('')}</select>`;
    else if (f.kind === 'enum') inp = `<select name="${f.key}"><option value="">PHP default</option>${Object.entries(d.error_levels).map(([k, expr]) => `<option value="${k}" ${v === expr ? 'selected' : ''}>${esc(LEVEL_LABEL[k] || expr)}</option>`).join('')}</select>`;
    else if (f.kind === 'charset') inp = `<select name="${f.key}"><option value="">PHP default (${ph})</option>${d.charsets.map((o) => `<option ${v === o ? 'selected' : ''}>${o}</option>`).join('')}</select>`;
    else if (f.kind === 'tz') inp = `<input name="${f.key}" value="${val}" placeholder="${ph}" list="dt-tz">`;
    else inp = `<input name="${f.key}" value="${val}" placeholder="${ph}" ${f.kind === 'int' ? 'inputmode="numeric"' : ''}>`;
    return `<label title="${esc(f.key)}">${esc(f.label)}${inp}${f.help ? `<small class="muted">${esc(f.help)}</small>` : ''}</label>`;
  }

  EC.siteTab({key: 'phpini', label: 'PHP settings', render: async (c, s) => {
    if (s.type !== 'php') { c.innerHTML = `<div class="hero-note">${ic('info')}<div>PHP settings apply to PHP websites. This site is ${s.type === 'proxy' ? 'a reverse proxy' : 'a static site'}.</div></div>`; return; }
    let d = await GET(API(s)), mode = 'basic';
    const draw = () => {
      const groups = [['Limits', ['memory_limit', 'upload_max_filesize', 'post_max_size', 'max_execution_time', 'max_input_time', 'max_input_vars', 'max_file_uploads']],
        ['Errors', ['display_errors', 'display_startup_errors', 'log_errors', 'error_reporting']],
        ['Sessions', ['session.gc_maxlifetime', 'session.cookie_lifetime', 'session.cookie_httponly', 'session.cookie_secure', 'session.use_strict_mode']],
        ['Other', ['date.timezone', 'default_charset', 'short_open_tag', 'output_buffering', 'zlib.output_compression', 'default_socket_timeout', 'pcre.backtrack_limit']]];
      const F = Object.fromEntries(d.fields.map((f) => [f.key, f]));
      c.innerHTML = `<div class="toolbar"><div class="pills"><button data-m="basic" class="${mode === 'basic' ? 'on' : ''}">Basic mode</button><button data-m="editor" class="${mode === 'editor' ? 'on' : ''}">Editor mode</button></div>
          <span class="sp"></span><span class="tag blue">PHP ${esc(d.php)}</span></div>
        ${d.problems.length ? `<div class="hero-note dt-warn">${ic('alert')}<div><b>Some lines in the current file are not allowed and will be dropped when you save:</b><br>${d.problems.map(esc).join('<br>')}</div></div>` : ''}
        <div id="pm"></div>
        <p class="muted dt-note">Saved to <code>${esc(d.path)}</code>. Your plan allows up to ${d.caps.memory_mb} MB memory, ${d.caps.upload_mb} MB uploads and ${d.caps.exec} s execution time.
          Server-wide settings (${d.system.map((x) => `<code>${esc(x)}</code>`).join(', ')}) can only be changed by the administrator.</p>`;
      const pm = $('#pm', c);
      if (mode === 'basic') {
        pm.innerHTML = groups.map(([g, keys]) => `<div class="card dt-sec"><h3>${esc(g)}</h3><div class="dt-grid">${keys.filter((k) => F[k]).map((k) => field(F[k], d.values[k], d)).join('')}</div></div>`).join('') +
          `<datalist id="dt-tz">${zones.map((z) => `<option value="${esc(z)}">`).join('')}</datalist>
          <div class="toolbar"><button class="btn primary" id="sv">Save PHP settings</button><button class="btn" id="rs">Reset to PHP defaults</button></div>`;
        $('#sv', c).onclick = async (e) => {
          const vals = {}; $$('[name]', pm).forEach((i) => { if (i.value.trim()) vals[i.name] = i.value.trim(); });
          e.currentTarget.disabled = true;
          try { const j = await POST(API(s), {values: vals}); toast(j.msg); d = await GET(API(s)); draw(); } catch (x) { e.currentTarget.disabled = false; }
        };
        $('#rs', c).onclick = async () => { if (await confirmBox('Remove all custom PHP settings for this website?', 'Reset')) { const j = await POST(API(s), {values: {}}); toast(j.msg); d = await GET(API(s)); draw(); } };
      } else {
        pm.innerHTML = `<p class="muted dt-note" style="margin-top:0">One <code>key = value</code> per line, <code>;</code> starts a comment. Allowed keys: ${d.fields.map((f) => `<code>${esc(f.key)}</code>`).join(' ')}</p>
          <textarea class="code dt-ini" spellcheck="false" placeholder="memory_limit = 256M">${esc(d.raw)}</textarea>
          <div class="toolbar"><button class="btn primary" id="sv">Validate & save</button></div>`;
        $('#sv', c).onclick = async (e) => {
          e.currentTarget.disabled = true;
          try { const j = await POST(API(s), {mode: 'editor', text: $('textarea', pm).value}); toast(j.msg); d = await GET(API(s)); draw(); } catch (x) { e.currentTarget.disabled = false; }
        };
      }
      $$('[data-m]', c).forEach((b) => b.onclick = () => { mode = b.dataset.m; draw(); });
    };
    draw();
  }});
})();
