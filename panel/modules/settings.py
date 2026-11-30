"""Panel settings, account, operation logs, restart."""
import re
import threading
import time

from flask import Blueprint, request, session
from werkzeug.security import generate_password_hash, check_password_hash

import core
from core import ok, query, execute, oplog, check, get_setting, set_setting

bp = Blueprint("settings", __name__, url_prefix="/api/settings")


@bp.get("/")
def get_all():
    u = core.me()
    base = {"username": u["username"], "email": u.get("email", ""), "role": u["role"], "version": core.VERSION,
            "demo": core.DEMO, "totp": bool(u["totp_enabled"])}
    if u["role"] != "admin":
        return ok({**base, "home": core.home_of(u)})
    return ok({**base, "port": get_setting("port"), "entry": get_setting("entry"),
               "ssl_email": get_setting("ssl_email", ""), "www_root": core.WWW_ROOT, "backup_dir": core.BACKUP_DIR})


@bp.post("/")
def save():
    core.admin_only()
    d = core.json_body(request)
    if "port" in d:
        port = int(d["port"])
        check(1000 <= port <= 65535 and port not in (3306, 6379, 8080), "Choose a port 1000-65535")
        if str(port) != get_setting("port"):
            core.run(["ufw", "allow", f"{port}/tcp"])
            set_setting("port", port)
    if "entry" in d:
        entry = str(d["entry"]).strip("/ ")
        check(re.match(r"^[A-Za-z0-9_-]{6,32}$", entry) and entry not in ("api", "static", "ws"),
              "Security entrance: 6-32 letters/numbers")
        set_setting("entry", entry)
    if "ssl_email" in d:
        email = str(d["ssl_email"]).strip()
        check(not email or re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email), "Invalid email")
        set_setting("ssl_email", email)
    oplog("settings_save", ", ".join(d.keys()))
    return ok(msg="Settings saved. Restart the panel to apply a port change.")


@bp.post("/account")
def account():
    d = core.json_body(request)
    user = query("SELECT * FROM users WHERE id=?", (session["uid"],), one=True)
    check(check_password_hash(user["pw_hash"], d.get("current", "")), "Current password is wrong")
    username = (d.get("username") or user["username"]).strip()
    if user["role"] == "customer":
        username = user["username"]   # customer usernames are their Linux user and cannot change
    check(re.match(r"^[A-Za-z0-9_.-]{3,32}$", username), "Username: 3-32 letters/numbers")
    check(not query("SELECT id FROM users WHERE username=? AND id<>?", (username, user["id"]), one=True), "Username taken")
    if "email" in d:
        email = str(d["email"]).strip()
        check(not email or re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email), "Invalid email")
        execute("UPDATE users SET email=? WHERE id=?", (email, user["id"]))
    pw = d.get("password") or ""
    if pw:
        from modules import panelsec
        e = panelsec.check_password_policy(pw, user["username"])
        check(not e, e)
        execute("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(pw), user["id"]))
        panelsec.note_password_changed(user["id"])
    execute("UPDATE users SET username=? WHERE id=?", (username, user["id"]))
    session["username"] = username
    oplog("account_update", username)
    return ok(msg="Account updated")


@bp.get("/2fa")
def twofa_status():
    import totp
    secret = totp.new_secret()
    session["pending_totp"] = secret
    return ok({"enabled": bool(core.me()["totp_enabled"]), "secret": secret,
               "uri": totp.uri(secret, session.get("username", "admin"))})


@bp.post("/2fa")
def twofa_set():
    import totp
    d = core.json_body(request)
    if d.get("enable"):
        secret = session.get("pending_totp")
        check(secret and totp.verify(secret, d.get("code")), "Code is wrong - check your phone's time and try again")
        execute("UPDATE users SET totp_secret=?, totp_enabled=1 WHERE id=?", (secret, core.me()["id"]))
        session.pop("pending_totp", None)
        oplog("2fa_enable")
        return ok(msg="Two-factor login enabled")
    check(totp.verify(core.me()["totp_secret"], d.get("code")), "Code is wrong")
    execute("UPDATE users SET totp_enabled=0 WHERE id=?", (core.me()["id"],))
    oplog("2fa_disable")
    return ok(msg="Two-factor login disabled")


@bp.get("/logs")
def logs():
    if core.is_admin():
        rows = query("SELECT l.*, COALESCE(u.username,'system') AS user FROM logs l LEFT JOIN users u ON u.id=l.user_id "
                     "ORDER BY l.id DESC LIMIT 300")
    else:
        rows = query("SELECT *, '' AS user FROM logs WHERE user_id=? ORDER BY id DESC LIMIT 300", (core.me()["id"],))
    return ok(rows)


@bp.post("/logs/clear")
def clear_logs():
    core.admin_only()
    execute("DELETE FROM logs")
    oplog("logs_clear")
    return ok(msg="Logs cleared")


@bp.post("/restart")
def restart():
    def later():
        time.sleep(1)
        core.run(["systemctl", "restart", "eclatpanel"])
    threading.Thread(target=later, daemon=True).start()
    return ok(msg="Panel restarting...")


@bp.post("/reboot")
def reboot():
    oplog("server_reboot")

    def later():
        time.sleep(1)
        core.run(["systemctl", "reboot"])
    threading.Thread(target=later, daemon=True).start()
    return ok(msg="Server rebooting...")
