"""SEO studio: per-website SEO audit (real crawler), on-site SEO tools, meta / social previews, content helper
and response-time monitoring.

Audit   - a polite crawler (same host, robots.txt respected, max ~200 pages, 4 workers, hard time budget) that runs
          as a background task and stores a scored report (0-100) with prioritised issues and a plain-English fix.
Tools   - robots.txt editor, sitemap.xml generator (from the crawl or WordPress' native wp-sitemap, optional daily
          regeneration), canonical host (force https + www / non-www, via siteext's redirect settings), search
          engine verification files, IndexNow key + submit, custom 404 / 50x pages, security headers, gzip / brotli /
          browser cache and a WebP image converter with an optional nginx rule that serves .webp when accepted.
Preview - Google result snippet and social cards for a URL. Content - keyword density, Flesch readability, outline.
Speed   - DNS / connect / TLS / TTFB / total of the homepage, sampled hourly by a scheduler thread.

Nginx changes are snippet files in core.VHOST_EXT_DIR/<domain>/seo-*.conf (+ /etc/nginx/conf.d/eclat-seo.conf for the
WebP map); every write is followed by sites.write_conf() (nginx -t + reload) and rolled back on failure. Redirects,
error pages, gzip and browser cache reuse modules/siteext.py (its settings + regenerate()).

Security: customers only reach their own sites (sites.get_site). Files in a customer's web root are written as the
customer's Linux user (runuser), never followed through symlinks as root. Outgoing requests only go to ports 80/443
of public (global) IPs; a site's own names may fall back to this server (127.0.0.1) so audits work before DNS.
"""
import os
import re
import io
import csv
import ssl
import json
import glob
import time
import zlib
import base64
import random
import socket
import hashlib
import secrets
import tempfile
import threading
import ipaddress
import http.client
import urllib.error
import urllib.request
import urllib.robotparser
from html import unescape
from html.parser import HTMLParser
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit, urljoin, quote
from xml.sax.saxutils import escape as xml_escape

from flask import Blueprint, request, Response

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO
from modules import sites
from modules import siteext

try:
    from modules import domaintools
except Exception:  # noqa: BLE001 - optional helper module
    domaintools = None

bp = Blueprint("seo", __name__, url_prefix="/api/seo")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS seo_reports (
    id INTEGER PRIMARY KEY, site_id INTEGER, owner_id INTEGER DEFAULT 0, created INTEGER, finished INTEGER DEFAULT 0,
    status TEXT DEFAULT 'running', progress INTEGER DEFAULT 0, phase TEXT DEFAULT '', pages INTEGER DEFAULT 0,
    score INTEGER DEFAULT 0, counts TEXT DEFAULT '{}', data TEXT DEFAULT '', task_id INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS seo_reports_site ON seo_reports(site_id, id);
CREATE TABLE IF NOT EXISTS seo_settings (site_id INTEGER PRIMARY KEY, data TEXT DEFAULT '{}', updated INTEGER);
CREATE TABLE IF NOT EXISTS seo_timings (
    id INTEGER PRIMARY KEY, site_id INTEGER, t INTEGER, dns REAL, connect REAL, tls REAL, ttfb REAL, total REAL,
    status INTEGER DEFAULT 0, up INTEGER DEFAULT 1, error TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS seo_timings_site ON seo_timings(site_id, t);
""")

UA = "EclatPanel-SEO/1.0 (+site audit)"
UA_TOKEN = "EclatPanel-SEO"
NET_TIMEOUT = 8.0
MAX_HTML = 3 * 1024 * 1024
MAX_HOPS = 5
CRAWL_BUDGET = 900            # seconds for one whole audit
CRAWL_WORKERS = 4
POLITE_DELAY = 0.15
MAX_EXTERNAL = 150
MAX_ASSETS = 250
KEEP_REPORTS = 30
RUN_GAP = 60                  # customers: seconds between two audits of one site
_crawls = threading.BoundedSemaphore(2)
_running = set()
_rlock = threading.Lock()

if DEMO:
    SEO_HTTP_CONF = os.path.join(core.SERVER_DIR, "nginx", "conf.d", "eclat-seo.conf")
else:
    SEO_HTTP_CONF = "/etc/nginx/conf.d/eclat-seo.conf"

SNIPPETS = ("seo-headers.conf", "seo-perf.conf", "seo-files.conf", "seo-webp.conf", "seo.json")
ERR_DIR = "eclat-errors"
INDEXNOW_API = "https://api.indexnow.org/indexnow"
ASSET_EXT = re.compile(r"\.(css|js|mjs|png|jpe?g|gif|webp|avif|svg|ico|bmp|tiff?|woff2?|ttf|otf|eot|mp4|webm|mp3|ogg|wav|pdf|zip|gz|"
                       r"tgz|rar|7z|docx?|xlsx?|pptx?|csv|xml|json|txt|exe|dmg|apk|iso)$", re.I)
IMG_EXT = re.compile(r"\.(png|jpe?g|gif|webp|avif|svg|ico|bmp)$", re.I)
HREFLANG_RE = re.compile(r"^(x-default|[a-z]{2,3}(-[A-Za-z]{4})?(-([A-Za-z]{2}|\d{3}))?)$", re.I)
GOOGLE_FILE_RE = re.compile(r"^google[0-9a-f]{16}\.html$")
YANDEX_FILE_RE = re.compile(r"^yandex_[0-9a-f]{16}\.html$")
BING_CODE_RE = re.compile(r"^[0-9A-Fa-f]{32}$")
YANDEX_CODE_RE = re.compile(r"^[0-9a-f]{16}$")
GMETA_RE = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
INDEXNOW_KEY_RE = re.compile(r"^[A-Za-z0-9-]{8,128}$")
REFERRERS = ("strict-origin-when-cross-origin", "no-referrer", "same-origin", "strict-origin", "no-referrer-when-downgrade")
EXPIRES = siteext.EXPIRES


# =========================================================================== settings
def defaults():
    return {
        "headers": {"on": False, "nosniff": True, "xfo": True, "referrer": "strict-origin-when-cross-origin",
                    "permissions": True, "hsts": "default"},
        "perf": {"brotli": False},
        "webp": {"serve": False, "quality": 80},
        "sitemap": {"mode": "crawl", "daily": False, "last": 0, "urls": 0},
        "indexnow": {"key": "", "last": 0, "last_count": 0, "last_status": ""},
        "errors": {"404": False, "500": False},
        "gmeta": "",
        "monitor": True,
    }


def load_settings(sid):
    row = query("SELECT data FROM seo_settings WHERE site_id=?", (sid,), one=True)
    try:
        return siteext.merge(defaults(), json.loads(row["data"]) if row else {})
    except ValueError:
        return defaults()


def save_settings(sid, st):
    execute("INSERT INTO seo_settings(site_id,data,updated) VALUES(?,?,?) ON CONFLICT(site_id) DO UPDATE SET "
            "data=excluded.data, updated=excluded.updated", (sid, json.dumps(st), int(time.time())))


def as_bool(v):
    return v in (True, 1, "1", "true", "on", "yes")


def site_names(site):
    return [n for n in dict.fromkeys([site["domain"]] + (site.get("aliases") or "").split()) if n and not n.startswith("*.")]


def base_url(site):
    return ("https" if site.get("ssl") else "http") + "://" + site["domain"]


def docroot(site):
    if domaintools is not None:
        try:
            return domaintools.docroot(site)
        except Exception:  # noqa: BLE001
            pass
    return site["root"]


def ext_dir(site):
    return os.path.join(core.VHOST_EXT_DIR, site["domain"])


def is_wordpress(site):
    r = docroot(site)
    return os.path.isfile(os.path.join(r, "wp-config.php")) or os.path.isdir(os.path.join(r, "wp-includes"))


def brotli_available():
    if DEMO:
        return True
    return bool(glob.glob("/etc/nginx/modules-enabled/*brotli*"))


def cwebp_available():
    return DEMO or core.which("cwebp")


# =========================================================================== files in the web root (as the owner)
def _inside(path, base):
    p, b = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(base))
    return p == b or p.startswith(b.rstrip(os.sep) + os.sep)


def site_path(site, rel):
    rel = str(rel or "").replace("\\", "/").lstrip("/")
    check(rel and ".." not in rel.split("/") and re.match(r"^[A-Za-z0-9._/-]{1,200}$", rel), "Invalid file name")
    root = docroot(site)
    full = os.path.join(root, *rel.split("/"))
    check(_inside(os.path.dirname(full) if os.path.isdir(os.path.dirname(full)) else root, root), "Path outside the website")
    return root, full


def read_site_file(site, rel, limit=512 * 1024):
    """Read a file of the web root without following symlinks out of it (root process, customer data)."""
    root, full = site_path(site, rel)
    if not os.path.isfile(full) or os.path.islink(full) or not _inside(full, root):
        return None
    with open(full, "rb") as f:
        return f.read(limit).decode("utf-8", errors="replace")


def write_site_file(site, rel, content):
    """Write a text file into the site's web root as the site owner (customer Linux user or www-data)."""
    root, full = site_path(site, rel)
    check(not os.path.islink(full), f"/{rel} is a symbolic link - remove it first")
    owner = sites.site_owner(site)
    d = os.path.dirname(full)
    if DEMO:
        core.write_file(full, content)
        return full
    if owner:
        u = owner["username"]
        if not os.path.isdir(d):
            code, out = core.run(["runuser", "-u", u, "--", "mkdir", "-p", d])
            check(code == 0, out or "Could not create folder")
        check(_inside(d, root), "Path outside the website")
        code, out = core.run(["runuser", "-u", u, "--", "tee", full], input=content)
        check(code == 0, (out or "write failed")[-300:])
        return full
    os.makedirs(d, exist_ok=True)
    check(_inside(d, root), "Path outside the website")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(full, flags, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    core.run(["chown", "-h", "www-data:www-data", full])
    return full


def delete_site_file(site, rel):
    root, full = site_path(site, rel)
    if not os.path.lexists(full):
        return
    owner = sites.site_owner(site)
    if DEMO or not owner:
        if os.path.islink(full) or os.path.isfile(full):
            os.remove(full)
        return
    core.run(["runuser", "-u", owner["username"], "--", "rm", "-f", full])


# =========================================================================== snippets + nginx
_orig_render = getattr(sites.render_vhost, "_seo_prev", sites.render_vhost)
HSTS_LINE = '    add_header Strict-Transport-Security "max-age=31536000" always;\n'
HSTS_STRONG = '    add_header Strict-Transport-Security "max-age=63072000; includeSubDomains; preload" always;\n'


def render_vhost(site):
    """Wraps sites.render_vhost (after siteext's wrapper): HSTS policy of the security-headers preset."""
    out = _orig_render(site)
    try:
        o = json.loads(core.read_file(os.path.join(core.VHOST_EXT_DIR, site["domain"], "seo.json"), "") or "{}")
    except ValueError:
        o = {}
    if o.get("hsts") == "off":
        out = out.replace(HSTS_LINE, "")
    elif o.get("hsts") == "strong":
        out = out.replace(HSTS_LINE, HSTS_STRONG)
    return out


render_vhost._seo_prev = _orig_render
sites.render_vhost = render_vhost


def header_lines(st):
    h = st["headers"]
    if not h.get("on"):
        return []
    out = []
    if h.get("nosniff"):
        out.append('add_header X-Content-Type-Options "nosniff" always;')
    if h.get("xfo"):
        out.append('add_header X-Frame-Options "SAMEORIGIN" always;')
    if h.get("referrer") in REFERRERS:
        out.append(f'add_header Referrer-Policy "{h["referrer"]}" always;')
    if h.get("permissions"):
        out.append('add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), interest-cohort=()" always;')
    return out


def managed_public_files(site, st):
    """Files the panel manages in the web root (served explicitly for reverse-proxy sites)."""
    names = ["robots.txt", "sitemap.xml"]
    root = docroot(site)
    try:
        for f in os.listdir(root):
            if GOOGLE_FILE_RE.match(f) or YANDEX_FILE_RE.match(f) or f == "BingSiteAuth.xml":
                names.append(f)
    except OSError:
        pass
    if st["indexnow"].get("key"):
        names.append(st["indexnow"]["key"] + ".txt")
    return [n for n in names if os.path.isfile(os.path.join(root, n)) or DEMO]


def build_files_conf(site, st):
    out = []
    if site["type"] == "proxy":
        for n in managed_public_files(site, st):
            out.append(f"location = /{n} {{ try_files $uri =404; }}")
    if st["errors"].get("404") or st["errors"].get("500"):
        out.append(f"location ^~ /{ERR_DIR}/ {{ internal; }}")
    if st.get("gmeta") and site["type"] != "proxy":
        out += [f"sub_filter '</head>' '<meta name=\"google-site-verification\" content=\"{st['gmeta']}\" /></head>';",
                "sub_filter_once on;"]
    return "# SEO studio files (Eclatrecon Panel)\n" + "\n".join(out) + "\n" if out else None


def build_headers_conf(site, st):
    lines = header_lines(st)
    return "# SEO studio security headers (Eclatrecon Panel)\n" + "\n".join(lines) + "\n" if lines else None


def build_perf_conf(site, st):
    if not st["perf"].get("brotli"):
        return None
    return ("# SEO studio brotli (Eclatrecon Panel)\nbrotli on;\nbrotli_comp_level 5;\nbrotli_static on;\n"
            "brotli_types text/plain text/css text/xml text/javascript application/javascript application/json "
            "application/xml application/rss+xml application/atom+xml image/svg+xml font/ttf font/otf;\n")


def build_webp_conf(site, st, expires="30d"):
    if not st["webp"].get("serve") or site["type"] == "proxy":
        return None
    inner = ["    add_header Vary Accept;"] + ["    " + l for l in header_lines(st)]
    if expires and expires != "off":
        inner.append(f"    expires {expires};")
    inner.append("    try_files $uri$eclat_webp_suffix $uri =404;")
    return ("# SEO studio: serve <image>.webp when the browser accepts WebP (Eclatrecon Panel)\n"
            "location ~* ^.+\\.(?:png|jpe?g)$ {\n" + "\n".join(inner) + "\n}\n")


def build_json(site, st):
    h = st["headers"]
    if h.get("on") and h.get("hsts") in ("off", "strong"):
        return json.dumps({"hsts": h["hsts"]})
    return None


def build_http_conf():
    return ("# Managed by Eclatrecon Panel (SEO studio) - http level\n"
            "map $http_accept $eclat_webp_suffix {\n    default \"\";\n    \"~*image/webp\" \".webp\";\n}\n")


def regenerate(site, st, sx_cfg=None, save=True):
    """Write this site's seo-* snippets, then nginx -t + reload via sites.write_conf (or siteext.regenerate when
    siteext settings change too). Everything is restored when nginx rejects the result."""
    d = ext_dir(site)
    sx = sx_cfg or siteext.load_cfg(site["id"])
    files = {
        os.path.join(d, "seo-files.conf"): build_files_conf(site, st),
        os.path.join(d, "seo-headers.conf"): build_headers_conf(site, st),
        os.path.join(d, "seo-perf.conf"): build_perf_conf(site, st),
        os.path.join(d, "seo-webp.conf"): build_webp_conf(site, st, sx["adv"].get("expires", "30d")),
        os.path.join(d, "seo.json"): build_json(site, st),
    }
    if st["webp"].get("serve") and not os.path.exists(SEO_HTTP_CONF):
        files[SEO_HTTP_CONF] = build_http_conf()
    snap = siteext.snapshot(files)
    try:
        for p, content in files.items():
            if content is None:
                if os.path.exists(p):
                    os.remove(p)
            else:
                core.write_file(p, content, 0o644)
        if sx_cfg is not None:
            siteext.regenerate(site, sx_cfg)
        else:
            sites.write_conf(site)
    except Exception:
        siteext.restore(snap)
        raise
    if save:
        save_settings(site["id"], st)


def ctx(sid):
    site = sites.get_site(sid)          # ownership: customers only their own sites
    return site, load_settings(sid)


# =========================================================================== network (guarded HTTP client)
class Blocked(Exception):
    pass


def _ip_ok(ip):
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    return a.is_global


def resolve(host, port, own):
    """Return (ip, dns_ms, note). Only public IPs; a site's own names may fall back to this server."""
    t0 = time.monotonic()
    ips = []
    try:
        ips = [ai[4][0] for ai in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    except (socket.gaierror, UnicodeError, OSError):
        ips = []
    dns_ms = (time.monotonic() - t0) * 1000
    good = [ip for ip in ips if _ip_ok(ip)]
    if good:
        v4 = [ip for ip in good if ":" not in ip]
        return (v4 or good)[0], dns_ms, ""
    if own:
        return "127.0.0.1", dns_ms, "served locally (DNS does not point to a public address yet)"
    if ips:
        raise Blocked(f"{host} resolves to a private address - not checked")
    raise Blocked(f"{host} does not resolve")


class _Conn(http.client.HTTPConnection):
    def __init__(self, sock, host, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self.sock = sock

    def connect(self):  # already connected
        pass


def _decode(body, enc):
    enc = (enc or "").lower().strip()
    try:
        if enc == "gzip":
            return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, MAX_HTML)
        if enc == "deflate":
            try:
                return zlib.decompressobj().decompress(body, MAX_HTML)
            except zlib.error:
                return zlib.decompressobj(-zlib.MAX_WBITS).decompress(body, MAX_HTML)
    except zlib.error:
        return b""
    if enc == "br":
        try:
            import brotli  # optional
            return brotli.decompress(body)[:MAX_HTML]
        except Exception:  # noqa: BLE001
            return b""
    return body


def fetch_once(url, method="GET", own=(), max_body=MAX_HTML, accept_enc="gzip, deflate", timeout=NET_TIMEOUT):
    """One HTTP request (no redirects). Returns a dict with status, headers, body and timings in ms."""
    if DEMO:
        return demo_fetch(url, method, accept_enc)
    p = urlsplit(url)
    scheme, host = p.scheme.lower(), (p.hostname or "").lower()
    res = {"url": url, "status": 0, "headers": {}, "body": b"", "wire": 0, "size": 0, "error": "", "tls_error": "",
           "dns": 0.0, "connect": 0.0, "tls": 0.0, "ttfb": 0.0, "total": 0.0, "ip": "", "note": ""}
    try:
        port = p.port or (443 if scheme == "https" else 80)
    except ValueError:
        res["error"] = "invalid port"
        return res
    if scheme not in ("http", "https") or port not in (80, 443) or not host:
        res["error"] = "only http(s) on ports 80/443 is checked"
        return res
    t_start = time.monotonic()
    try:
        ip, res["dns"], res["note"] = resolve(host, port, host in own)
    except Blocked as e:
        res["error"] = str(e)
        return res
    res["ip"] = ip
    sock = None
    try:
        t0 = time.monotonic()
        sock = socket.create_connection((ip, port), timeout=timeout)
        res["connect"] = (time.monotonic() - t0) * 1000
        if scheme == "https":
            t0 = time.monotonic()
            ctx = ssl.create_default_context()
            try:
                sock = ctx.wrap_socket(sock, server_hostname=host)
            except ssl.SSLCertVerificationError as e:
                res["tls_error"] = getattr(e, "verify_message", "") or str(e)
                sock.close()
                sock = socket.create_connection((ip, port), timeout=timeout)
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                sock = ctx.wrap_socket(sock, server_hostname=host)
            res["tls"] = (time.monotonic() - t0) * 1000
        conn = _Conn(sock, host, port, timeout)
        path = urlunsplit(("", "", p.path or "/", p.query, "")) or "/"
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host)
        conn.putheader("User-Agent", UA)
        conn.putheader("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8")
        conn.putheader("Accept-Encoding", accept_enc)
        conn.putheader("Connection", "close")
        conn.endheaders()
        t0 = time.monotonic()
        r = conn.getresponse()
        res["ttfb"] = (time.monotonic() - t0) * 1000
        res["status"] = r.status
        hdrs = {}
        for k, v in r.getheaders():
            k = k.lower()
            hdrs[k] = hdrs[k] + ", " + v if k in hdrs else v
        res["headers"] = hdrs
        if method != "HEAD" and max_body:
            raw = r.read(max_body)
            res["wire"] = len(raw)
            res["body"] = _decode(raw, hdrs.get("content-encoding"))
        else:
            try:
                res["wire"] = int(hdrs.get("content-length") or 0)
            except ValueError:
                res["wire"] = 0
        res["size"] = len(res["body"])
    except (OSError, http.client.HTTPException, ssl.SSLError, ValueError) as e:
        res["error"] = (type(e).__name__ + ": " + str(e))[:200] if str(e) else type(e).__name__
    finally:
        try:
            sock and sock.close()
        except OSError:
            pass
    res["total"] = (time.monotonic() - t_start) * 1000
    return res


def fetch(url, method="GET", own=(), follow=True, max_body=MAX_HTML, accept_enc="gzip, deflate", stay_own=False):
    """Follow redirects (max 5). own = this site's names. stay_own: stop at the first redirect off the site."""
    chain = []
    cur = url
    for _ in range(MAX_HOPS + 1):
        r = fetch_once(cur, method, own, max_body, accept_enc)
        chain.append({"url": cur, "status": r["status"], "ms": round(r["ttfb"] + r["connect"] + r["tls"] + r["dns"]),
                      "error": r["error"]})
        loc = r["headers"].get("location")
        if follow and r["status"] in (301, 302, 303, 307, 308) and loc:
            nxt = norm_url(urljoin(cur, loc.strip()))
            if not nxt:
                break
            if stay_own and (urlsplit(nxt).hostname or "") not in own:
                r["offsite"] = nxt
                break
            cur = nxt
            continue
        break
    r["chain"] = chain
    r["final"] = cur
    return r


def norm_url(u):
    try:
        p = urlsplit(u.strip())
        scheme = p.scheme.lower()
        if scheme not in ("http", "https") or not p.hostname:
            return None
        host = p.hostname.lower().rstrip(".")
        port = p.port
    except ValueError:
        return None
    netloc = host if not port or (scheme, port) in (("http", 80), ("https", 443)) else f"{host}:{port}"
    path = p.path or "/"
    path = quote(path, safe="/%:@!$&'()*+,;=-._~")
    return urlunsplit((scheme, netloc, path, p.query, ""))


# =========================================================================== HTML parsing
class PageParser(HTMLParser):
    SKIP = ("script", "style", "noscript", "template", "svg")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.lang, self.base = None, "", ""
        self.meta, self.og, self.tw = {}, {}, {}
        self.canonical, self.hreflang, self.links, self.imgs, self.res = [], [], [], [], []
        self.headings, self.jsonld, self.text = [], [], []
        self._in_title = False
        self._skip = 0
        self._ld = None
        self._h = None
        self.viewport = False
        self.icon = ""

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "").strip()
        elif tag == "base" and a.get("href") and not self.base:
            self.base = a["href"].strip()
        elif tag == "title" and self.title is None:
            self._in_title, self.title = True, ""
        elif tag == "meta":
            name = (a.get("name") or "").lower().strip()
            prop = (a.get("property") or "").lower().strip()
            content = (a.get("content") or "").strip()
            if name == "viewport":
                self.viewport = True
            if prop.startswith("og:"):
                self.og.setdefault(prop[3:], content)
            if name.startswith("twitter:") or prop.startswith("twitter:"):
                self.tw.setdefault((name or prop)[8:], content)
            if name:
                self.meta.setdefault(name, content)
        elif tag == "link":
            rel = (a.get("rel") or "").lower().split()
            href = a.get("href", "").strip()
            if "canonical" in rel:
                self.canonical.append(href)
            if "alternate" in rel and a.get("hreflang"):
                self.hreflang.append({"lang": a["hreflang"].strip(), "href": href})
            if "stylesheet" in rel and href:
                self.res.append(("css", href))
            if ("icon" in rel or "shortcut" in rel) and href and not self.icon:
                self.icon = href
        elif tag == "a":
            href = a.get("href", "").strip()
            if href:
                self.links.append({"href": href, "nofollow": "nofollow" in (a.get("rel") or "").lower()})
        elif tag == "img":
            src = (a.get("src") or a.get("data-src") or "").strip()
            if src:
                self.imgs.append({"src": src, "alt": "alt" in a, "alt_text": a.get("alt", ""),
                                  "dims": bool(a.get("width") and a.get("height")), "lazy": a.get("loading") == "lazy"})
                self.res.append(("img", src))
        elif tag in ("script",):
            t = (a.get("type") or "").lower()
            if t == "application/ld+json":
                self._ld = []
            elif a.get("src"):
                self.res.append(("js", a["src"].strip()))
            self._skip += 1
        elif tag in ("iframe", "source", "video", "audio", "embed"):
            if a.get("src"):
                self.res.append(("media", a["src"].strip()))
        if tag in ("style", "noscript", "template", "svg"):
            self._skip += 1
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._h = [int(tag[1]), []]

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            if self._ld is not None:
                self.jsonld.append("".join(self._ld))
                self._ld = None
            self._skip = max(0, self._skip - 1)
        elif tag in ("style", "noscript", "template", "svg"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._h:
            self.headings.append({"level": self._h[0], "text": re.sub(r"\s+", " ", "".join(self._h[1])).strip()[:200]})
            self._h = None

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
            return
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        if self._h is not None:
            self._h[1].append(data)
        self.text.append(data)


def parse_html(body):
    p = PageParser()
    try:
        p.feed(body)
        p.close()
    except Exception:  # noqa: BLE001 - malformed html: keep what was parsed
        pass
    return p


def body_text(res):
    ct = res["headers"].get("content-type", "")
    m = re.search(r"charset=([\w-]+)", ct, re.I)
    enc = m.group(1) if m else "utf-8"
    try:
        return res["body"].decode(enc, errors="replace")
    except LookupError:
        return res["body"].decode("utf-8", errors="replace")


def jsonld_types(blocks):
    types, errors = [], 0
    for b in blocks:
        try:
            data = json.loads(b.strip())
        except ValueError:
            errors += 1
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                t = x.get("@type")
                if isinstance(t, str):
                    types.append(t)
                elif isinstance(t, list):
                    types += [str(i) for i in t]
                if "@graph" in x:
                    stack.append(x["@graph"])
    return sorted(set(types)), errors


WORD_RE = re.compile(r"[^\W\d_][\w'-]*", re.U)


def words_of(text):
    return WORD_RE.findall(text)


def analyze_page(res, url):
    """Extract SEO facts from one fetched HTML page."""
    html = body_text(res)
    p = parse_html(html)
    base = urljoin(url, p.base) if p.base else url
    text = unescape(re.sub(r"\s+", " ", " ".join(p.text))).strip()
    wc = len(words_of(text))
    title = re.sub(r"\s+", " ", p.title or "").strip()
    desc = p.meta.get("description", "").strip()
    robots = ",".join(x for x in (p.meta.get("robots", ""), p.meta.get("googlebot", "")) if x).lower()
    xrobots = res["headers"].get("x-robots-tag", "").lower()
    types, ld_err = jsonld_types(p.jsonld)
    links = []
    for l in p.links:
        h = l["href"]
        if h.startswith(("#", "mailto:", "tel:", "javascript:", "data:", "sms:")):
            continue
        u = norm_url(urljoin(base, h))
        if u:
            links.append({"url": u, "nofollow": l["nofollow"]})
    imgs = []
    for i in p.imgs:
        u = norm_url(urljoin(base, i["src"])) if not i["src"].startswith("data:") else None
        imgs.append({"src": u or i["src"][:80], "alt": i["alt"], "dims": i["dims"]})
    resources = []
    for kind, src in p.res:
        if src.startswith("data:"):
            continue
        u = norm_url(urljoin(base, src))
        if u:
            resources.append((kind, u))
    mixed = []
    if url.startswith("https://"):
        mixed = sorted({u for _, u in resources if u.startswith("http://")})[:20]
    canon = norm_url(urljoin(base, p.canonical[0])) if p.canonical and p.canonical[0] else ""
    return {
        "title": title, "title_len": len(title), "desc": desc, "desc_len": len(desc),
        "canonical": canon, "canonical_count": len(p.canonical),
        "h1": [h["text"] for h in p.headings if h["level"] == 1][:5],
        "h1_count": sum(1 for h in p.headings if h["level"] == 1),
        "outline": p.headings[:80], "robots": robots, "x_robots": xrobots,
        "noindex": "noindex" in robots or "noindex" in xrobots or "none" in robots.split(","),
        "nofollow_meta": "nofollow" in robots,
        "hreflang": p.hreflang[:50], "og": {k: v[:300] for k, v in list(p.og.items())[:20]},
        "twitter": {k: v[:300] for k, v in list(p.tw.items())[:12]}, "jsonld": types, "jsonld_errors": ld_err,
        "lang": p.lang, "viewport": p.viewport, "words": wc, "links": links, "imgs": imgs[:300],
        "resources": resources[:400], "mixed": mixed, "icon": norm_url(urljoin(base, p.icon)) if p.icon else "",
        "hash": hashlib.sha1((title + "\n" + desc + "\n" + text).encode("utf-8", "replace")).hexdigest()[:16],
        "_text": text,
    }


# =========================================================================== issues + score
# code: (severity, title, how to fix)
ISSUES = {
    "home_down": ("critical", "Homepage is not reachable",
                  "The crawler could not load the homepage. Check that the site is started, that DNS points to this server and "
                  "look at the site's error log (Websites > Manage > Logs)."),
    "server_error": ("critical", "Pages return a server error (5xx)",
                     "Visitors and search engines get an error page. Open the error log for the site, fix the PHP / app error "
                     "and re-run the audit."),
    "broken_internal": ("critical", "Broken internal links (4xx)",
                        "These pages link to addresses on your own site that do not exist. Fix the link in the page, or add a 301 "
                        "redirect from the old address (Site tools > Redirects)."),
    "noindex_home": ("critical", "Homepage is blocked from search engines (noindex)",
                     "Remove the robots noindex meta tag or X-Robots-Tag header from the homepage. In WordPress: Settings > Reading, "
                     "untick 'Discourage search engines from indexing this site'."),
    "robots_block_all": ("critical", "robots.txt blocks the whole site",
                         "robots.txt contains 'Disallow: /' for all crawlers, so search engines may not crawl anything. "
                         "Edit it in SEO studio > Tools > robots.txt."),
    "no_https": ("critical", "Site is not served over HTTPS",
                 "Get a free Let's Encrypt certificate under Websites > Manage > SSL, then turn on Force HTTPS in the canonical host tool."),
    "title_missing": ("critical", "Missing page title",
                      "Every page needs a unique <title> of about 30-60 characters describing the page. Set it in your CMS or template."),
    "mixed_content": ("warning", "Mixed content (HTTP resources on HTTPS pages)",
                      "These pages load images, scripts or styles over plain http://. Change the URLs to https:// (or relative URLs); "
                      "browsers block or warn about mixed content."),
    "desc_missing": ("warning", "Missing meta description",
                     "Add a <meta name=\"description\"> of 70-160 characters summarising the page. Search engines often show it "
                     "under the title in results."),
    "title_long": ("warning", "Title too long (over 60 characters)",
                   "Search engines cut long titles. Keep titles under about 60 characters with the important words first."),
    "title_short": ("notice", "Title very short (under 15 characters)",
                    "Short titles waste space in results. Describe the page in 30-60 characters."),
    "desc_long": ("notice", "Meta description too long (over 160 characters)",
                  "Descriptions longer than about 160 characters are cut in results. Shorten it."),
    "desc_short": ("notice", "Meta description very short (under 50 characters)",
                   "Write a description of 70-160 characters that makes people want to click."),
    "dup_title": ("warning", "Duplicate titles",
                  "Several pages share the same title, so search engines cannot tell them apart. Give each page its own title."),
    "dup_desc": ("warning", "Duplicate meta descriptions",
                 "Several pages share the same description. Write a unique description for each page."),
    "h1_missing": ("warning", "Missing H1 heading",
                   "Each page should have one main <h1> heading that says what the page is about."),
    "h1_multiple": ("notice", "More than one H1 heading",
                    "Use a single <h1> per page and h2-h6 for sub-sections."),
    "img_no_alt": ("warning", "Images without alt text",
                   "Add an alt attribute describing each image (alt=\"\" for purely decorative images). It helps accessibility and image search."),
    "broken_external": ("warning", "Broken external links",
                        "These links point to other websites that return an error or do not answer. Update or remove them."),
    "broken_image": ("warning", "Broken images",
                     "These images do not load (4xx / 5xx). Upload the missing file or fix the image URL."),
    "redirect_chain": ("warning", "Redirect chains (more than one hop)",
                       "A link goes through several redirects before reaching the page. Link directly to the final URL and make "
                       "old redirects point straight to the destination."),
    "slow_ttfb": ("warning", "Slow server response (TTFB over 800 ms)",
                  "The server takes long to start answering. Turn on caching (Site tools > Advanced > FastCGI cache, or a "
                  "WordPress cache plugin), update PHP and check slow database queries."),
    "no_compression": ("warning", "Text is sent without compression",
                       "Turn on gzip (and brotli if available) in SEO studio > Tools > Performance. It usually makes HTML, CSS and "
                       "JS 60-80% smaller."),
    "no_cache_static": ("warning", "Static files have no browser cache headers",
                        "Images, CSS and JS should be cached by the browser. Set a browser cache time in SEO studio > Tools > Performance."),
    "no_sitemap": ("warning", "No sitemap.xml found",
                   "Generate a sitemap in SEO studio > Tools > Sitemap and submit it in Google Search Console / Bing Webmaster Tools."),
    "http_not_redirected": ("warning", "HTTP is not redirected to HTTPS",
                            "The http:// version of the site still answers on its own. Turn on Force HTTPS in SEO studio > Tools > Canonical host."),
    "www_inconsistent": ("warning", "Both www and non-www versions answer",
                         "Pick one main address and redirect the other to it (SEO studio > Tools > Canonical host), so search "
                         "engines see one site instead of two copies."),
    "heavy_page": ("warning", "Heavy pages (over 3 MB)",
                   "Large pages load slowly on phones. Compress and resize images (convert them to WebP in Tools > Images) "
                   "and remove unused scripts."),
    "jsonld_invalid": ("warning", "Invalid structured data (JSON-LD)",
                       "A <script type=\"application/ld+json\"> block is not valid JSON. Check it with Google's Rich Results Test."),
    "no_viewport": ("warning", "No mobile viewport tag",
                    "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"> so the page works on phones."),
    "canonical_multiple": ("warning", "Several canonical tags on one page",
                           "A page must have at most one <link rel=\"canonical\">. Remove the extra ones (often two SEO plugins)."),
    "no_robots": ("notice", "No robots.txt file",
                  "A robots.txt file tells crawlers what to skip and where the sitemap is. Create one in SEO studio > Tools > robots.txt."),
    "canonical_missing": ("notice", "No canonical URL",
                          "Add <link rel=\"canonical\" href=\"...\"> pointing to the preferred address of the page to avoid duplicates."),
    "canonical_other": ("notice", "Canonical points to another URL",
                        "These pages tell search engines that another URL is the main version, so they will not be indexed "
                        "themselves. That is fine for duplicates; otherwise fix the canonical tag."),
    "noindex_pages": ("notice", "Pages excluded from search (noindex)",
                      "These pages ask search engines not to index them. Check that this is intended."),
    "thin_content": ("notice", "Thin content (under 200 words)",
                     "Pages with very little text rarely rank. Add useful content or noindex utility pages."),
    "large_image": ("notice", "Large images (over 300 KB)",
                    "Resize images to the size they are shown at and convert them to WebP (SEO studio > Tools > Images)."),
    "img_no_dims": ("notice", "Images without width / height",
                    "Set width and height attributes on images so the layout does not jump while loading (Cumulative Layout Shift)."),
    "og_missing": ("notice", "Missing Open Graph tags",
                   "Add og:title, og:description and og:image so links shared on Facebook, LinkedIn or WhatsApp show a nice card."),
    "twitter_missing": ("notice", "Missing Twitter / X card tags",
                        "Add <meta name=\"twitter:card\" content=\"summary_large_image\"> (X falls back to Open Graph for the rest)."),
    "no_structured_data": ("notice", "No structured data on the homepage",
                           "Add JSON-LD (Organization / WebSite, or Article / Product on inner pages) to qualify for rich results."),
    "no_lang": ("notice", "No language attribute",
                "Set <html lang=\"en\"> (or your language) so browsers and search engines know the page language."),
    "hreflang_invalid": ("notice", "Invalid hreflang values",
                         "hreflang must be a language code like en, en-GB or x-default, with an absolute URL."),
    "internal_redirects": ("notice", "Internal links that redirect",
                           "Links on your pages point to URLs that redirect. Update them to the final URL to save a round trip."),
    "no_hsts": ("notice", "No HSTS header",
                "HSTS tells browsers to always use HTTPS. Enable it in SEO studio > Tools > Security headers (needs SSL)."),
    "no_brotli": ("notice", "Brotli compression not enabled",
                  "Brotli compresses text about 15-20% better than gzip. Enable it in Tools > Performance (needs the nginx brotli module)."),
    "robots_blocked_pages": ("notice", "URLs blocked by robots.txt",
                             "These internal links were not crawled because robots.txt disallows them. Check that this is intended."),
}
WEIGHT = {"critical": 12.0, "warning": 4.5, "notice": 1.2}


def score_of(issues, n_pages):
    total = 0.0
    for it in issues:
        w = WEIGHT[it["severity"]]
        frac = 1.0 if it.get("site") or not n_pages else min(1.0, it["count"] / max(1, n_pages))
        total += w * (0.35 + 0.65 * min(1.0, frac * 2))
    return max(0, min(100, int(round(100 - total))))


def build_issues(pages, site_flags, ext_bad, img_bad, img_large):
    found = {}

    def add(code, url, detail=""):
        e = found.setdefault(code, {"urls": [], "details": {}})
        if url not in e["urls"]:
            e["urls"].append(url)
        if detail:
            e["details"][url] = detail[:300]

    html = [p for p in pages if p.get("html") and p["status"] == 200]
    by_title, by_desc = {}, {}
    for p in pages:
        u = p["url"]
        if p["status"] >= 500 or (p["status"] == 0 and p.get("error")):
            add("server_error", u, p.get("error") or f"HTTP {p['status']}")
        elif 400 <= p["status"] < 500:
            refs = ", ".join(p.get("from", [])[:3])
            add("broken_internal", u, f"HTTP {p['status']}" + (f" - linked from {refs}" if refs else ""))
        if len(p.get("chain", [])) > 2:
            add("redirect_chain", u, " > ".join(str(h["status"]) for h in p["chain"]))
        if p.get("redirected") and p.get("from"):
            add("internal_redirects", u, "redirects to " + p.get("final", ""))
    for p in html:
        u, a = p["url"], p["a"]
        if not a["title"]:
            add("title_missing", u)
        elif a["title_len"] > 60:
            add("title_long", u, f"{a['title_len']} characters: {a['title']}")
        elif a["title_len"] < 15:
            add("title_short", u, a["title"])
        if not a["desc"]:
            add("desc_missing", u)
        elif a["desc_len"] > 160:
            add("desc_long", u, f"{a['desc_len']} characters")
        elif a["desc_len"] < 50:
            add("desc_short", u, f"{a['desc_len']} characters")
        if a["title"] and not a["noindex"]:
            by_title.setdefault(a["title"].lower(), []).append(u)
        if a["desc"] and not a["noindex"]:
            by_desc.setdefault(a["desc"].lower(), []).append(u)
        if a["h1_count"] == 0:
            add("h1_missing", u)
        elif a["h1_count"] > 1:
            add("h1_multiple", u, f"{a['h1_count']} H1 headings")
        n = sum(1 for i in a["imgs"] if not i["alt"])
        if n:
            add("img_no_alt", u, f"{n} image(s) without alt")
        n = sum(1 for i in a["imgs"] if not i["dims"])
        if n:
            add("img_no_dims", u, f"{n} image(s)")
        if a["mixed"]:
            add("mixed_content", u, ", ".join(a["mixed"][:3]))
        if a["canonical_count"] > 1:
            add("canonical_multiple", u)
        if not a["canonical"]:
            add("canonical_missing", u)
        elif a["canonical"].rstrip("/") != p["final"].rstrip("/"):
            add("canonical_other", u, "canonical: " + a["canonical"])
        if a["noindex"]:
            add("noindex_home" if p.get("home") else "noindex_pages", u, a["robots"] or a["x_robots"])
        if a["words"] < 200 and not a["noindex"]:
            add("thin_content", u, f"{a['words']} words")
        if not a["og"].get("title") or not a["og"].get("image"):
            add("og_missing", u)
        if not a["twitter"].get("card"):
            add("twitter_missing", u)
        if a["jsonld_errors"]:
            add("jsonld_invalid", u, f"{a['jsonld_errors']} invalid block(s)")
        if p.get("home") and not a["jsonld"]:
            add("no_structured_data", u)
        if not a["viewport"]:
            add("no_viewport", u)
        if not a["lang"]:
            add("no_lang", u)
        bad = [h["lang"] for h in a["hreflang"] if not HREFLANG_RE.match(h["lang"]) or not h["href"].startswith(("http://", "https://"))]
        if bad:
            add("hreflang_invalid", u, ", ".join(bad[:5]))
        if p["ttfb"] > 800:
            add("slow_ttfb", u, f"{int(p['ttfb'])} ms")
        if p.get("weight", 0) > 3 * 1024 * 1024:
            add("heavy_page", u, f"{p['weight'] / 1048576:.1f} MB")
    for title, urls in by_title.items():
        if len(urls) > 1:
            for u in urls:
                add("dup_title", u, f"same title on {len(urls)} pages")
    for d, urls in by_desc.items():
        if len(urls) > 1:
            for u in urls:
                add("dup_desc", u, f"same description on {len(urls)} pages")
    for url, (status, refs) in ext_bad.items():
        add("broken_external", url, f"{status} - on {', '.join(refs[:2])}")
    for url, (status, refs) in img_bad.items():
        add("broken_image", url, f"{status} - on {', '.join(refs[:2])}")
    for url, size in img_large.items():
        add("large_image", url, f"{size // 1024} KB")
    for code, detail in site_flags.items():
        add(code, "(site)", detail)
    out = []
    for code, e in found.items():
        sev, title, fix = ISSUES[code]
        site_level = e["urls"] == ["(site)"]
        out.append({"code": code, "severity": sev, "title": title, "fix": fix, "count": 0 if site_level else len(e["urls"]),
                    "site": site_level, "urls": [] if site_level else e["urls"][:200],
                    "details": e["details"] if not site_level else {}, "detail": e["details"].get("(site)", "")})
    order = {"critical": 0, "warning": 1, "notice": 2}
    out.sort(key=lambda i: (order[i["severity"]], -i["count"]))
    return out


# =========================================================================== crawler
def _cached(h):
    cc = h.get("cache-control", "").lower()
    m = re.search(r"max-age=(\d+)", cc)
    return bool((m and int(m.group(1)) > 0 and "no-store" not in cc) or (h.get("expires") and "no-cache" not in cc))


def _size_of(r):
    try:
        return int(r["headers"].get("content-length") or 0) or r["wire"]
    except ValueError:
        return r["wire"]


def crawl(site, max_pages, progress, light=False):
    """Crawl the site and return the report dict (pages, issues, score...)."""
    own = set(site_names(site))
    t_end = time.monotonic() + CRAWL_BUDGET
    flags, info = {}, {}
    start = base_url(site) + "/"
    progress(2, "Fetching the homepage")
    home = fetch(start, own=own, stay_own=True)
    fin = urlsplit(home["final"])
    host = fin.hostname if fin.hostname in own else site["domain"]
    scheme = fin.scheme or "http"
    root = f"{scheme}://{host}/"
    info.update(start=start, root=root, home_status=home["status"], home_error=home["error"],
                home_chain=home["chain"], home_ttfb=round(home["ttfb"]), home_ip=home.get("ip", ""), note=home.get("note", ""))
    if home["status"] == 0:
        flags["home_down"] = home["error"] or "no answer"

    # ---- robots.txt
    progress(4, "Reading robots.txt")
    rp = urllib.robotparser.RobotFileParser()
    rob = fetch(root + "robots.txt", own=own, stay_own=True, max_body=512 * 1024)
    robots_txt = body_text(rob) if rob["status"] == 200 and "html" not in rob["headers"].get("content-type", "") else ""
    rp.parse(robots_txt.splitlines())
    info["robots"] = bool(robots_txt)
    if not robots_txt:
        flags["no_robots"] = f"/robots.txt answered {rob['status'] or rob['error']}"
    elif not rp.can_fetch("Googlebot", root) and not rp.can_fetch("*", root):
        flags["robots_block_all"] = "Disallow: / for all crawlers"

    # ---- sitemap
    sm_urls = [l.split(":", 1)[1].strip() for l in robots_txt.splitlines() if l.lower().startswith("sitemap:")]
    found_sm = ""
    for u in (sm_urls[:3] + [root + "sitemap.xml", root + "sitemap_index.xml", root + "wp-sitemap.xml"]):
        nu = norm_url(u)
        if not nu or (urlsplit(nu).hostname or "") not in own:
            continue
        r = fetch(nu, own=own, stay_own=True, max_body=64 * 1024)
        if r["status"] == 200 and b"<" in r["body"][:2048] and (b"urlset" in r["body"] or b"sitemapindex" in r["body"]):
            found_sm = nu
            break
    info["sitemap"] = found_sm
    if not found_sm:
        flags["no_sitemap"] = "none of /sitemap.xml, /sitemap_index.xml, /wp-sitemap.xml or robots.txt Sitemap: lines answer"

    # ---- https, www, compression, hsts, brotli
    progress(6, "Checking HTTPS and canonical host")
    if not site.get("ssl"):
        flags["no_https"] = "no certificate configured for this site"
    else:
        r = fetch(f"http://{site['domain']}/", own=own, follow=False, max_body=0)
        loc = r["headers"].get("location", "")
        info["http_redirect"] = r["status"]
        if r["status"] == 200 or (r["status"] in (301, 302, 307, 308) and not loc.startswith("https://")):
            flags["http_not_redirected"] = f"http://{site['domain']}/ answered {r['status']}"
        if not home["headers"].get("strict-transport-security"):
            flags["no_hsts"] = "Strict-Transport-Security header missing"
    other = site["domain"][4:] if site["domain"].startswith("www.") else "www." + site["domain"]
    if other in own and home["status"] == 200:
        r = fetch(f"{scheme}://{other}/", own=own, follow=False, max_body=0)
        info["www_status"] = r["status"]
        if r["status"] == 200:
            flags["www_inconsistent"] = f"{host} and {other} both answer 200"
    enc = home["headers"].get("content-encoding", "")
    info["encoding"] = enc
    if home["status"] == 200 and not enc and home["size"] > 1024:
        flags["no_compression"] = "homepage HTML sent uncompressed"
    if home["status"] == 200:
        rb = fetch_once(root, own=own, accept_enc="br", max_body=0)
        info["brotli"] = rb["headers"].get("content-encoding", "") == "br"
        if not info["brotli"] and enc:
            flags["no_brotli"] = "Accept-Encoding: br answered without brotli"

    # ---- BFS crawl
    queue = deque([(root, 0)])
    seen = {root}
    inlinks, external, assets, blocked = {}, {}, {}, []
    pages = []

    def one(item):
        url, depth = item
        time.sleep(POLITE_DELAY if not DEMO else 0)
        r = fetch(url, own=own, stay_own=True)
        pg = {"url": url, "final": r["final"], "status": r["status"], "error": r["error"], "depth": depth,
              "ttfb": round(r["ttfb"]), "wire": r["wire"], "size": r["size"], "chain": r["chain"],
              "redirected": r["final"] != url, "ctype": r["headers"].get("content-type", "").split(";")[0],
              "enc": r["headers"].get("content-encoding", ""), "cache": r["headers"].get("cache-control", ""),
              "lastmod": r["headers"].get("last-modified", ""), "html": False, "home": url == root, "tls_error": r["tls_error"]}
        if r.get("offsite"):
            pg["offsite"] = r["offsite"]
        if r["status"] == 200 and "html" in pg["ctype"] and (urlsplit(r["final"]).hostname or "") in own:
            pg["html"] = True
            pg["a"] = analyze_page(r, r["final"])
        return pg

    with ThreadPoolExecutor(max_workers=CRAWL_WORKERS, thread_name_prefix="seo-crawl") as pool:
        while queue and len(pages) < max_pages and time.monotonic() < t_end:
            batch = []
            while queue and len(batch) < CRAWL_WORKERS * 2 and len(pages) + len(batch) < max_pages:
                batch.append(queue.popleft())
            for pg in pool.map(one, batch):
                pages.append(pg)
                a = pg.get("a")
                if not a:
                    continue
                for l in a["links"]:
                    u = l["url"]
                    h = urlsplit(u).hostname or ""
                    if h in own:
                        inlinks.setdefault(u, [])
                        if len(inlinks[u]) < 5:
                            inlinks[u].append(pg["url"])
                        if ASSET_EXT.search(urlsplit(u).path):
                            e = assets.setdefault(u, ("file", []))
                            if len(e[1]) < 3:
                                e[1].append(pg["url"])
                            continue
                        if h != host or u in seen:
                            continue
                        seen.add(u)
                        if not rp.can_fetch(UA_TOKEN, u):
                            blocked.append(u)
                            continue
                        queue.append((u, pg["depth"] + 1))
                    else:
                        external.setdefault(u, [])
                        if len(external[u]) < 3:
                            external[u].append(pg["url"])
                for kind, u in a["resources"]:
                    if (urlsplit(u).hostname or "") in own:
                        e = assets.setdefault(u, (kind, []))
                        if len(e[1]) < 3:
                            e[1].append(pg["url"])
            done = len(pages)
            progress(8 + int(72 * done / max(1, min(max_pages, done + len(queue)))), f"Crawled {done} page(s), {len(queue)} queued")
            if DEMO:
                time.sleep(0.25)

        # ---- assets (sizes, cache headers, broken images) and external links
        img_bad, img_large, ext_bad, asset_size = {}, {}, {}, {}
        cached = checked = 0
        uncompressed = 0
        if not light:
            items = list(assets.items())[:MAX_ASSETS]
            progress(82, f"Checking {len(items)} images and files")

            def head_asset(it):
                u, (kind, refs) = it
                r = fetch(u, method="HEAD", own=own, stay_own=True, max_body=0)
                return u, kind, refs, r
            for u, kind, refs, r in pool.map(head_asset, items):
                st = r["status"]
                is_img = kind == "img" or IMG_EXT.search(urlsplit(u).path)
                if st >= 400 or st == 0:
                    (img_bad if is_img else ext_bad)[u] = (st or r["error"] or "no answer", refs)
                    continue
                size = _size_of(r)
                asset_size[u] = size
                if is_img and size > 300 * 1024:
                    img_large[u] = size
                if kind in ("img", "css", "js"):
                    checked += 1
                    cached += 1 if _cached(r["headers"]) else 0
            for u in [u for u, (k, _) in items if k in ("css", "js")][:3]:
                r = fetch_once(u, own=own, max_body=1)
                if r["status"] == 200 and not r["headers"].get("content-encoding") and _size_of(r) > 1024:
                    uncompressed += 1
            ext = list(external.items())[:MAX_EXTERNAL]
            progress(90, f"Checking {len(ext)} external links")

            def head_ext(it):
                u, refs = it
                r = fetch(u, method="HEAD", max_body=0)
                if r["status"] in (400, 403, 405, 501) or (r["status"] == 0 and "timed out" not in r["error"]
                                                            and "resolve" not in r["error"]):
                    r = fetch(u, method="GET", max_body=1024)
                return u, refs, r
            with ThreadPoolExecutor(max_workers=6, thread_name_prefix="seo-ext") as xp:
                for u, refs, r in xp.map(head_ext, ext):
                    if r["status"] in (404, 410) or r["status"] >= 500 or (r["status"] == 0 and r["error"]
                                                                          and "private address" not in r["error"]):
                        ext_bad[u] = (r["status"] or r["error"], refs)
        if checked >= 3 and cached < checked / 2:
            flags["no_cache_static"] = f"{checked - cached} of {checked} static files without Cache-Control / Expires"
        if uncompressed and "no_compression" not in flags:
            flags["no_compression"] = f"{uncompressed} CSS / JS file(s) sent uncompressed"

    progress(96, "Scoring")
    for pg in pages:
        pg["from"] = inlinks.get(pg["url"], [])
        a = pg.get("a")
        if a:
            pg["weight"] = pg["wire"] + sum(asset_size.get(u, 0) for _, u in a["resources"])
    if blocked:
        flags["robots_blocked_pages"] = f"{len(blocked)} URL(s), e.g. " + ", ".join(blocked[:3])
    issues = build_issues(pages, flags, ext_bad, img_bad, img_large)
    html_pages = [p for p in pages if p.get("html")]
    score = score_of(issues, len(html_pages))
    if "home_down" in flags:
        score = min(score, 10)
    out_pages = []
    for p in pages:
        a = p.pop("a", None)
        if a:
            ints = sum(1 for l in a["links"] if (urlsplit(l["url"]).hostname or "") in own)
            p.update(title=a["title"], title_len=a["title_len"], desc=a["desc"][:320], desc_len=a["desc_len"],
                     canonical=a["canonical"], h1=a["h1"][:3], h1_count=a["h1_count"], robots=a["robots"] or a["x_robots"],
                     noindex=a["noindex"], hreflang=len(a["hreflang"]), og=sorted(a["og"].keys())[:10],
                     tw=a["twitter"].get("card", ""), jsonld=a["jsonld"], imgs=len(a["imgs"]),
                     imgs_no_alt=sum(1 for i in a["imgs"] if not i["alt"]), links_int=ints, links_ext=len(a["links"]) - ints,
                     words=a["words"], mixed=len(a["mixed"]), hash=a["hash"], lang=a["lang"])
        out_pages.append(p)
    counts = Counter(i["severity"] for i in issues)
    avg_ttfb = round(sum(p["ttfb"] for p in html_pages) / len(html_pages)) if html_pages else 0
    summary = {"pages": len(pages), "html": len(html_pages), "critical": counts.get("critical", 0),
               "warning": counts.get("warning", 0), "notice": counts.get("notice", 0), "avg_ttfb": avg_ttfb,
               "avg_words": round(sum(p.get("words", 0) for p in html_pages) / len(html_pages)) if html_pages else 0,
               "avg_weight": round(sum(p.get("weight", 0) for p in html_pages) / len(html_pages)) if html_pages else 0,
               "external": len(external), "assets": len(assets), "blocked": len(blocked),
               "broken": sum(1 for p in pages if p["status"] >= 400) + len(ext_bad) + len(img_bad),
               "truncated": bool(queue)}
    return {"score": score, "summary": summary, "issues": issues, "pages": out_pages, "info": info,
            "max_pages": max_pages, "demo": DEMO}


def _progress_writer(rid):
    last = [0.0]

    def progress(pct, phase):
        now = time.monotonic()
        if now - last[0] < 0.7 and pct < 96:
            return
        last[0] = now
        execute("UPDATE seo_reports SET progress=?, phase=? WHERE id=?", (int(pct), phase[:200], rid))
    return progress


def run_audit(rid, site, max_pages, log):
    try:
        with _crawls:
            log(f"Crawling {base_url(site)}/ (max {max_pages} pages, robots.txt respected)")
            rep = crawl(site, max_pages, _progress_writer(rid))
        s = rep["summary"]
        execute("UPDATE seo_reports SET status='done', progress=100, phase='Finished', finished=?, pages=?, score=?, "
                "counts=?, data=? WHERE id=?", (int(time.time()), s["pages"], rep["score"],
                                                json.dumps({k: s[k] for k in ("critical", "warning", "notice")}),
                                                json.dumps(rep), rid))
        log(f"Score {rep['score']}/100 - {s['pages']} pages, {s['critical']} critical, {s['warning']} warnings, {s['notice']} notices")
        old = query("SELECT id FROM seo_reports WHERE site_id=? ORDER BY id DESC LIMIT -1 OFFSET ?", (site["id"], KEEP_REPORTS))
        for o in old:
            execute("DELETE FROM seo_reports WHERE id=?", (o["id"],))
        return rep
    except Exception as e:
        execute("UPDATE seo_reports SET status='failed', phase=?, finished=? WHERE id=?", (str(e)[:200], int(time.time()), rid))
        raise
    finally:
        with _rlock:
            _running.discard(site["id"])


def start_audit(site, max_pages):
    with _rlock:
        check(site["id"] not in _running, "An audit of this site is already running")
        row = query("SELECT created FROM seo_reports WHERE site_id=? ORDER BY id DESC LIMIT 1", (site["id"],), one=True)
        if not core.is_admin() and row:
            check(time.time() - row["created"] > RUN_GAP, "Please wait a minute before starting another audit of this site")
        _running.add(site["id"])
    try:
        rid = execute("INSERT INTO seo_reports(site_id,owner_id,created,status,progress,phase) VALUES(?,?,?,?,?,?)",
                      (site["id"], site.get("owner_id") or 0, int(time.time()), "running", 0, "Queued"))
        tid = core.start_task(f"SEO audit {site['domain']}", [lambda log: run_audit(rid, site, max_pages, log) and None])
    except Exception:
        with _rlock:
            _running.discard(site["id"])
        raise
    execute("UPDATE seo_reports SET task_id=? WHERE id=?", (tid, rid))
    return rid, tid


def latest_report(sid, need_data=True):
    row = query("SELECT * FROM seo_reports WHERE site_id=? AND status='done' ORDER BY id DESC LIMIT 1", (sid,), one=True)
    if row and need_data:
        try:
            row["data"] = json.loads(row["data"] or "{}")
        except ValueError:
            row["data"] = {}
    return row


# =========================================================================== demo network (simulated website)
DEMO_POSTS = ["nginx-performance-tuning", "how-we-cut-page-load-in-half", "choosing-a-php-version", "backup-strategy-101",
              "ssl-certificates-explained", "migrating-from-shared-hosting", "dns-records-for-beginners", "caching-wordpress",
              "email-deliverability-checklist", "image-optimisation-guide", "laravel-on-a-vps", "security-headers-in-practice"]
DEMO_EXT = {"https://developer.mozilla.org/en-US/docs/Web/HTTP": 200, "https://en.wikipedia.org/wiki/Search_engine_optimization": 200,
            "https://letsencrypt.org/": 200, "https://old-partner.example.net/offer": 0, "https://www.php.net/releases/": 200,
            "https://github.com/eclatrecon/old-repo": 404, "https://nginx.org/en/docs/": 200}
LOREM = ("fast reliable hosting makes every website feel instant our team tunes servers caches pages compresses images and "
         "keeps certificates fresh so visitors stay longer search engines crawl more pages and customers find what they "
         "need without waiting this guide explains the steps we follow on every server we manage and the simple checks "
         "you can run yourself to keep your site healthy secure and quick on phones tablets and desktops. "
         "Readers often ask which settings matter most. Start with caching. Then compress your images.").split()


def _demo_site(host):
    for s in query("SELECT * FROM sites"):
        if host in site_names(s):
            return s
    return None


def _demo_html(site, host, path, rnd):
    d = site["domain"]
    base = f"{'https' if site['ssl'] else 'http'}://{host}"
    nav = ["/", "/about/", "/blog/", "/shop/", "/pricing/", "/docs/", "/contact/", "/old-pricing/"]
    links, imgs, ld, og, noindex = list(nav), [], "", True, False
    slug = path.strip("/").split("/")[-1]
    title = f"{slug.replace('-', ' ').title() or 'Home'} | {d.split('.')[0].title()} Hosting"
    desc = (f"Learn about {path.strip('/').replace('/', ' ').replace('-', ' ') or 'our hosting'} at {d}: fast servers, "
            "free SSL and friendly support for your website.")
    words = 420
    if path == "/":
        links += [f"/blog/{p}/" for p in DEMO_POSTS[:4]] + ["/privacy/", "/terms/", "/newsletter/"]
        imgs = [("/images/hero.jpg", "Server room"), ("/images/logo.png", None)]
        ld = '{"@context":"https://schema.org","@type":"Organization","name":"%s","url":"%s/"}' % (d, base)
        title = f"{d.split('.')[0].title()} - Fast, secure managed hosting"
    elif path == "/blog/":
        links += [f"/blog/{p}/" for p in DEMO_POSTS] + ["/tag/news/", "/tag/tips/"]
    elif path.startswith("/blog/"):
        i = DEMO_POSTS.index(slug) if slug in DEMO_POSTS else 0
        links += [f"/blog/{DEMO_POSTS[(i + 1) % len(DEMO_POSTS)]}/", "/tag/tips/"] + list(DEMO_EXT)[i % 6:i % 6 + 2]
        imgs = [(f"/images/blog-{i}.jpg", "Illustration" if i % 3 else None), ("/images/author.png", "Author photo")]
        if i == 3:
            imgs.append((f"http://{host}/images/chart.png", "Chart"))
        if i == 5:
            imgs.append(("/images/missing-diagram.png", "Diagram"))
        ld = ('{"@context":"https://schema.org","@type":"BlogPosting","headline":"%s"}' % title) if i != 7 else '{"@type": "BlogPosting",}'
        if i in (2, 9):
            desc = ""
        if i == 4:
            title = "SSL certificates explained: everything you ever wanted to know about HTTPS, TLS and Let's Encrypt renewals"
        words = 700 + i * 60
    elif path.startswith("/tag/"):
        title, desc, words = f"Tag archive | {d}", f"All posts with this tag on {d}.", 120
    elif path.startswith("/shop/product-"):
        n = int(slug.split("-")[-1])
        words = 110
        imgs = [(f"/images/product-{n}.png", None if n % 2 else "Product photo")]
        ld = '{"@context":"https://schema.org","@type":"Product","name":"Plan %d"}' % n
        og = n % 3 != 0
    elif path == "/shop/":
        links += [f"/shop/product-{i}/" for i in range(1, 9)]
    elif path == "/about/":
        links += ["/team/", "https://github.com/eclatrecon/old-repo"]
        imgs = [("/images/team.jpg", "Our team")]
    elif path == "/thank-you/":
        noindex, words = True, 30
    elif path == "/docs/":
        links += ["/docs/getting-started/", "/docs/faq/", "/private/admin-notes/"]
    elif path == "/contact/":
        links += ["/thank-you/", "mailto:hello@" + d]
        desc = "Contact us."
    if path in ("/privacy/", "/terms/"):
        title = f"Legal | {d}"
    text = " ".join(rnd.choice(LOREM) for _ in range(words))
    h1 = "" if path == "/pricing/" else f"<h1>{title.split('|')[0].strip()}</h1>"
    if path == "/docs/faq/":
        h1 += "<h1>Frequently asked questions</h1>"
    meta = (f'<meta name="description" content="{desc}">' if desc else "")
    meta += f'<link rel="canonical" href="{base}{path}">' if path != "/docs/faq/" else ""
    if og:
        meta += (f'<meta property="og:title" content="{title}"><meta property="og:description" content="{desc}">'
                 f'<meta property="og:image" content="{base}/images/hero.jpg"><meta property="og:url" content="{base}{path}">'
                 f'<meta property="og:site_name" content="{d}"><meta property="og:type" content="website">'
                 '<meta name="twitter:card" content="summary_large_image">')
    if noindex:
        meta += '<meta name="robots" content="noindex, follow">'
    if path == "/":
        meta += (f'<link rel="alternate" hreflang="en" href="{base}/"><link rel="alternate" hreflang="de-DE" href="{base}/de/">'
                 f'<link rel="alternate" hreflang="x-default" href="{base}/">')
    viewport = "" if path == "/shop/product-3/" else '<meta name="viewport" content="width=device-width, initial-scale=1">'
    ldtag = f'<script type="application/ld+json">{ld}</script>' if ld else ""
    img_html = "".join(f'<img src="{s}"' + ("" if a is None else f' alt="{a}"') + ' width="800" height="450">' for s, a in imgs)
    body = (f'<!doctype html><html lang="en"><head><meta charset="utf-8">{viewport}<title>{title}</title>{meta}'
            f'<link rel="stylesheet" href="/assets/app.css"><link rel="icon" href="/favicon.ico">{ldtag}</head><body><nav>'
            + "".join(f'<a href="{l}">{l.strip("/") or "home"}</a> ' for l in links)
            + f"</nav><main>{h1}<h2>Overview</h2><p>{text[:len(text) // 2]}</p><h2>Details</h2><h3>Step by step</h3>"
            f"<p>{text[len(text) // 2:]}</p>{img_html}</main><script src=\"/assets/app.js\"></script></body></html>")
    return title, body


def demo_fetch(url, method="GET", accept_enc="gzip"):
    p = urlsplit(url)
    host, path = (p.hostname or "").lower(), p.path or "/"
    rnd = random.Random(url + str(int(time.time() // 3600)))
    time.sleep(rnd.uniform(0.005, 0.03))
    res = {"url": url, "status": 200, "headers": {"content-type": "text/html; charset=utf-8", "server": "nginx"}, "body": b"",
           "wire": 0, "size": 0, "error": "", "tls_error": "", "dns": rnd.uniform(1, 25), "connect": rnd.uniform(1, 18),
           "tls": rnd.uniform(8, 40) if p.scheme == "https" else 0.0, "ttfb": rnd.uniform(60, 380), "total": 0.0,
           "ip": "203.0.113.10", "note": ""}
    site = _demo_site(host)
    if not site:
        st = DEMO_EXT.get(norm_url(url) or url, 200)
        if st == 0:
            res.update(status=0, error="gaierror: Name or service not known")
            return res
        res["status"] = st
        if st == 200 and method != "HEAD":
            res["body"] = (f'<html lang="en"><head><title>{host} - example page</title><meta name="description" content="An example '
                           f'page on {host} used by the demo."><meta property="og:title" content="{host}"></head><body><h1>{host}'
                           "</h1><p>" + " ".join(LOREM[:60]) + "</p></body></html>").encode()
        res["size"] = res["wire"] = len(res["body"])
        return res
    sx = siteext.load_cfg(site["id"])
    st = load_settings(site["id"])
    h = res["headers"]
    if p.scheme == "http" and site["ssl"] and site["force_https"]:
        res.update(status=301, headers={"location": f"https://{host}{path}", "content-type": "text/html"})
        return res
    www = sx["redirects"].get("www")
    if (www == "to_root" and host == "www." + site["domain"]) or (www == "to_www" and host == site["domain"]):
        tgt = site["domain"] if www == "to_root" else "www." + site["domain"]
        res.update(status=301, headers={"location": f"{p.scheme}://{tgt}{path}", "content-type": "text/html"})
        return res
    if site["ssl"] and p.scheme == "https" and not (st["headers"].get("on") and st["headers"].get("hsts") == "off"):
        h["strict-transport-security"] = "max-age=31536000"
    for l in header_lines(st):
        m = re.match(r'add_header (\S+) "([^"]*)"', l)
        if m:
            h[m.group(1).lower()] = m.group(2)
    redirects = {"/old-pricing/": "/pricing-2023/", "/pricing-2023/": "/pricing/"}
    if path in redirects:
        res.update(status=301, headers={"location": redirects[path], "content-type": "text/html"})
        return res
    ext = os.path.splitext(path)[1].lower()
    known = ["/", "/about/", "/blog/", "/shop/", "/pricing/", "/docs/", "/contact/", "/privacy/", "/terms/", "/thank-you/",
             "/docs/getting-started/", "/docs/faq/", "/tag/news/", "/tag/tips/", "/private/admin-notes/"]
    known += [f"/blog/{x}/" for x in DEMO_POSTS] + [f"/shop/product-{i}/" for i in range(1, 9)]
    fpath = os.path.join(docroot(site), *[x for x in path.split("/") if x])
    if ext and os.path.isfile(fpath) and not os.path.islink(fpath):
        with open(fpath, "rb") as f:
            res["body"] = f.read(MAX_HTML)
        h["content-type"] = {".txt": "text/plain", ".xml": "application/xml", ".html": "text/html"}.get(ext, "application/octet-stream")
    elif path in ("/robots.txt", "/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml") or path.endswith(".txt"):
        res.update(status=404, body=b"<html><body>404 Not Found</body></html>")
    elif ext in (".jpg", ".png", ".css", ".js", ".ico"):
        if "missing" in path:
            res["status"] = 404
        size = {".jpg": rnd.randint(90, 520), ".png": rnd.randint(20, 380), ".css": 48, ".js": 132, ".ico": 4}[ext] * 1024
        h["content-type"] = {".jpg": "image/jpeg", ".png": "image/png", ".css": "text/css", ".js": "application/javascript",
                             ".ico": "image/x-icon"}[ext]
        h["content-length"] = str(size)
        if sx["adv"].get("expires", "30d") != "off":
            h["cache-control"] = "max-age=2592000"
        if ext in (".css", ".js") and sx["adv"].get("gzip"):
            h["content-encoding"] = "gzip"
        res["wire"] = size
        return res
    elif path == "/newsletter/":
        res.update(status=500, body=b"<html><body>500 Internal Server Error</body></html>")
    elif path in known:
        _, html = _demo_html(site, host, path, random.Random(path))
        res["body"] = html.encode()
        if path == "/blog/caching-wordpress/":
            res["ttfb"] = 1240.0
    else:
        res.update(status=404, body=b"<html><body>404 Not Found</body></html>")
    res["size"] = len(res["body"])
    res["wire"] = res["size"]
    if sx["adv"].get("gzip") and "gzip" in accept_enc and res["size"] > 1024:
        res["wire"] = len(zlib.compress(res["body"]))
        h["content-encoding"] = "gzip"
    if "br" in accept_enc and st["perf"].get("brotli"):
        h["content-encoding"] = "br"
    if method == "HEAD":
        res["body"] = b""
    res["total"] = res["dns"] + res["connect"] + res["tls"] + res["ttfb"] + res["wire"] / 20000
    return res


# =========================================================================== robots.txt
AI_BOTS = ["GPTBot", "ChatGPT-User", "CCBot", "Google-Extended", "ClaudeBot", "anthropic-ai", "PerplexityBot", "Bytespider",
           "Amazonbot", "Applebot-Extended", "meta-externalagent"]


def robots_templates(site):
    sm = base_url(site) + ("/wp-sitemap.xml" if is_wordpress(site) else "/sitemap.xml")
    return [
        {"key": "allow", "label": "Allow everything", "text": f"User-agent: *\nDisallow:\n\nSitemap: {sm}\n"},
        {"key": "wordpress", "label": "WordPress", "text": "User-agent: *\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\n"
                                                             "Disallow: /?s=\nDisallow: /search/\n\nSitemap: " + sm + "\n"},
        {"key": "shop", "label": "Online shop", "text": "User-agent: *\nDisallow: /cart/\nDisallow: /checkout/\nDisallow: /my-account/\n"
                                                         "Disallow: /*?add-to-cart=\nDisallow: /*?orderby=\nDisallow: /*?filter_\n\nSitemap: " + sm + "\n"},
        {"key": "noai", "label": "Allow search, block AI crawlers",
         "text": "".join(f"User-agent: {b}\n" for b in AI_BOTS) + "Disallow: /\n\nUser-agent: *\nDisallow:\n\nSitemap: " + sm + "\n"},
        {"key": "staging", "label": "Block everything (staging site)", "text": "User-agent: *\nDisallow: /\n"},
    ]


def validate_robots(text, site):
    errors, warnings = [], []
    check(len(text.encode("utf-8")) <= 500 * 1024, "robots.txt must be smaller than 500 KB (Google reads only the first 500 KB)")
    in_group, agents, all_block, has_sitemap = False, [], False, False
    cur = []
    for i, raw in enumerate(text.replace("\r", "").split("\n"), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if ":" not in line:
            errors.append(f"Line {i}: '{line[:40]}' is missing a ':'")
            continue
        k, v = [x.strip() for x in line.split(":", 1)]
        k = k.lower()
        if k == "user-agent":
            if not v:
                errors.append(f"Line {i}: User-agent needs a value (use * for all crawlers)")
            if not in_group:
                cur = []
            cur.append(v)
            agents.append(v)
            in_group = True
            continue
        if k in ("disallow", "allow"):
            if not agents:
                errors.append(f"Line {i}: {k.title()} before any User-agent line")
            if v and not v.startswith(("/", "*")):
                warnings.append(f"Line {i}: paths should start with / (got '{v[:40]}')")
            if k == "disallow" and v == "/" and "*" in cur:
                all_block = True
        elif k == "sitemap":
            has_sitemap = True
            if not re.match(r"^https?://\S+$", v):
                errors.append(f"Line {i}: Sitemap must be a full URL like {base_url(site)}/sitemap.xml")
            elif (urlsplit(v).hostname or "") not in site_names(site):
                warnings.append(f"Line {i}: the sitemap is on another host ({urlsplit(v).hostname})")
        elif k == "crawl-delay":
            if not re.match(r"^\d+(\.\d+)?$", v):
                errors.append(f"Line {i}: Crawl-delay must be a number of seconds")
            else:
                warnings.append(f"Line {i}: Google ignores Crawl-delay (Bing and Yandex use it)")
        elif k in ("host", "clean-param", "noindex", "request-rate", "visit-time"):
            warnings.append(f"Line {i}: '{k}' is not a standard directive and is ignored by Google")
        else:
            errors.append(f"Line {i}: unknown directive '{k[:30]}'")
        in_group = False
    if all_block:
        warnings.append("Disallow: / for all crawlers - search engines will not crawl this site")
    if not has_sitemap:
        warnings.append("No Sitemap: line - add one so crawlers find your sitemap")
    if not agents and text.strip():
        errors.append("No User-agent line - rules must start with 'User-agent: *'")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


# =========================================================================== sitemap
def sitemap_from_report(site, rep):
    own = set(site_names(site))
    urls, seen = [], set()
    for p in rep.get("pages", []):
        if not p.get("html") or p["status"] != 200 or p.get("noindex"):
            continue
        u = p["final"]
        if (urlsplit(u).hostname or "") not in own or u in seen:
            continue
        if p.get("canonical") and p["canonical"].rstrip("/") != u.rstrip("/"):
            continue
        seen.add(u)
        lm = ""
        if p.get("lastmod"):
            try:
                from email.utils import parsedate_to_datetime
                lm = parsedate_to_datetime(p["lastmod"]).strftime("%Y-%m-%d")
            except (TypeError, ValueError):
                lm = ""
        urls.append((u, lm, p.get("depth", 0)))
    urls.sort(key=lambda x: (x[2], x[0]))
    today = time.strftime("%Y-%m-%d")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             "<!-- generated by Eclatrecon Panel SEO studio -->",
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u, lm, depth in urls[:50000]:
        pr = max(0.3, 1.0 - 0.2 * depth)
        lines.append(f"  <url><loc>{xml_escape(u)}</loc><lastmod>{lm or today}</lastmod><priority>{pr:.1f}</priority></url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n", len(urls)


def ensure_robots_sitemap_line(site, sm_url):
    cur = read_site_file(site, "robots.txt")
    if cur is None:
        write_site_file(site, "robots.txt", f"User-agent: *\nDisallow:\n\nSitemap: {sm_url}\n")
        return True
    if sm_url.lower() in cur.lower():
        return False
    lines = [l for l in cur.rstrip("\n").split("\n") if not (l.lower().startswith("sitemap:") and "eclat" not in l.lower()
                                                            and urlsplit(l.split(":", 1)[1].strip()).path in ("/sitemap.xml", "/wp-sitemap.xml"))]
    write_site_file(site, "robots.txt", "\n".join(lines).rstrip("\n") + f"\n\nSitemap: {sm_url}\n")
    return True


def make_sitemap(site, st, log=print):
    mode = st["sitemap"].get("mode", "crawl")
    if mode == "wordpress":
        url = base_url(site) + "/wp-sitemap.xml"
        r = fetch(url, own=set(site_names(site)), stay_own=True, max_body=256 * 1024)
        ok_wp = r["status"] == 200 and b"sitemap" in r["body"]
        if DEMO:
            ok_wp = True
        check(ok_wp, f"WordPress did not serve {url} (status {r['status'] or r['error']}). WordPress 5.5+ has it built in; "
                     "an SEO plugin may replace it with /sitemap_index.xml.")
        ensure_robots_sitemap_line(site, url)
        log(f"WordPress sitemap {url} is live; robots.txt points to it")
        n = len(re.findall(rb"<loc>", r["body"])) if not DEMO else 6
        return url, n
    rep = latest_report(site["id"])
    if not rep or not rep["data"].get("pages"):
        log("No audit yet: crawling the site first")
        rid = execute("INSERT INTO seo_reports(site_id,owner_id,created,status,progress,phase) VALUES(?,?,?,?,?,?)",
                      (site["id"], site.get("owner_id") or 0, int(time.time()), "running", 0, "Sitemap crawl"))
        with _rlock:
            _running.add(site["id"])
        data = run_audit(rid, site, 200, log)
    else:
        data = rep["data"]
    xml, n = sitemap_from_report(site, data)
    check(n, "The crawl found no indexable pages for the sitemap")
    write_site_file(site, "sitemap.xml", xml)
    url = base_url(site) + "/sitemap.xml"
    ensure_robots_sitemap_line(site, url)
    log(f"Wrote sitemap.xml with {n} URLs; robots.txt points to it")
    return url, n


# =========================================================================== verification + indexnow
def verification_files(site):
    out = []
    root = docroot(site)
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for f in names:
        engine = "google" if GOOGLE_FILE_RE.match(f) else "yandex" if YANDEX_FILE_RE.match(f) else "bing" if f == "BingSiteAuth.xml" else ""
        if engine and not os.path.islink(os.path.join(root, f)):
            out.append({"engine": engine, "name": f, "url": f"{base_url(site)}/{f}"})
    return out


def indexnow_submit(site, st, urls):
    key = st["indexnow"].get("key")
    check(key, "Create the IndexNow key first")
    host = site["domain"]
    clean = []
    for u in urls:
        nu = norm_url(str(u))
        if nu and urlsplit(nu).hostname == host and nu not in clean:
            clean.append(nu)
    check(clean, f"No URLs on {host} to submit")
    clean = clean[:10000]
    payload = {"host": host, "key": key, "keyLocation": f"{base_url(site)}/{key}.txt", "urlList": clean}
    if DEMO:
        status = 202
    else:
        req = urllib.request.Request(INDEXNOW_API, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        except (urllib.error.URLError, OSError) as e:
            raise PanelError(f"Could not reach IndexNow: {e}")
    msgs = {200: "URLs submitted", 202: "Accepted - the key will be verified", 400: "Bad request", 403: "Key not valid (key file not reachable?)",
            422: "URLs do not belong to the host or the key does not match", 429: "Too many requests - try later"}
    st["indexnow"].update(last=int(time.time()), last_count=len(clean), last_status=f"{status} {msgs.get(status, '')}".strip())
    save_settings(site["id"], st)
    check(status in (200, 202), f"IndexNow answered {status}: {msgs.get(status, 'error')}")
    return status, len(clean)


def changed_urls(sid):
    rows = query("SELECT id, data FROM seo_reports WHERE site_id=? AND status='done' ORDER BY id DESC LIMIT 2", (sid,))
    if not rows:
        return []
    try:
        new = json.loads(rows[0]["data"] or "{}").get("pages", [])
        old = json.loads(rows[1]["data"] or "{}").get("pages", []) if len(rows) > 1 else []
    except ValueError:
        return []
    prev = {p["final"]: p.get("hash") for p in old if p.get("html")}
    return [p["final"] for p in new if p.get("html") and p["status"] == 200 and not p.get("noindex")
            and prev.get(p["final"]) != p.get("hash")]


# =========================================================================== error pages
ERROR_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{title}</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
background:#f6f6f4;color:#1c1c1c}}main{{text-align:center;padding:24px;max-width:520px}}b{{font-size:72px;display:block;letter-spacing:-2px}}
p{{color:#666;line-height:1.6}}a{{color:#c00;text-decoration:none;font-weight:600}}</style></head>
<body><main><b>{code}</b><h1>{heading}</h1><p>{text}</p><p><a href="/">Go to the homepage</a></p></main></body></html>
"""


def default_error_page(code, site):
    if code == "404":
        return ERROR_TEMPLATE.format(title="Page not found", code=404, heading="Page not found",
                                     text=f"The page you are looking for does not exist on {site['domain']} any more, or the address is mistyped.")
    return ERROR_TEMPLATE.format(title="Temporarily unavailable", code=500, heading="Something went wrong",
                                 text="We are having a short technical problem. Please try again in a minute.")


# =========================================================================== images -> webp
IMG_SCAN_MAX = 20000


def scan_images(site, limit=IMG_SCAN_MAX):
    root = docroot(site)
    todo, done, total, todo_bytes = [], 0, 0, 0
    for dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in dns if not d.startswith(".") and d not in ("node_modules", "vendor", "cache", ERR_DIR)]
        for f in fns:
            if not re.search(r"\.(jpe?g|png)$", f, re.I):
                continue
            p = os.path.join(dp, f)
            if os.path.islink(p):
                continue
            try:
                sz = os.path.getsize(p)
                mt = os.path.getmtime(p)
            except OSError:
                continue
            if sz < 8 * 1024 or sz > 40 * 1024 * 1024:
                continue
            total += 1
            w = p + ".webp"
            if os.path.exists(w) and os.path.getmtime(w) >= mt:
                done += 1
                continue
            if len(todo) < limit:
                todo.append((p, sz))
                todo_bytes += sz
    return {"todo": todo, "done": done, "total": total, "bytes": todo_bytes}


def _cwebp_argv(src, dst, q):
    return ["cwebp", "-quiet", "-mt", "-q", str(int(q)), "-metadata", "none", src, "-o", dst]


def estimate_webp(site, scan, quality):
    """Real sample conversion (up to 6 files, as the owner, into a temp folder) or a typical-ratio estimate."""
    todo = scan["todo"]
    ratio_jpg, ratio_png, sampled, method = 0.70, 0.55, 0, "typical ratio"
    owner = sites.site_owner(site)
    if not DEMO and core.which("cwebp") and todo:
        tmp = tempfile.mkdtemp(prefix="eclat-webp-")
        try:
            if owner:
                core.run(["chown", f"{owner['username']}:{owner['username']}", tmp])
            ratios = {"jpg": [], "png": []}
            for src, sz in random.Random(1).sample(todo, min(6, len(todo))):
                dst = os.path.join(tmp, f"s{sampled}.webp")
                argv = _cwebp_argv(src, dst, quality)
                if owner:
                    argv = ["runuser", "-u", owner["username"], "--"] + argv
                code, _ = core.run(argv, timeout=60)
                if code == 0 and os.path.exists(dst):
                    ratios["png" if src.lower().endswith(".png") else "jpg"].append(os.path.getsize(dst) / max(1, sz))
                    sampled += 1
            if ratios["jpg"]:
                ratio_jpg = sum(ratios["jpg"]) / len(ratios["jpg"])
            if ratios["png"]:
                ratio_png = sum(ratios["png"]) / len(ratios["png"])
            if sampled:
                method = f"converted a sample of {sampled} image(s)"
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
    after = sum(sz * (ratio_png if p.lower().endswith(".png") else ratio_jpg) for p, sz in todo)
    return {"files": len(todo), "bytes": scan["bytes"], "after": int(after), "saved": int(scan["bytes"] - after),
            "already": scan["done"], "total": scan["total"], "method": method, "cwebp": cwebp_available(),
            "sample": [{"path": "/" + os.path.relpath(p, docroot(site)).replace("\\", "/"), "size": sz} for p, sz in todo[:8]]}


def convert_images(site, quality, log):
    scan = scan_images(site)
    owner = sites.site_owner(site)
    log(f"{len(scan['todo'])} image(s) to convert, {scan['done']} already have a .webp copy (originals are kept)")
    before = after = n = failed = 0
    for src, sz in scan["todo"]:
        dst = src + ".webp"
        if DEMO:
            time.sleep(0.01)
            n += 1
            before += sz
            after += int(sz * 0.68)
            continue
        if os.path.islink(dst):
            continue
        argv = _cwebp_argv(src, dst, quality)
        if owner:
            argv = ["runuser", "-u", owner["username"], "--"] + argv
        code, out = core.run(argv, timeout=120)
        if code != 0 or not os.path.exists(dst):
            failed += 1
            log(f"  failed: {os.path.relpath(src, docroot(site))}: {out[-200:]}")
            continue
        if not owner:
            core.run(["chown", "-h", "www-data:www-data", dst])
        wsz = os.path.getsize(dst)
        if wsz >= sz:   # no gain: drop it so the original keeps being served
            os.remove(dst) if not owner else core.run(["runuser", "-u", owner["username"], "--", "rm", "-f", dst])
            continue
        n += 1
        before += sz
        after += wsz
        if n % 50 == 0:
            log(f"  {n} converted ...")
    log(f"Converted {n} image(s): {before // 1024} KB -> {after // 1024} KB (saved {(before - after) // 1024} KB), {failed} failed")


# =========================================================================== preview + content helper
def fetch_for_tool(site, url):
    """Fetch a page for the preview / content tools. Customers: only their own site's names."""
    url = str(url or "").strip()
    if not url:
        url = base_url(site) + "/"
    if url.startswith("/"):
        url = base_url(site) + url
    if not re.match(r"^https?://", url):
        url = "https://" + url
    nu = norm_url(url)
    check(nu, "Enter a valid http(s) URL")
    own = set(site_names(site))
    host = urlsplit(nu).hostname or ""
    check(core.is_admin() or host in own, f"You can only check pages of {site['domain']}")
    r = fetch(nu, own=own, max_body=MAX_HTML)
    check(r["status"], f"Could not load {nu}: {r['error'] or 'no answer'}")
    check(r["status"] < 400, f"{r['final']} answered HTTP {r['status']}")
    check("html" in r["headers"].get("content-type", "html"), "This URL is not an HTML page")
    return r


def image_data_uri(url, own):
    if not url:
        return ""
    if DEMO:
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630"><defs><linearGradient id="g" x1="0" x2="1" y1="0" y2="1">'
               '<stop offset="0" stop-color="#1b1b22"/><stop offset="1" stop-color="#7a0b0b"/></linearGradient></defs>'
               '<rect width="1200" height="630" fill="url(#g)"/><text x="80" y="340" font-family="Arial" font-size="64" fill="#fff">'
               + xml_escape(urlsplit(url).hostname or "") + "</text></svg>")
        return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    r = fetch(url, own=own, max_body=3 * 1024 * 1024, accept_enc="identity")
    ct = r["headers"].get("content-type", "").split(";")[0].strip().lower()
    if r["status"] != 200 or ct not in ("image/jpeg", "image/png", "image/webp", "image/gif", "image/avif") or len(r["body"]) > 3 * 1024 * 1024:
        return ""
    return f"data:{ct};base64," + base64.b64encode(r["body"]).decode()


def preview_data(site, url):
    r = fetch_for_tool(site, url)
    a = analyze_page(r, r["final"])
    own = set(site_names(site))
    img = a["og"].get("image") or a["twitter"].get("image") or ""
    img = norm_url(urljoin(r["final"], img)) if img else ""
    tags = []
    for k, v in (("title", a["title"]), ("meta description", a["desc"]), ("canonical", a["canonical"]), ("robots", a["robots"])):
        tags.append({"k": k, "v": v})
    tags += [{"k": "og:" + k, "v": v} for k, v in a["og"].items()] + [{"k": "twitter:" + k, "v": v} for k, v in a["twitter"].items()]
    warn = []
    if not a["title"]:
        warn.append("No <title>: Google will invent one from the page.")
    elif a["title_len"] > 60:
        warn.append(f"Title is {a['title_len']} characters; Google shows about 60.")
    if not a["desc"]:
        warn.append("No meta description: Google picks a snippet from the page text.")
    elif a["desc_len"] > 160:
        warn.append(f"Description is {a['desc_len']} characters; about 160 are shown.")
    if not img:
        warn.append("No og:image: social networks show a plain link without a picture.")
    if not a["og"].get("title"):
        warn.append("No og:title: social cards fall back to the page title.")
    if a["noindex"]:
        warn.append("This page is set to noindex: it will not appear in Google.")
    return {"url": r["final"], "status": r["status"], "title": a["title"], "desc": a["desc"], "canonical": a["canonical"],
            "og": a["og"], "twitter": a["twitter"], "image": img, "image_data": image_data_uri(img, own) if img else "",
            "site_name": a["og"].get("site_name") or (urlsplit(r["final"]).hostname or ""), "tags": tags, "warnings": warn,
            "noindex": a["noindex"], "jsonld": a["jsonld"]}


STOP = set("""a about above after again against all am an and any are aren't as at be because been before being below between both but by
can can't cannot could couldn't did didn't do does doesn't doing don't down during each few for from further had hadn't has hasn't have
haven't having he he'd he'll he's her here here's hers herself him himself his how how's i i'd i'll i'm i've if in into is isn't it it's
its itself let's me more most mustn't my myself no nor not of off on once only or other ought our ours ourselves out over own same shan't
she she'd she'll she's should shouldn't so some such than that that's the their theirs them themselves then there there's these they
they'd they'll they're they've this those through to too under until up very was wasn't we we'd we'll we're we've were weren't what
what's when when's where where's which while who who's whom why why's with won't would wouldn't you you'd you'll you're you've your yours
yourself yourselves also just can will may one get use using used like new make many much via per""".split())


def syllables(w):
    w = w.lower().strip("'")
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def readability(text):
    sentences = max(1, len([s for s in re.split(r"[.!?]+(?:\s|$)", text) if len(words_of(s)) > 0]))
    ws = words_of(text)
    n = max(1, len(ws))
    syl = sum(syllables(w) for w in ws)
    score = 206.835 - 1.015 * (n / sentences) - 84.6 * (syl / n)
    score = max(0.0, min(100.0, score))
    grade = 0.39 * (n / sentences) + 11.8 * (syl / n) - 15.59
    label = ("Very easy" if score >= 90 else "Easy" if score >= 80 else "Fairly easy" if score >= 70 else "Plain English" if score >= 60
             else "Fairly difficult" if score >= 50 else "Difficult" if score >= 30 else "Very difficult")
    return {"flesch": round(score, 1), "grade": round(max(0.0, grade), 1), "label": label, "sentences": sentences, "words": len(ws),
            "syllables": syl, "avg_sentence": round(n / sentences, 1), "reading_min": max(1, round(n / 230))}


def content_data(site, url, keyword=""):
    r = fetch_for_tool(site, url)
    a = analyze_page(r, r["final"])
    text = a["_text"]
    ws = [w.lower() for w in words_of(text)]
    content = [w for w in ws if w not in STOP and len(w) > 2]
    total = max(1, len(ws))
    one = Counter(content).most_common(20)
    bi = Counter(f"{x} {y}" for x, y in zip(ws, ws[1:]) if x not in STOP and y not in STOP and len(x) > 2 and len(y) > 2).most_common(12)
    tri = Counter(" ".join(t) for t in zip(ws, ws[1:], ws[2:]) if t[0] not in STOP and t[2] not in STOP).most_common(8)
    kw = None
    keyword = re.sub(r"\s+", " ", str(keyword or "").strip().lower())[:80]
    if keyword:
        k = words_of(keyword)
        kl = [w.lower() for w in k]
        n = sum(1 for i in range(len(ws) - len(kl) + 1) if ws[i:i + len(kl)] == kl) if kl else 0
        first = " ".join(ws[:100])
        kw = {"keyword": keyword, "count": n, "density": round(100 * n * max(1, len(kl)) / total, 2),
              "in_title": keyword in a["title"].lower(), "in_desc": keyword in a["desc"].lower(),
              "in_h1": any(keyword in h.lower() for h in a["h1"]), "in_url": "-".join(kl) in r["final"].lower() or keyword.replace(" ", "") in r["final"].lower(),
              "in_first100": keyword in first, "in_headings": sum(1 for h in a["outline"] if keyword in h["text"].lower())}
    outline_issues = []
    prev = 0
    for h in a["outline"]:
        if prev and h["level"] > prev + 1:
            outline_issues.append(f"H{h['level']} '{h['text'][:40]}' skips a level after H{prev}")
        prev = h["level"]
    if a["h1_count"] != 1:
        outline_issues.insert(0, f"{a['h1_count']} H1 headings (use exactly one)")
    return {"url": r["final"], "title": a["title"], "words": len(ws), "readability": readability(text),
            "top": [{"k": k, "n": v, "pct": round(100 * v / total, 2)} for k, v in one],
            "bigrams": [{"k": k, "n": v, "pct": round(100 * v * 2 / total, 2)} for k, v in bi if v > 1],
            "trigrams": [{"k": k, "n": v} for k, v in tri if v > 1], "keyword": kw,
            "outline": a["outline"], "outline_issues": outline_issues[:10]}


# =========================================================================== response time monitor
def measure(site):
    own = set(site_names(site))
    url = base_url(site) + "/"
    r = fetch_once(url, own=own, max_body=MAX_HTML)
    up = 1 if r["status"] and r["status"] < 500 else 0
    total = r["total"] if r["total"] else r["dns"] + r["connect"] + r["tls"] + r["ttfb"]
    execute("INSERT INTO seo_timings(site_id,t,dns,connect,tls,ttfb,total,status,up,error) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (site["id"], int(time.time()), round(r["dns"], 1), round(r["connect"], 1), round(r["tls"], 1), round(r["ttfb"], 1),
             round(total, 1), r["status"], up, (r["error"] or "")[:200]))
    execute("DELETE FROM seo_timings WHERE site_id=? AND t<?", (site["id"], int(time.time()) - 60 * 86400))
    return {"dns": round(r["dns"]), "connect": round(r["connect"]), "tls": round(r["tls"]), "ttfb": round(r["ttfb"]),
            "total": round(total), "status": r["status"], "up": up, "error": r["error"], "note": r.get("note", "")}


def seed_demo_timings(sid):
    if query("SELECT id FROM seo_timings WHERE site_id=? LIMIT 1", (sid,), one=True):
        return
    rnd = random.Random(sid)
    now = int(time.time()) // 3600 * 3600
    rows = []
    for i in range(24 * 7, 0, -1):
        t = now - i * 3600
        hour = time.localtime(t).tm_hour
        load = 1.0 + (0.6 if 9 <= hour <= 18 else 0) + (2.2 if rnd.random() < 0.03 else 0)
        dns, con, tls = rnd.uniform(2, 30), rnd.uniform(1, 15), rnd.uniform(12, 45)
        ttfb = rnd.uniform(90, 220) * load
        down = rnd.random() < 0.006
        rows.append((sid, t, round(dns, 1), round(con, 1), round(tls, 1), round(ttfb, 1), round(dns + con + tls + ttfb + rnd.uniform(20, 90), 1),
                     0 if down else 200, 0 if down else 1, "timed out" if down else ""))
    with core.db() as c:
        c.executemany("INSERT INTO seo_timings(site_id,t,dns,connect,tls,ttfb,total,status,up,error) VALUES(?,?,?,?,?,?,?,?,?,?)", rows)


def timing_stats(sid, hours):
    since = int(time.time()) - hours * 3600
    rows = query("SELECT t,dns,connect,tls,ttfb,total,status,up,error FROM seo_timings WHERE site_id=? AND t>=? ORDER BY t", (sid, since))
    ok_rows = [r for r in rows if r["up"]]

    def avg(k):
        return round(sum(r[k] for r in ok_rows) / len(ok_rows)) if ok_rows else 0

    def p95(k):
        v = sorted(r[k] for r in ok_rows)
        return round(v[min(len(v) - 1, int(len(v) * 0.95))]) if v else 0
    return {"rows": rows, "count": len(rows), "uptime": round(100 * len(ok_rows) / len(rows), 2) if rows else None,
            "avg": {k: avg(k) for k in ("dns", "connect", "tls", "ttfb", "total")}, "p95_ttfb": p95("ttfb"),
            "down": [r for r in rows if not r["up"]][-10:], "last": rows[-1] if rows else None}


# =========================================================================== scheduler (hourly timings, daily sitemaps)
_sched = {"started": False}
_slock = threading.Lock()


def _claim(key, every):
    """Atomic 'last run' claim in the settings table, so only one process runs a periodic job."""
    now = int(time.time())
    with core.db() as c:
        cur = c.execute("UPDATE settings SET value=? WHERE key=? AND CAST(value AS INTEGER) <= ?", (str(now), key, now - every))
        if cur.rowcount:
            return True
        if not c.execute("SELECT 1 FROM settings WHERE key=?", (key,)).fetchone():
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (key, str(now)))
            return True
    return False


def scheduler_tick():
    if _claim("seo_sched_hourly", 3600 - 60):
        for s in query("SELECT * FROM sites WHERE enabled=1"):
            if not load_settings(s["id"]).get("monitor", True):
                continue
            try:
                measure(s)
            except Exception as e:  # noqa: BLE001
                core.log.warning("seo measure %s: %s", s["domain"], e)
    for s in query("SELECT * FROM sites WHERE enabled=1"):
        st = load_settings(s["id"])
        sm = st["sitemap"]
        if not sm.get("daily") or time.time() - (sm.get("last") or 0) < 86400 - 300:
            continue
        if not _claim(f"seo_sitemap_{s['id']}", 86400 - 300):
            continue
        try:
            def regen(log, s=s, st=st):
                if st["sitemap"].get("mode") != "wordpress":
                    rid = execute("INSERT INTO seo_reports(site_id,owner_id,created,status,progress,phase) VALUES(?,?,?,?,?,?)",
                                  (s["id"], s.get("owner_id") or 0, int(time.time()), "running", 0, "Daily sitemap crawl"))
                    with _rlock:
                        if s["id"] in _running:
                            execute("DELETE FROM seo_reports WHERE id=?", (rid,))
                            return
                        _running.add(s["id"])
                    run_audit(rid, s, 200, log)
                url, n = make_sitemap(s, st, log)
                st2 = load_settings(s["id"])
                st2["sitemap"].update(last=int(time.time()), urls=n)
                save_settings(s["id"], st2)
            core.start_task(f"Daily sitemap {s['domain']}", [regen])
        except Exception as e:  # noqa: BLE001
            core.log.warning("seo sitemap %s: %s", s["domain"], e)


def _loop():
    time.sleep(45)
    while True:
        try:
            scheduler_tick()
        except Exception:  # noqa: BLE001
            core.log.exception("seo scheduler error")
        time.sleep(300)


def start():
    with _slock:
        if _sched["started"] or os.environ.get("ECLAT_NO_SEO_SCHED") == "1":
            return
        _sched["started"] = True
    threading.Thread(target=_loop, name="eclat-seo", daemon=True).start()


# =========================================================================== routes
def _report_row(sid, rid):
    row = query("SELECT * FROM seo_reports WHERE id=? AND site_id=?", (rid, sid), one=True)
    check(row, "Report not found")
    return row


def _history(sid):
    return query("SELECT id, created, finished, status, score, pages, counts FROM seo_reports WHERE site_id=? ORDER BY id DESC LIMIT ?",
                 (sid, KEEP_REPORTS))


@bp.get("/sites")
def list_sites():
    where, args = core.scope("s.owner_id")
    rows = query(f"SELECT s.id, s.domain, s.aliases, s.type, s.ssl, s.force_https, s.enabled, s.owner_id, COALESCE(u.username,'') AS owner "
                 f"FROM sites s LEFT JOIN users u ON u.id=s.owner_id WHERE {where} ORDER BY s.domain", args)
    for r in rows:
        last = query("SELECT id, score, created, status FROM seo_reports WHERE site_id=? AND status='done' ORDER BY id DESC LIMIT 1",
                     (r["id"],), one=True)
        r["score"] = last["score"] if last else None
        r["audited"] = last["created"] if last else 0
        t = query("SELECT ttfb, up, t FROM seo_timings WHERE site_id=? ORDER BY t DESC LIMIT 1", (r["id"],), one=True)
        r["ttfb"] = round(t["ttfb"]) if t and t["up"] else None
    return ok(rows)


@bp.get("/<int:sid>")
def overview(sid):
    site, st = ctx(sid)
    if DEMO:
        seed_demo_timings(sid)
    sx = siteext.load_cfg(sid)
    hist = _history(sid)
    for h in hist:
        h["counts"] = json.loads(h["counts"] or "{}")
    running = query("SELECT id, progress, phase, task_id FROM seo_reports WHERE site_id=? AND status='running' ORDER BY id DESC LIMIT 1",
                    (sid,), one=True)
    if running and site["id"] not in _running:     # panel restarted while crawling
        execute("UPDATE seo_reports SET status='failed', phase='Interrupted (panel restarted)' WHERE id=?", (running["id"],))
        running = None
    robots = read_site_file(site, "robots.txt")
    sitemap_exists = os.path.isfile(os.path.join(docroot(site), "sitemap.xml"))
    names = site_names(site)
    www_alt = site["domain"][4:] if site["domain"].startswith("www.") else "www." + site["domain"]
    ik = st["indexnow"].get("key")
    return ok({
        "site": {k: site[k] for k in ("id", "domain", "aliases", "type", "ssl", "force_https", "enabled", "owner_id")},
        "base": base_url(site), "settings": st, "history": hist, "running": running, "wordpress": is_wordpress(site),
        "robots": robots, "robots_templates": robots_templates(site), "sitemap_exists": sitemap_exists,
        "sitemap_url": base_url(site) + ("/wp-sitemap.xml" if st["sitemap"].get("mode") == "wordpress" else "/sitemap.xml"),
        "canonical": {"https": bool(site["force_https"]), "www": sx["redirects"].get("www", ""), "www_alias": www_alt in names,
                      "www_name": www_alt, "apex_is_www": site["domain"].startswith("www.")},
        "verification": verification_files(site), "indexnow_url": f"{base_url(site)}/{ik}.txt" if ik else "",
        "changed": len(changed_urls(sid)),
        "perf": {"gzip": bool(sx["adv"].get("gzip")), "expires": sx["adv"].get("expires", "30d"), "brotli": bool(st["perf"].get("brotli")),
                 "brotli_available": brotli_available(), "expires_options": list(EXPIRES)},
        "siteext_headers": bool(sx["adv"].get("sec_headers")), "hotlink": bool(sx["protect"]["hotlink"].get("on")),
        "errors_cfg": sx["adv"].get("errors", {}), "cwebp": cwebp_available(), "demo": DEMO,
    })


# ----- audit
@bp.post("/<int:sid>/audit")
def audit(sid):
    site, _ = ctx(sid)
    check(site["enabled"], "Start the website first")
    d = core.json_body(request)
    try:
        mp = int(d.get("max_pages") or 200)
    except (TypeError, ValueError):
        mp = 200
    mp = max(5, min(mp, 500 if core.is_admin() else 200))
    rid, tid = start_audit(site, mp)
    oplog("seo_audit", f"{site['domain']} (max {mp} pages)")
    return ok({"report": rid, "task": tid}, "Audit started")


@bp.get("/<int:sid>/audit/<int:rid>")
def get_report(sid, rid):
    sites.get_site(sid)
    row = _report_row(sid, rid)
    if row["status"] != "done":
        row.pop("data", None)
        return ok(row)
    row["data"] = json.loads(row["data"] or "{}")
    row["counts"] = json.loads(row["counts"] or "{}")
    if request.args.get("lite"):
        row["data"].pop("pages", None)
    return ok(row)


@bp.post("/<int:sid>/audit/<int:rid>/delete")
def delete_report(sid, rid):
    sites.get_site(sid)
    row = _report_row(sid, rid)
    check(row["status"] != "running" or sid not in _running, "This audit is still running")
    execute("DELETE FROM seo_reports WHERE id=?", (rid,))
    return ok(msg="Report deleted")


@bp.get("/<int:sid>/audit/<int:rid>/csv")
def export_csv(sid, rid):
    site = sites.get_site(sid)
    row = _report_row(sid, rid)
    check(row["status"] == "done", "The audit has not finished")
    data = json.loads(row["data"] or "{}")
    buf = io.StringIO()
    w = csv.writer(buf)
    kind = request.args.get("type", "pages")

    def cell(v):   # neutralise spreadsheet formulas
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@") else v
    if kind == "issues":
        w.writerow(["severity", "issue", "pages", "url", "detail", "how to fix"])
        for i in data.get("issues", []):
            for u in (i["urls"] or ["(site)"]):
                w.writerow([cell(x) for x in (i["severity"], i["title"], i["count"], u,
                                               i["details"].get(u, i.get("detail", "")), i["fix"])])
    else:
        w.writerow(["url", "status", "final url", "title", "title length", "description length", "h1 count", "canonical",
                    "noindex", "words", "ttfb ms", "html bytes", "page weight", "images", "images without alt", "internal links",
                    "external links", "structured data", "depth"])
        for p in data.get("pages", []):
            w.writerow([cell(x) for x in (p["url"], p["status"], p["final"], p.get("title", ""), p.get("title_len", ""),
                                           p.get("desc_len", ""), p.get("h1_count", ""), p.get("canonical", ""), p.get("noindex", ""),
                                           p.get("words", ""), p["ttfb"], p["wire"], p.get("weight", ""), p.get("imgs", ""),
                                           p.get("imgs_no_alt", ""), p.get("links_int", ""), p.get("links_ext", ""),
                                           " ".join(p.get("jsonld", []) or []), p.get("depth", ""))])
    fname = f"seo-{site['domain']}-{time.strftime('%Y%m%d', time.localtime(row['created']))}-{kind}.csv"
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"', "X-Content-Type-Options": "nosniff"})


# ----- robots.txt
@bp.post("/<int:sid>/robots/validate")
def robots_validate(sid):
    site, _ = ctx(sid)
    return ok(validate_robots(str(core.json_body(request).get("content") or ""), site))


@bp.post("/<int:sid>/robots")
def robots_save(sid):
    site, st = ctx(sid)
    text = str(core.json_body(request).get("content") or "").replace("\r", "")
    if not text.strip():
        delete_site_file(site, "robots.txt")
        msg = "robots.txt removed"
    else:
        v = validate_robots(text, site)
        check(v["ok"], "robots.txt has errors:\n" + "\n".join(v["errors"][:8]))
        write_site_file(site, "robots.txt", text.rstrip("\n") + "\n")
        msg = "robots.txt saved"
    if site["type"] == "proxy":
        regenerate(site, st)
    oplog("seo_robots", site["domain"])
    return ok(msg=msg)


# ----- sitemap
@bp.post("/<int:sid>/sitemap")
def sitemap_save(sid):
    site, st = ctx(sid)
    d = core.json_body(request)
    mode = d.get("mode", st["sitemap"].get("mode", "crawl"))
    check(mode in ("crawl", "wordpress"), "Unknown sitemap mode")
    check(mode != "wordpress" or is_wordpress(site), "This site does not look like WordPress")
    st["sitemap"].update(mode=mode, daily=as_bool(d.get("daily", st["sitemap"].get("daily"))))
    save_settings(sid, st)
    if not as_bool(d.get("generate", True)):
        return ok(msg="Sitemap settings saved")
    with _rlock:
        check(sid not in _running, "An audit of this site is running - try again when it has finished")

    def step(log):
        url, n = make_sitemap(site, st, log)
        st2 = load_settings(sid)
        st2["sitemap"].update(last=int(time.time()), urls=n)
        save_settings(sid, st2)
        if site["type"] == "proxy":
            regenerate(site, st2, save=False)
    tid = core.start_task(f"Sitemap {site['domain']}", [step])
    oplog("seo_sitemap", f"{site['domain']} ({mode})")
    return ok({"task": tid}, "Generating the sitemap")


@bp.post("/<int:sid>/sitemap/delete")
def sitemap_delete(sid):
    site, st = ctx(sid)
    delete_site_file(site, "sitemap.xml")
    st["sitemap"].update(daily=False, urls=0)
    save_settings(sid, st)
    if site["type"] == "proxy":
        regenerate(site, st)
    return ok(msg="sitemap.xml removed")


# ----- canonical host
@bp.post("/<int:sid>/canonical")
def canonical(sid):
    site, st = ctx(sid)
    d = core.json_body(request)
    https = as_bool(d.get("https"))
    www = d.get("www", "")
    check(www in ("", "to_www", "to_root"), "Invalid www option")
    check(not https or site["ssl"], "Enable SSL for this site first (Websites > Manage > SSL)")
    if www:
        check(not site["domain"].startswith("www."), "The site's main domain already starts with www. - change it on the bare domain's site")
        check(f"www.{site['domain']}" in site_names(site), f"Add www.{site['domain']} as an alias of this site first (Websites > Manage > Domains)")
    sx = siteext.load_cfg(sid)
    sx["redirects"]["www"] = www
    new = dict(site, force_https=1 if https else 0)
    regenerate(new, st, sx_cfg=sx)
    execute("UPDATE sites SET force_https=? WHERE id=?", (new["force_https"], sid))
    oplog("seo_canonical", f"{site['domain']} https={int(https)} www={www or 'both'}")
    return ok(msg="Canonical host saved and Nginx reloaded")


# ----- verification
VERIFY_YANDEX = """<html>
    <head>
        <meta http-equiv="Content-Type" content="text/html; charset=UTF-8">
    </head>
    <body>Verification: {code}</body>
</html>
"""


@bp.post("/<int:sid>/verify")
def verify_add(sid):
    site, st = ctx(sid)
    d = core.json_body(request)
    engine = d.get("engine")
    name = str(d.get("name") or "").strip()
    content = str(d.get("content") or "")
    code = str(d.get("code") or "").strip()
    check(len(content) <= 4096, "Verification file is too large")
    if engine == "google":
        if code and not name:   # meta tag token -> injected <meta> (nginx sub_filter)
            m = re.search(r'content="([^"]+)"', code)
            code = m.group(1) if m else code
            check(GMETA_RE.match(code), "Paste the content value of the google-site-verification meta tag")
            check(site["type"] != "proxy", "For reverse-proxy apps add the meta tag in your app, use the HTML file or a DNS TXT record")
            st["gmeta"] = code
            regenerate(site, st)
            oplog("seo_verify", f"{site['domain']} google meta")
            return ok(msg="Google verification meta tag is now added to every HTML page")
        check(GOOGLE_FILE_RE.match(name), "Google file names look like google1234567890abcdef.html")
        expected = f"google-site-verification: {name}"
        check(not content.strip() or content.strip() == expected, "This does not look like the file Google gave you")
        write_site_file(site, name, expected)
    elif engine == "bing":
        if content.strip():
            m = re.search(r"<user>\s*([0-9A-Fa-f]{32})\s*</user>", content)
            check(m, "This is not a BingSiteAuth.xml file")
            code = m.group(1)
        m = re.search(r'content="([^"]+)"', code)
        code = m.group(1) if m else code
        check(BING_CODE_RE.match(code), "Paste the msvalidate.01 value (32 characters) or upload BingSiteAuth.xml")
        name = "BingSiteAuth.xml"
        write_site_file(site, name, f'<?xml version="1.0"?>\n<users>\n\t<user>{code.upper()}</user>\n</users>\n')
    elif engine == "yandex":
        if name:
            check(YANDEX_FILE_RE.match(name), "Yandex file names look like yandex_0123456789abcdef.html")
            code = name[7:-5]
        m = re.search(r'content="([^"]+)"', code)
        code = m.group(1) if m else code
        check(YANDEX_CODE_RE.match(code), "Paste the yandex-verification value (16 characters) or the file name")
        name = f"yandex_{code}.html"
        write_site_file(site, name, VERIFY_YANDEX.format(code=code))
    else:
        raise PanelError("Choose Google, Bing or Yandex")
    if site["type"] == "proxy":
        regenerate(site, st)
    oplog("seo_verify", f"{site['domain']} {name}")
    return ok({"url": f"{base_url(site)}/{name}"}, f"{name} is now published - click Verify in the search engine's console")


@bp.post("/<int:sid>/verify/delete")
def verify_delete(sid):
    site, st = ctx(sid)
    name = str(core.json_body(request).get("name") or "")
    if name == "google-meta":
        st["gmeta"] = ""
        regenerate(site, st)
        return ok(msg="Google meta tag removed")
    check(GOOGLE_FILE_RE.match(name) or YANDEX_FILE_RE.match(name) or name == "BingSiteAuth.xml", "Not a verification file")
    delete_site_file(site, name)
    if site["type"] == "proxy":
        regenerate(site, st)
    return ok(msg=f"{name} removed")


# ----- IndexNow
@bp.post("/<int:sid>/indexnow/key")
def indexnow_key(sid):
    site, st = ctx(sid)
    old = st["indexnow"].get("key")
    key = secrets.token_hex(16)
    write_site_file(site, f"{key}.txt", key)
    if old and INDEXNOW_KEY_RE.match(old):
        delete_site_file(site, f"{old}.txt")
    st["indexnow"]["key"] = key
    if site["type"] == "proxy":
        regenerate(site, st)
    else:
        save_settings(sid, st)
    oplog("seo_indexnow_key", site["domain"])
    return ok({"key": key, "url": f"{base_url(site)}/{key}.txt"}, "IndexNow key created and published")


@bp.post("/<int:sid>/indexnow/submit")
def indexnow_send(sid):
    site, st = ctx(sid)
    d = core.json_body(request)
    what = d.get("what", "changed")
    if what == "changed":
        urls = changed_urls(sid)
        check(urls, "No changed pages since the previous audit (run an audit after you change content)")
    elif what == "all":
        rep = latest_report(sid)
        check(rep, "Run an audit first")
        urls = [p["final"] for p in rep["data"].get("pages", []) if p.get("html") and p["status"] == 200 and not p.get("noindex")]
    else:
        urls = [u for u in re.split(r"\s+", str(d.get("urls") or "")) if u][:10000]
    status, n = indexnow_submit(site, st, urls)
    oplog("seo_indexnow", f"{site['domain']} {n} URLs")
    return ok({"status": status, "count": n}, f"Submitted {n} URL(s) to IndexNow (Bing, Yandex, Seznam, Naver...)")


# ----- error pages
@bp.get("/<int:sid>/errors")
def errors_get(sid):
    site, st = ctx(sid)
    out = {}
    for code, fn in (("404", "404.html"), ("500", "50x.html")):
        cur = read_site_file(site, f"{ERR_DIR}/{fn}")
        out[code] = {"on": bool(st["errors"].get(code)), "html": cur if cur is not None else default_error_page(code, site),
                     "exists": cur is not None}
    return ok(out)


@bp.post("/<int:sid>/errors")
def errors_save(sid):
    site, st = ctx(sid)
    d = core.json_body(request)
    sx = siteext.load_cfg(sid)
    errs = dict(sx["adv"].get("errors", {}))
    for code, fn, codes in (("404", "404.html", ("404",)), ("500", "50x.html", ("500", "502", "503"))):
        e = d.get(code)
        if not isinstance(e, dict):
            continue
        on = as_bool(e.get("on"))
        html = str(e.get("html") or "")
        check(len(html) <= 200 * 1024, "Error page is too large (max 200 KB)")
        if on:
            write_site_file(site, f"{ERR_DIR}/{fn}", html if html.strip() else default_error_page(code, site))
            for c in codes:
                errs[c] = f"/{ERR_DIR}/{fn}"
        else:
            for c in codes:
                if errs.get(c, "").startswith(f"/{ERR_DIR}/"):
                    errs.pop(c)
        st["errors"][code] = on
    sx["adv"]["errors"] = errs
    regenerate(site, st, sx_cfg=sx)
    oplog("seo_errors", site["domain"])
    return ok(msg="Error pages saved and Nginx reloaded")


# ----- security headers
@bp.post("/<int:sid>/headers")
def headers_save(sid):
    site, st = ctx(sid)
    d = core.json_body(request)
    hsts = d.get("hsts", "default")
    check(hsts in ("off", "default", "strong"), "Invalid HSTS option")
    ref = d.get("referrer", "strict-origin-when-cross-origin")
    check(ref in REFERRERS or ref == "", "Invalid Referrer-Policy")
    st["headers"] = {"on": as_bool(d.get("on")), "nosniff": as_bool(d.get("nosniff")), "xfo": as_bool(d.get("xfo")),
                     "referrer": ref, "permissions": as_bool(d.get("permissions")), "hsts": hsts}
    sx = None
    if st["headers"]["on"]:
        cfg = siteext.load_cfg(sid)
        if cfg["adv"].get("sec_headers"):   # avoid sending the same headers twice
            cfg["adv"]["sec_headers"] = False
            sx = cfg
    regenerate(site, st, sx_cfg=sx)
    oplog("seo_headers", site["domain"])
    msg = "Security headers saved"
    if st["headers"]["on"] and hsts == "strong" and not site["ssl"]:
        msg += " (HSTS only applies once SSL is enabled)"
    return ok(msg=msg)


# ----- performance
@bp.post("/<int:sid>/perf")
def perf_save(sid):
    site, st = ctx(sid)
    d = core.json_body(request)
    br = as_bool(d.get("brotli"))
    check(not br or brotli_available(), "The nginx brotli module is not installed (apt install libnginx-mod-http-brotli-filter "
                                       "libnginx-mod-http-brotli-static, available on Ubuntu 24.04 / Debian 12)")
    st["perf"]["brotli"] = br
    sx = siteext.load_cfg(sid)
    sx["adv"]["gzip"] = as_bool(d.get("gzip"))
    exp = d.get("expires", sx["adv"].get("expires", "30d"))
    check(exp in EXPIRES, "Invalid browser cache duration")
    sx["adv"]["expires"] = exp
    regenerate(site, st, sx_cfg=sx)
    oplog("seo_perf", site["domain"])
    return ok(msg="Performance settings saved and Nginx reloaded")


# ----- images
@bp.post("/<int:sid>/images/scan")
def images_scan(sid):
    site, st = ctx(sid)
    check(site["type"] != "proxy" or core.is_admin(), "Image optimisation works on PHP and static sites")
    q = max(40, min(95, int(core.json_body(request).get("quality") or st["webp"].get("quality") or 80)))
    scan = scan_images(site)
    if DEMO and not scan["total"]:
        rnd = random.Random(sid)
        fake = [(os.path.join(docroot(site), "wp-content", "uploads", "2024", f"photo-{i}.{'png' if i % 4 == 0 else 'jpg'}"),
                 rnd.randint(60, 1800) * 1024) for i in range(1, 87)]
        scan = {"todo": fake, "done": 12, "total": 98, "bytes": sum(s for _, s in fake)}
    return ok(estimate_webp(site, scan, q))


@bp.post("/<int:sid>/images/convert")
def images_convert(sid):
    site, st = ctx(sid)
    check(cwebp_available(), "cwebp is not installed (apt install webp)")
    d = core.json_body(request)
    q = max(40, min(95, int(d.get("quality") or 80)))
    st["webp"]["quality"] = q
    save_settings(sid, st)
    tid = core.start_task(f"Convert images to WebP on {site['domain']}", [lambda log: convert_images(site, q, log)])
    oplog("seo_webp", site["domain"])
    return ok({"task": tid}, "Converting images")


@bp.post("/<int:sid>/images/serve")
def images_serve(sid):
    site, st = ctx(sid)
    on = as_bool(core.json_body(request).get("on"))
    check(not on or site["type"] != "proxy", "Serving WebP via nginx only works for PHP and static sites")
    sx = siteext.load_cfg(sid)
    check(not on or not sx["protect"]["hotlink"].get("on"), "Turn off hotlink protection first (Site tools > Protection): "
                                                           "both rules handle .jpg / .png requests")
    st["webp"]["serve"] = on
    regenerate(site, st)
    oplog("seo_webp_serve", f"{site['domain']} {'on' if on else 'off'}")
    return ok(msg="WebP images are served to browsers that support them" if on else "WebP serving turned off")


# ----- monitor
@bp.get("/<int:sid>/timings")
def timings(sid):
    site, st = ctx(sid)
    if DEMO:
        seed_demo_timings(sid)
    try:
        hours = max(1, min(int(request.args.get("hours") or 48), 24 * 30))
    except ValueError:
        hours = 48
    return ok({**timing_stats(sid, hours), "monitor": st.get("monitor", True), "hours": hours, "url": base_url(site) + "/"})


@bp.post("/<int:sid>/timings/now")
def timings_now(sid):
    site, _ = ctx(sid)
    last = query("SELECT t FROM seo_timings WHERE site_id=? ORDER BY t DESC LIMIT 1", (sid,), one=True)
    check(core.is_admin() or not last or time.time() - last["t"] > 20, "Please wait a few seconds between measurements")
    return ok(measure(site), "Measured")


@bp.post("/<int:sid>/monitor")
def monitor_toggle(sid):
    _, st = ctx(sid)
    st["monitor"] = as_bool(core.json_body(request).get("on"))
    save_settings(sid, st)
    return ok(msg="Hourly measurement " + ("on" if st["monitor"] else "off"))


# ----- preview + content
@bp.post("/<int:sid>/preview")
def preview(sid):
    site, _ = ctx(sid)
    return ok(preview_data(site, core.json_body(request).get("url")))


@bp.post("/<int:sid>/content")
def content(sid):
    site, _ = ctx(sid)
    d = core.json_body(request)
    return ok(content_data(site, d.get("url"), d.get("keyword")))


def on_site_delete(site):
    """Called by sites.delete_site: drop stored reports, settings and timings (snippets are removed with the ext folder)."""
    for t in ("seo_reports", "seo_settings", "seo_timings"):
        execute(f"DELETE FROM {t} WHERE site_id=?", (site["id"],))


start()
