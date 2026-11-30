"""Shared helpers for Eclatrecon Panel: paths, command runner, database, validation, tasks."""
import os
import re
import sys
import json
import time
import shutil
import sqlite3
import secrets
import logging
import threading
import subprocess

from flask import jsonify

VERSION = "2.0.0"
PANEL_NAME = "Eclatrecon Panel"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Demo mode: simulates every system command. Automatically on when not running on Linux.
DEMO = os.environ.get("PANEL_DEMO") == "1" or not sys.platform.startswith("linux")

DATA_DIR = os.environ.get("PANEL_DATA", os.path.join(BASE_DIR, "data"))
os.makedirs(DATA_DIR, exist_ok=True)

if DEMO:
    # short path outside the project: avoids the Windows 260-char path limit
    _demo = os.environ.get("PANEL_DEMO_DIR", os.path.join(os.path.expanduser("~"), ".eclatpanel-demo"))
    WWW_ROOT = os.path.join(_demo, "www", "wwwroot")
    WWW_LOGS = os.path.join(_demo, "www", "wwwlogs")
    BACKUP_DIR = os.path.join(_demo, "www", "backup")
    SERVER_DIR = os.path.join(_demo, "www", "server")
    NGINX_AVAIL = os.path.join(_demo, "etc", "nginx", "sites-available")
    NGINX_ENABLED = os.path.join(_demo, "etc", "nginx", "sites-enabled")
    CRON_FILE = os.path.join(_demo, "etc", "cron.d", "eclatpanel")
    FILE_ROOT = os.environ.get("PANEL_FILE_ROOT", _demo)
else:
    WWW_ROOT = "/www/wwwroot"
    WWW_LOGS = "/www/wwwlogs"
    BACKUP_DIR = "/www/backup"
    SERVER_DIR = "/www/server"
    NGINX_AVAIL = "/etc/nginx/sites-available"
    NGINX_ENABLED = "/etc/nginx/sites-enabled"
    CRON_FILE = "/etc/cron.d/eclatpanel"
    FILE_ROOT = os.environ.get("PANEL_FILE_ROOT", "/")

SSL_DIR = os.path.join(SERVER_DIR, "panel", "ssl")
# per-site nginx snippets written by feature modules: VHOST_EXT_DIR/<domain>/*.conf are included
# inside every server{} block; VHOST_EXT_DIR/<domain>/rewrite.rules replaces the default "location /".
VHOST_EXT_DIR = os.path.join(SERVER_DIR, "panel", "vhost")
TASK_LOG_DIR = os.path.join(DATA_DIR, "tasks")

for _d in (WWW_ROOT, WWW_LOGS, BACKUP_DIR, SERVER_DIR, NGINX_AVAIL, NGINX_ENABLED,
           os.path.dirname(CRON_FILE), SSL_DIR, TASK_LOG_DIR, VHOST_EXT_DIR,
           os.path.join(BACKUP_DIR, "site"), os.path.join(BACKUP_DIR, "database"),
           os.path.join(WWW_LOGS, "cron")):
    os.makedirs(_d, exist_ok=True)

DB_PATH = os.path.join(DATA_DIR, "panel.db")
log = logging.getLogger("eclatpanel")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


# --------------------------------------------------------------------------- responses
def ok(data=None, msg="ok"):
    return jsonify({"status": True, "msg": msg, "data": data})


def err(msg, code=400):
    return jsonify({"status": False, "msg": msg}), code


class PanelError(Exception):
    """Raised by helpers; turned into a JSON error by the app."""


# --------------------------------------------------------------------------- commands
APT_ENV = dict(os.environ, DEBIAN_FRONTEND="noninteractive")


def run(cmd, input=None, timeout=300, env=None):
    """Run a command given as a list (never through a shell). Returns (code, output)."""
    if DEMO:
        log.info("[demo] %s", " ".join(cmd))
        return 0, ""
    try:
        p = subprocess.run(cmd, input=input, capture_output=True, text=True,
                           timeout=timeout, env=env or APT_ENV)
        return p.returncode, (p.stdout + p.stderr).strip()
    except FileNotFoundError:
        return 127, f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "command timed out"


def must(cmd, **kw):
    code, out = run(cmd, **kw)
    if code != 0:
        raise PanelError(out or f"{cmd[0]} failed ({code})")
    return out


def which(name):
    return shutil.which(name) is not None


def write_file(path, content, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    if mode is not None and not DEMO:
        os.chmod(path, mode)


def read_file(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return default


def tail(path, lines=200):
    if not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 256 * 1024))
        data = f.read().decode("utf-8", errors="replace")
    return "\n".join(data.splitlines()[-lines:])


def chown_www(path):
    if not DEMO:
        run(["chown", "-R", "www-data:www-data", path])


# --------------------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw_hash TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY, domain TEXT UNIQUE, aliases TEXT DEFAULT '', root TEXT,
    type TEXT DEFAULT 'php', php TEXT DEFAULT '', proxy_port INTEGER DEFAULT 0,
    ssl INTEGER DEFAULT 0, ssl_type TEXT DEFAULT '', force_https INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1, note TEXT DEFAULT '', created INTEGER);
CREATE TABLE IF NOT EXISTS databases (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE, username TEXT, password TEXT,
    host TEXT DEFAULT 'localhost', note TEXT DEFAULT '', created INTEGER);
CREATE TABLE IF NOT EXISTS fw_rules (
    id INTEGER PRIMARY KEY, port TEXT, proto TEXT, action TEXT, source TEXT DEFAULT '',
    note TEXT DEFAULT '', created INTEGER);
CREATE TABLE IF NOT EXISTS cron_jobs (
    id INTEGER PRIMARY KEY, name TEXT, schedule TEXT, command TEXT,
    enabled INTEGER DEFAULT 1, created INTEGER);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, name TEXT, status TEXT, created INTEGER, finished INTEGER);
CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY, time INTEGER, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS mail_domains (id INTEGER PRIMARY KEY, domain TEXT UNIQUE, dkim INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS mailboxes (
    id INTEGER PRIMARY KEY, email TEXT UNIQUE, domain TEXT, pw_hash TEXT, quota_mb INTEGER DEFAULT 1024,
    enabled INTEGER DEFAULT 1, created INTEGER);
CREATE TABLE IF NOT EXISTS mail_forwards (id INTEGER PRIMARY KEY, source TEXT, dest TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS ftp_users (
    id INTEGER PRIMARY KEY, username TEXT UNIQUE, home TEXT, enabled INTEGER DEFAULT 1, note TEXT DEFAULT '', created INTEGER);
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE, price TEXT DEFAULT '', max_sites INTEGER DEFAULT 1, max_dbs INTEGER DEFAULT 1,
    max_mail INTEGER DEFAULT 5, max_ftp INTEGER DEFAULT 1, max_cron INTEGER DEFAULT 2, disk_mb INTEGER DEFAULT 5120,
    php_workers INTEGER DEFAULT 5, allow_ssl INTEGER DEFAULT 1, allow_git INTEGER DEFAULT 1, allow_wp INTEGER DEFAULT 1,
    created INTEGER);
"""

# columns added after v1 (multi-user SaaS); applied with ALTER TABLE on existing installs
MIGRATIONS = [
    ("users", "role", "TEXT DEFAULT 'admin'"), ("users", "email", "TEXT DEFAULT ''"),
    ("users", "plan_id", "INTEGER DEFAULT 0"), ("users", "status", "TEXT DEFAULT 'active'"),
    ("users", "totp_secret", "TEXT DEFAULT ''"), ("users", "totp_enabled", "INTEGER DEFAULT 0"),
    ("users", "note", "TEXT DEFAULT ''"), ("users", "created", "INTEGER DEFAULT 0"),
    ("sites", "owner_id", "INTEGER DEFAULT 0"), ("databases", "owner_id", "INTEGER DEFAULT 0"),
    ("mail_domains", "owner_id", "INTEGER DEFAULT 0"), ("ftp_users", "owner_id", "INTEGER DEFAULT 0"),
    ("cron_jobs", "owner_id", "INTEGER DEFAULT 0"), ("tasks", "owner_id", "INTEGER DEFAULT 0"),
    ("logs", "user_id", "INTEGER DEFAULT 0"),
]

if DEMO:
    MAIL_ETC = os.path.join(_demo, "etc", "mail")
    VMAIL_DIR = os.path.join(_demo, "var", "vmail")
    CUSTOMERS_DIR = os.path.join(_demo, "www", "customers")
else:
    MAIL_ETC = "/etc/eclat-mail"
    VMAIL_DIR = "/var/vmail"
    CUSTOMERS_DIR = "/www/customers"
os.makedirs(MAIL_ETC, exist_ok=True)
os.makedirs(CUSTOMERS_DIR, exist_ok=True)


def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def query(sql, args=(), one=False):
    with db() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    with db() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


def init_db():
    with db() as c:
        c.executescript(SCHEMA)
        for table, col, decl in MIGRATIONS:
            cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        # owned by modules/dbext.py, created here too because the plan limit counts it
        c.execute("CREATE TABLE IF NOT EXISTS pg_databases (id INTEGER PRIMARY KEY, name TEXT UNIQUE, username TEXT, "
                  "password TEXT, owner_id INTEGER DEFAULT 0, note TEXT DEFAULT '', created INTEGER)")
        if not c.execute("SELECT id FROM plans LIMIT 1").fetchone():
            now = int(time.time())
            c.executemany("INSERT INTO plans(name,price,max_sites,max_dbs,max_mail,max_ftp,max_cron,disk_mb,php_workers,created) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?)",
                          [("Starter", "199/mo", 1, 2, 5, 1, 2, 5120, 4, now),
                           ("Business", "499/mo", 10, 20, 50, 10, 10, 51200, 10, now),
                           ("Pro", "999/mo", 50, 100, 500, 50, 50, 204800, 25, now)])


def ensure_schema(sql):
    """Feature modules create their own tables (CREATE TABLE IF NOT EXISTS ...)."""
    with db() as c:
        c.executescript(sql)


def add_column(table, col, decl):
    with db() as c:
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def get_setting(key, default=None):
    row = query("SELECT value FROM settings WHERE key=?", (key,), one=True)
    return row["value"] if row else default


def set_setting(key, value):
    execute("INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def oplog(action, detail=""):
    u = me()
    execute("INSERT INTO logs(time,action,detail,user_id) VALUES(?,?,?,?)",
            (int(time.time()), action, detail, u["id"] if u else 0))


# --------------------------------------------------------------------------- tenancy (multi-user SaaS)
# Admin = the server owner (sees everything). Customer = a hosting account limited by its plan and
# isolated in its own Linux user, home folder and PHP-FPM pool. Resources store owner_id
# (0 = created by the admin / system).
USER_RE = re.compile(r"^[a-z][a-z0-9]{2,15}$")


def me():
    from flask import g, has_request_context
    return getattr(g, "user", None) if has_request_context() else None


def is_admin():
    u = me()
    return u is None or u.get("role") == "admin"   # CLI / background = admin


def admin_only():
    check(is_admin(), "Only the server administrator can do this")


def scope(col="owner_id"):
    """SQL fragment + args limiting a query to the current user's rows (no limit for admin)."""
    return ("1=1", ()) if is_admin() else (f"{col}=?", (me()["id"],))


def own(row, what="Item"):
    if row is None or (not is_admin() and row.get("owner_id") != me()["id"]):
        raise PanelError(f"{what} not found")
    return row


def user_by_id(uid):
    return query("SELECT * FROM users WHERE id=?", (uid,), one=True) if uid else None


def owner_for_new(data=None):
    """Owner of a resource being created: the customer themself, or a customer chosen by the admin."""
    if not is_admin():
        return me()
    oid = int((data or {}).get("owner_id") or 0)
    if oid:
        u = user_by_id(oid)
        check(u and u["role"] == "customer", "Unknown customer")
        return u
    return None


def home_of(user):
    return os.path.join(CUSTOMERS_DIR, user["username"])


def plan_of(user):
    return query("SELECT * FROM plans WHERE id=?", (user.get("plan_id") or 0,), one=True) if user else None


LIMITS = {"sites": ("max_sites", "SELECT COUNT(*) n FROM sites WHERE owner_id=?", "websites"),
          "dbs": ("max_dbs", "SELECT (SELECT COUNT(*) FROM databases WHERE owner_id=?1) + "
                  "(SELECT COUNT(*) FROM pg_databases WHERE owner_id=?1) n", "databases (MySQL + PostgreSQL)"),
          "mail": ("max_mail", "SELECT COUNT(*) n FROM mailboxes m JOIN mail_domains d ON d.domain=m.domain WHERE d.owner_id=?", "mailboxes"),
          "ftp": ("max_ftp", "SELECT COUNT(*) n FROM ftp_users WHERE owner_id=?", "FTP accounts"),
          "cron": ("max_cron", "SELECT COUNT(*) n FROM cron_jobs WHERE owner_id=?", "cron jobs")}


def check_limit(kind, owner):
    """Raise if the owner's plan does not allow one more resource of this kind."""
    if not owner or owner.get("role") != "customer":
        return
    p = plan_of(owner)
    check(p, "Your account has no hosting plan - contact support")
    col, sql, label = LIMITS[kind]
    used = query(sql, (owner["id"],), one=True)["n"]
    check(used < p[col], f"Your {p['name']} plan allows {p[col]} {label}. Upgrade your plan to add more.")


def check_feature(flag, owner, label):
    if owner and owner.get("role") == "customer":
        p = plan_of(owner)
        check(p and p.get(flag), f"{label} is not included in your plan")


def run_as(user, cmd):
    """Shell string that runs cmd as the customer's Linux user (root for admin-owned items)."""
    import shlex
    if not user or user.get("role") != "customer":
        return cmd
    return f"runuser -u {user['username']} -- bash -c {shlex.quote(cmd)}"


def chown_owner(path, user):
    if DEMO:
        return
    who = user["username"] if user and user.get("role") == "customer" else "www-data"
    run(["chown", "-R", f"{who}:{who}", path])


# --------------------------------------------------------------------------- validation
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
DB_PASS_RE = re.compile(r"^[A-Za-z0-9!@#%^*()_+\-=.,:~]{8,64}$")
HOST_RE = re.compile(r"^(localhost|%|\d{1,3}(\.\d{1,3}){3}(/\S+)?|[0-9a-fA-F:]+)$")
IP_RE = re.compile(r"^(\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?|[0-9a-fA-F:]+(/\d{1,3})?)$")
PHP_RE = re.compile(r"^\d\.\d$")


def check(cond, msg):
    if not cond:
        raise PanelError(msg)


def clean_domain(d):
    d = (d or "").strip().lower()
    for p in ("http://", "https://"):
        if d.startswith(p):
            d = d[len(p):]
    d = d.split("/")[0].split(":")[0]
    check(DOMAIN_RE.match(d), f"Invalid domain: {d or '(empty)'}")
    return d


def gen_password(n=16):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(n))


# --------------------------------------------------------------------------- background tasks
def start_task(name, steps):
    """Run shell steps (fixed strings built by the panel, never raw user text) in a thread.

    steps: list of str (run with bash -c) or callables(log_fn).
    """
    u = me()
    tid = execute("INSERT INTO tasks(name,status,created,owner_id) VALUES(?,?,?,?)",
                  (name, "running", int(time.time()), u["id"] if u and u.get("role") == "customer" else 0))
    path = os.path.join(TASK_LOG_DIR, f"{tid}.log")

    def worker():
        status = "success"
        with open(path, "a", encoding="utf-8") as f:
            def w(line):
                f.write(line.rstrip("\n") + "\n")
                f.flush()
            w(f"==> {name}")
            for step in steps:
                if callable(step):
                    try:
                        step(w)
                    except Exception as e:  # noqa: BLE001
                        w(f"ERROR: {e}")
                        status = "failed"
                        break
                    continue
                w(f"$ {step}")
                if DEMO:
                    time.sleep(0.4)
                    w("[demo mode] simulated")
                    continue
                p = subprocess.Popen(["bash", "-c", step], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, env=APT_ENV)
                for line in p.stdout:
                    w(line)
                if p.wait() != 0:
                    w(f"ERROR: step exited with code {p.returncode}")
                    status = "failed"
                    break
            w(f"==> finished: {status}")
        execute("UPDATE tasks SET status=?, finished=? WHERE id=?", (status, int(time.time()), tid))

    threading.Thread(target=worker, daemon=True).start()
    return tid


def json_body(req):
    return req.get_json(silent=True) or {}


def dumps(o):
    return json.dumps(o, ensure_ascii=False)
