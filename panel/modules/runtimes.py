"""Runtime applications (cPanel "Setup Node.js / Python App", aaPanel "Node / Python / Java / Go project").

Each app is a long-running process managed by systemd as ``eclat-app-<name>.service``:
  * runs as the owner's Linux user (customers) or www-data (admin apps)
  * WorkingDirectory = the app folder, output appended to <root>/logs/app.log (redirected by the
    app's own shell, so a symlink planted by a customer can never make root write elsewhere)
  * environment variables in a root-owned EnvironmentFile (a 600 copy is also written to <root>/.eclat.env)
  * optionally published through a website of the same owner (site type=proxy -> app port)

Other modules may call ``stop_all_for_user(uid)`` / ``start_all_for_user(uid)`` (suspension) and
``delete_all_for_user(uid)`` (account removal).
"""
import os
import re
import glob
import json
import time
import shlex
import shutil
import hashlib
import platform
import tarfile
import tempfile
import urllib.request

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("runtimes", __name__, url_prefix="/api/runtimes")
ADMIN_PATHS = ("/api/runtimes/node",)   # Node.js version manager

MAX_APPS_PER_CUSTOMER = 5
PORT_MIN, PORT_MAX = 3000, 3999
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
PART_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
VER_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")
RESERVED_ENV = {"PATH", "PORT", "HOME", "USER", "LOGNAME", "SHELL"}
NODE_MAJORS = ["18", "20", "22", "24"]
DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

NODE_DIR = os.path.join(core.SERVER_DIR, "nodejs")
ENV_DIR = os.path.join(core.SERVER_DIR, "panel", "apps")          # root-owned env files
UNIT_DIR = os.path.join(core.SERVER_DIR, "systemd") if DEMO else "/etc/systemd/system"
ADMIN_BASE = os.path.dirname(core.WWW_ROOT)                         # /www
for _d in (NODE_DIR, ENV_DIR, UNIT_DIR):
    os.makedirs(_d, exist_ok=True)
if not DEMO:
    os.chmod(ENV_DIR, 0o700)

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS runtime_apps (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE, runtime TEXT, version TEXT, root TEXT, command TEXT,
    port INTEGER, env TEXT DEFAULT '[]', mode TEXT DEFAULT 'production', site_id INTEGER DEFAULT 0,
    state TEXT DEFAULT 'stopped', enabled INTEGER DEFAULT 1, owner_id INTEGER DEFAULT 0, created INTEGER);
""")

# --------------------------------------------------------------------------- runtime catalog
RUNTIMES = {
    "node": {"name": "Node.js", "install": "npm install", "presets": [
        ["npm start", "npm start"], ["node server.js", "node server.js"], ["node app.js", "node app.js"],
        ["Next.js", "npm run start -- -p $PORT"], ["Nuxt 3", "node .output/server/index.mjs"],
        ["NestJS", "node dist/main.js"], ["Express (index.js)", "node index.js"]]},
    "python": {"name": "Python", "install": "Create venv & pip install", "presets": [
        ["Gunicorn (Flask app:app)", "gunicorn -w 2 -b 127.0.0.1:$PORT app:app"],
        ["Django (gunicorn)", "gunicorn -w 2 -b 127.0.0.1:$PORT project.wsgi"],
        ["FastAPI (uvicorn)", "uvicorn main:app --host 127.0.0.1 --port $PORT"],
        ["Flask dev server", "flask run --host 127.0.0.1 --port $PORT"],
        ["python app.py", "python app.py"]]},
    "java": {"name": "Java", "install": None, "presets": [
        ["java -jar app.jar", "java -jar app.jar --server.port=$PORT"],
        ["Spring Boot", "java -Xms128m -Xmx512m -jar target/app.jar --server.port=$PORT"]]},
    "go": {"name": "Go", "install": "go build", "presets": [["./app", "./app"], ["go run .", "go run ."]]},
    "ruby": {"name": "Ruby", "install": "bundle install", "presets": [
        ["Puma", "bundle exec puma -b tcp://127.0.0.1:$PORT"],
        ["Rails server", "bundle exec rails server -b 127.0.0.1 -p $PORT"]]},
    "dotnet": {"name": ".NET", "install": "dotnet publish", "presets": [
        ["dotnet App.dll", "dotnet publish/App.dll --urls http://127.0.0.1:$PORT"],
        ["dotnet run", "dotnet run --urls http://127.0.0.1:$PORT"]]},
    "bun": {"name": "Bun", "install": "bun install", "presets": [["bun run start", "bun run start"],
                                                                 ["bun index.ts", "bun index.ts"]]},
    "deno": {"name": "Deno", "install": None, "presets": [
        ["deno run main.ts", "deno run --allow-net --allow-env --allow-read main.ts"],
        ["deno task start", "deno task start"]]},
    "custom": {"name": "Custom", "install": None, "presets": [["./start.sh", "./start.sh"]]},
}

DEMO_VERSIONS = {
    "node": [("system", "System node v20.18.0", "/usr/bin")],
    "python": [("3.12", "Python 3.12.3", "/usr/bin"), ("3.11", "Python 3.11.9", "/usr/bin"),
               ("3.10", "Python 3.10.14", "/usr/local/bin")],
    "java": [("java-21-openjdk-amd64", "OpenJDK 21.0.4", "/usr/lib/jvm/java-21-openjdk-amd64/bin"),
             ("java-17-openjdk-amd64", "OpenJDK 17.0.12", "/usr/lib/jvm/java-17-openjdk-amd64/bin")],
    "go": [("system", "go1.22.2 linux/amd64", "/usr/bin")],
    "ruby": [("system", "ruby 3.2.3", "/usr/bin")],
    "dotnet": [("system", ".NET SDK 8.0.404", "/usr/bin")],
    "bun": [("system", "Bun 1.1.34", "/usr/local/bin")],
    "deno": [("system", "deno 2.0.6", "/usr/local/bin")],
}
SYSTEM_BIN = {"node": "node", "go": "go", "ruby": "ruby", "dotnet": "dotnet", "bun": "bun", "deno": "deno",
              "java": "java"}
VERSION_CMD = {"node": ["--version"], "go": ["version"], "ruby": ["-v"], "dotnet": ["--version"],
               "bun": ["--version"], "deno": ["--version"], "java": ["-version"]}

if DEMO and not glob.glob(os.path.join(NODE_DIR, "*", ".version")):
    core.write_file(os.path.join(NODE_DIR, "22", ".version"), "v22.11.0\n")


def _first_line(cmd):
    code, out = core.run(cmd, timeout=10)
    return out.strip().splitlines()[0].strip() if code == 0 and out.strip() else ""


def managed_node():
    out = []
    for d in sorted(glob.glob(os.path.join(NODE_DIR, "*")), key=lambda p: os.path.basename(p)):
        major = os.path.basename(d)
        if not major.isdigit():
            continue
        ver = core.read_file(os.path.join(d, ".version")).strip()
        if not DEMO:
            if not os.path.exists(os.path.join(d, "bin", "node")):
                continue
            ver = ver or _first_line([os.path.join(d, "bin", "node"), "--version"])
        if ver:
            out.append({"major": major, "version": ver, "path": d})
    return out


_vcache = {}


def detect_versions(rt):
    """Installed versions of a runtime: [{id, label, bin}] (bin = directory added to PATH)."""
    if rt == "custom":
        return [{"id": "system", "label": "System PATH", "bin": ""}]
    hit = _vcache.get(rt)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    out = []
    if rt == "node":
        out += [{"id": m["major"], "label": f"Node.js {m['version']} (managed)", "bin": os.path.join(m["path"], "bin")}
                for m in reversed(managed_node())]
    if DEMO:
        out += [{"id": i, "label": l, "bin": b} for i, l, b in DEMO_VERSIONS.get(rt, [])]
    elif rt == "python":
        seen = set()
        for p in sorted(glob.glob("/usr/bin/python3.*") + glob.glob("/usr/local/bin/python3.*"), reverse=True):
            v = os.path.basename(p)[len("python"):]
            if re.match(r"^3\.\d+$", v) and v not in seen and os.access(p, os.X_OK):
                seen.add(v)
                out.append({"id": v, "label": _first_line([p, "--version"]) or f"Python {v}", "bin": os.path.dirname(p)})
    else:
        if rt == "java":
            seen = set()
            for p in sorted(glob.glob("/usr/lib/jvm/*/bin/java"), reverse=True):
                real = os.path.realpath(p)
                if real in seen:
                    continue
                seen.add(real)
                jvm = os.path.basename(os.path.dirname(os.path.dirname(p)))
                out.append({"id": jvm, "label": jvm, "bin": os.path.dirname(p)})
        if rt == "go" and os.path.exists("/usr/local/go/bin/go"):
            out.append({"id": "local", "label": _first_line(["/usr/local/go/bin/go", "version"]) or "Go (/usr/local/go)",
                        "bin": "/usr/local/go/bin"})
        exe = shutil.which(SYSTEM_BIN[rt])
        if exe:
            label = _first_line([exe] + VERSION_CMD[rt]) or SYSTEM_BIN[rt]
            out.append({"id": "system", "label": f"System {label}"[:80], "bin": os.path.dirname(exe)})
    _vcache[rt] = (time.time(), out)
    return out


def resolve_version(rt, vid):
    vers = detect_versions(rt)
    if not vid and vers:
        return vers[0]
    for v in vers:
        if v["id"] == vid:
            return v
    raise PanelError(f"{RUNTIMES[rt]['name']} {'version ' + vid + ' ' if vid else ''}is not installed on this server"
                     + (" - install it from Node.js versions or the App Store first" if rt == "node" else
                        " - ask the administrator to install it from the App Store"))


# --------------------------------------------------------------------------- helpers
def unit_name(app):
    return f"eclat-app-{app['name']}.service"


def unit_path(app):
    return os.path.join(UNIT_DIR, unit_name(app))


def env_path(app):
    return os.path.join(ENV_DIR, f"{app['name']}.env")


def owner_of(app):
    u = core.user_by_id(app.get("owner_id") or 0)
    return u if u and u["role"] == "customer" else None


def linux_user(owner):
    return owner["username"] if owner else "www-data"


def app_base(owner):
    return core.home_of(owner) if owner else ADMIN_BASE


def get_app(aid):
    return core.own(query("SELECT * FROM runtime_apps WHERE id=?", (aid,), one=True), "App")


def under(path, base):
    path, base = os.path.realpath(path), os.path.realpath(base)
    return path.startswith(base + os.sep)


def resolve_root(raw, owner, name):
    """App folder confined to the owner's home (customers) or /www (admin)."""
    base = app_base(owner)
    raw = (raw or "").strip().replace("\\", "/")
    check("\n" not in raw and "\x00" not in raw, "Invalid folder")
    if not raw:
        rel = f"apps/{name}"
    else:
        if raw.startswith("~/"):
            raw = raw[2:]
        nb = os.path.normpath(base).replace("\\", "/")
        if raw == nb or raw.startswith(nb + "/"):
            rel = raw[len(nb):]
        elif raw.startswith("/") and not owner:
            raise PanelError(f"The app folder must be inside {base}")
        else:
            rel = raw
    parts = [p for p in rel.strip("/").split("/") if p]
    check(parts and all(PART_RE.match(p) and p not in (".", "..") for p in parts),
          "Folder may only contain letters, digits, dot, dash and underscore")
    root = os.path.join(base, *parts)
    check(under(root, base), f"The app folder must be inside {base}")
    if not owner:
        for bad in (core.SERVER_DIR, core.BACKUP_DIR, core.CUSTOMERS_DIR, core.WWW_LOGS):
            check(not (os.path.realpath(root) == os.path.realpath(bad) or under(root, bad)),
                  "Choose a folder outside the panel's system folders")
    return root


def valid_env(items):
    out, keys = [], set()
    check(isinstance(items, list), "Invalid environment variables")
    for it in items[:100]:
        k = str((it or {}).get("key", "")).strip()
        v = str((it or {}).get("value", ""))
        if not k and not v:
            continue
        check(ENV_KEY_RE.match(k), f"Invalid variable name: {k or '(empty)'} (letters, digits, underscore)")
        check(k.upper() not in RESERVED_ENV, f"{k} is set by the panel and cannot be overridden")
        check(k not in keys, f"Duplicate variable {k}")
        check(len(v) <= 4096 and not any(c in v for c in "\n\r\x00"), f"Value of {k} must be a single line")
        keys.add(k)
        out.append({"key": k, "value": v})
    return out


def valid_command(cmd):
    cmd = str(cmd or "").strip()
    check(cmd, "Enter the startup command")
    check(len(cmd) <= 1000 and not any(c in cmd for c in "\n\r\x00"), "The startup command must be a single line")
    return cmd


def port_in_use(port):
    if DEMO:
        return False
    try:
        import psutil
        return any(c.laddr and c.laddr.port == port and c.status == "LISTEN"
                   for c in psutil.net_connections(kind="inet"))
    except Exception:  # noqa: BLE001
        return False


def valid_port(port, exclude_id=0):
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise PanelError("Port must be a number")
    check(1024 <= port <= 65535, "Port must be between 1024 and 65535")
    check(port not in (8888,), "That port is used by the panel")
    check(not query("SELECT id FROM runtime_apps WHERE port=? AND id<>?", (port, exclude_id), one=True),
          f"Port {port} is already used by another app")
    return port


def free_port():
    used = {r["port"] for r in query("SELECT port FROM runtime_apps")}
    used |= {r["proxy_port"] for r in query("SELECT proxy_port FROM sites WHERE type='proxy'")}
    for p in range(PORT_MIN, PORT_MAX + 1):
        if p not in used and not port_in_use(p):
            return p
    raise PanelError("No free port left in 3000-3999 - enter one manually")


def safe_write(path, content, mode, owner_user, base):
    """Write a file as root inside a folder the customer controls without following symlinks."""
    d = os.path.dirname(path)
    check(under(path, base) or os.path.realpath(d) == os.path.realpath(base), "Unsafe path")
    if DEMO:
        core.write_file(path, content)
        return
    os.makedirs(d, exist_ok=True)
    check(under(d, base) or os.path.realpath(d) == os.path.realpath(base), "Unsafe path")
    if os.path.islink(path):
        os.unlink(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    try:
        os.write(fd, content.encode())
        os.fchmod(fd, mode)
        import pwd
        pw = pwd.getpwnam(owner_user)
        os.fchown(fd, pw.pw_uid, pw.pw_gid)
    finally:
        os.close(fd)


def sd_quote(s):
    """Quote a string for a systemd ExecStart= argument (no $VAR or %specifier expansion)."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$").replace("%", "%%") + '"'


def env_line(v):
    """Environment= value: specifiers (%) are expanded by systemd, $VAR is not."""
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def path_dirs(app):
    dirs = []
    if app["runtime"] == "python":
        dirs.append(os.path.join(app["root"], "venv", "bin"))
    if app["runtime"] in ("node", "bun"):
        dirs.append(os.path.join(app["root"], "node_modules", ".bin"))
    if app["runtime"] == "go":
        dirs.append(app["root"])
    try:
        b = resolve_version(app["runtime"], app["version"])["bin"]
    except PanelError:
        b = os.path.join(NODE_DIR, app["version"], "bin") if app["runtime"] == "node" and app["version"].isdigit() else ""
    if b:
        dirs.append(b)
    return dirs


def render_unit(app):
    owner = owner_of(app)
    user = linux_user(owner)
    root = app["root"]
    path = ":".join(path_dirs(app) + [DEFAULT_PATH])
    log = os.path.join(root, "logs", "app.log")
    # bash -l re-reads /etc/profile (which resets PATH on Debian), so prepend the runtime dirs again;
    # the redirect is done by the app user's own shell (never root) -> symlinked logs can't escalate
    pre = f"export PATH={shlex.quote(':'.join(path_dirs(app)))}:\"$PATH\"; " if path_dirs(app) else ""
    script = f"{pre}exec >> {shlex.quote(log)} 2>&1; {app['command']}"
    envs = {"PORT": str(app["port"]), "HOST": "127.0.0.1", "NODE_ENV": app["mode"], "APP_ENV": app["mode"]}
    if app["runtime"] == "python":
        envs["PYTHONUNBUFFERED"] = "1"
    if app["runtime"] == "dotnet":
        envs["ASPNETCORE_ENVIRONMENT"] = "Production" if app["mode"] == "production" else "Development"
        envs["DOTNET_CLI_HOME"] = root
    if app["runtime"] == "ruby":
        envs["RAILS_ENV"] = envs["RACK_ENV"] = app["mode"]
    env_lines = "".join(f'Environment="{k}={env_line(v)}"\n' for k, v in [("PATH", path)] + list(envs.items()))
    try:   # customer's slice (eclat-<user>.slice) + per-app RAM/CPU cap, see modules/resources.py
        from modules.resources import unit_limit_lines
        limit_lines = unit_limit_lines(app)
    except Exception:  # noqa: BLE001
        limit_lines = ""
    return f"""# Managed by Eclatrecon Panel - app {app['name']} ({app['runtime']}). Edit it in the panel.
[Unit]
Description=Eclat app {app['name']} ({RUNTIMES[app['runtime']]['name']})
After=network.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=simple
User={user}
Group={user}
WorkingDirectory={root}
{env_lines}EnvironmentFile=-{env_path(app)}
ExecStart=/bin/bash -lc {sd_quote(script)}
Restart=always
RestartSec=5
KillMode=mixed
TimeoutStopSec=20
StandardOutput=journal
StandardError=journal
NoNewPrivileges=true
PrivateTmp=true
LimitNOFILE=65535
CPUAccounting=yes
MemoryAccounting=yes
{limit_lines}
[Install]
WantedBy=multi-user.target
"""


def render_env(app):
    items = json.loads(app.get("env") or "[]")
    head = f"# Managed by Eclatrecon Panel - environment of app {app['name']}. Edit it in the panel.\n"
    return head + "".join(f'{i["key"]}="{i["value"].replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}"\n'
                          for i in items)


def systemctl(*args):
    return core.run(["systemctl", *args], timeout=60)


def write_unit(app):
    """(Re)write unit + env files and reload systemd."""
    owner = owner_of(app)
    user = linux_user(owner)
    base = app_base(owner)
    env = render_env(app)
    core.write_file(env_path(app), env, 0o600)
    safe_write(os.path.join(app["root"], ".eclat.env"), env, 0o600, user, base)
    log = os.path.join(app["root"], "logs", "app.log")
    if not os.path.exists(log):
        safe_write(log, "", 0o640, user, base)
    core.write_file(unit_path(app), render_unit(app), 0o644)
    systemctl("daemon-reload")


def status_of(app):
    """Status + resource usage from one `systemctl show` call (demo: stored state, sample usage)."""
    if DEMO:
        on = app["state"] == "running"
        seed = sum(map(ord, app["name"]))
        return {"status": "active" if on else "inactive", "pid": 1000 + seed % 9000 if on else 0,
                "cpu": round((seed % 37) / 10, 1) if on else 0, "mem": (40 + seed % 180) * 1024 * 1024 if on else 0,
                "since": int(app["created"] or 0) if on else 0}
    code, out = systemctl("show", unit_name(app), "-p", "ActiveState", "-p", "MainPID", "-p", "MemoryCurrent",
                          "-p", "CPUUsageNSec", "-p", "ActiveEnterTimestampMonotonic")
    kv = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    st = kv.get("ActiveState") or "unknown"

    def num(k):
        try:
            return int(kv.get(k, "0"))
        except ValueError:
            return 0
    cpu = 0.0
    ns, now = num("CPUUsageNSec"), time.monotonic()
    prev = _cpu.get(app["name"])
    if prev and st == "active" and ns >= prev[1] and now > prev[0]:
        cpu = round((ns - prev[1]) / 1e9 / (now - prev[0]) * 100, 1)
    _cpu[app["name"]] = (now, ns)
    mem = num("MemoryCurrent")
    if mem > 1 << 50:   # "[not set]" / UINT64_MAX
        mem = 0
    return {"status": st, "pid": num("MainPID"), "cpu": cpu, "mem": mem, "since": 0}


_cpu = {}


def set_state(app, action):
    """action: start|stop|restart."""
    unit = unit_name(app)
    if action == "stop":
        code, out = systemctl("stop", unit)
        state = "stopped"
    else:
        code, out = systemctl(action, unit)
        state = "running"
    check(code == 0, f"systemctl {action} failed: {out[-800:]}")
    execute("UPDATE runtime_apps SET state=? WHERE id=?", (state, app["id"]))


# --------------------------------------------------------------------------- domains
def link_domain(app_like, opts, owner, port):
    """Publish an app through a website. Returns the site id (0 = none). Raises before any change on bad input."""
    mode = (opts.get("domain_mode") or "none").strip()
    from modules import sites
    if mode == "none":
        return 0
    if mode == "site":
        site = sites.get_site(int(opts.get("site_id") or 0))
        check((site.get("owner_id") or 0) == (owner["id"] if owner else 0),
              "The website must belong to the same account as the app")
        other = query("SELECT name FROM runtime_apps WHERE site_id=? AND id<>?", (site["id"], app_like.get("id") or 0), one=True)
        check(not other, f"{site['domain']} is already linked to app {other['name'] if other else ''}")
        new = dict(site, type="proxy", php="", proxy_port=port)
        sites.write_conf(new)
        execute("UPDATE sites SET type='proxy', php='', proxy_port=? WHERE id=?", (port, site["id"]))
        oplog("app_link_site", f"{app_like['name']} -> {site['domain']}")
        return site["id"]
    check(mode == "new", "Invalid domain option")
    domain = core.clean_domain(opts.get("domain"))
    check(not query("SELECT id FROM sites WHERE domain=?", (domain,), one=True), "A website with this domain already exists")
    core.check_limit("sites", owner)
    aliases = f"www.{domain}" if opts.get("www", True) and not domain.startswith("www.") and not domain.startswith("*.") else ""
    base = core.home_of(owner) if owner else core.WWW_ROOT
    site = {"domain": domain, "aliases": aliases, "root": os.path.join(base, domain), "type": "proxy", "php": "",
            "proxy_port": port, "ssl": 0, "ssl_type": "", "force_https": 0, "enabled": 1,
            "note": f"App {app_like['name']}", "owner_id": owner["id"] if owner else 0}
    check(under(site["root"], base), "Invalid domain folder")
    os.makedirs(site["root"], exist_ok=True)
    core.chown_owner(site["root"], owner)
    sites.write_conf(site)
    sid = execute("INSERT INTO sites(domain,aliases,root,type,php,proxy_port,ssl,ssl_type,force_https,"
                  "enabled,note,created,owner_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (domain, aliases, site["root"], "proxy", "", port, 0, "", 0, 1, site["note"],
                   int(time.time()), site["owner_id"]))
    oplog("site_create", f"{domain} (app {app_like['name']})")
    return sid


def sync_site_port(app):
    if not app.get("site_id"):
        return
    from modules import sites
    site = query("SELECT * FROM sites WHERE id=?", (app["site_id"],), one=True)
    if site and site["type"] == "proxy" and site["proxy_port"] != app["port"]:
        sites.write_conf(dict(site, proxy_port=app["port"]))
        execute("UPDATE sites SET proxy_port=? WHERE id=?", (app["port"], site["id"]))


# --------------------------------------------------------------------------- routes
def own_sites(owner_id):
    rows = query("SELECT s.id, s.domain, s.type, s.ssl, COALESCE(a.name,'') AS app FROM sites s "
                 "LEFT JOIN runtime_apps a ON a.site_id=s.id WHERE s.owner_id=? ORDER BY s.domain", (owner_id,))
    return rows


@bp.get("/meta")
def meta():
    """Runtimes with presets + installed versions, a suggested port and the sites that can be linked."""
    rts = []
    for k, r in RUNTIMES.items():
        rts.append({"key": k, "name": r["name"], "install": r["install"], "presets": r["presets"],
                    "versions": [{"id": v["id"], "label": v["label"]} for v in detect_versions(k)]})
    u = core.me()
    owner_id = 0 if core.is_admin() else u["id"]
    try:
        port = free_port()
    except PanelError:
        port = ""
    data = {"runtimes": rts, "port": port, "sites": own_sites(owner_id),
            "base": "~" if not core.is_admin() else ADMIN_BASE, "max": None if core.is_admin() else MAX_APPS_PER_CUSTOMER}
    if core.is_admin():
        data["sites_by_owner"] = {str(r["owner_id"]): [] for r in query("SELECT DISTINCT owner_id FROM sites")}
        for oid in list(data["sites_by_owner"]):
            data["sites_by_owner"][oid] = own_sites(int(oid))
    return ok(data)


def view_row(a, sites_by_id):
    st = status_of(a)
    site = sites_by_id.get(a["site_id"])
    owner = owner_of(a)
    base = app_base(owner)
    rel = os.path.relpath(a["root"], base).replace("\\", "/")
    return {k: a[k] for k in ("id", "name", "runtime", "version", "root", "command", "port", "mode", "site_id",
                              "enabled", "owner_id", "created")} | {
        "env": json.loads(a["env"] or "[]"), "unit": unit_name(a), **st,
        "root_v": ("~/" + rel) if owner else a["root"], "owner": owner["username"] if owner else "",
        "domain": site["domain"] if site else "", "ssl": site["ssl"] if site else 0,
        "runtime_name": RUNTIMES.get(a["runtime"], {}).get("name", a["runtime"]),
        "version_label": next((v["label"] for v in detect_versions(a["runtime"]) if v["id"] == a["version"]), a["version"]),
        "install": RUNTIMES.get(a["runtime"], {}).get("install")}


@bp.get("/")
def list_apps():
    where, args = core.scope()
    apps = query(f"SELECT * FROM runtime_apps WHERE {where} ORDER BY id DESC", args)
    sites_by_id = {s["id"]: s for s in query("SELECT id, domain, ssl FROM sites")}
    return ok([view_row(a, sites_by_id) for a in apps])


@bp.post("/")
def create_app():
    d = core.json_body(request)
    owner = core.owner_for_new(d)
    if owner:
        n = query("SELECT COUNT(*) n FROM runtime_apps WHERE owner_id=?", (owner["id"],), one=True)["n"]
        check(n < MAX_APPS_PER_CUSTOMER, f"Each hosting account can run up to {MAX_APPS_PER_CUSTOMER} apps")
    name = str(d.get("name") or "").strip().lower()
    check(NAME_RE.match(name), "App name: 3-32 lowercase letters, digits and dashes, starting with a letter")
    check(not query("SELECT id FROM runtime_apps WHERE name=?", (name,), one=True), "An app with this name already exists")
    rt = d.get("runtime")
    check(rt in RUNTIMES, "Choose a runtime")
    ver = resolve_version(rt, str(d.get("version") or ""))["id"]
    root = resolve_root(d.get("root"), owner, name)
    check(not query("SELECT id FROM runtime_apps WHERE root=?", (root,), one=True), "Another app already uses this folder")
    command = valid_command(d.get("command"))
    port = valid_port(d.get("port") or free_port())
    check(not port_in_use(port), f"Port {port} is already in use on this server")
    env = valid_env(d.get("env") or [])
    mode = "development" if d.get("mode") == "development" else "production"
    app = {"id": 0, "name": name, "runtime": rt, "version": ver, "root": root, "command": command, "port": port,
           "env": json.dumps(env), "mode": mode, "owner_id": owner["id"] if owner else 0, "state": "stopped",
           "enabled": 1, "created": int(time.time()), "site_id": 0}
    site_id = link_domain(app, d, owner, port)      # raises before anything is written on bad input
    app["site_id"] = site_id
    fresh = not os.path.isdir(root) or not os.listdir(root)
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    core.chown_owner(root, owner)
    write_unit(app)
    app["id"] = execute("INSERT INTO runtime_apps(name,runtime,version,root,command,port,env,mode,site_id,state,enabled,"
                        "owner_id,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (name, rt, ver, root, command, port, app["env"], mode, site_id, "stopped", 1,
                         app["owner_id"], app["created"]))
    systemctl("enable", unit_name(app))
    started = False
    if d.get("start", True) and not fresh:
        code, _ = systemctl("restart", unit_name(app))
        if code == 0:
            execute("UPDATE runtime_apps SET state='running' WHERE id=?", (app["id"],))
            started = True
    oplog("app_create", f"{name} ({rt} {ver}) :{port}")
    msg = "App created and started" if started else \
        "App created - upload your code to the folder, install dependencies, then start it"
    return ok({"id": app["id"], "root": root, "port": port, "site_id": site_id, "started": started}, msg)


@bp.post("/<int:aid>/update")
def update_app(aid):
    app = get_app(aid)
    d = core.json_body(request)
    new = dict(app)
    if "command" in d:
        new["command"] = valid_command(d.get("command"))
    if "env" in d:
        new["env"] = json.dumps(valid_env(d.get("env") or []))
    if "port" in d:
        new["port"] = valid_port(d.get("port"), aid)
        if new["port"] != app["port"]:
            check(not port_in_use(new["port"]), f"Port {new['port']} is already in use on this server")
    if "mode" in d:
        new["mode"] = "development" if d.get("mode") == "development" else "production"
    if "version" in d:
        new["version"] = resolve_version(app["runtime"], str(d.get("version") or ""))["id"]
    sync_site_port(new)
    write_unit(new)
    execute("UPDATE runtime_apps SET command=?, env=?, port=?, mode=?, version=? WHERE id=?",
            (new["command"], new["env"], new["port"], new["mode"], new["version"], aid))
    restarted = False
    if status_of(app)["status"] in ("active", "activating", "failed") or app["state"] == "running":
        set_state(new, "restart")
        restarted = True
    oplog("app_update", app["name"])
    return ok({"restarted": restarted}, "Saved and restarted" if restarted else "Saved")


@bp.post("/<int:aid>/domain")
def change_domain(aid):
    """Link to an existing website, create a new one, or unlink (the site is kept)."""
    app = get_app(aid)
    d = core.json_body(request)
    owner = owner_of(app)
    if (d.get("domain_mode") or "none") == "none":
        execute("UPDATE runtime_apps SET site_id=0 WHERE id=?", (aid,))
        return ok(msg="Domain unlinked. The website still exists and proxies to the app port - change or delete it in Websites.")
    sid = link_domain(app, d, owner, app["port"])
    execute("UPDATE runtime_apps SET site_id=? WHERE id=?", (sid, aid))
    return ok({"site_id": sid}, "Domain linked")


@bp.post("/<int:aid>/<action>")
def app_action(aid, action):
    check(action in ("start", "stop", "restart"), "Unknown action")
    app = get_app(aid)
    if action != "stop" and not os.path.exists(unit_path(app)):
        write_unit(app)
    set_state(app, action)
    if action == "start":
        systemctl("enable", unit_name(app))
        execute("UPDATE runtime_apps SET enabled=1 WHERE id=?", (aid,))
    if action == "stop":
        systemctl("disable", unit_name(app))
        execute("UPDATE runtime_apps SET enabled=0 WHERE id=?", (aid,))
    oplog(f"app_{action}", app["name"])
    return ok(msg={"start": "App started", "stop": "App stopped", "restart": "App restarted"}[action])


def install_steps(app, build=False):
    owner = owner_of(app)
    q = shlex.quote
    root = app["root"]
    home = core.home_of(owner) if owner else root
    dirs = ":".join(path_dirs(app))
    pre = f"export HOME={q(home)}" + (f" PATH={q(dirs)}:\"$PATH\"" if dirs else "") + f"; cd {q(root)} && "
    rt = app["runtime"]
    if rt == "python":
        v = resolve_version("python", app["version"])
        py = os.path.join(v["bin"], f"python{v['id']}") if re.match(r"^3\.\d+$", v["id"]) else "python3"
        cmd = (f"{q(py)} -m venv venv && venv/bin/pip install --upgrade pip wheel && "
               f"if [ -f requirements.txt ]; then venv/bin/pip install -r requirements.txt; "
               f"else echo 'No requirements.txt found - venv created'; fi")
    elif rt == "node":
        cmd = "if [ -f package-lock.json ]; then npm ci; else npm install; fi"
        if build:
            cmd += " && npm run build --if-present"
    elif rt == "bun":
        cmd = "bun install" + (" && bun run build" if build else "")
    elif rt == "go":
        cmd = "go build -o app ."
    elif rt == "ruby":
        cmd = "bundle config set --local path vendor/bundle && bundle install"
    elif rt == "dotnet":
        cmd = "dotnet publish -c Release -o publish"
    else:
        raise PanelError("This runtime has no dependency install step")
    steps = [core.run_as(owner, pre + cmd)]
    if not owner:   # admin apps run as www-data
        steps.append(f"chown -R www-data:www-data {q(root)}")
    return steps


@bp.post("/<int:aid>/install")
def install_deps(aid):
    app = get_app(aid)
    d = core.json_body(request)
    steps = install_steps(app, bool(d.get("build")))
    if d.get("restart", True) and app["state"] == "running":
        steps.append(lambda w: (set_state(app, "restart"), w("App restarted")))
    tid = core.start_task(f"{RUNTIMES[app['runtime']]['install']}: {app['name']}", steps)
    oplog("app_install", app["name"])
    return ok({"task": tid}, "Started")


DEMO_LOG = """[{t}] Starting {name} ({cmd})
[{t}] Server listening on http://127.0.0.1:{port}
[{t}] GET / 200 4.1 ms
[{t}] GET /api/health 200 0.8 ms
"""


@bp.get("/<int:aid>/logs")
def app_logs(aid):
    app = get_app(aid)
    n = max(20, min(int(request.args.get("lines") or 300), 2000))
    if request.args.get("type") == "journal":
        if DEMO:
            return ok(f"-- Logs for {unit_name(app)} --\nStarted Eclat app {app['name']}.\n")
        code, out = core.run(["journalctl", "-u", unit_name(app), "-n", str(n), "--no-pager", "-o", "short-iso"])
        return ok(out)
    log = os.path.join(app["root"], "logs", "app.log")
    if DEMO and not core.read_file(log).strip():
        return ok(DEMO_LOG.format(t=time.strftime("%Y-%m-%d %H:%M:%S"), port=app["port"], name=app["name"], cmd=app["command"]))
    if not DEMO and os.path.islink(log):
        return ok("(log file is a symlink - refusing to read it)")
    return ok(core.tail(log, n))


@bp.post("/<int:aid>/logs/clear")
def clear_logs(aid):
    app = get_app(aid)
    safe_write(os.path.join(app["root"], "logs", "app.log"), "", 0o640, linux_user(owner_of(app)), app_base(owner_of(app)))
    return ok(msg="Log cleared")


@bp.get("/<int:aid>/unit")
def show_unit(aid):
    app = get_app(aid)
    return ok({"unit": core.read_file(unit_path(app)) or render_unit(app), "path": unit_path(app)})


def remove_app(app, remove_files=False):
    unit = unit_name(app)
    systemctl("stop", unit)
    systemctl("disable", unit)
    for p in (unit_path(app), env_path(app)):
        if os.path.exists(p):
            os.remove(p)
    systemctl("daemon-reload")
    systemctl("reset-failed", unit)
    owner = owner_of(app)
    base = app_base(owner)
    if remove_files and under(app["root"], base) and os.path.isdir(app["root"]) and not os.path.islink(app["root"]):
        shutil.rmtree(app["root"], ignore_errors=True)
    execute("DELETE FROM runtime_apps WHERE id=?", (app["id"],))


@bp.post("/<int:aid>/delete")
def delete_app(aid):
    app = get_app(aid)
    d = core.json_body(request)
    site = query("SELECT domain FROM sites WHERE id=?", (app["site_id"],), one=True) if app["site_id"] else None
    remove_app(app, bool(d.get("remove_files")))
    oplog("app_delete", app["name"])
    msg = "App deleted"
    if site:
        msg += f". The website {site['domain']} was kept and still proxies to port {app['port']}."
    return ok(msg=msg)


# --------------------------------------------------------------------------- tenancy hooks
def stop_all_for_user(user_id):
    """Suspension: stop and disable every app of a customer (the enabled flag is kept for restore)."""
    for a in query("SELECT * FROM runtime_apps WHERE owner_id=?", (user_id,)):
        systemctl("stop", unit_name(a))
        systemctl("disable", unit_name(a))
        execute("UPDATE runtime_apps SET state='stopped' WHERE id=?", (a["id"],))


def start_all_for_user(user_id):
    """Unsuspension: start the apps that were enabled before."""
    for a in query("SELECT * FROM runtime_apps WHERE owner_id=? AND enabled=1", (user_id,)):
        if not os.path.exists(unit_path(a)):
            write_unit(a)
        code, _ = systemctl("enable", "--now", unit_name(a))
        if code == 0:
            execute("UPDATE runtime_apps SET state='running' WHERE id=?", (a["id"],))


def delete_all_for_user(user_id, remove_files=False):
    for a in query("SELECT * FROM runtime_apps WHERE owner_id=?", (user_id,)):
        remove_app(a, remove_files)


# --------------------------------------------------------------------------- Node.js version manager (admin)
NODE_ARCH = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64", "armv7l": "armv7l",
             "ppc64le": "ppc64le", "s390x": "s390x"}


@bp.get("/node")
def node_list():
    core.admin_only()
    inst = managed_node()
    for m in inst:
        m["used_by"] = [r["name"] for r in query("SELECT name FROM runtime_apps WHERE runtime='node' AND version=?",
                                                 (m["major"],))]
    sysnode = next((v["label"] for v in detect_versions("node") if v["id"] == "system"), "")
    return ok({"installed": inst, "available": NODE_MAJORS, "system": sysnode,
               "arch": NODE_ARCH.get(platform.machine().lower(), platform.machine())})


@bp.post("/node/install")
def node_install():
    core.admin_only()
    major = str(core.json_body(request).get("major") or "")
    check(major in NODE_MAJORS, "Choose a supported Node.js version")
    dest = os.path.join(NODE_DIR, major)

    def step(w):
        if DEMO:
            time.sleep(0.5)
            core.write_file(os.path.join(dest, ".version"), {"18": "v18.20.5", "20": "v20.18.1", "22": "v22.11.0",
                                                             "24": "v24.1.0"}[major] + "\n")
            w(f"[demo] Node.js {major} installed to {dest}")
            return
        arch = NODE_ARCH.get(platform.machine().lower())
        check(arch, f"Unsupported CPU architecture {platform.machine()}")
        w("Fetching release index from nodejs.org ...")
        with urllib.request.urlopen("https://nodejs.org/dist/index.json", timeout=30) as r:
            idx = json.load(r)
        rel = next((x for x in idx if x["version"].startswith(f"v{major}.")), None)
        check(rel, f"No Node.js {major} release found")
        ver = rel["version"]
        fname = f"node-{ver}-linux-{arch}.tar.xz"
        base = f"https://nodejs.org/dist/{ver}/"
        with urllib.request.urlopen(base + "SHASUMS256.txt", timeout=30) as r:
            sums = r.read().decode()
        expected = next((l.split()[0] for l in sums.splitlines() if l.strip().endswith("  " + fname)), None)
        check(expected, f"Checksum for {fname} not published")
        tmp = tempfile.mkdtemp(prefix="eclat-node-")
        try:
            tgz = os.path.join(tmp, fname)
            w(f"Downloading {base}{fname} ...")
            h = hashlib.sha256()
            with urllib.request.urlopen(base + fname, timeout=60) as r, open(tgz, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
            check(h.hexdigest() == expected, "SHA-256 checksum mismatch - download corrupted")
            w("Checksum verified (SHA-256). Extracting ...")
            out = os.path.join(tmp, "x")
            with tarfile.open(tgz, "r:xz") as tar:
                try:
                    tar.extractall(out, filter="data")
                except TypeError:
                    tar.extractall(out)  # noqa: S202 - official, checksum-verified tarball
            src = os.path.join(out, fname[:-len(".tar.xz")])
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            shutil.move(src, dest)
            core.write_file(os.path.join(dest, ".version"), ver + "\n")
            core.run(["chmod", "-R", "a+rX", dest])
            w(f"Node.js {ver} installed to {dest}")
            code, o = core.run([os.path.join(dest, "bin", "node"), "--version"])
            w(f"node --version: {o}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        _vcache.pop("node", None)

    def done(w):
        _vcache.pop("node", None)
    tid = core.start_task(f"Install Node.js {major}", [step, done])
    oplog("node_install", major)
    return ok({"task": tid}, "Installing")


@bp.post("/node/remove")
def node_remove():
    core.admin_only()
    major = str(core.json_body(request).get("major") or "")
    check(major.isdigit(), "Invalid version")
    dest = os.path.join(NODE_DIR, major)
    check(os.path.isdir(dest), "Version not installed")
    used = [r["name"] for r in query("SELECT name FROM runtime_apps WHERE runtime='node' AND version=?", (major,))]
    check(not used, f"Node.js {major} is used by: {', '.join(used)}. Switch those apps to another version first.")
    shutil.rmtree(dest, ignore_errors=True)
    _vcache.pop("node", None)
    oplog("node_remove", major)
    return ok(msg=f"Node.js {major} removed")


# hooks called by accounts.set_suspended / delete_customer
def on_customer_suspend(uid, on):
    (stop_all_for_user if on else start_all_for_user)(uid)


def on_customer_delete(uid):
    delete_all_for_user(uid, True)


def on_site_delete(site):
    """Unlink apps from a deleted website (the app keeps running on its port)."""
    execute("UPDATE runtime_apps SET site_id=0 WHERE site_id=?", (site["id"],))
