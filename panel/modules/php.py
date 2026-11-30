"""PHP Manager (admin): versions, extensions, php.ini editor with backups, FPM pool defaults,
per-customer PHP-FPM masters, OPcache / FPM status, phpinfo viewer and per-site PHP versions.

Everything under /api/php is admin-only (app.py ADMIN_PREFIXES + before_request below).
The customer-facing PHP page lives in modules/myphp.py (/api/myphp) and reuses the helpers here.

Debian/Ubuntu layout (ondrej/php PPA or packages.sury.org):
  /usr/bin/phpX.Y, /usr/sbin/php-fpmX.Y, /etc/php/X.Y/{fpm,cli}/php.ini, /etc/php/X.Y/mods-available/*.ini,
  /etc/php/X.Y/{fpm,cli}/conf.d/NN-<module>.ini (phpenmod / phpdismod), /etc/php/X.Y/fpm/pool.d/www.conf.
Customer sites run in their own php-fpm master per version (modules/accounts.py: eclat-php-<user>-<ver>.service).
"""
import os
import re
import html
import glob
import time
import shlex
import struct
import socket
import secrets
import threading

from flask import Blueprint, request

import core
from core import ok, query, oplog, check, DEMO, PanelError

bp = Blueprint("php", __name__, url_prefix="/api/php")


@bp.before_request
def _admin_guard():
    core.admin_only()   # defence in depth: /api/php is also in app.py ADMIN_PREFIXES


# --------------------------------------------------------------------------- catalogue
ALL_VERSIONS = ["8.5", "8.4", "8.3", "8.2", "8.1", "8.0", "7.4", "7.3", "7.2", "7.1", "7.0", "5.6"]
# end of security support (php.net/supported-versions)
EOL = {"8.5": "2029-12-31", "8.4": "2028-12-31", "8.3": "2027-12-31", "8.2": "2026-12-31", "8.1": "2025-12-31",
       "8.0": "2023-11-26", "7.4": "2022-11-28", "7.3": "2021-12-06", "7.2": "2020-11-30", "7.1": "2019-12-01",
       "7.0": "2019-01-10", "5.6": "2018-12-31"}
VER_RE = re.compile(r"^\d\.\d$")
SAPIS = ("fpm", "cli")
EXTENSIONS = ["mysql", "pgsql", "sqlite3", "curl", "gd", "imagick", "mbstring", "xml", "zip", "intl", "bcmath",
              "soap", "opcache", "redis", "memcached", "mongodb", "apcu", "xdebug", "ldap", "imap", "gmp",
              "readline", "tidy", "xsl", "igbinary", "msgpack", "swoole", "yaml", "ssh2", "grpc"]
EXT_RE = re.compile(r"^[a-z0-9_]{2,20}$")
PKG_RE = re.compile(r"^php(\d\.\d)-([a-z0-9][a-z0-9.+-]{0,40})$")
MOD_RE = re.compile(r"^[a-z0-9_]{2,32}$")
APT = "apt-get -o DPkg::Lock::Timeout=600 -y"
# packages that are the PHP runtime itself (never removed from the Extensions tab)
CORE_PKGS = {"fpm", "cli", "common", "cgi", "phpdbg", "dev", "dbg", "embed"}
# packages that ship several modules (everything else: module name == package suffix)
PKG_MODULES = {
    "mysql": ["mysqlnd", "mysqli", "pdo_mysql"], "xml": ["dom", "simplexml", "xml", "xmlreader", "xmlwriter", "xsl"],
    "pgsql": ["pgsql", "pdo_pgsql"], "sqlite3": ["sqlite3", "pdo_sqlite"], "odbc": ["odbc", "pdo_odbc"],
    "interbase": ["interbase", "pdo_firebird"], "sybase": ["pdo_dblib"], "fpm": [], "cli": [], "cgi": [], "dev": [],
    "phpdbg": [], "common": ["calendar", "ctype", "exif", "ffi", "fileinfo", "ftp", "gettext", "iconv", "pdo", "phar",
                             "posix", "shmop", "sockets", "sysvmsg", "sysvsem", "sysvshm", "tokenizer"],
}
BUNDLES = {
    "wordpress": ("WordPress", ["mysql", "curl", "gd", "imagick", "intl", "mbstring", "xml", "zip", "opcache", "bcmath", "redis"]),
    "laravel": ("Laravel", ["mysql", "sqlite3", "curl", "mbstring", "xml", "zip", "bcmath", "intl", "gd", "redis", "opcache", "readline"]),
    "magento": ("Magento 2", ["mysql", "bcmath", "curl", "gd", "intl", "mbstring", "soap", "xml", "zip", "opcache", "redis", "imagick"]),
    "drupal": ("Drupal", ["mysql", "pgsql", "gd", "xml", "mbstring", "curl", "zip", "opcache", "apcu"]),
    "performance": ("Performance", ["opcache", "apcu", "redis", "igbinary", "memcached"]),
}
DEMO_DESC = {
    "amqp": "AMQP extension for RabbitMQ", "apcu": "APC User Cache", "ast": "Abstract Syntax Tree", "bcmath": "Bcmath arbitrary precision math",
    "bz2": "bzip2 compression", "cgi": "server-side, HTML-embedded scripting language (CGI binary)", "cli": "command-line interpreter",
    "common": "documentation, examples and common modules", "curl": "CURL module", "dba": "DBA module", "decimal": "arbitrary precision decimal",
    "dev": "files for PHP module development", "ds": "Data Structures", "enchant": "Enchant spelling module", "excimer": "Excimer profiler",
    "fpm": "FastCGI Process Manager", "gd": "GD module (images)", "gmp": "GMP module", "gnupg": "GnuPG bindings", "grpc": "gRPC",
    "http": "PECL HTTP module", "igbinary": "igbinary serializer", "imagick": "ImageMagick module", "imap": "IMAP module",
    "interbase": "Interbase module", "intl": "Internationalisation module", "ldap": "LDAP module", "mailparse": "Email message manipulation",
    "maxminddb": "MaxMind DB reader", "mbstring": "MBSTRING module", "memcached": "memcached extension", "mongodb": "MongoDB driver",
    "msgpack": "MessagePack serializer", "mysql": "MySQL module (mysqli, pdo_mysql)", "oauth": "OAuth 1.0 consumer and provider",
    "odbc": "ODBC module", "opcache": "Zend OpCache module", "pcov": "Code coverage driver", "pgsql": "PostgreSQL module",
    "phpdbg": "interactive debugger", "pspell": "pspell module", "raphf": "Resource and persistent handles factory",
    "readline": "readline module", "redis": "PHP extension for Redis", "snmp": "SNMP module", "soap": "SOAP module",
    "solr": "Apache Solr client", "sqlite3": "SQLite3 module", "ssh2": "Bindings for libssh2", "swoole": "Event-driven async framework",
    "sybase": "Sybase module", "tidy": "tidy module", "uuid": "UUID extension", "vips": "libvips image processing",
    "xdebug": "Xdebug debugger and profiler", "xml": "DOM, SimpleXML, XML, XSL module", "xmlrpc": "XMLRPC-EPI module",
    "yaml": "YAML-1.1 parser and emitter", "zip": "Zip module", "zmq": "ZeroMQ messaging", "protobuf": "Protocol Buffers",
}
DEMO_INSTALLED_PKGS = {"fpm", "cli", "common", "curl", "gd", "mbstring", "mysql", "xml", "zip", "intl", "opcache",
                       "readline", "bcmath", "redis", "imagick", "soap", "igbinary"}
BUILTIN_DEMO = ["core", "date", "filter", "hash", "json", "libxml", "openssl", "pcntl", "pcre", "random", "reflection",
                "session", "sodium", "spl", "standard", "zlib"]

# demo-mode state (lost on restart)
_D = {"installed": None, "default": "8.3", "state": {}, "pkgs": {}, "off": {}}
_lock = threading.Lock()


def _demo_init():
    if _D["installed"] is None:
        from modules.sites import php_versions
        _D["installed"] = set(php_versions())
        for v in _D["installed"]:
            _D["state"][v] = "active"
            _D["pkgs"][v] = set(DEMO_INSTALLED_PKGS)
            _D["off"][v] = {("xdebug", "fpm"), ("xdebug", "cli")}


def vkey(v):
    return [int(x) for x in v.split(".")]


# --------------------------------------------------------------------------- versions
def fpm_bin(v):
    return f"/usr/sbin/php-fpm{v}"


def cli_bin(v):
    return f"/usr/bin/php{v}"


def installed_versions():
    """Versions that can serve websites (FPM installed). Same contract as before (ascending list)."""
    if DEMO:
        _demo_init()
        return sorted(_D["installed"], key=vkey)
    vers = {os.path.basename(os.path.dirname(p)) for p in glob.glob("/etc/php/*/fpm")}
    vers |= {m.group(1) for p in glob.glob("/usr/sbin/php-fpm*") if (m := re.search(r"php-fpm(\d\.\d)$", p))}
    return sorted((v for v in vers if VER_RE.match(v) and os.path.exists(fpm_bin(v))), key=vkey)


def cli_versions():
    if DEMO:
        return installed_versions()
    return sorted({m.group(1) for p in glob.glob("/usr/bin/php*") if (m := re.search(r"/php(\d\.\d)$", p))}, key=vkey)


def site_versions():
    """Versions a website may be switched to (FPM installed AND accepted by modules/sites.py)."""
    from modules.sites import php_versions
    ok_v = set(php_versions())
    return [v for v in installed_versions() if v in ok_v]


def check_v(v):
    check(isinstance(v, str) and VER_RE.match(v) and v in (set(installed_versions()) | set(cli_versions())),
          "PHP version not installed")


def check_fpm(v):
    check(isinstance(v, str) and VER_RE.match(v) and v in installed_versions(), "PHP-FPM is not installed for this version")


def default_cli():
    if DEMO:
        return _D["default"]
    target = os.path.realpath("/usr/bin/php") if os.path.exists("/usr/bin/php") else ""
    m = re.search(r"php(\d\.\d)$", target)
    return m.group(1) if m else ""


def fpm_service(v):
    return f"php{v}-fpm"


def service_state(unit):
    if DEMO:
        if unit.startswith("php"):
            _demo_init()
            return _D["state"].get(unit[3:6], "inactive")
        return "active"
    _, st = core.run(["systemctl", "is-active", unit])
    return (st.strip().splitlines() or ["unknown"])[-1]


def customer_masters(v=None):
    """Per-customer php-fpm masters on disk: [{username, version, service, user_id, status}]."""
    from modules import accounts
    out = []
    for p in glob.glob(os.path.join(accounts.UNIT_DIR, "eclat-php-*.service")):
        m = accounts.SERVICE_RE.match(os.path.basename(p))
        if m and (v is None or m.group(2) == v):
            out.append({"username": m.group(1), "version": m.group(2), "service": m.group(0)})
    if DEMO and not out:
        for c in query("SELECT id, username FROM users WHERE role='customer' ORDER BY username"):
            for ver in sorted({s["php"] for s in query("SELECT php FROM sites WHERE owner_id=? AND type='php' AND php!=''", (c["id"],))}):
                if v is None or ver == v:
                    out.append({"username": c["username"], "version": ver, "service": accounts.php_service(c["username"], ver)})
    return sorted(out, key=lambda r: (r["username"], vkey(r["version"])))


def reload_fpm(v, customers=True):
    """Graceful reload of the shared master and every customer master of this version (USR2: no dropped requests)."""
    units = [f"{fpm_service(v)}.service"]
    if customers:
        units += [m["service"] for m in customer_masters(v)]
    for i in range(0, len(units), 50):
        core.run(["systemctl", "try-reload-or-restart"] + units[i:i + 50], timeout=120)


def sites_using(v):
    return query("SELECT s.id, s.domain, s.owner_id, COALESCE(u.username,'') AS owner FROM sites s "
                 "LEFT JOIN users u ON u.id=s.owner_id WHERE s.type='php' AND s.php=? ORDER BY s.domain", (v,))


@bp.get("/")
def overview():
    inst, clis, dflt = installed_versions(), cli_versions(), default_cli()
    masters = customer_masters()
    today = time.strftime("%Y-%m-%d")
    running = {t["name"]: t["id"] for t in query("SELECT id,name FROM tasks WHERE status='running'")}
    out = []
    for v in ALL_VERSIONS:
        row = {"version": v, "installed": v in inst, "cli": v in clis, "state": "", "sites": 0, "site_list": [],
               "customers": [], "default": v == dflt, "eol": EOL.get(v, ""), "eol_passed": EOL.get(v, "9") < today,
               "legacy": vkey(v) < [7, 4], "task": running.get(f"Install PHP {v}") or running.get(f"Uninstall PHP {v}")}
        if row["installed"] or row["cli"]:
            used = sites_using(v)
            row["sites"] = len(used)
            row["site_list"] = [{"id": s["id"], "domain": s["domain"], "owner": s["owner"]} for s in used[:100]]
            row["customers"] = sorted({m["username"] for m in masters if m["version"] == v})
            row["state"] = service_state(fpm_service(v)) if row["installed"] else "cli-only"
        out.append(row)
    return ok({"versions": out, "default_cli": dflt, "installed": inst, "site_versions": site_versions()})


def _php_item(v):
    from modules import appstore
    return appstore.php_item(v)


@bp.post("/<v>/install")
def install_version(v):
    check(v in ALL_VERSIONS, "Unknown PHP version")
    check(v not in installed_versions(), f"PHP {v} is already installed")
    item = _php_item(v)
    steps = list(item["install"]) + [f"{cli_bin(v)} -v"]
    if DEMO:
        _demo_init()
        _D["installed"].add(v)
        _D["state"][v] = "active"
        _D["pkgs"][v] = set(DEMO_INSTALLED_PKGS)
        _D["off"][v] = set()
    tid = core.start_task(f"Install PHP {v}", steps)
    oplog("php_install", v)
    return ok({"task": tid}, f"Installing PHP {v}")


@bp.post("/<v>/uninstall")
def uninstall_version(v):
    check(v in ALL_VERSIONS, "Unknown PHP version")
    check(v in installed_versions() or v in cli_versions(), f"PHP {v} is not installed")
    used = sites_using(v)
    check(not used, f"PHP {v} is still used by {len(used)} website(s): "
                    f"{', '.join(s['domain'] for s in used[:5])}{'...' if len(used) > 5 else ''}. Switch them to another version first.")
    masters = customer_masters(v)
    check(not masters, f"PHP {v} still runs customer PHP services: {', '.join(m['service'] for m in masters[:5])}")
    item = _php_item(v)
    steps = [f"systemctl disable --now {fpm_service(v)} || true"] + list(item["uninstall"])
    if default_cli() == v:
        steps.append("update-alternatives --auto php || true")
    if DEMO:
        _D["installed"].discard(v)
        if _D["default"] == v:
            _D["default"] = (installed_versions() or [""])[-1]
    tid = core.start_task(f"Uninstall PHP {v}", steps)
    oplog("php_uninstall", v)
    return ok({"task": tid}, f"Removing PHP {v}")


@bp.post("/default")
def set_default():
    v = core.json_body(request).get("version")
    check(isinstance(v, str) and VER_RE.match(v) and v in cli_versions(), "PHP CLI is not installed for this version")
    core.must(["update-alternatives", "--set", "php", cli_bin(v)])
    for tool in ("phar", "phar.phar", "php-config", "phpize"):   # optional, only when the alternative exists
        if not DEMO and os.path.exists(f"/usr/bin/{tool}{v}"):
            core.run(["update-alternatives", "--set", tool, f"/usr/bin/{tool}{v}"])
    if DEMO:
        _D["default"] = v
    oplog("php_default", v)
    return ok(msg=f"Default PHP CLI is now {v}")


@bp.post("/<v>/service/<action>")
def service_action(v, action):
    check_fpm(v)
    check(action in ("start", "stop", "restart", "reload"), "Invalid action")
    if DEMO:
        _D["state"][v] = "inactive" if action == "stop" else "active"
    code, out = core.run(["systemctl", action, fpm_service(v)], timeout=90)
    check(code == 0, out or f"systemctl {action} failed")
    oplog(f"php_fpm_{action}", v)
    return ok({"state": service_state(fpm_service(v))}, f"PHP {v} FPM: {action} done")


# --------------------------------------------------------------------------- extensions
_apt_cache = {}


def available_packages(v):
    """{'php8.3-gd': 'GD module for PHP', ...} from apt-cache (cached 10 minutes)."""
    if DEMO:
        names = set(DEMO_DESC)
        if vkey(v) >= [8, 0]:
            names -= {"xmlrpc"}
        return {f"php{v}-{n}": DEMO_DESC[n] for n in sorted(names)}
    hit = _apt_cache.get(v)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    code, out = core.run(["apt-cache", "search", "--names-only", f"^php{re.escape(v)}-"], timeout=60)
    pk = {}
    for line in out.splitlines() if code == 0 else []:
        name, _, desc = line.partition(" - ")
        name = name.strip()
        m = PKG_RE.match(name)
        if m and m.group(1) == v:
            pk[name] = desc.strip()[:160]
    _apt_cache[v] = (time.time(), pk)
    return pk


def installed_packages(v):
    if DEMO:
        _demo_init()
        return {f"php{v}-{n}" for n in _D["pkgs"].get(v, set())}
    code, out = core.run(["dpkg-query", "-W", "-f", "${Package} ${Status}\n", f"php{v}-*"], timeout=60)
    res = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[-1] == "installed" and PKG_RE.match(parts[0]):
            res.add(parts[0])
    return res


def mods_available(v):
    if DEMO:
        mods = set()
        for p in installed_packages(v):
            suf = p.split("-", 1)[1]
            mods.update(PKG_MODULES.get(suf, [suf]))
        return sorted(mods)
    return sorted(os.path.basename(p)[:-4] for p in glob.glob(f"/etc/php/{v}/mods-available/*.ini")
                  if MOD_RE.match(os.path.basename(p)[:-4]))


def mods_enabled(v, sapi):
    """Modules enabled for a SAPI (phpenmod symlinks NN-<module>.ini in /etc/php/X.Y/<sapi>/conf.d)."""
    if DEMO:
        _demo_init()
        return {m for m in mods_available(v) if (m, sapi) not in _D["off"].get(v, set())}
    out = set()
    for p in glob.glob(f"/etc/php/{v}/{sapi}/conf.d/*.ini"):
        m = re.match(r"^\d+-([a-z0-9_]+)\.ini$", os.path.basename(p))
        if m and os.path.exists(p):
            out.add(m.group(1))
    return out


def loaded_modules(v):
    if DEMO:
        return sorted(set(BUILTIN_DEMO) | mods_enabled(v, "cli"))
    code, out = core.run([cli_bin(v), "-m"])
    return sorted({m.strip().lower() for m in out.splitlines() if m.strip() and not m.startswith("[")}) if code == 0 else []


def builtin_modules(v):
    avail = {m.lower() for m in mods_available(v)}
    return sorted(m for m in loaded_modules(v) if m.replace(" ", "_") not in avail and m != "zend opcache")


@bp.get("/<v>/extensions")
def extensions(v):
    check_v(v)
    avail, inst = available_packages(v), installed_packages(v)
    mods, fpm_on, cli_on = mods_available(v), mods_enabled(v, "fpm"), mods_enabled(v, "cli")
    claimed, pkgs = set(), []
    for name in sorted(set(avail) | inst):
        suf = name.split("-", 1)[1]
        pm = PKG_MODULES.get(suf, [suf])
        mlist = [m for m in pm if m in mods] if name in inst else []
        claimed.update(mlist)
        pkgs.append({"name": name, "ext": suf, "desc": avail.get(name, ""), "installed": name in inst,
                     "core": suf in CORE_PKGS, "available": name in avail,
                     "modules": [{"name": m, "fpm": m in fpm_on, "cli": m in cli_on} for m in mlist]})
    others = [{"name": m, "fpm": m in fpm_on, "cli": m in cli_on} for m in mods if m not in claimed]
    loaded = loaded_modules(v)
    alias = {"mysql": "mysqli", "opcache": "zend opcache"}
    compat = [{"name": e, "installed": (alias.get(e, e) in loaded) or (e in loaded)} for e in EXTENSIONS]
    bundles = {}
    for key, (label, exts) in BUNDLES.items():
        names = [f"php{v}-{e}" for e in exts]
        bundles[key] = {"label": label, "exts": exts, "missing": [n for n in names if n in avail and n not in inst],
                        "unavailable": [n for n in names if n not in avail and n not in inst]}
    return ok({"version": v, "packages": pkgs, "others": others, "builtin": builtin_modules(v), "bundles": bundles,
               "extensions": compat, "loaded": loaded, "fpm": v in installed_versions()})


def _pkg_task(v, action, names, label):
    check(action in ("install", "remove"), "Invalid action")
    check(names, "Nothing to do")
    for n in names:
        m = PKG_RE.match(n)
        check(m and m.group(1) == v, f"Invalid package name: {n}")
    quoted = " ".join(shlex.quote(n) for n in names)
    steps = [f"{APT} install {quoted}" if action == "install" else f"{APT} purge {quoted}"]
    if v in installed_versions():
        units = " ".join([shlex.quote(f"{fpm_service(v)}.service")] + [shlex.quote(m["service"]) for m in customer_masters(v)])
        steps.append(f"systemctl try-reload-or-restart {units} || true")
    if DEMO:
        _demo_init()
        sufs = {n.split("-", 1)[1] for n in names}
        (_D["pkgs"].setdefault(v, set()).update if action == "install" else _D["pkgs"].setdefault(v, set()).difference_update)(sufs)
    tid = core.start_task(label, steps)
    oplog(f"php_pkg_{action}", f"{v}: {' '.join(names)}"[:400])
    return tid


@bp.post("/<v>/extensions/<name>/<action>")
def ext_action(v, name, action):
    """Legacy endpoint (single curated extension)."""
    check_v(v)
    check(EXT_RE.match(name) and name in EXTENSIONS, "Unknown extension")
    check(action in ("install", "uninstall"), "Invalid action")
    tid = _pkg_task(v, "install" if action == "install" else "remove", [f"php{v}-{name}"],
                    f"{action.capitalize()} php{v}-{name}")
    return ok({"task": tid}, "Started")


@bp.post("/<v>/packages")
def packages_action(v):
    check_v(v)
    d = core.json_body(request)
    action = d.get("action")
    names = d.get("packages") or []
    check(isinstance(names, list) and 0 < len(names) <= 40, "Choose 1 to 40 packages")
    names = [str(n) for n in names]
    if action == "install":
        avail, inst = available_packages(v), installed_packages(v)
        for n in names:
            check(n in avail, f"{n} is not available from the package sources (run apt update or add the PHP repository)")
        names = [n for n in names if n not in inst]
        check(names, "Already installed")
    else:
        inst = installed_packages(v)
        for n in names:
            check(n in inst, f"{n} is not installed")
            check(n.split("-", 1)[1] not in CORE_PKGS, f"{n} is part of the PHP runtime - uninstall the PHP version instead")
    tid = _pkg_task(v, action, names, f"{'Install' if action == 'install' else 'Remove'} {', '.join(names)[:80]}")
    return ok({"task": tid}, "Started")


@bp.post("/<v>/bundle/<key>")
def bundle_install(v, key):
    check_v(v)
    check(key in BUNDLES, "Unknown bundle")
    label, exts = BUNDLES[key]
    avail, inst = available_packages(v), installed_packages(v)
    names = [f"php{v}-{e}" for e in exts if f"php{v}-{e}" in avail and f"php{v}-{e}" not in inst]
    check(names, f"Everything for the {label} bundle is already installed")
    tid = _pkg_task(v, "install", names, f"Install {label} bundle for PHP {v}")
    return ok({"task": tid, "packages": names}, "Started")


@bp.post("/<v>/modules")
def module_toggle(v):
    check_v(v)
    d = core.json_body(request)
    mod, sapi, on = str(d.get("module") or ""), d.get("sapi"), bool(d.get("enable"))
    check(MOD_RE.match(mod) and mod in mods_available(v), "Unknown module")
    check(sapi in ("fpm", "cli", "all"), "Invalid SAPI")
    tool = "phpenmod" if on else "phpdismod"
    core.must([tool, "-v", v, "-s", "ALL" if sapi == "all" else sapi, mod])
    if DEMO:
        off = _D["off"].setdefault(v, set())
        for s in (SAPIS if sapi == "all" else (sapi,)):
            (off.discard if on else off.add)((mod, s))
    if sapi in ("fpm", "all") and v in installed_versions():
        reload_fpm(v)
    oplog("php_mod_" + ("on" if on else "off"), f"{v} {sapi} {mod}")
    return ok({"fpm": mod in mods_enabled(v, "fpm"), "cli": mod in mods_enabled(v, "cli")},
              f"{mod} {'enabled' if on else 'disabled'} ({sapi.upper() if sapi != 'all' else 'FPM + CLI'})")


# --------------------------------------------------------------------------- php.ini editor
SIZE_RE = re.compile(r"^(-1|\d{1,7}[KMG]?)$", re.I)
DUR_RE = re.compile(r"^\d{1,7}[smhd]?$")
FUNC_RE = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")
ERR_EXPR_RE = re.compile(r"^[A-Z_0-9 ~&|^()]{1,200}$")
BAD_CHARS = re.compile(r"[\r\n\x00\"'`;=\[\]{}$\\]")
TZ_RE = re.compile(r"^(UTC|[A-Z][A-Za-z_+-]{1,30}(/[A-Za-z0-9_+-]{1,30}){1,2})$")
ERROR_PRESETS = {"E_ALL": "All errors (development)", "E_ALL & ~E_DEPRECATED & ~E_STRICT": "Production (all except deprecated)",
                 "E_ALL & ~E_NOTICE & ~E_DEPRECATED & ~E_STRICT": "Errors and warnings, no notices",
                 "E_ERROR | E_WARNING | E_PARSE": "Only errors and warnings", "0": "Nothing"}
DISABLE_PRESETS = {
    "none": ("Nothing disabled", ""),
    "standard": ("Shared hosting (recommended)", "exec,passthru,shell_exec,system,proc_open,popen,pcntl_exec"),
    "strict": ("Strict", "exec,passthru,shell_exec,system,proc_open,popen,pcntl_exec,proc_nice,proc_terminate,proc_get_status,"
                         "proc_close,pcntl_fork,pcntl_signal,pcntl_alarm,posix_kill,posix_setuid,posix_setgid,posix_setsid,"
                         "posix_setpgid,dl,putenv,show_source,symlink,link,curl_multi_exec,parse_ini_file,highlight_file"),
}
# key: (label, kind, php default, group, help, extra)
FIELDS = {
    "memory_limit": ("Memory limit", "size", "128M", "Resource limits", "Most memory one request may use. -1 = unlimited.", None),
    "max_execution_time": ("Max execution time (s)", "int", "30", "Resource limits", "Seconds a script may run. 0 = no limit (CLI default).", (0, 86400)),
    "max_input_time": ("Max input time (s)", "int", "60", "Resource limits", "Seconds allowed to parse request data. -1 = use max_execution_time.", (-1, 86400)),
    "max_input_vars": ("Max input vars", "int", "1000", "Resource limits", "Form fields per request. Raise for large menus, WooCommerce variations.", (100, 1000000)),
    "default_socket_timeout": ("Socket timeout (s)", "int", "60", "Resource limits", "Timeout for socket based streams.", (1, 3600)),
    "realpath_cache_size": ("Realpath cache size", "size", "4096K", "Resource limits", "Cache of resolved file paths. 4M+ helps big frameworks.", None),
    "upload_max_filesize": ("Max upload file size", "size", "2M", "Uploads", "Largest single uploaded file.", None),
    "post_max_size": ("Max POST size", "size", "8M", "Uploads", "Whole request body. Must be at least the upload size.", None),
    "max_file_uploads": ("Max files per request", "int", "20", "Uploads", "Files allowed in one upload request.", (1, 1000)),
    "file_uploads": ("Allow file uploads", "bool", "On", "Uploads", "", None),
    "display_errors": ("Display errors", "bool", "Off", "Errors", "Show errors in the page. Keep Off on live sites.", None),
    "display_startup_errors": ("Display startup errors", "bool", "Off", "Errors", "", None),
    "log_errors": ("Log errors", "bool", "On", "Errors", "Write errors to the error log.", None),
    "error_reporting": ("Error reporting", "errlevel", "E_ALL & ~E_DEPRECATED & ~E_STRICT", "Errors", "Which errors are reported.", None),
    "date.timezone": ("Default timezone", "tz", "UTC", "Date and sessions", "Used by date functions when the app sets none.", None),
    "session.gc_maxlifetime": ("Session lifetime (s)", "int", "1440", "Date and sessions", "Seconds before idle session data may be cleaned up.", (60, 31536000)),
    "short_open_tag": ("Short open tags", "bool", "Off", "Security", "Allow <? ... ?>. Off is recommended.", None),
    "allow_url_fopen": ("allow_url_fopen", "bool", "On", "Security", "Let file functions open http:// URLs.", None),
    "allow_url_include": ("allow_url_include", "bool", "Off", "Security", "Let include/require load URLs. Keep Off.", None),
    "expose_php": ("Expose PHP version", "bool", "On", "Security", "Send the X-Powered-By header. Off hides the PHP version.", None),
    "disable_functions": ("Disabled functions", "funclist", "", "Security",
                          "Comma separated. Customer pools also set their own list (php_admin_value).", None),
    "opcache.enable": ("OPcache enabled", "bool", "On", "OPcache", "Cache compiled scripts in shared memory.", None),
    "opcache.enable_cli": ("OPcache for CLI", "bool", "Off", "OPcache", "", None),
    "opcache.memory_consumption": ("OPcache memory (MB)", "int", "128", "OPcache", "Shared memory per FPM master.", (8, 8192)),
    "opcache.interned_strings_buffer": ("Interned strings (MB)", "int", "8", "OPcache", "", (1, 1024)),
    "opcache.max_accelerated_files": ("Max cached files", "int", "10000", "OPcache", "Raise above the number of PHP files of all sites.", (200, 1000000)),
    "opcache.validate_timestamps": ("Check file changes", "bool", "On", "OPcache", "Off = fastest, but code changes need Clear OPcache.", None),
    "opcache.revalidate_freq": ("Revalidate every (s)", "int", "2", "OPcache", "How often to check files for changes.", (0, 86400)),
    "opcache.jit": ("JIT mode (PHP 8+)", "choice", "disable", "OPcache", "tracing is fastest for CPU heavy code.", ("disable", "off", "tracing", "function")),
    "opcache.jit_buffer_size": ("JIT buffer", "size", "0", "OPcache", "0 disables the JIT. 64M is a good start.", None),
}


def _size_bytes(v):
    m = re.match(r"^(\d+)([KMG]?)$", str(v).strip(), re.I)
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[m.group(2).upper()]


def valid_tz(v):
    try:
        import zoneinfo
        zones = zoneinfo.available_timezones()
    except Exception:  # noqa: BLE001
        zones = set()
    return v in zones if zones else bool(TZ_RE.match(v))


def clean_value(key, val):
    """Validate one php.ini directive for the friendly form. Returns the normalized value."""
    check(key in FIELDS, f"{key} is not an editable setting")
    label, kind, _, _, _, extra = FIELDS[key]
    val = str(val).strip()
    check(len(val) <= 2000, f"{label}: value too long")
    if kind == "errlevel":
        check(not re.search(r"[\r\n\x00;=\[\]\"'$\\]", val) and ERR_EXPR_RE.match(val), f"{label}: use a preset or an E_* expression")
        return val
    if kind == "funclist":
        check(not re.search(r"[\r\n\x00]", val), f"{label}: invalid characters")
        names = [x.strip() for x in val.replace("\n", ",").split(",") if x.strip()]
        for n in names:
            check(FUNC_RE.match(n), f"{label}: '{n[:40]}' is not a function name")
        return ",".join(dict.fromkeys(names))
    check(not BAD_CHARS.search(val), f"{label}: invalid characters")
    if kind == "size":
        check(SIZE_RE.match(val), f"{label}: use a size like 256M, 1G or 512K")
        check(val != "-1" or key == "memory_limit", f"{label}: -1 is only allowed for the memory limit")
        return val.upper()
    if kind == "int":
        check(re.match(r"^-?\d{1,9}$", val), f"{label}: must be a whole number")
        lo, hi = extra
        check(lo <= int(val) <= hi, f"{label}: must be between {lo} and {hi}")
        return str(int(val))
    if kind == "bool":
        low = val.lower()
        check(low in ("on", "off", "1", "0", "true", "false", "yes", "no"), f"{label}: On or Off")
        return "On" if low in ("on", "1", "true", "yes") else "Off"
    if kind == "tz":
        check(valid_tz(val), f"{label}: unknown timezone {val[:40]}")
        return val
    if kind == "choice":
        check(val in extra, f"{label}: one of {', '.join(extra)}")
        return val
    raise PanelError("Unsupported setting")


def ini_path(v, sapi):
    check(sapi in SAPIS, "Invalid SAPI")
    if DEMO:
        p = os.path.join(core.SERVER_DIR, "demo-php", v, sapi, "php.ini")
        if not os.path.exists(p):
            core.write_file(p, DEMO_INI.format(v=v, sapi=sapi, mem="128M" if sapi == "fpm" else "-1",
                                               exec="30" if sapi == "fpm" else "0"))
        return p
    return f"/etc/php/{v}/{sapi}/php.ini"


def _key_re(key, commented=False):
    k = re.escape(key)
    return re.compile(rf"^\s*;\s*{k}\s*=" if commented else rf"^\s*{k}\s*=", re.I)


def parse_ini(text):
    """Effective values of plain directives (last uncommented occurrence wins)."""
    vals = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s[0] in ";#[":
            continue
        if "=" in s:
            k, v = s.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            elif ";" in v and '"' not in v:
                v = v.split(";", 1)[0].strip()
            vals[k.strip()] = v
    return vals


def lint_text(text):
    """Cheap syntax check matching PHP's ini scanner for the common mistakes. Returns a list of problems."""
    problems = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s[0] in ";#":
            continue
        if s[0] == "[":
            if not re.match(r"^\[[^\[\]\r\n]{1,200}\]\s*(;.*)?$", s):
                problems.append(f"line {i}: broken section header")
            continue
        if "=" not in s:
            if not re.match(r"^[A-Za-z0-9_.\-\[\]]+$", s):
                problems.append(f"line {i}: expected key = value")
            continue
        k, v = s.split("=", 1)
        if not re.match(r"^[A-Za-z0-9_.\-]+(\[[A-Za-z0-9_.\-]*\])?$", k.strip()):
            problems.append(f"line {i}: invalid key '{k.strip()[:40]}'")
        body = v.split(";", 1)[0] if v.count('"') == 0 else v
        if body.count('"') % 2:
            problems.append(f"line {i}: unbalanced quotes")
    return problems


def php_lint(v, path):
    """Let PHP itself parse the file. Returns '' when fine, else the error text."""
    if DEMO:
        return ""
    env = dict(core.APT_ENV, PHP_INI_SCAN_DIR="")
    if os.path.exists(cli_bin(v)):
        code, out = core.run([cli_bin(v), "-c", path, "-r", "echo 'ECLAT_INI_OK';"], timeout=30, env=env)
    elif os.path.exists(fpm_bin(v)):
        code, out = core.run([fpm_bin(v), "-t", "-c", path], timeout=30, env=env)
        return "" if code == 0 else out[-2000:]
    else:
        return ""
    bad = [ln for ln in out.splitlines() if re.search(r"syntax error|parse error|PHP Warning|PHP Fatal", ln, re.I)]
    if code != 0 or "ECLAT_INI_OK" not in out or bad:
        return "\n".join(bad or [out])[-2000:]
    return ""


def set_directives(text, changes):
    """Apply {key: value|None} to php.ini text. None comments the directive out (PHP default)."""
    lines = text.splitlines()
    for key, val in changes.items():
        act = [i for i, ln in enumerate(lines) if _key_re(key).match(ln)]
        if val is None:
            for i in act:
                lines[i] = ";" + lines[i]
            continue
        new = f"{key} = {val}"
        if act:
            for i in act[:-1]:
                lines[i] = ";" + lines[i]
            lines[act[-1]] = new
            continue
        com = [i for i, ln in enumerate(lines) if _key_re(key, True).match(ln)]
        if com:
            lines.insert(com[-1] + 1, new)
            continue
        at = next((i for i, ln in enumerate(lines) if re.match(r"^\s*\[(PATH|HOST)=", ln, re.I)), len(lines))
        lines[at:at] = [f"; added by Eclatrecon Panel", new]
    return "\n".join(lines) + "\n"


def backup_dir(v, sapi):
    return os.path.join(core.DATA_DIR, "php-ini-backups", v, sapi)


BACKUP_RE = re.compile(r"^\d{8}-\d{6}(-\d{1,3})?\.ini$")
KEEP_BACKUPS = 20


def list_backups(v, sapi):
    d = backup_dir(v, sapi)
    out = []
    for f in sorted(os.listdir(d), reverse=True) if os.path.isdir(d) else []:
        if BACKUP_RE.match(f):
            p = os.path.join(d, f)
            out.append({"name": f, "time": int(os.path.getmtime(p)), "size": os.path.getsize(p)})
    return out


def _backup(v, sapi, text):
    d = backup_dir(v, sapi)
    os.makedirs(d, exist_ok=True)
    base = time.strftime("%Y%m%d-%H%M%S")
    name, n = f"{base}.ini", 1
    while os.path.exists(os.path.join(d, name)):
        name, n = f"{base}-{n}.ini", n + 1
    core.write_file(os.path.join(d, name), text, 0o600)
    for old in list_backups(v, sapi)[KEEP_BACKUPS:]:
        try:
            os.remove(os.path.join(d, old["name"]))
        except OSError:
            pass
    return name


def write_ini(v, sapi, text, reason):
    """Lint (python + php), back up the current file, atomically replace, reload FPM."""
    check("\x00" not in text, "Binary content is not allowed")
    check(len(text) <= 512 * 1024, "php.ini is too large (max 512 KB)")
    probs = lint_text(text)
    check(not probs, "php.ini has errors, nothing was saved:\n" + "\n".join(probs[:10]))
    path = ini_path(v, sapi)
    tmp = path + f".eclat-{secrets.token_hex(4)}.tmp"
    core.write_file(tmp, text, 0o644)
    try:
        err_txt = php_lint(v, tmp)
        check(not err_txt, "PHP rejected the new php.ini, nothing was saved:\n" + err_txt.replace(tmp, "php.ini"))
        old = core.read_file(path, None)
        bname = _backup(v, sapi, old) if old is not None else ""
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    if sapi == "fpm" and v in installed_versions():
        reload_fpm(v)
    oplog("php_ini_" + reason, f"{v} {sapi}")
    return bname


def _sapi():
    s = request.args.get("sapi") or core.json_body(request).get("sapi") or "fpm"
    check(s in SAPIS, "Invalid SAPI")
    return s


@bp.get("/<v>/ini")
def get_ini(v):
    check_v(v)
    sapi = _sapi()
    path = ini_path(v, sapi)
    raw = core.read_file(path)
    vals = parse_ini(raw)
    fields = [{"key": k, "label": f[0], "kind": f[1], "default": f[2], "group": f[3], "help": f[4],
               "choices": list(f[5]) if f[1] == "choice" else None, "value": vals.get(k)} for k, f in FIELDS.items()]
    return ok({"version": v, "sapi": sapi, "path": path, "raw": raw, "fields": fields, "backups": list_backups(v, sapi),
               "error_presets": ERROR_PRESETS, "disable_presets": {k: {"label": a, "value": b} for k, (a, b) in DISABLE_PRESETS.items()},
               "versions": [x for x in installed_versions() if x != v], "sapis": [s for s in SAPIS if os.path.exists(ini_path(v, s)) or DEMO]})


def _form_changes(values):
    check(isinstance(values, dict) and values, "No settings to save")
    check(len(values) <= len(FIELDS), "Too many settings")
    changes = {}
    for k, val in values.items():
        k = str(k)
        check(k in FIELDS, f"{k[:60]} is not an editable setting")
        changes[k] = None if val is None or (str(val).strip() == "" and FIELDS[k][1] != "funclist") else clean_value(k, val)
    return changes


def _check_combo(text):
    vals = parse_ini(text)
    up, post = _size_bytes(vals.get("upload_max_filesize", "2M")), _size_bytes(vals.get("post_max_size", "8M"))
    if up and post:   # post_max_size 0 = unlimited
        check(post >= up, "Max POST size must be at least the max upload file size")
    mem = _size_bytes(vals.get("memory_limit", "128M"))
    if mem is not None:
        check(mem >= 8 * 1024 ** 2, "Memory limit is too low (min 8M)")


@bp.post("/<v>/ini")
def save_ini(v):
    check_v(v)
    d = core.json_body(request)
    sapi = _sapi()
    changes = _form_changes(d.get("values"))
    targets = [v]
    if d.get("apply_all"):
        targets += [x for x in sorted(set(installed_versions()) | set(cli_versions()), key=vkey) if x != v]
    done, failed = [], []
    for t in targets:
        if not os.path.exists(ini_path(t, sapi)):
            failed.append(f"{t}: no {sapi} php.ini")
            continue
        try:
            new = set_directives(core.read_file(ini_path(t, sapi)), changes)
            _check_combo(new)
            write_ini(t, sapi, new, "form")
            done.append(t)
        except PanelError as e:
            if t == v:
                raise
            failed.append(f"{t}: {e}")
    msg = f"Saved php.ini ({sapi.upper()}) for PHP {', '.join(done)}" + (" and reloaded PHP-FPM" if sapi == "fpm" else "")
    if failed:
        msg += ". Skipped: " + "; ".join(failed)
    return ok({"done": done, "failed": failed}, msg)


@bp.post("/<v>/ini/raw")
def save_ini_raw(v):
    check_v(v)
    d = core.json_body(request)
    sapi = _sapi()
    text = d.get("text")
    check(isinstance(text, str) and text.strip(), "php.ini cannot be empty")
    text = text.replace("\r\n", "\n")
    _check_combo(text)
    b = write_ini(v, sapi, text if text.endswith("\n") else text + "\n", "raw")
    return ok({"backup": b}, f"php.ini saved (previous version kept as {b})" if b else "php.ini saved")


@bp.post("/<v>/ini/validate")
def validate_ini(v):
    check_v(v)
    text = core.json_body(request).get("text")
    check(isinstance(text, str), "Nothing to check")
    probs = lint_text(text)
    if not probs and not DEMO:
        tmp = os.path.join(core.DATA_DIR, f"php-lint-{secrets.token_hex(6)}.ini")
        core.write_file(tmp, text, 0o600)
        try:
            e = php_lint(v, tmp)
        finally:
            os.remove(tmp)
        if e:
            probs = [e.replace(tmp, "php.ini")]
    return ok({"ok": not probs, "problems": probs}, "Looks good" if not probs else "Problems found")


def _backup_name(d):
    name = str(d.get("name") or request.args.get("name") or "")
    check(BACKUP_RE.match(name), "Invalid backup name")
    return name


@bp.get("/<v>/ini/backup")
def get_backup(v):
    check_v(v)
    sapi = _sapi()
    name = _backup_name({})
    p = os.path.join(backup_dir(v, sapi), name)
    check(os.path.isfile(p), "Backup not found")
    return ok({"name": name, "text": core.read_file(p)})


@bp.post("/<v>/ini/restore")
def restore_ini(v):
    check_v(v)
    d = core.json_body(request)
    sapi = _sapi()
    name = _backup_name(d)
    p = os.path.join(backup_dir(v, sapi), name)
    check(os.path.isfile(p), "Backup not found")
    b = write_ini(v, sapi, core.read_file(p), "restore")
    return ok({"backup": b}, f"Restored php.ini from {name}")


# --------------------------------------------------------------------------- FPM pool (shared master www pool)
POOL_KEYS = ["pm", "pm.max_children", "pm.start_servers", "pm.min_spare_servers", "pm.max_spare_servers",
             "pm.max_requests", "pm.process_idle_timeout", "request_terminate_timeout", "request_slowlog_timeout",
             "pm.status_path"]
STATUS_PATH = "/eclat-fpm-status"
POOL_INT = {"pm.max_children": (1, 5000), "pm.start_servers": (1, 5000), "pm.min_spare_servers": (1, 5000),
            "pm.max_spare_servers": (1, 5000), "pm.max_requests": (0, 1000000)}
POOL_DUR = ("pm.process_idle_timeout", "request_terminate_timeout", "request_slowlog_timeout")


def pool_file(v):
    if DEMO:
        p = os.path.join(core.SERVER_DIR, f"demo_pool_{v}.conf")
        if "[www]" not in core.read_file(p):
            core.write_file(p, DEMO_POOL.format(v=v))
        return p
    return f"/etc/php/{v}/fpm/pool.d/www.conf"


def slowlog_path(v):
    if DEMO:
        p = os.path.join(core.SERVER_DIR, f"demo_php{v}-fpm.slow.log")
        if not os.path.exists(p):
            core.write_file(p, DEMO_SLOW.format(v=v))
        return p
    return f"/var/log/php{v}-fpm.slow.log"


def read_pool(v):
    vals = {}
    for line in core.read_file(pool_file(v)).splitlines():
        s = line.strip()
        if "=" in s and not s.startswith(";"):
            k, val = [x.strip() for x in s.split("=", 1)]
            vals[k] = val
    return vals


def pool_socket(v):
    listen = read_pool(v).get("listen", "")
    return listen if listen.startswith("/") else f"/run/php/php{v}-fpm.sock"


def mem_info(v):
    """Total / available RAM and the average RSS of this version's FPM workers (sizing hint)."""
    import psutil
    vm = psutil.virtual_memory()
    if DEMO:
        return {"total": vm.total, "available": vm.available, "avg_worker": 52 * 1024 ** 2, "workers": 6}
    rss = []
    for p in psutil.process_iter(["name", "cmdline", "memory_info"]):
        try:
            if (p.info["name"] or "").startswith(f"php-fpm{v}") and "master" not in " ".join(p.info["cmdline"] or []):
                rss.append(p.info["memory_info"].rss)
        except Exception:  # noqa: BLE001
            continue
    return {"total": vm.total, "available": vm.available, "avg_worker": int(sum(rss) / len(rss)) if rss else 0, "workers": len(rss)}


@bp.get("/<v>/pool")
def get_pool(v):
    check_fpm(v)
    allv = read_pool(v)
    vals = {k: allv[k] for k in POOL_KEYS if k in allv}
    return ok({"values": vals, "keys": POOL_KEYS, "path": pool_file(v), "mem": mem_info(v), "status_path": STATUS_PATH,
               "slowlog": allv.get("slowlog", "")})


def _pool_payload(data):
    check(isinstance(data, dict), "Invalid values")
    out = {}
    for k, val in data.items():
        check(k in POOL_KEYS, f"Unknown key {k}")
        val = "" if val is None else str(val).strip()
        check(not re.search(r"[\r\n\x00;\[\]]", val), f"Invalid value for {k}")
        if val == "":
            check(k not in ("pm", "pm.max_children"), f"{k} is required")
            out[k] = None
        elif k == "pm":
            check(val in ("static", "dynamic", "ondemand"), "pm must be static, dynamic or ondemand")
            out[k] = val
        elif k in POOL_INT:
            lo, hi = POOL_INT[k]
            check(val.isdigit() and lo <= int(val) <= hi, f"{k} must be a number between {lo} and {hi}")
            out[k] = str(int(val))
        elif k in POOL_DUR:
            check(DUR_RE.match(val), f"{k}: use seconds or a value like 30s, 5m")
            out[k] = val
        elif k == "pm.status_path":
            check(val == STATUS_PATH, "Invalid status path")
            out[k] = val
    return out


def _check_pool_logic(vals):
    if vals.get("pm") != "dynamic":
        return
    try:
        mc, st = int(vals["pm.max_children"]), int(vals.get("pm.start_servers", 0) or 0)
        mn, mx = int(vals.get("pm.min_spare_servers", 0) or 0), int(vals.get("pm.max_spare_servers", 0) or 0)
    except (KeyError, ValueError):
        raise PanelError("dynamic mode needs max_children, start_servers, min_spare_servers and max_spare_servers")
    check(mn and mx and st, "dynamic mode needs start_servers, min_spare_servers and max_spare_servers")
    check(mn <= st <= mx, "start_servers must be between min_spare_servers and max_spare_servers")
    check(mx <= mc, "max_spare_servers cannot be larger than max_children")


@bp.post("/<v>/pool")
def set_pool(v):
    check_fpm(v)
    changes = _pool_payload(core.json_body(request).get("values", {}))
    path = pool_file(v)
    old = core.read_file(path)
    lines = old.splitlines()
    if "request_slowlog_timeout" in changes:
        on = changes["request_slowlog_timeout"] not in (None, "0", "0s")
        changes["slowlog"] = slowlog_path(v) if on else None
    for k, val in changes.items():
        idx = [i for i, ln in enumerate(lines) if "=" in ln and ln.strip().lstrip(";").split("=")[0].strip() == k]
        act = [i for i in idx if not lines[i].strip().startswith(";")]
        if val is None:
            for i in act:
                lines[i] = ";" + lines[i]
        elif act:
            lines[act[-1]] = f"{k} = {val}"
        elif idx:
            lines.insert(idx[-1] + 1, f"{k} = {val}")
        else:
            lines.append(f"{k} = {val}")
    new = "\n".join(lines) + "\n"
    effective = {}
    for ln in new.splitlines():
        s = ln.strip()
        if "=" in s and not s.startswith(";"):
            a, b = [x.strip() for x in s.split("=", 1)]
            effective[a] = b
    _check_pool_logic(effective)
    core.write_file(path, new)
    if not DEMO:
        code, out = core.run([fpm_bin(v), "-t"], timeout=30)
        if code != 0:
            core.write_file(path, old)
            raise PanelError("php-fpm rejected the pool config, change reverted:\n" + out[-1500:])
    core.run(["systemctl", "reload", fpm_service(v)], timeout=60)
    oplog("php_pool", v)
    return ok(msg="FPM pool saved and PHP-FPM reloaded")


# --------------------------------------------------------------------------- per-customer masters
def _master_info(m):
    from modules import accounts, resources
    u = query("SELECT * FROM users WHERE username=?", (m["username"],), one=True)
    lim = resources.effective_limits(u)["php_workers"] if u else 0
    info = dict(m, user_id=u["id"] if u else 0, status=u["status"] if u else "", max_children=lim,
                sites=[s["domain"] for s in query("SELECT domain FROM sites WHERE owner_id=? AND type='php' AND php=? ORDER BY domain",
                                                   (u["id"] if u else -1, m["version"]))],
                socket=accounts.pool_socket(m["username"], m["version"]))
    if DEMO:
        seed = sum(map(ord, m["service"]))
        info.update(state="active" if (u or {}).get("status") != "suspended" else "inactive",
                    workers=seed % 3 + 1, memory=(38 + seed % 40) * 1024 ** 2, since=int(time.time()) - 3600 * (seed % 90 + 2))
        return info
    code, out = core.run(["systemctl", "show", m["service"], "-p", "ActiveState", "-p", "TasksCurrent",
                          "-p", "MemoryCurrent", "-p", "ActiveEnterTimestampMonotonic", "-p", "ActiveEnterTimestamp"])
    kv = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln) if code == 0 else {}
    tasks = kv.get("TasksCurrent", "")
    mem = kv.get("MemoryCurrent", "")
    info.update(state=kv.get("ActiveState", "unknown"),
                workers=max(0, int(tasks) - 1) if tasks.isdigit() else None,
                memory=int(mem) if mem.isdigit() else None, since=kv.get("ActiveEnterTimestamp", ""))
    return info


@bp.get("/masters")
def masters():
    return ok([_master_info(m) for m in customer_masters()])


def restart_master(service):
    """Restart one customer php-fpm master. The caller must have checked ownership."""
    from modules import accounts
    m = accounts.SERVICE_RE.match(service or "")
    check(m, "Invalid service name")
    check(any(x["service"] == service for x in customer_masters()), "Unknown PHP service")
    code, out = core.run(["systemctl", "restart", service], timeout=90)
    check(code == 0, out or "Restart failed")
    oplog("php_master_restart", service)


@bp.post("/masters/restart")
def masters_restart():
    restart_master(str(core.json_body(request).get("service") or ""))
    return ok(msg="Customer PHP restarted")


# --------------------------------------------------------------------------- FastCGI client (status page, probes)
def fcgi_request(sock_path, params, timeout=10):
    """Minimal FastCGI responder request over a unix socket. Returns (headers_text, body_bytes)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
    except OSError:
        s.close()
        raise
    return _fcgi_exchange(s, params)


def _fcgi_exchange(s, params):
    try:
        def rec(t, content=b""):
            if not content:
                return struct.pack("!BBHHBx", 1, t, 1, 0, 0)
            out = b""
            for i in range(0, len(content), 65535):
                c = content[i:i + 65535]
                out += struct.pack("!BBHHBx", 1, t, 1, len(c), 0) + c
            return out

        def nv(k, v):
            k, v = k.encode(), v.encode()
            ln = lambda n: bytes([n]) if n < 128 else struct.pack("!I", n | 0x80000000)  # noqa: E731
            return ln(len(k)) + ln(len(v)) + k + v

        s.sendall(rec(1, struct.pack("!HB5x", 1, 0)) + rec(4, b"".join(nv(k, v) for k, v in params.items()))
                  + rec(4) + rec(5))
        buf, stdout, done = b"", b"", False
        while not done:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            while len(buf) >= 8:
                _, typ, _, clen, plen = struct.unpack("!BBHHB", buf[:7])
                if len(buf) < 8 + clen + plen:
                    break
                content, buf = buf[8:8 + clen], buf[8 + clen + plen:]
                if typ == 6:
                    stdout += content
                    check(len(stdout) < 8 * 1024 * 1024, "Response too large")
                elif typ == 3:
                    done = True
                    break
    finally:
        s.close()
    head, _, body = stdout.partition(b"\r\n\r\n")
    return head.decode("latin-1"), body


def _fcgi_params(script, query_s=""):
    return {"SCRIPT_FILENAME": script, "SCRIPT_NAME": os.path.basename(script) if script.endswith(".php") else script,
            "REQUEST_URI": script, "DOCUMENT_URI": script, "REQUEST_METHOD": "GET", "QUERY_STRING": query_s,
            "SERVER_SOFTWARE": "EclatPanel", "GATEWAY_INTERFACE": "CGI/1.1", "SERVER_PROTOCOL": "HTTP/1.1",
            "REMOTE_ADDR": "127.0.0.1", "SERVER_ADDR": "127.0.0.1", "SERVER_PORT": "80", "SERVER_NAME": "localhost",
            "DOCUMENT_ROOT": os.path.dirname(script) if script.endswith(".php") else "/", "CONTENT_LENGTH": "0"}


def run_probe(sock_path, code, probe_dir, confine=None):
    """Execute a panel-written PHP snippet inside an FPM pool (never reachable over HTTP: no vhost points at
    probe_dir and the file name is random and removed right after). confine: folder probe_dir must stay in
    (customer home: refuses a tmp folder that was replaced by a symlink pointing elsewhere)."""
    if confine:
        check(not os.path.islink(probe_dir), "Your tmp folder is a symlink - cannot run phpinfo")
        os.makedirs(probe_dir, exist_ok=True)
        real, base = os.path.realpath(probe_dir), os.path.realpath(confine)
        check(real.startswith(base.rstrip(os.sep) + os.sep), "tmp folder is outside your home")
        probe_dir = real
    else:
        os.makedirs(probe_dir, exist_ok=True)
    path = os.path.join(probe_dir, f".eclat-probe-{secrets.token_hex(16)}.php")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(code)
    try:
        if not DEMO:
            os.chmod(path, 0o644)
        _, body = fcgi_request(sock_path, _fcgi_params(path))
        return body
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


PROBE_DIR = os.path.join(core.SERVER_DIR, "panel", "phpprobe")
OPCACHE_PHP = ("<?php header('Content-Type: application/json');"
               "echo json_encode(['status'=>function_exists('opcache_get_status')?@opcache_get_status(false):null,"
               "'config'=>function_exists('opcache_get_configuration')?@opcache_get_configuration()['directives']:null,"
               "'version'=>PHP_VERSION]);")


def fpm_status(v):
    if DEMO:
        return _demo_status(v)
    if read_pool(v).get("pm.status_path") != STATUS_PATH:
        return {"error": "status_disabled"}
    try:
        _, body = fcgi_request(pool_socket(v), _fcgi_params(STATUS_PATH, "json&full"))
        import json
        return json.loads(body.decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        return {"error": f"Could not read the FPM status page: {e}"}


def opcache_status(v):
    if DEMO:
        return _demo_opcache(v)
    import json
    try:
        body = run_probe(pool_socket(v), OPCACHE_PHP, PROBE_DIR)
        d = json.loads(body.decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        return {"error": f"Could not query OPcache through PHP-FPM: {e}"}
    st = d.get("status") or {}
    if not st:
        return {"error": "OPcache is disabled or restricted (opcache.restrict_api) for this version"}
    mem, stats, istr = st.get("memory_usage", {}), st.get("opcache_statistics", {}), st.get("interned_strings_usage", {})
    return {"enabled": st.get("opcache_enabled", False), "full": st.get("cache_full", False),
            "used": mem.get("used_memory", 0), "free": mem.get("free_memory", 0), "wasted": mem.get("wasted_memory", 0),
            "hits": stats.get("hits", 0), "misses": stats.get("misses", 0), "hit_rate": round(stats.get("opcache_hit_rate", 0), 2),
            "scripts": stats.get("num_cached_scripts", 0), "keys": stats.get("num_cached_keys", 0),
            "max_keys": stats.get("max_cached_keys", 0), "restarts": stats.get("oom_restarts", 0) + stats.get("hash_restarts", 0),
            "start": stats.get("start_time", 0), "strings_used": istr.get("used_memory", 0), "strings_size": istr.get("buffer_size", 0),
            "jit": (st.get("jit") or {}).get("on", False), "config": d.get("config") or {}}


@bp.get("/<v>/status")
def status(v):
    check_fpm(v)
    slow = core.tail(slowlog_path(v), 80) if os.path.exists(slowlog_path(v)) else ""
    return ok({"version": v, "state": service_state(fpm_service(v)), "fpm": fpm_status(v), "opcache": opcache_status(v),
               "slowlog": slow, "status_path": STATUS_PATH})


@bp.post("/<v>/status/enable")
def status_enable(v):
    """Turn on the FPM status page of the shared pool (only reachable through the panel's FastCGI client)."""
    check_fpm(v)
    path = pool_file(v)
    old = core.read_file(path)
    lines = [ln for ln in old.splitlines() if not re.match(r"^\s*pm\.status_path\s*=", ln)]
    lines.append(f"pm.status_path = {STATUS_PATH}")
    core.write_file(path, "\n".join(lines) + "\n")
    if not DEMO:
        code, out = core.run([fpm_bin(v), "-t"], timeout=30)
        if code != 0:
            core.write_file(path, old)
            raise PanelError("php-fpm rejected the change, reverted:\n" + out[-1500:])
    core.run(["systemctl", "reload", fpm_service(v)], timeout=60)
    oplog("php_status_enable", v)
    return ok(msg="FPM status page enabled")


@bp.post("/<v>/opcache/clear")
def opcache_clear(v):
    check_fpm(v)
    reload_fpm(v, customers=bool(core.json_body(request).get("customers", True)))
    oplog("php_opcache_clear", v)
    return ok(msg=f"OPcache cleared (graceful reload of PHP {v} FPM)")


# --------------------------------------------------------------------------- phpinfo viewer
TAG_RE = re.compile(r"<[^>]+>")


def parse_phpinfo_html(text):
    sections, cur = [], {"name": "PHP", "rows": []}
    for m in re.finditer(r"<h1[^>]*>(.*?)</h1>|<h2[^>]*>(.*?)</h2>|<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        if m.group(1) or m.group(2):
            if cur["rows"]:
                sections.append(cur)
            cur = {"name": html.unescape(TAG_RE.sub("", m.group(1) or m.group(2))).strip()[:100], "rows": []}
            continue
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", m.group(3), re.S | re.I)
        cells = [html.unescape(TAG_RE.sub("", c)).strip()[:4000] for c in cells]
        if len(cells) >= 2:
            cur["rows"].append(cells[:3])
    if cur["rows"]:
        sections.append(cur)
    return [s for s in sections if s["name"].lower() not in ("php credits", "php license")][:200]


def parse_phpinfo_text(text):
    sections, cur, prev_blank = [], {"name": "PHP", "rows": []}, True
    for line in text.splitlines():
        s = line.rstrip()
        if not s.strip():
            prev_blank = True
            continue
        if " => " in s:
            cur["rows"].append([x.strip()[:4000] for x in s.split(" => ")][:3])
        elif prev_blank and len(s) < 80:
            if cur["rows"]:
                sections.append(cur)
            cur = {"name": s.strip(), "rows": []}
        prev_blank = False
    if cur["rows"]:
        sections.append(cur)
    return [x for x in sections if x["name"].lower() not in ("php credits", "php license")][:200]


CLEAN_ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}


def phpinfo_cli(v):
    if DEMO:
        return demo_phpinfo(v, "cli")
    code, out = core.run([cli_bin(v), "-i"], timeout=30, env=CLEAN_ENV)   # clean env: never leak panel variables
    check(code == 0, out[-500:] or "php -i failed")
    return parse_phpinfo_text(out)


def phpinfo_fpm(sock, probe_dir, confine=None):
    if DEMO:
        return None
    body = run_probe(sock, "<?php phpinfo();", probe_dir, confine)
    return parse_phpinfo_html(body.decode("utf-8", "replace"))


@bp.get("/<v>/phpinfo")
def phpinfo(v):
    check_v(v)
    sapi = request.args.get("sapi", "fpm")
    check(sapi in SAPIS, "Invalid SAPI")
    if sapi == "cli":
        return ok({"sapi": "cli", "sections": phpinfo_cli(v)})
    check_fpm(v)
    if DEMO:
        return ok({"sapi": "fpm", "sections": demo_phpinfo(v, "fpm")})
    try:
        return ok({"sapi": "fpm", "sections": phpinfo_fpm(pool_socket(v), PROBE_DIR)})
    except Exception as e:  # noqa: BLE001
        raise PanelError(f"Could not run phpinfo() through PHP-FPM ({e}). Showing the CLI version is still possible.")


# --------------------------------------------------------------------------- per-site PHP versions
def switch_site_version(site, v):
    """Switch a PHP website to another installed version (vhost + customer FPM master), like Websites > Runtime."""
    from modules import sites, accounts
    check(site["type"] == "php", "Only PHP websites have a PHP version")
    check(isinstance(v, str) and VER_RE.match(v), "Invalid PHP version")
    check(v in site_versions(), f"PHP {v} is not installed")
    if site["php"] == v:
        return False
    new = sites.site_payload({"type": "php", "php": v}, site)
    sites.write_conf(new)   # ensures the owner's master for the new version, nginx -t, rollback on failure
    core.execute("UPDATE sites SET php=? WHERE id=?", (new["php"], site["id"]))
    owner = sites.site_owner(site)
    if owner:
        try:
            accounts.sync_pools(owner)   # stop the old version's master when nothing uses it any more
        except Exception as e:  # noqa: BLE001
            core.log.warning("sync_pools after PHP switch failed: %s", e)
    oplog("site_php", f"{site['domain']} {site['php']} -> {v}")
    return True


def site_rows(where="1=1", args=()):
    from modules import domaintools
    rows = query(f"SELECT s.id, s.domain, s.type, s.php, s.owner_id, s.enabled, s.root, COALESCE(u.username,'') AS owner "
                 f"FROM sites s LEFT JOIN users u ON u.id=s.owner_id WHERE s.type='php' AND {where} ORDER BY s.domain", args)
    for r in rows:
        try:
            r["user_ini"] = os.path.exists(domaintools.ini_path(r))
        except Exception:  # noqa: BLE001
            r["user_ini"] = False
        r.pop("root", None)
    return rows


@bp.get("/sites")
def list_sites():
    return ok({"sites": site_rows(), "versions": site_versions()})


@bp.post("/sites/<int:sid>/version")
def site_version(sid):
    from modules import sites
    site = sites.get_site(sid)
    v = core.json_body(request).get("version")
    changed = switch_site_version(site, v)
    return ok({"php": v}, f"{site['domain']} now runs PHP {v}" if changed else "No change")


# --------------------------------------------------------------------------- demo data
DEMO_INI = """[PHP]
; Eclatrecon demo php.ini for PHP {v} ({sapi})
engine = On
short_open_tag = Off
precision = 14
output_buffering = 4096
zlib.output_compression = Off
implicit_flush = Off
serialize_precision = -1
disable_functions = pcntl_alarm,pcntl_fork,pcntl_waitpid,pcntl_wait,pcntl_signal
disable_classes =
zend.enable_gc = On
expose_php = Off
max_execution_time = {exec}
max_input_time = 60
;max_input_vars = 1000
memory_limit = {mem}
error_reporting = E_ALL & ~E_DEPRECATED & ~E_STRICT
display_errors = Off
display_startup_errors = Off
log_errors = On
ignore_repeated_errors = Off
html_errors = On
variables_order = "GPCS"
request_order = "GP"
register_argc_argv = Off
auto_globals_jit = On
post_max_size = 8M
default_mimetype = "text/html"
default_charset = "UTF-8"
enable_dl = Off
file_uploads = On
upload_max_filesize = 2M
max_file_uploads = 20
allow_url_fopen = On
allow_url_include = Off
default_socket_timeout = 60
;realpath_cache_size = 4096k

[Date]
;date.timezone =

[Session]
session.save_handler = files
session.use_strict_mode = 0
session.use_cookies = 1
session.name = PHPSESSID
session.gc_probability = 0
session.gc_divisor = 1000
session.gc_maxlifetime = 1440

[opcache]
;opcache.enable=1
;opcache.enable_cli=0
;opcache.memory_consumption=128
;opcache.interned_strings_buffer=8
;opcache.max_accelerated_files=10000
;opcache.validate_timestamps=1
;opcache.revalidate_freq=2
;opcache.jit=tracing
;opcache.jit_buffer_size=0
"""

DEMO_POOL = """[www]
user = www-data
group = www-data
listen = /run/php/php{v}-fpm.sock
listen.owner = www-data
listen.group = www-data
pm = dynamic
pm.max_children = 5
pm.start_servers = 2
pm.min_spare_servers = 1
pm.max_spare_servers = 3
;pm.process_idle_timeout = 10s;
;pm.max_requests = 500
;pm.status_path = /status
;request_slowlog_timeout = 0
;slowlog = log/$pool.log.slow
;request_terminate_timeout = 0
"""


DEMO_SLOW = """
[30-Nov-2026 21:14:07]  [pool www] pid 41203
script_filename = /www/wwwroot/example.com/wp-admin/admin-ajax.php
[0x00007f3c2b613f20] curl_exec() /www/wwwroot/example.com/wp-includes/Requests/src/Transport/Curl.php:205
[0x00007f3c2b613e60] request() /www/wwwroot/example.com/wp-includes/class-wp-http.php:411
[0x00007f3c2b613d80] wp_remote_get() /www/wwwroot/example.com/wp-content/plugins/some-plugin/updater.php:88

[01-Dec-2026 08:02:51]  [pool www] pid 41207
script_filename = /www/wwwroot/example.com/index.php
[0x00007f3c2b613f20] mysqli_query() /www/wwwroot/example.com/wp-includes/class-wpdb.php:2351
[0x00007f3c2b613e60] _do_query() /www/wwwroot/example.com/wp-includes/class-wpdb.php:2265
"""


def _demo_status(v):
    seed = int(v.replace(".", ""))
    if "pm.status_path" not in read_pool(v):
        return {"error": "status_disabled"}
    now = int(time.time())
    procs = [{"pid": 41200 + i, "state": "Running" if i < 2 else "Idle", "start time": now - 3600 * (i + 1),
              "requests": 120 + i * 37 + seed, "request duration": 1800 + i * 950 if i < 2 else 0,
              "request method": "GET" if i < 2 else "-", "request uri": ["/index.php", "/wp-admin/admin-ajax.php"][i] if i < 2 else "-",
              "last request cpu": 12.5 + i, "last request memory": 4194304 + i * 2097152, "user": "-", "script": "-",
              "content length": 0} for i in range(5)]
    return {"pool": "www", "process manager": "dynamic", "start time": now - 86400 * 3, "start since": 86400 * 3,
            "accepted conn": 48211 + seed * 10, "listen queue": 0, "max listen queue": 3, "listen queue len": 0,
            "idle processes": 3, "active processes": 2, "total processes": 5, "max active processes": 5,
            "max children reached": 2 if seed % 2 else 0, "slow requests": 4 if seed % 2 else 1, "processes": procs}


def _demo_opcache(v):
    seed = int(v.replace(".", ""))
    hits, misses = 1840023 + seed * 1000, 2311 + seed
    return {"enabled": True, "full": False, "used": (61 + seed % 30) * 1024 ** 2, "free": (64 - seed % 30) * 1024 ** 2,
            "wasted": 3 * 1024 ** 2, "hits": hits, "misses": misses, "hit_rate": round(hits / (hits + misses) * 100, 2),
            "scripts": 3120 + seed * 3, "keys": 4011 + seed * 4, "max_keys": 16229, "restarts": 0,
            "start": int(time.time()) - 86400 * 3, "strings_used": 6 * 1024 ** 2, "strings_size": 8 * 1024 ** 2,
            "jit": vkey(v) >= [8, 0], "config": {"opcache.memory_consumption": 134217728, "opcache.max_accelerated_files": 10000,
                                                 "opcache.validate_timestamps": True, "opcache.revalidate_freq": 2}}


def demo_phpinfo(v, sapi, user=None):
    mods = loaded_modules(v) if v in installed_versions() else BUILTIN_DEMO
    home = core.home_of(user) if user else ""
    secs = [{"name": "PHP", "rows": [["PHP Version", f"{v}.{12 if v != '7.4' else 33}"], ["System", "Linux vps 6.8.0-49-generic x86_64"],
                                     ["Server API", "FPM/FastCGI" if sapi == "fpm" else "Command Line Interface"],
                                     ["Loaded Configuration File", f"/etc/php/{v}/{sapi}/php.ini"],
                                     ["Scan this dir for additional .ini files", f"/etc/php/{v}/{sapi}/conf.d"],
                                     ["Zend Extension Build", "API420230831,NTS"], ["Thread Safety", "disabled"]]},
            {"name": "Core", "rows": [["Directive", "Local Value", "Master Value"], ["memory_limit", "256M" if sapi == "fpm" else "-1", "128M" if sapi == "fpm" else "-1"],
                                      ["max_execution_time", "30" if sapi == "fpm" else "0", "30" if sapi == "fpm" else "0"],
                                      ["upload_max_filesize", "64M", "2M"], ["post_max_size", "64M", "8M"],
                                      ["open_basedir", f"{home}/:/tmp/:/usr/share/php/" if home else "no value", "no value"],
                                      ["disable_functions", "exec,passthru,shell_exec,system,proc_open,popen,pcntl_exec" if home else "no value", "no value"]]},
            {"name": "Zend OPcache", "rows": [["Opcode Caching", "Up and Running"], ["opcache.memory_consumption", "128", "128"],
                                              ["opcache.max_accelerated_files", "10000", "10000"]]}]
    secs += [{"name": m, "rows": [[f"{m} support", "enabled"]]} for m in mods if m not in ("core",)][:40]
    return secs
