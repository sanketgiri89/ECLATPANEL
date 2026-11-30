"""cPanel-style account tools: Domains (subdomains, addon domains, aliases / parked domains, document
root, force HTTPS, automatic DNS records), MultiPHP INI editor (.user.ini), per-site log viewer
(live tail, search, gz download), bandwidth / error metrics, custom MIME types and a disk usage explorer.

Builds on modules/sites.py (vhost rendering, write_conf, site rows), modules/siteext.py (log parser,
demo traffic, redirect settings), modules/files.py (path confinement) and, when present, modules/dns.py.
Every handler checks ownership: customers only ever see and change their own sites and home folder.
"""
import os
import re
import json
import time
import zlib
import heapq
import random
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from flask import Blueprint, request, Response

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO
from modules import sites, files as fm

try:
    from modules import siteext
except ImportError:  # pragma: no cover - siteext ships with the panel
    siteext = None

bp = Blueprint("domaintools", __name__, url_prefix="/api/domaintools")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS domain_meta (
    site_id INTEGER PRIMARY KEY, kind TEXT DEFAULT 'addon', parent_id INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS domain_dns (
    fqdn TEXT PRIMARY KEY, zone_id INTEGER, record_id INTEGER, site_id INTEGER DEFAULT 0, created INTEGER);
""")

CACHE_DIR = os.path.join(core.DATA_DIR, "domaintools-cache")
os.makedirs(CACHE_DIR, exist_ok=True)
LABEL_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))*$")
RELPATH_RE = re.compile(r"^[A-Za-z0-9_.@+-]+(/[A-Za-z0-9_.@+-]+)*$")


# --------------------------------------------------------------------------- shared helpers
def owner_of(site):
    return sites.site_owner(site)


def base_dir(owner):
    """Folder that holds the sites of this owner (customer home, or the admin web root)."""
    return core.home_of(owner) if owner else core.WWW_ROOT


def inside(path, base, allow_equal=False):
    p, b = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(base))
    return (allow_equal and p == b) or p.startswith(b.rstrip(os.sep) + os.sep)


def clean_rel(v, what="Folder"):
    v = str(v or "").replace("\\", "/").strip().strip("/")
    check(v and RELPATH_RE.match(v) and len(v) <= 200, f"{what}: use a path like example.com/blog (letters, digits, . _ - @ +)")
    check(not any(part in (".", "..") for part in v.split("/")), f"{what} may not contain . or ..")
    return v


def resolve_root(owner, rel):
    """Map a folder relative to the owner's base folder to an absolute path, confined to it."""
    base = base_dir(owner)
    full = os.path.join(base, *clean_rel(rel, "Document root").split("/"))
    check(inside(full, base), "Document root must be inside your home folder")
    top = rel.split("/")[0].lower()
    check(top not in ("logs", "tmp", ".ssh", "mail", ".config", ".claude"), f"'{top}' cannot be used as a document root")
    return full


def rel_root(site):
    base = base_dir(owner_of(site))
    try:
        rel = os.path.relpath(site["root"], base).replace("\\", "/")
    except ValueError:
        return site["root"]
    return site["root"] if rel.startswith("..") else rel


def docroot(site):
    """Effective web root (siteext's run directory, if any)."""
    try:
        o = json.loads(core.read_file(os.path.join(core.VHOST_EXT_DIR, site["domain"], "siteext.json"), "") or "{}")
    except ValueError:
        o = {}
    rd = o.get("rundir") or ""
    return os.path.join(site["root"], *rd.split("/")) if rd and site["type"] != "proxy" else site["root"]


def all_names():
    taken = set()
    for s in query("SELECT domain, aliases FROM sites"):
        taken.add(s["domain"])
        taken.update(a for a in (s["aliases"] or "").split() if a)
    return taken


def plan_cap(owner, col):
    """Optional per-plan column (added by the Resources builder); None = no extra limit."""
    p = core.plan_of(owner) if owner and owner.get("role") == "customer" else None
    v = p.get(col) if p else None
    return int(v) if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()) else None


def as_bool(v):
    return v in (True, 1, "1", "true", "on", "yes")


# --------------------------------------------------------------------------- DNS integration (optional)
def _dns():
    try:
        from modules import dns as d
        return d
    except ImportError:
        return None


def _zone_for(fqdn, owner_id):
    best = None
    for z in query("SELECT * FROM dns_zones"):
        if fqdn != z["domain"] and fqdn.endswith("." + z["domain"]) and (z["owner_id"] or 0) == (owner_id or 0):
            if not best or len(z["domain"]) > len(best["domain"]):
                best = z
    return best


def dns_add(fqdn, owner_id, site_id=0):
    """Add an A record for fqdn when a DNS zone of the parent domain is hosted here. Never fails the caller."""
    d = _dns()
    if not d:
        return ""
    try:
        z = _zone_for(fqdn, owner_id)
        if not z:
            return ""
        name = fqdn[: -len(z["domain"]) - 1]
        if query("SELECT id FROM dns_records WHERE zone_id=? AND name=?", (z["id"], name)):
            return ""   # the customer already manages this name
        rid = execute("INSERT INTO dns_records(zone_id,name,type,ttl,priority,weight,port,value,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      (z["id"], name, "A", 3600, 0, 0, 0, d.server_ip(), int(time.time())))
        try:
            d.apply_zone(z)
        except Exception:
            execute("DELETE FROM dns_records WHERE id=?", (rid,))
            raise
        execute("INSERT OR REPLACE INTO domain_dns(fqdn,zone_id,record_id,site_id,created) VALUES(?,?,?,?,?)",
                (fqdn, z["id"], rid, site_id, int(time.time())))
        return f"{name}.{z['domain']}"
    except Exception as e:  # noqa: BLE001
        core.log.warning("domaintools: DNS add for %s failed: %s", fqdn, e)
        return ""


def dns_remove(fqdn):
    """Remove the record this module added for fqdn (if any)."""
    row = query("SELECT * FROM domain_dns WHERE fqdn=?", (fqdn,), one=True)
    if not row:
        return False
    execute("DELETE FROM domain_dns WHERE fqdn=?", (fqdn,))
    d = _dns()
    if not d:
        return False
    try:
        z = query("SELECT * FROM dns_zones WHERE id=?", (row["zone_id"],), one=True)
        if not z:
            return False
        execute("DELETE FROM dns_records WHERE id=? AND zone_id=?", (row["record_id"], z["id"]))
        d.apply_zone(z)
        return True
    except Exception as e:  # noqa: BLE001
        core.log.warning("domaintools: DNS remove for %s failed: %s", fqdn, e)
        return False


def zone_names():
    try:
        return {z["domain"]: z for z in query("SELECT id, domain, owner_id FROM dns_zones")}
    except Exception:  # noqa: BLE001 - dns module not installed
        return {}


# --------------------------------------------------------------------------- domains
def cert_names(site, cache):
    """Names covered by the site's certificate (None = unknown/assume all)."""
    if not site["ssl"]:
        return set()
    if DEMO:
        return None
    if site["id"] not in cache:
        cert, _ = sites.ssl_paths(site)
        code, out = core.run(["openssl", "x509", "-noout", "-ext", "subjectAltName", "-in", cert])
        cache[site["id"]] = set(re.findall(r"DNS:([^,\s]+)", out)) if code == 0 else None
    return cache[site["id"]]


def redirect_state(site):
    if not siteext:
        return {}
    try:
        cfg = siteext.load_cfg(site["id"])["redirects"]
    except Exception:  # noqa: BLE001
        return {}
    whole = next((r for r in cfg.get("rules", []) if not r.get("src")), None)
    return {"www": cfg.get("www", ""), "to": whole["target"] if whole else "", "code": whole["code"] if whole else 0,
            "rules": len(cfg.get("rules", []))}


def classify(rows):
    """kind per site: 'sub' (subdomain of another site of the same owner), 'main' (first other site), 'addon'."""
    meta = {m["site_id"]: m for m in query("SELECT * FROM domain_meta")}
    by_owner = defaultdict(list)
    for s in rows:
        by_owner[s["owner_id"] or 0].append(s)
    kinds, parents = {}, {}
    for oid, lst in by_owner.items():
        doms = {s["domain"]: s for s in lst}
        has_main = False
        for s in sorted(lst, key=lambda x: x["id"]):
            m = meta.get(s["id"])
            par = next((doms[p] for p in sorted(doms, key=len, reverse=True) if s["domain"].endswith("." + p)), None)
            if (m and m["kind"] == "sub") or par:
                kinds[s["id"]] = "sub"
                parents[s["id"]] = (par or {}).get("id") or (m or {}).get("parent_id") or 0
            elif oid and not has_main:   # a customer's first own domain is the account's main domain
                kinds[s["id"]] = "main"
                has_main = True
            else:
                kinds[s["id"]] = "addon"
    return kinds, parents


@bp.get("/domains")
def list_domains():
    where, args = core.scope("s.owner_id")
    rows = query(f"SELECT s.*, COALESCE(u.username,'') AS owner FROM sites s LEFT JOIN users u ON u.id=s.owner_id "
                 f"WHERE {where} ORDER BY s.domain", args)
    kinds, parents = classify(rows)
    zones, certs, out = zone_names(), {}, []
    byid = {s["id"]: s for s in rows}

    def zone_of(name):
        n = name[2:] if name.startswith("*.") else name
        while n and "." in n:
            if n in zones:
                return n
            n = n.split(".", 1)[1]
        return ""
    for s in rows:
        cn = cert_names(s, certs)
        red = redirect_state(s)
        base = {"site_id": s["id"], "site": s["domain"], "root": s["root"], "root_rel": rel_root(s), "enabled": s["enabled"],
                "site_type": s["type"], "php": s["php"], "force_https": s["force_https"], "owner": s["owner"], "owner_id": s["owner_id"]}
        out.append(dict(base, domain=s["domain"], kind=kinds[s["id"]], parent=byid.get(parents.get(s["id"]), {}).get("domain", ""),
                        ssl="ok" if s["ssl"] and (cn is None or s["domain"] in cn) else ("missing" if s["ssl"] else "none"),
                        ssl_type=s["ssl_type"], redirect=red, dns=zone_of(s["domain"])))
        for a in (s["aliases"] or "").split():
            www = a == "www." + s["domain"]
            rto = ""
            if red.get("to"):
                rto = red["to"]
            elif red.get("www") == "to_root" and www:
                rto = "https://" + s["domain"] if s["ssl"] else "http://" + s["domain"]
            out.append(dict(base, domain=a, kind="alias", parent=s["domain"], www=www,
                            ssl="ok" if s["ssl"] and (cn is None or a in cn) else ("missing" if s["ssl"] else "none"),
                            ssl_type=s["ssl_type"], redirect={"to": rto}, dns=zone_of(a)))
    order = {"main": 0, "addon": 1, "sub": 2, "alias": 3}
    out.sort(key=lambda r: (r["owner"], order[r["kind"]], r["domain"]))
    return ok({"domains": out, "sites": [{"id": s["id"], "domain": s["domain"], "root_rel": rel_root(s), "type": s["type"],
                                          "php": s["php"], "owner_id": s["owner_id"], "owner": s["owner"]} for s in rows],
               "php": sites.php_versions(), "dns": _dns() is not None})


def new_site(owner, domain, root, typ, php, proxy_port, kind, parent_id=0, note=""):
    """Create a site row + vhost exactly like sites.create_site, with a chosen document root."""
    check(domain not in all_names(), f"{domain} is already hosted on this server")
    core.check_limit("sites", owner)
    site = sites.site_payload({"type": typ, "php": php, "proxy_port": proxy_port},
                              {"domain": domain, "aliases": "", "force_https": 0, "note": note[:200]})
    site.update(root=root, ssl=0, ssl_type="", enabled=1, owner_id=owner["id"] if owner else 0)
    created = not os.path.isdir(root)
    os.makedirs(root, exist_ok=True)
    if not os.listdir(root):
        core.write_file(os.path.join(root, "index.html"), sites.DEFAULT_INDEX.format(d=domain, root=root))
    core.chown_owner(root, owner)
    try:
        sites.write_conf(site)
    except Exception:
        if created:
            shutil.rmtree(root, ignore_errors=True)
        raise
    sid = execute("INSERT INTO sites(domain,aliases,root,type,php,proxy_port,ssl,ssl_type,force_https,"
                  "enabled,note,created,owner_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (domain, "", root, site["type"], site["php"], site["proxy_port"], 0, "", 0, 1, site["note"],
                   int(time.time()), site["owner_id"]))
    execute("INSERT OR REPLACE INTO domain_meta(site_id,kind,parent_id,created) VALUES(?,?,?,?)",
            (sid, kind, parent_id, int(time.time())))
    return sid


@bp.post("/subdomain")
def add_subdomain():
    d = core.json_body(request)
    parent = sites.get_site(int(d.get("parent_id") or 0))
    label = str(d.get("label") or "").strip().lower().rstrip(".")
    if label.endswith("." + parent["domain"]):
        label = label[: -len(parent["domain"]) - 1]
    check(LABEL_RE.match(label) and label != "www", "Subdomain: letters, digits and - (e.g. blog or shop.eu)")
    fqdn = core.clean_domain(f"{label}.{parent['domain']}")
    owner = owner_of(parent)
    cap = plan_cap(owner, "max_subdomains")
    if cap is not None:
        used = query("SELECT COUNT(*) n FROM domain_meta m JOIN sites s ON s.id=m.site_id WHERE m.kind='sub' AND s.owner_id=?",
                     (owner["id"],), one=True)["n"]
        check(used < cap, f"Your plan allows {cap} subdomains. Upgrade your plan to add more.")
    mode = d.get("root_mode") or "inside"
    check(mode in ("inside", "own", "custom"), "Invalid document root option")
    if mode == "inside":
        root = os.path.join(parent["root"], *label.split("."))
        check(inside(root, base_dir(owner)), "Document root must be inside your home folder")
    elif mode == "own":
        root = os.path.join(base_dir(owner), fqdn)
    else:
        root = resolve_root(owner, d.get("root"))
    typ = d.get("type") or (parent["type"] if parent["type"] != "proxy" else "php")
    php = d.get("php") or parent["php"] or ""
    sid = new_site(owner, fqdn, root, typ, php, d.get("proxy_port"), "sub", parent["id"])
    rec = dns_add(fqdn, parent["owner_id"], sid)
    oplog("subdomain_create", fqdn)
    return ok({"id": sid, "dns": rec}, f"Subdomain {fqdn} created" + (f" (DNS record {rec} added)" if rec else ""))


@bp.post("/addon")
def add_addon():
    d = core.json_body(request)
    domain = core.clean_domain(d.get("domain"))
    check(not domain.startswith("*."), "Enter a domain without a wildcard")
    owner = core.owner_for_new(d)
    root = resolve_root(owner, d.get("root")) if str(d.get("root") or "").strip() else os.path.join(base_dir(owner), domain)
    sid = new_site(owner, domain, root, d.get("type") or "php", d.get("php"), d.get("proxy_port"), "addon",
                   note=str(d.get("note") or ""))
    msg = f"Addon domain {domain} created"
    if as_bool(d.get("www", True)) and f"www.{domain}" not in all_names():
        site = query("SELECT * FROM sites WHERE id=?", (sid,), one=True)
        try:
            new = dict(site, aliases=f"www.{domain}")
            sites.write_conf(new)
            execute("UPDATE sites SET aliases=? WHERE id=?", (new["aliases"], sid))
        except PanelError:
            msg += " (could not add the www alias)"
    oplog("addon_create", domain)
    return ok({"id": sid}, msg)


@bp.post("/alias")
def add_alias():
    d = core.json_body(request)
    site = sites.get_site(int(d.get("site_id") or 0))
    alias = core.clean_domain(d.get("domain"))
    check(alias != site["domain"], "That is already the site's main domain")
    check(alias not in all_names(), f"{alias} is already hosted on this server")
    if alias.startswith("*.") and not core.is_admin():
        mine = [s["domain"] for s in query("SELECT domain FROM sites WHERE owner_id=?", (core.me()["id"],))]
        check(alias[2:] in mine, "Wildcard aliases are only allowed for your own domains (e.g. *.example.com)")
    owner = owner_of(site)
    cap = plan_cap(owner, "max_aliases")
    if cap is not None:
        used = sum(len((s["aliases"] or "").split()) for s in query("SELECT aliases FROM sites WHERE owner_id=?", (owner["id"],)))
        check(used < cap, f"Your plan allows {cap} aliases / parked domains.")
    check(len(site["aliases"].split()) < 100, "Too many aliases on this site")
    new = dict(site, aliases=sites.parse_aliases(site["aliases"] + " " + alias, site["domain"]))
    sites.write_conf(new)
    execute("UPDATE sites SET aliases=? WHERE id=?", (new["aliases"], site["id"]))
    rec = dns_add(alias, site["owner_id"], site["id"]) if not alias.startswith("*.") else ""
    oplog("alias_add", f"{alias} -> {site['domain']}")
    msg = f"{alias} now points to {site['domain']}"
    if site["ssl"]:
        msg += ". Reissue the SSL certificate to cover it."
    return ok({"dns": rec}, msg)


@bp.post("/alias/remove")
def remove_alias():
    d = core.json_body(request)
    site = sites.get_site(int(d.get("site_id") or 0))
    alias = str(d.get("domain") or "").strip().lower()
    names = site["aliases"].split()
    check(alias in names, "Alias not found")
    new = dict(site, aliases=" ".join(a for a in names if a != alias))
    sites.write_conf(new)
    execute("UPDATE sites SET aliases=? WHERE id=?", (new["aliases"], site["id"]))
    dns_remove(alias)
    oplog("alias_remove", f"{alias} ({site['domain']})")
    return ok(msg=f"{alias} removed")


@bp.post("/<int:sid>/docroot")
def change_docroot(sid):
    site = sites.get_site(sid)
    owner = owner_of(site)
    d = core.json_body(request)
    root = resolve_root(owner, d.get("root"))
    check(not inside(site["root"], root) or os.path.realpath(root) == os.path.realpath(site["root"]),
          "The new document root cannot be a parent folder of the current one")
    created = not os.path.isdir(root)
    os.makedirs(root, exist_ok=True)
    if created:
        core.chown_owner(root, owner)
    try:
        sites.write_conf(dict(site, root=root))
    except Exception:
        if created:
            shutil.rmtree(root, ignore_errors=True)
        raise
    execute("UPDATE sites SET root=? WHERE id=?", (root, sid))
    oplog("site_docroot", f"{site['domain']} -> {root}")
    return ok({"root": root}, "Document root changed")


@bp.post("/<int:sid>/https")
def force_https(sid):
    site = sites.get_site(sid)
    on = 1 if as_bool(core.json_body(request).get("on")) else 0
    check(site["ssl"] or not on, "Enable SSL for this site first (Websites > Manage > SSL)")
    sites.write_conf(dict(site, force_https=on))
    execute("UPDATE sites SET force_https=? WHERE id=?", (on, sid))
    oplog("site_force_https", f"{site['domain']} {'on' if on else 'off'}")
    return ok({"force_https": on}, "HTTPS is now forced" if on else "HTTP is allowed again")


@bp.post("/<int:sid>/remove")
def remove_domain(sid):
    site = sites.get_site(sid)
    rows = query("SELECT * FROM sites WHERE owner_id=?", (site["owner_id"],))
    kinds, _ = classify(rows)
    check(core.is_admin() or kinds.get(sid) != "main",
          "The main domain of your account cannot be removed here - contact support")
    return sites.delete_site(sid)    # same cleanup as Websites > Delete (calls on_site_delete below)


def on_site_delete(site):
    execute("DELETE FROM domain_meta WHERE site_id=?", (site["id"],))
    for r in query("SELECT fqdn FROM domain_dns WHERE site_id=?", (site["id"],)):
        dns_remove(r["fqdn"])
    for f in os.listdir(CACHE_DIR):
        if f.startswith(f"m-{site['id']}-"):
            try:
                os.remove(os.path.join(CACHE_DIR, f))
            except OSError:
                pass


# --------------------------------------------------------------------------- MultiPHP INI editor (.user.ini)
TZ_RE = re.compile(r"^(UTC|[A-Z][A-Za-z_+-]{1,30}(/[A-Za-z0-9_+-]{1,30}){1,2})$")
SIZE_RE = re.compile(r"^(\d{1,7})\s*([KMG]?)$", re.I)
ERROR_LEVELS = {"all": "E_ALL", "production": "E_ALL & ~E_DEPRECATED & ~E_STRICT", "no_notice": "E_ALL & ~E_NOTICE & ~E_DEPRECATED",
                "errors": "E_ERROR | E_WARNING | E_PARSE", "none": "0"}
CHARSETS = ("UTF-8", "ISO-8859-1", "windows-1252")
SYSTEM_ONLY = {"allow_url_fopen", "allow_url_include", "disable_functions", "disable_classes", "open_basedir", "file_uploads",
               "expose_php", "upload_tmp_dir", "sys_temp_dir", "error_log", "session.save_path", "extension", "zend_extension",
               "max_input_nesting_level", "enable_dl", "auto_prepend_file", "auto_append_file", "user_ini.filename",
               "user_ini.cache_ttl", "opcache.enable", "mail.log", "sendmail_path"}


def _bytes(v):
    m = SIZE_RE.match(str(v).strip())
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[m.group(2).upper()]


def _norm_size(v):
    m = SIZE_RE.match(str(v).strip())
    return f"{int(m.group(1))}{m.group(2).upper()}"


def caps(owner):
    admin_site = not owner
    return {"memory_mb": 4096 if admin_site else (plan_cap(owner, "php_memory_mb") or 512),
            "upload_mb": 2048 if admin_site else (plan_cap(owner, "php_upload_mb") or 512),
            "exec": 3600 if admin_site else (plan_cap(owner, "php_max_exec") or 300)}


# key: (label, kind, default, help)
INI = {
    "memory_limit": ("Memory limit", "size", "128M", "Maximum memory one PHP request may use"),
    "upload_max_filesize": ("Max upload file size", "size", "64M", "Largest single file that can be uploaded"),
    "post_max_size": ("Max POST size", "size", "64M", "Must be at least the upload size"),
    "max_execution_time": ("Max execution time (s)", "int", "30", "How long a script may run"),
    "max_input_time": ("Max input time (s)", "int", "60", "Time allowed to parse request data (-1 = same as execution)"),
    "max_input_vars": ("Max input vars", "int", "1000", "Form fields per request (raise for big menus / WooCommerce)"),
    "max_file_uploads": ("Max files per upload", "int", "20", "Files allowed in one request"),
    "display_errors": ("Display errors", "bool", "Off", "Show errors in the page (turn off on live sites)"),
    "display_startup_errors": ("Display startup errors", "bool", "Off", ""),
    "log_errors": ("Log errors", "bool", "On", "Write errors to the PHP error log"),
    "error_reporting": ("Error reporting", "enum", "production", "Which errors are reported"),
    "date.timezone": ("Timezone", "tz", "UTC", "Default timezone, e.g. Europe/Berlin"),
    "session.gc_maxlifetime": ("Session lifetime (s)", "int", "1440", "Seconds before idle sessions are cleaned up"),
    "session.cookie_lifetime": ("Session cookie lifetime (s)", "int", "0", "0 = until the browser closes"),
    "session.cookie_httponly": ("Session cookie HttpOnly", "bool", "Off", ""),
    "session.cookie_secure": ("Session cookie Secure", "bool", "Off", "Only send the session cookie over HTTPS"),
    "session.use_strict_mode": ("Session strict mode", "bool", "Off", ""),
    "short_open_tag": ("Short open tags", "bool", "Off", "Allow <? ... ?>"),
    "output_buffering": ("Output buffering", "buffer", "4096", "Off, On or a size in bytes"),
    "zlib.output_compression": ("Zlib output compression", "bool", "Off", ""),
    "default_socket_timeout": ("Socket timeout (s)", "int", "60", ""),
    "default_charset": ("Default charset", "charset", "UTF-8", ""),
    "pcre.backtrack_limit": ("PCRE backtrack limit", "int", "1000000", ""),
}
INT_RANGES = {"max_input_time": (-1, None), "max_input_vars": (100, 100000), "max_file_uploads": (1, 200),
              "session.gc_maxlifetime": (60, 2592000), "session.cookie_lifetime": (0, 31536000),
              "default_socket_timeout": (1, 600), "pcre.backtrack_limit": (100000, 10000000)}


def valid_tz(v):
    try:
        import zoneinfo
        zones = zoneinfo.available_timezones()
    except Exception:  # noqa: BLE001
        zones = set()
    return v in zones if zones else bool(TZ_RE.match(v))


def clean_ini(key, v, owner):
    """Validate one setting -> normalized value written to .user.ini. Raises with a friendly message."""
    if key in SYSTEM_ONLY:
        raise PanelError(f"{key} can only be changed server-wide by the administrator (PHP_INI_SYSTEM)")
    check(key in INI, f"{key} is not an editable setting. Allowed: {', '.join(INI)}")
    label, kind, _, _ = INI[key]
    v = str(v if v is not None else "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1].strip()
    c = caps(owner)
    if kind == "size":
        if key == "memory_limit" and v == "-1":
            check(not owner, "Unlimited memory (-1) is not allowed on hosting plans")
            return "-1"
        b = _bytes(v)
        check(b is not None, f"{label}: use a size like 256M")
        cap = c["memory_mb"] if key == "memory_limit" else c["upload_mb"]
        lo = 16 if key == "memory_limit" else 1
        check(lo * 1024 ** 2 <= b <= cap * 1024 ** 2, f"{label} must be between {lo}M and {cap}M")
        return _norm_size(v)
    if kind == "int":
        check(re.match(r"^-?\d{1,9}$", v), f"{label} must be a whole number")
        n = int(v)
        if key == "max_execution_time":
            lo, hi = (0 if not owner else 1), c["exec"]
        else:
            lo, hi = INT_RANGES[key]
            if hi is None:
                hi = c["exec"]
        check(lo <= n <= hi, f"{label} must be between {lo} and {hi}")
        return str(n)
    if kind == "bool":
        lv = v.lower()
        check(lv in ("on", "off", "1", "0", "true", "false", "yes", "no"), f"{label} must be On or Off")
        return "On" if lv in ("on", "1", "true", "yes") else "Off"
    if kind == "enum":
        if v in ERROR_LEVELS:
            return ERROR_LEVELS[v]
        norm = re.sub(r"\s+", " ", v)
        check(norm in ERROR_LEVELS.values(), f"{label}: choose one of " + "; ".join(ERROR_LEVELS.values()))
        return norm
    if kind == "tz":
        check(valid_tz(v), f"Unknown timezone: {v[:40]}")
        return v
    if kind == "buffer":
        if v.lower() in ("on", "off"):
            return v.capitalize()
        check(re.match(r"^\d{1,6}$", v) and int(v) <= 1048576, f"{label}: Off, On or a size in bytes up to 1048576")
        return v
    if kind == "charset":
        check(v in CHARSETS, f"{label}: one of {', '.join(CHARSETS)}")
        return v
    raise PanelError("Unsupported setting")


def parse_ini(text, owner, strict=True):
    """Parse .user.ini text -> (values dict, problems list). strict raises on the first problem."""
    vals, problems = {}, []
    for no, raw in enumerate(str(text or "").replace("\r", "").split("\n"), 1):
        line = raw.strip()
        if not line or line[0] in ";#":
            continue
        try:
            check(not line.startswith("["), f"Line {no}: sections like {line[:30]} are not supported")
            m = re.match(r"^([A-Za-z0-9_.]{1,64})\s*=\s*(.*)$", line)
            check(m, f"Line {no}: expected  key = value")
            key, val = m.group(1).lower(), m.group(2).strip()
            if not (val[:1] in "\"'"):
                val = val.split(";", 1)[0].strip()
            check(len(val) <= 200, f"Line {no}: value too long")
            try:
                vals[key] = clean_ini(key, val, owner)
            except PanelError as e:
                raise PanelError(f"Line {no}: {e}")
        except PanelError as e:
            if strict:
                raise
            problems.append(str(e))
    return vals, problems


def render_ini(vals):
    lines = ["; PHP settings for this website - managed by Eclatrecon Panel (Websites > PHP settings)",
             "; PHP-FPM re-reads this file within 5 minutes (user_ini.cache_ttl)."]
    for k in INI:
        if k in vals:
            v = vals[k]
            lines.append(f'{k} = "{v}"' if k == "date.timezone" else f"{k} = {v}")
    return "\n".join(lines) + "\n"


def ini_path(site):
    return os.path.join(docroot(site), ".user.ini")


def php_site(sid):
    site = sites.get_site(sid)
    check(site["type"] == "php" and site["php"], "PHP settings apply to PHP websites only")
    return site


@bp.get("/<int:sid>/phpini")
def get_phpini(sid):
    site = php_site(sid)
    owner = owner_of(site)
    path = ini_path(site)
    raw = core.read_file(path, "")
    vals, problems = parse_ini(raw, owner, strict=False)
    c = caps(owner)
    return ok({"values": vals, "raw": raw, "problems": problems, "path": path, "php": site["php"], "caps": c,
               "fields": [{"key": k, "label": v[0], "kind": v[1], "default": v[2], "help": v[3]} for k, v in INI.items()],
               "error_levels": ERROR_LEVELS, "charsets": CHARSETS,
               "system": sorted(["allow_url_fopen", "allow_url_include", "disable_functions", "open_basedir", "file_uploads", "expose_php"])})


_last_reload = {}


@bp.post("/<int:sid>/phpini")
def save_phpini(sid):
    site = php_site(sid)
    owner = owner_of(site)
    d = core.json_body(request)
    if d.get("mode") == "editor":
        text = str(d.get("text") or "")
        check(len(text) <= 20000, "File is too long")
        vals, _ = parse_ini(text, owner, strict=True)
    else:
        vals = {}
        check(isinstance(d.get("values") or {}, dict), "Invalid settings")
        for k, v in (d.get("values") or {}).items():
            k = str(k).lower()
            check(k not in SYSTEM_ONLY, f"{k} can only be changed server-wide by the administrator (PHP_INI_SYSTEM)")
            check(k in INI, f"{k} is not an editable setting")
            if v in (None, ""):
                continue
            vals[k] = clean_ini(k, v, owner)
    if "upload_max_filesize" in vals and "post_max_size" in vals:
        check(_bytes(vals["post_max_size"]) >= _bytes(vals["upload_max_filesize"]),
              "Max POST size must be at least the max upload file size")
    path = ini_path(site)
    check(inside(path, site["root"], allow_equal=False), "Invalid site folder")
    if vals:
        core.write_file(path, render_ini(vals), 0o644)
        core.chown_owner(path, owner)
    elif os.path.exists(path):
        os.remove(path)
    # graceful FPM reload so new values apply now (rate limited; otherwise PHP picks them up within 5 min)
    ver = site["php"]
    if time.time() - _last_reload.get(ver, 0) > 60:
        _last_reload[ver] = time.time()
        core.run(["systemctl", "reload", f"php{ver}-fpm"])
    oplog("php_ini", f"{site['domain']} ({len(vals)} settings)")
    return ok({"values": vals, "raw": render_ini(vals) if vals else ""}, "PHP settings saved")


# --------------------------------------------------------------------------- logs
LEVELS = ("emerg", "alert", "crit", "error", "warn", "notice", "info", "debug")
IPQ_RE = re.compile(r"^[0-9a-fA-F:.]{1,45}$")
STATUS_Q = re.compile(r"^([1-5]\d\d|[1-5]xx|err)$")
MAX_TAIL = 2 * 1024 * 1024


def log_path(site, kind):
    if kind == "access":
        return os.path.join(core.WWW_LOGS, site["domain"] + ".log")
    if kind == "error":
        return os.path.join(core.WWW_LOGS, site["domain"] + ".error.log")
    if kind == "php":
        owner = owner_of(site)
        check(owner, "The PHP error log is per hosting account; admin sites log PHP errors to the nginx error log")
        return os.path.join(core.home_of(owner), "logs", "php-error.log")
    raise PanelError("Unknown log type")


def demo_errors(path, site):
    rnd = random.Random(site["domain"] + path)
    now = datetime.now()
    php = path.endswith("php-error.log")
    msgs = (["PHP Warning:  Undefined array key \"page\" in {r}/index.php on line 42",
             "PHP Fatal error:  Uncaught Error: Call to undefined function mysql_connect() in {r}/inc/db.php:12",
             "PHP Deprecated:  Creation of dynamic property Cart::$items is deprecated in {r}/lib/Cart.php on line 18",
             "PHP Warning:  file_get_contents({r}/cache/menu.json): Failed to open stream: No such file or directory in {r}/inc/menu.php on line 7",
             "PHP Notice:  Undefined variable: user in {r}/templates/header.php on line 23"]
            if php else
            ['open() "{r}/favicon.ico" failed (2: No such file or directory), client: {ip}, server: {d}, request: "GET /favicon.ico HTTP/1.1", host: "{d}"',
             'open() "{r}/.env" failed (2: No such file or directory), client: {ip}, server: {d}, request: "GET /.env HTTP/1.1", host: "{d}"',
             'FastCGI sent in stderr: "PHP message: PHP Fatal error:  Allowed memory size of 134217728 bytes exhausted (tried to allocate 20480 bytes) in {r}/wp-includes/class-wpdb.php on line 2349" while reading response header from upstream, client: {ip}, server: {d}, request: "GET /shop/ HTTP/1.1", upstream: "fastcgi://unix:/run/php/php8.3-fpm.sock:", host: "{d}"',
             'upstream timed out (110: Connection timed out) while reading response header from upstream, client: {ip}, server: {d}, request: "POST /wp-admin/admin-ajax.php HTTP/1.1", host: "{d}"',
             'client intended to send too large body: 734003200 bytes, client: {ip}, server: {d}, request: "POST /upload HTTP/1.1", host: "{d}"',
             'directory index of "{r}/uploads/" is forbidden, client: {ip}, server: {d}, request: "GET /uploads/ HTTP/1.1", host: "{d}"'])
    out = []
    for i in range(60, 0, -1):
        t = now - timedelta(minutes=i * rnd.randint(20, 60))
        ip = f"{rnd.randint(11, 223)}.{rnd.randint(0, 255)}.{rnd.randint(0, 255)}.{rnd.randint(1, 254)}"
        m = rnd.choice(msgs).format(r=site["root"].replace("\\", "/"), ip=ip, d=site["domain"])
        if php:
            out.append(f"[{t.strftime('%d-%b-%Y %H:%M:%S')} UTC] {m}")
        else:
            lvl = "crit" if "timed out" in m else ("error" if "failed" in m or "Fatal" in m or "forbidden" in m else "warn")
            out.append(f"{t.strftime('%Y/%m/%d %H:%M:%S')} [{lvl}] {rnd.randint(1000, 9999)}#0: *{rnd.randint(1, 99999)} {m}")
    out.sort()
    core.write_file(path, "\n".join(out) + "\n")


def ensure_demo(site, kind, path):
    if not DEMO or (os.path.exists(path) and os.path.getsize(path) > 0):
        return
    if kind == "access" and siteext:
        siteext.demo_log(path, site["domain"])
    elif kind in ("error", "php"):
        demo_errors(path, site)


def read_range(path, start, limit):
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(limit)
    text = data.decode("utf-8", errors="replace")
    return text.splitlines()


def parse_access(line):
    m = siteext.LOG_RE.match(line) if siteext else None
    if not m:
        return None
    ip, ts, method, url, status, size, ref, ua = m.groups()
    ua = ua or ""
    return {"ip": ip, "t": ts.split()[0], "m": method or "", "path": url or "", "st": status, "sz": int(size) if size and size.isdigit() else 0,
            "ref": ref or "", "ua": ua, "bot": is_bot(ua)}


BOT_RE = re.compile(r"bot|crawl|spider|slurp|facebookexternalhit|bingpreview|curl|wget|python-requests|go-http|scrapy|headless|httpclient|zgrab|masscan", re.I)


def is_bot(ua):
    return not ua or ua == "-" or bool(BOT_RE.search(ua))


def status_match(st, q):
    if not q:
        return True
    if q == "err":
        return st >= "400"
    if q.endswith("xx"):
        return st[:1] == q[0]
    return st == q


@bp.get("/<int:sid>/logs")
def view_logs(sid):
    site = sites.get_site(sid)
    a = request.args
    kind = a.get("type", "access")
    path = log_path(site, kind)
    ensure_demo(site, kind, path)
    q = (a.get("q") or "").strip()[:200].lower()
    st = (a.get("status") or "").strip().lower()
    ip = (a.get("ip") or "").strip()
    pq = (a.get("path") or "").strip()[:200]
    lvl = (a.get("level") or "").strip().lower()
    check(not st or STATUS_Q.match(st), "Status filter: e.g. 404, 5xx or err")
    check(not ip or IPQ_RE.match(ip), "IP filter: digits, dots and colons only")
    check(not lvl or lvl in LEVELS, "Unknown level")
    try:
        lines_n = max(10, min(int(a.get("lines") or 300), 2000))
        after = int(a.get("after")) if a.get("after") not in (None, "") else None
    except ValueError:
        raise PanelError("Invalid number")
    size = os.path.getsize(path) if os.path.exists(path) else 0
    if after is not None and 0 <= after <= size:
        start = after if size - after <= MAX_TAIL else size - MAX_TAIL
        raw = read_range(path, start, MAX_TAIL) if size > after else []
        if start != after and raw:
            raw = raw[1:]
    else:
        start = max(0, size - MAX_TAIL)
        raw = read_range(path, start, MAX_TAIL) if size else []
        if start and raw:
            raw = raw[1:]
    out = []
    for line in raw:
        if not line.strip():
            continue
        if q and q not in line.lower():
            continue
        if kind == "access":
            e = parse_access(line)
            if not e:
                continue
            if (st and not status_match(e["st"], st)) or (ip and not e["ip"].startswith(ip)) or (pq and pq not in e["path"]):
                continue
            out.append(e)
        else:
            if ip and ip not in line:
                continue
            if pq and pq not in line:
                continue
            if lvl:
                m = re.search(r"\[(\w+)\]", line)
                lv = m.group(1).lower() if m else ""
                if php_level(line) != lvl and lv != lvl:
                    continue
            out.append({"raw": line[:4000], "level": line_level(line)})
    return ok({"entries": out[-lines_n:], "offset": size, "size": size, "path": path, "matched": len(out),
               "demo": DEMO, "kind": kind})


def php_level(line):
    m = re.search(r"PHP (Fatal error|Parse error|Warning|Notice|Deprecated)", line)
    if not m:
        return ""
    return {"Fatal error": "crit", "Parse error": "crit", "Warning": "warn", "Notice": "notice", "Deprecated": "notice"}[m.group(1)]


def line_level(line):
    m = re.search(r"\[(emerg|alert|crit|error|warn|notice|info|debug)\]", line)
    if m:
        return m.group(1)
    return php_level(line) or ""


@bp.get("/<int:sid>/logs/download")
def download_log(sid):
    site = sites.get_site(sid)
    kind = request.args.get("type", "access")
    path = log_path(site, kind)
    ensure_demo(site, kind, path)
    check(os.path.isfile(path), "This log is empty")
    name = f"{site['domain']}-{kind}-{time.strftime('%Y%m%d-%H%M')}.log.gz"
    oplog("log_download", f"{site['domain']} {kind}")

    def gen():
        z = zlib.compressobj(6, zlib.DEFLATED, 31)   # gzip container
        with open(path, "rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                out = z.compress(chunk)
                if out:
                    yield out
        yield z.flush()
    return Response(gen(), mimetype="application/gzip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


# --------------------------------------------------------------------------- metrics (bandwidth + errors)
def rotated(base):
    out = [base]
    for i in range(1, 32):
        for p in (f"{base}.{i}", f"{base}.{i}.gz"):
            if os.path.exists(p):
                out.append(p)
    return out


def bot_name(ua):
    m = re.search(r"([A-Za-z][\w.-]*(?:bot|spider|crawler|Bot|Spider|Crawler))", ua or "")
    if m:
        return m.group(1)[:40]
    return (ua or "-").split("/")[0][:40] or "-"


def compute_metrics(site, days):
    base = os.path.join(core.WWW_LOGS, site["domain"] + ".log")
    ensure_demo(site, "access", base)
    paths = rotated(base)
    errp = os.path.join(core.WWW_LOGS, site["domain"] + ".error.log")
    ensure_demo(site, "error", errp)
    sig = [[p, os.path.getsize(p), int(os.path.getmtime(p))] for p in paths + [errp] if os.path.exists(p)]
    cf = os.path.join(CACHE_DIR, f"m-{site['id']}-{days}.json")
    try:
        cached = json.loads(core.read_file(cf, "") or "{}")
        if cached.get("sig") == sig and time.time() - cached.get("at", 0) < 3600:
            return cached["data"]
    except ValueError:
        pass
    since = (datetime.now() - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    keys = [(since + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
    day = {k: {"day": k, "hits": 0, "bytes": 0, "bot_hits": 0, "bot_bytes": 0, "e4": 0, "e5": 0} for k in keys}
    month = defaultdict(lambda: {"hits": 0, "bytes": 0})
    urls, url_bytes, ips, ip_bytes, status, bots = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
    nf, e5 = Counter(), Counter()
    tot = {"hits": 0, "bytes": 0, "bot_hits": 0, "bot_bytes": 0, "visitors": 0}
    visitors = set()
    for p in paths:
        for line in (siteext.read_lines(p) if siteext else []):
            m = siteext.LOG_RE.match(line)
            if not m:
                continue
            ip, ts, method, url, st, size, ref, ua = m.groups()
            try:
                t = datetime.strptime(ts.split()[0], "%d/%b/%Y:%H:%M:%S")
            except ValueError:
                continue
            k = t.strftime("%Y-%m-%d")
            if k not in day:
                continue
            b = int(size) if size and size.isdigit() else 0
            bot = is_bot(ua or "")
            dd = day[k]
            dd["hits"] += 1
            dd["bytes"] += b
            mo = month[k[:7]]
            mo["hits"] += 1
            mo["bytes"] += b
            tot["hits"] += 1
            tot["bytes"] += b
            if bot:
                dd["bot_hits"] += 1
                dd["bot_bytes"] += b
                tot["bot_hits"] += 1
                tot["bot_bytes"] += b
                bots[bot_name(ua)] += 1
            else:
                visitors.add(ip)
            u = (url or "-").split("?")[0][:200]
            urls[u] += 1
            url_bytes[u] += b
            ips[ip] += 1
            ip_bytes[ip] += b
            status[st] += 1
            if st.startswith("4"):
                dd["e4"] += 1
                if st == "404":
                    nf[u] += 1
            elif st.startswith("5"):
                dd["e5"] += 1
                e5[u] += 1
    # error log summary (last 24 h)
    levels, recent = Counter(), []
    cutoff = datetime.now() - timedelta(hours=24)
    for line in (siteext.read_lines(errp) if siteext else []):
        m = re.match(r"^(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) \[(\w+)\]", line)
        if not m:
            continue
        try:
            if datetime.strptime(m.group(1), "%Y/%m/%d %H:%M:%S") < cutoff:
                continue
        except ValueError:
            continue
        levels[m.group(2)] += 1
        recent.append(line[:500])
    tot["visitors"] = len(visitors)
    top = lambda c, n=10, extra=None: [{"k": k, "n": v, **({"b": extra[k]} if extra else {})} for k, v in c.most_common(n)]  # noqa: E731
    classes = Counter()
    for k, v in status.items():
        classes[k[0] + "xx"] += v
    data = {
        "days": days, "domain": site["domain"], "total": tot, "daily": [day[k] for k in keys],
        "monthly": [{"month": k, **v} for k, v in sorted(month.items())],
        "top_urls": top(urls, 15, url_bytes), "top_bw_urls": [{"k": k, "n": urls[k], "b": v} for k, v in url_bytes.most_common(10)],
        "top_ips": top(ips, 15, ip_bytes), "status": top(status, 20), "classes": dict(classes),
        "bots": top(bots, 10), "not_found": top(nf, 10), "server_errors": top(e5, 10),
        "error_levels": dict(levels), "recent_errors": recent[-8:],
        "files": [os.path.basename(p) for p in paths if os.path.exists(p)], "demo": DEMO,
    }
    try:
        core.write_file(cf, json.dumps({"sig": sig, "at": time.time(), "data": data}))
    except OSError:
        pass
    return data


def _days():
    try:
        return max(1, min(int(request.args.get("days") or 30), 92))
    except ValueError:
        return 30


@bp.get("/<int:sid>/metrics")
def site_metrics(sid):
    return ok(compute_metrics(sites.get_site(sid), _days()))


@bp.get("/metrics")
def metrics_overview():
    where, args = core.scope("owner_id")
    rows = query(f"SELECT * FROM sites WHERE {where} ORDER BY domain LIMIT 60", args)
    out = []
    for s in rows:
        try:
            m = compute_metrics(s, 30)
        except Exception as e:  # noqa: BLE001
            core.log.warning("metrics %s: %s", s["domain"], e)
            continue
        daily = m["daily"]
        out.append({"id": s["id"], "domain": s["domain"], "hits": m["total"]["hits"], "bytes": m["total"]["bytes"],
                    "today": daily[-1]["bytes"] if daily else 0, "bot_pct": round(100 * m["total"]["bot_hits"] / max(1, m["total"]["hits"])),
                    "e4": sum(x["e4"] for x in daily), "e5": sum(x["e5"] for x in daily),
                    "spark": [x["bytes"] for x in daily[-14:]], "visitors": m["total"]["visitors"]})
    return ok({"sites": out, "demo": DEMO})


# --------------------------------------------------------------------------- MIME types
MIME_EXT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,15}$")
MIME_TYPE_RE = re.compile(r"^(application|audio|font|image|model|text|video|message|multipart)/[a-z0-9][a-z0-9.+_-]{0,100}$")
MIME_BLOCK = {"php", "php3", "php4", "php5", "php7", "php8", "phtml", "phar", "phps", "pht", "inc", "cgi", "pl", "py", "sh", "htaccess"}
MIME_TYPES_FILE = "/etc/nginx/mime.types"


def mime_file(site):
    return os.path.join(core.VHOST_EXT_DIR, site["domain"], "mime.conf")


def read_mime(site):
    out = []
    for m in re.finditer(r"^\s{4}(\S+)\s+([^;]+);", core.read_file(mime_file(site), ""), re.M):
        for ext in m.group(2).split():
            out.append({"ext": ext, "type": m.group(1)})
    return out


@bp.get("/<int:sid>/mime")
def get_mime(sid):
    site = sites.get_site(sid)
    return ok({"types": read_mime(site), "file": mime_file(site)})


@bp.post("/<int:sid>/mime")
def save_mime(sid):
    site = sites.get_site(sid)
    lst = core.json_body(request).get("types") or []
    check(isinstance(lst, list) and len(lst) <= 100, "At most 100 MIME types per site")
    by_type, seen = defaultdict(list), set()
    for r in lst:
        ext = str((r or {}).get("ext") or "").strip().lower().lstrip(".")
        typ = str((r or {}).get("type") or "").strip().lower()
        if not ext and not typ:
            continue
        check(MIME_EXT_RE.match(ext), f"Invalid extension: {ext or '(empty)'}")
        check(ext not in MIME_BLOCK, f".{ext} cannot be given a custom type (script files)")
        check(MIME_TYPE_RE.match(typ), f"Invalid MIME type for .{ext}: {typ or '(empty)'} (e.g. application/json)")
        check(ext not in seen, f".{ext} is listed twice")
        seen.add(ext)
        by_type[typ].append(ext)
    path = mime_file(site)
    old = core.read_file(path, None) if os.path.exists(path) else None
    if by_type:
        body = "".join(f"    {t} {' '.join(e)};\n" for t, e in sorted(by_type.items()))
        # a types{} block replaces the inherited map, so the stock list is included first; later entries win
        core.write_file(path, f"# Custom MIME types (Eclatrecon Panel)\ninclude {MIME_TYPES_FILE};\ntypes {{\n{body}}}\n")
    elif os.path.exists(path):
        os.remove(path)
    try:
        sites.write_conf(site)
    except Exception:
        if old is None:
            if os.path.exists(path):
                os.remove(path)
        else:
            core.write_file(path, old)
        raise
    oplog("site_mime", f"{site['domain']} ({len(seen)} types)")
    return ok({"types": read_mime(site)}, "MIME types saved and Nginx reloaded")


# --------------------------------------------------------------------------- disk usage explorer
_scan_cache = {}
SCAN_MAX_ENTRIES = 400000
SCAN_MAX_SECONDS = 25


def disk_size(st):
    blocks = getattr(st, "st_blocks", None)
    return blocks * 512 if blocks is not None else st.st_size


def scan(path):
    """Sizes of the direct children of path (recursive), plus the largest files below it."""
    t0, n, partial = time.time(), 0, False
    children, largest = [], []
    total_files = total_dirs = 0

    def walk(p):
        nonlocal n, partial, total_files, total_dirs
        size, cnt = 0, 0
        stack = [p]
        while stack:
            cur = stack.pop()
            try:
                it = os.scandir(cur)
            except OSError:
                continue
            with it:
                for e in it:
                    n += 1
                    if n > SCAN_MAX_ENTRIES or time.time() - t0 > SCAN_MAX_SECONDS:
                        partial = True
                        return size, cnt
                    try:
                        if e.is_dir(follow_symlinks=False):
                            total_dirs += 1
                            stack.append(e.path)
                            continue
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    sz = disk_size(st)
                    size += sz
                    cnt += 1
                    total_files += 1
                    item = (st.st_size, e.path, int(st.st_mtime))
                    if len(largest) < 30:
                        heapq.heappush(largest, item)
                    elif item[0] > largest[0][0]:
                        heapq.heapreplace(largest, item)
        return size, cnt

    try:
        entries = list(os.scandir(path))
    except OSError:
        raise PanelError("Cannot read this folder")
    own_files = 0
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False):
                total_dirs += 1
                sz, cnt = walk(e.path)
                children.append({"name": e.name, "dir": True, "size": sz, "files": cnt, "real": e.path})
            else:
                st = e.stat(follow_symlinks=False)
                own_files += disk_size(st)
                total_files += 1
                item = (st.st_size, e.path, int(st.st_mtime))
                if len(largest) < 30:
                    heapq.heappush(largest, item)
                elif item[0] > largest[0][0]:
                    heapq.heapreplace(largest, item)
        except OSError:
            continue
        if partial:
            break
    if own_files:
        children.append({"name": "(files in this folder)", "dir": False, "size": own_files, "files": 0, "real": ""})
    children.sort(key=lambda c: -c["size"])
    return {"children": children, "largest": sorted(largest, reverse=True), "files": total_files, "dirs": total_dirs,
            "partial": partial, "scanned": n, "secs": round(time.time() - t0, 2)}


def disk_start():
    if core.is_admin():
        www = os.path.dirname(core.WWW_ROOT)
        try:
            return fm.virt(www) if inside(www, fm.root(), allow_equal=True) else "/"
        except ValueError:
            return "/"
    return "/"


@bp.get("/disk")
def disk_usage():
    v = request.args.get("path") or disk_start()
    path = fm.real(v)                       # confined to the user's home (customers) / FILE_ROOT (admin)
    check(os.path.isdir(path), "Not a folder")
    check(not (core.is_admin() and not DEMO and os.path.realpath(path) in ("/", "/proc", "/sys", "/dev")),
          "Pick a folder below / (e.g. /www or /home) - scanning the whole system takes too long")
    key = (core.me() or {}).get("id", 0), path
    hit = _scan_cache.get(key)
    if hit and time.time() - hit[0] < 120 and not request.args.get("refresh"):
        res = hit[1]
    else:
        res = scan(path)
        _scan_cache[key] = (time.time(), res)
        if len(_scan_cache) > 200:
            _scan_cache.pop(next(iter(_scan_cache)))
    total = sum(c["size"] for c in res["children"])
    data = {"path": fm.virt(path), "parent": fm.virt(os.path.dirname(path)) if fm.virt(path) != "/" else "",
            "total": total, "files": res["files"], "dirs": res["dirs"], "partial": res["partial"], "secs": res["secs"],
            "children": [{"name": c["name"], "dir": c["dir"], "size": c["size"], "files": c["files"],
                          "path": fm.virt(c["real"]) if c["real"] else "", "pct": round(100 * c["size"] / total, 1) if total else 0}
                         for c in res["children"][:200]],
            "largest": [{"path": fm.virt(p), "size": s, "mtime": t} for s, p, t in res["largest"]]}
    u = core.me()
    if u and u.get("role") == "customer":
        p = core.plan_of(u) or {}
        try:
            from modules.accounts import disk_used
            used = disk_used(u)
        except Exception:  # noqa: BLE001
            used = total
        data["quota"] = {"used": used, "limit": int(p.get("disk_mb") or 0) * 1024 * 1024}
    return ok(data)
