"""Multi-user SaaS hosting: plans, customer accounts, isolation, suspension, impersonation.

Each customer gets:
  * a Linux user (no shell) with home /www/customers/<username>  (sites live in ~/<domain>)
  * its own PHP-FPM master per PHP version (systemd service in the customer's eclat-<user>.slice, so the
    RAM/CPU/process limits apply), workers run as that user, locked to the home with open_basedir
  * cron jobs and Git build commands that run as that user (never root)
"""
import os
import re
import time
import glob
import shutil

from flask import Blueprint, request, session
from werkzeug.security import generate_password_hash

import core
from core import ok, query, execute, oplog, check, admin_only, PanelError, DEMO

bp = Blueprint("accounts", __name__, url_prefix="/api/accounts")
RESERVED = {"root", "admin", "www", "wwwdata", "mysql", "postfix", "dovecot", "vmail", "nginx", "nobody", "daemon",
            "bin", "sys", "sync", "games", "man", "mail", "news", "proxy", "backup", "list", "ubuntu", "debian", "eclat"}
PLAN_INT = ["max_sites", "max_dbs", "max_mail", "max_ftp", "max_cron", "disk_mb", "php_workers",
            "mem_mb", "max_procs", "io_mbps", "inodes", "bandwidth_gb"]
PLAN_FLOAT = ["cpu_cores"]
PLAN_FLAGS = ["allow_ssl", "allow_git", "allow_wp", "allow_ai", "allow_ssh", "allow_publish"]
FLAGS_OFF = {"allow_ssh", "allow_publish"}   # off unless the admin ticks them
# resource-limit columns (enforced by modules/resources.py); 0 = unlimited for io/inodes/bandwidth
RES_DEFAULTS = {"mem_mb": 1024, "cpu_cores": 1.0, "max_procs": 100, "io_mbps": 0, "inodes": 0, "bandwidth_gb": 0}


def _plan_columns():
    with core.db() as c:
        had = {r[1] for r in c.execute("PRAGMA table_info(plans)")}
    for col, decl in (("mem_mb", "INTEGER DEFAULT 1024"), ("cpu_cores", "REAL DEFAULT 1"), ("max_procs", "INTEGER DEFAULT 100"),
                      ("io_mbps", "INTEGER DEFAULT 0"), ("inodes", "INTEGER DEFAULT 0"), ("bandwidth_gb", "INTEGER DEFAULT 0")):
        core.add_column("plans", col, decl)
    for col in ("allow_ai", "allow_ssh", "allow_publish"):   # feature switches also used by optional modules
        core.add_column("plans", col, "INTEGER DEFAULT 1" if col == "allow_ai" else "INTEGER DEFAULT 0")
    if "mem_mb" not in had:   # first run: give the stock plans sensible, growing limits
        for name, mem, cpu, procs, inodes, bw in (("Starter", 512, 1, 60, 150000, 50), ("Business", 2048, 2, 150, 500000, 500),
                                                 ("Pro", 4096, 4, 300, 1000000, 0)):
            execute("UPDATE plans SET mem_mb=?, cpu_cores=?, max_procs=?, inodes=?, bandwidth_gb=? WHERE name=?",
                    (mem, cpu, procs, inodes, bw, name))


_plan_columns()


# --------------------------------------------------------------------------- isolation helpers
def provision(user):
    """Create the Linux user and home folder for a customer."""
    home = core.home_of(user)
    os.makedirs(os.path.join(home, "tmp"), exist_ok=True)
    os.makedirs(os.path.join(home, "logs"), exist_ok=True)
    if DEMO:
        return
    u = user["username"]
    code, _ = core.run(["id", u])
    if code != 0:
        core.must(["useradd", "-d", home, "-s", "/usr/sbin/nologin", "-U", u])
    core.run(["chown", "-R", f"{u}:{u}", home])
    core.run(["chmod", "750", home])
    core.run(["usermod", "-aG", u, "www-data"])   # nginx may read the files, other customers may not


# --------------------------------------------------------------------------- PHP-FPM: one master per customer
# Every customer gets their own php-fpm master per PHP version, run as a systemd service inside the
# customer's slice (eclat-<username>.slice, written by modules/resources.py), so the RAM / CPU / process
# limits of the slice also cover PHP. The socket path is unchanged, so nginx vhosts do not change.
PHP_CONF_DIR = os.path.join(core.SERVER_DIR, "eclat-php") if DEMO else "/etc/eclat/php"
UNIT_DIR = os.path.join(core.SERVER_DIR, "systemd") if DEMO else "/etc/systemd/system"
SERVICE_RE = re.compile(r"^eclat-php-([a-z][a-z0-9]{2,15})-(\d\.\d)\.service$")


def pool_path(username, v):
    """Legacy location: a pool inside the shared php<v>-fpm master (migrated away by ensure_pool)."""
    return (os.path.join(core.SERVER_DIR, f"demo_pool_eclat-{username}-{v}.conf") if DEMO
            else f"/etc/php/{v}/fpm/pool.d/eclat-{username}.conf")


def pool_socket(username, v):
    return f"/run/php/eclat-{username}-{v}.sock"


def site_pool_socket(username, v, sid):
    """Dedicated pool of one site (used when the admin set a per-site PHP worker limit)."""
    return f"/run/php/eclat-{username}-{v}-s{int(sid)}.sock"


def php_socket_for(site):
    """Socket nginx should use for a customer's PHP site (its own pool if it has a per-site worker limit)."""
    owner = core.user_by_id(site.get("owner_id") or 0)
    if not owner or owner.get("role") != "customer":
        return f"/run/php/php{site['php']}-fpm.sock"
    from modules import resources
    if site.get("id") and resources.site_php_workers(site["id"]):   # new sites have no id yet
        return site_pool_socket(owner["username"], site["php"], site["id"])
    return pool_socket(owner["username"], site["php"])


def php_service(username, v):
    return f"eclat-php-{username}-{v}.service"


def php_conf_path(username, v):
    return os.path.join(PHP_CONF_DIR, f"{username}-{v}.conf")


def php_unit_path(username, v):
    return os.path.join(UNIT_DIR, php_service(username, v))


def _pool_section(name, user, home, socket, workers):
    return f"""[{name}]
user = {user}
group = {user}
listen = {socket}
listen.owner = www-data
listen.group = www-data
listen.mode = 0660
pm = ondemand
pm.max_children = {int(workers)}
pm.process_idle_timeout = 20s
pm.max_requests = 500
pm.status_path = /eclat-fpm-status
chdir = /
php_admin_value[open_basedir] = {home}/:/tmp/:/usr/share/php/
php_admin_value[upload_tmp_dir] = {home}/tmp
php_admin_value[session.save_path] = {home}/tmp
php_admin_value[sys_temp_dir] = {home}/tmp
php_admin_value[error_log] = {home}/logs/php-error.log
php_admin_value[disable_functions] = exec,passthru,shell_exec,system,proc_open,popen,pcntl_exec
php_admin_flag[log_errors] = on
"""


def render_php_conf(user, v):
    from modules import resources
    u, home = user["username"], core.home_of(user)
    workers = resources.effective_limits(user)["php_workers"]
    out = (f"; Managed by Eclatrecon Panel - PHP {v} for customer {u}\n"
           f"; Own php-fpm master ({php_service(u, v)}) inside {resources.slice_name(u)}\n"
           f"[global]\nerror_log = /var/log/eclat-php/{u}-{v}.log\nlog_level = notice\ndaemonize = no\n"
           f"emergency_restart_threshold = 10\nemergency_restart_interval = 1m\n\n")
    out += _pool_section(f"eclat-{u}", u, home, pool_socket(u, v), workers)
    for s in query("SELECT id, domain FROM sites WHERE owner_id=? AND type='php' AND php=? ORDER BY id", (user["id"], v)):
        w = resources.site_php_workers(s["id"])
        if w:
            out += f"\n; site {s['domain']} - own worker limit\n" + \
                _pool_section(f"eclat-{u}-s{s['id']}", u, home, site_pool_socket(u, v, s["id"]), w)
    return out


def render_php_unit(user, v):
    from modules import resources
    u = user["username"]
    return f"""# Managed by Eclatrecon Panel - PHP {v} for customer {u}
[Unit]
Description=PHP {v} FastCGI for customer {u} (Eclatrecon Panel)
After=network.target

[Service]
Type=notify
Slice={resources.slice_name(u)}
ExecStartPre=/bin/mkdir -p /run/php
ExecStart=/usr/sbin/php-fpm{v} --nodaemonize --fpm-config {php_conf_path(u, v)}
ExecReload=/bin/kill -USR2 $MAINPID
LogsDirectory=eclat-php
Restart=on-failure
RestartSec=3
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""


def ensure_pool(user, v):
    """Own php-fpm master for this customer + PHP version (idempotent). Migrates a legacy shared-master pool."""
    check(core.PHP_RE.match(v or ""), "Invalid PHP version")
    u = user["username"]
    conf, unit = render_php_conf(user, v), render_php_unit(user, v)
    cpath, upath, svc = php_conf_path(u, v), php_unit_path(u, v), php_service(u, v)
    changed_unit = core.read_file(upath) != unit
    changed = changed_unit or core.read_file(cpath) != conf
    if changed:
        core.write_file(cpath, conf, 0o644)
        core.write_file(upath, unit, 0o644)
    legacy = pool_path(u, v)
    old = core.read_file(legacy, None) if os.path.exists(legacy) else None
    if old is not None:
        # free the socket in the shared master before our own master binds it
        os.remove(legacy)
        core.run(["systemctl", "reload", f"php{v}-fpm"])
    if changed or old is not None:
        if changed_unit:
            core.run(["systemctl", "daemon-reload"])
        if user.get("status") == "suspended" and old is None:
            return   # stays stopped until the account is reactivated
        core.run(["systemctl", "enable", svc])
        code, out = core.run(["systemctl", "reload-or-restart", svc], timeout=60)
        if code != 0:
            core.log.warning("php-fpm for %s/%s failed to start: %s", u, v, out)
            if old is not None:   # roll back to the shared-master pool so the sites keep working
                core.write_file(legacy, old, 0o644)
                core.run(["systemctl", "disable", "--now", svc])
                core.run(["systemctl", "reload", f"php{v}-fpm"])


def php_versions(user):
    return sorted({s["php"] for s in query("SELECT php FROM sites WHERE owner_id=? AND type='php'", (user["id"],))
                   if s["php"] and core.PHP_RE.match(s["php"])})


def installed_pools(username):
    """PHP versions that have a per-customer master unit on disk."""
    out = []
    for p in glob.glob(os.path.join(UNIT_DIR, f"eclat-php-{username}-*.service")):
        m = SERVICE_RE.match(os.path.basename(p))
        if m and m.group(1) == username:
            out.append(m.group(2))
    return sorted(out)


def sync_pools(user):
    """Masters for every PHP version the customer uses; remove the ones no longer used."""
    want = php_versions(user)
    for v in want:
        ensure_pool(user, v)
    for v in installed_pools(user["username"]):
        if v not in want:
            _remove_pool(user["username"], v)


def _remove_pool(username, v):
    svc = php_service(username, v)
    core.run(["systemctl", "disable", "--now", svc], timeout=60)
    for p in (php_unit_path(username, v), php_conf_path(username, v)):
        if os.path.exists(p):
            os.remove(p)
    core.run(["systemctl", "daemon-reload"])


def set_pools_running(user, on):
    """Suspension stops the customer's PHP masters; reactivation starts them again."""
    if on:
        sync_pools(user)
        for v in installed_pools(user["username"]):
            core.run(["systemctl", "enable", "--now", php_service(user["username"], v)], timeout=60)
    else:
        for v in installed_pools(user["username"]):
            core.run(["systemctl", "disable", "--now", php_service(user["username"], v)], timeout=60)


def remove_pools(username):
    for v in installed_pools(username):
        _remove_pool(username, v)
    # legacy pools inside the shared masters
    paths = glob.glob(os.path.join(core.SERVER_DIR, f"demo_pool_eclat-{username}-*.conf")) if DEMO \
        else glob.glob(f"/etc/php/*/fpm/pool.d/eclat-{username}.conf")
    for p in paths:
        os.remove(p)
        m = re.search(r"/etc/php/(\d\.\d)/", p)
        if m:
            core.run(["systemctl", "reload", f"php{m.group(1)}-fpm"])


def disk_used(user):
    home = core.home_of(user)
    if not os.path.isdir(home):
        return 0
    if not DEMO:
        code, out = core.run(["du", "-sb", home])
        if code == 0:
            try:
                return int(out.split()[0])
            except (ValueError, IndexError):
                pass
    total = 0
    for r, _, fs in os.walk(home):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(r, f))
            except OSError:
                pass
    return total


def usage(user):
    uid = user["id"]
    q = lambda sql: query(sql, (uid,), one=True)["n"]  # noqa: E731
    return {"sites": q(core.LIMITS["sites"][1]), "dbs": q(core.LIMITS["dbs"][1]), "mail": q(core.LIMITS["mail"][1]),
            "ftp": q(core.LIMITS["ftp"][1]), "cron": q(core.LIMITS["cron"][1]), "disk": disk_used(user)}


def ext_hook(name, *args):
    """Feature modules may define on_customer_suspend(uid, on) / on_customer_delete(uid)."""
    import sys
    for mname, m in list(sys.modules.items()):
        fn = getattr(m, name, None) if mname.startswith("modules.") else None
        if callable(fn):
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001 - never block suspension/deletion on one module
                core.log.warning("%s.%s failed: %s", mname, name, e)


def set_suspended(user, on):
    """Suspend = sites offline, mailboxes disabled, login blocked. Unsuspend restores sites."""
    from modules import sites as sites_mod, mail as mail_mod
    for s in query("SELECT * FROM sites WHERE owner_id=?", (user["id"],)):
        sites_mod.set_enabled(s["domain"], not on and bool(s["enabled"]))
    sites_mod.nginx_reload()
    doms = [d["domain"] for d in query("SELECT domain FROM mail_domains WHERE owner_id=?", (user["id"],))]
    for d in doms:
        execute("UPDATE mailboxes SET enabled=? WHERE domain=?", (0 if on else 1, d))
    if doms:
        mail_mod.rebuild()
    execute("UPDATE users SET status=? WHERE id=?", ("suspended" if on else "active", user["id"]))
    from modules.cron import write_crontab
    write_crontab()   # suspended customers' cron jobs stop running
    set_pools_running(core.user_by_id(user["id"]), not on)   # their own php-fpm masters
    ext_hook("on_customer_suspend", user["id"], on)


def public_user(u):
    return {k: u[k] for k in ("id", "username", "email", "role", "plan_id", "status", "note", "created")}


# --------------------------------------------------------------------------- plans
def plan_payload(d, base=None):
    p = dict(base or {})
    name = str(d.get("name", p.get("name", ""))).strip()[:40]
    check(name, "Plan name is required")
    p["name"], p["price"] = name, str(d.get("price", p.get("price", ""))).strip()[:30]
    for k in PLAN_INT + PLAN_FLOAT:
        v = d.get(k, p.get(k))
        if v is None or str(v).strip() == "":   # empty field = keep / default
            v = p.get(k) if p.get(k) is not None else RES_DEFAULTS.get(k, 0)
        try:
            p[k] = (round(max(0.0, min(float(v), 1024.0)), 2) if k in PLAN_FLOAT
                    else max(0, min(int(float(v)), 1_000_000_000)))
        except (TypeError, ValueError):
            raise PanelError(f"{k} must be a number")
    for k in PLAN_FLAGS:
        p[k] = 1 if d.get(k, p.get(k, 0 if k in FLAGS_OFF else 1)) in (True, 1, "1", "on", "true") else 0
    check(p["php_workers"] >= 1, "PHP workers must be at least 1")
    return p


@bp.get("/plans")
def list_plans():
    rows = query("SELECT * FROM plans ORDER BY id")
    for r in rows:
        r["customers"] = query("SELECT COUNT(*) n FROM users WHERE plan_id=? AND role='customer'", (r["id"],), one=True)["n"]
    return ok(rows)


@bp.post("/plans")
def add_plan():
    admin_only()
    p = plan_payload(core.json_body(request))
    check(not query("SELECT id FROM plans WHERE name=?", (p["name"],), one=True), "A plan with that name exists")
    cols = ["name", "price"] + PLAN_INT + PLAN_FLOAT + PLAN_FLAGS
    execute(f"INSERT INTO plans({','.join(cols)},created) VALUES({','.join('?' * len(cols))},?)",
            [p[c] for c in cols] + [int(time.time())])
    oplog("plan_add", p["name"])
    return ok(msg="Plan created")


@bp.post("/plans/<int:pid>/update")
def update_plan(pid):
    admin_only()
    base = query("SELECT * FROM plans WHERE id=?", (pid,), one=True)
    check(base, "Plan not found")
    p = plan_payload(core.json_body(request), base)
    cols = ["name", "price"] + PLAN_INT + PLAN_FLOAT + PLAN_FLAGS
    execute(f"UPDATE plans SET {','.join(c + '=?' for c in cols)} WHERE id=?", [p[c] for c in cols] + [pid])
    # re-apply resource limits (slice, quota, PHP workers) for everyone on the plan
    from modules import resources
    for u in query("SELECT * FROM users WHERE plan_id=? AND role='customer'", (pid,)):
        resources.apply_limits(u)
    oplog("plan_update", p["name"])
    return ok(msg="Plan updated")


@bp.post("/plans/<int:pid>/delete")
def delete_plan(pid):
    admin_only()
    n = query("SELECT COUNT(*) n FROM users WHERE plan_id=? AND role='customer'", (pid,), one=True)["n"]
    check(n == 0, f"{n} customer(s) still use this plan - move them first")
    execute("DELETE FROM plans WHERE id=?", (pid,))
    return ok(msg="Plan deleted")


# --------------------------------------------------------------------------- customers
def get_customer(cid):
    u = query("SELECT * FROM users WHERE id=? AND role='customer'", (cid,), one=True)
    check(u, "Customer not found")
    return u


@bp.get("/customers")
def list_customers():
    admin_only()
    plans = {p["id"]: p for p in query("SELECT * FROM plans")}
    out = []
    for u in query("SELECT * FROM users WHERE role='customer' ORDER BY id DESC"):
        row = public_user(u)
        row["plan"] = plans.get(u["plan_id"], {}).get("name", "-")
        row["disk_mb"] = plans.get(u["plan_id"], {}).get("disk_mb", 0)
        row["usage"] = usage(u)
        out.append(row)
    return ok(out)


@bp.post("/customers")
def add_customer():
    admin_only()
    d = core.json_body(request)
    username = (d.get("username") or "").strip().lower()
    check(core.USER_RE.match(username) and username not in RESERVED,
          "Username: 3-16 lowercase letters/numbers, starting with a letter")
    check(not query("SELECT id FROM users WHERE username=?", (username,), one=True), "Username already taken")
    if not DEMO:
        code, _ = core.run(["id", username])
        check(code != 0, "A system user with that name already exists")
    email = (d.get("email") or "").strip()
    check(not email or re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email), "Invalid email")
    pw = d.get("password") or core.gen_password(12)
    from modules import panelsec
    e = panelsec.check_password_policy(pw, username)
    check(not e, e)
    plan = query("SELECT * FROM plans WHERE id=?", (int(d.get("plan_id") or 0),), one=True)
    check(plan, "Choose a plan")
    cid = execute("INSERT INTO users(username,pw_hash,role,email,plan_id,status,note,created) VALUES(?,?,?,?,?,?,?,?)",
                  (username, generate_password_hash(pw), "customer", email, plan["id"], "active",
                   str(d.get("note", ""))[:200], int(time.time())))
    try:
        provision(core.user_by_id(cid))
    except PanelError:
        execute("DELETE FROM users WHERE id=?", (cid,))
        raise
    ext_hook("on_customer_create", cid)   # SSH groups etc.
    try:
        from modules import resources
        resources.apply_limits(core.user_by_id(cid))   # systemd slice + disk quota
    except Exception as e:  # noqa: BLE001 - the account exists; limits can be re-applied from Resources
        core.log.warning("applying limits for %s failed: %s", username, e)
    oplog("customer_add", f"{username} ({plan['name']})")
    return ok({"id": cid, "username": username, "password": pw}, "Customer created")


@bp.post("/customers/<int:cid>/update")
def update_customer(cid):
    admin_only()
    u = get_customer(cid)
    d = core.json_body(request)
    if "plan_id" in d:
        check(query("SELECT id FROM plans WHERE id=?", (int(d["plan_id"]),), one=True), "Unknown plan")
        execute("UPDATE users SET plan_id=? WHERE id=?", (int(d["plan_id"]), cid))
        u = core.user_by_id(cid)
        from modules import resources
        resources.apply_limits(u)   # slice, disk quota and PHP workers follow the new plan
        ext_hook("on_customer_plan_change", cid)
    if "email" in d:
        execute("UPDATE users SET email=? WHERE id=?", (str(d["email"]).strip()[:120], cid))
    if "note" in d:
        execute("UPDATE users SET note=? WHERE id=?", (str(d["note"])[:200], cid))
    if d.get("password"):
        from modules import panelsec
        e = panelsec.check_password_policy(d["password"], u["username"])
        check(not e, e)
        execute("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(d["password"]), cid))
        panelsec.note_password_changed(cid)
    oplog("customer_update", u["username"])
    return ok(msg="Customer updated")


@bp.post("/customers/<int:cid>/suspend")
def suspend(cid):
    admin_only()
    u = get_customer(cid)
    on = u["status"] != "suspended"
    set_suspended(u, on)
    oplog("customer_suspend" if on else "customer_unsuspend", u["username"])
    return ok({"status": "suspended" if on else "active"}, "Account suspended" if on else "Account reactivated")


@bp.post("/customers/<int:cid>/delete")
def delete_customer(cid):
    admin_only()
    u = get_customer(cid)
    check(core.json_body(request).get("confirm") == u["username"], "Type the username to confirm")
    from modules import sites as sites_mod, databases as db_mod, mail as mail_mod
    for s in query("SELECT * FROM sites WHERE owner_id=?", (cid,)):
        sites_mod.set_enabled(s["domain"], False)
        if os.path.exists(sites_mod.conf_path(s["domain"])):
            os.remove(sites_mod.conf_path(s["domain"]))
        if s["ssl"] and s["ssl_type"] == "letsencrypt":
            core.run(["certbot", "delete", "--cert-name", s["domain"], "-n"])
    sites_mod.nginx_reload()
    for d in query("SELECT * FROM databases WHERE owner_id=?", (cid,)):
        try:
            db_mod.mysql(f"DROP DATABASE IF EXISTS `{d['name']}`;DROP USER IF EXISTS '{d['username']}'@'{d['host']}';")
        except PanelError:
            pass
    for d in query("SELECT domain FROM mail_domains WHERE owner_id=?", (cid,)):
        execute("DELETE FROM mailboxes WHERE domain=?", (d["domain"],))
        execute("DELETE FROM mail_forwards WHERE source LIKE ?", (f"%@{d['domain']}",))
    for f in query("SELECT username FROM ftp_users WHERE owner_id=?", (cid,)):
        core.run(["pure-pw", "userdel", f["username"], "-m"])
    for t in ("sites", "databases", "mail_domains", "ftp_users", "cron_jobs"):
        execute(f"DELETE FROM {t} WHERE owner_id=?", (cid,))
    mail_mod.rebuild()
    from modules.cron import write_crontab
    write_crontab()
    ext_hook("on_customer_delete", cid)
    remove_pools(u["username"])
    if not DEMO:
        core.run(["userdel", u["username"]])
    shutil.rmtree(core.home_of(u), ignore_errors=True)
    execute("DELETE FROM users WHERE id=?", (cid,))
    oplog("customer_delete", u["username"])
    return ok(msg="Customer and all their data deleted")


@bp.post("/customers/<int:cid>/impersonate")
def impersonate(cid):
    admin_only()
    u = get_customer(cid)
    admin_id = session["uid"]
    session["imp_admin"] = admin_id
    session["uid"], session["username"] = u["id"], u["username"]
    oplog("impersonate", u["username"])
    return ok(msg=f"Now viewing as {u['username']}")


@bp.post("/stop-impersonate")
def stop_impersonate():
    aid = session.get("imp_admin")
    check(aid, "Not impersonating")
    a = core.user_by_id(aid)
    session.pop("imp_admin", None)
    session["uid"], session["username"] = a["id"], a["username"]
    return ok(msg="Back to administrator")


@bp.get("/me")
def my_account():
    u = core.me()
    out = {"user": public_user(u), "impersonating": bool(session.get("imp_admin"))}
    if u["role"] == "customer":
        out["plan"] = core.plan_of(u)
        out["usage"] = usage(u)
        out["home"] = core.home_of(u)
    return ok(out)
