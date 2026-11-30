"""DNS Zone Editor: authoritative zones served by BIND9 (cPanel Zone Editor style).

Zones and records live in our own tables; every change regenerates
/etc/bind/eclat/<domain>.db (serial YYYYMMDDnn), /etc/bind/named.conf.eclat (included once from
named.conf.local), validates with named-checkzone and reloads BIND with rndc.
"""
import os
import re
import time
import socket
import ipaddress

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting, set_setting

bp = Blueprint("dns", __name__, url_prefix="/api/dns")
ADMIN_PATHS = ("/api/dns/settings", "/api/dns/rebuild")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS dns_zones (
    id INTEGER PRIMARY KEY, domain TEXT UNIQUE, owner_id INTEGER DEFAULT 0, serial INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS dns_records (
    id INTEGER PRIMARY KEY, zone_id INTEGER, name TEXT, type TEXT, ttl INTEGER DEFAULT 3600,
    priority INTEGER DEFAULT 0, weight INTEGER DEFAULT 0, port INTEGER DEFAULT 0, value TEXT, created INTEGER);
CREATE INDEX IF NOT EXISTS dns_records_zone ON dns_records(zone_id);
""")

if DEMO:
    BIND_DIR = os.path.join(core.SERVER_DIR, "bind")
else:
    BIND_DIR = "/etc/bind"
ZONE_DIR = os.path.join(BIND_DIR, "eclat")
CONF_FILE = os.path.join(BIND_DIR, "named.conf.eclat")
LOCAL_CONF = os.path.join(BIND_DIR, "named.conf.local")

TYPES = ("A", "AAAA", "CNAME", "MX", "TXT", "SRV", "CAA", "NS")
LABEL = r"(?!-)[a-z0-9_-]{1,63}(?<!-)"
NAME_RE = re.compile(rf"^(@|\*|(\*\.)?{LABEL}(\.{LABEL})*)$")
HOST_RE = re.compile(rf"^{LABEL}(\.{LABEL})*\.?$")
SRV_NAME_RE = re.compile(rf"^_[a-z0-9-]{{1,62}}\._(tcp|udp|tls|sctp)(\.{LABEL})*$")
CAA_RE = re.compile(r'^(0|128)\s+(issue|issuewild|iodef)\s+"?([A-Za-z0-9.:/@;=_+\-]{1,255})"?$')
SOA_TIMERS = (3600, 900, 1209600, 300)   # refresh, retry, expire, negative-cache ttl


# --------------------------------------------------------------------------- helpers
def bind_installed():
    return DEMO or os.path.exists("/usr/sbin/named")


def server_ip():
    ip = get_setting("server_ip", "")
    if ip:
        return ip
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith("127.") and not a.address.startswith("169.254."):
                    return a.address
    except Exception:  # noqa: BLE001
        pass
    try:
        from modules.mail import server_ip as mip
        return mip()
    except Exception:  # noqa: BLE001
        return "127.0.0.1"


def nameservers(domain=None):
    ns1, ns2 = get_setting("dns_ns1", ""), get_setting("dns_ns2", "")
    if ns1 and ns2:
        return ns1, ns2
    if domain:
        return ns1 or f"ns1.{domain}", ns2 or f"ns2.{domain}"
    return ns1, ns2


def get_zone(zid):
    return core.own(query("SELECT * FROM dns_zones WHERE id=?", (zid,), one=True), "DNS zone")


def records_of(zid):
    return query("SELECT * FROM dns_records WHERE zone_id=? ORDER BY CASE type WHEN 'NS' THEN 0 WHEN 'A' THEN 1 "
                 "WHEN 'AAAA' THEN 2 WHEN 'CNAME' THEN 3 WHEN 'MX' THEN 4 WHEN 'TXT' THEN 5 ELSE 6 END, name, id", (zid,))


def can_host(domain):
    """Customers may only create zones for domains of their own websites (site domain or alias)."""
    if core.is_admin():
        return True
    for s in query("SELECT domain, aliases FROM sites WHERE owner_id=?", (core.me()["id"],)):
        names = [s["domain"]] + (s["aliases"] or "").split()
        names += [n[4:] for n in names if n.startswith("www.")]
        if domain in names:
            return True
    return False


def norm_name(name, domain):
    n = str(name or "").strip().lower().rstrip(".")
    if n in ("", "@", domain):
        return "@"
    if n.endswith("." + domain):
        n = n[: -len(domain) - 1]
    check(NAME_RE.match(n) and len(n) <= 200, f"Invalid record name: {name}")
    return n


def norm_host(v, what="target"):
    v = str(v or "").strip().lower()
    if v == "@":
        return v
    check(HOST_RE.match(v) and len(v) <= 253, f"Invalid {what} host name: {v or '(empty)'}")
    return v


def int_in(v, lo, hi, what):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise PanelError(f"{what} must be a number")
    check(lo <= n <= hi, f"{what} must be {lo}-{hi}")
    return n


def clean_record(d, zone, rid=None):
    """Validate one record dict -> normalized row values."""
    domain = zone["domain"]
    typ = str(d.get("type", "")).upper()
    check(typ in TYPES, "Unsupported record type")
    name = norm_name(d.get("name"), domain)
    ttl = int_in(d.get("ttl") or 3600, 60, 604800, "TTL")
    prio = weight = port = 0
    val = str(d.get("value", "")).strip()
    if typ == "A":
        try:
            val = str(ipaddress.IPv4Address(val))
        except ValueError:
            raise PanelError("A record needs an IPv4 address")
    elif typ == "AAAA":
        try:
            val = str(ipaddress.IPv6Address(val))
        except ValueError:
            raise PanelError("AAAA record needs an IPv6 address")
    elif typ in ("CNAME", "NS"):
        val = norm_host(val)
        if typ == "CNAME":
            check(name != "@", "A CNAME cannot be placed on the zone apex (@)")
    elif typ == "MX":
        prio = int_in(d.get("priority") if d.get("priority") not in (None, "") else 10, 0, 65535, "Priority")
        val = norm_host(val, "mail server")
    elif typ == "TXT":
        check(val, "Enter the TXT value")
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            val = val[1:-1]
        check(len(val) <= 2048, "TXT value is too long (max 2048 characters)")
        check(all(32 <= ord(c) < 127 for c in val), "TXT value must be printable ASCII on one line")
    elif typ == "SRV":
        check(SRV_NAME_RE.match(name), "SRV name must look like _service._tcp (e.g. _sip._tcp)")
        prio = int_in(d.get("priority") if d.get("priority") not in (None, "") else 10, 0, 65535, "Priority")
        weight = int_in(d.get("weight") if d.get("weight") not in (None, "") else 5, 0, 65535, "Weight")
        port = int_in(d.get("port"), 1, 65535, "Port")
        val = "." if val == "." else norm_host(val)
    elif typ == "CAA":
        m = CAA_RE.match(val)
        check(m, 'CAA value must look like: 0 issue "letsencrypt.org"')
        val = f'{m.group(1)} {m.group(2)} "{m.group(3)}"'
    # CNAME exclusivity
    others = [r for r in query("SELECT * FROM dns_records WHERE zone_id=? AND name=?", (zone["id"], name)) if r["id"] != rid]
    if typ == "CNAME":
        check(not others, f"'{name}' already has other records; a CNAME must be the only record for a name")
    else:
        check(not any(r["type"] == "CNAME" for r in others), f"'{name}' has a CNAME record; remove it first")
    dup = [r for r in others if r["type"] == typ and r["value"] == val and r["priority"] == prio and r["port"] == port]
    check(not dup, "This record already exists")
    return {"name": name, "type": typ, "ttl": ttl, "priority": prio, "weight": weight, "port": port, "value": val}


def fqdn(v):
    """Host value as written in the zone: names with a dot are absolute, single labels are relative."""
    if v in ("@", "."):
        return v
    return v if v.endswith(".") else (v + "." if "." in v else v)


def txt_chunks(v):
    esc = v.replace("\\", "\\\\").replace('"', '\\"')
    parts, cur = [], ""
    for ch in esc:   # split into <=255 byte strings without breaking an escape
        if len(cur) + len(ch) > 250 and not cur.endswith("\\"):
            parts.append(cur)
            cur = ""
        cur += ch
    parts.append(cur)
    return " ".join(f'"{p}"' for p in parts)


def render_zone(zone, recs):
    d = zone["domain"]
    ns1, _ = nameservers(d)
    lines = [f"; Managed by Eclatrecon Panel - {d} - do not edit by hand",
             f"$ORIGIN {d}.", "$TTL 3600",
             f"@\tIN\tSOA\t{fqdn(ns1)} hostmaster.{d}. ( {zone['serial']} {' '.join(map(str, SOA_TIMERS))} )"]
    for r in recs:
        t, v = r["type"], r["value"]
        if t in ("CNAME", "NS"):
            data = fqdn(v)
        elif t == "MX":
            data = f"{r['priority']} {fqdn(v)}"
        elif t == "SRV":
            data = f"{r['priority']} {r['weight']} {r['port']} {fqdn(v)}"
        elif t == "TXT":
            data = txt_chunks(v)
        else:
            data = v
        lines.append(f"{r['name']}\t{r['ttl']}\tIN\t{t}\t{data}")
    return "\n".join(lines) + "\n"


def next_serial(old):
    base = int(time.strftime("%Y%m%d")) * 100
    return old + 1 if old >= base else base + 1


def write_named_conf():
    zones = query("SELECT domain FROM dns_zones ORDER BY domain")
    body = "// Managed by Eclatrecon Panel - do not edit by hand\n" + "".join(
        f'zone "{z["domain"]}" {{ type master; file "{os.path.join(ZONE_DIR, z["domain"] + ".db").replace(chr(92), "/")}"; '
        f'allow-transfer {{ none; }}; }};\n' for z in zones)
    core.write_file(CONF_FILE, body, 0o644)
    inc = f'include "{CONF_FILE.replace(chr(92), "/")}";'
    local = core.read_file(LOCAL_CONF, "")
    if inc not in local:
        core.write_file(LOCAL_CONF, local + ("" if local.endswith("\n") or not local else "\n") + inc + "\n", 0o644)


def reload_bind():
    if DEMO or not bind_installed():
        return
    code, _ = core.run(["rndc", "reload"], timeout=30)
    if code != 0:
        for unit in ("named", "bind9"):
            if core.run(["systemctl", "reload-or-restart", unit], timeout=60)[0] == 0:
                break


def apply_zone(zone, conf=False):
    """Bump serial, write and validate the zone file, reload BIND. Raises (file untouched) if invalid."""
    serial = next_serial(int(zone.get("serial") or 0))
    zone = dict(zone, serial=serial)
    text = render_zone(zone, records_of(zone["id"]))
    path = os.path.join(ZONE_DIR, zone["domain"] + ".db")
    tmp = path + ".new"
    core.write_file(tmp, text, 0o644)
    if not DEMO and core.which("named-checkzone"):
        code, out = core.run(["named-checkzone", zone["domain"], tmp], timeout=30)
        if code != 0:
            os.remove(tmp)
            raise PanelError("Zone check failed, change reverted:\n" + out)
    os.replace(tmp, path)
    if not DEMO:
        core.run(["chown", "root:bind", path])
    execute("UPDATE dns_zones SET serial=? WHERE id=?", (serial, zone["id"]))
    if conf:
        write_named_conf()
    reload_bind()
    return serial


def template_records(domain):
    ip = server_ip()
    ns1, ns2 = nameservers(domain)
    recs = [("@", "NS", ns1, 0), ("@", "NS", ns2, 0)]
    for ns in (ns1, ns2):   # vanity nameservers inside this zone need their own A records (glue)
        if ns.endswith("." + domain):
            recs.append((ns[: -len(domain) - 1], "A", ip, 0))
    recs += [("@", "A", ip, 0), ("www", "A", ip, 0), ("mail", "A", ip, 0), ("@", "MX", f"mail.{domain}", 10),
             ("@", "TXT", f"v=spf1 mx a ip4:{ip} ~all", 0)]
    md = query("SELECT * FROM mail_domains WHERE domain=?", (domain,), one=True)
    if md:
        try:
            from modules.mail import dkim_record
            dk = dkim_record(domain) if md.get("dkim") else ""
        except Exception:  # noqa: BLE001
            dk = ""
        if dk:
            recs.append(("default._domainkey", "TXT", dk, 0))
        recs.append(("_dmarc", "TXT", f"v=DMARC1; p=quarantine; rua=mailto:postmaster@{domain}", 0))
    return recs


# --------------------------------------------------------------------------- routes
@bp.get("/")
def list_zones():
    where, args = core.scope("z.owner_id")
    rows = query(f"SELECT z.*, COALESCE(u.username,'') AS owner, (SELECT COUNT(*) FROM dns_records r WHERE r.zone_id=z.id) AS records "
                 f"FROM dns_zones z LEFT JOIN users u ON u.id=z.owner_id WHERE {where} ORDER BY z.domain", args)
    ns1, ns2 = nameservers()
    info = {"bind": bind_installed(), "ns1": ns1, "ns2": ns2, "ip": server_ip()}
    if core.is_admin():
        hosted = [s["domain"] for s in query("SELECT domain FROM sites ORDER BY domain")]
    else:
        hosted = [s["domain"] for s in query("SELECT domain FROM sites WHERE owner_id=? ORDER BY domain", (core.me()["id"],))]
    have = {r["domain"] for r in query("SELECT domain FROM dns_zones")}
    info["suggest"] = [h[4:] if h.startswith("www.") else h for h in hosted if (h[4:] if h.startswith("www.") else h) not in have]
    return ok({"zones": rows, "info": info})


@bp.post("/")
def add_zone():
    d = core.json_body(request)
    domain = core.clean_domain(d.get("domain"))
    check(not domain.startswith("*."), "Enter a domain name without a wildcard")
    check(can_host(domain), "You can only add DNS zones for domains of your own websites")
    check(not query("SELECT id FROM dns_zones WHERE domain=?", (domain,), one=True), "A zone for this domain already exists")
    owner = core.owner_for_new(d)
    now = int(time.time())
    zid = execute("INSERT INTO dns_zones(domain,owner_id,serial,created) VALUES(?,?,?,?)",
                  (domain, owner["id"] if owner else 0, 0, now))
    with core.db() as c:
        c.executemany("INSERT INTO dns_records(zone_id,name,type,ttl,priority,weight,port,value,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      [(zid, n, t, 3600, p, 0, 0, v, now) for n, t, v, p in template_records(domain)])
    try:
        apply_zone(get_zone(zid), conf=True)
    except Exception:
        execute("DELETE FROM dns_records WHERE zone_id=?", (zid,))
        execute("DELETE FROM dns_zones WHERE id=?", (zid,))
        raise
    oplog("dns_zone_add", domain)
    return ok({"id": zid}, "DNS zone created with default records")


@bp.post("/<int:zid>/delete")
def delete_zone(zid):
    z = get_zone(zid)
    execute("DELETE FROM dns_records WHERE zone_id=?", (zid,))
    execute("DELETE FROM dns_zones WHERE id=?", (zid,))
    path = os.path.join(ZONE_DIR, z["domain"] + ".db")
    if os.path.exists(path):
        os.remove(path)
    write_named_conf()
    reload_bind()
    oplog("dns_zone_delete", z["domain"])
    return ok(msg="DNS zone deleted")


@bp.get("/<int:zid>")
def zone_detail(zid):
    z = get_zone(zid)
    ns1, _ = nameservers(z["domain"])
    soa = {"primary": ns1, "email": f"hostmaster.{z['domain']}", "serial": z["serial"], "refresh": SOA_TIMERS[0],
           "retry": SOA_TIMERS[1], "expire": SOA_TIMERS[2], "minimum": SOA_TIMERS[3]}
    return ok({"zone": z, "soa": soa, "records": records_of(zid), "ip": server_ip()})


@bp.get("/<int:zid>/file")
def zone_file(zid):
    z = get_zone(zid)
    return ok(core.read_file(os.path.join(ZONE_DIR, z["domain"] + ".db"), "") or render_zone(z, records_of(zid)))


def _restore(row):
    execute("INSERT INTO dns_records(id,zone_id,name,type,ttl,priority,weight,port,value,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (row["id"], row["zone_id"], row["name"], row["type"], row["ttl"], row["priority"], row["weight"], row["port"],
             row["value"], row["created"]))


@bp.post("/<int:zid>/records")
def add_record(zid):
    z = get_zone(zid)
    r = clean_record(core.json_body(request), z)
    check(len(records_of(zid)) < 500, "A zone can have at most 500 records")
    rid = execute("INSERT INTO dns_records(zone_id,name,type,ttl,priority,weight,port,value,created) VALUES(?,?,?,?,?,?,?,?,?)",
                  (zid, r["name"], r["type"], r["ttl"], r["priority"], r["weight"], r["port"], r["value"], int(time.time())))
    try:
        apply_zone(z)
    except Exception:
        execute("DELETE FROM dns_records WHERE id=?", (rid,))
        raise
    oplog("dns_record_add", f"{r['name']} {r['type']} {z['domain']}")
    return ok({"id": rid}, "Record added")


def get_record(zid, rid):
    rec = query("SELECT * FROM dns_records WHERE id=? AND zone_id=?", (rid, zid), one=True)
    check(rec, "Record not found")
    return rec


@bp.post("/<int:zid>/records/<int:rid>/update")
def update_record(zid, rid):
    z = get_zone(zid)
    old = get_record(zid, rid)
    r = clean_record(core.json_body(request), z, rid)
    execute("UPDATE dns_records SET name=?,type=?,ttl=?,priority=?,weight=?,port=?,value=? WHERE id=?",
            (r["name"], r["type"], r["ttl"], r["priority"], r["weight"], r["port"], r["value"], rid))
    try:
        apply_zone(z)
    except Exception:
        execute("DELETE FROM dns_records WHERE id=?", (rid,))
        _restore(old)
        raise
    oplog("dns_record_update", f"{r['name']} {r['type']} {z['domain']}")
    return ok(msg="Record updated")


@bp.post("/<int:zid>/records/<int:rid>/delete")
def delete_record(zid, rid):
    z = get_zone(zid)
    old = get_record(zid, rid)
    if old["type"] == "NS" and old["name"] == "@":
        check(sum(1 for x in records_of(zid) if x["type"] == "NS" and x["name"] == "@") > 1,
              "A zone needs at least one NS record")
    execute("DELETE FROM dns_records WHERE id=?", (rid,))
    try:
        apply_zone(z)
    except Exception:
        _restore(old)
        raise
    oplog("dns_record_delete", f"{old['name']} {old['type']} {z['domain']}")
    return ok(msg="Record deleted")


@bp.post("/<int:zid>/reset")
def reset_zone(zid):
    """Replace all records with the default template."""
    z = get_zone(zid)
    old = records_of(zid)
    now = int(time.time())
    execute("DELETE FROM dns_records WHERE zone_id=?", (zid,))
    with core.db() as c:
        c.executemany("INSERT INTO dns_records(zone_id,name,type,ttl,priority,weight,port,value,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      [(zid, n, t, 3600, p, 0, 0, v, now) for n, t, v, p in template_records(z["domain"])])
    try:
        apply_zone(z)
    except Exception:
        execute("DELETE FROM dns_records WHERE zone_id=?", (zid,))
        for r in old:
            _restore(r)
        raise
    oplog("dns_zone_reset", z["domain"])
    return ok(msg="Zone reset to default records")


def dig(name, rtype):
    code, out = core.run(["dig", "+short", "+time=3", "+tries=1", rtype, name, "@1.1.1.1"], timeout=15)
    if code != 0:
        return None
    return sorted({l.strip().rstrip(".").lower() for l in out.splitlines() if l.strip() and not l.startswith(";")})


@bp.get("/<int:zid>/check")
def check_dns(zid):
    z = get_zone(zid)
    d, ip = z["domain"], server_ip()
    ns1, ns2 = nameservers(d)
    if DEMO:
        ns_found, a_found = [ns1.lower(), ns2.lower()], [ip]
    else:
        ns_found = dig(d, "NS") if core.which("dig") else None
        a_found = dig(d, "A") if core.which("dig") else None
        if a_found is None:
            try:
                a_found = sorted(set(socket.gethostbyname_ex(d)[2]))
            except OSError:
                a_found = []
        ns_found = ns_found or []
    want_ns = {ns1.lower().rstrip("."), ns2.lower().rstrip(".")}
    ns_ok = bool(ns_found) and want_ns.issubset(set(ns_found))
    a_ok = ip in (a_found or [])
    msg = ("Everything points to this server." if ns_ok and a_ok else
           "The domain resolves here but uses other nameservers - records in this zone are not used by the internet." if a_ok else
           "Nameservers are set, but the domain does not resolve to this server yet (DNS can take up to 48 hours)." if ns_ok else
           f"Not pointing here yet. At your registrar set the nameservers to {ns1} and {ns2}, or point an A record to {ip}.")
    return ok({"ns": ns_found, "a": a_found or [], "want_ns": sorted(want_ns), "ip": ip, "ns_ok": ns_ok, "a_ok": a_ok, "msg": msg})


# --------------------------------------------------------------------------- admin settings
@bp.get("/settings")
def get_settings():
    core.admin_only()
    return ok({"ns1": get_setting("dns_ns1", ""), "ns2": get_setting("dns_ns2", ""), "server_ip": get_setting("server_ip", ""),
               "detected_ip": server_ip(), "bind": bind_installed(), "zone_dir": ZONE_DIR, "conf": CONF_FILE})


@bp.post("/settings")
def save_settings():
    core.admin_only()
    d = core.json_body(request)
    for k in ("ns1", "ns2"):
        if k in d:
            v = str(d[k] or "").strip().lower().rstrip(".")
            check(not v or (core.DOMAIN_RE.match(v) and not v.startswith("*")), f"Invalid nameserver {k}: {v}")
            set_setting(f"dns_{k}", v)
    if "server_ip" in d:
        v = str(d["server_ip"] or "").strip()
        if v:
            try:
                v = str(ipaddress.IPv4Address(v))
            except ValueError:
                raise PanelError("Server IP must be an IPv4 address")
        set_setting("server_ip", v)
    oplog("dns_settings", ", ".join(d.keys()))
    return ok(msg="DNS settings saved. New zones use them; existing NS/A records are not changed.")


@bp.post("/rebuild")
def rebuild_all():
    """Regenerate every zone file (admin)."""
    core.admin_only()
    for z in query("SELECT * FROM dns_zones"):
        apply_zone(z)
    write_named_conf()
    reload_bind()
    return ok(msg="All zones rebuilt")


# --------------------------------------------------------------------------- account hooks (called by accounts.py)
def on_customer_delete(uid):
    """Remove every zone of a deleted customer (records, zone files), then rewrite named.conf.eclat and reload."""
    try:
        zones = query("SELECT * FROM dns_zones WHERE owner_id=?", (int(uid),))
        if not zones:
            return
        for z in zones:
            execute("DELETE FROM dns_records WHERE zone_id=?", (z["id"],))
            execute("DELETE FROM dns_zones WHERE id=?", (z["id"],))
            path = os.path.join(ZONE_DIR, z["domain"] + ".db")
            if os.path.exists(path):
                os.remove(path)
        write_named_conf()
        reload_bind()
    except Exception as e:  # noqa: BLE001
        core.log.warning("dns.on_customer_delete(%s) failed: %s", uid, e)


def on_customer_suspend(uid, on):
    """DNS keeps resolving while an account is suspended (its websites show the suspended page)."""
    return None
