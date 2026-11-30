"""Help Center: searchable knowledge base.

Built-in articles are markdown-lite files in panel/docs/<key>.md with a small front matter block:

    ---
    title: Create a website
    category: Websites
    summary: One line shown in lists and search results
    tags: site, domain, vhost
    related: ssl, dns
    admin: false          # true = hidden from customers
    order: 10
    ---

The administrator can add custom articles, or override a built-in one (same key), from the panel; they live in
the docs_custom table. Rendering is server-side and safe: all text is HTML-escaped first, then only a small
markdown subset is turned into tags (headings, paragraphs, lists, code, bold/italic, links with http(s)/#//
targets, [[article]] links, > notes, simple tables). ``:::admin`` ... ``:::`` blocks are only shown to admins.
"""
import os
import re
import html
import time

from flask import Blueprint, request

import core
from core import ok, query, execute, check, oplog, PanelError

bp = Blueprint("docs", __name__, url_prefix="/api/docs")
ADMIN_PATHS = ("/api/docs/custom", "/api/docs/feedback")

DOCS_DIR = os.path.join(core.BASE_DIR, "docs")
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
CATEGORIES = ["Getting started", "Websites", "Domains and DNS", "Email", "Files", "Databases", "Apps",
              "Claude Code", "Backups", "Security", "Developers", "Server administration", "Troubleshooting"]

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS docs_custom (
    key TEXT PRIMARY KEY, title TEXT, category TEXT, summary TEXT DEFAULT '', tags TEXT DEFAULT '',
    related TEXT DEFAULT '', body TEXT, admin_only INTEGER DEFAULT 0, updated INTEGER, author TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS docs_votes (
    key TEXT, user_id INTEGER, helpful INTEGER, time INTEGER, PRIMARY KEY (key, user_id));
""")


# --------------------------------------------------------------------------- loading
_cache = {"mtime": None, "items": {}}


def _front(text):
    meta, body = {}, text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            for line in text[3:end].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip().lower()] = v.split(" #")[0].strip()
            body = text[end + 4:].lstrip("\n")
    return meta, body


def _csv(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def builtin():
    """{key: article} from panel/docs/*.md, reloaded when a file changes."""
    try:
        files = sorted(f for f in os.listdir(DOCS_DIR) if f.endswith(".md"))
    except OSError:
        files = []
    stamp = tuple((f, os.path.getmtime(os.path.join(DOCS_DIR, f))) for f in files)
    if stamp == _cache["mtime"]:
        return _cache["items"]
    items = {}
    for f in files:
        key = f[:-3]
        if not KEY_RE.match(key):
            continue
        meta, body = _front(core.read_file(os.path.join(DOCS_DIR, f)))
        items[key] = {"key": key, "title": meta.get("title", key), "category": meta.get("category", "Getting started"),
                      "summary": meta.get("summary", ""), "tags": _csv(meta.get("tags")),
                      "related": _csv(meta.get("related")), "admin": meta.get("admin", "false").lower() == "true",
                      "order": int(meta.get("order", "50") or 50), "body": body, "custom": False, "builtin": True}
    _cache.update(mtime=stamp, items=items)
    return items


def articles():
    """All articles visible to the current user, custom ones overriding built-ins with the same key."""
    items = {k: dict(v) for k, v in builtin().items()}
    for r in query("SELECT * FROM docs_custom"):
        base = items.get(r["key"], {})
        items[r["key"]] = {"key": r["key"], "title": r["title"], "category": r["category"], "summary": r["summary"],
                           "tags": _csv(r["tags"]), "related": _csv(r["related"]), "admin": bool(r["admin_only"]),
                           "order": base.get("order", 60), "body": r["body"], "custom": True,
                           "builtin": bool(base), "updated": r["updated"], "author": r["author"]}
    if not core.is_admin():
        items = {k: v for k, v in items.items() if not v["admin"]}
    return items


# --------------------------------------------------------------------------- markdown-lite
def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60] or "section"


_SAFE_URL = re.compile(r"^(https?://|#|/(?!/)|mailto:)", re.I)


def inline(text):
    """Escape, then apply the inline subset. Returns HTML."""
    t = html.escape(text, quote=True)
    codes = []

    def keep(m):
        codes.append(f"<code>{m.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"
    t = re.sub(r"`([^`]+)`", keep, t)

    def link(m):
        label, url = m.group(1), m.group(2)
        if not _SAFE_URL.match(html.unescape(url)):
            return label
        ext = ' target="_blank" rel="noopener noreferrer"' if url.lower().startswith(("http://", "https://")) else ""
        return f'<a href="{url}"{ext}>{label}</a>'
    t = re.sub(r"\[\[([a-z0-9-]{1,48})(?:\|([^\]]{1,80}))?\]\]",
               lambda m: f'<a href="#docs?a={m.group(1)}" data-doc="{m.group(1)}">{m.group(2) or m.group(1)}</a>', t)
    t = re.sub(r"\[([^\]]{1,200})\]\(([^)\s]{1,500})\)", link, t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", t)
    t = re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], t)
    return t


def _blocks(lines, toc, used):
    out, para, i = [], [], 0

    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para.clear()
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            lang = re.sub(r"[^a-z0-9]", "", s[3:].lower())[:12]
            code, i = [], i + 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            out.append(f'<pre class="doc-code"{f" data-lang={chr(34)}{lang}{chr(34)}" if lang else ""}><code>'
                       f'{html.escape(chr(10).join(code))}</code></pre>')
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.+)$", s)
        if m:
            flush()
            level = min(4, max(2, len(m.group(1)) + (1 if len(m.group(1)) == 1 else 0)))
            title = m.group(2).strip()
            hid, n = "d-" + slug(title), 2
            while hid in used:
                hid, n = f"d-{slug(title)}-{n}", n + 1
            used.add(hid)
            if level <= 3:
                toc.append({"id": hid, "title": re.sub(r"[`*]", "", title), "level": level})
            out.append(f'<h{level} id="{hid}">{inline(title)}</h{level}>')
            i += 1
            continue
        if re.match(r"^([-*]|\d+[.)])\s+", s):
            flush()
            ordered = bool(re.match(r"^\d", s))
            items = []
            while i < len(lines) and re.match(r"^\s*([-*]|\d+[.)])\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+[.)])\s+", "", lines[i]))
                i += 1
                while i < len(lines) and lines[i].startswith("   ") and lines[i].strip() and \
                        not re.match(r"^\s*([-*]|\d+[.)])\s+", lines[i]):
                    items[-1] += " " + lines[i].strip()
                    i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{tag}>")
            continue
        if s.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            kind = "warn" if re.match(r"^\*\*(warning|important|careful)", quote[0], re.I) else ""
            out.append(f'<div class="doc-note {kind}">' + "<br>".join(inline(q) for q in quote) + "</div>")
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?[\s:|-]+\|?$", lines[i + 1].strip()) \
                and "-" in lines[i + 1]:
            flush()
            cells = lambda r: [c.strip() for c in r.strip().strip("|").split("|")]  # noqa: E731
            head = cells(s)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            out.append('<div class="tbl-wrap doc-tbl"><table><tr>' + "".join(f"<th>{inline(h)}</th>" for h in head) + "</tr>" +
                       "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows) +
                       "</table></div>")
            continue
        if not s:
            flush()
            i += 1
            continue
        para.append(s)
        i += 1
    flush()
    return out


def render(md, admin=False):
    """Markdown-lite -> (html, toc). Admin-only blocks (:::admin ... :::) are dropped for customers."""
    lines = (md or "").replace("\r\n", "\n").split("\n")
    segs, cur, in_admin = [], [], False
    for line in lines:
        st = line.strip()
        if st == ":::admin" and not in_admin:
            segs.append((False, cur))
            cur, in_admin = [], True
        elif st == ":::" and in_admin:
            segs.append((True, cur))
            cur, in_admin = [], False
        else:
            cur.append(line)
    segs.append((in_admin, cur))
    toc, used, out = [], set(), []
    for is_admin, seg in segs:
        if is_admin and not admin:
            continue
        body = "".join(_blocks(seg, toc, used))
        if is_admin and body:
            body = f'<div class="doc-admin"><span class="tag violet">Administrator</span>{body}</div>'
        out.append(body)
    return "".join(out), toc


def plain(md, admin=False):
    text = md if admin else re.sub(r"(?ms)^:::admin\s*$.*?^:::\s*$", "", md or "")
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[\[([a-z0-9-]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return re.sub(r"\s+", " ", re.sub(r"[#>*`|_]|^-\s", " ", text)).strip()


# --------------------------------------------------------------------------- API
def _listing(a):
    return {k: a[k] for k in ("key", "title", "category", "summary", "tags", "admin", "custom", "builtin", "order")}


@bp.get("/")
def list_articles():
    """List help articles; ?q= searches titles, tags and text."""
    items = articles()
    admin = core.is_admin()
    q = (request.args.get("q") or "").strip().lower()[:100]
    cats = CATEGORIES + sorted({a["category"] for a in items.values()} - set(CATEGORIES))
    if not q:
        rows = sorted(items.values(), key=lambda a: (cats.index(a["category"]), a["order"], a["title"]))
        return ok({"articles": [_listing(a) for a in rows], "categories": [c for c in cats if any(
            a["category"] == c for a in rows)], "q": "", "admin": admin})
    terms = [t for t in re.split(r"\s+", q) if t]
    hits = []
    for a in items.values():
        text = plain(a["body"], admin).lower()
        title, tags, summ = a["title"].lower(), " ".join(a["tags"]).lower(), a["summary"].lower()
        score = 0
        for t in terms:
            s = (10 if t in title else 0) + (6 if t in tags else 0) + (3 if t in summ else 0) + min(5, text.count(t))
            if not s:
                score = 0
                break
            score += s
        if score:
            pos = text.find(terms[0])
            snip = text[max(0, pos - 60): pos + 140] if pos >= 0 else a["summary"]
            hits.append((score, dict(_listing(a), snippet=("…" if pos > 60 else "") + snip.strip() + "…")))
    hits.sort(key=lambda h: (-h[0], h[1]["title"]))
    return ok({"articles": [h[1] for h in hits[:40]], "categories": [], "q": q, "admin": admin})


@bp.get("/a/<key>")
def get_article(key):
    """One article, rendered, with table of contents, related articles and votes."""
    items = articles()
    a = items.get(key)
    if not a:
        raise PanelError("Article not found")
    admin = core.is_admin()
    body, toc = render(a["body"], admin)
    rel = [items[k] for k in a["related"] if k in items and k != key]
    if len(rel) < 4:   # fill with articles from the same category
        rel += sorted((x for x in items.values() if x["category"] == a["category"] and x["key"] != key and x not in rel),
                      key=lambda x: x["order"])[:4 - len(rel)]
    v = query("SELECT SUM(helpful=1) up, SUM(helpful=0) down FROM docs_votes WHERE key=?", (key,), one=True) or {}
    mine = query("SELECT helpful FROM docs_votes WHERE key=? AND user_id=?", (key, core.me()["id"]), one=True)
    return ok({**_listing(a), "related_keys": a["related"], "html": body, "toc": toc,
               "related": [{"key": r["key"], "title": r["title"], "category": r["category"]} for r in rel],
               "votes": {"up": v.get("up") or 0, "down": v.get("down") or 0, "mine": None if not mine else bool(mine["helpful"])},
               "updated": a.get("updated", 0)})


@bp.post("/a/<key>/vote")
def vote(key):
    """Record "Was this helpful?" for an article."""
    check(key in articles(), "Article not found")
    helpful = 1 if core.json_body(request).get("helpful") else 0
    execute("INSERT INTO docs_votes(key,user_id,helpful,time) VALUES(?,?,?,?) "
            "ON CONFLICT(key,user_id) DO UPDATE SET helpful=excluded.helpful, time=excluded.time",
            (key, core.me()["id"], helpful, int(time.time())))
    return ok(msg="Thanks for the feedback")


@bp.post("/preview")
def preview():
    """Render markdown-lite (for the article editor preview)."""
    body = core.json_body(request).get("body") or ""
    check(len(body) <= 100000, "Article is too long")
    h, toc = render(body, core.is_admin())
    return ok({"html": h, "toc": toc})


@bp.get("/custom/<key>")
def custom_source(key):
    """Source of an article for editing (admin)."""
    core.admin_only()
    a = articles().get(key)
    if not a:
        raise PanelError("Article not found")
    return ok({**_listing(a), "body": a["body"], "related": a["related"]})


@bp.post("/custom")
def save_custom():
    """Create or update a custom article, or override a built-in one (admin)."""
    core.admin_only()
    d = core.json_body(request)
    key = (d.get("key") or "").strip().lower() or slug(d.get("title") or "")
    check(KEY_RE.match(key), "Key: lowercase letters, numbers and dashes")
    title = (d.get("title") or "").strip()
    check(1 <= len(title) <= 120, "Title is required (max 120 characters)")
    cat = (d.get("category") or "Getting started").strip()[:40] or "Getting started"
    body = d.get("body") or ""
    check(1 <= len(body) <= 100000, "Article text is required (max 100 KB)")
    tags = ",".join(_csv(d.get("tags") if isinstance(d.get("tags"), str) else ",".join(d.get("tags") or [])))[:300]
    rel = ",".join(k for k in _csv(d.get("related") if isinstance(d.get("related"), str) else ",".join(d.get("related") or []))
                   if KEY_RE.match(k))[:300]
    execute("INSERT INTO docs_custom(key,title,category,summary,tags,related,body,admin_only,updated,author) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET title=excluded.title, category=excluded.category,"
            " summary=excluded.summary, tags=excluded.tags, related=excluded.related, body=excluded.body,"
            " admin_only=excluded.admin_only, updated=excluded.updated, author=excluded.author",
            (key, title, cat, (d.get("summary") or "").strip()[:240], tags, rel, body, 1 if d.get("admin_only") else 0,
             int(time.time()), core.me()["username"] if core.me() else ""))
    oplog("docs_save", key)
    return ok({"key": key}, "Article saved")


@bp.post("/custom/<key>/delete")
def delete_custom(key):
    """Delete a custom article, or restore a built-in one to its original text (admin)."""
    core.admin_only()
    check(query("SELECT key FROM docs_custom WHERE key=?", (key,), one=True), "Not a custom article")
    execute("DELETE FROM docs_custom WHERE key=?", (key,))
    oplog("docs_delete", key)
    return ok({"restored": key in builtin()}, "Built-in article restored" if key in builtin() else "Article deleted")


@bp.get("/feedback")
def feedback():
    """Helpful / not helpful votes per article (admin)."""
    core.admin_only()
    items = articles()
    rows = query("SELECT key, SUM(helpful=1) up, SUM(helpful=0) down, MAX(time) last FROM docs_votes GROUP BY key "
                 "ORDER BY down DESC, up DESC")
    for r in rows:
        r["title"] = items.get(r["key"], {}).get("title", r["key"])
    return ok(rows)
