"""MySQL / MariaDB databases: create, users, passwords, backup, import."""
import os
import gzip
import time
import shutil
import subprocess

from flask import Blueprint, request, send_file

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("databases", __name__, url_prefix="/api/databases")


def bdir():
    return os.path.join(core.BACKUP_DIR, "database")


def mysql(sql):
    code, out = core.run(["mysql", "-uroot", "-e", sql])
    if code != 0:
        raise PanelError("MySQL error: " + out)
    return out


def validate(name, user, password, host):
    check(core.NAME_RE.match(name or ""), "Database name: letters, numbers, _ only (max 32)")
    check(core.NAME_RE.match(user or ""), "Username: letters, numbers, _ only (max 32)")
    check(core.DB_PASS_RE.match(password or ""),
          "Password: 8-64 chars, letters/numbers and !@#%^*()_+-=.,:~ only")
    check(core.HOST_RE.match(host or ""), "Access host must be localhost, % or an IP")


def create_database(name, user, password, host="localhost", note="", owner=None):
    if owner:  # customers get a "username_" prefix, like cPanel, so names never clash between accounts
        pre = owner["username"] + "_"
        name = name if name.startswith(pre) else (pre + name)[:32]
        user = user if user.startswith(pre) else (pre + user)[:32]
        core.check_limit("dbs", owner)
    validate(name, user, password, host)
    check(not query("SELECT id FROM databases WHERE name=?", (name,), one=True), "Database already exists")
    check(not query("SELECT id FROM databases WHERE username=? AND owner_id<>?", (user, owner["id"] if owner else 0), one=True),
          "That database username belongs to another account")
    mysql(f"CREATE DATABASE `{name}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
          f"CREATE USER IF NOT EXISTS '{user}'@'{host}' IDENTIFIED BY '{password}';"
          f"GRANT ALL PRIVILEGES ON `{name}`.* TO '{user}'@'{host}';FLUSH PRIVILEGES;")
    execute("INSERT INTO databases(name,username,password,host,note,created,owner_id) VALUES(?,?,?,?,?,?,?)",
            (name, user, password, host, note, int(time.time()), owner["id"] if owner else 0))
    oplog("db_create", name)
    return {"name": name, "username": user, "password": password, "host": host}


def get_db(did):
    return core.own(query("SELECT * FROM databases WHERE id=?", (did,), one=True), "Database")


def owned_backup_name(fname):
    import re as _r
    m = _r.search(r"_(\d{8}_\d{6})\.sql\.gz$", fname or "")
    if fname.startswith("upload_"):
        core.admin_only()
        return
    check(m, "Backup not found")
    core.own(query("SELECT * FROM databases WHERE name=?", (fname[:m.start()],), one=True), "Backup")


@bp.get("/")
def list_dbs():
    where, args = core.scope("d.owner_id")
    rows = query(f"SELECT d.*, COALESCE(u.username,'') AS owner FROM databases d LEFT JOIN users u ON u.id=d.owner_id "
                 f"WHERE {where} ORDER BY d.id DESC", args)
    sizes = {}
    if not DEMO:
        code, out = core.run(["mysql", "-uroot", "-N", "-e",
                              "SELECT table_schema, SUM(data_length+index_length) FROM "
                              "information_schema.tables GROUP BY table_schema"])
        if code == 0:
            for line in out.splitlines():
                parts = line.split("\t")
                if len(parts) == 2 and parts[1] not in ("NULL", ""):
                    sizes[parts[0]] = int(float(parts[1]))
    for r in rows:
        r["size"] = sizes.get(r["name"], 0)
    return ok(rows)


@bp.get("/status")
def status():
    installed = DEMO or core.which("mysql")
    return ok({"installed": bool(installed),
               "pma": DEMO or os.path.isdir(os.path.join(core.SERVER_DIR, "phpmyadmin"))})


@bp.post("/")
def create():
    d = core.json_body(request)
    name = (d.get("name") or "").strip()
    user = (d.get("username") or name).strip()
    pw = (d.get("password") or core.gen_password()).strip()
    return ok(create_database(name, user, pw, (d.get("host") or "localhost").strip(), str(d.get("note", ""))[:200],
                              core.owner_for_new(d)), "Database created")


@bp.post("/<int:did>/password")
def change_password(did):
    d = get_db(did)
    pw = (core.json_body(request).get("password") or "").strip()
    check(core.DB_PASS_RE.match(pw), "Password: 8-64 chars, letters/numbers and !@#%^*()_+-=.,:~ only")
    mysql(f"ALTER USER '{d['username']}'@'{d['host']}' IDENTIFIED BY '{pw}';FLUSH PRIVILEGES;")
    execute("UPDATE databases SET password=? WHERE id=?", (pw, did))
    oplog("db_password", d["name"])
    return ok(msg="Password changed")


@bp.post("/<int:did>/delete")
def delete(did):
    d = get_db(did)
    mysql(f"DROP DATABASE IF EXISTS `{d['name']}`;")
    others = query("SELECT id FROM databases WHERE username=? AND host=? AND id<>?",
                   (d["username"], d["host"], did))
    if not others:
        mysql(f"DROP USER IF EXISTS '{d['username']}'@'{d['host']}';FLUSH PRIVILEGES;")
    execute("DELETE FROM databases WHERE id=?", (did,))
    oplog("db_delete", d["name"])
    return ok(msg="Database deleted")


@bp.post("/<int:did>/backup")
def backup(did):
    name = make_db_backup(get_db(did))
    oplog("db_backup", name)
    return ok({"file": name}, "Backup created")


def make_db_backup(d):
    name = f"{d['name']}_{time.strftime('%Y%m%d_%H%M%S')}.sql.gz"
    path = os.path.join(bdir(), name)
    if DEMO:
        with gzip.open(path, "wt") as f:
            f.write(f"-- demo dump of {d['name']}\n")
    else:
        with gzip.open(path, "wb") as f:
            p = subprocess.Popen(["mysqldump", "-uroot", "--single-transaction", "--routines",
                                  "--triggers", d["name"]], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            shutil.copyfileobj(p.stdout, f)
            if p.wait() != 0:
                f.close()
                os.remove(path)
                raise PanelError("mysqldump failed: " + p.stderr.read().decode(errors="replace"))
    return name


@bp.get("/<int:did>/backups")
def backups(did):
    d = get_db(did)
    out = []
    for f in sorted(os.listdir(bdir()), reverse=True):
        if f.startswith(d["name"] + "_"):
            st = os.stat(os.path.join(bdir(), f))
            out.append({"file": f, "size": st.st_size, "time": int(st.st_mtime)})
    return ok(out)


def bfile(name):
    name = os.path.basename(name or "")
    path = os.path.join(bdir(), name)
    check(name and os.path.isfile(path), "Backup not found")
    return path


@bp.get("/backup/download")
def download():
    owned_backup_name(os.path.basename(request.args.get("file") or ""))
    return send_file(bfile(request.args.get("file")), as_attachment=True)


@bp.post("/backup/delete")
def delete_backup():
    owned_backup_name(os.path.basename(core.json_body(request).get("file") or ""))
    os.remove(bfile(core.json_body(request).get("file")))
    return ok(msg="Backup deleted")


@bp.post("/<int:did>/import")
def import_sql(did):
    """Restore from an existing backup file name or an uploaded .sql / .sql.gz file."""
    d = get_db(did)
    up = request.files.get("file")
    if up:
        fname = os.path.basename(up.filename or "")
        check(fname.endswith((".sql", ".sql.gz")), "Upload a .sql or .sql.gz file")
        path = os.path.join(bdir(), f"upload_{int(time.time())}_{fname}")
        up.save(path)
    else:
        owned_backup_name(os.path.basename(core.json_body(request).get("file") or ""))
        path = bfile(core.json_body(request).get("file"))
    if not DEMO:
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rb") as f:
            p = subprocess.run(["mysql", "-uroot", d["name"]], stdin=f, capture_output=True)
        if p.returncode != 0:
            raise PanelError("Import failed: " + p.stderr.decode(errors="replace")[-1500:])
    oplog("db_import", f"{d['name']} <- {os.path.basename(path)}")
    return ok(msg="Import finished")
