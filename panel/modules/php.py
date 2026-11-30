"""PHP manager: installed versions, extensions, default CLI version, FPM pool limits."""
import os
import re

from flask import Blueprint, request

import core
from core import ok, query, oplog, check, DEMO

bp = Blueprint("php", __name__, url_prefix="/api/php")
ALL_VERSIONS = ["8.4", "8.3", "8.2", "8.1", "8.0", "7.4"]
EXTENSIONS = ["mysql", "pgsql", "sqlite3", "curl", "gd", "imagick", "mbstring", "xml", "zip", "intl", "bcmath",
              "soap", "opcache", "redis", "memcached", "mongodb", "apcu", "xdebug", "ldap", "imap", "gmp",
              "readline", "tidy", "xsl", "igbinary", "msgpack", "swoole", "yaml", "ssh2", "grpc"]
EXT_RE = re.compile(r"^[a-z0-9_]{2,20}$")
_demo_ext = {"mysqli", "curl", "gd", "mbstring", "xml", "zip", "intl", "opcache", "redis", "bcmath"}


def installed_versions():
    from modules.sites import php_versions
    return php_versions()


def check_v(v):
    check(v in installed_versions(), "PHP version not installed")


def loaded_modules(v):
    if DEMO:
        return sorted(_demo_ext)
    code, out = core.run([f"/usr/bin/php{v}", "-m"])
    return sorted({m.strip().lower() for m in out.splitlines() if m.strip() and not m.startswith("[")}) if code == 0 else []


def default_cli():
    if DEMO:
        return "8.3"
    target = os.path.realpath("/usr/bin/php") if os.path.exists("/usr/bin/php") else ""
    m = re.search(r"php(\d\.\d)$", target)
    return m.group(1) if m else ""


@bp.get("/")
def overview():
    inst = installed_versions()
    out = []
    for v in ALL_VERSIONS:
        row = {"version": v, "installed": v in inst, "state": "", "sites": 0}
        if row["installed"]:
            row["sites"] = query("SELECT COUNT(*) n FROM sites WHERE type='php' AND php=?", (v,), one=True)["n"]
            if DEMO:
                row["state"] = "active"
            else:
                _, st = core.run(["systemctl", "is-active", f"php{v}-fpm"])
                row["state"] = st.strip()
        out.append(row)
    return ok({"versions": out, "default_cli": default_cli()})


@bp.get("/<v>/extensions")
def extensions(v):
    check_v(v)
    loaded = set(loaded_modules(v))
    alias = {"mysql": "mysqli", "sqlite3": "sqlite3", "xml": "xml", "opcache": "zend opcache"}
    rows = [{"name": e, "installed": (alias.get(e, e) in loaded) or (e in loaded)} for e in EXTENSIONS]
    return ok({"extensions": rows, "loaded": sorted(loaded)})


@bp.post("/<v>/extensions/<name>/<action>")
def ext_action(v, name, action):
    check_v(v)
    check(EXT_RE.match(name) and name in EXTENSIONS, "Unknown extension")
    check(action in ("install", "uninstall"), "Invalid action")
    apt = "apt-get -o DPkg::Lock::Timeout=600 -y"
    steps = [f"{apt} install php{v}-{name}" if action == "install" else f"{apt} purge php{v}-{name}",
             f"systemctl restart php{v}-fpm"]
    if DEMO:
        (_demo_ext.add if action == "install" else _demo_ext.discard)("mysqli" if name == "mysql" else name)
    tid = core.start_task(f"{action.capitalize()} php{v}-{name}", steps)
    oplog(f"php_ext_{action}", f"{v} {name}")
    return ok({"task": tid}, "Started")


@bp.post("/default")
def set_default():
    v = core.json_body(request).get("version")
    check_v(v)
    core.must(["update-alternatives", "--set", "php", f"/usr/bin/php{v}"])
    oplog("php_default", v)
    return ok(msg=f"Default PHP CLI is now {v}")


# ----- FPM pool (process manager limits)
POOL_KEYS = ["pm", "pm.max_children", "pm.start_servers", "pm.min_spare_servers", "pm.max_spare_servers",
             "pm.max_requests"]


def pool_file(v):
    return os.path.join(core.SERVER_DIR, f"demo_pool_{v}.conf") if DEMO else f"/etc/php/{v}/fpm/pool.d/www.conf"


@bp.get("/<v>/pool")
def get_pool(v):
    check_v(v)
    vals = {}
    for line in core.read_file(pool_file(v)).splitlines():
        s = line.strip()
        if "=" in s and not s.startswith(";"):
            k, val = [x.strip() for x in s.split("=", 1)]
            if k in POOL_KEYS:
                vals[k] = val
    return ok({"values": vals, "keys": POOL_KEYS})


@bp.post("/<v>/pool")
def set_pool(v):
    check_v(v)
    data = core.json_body(request).get("values", {})
    path = pool_file(v)
    lines = core.read_file(path).splitlines()
    for k, val in data.items():
        check(k in POOL_KEYS, f"Unknown key {k}")
        val = str(val).strip()
        check(val in ("static", "dynamic", "ondemand") if k == "pm" else val.isdigit(), f"Invalid value for {k}")
        for i, line in enumerate(lines):
            s = line.strip().lstrip(";").strip()
            if "=" in s and s.split("=")[0].strip() == k:
                lines[i] = f"{k} = {val}"
                break
        else:
            lines.append(f"{k} = {val}")
    core.write_file(path, "\n".join(lines) + "\n")
    core.run(["systemctl", "restart", f"php{v}-fpm"])
    oplog("php_pool", v)
    return ok(msg="FPM pool saved and PHP restarted")
