"""PostgreSQL databases/users (per owner, plan-limited together with MySQL) and Redis administration."""
import os
import re
import gzip
import time
import random
import shutil
import subprocess

from flask import Blueprint, request, send_file

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("dbext", __name__, url_prefix="/api/dbext")
ADMIN_PATHS = ("/api/dbext/redis",)

PG_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
RESERVED = {"postgres", "template0", "template1", "public", "pg_signal_backend", "root", "admin"}
REDIS_CONF = os.path.join(core.SERVER_DIR, "redis", "redis.conf") if DEMO else "/etc/redis/redis.conf"
POLICIES = ("noeviction", "allkeys-lru", "allkeys-lfu", "allkeys-random", "volatile-lru", "volatile-lfu",
            "volatile-random", "volatile-ttl")
MEM_RE = re.compile(r"^(0|\d{1,6}(kb|mb|gb))$", re.I)
REDIS_PW_RE = re.compile(r"^[A-Za-z0-9_\-.@#%^*+=]{12,128}$")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS pg_databases (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE, username TEXT, password TEXT, owner_id INTEGER DEFAULT 0,
    note TEXT DEFAULT '', created INTEGER);
""")


def pg_bdir():
    d = os.path.join(core.BACKUP_DIR, "database", "pgsql")
    os.makedirs(d, exist_ok=True)
    return d


# --------------------------------------------------------------------------- PostgreSQL
def pg_installed():
    return DEMO or core.which("psql")


def psql(sql, **vars_):
    """Run SQL as the postgres superuser. User values are passed as psql variables and referenced
    as :'var' (literal) / :"var" (identifier), so psql does the quoting - never string-built SQL."""
    cmd = ["runuser", "-u", "postgres", "--", "psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-f", "-"]
    head = ""
    for k, v in vars_.items():   # \set via stdin keeps passwords out of the process list
        v = str(v)
        check(re.match(r"^[a-z_]+$", k) and not any(c in v for c in "'\\\n\r"), "Invalid value")
        head += f"\\set {k} '{v}'\n"
    code, out = core.run(cmd, input=head + sql + "\n")
    if code != 0:
        raise PanelError("PostgreSQL error: " + out)
    return out


def valid_ident(v, what):
    v = (v or "").strip().lower()
    check(PG_NAME_RE.match(v), f"{what}: lowercase letters, numbers and _ only (max 63, not starting with a number)")
    check(v not in RESERVED and not v.startswith("pg_"), f"{what}: that name is reserved")
    return v


def count_dbs(owner_id):
    my = query("SELECT COUNT(*) n FROM databases WHERE owner_id=?", (owner_id,), one=True)["n"]
    pg = query("SELECT COUNT(*) n FROM pg_databases WHERE owner_id=?", (owner_id,), one=True)["n"]
    return my, pg


def check_db_limit(owner):
    """The plan's max_dbs covers MySQL + PostgreSQL databases together."""
    if not owner or owner.get("role") != "customer":
        return
    p = core.plan_of(owner)
    check(p, "Your account has no hosting plan - contact support")
    my, pg = count_dbs(owner["id"])
    check(my + pg < p["max_dbs"], f"Your {p['name']} plan allows {p['max_dbs']} databases (MySQL + PostgreSQL). "
                                  "Upgrade your plan to add more.")


def get_pg(did):
    return core.own(query("SELECT * FROM pg_databases WHERE id=?", (did,), one=True), "Database")


@bp.get("/pg")
def pg_list():
    where, args = core.scope("d.owner_id")
    rows = query(f"SELECT d.id, d.name, d.username, d.password, d.owner_id, d.note, d.created, "
                 f"COALESCE(u.username,'') AS owner FROM pg_databases d LEFT JOIN users u ON u.id=d.owner_id "
                 f"WHERE {where} ORDER BY d.id DESC", args)
    sizes = {}
    if DEMO:
        sizes = {r["name"]: random.Random(r["name"]).randint(8, 900) * 1024 * 1024 for r in rows}
    elif pg_installed() and rows:
        try:
            for line in psql("SELECT datname, pg_database_size(datname) FROM pg_database WHERE NOT datistemplate;").splitlines():
                n, _, sz = line.partition("|")
                sizes[n] = int(sz or 0)
        except PanelError:
            pass
    for r in rows:
        r["size"] = sizes.get(r["name"], 0)
    me = core.me()
    limit = None
    if me and me["role"] == "customer":
        p = core.plan_of(me)
        my, pg = count_dbs(me["id"])
        limit = {"used": my + pg, "max": p["max_dbs"] if p else 0}
    return ok({"installed": bool(pg_installed()), "adminer": DEMO or os.path.exists(os.path.join(core.SERVER_DIR, "adminer", "index.php")),
               "dbs": rows, "limit": limit})


@bp.post("/pg")
def pg_create():
    d = core.json_body(request)
    check(pg_installed(), "Install PostgreSQL from the App Store first")
    owner = core.owner_for_new(d)
    name, user = (d.get("name") or "").strip().lower(), (d.get("username") or d.get("name") or "").strip().lower()
    if owner:
        pre = owner["username"] + "_"
        name = name if name.startswith(pre) else (pre + name)[:63]
        user = user if user.startswith(pre) else (pre + user)[:63]
    name, user = valid_ident(name, "Database name"), valid_ident(user, "Username")
    pw = (d.get("password") or core.gen_password()).strip()
    check(core.DB_PASS_RE.match(pw), "Password: 8-64 chars, letters/numbers and !@#%^*()_+-=.,:~ only")
    check_db_limit(owner)
    check(not query("SELECT id FROM pg_databases WHERE name=?", (name,), one=True), "Database already exists")
    oid = owner["id"] if owner else 0
    check(not query("SELECT id FROM pg_databases WHERE username=? AND owner_id<>?", (user, oid), one=True),
          "That database username belongs to another account")
    if not DEMO:
        exists = psql("SELECT 1 FROM pg_roles WHERE rolname = :'u';", u=user).strip() == "1"
        if exists:
            check(query("SELECT id FROM pg_databases WHERE username=? AND owner_id=?", (user, oid), one=True),
                  "That PostgreSQL role already exists on the server")
            psql('ALTER ROLE :"u" WITH LOGIN PASSWORD :\'pw\';', u=user, pw=pw)
        else:
            psql('CREATE ROLE :"u" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :\'pw\';', u=user, pw=pw)
        psql('CREATE DATABASE :"db" OWNER :"u" ENCODING \'UTF8\' TEMPLATE template0;', db=name, u=user)
        psql('REVOKE ALL ON DATABASE :"db" FROM PUBLIC;', db=name)
    execute("INSERT INTO pg_databases(name,username,password,owner_id,note,created) VALUES(?,?,?,?,?,?)",
            (name, user, pw, oid, str(d.get("note", ""))[:200], int(time.time())))
    if not DEMO:   # keep the shared role password in sync for every db it owns
        execute("UPDATE pg_databases SET password=? WHERE username=?", (pw, user))
    oplog("pg_create", name)
    return ok({"name": name, "username": user, "password": pw, "host": "localhost", "port": 5432}, "PostgreSQL database created")


@bp.post("/pg/<int:did>/password")
def pg_password(did):
    d = get_pg(did)
    pw = (core.json_body(request).get("password") or "").strip()
    check(core.DB_PASS_RE.match(pw), "Password: 8-64 chars, letters/numbers and !@#%^*()_+-=.,:~ only")
    if not DEMO:
        psql('ALTER ROLE :"u" WITH PASSWORD :\'pw\';', u=d["username"], pw=pw)
    execute("UPDATE pg_databases SET password=? WHERE username=?", (pw, d["username"]))
    oplog("pg_password", d["name"])
    return ok(msg="Password changed")


@bp.post("/pg/<int:did>/delete")
def pg_delete(did):
    d = get_pg(did)
    if not DEMO:
        psql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :'db';", db=d["name"])
        psql('DROP DATABASE IF EXISTS :"db";', db=d["name"])
        if not query("SELECT id FROM pg_databases WHERE username=? AND id<>?", (d["username"], did)):
            psql('DROP ROLE IF EXISTS :"u";', u=d["username"])
    execute("DELETE FROM pg_databases WHERE id=?", (did,))
    oplog("pg_delete", d["name"])
    return ok(msg="Database deleted")


@bp.post("/pg/<int:did>/backup")
def pg_backup(did):
    d = get_pg(did)
    name = f"{d['name']}_{time.strftime('%Y%m%d_%H%M%S')}.sql.gz"
    path = os.path.join(pg_bdir(), name)
    if DEMO:
        with gzip.open(path, "wt") as f:
            f.write(f"-- demo PostgreSQL dump of {d['name']}\n")
    else:
        with gzip.open(path, "wb") as f:
            p = subprocess.Popen(["runuser", "-u", "postgres", "--", "pg_dump", "--no-owner", "--no-acl", d["name"]],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            shutil.copyfileobj(p.stdout, f)
            rc = p.wait()
        if rc != 0:
            os.remove(path)
            raise PanelError("pg_dump failed: " + p.stderr.read().decode(errors="replace")[-1000:])
    oplog("pg_backup", name)
    return ok({"file": name}, "Backup created")


@bp.get("/pg/<int:did>/backups")
def pg_backups(did):
    d = get_pg(did)
    out = []
    rx = re.compile(re.escape(d["name"]) + r"_\d{8}_\d{6}\.sql\.gz$")
    for f in sorted(os.listdir(pg_bdir()), reverse=True):
        if rx.match(f):
            st = os.stat(os.path.join(pg_bdir(), f))
            out.append({"file": f, "size": st.st_size, "time": int(st.st_mtime)})
    return ok(out)


def owned_backup(fname):
    fname = os.path.basename(fname or "")
    m = re.search(r"_(\d{8}_\d{6})\.sql\.gz$", fname)
    check(m, "Backup not found")
    core.own(query("SELECT * FROM pg_databases WHERE name=?", (fname[:m.start()],), one=True), "Backup")
    path = os.path.join(pg_bdir(), fname)
    check(os.path.isfile(path), "Backup not found")
    return path


@bp.get("/pg/backup/download")
def pg_download():
    return send_file(owned_backup(request.args.get("file")), as_attachment=True)


@bp.post("/pg/backup/delete")
def pg_backup_delete():
    os.remove(owned_backup(core.json_body(request).get("file")))
    return ok(msg="Backup deleted")


# --------------------------------------------------------------------------- Redis (admin)
_demo_redis = {"maxmemory": "256mb", "maxmemory-policy": "allkeys-lru", "requirepass": ""}


def redis_installed():
    return DEMO or core.which("redis-cli")


def conf_get():
    if DEMO and not os.path.exists(REDIS_CONF):
        return dict(_demo_redis)
    txt = core.read_file(REDIS_CONF)
    vals = {"maxmemory": "0", "maxmemory-policy": "noeviction", "requirepass": ""}
    for k in vals:
        m = None
        for m in re.finditer(rf"^\s*{re.escape(k)}\s+(.+?)\s*$", txt, re.M):
            pass
        if m:
            vals[k] = m.group(1).strip().strip('"')
    return vals


def conf_set(changes):
    """Replace the first active `key value` line of each key (dropping duplicates); append if missing."""
    lines = (core.read_file(REDIS_CONF) if os.path.exists(REDIS_CONF) else "").splitlines()
    for k, v in changes.items():
        rx = re.compile(rf"^\s*{re.escape(k)}\s+")
        out, placed = [], False
        for ln in lines:
            if rx.match(ln):
                if not placed and v != "":
                    out.append(f"{k} {v}")
                placed = True
                continue
            out.append(ln)
        if not placed and v != "":
            out.append(f"{k} {v}")
        lines = out
    core.write_file(REDIS_CONF, "\n".join(lines) + "\n", 0o640)
    if not DEMO:
        core.run(["chown", "redis:redis", REDIS_CONF])


def redis_cli(*args):
    env = dict(os.environ)
    pw = conf_get().get("requirepass")
    if pw:
        env["REDISCLI_AUTH"] = pw   # not visible in the process list, unlike -a
    code, out = core.run(["redis-cli", "--no-auth-warning", *args], env=env, timeout=30)
    if code != 0 or out.startswith(("ERR", "NOAUTH", "WRONGPASS", "Could not connect")):
        raise PanelError("Redis: " + (out or "command failed"))
    return out


def demo_info():
    return {"redis_version": "7.0.15", "uptime_in_seconds": "1209600", "connected_clients": "7", "used_memory": "48234496",
            "used_memory_human": "46.00M", "used_memory_peak_human": "61.20M", "maxmemory": "268435456",
            "maxmemory_policy": _demo_redis["maxmemory-policy"], "total_commands_processed": "18374462",
            "keyspace_hits": "9928811", "keyspace_misses": "331201", "evicted_keys": "0", "role": "master",
            "db0": "keys=1842,expires=1210,avg_ttl=3401221", "db1": "keys=96,expires=96,avg_ttl=81000"}


@bp.get("/redis")
def redis_status():
    core.admin_only()
    if not redis_installed():
        return ok({"installed": False})
    if DEMO:
        info, running = demo_info(), True
    else:
        try:
            info, running = {}, True
            for line in redis_cli("INFO").splitlines():
                if ":" in line and not line.startswith("#"):
                    k, v = line.split(":", 1)
                    info[k.strip()] = v.strip()
        except PanelError as e:
            info, running = {"error": str(e)}, False
    keyspace = []
    for k, v in info.items():
        if re.match(r"^db\d+$", k):
            kv = dict(x.split("=") for x in v.split(",") if "=" in x)
            keyspace.append({"db": int(k[2:]), "keys": int(kv.get("keys", 0)), "expires": int(kv.get("expires", 0))})
    hits, miss = int(info.get("keyspace_hits", 0) or 0), int(info.get("keyspace_misses", 0) or 0)
    c = conf_get()
    return ok({"installed": True, "running": running, "error": info.get("error", ""),
               "version": info.get("redis_version", ""), "uptime": int(info.get("uptime_in_seconds", 0) or 0),
               "clients": int(info.get("connected_clients", 0) or 0), "memory": int(info.get("used_memory", 0) or 0),
               "memory_peak": info.get("used_memory_peak_human", ""), "commands": int(info.get("total_commands_processed", 0) or 0),
               "hit_rate": round(100 * hits / (hits + miss), 1) if hits + miss else None,
               "evicted": int(info.get("evicted_keys", 0) or 0), "keyspace": sorted(keyspace, key=lambda x: x["db"]),
               "config": {"maxmemory": c["maxmemory"], "policy": c["maxmemory-policy"], "has_password": bool(c["requirepass"])},
               "conf_file": REDIS_CONF})


@bp.post("/redis/config")
def redis_config():
    core.admin_only()
    d = core.json_body(request)
    changes = {}
    if "maxmemory" in d:
        mm = str(d["maxmemory"]).strip().lower() or "0"
        check(MEM_RE.match(mm), "Max memory: 0 (unlimited) or a size like 256mb / 2gb")
        changes["maxmemory"] = mm
    if d.get("policy"):
        check(d["policy"] in POLICIES, "Unknown eviction policy")
        changes["maxmemory-policy"] = d["policy"]
    if d.get("clear_password"):
        changes["requirepass"] = ""
    elif d.get("password"):
        check(REDIS_PW_RE.match(d["password"]), "Password: 12-128 chars, letters, numbers and _-.@#%^*+= only")
        changes["requirepass"] = d["password"]
    check(changes, "Nothing to change")
    if DEMO:
        _demo_redis.update(changes)
    else:
        check(os.path.exists(REDIS_CONF), f"{REDIS_CONF} not found")
        old = core.read_file(REDIS_CONF)
        conf_set(changes)
        code, out = core.run(["systemctl", "restart", "redis-server"])
        if code != 0:
            core.write_file(REDIS_CONF, old, 0o640)
            core.run(["systemctl", "restart", "redis-server"])
            raise PanelError("Redis failed to restart, change reverted: " + out)
    oplog("redis_config", ", ".join(k for k in changes))
    return ok(msg="Redis settings saved" + ("" if DEMO else " and Redis restarted") +
              (". Apps must now use the new password." if "requirepass" in changes else ""))


@bp.post("/redis/flush")
def redis_flush():
    core.admin_only()
    d = core.json_body(request)
    target = str(d.get("db", ""))
    check(d.get("confirm") is True, "Confirmation required")
    if target == "all":
        if not DEMO:
            redis_cli("FLUSHALL")
        msg = "All Redis databases flushed"
    else:
        check(re.match(r"^\d{1,2}$", target), "Invalid database number")
        if not DEMO:
            redis_cli("-n", target, "FLUSHDB")
        msg = f"Redis db{target} flushed"
    oplog("redis_flush", target)
    return ok(msg=msg)


# --------------------------------------------------------------------------- account hooks
def on_customer_delete(uid):
    """Drop the customer's PostgreSQL databases and roles (backups are kept), then their rows."""
    rows = query("SELECT * FROM pg_databases WHERE owner_id=?", (uid,))
    if not DEMO and rows and pg_installed():
        for d in rows:
            try:
                psql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :'db';", db=d["name"])
                psql('DROP DATABASE IF EXISTS :"db";', db=d["name"])
            except PanelError as e:
                core.log.warning("pg drop %s failed: %s", d["name"], e)
        for u in {d["username"] for d in rows}:
            try:
                psql('DROP ROLE IF EXISTS :"u";', u=u)
            except PanelError as e:
                core.log.warning("pg drop role %s failed: %s", u, e)
    execute("DELETE FROM pg_databases WHERE owner_id=?", (uid,))
