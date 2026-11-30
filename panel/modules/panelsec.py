"""Panel Security: hardening of the panel itself (not the server - that is the Security Center).

* Server-side session tracking (random sid in the Flask session, hashed in psec_sessions) with idle timeout,
  absolute lifetime, "sign out other sessions" and admin "sign out this user everywhere".
* Login history (time, IP, user agent, success/fail, 2FA) per user.
* IP allow-lists for the admin login (and optionally for customers).
* Password policy (length, character classes, common-password list, expiry).
* Brute-force protection that survives restarts (DB lockout per IP and per username, exponential backoff),
  plus a fail2ban-friendly auth log + jail/filter for the panel port.
* Login alerts on a new IP (email when mail is configured, panel notification always).
* Security headers (CSP with report-only mode, X-Frame-Options, Referrer-Policy, Permissions-Policy, HSTS).
* A security audit of the panel configuration.

Hooks for app.py (see the lead's patch):
    check_login_allowed(ip, username) -> error|None     before checking the password
    check_ip_access(user, ip) -> error|None             after the user row is known
    record_login_result(ip, username, ok, reason="")    on every failed login (ok=False)
    on_login(user, request, session) -> {"pw_expired": bool}   after session["uid"] is set
    session_valid(session, user) -> bool                in guard() for every request with a uid
    on_logout(session)                                  before session.clear() in logout()
    apply_security_headers(response) -> response        @app.after_request
    client_ip(req=None)                                 X-Real-IP only trusted from a local reverse proxy

CLI escape (locked out by the allow-list):  python -m modules.panelsec clear-allowlist   (or `eclat allowlist-off`)
"""
import os
import re
import sys
import json
import time
import hashlib
import secrets
import threading
import ipaddress

from flask import Blueprint, request, session

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting, set_setting

bp = Blueprint("panelsec", __name__, url_prefix="/api/panelsec")
ADMIN_PATHS = ("/api/panelsec/admin",)

AUTH_LOG = (os.path.join(core.SERVER_DIR, "panel", "eclat-panel-auth.log") if DEMO
            else "/var/log/eclat-panel-auth.log")
F2B_DIR = os.path.join(core.SERVER_DIR, "fail2ban") if DEMO else "/etc/fail2ban"
F2B_FILTER = os.path.join(F2B_DIR, "filter.d", "eclat-panel.conf")
F2B_JAIL = os.path.join(F2B_DIR, "jail.d", "eclat-panel.local")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS psec_sessions (
    sid TEXT PRIMARY KEY, user_id INTEGER, ip TEXT DEFAULT '', ua TEXT DEFAULT '', created INTEGER,
    last_seen INTEGER, revoked INTEGER DEFAULT 0, twofa INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS psec_sessions_u ON psec_sessions(user_id);
CREATE TABLE IF NOT EXISTS psec_logins (
    id INTEGER PRIMARY KEY, time INTEGER, user_id INTEGER DEFAULT 0, username TEXT DEFAULT '', ip TEXT DEFAULT '',
    ua TEXT DEFAULT '', ok INTEGER DEFAULT 0, twofa INTEGER DEFAULT 0, reason TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS psec_logins_u ON psec_logins(user_id, id);
CREATE INDEX IF NOT EXISTS psec_logins_t ON psec_logins(time);
CREATE TABLE IF NOT EXISTS psec_lockout (
    key TEXT PRIMARY KEY, fails INTEGER DEFAULT 0, first INTEGER DEFAULT 0, level INTEGER DEFAULT 0,
    locked_until INTEGER DEFAULT 0, last INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS psec_users (user_id INTEGER PRIMARY KEY, pw_changed INTEGER DEFAULT 0, revoked_at INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS psec_csp (id INTEGER PRIMARY KEY, time INTEGER, directive TEXT, blocked TEXT, page TEXT);
""")

DEFAULTS = {
    "idle_min": 120, "max_hours": 24,                       # session limits (0 = off)
    "admin_allow": [], "customer_allow": [],                # CIDR allow-lists (empty = everyone)
    "pw_min": 10, "pw_classes": 3, "pw_common": True, "pw_expiry_days": 0,
    "login_alerts": True,
    "bf_enabled": True, "bf_max": 5, "bf_window": 15, "bf_base": 5, "bf_cap": 1440,   # minutes
    "csp_mode": "enforce",          # off | report | enforce
    "csp_strict": False,            # strict = no 'unsafe-inline' scripts (hash based)
    "hsts": True, "f2b_log": True,
}
# requests the UI makes on a timer: they do not count as "activity" for the idle timeout
POLL_PATHS = ("/api/settings/logs", "/api/dashboard/stats", "/api/accounts/me", "/api/auth/me",
              "/api/logcenter/tail", "/api/panelsec/my/ping")

COMMON = set("""123456 1234567 12345678 123456789 1234567890 12345678910 password password1 password123 passw0rd p@ssw0rd
qwerty qwerty123 qwertyuiop 1q2w3e4r 1q2w3e4r5t 1qaz2wsx zaq12wsx abc123 abcd1234 111111 000000 123123 654321 666666
121212 112233 123321 696969 iloveyou admin admin123 admin1234 administrator root toor letmein welcome welcome1
welcome123 monkey dragon master sunshine princess football baseball shadow superman michael trustno1 starwars
whatever freedom hello123 login changeme default secret secret123 test test123 testing guest ubuntu raspberry
server hosting cpanel aapanel webmaster pass1234 pa55word mypassword password12 password1234 qwe123 asdfgh asdfghjkl
zxcvbn zxcvbnm 987654321 1122334455 aa123456 a123456 a1b2c3d4 football1 baseball1 charlie access flower hottie
loveme mustang jordan23 batman 555555 7777777 88888888 99999999 ashley bailey biteme computer internet
eclatrecon eclatpanel""".split())

_lock = threading.Lock()
_conf_cache = {"t": 0, "v": None}


# --------------------------------------------------------------------------- settings
def conf():
    now = time.time()
    if _conf_cache["v"] is None or now - _conf_cache["t"] > 5:
        try:
            c = json.loads(get_setting("panelsec") or "{}")
        except ValueError:
            c = {}
        _conf_cache["v"] = {**DEFAULTS, **c}
        _conf_cache["t"] = now
    return _conf_cache["v"]


def save_conf(c):
    set_setting("panelsec", json.dumps({k: c[k] for k in DEFAULTS if k in c}))
    _conf_cache["v"] = None


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def client_ip(req=None):
    """X-Real-IP is only trusted when the connection comes from a local reverse proxy (otherwise anyone
    could send the header and bypass the allow-list and the lockout)."""
    req = req or request
    remote = req.remote_addr or ""
    fwd = (req.headers.get("X-Real-IP") or "").strip()
    if fwd and remote in ("127.0.0.1", "::1", "localhost"):
        try:
            return str(ipaddress.ip_address(fwd))
        except ValueError:
            pass
    return remote or "?"


def parse_cidrs(items):
    out = []
    for raw in items:
        s = str(raw).strip()
        if not s:
            continue
        try:
            out.append(str(ipaddress.ip_network(s, strict=False)))
        except ValueError:
            raise PanelError(f"Invalid IP address or CIDR range: {s[:60]}")
    check(len(out) <= 100, "At most 100 entries")
    return out


def ip_allowed(ip, cidrs):
    if not cidrs:
        return True
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    for c in cidrs:
        try:
            if a in ipaddress.ip_network(c, strict=False):
                return True
        except (ValueError, TypeError):
            continue
    return False


def notify_user(user_id, action, detail):
    """Panel notification (the bell reads the op log of the user)."""
    execute("INSERT INTO logs(time,action,detail,user_id) VALUES(?,?,?,?)", (int(time.time()), action, detail[:500], user_id))


# --------------------------------------------------------------------------- access rules
def check_ip_access(user, ip):
    """None when this user may use the panel from ip, else an error message."""
    if not user:
        return None
    c = conf()
    cidrs = c["admin_allow"] if user.get("role") == "admin" else c["customer_allow"]
    if not ip_allowed(ip, cidrs):
        return f"Sign-in from your IP address ({ip}) is not allowed for this account."
    return None


# --------------------------------------------------------------------------- brute force
def _lock_row(key):
    return query("SELECT * FROM psec_lockout WHERE key=?", (key,), one=True)


def check_login_allowed(ip, username):
    """None if a login attempt may proceed, else an error message (HTTP 429)."""
    c = conf()
    if not c["bf_enabled"]:
        return None
    now = int(time.time())
    keys = ["ip:" + ip]
    uname = (username or "").strip().lower()[:64]
    # a username lockout must not lock the real admin out when they come from an allow-listed address
    if uname and not (c["admin_allow"] and ip_allowed(ip, c["admin_allow"])):
        keys.append("user:" + uname)
    for k in keys:
        r = _lock_row(k)
        if r and r["locked_until"] > now:
            mins = max(1, round((r["locked_until"] - now) / 60))
            return f"Too many failed attempts. Try again in {mins} minute{'s' if mins != 1 else ''}."
    return None


def _bump(key, limit, c, now):
    r = _lock_row(key)
    if not r:
        execute("INSERT OR REPLACE INTO psec_lockout(key,fails,first,level,locked_until,last) VALUES(?,?,?,?,?,?)",
                (key, 1, now, 0, 0, now))
        r = {"key": key, "fails": 1, "first": now, "level": 0, "locked_until": 0, "last": now}
        fails, first, level = 1, now, 0
    else:
        level = r["level"] if now - (r["last"] or 0) < 86400 else 0     # backoff level decays after a quiet day
        if now - (r["first"] or 0) > c["bf_window"] * 60:
            fails, first = 1, now
        else:
            fails, first = r["fails"] + 1, r["first"]
    until = r["locked_until"] if r["locked_until"] > now else 0
    if fails >= limit:
        minutes = min(c["bf_cap"], c["bf_base"] * (2 ** min(level, 12)))
        until, level, fails, first = now + int(minutes * 60), level + 1, 0, now
    execute("UPDATE psec_lockout SET fails=?, first=?, level=?, locked_until=?, last=? WHERE key=?",
            (fails, first, level, until, now, key))
    return until


def _reset(key):
    execute("DELETE FROM psec_lockout WHERE key=?", (key,))


SAFE_NAME = re.compile(r"[^A-Za-z0-9_.@-]")


def write_auth_log(ip, username, reason):
    if not conf()["f2b_log"]:
        return
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        return
    u = SAFE_NAME.sub("?", username or "-")[:64] or "-"
    r = SAFE_NAME.sub("_", reason or "password")[:40]
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} eclat-panel[auth]: Failed login for user={u} from {ip} reason={r}\n"
    try:
        os.makedirs(os.path.dirname(AUTH_LOG), exist_ok=True)
        new = not os.path.exists(AUTH_LOG)
        with open(AUTH_LOG, "a", encoding="utf-8") as f:
            f.write(line)
        if new and not DEMO:
            os.chmod(AUTH_LOG, 0o640)
    except OSError as e:
        core.log.warning("panelsec: cannot write %s: %s", AUTH_LOG, e)


def record_login_result(ip, username, ok_, reason="", ua=None, twofa=False):
    """Call for every failed login (ok_=False). ok_=True only clears the counters (on_login does it too)."""
    c = conf()
    uname = (username or "").strip()[:64]
    now = int(time.time())
    if ok_:
        _reset("ip:" + ip)
        _reset("user:" + uname.lower())
        return
    u = query("SELECT id FROM users WHERE username=?", (uname,), one=True)
    if ua is None:
        try:
            ua = request.headers.get("User-Agent", "")
        except RuntimeError:
            ua = ""
    execute("INSERT INTO psec_logins(time,user_id,username,ip,ua,ok,twofa,reason) VALUES(?,?,?,?,?,?,?,?)",
            (now, u["id"] if u else 0, uname, ip, (ua or "")[:300], 0, 1 if twofa else 0, (reason or "password")[:40]))
    write_auth_log(ip, uname, reason)
    if c["bf_enabled"]:
        with _lock:
            _bump("ip:" + ip, c["bf_max"], c, now)
            if uname:
                _bump("user:" + uname.lower(), c["bf_max"] * 2, c, now)


# --------------------------------------------------------------------------- password policy
def check_password_policy(pw, username=None):
    """None if the password satisfies the policy, else a human readable error."""
    c = conf()
    pw = pw or ""
    if len(pw) < int(c["pw_min"]):
        return f"Password must be at least {c['pw_min']} characters"
    if len(pw) > 128:
        return "Password must be at most 128 characters"
    classes = sum(bool(re.search(p, pw)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if classes < int(c["pw_classes"]):
        return f"Password must mix at least {c['pw_classes']} of: lowercase, uppercase, digits, symbols"
    if c["pw_common"]:
        low = pw.lower()
        if low in COMMON or re.sub(r"[\d!@#$%^&*.]+$", "", low) in COMMON or len(set(pw)) <= 3:
            return "This password is too common - choose something less guessable"
    if username and len(username) >= 3 and username.lower() in pw.lower():
        return "Password must not contain the username"
    return None


def note_password_changed(user_id):
    execute("INSERT INTO psec_users(user_id,pw_changed) VALUES(?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET pw_changed=excluded.pw_changed", (user_id, int(time.time())))


def pw_changed_at(user_id):
    r = query("SELECT pw_changed FROM psec_users WHERE user_id=?", (user_id,), one=True)
    if not r or not r["pw_changed"]:
        u = core.user_by_id(user_id)
        start = (u or {}).get("created") or int(time.time())     # unknown -> account creation time
        execute("INSERT INTO psec_users(user_id,pw_changed) VALUES(?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET pw_changed=excluded.pw_changed", (user_id, start))
        return start
    return r["pw_changed"]


def password_expired(user):
    days = int(conf()["pw_expiry_days"] or 0)
    if not user or days <= 0:
        return False
    return time.time() - pw_changed_at(user["id"]) > days * 86400


# --------------------------------------------------------------------------- sessions
def _new_session(user, sess, ip, ua, twofa):
    sid = secrets.token_urlsafe(32)
    now = int(time.time())
    execute("INSERT INTO psec_sessions(sid,user_id,ip,ua,created,last_seen,twofa) VALUES(?,?,?,?,?,?,?)",
            (sha(sid), user["id"], ip, (ua or "")[:300], now, now, 1 if twofa else 0))
    sess["psid"] = sid
    return sid


def on_login(user, req, sess):
    """Call right after a successful login (session["uid"] already set)."""
    ip, ua = client_ip(req), req.headers.get("User-Agent", "")
    twofa = bool(user.get("totp_enabled"))
    _new_session(user, sess, ip, ua, twofa)
    record_login_result(ip, user["username"], True)
    seen = query("SELECT ip FROM psec_logins WHERE user_id=? AND ok=1 GROUP BY ip", (user["id"],))
    execute("INSERT INTO psec_logins(time,user_id,username,ip,ua,ok,twofa,reason) VALUES(?,?,?,?,?,?,?,?)",
            (int(time.time()), user["id"], user["username"], ip, ua[:300], 1, 1 if twofa else 0, ""))
    if conf()["login_alerts"] and seen and ip not in {r["ip"] for r in seen}:
        login_alert(user, ip, ua)
    return {"pw_expired": password_expired(user)}


def _real_user(sess, user):
    """While an admin impersonates a customer, the session belongs to the admin."""
    aid = sess.get("imp_admin")
    if aid:
        return core.user_by_id(aid) or user
    return user


def session_valid(sess, user):
    """Called by guard() on every request that has a uid. False -> the caller clears the session."""
    real = _real_user(sess, user)
    try:
        ip = client_ip()
        path = request.path
    except RuntimeError:
        ip, path = "", ""
    if ip and check_ip_access(real, ip):
        return False
    c = conf()
    now = int(time.time())
    sid = sess.get("psid")
    if not sid:
        # a session created before session tracking was installed: adopt it once, unless the user was
        # signed out everywhere since then
        flags = query("SELECT revoked_at FROM psec_users WHERE user_id=?", (real["id"],), one=True)
        if flags and flags["revoked_at"]:
            return False
        try:
            ua = request.headers.get("User-Agent", "")
        except RuntimeError:
            ua = ""
        _new_session(real, sess, ip, ua, False)
        return True
    row = query("SELECT * FROM psec_sessions WHERE sid=?", (sha(sid),), one=True)
    if not row or row["revoked"] or row["user_id"] != real["id"]:
        return False
    if c["max_hours"] and now - row["created"] > int(c["max_hours"]) * 3600:
        execute("UPDATE psec_sessions SET revoked=1 WHERE sid=?", (row["sid"],))
        return False
    if c["idle_min"] and now - row["last_seen"] > int(c["idle_min"]) * 60:
        execute("UPDATE psec_sessions SET revoked=1 WHERE sid=?", (row["sid"],))
        return False
    from flask import request as _rq
    polled = path in POLL_PATHS or _rq.headers.get("X-EC-Poll") == "1"   # widget auto-refresh is not user activity
    if not polled and now - row["last_seen"] >= 30:
        execute("UPDATE psec_sessions SET last_seen=?, ip=? WHERE sid=?", (now, ip or row["ip"], row["sid"]))
    return True


def on_logout(sess):
    sid = sess.get("psid")
    if sid:
        execute("UPDATE psec_sessions SET revoked=1 WHERE sid=?", (sha(sid),))


def revoke_user(user_id, except_sid=None):
    if except_sid:
        execute("UPDATE psec_sessions SET revoked=1 WHERE user_id=? AND sid<>?", (user_id, sha(except_sid)))
    else:
        execute("UPDATE psec_sessions SET revoked=1 WHERE user_id=?", (user_id,))
        execute("INSERT INTO psec_users(user_id,revoked_at) VALUES(?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET revoked_at=excluded.revoked_at", (user_id, int(time.time())))


def prune_sessions():
    c = conf()
    now = int(time.time())
    if c["max_hours"]:
        execute("UPDATE psec_sessions SET revoked=1 WHERE revoked=0 AND created<?", (now - int(c["max_hours"]) * 3600,))
    if c["idle_min"]:
        execute("UPDATE psec_sessions SET revoked=1 WHERE revoked=0 AND last_seen<?", (now - int(c["idle_min"]) * 60,))
    execute("DELETE FROM psec_sessions WHERE revoked=1 AND last_seen<?", (now - 30 * 86400,))


def short_ua(ua):
    ua = ua or ""
    os_ = next((n for k, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                ("Mac OS", "macOS"), ("Linux", "Linux")) if k in ua), "")
    br = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                               ("Safari/", "Safari"), ("curl/", "curl"), ("python", "Script")) if k in ua), "")
    return " on ".join(x for x in (br, os_) if x) or (ua[:40] or "Unknown")


def session_rows(where, args, current=None):
    rows = query(f"SELECT s.*, COALESCE(u.username,'?') AS username, u.role FROM psec_sessions s LEFT JOIN users u "
                 f"ON u.id=s.user_id WHERE s.revoked=0 AND {where} ORDER BY s.last_seen DESC LIMIT 300", args)
    cur = sha(current) if current else None
    c = conf()
    now = int(time.time())
    out = []
    for r in rows:
        expires = []
        if c["max_hours"]:
            expires.append(r["created"] + int(c["max_hours"]) * 3600)
        if c["idle_min"]:
            expires.append(r["last_seen"] + int(c["idle_min"]) * 60)
        exp = min(expires) if expires else 0
        if exp and exp < now:
            continue
        out.append({"id": r["sid"][:16], "user_id": r["user_id"], "username": r["username"], "role": r["role"],
                    "ip": r["ip"], "ua": r["ua"], "device": short_ua(r["ua"]), "created": r["created"],
                    "last_seen": r["last_seen"], "twofa": bool(r["twofa"]), "current": r["sid"] == cur, "expires": exp})
    return out


def _sid_by_prefix(prefix):
    check(re.match(r"^[0-9a-f]{16}$", prefix or ""), "Invalid session")
    r = query("SELECT * FROM psec_sessions WHERE sid LIKE ? AND revoked=0", (prefix + "%",), one=True)
    check(r, "Session not found")
    return r


# --------------------------------------------------------------------------- login alerts
def mail_configured():
    try:
        from modules import monitor
        mc = monitor.alert_conf()
    except Exception:  # noqa: BLE001
        return False, None
    return bool(mc.get("smtp_host") or (not DEMO and os.path.exists("/usr/sbin/sendmail"))), mc


def login_alert(user, ip, ua):
    when = time.strftime("%Y-%m-%d %H:%M:%S")
    text = f"New sign-in to {core.PANEL_NAME} as {user['username']} from a new IP address {ip} ({short_ua(ua)}) at {when}"
    notify_user(user["id"], "login_new_ip", f"{user['username']} from {ip} ({short_ua(ua)})")
    configured, mc = mail_configured()
    email = (user.get("email") or "").strip()
    if not configured or not email:
        return

    def send():
        from modules import monitor
        body = (text + "\n\nIf this was you, no action is needed. If not, sign in, open Settings > Sessions, "
                "sign out all other sessions and change your password immediately.")
        try:
            monitor.send_email(f"[{core.PANEL_NAME}] New sign-in from {ip}", body, {**mc, "email": email})
        except Exception as e:  # noqa: BLE001
            core.log.warning("panelsec: login alert email failed: %s", e)
    threading.Thread(target=send, daemon=True).start()


# --------------------------------------------------------------------------- security headers
_hash_cache = {"v": None}
INLINE_SCRIPT = re.compile(r"<script>(.*?)</script>", re.S)
INLINE_HANDLER = re.compile(r"""\son[a-z]+="([^"]*)\"""")


def _b64sha(s):
    import base64
    return "'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'"


def inline_hashes():
    """Hashes of the inline <script> blocks of the templates and inline on*= handlers used by the views."""
    if _hash_cache["v"] is None:
        scripts, handlers = set(), set()
        tdir = os.path.join(core.BASE_DIR, "templates")
        vdir = os.path.join(core.BASE_DIR, "static", "views")
        for d, ext in ((tdir, ".html"), (vdir, ".js"), (os.path.join(core.BASE_DIR, "static"), ".js")):
            if not os.path.isdir(d):
                continue
            for f in os.listdir(d):
                if not f.endswith(ext):
                    continue
                txt = core.read_file(os.path.join(d, f))
                if ext == ".html":
                    scripts.update(_b64sha(m) for m in INLINE_SCRIPT.findall(txt))
                handlers.update(_b64sha(m) for m in INLINE_HANDLER.findall(txt) if "${" not in m)
        _hash_cache["v"] = (sorted(scripts), sorted(handlers))
    return _hash_cache["v"]


def build_csp(strict, host=""):
    scripts, handlers = inline_hashes()
    script = ["'self'", "https://cdn.jsdelivr.net", "https://cdnjs.cloudflare.com"]
    if strict:
        script += scripts + (["'unsafe-hashes'"] + handlers if handlers else [])
    else:
        script.append("'unsafe-inline'")
    connect = ["'self'"]
    if host and re.match(r"^[A-Za-z0-9.\-:\[\]]+$", host):
        connect += [f"ws://{host}", f"wss://{host}"]
    parts = [
        "default-src 'self'",
        "script-src " + " ".join(script),
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://fonts.cdnfonts.com https://cdn.jsdelivr.net",
        "font-src 'self' data: https://fonts.gstatic.com https://fonts.cdnfonts.com https://cdn.jsdelivr.net",
        "img-src 'self' data: blob:",
        "connect-src " + " ".join(connect),
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "frame-src 'self'",
        "frame-ancestors 'none'",
        "form-action 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "report-uri /api/panelsec/csp-report",
    ]
    return "; ".join(parts)


def is_https(req):
    return req.is_secure or req.headers.get("X-Forwarded-Proto", "").lower() == "https"


def apply_security_headers(response):
    try:
        c = conf()
        h = response.headers
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
                                           "interest-cohort=(), browsing-topics=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if c["hsts"] and is_https(request):
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.path.startswith("/api/") and "Cache-Control" not in h:
            h["Cache-Control"] = "no-store"
        if (response.mimetype or "") == "text/html":
            host = request.host
            mode = c["csp_mode"]
            if mode == "enforce":
                h["Content-Security-Policy"] = build_csp(c["csp_strict"], host)
                if not c["csp_strict"]:   # collect what strict mode would break, without breaking anything
                    h["Content-Security-Policy-Report-Only"] = build_csp(True, host)
            elif mode == "report":
                h["Content-Security-Policy-Report-Only"] = build_csp(c["csp_strict"], host)
    except Exception as e:  # noqa: BLE001 - headers must never break a response
        core.log.warning("panelsec headers: %s", e)
    return response


_csp_rate = {"t": 0, "n": 0}


@bp.post("/csp-report")
def csp_report():
    """Browsers post violation reports here (path must be in app.py PUBLIC_API). Rate limited, capped."""
    now = int(time.time())
    if now - _csp_rate["t"] > 60:
        _csp_rate.update(t=now, n=0)
    _csp_rate["n"] += 1
    if _csp_rate["n"] > 30:
        return ok()
    try:
        raw = request.get_data(cache=False, as_text=True)[:8000]
        d = json.loads(raw or "{}")
    except ValueError:
        return ok()
    r = d.get("csp-report") or (d[0].get("body") if isinstance(d, list) and d and isinstance(d[0], dict) else {}) or {}
    directive = str(r.get("violated-directive") or r.get("effectiveDirective") or "")[:120]
    blocked = str(r.get("blocked-uri") or r.get("blockedURL") or "")[:300]
    page = str(r.get("document-uri") or r.get("documentURL") or "")[:300]
    if directive:
        execute("INSERT INTO psec_csp(time,directive,blocked,page) VALUES(?,?,?,?)", (now, directive, blocked, page))
        execute("DELETE FROM psec_csp WHERE id NOT IN (SELECT id FROM psec_csp ORDER BY id DESC LIMIT 200)")
    return ok()


# --------------------------------------------------------------------------- fail2ban jail for the panel
def f2b_filter():
    return ("# Managed by Eclatrecon Panel (Panel Security)\n[Definition]\n"
            r"failregex = ^\S+ \S+ eclat-panel\[auth\]: Failed login for user=\S* from <HOST> reason=\S*$" "\n"
            "ignoreregex =\ndatepattern = ^%%Y-%%m-%%d %%H:%%M:%%S\n")


def f2b_jail(maxretry=8, findtime=600, bantime=3600):
    port = get_setting("port") or "8888"
    return ("# Managed by Eclatrecon Panel (Panel Security)\n[eclat-panel]\nenabled = true\n"
            f"port = {int(port)}\nfilter = eclat-panel\nlogpath = {AUTH_LOG}\nbackend = auto\n"
            f"maxretry = {int(maxretry)}\nfindtime = {int(findtime)}\nbantime = {int(bantime)}\n")


def f2b_status():
    installed = os.path.exists(F2B_JAIL) and os.path.exists(F2B_FILTER)
    banned, active = [], False
    if installed and not DEMO and core.which("fail2ban-client"):
        code, out = core.run(["fail2ban-client", "status", "eclat-panel"])
        active = code == 0
        m = re.search(r"Banned IP list:\s*(.*)", out)
        banned = m.group(1).split() if m else []
    elif installed and DEMO:
        active = True
    conf_txt = core.read_file(F2B_JAIL)
    vals = {k: int(v) for k, v in re.findall(r"^(maxretry|findtime|bantime)\s*=\s*(\d+)", conf_txt, re.M)}
    return {"installed": installed, "active": active, "banned": banned, "jail": F2B_JAIL, "filter": F2B_FILTER,
            "log": AUTH_LOG, "f2b_present": DEMO or core.which("fail2ban-client"),
            "maxretry": vals.get("maxretry", 8), "findtime": vals.get("findtime", 600), "bantime": vals.get("bantime", 3600)}


# --------------------------------------------------------------------------- audit
def table_exists(name):
    return bool(query("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,), one=True))


def audit(req=None):
    c = conf()
    port = str(get_setting("port") or "")
    entry = get_setting("entry") or ""
    admins = query("SELECT id, username, totp_enabled, pw_hash, created FROM users WHERE role='admin'")
    no2fa = [a["username"] for a in admins if not a["totp_enabled"]]
    https = bool(req and is_https(req)) or os.path.exists(os.path.join(core.SSL_DIR, "panel.crt"))
    pw_ok = int(c["pw_min"]) >= 10 and int(c["pw_classes"]) >= 3 and c["pw_common"]
    now = time.time()
    old = []
    for u in query("SELECT id, username FROM users"):
        if now - pw_changed_at(u["id"]) > 180 * 86400:
            old.append(u["username"])
    default_pw = False
    dflt = core.read_file(os.path.join(core.DATA_DIR, "default.txt"))
    m = re.search(r"username:\s*(\S+)\s+password:\s*(\S+)", dflt)
    if m:
        from werkzeug.security import check_password_hash
        u = query("SELECT pw_hash FROM users WHERE username=?", (m.group(1),), one=True)
        default_pw = bool(u and check_password_hash(u["pw_hash"], m.group(2)))
    tok = None
    for t in ("apitokens", "api_tokens"):
        if table_exists(t):
            cols = {r["name"] for r in query(f"PRAGMA table_info({t})")}
            ecol = next((x for x in ("expires", "expires_at", "expiry") if x in cols), None)
            n = query(f"SELECT COUNT(*) n FROM {t}" + (f" WHERE {ecol} IS NULL OR {ecol}=0 OR {ecol}=''" if ecol else ""),
                      one=True)["n"]
            tok = (t, n, bool(ecol))
            break
    f2b = f2b_status()
    sess_ok = 0 < int(c["max_hours"] or 0) <= 24 and 0 < int(c["idle_min"] or 0) <= 240
    items = [
        {"key": "port", "label": "Panel runs on a non-default port", "ok": port not in ("8888", ""), "weight": 5,
         "detail": f"Port {port}" + (" is the well-known default scanners try first." if port == "8888" else ""), "fix": "#settings"},
        {"key": "entry", "label": "Long security entrance (12+ characters)", "ok": len(entry) >= 12, "weight": 10,
         "detail": f"The secret login path has {len(entry)} characters.", "fix": "#settings"},
        {"key": "default_pw", "label": "Initial password has been changed", "ok": not default_pw, "weight": 15,
         "detail": "The password from the installer still works." if default_pw else "The installer password no longer works.",
         "fix": "#settings"},
        {"key": "2fa", "label": "Two-factor login on every admin", "ok": not no2fa, "weight": 15,
         "detail": ("Without 2FA: " + ", ".join(no2fa)) if no2fa else "All administrators use 2FA.", "fix": "#settings"},
        {"key": "https", "label": "Panel served over HTTPS", "ok": https, "weight": 10,
         "detail": "Connection is encrypted." if https else "Passwords and session cookies travel in clear text over HTTP.",
         "fix": "#settings"},
        {"key": "allow", "label": "Admin login restricted to trusted IPs", "ok": bool(c["admin_allow"]), "weight": 10,
         "detail": (f"{len(c['admin_allow'])} allowed range(s)") if c["admin_allow"] else "The admin can sign in from anywhere.",
         "fix": "#panel-security?tab=access"},
        {"key": "bf", "label": "Brute-force lockout enabled", "ok": bool(c["bf_enabled"]), "weight": 10,
         "detail": f"Lock after {c['bf_max']} failures in {c['bf_window']} min, backoff from {c['bf_base']} min."
         if c["bf_enabled"] else "Unlimited password guesses are possible.", "fix": "#panel-security?tab=policy"},
        {"key": "f2b", "label": "Fail2ban jail for the panel", "ok": f2b["installed"], "weight": 5,
         "detail": "Repeat offenders are banned in the firewall." if f2b["installed"] else "Install the eclat-panel jail.",
         "fix": "#panel-security?tab=policy"},
        {"key": "pwpolicy", "label": "Strong password policy", "ok": pw_ok, "weight": 10,
         "detail": f"Min {c['pw_min']} chars, {c['pw_classes']} character classes, common list "
                   f"{'on' if c['pw_common'] else 'off'}.", "fix": "#panel-security?tab=policy"},
        {"key": "pwage", "label": "No passwords older than 180 days", "ok": not old, "weight": 5,
         "detail": ("Old: " + ", ".join(old[:8]) + (" ..." if len(old) > 8 else "")) if old else "All passwords are recent.",
         "fix": "#panel-security?tab=policy"},
        {"key": "sessions", "label": "Session lifetime limited", "ok": sess_ok, "weight": 5,
         "detail": f"Idle timeout {c['idle_min'] or 'off'} min, absolute {c['max_hours'] or 'unlimited'} h.",
         "fix": "#panel-security?tab=sessions"},
        {"key": "csp", "label": "Security headers enforced (CSP)", "ok": c["csp_mode"] == "enforce", "weight": 5,
         "detail": f"CSP mode: {c['csp_mode']}{' (strict)' if c['csp_strict'] else ''}.", "fix": "#panel-security?tab=headers"},
        {"key": "alerts", "label": "Login alerts on new IP addresses", "ok": bool(c["login_alerts"]), "weight": 5,
         "detail": "You are notified of sign-ins from new addresses." if c["login_alerts"] else "Off.",
         "fix": "#panel-security?tab=policy"},
    ]
    if tok:
        items.append({"key": "tokens", "label": "API tokens expire", "ok": tok[1] == 0, "weight": 5,
                      "detail": f"{tok[1]} token(s) in {tok[0]} without an expiry date." if tok[1] else "Every API token has an expiry.",
                      "fix": "#settings"})
    total = sum(i["weight"] for i in items)
    score = round(100 * sum(i["weight"] for i in items if i["ok"]) / total)
    return {"score": score, "items": items}


# --------------------------------------------------------------------------- endpoints: every user
def _int(v, lo, hi, name):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise PanelError(f"{name} must be a number")
    check(lo <= n <= hi, f"{name} must be between {lo} and {hi}")
    return n


@bp.get("/my")
def my_security():
    u = core.me()
    real = _real_user(session, u)
    logins = query("SELECT time, ip, ua, ok, twofa, reason FROM psec_logins WHERE user_id=? ORDER BY id DESC LIMIT 50",
                   (real["id"],))
    for r in logins:
        r["device"] = short_ua(r.pop("ua"))
    c = conf()
    days = int(c["pw_expiry_days"] or 0)
    changed = pw_changed_at(real["id"])
    return ok({"sessions": session_rows("s.user_id=?", (real["id"],), session.get("psid")), "logins": logins,
               "pw_expired": password_expired(real), "pw_changed": changed,
               "pw_expires": changed + days * 86400 if days else 0,
               "policy": {"min": c["pw_min"], "classes": c["pw_classes"], "common": c["pw_common"]},
               "idle_min": c["idle_min"], "max_hours": c["max_hours"], "ip": client_ip(), "username": real["username"]})


@bp.get("/my/ping")
def my_ping():
    return ok({"pw_expired": password_expired(_real_user(session, core.me()))})


@bp.post("/my/signout-others")
def signout_others():
    real = _real_user(session, core.me())
    revoke_user(real["id"], except_sid=session.get("psid") or "-")
    oplog("sessions_signout_others", real["username"])
    return ok(msg="Signed out of all other sessions")


@bp.post("/my/sessions/<sid>/revoke")
def my_revoke(sid):
    real = _real_user(session, core.me())
    r = _sid_by_prefix(sid)
    check(r["user_id"] == real["id"], "Session not found")
    execute("UPDATE psec_sessions SET revoked=1 WHERE sid=?", (r["sid"],))
    oplog("session_revoke", real["username"])
    return ok(msg="Session signed out")


@bp.post("/my/password")
def my_password():
    """Change the own password with the policy enforced (used by the expired-password prompt)."""
    from werkzeug.security import check_password_hash, generate_password_hash
    real = _real_user(session, core.me())
    check(not session.get("imp_admin"), "Stop viewing as the customer first")
    d = core.json_body(request)
    user = query("SELECT * FROM users WHERE id=?", (real["id"],), one=True)
    check(check_password_hash(user["pw_hash"], d.get("current") or ""), "Current password is wrong")
    pw = d.get("password") or ""
    check(pw != (d.get("current") or ""), "Choose a password different from the current one")
    e = check_password_policy(pw, user["username"])
    check(not e, e or "")
    execute("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(pw), user["id"]))
    note_password_changed(user["id"])
    revoke_user(user["id"], except_sid=session.get("psid") or "-")
    oplog("password_change", user["username"])
    return ok(msg="Password changed. Other sessions were signed out.")


@bp.post("/check-password")
def check_pw():
    d = core.json_body(request)
    e = check_password_policy(d.get("password") or "", d.get("username") or core.me()["username"])
    return ok({"ok": not e, "error": e or ""})


# --------------------------------------------------------------------------- endpoints: admin
def public_conf():
    c = dict(conf())
    return c


@bp.get("/admin/overview")
def admin_overview():
    core.admin_only()
    prune_sessions()
    uid = request.args.get("user_id")
    where, args = ("1=1", ())
    if uid:
        where, args = ("user_id=?", (int(uid),))
    logins = query(f"SELECT * FROM psec_logins WHERE {where} ORDER BY id DESC LIMIT 300", args)
    for r in logins:
        r["device"] = short_ua(r["ua"])
    now = int(time.time())
    locks = query("SELECT * FROM psec_lockout WHERE locked_until>? OR fails>0 ORDER BY locked_until DESC LIMIT 200", (now,))
    users = query("SELECT id, username, role, totp_enabled, email, status FROM users ORDER BY role, username")
    c = conf()
    for u in users:
        u["pw_changed"] = pw_changed_at(u["id"])
        u["sessions"] = query("SELECT COUNT(*) n FROM psec_sessions WHERE user_id=? AND revoked=0", (u["id"],), one=True)["n"]
        last = query("SELECT time, ip FROM psec_logins WHERE user_id=? AND ok=1 ORDER BY id DESC LIMIT 1", (u["id"],), one=True)
        u["last_login"] = last["time"] if last else 0
        u["last_ip"] = last["ip"] if last else ""
        u["pw_expired"] = bool(int(c["pw_expiry_days"] or 0)) and now - u["pw_changed"] > int(c["pw_expiry_days"]) * 86400
    stats = query("SELECT SUM(ok=0) failed, SUM(ok=1) good FROM psec_logins WHERE time>?", (now - 86400,), one=True)
    return ok({"conf": public_conf(), "sessions": session_rows("1=1", (), session.get("psid")), "logins": logins,
               "lockouts": locks, "users": users, "you": client_ip(), "now": now,
               "stats": {"failed24": stats["failed"] or 0, "ok24": stats["good"] or 0},
               "csp": query("SELECT * FROM psec_csp ORDER BY id DESC LIMIT 50"),
               "f2b": f2b_status(), "auth_log": AUTH_LOG, "mail": mail_configured()[0]})


@bp.post("/admin/settings")
def admin_settings():
    core.admin_only()
    d = core.json_body(request)
    c = dict(conf())
    nums = {"idle_min": (0, 1440, "Idle timeout"), "max_hours": (0, 720, "Session lifetime"),
            "pw_min": (8, 64, "Minimum length"), "pw_classes": (1, 4, "Character classes"),
            "pw_expiry_days": (0, 3650, "Password expiry"), "bf_max": (3, 50, "Attempts"),
            "bf_window": (1, 1440, "Window"), "bf_base": (1, 1440, "Lockout"), "bf_cap": (5, 10080, "Max lockout")}
    for k, (lo, hi, name) in nums.items():
        if k in d and d[k] not in ("", None):
            c[k] = _int(d[k], lo, hi, name)
    for k in ("pw_common", "login_alerts", "bf_enabled", "csp_strict", "hsts", "f2b_log"):
        if k in d:
            c[k] = bool(d[k]) and d[k] not in ("0", "false", "off")
    if "csp_mode" in d:
        check(d["csp_mode"] in ("off", "report", "enforce"), "CSP mode: off, report or enforce")
        c["csp_mode"] = d["csp_mode"]
    save_conf(c)
    oplog("panelsec_settings", ", ".join(sorted(k for k in d if k in DEFAULTS)))
    return ok(public_conf(), "Saved")


@bp.post("/admin/access")
def admin_access():
    core.admin_only()
    d = core.json_body(request)
    c = dict(conf())
    split = lambda v: v if isinstance(v, list) else re.split(r"[\s,]+", str(v or ""))  # noqa: E731
    adm = parse_cidrs(split(d.get("admin_allow", c["admin_allow"])))
    cus = parse_cidrs(split(d.get("customer_allow", c["customer_allow"])))
    ip = client_ip()
    if adm and not ip_allowed(ip, adm) and not d.get("confirm_lockout"):
        return ok({"lockout": True, "ip": ip},
                  f"Your current IP {ip} is not in the admin allow-list - saving would lock you out")
    c["admin_allow"], c["customer_allow"] = adm, cus
    save_conf(c)
    oplog("panelsec_access", f"admin: {', '.join(adm) or 'any'}; customers: {', '.join(cus) or 'any'}")
    return ok({"lockout": False, "conf": public_conf()}, "Access rules saved")


@bp.post("/admin/users/<int:uid>/signout")
def admin_signout_user(uid):
    core.admin_only()
    u = core.user_by_id(uid)
    check(u, "User not found")
    revoke_user(uid)
    oplog("sessions_signout_user", u["username"])
    return ok(msg=f"{u['username']} was signed out everywhere")


@bp.post("/admin/sessions/<sid>/revoke")
def admin_revoke(sid):
    core.admin_only()
    r = _sid_by_prefix(sid)
    execute("UPDATE psec_sessions SET revoked=1 WHERE sid=?", (r["sid"],))
    oplog("session_revoke", f"user #{r['user_id']} {r['ip']}")
    return ok(msg="Session signed out")


@bp.post("/admin/lockouts/clear")
def admin_unlock():
    core.admin_only()
    key = str(core.json_body(request).get("key") or "")
    if key:
        check(re.match(r"^(ip|user):[^\s]{1,80}$", key), "Invalid key")
        _reset(key)
    else:
        execute("DELETE FROM psec_lockout")
    oplog("panelsec_unlock", key or "all")
    return ok(msg="Unlocked")


@bp.get("/admin/audit")
def admin_audit():
    core.admin_only()
    return ok(audit(request))


@bp.post("/admin/csp/clear")
def admin_csp_clear():
    core.admin_only()
    execute("DELETE FROM psec_csp")
    return ok(msg="Cleared")


@bp.post("/admin/fail2ban")
def admin_f2b():
    core.admin_only()
    d = core.json_body(request)
    if d.get("remove"):
        for p in (F2B_JAIL, F2B_FILTER):
            if os.path.exists(p):
                os.remove(p)
        core.run(["fail2ban-client", "reload"])
        oplog("panelsec_f2b_remove")
        return ok(msg="Panel jail removed")
    maxretry = _int(d.get("maxretry") or 8, 2, 100, "Max retry")
    findtime = _int(d.get("findtime") or 600, 60, 86400, "Find time")
    bantime = _int(d.get("bantime") or 3600, 60, 31536000, "Ban time")
    if not os.path.exists(AUTH_LOG):
        core.write_file(AUTH_LOG, "", 0o640)
    core.write_file(F2B_FILTER, f2b_filter(), 0o644)
    core.write_file(F2B_JAIL, f2b_jail(maxretry, findtime, bantime), 0o644)
    if not DEMO and not core.which("fail2ban-client"):
        return ok(f2b_status(), "Jail written. Install Fail2ban in the Security Center to activate it.")
    code, out = core.run(["fail2ban-client", "reload"])
    oplog("panelsec_f2b_install", f"maxretry={maxretry}")
    if code != 0:
        return ok(f2b_status(), "Jail written, but fail2ban reload failed: " + out[:200])
    return ok(f2b_status(), "Panel jail installed and fail2ban reloaded")


# --------------------------------------------------------------------------- CLI escape hatch
def cli(argv):
    cmd = argv[0] if argv else ""
    if cmd in ("clear-allowlist", "allowlist-off"):
        c = dict(conf())
        c["admin_allow"], c["customer_allow"] = [], []
        save_conf(c)
        print("Panel IP allow-lists cleared - every IP may sign in again")
    elif cmd == "unlock":
        execute("DELETE FROM psec_lockout")
        print("All login lockouts cleared")
    elif cmd == "csp-off":
        c = dict(conf())
        c["csp_mode"] = "off"
        save_conf(c)
        print("Content-Security-Policy disabled")
    else:
        print("usage: python -m modules.panelsec [clear-allowlist|unlock|csp-off]")


if __name__ == "__main__":
    cli(sys.argv[1:])
