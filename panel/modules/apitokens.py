"""API tokens (cPanel "Manage API Tokens" style), API call log, API reference and webhooks.

Tokens look like ``ecl_<id>_<secret>``. Only an HMAC-SHA256 of the secret (keyed with a server pepper kept in
DATA_DIR/api_pepper.key) is stored, so the full token is shown exactly once, when it is created.

Every token belongs to one panel user and acts as that user (customers stay inside their own resources).
A token has an access level (``read`` = GET only, ``full``) and a list of areas (``*`` = everything the
user may use, or e.g. ``sites,dns``) that map to URL prefixes under /api/. Optional expiry and IP allow-list.
Requests are rate limited per token (in memory) and every call is written to ``api_log``.

app.py's guard() calls :func:`guard_request` (or :func:`authenticate_request` + :func:`check_token_scope`)
when a request carries ``Authorization: Bearer ecl_...``. Token requests skip the CSRF header check, never
read or write the session cookie, and cannot manage tokens, passwords, 2FA or impersonation.

Webhooks: users register an HTTPS URL + secret and pick events. :func:`emit` signs the JSON body with
HMAC-SHA256 and posts it in a background thread with retries. Private/loopback targets are refused
(DNS is resolved and every address checked, and the connection is pinned to the checked address).
"""
import os
import re
import sys
import hmac
import json
import time
import socket
import hashlib
import secrets
import ipaddress
import threading
import http.client
from urllib.parse import urlsplit
from collections import deque

from flask import Blueprint, request, g, current_app, session

import core
from core import ok, err, query, execute, check, oplog, PanelError, DEMO

bp = Blueprint("apitokens", __name__, url_prefix="/api/tokens")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, hash TEXT DEFAULT '', hint TEXT DEFAULT '',
    access TEXT DEFAULT 'read', areas TEXT DEFAULT '*', ips TEXT DEFAULT '', expires INTEGER DEFAULT 0,
    revoked INTEGER DEFAULT 0, created INTEGER, last_used INTEGER DEFAULT 0, last_ip TEXT DEFAULT '',
    uses INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS api_log (
    id INTEGER PRIMARY KEY, token_id INTEGER DEFAULT 0, user_id INTEGER DEFAULT 0, method TEXT, path TEXT,
    status INTEGER, ip TEXT, time INTEGER);
CREATE INDEX IF NOT EXISTS api_log_user ON api_log(user_id, id);
CREATE TABLE IF NOT EXISTS webhooks (
    id INTEGER PRIMARY KEY, user_id INTEGER, url TEXT, secret TEXT, events TEXT, all_owners INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1, created INTEGER, last_status INTEGER DEFAULT 0, last_time INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS webhook_log (
    id INTEGER PRIMARY KEY, hook_id INTEGER, event TEXT, status INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0,
    error TEXT DEFAULT '', time INTEGER);
""")

RATE_LIMIT = 120          # requests per token per minute
LOG_KEEP = 20000          # api_log rows kept
MAX_TOKENS = 50           # per user
MAX_HOOKS = 20            # per user
TOKEN_RE = re.compile(r"^ecl_(\d{1,10})_([0-9a-f]{48})$")

# area -> (label, URL prefixes under /api/)
AREAS = {
    "sites": ("Websites", ("/api/sites", "/api/siteext")),
    "databases": ("Databases", ("/api/databases", "/api/dbext")),
    "mail": ("Email", ("/api/mail", "/api/mailext")),
    "dns": ("DNS zones", ("/api/dns",)),
    "files": ("Files and FTP", ("/api/files", "/api/ftp")),
    "backups": ("Backups", ("/api/backups",)),
    "apps": ("Apps", ("/api/installer", "/api/runtimes", "/api/docker", "/api/apps", "/api/claudecode", "/api/myphp", "/api/sitehealth")),
    "cron": ("Cron jobs", ("/api/cron",)),
    "monitor": ("Monitoring and stats", ("/api/monitor", "/api/dashboard")),
    "account": ("Account and help", ("/api/auth/me", "/api/accounts", "/api/docs")),
    "system": ("Server administration", ("/api/services", "/api/firewall", "/api/php", "/api/secext", "/api/settings")),
}
# never reachable with a token, whatever its scope (credentials, sessions, token management)
TOKEN_BLOCKED = ("/api/tokens", "/api/auth/login", "/api/auth/logout", "/api/accounts/stop-impersonate",
                 "/api/settings/account", "/api/settings/2fa", "/api/claudecode/logout")
TOKEN_BLOCKED_RE = re.compile(r"^/api/accounts/customers/\d+/impersonate")
DEFAULT_ADMIN_PREFIXES = ("/api/services", "/api/firewall", "/api/apps", "/api/php", "/api/accounts/customers",
                          "/api/dashboard/processes", "/ws/terminal", "/api/backups/settings", "/api/backups/run",
                          "/api/settings/restart", "/api/settings/reboot", "/api/mail/settings")
DEFAULT_ADMIN_EXCEPT = re.compile(r"^/api/apps/tasks/\d+$")

EVENTS = {"site.created": "Website created", "site.deleted": "Website deleted", "ssl.issued": "SSL certificate issued",
          "backup.done": "Backup finished", "login": "Panel login", "token.created": "API token created",
          "app.installed": "App installed"}


# --------------------------------------------------------------------------- helpers
def _pepper():
    path = os.path.join(core.DATA_DIR, "api_pepper.key")
    if not os.path.exists(path):
        core.write_file(path, secrets.token_hex(32), 0o600)
    return core.read_file(path).strip().encode()


_PEPPER = _pepper()


def _hash(secret):
    return hmac.new(_PEPPER, secret.encode(), hashlib.sha256).hexdigest()


def client_ip():
    return request.headers.get("X-Real-IP") or request.remote_addr or "?"


def _under(path, prefix):
    return path == prefix or path.startswith(prefix.rstrip("/") + "/")


def admin_rules():
    """(ADMIN_PREFIXES, ADMIN_EXCEPT) from app.py: app.config if the lead's patch set it, else the app module."""
    try:
        cfg = current_app.config
        if cfg.get("ADMIN_PREFIXES"):
            return tuple(cfg["ADMIN_PREFIXES"]), cfg.get("ADMIN_EXCEPT") or DEFAULT_ADMIN_EXCEPT
    except RuntimeError:
        pass
    for name in ("app", "__main__"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "ADMIN_PREFIXES"):
            return tuple(m.ADMIN_PREFIXES), getattr(m, "ADMIN_EXCEPT", DEFAULT_ADMIN_EXCEPT)
    return DEFAULT_ADMIN_PREFIXES, DEFAULT_ADMIN_EXCEPT


def is_admin_path(path):
    prefixes, exc = admin_rules()
    return path.startswith(prefixes) and not exc.match(path)


def area_of(path):
    for key, (_, prefixes) in AREAS.items():
        if any(_under(path, p) for p in prefixes):
            return key
    return ""


def token_blocked(path):
    return any(_under(path, p) for p in TOKEN_BLOCKED) or bool(TOKEN_BLOCKED_RE.match(path))


def _parse_ips(text):
    out = []
    for part in re.split(r"[\s,]+", (text or "").strip()):
        if not part:
            continue
        try:
            out.append(str(ipaddress.ip_network(part, strict=False)))
        except ValueError:
            raise PanelError(f"Invalid IP address or range: {part}")
    check(len(out) <= 50, "At most 50 IP addresses")
    return ",".join(out)


def _ip_allowed(tok, ip):
    if not tok.get("ips"):
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for net in tok["ips"].split(","):
        try:
            if addr in ipaddress.ip_network(net, strict=False):
                return True
        except ValueError:
            continue
    return False


_rate = {}
_rate_lock = threading.Lock()


def _rate_ok(token_id):
    now = time.time()
    with _rate_lock:
        q = _rate.setdefault(token_id, deque())
        while q and now - q[0] >= 60:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            return False, int(60 - (now - q[0])) + 1
        q.append(now)
    return True, 0


def _null_session():
    """Make sure a token request never reads or refreshes a session cookie."""
    try:
        from flask.globals import request_ctx
        ctx = request_ctx._get_current_object()
        null = current_app.session_interface.make_null_session(current_app)
        if isinstance(getattr(type(ctx), "session", None), property):   # newer Flask: read-only property
            ctx._session = null
        else:
            ctx.session = null
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- authentication (called by app.py)
def bearer(req):
    h = req.headers.get("Authorization", "")
    return h[7:].strip() if h[:7].lower() == "bearer " else ""


def has_token(req):
    return bearer(req).startswith("ecl_")


def authenticate_request(req):
    """Return the user row for a valid ``Authorization: Bearer ecl_...`` token, else None.

    On failure g.api_error / g.api_status hold the reason and HTTP status. On success g.api_token is the
    token row (with ``role`` and ``username`` of its owner). Applies expiry, revocation, IP allow-list,
    suspended-customer and per-token rate-limit checks.
    """
    g.api_token, g.api_error, g.api_status, g.api_retry = None, "Invalid API token", 401, 0
    raw = bearer(req)
    ip = req.headers.get("X-Real-IP") or req.remote_addr or "?"
    m = TOKEN_RE.match(raw)
    g.api_log = {"token_id": int(m.group(1)) if m else 0, "user_id": 0, "ip": ip}
    _null_session()
    if not m:
        return None
    tok = query("SELECT t.*, u.role, u.status AS user_status, u.username FROM api_tokens t "
                "JOIN users u ON u.id=t.user_id WHERE t.id=?", (int(m.group(1)),), one=True)
    if not tok or not tok["hash"] or not hmac.compare_digest(tok["hash"], _hash(m.group(2))):
        return None
    g.api_log["user_id"] = tok["user_id"]
    if tok["revoked"]:
        g.api_error = "This API token has been revoked"
        return None
    if tok["expires"] and tok["expires"] < time.time():
        g.api_error = "This API token has expired"
        return None
    if not _ip_allowed(tok, ip):
        g.api_error, g.api_status = f"This API token may not be used from {ip}", 403
        return None
    user = core.user_by_id(tok["user_id"])
    if not user:
        return None
    if user["role"] != "admin" and user["status"] == "suspended":
        g.api_error, g.api_status = "This hosting account is suspended. Please contact support.", 403
        return None
    allowed, retry = _rate_ok(tok["id"])
    if not allowed:
        g.api_error, g.api_status, g.api_retry = f"Rate limit exceeded ({RATE_LIMIT} requests per minute)", 429, retry
        return None
    execute("UPDATE api_tokens SET last_used=?, last_ip=?, uses=uses+1 WHERE id=?", (int(time.time()), ip, tok["id"]))
    g.api_token = tok
    return user


def check_token_scope(token_row, method, path):
    """(ok, reason): may this token call METHOD PATH?"""
    if not path.startswith("/api/"):
        return False, "API tokens only work for /api/ endpoints"
    if token_blocked(path):
        return False, "This endpoint needs a normal panel login; it cannot be used with an API token"
    if token_row.get("access") != "full" and method.upper() not in ("GET", "HEAD"):
        return False, "This token is read-only"
    areas = (token_row.get("areas") or "*").split(",")
    if "*" not in areas:
        a = area_of(path)
        if not a or a not in areas:
            return False, f"This token has no access to {path} (area: {AREAS[a][0] if a else 'other'})"
    if token_row.get("role") != "admin" and is_admin_path(path):
        return False, "Only the server administrator can do this (needs a token created by an admin)"
    return True, ""


def guard_request(req):
    """Full token check for app.py's guard(). Returns None (g.user set) or an error response."""
    user = authenticate_request(req)
    if not user:
        resp = err(g.api_error, g.api_status)
        if g.get("api_retry"):
            resp[0].headers["Retry-After"] = str(g.api_retry)
        return resp
    allowed, why = check_token_scope(g.api_token, req.method, req.path)
    if not allowed:
        return err(why, 403)
    g.user = user
    return None


# --------------------------------------------------------------------------- after every request: log + webhooks
_log_count = [0]


@bp.after_app_request
def _after(resp):
    info = g.get("api_log")
    if info:
        try:
            execute("INSERT INTO api_log(token_id,user_id,method,path,status,ip,time) VALUES(?,?,?,?,?,?,?)",
                    (info["token_id"], info["user_id"], request.method, request.path[:300], resp.status_code,
                     info["ip"], int(time.time())))
            _log_count[0] += 1
            if _log_count[0] % 500 == 0:
                execute("DELETE FROM api_log WHERE id <= (SELECT MAX(id) FROM api_log) - ?", (LOG_KEEP,))
        except Exception:  # noqa: BLE001
            core.log.exception("api_log insert failed")
        resp.headers["X-RateLimit-Limit"] = str(RATE_LIMIT)
    try:
        _observe(resp)
    except Exception:  # noqa: BLE001
        core.log.exception("webhook observer failed")
    return resp


_SITE_DEL = re.compile(r"^/api/sites/(\d+)/delete$")
_SITE_SSL = re.compile(r"^/api/sites/(\d+)/ssl$")
_SITE_BAK = re.compile(r"^/api/sites/(\d+)/backup$")


@bp.before_app_request
def _before():
    # remember the site being deleted so the webhook still has its domain/owner afterwards
    if request.method == "POST":
        m = _SITE_DEL.match(request.path)
        if m:
            g._wh_site = query("SELECT id, domain, owner_id FROM sites WHERE id=?", (int(m.group(1)),), one=True)


def _observe(resp):
    """Turn successful panel actions into webhook events (works for both panel and API requests)."""
    if request.method != "POST" or resp.status_code != 200:
        return
    try:
        body = resp.get_json(silent=True) or {}
    except Exception:  # noqa: BLE001
        body = {}
    if not body.get("status"):
        return
    p = request.path
    u = g.get("user")
    if p == "/api/auth/login" and u:
        emit("login", u["id"] if u["role"] != "admin" else 0, {"username": u["username"], "ip": client_ip()})
    elif p == "/api/sites/":
        sid = (body.get("data") or {}).get("id")
        s = query("SELECT id, domain, owner_id FROM sites WHERE id=?", (sid,), one=True) if sid else None
        if s:
            emit("site.created", s["owner_id"], {"site_id": s["id"], "domain": s["domain"]})
    elif _SITE_DEL.match(p) and g.get("_wh_site"):
        s = g._wh_site
        emit("site.deleted", s["owner_id"], {"site_id": s["id"], "domain": s["domain"]})
    elif _SITE_SSL.match(p) or _SITE_BAK.match(p):
        s = query("SELECT id, domain, owner_id FROM sites WHERE id=?", (int(p.split("/")[3]),), one=True)
        if s:
            if _SITE_SSL.match(p):
                emit("ssl.issued", s["owner_id"], {"site_id": s["id"], "domain": s["domain"]})
            else:
                emit("backup.done", s["owner_id"], {"kind": "site", "site_id": s["id"], "domain": s["domain"],
                                                    "file": (body.get("data") or {}).get("file", "")})
    elif p == "/api/installer/install":
        emit("app.installed", u["id"] if u and u["role"] != "admin" else 0,
             {"app": (request.get_json(silent=True) or {}).get("app", ""), "data": body.get("data")})


# --------------------------------------------------------------------------- tokens API
def _uid():
    return core.me()["id"]


def _token_out(t):
    exp = t["expires"]
    state = "revoked" if t["revoked"] else "expired" if exp and exp < time.time() else "active"
    return {"id": t["id"], "name": t["name"], "hint": t["hint"], "access": t["access"],
            "areas": t["areas"].split(","), "ips": [x for x in t["ips"].split(",") if x], "expires": exp,
            "created": t["created"], "last_used": t["last_used"], "last_ip": t["last_ip"], "uses": t["uses"],
            "state": state, "user_id": t["user_id"], "owner": t.get("username", "")}


def _get_token(tid):
    t = query("SELECT t.*, u.username FROM api_tokens t LEFT JOIN users u ON u.id=t.user_id WHERE t.id=?", (tid,), one=True)
    if not t or (not core.is_admin() and t["user_id"] != _uid()):
        raise PanelError("Token not found")
    return t


@bp.get("/")
def list_tokens():
    """List your API tokens (admins also see customers' tokens)."""
    if core.is_admin():
        rows = query("SELECT t.*, u.username FROM api_tokens t LEFT JOIN users u ON u.id=t.user_id ORDER BY t.id DESC")
    else:
        rows = query("SELECT t.*, u.username FROM api_tokens t LEFT JOIN users u ON u.id=t.user_id "
                     "WHERE t.user_id=? ORDER BY t.id DESC", (_uid(),))
    areas = [{"key": k, "label": v[0], "prefixes": list(v[1]), "admin": k == "system"} for k, v in AREAS.items()]
    if not core.is_admin():
        areas = [a for a in areas if not a["admin"]]
    return ok({"tokens": [_token_out(t) for t in rows], "areas": areas, "rate_limit": RATE_LIMIT,
               "me": _uid(), "admin": core.is_admin()})


@bp.post("/")
def create_token():
    """Create an API token. The token is returned once and never shown again."""
    check(not session.get("imp_admin"), "API tokens can't be created while viewing the panel as a customer")
    d = core.json_body(request)
    name = (d.get("name") or "").strip()
    check(re.match(r"^[\w .\-]{1,48}$", name), "Name: 1-48 letters, numbers, spaces, dots, dashes")
    access = d.get("access", "read")
    check(access in ("read", "full"), "Access must be read or full")
    areas = d.get("areas") or ["*"]
    if isinstance(areas, str):
        areas = [a.strip() for a in areas.split(",") if a.strip()]
    check(areas == ["*"] or all(a in AREAS for a in areas), "Unknown area")
    if "system" in areas:
        check(core.is_admin(), "Only the administrator can grant server administration access")
    days = int(d.get("expires_days") or 0)
    check(0 <= days <= 3650, "Expiry must be 0 (never) to 3650 days")
    ips = _parse_ips(d.get("ips"))
    uid = _uid()
    check(query("SELECT COUNT(*) n FROM api_tokens WHERE user_id=? AND revoked=0", (uid,), one=True)["n"] < MAX_TOKENS,
          f"You can have at most {MAX_TOKENS} active tokens")
    now = int(time.time())
    tid = execute("INSERT INTO api_tokens(user_id,name,access,areas,ips,expires,created) VALUES(?,?,?,?,?,?,?)",
                  (uid, name, access, ",".join(sorted(set(areas))), ips, now + days * 86400 if days else 0, now))
    secret = secrets.token_hex(24)
    token = f"ecl_{tid}_{secret}"
    execute("UPDATE api_tokens SET hash=?, hint=? WHERE id=?", (_hash(secret), f"ecl_{tid}_{secret[:4]}…", tid))
    oplog("api_token_create", f"{name} ({access}, {','.join(areas)})")
    u = core.me()
    emit("token.created", uid if u["role"] != "admin" else 0, {"token_id": tid, "name": name, "access": access, "areas": areas})
    return ok({"id": tid, "token": token}, "Token created")


@bp.post("/<int:tid>/revoke")
def revoke_token(tid):
    """Revoke a token. Requests using it fail immediately."""
    t = _get_token(tid)
    execute("UPDATE api_tokens SET revoked=1 WHERE id=?", (tid,))
    oplog("api_token_revoke", t["name"])
    return ok(msg="Token revoked")


@bp.post("/<int:tid>/delete")
def delete_token(tid):
    """Delete a token (and stop it working)."""
    t = _get_token(tid)
    execute("DELETE FROM api_tokens WHERE id=?", (tid,))
    oplog("api_token_delete", t["name"])
    return ok(msg="Token deleted")


@bp.get("/log")
def api_log():
    """API calls made with your tokens, newest first."""
    limit = max(1, min(int(request.args.get("limit") or 200), 1000))
    where, args = ["1=1"], []
    if not core.is_admin():
        where.append("l.user_id=?")
        args.append(_uid())
    if request.args.get("token"):
        where.append("l.token_id=?")
        args.append(int(request.args["token"]))
    rows = query(f"SELECT l.*, COALESCE(t.name,'') AS token_name, COALESCE(u.username,'') AS username FROM api_log l "
                 f"LEFT JOIN api_tokens t ON t.id=l.token_id LEFT JOIN users u ON u.id=l.user_id "
                 f"WHERE {' AND '.join(where)} ORDER BY l.id DESC LIMIT ?", (*args, limit))
    return ok(rows)


@bp.post("/log/clear")
def clear_log():
    """Clear your API call log."""
    if core.is_admin():
        execute("DELETE FROM api_log")
    else:
        execute("DELETE FROM api_log WHERE user_id=?", (_uid(),))
    return ok(msg="Log cleared")


# --------------------------------------------------------------------------- API reference
_CONV = re.compile(r"<(?:[a-z_]+:)?([a-z_]+)>")


def _summary(fn, endpoint):
    doc = (getattr(fn, "__doc__", None) or "").strip()
    if doc:
        return doc.splitlines()[0].strip()
    name = endpoint.split(".")[-1].replace("_", " ").strip()
    return name[:1].upper() + name[1:]


@bp.get("/reference")
def reference():
    """API reference generated from the panel's routes (only endpoints you can use)."""
    admin = core.is_admin()
    groups = {}
    for rule in current_app.url_map.iter_rules():
        path = rule.rule
        if not path.startswith("/api/"):
            continue
        sample = _CONV.sub("1", path)
        if not admin and is_admin_path(sample):
            continue
        methods = sorted(m for m in (rule.methods or ()) if m not in ("HEAD", "OPTIONS"))
        if not methods:
            continue
        bpname = rule.endpoint.split(".")[0] if "." in rule.endpoint else "auth"
        fn = current_app.view_functions.get(rule.endpoint)
        a = area_of(sample)
        groups.setdefault(bpname, []).append({
            "path": _CONV.sub(r"{\1}", path), "methods": methods, "summary": _summary(fn, rule.endpoint),
            "params": _CONV.findall(path), "area": a, "token": not token_blocked(sample) and not path.startswith("/ws/"),
            "admin": is_admin_path(sample)})
    out = []
    for name, eps in sorted(groups.items()):
        eps.sort(key=lambda e: (e["path"], e["methods"]))
        prefix = os.path.commonprefix([e["path"] for e in eps]).rstrip("{").rstrip("/") or "/api"
        out.append({"group": name, "prefix": prefix, "endpoints": eps})
    return ok({"groups": out, "areas": {k: v[0] for k, v in AREAS.items()}, "rate_limit": RATE_LIMIT})


# --------------------------------------------------------------------------- webhooks
def _blocked_ip(ip):
    a = ipaddress.ip_address(ip)
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return not a.is_global or a.is_multicast or a.is_private or a.is_loopback or a.is_link_local or a.is_reserved


def safe_target(url):
    """Validate a webhook URL. Returns (host, port, path, ip). Raises PanelError if unsafe."""
    url = (url or "").strip()
    check(len(url) <= 500, "URL is too long")
    parts = urlsplit(url)
    check(parts.scheme == "https", "Webhook URLs must start with https://")
    check(parts.hostname and not parts.username and not parts.password, "Invalid webhook URL")
    host = parts.hostname.lower()
    check(re.match(r"^[a-z0-9.\-]+$|^[0-9a-f:]+$", host), "Invalid host name")
    try:
        port = parts.port or 443
    except ValueError:
        raise PanelError("Invalid port")
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise PanelError(f"Could not resolve {host}")
    ips = sorted({i[4][0] for i in infos})
    check(ips, f"Could not resolve {host}")
    for ip in ips:
        check(not _blocked_ip(ip), f"{host} resolves to a private or local address ({ip}); webhooks must go to a public server")
    path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
    return host, port, path, ips[0]


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS connection to an already-validated IP (stops DNS rebinding), with SNI/Host = the real host name."""

    def __init__(self, host, ip, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def sign(secret, ts, body):
    return "sha256=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def _deliver(hook, event, payload, log_id):
    body = json.dumps({"event": event, "time": int(time.time()), "data": payload}, ensure_ascii=False).encode()
    status, error = 0, ""
    for attempt, delay in enumerate((0, 10, 60), 1):
        if delay:
            time.sleep(delay)
        ts = str(int(time.time()))
        try:
            if DEMO:
                status, error = 200, "demo mode: delivery simulated"
            else:
                host, port, path, ip = safe_target(hook["url"])
                conn = _PinnedHTTPS(host, ip, port, timeout=10)
                conn.request("POST", path, body=body, headers={
                    "Content-Type": "application/json", "User-Agent": f"EclatPanel-Webhook/{core.VERSION}",
                    "X-Eclat-Event": event, "X-Eclat-Delivery": str(log_id), "X-Eclat-Timestamp": ts,
                    "X-Eclat-Signature": sign(hook["secret"], ts, body)})
                status = conn.getresponse().status
                conn.close()
                error = "" if 200 <= status < 300 else f"HTTP {status}"
        except Exception as e:  # noqa: BLE001
            status, error = 0, str(e)[:300]
        execute("UPDATE webhook_log SET status=?, attempts=?, error=? WHERE id=?", (status, attempt, error, log_id))
        if 200 <= status < 300:
            break
    execute("UPDATE webhooks SET last_status=?, last_time=? WHERE id=?", (status, int(time.time()), hook["id"]))


def emit(event, owner_id, payload):
    """Send EVENT to the webhooks of the resource owner (owner_id 0 = admin-owned) and of admins who subscribe
    to all accounts. Returns immediately; delivery happens in background threads with retries."""
    try:
        hooks = query("SELECT h.*, u.role FROM webhooks h JOIN users u ON u.id=h.user_id WHERE h.enabled=1")
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    for h in hooks:
        if event not in h["events"].split(",") and event != "ping":
            continue
        mine = (h["user_id"] == owner_id) if owner_id else (h["role"] == "admin")
        if not (mine or (h["role"] == "admin" and h["all_owners"])):
            continue
        lid = execute("INSERT INTO webhook_log(hook_id,event,time) VALUES(?,?,?)", (h["id"], event, int(time.time())))
        threading.Thread(target=_deliver, args=(h, event, dict(payload or {}, owner_id=owner_id), lid), daemon=True).start()
        n += 1
    return n


def _get_hook(hid):
    h = query("SELECT * FROM webhooks WHERE id=?", (hid,), one=True)
    if not h or h["user_id"] != _uid():
        raise PanelError("Webhook not found")
    return h


def _events(d):
    ev = d.get("events") or []
    check(isinstance(ev, list) and ev and all(e in EVENTS for e in ev), "Choose at least one event")
    return ",".join(sorted(set(ev)))


@bp.get("/webhooks")
def list_hooks():
    """List your webhooks."""
    rows = query("SELECT * FROM webhooks WHERE user_id=? ORDER BY id DESC", (_uid(),))
    for r in rows:
        r["events"] = r["events"].split(",")
        r["secret"] = r["secret"][:6] + "…"
    log = query("SELECT l.* FROM webhook_log l JOIN webhooks h ON h.id=l.hook_id WHERE h.user_id=? "
                "ORDER BY l.id DESC LIMIT 50", (_uid(),))
    return ok({"hooks": rows, "events": EVENTS, "deliveries": log, "admin": core.is_admin()})


@bp.post("/webhooks")
def create_hook():
    """Register a webhook (HTTPS URL, events). The signing secret is shown once."""
    d = core.json_body(request)
    safe_target(d.get("url"))
    uid = _uid()
    check(query("SELECT COUNT(*) n FROM webhooks WHERE user_id=?", (uid,), one=True)["n"] < MAX_HOOKS,
          f"At most {MAX_HOOKS} webhooks")
    secret = (d.get("secret") or "").strip() or secrets.token_hex(24)
    check(16 <= len(secret) <= 128 and re.match(r"^[\x21-\x7e]+$", secret), "Secret: 16-128 visible characters")
    hid = execute("INSERT INTO webhooks(user_id,url,secret,events,all_owners,created) VALUES(?,?,?,?,?,?)",
                  (uid, d["url"].strip(), secret, _events(d), 1 if d.get("all_owners") and core.is_admin() else 0,
                   int(time.time())))
    oplog("webhook_create", d["url"].strip())
    return ok({"id": hid, "secret": secret}, "Webhook added")


@bp.post("/webhooks/<int:hid>/update")
def update_hook(hid):
    """Change a webhook's events or turn it on/off."""
    h = _get_hook(hid)
    d = core.json_body(request)
    events = _events(d) if "events" in d else h["events"]
    enabled = (1 if d["enabled"] else 0) if "enabled" in d else h["enabled"]
    all_owners = (1 if d["all_owners"] and core.is_admin() else 0) if "all_owners" in d else h["all_owners"]
    execute("UPDATE webhooks SET events=?, enabled=?, all_owners=? WHERE id=?", (events, enabled, all_owners, hid))
    return ok(msg="Webhook saved")


@bp.post("/webhooks/<int:hid>/delete")
def delete_hook(hid):
    """Delete a webhook."""
    h = _get_hook(hid)
    execute("DELETE FROM webhooks WHERE id=?", (hid,))
    execute("DELETE FROM webhook_log WHERE hook_id=?", (hid,))
    oplog("webhook_delete", h["url"])
    return ok(msg="Webhook deleted")


@bp.post("/webhooks/<int:hid>/test")
def test_hook(hid):
    """Send a test 'ping' event to a webhook."""
    h = _get_hook(hid)
    safe_target(h["url"])
    lid = execute("INSERT INTO webhook_log(hook_id,event,time) VALUES(?,?,?)", (hid, "ping", int(time.time())))
    threading.Thread(target=_deliver, args=(h, "ping", {"message": "Test from Eclatrecon Panel"}, lid), daemon=True).start()
    return ok({"delivery": lid}, "Test event sent")


# --------------------------------------------------------------------------- account hooks
def on_customer_delete(uid):
    execute("DELETE FROM api_tokens WHERE user_id=?", (uid,))
    execute("DELETE FROM webhook_log WHERE hook_id IN (SELECT id FROM webhooks WHERE user_id=?)", (uid,))
    execute("DELETE FROM webhooks WHERE user_id=?", (uid,))
