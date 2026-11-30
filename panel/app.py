"""Eclatrecon Panel - web hosting control panel for Linux VPS.

Run:   python app.py              (dev / demo server)
       python app.py info         (show URL, security entrance, username)
       python app.py reset        (reset admin password)
Prod:  gunicorn -k gthread --threads 64 -w 1 -b 0.0.0.0:PORT app:app
"""
import os
import sys
import time
import secrets
import socket
import re

from flask import Flask, request, session, render_template, abort, redirect, jsonify
from werkzeug.security import generate_password_hash, check_password_hash

import core
from core import ok, err, PanelError, get_setting, set_setting, query, execute, oplog

core.init_db()


def _secret_key():
    path = os.path.join(core.DATA_DIR, "secret.key")
    if not os.path.exists(path):
        core.write_file(path, secrets.token_hex(32), 0o600)
    return core.read_file(path).strip()


def bootstrap():
    """First-run defaults: admin user, port, security entrance."""
    if get_setting("port") is None:
        set_setting("port", os.environ.get("PANEL_PORT", "8888"))
    if get_setting("entry") is None:
        set_setting("entry", secrets.token_hex(4))
    if get_setting("ssl_email") is None:
        set_setting("ssl_email", "")
    if not query("SELECT id FROM users", one=True):
        user, pw = "eclat_" + secrets.token_hex(3), core.gen_password(12)
        execute("INSERT INTO users(username,pw_hash) VALUES(?,?)", (user, generate_password_hash(pw)))
        core.write_file(os.path.join(core.DATA_DIR, "default.txt"), f"username: {user}\npassword: {pw}\n", 0o600)
        print(f"\n  Default login created -> username: {user}  password: {pw}\n")
    if get_setting("totp_enabled") == "1":   # v1 stored one global 2FA secret; move it to the admin account
        execute("UPDATE users SET totp_secret=?, totp_enabled=1 WHERE role='admin'", (get_setting("totp_secret"),))
        set_setting("totp_enabled", "0")


bootstrap()

app = Flask(__name__)
app.secret_key = _secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    PERMANENT_SESSION_LIFETIME=86400,
    MAX_CONTENT_LENGTH=2 * 1024 * 1024 * 1024,  # 2 GB uploads
)

# --------------------------------------------------------------------------- blueprints
from modules import (dashboard, sites, databases, files, firewall, cron, services, appstore, settings,  # noqa: E402
                     terminal, mail, ftp, php, backups, accounts)
import totp  # noqa: E402
from flask import g  # noqa: E402
from modules import panelsec  # noqa: E402  (sessions, lockout, IP rules, security headers)

for m in (dashboard, sites, databases, files, firewall, cron, services, appstore, settings, mail, ftp, php, backups, accounts):
    app.register_blueprint(m.bp)
app.register_blueprint(sites.hook_bp)

# Feature modules: any other modules/*.py exposing `bp` is registered automatically.
# A module sets ADMIN_ONLY = True to make its whole url_prefix admin-only, or
# ADMIN_PATHS = ("/api/x/y", ...) for specific admin-only prefixes.
import importlib, pkgutil  # noqa: E402,E401
import modules as _modpkg  # noqa: E402
_CORE_MODS = {"dashboard", "sites", "databases", "files", "firewall", "cron", "services", "appstore", "settings",
              "terminal", "mail", "ftp", "php", "backups", "accounts"}
EXT_ADMIN = []
for _mi in sorted(pkgutil.iter_modules(_modpkg.__path__), key=lambda x: x.name):
    if _mi.name in _CORE_MODS or _mi.name.startswith("_"):
        continue
    _m = importlib.import_module("modules." + _mi.name)
    if hasattr(_m, "bp"):
        app.register_blueprint(_m.bp)
        if getattr(_m, "ADMIN_ONLY", False):
            EXT_ADMIN.append(_m.bp.url_prefix)
    if hasattr(_m, "hook_bp"):
        app.register_blueprint(_m.hook_bp)
    if hasattr(_m, "init_ws"):   # WebSocket routes (flask-sock)
        _m.init_ws(app)
    EXT_ADMIN.extend(getattr(_m, "ADMIN_PATHS", ()))
terminal.init(app)


# --------------------------------------------------------------------------- auth
PUBLIC_API = {"/api/auth/login", "/api/panelsec/csp-report"}
# Server-wide areas customers may never touch
ADMIN_PREFIXES = ("/api/services", "/api/firewall", "/api/apps", "/api/php", "/api/accounts/customers",
                  "/api/dashboard/processes", "/ws/terminal", "/api/backups/settings", "/api/backups/run",
                  "/api/settings/restart", "/api/settings/reboot", "/api/mail/settings")
ADMIN_PREFIXES = ADMIN_PREFIXES + tuple(EXT_ADMIN)
ADMIN_EXCEPT = re.compile(r"^/api/apps/tasks/\d+$")   # customers may read logs of their own tasks
app.config["ADMIN_PREFIXES"] = ADMIN_PREFIXES
app.config["ADMIN_EXCEPT"] = ADMIN_EXCEPT
from modules import apitokens  # noqa: E402  (API tokens: Bearer auth)
SUSPENDED_OK = {"/api/auth/me", "/api/auth/logout", "/api/accounts/me", "/api/accounts/stop-impersonate"}


def client_ip():
    # X-Real-IP is trusted only from a local reverse proxy (it is client-controlled otherwise)
    return panelsec.client_ip()


@app.before_request
def guard():
    p = request.path
    g.user = None
    if p.startswith("/hook/"):
        return None  # Git deploy webhooks authenticate with their own secret token
    if p.startswith("/api/") and apitokens.has_token(request):
        # Authorization: Bearer ecl_... -> no session, no CSRF header; scope, IP, expiry, suspension,
        # admin-only prefixes and rate limit are checked by the token module (sets g.user on success)
        return apitokens.guard_request(request)
    if session.get("uid"):
        g.user = core.user_by_id(session["uid"])
        if not g.user or not panelsec.session_valid(session, g.user):
            session.clear()
            g.user = None
    if p.startswith("/api/") or p.startswith("/ws/"):
        if p in PUBLIC_API:
            return None
        if not g.user:
            return err("Not logged in", 401)
        # CSRF: state-changing requests must carry our custom header (blocked cross-site by CORS).
        if request.method not in ("GET", "HEAD") and request.headers.get("X-Requested-With") != "EclatPanel":
            return err("Bad request origin", 403)
        if g.user["role"] != "admin":
            if g.user["status"] == "suspended" and p not in SUSPENDED_OK:
                return err("This hosting account is suspended. Please contact support.", 403)
            if p.startswith(ADMIN_PREFIXES) and not ADMIN_EXCEPT.match(p):
                return err("Only the server administrator can do this", 403)
    return None


@app.errorhandler(PanelError)
def _panel_error(e):
    return err(str(e))


@app.errorhandler(Exception)
def _any_error(e):
    from werkzeug.exceptions import HTTPException
import utils.transport
import utils.session
    if isinstance(e, HTTPException):
        return (err(e.description, e.code) if request.path.startswith("/api/") else e)
    app.logger.exception("Unhandled error on %s", request.path)
    return err(f"{type(e).__name__}: {e}", 500)


@app.post("/api/auth/login")
def login():
    ip = client_ip()
    data = core.json_body(request)
    uname = (data.get("username") or "").strip()[:64]
    blocked = panelsec.check_login_allowed(ip, uname)      # DB-backed lockout per IP + username
    if blocked:
        return err(blocked, 429)
    user = query("SELECT * FROM users WHERE username=?", (uname,), one=True)
    denied = panelsec.check_ip_access(user, ip)            # admin / customer IP allow-lists
    if denied:
        panelsec.record_login_result(ip, uname, False, "ip_not_allowed")
        oplog("login_denied_ip", f"{uname} from {ip}")
        return err(denied, 403)
    if not user or not check_password_hash(user["pw_hash"], data.get("password") or ""):
        panelsec.record_login_result(ip, uname, False, "password")
        oplog("login_failed", f"{uname} from {ip}")
        return err("Wrong username or password", 401)
    # the administrator must come through the secret security entrance; customers use the normal URL
    if user["role"] == "admin" and not session.get("entry_ok"):
        panelsec.record_login_result(ip, uname, False, "entrance")
        return err("Wrong username or password", 401)
    if user["totp_enabled"]:
        if not data.get("code"):
            return jsonify({"status": False, "need_2fa": True, "msg": "Enter your 2FA code"}), 401
        if not totp.verify(user["totp_secret"], data.get("code")):
            panelsec.record_login_result(ip, uname, False, "2fa", twofa=True)
            oplog("login_2fa_failed", f"{user['username']} from {ip}")
            return jsonify({"status": False, "need_2fa": True, "msg": "Wrong 2FA code"}), 401
    entry = session.get("entry_ok")
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    session["username"] = user["username"]
    if entry:
        session["entry_ok"] = True
    g.user = user
    info = panelsec.on_login(user, request, session)       # server-side session, history, new-IP alert
    oplog("login", f"{user['username']} from {ip}")
    return ok({"username": user["username"], "role": user["role"], "pw_expired": info["pw_expired"]})


@app.post("/api/auth/logout")
def logout():
    panelsec.on_logout(session)
    session.clear()
    return ok()


@app.after_request
def security_headers(resp):
    return panelsec.apply_security_headers(resp)


@app.get("/api/auth/me")
def me():
    u = g.user
    return ok({"username": u["username"], "role": u["role"], "status": u["status"], "id": u["id"],
               "impersonating": bool(session.get("imp_admin")), "demo": core.DEMO, "version": core.VERSION,
               "name": core.PANEL_NAME, "hostname": socket.gethostname()})


# --------------------------------------------------------------------------- pages
@app.get("/")
def index():
    if g.user:
        vdir = os.path.join(core.BASE_DIR, "static", "views")
        views_js = sorted(f for f in os.listdir(vdir) if f.endswith(".js")) if os.path.isdir(vdir) else []
        views_css = sorted(f for f in os.listdir(vdir) if f.endswith(".css")) if os.path.isdir(vdir) else []
        return render_template("index.html", demo=core.DEMO, version=core.VERSION, views_js=views_js, views_css=views_css)
    return render_template("login.html", demo=core.DEMO)


@app.get("/<entry>")
def entry(entry):
    if entry == get_setting("entry"):
        session["entry_ok"] = True
        return redirect("/")
    abort(404)


# --------------------------------------------------------------------------- CLI
def cli():
    cmd = sys.argv[1]
    if cmd == "info":
        ip = os.environ.get("PANEL_PUBLIC_IP", "YOUR_SERVER_IP")
        print(f"{core.PANEL_NAME} {core.VERSION}")
        print(f"URL:      http://{ip}:{get_setting('port')}/{get_setting('entry')}")
        print(f"Username: {query('SELECT username FROM users', one=True)['username']}")
        print("Password: run `eclat reset` to set a new one")
    elif cmd == "reset":
        pw = sys.argv[2] if len(sys.argv) > 2 else core.gen_password(12)
        execute("UPDATE users SET pw_hash=?", (generate_password_hash(pw),))
        execute("UPDATE psec_sessions SET revoked=1")      # sign everyone out
        print(f"Password reset. New password: {pw}")
    elif cmd == "backup-all":
        print(time.strftime("[%Y-%m-%d %H:%M:%S] automatic backup"))
        try:
            backups.run_all(print)
        except PanelError as e:
            print("FAILED:", e)
            sys.exit(1)
    elif cmd in ("allowlist-off", "unlock", "csp-off"):
        panelsec.cli(["clear-allowlist" if cmd == "allowlist-off" else cmd])
    elif cmd == "2fa-off":
        execute("UPDATE users SET totp_enabled=0 WHERE role='admin'")
        print("Two-factor login disabled")
    elif cmd == "getport":
        print(get_setting("port"))
    elif cmd == "default":
        print(core.read_file(os.path.join(core.DATA_DIR, "default.txt")).strip())
    elif cmd == "port":
        set_setting("port", int(sys.argv[2]))
        print(f"Port set to {sys.argv[2]} (restart panel)")
    else:
        print("usage: app.py [info|reset [password]|port N|allowlist-off|unlock|csp-off]")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli()
    else:
        port = int(get_setting("port"))
        print(f"{core.PANEL_NAME} running on http://127.0.0.1:{port}/{get_setting('entry')}"
              f"{'  [DEMO MODE]' if core.DEMO else ''}")
        app.run(host="0.0.0.0", port=port, threaded=True)
