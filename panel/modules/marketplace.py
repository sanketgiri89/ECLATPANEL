"""App Store management + application marketplace.

1. Catalog management (admin): per-item overrides for every catalog of the panel
   (installer = one-click web apps, appstore = server software, docker = compose templates,
   market = user-published apps): enable/hide, feature, display name/description/category/icon/colour,
   allowed hosting plans, sort order. Custom categories, custom server software (admin shell scripts that
   run as root) and custom Docker compose templates.
   installer.py / appstore.py / docker.py call ``apply_catalog()`` / ``check_allowed()`` from here.

2. Marketplace: users whose plan has ``allow_publish`` (and the admin) publish application templates.
   Every listing change lives in a *version* that is reviewed by the admin (draft -> submitted ->
   approved / rejected); an approved version becomes the live listing. Admin-published versions are
   trusted and approved on submit. Installs run as a background task as the *site owner* (customer Linux
   user inside its ``eclat-<user>.slice``, or www-data for admin-owned sites) - never as root, except
   Docker compose apps which only the administrator can install.
"""
import os
import re
import json
import time
import shlex
import shutil
import socket
import hashlib
import secrets
import tarfile
import zipfile
import ipaddress
import threading
import subprocess
import xml.etree.ElementTree as ET

from flask import Blueprint, request, Response

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("marketplace", __name__, url_prefix="/api/market")
ADMIN_PATHS = ("/api/market/admin", "/api/market/review")

core.add_column("plans", "allow_publish", "INTEGER DEFAULT 0")
core.ensure_schema("""
CREATE TABLE IF NOT EXISTS catalog_overrides (
    source TEXT, item_key TEXT, enabled INTEGER DEFAULT 1, featured INTEGER DEFAULT 0, name TEXT DEFAULT '',
    descr TEXT DEFAULT '', category TEXT DEFAULT '', icon TEXT DEFAULT '', color TEXT DEFAULT '', plans TEXT DEFAULT '',
    sort INTEGER DEFAULT 0, updated INTEGER, PRIMARY KEY (source, item_key));
CREATE TABLE IF NOT EXISTS catalog_categories (
    id INTEGER PRIMARY KEY, source TEXT, name TEXT, sort INTEGER DEFAULT 0, created INTEGER, UNIQUE(source, name));
CREATE TABLE IF NOT EXISTS custom_software (
    id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name TEXT, descr TEXT DEFAULT '', category TEXT DEFAULT 'Tools',
    detect TEXT, install TEXT, uninstall TEXT DEFAULT '', created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS custom_docker (
    id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name TEXT, descr TEXT DEFAULT '', icon TEXT DEFAULT 'box',
    ports TEXT DEFAULT '[]', yml TEXT, note TEXT DEFAULT '', created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS market_apps (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, slug TEXT UNIQUE, live_version_id INTEGER DEFAULT 0,
    unpublished INTEGER DEFAULT 0, unpublished_by TEXT DEFAULT '', unpublish_reason TEXT DEFAULT '',
    installs INTEGER DEFAULT 0, created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS market_versions (
    id INTEGER PRIMARY KEY, app_id INTEGER, version TEXT, name TEXT, summary TEXT DEFAULT '', description TEXT DEFAULT '',
    category TEXT DEFAULT 'Other', icon TEXT DEFAULT 'box', color TEXT DEFAULT '#e60000', license TEXT DEFAULT '',
    homepage TEXT DEFAULT '', changelog TEXT DEFAULT '', source_type TEXT DEFAULT 'git', git_url TEXT DEFAULT '',
    git_ref TEXT DEFAULT '', archive TEXT DEFAULT '', archive_name TEXT DEFAULT '', archive_size INTEGER DEFAULT 0,
    archive_sha TEXT DEFAULT '', archive_files INTEGER DEFAULT 0, runtime TEXT DEFAULT 'static', php_version TEXT DEFAULT '',
    docroot TEXT DEFAULT '', db TEXT DEFAULT 'none', env TEXT DEFAULT '[]', post_cmds TEXT DEFAULT '[]',
    start_cmd TEXT DEFAULT '', port INTEGER DEFAULT 0, compose TEXT DEFAULT '', status TEXT DEFAULT 'draft',
    reject_reason TEXT DEFAULT '', reviewer TEXT DEFAULT '', reviewed INTEGER DEFAULT 0, submitted INTEGER DEFAULT 0,
    created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS market_media (
    id INTEGER PRIMARY KEY, app_id INTEGER, version_id INTEGER, kind TEXT, file TEXT, mime TEXT, size INTEGER,
    sort INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS market_reviews (
    id INTEGER PRIMARY KEY, app_id INTEGER, user_id INTEGER, rating INTEGER, body TEXT DEFAULT '', created INTEGER,
    updated INTEGER, UNIQUE(app_id, user_id));
CREATE TABLE IF NOT EXISTS market_installs (
    id INTEGER PRIMARY KEY, app_id INTEGER, version_id INTEGER, version TEXT, name TEXT, owner_id INTEGER DEFAULT 0,
    runtime TEXT, site_id INTEGER DEFAULT 0, domain TEXT DEFAULT '', path TEXT DEFAULT '', subdir TEXT DEFAULT '',
    url TEXT DEFAULT '', runtime_app_id INTEGER DEFAULT 0, project TEXT DEFAULT '', port INTEGER DEFAULT 0,
    db_kind TEXT DEFAULT '', db_id INTEGER DEFAULT 0, db_name TEXT DEFAULT '', db_user TEXT DEFAULT '',
    status TEXT DEFAULT 'installing', task_id INTEGER DEFAULT 0, created INTEGER, updated INTEGER);
""")

MARKET_DIR = os.path.join(core.DATA_DIR, "market")
SRC_DIR = os.path.join(MARKET_DIR, "src")
MEDIA_DIR = os.path.join(MARKET_DIR, "media")
for _d in (SRC_DIR, MEDIA_DIR):
    os.makedirs(_d, exist_ok=True)
if not DEMO:
    os.chmod(MARKET_DIR, 0o700)

# --------------------------------------------------------------------------- constants / validation
SOURCES = ("installer", "appstore", "docker", "market")
SOURCE_LABEL = {"installer": "One-click web apps", "appstore": "Server software", "docker": "Docker templates",
                "market": "Marketplace"}
ICONS = ["grid", "globe", "db", "mail", "folder", "file", "upload", "code", "box", "server", "shield", "clock", "term",
         "list", "gear", "lock", "key", "info", "search", "check", "alert", "wp", "archive", "branch", "cal", "users",
         "tag", "eye", "cpu", "activity", "refresh", "forward", "inbox", "bolt", "hdd", "user", "bell", "play",
         "install", "layers", "spark", "container", "store", "star"]
MARKET_CATEGORIES = ["CMS / Blogs", "E-commerce", "Developer tools", "Productivity", "Analytics", "Communication",
                     "Media", "Utilities", "Other"]
RUNTIMES = {"static": "Static site", "php": "PHP", "node": "Node.js", "python": "Python", "docker": "Docker compose"}
DBS = ("none", "mysql", "postgresql")
RESERVED_ENV = {"PATH", "PORT", "HOME", "USER", "LOGNAME", "SHELL", "HOST", "LD_PRELOAD", "LD_LIBRARY_PATH"}

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,38}[a-z0-9]$")
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,31}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SUB_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,40}(/[A-Za-z0-9_-][A-Za-z0-9._-]{0,40}){0,3}$")
GIT_URL_RE = re.compile(r"^https://([a-z0-9.-]{3,253})(?::(\d{2,5}))?((?:/[A-Za-z0-9._~+-]+)+)/?$")
GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
HOME_URL_RE = re.compile(r"^https://([a-z0-9.-]{3,253})(:\d{2,5})?(/[A-Za-z0-9._~/?#=&%+:@!,;-]*)?$")
DETECT_RE = re.compile(r"^/[A-Za-z0-9._/-]{1,250}$")
PORT_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,15}$")
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

ICON_MAX = 200 * 1024
SHOT_MAX = 1024 * 1024
SHOTS_PER_VERSION = 6
ARCHIVE_MAX_CUSTOMER = 50 * 1024 * 1024
ARCHIVE_MAX_ADMIN = 300 * 1024 * 1024
UNPACKED_MAX = 600 * 1024 * 1024
ARCHIVE_FILES_MAX = 25000
MAX_APPS_PER_PUBLISHER = 20
MAX_VERSIONS_PER_APP = 60
ENV_MAX = 40
CMDS_MAX = 20


def text(v, maxlen, what, multiline=False, required=False):
    s = str(v if v is not None else "").replace("\r\n", "\n").strip()
    if not multiline:
        check("\n" not in s, f"{what} must be a single line")
    check(not CTRL_RE.search(s), f"{what} contains control characters")
    check(len(s) <= maxlen, f"{what} is too long (max {maxlen} characters)")
    if required:
        check(s, f"{what} is required")
    return s


def as_bool(v):
    return v in (True, 1, "1", "on", "true", "yes")


def as_int(v, lo, hi, what, default=0):
    if v in (None, ""):
        return default
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise PanelError(f"{what} must be a number")
    check(lo <= n <= hi, f"{what} must be between {lo} and {hi}")
    return n


def public_host(host):
    """Reject hosts that resolve to private / loopback / link-local addresses (SSRF)."""
    check(core.DOMAIN_RE.match(host) and not host.startswith("*."), f"Invalid host: {host}")
    if DEMO:
        return
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        raise PanelError(f"Cannot resolve {host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        check(ip.is_global and not ip.is_multicast, f"{host} resolves to a private address - not allowed")


def valid_git_url(u):
    u = text(u, 300, "Git URL")
    m = GIT_URL_RE.match(u)
    check(m, "Git URL must be a public https:// repository URL like https://github.com/user/repo.git "
             "(no credentials, query strings or special characters)")
    check(".." not in m.group(3), "Invalid Git URL")
    public_host(m.group(1))
    return u


def valid_git_ref(r):
    r = text(r, 100, "Branch / tag") or "main"
    check(GIT_REF_RE.match(r) and ".." not in r and "//" not in r and not r.endswith((".lock", "/", ".")),
          "Branch / tag: letters, digits, . _ - / only")
    return r


def valid_home_url(u):
    u = text(u, 300, "Homepage URL")
    if not u:
        return ""
    m = HOME_URL_RE.match(u)
    check(m, "Homepage / repository URL must start with https:// and contain no spaces or quotes")
    check(core.DOMAIN_RE.match(m.group(1)), "Invalid homepage host")
    return u


def valid_sub(s, what="Folder"):
    s = text(s, 200, what).strip("/")
    if s:
        check(SUB_RE.match(s) and not any(p in (".", "..") for p in s.split("/")),
              f"{what}: letters, numbers, . _ - and / only (no ..)")
    return s


def valid_env_defs(items):
    check(isinstance(items, list), "Invalid environment variables")
    out, keys = [], set()
    for it in items[:ENV_MAX + 1]:
        it = it if isinstance(it, dict) else {}
        k = str(it.get("key") or "").strip()
        if not k:
            continue
        check(ENV_KEY_RE.match(k), f"Invalid variable name: {k}")
        check(k.upper() not in RESERVED_ENV, f"{k} is set by the panel and cannot be used")
        check(k not in keys, f"Duplicate variable {k}")
        keys.add(k)
        out.append({"key": k, "default": text(it.get("default"), 1000, f"Default of {k}"),
                    "label": text(it.get("label"), 80, f"Label of {k}"), "ask": as_bool(it.get("ask")),
                    "secret": as_bool(it.get("secret"))})
    check(len(out) <= ENV_MAX, f"At most {ENV_MAX} environment variables")
    return out


def valid_cmds(items, what="Post-install command"):
    if isinstance(items, str):
        items = items.split("\n")
    check(isinstance(items, list), f"Invalid {what.lower()}s")
    out = []
    for c in items:
        c = str(c or "").strip()
        if not c or c.startswith("#"):
            continue
        check(len(c) <= 500 and not CTRL_RE.search(c) and "\n" not in c, f"{what}s: one command per line, max 500 chars")
        out.append(c)
    check(len(out) <= CMDS_MAX, f"At most {CMDS_MAX} {what.lower()}s")
    return out


def valid_compose(y):
    y = str(y or "").replace("\r\n", "\n")
    check(len(y) <= 100_000, "Compose file too large (max 100 KB)")
    check(not CTRL_RE.search(y.replace("\t", " ")), "Compose file contains control characters")
    if y.strip():
        check(re.search(r"^services\s*:", y, re.M), "The compose file must have a top-level 'services:' section")
    return y if not y or y.endswith("\n") else y + "\n"


def compose_warnings(y):
    w = []
    pats = [(r"privileged\s*:\s*true", "runs a privileged container (full root access to the host)"),
            (r"docker\.sock", "mounts the Docker socket (root access to the host)"),
            (r"network_mode\s*:\s*[\"']?host", "uses the host network"),
            (r"pid\s*:\s*[\"']?host", "shares the host PID namespace"),
            (r"cap_add\s*:", "adds Linux capabilities"),
            (r"^\s*devices\s*:", "maps host devices"),
            (r"security_opt\s*:", "changes security options"),
            (r"^\s*-\s*[\"']?(/|\.\./|~)[^:\n]*:", "bind-mounts a host path"),
            (r"source\s*:\s*[\"']?/", "bind-mounts a host path")]
    for p, msg in pats:
        if re.search(p, y or "", re.M | re.I):
            w.append(msg)
    if y and "{{PORT}}" not in y:
        w.append("does not publish {{PORT}} - the app may not be reachable")
    return w


# --------------------------------------------------------------------------- catalog overrides
def overrides(source):
    return {r["item_key"]: r for r in query("SELECT * FROM catalog_overrides WHERE source=?", (source,))}


def _plan_ok(ov, user):
    if not ov or not ov.get("plans"):
        return True
    if not user or user.get("role") != "customer":
        return True
    return str(user.get("plan_id") or 0) in ov["plans"].split(",")


def item_allowed(source, key, ov=None, user=None):
    """Visible + installable for the given (default: current) user. The admin may use everything."""
    user = user if user is not None else core.me()
    if not user or user.get("role") == "admin":
        return True
    ov = ov if ov is not None else query("SELECT * FROM catalog_overrides WHERE source=? AND item_key=?",
                                         (source, str(key)), one=True)
    if ov and not ov["enabled"]:
        return False
    return _plan_ok(ov, user)


def check_allowed(source, key, what="This app"):
    check(item_allowed(source, key), f"{what} is not available on your hosting plan")


def apply_catalog(source, items, key="key", fields=None):
    """Apply overrides to a catalog list of dicts. Customers never see hidden / plan-restricted items; the admin
    sees everything with hidden / featured flags. Sorted: featured first, then sort order, then original order."""
    fields = fields or {"name": "name", "desc": "desc", "cat": "cat", "icon": "icon"}
    ovs = overrides(source)
    user = core.me()
    admin = not user or user.get("role") == "admin"
    out = []
    for i, it in enumerate(items):
        k = str(it[key])
        ov = ovs.get(k)
        if not admin and not item_allowed(source, k, ov, user):
            continue
        x = dict(it)
        x["hidden"] = bool(ov and not ov["enabled"])
        x["featured"] = bool(ov and ov["featured"])
        x["plans_only"] = [int(p) for p in ov["plans"].split(",") if p] if ov and ov["plans"] else []
        x["color"] = (ov["color"] if ov and ov["color"] else it.get("color", "")) or ""
        if ov:
            for ok_, col in (("name", "name"), ("desc", "descr"), ("cat", "category"), ("icon", "icon")):
                if ov[col] and fields.get(ok_):
                    x[fields[ok_]] = ov[col]
            if ov["icon"] and fields.get("icon"):
                x.pop("logo", None) if source == "installer" else None
        x["_o"] = (0 if x["featured"] else 1, ov["sort"] if ov else 0, i)
        out.append(x)
    out.sort(key=lambda a: a.pop("_o"))
    return out


def custom_categories(source):
    return [r["name"] for r in query("SELECT name FROM catalog_categories WHERE source=? ORDER BY sort, name", (source,))]


# custom server software (appstore.py) and custom Docker templates (docker.py)
def custom_software_items():
    out = []
    for r in query("SELECT * FROM custom_software ORDER BY name"):
        out.append({"key": "custom-" + r["slug"], "name": r["name"], "cat": r["category"] or "Tools",
                    "desc": r["descr"] or "Custom software", "detect": r["detect"],
                    "install": [r["install"]], "uninstall": [r["uninstall"]] if r["uninstall"].strip() else None,
                    "custom": True})
    return out


def custom_docker_templates():
    out = []
    for r in query("SELECT * FROM custom_docker ORDER BY name"):
        ports = [(p["key"], p["label"], int(p["default"])) for p in json.loads(r["ports"] or "[]")]
        out.append({"key": "custom-" + r["slug"], "name": r["name"], "desc": r["descr"] or "Custom compose template",
                    "ports": ports, "yml": r["yml"], "icon": r["icon"] or "box", "heavy": False, "creds": [],
                    "note": r["note"] or "", "custom": True})
    return out


# --------------------------------------------------------------------------- marketplace helpers
def me_id():
    u = core.me()
    return 0 if not u or u.get("role") == "admin" else u["id"]


def can_publish(user=None):
    user = user if user is not None else core.me()
    if not user or user.get("role") == "admin":
        return True
    p = core.plan_of(user)
    return bool(p and p.get("allow_publish"))


def get_app(aid):
    a = query("SELECT * FROM market_apps WHERE id=?", (aid,), one=True)
    check(a, "Application not found")
    return a


def is_owner(app):
    return core.is_admin() or app["owner_id"] == me_id()


def own_app(aid):
    """App the current user may edit (publisher or admin)."""
    a = get_app(aid)
    if not is_owner(a):
        raise PanelError("Application not found")
    return a


def is_public(app):
    return bool(app["live_version_id"]) and not app["unpublished"]


def can_view(app):
    if is_owner(app):
        return True
    return is_public(app) and item_allowed("market", app["id"])


def view_app(aid):
    a = get_app(aid)
    check(can_view(a), "Application not found")
    return a


def get_version(vid):
    v = query("SELECT * FROM market_versions WHERE id=?", (vid,), one=True)
    check(v, "Version not found")
    return v


def own_version(vid):
    v = get_version(vid)
    a = own_app(v["app_id"])
    return a, v


def latest_version(app_id):
    return query("SELECT * FROM market_versions WHERE app_id=? ORDER BY id DESC LIMIT 1", (app_id,), one=True)


def media_for(vid):
    return query("SELECT id, kind, mime, size FROM market_media WHERE version_id=? ORDER BY kind, sort, id", (vid,))


def ratings():
    return {r["app_id"]: (round(r["a"], 2), r["n"]) for r in
            query("SELECT app_id, AVG(rating) a, COUNT(*) n FROM market_reviews GROUP BY app_id")}


def active_installs():
    return {r["app_id"]: r["n"] for r in query("SELECT app_id, COUNT(*) n FROM market_installs GROUP BY app_id")}


def status_of(app, latest):
    if app["unpublished"]:
        return "unpublished"
    if app["live_version_id"]:
        return "published"
    return latest["status"] if latest else "draft"


def listing(app, ver, rt=None, ovs=None, extra=None):
    """Public card / detail fields of an app shown from version `ver`."""
    rt = rt if rt is not None else ratings()
    ovs = ovs if ovs is not None else overrides("market")
    ov = ovs.get(str(app["id"]))
    owner = core.user_by_id(app["owner_id"]) if app["owner_id"] else None
    media = media_for(ver["id"]) if ver else []
    icon_m = next((m for m in media if m["kind"] == "icon"), None)
    r = rt.get(app["id"], (0, 0))
    out = {"id": app["id"], "slug": app["slug"], "owner_id": app["owner_id"],
           "publisher": owner["username"] if owner else ("(deleted account)" if app["owner_id"] else "Server admin"),
           "trusted": not app["owner_id"],
           "name": (ov["name"] if ov and ov["name"] else ver["name"]) if ver else app["slug"],
           "summary": (ov["descr"] if ov and ov["descr"] else ver["summary"]) if ver else "",
           "category": (ov["category"] if ov and ov["category"] else ver["category"]) if ver else "Other",
           "icon": (ov["icon"] if ov and ov["icon"] else ver["icon"]) if ver else "box",
           "color": (ov["color"] if ov and ov["color"] else ver["color"]) if ver else "#e60000",
           "icon_url": f"/api/market/media/{icon_m['id']}" if icon_m else "",
           "version": ver["version"] if ver else "", "version_id": ver["id"] if ver else 0,
           "runtime": ver["runtime"] if ver else "", "runtime_name": RUNTIMES.get(ver["runtime"], "") if ver else "",
           "php_version": ver["php_version"] if ver else "", "db": ver["db"] if ver else "none",
           "license": ver["license"] if ver else "", "homepage": ver["homepage"] if ver else "",
           "installs": app["installs"], "rating": r[0], "ratings": r[1],
           "featured": bool(ov and ov["featured"]), "hidden": bool(ov and not ov["enabled"]),
           "live": is_public(app), "unpublished": bool(app["unpublished"]), "updated": app["updated"]}
    if extra:
        out.update(extra)
    return out


def manifest(ver):
    """Everything the installer will do - shown to reviewers, publishers and installers."""
    return {k: ver[k] for k in ("id", "version", "status", "source_type", "git_url", "git_ref", "archive_name",
                                "archive_size", "archive_sha", "archive_files", "runtime", "php_version", "docroot",
                                "db", "start_cmd", "port", "compose", "changelog", "reject_reason", "reviewer",
                                "reviewed", "submitted", "created", "updated", "name", "summary", "description",
                                "category", "icon", "color", "license", "homepage")} | {
        "env": json.loads(ver["env"] or "[]"), "post_cmds": json.loads(ver["post_cmds"] or "[]"),
        "media": [dict(m, url=f"/api/market/media/{m['id']}") for m in media_for(ver["id"])],
        "warnings": compose_warnings(ver["compose"]) if ver["runtime"] == "docker" else [],
        "runtime_name": RUNTIMES.get(ver["runtime"], ver["runtime"])}


# --------------------------------------------------------------------------- uploads: images and archives
def read_upload(field, limit, what):
    f = request.files.get(field)
    check(f, f"Choose a file to upload ({what})")
    data = f.stream.read(limit + 1)
    check(data, "The file is empty")
    check(len(data) <= limit, f"{what} is too large (max {limit // 1024} KB)")
    return data


def sniff_image(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    head = data[:1024].lstrip().lower()
    if head.startswith(b"<svg") or head.startswith(b"<?xml"):
        return "image/svg+xml", "svg"
    return None, None


SVG_TAGS = {"svg", "g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "defs", "lineargradient",
            "radialgradient", "stop", "title", "desc", "clippath", "mask", "use", "text", "tspan", "symbol", "pattern",
            "filter", "fegaussianblur", "feoffset", "feblend", "fecolormatrix", "femerge", "femergenode", "metadata"}


def sanitize_svg(data):
    """Allow-list check of an SVG. Rejects scripts, event handlers, foreignObject, external references,
    DOCTYPE/entities and anything outside a small set of drawing elements."""
    try:
        s = data.decode("utf-8")
    except UnicodeDecodeError:
        raise PanelError("SVG must be UTF-8 text")
    low = s.lower()
    for bad in ("<!doctype", "<!entity", "<script", "foreignobject", "javascript:", "vbscript:", "data:text/html",
                "<iframe", "<embed", "<object", "<style", "@import", "<?xml-stylesheet", "xlink:href=\"http",
                "href=\"http", "href='http", "<a ", "<a>", "<animate", "<set", "<image", "<handler", "<listener"):
        check(bad not in low, "SVG rejected: scripts, styles, links, embedded content and animations are not allowed")
    check(not re.search(r"\son[a-z]+\s*=", low), "SVG rejected: event handler attributes are not allowed")
    try:
        root = ET.fromstring(s)
    except ET.ParseError:
        raise PanelError("SVG rejected: not a valid SVG document")
    for el in root.iter():
        tag = el.tag.split("}")[-1].lower() if isinstance(el.tag, str) else ""
        check(tag in SVG_TAGS, f"SVG rejected: <{tag}> elements are not allowed")
        for k, v in el.attrib.items():
            name = k.split("}")[-1].lower()
            val = str(v).strip().lower()
            check(not name.startswith("on"), "SVG rejected: event handler attributes are not allowed")
            if name == "href":
                check(val.startswith("#"), "SVG rejected: only internal #references are allowed")
            for ref in re.findall(r"url\(([^)]*)\)", val):
                check(ref.strip(" '\"").startswith("#"), "SVG rejected: external url() references are not allowed")
            check("expression(" not in val and "javascript" not in val, "SVG rejected: unsafe attribute value")
    if root.tag.split("}")[-1].lower() != "svg":
        raise PanelError("SVG rejected: the root element must be <svg>")
    return data


def bad_member(name):
    if not name or "\x00" in name or "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return True
    return any(p == ".." for p in name.split("/"))


def scan_archive(path):
    """Validate an uploaded .zip / .tar.gz: no absolute paths, no .., no symlinks/hardlinks/devices,
    limited file count and unpacked size. Returns (kind, files, unpacked_bytes)."""
    with open(path, "rb") as f:
        head = f.read(4)
    total = files = 0
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as z:
                for i in z.infolist():
                    check(not bad_member(i.filename), f"Archive rejected: unsafe path {i.filename[:80]}")
                    check(not i.flag_bits & 0x1, "Archive rejected: encrypted entries are not allowed")
                    mode = (i.external_attr >> 16) & 0o170000
                    if i.create_system == 3 and mode:
                        check(mode in (0o100000, 0o040000),
                              f"Archive rejected: {i.filename[:80]} is a symlink or special file")
                    total += i.file_size
                    files += 1
                    check(files <= ARCHIVE_FILES_MAX, f"Archive rejected: more than {ARCHIVE_FILES_MAX} files")
                    check(total <= UNPACKED_MAX, f"Archive rejected: unpacks to more than {UNPACKED_MAX >> 20} MB")
        except zipfile.BadZipFile:
            raise PanelError("Archive rejected: not a valid .zip file")
        return "zip", files, total
    if head.startswith(b"\x1f\x8b"):
        try:
            with tarfile.open(path, "r:gz") as t:
                for m in t:
                    check(not bad_member(m.name), f"Archive rejected: unsafe path {m.name[:80]}")
                    check(m.isfile() or m.isdir(), f"Archive rejected: {m.name[:80]} is a link or special file")
                    total += m.size
                    files += 1
                    check(files <= ARCHIVE_FILES_MAX, f"Archive rejected: more than {ARCHIVE_FILES_MAX} files")
                    check(total <= UNPACKED_MAX, f"Archive rejected: unpacks to more than {UNPACKED_MAX >> 20} MB")
        except (tarfile.TarError, EOFError, OSError):
            raise PanelError("Archive rejected: not a valid .tar.gz file")
        return "tar.gz", files, total
    raise PanelError("Upload a .zip or .tar.gz archive")


def remove_unused(path_col, path, table="market_versions"):
    """Delete a stored file once no row references it any more."""
    if not path:
        return
    if query(f"SELECT 1 FROM {table} WHERE {path_col}=? LIMIT 1", (path,), one=True):
        return
    base = MEDIA_DIR if table == "market_media" else SRC_DIR
    full = os.path.join(base, path)
    if os.path.realpath(full).startswith(os.path.realpath(base) + os.sep) and os.path.isfile(full):
        os.remove(full)


# --------------------------------------------------------------------------- version payload
EDITABLE = ("draft", "rejected")


def version_payload(d, base, app_owner_id):
    """Validate a version form (partial updates keep values from base)."""
    v = dict(base)

    def has(k):
        return k in d
    if has("version"):
        v["version"] = text(d["version"], 32, "Version", required=True)
        check(VERSION_RE.match(v["version"]), "Version: letters, digits, . + _ - (e.g. 1.2.0)")
    if has("name"):
        v["name"] = text(d["name"], 60, "Name", required=True)
    if has("summary"):
        v["summary"] = text(d["summary"], 200, "Short description")
    if has("description"):
        v["description"] = text(d["description"], 20000, "Description", multiline=True)
    if has("changelog"):
        v["changelog"] = text(d["changelog"], 4000, "Changelog", multiline=True)
    if has("category"):
        cat = text(d["category"], 40, "Category") or "Other"
        check(cat in MARKET_CATEGORIES + custom_categories("market"), "Choose a category from the list")
        v["category"] = cat
    if has("icon"):
        v["icon"] = str(d["icon"] or "box")
        check(v["icon"] in ICONS, "Unknown icon")
    if has("color"):
        v["color"] = str(d["color"] or "#e60000")
        check(COLOR_RE.match(v["color"]), "Colour must be #rrggbb")
    if has("license"):
        v["license"] = text(d["license"], 40, "License")
    if has("homepage"):
        v["homepage"] = valid_home_url(d["homepage"])
    if has("runtime"):
        check(d["runtime"] in RUNTIMES, "Choose a runtime")
        v["runtime"] = d["runtime"]
    if has("php_version"):
        pv = text(d["php_version"], 5, "PHP version")
        check(not pv or core.PHP_RE.match(pv), "PHP version like 8.2")
        v["php_version"] = pv
    if has("docroot"):
        v["docroot"] = valid_sub(d["docroot"], "Document root")
    if has("db"):
        check(d["db"] in DBS, "Invalid database option")
        v["db"] = d["db"]
    if has("env"):
        v["env"] = json.dumps(valid_env_defs(d["env"] or []))
    if has("post_cmds"):
        v["post_cmds"] = json.dumps(valid_cmds(d["post_cmds"] or []))
    if has("start_cmd"):
        v["start_cmd"] = text(d["start_cmd"], 500, "Start command")
    if has("port"):
        v["port"] = as_int(d["port"], 0, 65535, "Port")
    if has("compose"):
        v["compose"] = valid_compose(d["compose"])
    if has("source_type"):
        check(d["source_type"] in ("git", "upload"), "Invalid source type")
        v["source_type"] = d["source_type"]
    if has("git_url"):
        v["git_url"] = valid_git_url(d["git_url"]) if str(d["git_url"] or "").strip() else ""
    if has("git_ref"):
        v["git_ref"] = valid_git_ref(d["git_ref"])
    if v.get("runtime") == "docker":
        v["db"] = "none"
    return v


VERSION_COLS = ("version", "name", "summary", "description", "changelog", "category", "icon", "color", "license",
                "homepage", "runtime", "php_version", "docroot", "db", "env", "post_cmds", "start_cmd", "port",
                "compose", "source_type", "git_url", "git_ref")


def save_version(v):
    execute(f"UPDATE market_versions SET {', '.join(c + '=?' for c in VERSION_COLS)}, updated=? WHERE id=?",
            [v[c] for c in VERSION_COLS] + [int(time.time()), v["id"]])


def completeness(v):
    """Problems that block submitting a version."""
    p = []
    if not v["name"]:
        p.append("name")
    if not v["summary"]:
        p.append("short description")
    if v["runtime"] == "docker":
        if not v["compose"].strip():
            p.append("compose file")
    else:
        if v["source_type"] == "git" and not v["git_url"]:
            p.append("Git URL")
        if v["source_type"] == "upload" and not v["archive"]:
            p.append("uploaded archive")
    if v["runtime"] in ("node", "python") and not v["start_cmd"]:
        p.append("start command")
    return p


# --------------------------------------------------------------------------- browse / detail
@bp.get("/meta")
def meta():
    u = core.me()
    admin = core.is_admin()
    from modules import sites as sites_mod
    where, args = core.scope("s.owner_id")
    sites = query(f"SELECT s.id, s.domain, s.type, s.php, s.owner_id, COALESCE(u.username,'') AS owner FROM sites s "
                  f"LEFT JOIN users u ON u.id=s.owner_id WHERE {where} ORDER BY s.domain", args)
    rts = {}
    try:
        from modules import runtimes
        for k in ("node", "python"):
            rts[k] = [v["label"] for v in runtimes.detect_versions(k)]
    except Exception:  # noqa: BLE001
        pass
    customers = query("SELECT id, username FROM users WHERE role='customer' ORDER BY username") if admin else []
    return ok({"admin": admin, "can_publish": can_publish(u), "categories": MARKET_CATEGORIES + custom_categories("market"),
               "icons": ICONS, "runtimes": RUNTIMES, "php_versions": sites_mod.php_versions(), "runtime_versions": rts,
               "sites": sites, "customers": customers, "docker": DEMO or core.which("docker"),
               "limits": {"icon": ICON_MAX, "shot": SHOT_MAX, "shots": SHOTS_PER_VERSION,
                          "archive": ARCHIVE_MAX_ADMIN if admin else ARCHIVE_MAX_CUSTOMER}})


@bp.get("/")
def browse():
    rt, ovs, act = ratings(), overrides("market"), active_installs()
    out = []
    user = core.me()
    admin = core.is_admin()
    for a in query("SELECT * FROM market_apps WHERE live_version_id>0 AND unpublished=0 ORDER BY id"):
        if not admin and not item_allowed("market", a["id"], ovs.get(str(a["id"])), user):
            continue
        v = query("SELECT * FROM market_versions WHERE id=?", (a["live_version_id"],), one=True)
        if not v:
            continue
        ov = ovs.get(str(a["id"]))
        out.append(listing(a, v, rt, ovs, {"active": act.get(a["id"], 0), "sort": ov["sort"] if ov else 0}))
    out.sort(key=lambda x: (not x["featured"], x["sort"], -x["installs"], x["name"].lower()))
    cats = MARKET_CATEGORIES + custom_categories("market")
    return ok({"apps": out, "categories": [c for c in cats if any(a["category"] == c for a in out)]})


@bp.get("/apps/<int:aid>")
def app_detail(aid):
    a = view_app(aid)
    owner_view = is_owner(a)
    live = query("SELECT * FROM market_versions WHERE id=?", (a["live_version_id"],), one=True) if a["live_version_id"] else None
    latest = latest_version(aid)
    show = live if (live and not owner_view) else (latest or live)
    if not owner_view:
        show = live
    data = listing(a, show)
    data["description"] = show["description"] if show else ""
    data["status"] = status_of(a, latest)
    data["live_manifest"] = manifest(live) if live else None
    data["manifest"] = manifest(show) if show else None
    data["shots"] = [f"/api/market/media/{m['id']}" for m in media_for(show["id"]) if m["kind"] == "shot"] if show else []
    data["unpublish_reason"] = a["unpublish_reason"]
    data["unpublished_by"] = a["unpublished_by"]
    data["owner_view"] = owner_view
    data["active"] = active_installs().get(aid, 0)
    if owner_view:
        data["versions"] = [{k: v[k] for k in ("id", "version", "status", "reject_reason", "submitted", "reviewed",
                                                "created", "updated", "runtime")} | {"live": v["id"] == a["live_version_id"]}
                            for v in query("SELECT * FROM market_versions WHERE app_id=? ORDER BY id DESC", (aid,))]
    revs = query("SELECT r.id, r.rating, r.body, r.created, r.updated, r.user_id, COALESCE(u.username,'') AS username "
                 "FROM market_reviews r LEFT JOIN users u ON u.id=r.user_id WHERE r.app_id=? ORDER BY r.updated DESC LIMIT 100",
                 (aid,))
    uid = me_id()
    for r in revs:
        r["mine"] = r["user_id"] == uid and not core.is_admin()
        r["username"] = r["username"] if core.is_admin() or r["mine"] else (r["username"][:2] + "***" if r["username"] else "user")
        r.pop("user_id")
    data["reviews"] = revs
    data["can_review"] = is_public(a) and not core.is_admin() and a["owner_id"] != uid
    data["my_review"] = next((r for r in revs if r["mine"]), None)
    return ok(data)


@bp.get("/media/<int:mid>")
def media(mid):
    m = query("SELECT * FROM market_media WHERE id=?", (mid,), one=True)
    check(m, "Not found")
    a = get_app(m["app_id"])
    if not is_owner(a):
        check(is_public(a) and item_allowed("market", a["id"]) and m["version_id"] == a["live_version_id"], "Not found")
    path = os.path.join(MEDIA_DIR, m["file"])
    check(os.path.realpath(path).startswith(os.path.realpath(MEDIA_DIR) + os.sep) and os.path.isfile(path), "Not found")
    with open(path, "rb") as f:
        data = f.read()
    r = Response(data, mimetype=m["mime"])
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    r.headers["Content-Disposition"] = "inline"
    r.headers["Cache-Control"] = "private, max-age=300"
    return r


# --------------------------------------------------------------------------- publisher: apps + versions
@bp.get("/mine")
def my_apps():
    check(can_publish() or query("SELECT 1 FROM market_apps WHERE owner_id=? LIMIT 1", (me_id(),), one=True),
          "Publishing applications is not included in your plan")
    rt, act = ratings(), active_installs()
    out = []
    for a in query("SELECT * FROM market_apps WHERE owner_id=? ORDER BY updated DESC", (me_id(),)):
        latest = latest_version(a["id"])
        live = query("SELECT * FROM market_versions WHERE id=?", (a["live_version_id"],), one=True) if a["live_version_id"] else None
        out.append(listing(a, latest or live, rt, None, {
            "status": status_of(a, latest), "latest_status": latest["status"] if latest else "",
            "latest_version": latest["version"] if latest else "", "latest_id": latest["id"] if latest else 0,
            "live_version": live["version"] if live else "", "reject_reason": latest["reject_reason"] if latest else "",
            "unpublish_reason": a["unpublish_reason"], "unpublished_by": a["unpublished_by"],
            "active": act.get(a["id"], 0)}))
    return ok({"apps": out, "can_publish": can_publish()})


@bp.post("/apps")
def create_app():
    check(can_publish(), "Publishing applications is not included in your plan")
    d = core.json_body(request)
    slug = str(d.get("slug") or "").strip().lower()
    check(SLUG_RE.match(slug), "Slug: 3-40 lowercase letters, digits and dashes, starting with a letter")
    check(not query("SELECT id FROM market_apps WHERE slug=?", (slug,), one=True), "That slug is already taken")
    oid = me_id()
    if oid:
        n = query("SELECT COUNT(*) n FROM market_apps WHERE owner_id=?", (oid,), one=True)["n"]
        check(n < MAX_APPS_PER_PUBLISHER, f"You can publish up to {MAX_APPS_PER_PUBLISHER} applications")
    base = {"id": 0, "version": "1.0.0", "name": "", "summary": "", "description": "", "changelog": "", "category": "Other",
            "icon": "box", "color": "#e60000", "license": "", "homepage": "", "runtime": "static", "php_version": "",
            "docroot": "", "db": "none", "env": "[]", "post_cmds": "[]", "start_cmd": "", "port": 0, "compose": "",
            "source_type": "git", "git_url": "", "git_ref": "main"}
    d.setdefault("name", slug)
    v = version_payload(d, base, oid)
    now = int(time.time())
    aid = execute("INSERT INTO market_apps(owner_id,slug,created,updated) VALUES(?,?,?,?)", (oid, slug, now, now))
    vid = execute("INSERT INTO market_versions(app_id,created,updated,status) VALUES(?,?,?,'draft')", (aid, now, now))
    v["id"] = vid
    save_version(v)
    oplog("market_app_create", slug)
    return ok({"id": aid, "version_id": vid}, "Draft created")


@bp.post("/apps/<int:aid>/versions")
def new_version(aid):
    a = own_app(aid)
    latest = latest_version(aid)
    check(not latest or latest["status"] == "approved",
          "Finish (submit, withdraw or delete) the open version before starting a new one")
    n = query("SELECT COUNT(*) n FROM market_versions WHERE app_id=?", (aid,), one=True)["n"]
    check(n < MAX_VERSIONS_PER_APP, "Too many versions - delete old drafts first")
    d = core.json_body(request)
    ver = text(d.get("version"), 32, "Version", required=True)
    check(VERSION_RE.match(ver), "Version: letters, digits, . + _ - (e.g. 1.2.0)")
    check(not query("SELECT id FROM market_versions WHERE app_id=? AND version=?", (aid, ver), one=True),
          "That version number already exists")
    now = int(time.time())
    cols = [c for c in VERSION_COLS if c != "version"] + ["archive", "archive_name", "archive_size", "archive_sha",
                                                          "archive_files"]
    vid = execute("INSERT INTO market_versions(app_id,version,status,created,updated) VALUES(?,?,'draft',?,?)",
                  (aid, ver, now, now))
    if latest:
        execute(f"UPDATE market_versions SET {', '.join(c + '=?' for c in cols)}, changelog='' WHERE id=?",
                [latest[c] for c in cols] + [vid])
        for m in query("SELECT * FROM market_media WHERE version_id=?", (latest["id"],)):
            execute("INSERT INTO market_media(app_id,version_id,kind,file,mime,size,sort,created) VALUES(?,?,?,?,?,?,?,?)",
                    (aid, vid, m["kind"], m["file"], m["mime"], m["size"], m["sort"], now))
    execute("UPDATE market_apps SET updated=? WHERE id=?", (now, aid))
    oplog("market_version_create", f"{a['slug']} {ver}")
    return ok({"version_id": vid}, f"Version {ver} created as a draft")


@bp.get("/versions/<int:vid>")
def version_detail(vid):
    a, v = own_version(vid)
    return ok({"app": {"id": a["id"], "slug": a["slug"], "owner_id": a["owner_id"]}, "version": manifest(v),
               "archive": bool(v["archive"])})


@bp.post("/versions/<int:vid>/update")
def update_version(vid):
    a, v = own_version(vid)
    check(v["status"] in EDITABLE, "Only drafts and rejected versions can be edited - create a new version")
    d = core.json_body(request)
    if "version" in d and str(d["version"]).strip() != v["version"]:
        check(not query("SELECT id FROM market_versions WHERE app_id=? AND version=? AND id<>?",
                        (a["id"], str(d["version"]).strip(), vid), one=True), "That version number already exists")
    nv = version_payload(d, v, a["owner_id"])
    if v["status"] == "rejected":
        nv["status"] = "draft"
        execute("UPDATE market_versions SET status='draft' WHERE id=?", (vid,))
    save_version(nv)
    execute("UPDATE market_apps SET updated=? WHERE id=?", (int(time.time()), a["id"]))
    return ok(msg="Saved")


@bp.post("/versions/<int:vid>/source")
def upload_source(vid):
    a, v = own_version(vid)
    check(v["status"] in EDITABLE, "Only drafts can be changed")
    f = request.files.get("file")
    check(f, "Choose a .zip or .tar.gz archive")
    limit = ARCHIVE_MAX_ADMIN if core.is_admin() else ARCHIVE_MAX_CUSTOMER
    fname = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(f.filename or "source"))[:80] or "source"
    os.makedirs(os.path.join(SRC_DIR, str(a["id"])), exist_ok=True)
    tmp = os.path.join(SRC_DIR, str(a["id"]), f".up-{secrets.token_hex(6)}")
    h, size = hashlib.sha256(), 0
    try:
        with open(tmp, "wb") as out:
            while True:
                chunk = f.stream.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                check(size <= limit, f"Archive too large (max {limit >> 20} MB)")
                h.update(chunk)
                out.write(chunk)
        check(size, "The file is empty")
        kind, files, total = scan_archive(tmp)
        rel = f"{a['id']}/v{vid}-{secrets.token_hex(6)}.{kind}"
        os.replace(tmp, os.path.join(SRC_DIR, rel))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    old = v["archive"]
    execute("UPDATE market_versions SET archive=?, archive_name=?, archive_size=?, archive_sha=?, archive_files=?, "
            "source_type='upload', updated=? WHERE id=?", (rel, fname, size, h.hexdigest(), files, int(time.time()), vid))
    remove_unused("archive", old)
    oplog("market_source_upload", f"{a['slug']} {v['version']} {fname} ({size} bytes)")
    return ok({"files": files, "unpacked": total, "sha256": h.hexdigest(), "size": size},
              f"Archive accepted ({files} files)")


@bp.post("/versions/<int:vid>/media")
def upload_media(vid):
    a, v = own_version(vid)
    check(v["status"] in EDITABLE, "Only drafts can be changed")
    kind = request.form.get("kind", "shot")
    check(kind in ("icon", "shot"), "Invalid media kind")
    data = read_upload("file", ICON_MAX if kind == "icon" else SHOT_MAX, "Icon" if kind == "icon" else "Screenshot")
    mime, ext = sniff_image(data)
    check(mime, "Images only: PNG, JPEG, WebP" + (" or SVG" if kind == "icon" else ""))
    if kind == "icon":
        check(ext in ("png", "svg"), "The icon must be a PNG or SVG")
    else:
        check(ext != "svg", "Screenshots must be PNG, JPEG or WebP")
    if ext == "svg":
        data = sanitize_svg(data)
    if kind == "shot":
        n = query("SELECT COUNT(*) n FROM market_media WHERE version_id=? AND kind='shot'", (vid,), one=True)["n"]
        check(n < SHOTS_PER_VERSION, f"At most {SHOTS_PER_VERSION} screenshots")
    rel = f"{a['id']}/{secrets.token_hex(10)}.{ext}"
    core.write_file(os.path.join(MEDIA_DIR, rel), "")   # creates the folder
    with open(os.path.join(MEDIA_DIR, rel), "wb") as f:
        f.write(data)
    if kind == "icon":
        for m in query("SELECT * FROM market_media WHERE version_id=? AND kind='icon'", (vid,)):
            execute("DELETE FROM market_media WHERE id=?", (m["id"],))
            remove_unused("file", m["file"], "market_media")
    mid = execute("INSERT INTO market_media(app_id,version_id,kind,file,mime,size,sort,created) VALUES(?,?,?,?,?,?,?,?)",
                  (a["id"], vid, kind, rel, mime, len(data), int(time.time()), int(time.time())))
    return ok({"id": mid, "url": f"/api/market/media/{mid}"}, "Uploaded")


@bp.post("/media/<int:mid>/delete")
def delete_media(mid):
    m = query("SELECT * FROM market_media WHERE id=?", (mid,), one=True)
    check(m, "Not found")
    a, v = own_version(m["version_id"])
    check(v["status"] in EDITABLE, "Only drafts can be changed")
    execute("DELETE FROM market_media WHERE id=?", (mid,))
    remove_unused("file", m["file"], "market_media")
    return ok(msg="Removed")


def publish_version(a, v, reviewer):
    now = int(time.time())
    execute("UPDATE market_versions SET status='approved', reject_reason='', reviewer=?, reviewed=? WHERE id=?",
            (reviewer, now, v["id"]))
    execute("UPDATE market_apps SET live_version_id=?, unpublished=0, unpublished_by='', unpublish_reason='', updated=? "
            "WHERE id=?", (v["id"], now, a["id"]))


@bp.post("/versions/<int:vid>/submit")
def submit_version(vid):
    a, v = own_version(vid)
    check(v["status"] in EDITABLE, "This version was already submitted")
    missing = completeness(v)
    check(not missing, "Complete these fields first: " + ", ".join(missing))
    if v["source_type"] == "git" and v["runtime"] != "docker":
        valid_git_url(v["git_url"])
    if v["runtime"] == "docker":
        valid_compose(v["compose"])
    if v["source_type"] == "upload" and v["runtime"] != "docker":
        path = os.path.join(SRC_DIR, v["archive"])
        check(os.path.isfile(path), "The uploaded archive is missing - upload it again")
    now = int(time.time())
    execute("UPDATE market_versions SET status='submitted', submitted=?, reject_reason='' WHERE id=?", (now, vid))
    if a["owner_id"] == 0 and core.is_admin():
        publish_version(a, v, "admin (trusted publisher)")
        oplog("market_publish", f"{a['slug']} {v['version']}")
        return ok({"status": "approved"}, "Published")
    oplog("market_submit", f"{a['slug']} {v['version']}")
    return ok({"status": "submitted"}, "Submitted for review")


@bp.post("/versions/<int:vid>/withdraw")
def withdraw_version(vid):
    a, v = own_version(vid)
    check(v["status"] == "submitted", "Only submitted versions can be withdrawn")
    execute("UPDATE market_versions SET status='draft' WHERE id=?", (vid,))
    return ok(msg="Withdrawn - back to draft")


@bp.post("/versions/<int:vid>/delete")
def delete_version(vid):
    a, v = own_version(vid)
    check(v["status"] in EDITABLE + ("submitted",), "Approved versions cannot be deleted")
    check(v["id"] != a["live_version_id"], "The live version cannot be deleted")
    execute("DELETE FROM market_versions WHERE id=?", (vid,))
    remove_unused("archive", v["archive"])
    for m in query("SELECT * FROM market_media WHERE version_id=?", (vid,)):
        execute("DELETE FROM market_media WHERE id=?", (m["id"],))
        remove_unused("file", m["file"], "market_media")
    if not query("SELECT id FROM market_versions WHERE app_id=?", (a["id"],), one=True):
        execute("DELETE FROM market_apps WHERE id=?", (a["id"],))
        execute("DELETE FROM catalog_overrides WHERE source='market' AND item_key=?", (str(a["id"]),))
        return ok({"app_deleted": True}, "Draft deleted (the application had no other versions)")
    return ok(msg="Version deleted")


@bp.post("/apps/<int:aid>/unpublish")
def unpublish(aid):
    a = own_app(aid)
    d = core.json_body(request)
    by = "admin" if core.is_admin() and a["owner_id"] != 0 else "owner"
    reason = text(d.get("reason"), 300, "Reason")
    execute("UPDATE market_apps SET unpublished=1, unpublished_by=?, unpublish_reason=?, updated=? WHERE id=?",
            (by, reason, int(time.time()), aid))
    oplog("market_unpublish", a["slug"])
    return ok(msg="Unpublished - existing installations keep working")


@bp.post("/apps/<int:aid>/publish")
def republish(aid):
    a = own_app(aid)
    check(a["live_version_id"], "This application has no approved version yet - submit one for review")
    check(core.is_admin() or a["unpublished_by"] != "admin", "The administrator unpublished this application - contact support")
    execute("UPDATE market_apps SET unpublished=0, unpublished_by='', unpublish_reason='', updated=? WHERE id=?",
            (int(time.time()), aid))
    oplog("market_republish", a["slug"])
    return ok(msg="Published again")


@bp.post("/apps/<int:aid>/delete")
def delete_app(aid):
    a = own_app(aid)
    d = core.json_body(request)
    check(d.get("confirm") == a["slug"], "Type the slug to confirm")
    files = [v["archive"] for v in query("SELECT archive FROM market_versions WHERE app_id=?", (aid,))]
    media_files = [m["file"] for m in query("SELECT file FROM market_media WHERE app_id=?", (aid,))]
    for t in ("market_versions", "market_media", "market_reviews"):
        execute(f"DELETE FROM {t} WHERE app_id=?", (aid,))
    execute("DELETE FROM market_apps WHERE id=?", (aid,))
    execute("DELETE FROM catalog_overrides WHERE source='market' AND item_key=?", (str(aid),))
    for f in files:
        remove_unused("archive", f)
    for f in media_files:
        remove_unused("file", f, "market_media")
    oplog("market_app_delete", a["slug"])
    return ok(msg="Application deleted. Existing installations keep working.")


# --------------------------------------------------------------------------- ratings
@bp.post("/apps/<int:aid>/reviews")
def add_review(aid):
    a = view_app(aid)
    check(not core.is_admin(), "The administrator cannot rate applications")
    check(is_public(a), "Only published applications can be rated")
    uid = me_id()
    check(a["owner_id"] != uid, "You cannot rate your own application")
    d = core.json_body(request)
    rating = as_int(d.get("rating"), 1, 5, "Rating")
    body = text(d.get("body"), 500, "Review", multiline=True)
    now = int(time.time())
    execute("INSERT INTO market_reviews(app_id,user_id,rating,body,created,updated) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(app_id,user_id) DO UPDATE SET rating=excluded.rating, body=excluded.body, updated=excluded.updated",
            (aid, uid, rating, body, now, now))
    return ok(msg="Thanks for your review")


@bp.post("/ratings/<int:rid>/delete")
def delete_review(rid):
    r = query("SELECT * FROM market_reviews WHERE id=?", (rid,), one=True)
    check(r and (core.is_admin() or r["user_id"] == me_id()), "Review not found")
    execute("DELETE FROM market_reviews WHERE id=?", (rid,))
    return ok(msg="Review removed")


# --------------------------------------------------------------------------- admin: review queue
@bp.get("/review")
def review_queue():
    core.admin_only()
    rows = query("SELECT v.*, a.slug, a.owner_id, a.live_version_id, COALESCE(u.username,'') AS publisher "
                 "FROM market_versions v JOIN market_apps a ON a.id=v.app_id LEFT JOIN users u ON u.id=a.owner_id "
                 "WHERE v.status='submitted' ORDER BY v.submitted")
    out = []
    for v in rows:
        live = query("SELECT version FROM market_versions WHERE id=?", (v["live_version_id"],), one=True) if v["live_version_id"] else None
        out.append({"app_id": v["app_id"], "slug": v["slug"], "publisher": v["publisher"] or "admin",
                    "owner_id": v["owner_id"], "live_version": live["version"] if live else "",
                    "manifest": manifest(v)})
    recent = query("SELECT v.id, v.version, v.status, v.reviewed, v.reviewer, v.reject_reason, v.name, a.slug, a.id AS app_id "
                   "FROM market_versions v JOIN market_apps a ON a.id=v.app_id WHERE v.reviewed>0 "
                   "ORDER BY v.reviewed DESC LIMIT 20")
    plans = query("SELECT id, name, allow_publish FROM plans ORDER BY id")
    return ok({"queue": out, "recent": recent, "plans": plans})


@bp.post("/review/<int:vid>/<action>")
def review_action(vid, action):
    core.admin_only()
    check(action in ("approve", "reject"), "Unknown action")
    v = get_version(vid)
    a = get_app(v["app_id"])
    check(v["status"] == "submitted", "This version is not waiting for review")
    u = core.me()
    who = u["username"] if u else "admin"
    if action == "approve":
        publish_version(a, v, who)
        oplog("market_approve", f"{a['slug']} {v['version']}")
        return ok(msg=f"{v['name']} {v['version']} approved and published")
    reason = text(core.json_body(request).get("reason"), 1000, "Rejection reason", multiline=True, required=True)
    execute("UPDATE market_versions SET status='rejected', reject_reason=?, reviewer=?, reviewed=? WHERE id=?",
            (reason, who, int(time.time()), vid))
    oplog("market_reject", f"{a['slug']} {v['version']}")
    return ok(msg="Rejected - the publisher sees your reason")


@bp.post("/review/plans/<int:pid>")
def plan_publish(pid):
    core.admin_only()
    p = query("SELECT id, name FROM plans WHERE id=?", (pid,), one=True)
    check(p, "Plan not found")
    on = 1 if as_bool(core.json_body(request).get("allow")) else 0
    execute("UPDATE plans SET allow_publish=? WHERE id=?", (on, pid))
    oplog("plan_publish", f"{p['name']} -> {on}")
    return ok(msg=f"{p['name']}: publishing {'allowed' if on else 'not allowed'}")


# --------------------------------------------------------------------------- admin: catalog manager
def source_items(source):
    """Raw items of a catalog as [{key, name, desc, cat, icon, logo, custom}] (before overrides)."""
    if source == "installer":
        from modules import installer
        return [{"key": a["id"], "name": a["name"], "desc": a["desc"], "cat": a["cat"], "icon": a.get("icon", ""),
                 "logo": a.get("logo", "")} for a in installer.CATALOG]
    if source == "appstore":
        from modules import appstore
        return [{"key": a["key"], "name": a["name"], "desc": a["desc"], "cat": a["cat"], "icon": "", "logo": a["key"],
                 "custom": bool(a.get("custom"))} for a in appstore.all_items()]
    if source == "docker":
        from modules import docker
        return [{"key": t["key"], "name": t["name"], "desc": t["desc"], "cat": "Docker", "icon": t["icon"], "logo": "",
                 "custom": bool(t.get("custom"))} for t in docker.all_templates()]
    out = []
    for a in query("SELECT * FROM market_apps WHERE live_version_id>0 ORDER BY id"):
        v = query("SELECT * FROM market_versions WHERE id=?", (a["live_version_id"],), one=True)
        if v:
            owner = core.user_by_id(a["owner_id"]) if a["owner_id"] else None
            out.append({"key": str(a["id"]), "name": v["name"], "desc": v["summary"], "cat": v["category"],
                        "icon": v["icon"], "logo": "", "color": v["color"], "unpublished": bool(a["unpublished"]),
                        "publisher": owner["username"] if owner else "admin"})
    return out


def builtin_categories(source):
    if source == "installer":
        from modules import installer
        return list(installer.CATEGORIES)
    if source == "appstore":
        from modules import appstore
        return list(dict.fromkeys(a["cat"] for a in appstore.CATALOG))
    if source == "docker":
        return ["Docker"]
    return list(MARKET_CATEGORIES)


def all_categories(source):
    return builtin_categories(source) + [c for c in custom_categories(source) if c not in builtin_categories(source)]


@bp.get("/admin/catalog")
def admin_catalog():
    core.admin_only()
    out = {}
    for s in SOURCES:
        ovs = overrides(s)
        items = []
        for i, it in enumerate(source_items(s)):
            ov = ovs.get(str(it["key"]))
            items.append(it | {"key": str(it["key"]), "orig_name": it["name"], "orig_desc": it["desc"], "orig_cat": it["cat"],
                               "orig_icon": it["icon"], "overridden": bool(ov),
                               "enabled": bool(ov["enabled"]) if ov else True, "featured": bool(ov and ov["featured"]),
                               "o_name": ov["name"] if ov else "", "o_desc": ov["descr"] if ov else "",
                               "o_cat": ov["category"] if ov else "", "o_icon": ov["icon"] if ov else "",
                               "o_color": ov["color"] if ov else "", "sort": ov["sort"] if ov else 0,
                               "plans": [int(p) for p in ov["plans"].split(",") if p] if ov and ov["plans"] else [],
                               "_i": i})
        items.sort(key=lambda x: (not x["featured"], x["sort"], x["_i"]))
        for x in items:
            x.pop("_i")
        out[s] = items
    cats = {s: {"builtin": builtin_categories(s),
                "custom": query("SELECT id, name, sort FROM catalog_categories WHERE source=? ORDER BY sort, name", (s,))}
            for s in SOURCES}
    return ok({"sources": out, "labels": SOURCE_LABEL, "plans": query("SELECT id, name, allow_publish FROM plans ORDER BY id"),
               "categories": cats, "icons": ICONS})


@bp.post("/admin/override")
def admin_override():
    core.admin_only()
    d = core.json_body(request)
    src = d.get("source")
    check(src in SOURCES, "Unknown catalog")
    key = str(d.get("key") or "")
    check(any(str(i["key"]) == key for i in source_items(src)), "Unknown item")
    name = text(d.get("name"), 80, "Display name")
    desc = text(d.get("desc"), 300, "Description")
    cat = text(d.get("cat"), 40, "Category")
    check(not cat or cat in all_categories(src), "Choose an existing category (add custom ones in Categories)")
    icon = str(d.get("icon") or "")
    check(not icon or icon in ICONS, "Unknown icon")
    color = str(d.get("color") or "")
    check(not color or COLOR_RE.match(color), "Colour must be #rrggbb")
    plans = d.get("plans") or []
    check(isinstance(plans, list), "Invalid plans")
    valid_plans = {r["id"] for r in query("SELECT id FROM plans")}
    pl = sorted({int(p) for p in plans if str(p).isdigit() and int(p) in valid_plans})
    sort = as_int(d.get("sort"), -1000, 1000, "Sort order")
    execute("INSERT INTO catalog_overrides(source,item_key,enabled,featured,name,descr,category,icon,color,plans,sort,updated) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source,item_key) DO UPDATE SET enabled=excluded.enabled, "
            "featured=excluded.featured, name=excluded.name, descr=excluded.descr, category=excluded.category, "
            "icon=excluded.icon, color=excluded.color, plans=excluded.plans, sort=excluded.sort, updated=excluded.updated",
            (src, key, 1 if as_bool(d.get("enabled", True)) else 0, 1 if as_bool(d.get("featured")) else 0, name, desc,
             cat, icon, color, ",".join(map(str, pl)), sort, int(time.time())))
    oplog("catalog_override", f"{src}/{key}")
    return ok(msg="Saved")


@bp.post("/admin/override/reset")
def admin_override_reset():
    core.admin_only()
    d = core.json_body(request)
    check(d.get("source") in SOURCES, "Unknown catalog")
    execute("DELETE FROM catalog_overrides WHERE source=? AND item_key=?", (d["source"], str(d.get("key") or "")))
    return ok(msg="Reset to defaults")


@bp.post("/admin/categories")
def admin_add_category():
    core.admin_only()
    d = core.json_body(request)
    src = d.get("source")
    check(src in SOURCES, "Unknown catalog")
    name = text(d.get("name"), 40, "Category name", required=True)
    check(re.match(r"^[A-Za-z0-9][A-Za-z0-9 &/+.,()-]{0,39}$", name), "Category: letters, digits, spaces and & / + . , ( ) -")
    check(name not in all_categories(src), "That category already exists")
    execute("INSERT INTO catalog_categories(source,name,sort,created) VALUES(?,?,?,?)",
            (src, name, as_int(d.get("sort"), -1000, 1000, "Sort order"), int(time.time())))
    return ok(msg="Category added")


@bp.post("/admin/categories/<int:cid>/delete")
def admin_del_category(cid):
    core.admin_only()
    c = query("SELECT * FROM catalog_categories WHERE id=?", (cid,), one=True)
    check(c, "Category not found")
    execute("DELETE FROM catalog_categories WHERE id=?", (cid,))
    execute("UPDATE catalog_overrides SET category='' WHERE source=? AND category=?", (c["source"], c["name"]))
    if c["source"] == "market":
        execute("UPDATE market_versions SET category='Other' WHERE category=?", (c["name"],))
    return ok(msg="Category removed")


# custom server software ----------------------------------------------------------------------
@bp.get("/admin/software")
def admin_software():
    core.admin_only()
    from modules import appstore
    return ok({"software": query("SELECT * FROM custom_software ORDER BY name"),
               "docker": [dict(r, ports=json.loads(r["ports"] or "[]")) for r in query("SELECT * FROM custom_docker ORDER BY name")],
               "appstore_categories": all_categories("appstore"), "icons": ICONS,
               "builtin_keys": [a["key"] for a in appstore.CATALOG]})


@bp.post("/admin/software")
def admin_save_software():
    core.admin_only()
    d = core.json_body(request)
    sid = as_int(d.get("id"), 0, 10**9, "id")
    slug = str(d.get("slug") or "").strip().lower()
    check(SLUG_RE.match(slug), "Key: 3-40 lowercase letters, digits and dashes")
    check(not query("SELECT id FROM custom_software WHERE slug=? AND id<>?", (slug, sid), one=True), "That key is already used")
    name = text(d.get("name"), 60, "Name", required=True)
    desc = text(d.get("desc"), 300, "Description")
    cat = text(d.get("cat"), 40, "Category") or "Tools"
    check(cat in all_categories("appstore"), "Choose an existing category")
    detect = text(d.get("detect"), 250, "Detect path", required=True)
    check(DETECT_RE.match(detect) and ".." not in detect, "Detect path: an absolute path like /usr/bin/tool")
    install = str(d.get("install") or "").replace("\r\n", "\n").strip()
    uninstall = str(d.get("uninstall") or "").replace("\r\n", "\n").strip()
    check(install, "Enter the install commands")
    for s, w in ((install, "Install"), (uninstall, "Uninstall")):
        check(len(s) <= 20000 and "\x00" not in s, f"{w} script is too long (max 20000 characters)")
    check(d.get("confirm_root") in (True, 1, "1", "on", "true"),
          "Confirm that you understand these commands run as root on the server")
    now = int(time.time())
    if sid:
        check(query("SELECT id FROM custom_software WHERE id=?", (sid,), one=True), "Not found")
        old = query("SELECT slug FROM custom_software WHERE id=?", (sid,), one=True)["slug"]
        execute("UPDATE custom_software SET slug=?, name=?, descr=?, category=?, detect=?, install=?, uninstall=?, updated=? "
                "WHERE id=?", (slug, name, desc, cat, detect, install, uninstall, now, sid))
        if old != slug:
            execute("UPDATE catalog_overrides SET item_key=? WHERE source='appstore' AND item_key=?", ("custom-" + slug, "custom-" + old))
    else:
        sid = execute("INSERT INTO custom_software(slug,name,descr,category,detect,install,uninstall,created,updated) "
                      "VALUES(?,?,?,?,?,?,?,?,?)", (slug, name, desc, cat, detect, install, uninstall, now, now))
    oplog("custom_software_save", slug)
    return ok({"id": sid}, "Saved - it now appears in the App Store")


@bp.post("/admin/software/<int:sid>/delete")
def admin_del_software(sid):
    core.admin_only()
    r = query("SELECT * FROM custom_software WHERE id=?", (sid,), one=True)
    check(r, "Not found")
    execute("DELETE FROM custom_software WHERE id=?", (sid,))
    execute("DELETE FROM catalog_overrides WHERE source='appstore' AND item_key=?", ("custom-" + r["slug"],))
    oplog("custom_software_delete", r["slug"])
    return ok(msg="Removed from the App Store (installed software is left in place)")


@bp.post("/admin/docker")
def admin_save_docker():
    core.admin_only()
    d = core.json_body(request)
    tid = as_int(d.get("id"), 0, 10**9, "id")
    slug = str(d.get("slug") or "").strip().lower()
    check(SLUG_RE.match(slug), "Key: 3-40 lowercase letters, digits and dashes")
    check(not query("SELECT id FROM custom_docker WHERE slug=? AND id<>?", (slug, tid), one=True), "That key is already used")
    name = text(d.get("name"), 60, "Name", required=True)
    desc = text(d.get("desc"), 300, "Description")
    note = text(d.get("note"), 300, "Note")
    icon = str(d.get("icon") or "box")
    check(icon in ICONS, "Unknown icon")
    ports, keys = [], set()
    for p in (d.get("ports") or [])[:6]:
        p = p if isinstance(p, dict) else {}
        k = str(p.get("key") or "").strip()
        if not k:
            continue
        check(PORT_KEY_RE.match(k) and k not in keys, f"Port key {k}: lowercase letters, digits, _ (unique)")
        keys.add(k)
        ports.append({"key": k, "label": text(p.get("label"), 40, "Port label") or k,
                      "default": as_int(p.get("default"), 1024, 65535, f"Default port of {k}")})
    check("web" in keys, "Add a port with the key 'web' (used for the URL and the optional reverse-proxy website)")
    yml = valid_compose(d.get("yml"))
    check(yml.strip(), "Paste the docker-compose.yml")
    now = int(time.time())
    if tid:
        check(query("SELECT id FROM custom_docker WHERE id=?", (tid,), one=True), "Not found")
        execute("UPDATE custom_docker SET slug=?, name=?, descr=?, icon=?, ports=?, yml=?, note=?, updated=? WHERE id=?",
                (slug, name, desc, icon, json.dumps(ports), yml, note, now, tid))
    else:
        tid = execute("INSERT INTO custom_docker(slug,name,descr,icon,ports,yml,note,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
                      (slug, name, desc, icon, json.dumps(ports), yml, note, now, now))
    oplog("custom_docker_save", slug)
    return ok({"id": tid, "warnings": [w for w in compose_warnings(yml) if "{{PORT}}" not in w]},
              "Saved - it now appears in Docker > Templates")


@bp.post("/admin/docker/<int:tid>/delete")
def admin_del_docker(tid):
    core.admin_only()
    r = query("SELECT * FROM custom_docker WHERE id=?", (tid,), one=True)
    check(r, "Not found")
    execute("DELETE FROM custom_docker WHERE id=?", (tid,))
    execute("DELETE FROM catalog_overrides WHERE source='docker' AND item_key=?", ("custom-" + r["slug"],))
    return ok(msg="Template removed (running projects are left in place)")


# --------------------------------------------------------------------------- installs
def site_owner(site):
    u = core.user_by_id(site.get("owner_id") or 0)
    return u if u and u["role"] == "customer" else None


def within(path, base):
    path, base = os.path.realpath(path), os.path.realpath(base)
    return path == base or path.startswith(base + os.sep)


def ver_tuple(v):
    try:
        return tuple(int(x) for x in str(v).split(".")[:2])
    except ValueError:
        return (0, 0)


def run_user(owner):
    return owner["username"] if owner else "www-data"


class Runner:
    """Runs publisher-provided shell strings as the site owner's Linux user (customers: inside their
    eclat-<user>.slice) or www-data for admin-owned sites. Never root."""

    def __init__(self, w, owner, home):
        self.w, self.owner, self.home = w, owner, home
        self.user = run_user(owner)

    def argv(self, cmd):
        q = shlex.quote
        full = (f"export HOME={q(self.home)} GIT_TERMINAL_PROMPT=0 COMPOSER_HOME={q(self.home + '/.composer')} "
                f"npm_config_cache={q(self.home + '/.npm')}; umask 022; {cmd}")
        inner = ["runuser", "-u", self.user, "--", "bash", "-c", full]
        if self.owner and shutil.which("systemd-run"):
            return ["systemd-run", "--quiet", "--scope", "--collect", f"--slice=eclat-{self.user}.slice", "--"] + inner
        return inner

    def sh(self, cmd, show=None, data=None, ok_fail=False, quiet=False):
        self.w("$ " + (show or cmd))
        if DEMO:
            time.sleep(0.12)
            self.w("[demo mode] simulated")
            return ""
        env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
        p = subprocess.Popen(self.argv(cmd), stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        if data is not None:
            def feed():
                try:
                    if hasattr(data, "read"):
                        shutil.copyfileobj(data, p.stdin, 1 << 20)
                    else:
                        p.stdin.write(data)
                except (BrokenPipeError, OSError):
                    pass
                finally:
                    try:
                        p.stdin.close()
                    except OSError:
                        pass
            threading.Thread(target=feed, daemon=True).start()
        out, n = [], 0
        for raw in p.stdout:
            line = raw.decode("utf-8", "replace")
            out.append(line)
            n += 1
            if not quiet and n <= 4000:
                self.w(line[:2000])
        if p.wait() != 0 and not ok_fail:
            raise PanelError(f"step failed (exit {p.returncode})")
        return "".join(out)

    def put(self, path, content, mode="600"):
        """Write a file with the user's own privileges (never follows a planted symlink as root)."""
        self.w(f"writing {path}")
        if DEMO:
            core.write_file(path, content)
            return
        self.sh(f"cat > {shlex.quote(path)} && chmod {mode} {shlex.quote(path)}", show=f"write {path}",
                data=content.encode())


def env_file(values):
    lines = ["# Written by the Eclatrecon Panel marketplace installer"]
    for k, v in values.items():
        lines.append(f'{k}="{v.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34)).replace("$", chr(92) + "$")}"')
    return "\n".join(lines) + "\n"


def fill_env(defs, given, ctx):
    """Final env values: asked values from the installer, otherwise defaults; {{PLACEHOLDERS}} filled."""
    out = {}
    given = given if isinstance(given, dict) else {}
    for e in defs:
        v = str(given.get(e["key"], e["default"]) if e["ask"] else e["default"])
        v = text(v, 1000, e["label"] or e["key"])
        if e["ask"] and not v and not e["default"]:
            raise PanelError(f"Enter a value for {e['label'] or e['key']}")
        for k, val in ctx.items():
            v = v.replace("{{" + k + "}}", str(val))
        if "{{RANDOM}}" in v:
            v = v.replace("{{RANDOM}}", secrets.token_urlsafe(24))
        out[e["key"]] = v
    return out


def create_static_site(domain, owner, typ, php):
    from modules import sites as sites_mod
    domain = core.clean_domain(domain)
    check(not query("SELECT id FROM sites WHERE domain=?", (domain,), one=True), "A website with this domain already exists")
    core.check_limit("sites", owner)
    base = core.home_of(owner) if owner else core.WWW_ROOT
    site = {"domain": domain, "aliases": "", "root": os.path.join(base, domain), "type": typ, "php": php if typ == "php" else "",
            "proxy_port": 0, "ssl": 0, "ssl_type": "", "force_https": 0, "enabled": 1, "note": "Marketplace app",
            "owner_id": owner["id"] if owner else 0}
    check(within(site["root"], base), "Invalid domain folder")
    os.makedirs(site["root"], exist_ok=True)
    core.chown_owner(site["root"], owner)
    site["id"] = execute("INSERT INTO sites(domain,aliases,root,type,php,proxy_port,ssl,ssl_type,force_https,enabled,note,"
                         "created,owner_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (domain, "", site["root"], typ, site["php"], 0, 0, "", 0, 1, site["note"], int(time.time()),
                          site["owner_id"]))
    try:
        sites_mod.write_conf(site)
    except Exception:
        execute("DELETE FROM sites WHERE id=?", (site["id"],))
        raise
    oplog("site_create", f"{domain} (marketplace)")
    return site


def create_pg(owner, base):
    from modules import dbext
    pre = (owner["username"] + "_") if owner else ""
    name = dbext.valid_ident((pre + base)[:63], "Database name")
    dbext.check_db_limit(owner)
    pw = core.gen_password()
    if not DEMO:
        check(dbext.pg_installed(), "PostgreSQL is not installed on this server")
        dbext.psql('CREATE ROLE :"u" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :\'pw\';', u=name, pw=pw)
        dbext.psql('CREATE DATABASE :"db" OWNER :"u" ENCODING \'UTF8\' TEMPLATE template0;', db=name, u=name)
        dbext.psql('REVOKE ALL ON DATABASE :"db" FROM PUBLIC;', db=name)
    did = execute("INSERT INTO pg_databases(name,username,password,owner_id,note,created) VALUES(?,?,?,?,?,?)",
                  (name, name, pw, owner["id"] if owner else 0, "Marketplace app", int(time.time())))
    return {"id": did, "name": name, "username": name, "password": pw, "host": "localhost", "port": 5432}


def make_db(kind, owner, slug):
    base = re.sub(r"[^a-z0-9]", "", slug)[:8] or "app"
    for _ in range(20):
        name = f"{base}_{secrets.token_hex(2)}"
        full = f"{owner['username']}_{name}" if owner else name
        if not query("SELECT id FROM databases WHERE name=? UNION SELECT id FROM pg_databases WHERE name=?", (full, full), one=True):
            break
    if kind == "mysql":
        from modules.databases import create_database
        db = create_database(name, name, core.gen_password(), "localhost", f"Marketplace app {slug}", owner)
        row = query("SELECT id FROM databases WHERE name=?", (db["name"],), one=True)
        return dict(db, id=row["id"] if row else 0, port=3306)
    return create_pg(owner, name)


def fetch_steps(r, ver, src, tmp):
    """Fetch the version's source into `src` as the run user."""
    q = shlex.quote
    if ver["source_type"] == "git":
        url = valid_git_url(ver["git_url"])
        ref = valid_git_ref(ver["git_ref"])
        r.sh(f"git -c protocol.allow=never -c protocol.https.allow=always -c http.followRedirects=false clone "
             f"--depth 1 --single-branch --no-recurse-submodules --branch {q(ref)} -- {q(url)} {q(src)} && rm -rf {q(src)}/.git")
        return
    path = os.path.join(SRC_DIR, ver["archive"])
    check(within(path, SRC_DIR) and os.path.isfile(path) or DEMO, "The source archive of this version is missing")
    kind = "zip" if ver["archive"].endswith(".zip") else "tar.gz"
    pkg = f"{tmp}/pkg.{kind}"
    x = f"{tmp}/x"
    if not DEMO:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        check(h.hexdigest() == ver["archive_sha"], "The source archive does not match its reviewed checksum")
        with open(path, "rb") as f:
            r.sh(f"cat > {q(pkg)}", show=f"copy {ver['archive_name']} ({ver['archive_size']} bytes, sha256 "
                                     f"{ver['archive_sha'][:16]}...)", data=f)
    else:
        r.sh(f"cat > {q(pkg)}", show=f"copy {ver['archive_name']}")
    r.sh(f"mkdir -p {q(x)} {q(src)}")
    if kind == "zip":
        r.sh(f"unzip -q {q(pkg)} -d {q(x)}")
    else:
        r.sh(f"tar -xzf {q(pkg)} -C {q(x)} --no-same-owner --no-same-permissions")
    r.sh(f"find {q(x)} -type l -delete; set -- {q(x)}/* {q(x)}/.[!.]*; d={q(x)}; n=$(ls -A {q(x)} | wc -l); "
         f"if [ \"$n\" = 1 ] && [ -d \"$1\" ]; then d=\"$1\"; fi; cp -a \"$d\"/. {q(src)}/",
         show="unpack (single top-level folder flattened, symlinks removed)")


def post_steps(r, ver, target, w):
    q = shlex.quote
    cmds = json.loads(ver["post_cmds"] or "[]")
    if cmds:
        w(f"Running {len(cmds)} post-install command(s) as {r.user}")
    for c in cmds:
        r.sh(f"cd {q(target)} && if [ -f .env ]; then set -a; . ./.env; set +a; fi; {c}", show=c)


DEFAULT_MARK = "hosted by Eclatrecon Panel"


def build_job(inst_id, app, ver, owner, ctx, update=False, rerun=False):
    """Install / update job. ctx: target, site, home, env (dict), runtime_app (row) or project data."""
    q = shlex.quote
    rt = ver["runtime"]

    def job(w):
        home = ctx["home"]
        r = Runner(w, owner, home)
        tmp = ""
        try:
            w(f"{'Updating' if update else 'Installing'} {ver['name']} {ver['version']} ({RUNTIMES[rt]}) as "
              f"{r.user if rt != 'docker' else 'root (docker compose, admin only)'}")
            if rt == "docker":
                docker_job(w, ver, ctx, update)
            else:
                target = ctx["target"]
                tbase = os.path.join(home, "tmp").replace("\\", "/") if owner else "/tmp"
                if DEMO:
                    tmp = f"{tbase}/eclat-mkt-{secrets.token_hex(4)}"
                    r.sh(f"mkdir -p {q(tbase)} && mktemp -d {q(tbase)}/eclat-mkt-XXXXXX")
                else:
                    out = r.sh(f"mkdir -p {q(tbase)} && mktemp -d {q(tbase)}/eclat-mkt-XXXXXX",
                               show="create temporary folder", quiet=True).strip().splitlines()
                    tmp = out[-1].strip() if out else ""
                    check(tmp.startswith(tbase.rstrip("/") + "/eclat-mkt-") and "\n" not in tmp and ".." not in tmp,
                          "could not create a temporary folder")
                src = f"{tmp}/src"
                fetch_steps(r, ver, src, tmp)
                r.sh(f"mkdir -p {q(target)} && cp -a {q(src)}/. {q(target)}/", show=f"copy files into {target}")
                idx = os.path.join(target, "index.html")
                if not update and os.path.isfile(idx) and not os.path.islink(idx) and DEFAULT_MARK in core.read_file(idx)[:4000]:
                    r.sh(f"rm -f {q(idx)}")
                if DEMO:
                    marker = os.path.join(target, "index.php" if rt == "php" else "index.html")
                    if not os.path.exists(marker):
                        core.write_file(marker, f"<!-- demo install of {ver['name']} {ver['version']} -->\n")
                if ctx.get("env") and not update:
                    r.put(os.path.join(target, ".env"), env_file(ctx["env"]), "600")
                elif update and ctx.get("env"):
                    w("Keeping the existing .env (new variables of this version use their defaults in the app)")
                if rt in ("node", "python"):
                    runtime_job(r, w, ver, ctx)
                if not update or rerun:
                    post_steps(r, ver, target, w)
                if rt in ("static", "php") and ctx.get("docroot_root"):
                    set_docroot(ctx["site"], ctx["docroot_root"], w)
                if rt in ("node", "python"):
                    start_runtime(ctx["runtime_app"], w)
            execute("UPDATE market_installs SET status='installed', version_id=?, version=?, updated=? WHERE id=?",
                    (ver["id"], ver["version"], int(time.time()), inst_id))
            w(f"{ver['name']} {ver['version']} {'updated' if update else 'installed'}: {ctx.get('url', '')}")
        except Exception:
            if not update:
                execute("UPDATE market_installs SET status='failed', updated=? WHERE id=?", (int(time.time()), inst_id))
            else:
                execute("UPDATE market_installs SET status='installed', updated=? WHERE id=?", (int(time.time()), inst_id))
            raise
        finally:
            if tmp and "/tmp/eclat-mkt-" in tmp.replace("\\", "/"):
                try:
                    r.sh(f"rm -rf -- {q(tmp)}", ok_fail=True, show="remove temporary folder")
                except Exception:  # noqa: BLE001
                    pass
    return job


def runtime_job(r, w, ver, ctx):
    q = shlex.quote
    app = ctx["runtime_app"]
    root = app["root"]
    from modules import runtimes
    dirs = ":".join(runtimes.path_dirs(app))
    pre = (f"export PATH={q(dirs)}:\"$PATH\"; " if dirs else "") + f"cd {q(root)} && "
    if ver["runtime"] == "node":
        r.sh(pre + "if [ -f package.json ]; then if [ -f package-lock.json ]; then npm ci; else npm install; fi && "
                   "npm run build --if-present; else echo 'no package.json - skipping npm install'; fi",
             show="npm install && npm run build --if-present")
    else:
        v = runtimes.resolve_version("python", app["version"])
        py = os.path.join(v["bin"], f"python{v['id']}") if re.match(r"^3\.\d+$", v["id"]) else "python3"
        r.sh(pre + f"{q(py)} -m venv venv && venv/bin/pip install --upgrade pip wheel && "
                   "if [ -f requirements.txt ]; then venv/bin/pip install -r requirements.txt; fi",
             show="python -m venv venv && pip install -r requirements.txt")
    r.sh(f"mkdir -p {q(root)}/logs")


def start_runtime(app, w):
    from modules import runtimes
    app = query("SELECT * FROM runtime_apps WHERE id=?", (app["id"],), one=True) or app
    runtimes.write_unit(app)
    runtimes.systemctl("enable", runtimes.unit_name(app))
    code, out = runtimes.systemctl("restart", runtimes.unit_name(app))
    if code == 0:
        execute("UPDATE runtime_apps SET state='running', enabled=1 WHERE id=?", (app["id"],))
        w(f"Started {runtimes.unit_name(app)} on port {app['port']}")
    else:
        w(f"Could not start the app: {out[-500:]}")


def set_docroot(site, new_root, w):
    from modules import sites as sites_mod
    s = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
    if not s or os.path.realpath(s["root"]) == os.path.realpath(new_root):
        return
    owner = site_owner(s)
    base = core.home_of(owner) if owner else core.WWW_ROOT
    check(within(new_root, base) and within(new_root, s["root"]), "Invalid document root")
    sites_mod.write_conf(dict(s, root=new_root))
    execute("UPDATE sites SET root=? WHERE id=?", (new_root, s["id"]))
    w(f"Website document root set to {new_root}")


def docker_job(w, ver, ctx, update):
    from modules import docker
    name = ctx["project"]
    pdir = docker.project_dir(name)
    vals = {"PORT": str(ctx["port"]), "BIND": ctx["bind"], "DOMAIN": ctx["domain_v"], "URL": ctx["url"].rstrip("/"),
            "DIR": pdir.replace("\\", "/")}
    sec_path = os.path.join(pdir, ".eclat-secrets.json")
    try:   # keep generated secrets (database passwords...) across updates
        old = json.loads(core.read_file(sec_path, "{}") or "{}") if update else {}
    except ValueError:
        old = {}
    secs = {f"S{i}": str(old.get(f"S{i}") or core.gen_password(24)) for i in range(1, 5)}
    vals.update(secs)
    yml = ver["compose"]
    for k, v in vals.items():
        yml = yml.replace("{{" + k + "}}", v)
    os.makedirs(pdir, exist_ok=True)
    core.write_file(sec_path, json.dumps(secs), 0o600)
    core.write_file(os.path.join(pdir, "docker-compose.yml"), yml, 0o600)
    if ctx.get("env") and not (update and os.path.exists(os.path.join(pdir, ".env"))):
        core.write_file(os.path.join(pdir, ".env"), env_file(ctx["env"]), 0o600)
    core.write_file(os.path.join(pdir, ".eclat.json"), json.dumps({"template": "market:" + ctx["slug"], "domain": ctx["domain"],
                                                                   "ports": {"web": ctx["port"]}, "created": int(time.time())}), 0o600)
    for step in (docker.compose_cmd(name, "pull"), docker.compose_cmd(name, "up", "-d", "--remove-orphans")):
        w(f"$ {step}")
        if DEMO:
            time.sleep(0.2)
            w("[demo mode] simulated")
            continue
        p = subprocess.Popen(["bash", "-c", step], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=core.APT_ENV)
        for line in p.stdout:
            w(line)
        check(p.wait() == 0, f"step exited with code {p.returncode}")


def is_effectively_empty(path):
    if not os.path.isdir(path):
        return True
    for f in os.listdir(path):
        if f in (".well-known", ".user.ini"):
            continue
        if f == "index.html" and DEFAULT_MARK in core.read_file(os.path.join(path, f))[:4000]:
            continue
        return False
    return True


@bp.post("/apps/<int:aid>/install")
def install(aid):
    a = view_app(aid)
    d = core.json_body(request)
    admin = core.is_admin()
    test = as_bool(d.get("test"))
    if test:
        check(is_owner(a), "Application not found")
        ver = latest_version(aid)
        check(ver, "This application has no version yet")
        missing = completeness(ver)
        check(not missing, "Complete these fields first: " + ", ".join(missing))
    else:
        check(is_public(a), "This application is not published")
        check_allowed("market", a["id"], "This application")
        ver = get_version(a["live_version_id"])
    rt = ver["runtime"]
    if rt == "docker":
        check(admin, "Docker applications can only be installed by the server administrator")
    mode = d.get("site_mode") or ("none" if rt == "docker" else "existing")
    check(mode in ("existing", "new", "none"), "Choose a website")
    ctx = {"slug": a["slug"], "env": {}}
    site, owner, target, sub = None, None, "", ""
    runtime_app = None
    project, port = "", 0
    scheme = "http"

    if rt in ("static", "php"):
        php_min = ver["php_version"]
        if mode == "existing":
            from modules.sites import get_site
            site = get_site(as_int(d.get("site_id"), 1, 10**9, "Website"))       # ownership check
            check(site["type"] != "proxy", "This website is a reverse proxy - choose a PHP or static website")
            if rt == "php":
                check(site["type"] == "php" and site.get("php"), f"{ver['name']} needs a PHP website")
                if php_min:
                    check(ver_tuple(site["php"]) >= ver_tuple(php_min),
                          f"{ver['name']} needs PHP {php_min}+; this website uses PHP {site['php']}")
            owner = site_owner(site)
        else:
            check(mode == "new", "Choose a website")
            owner = core.owner_for_new(d)
            php = ""
            if rt == "php":
                from modules.sites import php_versions
                vers = [v for v in php_versions() if not php_min or ver_tuple(v) >= ver_tuple(php_min)]
                want = str(d.get("php") or "")
                php = want if want in vers else (vers[-1] if vers else "")
                check(php, f"{ver['name']} needs PHP {php_min or ''}+ - install it from the App Store first")
            check(str(d.get("domain") or "").strip(), "Enter the new domain")
            core.clean_domain(d.get("domain"))
        sub = valid_sub(d.get("subdir"), "Subfolder")
    elif rt in ("node", "python"):
        from modules import runtimes
        if mode == "existing":
            from modules.sites import get_site
            site = get_site(as_int(d.get("site_id"), 1, 10**9, "Website"))
            owner = site_owner(site)
        else:
            owner = core.owner_for_new(d)
        if owner:
            n = query("SELECT COUNT(*) n FROM runtime_apps WHERE owner_id=?", (owner["id"],), one=True)["n"]
            check(n < runtimes.MAX_APPS_PER_CUSTOMER, f"Each hosting account can run up to {runtimes.MAX_APPS_PER_CUSTOMER} apps")
        rver = runtimes.resolve_version(rt, "")["id"]
        base_name = re.sub(r"[^a-z0-9-]", "", a["slug"])[:24].strip("-") or "app"
        name = f"{base_name}-{secrets.token_hex(2)}"
        while query("SELECT id FROM runtime_apps WHERE name=?", (name,), one=True):
            name = f"{base_name}-{secrets.token_hex(2)}"
        root = runtimes.resolve_root("", owner, name)
        port = ver["port"] if ver["port"] and 3000 <= ver["port"] <= 65535 else 0
        try:
            port = runtimes.valid_port(port) if port and not runtimes.port_in_use(port) else runtimes.free_port()
        except PanelError:
            port = runtimes.free_port()
        runtime_app = {"id": 0, "name": name, "runtime": rt, "version": rver, "root": root,
                       "command": runtimes.valid_command(ver["start_cmd"]), "port": port, "env": "[]",
                       "mode": "production", "owner_id": owner["id"] if owner else 0, "state": "stopped", "enabled": 1,
                       "created": int(time.time()), "site_id": 0}
        target = root
    else:  # docker
        from modules import docker
        docker.need_docker()
        project = str(d.get("project") or re.sub(r"[^a-z0-9_-]", "", a["slug"])[:30]).strip().lower()
        check(PROJECT_RE.match(project), "Project name: 2-32 lowercase letters, numbers, - or _")
        check(not os.path.exists(docker.project_dir(project)), f"A Docker project named {project} already exists")
        port = as_int(d.get("port") or ver["port"] or 8080, 1024, 65535, "Port")
        check(docker.port_free(port), f"Port {port} is already in use on this server")

    # ---- everything validated except DB / domain creation: build env context
    dbk = ver["db"] if rt != "docker" else "none"
    # temporary ctx for env validation before creating anything
    env_defs = json.loads(ver["env"] or "[]")
    fill_env(env_defs, d.get("env"), {})
    if mode == "new" and rt in ("static", "php"):
        core.check_limit("sites", owner)
        site = create_static_site(d.get("domain"), owner, "php" if rt == "php" else "static", php)
    if rt in ("static", "php"):
        target = os.path.join(site["root"], *sub.split("/")) if sub else site["root"]
        check(within(target, site["root"]), "Invalid subfolder")
        if owner:
            check(within(target, core.home_of(owner)), "Invalid install path")
        check(not query("SELECT id FROM market_installs WHERE path=? AND status<>'failed'", (target,), one=True)
              and not query("SELECT id FROM installs WHERE path=? AND status<>'failed'", (target,), one=True),
              "Another app is already installed in that folder")
        if not is_effectively_empty(target):
            check(as_bool(d.get("overwrite")), "The target folder is not empty. Choose another subfolder or tick "
                                                "'Overwrite existing files'.")
        scheme = "https" if site.get("ssl") else "http"
        ctx["url"] = f"{scheme}://{site['domain']}/" + (sub + "/" if sub else "")
        if ver["docroot"] and not sub:
            ctx["docroot_root"] = os.path.join(target, *ver["docroot"].split("/"))
    elif rt in ("node", "python"):
        from modules import runtimes
        opts = {"domain_mode": "site" if mode == "existing" else ("new" if str(d.get("domain") or "").strip() else "none"),
                "site_id": site["id"] if site else 0, "domain": d.get("domain"), "www": False}
        site_id = runtimes.link_domain(runtime_app, opts, owner, port)
        runtime_app["site_id"] = site_id
        site = query("SELECT * FROM sites WHERE id=?", (site_id,), one=True) if site_id else None
        ctx["url"] = f"{'https' if site and site['ssl'] else 'http'}://{site['domain']}/" if site else f"http://127.0.0.1:{port}/"
    else:
        from modules import docker
        domain = core.clean_domain(d["domain"]) if str(d.get("domain") or "").strip() else ""
        if domain:
            check(not query("SELECT id FROM sites WHERE domain=?", (domain,), one=True), f"Website {domain} already exists")
        public = as_bool(d.get("public", not domain))
        addr = docker.server_addr()
        ctx.update(project=project, port=port, bind="" if public else "127.0.0.1:", domain=domain,
                   domain_v=domain or addr, url=f"https://{domain}/" if domain else f"http://{addr}:{port}/")
        if domain:
            sid = docker.create_proxy_site(domain, port)
            site = query("SELECT * FROM sites WHERE id=?", (sid,), one=True)

    db = make_db(dbk, owner, a["slug"]) if dbk in ("mysql", "postgresql") else None
    place = {"APP_URL": ctx["url"].rstrip("/"), "DOMAIN": site["domain"] if site else "", "PORT": port}
    if db:
        place.update(DB_HOST="127.0.0.1", DB_PORT=db["port"], DB_NAME=db["name"], DB_USER=db["username"],
                     DB_PASSWORD=db["password"], DB_TYPE=dbk)
    ctx["env"] = fill_env(env_defs, d.get("env"), place)
    if db:
        for k, v in (("DB_HOST", "127.0.0.1"), ("DB_PORT", str(db["port"])), ("DB_DATABASE", db["name"]),
                     ("DB_USERNAME", db["username"]), ("DB_PASSWORD", db["password"])):
            ctx["env"].setdefault(k, v)

    if runtime_app:
        from modules import runtimes
        runtime_app["env"] = json.dumps(runtimes.valid_env([{"key": k, "value": v} for k, v in ctx["env"].items()]))
        runtime_app["id"] = execute(
            "INSERT INTO runtime_apps(name,runtime,version,root,command,port,env,mode,site_id,state,enabled,owner_id,created) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (runtime_app["name"], rt, runtime_app["version"], runtime_app["root"], runtime_app["command"], port,
             runtime_app["env"], "production", runtime_app["site_id"], "stopped", 1, runtime_app["owner_id"],
             runtime_app["created"]))
        if not owner:   # admin-owned apps run as www-data; give it the empty app folder
            os.makedirs(runtime_app["root"], exist_ok=True)
            core.chown_owner(runtime_app["root"], None)
        ctx["runtime_app"] = runtime_app
    ctx["target"] = target
    ctx["site"] = site
    ctx["home"] = core.home_of(owner) if owner else (target or "/tmp")
    if not owner and rt in ("static", "php") and not DEMO:
        os.makedirs(target, exist_ok=True)
        core.run(["chown", "www-data:www-data", target])

    now = int(time.time())
    iid = execute("INSERT INTO market_installs(app_id,version_id,version,name,owner_id,runtime,site_id,domain,path,subdir,url,"
                  "runtime_app_id,project,port,db_kind,db_id,db_name,db_user,status,created,updated) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (aid, ver["id"], ver["version"], ver["name"], owner["id"] if owner else 0, rt, site["id"] if site else 0,
                   site["domain"] if site else "", target or (docker_dir(project) if project else ""), sub, ctx["url"],
                   runtime_app["id"] if runtime_app else 0, project, port, dbk if db else "", db["id"] if db else 0,
                   db["name"] if db else "", db["username"] if db else "", "installing", now, now))
    if not test:
        execute("UPDATE market_apps SET installs=installs+1 WHERE id=?", (aid,))
    tid = core.start_task(f"Install {ver['name']} {ver['version']}" + (f" on {site['domain']}" if site else ""),
                          [build_job(iid, a, ver, owner, ctx)])
    execute("UPDATE market_installs SET task_id=? WHERE id=?", (tid, iid))
    oplog("market_install", f"{a['slug']} {ver['version']} -> {ctx['url']}")
    secret_keys = {e["key"] for e in env_defs if e.get("secret")}
    return ok({"task": tid, "id": iid, "url": ctx["url"], "db": db,
               "env": {k: ("(hidden)" if k in secret_keys else v) for k, v in ctx["env"].items() if not k.startswith("DB_")}},
              f"Installing {ver['name']}")


def docker_dir(project):
    from modules import docker
    return docker.project_dir(project)


def get_install(iid):
    return core.own(query("SELECT * FROM market_installs WHERE id=?", (iid,), one=True), "Installation")


@bp.get("/installs")
def list_installs():
    where, args = core.scope("i.owner_id")
    rows = query(f"SELECT i.*, COALESCE(u.username,'') AS owner, a.live_version_id, a.unpublished, a.slug "
                 f"FROM market_installs i LEFT JOIN users u ON u.id=i.owner_id LEFT JOIN market_apps a ON a.id=i.app_id "
                 f"WHERE {where} ORDER BY i.id DESC", args)
    for r in rows:
        live = query("SELECT version FROM market_versions WHERE id=?", (r["live_version_id"],), one=True) if r["live_version_id"] else None
        r["latest"] = live["version"] if live else ""
        r["update_available"] = bool(live and r["live_version_id"] != r["version_id"] and not r["unpublished"]
                                     and r["status"] == "installed")
        for k in ("live_version_id",):
            r.pop(k, None)
    return ok(rows)


@bp.post("/installs/<int:iid>/update")
def update_install(iid):
    inst = get_install(iid)
    check(inst["status"] == "installed", "Only finished installations can be updated")
    a = get_app(inst["app_id"])
    check(is_public(a) and a["live_version_id"] != inst["version_id"], "No update available")
    check_allowed("market", a["id"], "This application")
    ver = get_version(a["live_version_id"])
    check(ver["runtime"] == inst["runtime"], "The new version uses a different runtime - install it separately")
    if ver["runtime"] == "docker":
        core.admin_only()
    d = core.json_body(request)
    owner = core.user_by_id(inst["owner_id"]) if inst["owner_id"] else None
    owner = owner if owner and owner["role"] == "customer" else None
    site = query("SELECT * FROM sites WHERE id=?", (inst["site_id"],), one=True) if inst["site_id"] else None
    ctx = {"slug": a["slug"], "env": {}, "url": inst["url"], "site": site, "target": inst["path"],
           "home": core.home_of(owner) if owner else (inst["path"] or "/tmp")}
    if ver["runtime"] in ("static", "php"):
        check(site, "The website of this installation no longer exists")
        core.own(site, "Site")
        check(within(inst["path"], site["root"]) or within(inst["path"], core.home_of(owner) if owner else core.WWW_ROOT),
              "Invalid installation path")
    if ver["runtime"] in ("node", "python"):
        ra = query("SELECT * FROM runtime_apps WHERE id=?", (inst["runtime_app_id"],), one=True)
        check(ra, "The runtime app of this installation no longer exists")
        ctx["runtime_app"] = ra
        ctx["target"] = ra["root"]
    if ver["runtime"] == "docker":
        from modules import docker
        ctx.update(project=inst["project"], port=inst["port"], bind="", domain=inst["domain"],
                   domain_v=inst["domain"] or docker.server_addr())
    execute("UPDATE market_installs SET status='updating', updated=? WHERE id=?", (int(time.time()), iid))
    tid = core.start_task(f"Update {ver['name']} to {ver['version']}",
                          [build_job(iid, a, ver, owner, ctx, update=True, rerun=as_bool(d.get("rerun")))])
    execute("UPDATE market_installs SET task_id=? WHERE id=?", (tid, iid))
    oplog("market_update", f"{a['slug']} -> {ver['version']}")
    return ok({"task": tid}, "Update started")


@bp.post("/installs/<int:iid>/delete")
def delete_install(iid):
    inst = get_install(iid)
    d = core.json_body(request)
    owner = core.user_by_id(inst["owner_id"]) if inst["owner_id"] else None
    owner = owner if owner and owner["role"] == "customer" else None
    msg = "Installation removed"
    if inst["runtime"] in ("static", "php") and as_bool(d.get("remove_files", True)):
        site = query("SELECT * FROM sites WHERE id=?", (inst["site_id"],), one=True)
        if site and inst["path"]:
            core.own(site, "Site")
            check(within(inst["path"], site["root"]) or within(site["root"], inst["path"]), "Invalid installation path")
            check(within(inst["path"], core.home_of(owner) if owner else core.WWW_ROOT), "Invalid installation path")
            path = inst["path"]
            if DEMO:
                if os.path.isdir(path):
                    for f in os.listdir(path):
                        p = os.path.join(path, f)
                        shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
            else:
                cmd = f"find {shlex.quote(path)} -mindepth 1 -delete"
                code, out = core.run(Runner(lambda x: None, owner, core.home_of(owner) if owner else path).argv(cmd))
                check(code == 0, "Could not remove files: " + out[-500:])
    if inst["runtime"] in ("node", "python") and inst["runtime_app_id"]:
        from modules import runtimes
        ra = query("SELECT * FROM runtime_apps WHERE id=?", (inst["runtime_app_id"],), one=True)
        if ra:
            core.own(ra, "App")
            runtimes.remove_app(ra, as_bool(d.get("remove_files", True)))
            msg += " (runtime app stopped and deleted; a linked website is kept)"
    if inst["runtime"] == "docker" and inst["project"]:
        core.admin_only()
        from modules import docker
        pdir = docker.project_dir(inst["project"])
        if os.path.isdir(pdir):
            down = docker.compose_cmd(inst["project"], "down", "--remove-orphans") + (" -v" if as_bool(d.get("volumes")) else "")
            core.start_task(f"Remove Docker project {inst['project']}", [down + " || true",
                                                                         lambda w: (shutil.rmtree(pdir, ignore_errors=True), w(f"removed {pdir}"))])
    dropped = False
    if as_bool(d.get("drop_db")) and inst["db_id"]:
        if inst["db_kind"] == "mysql":
            from modules import databases
            row = query("SELECT * FROM databases WHERE id=?", (inst["db_id"],), one=True)
            if row and row["name"] == inst["db_name"]:
                databases.get_db(inst["db_id"])
                databases.delete(inst["db_id"])
                dropped = True
        elif inst["db_kind"] == "postgresql":
            row = query("SELECT * FROM pg_databases WHERE id=?", (inst["db_id"],), one=True)
            if row and row["name"] == inst["db_name"]:
                core.own(row, "Database")
                if not DEMO:
                    from modules import dbext
                    dbext.psql('DROP DATABASE IF EXISTS :"db";', db=row["name"])
                    dbext.psql('DROP ROLE IF EXISTS :"u";', u=row["username"])
                execute("DELETE FROM pg_databases WHERE id=?", (row["id"],))
                dropped = True
    execute("DELETE FROM market_installs WHERE id=?", (iid,))
    oplog("market_uninstall", f"{inst['name']} {inst['url']}")
    return ok({"db_dropped": dropped}, msg)


# --------------------------------------------------------------------------- hooks
def on_customer_delete(uid):
    """Unpublish the deleted customer's apps (installs elsewhere keep working), drop their reviews/installs."""
    now = int(time.time())
    execute("UPDATE market_apps SET unpublished=1, unpublished_by='admin', unpublish_reason='Publisher account deleted', "
            "updated=? WHERE owner_id=?", (now, uid))
    execute("UPDATE market_versions SET status='rejected', reject_reason='Publisher account deleted' "
            "WHERE status IN ('submitted','draft') AND app_id IN (SELECT id FROM market_apps WHERE owner_id=?)", (uid,))
    execute("DELETE FROM market_reviews WHERE user_id=?", (uid,))
    execute("DELETE FROM market_installs WHERE owner_id=?", (uid,))


def on_site_delete(site):
    execute("DELETE FROM market_installs WHERE site_id=? AND runtime IN ('static','php')", (site["id"],))
    execute("UPDATE market_installs SET site_id=0 WHERE site_id=?", (site["id"],))


# --------------------------------------------------------------------------- demo data
def seed_demo():
    if not DEMO or core.get_setting("market_seeded") == "1" or query("SELECT id FROM market_apps LIMIT 1", one=True):
        return
    core.set_setting("market_seeded", "1")
    cust = query("SELECT * FROM users WHERE role='customer' ORDER BY id LIMIT 1", one=True)
    cid = cust["id"] if cust else 0
    now = int(time.time())
    samples = [
        (0, "status-board", "approved", {
            "version": "2.1.0", "name": "Status Board", "summary": "A clean public status page for your services - pure HTML, no database.",
            "description": "## Status Board\n\nA fast, **static** status page you can host anywhere.\n\n- Edit `status.json` to change components\n- Dark and light themes\n- No build step, no database\n\nSee the [project page](https://github.com/eclat-samples/status-board) for screenshots.",
            "category": "Utilities", "icon": "activity", "color": "#22c55e", "license": "MIT",
            "homepage": "https://github.com/eclat-samples/status-board", "runtime": "static", "source_type": "git",
            "git_url": "https://github.com/eclat-samples/status-board.git", "git_ref": "v2.1.0"}, 214, True),
        (0, "tiny-invoice", "approved", {
            "version": "1.4.2", "name": "Tiny Invoice", "summary": "Simple invoicing for freelancers: clients, invoices, PDF export.",
            "description": "Create invoices in seconds.\n\n- Clients and products\n- PDF export and email\n- Multi-currency\n\nNeeds **PHP 8.1+** and MySQL. The installer creates the database and runs the migrations for you.",
            "category": "Productivity", "icon": "file", "color": "#f59e0b", "license": "GPL-3.0",
            "homepage": "https://github.com/eclat-samples/tiny-invoice", "runtime": "php", "php_version": "8.1",
            "db": "mysql", "docroot": "public", "source_type": "git",
            "git_url": "https://github.com/eclat-samples/tiny-invoice.git", "git_ref": "main",
            "env": json.dumps([{"key": "APP_NAME", "default": "Tiny Invoice", "label": "Company name", "ask": True, "secret": False},
                               {"key": "APP_KEY", "default": "{{RANDOM}}", "label": "App key", "ask": False, "secret": True},
                               {"key": "MAIL_FROM", "default": "", "label": "Sender email", "ask": True, "secret": False}]),
            "post_cmds": json.dumps(["composer install --no-dev --no-interaction", "php artisan migrate --force"])}, 96, False),
        (cid, "pastebin-lite", "approved", {
            "version": "0.9.3", "name": "Pastebin Lite", "summary": "Share code snippets with syntax highlighting and expiring links.",
            "description": "A tiny Node.js pastebin.\n\n- Syntax highlighting for 40 languages\n- Burn after reading\n- Stores pastes in SQLite",
            "category": "Developer tools", "icon": "code", "color": "#8b5cf6", "license": "MIT",
            "homepage": "https://github.com/eclat-samples/pastebin-lite", "runtime": "node", "source_type": "git",
            "git_url": "https://github.com/eclat-samples/pastebin-lite.git", "git_ref": "main",
            "start_cmd": "node server.js", "port": 3100,
            "env": json.dumps([{"key": "PASTE_TTL_DAYS", "default": "30", "label": "Keep pastes for (days)", "ask": True, "secret": False}])}, 41, False),
        (cid, "flask-notes", "submitted", {
            "version": "1.0.0", "name": "Flask Notes", "summary": "Markdown notes with tags and full-text search (Python / Flask).",
            "description": "Personal notes app.\n\n- Markdown editor\n- Tags and search\n- PostgreSQL storage",
            "category": "Productivity", "icon": "list", "color": "#06b6d4", "license": "BSD-3-Clause",
            "homepage": "https://github.com/eclat-samples/flask-notes", "runtime": "python", "db": "postgresql",
            "source_type": "git", "git_url": "https://github.com/eclat-samples/flask-notes.git", "git_ref": "main",
            "start_cmd": "gunicorn -w 2 -b 127.0.0.1:$PORT app:app",
            "env": json.dumps([{"key": "SECRET_KEY", "default": "{{RANDOM}}", "label": "Secret key", "ask": False, "secret": True},
                               {"key": "DATABASE_URL", "default": "postgresql://{{DB_USER}}:{{DB_PASSWORD}}@127.0.0.1/{{DB_NAME}}",
                                "label": "Database URL", "ask": False, "secret": True}]),
            "post_cmds": json.dumps(["venv/bin/flask db upgrade"])}, 0, False),
        (0, "umami-analytics", "approved", {
            "version": "2.13", "name": "Umami Analytics", "summary": "Privacy-friendly web analytics (Docker, PostgreSQL included).",
            "description": "Simple, fast, privacy-focused analytics.\n\nRuns as two containers (app + database). Log in with **admin / umami** and change the password.",
            "category": "Analytics", "icon": "spark", "color": "#ec4899", "license": "MIT",
            "homepage": "https://umami.is", "runtime": "docker", "port": 3200,
            "compose": "services:\n  app:\n    image: ghcr.io/umami-software/umami:postgresql-latest\n    restart: unless-stopped\n"
                       "    ports:\n      - \"{{BIND}}{{PORT}}:3000\"\n    environment:\n      DATABASE_URL: postgresql://umami:{{S1}}@db:5432/umami\n"
                       "      APP_SECRET: {{S2}}\n    depends_on: [db]\n  db:\n    image: postgres:16-alpine\n    restart: unless-stopped\n"
                       "    environment:\n      POSTGRES_DB: umami\n      POSTGRES_USER: umami\n      POSTGRES_PASSWORD: {{S1}}\n"
                       "    volumes:\n      - db:/var/lib/postgresql/data\nvolumes:\n  db:\n"}, 33, True),
    ]
    reviews = {"status-board": [(5, "Set up in a minute, looks great."), (4, "Nice and simple.")],
               "tiny-invoice": [(4, "Does exactly what I need for my freelance work.")],
               "pastebin-lite": [(5, "Fast and tiny.")]}
    for owner_id, slug, status, f, installs, featured in samples:
        aid = execute("INSERT INTO market_apps(owner_id,slug,installs,created,updated) VALUES(?,?,?,?,?)",
                      (owner_id, slug, installs, now - 86400 * 30, now - 86400 * 2))
        base = {"description": "", "changelog": "", "license": "", "homepage": "", "php_version": "", "docroot": "",
                "db": "none", "env": "[]", "post_cmds": "[]", "start_cmd": "", "port": 0, "compose": "",
                "git_url": "", "git_ref": "main", "source_type": "git"} | f
        vid = execute("INSERT INTO market_versions(app_id,status,created,updated,submitted,reviewed,reviewer) VALUES(?,?,?,?,?,?,?)",
                      (aid, status, now - 86400 * 20, now - 86400 * 3, now - 86400 * 3,
                       now - 86400 * 2 if status == "approved" else 0, "admin" if status == "approved" else ""))
        save_version(base | {"id": vid})
        if status == "approved":
            execute("UPDATE market_apps SET live_version_id=? WHERE id=?", (vid, aid))
        if featured:
            execute("INSERT OR REPLACE INTO catalog_overrides(source,item_key,enabled,featured,updated) VALUES('market',?,1,1,?)",
                    (str(aid), now))
        for i, (rt_, body) in enumerate(reviews.get(slug, [])):
            uid = cid if i == 0 and cid and owner_id != cid else (1000 + i)
            execute("INSERT OR IGNORE INTO market_reviews(app_id,user_id,rating,body,created,updated) VALUES(?,?,?,?,?,?)",
                    (aid, uid, rt_, body, now - 86400 * (i + 1), now - 86400 * (i + 1)))
    execute("UPDATE plans SET allow_publish=1 WHERE name IN ('Business','Pro')")


try:
    seed_demo()
except Exception as _e:  # noqa: BLE001 - demo seeding must never break the panel
    core.log.warning("marketplace demo seed failed: %s", _e)
