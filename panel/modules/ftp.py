"""FTP accounts (Pure-FTPd virtual users, chrooted to a folder under the web root)."""
import os
import re
import time

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("ftp", __name__, url_prefix="/api/ftp")
USER_RE = re.compile(r"^[a-z0-9_]{3,32}$")


def installed():
    return DEMO or core.which("pure-pw")


def check_pw(pw):
    check(8 <= len(pw or "") <= 128 and "\n" not in pw and "\r" not in pw, "Password must be 8-128 characters")
    return pw


def home_path(h, owner=None):
    root = os.path.realpath(core.home_of(owner) if owner else core.WWW_ROOT)
    h = (h or "").strip()
    p = os.path.realpath(h if os.path.isabs(h) else os.path.join(root, h))
    check(os.path.normcase(p) == os.path.normcase(root) or
          os.path.normcase(p).startswith(os.path.normcase(root) + os.sep), f"Folder must be inside {root}")
    os.makedirs(p, exist_ok=True)
    return p


def pure(args, pw=None):
    code, out = core.run(["pure-pw"] + args, input=f"{pw}\n{pw}\n" if pw else None)
    if code != 0:
        raise PanelError("pure-pw: " + out)


@bp.get("/")
def list_users():
    where, args = core.scope()
    root = core.WWW_ROOT if core.is_admin() else core.home_of(core.me())
    return ok({"installed": bool(installed()), "users": query(f"SELECT * FROM ftp_users WHERE {where} ORDER BY id DESC", args),
               "www_root": root})


@bp.post("/")
def add_user():
    check(installed(), "Install Pure-FTPd from the App Store first")
    d = core.json_body(request)
    user = (d.get("username") or "").strip().lower()
    check(USER_RE.match(user), "Username: 3-32 lowercase letters, numbers or _")
    owner = core.owner_for_new(d)
    core.check_limit("ftp", owner)
    if owner and not user.startswith(owner["username"] + "_"):
        user = f"{owner['username']}_{user}"[:32]
    check(not query("SELECT id FROM ftp_users WHERE username=?", (user,), one=True), "User already exists")
    home = home_path(d.get("home"), owner)
    sysuser = owner["username"] if owner else "www-data"
    pure(["useradd", user, "-u", sysuser, "-g", sysuser, "-d", home, "-m"], check_pw(d.get("password")))
    core.chown_owner(home, owner)
    execute("INSERT INTO ftp_users(username,home,enabled,note,created,owner_id) VALUES(?,?,1,?,?,?)",
            (user, home, str(d.get("note", ""))[:200], int(time.time()), owner["id"] if owner else 0))
    oplog("ftp_add", user)
    return ok(msg="FTP account created")


def get_user(uid):
    return core.own(query("SELECT * FROM ftp_users WHERE id=?", (uid,), one=True), "FTP user")


@bp.post("/<int:uid>/password")
def set_password(uid):
    u = get_user(uid)
    pure(["passwd", u["username"], "-m"], check_pw(core.json_body(request).get("password")))
    oplog("ftp_password", u["username"])
    return ok(msg="Password changed")


@bp.post("/<int:uid>/delete")
def delete_user(uid):
    u = get_user(uid)
    core.run(["pure-pw", "userdel", u["username"], "-m"])
    execute("DELETE FROM ftp_users WHERE id=?", (uid,))
    oplog("ftp_delete", u["username"])
    return ok(msg="FTP account deleted")
