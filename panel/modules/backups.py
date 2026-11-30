"""Automatic scheduled backups (all websites + all databases), retention, restore."""
import os
import re
import sys
import gzip
import json
import tarfile
import subprocess

from flask import Blueprint, request

import core
from core import ok, query, oplog, check, PanelError, DEMO, get_setting, set_setting

bp = Blueprint("backups", __name__, url_prefix="/api/backups")
CRON = os.path.join(os.path.dirname(core.CRON_FILE), "eclatpanel-backup")
DEFAULTS = {"enabled": False, "freq": "daily", "time": "03:00", "keep": 7, "sites": True, "dbs": True}
STAMP = re.compile(r"_(\d{8}_\d{6})\.(tar\.gz|sql\.gz)$")


def conf():
    try:
        return {**DEFAULTS, **json.loads(get_setting("backup_conf", "{}"))}
    except ValueError:
        return dict(DEFAULTS)


def write_cron(c):
    if not c["enabled"]:
        if os.path.exists(CRON):
            os.remove(CRON)
        return
    h, m = c["time"].split(":")
    dow = "0" if c["freq"] == "weekly" else "*"
    py = sys.executable
    line = (f"{int(m)} {int(h)} * * {dow} root cd {core.BASE_DIR} && PANEL_DATA={core.DATA_DIR} {py} app.py backup-all "
            f">> {os.path.join(core.WWW_LOGS, 'backup.log')} 2>&1\n")
    core.write_file(CRON, "# Managed by Eclatrecon Panel - automatic backups\n" + line, 0o644)


def prune(folder, prefix, keep):
    exact = re.compile(re.escape(prefix) + r"_\d{8}_\d{6}\.(tar\.gz|sql\.gz)$")  # "shop" must not match "shop_old_..."
    files = sorted((f for f in os.listdir(folder) if exact.match(f)), reverse=True)
    for f in files[keep:]:
        os.remove(os.path.join(folder, f))


def run_all(log=print):
    """Back up everything per the saved configuration. Used by cron and the 'Run now' button."""
    from modules.sites import make_site_backup
    from modules.databases import make_db_backup
    c = conf()
    keep = max(1, int(c["keep"]))
    sdir, ddir = os.path.join(core.BACKUP_DIR, "site"), os.path.join(core.BACKUP_DIR, "database")
    errors = 0
    if c["sites"]:
        for s in query("SELECT * FROM sites"):
            try:
                log(f"site  {s['domain']} -> {make_site_backup(s)}")
                prune(sdir, s["domain"], keep)
            except Exception as e:  # noqa: BLE001
                errors += 1
                log(f"ERROR site {s['domain']}: {e}")
    if c["dbs"]:
        for d in query("SELECT * FROM databases"):
            try:
                log(f"db    {d['name']} -> {make_db_backup(d)}")
                prune(ddir, d["name"], keep)
            except Exception as e:  # noqa: BLE001
                errors += 1
                log(f"ERROR db {d['name']}: {e}")
    log(f"done, {errors} error(s), keeping last {keep} per item")
    oplog("backup_all", f"{errors} errors")
    if errors:
        raise PanelError(f"{errors} backup(s) failed")


def listing():
    out = []
    mine = None
    if not core.is_admin():
        uid = core.me()["id"]
        mine = {("site", s["domain"]) for s in query("SELECT domain FROM sites WHERE owner_id=?", (uid,))} | \
               {("database", d["name"]) for d in query("SELECT name FROM databases WHERE owner_id=?", (uid,))}
    for kind, sub in (("site", "site"), ("database", "database")):
        folder = os.path.join(core.BACKUP_DIR, sub)
        for f in os.listdir(folder):
            m = STAMP.search(f)
            if not m:
                continue
            if mine is not None and (kind, f[:m.start()]) not in mine:
                continue
            st = os.stat(os.path.join(folder, f))
            out.append({"type": kind, "file": f, "name": f[:m.start()], "size": st.st_size, "time": int(st.st_mtime)})
    out.sort(key=lambda x: x["time"], reverse=True)
    return out


@bp.get("/")
def overview():
    items = listing()
    return ok({"conf": conf(), "items": items, "total": sum(i["size"] for i in items),
               "dir": core.BACKUP_DIR if core.is_admin() else "your account", "admin": core.is_admin()})


@bp.post("/settings")
def save_settings():
    d = core.json_body(request)
    c = conf()
    c["enabled"] = bool(d.get("enabled"))
    c["freq"] = d.get("freq") if d.get("freq") in ("daily", "weekly") else "daily"
    check(re.match(r"^([01]\d|2[0-3]):[0-5]\d$", d.get("time", "")), "Time must be HH:MM (24h)")
    c["time"] = d["time"]
    c["keep"] = max(1, min(int(d.get("keep") or 7), 365))
    c["sites"], c["dbs"] = bool(d.get("sites")), bool(d.get("dbs"))
    set_setting("backup_conf", json.dumps(c))
    write_cron(c)
    oplog("backup_schedule", json.dumps(c))
    return ok(msg="Backup schedule saved" if c["enabled"] else "Automatic backups turned off")


@bp.post("/run")
def run_now():
    tid = core.start_task("Back up all websites and databases", [lambda w: run_all(w)])
    return ok({"task": tid}, "Backup started")


@bp.post("/restore")
def restore():
    d = core.json_body(request)
    kind = d.get("type")
    check(kind in ("site", "database"), "Invalid type")
    fname = os.path.basename(d.get("file") or "")
    path = os.path.join(core.BACKUP_DIR, kind, fname)
    m = STAMP.search(fname)
    check(m and os.path.isfile(path), "Backup not found")
    name = fname[:m.start()]
    if kind == "site":
        site = query("SELECT * FROM sites WHERE domain=?", (name,), one=True)
        check(site, f"Website {name} no longer exists - create it first, then restore")
        core.own(site, "Backup")
        dest = os.path.dirname(site["root"])
        with tarfile.open(path) as t:
            for mem in t.getmembers():
                check(mem.name == name or mem.name.startswith(name + "/"), "Unexpected path in archive")
            t.extractall(dest, filter="data")
        core.chown_owner(site["root"], core.user_by_id(site["owner_id"]) if site["owner_id"] else None)
    else:
        db = query("SELECT * FROM databases WHERE name=?", (name,), one=True)
        check(db, f"Database {name} no longer exists - create it first, then restore")
        core.own(db, "Backup")
        if not DEMO:
            with gzip.open(path, "rb") as f:
                p = subprocess.run(["mysql", "-uroot", name], stdin=f, capture_output=True)
            if p.returncode != 0:
                raise PanelError("Restore failed: " + p.stderr.decode(errors="replace")[-1500:])
    oplog("backup_restore", fname)
    return ok(msg=f"Restored {name} from {fname}")


@bp.post("/delete")
def delete():
    d = core.json_body(request)
    kind = d.get("type")
    check(kind in ("site", "database"), "Invalid type")
    fname = os.path.basename(d.get("file") or "")
    path = os.path.join(core.BACKUP_DIR, kind, fname)
    check(os.path.isfile(path), "Backup not found")
    check(core.is_admin() or any(i["file"] == fname for i in listing()), "Backup not found")
    os.remove(path)
    return ok(msg="Backup deleted")
