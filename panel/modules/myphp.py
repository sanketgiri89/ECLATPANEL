"""Customer-facing PHP page: PHP version per own website, own PHP-FPM service status + restart,
enabled extensions (read-only) and phpinfo() of the customer's own pool.

Lives outside /api/php on purpose: that prefix is admin-only (app.py ADMIN_PREFIXES uses startswith,
so this prefix must not start with "/api/php"). Every action is limited to the caller's own rows.
"""
import os
import time

from flask import Blueprint, request

import core
from core import ok, query, check, DEMO, PanelError
from modules import php as P

bp = Blueprint("myphp", __name__, url_prefix="/api/myphp")
_last = {}   # (user id, action, version) -> time, simple rate limit


def _rate(key, secs):
    now = time.time()
    check(now - _last.get(key, 0) >= secs, f"Please wait {int(secs - (now - _last.get(key, 0))) + 1} s and try again")
    _last[key] = now


def _customer():
    u = core.me()
    return u if u and u.get("role") == "customer" else None


def _my_services(u):
    """The caller's own php-fpm masters: [{version, service, state, workers, memory, sites}]."""
    if not u:
        return []
    return [P._master_info(m) for m in P.customer_masters() if m["username"] == u["username"]]


@bp.get("/")
def overview():
    u = _customer()
    where, args = core.scope("s.owner_id")
    sites = P.site_rows(where, args)
    versions = P.site_versions()
    used = sorted({s["php"] for s in sites if s["php"]}, key=P.vkey)
    ext = {}
    for v in used:
        if v in P.installed_versions():
            ext[v] = sorted(set(P.mods_enabled(v, "fpm")) | set(P.builtin_modules(v)))
    svcs = []
    for m in _my_services(u):
        svcs.append({k: m.get(k) for k in ("version", "service", "state", "workers", "memory", "since", "max_children", "sites")})
    return ok({"sites": sites, "versions": versions, "services": svcs, "extensions": ext,
               "eol": {v: P.EOL.get(v, "") for v in versions}, "today": time.strftime("%Y-%m-%d"),
               "customer": bool(u)})


@bp.post("/site/<int:sid>/version")
def site_version(sid):
    from modules import sites
    site = sites.get_site(sid)          # 404 unless the caller owns it
    v = core.json_body(request).get("version")
    _rate((core.me()["id"], "switch", sid), 5)
    changed = P.switch_site_version(site, v)
    return ok({"php": v}, f"{site['domain']} now runs PHP {v}" if changed else "No change")


def _own_service(v):
    u = _customer()
    check(u, "Administrators manage PHP services in the PHP Manager")
    check(isinstance(v, str) and P.VER_RE.match(v), "Invalid PHP version")
    from modules import accounts
    svc = accounts.php_service(u["username"], v)
    check(any(m["service"] == svc for m in P.customer_masters() if m["username"] == u["username"]),
          f"You have no PHP {v} service")
    return u, svc


@bp.post("/restart")
def restart():
    v = core.json_body(request).get("version")
    u, svc = _own_service(v)
    _rate((u["id"], "restart", v), 30)
    P.restart_master(svc)
    return ok(msg=f"PHP {v} restarted")


@bp.get("/phpinfo")
def phpinfo():
    v = request.args.get("version", "")
    check(P.VER_RE.match(v or ""), "Invalid PHP version")
    u = _customer()
    if not u:   # administrator: shared master
        core.admin_only()
        P.check_fpm(v)
        return ok({"mode": "fpm", "sections": P.demo_phpinfo(v, "fpm") if DEMO else P.phpinfo_fpm(P.pool_socket(v), P.PROBE_DIR)})
    u, _ = _own_service(v)
    _rate((u["id"], "phpinfo", v), 5)
    from modules import accounts
    if DEMO:
        return ok({"mode": "fpm", "sections": P.demo_phpinfo(v, "fpm", u)})
    try:
        # probe file in the customer's own tmp folder (inside their open_basedir), executed by their own pool
        secs = P.phpinfo_fpm(accounts.pool_socket(u["username"], v), os.path.join(core.home_of(u), "tmp"),
                                 confine=core.home_of(u))
        return ok({"mode": "fpm", "sections": secs})
    except (OSError, PanelError, ValueError) as e:
        core.log.info("customer phpinfo fallback for %s/%s: %s", u["username"], v, e)
    # fallback: version + extension list only (no server-wide CLI phpinfo for customers)
    code, out = core.run([P.cli_bin(v), "-v"], env=P.CLEAN_ENV)
    rows = [["PHP Version", out.splitlines()[0] if code == 0 and out else v]]
    rows += [[m, "enabled"] for m in sorted(set(P.mods_enabled(v, "fpm")) | set(P.builtin_modules(v)))]
    return ok({"mode": "fallback", "sections": [{"name": f"PHP {v}", "rows": rows}]})
