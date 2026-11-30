"""Email Pro: the cPanel/hPanel-class mail features that mail.py / mailext.py do not cover.

- Webmail: one-click Roundcube (MariaDB when available) served at https://<domain>/webmail/ through the
  site's own vhost (VHOST_EXT_DIR snippet), "Open webmail" per mailbox.
- Deliverability center: SPF / DKIM / DMARC / MX / A / PTR / MTA-STS / TLS-RPT / BIMI with one-click fixes written
  into the panel DNS zone (modules/dns.py) when the zone is hosted here, DKIM generate/rotate (OpenDKIM, as set up
  by mail.py), DMARC builder, RBL check (dnspython), test message + SMTP log lines for that Message-ID.
- Catch-all per domain, alias domains, plus-addressing, quota usage (doveadm quota get), per-mailbox hourly send
  limit, suspend login / incoming / outgoing per mailbox.
- Mailing lists (Postfix virtual alias expansion, posting policy enforced by the policy daemon).
- Per-mailbox Sieve filters (sieve_before script, runs before the mailext autoresponder/spam script).
- IMAP migration with imapsync (temporary Dovecot master login, passwords only in 0600 temp files).
- Email client setup: Thunderbird autoconfig, Outlook autodiscover (served from the site vhost) and .mobileconfig.
- Mail log search with per-message delivery timeline and decoded bounce reasons.

System integration (installed by the admin "Set up Email Pro" task, idempotent):
  /etc/eclat-mail/pro/virtual            extra virtual_alias_maps (identity, lists, alias domains, catch-alls)
  /etc/eclat-mail/pro/alias_domains      virtual_alias_domains
  /etc/eclat-mail/pro/policy.json        read by eclat-mailpolicy.service (127.0.0.1:10040)
  /etc/eclat-mail/pro/deny_login         Dovecot deny passdb (suspended logins)
  /etc/dovecot/conf.d/98-eclat-pro.conf  deny + master passdb, sieve_before
  eclat-mailpro-sync.path                regenerates "virtual" whenever mail.py rewrites mailboxes/aliases
"""
import os
import re
import json
import time
import uuid
import random
import shutil
import socket
import tempfile
import threading
import ipaddress
import subprocess

from flask import Blueprint, request, Response

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting, set_setting
from modules import mail

bp = Blueprint("mailpro", __name__, url_prefix="/api/mailpro")
ADMIN_PATHS = ("/api/mailpro/setup", "/api/mailpro/settings", "/api/mailpro/webmail/install")

ETC = mail.ETC
PRO = os.path.join(ETC, "pro")
POLICY_ADDR = "127.0.0.1:10040"
MASTER_USER = "eclatmigrate"
if DEMO:
    DOVECOT_CONF = os.path.join(PRO, "dovecot-98-eclat-pro.conf")
    SYSTEMD_DIR = os.path.join(PRO, "systemd")
    STATS_FILE = os.path.join(PRO, "stats.json")
else:
    DOVECOT_CONF = "/etc/dovecot/conf.d/98-eclat-pro.conf"
    SYSTEMD_DIR = "/etc/systemd/system"
    STATS_FILE = "/run/eclat-mailpolicy/stats.json"
RC_DIR = os.path.join(core.SERVER_DIR, "roundcube")
RC_VERSION = "1.6.9"
MAIL_LOG = "/var/log/mail.log"

EMAIL_RE = mail.EMAIL_RE
LOCAL_RE = mail.LOCAL_RE
FOLDER_RE = re.compile(r"^[A-Za-z0-9 _.\-]{1,60}$")
HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
MID_RE = re.compile(r"^<?[A-Za-z0-9.!#$%&'*+/=?^_`{|}~@-]{3,250}>?$")

os.makedirs(PRO, exist_ok=True)
core.ensure_schema("""
CREATE TABLE IF NOT EXISTS mailpro_domain (
    domain TEXT PRIMARY KEY, catchall TEXT DEFAULT '', plus INTEGER DEFAULT 0, webmail INTEGER DEFAULT 0,
    autoconfig INTEGER DEFAULT 0, mta_sts TEXT DEFAULT '', updated INTEGER);
CREATE TABLE IF NOT EXISTS mailpro_alias (id INTEGER PRIMARY KEY, alias TEXT UNIQUE, domain TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS mailpro_box (
    email TEXT PRIMARY KEY, suspend_login INTEGER DEFAULT 0, suspend_in INTEGER DEFAULT 0, suspend_out INTEGER DEFAULT 0,
    rate_hour INTEGER DEFAULT 0, updated INTEGER);
CREATE TABLE IF NOT EXISTS mailpro_list (
    id INTEGER PRIMARY KEY, address TEXT UNIQUE, domain TEXT, name TEXT DEFAULT '', members TEXT DEFAULT '',
    posting TEXT DEFAULT 'members', owners TEXT DEFAULT '', created INTEGER);
CREATE TABLE IF NOT EXISTS mailpro_filter (
    id INTEGER PRIMARY KEY, email TEXT, name TEXT, match TEXT DEFAULT 'all', conds TEXT DEFAULT '[]',
    action TEXT, target TEXT DEFAULT '', stop INTEGER DEFAULT 1, enabled INTEGER DEFAULT 1, position INTEGER DEFAULT 0,
    created INTEGER);
CREATE TABLE IF NOT EXISTS mailpro_migration (
    id INTEGER PRIMARY KEY, email TEXT, host TEXT, port INTEGER, remote_user TEXT, security TEXT, task_id INTEGER,
    owner_id INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS mailpro_test (mid TEXT PRIMARY KEY, owner_id INTEGER, sender TEXT, rcpt TEXT, created INTEGER);
""")

try:  # dnspython is in requirements.txt; everything falls back to dig without it
    import dns.resolver
    import dns.reversename
    import dns.exception
    HAVE_DNSPY = True
except ImportError:  # pragma: no cover
    HAVE_DNSPY = False


# =========================================================================== helper scripts installed on the server
POLICY_PY = r'''#!/usr/bin/env python3
"""Eclatrecon Panel mail policy daemon (Postfix SMTP access policy delegation).
Managed file - regenerated by the panel. Enforces: suspended outgoing/incoming mailboxes, hourly send limits
(recipients per hour per SASL login), per-domain plus-addressing and mailing-list posting permissions."""
import collections, json, os, socketserver, sys, threading, time

CONF = sys.argv[1] if len(sys.argv) > 1 else "/etc/eclat-mail/pro/policy.json"
STATS = os.environ.get("ECLAT_STATS", "/run/eclat-mailpolicy/stats.json")
LISTEN = os.environ.get("ECLAT_LISTEN", "127.0.0.1:10040")
LOCK = threading.Lock()
SENT = collections.defaultdict(collections.deque)
_conf = {"mtime": 0, "data": {}}


def conf():
    try:
        m = os.stat(CONF).st_mtime
        if m != _conf["mtime"]:
            with open(CONF, encoding="utf-8") as f:
                _conf["data"] = json.load(f)
            _conf["mtime"] = m
    except (OSError, ValueError):
        pass
    return _conf["data"]


def used(user, now):
    q = SENT[user]
    while q and q[0][0] < now - 3600:
        q.popleft()
    return sum(n for _, n in q)


def canon(addr, c):
    """user+tag@alias.dom -> (user@dom, had_tag, dom)"""
    local, _, dom = addr.rpartition("@")
    dom = c.get("alias_domains", {}).get(dom, dom)
    base = local.split("+", 1)[0]
    return base + "@" + dom, base != local, dom


def decide(a):
    c = conf()
    state = a.get("protocol_state", "")
    sasl = a.get("sasl_username", "").strip().lower()
    if sasl and sasl in c.get("suspended_out", ()):
        return "REJECT 5.7.1 Sending is suspended for this account"
    if state == "RCPT":
        rcpt = a.get("recipient", "").strip().lower()
        if "@" not in rcpt:
            return "DUNNO"
        base, tagged, dom = canon(rcpt, c)
        if base in c.get("suspended_in", ()):
            return "REJECT 5.2.1 This mailbox is not accepting mail"
        if tagged and dom in c.get("managed", ()) and dom not in c.get("plus", ()):
            return "REJECT 5.1.1 Sub-addressing (+tag) is not enabled for this domain"
        lst = c.get("lists", {}).get(base)
        if lst and lst.get("posting") != "open":
            sender = a.get("sender", "").strip().lower()
            allowed = set(lst.get("owners", []))
            if lst.get("posting") == "members":
                allowed |= set(lst.get("members", []))
            if sender not in allowed:
                return "REJECT 5.7.1 You are not allowed to post to this mailing list"
        return "DUNNO"
    if state == "END-OF-MESSAGE" and sasl:
        limit = int(c.get("limits", {}).get(sasl, c.get("default_limit", 0)) or 0)
        n = max(1, int(a.get("recipient_count") or 1))
        now = time.time()
        with LOCK:
            if limit > 0 and used(sasl, now) + n > limit:
                return "DEFER 4.7.1 Hourly sending limit (%d recipients) reached, try again later" % limit
            SENT[sasl].append((now, n))
    return "DUNNO"


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        attrs = {}
        for raw in self.rfile:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line:
                k, _, v = line.partition("=")
                attrs[k] = v
                continue
            try:
                act = decide(attrs)
            except Exception:  # never block mail because of a bug here
                act = "DUNNO"
            self.wfile.write(("action=%s\n\n" % act).encode())
            self.wfile.flush()
            attrs = {}


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def stats_loop():
    while True:
        time.sleep(20)
        now = time.time()
        with LOCK:
            data = {u: used(u, now) for u in list(SENT)}
            for u in [u for u, n in data.items() if not n]:
                SENT.pop(u, None)
        data = {u: n for u, n in data.items() if n}
        try:
            tmp = STATS + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"time": int(now), "sent": data}, f)
            os.replace(tmp, STATS)
        except OSError:
            pass


if __name__ == "__main__":
    host, port = LISTEN.rsplit(":", 1)
    threading.Thread(target=stats_loop, daemon=True).start()
    Server((host, int(port)), Handler).serve_forever()
'''

SYNC_PY = r'''#!/usr/bin/env python3
"""Eclatrecon Panel: build the Email Pro virtual alias map from /etc/eclat-mail/{mailboxes,aliases} and
pro/state.json. Run by eclat-mailpro-sync.path whenever the panel rewrites the mail maps. Managed file."""
import json, os, subprocess, sys


def _rows(path):
    try:
        with open(path, encoding="utf-8") as f:
            return [l.split() for l in f if l.strip() and not l.lstrip().startswith("#")]
    except OSError:
        return []


def build(etc):
    boxes = sorted({r[0].lower() for r in _rows(os.path.join(etc, "mailboxes")) if r})
    fwd = sorted({r[0].lower() for r in _rows(os.path.join(etc, "aliases")) if r and not r[0].startswith("@")})
    try:
        with open(os.path.join(etc, "pro", "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    lists, catch, aliasd = st.get("lists", {}), st.get("catchall", {}), st.get("alias_domains", {})
    out = ["# Managed by Eclatrecon Panel (Email Pro) - regenerated automatically, do not edit",
           "# identity entries keep real mailboxes reachable when the domain has a catch-all"]
    out += ["%s %s" % (b, b) for b in boxes]
    out.append("# mailing lists")
    out += ["%s %s" % (a, ",".join(m)) for a, m in sorted(lists.items()) if m]
    out.append("# alias domains")
    known = sorted(set(boxes) | set(fwd) | set(lists))
    for alias, dom in sorted(aliasd.items()):
        out += ["%s@%s %s" % (a.rsplit("@", 1)[0], alias, a) for a in known if a.endswith("@" + dom)]
        if catch.get(dom):
            out.append("@%s %s" % (alias, catch[dom]))
    out.append("# catch-all addresses")
    out += ["@%s %s" % (d, t) for d, t in sorted(catch.items()) if t]
    return "\n".join(out) + "\n", "".join("%s OK\n" % a for a in sorted(aliasd))


def _put(path, text):
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


def main():
    etc = next((a for a in sys.argv[1:] if not a.startswith("--")), "/etc/eclat-mail")
    virtual, aliasd = build(etc)
    changed = _put(os.path.join(etc, "pro", "virtual"), virtual)
    changed = _put(os.path.join(etc, "pro", "alias_domains"), aliasd) or changed
    if changed and "--no-reload" not in sys.argv:
        subprocess.call(["postfix", "reload"])


if __name__ == "__main__":
    main()
'''

_sync_ns = {}
exec(compile(SYNC_PY, "mailpro_sync", "exec"), _sync_ns)   # same code the server runs, used in-process too

UNITS = {
    "eclat-mailpolicy.service": f"""[Unit]
Description=Eclatrecon Panel mail policy daemon (send limits, suspensions, lists)
After=network.target
Before=postfix.service

[Service]
ExecStart=/usr/bin/python3 {PRO}/policyd.py {PRO}/policy.json
User=postfix
Group=postfix
RuntimeDirectory=eclat-mailpolicy
Environment=ECLAT_STATS=/run/eclat-mailpolicy/stats.json
Environment=ECLAT_LISTEN={POLICY_ADDR}
Restart=always
RestartSec=2
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
""",
    "eclat-mailpro-sync.service": f"""[Unit]
Description=Eclatrecon Panel - rebuild Email Pro alias maps

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 {PRO}/sync.py {ETC}
""",
    "eclat-mailpro-sync.path": f"""[Unit]
Description=Watch Eclatrecon mail maps for Email Pro

[Path]
PathChanged={ETC}/mailboxes
PathChanged={ETC}/aliases
PathChanged={PRO}/state.json

[Install]
WantedBy=multi-user.target
""",
}


def dovecot_conf():
    vm = core.VMAIL_DIR.replace("\\", "/")
    return f"""# Managed by Eclatrecon Panel (Email Pro) - do not edit
# Suspended logins: users listed here are refused before the normal passdb is asked.
passdb {{
  driver = passwd-file
  args = username_format=%u {PRO}/deny_login
  deny = yes
}}
# Temporary master login used only while an IMAP migration task runs (file is empty otherwise).
auth_master_user_separator = *
passdb {{
  driver = passwd-file
  args = {PRO}/master_users
  master = yes
}}
# Per-mailbox filters from the panel run before the personal script (autoresponder / spam rules).
plugin {{
  sieve_before = {vm}/%d/%n/eclat-filters.sieve
}}
"""


# =========================================================================== small helpers
def integrated():
    return DEMO or get_setting("mailpro_integrated") == "1"


def now():
    return int(time.time())


def my_domain_rows():
    where, args = core.scope()
    return query(f"SELECT * FROM mail_domains WHERE {where} ORDER BY domain", args)


def dom_settings(domain):
    r = query("SELECT * FROM mailpro_domain WHERE domain=?", (domain,), one=True)
    return r or {"domain": domain, "catchall": "", "plus": 0, "webmail": 0, "autoconfig": 0, "mta_sts": "", "updated": 0}


def save_dom(domain, **kw):
    cur = dom_settings(domain)
    cur.update(kw)
    execute("INSERT INTO mailpro_domain(domain,catchall,plus,webmail,autoconfig,mta_sts,updated) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(domain) DO UPDATE SET catchall=excluded.catchall, plus=excluded.plus, webmail=excluded.webmail, "
            "autoconfig=excluded.autoconfig, mta_sts=excluded.mta_sts, updated=excluded.updated",
            (domain, cur["catchall"], int(cur["plus"]), int(cur["webmail"]), int(cur["autoconfig"]), cur["mta_sts"], now()))


def box_flags(email):
    r = query("SELECT * FROM mailpro_box WHERE email=?", (email,), one=True)
    return r or {"email": email, "suspend_login": 0, "suspend_in": 0, "suspend_out": 0, "rate_hour": 0}


def get_box(bid):
    return mail.get_box(bid)   # ownership checked through the mail domain


def box_by_email(email):
    b = query("SELECT * FROM mailboxes WHERE email=?", ((email or "").strip().lower(),), one=True)
    check(b, "Mailbox not found")
    mail.own_domain_name(b["domain"])
    return b


def domain_owner(domain):
    d = query("SELECT owner_id FROM mail_domains WHERE domain=?", (domain,), one=True)
    return core.user_by_id(d["owner_id"]) if d and d["owner_id"] else None


def plan_val(owner, col, default):
    p = core.plan_of(owner) if owner and owner.get("role") == "customer" else None
    v = (p or {}).get(col)
    return default if v in (None, "") else v


def rate_cap(owner):
    """Highest hourly limit a customer may set (plan column mail_send_hour, else the server default)."""
    default = int(get_setting("mailpro_rate_default", "300") or 0)
    if not owner or owner.get("role") != "customer":
        return 0
    return int(plan_val(owner, "mail_send_hour", default) or default or 0)


def effective_rate(email, flags=None):
    flags = flags or box_flags(email)
    owner = domain_owner(email.split("@")[1])
    default = int(get_setting("mailpro_rate_default", "300") or 0)
    rate = int(flags.get("rate_hour") or 0) or default
    cap = rate_cap(owner)
    if cap:
        rate = min(rate, cap) if rate else cap
    return rate


def site_for_domain(domain):
    """Website (vhost) that serves this mail domain: same owner, domain or alias match."""
    owner = domain_owner(domain)
    rows = query("SELECT * FROM sites ORDER BY id")
    for s in rows:
        names = [s["domain"]] + (s["aliases"] or "").split()
        if domain in names or f"www.{domain}" in names:
            if owner is None or s.get("owner_id") == owner["id"]:
                return s
    return None


def client_host(domain):
    h = get_setting("mailpro_client_host", "")
    if h:
        return h
    if DEMO:
        return f"mail.{domain}"
    code, out = core.run(["postconf", "-h", "myhostname"])
    return out.strip() if code == 0 and out.strip() else f"mail.{domain}"


def stats():
    if DEMO:
        rng = random.Random(int(time.time() // 600))
        return {b["email"]: rng.randint(0, 60) for b in query("SELECT email FROM mailboxes")}
    try:
        with open(STATS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d.get("sent", {}) if time.time() - d.get("time", 0) < 600 else {}
    except (OSError, ValueError):
        return {}


def quota_of(email, quota_mb):
    """(used_bytes, limit_bytes) from Dovecot's quota plugin; falls back to the Maildir size."""
    if DEMO:
        rng = random.Random(email)
        return int(quota_mb * 1048576 * rng.uniform(0.04, 0.93)), quota_mb * 1048576
    if core.which("doveadm"):
        code, out = core.run(["doveadm", "quota", "get", "-u", email], timeout=20)
        if code == 0:
            for line in out.splitlines():
                parts = line.split()
                if "STORAGE" in parts:
                    i = parts.index("STORAGE")
                    try:
                        used = int(parts[i + 1]) * 1024
                        lim = parts[i + 2]
                        return used, (int(lim) * 1024 if lim.isdigit() else quota_mb * 1048576)
                    except (IndexError, ValueError):
                        break
    return mail.maildir_size(email), quota_mb * 1048576


def chown(path, spec):
    if not DEMO and os.path.exists(path):
        core.run(["chown", spec, path])


# =========================================================================== apply: state -> files -> services
def build_state():
    doms = [d["domain"] for d in query("SELECT domain FROM mail_domains")]
    aliasd = {a["alias"]: a["domain"] for a in query("SELECT alias, domain FROM mailpro_alias") if a["domain"] in doms}
    catch = {d["domain"]: d["catchall"] for d in query("SELECT domain, catchall FROM mailpro_domain")
             if d["catchall"] and d["domain"] in doms}
    plus = [d["domain"] for d in query("SELECT domain FROM mailpro_domain WHERE plus=1") if d["domain"] in doms]
    lists, lpol = {}, {}
    for l in query("SELECT * FROM mailpro_list"):
        if l["domain"] not in doms:
            continue
        mem = [m for m in l["members"].split() if m]
        lists[l["address"]] = mem
        lpol[l["address"]] = {"posting": l["posting"], "members": mem, "owners": [o for o in l["owners"].split() if o]}
    boxes = query("SELECT email FROM mailboxes")
    flags = {f["email"]: f for f in query("SELECT * FROM mailpro_box")}
    limits = {}
    for b in boxes:
        r = effective_rate(b["email"], flags.get(b["email"]))
        if r:
            limits[b["email"]] = r
    state = {"lists": lists, "catchall": catch, "alias_domains": aliasd}
    policy = {"managed": doms + list(aliasd), "plus": plus + [a for a, d in aliasd.items() if d in plus],
              "alias_domains": aliasd, "lists": lpol, "limits": limits, "default_limit": 0,
              "suspended_in": sorted(e for e, f in flags.items() if f["suspend_in"]),
              "suspended_out": sorted(e for e, f in flags.items() if f["suspend_out"] or f["suspend_login"])}
    deny = sorted(e for e, f in flags.items() if f["suspend_login"])
    return state, policy, deny


def apply():
    """Write state/policy/deny files and the virtual map, reload Postfix when the map changed."""
    state, policy, deny = build_state()
    core.write_file(os.path.join(PRO, "state.json"), json.dumps(state, indent=1, sort_keys=True), 0o640)
    core.write_file(os.path.join(PRO, "policy.json"), json.dumps(policy, indent=1, sort_keys=True), 0o640)
    core.write_file(os.path.join(PRO, "deny_login"), "".join(f"{e}:\n" for e in deny), 0o640)
    if not os.path.exists(os.path.join(PRO, "master_users")):
        core.write_file(os.path.join(PRO, "master_users"), "", 0o640)
    chown(os.path.join(PRO, "policy.json"), "root:postfix")
    chown(os.path.join(PRO, "deny_login"), "root:dovecot")
    chown(os.path.join(PRO, "master_users"), "root:dovecot")
    virtual, aliasd = _sync_ns["build"](ETC)
    changed = _sync_ns["_put"](os.path.join(PRO, "virtual"), virtual)
    changed = _sync_ns["_put"](os.path.join(PRO, "alias_domains"), aliasd) or changed
    if changed and not DEMO and get_setting("mailpro_integrated") == "1":
        core.run(["postfix", "reload"])


# =========================================================================== setup (admin)
PACKAGES = "opendkim opendkim-tools dovecot-sieve dovecot-managesieved imapsync dnsutils python3"


def components():
    def active(unit):
        if DEMO:
            return True
        return core.run(["systemctl", "is-active", unit])[0] == 0
    from modules import mailext
    return {"mail": bool(mail.installed()), "integrated": integrated(), "policy": active("eclat-mailpolicy"),
            "sync": active("eclat-mailpro-sync.path"), "sieve": bool(mailext.sieve_installed()),
            "imapsync": DEMO or core.which("imapsync"), "opendkim": DEMO or core.which("opendkim-genkey"),
            "doveadm": DEMO or core.which("doveadm"), "dnspython": HAVE_DNSPY or DEMO,
            "roundcube": DEMO or os.path.isdir(RC_DIR)}


def configure(w):
    """Callable task step: write helper scripts, units, Dovecot and Postfix settings."""
    core.write_file(os.path.join(PRO, "policyd.py"), POLICY_PY, 0o755)
    core.write_file(os.path.join(PRO, "sync.py"), SYNC_PY, 0o755)
    w("wrote policy daemon and sync helper to " + PRO)
    apply()
    for name, text in UNITS.items():
        core.write_file(os.path.join(SYSTEMD_DIR, name), text, 0o644)
    core.write_file(DOVECOT_CONF, dovecot_conf(), 0o644)
    w("wrote systemd units and " + DOVECOT_CONF)
    if not DEMO:
        code, out = core.run(["doveconf", "-n"])
        if code != 0:
            os.remove(DOVECOT_CONF)
            raise PanelError("Dovecot rejected the configuration, removed it again:\n" + out)
    steps = [
        ["systemctl", "daemon-reload"],
        ["systemctl", "enable", "--now", "eclat-mailpolicy.service"],
        ["systemctl", "enable", "--now", "eclat-mailpro-sync.path"],
        ["postconf", "-e",
         f"virtual_alias_maps = texthash:{ETC}/aliases, texthash:{PRO}/virtual",
         f"virtual_alias_domains = texthash:{PRO}/alias_domains",
         "recipient_delimiter = +",
         f"smtpd_end_of_data_restrictions = check_policy_service inet:{POLICY_ADDR}",
         "smtpd_policy_service_default_action = DUNNO",
         f"eclat_mua_rcpt = check_policy_service inet:{POLICY_ADDR}, permit_sasl_authenticated, reject"],
    ]
    for cmd in steps:
        code, out = core.run(cmd, timeout=120)
        w("$ " + " ".join(cmd[:3]) + (" ..." if len(cmd) > 3 else "") + ("" if code == 0 else "  -> " + out))
        if code != 0 and cmd[0] == "postconf":
            raise PanelError("postconf failed: " + out)
    code, cur = core.run(["postconf", "-h", "smtpd_recipient_restrictions"])
    cur = cur.strip() if code == 0 else ""
    if POLICY_ADDR not in cur:
        new = f"check_policy_service inet:{POLICY_ADDR}" + (", " + cur if cur else
                                                           ", permit_sasl_authenticated, permit_mynetworks, reject_unauth_destination")
        core.must(["postconf", "-e", f"smtpd_recipient_restrictions = {new}"])
        w("policy check added to smtpd_recipient_restrictions")
    for svc in ("submission/inet", "smtps/inet"):
        code, _ = core.run(["postconf", "-P", f"{svc}/smtpd_recipient_restrictions=$eclat_mua_rcpt"])
        w(f"{svc}: policy check {'added' if code == 0 else 'not changed (service missing)'}")
    for cmd in (["postfix", "check"], ["systemctl", "reload", "postfix"], ["systemctl", "restart", "dovecot"]):
        code, out = core.run(cmd, timeout=120)
        w("$ " + " ".join(cmd) + ("" if code == 0 else "  -> " + out))
    # existing mailboxes: write filter scripts
    for f in query("SELECT DISTINCT email FROM mailpro_filter"):
        try:
            write_filters(f["email"])
        except PanelError as e:
            w(f"filters for {f['email']}: {e}")
    set_setting("mailpro_integrated", "1")
    w("Email Pro is active.")


@bp.get("/setup")
def setup_status():
    core.admin_only()
    return ok({"components": components(), "packages": PACKAGES,
               "rate_default": int(get_setting("mailpro_rate_default", "300") or 0),
               "client_host": get_setting("mailpro_client_host", "")})


@bp.post("/setup")
def setup_run():
    core.admin_only()
    check(mail.installed(), "Install the Mail Server from the App Store first")
    from modules.appstore import APT, SIEVE
    steps = [f"{APT} install opendkim opendkim-tools dovecot-sieve dovecot-managesieved dnsutils python3",
             f"{APT} install imapsync || echo 'imapsync is not available from apt on this system - migrations need it'"]
    if not os.path.exists("/etc/dovecot/conf.d/99-zz-eclat-sieve.conf"):
        steps.append(SIEVE)
    steps.append(configure)
    tid = core.start_task("Set up Email Pro", steps)
    oplog("mailpro_setup")
    return ok({"task": tid}, "Setting up Email Pro")


@bp.post("/settings")
def save_settings():
    core.admin_only()
    d = core.json_body(request)
    if "rate_default" in d:
        r = int(d.get("rate_default") or 0)
        check(0 <= r <= 100000, "Default limit must be 0-100000 (0 = unlimited)")
        set_setting("mailpro_rate_default", r)
    if "client_host" in d:
        h = (d.get("client_host") or "").strip().lower()
        check(not h or HOSTNAME_RE.match(h), "Invalid host name")
        set_setting("mailpro_client_host", h)
    apply()
    oplog("mailpro_settings")
    return ok(msg="Settings saved")


# =========================================================================== overview
@bp.get("/")
def overview():
    doms = my_domain_rows()
    names = [d["domain"] for d in doms]
    boxes = [b for b in query("SELECT id,email,domain,quota_mb,enabled FROM mailboxes ORDER BY email") if b["domain"] in names]
    comp = components() if core.is_admin() else {k: v for k, v in components().items()
                                                   if k in ("mail", "integrated", "sieve", "roundcube", "imapsync")}
    return ok({"admin": core.is_admin(), "demo": DEMO, "domains": names, "mailboxes": boxes, "components": comp,
               "aliases": [a for a in query("SELECT * FROM mailpro_alias ORDER BY alias") if a["domain"] in names],
               "lists": query("SELECT COUNT(*) n FROM mailpro_list WHERE domain IN (%s)" % ",".join("?" * len(names)),
                              names, one=True)["n"] if names else 0})


# =========================================================================== mailboxes: quota, limits, suspension
@bp.get("/mailboxes")
def list_boxes():
    names = set(mail.my_domains())
    st = stats()
    flags = {f["email"]: f for f in query("SELECT * FROM mailpro_box")}
    sites = {d: site_for_domain(d) for d in names}
    out = []
    for b in query("SELECT id,email,domain,quota_mb,enabled,created FROM mailboxes ORDER BY email"):
        if b["domain"] not in names:
            continue
        f = flags.get(b["email"]) or box_flags(b["email"])
        used, lim = quota_of(b["email"], b["quota_mb"])
        owner = domain_owner(b["domain"])
        out.append(dict(b, used=used, limit=lim, suspend_login=f["suspend_login"], suspend_in=f["suspend_in"],
                        suspend_out=f["suspend_out"], rate_hour=f["rate_hour"], rate_effective=effective_rate(b["email"], f),
                        rate_cap=rate_cap(owner), sent_hour=int(st.get(b["email"], 0)),
                        webmail=webmail_url(b["domain"], sites.get(b["domain"]))))
    return ok(out)


@bp.post("/mailboxes/<int:bid>")
def update_box(bid):
    b = get_box(bid)
    d = core.json_body(request)
    f = box_flags(b["email"])
    owner = domain_owner(b["domain"])
    if d.get("quota_mb") not in (None, ""):
        q = int(d["quota_mb"])
        check(10 <= q <= 1024 * 1024, "Quota must be 10 MB - 1 TB")
        execute("UPDATE mailboxes SET quota_mb=? WHERE id=?", (q, bid))
    if "rate_hour" in d:
        r = int(d.get("rate_hour") or 0)
        check(0 <= r <= 100000, "Send limit must be 0-100000")
        cap = rate_cap(owner)
        if cap and not core.is_admin():
            check(0 < r <= cap or r == 0, f"Your plan allows at most {cap} recipients per hour per mailbox")
        f["rate_hour"] = r
    for k in ("suspend_login", "suspend_in", "suspend_out"):
        if k in d:
            f[k] = 1 if d[k] else 0
    execute("INSERT INTO mailpro_box(email,suspend_login,suspend_in,suspend_out,rate_hour,updated) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(email) DO UPDATE SET suspend_login=excluded.suspend_login, suspend_in=excluded.suspend_in, "
            "suspend_out=excluded.suspend_out, rate_hour=excluded.rate_hour, updated=excluded.updated",
            (b["email"], f["suspend_login"], f["suspend_in"], f["suspend_out"], f["rate_hour"], now()))
    if d.get("quota_mb") not in (None, ""):
        mail.rebuild()
    apply()
    if f["suspend_login"] and not DEMO and core.which("doveadm"):
        core.run(["doveadm", "kick", b["email"]])
    oplog("mailpro_mailbox", b["email"])
    return ok(msg="Mailbox updated")


# =========================================================================== domains: catch-all, plus, aliases
def mailpy_catchall(domain):
    r = query("SELECT dest FROM mail_forwards WHERE source=?", (f"@{domain}",), one=True)
    return r["dest"] if r else ""


@bp.get("/domains")
def list_domains():
    out = []
    aliases = query("SELECT * FROM mailpro_alias ORDER BY alias")
    for d in my_domain_rows():
        s = dom_settings(d["domain"])
        site = site_for_domain(d["domain"])
        out.append({"id": d["id"], "domain": d["domain"], "dkim": d["dkim"], "catchall": s["catchall"], "plus": s["plus"],
                    "webmail": s["webmail"], "autoconfig": s["autoconfig"], "mta_sts": s["mta_sts"],
                    "site": site["domain"] if site else "", "site_ssl": bool(site and site["ssl"]),
                    "zone": bool(zone_for(d["domain"])), "legacy_catchall": mailpy_catchall(d["domain"]),
                    "aliases": [a for a in aliases if a["domain"] == d["domain"]]})
    return ok(out)


@bp.post("/domains/<domain>")
def update_domain(domain):
    md = mail.own_domain_name(core.clean_domain(domain))
    dom = md["domain"]
    d = core.json_body(request)
    s = dom_settings(dom)
    if "catchall" in d:
        t = (d.get("catchall") or "").strip().lower()
        if t:
            check(EMAIL_RE.match(t), "Catch-all destination must be an email address")
            check(t.split("@")[1] != dom or query("SELECT id FROM mailboxes WHERE email=?", (t,), one=True),
                  "Catch-all must go to an existing mailbox of this domain (or an outside address)")
        s["catchall"] = t
    if "plus" in d:
        s["plus"] = 1 if d["plus"] else 0
    autoconf_changed = False
    if "autoconfig" in d:
        autoconf_changed = bool(d["autoconfig"]) != bool(s["autoconfig"])
        s["autoconfig"] = 1 if d["autoconfig"] else 0
    if "mta_sts" in d:
        m = d.get("mta_sts") or ""
        check(m in ("", "testing", "enforce", "none"), "MTA-STS mode must be testing, enforce or none")
        autoconf_changed = autoconf_changed or m != s["mta_sts"]
        s["mta_sts"] = m
    if autoconf_changed and (s["autoconfig"] or s["mta_sts"] not in ("", "none")):
        check(site_for_domain(dom), "Create a website for this domain first - autoconfig and MTA-STS files are served by it")
    old = dom_settings(dom)
    save_dom(dom, catchall=s["catchall"], plus=s["plus"], autoconfig=s["autoconfig"], mta_sts=s["mta_sts"])
    if autoconf_changed:
        try:
            write_wellknown(dom)
        except Exception:
            save_dom(dom, autoconfig=old["autoconfig"], mta_sts=old["mta_sts"])
            raise
    apply()
    oplog("mailpro_domain", dom)
    return ok(msg="Domain settings saved")


@bp.post("/aliases")
def add_alias():
    d = core.json_body(request)
    alias = core.clean_domain(d.get("alias"))
    md = mail.own_domain_name(core.clean_domain(d.get("domain")))
    check(alias != md["domain"], "Alias domain must differ from the target domain")
    check(not query("SELECT id FROM mail_domains WHERE domain=?", (alias,), one=True),
          "That domain is already a mail domain - delete it there first")
    check(not query("SELECT id FROM mailpro_alias WHERE alias=?", (alias,), one=True), "Alias domain already exists")
    if not core.is_admin():
        check(query("SELECT id FROM sites WHERE owner_id=? AND (domain=? OR (' '||aliases||' ') LIKE ?)",
                    (core.me()["id"], alias, f"% {alias} %"), one=True),
              "Add this domain to one of your websites (as domain or alias) first")
    owner = domain_owner(md["domain"])
    if owner:
        n = query("SELECT COUNT(*) n FROM mailpro_alias a JOIN mail_domains m ON m.domain=a.domain WHERE m.owner_id=?",
                  (owner["id"],), one=True)["n"]
        lim = int(plan_val(owner, "max_mail_aliases", 10) or 0)
        check(n < lim, f"Your plan allows {lim} alias domains")
    execute("INSERT INTO mailpro_alias(alias,domain,created) VALUES(?,?,?)", (alias, md["domain"], now()))
    apply()
    oplog("mailpro_alias_add", f"{alias} -> {md['domain']}")
    return ok(msg=f"Mail for @{alias} now goes to the same mailboxes at @{md['domain']}. Point the MX of {alias} to this server.")


@bp.post("/aliases/<int:aid>/delete")
def delete_alias(aid):
    a = query("SELECT * FROM mailpro_alias WHERE id=?", (aid,), one=True)
    check(a, "Alias domain not found")
    mail.own_domain_name(a["domain"])
    execute("DELETE FROM mailpro_alias WHERE id=?", (aid,))
    apply()
    oplog("mailpro_alias_delete", a["alias"])
    return ok(msg="Alias domain removed")


# =========================================================================== mailing lists
def list_row(lid):
    l = query("SELECT * FROM mailpro_list WHERE id=?", (lid,), one=True)
    check(l, "Mailing list not found")
    mail.own_domain_name(l["domain"])
    return l


def parse_members(text):
    out = []
    for raw in re.split(r"[\s,;]+", (text or "").lower()):
        if not raw:
            continue
        check(EMAIL_RE.match(raw), f"Invalid member address: {raw}")
        if raw not in out:
            out.append(raw)
    return out


@bp.get("/lists")
def get_lists():
    names = set(mail.my_domains())
    rows = [l for l in query("SELECT * FROM mailpro_list ORDER BY address") if l["domain"] in names]
    for l in rows:
        l["count"] = len(l["members"].split())
    return ok(rows)


@bp.post("/lists")
def save_list():
    d = core.json_body(request)
    lid = int(d.get("id") or 0)
    members = parse_members(d.get("members"))
    owners = parse_members(d.get("owners"))
    check(len(members) <= 1000, "A list can have at most 1000 members")
    check(members, "Add at least one member")
    posting = d.get("posting") or "members"
    check(posting in ("open", "members", "owner"), "Unknown posting policy")
    check(posting != "owner" or owners, "Owner-only posting needs at least one owner address")
    name = str(d.get("name") or "")[:80]
    if lid:
        l = list_row(lid)
        check(l["address"] not in members, "A list cannot contain itself")
        execute("UPDATE mailpro_list SET name=?, members=?, posting=?, owners=? WHERE id=?",
                (name, " ".join(members), posting, " ".join(owners), lid))
        addr = l["address"]
    else:
        local = (d.get("local") or "").strip().lower()
        check(LOCAL_RE.match(local), "Invalid list address")
        md = mail.own_domain_name((d.get("domain") or "").strip().lower())
        addr = f"{local}@{md['domain']}"
        check(addr not in members, "A list cannot contain itself")
        check(not query("SELECT id FROM mailboxes WHERE email=?", (addr,), one=True), "A mailbox with this address exists")
        check(not query("SELECT id FROM mail_forwards WHERE source=?", (addr,), one=True), "A forwarder with this address exists")
        check(not query("SELECT id FROM mailpro_list WHERE address=?", (addr,), one=True), "List already exists")
        owner = domain_owner(md["domain"])
        if owner:
            n = query("SELECT COUNT(*) n FROM mailpro_list l JOIN mail_domains m ON m.domain=l.domain WHERE m.owner_id=?",
                      (owner["id"],), one=True)["n"]
            lim = int(plan_val(owner, "max_mail_lists", plan_val(owner, "max_mail", 5)) or 0)
            check(n < lim, f"Your plan allows {lim} mailing lists")
        execute("INSERT INTO mailpro_list(address,domain,name,members,posting,owners,created) VALUES(?,?,?,?,?,?,?)",
                (addr, md["domain"], name, " ".join(members), posting, " ".join(owners), now()))
    apply()
    oplog("mailpro_list", addr)
    return ok(msg="Mailing list saved")


@bp.post("/lists/<int:lid>/delete")
def delete_list(lid):
    l = list_row(lid)
    execute("DELETE FROM mailpro_list WHERE id=?", (lid,))
    apply()
    oplog("mailpro_list_delete", l["address"])
    return ok(msg="Mailing list deleted")


# =========================================================================== sieve filters
FIELDS = {"from": ["from"], "to": ["to", "cc"], "subject": ["subject"], "reply-to": ["reply-to"], "list-id": ["list-id"],
          "sender": ["sender", "return-path"]}
OPS = ("contains", "not_contains", "is", "begins", "ends")
ACTIONS = ("move", "move_read", "forward", "forward_copy", "discard", "read", "flag")


def sq(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def clean_filter(d):
    conds = d.get("conds") or []
    check(isinstance(conds, list) and 1 <= len(conds) <= 5, "Add 1-5 conditions")
    out = []
    for c in conds:
        f, op, v = str(c.get("field")), str(c.get("op")), str(c.get("value") or "").strip()
        check(f in FIELDS, "Unknown field")
        check(op in OPS, "Unknown comparison")
        check(1 <= len(v) <= 200 and all(32 <= ord(ch) < 0x10000 for ch in v), "Condition text: 1-200 characters, one line")
        if op in ("begins", "ends"):
            check("*" not in v and "?" not in v, "Do not use * or ? with begins/ends")
        out.append({"field": f, "op": op, "value": v})
    action = d.get("action")
    check(action in ACTIONS, "Unknown action")
    target = str(d.get("target") or "").strip()
    if action in ("move", "move_read"):
        check(FOLDER_RE.match(target), "Folder: letters, numbers, space, _ . - (use . for subfolders)")
    elif action in ("forward", "forward_copy"):
        target = target.lower()
        check(EMAIL_RE.match(target), "Forward target must be an email address")
    else:
        target = ""
    name = str(d.get("name") or "").strip()[:80] or "Filter"
    return {"name": name, "match": "any" if d.get("match") == "any" else "all", "conds": json.dumps(out),
            "action": action, "target": target, "stop": 1 if d.get("stop", True) else 0,
            "enabled": 1 if d.get("enabled", True) else 0}


def render_filters(email):
    rows = query("SELECT * FROM mailpro_filter WHERE email=? AND enabled=1 ORDER BY position, id", (email,))
    if not rows:
        return ""
    req, body = set(), []
    for r in rows:
        tests = []
        for c in json.loads(r["conds"] or "[]"):
            hdrs = "[" + ", ".join(sq(h) for h in FIELDS[c["field"]]) + "]"
            v = c["value"]
            if c["op"] in ("contains", "not_contains"):
                t = f"header :contains {hdrs} {sq(v)}"
            elif c["op"] == "is":
                t = f"header :is {hdrs} {sq(v)}"
            elif c["op"] == "begins":
                t = f"header :matches {hdrs} {sq(v + '*')}"
            else:
                t = f"header :matches {hdrs} {sq('*' + v)}"
            tests.append(("not " if c["op"] == "not_contains" else "") + t)
        if not tests:
            continue
        test = tests[0] if len(tests) == 1 else f"{'anyof' if r['match'] == 'any' else 'allof'} ({', '.join(tests)})"
        a, acts = r["action"], []
        if a in ("move_read", "read"):
            req.add("imap4flags")
            acts.append('addflag "\\\\Seen";')
        if a == "flag":
            req.add("imap4flags")
            acts.append('addflag "\\\\Flagged";')
        if a in ("move", "move_read"):
            req |= {"fileinto", "mailbox"}
            acts.append(f"fileinto :create {sq(r['target'])};")
        elif a == "forward":
            acts.append(f"redirect {sq(r['target'])};")
        elif a == "forward_copy":
            req.add("copy")
            acts.append(f"redirect :copy {sq(r['target'])};")
        elif a == "discard":
            acts.append("discard;")
        if r["stop"]:
            acts.append("stop;")
        body.append(f"# {r['name'].replace(chr(10), ' ')}\nif {test} {{\n" + "".join(f"  {x}\n" for x in acts) + "}")
    head = "# Managed by Eclatrecon Panel - Email Pro filters. Changes here are overwritten.\n"
    if req:
        head += "require [" + ", ".join(sq(x) for x in sorted(req)) + "];\n"
    return head + "\n" + "\n".join(body) + "\n"


def write_filters(email):
    local, dom = email.split("@")
    home = os.path.join(core.VMAIL_DIR, dom, local)
    path = os.path.join(home, "eclat-filters.sieve")
    script = render_filters(email)
    if not script:
        for p in (path, path[:-6] + ".svbin"):
            if os.path.exists(p):
                os.remove(p)
        return
    old = core.read_file(path, None)
    core.write_file(path, script, 0o600)
    if not DEMO:
        if core.which("sievec"):
            code, out = core.run(["sievec", path])
            if code != 0:
                if old is None:
                    os.remove(path)
                else:
                    core.write_file(path, old, 0o600)
                raise PanelError("Sieve compile failed: " + out)
        core.run(["chown", "-R", "vmail:vmail", home])


@bp.get("/filters")
def get_filters():
    b = box_by_email(request.args.get("email"))
    rows = query("SELECT * FROM mailpro_filter WHERE email=? ORDER BY position, id", (b["email"],))
    for r in rows:
        r["conds"] = json.loads(r["conds"] or "[]")
    return ok({"email": b["email"], "filters": rows, "script": render_filters(b["email"]) or "# no filters"})


@bp.post("/filters")
def save_filter():
    d = core.json_body(request)
    b = box_by_email(d.get("email"))
    f = clean_filter(d)
    fid = int(d.get("id") or 0)
    if fid:
        old = query("SELECT * FROM mailpro_filter WHERE id=? AND email=?", (fid, b["email"]), one=True)
        check(old, "Filter not found")
        execute("UPDATE mailpro_filter SET name=?,match=?,conds=?,action=?,target=?,stop=?,enabled=? WHERE id=?",
                (f["name"], f["match"], f["conds"], f["action"], f["target"], f["stop"], f["enabled"], fid))
    else:
        check(query("SELECT COUNT(*) n FROM mailpro_filter WHERE email=?", (b["email"],), one=True)["n"] < 100,
              "A mailbox can have at most 100 filters")
        pos = (query("SELECT MAX(position) p FROM mailpro_filter WHERE email=?", (b["email"],), one=True)["p"] or 0) + 1
        fid = execute("INSERT INTO mailpro_filter(email,name,match,conds,action,target,stop,enabled,position,created) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?)", (b["email"], f["name"], f["match"], f["conds"], f["action"],
                                                      f["target"], f["stop"], f["enabled"], pos, now()))
    try:
        write_filters(b["email"])
    except PanelError:
        if not d.get("id"):
            execute("DELETE FROM mailpro_filter WHERE id=?", (fid,))
        raise
    oplog("mailpro_filter", b["email"])
    return ok({"id": fid}, "Filter saved")


@bp.post("/filters/<int:fid>/delete")
def delete_filter(fid):
    f = query("SELECT * FROM mailpro_filter WHERE id=?", (fid,), one=True)
    check(f, "Filter not found")
    box_by_email(f["email"])
    execute("DELETE FROM mailpro_filter WHERE id=?", (fid,))
    write_filters(f["email"])
    return ok(msg="Filter deleted")


@bp.post("/filters/<int:fid>/move")
def move_filter(fid):
    f = query("SELECT * FROM mailpro_filter WHERE id=?", (fid,), one=True)
    check(f, "Filter not found")
    box_by_email(f["email"])
    rows = query("SELECT id FROM mailpro_filter WHERE email=? ORDER BY position, id", (f["email"],))
    ids = [r["id"] for r in rows]
    i = ids.index(fid)
    j = i - 1 if core.json_body(request).get("dir") == "up" else i + 1
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
    for n, x in enumerate(ids):
        execute("UPDATE mailpro_filter SET position=? WHERE id=?", (n + 1, x))
    write_filters(f["email"])
    return ok(msg="Order changed")


# =========================================================================== webmail (Roundcube)
def rc_php():
    from modules.sites import php_versions
    vers = php_versions()
    for v in reversed(vers):
        if DEMO or os.path.exists(f"/run/php/php{v}-fpm.sock"):
            return v
    return ""


def webmail_url(domain, site=None):
    if not dom_settings(domain)["webmail"]:
        return ""
    site = site or site_for_domain(domain)
    if not site:
        return ""
    return f"{'https' if site['ssl'] else 'http'}://{site['domain']}/webmail/"


def webmail_snippet(php):
    rc = RC_DIR.replace("\\", "/")
    return f"""# Managed by Eclatrecon Panel (Email Pro) - Roundcube webmail at /webmail/
location = /webmail {{ return 301 /webmail/; }}
location ^~ /webmail/ {{
    alias {rc}/;
    index index.php;
    client_max_body_size 50m;
    location ~ ^/webmail/(config|temp|logs|db|bin|SQL|installer|vendor)/ {{ deny all; }}
    location ~ /\\. {{ deny all; }}
    location ~ \\.php$ {{
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $request_filename;
        fastcgi_param HTTPS $https if_not_empty;
        fastcgi_read_timeout 300;
        fastcgi_pass unix:/run/php/php{php}-fpm.sock;
    }}
}}
"""


def snippet_path(site_domain, name):
    return os.path.join(core.VHOST_EXT_DIR, site_domain, name)


def put_snippet(site, name, text):
    """Write (or remove when text is empty) a vhost snippet and regenerate the site; roll back on nginx failure."""
    from modules import sites as S
    path = snippet_path(site["domain"], name)
    old = core.read_file(path, None) if os.path.exists(path) else None
    if text:
        core.write_file(path, text, 0o644)
    elif os.path.exists(path):
        os.remove(path)
    try:
        S.write_conf(site)
    except Exception:
        if old is None:
            if os.path.exists(path):
                os.remove(path)
        else:
            core.write_file(path, old, 0o644)
        raise


@bp.get("/webmail")
def webmail_status():
    out = []
    for d in my_domain_rows():
        site = site_for_domain(d["domain"])
        out.append({"domain": d["domain"], "site": site["domain"] if site else "", "ssl": bool(site and site["ssl"]),
                    "enabled": bool(dom_settings(d["domain"])["webmail"]), "url": webmail_url(d["domain"], site)})
    cfg = core.read_file(os.path.join(RC_DIR, "config", "config.inc.php"), "")
    return ok({"installed": DEMO or os.path.isdir(RC_DIR), "db": "mysql" if "mysql://" in cfg else ("sqlite" if cfg else ""),
               "port8090": DEMO or os.path.exists(os.path.join(core.NGINX_ENABLED, "roundcube.conf")),
               "php": rc_php(), "domains": out, "admin": core.is_admin()})


def rc_configure(w):
    """Callable step: database + config + schema for the freshly extracted Roundcube."""
    from modules import databases
    cfgp = os.path.join(RC_DIR, "config", "config.inc.php")
    if os.path.exists(cfgp) and "db_dsnw" in core.read_file(cfgp):
        w("Roundcube is already configured - keeping its database and config")
        return
    dsn = f"sqlite:///{RC_DIR}/db/roundcube.db?mode=0640"
    if DEMO or core.which("mysql"):
        pw = core.gen_password(24)
        name = "eclat_roundcube"
        existing = query("SELECT * FROM databases WHERE name=?", (name,), one=True)
        if existing:
            pw = existing["password"]
        else:
            databases.create_database(name, name, pw, note="Roundcube webmail (Email Pro)")
        dsn = f"mysql://{name}:{pw}@localhost/{name}"
        w(f"MariaDB database {name} ready")
    else:
        os.makedirs(os.path.join(RC_DIR, "db"), exist_ok=True)
        w("MariaDB not found - using SQLite")
    key = core.gen_password(24)
    cfg = ("<?php\n// Managed by Eclatrecon Panel (Email Pro)\n$config = [];\n"
           f"$config['db_dsnw'] = '{dsn}';\n"
           "$config['imap_host'] = 'localhost:143';\n$config['smtp_host'] = 'tls://localhost:587';\n"
           "$config['smtp_user'] = '%u';\n$config['smtp_pass'] = '%p';\n"
           "$config['imap_conn_options'] = ['ssl' => ['verify_peer' => false, 'verify_peer_name' => false]];\n"
           "$config['smtp_conn_options'] = ['ssl' => ['verify_peer' => false, 'verify_peer_name' => false]];\n"
           "$config['managesieve_host'] = 'localhost';\n$config['managesieve_port'] = 4190;\n"
           "$config['product_name'] = 'Webmail';\n$config['support_url'] = '';\n"
           f"$config['des_key'] = '{key}';\n$config['login_autocomplete'] = 2;\n"
           "$config['plugins'] = ['archive', 'zipdownload', 'markasjunk', 'managesieve', 'newmail_notifier'];\n"
           "$config['skin'] = 'elastic';\n$config['enable_installer'] = false;\n")
    core.write_file(cfgp, cfg, 0o640)
    if not DEMO:
        php = rc_php() or ""
        code, out = core.run([f"php{php}" if php else "php", os.path.join(RC_DIR, "bin", "initdb.sh"),
                              f"--dir={RC_DIR}/SQL"], timeout=300)
        w(out or ("database schema created" if code == 0 else f"initdb exited {code}"))
        shutil.rmtree(os.path.join(RC_DIR, "installer"), ignore_errors=True)
        core.run(["chown", "-R", "www-data:www-data", RC_DIR])
        core.run(["chmod", "640", cfgp])
    w("Roundcube configured. Enable /webmail per domain on the Webmail tab.")


@bp.post("/webmail/install")
def webmail_install():
    core.admin_only()
    check(mail.installed(), "Install the Mail Server from the App Store first")
    from modules.appstore import APT
    rc = RC_DIR
    steps = []
    if not os.path.isdir(rc):
        steps.append("set -e\nPHPV=$(ls /etc/php 2>/dev/null | sort -V | tail -1)\n"
                     "[ -n \"$PHPV\" ] || { echo 'Install a PHP version first (PHP page)'; exit 1; }\n"
                     f"{APT} install php$PHPV-intl php$PHPV-mbstring php$PHPV-xml php$PHPV-zip php$PHPV-curl "
                     "php$PHPV-gd php$PHPV-mysql php$PHPV-sqlite3\n"
                     f"T=$(mktemp -d) && cd \"$T\"\n"
                     f"curl -fsSL -o rc.tgz https://github.com/roundcube/roundcubemail/releases/download/{RC_VERSION}/"
                     f"roundcubemail-{RC_VERSION}-complete.tar.gz\n"
                     f"tar xzf rc.tgz && mkdir -p {os.path.dirname(rc)} && mv roundcubemail-{RC_VERSION} {rc}\n"
                     f"cd / && rm -rf \"$T\" && mkdir -p {rc}/db && echo 'Roundcube {RC_VERSION} extracted to {rc}'")
    steps.append(rc_configure)
    tid = core.start_task("Install Roundcube webmail", steps)
    oplog("mailpro_webmail_install")
    return ok({"task": tid}, "Installing Roundcube")


@bp.post("/webmail/<domain>")
def webmail_toggle(domain):
    md = mail.own_domain_name(core.clean_domain(domain))
    on = bool(core.json_body(request).get("enabled"))
    site = site_for_domain(md["domain"])
    check(site, "Create a website for this domain first - webmail is served at https://<domain>/webmail/")
    if on:
        check(DEMO or os.path.isdir(RC_DIR), "Roundcube is not installed yet" + (" - click Install webmail" if core.is_admin()
                                                                                  else " - ask your provider"))
        php = rc_php()
        check(php, "No PHP-FPM version is running on this server")
        put_snippet(site, "eclat-webmail.conf", webmail_snippet(php))
    else:
        put_snippet(site, "eclat-webmail.conf", "")
    save_dom(md["domain"], webmail=1 if on else 0)
    oplog("mailpro_webmail", f"{md['domain']} {'on' if on else 'off'}")
    return ok({"url": webmail_url(md["domain"], site)}, f"Webmail {'enabled' if on else 'disabled'} for {site['domain']}")


# =========================================================================== client setup / autoconfig
def client_info(email):
    dom = email.split("@")[1]
    h = client_host(dom)
    return {"email": email, "username": email, "host": h,
            "imap": {"host": h, "port": 993, "security": "SSL/TLS"}, "imap_starttls": {"host": h, "port": 143, "security": "STARTTLS"},
            "pop3": {"host": h, "port": 995, "security": "SSL/TLS"},
            "smtp": {"host": h, "port": 465, "security": "SSL/TLS"}, "submission": {"host": h, "port": 587, "security": "STARTTLS"},
            "sieve": {"host": h, "port": 4190}, "webmail": webmail_url(dom)}


def autoconfig_xml(domain, email=None):
    h = client_host(domain)
    user = email or "%EMAILADDRESS%"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<clientConfig version="1.1">
  <emailProvider id="{domain}">
    <domain>{domain}</domain>
    <displayName>{domain} mail</displayName>
    <displayShortName>{domain}</displayShortName>
    <incomingServer type="imap"><hostname>{h}</hostname><port>993</port><socketType>SSL</socketType><username>{user}</username><authentication>password-cleartext</authentication></incomingServer>
    <incomingServer type="pop3"><hostname>{h}</hostname><port>995</port><socketType>SSL</socketType><username>{user}</username><authentication>password-cleartext</authentication></incomingServer>
    <outgoingServer type="smtp"><hostname>{h}</hostname><port>465</port><socketType>SSL</socketType><username>{user}</username><authentication>password-cleartext</authentication></outgoingServer>
    <outgoingServer type="smtp"><hostname>{h}</hostname><port>587</port><socketType>STARTTLS</socketType><username>{user}</username><authentication>password-cleartext</authentication></outgoingServer>
  </emailProvider>
</clientConfig>
"""


def autodiscover_xml(domain):
    h = client_host(domain)
    proto = ("<Protocol><Type>{t}</Type><Server>" + h + "</Server><Port>{p}</Port><DomainRequired>off</DomainRequired>"
             "<SPA>off</SPA><SSL>on</SSL><AuthRequired>on</AuthRequired></Protocol>")
    return ('<?xml version="1.0" encoding="utf-8"?><Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006">'
            '<Response xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a">'
            "<Account><AccountType>email</AccountType><Action>settings</Action>"
            + proto.format(t="IMAP", p=993) + proto.format(t="SMTP", p=465) + "</Account></Response></Autodiscover>")


def mta_sts_policy(domain, mode):
    mx = sorted({f"mail.{domain}", client_host(domain)})
    return "version: STSv1\nmode: " + mode + "\n" + "".join(f"mx: {m}\n" for m in mx) + "max_age: 604800\n"


def ngx_str(s):
    """nginx single-quoted string (domains/hosts are validated, so only escapes matter)."""
    check("$" not in s and "'" not in s, "Unsafe characters for nginx")
    return "'" + s.replace("\\", "\\\\").replace("\n", "\\n") + "'"


def write_wellknown(domain):
    site = site_for_domain(domain)
    s = dom_settings(domain)
    if not site:
        check(not s["autoconfig"] and s["mta_sts"] in ("", "none"),
              "Create a website for this domain first - the files are served from its web server")
        return
    parts = []
    if s["autoconfig"]:
        ac = ngx_str(autoconfig_xml(domain).strip())
        ad = ngx_str(autodiscover_xml(domain))
        parts += ["location = /.well-known/autoconfig/mail/config-v1.1.xml { default_type application/xml; return 200 " + ac + "; }",
                  "location = /mail/config-v1.1.xml { default_type application/xml; return 200 " + ac + "; }",
                  "location ~* ^/autodiscover/autodiscover\\.xml$ { default_type application/xml; return 200 " + ad + "; }"]
    if s["mta_sts"] in ("testing", "enforce", "none"):
        parts.append("location = /.well-known/mta-sts.txt { default_type text/plain; return 200 "
                     + ngx_str(mta_sts_policy(domain, s["mta_sts"])) + "; }")
    text = ("# Managed by Eclatrecon Panel (Email Pro) - mail client autoconfig / MTA-STS\n" + "\n".join(parts) + "\n") if parts else ""
    put_snippet(site, "eclat-mail-wellknown.conf", text)


@bp.get("/client/<int:bid>")
def client(bid):
    b = get_box(bid)
    s = dom_settings(b["domain"])
    info = client_info(b["email"])
    info["autoconfig"] = bool(s["autoconfig"])
    info["site"] = (site_for_domain(b["domain"]) or {}).get("domain", "")
    return ok(info)


@bp.get("/client/<int:bid>/autoconfig.xml")
def client_autoconfig(bid):
    b = get_box(bid)
    return Response(autoconfig_xml(b["domain"], b["email"]), mimetype="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="config-v1.1-{b["domain"]}.xml"'})


@bp.get("/client/<int:bid>/mobileconfig")
def client_mobileconfig(bid):
    b = get_box(bid)
    i = client_info(b["email"])
    rev = ".".join(reversed(b["domain"].split(".")))
    u1, u2 = str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper()
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadContent</key>
  <array>
    <dict>
      <key>EmailAccountDescription</key><string>{b['email']}</string>
      <key>EmailAccountName</key><string>{b['email']}</string>
      <key>EmailAccountType</key><string>EmailTypeIMAP</string>
      <key>EmailAddress</key><string>{b['email']}</string>
      <key>IncomingMailServerAuthentication</key><string>EmailAuthPassword</string>
      <key>IncomingMailServerHostName</key><string>{i['host']}</string>
      <key>IncomingMailServerPortNumber</key><integer>993</integer>
      <key>IncomingMailServerUseSSL</key><true/>
      <key>IncomingMailServerUsername</key><string>{b['email']}</string>
      <key>OutgoingMailServerAuthentication</key><string>EmailAuthPassword</string>
      <key>OutgoingMailServerHostName</key><string>{i['host']}</string>
      <key>OutgoingMailServerPortNumber</key><integer>465</integer>
      <key>OutgoingMailServerUseSSL</key><true/>
      <key>OutgoingMailServerUsername</key><string>{b['email']}</string>
      <key>OutgoingPasswordSameAsIncomingPassword</key><true/>
      <key>PayloadDescription</key><string>Email account {b['email']}</string>
      <key>PayloadDisplayName</key><string>{b['email']}</string>
      <key>PayloadIdentifier</key><string>{rev}.mail.{u2}</string>
      <key>PayloadType</key><string>com.apple.mail.managed</string>
      <key>PayloadUUID</key><string>{u2}</string>
      <key>PayloadVersion</key><integer>1</integer>
      <key>PreventAppSheet</key><false/>
      <key>PreventMove</key><false/>
      <key>SMIMEEnabled</key><false/>
    </dict>
  </array>
  <key>PayloadDescription</key><string>Adds the email account {b['email']} (you will be asked for its password).</string>
  <key>PayloadDisplayName</key><string>Email: {b['email']}</string>
  <key>PayloadIdentifier</key><string>{rev}.mailprofile.{u1}</string>
  <key>PayloadOrganization</key><string>{b['domain']}</string>
  <key>PayloadRemovalDisallowed</key><false/>
  <key>PayloadType</key><string>Configuration</string>
  <key>PayloadUUID</key><string>{u1}</string>
  <key>PayloadVersion</key><integer>1</integer>
</dict>
</plist>
"""
    return Response(xml, mimetype="application/x-apple-aspen-config",
                    headers={"Content-Disposition": f'attachment; filename="{b["email"].replace("@", "_at_")}.mobileconfig"'})


# =========================================================================== DNS lookups
def lookup(name, rtype):
    """Resolve with dnspython (fallback dig). TXT strings are joined; MX as 'prio host'."""
    if HAVE_DNSPY:
        r = dns.resolver.Resolver()
        r.timeout, r.lifetime = 3, 5
        try:
            ans = r.resolve(name, rtype)
        except dns.exception.DNSException:
            return []
        out = []
        for rr in ans:
            if rtype == "TXT":
                out.append("".join(s.decode("utf-8", "replace") for s in rr.strings))
            elif rtype == "MX":
                out.append(f"{rr.preference} {rr.exchange.to_text().rstrip('.')}")
            else:
                out.append(rr.to_text().rstrip("."))
        return out
    from modules import mailext
    res = mailext.dig(rtype, name) or []
    return [mailext.txt_join(x) if rtype == "TXT" else x.rstrip(".") for x in res]


def ptr_of(ip):
    if HAVE_DNSPY:
        try:
            return lookup(dns.reversename.from_address(ip).to_text(), "PTR")
        except (dns.exception.DNSException, ValueError):
            return []
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
        return lookup(".".join(reversed(ip.split("."))) + ".in-addr.arpa", "PTR")
    return []


def fetch_mta_sts(domain):
    import urllib.request
    try:
        with urllib.request.urlopen(f"https://mta-sts.{domain}/.well-known/mta-sts.txt", timeout=6) as r:
            return r.read(4096).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""


def spf_value(cur, ip):
    mech = "ip6:" + ip if ":" in ip else "ip4:" + ip
    if not cur:
        return f"v=spf1 mx a {mech} ~all"
    parts = cur.split()
    allp = next((p for p in parts if re.match(r"^[~?+-]?all$", p)), "~all")
    body = [p for p in parts[1:] if not re.match(r"^[~?+-]?all$", p)]
    if mech not in body:
        body.append(mech)
    if "mx" not in body:
        body.insert(0, "mx")
    if allp == "+all":
        allp = "~all"
    return " ".join(["v=spf1"] + body + [allp])


def dmarc_value(o, dom):
    p = o.get("p") or "quarantine"
    check(p in ("none", "quarantine", "reject"), "Policy must be none, quarantine or reject")
    parts = ["v=DMARC1", f"p={p}"]
    sp = o.get("sp") or ""
    if sp:
        check(sp in ("none", "quarantine", "reject"), "Subdomain policy must be none, quarantine or reject")
        parts.append(f"sp={sp}")
    pct = int(o.get("pct") or 100)
    check(1 <= pct <= 100, "Percentage must be 1-100")
    if pct != 100:
        parts.append(f"pct={pct}")
    for k in ("rua", "ruf"):
        v = (o.get(k) or "").strip().lower()
        if v:
            addrs = [a.strip() for a in v.replace("mailto:", "").split(",") if a.strip()]
            for a in addrs:
                check(EMAIL_RE.match(a), f"{k}: invalid address {a}")
            parts.append(f"{k}=" + ",".join("mailto:" + a for a in addrs))
    for k in ("adkim", "aspf"):
        v = o.get(k) or "r"
        check(v in ("r", "s"), "Alignment must be r (relaxed) or s (strict)")
        if v == "s":
            parts.append(f"{k}=s")
    if o.get("ruf"):
        fo = o.get("fo") or "1"
        check(fo in ("0", "1", "d", "s"), "Invalid failure-report option")
        parts.append(f"fo={fo}")
    return "; ".join(parts)


def zone_for(domain):
    z = query("SELECT * FROM dns_zones WHERE domain=?", (domain,), one=True) if _table("dns_zones") else None
    if z and (core.is_admin() or z["owner_id"] == (core.me() or {}).get("id")):
        return z
    return None


def _table(name):
    return bool(query("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,), one=True))


def zone_set(zone, name, typ, value, match=lambda v: True, priority=10, ttl=3600):
    """Replace the records name/typ (where match(value)) with one new record, through the DNS module."""
    from modules import dns as D
    rname = D.norm_name(name, zone["domain"])
    recs = D.records_of(zone["id"])
    old = [r for r in recs if r["name"] == rname and ((r["type"] == typ and match(r["value"]))
                                                      or (r["type"] == "CNAME" and typ != "CNAME"))]
    for r in old:
        execute("DELETE FROM dns_records WHERE id=?", (r["id"],))
    rid = None
    try:
        rec = D.clean_record({"name": rname, "type": typ, "value": value, "priority": priority, "ttl": ttl}, zone)
        rid = execute("INSERT INTO dns_records(zone_id,name,type,ttl,priority,weight,port,value,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      (zone["id"], rec["name"], rec["type"], rec["ttl"], rec["priority"], rec["weight"], rec["port"],
                       rec["value"], now()))
        D.apply_zone(zone)
    except Exception:
        if rid:
            execute("DELETE FROM dns_records WHERE id=?", (rid,))
        for r in old:
            D._restore(r)
        raise
    oplog("mailpro_dns_fix", f"{rname} {typ} {zone['domain']}")


# =========================================================================== deliverability center
def expected_records(dom, md, cur=None, dmarc=None, bimi=""):
    ip = mail.server_ip()
    cur = cur or {}
    s = dom_settings(dom)
    recs = {
        "MX": {"name": dom, "type": "MX", "value": f"mail.{dom}", "priority": 10},
        "A": {"name": f"mail.{dom}", "type": "AAAA" if ":" in ip else "A", "value": ip},
        "SPF": {"name": dom, "type": "TXT", "value": spf_value(cur.get("SPF", ""), ip)},
        "DKIM": {"name": f"default._domainkey.{dom}", "type": "TXT", "value": mail.dkim_record(dom) if md["dkim"] else ""},
        "DMARC": {"name": f"_dmarc.{dom}", "type": "TXT",
                  "value": dmarc_value(dmarc, dom) if dmarc else (cur.get("DMARC") or f"v=DMARC1; p=quarantine; rua=mailto:postmaster@{dom}")},
        "PTR": {"name": ip, "type": "PTR", "value": client_host(dom)},
        "MTASTS": {"name": f"_mta-sts.{dom}", "type": "TXT", "value": f"v=STSv1; id={time.strftime('%Y%m%d%H%M%S')}",
                   "extra": {"name": f"mta-sts.{dom}", "type": "A", "value": ip}},
        "TLSRPT": {"name": f"_smtp._tls.{dom}", "type": "TXT", "value": f"v=TLSRPTv1; rua=mailto:postmaster@{dom}"},
        "BIMI": {"name": f"default._bimi.{dom}", "type": "TXT", "value": f"v=BIMI1; l={bimi};" if bimi else "v=BIMI1; l=https://" + dom + "/logo.svg;"},
    }
    if s["mta_sts"] in ("", "none"):
        recs["MTASTS"]["note"] = "Also turn MTA-STS on in Domains (serves the policy file)"
    return recs


def demo_found(dom, ip, md):
    rng = random.Random(dom)
    good = rng.random() > 0.35
    return {"MX": [f"10 mail.{dom}"], "A": [ip], "SPF": [f"v=spf1 mx a ip4:{ip} ~all"],
            "DKIM": [mail.dkim_record(dom)] if good and md["dkim"] else [],
            "DMARC": ["v=DMARC1; p=none; rua=mailto:postmaster@" + dom] if good else [],
            "PTR": [f"mail.{dom}"] if good else ["vps-31-22-7-14.provider.net"], "PTR_A": [ip] if good else ["203.0.113.99"],
            "MTASTS": ["v=STSv1; id=20261101000000"] if rng.random() > 0.6 else [], "MTASTS_POLICY": "version: STSv1\nmode: testing",
            "TLSRPT": [f"v=TLSRPTv1; rua=mailto:postmaster@{dom}"] if rng.random() > 0.5 else [], "BIMI": []}


@bp.get("/deliver/<domain>")
def deliverability(domain):
    md = mail.own_domain_name(core.clean_domain(domain))
    dom, ip = md["domain"], mail.server_ip()
    if DEMO:
        f = demo_found(dom, ip, md)
    else:
        jobs = {"MX": (dom, "MX"), "A": (f"mail.{dom}", "AAAA" if ":" in ip else "A"), "TXT": (dom, "TXT"),
                "DKIM": (f"default._domainkey.{dom}", "TXT"), "DMARC": (f"_dmarc.{dom}", "TXT"),
                "MTASTS": (f"_mta-sts.{dom}", "TXT"), "TLSRPT": (f"_smtp._tls.{dom}", "TXT"), "BIMI": (f"default._bimi.{dom}", "TXT")}
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:
            futs = {k: ex.submit(lookup, *v) for k, v in jobs.items()}
            futs["PTR"] = ex.submit(ptr_of, ip)
            futs["MTASTS_POLICY"] = ex.submit(fetch_mta_sts, dom)
            res = {k: v.result() for k, v in futs.items()}
        f = {"MX": res["MX"], "A": res["A"], "SPF": [t for t in res["TXT"] if t.lower().startswith("v=spf1")],
             "DKIM": res["DKIM"], "DMARC": [t for t in res["DMARC"] if t.upper().startswith("V=DMARC1")],
             "PTR": res["PTR"], "MTASTS": [t for t in res["MTASTS"] if t.startswith("v=STSv1")],
             "MTASTS_POLICY": res["MTASTS_POLICY"], "TLSRPT": [t for t in res["TLSRPT"] if t.startswith("v=TLSRPTv1")],
             "BIMI": [t for t in res["BIMI"] if t.startswith("v=BIMI1")]}
        f["PTR_A"] = lookup(f["PTR"][0], "AAAA" if ":" in ip else "A") if f["PTR"] else []
    exp = expected_records(dom, md, {"SPF": f["SPF"][0] if f["SPF"] else "", "DMARC": f["DMARC"][0] if f["DMARC"] else ""})
    mailhost = f"mail.{dom}"
    mx_hosts = [m.split()[-1].rstrip(".").lower() for m in f["MX"]]
    helo = client_host(dom)
    spf = f["SPF"][0] if f["SPF"] else ""
    dk_exp = exp["DKIM"]["value"].replace(" ", "")
    ptr = [p.rstrip(".").lower() for p in f["PTR"]]
    dm = f["DMARC"][0] if f["DMARC"] else ""
    dm_p = (re.search(r"\bp=(\w+)", dm) or [None, ""])[1]

    def item(key, label, status, found, tip, fix=True):
        e = exp[key]
        return {"key": key, "label": label, "status": status, "found": found or "(none)", "expected": e, "tip": tip,
                "fixable": fix and key not in ("PTR",)}

    checks = [
        item("MX", "MX", "ok" if mailhost in mx_hosts or helo in mx_hosts else "fail", ", ".join(f["MX"]),
             "Where other servers deliver mail for this domain."),
        item("A", "Mail host", "ok" if ip in f["A"] else "fail", ", ".join(f["A"]), f"{mailhost} must resolve to this server ({ip})."),
        item("SPF", "SPF", ("fail" if not spf else "warn" if len(f["SPF"]) > 1 or "+all" in spf else
                            "ok" if (ip in spf or " mx" in spf or " a" in spf or "include:" in spf) else "fail"),
             " | ".join(f["SPF"]), "Exactly one SPF record that authorises this server." +
             (" Multiple SPF records found - receivers treat that as an error." if len(f["SPF"]) > 1 else "")),
        item("DKIM", "DKIM", "fail" if not md["dkim"] else "ok" if dk_exp and any(dk_exp in r.replace(" ", "") for r in f["DKIM"])
             else "fail", (f["DKIM"][0][:80] + "...") if f["DKIM"] and len(f["DKIM"][0]) > 80 else ", ".join(f["DKIM"]),
             "Signs outgoing mail. Gmail and Outlook require it for bulk senders." if md["dkim"] else
             "No DKIM key yet - click Generate key below."),
        item("DMARC", "DMARC", "fail" if not dm else "warn" if dm_p == "none" else "ok", dm,
             "Policy for mail that fails SPF/DKIM. p=none only monitors; quarantine or reject protects your domain."),
        item("PTR", "Reverse DNS", "fail" if not ptr else "ok" if ip in f["PTR_A"] and (helo in ptr or ptr[0].endswith("." + dom) or ptr[0] == dom)
             else "warn" if ip in f["PTR_A"] else "fail", ", ".join(ptr),
             f"Set by your VPS provider (not in DNS zones): {ip} should point to {helo} and that name back to {ip}.", fix=False),
        item("MTASTS", "MTA-STS", "ok" if f["MTASTS"] and "STSv1" in f["MTASTS_POLICY"] else "warn" if f["MTASTS"] else "info",
             " | ".join(f["MTASTS"]) + (" (policy file reachable)" if "STSv1" in f["MTASTS_POLICY"] else " (policy file not reachable)" if f["MTASTS"] else ""),
             "Tells senders to require TLS. Needs mta-sts.<domain> on this server with a valid certificate."),
        item("TLSRPT", "TLS-RPT", "ok" if f["TLSRPT"] else "info", " | ".join(f["TLSRPT"]), "Daily TLS failure reports from big providers."),
        item("BIMI", "BIMI", "ok" if f["BIMI"] else "info", " | ".join(f["BIMI"]),
             "Brand logo in Gmail/Apple Mail. Needs DMARC quarantine/reject and an SVG Tiny-PS logo (VMC for Gmail)."),
    ]
    weights = {"ok": 1, "warn": 0.5, "info": 0, "fail": 0}
    core_keys = ("MX", "A", "SPF", "DKIM", "DMARC", "PTR")
    score = round(100 * sum(weights[c["status"]] for c in checks if c["key"] in core_keys) / len(core_keys)
                  * 0.85 + 15 * sum(1 for c in checks if c["key"] not in core_keys and c["status"] == "ok") / 3)
    return ok({"domain": dom, "ip": ip, "helo": helo, "checks": checks, "score": score, "zone": bool(zone_for(dom)),
               "dkim": bool(md["dkim"]), "dmarc": dm})


@bp.post("/deliver/<domain>/fix")
def deliver_fix(domain):
    md = mail.own_domain_name(core.clean_domain(domain))
    dom = md["domain"]
    d = core.json_body(request)
    key = d.get("key")
    zone = zone_for(dom)
    check(zone, "The DNS zone of this domain is not hosted on this panel - copy the record to your DNS provider")
    cur_spf = next((t for t in lookup(dom, "TXT") if t.lower().startswith("v=spf1")), "") if not DEMO else ""
    bimi = (d.get("bimi") or "").strip()
    if key == "BIMI":
        check(re.match(r"^https://[A-Za-z0-9.-]+/[A-Za-z0-9._/%-]+\.svg$", bimi), "Logo must be an https:// URL of an .svg file")
    exp = expected_records(dom, md, {"SPF": cur_spf}, dmarc=d.get("dmarc") if key == "DMARC" else None, bimi=bimi)
    check(key in exp and key != "PTR", "This record cannot be fixed automatically")
    e = exp[key]
    rel = e["name"][: -len(dom) - 1] if e["name"].endswith("." + dom) else "@"
    if key == "MX":
        zone_set(zone, "@", "MX", e["value"], priority=10)
    elif key == "A":
        zone_set(zone, rel, e["type"], e["value"])
    elif key == "SPF":
        zone_set(zone, "@", "TXT", e["value"], match=lambda v: v.lower().startswith("v=spf1"))
    elif key == "DKIM":
        check(e["value"], "Generate a DKIM key first")
        zone_set(zone, rel, "TXT", e["value"], ttl=600)
    elif key == "DMARC":
        zone_set(zone, rel, "TXT", e["value"], match=lambda v: v.upper().startswith("V=DMARC1"))
    elif key == "MTASTS":
        zone_set(zone, "mta-sts", e["extra"]["type"], e["extra"]["value"])
        zone_set(zone, rel, "TXT", e["value"], match=lambda v: v.startswith("v=STSv1"))
        if dom_settings(dom)["mta_sts"] in ("", "none"):
            save_dom(dom, mta_sts="testing")
        try:
            write_wellknown(dom)
        except PanelError:
            pass
    elif key in ("TLSRPT", "BIMI"):
        zone_set(zone, rel, "TXT", e["value"])
    return ok(msg=f"{key} record written to the {dom} zone. Public DNS updates within the record TTL.")


@bp.post("/dkim/<domain>")
def dkim_action(domain):
    md = mail.own_domain_name(core.clean_domain(domain))
    dom = md["domain"]
    kd = mail.key_dir(dom)
    rotating = bool(md["dkim"]) and os.path.exists(os.path.join(kd, "default.private"))
    backup = ""
    if rotating:   # keep the previous key next to the new one (keys/<domain>.old-<time>)
        backup = kd + time.strftime(".old-%Y%m%d%H%M%S")
        shutil.copytree(kd, backup)
    if not DEMO:
        for fn in ("default.private", "default.txt"):
            p = os.path.join(kd, fn)
            if os.path.exists(p):
                os.remove(p)
        if not mail.make_dkim(dom):
            if backup:
                shutil.rmtree(kd, ignore_errors=True)
                shutil.copytree(backup, kd)
            raise PanelError("opendkim-genkey failed - install opendkim-tools (Email Pro setup does it)")
    else:
        core.write_file(os.path.join(kd, "default.txt"),
                        'default._domainkey IN TXT ( "v=DKIM1; h=sha256; k=rsa; " "p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA'
                        + core.gen_password(40) + 'IDAQAB" )')
    execute("UPDATE mail_domains SET dkim=1 WHERE id=?", (md["id"],))
    mail.rebuild()
    rec = mail.dkim_record(dom)
    zone = zone_for(dom)
    msg = "New DKIM key generated."
    if zone and rec:
        zone_set(zone, "default._domainkey", "TXT", rec, ttl=600)
        msg += " The DNS zone hosted here was updated."
    else:
        msg += " Publish the new TXT record at your DNS provider now - signatures fail until it is visible."
    oplog("mailpro_dkim", f"{dom} {'rotate' if rotating else 'generate'}")
    return ok({"record": rec, "name": f"default._domainkey.{dom}", "rotated": rotating}, msg)


RBLS = [("zen.spamhaus.org", "Spamhaus ZEN"), ("bl.spamcop.net", "SpamCop"), ("b.barracudacentral.org", "Barracuda"),
        ("dnsbl.sorbs.net", "SORBS"), ("bl.mailspike.net", "Mailspike"), ("psbl.surriel.com", "PSBL"),
        ("dnsbl-1.uceprotect.net", "UCEPROTECT L1"), ("dnsbl-2.uceprotect.net", "UCEPROTECT L2"),
        ("ix.dnsbl.manitu.net", "NiX Spam"), ("truncate.gbudb.net", "GBUdb Truncate"), ("dnsbl.dronebl.org", "DroneBL"),
        ("all.s5h.net", "s5h.net"), ("db.wpbl.info", "WPBL"), ("spamrbl.imp.ch", "IMP SpamRBL"),
        ("bl.blocklist.de", "blocklist.de")]
RBL_SITES = {"zen.spamhaus.org": "https://check.spamhaus.org/", "bl.spamcop.net": "https://www.spamcop.net/bl.shtml",
             "b.barracudacentral.org": "https://www.barracudacentral.org/lookups",
             "dnsbl-1.uceprotect.net": "https://www.uceprotect.net/en/rblcheck.php"}
_rbl_cache = {}


@bp.get("/rbl")
def rbl_check():
    ip = request.args.get("ip") or mail.server_ip()
    if core.is_admin():
        try:
            ip = str(ipaddress.ip_address(ip))
        except ValueError:
            raise PanelError("Invalid IP address")
    else:
        ip = mail.server_ip()
    key = (ip, int(time.time() // 300))
    if key in _rbl_cache and not request.args.get("fresh"):
        return ok(_rbl_cache[key])
    if ":" in ip:
        return ok({"ip": ip, "results": [], "note": "IPv6 blacklist lookups are not supported by most lists"})
    rev = ".".join(reversed(ip.split(".")))

    def one(z):
        zone, name = z
        if DEMO:
            rng = random.Random(ip + zone)
            st = "listed" if rng.random() < 0.08 else "clean"
            return {"zone": zone, "name": name, "status": st, "answer": "127.0.0.2" if st == "listed" else "", "url": RBL_SITES.get(zone, "")}
        if not HAVE_DNSPY:
            a = lookup(f"{rev}.{zone}", "A")
        else:
            try:
                r = dns.resolver.Resolver()
                r.timeout, r.lifetime = 3, 4
                a = [x.to_text() for x in r.resolve(f"{rev}.{zone}", "A")]
            except dns.resolver.NXDOMAIN:
                a = []
            except dns.exception.DNSException:
                return {"zone": zone, "name": name, "status": "error", "answer": "lookup failed", "url": RBL_SITES.get(zone, "")}
        if not a:
            st = "clean"
        elif any(x.startswith("127.255.255.") or x == "127.0.0.1" for x in a):
            st = "error"   # Spamhaus & co: query refused (public resolver) - not a listing
        else:
            st = "listed"
        return {"zone": zone, "name": name, "status": st, "answer": ", ".join(a), "url": RBL_SITES.get(zone, "")}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(one, RBLS))
    data = {"ip": ip, "results": results, "listed": sum(1 for r in results if r["status"] == "listed"), "time": now()}
    _rbl_cache.clear()
    _rbl_cache[key] = data
    return ok(data)


# =========================================================================== test message
_test_rate = {}


@bp.post("/test/send")
def test_send():
    from email.message import EmailMessage
    from email.utils import make_msgid, formatdate
    d = core.json_body(request)
    frm = (d.get("from") or "").strip().lower()
    to = (d.get("to") or "").strip().lower()
    check(EMAIL_RE.match(frm), "Choose a sender address")
    check(EMAIL_RE.match(to), "Enter the destination address")
    dom = frm.split("@")[1]
    mail.own_domain_name(dom)
    uid = (core.me() or {}).get("id", 0)
    hits = [t for t in _test_rate.get(uid, []) if t > time.time() - 3600]
    check(core.is_admin() or len(hits) < 20, "Test limit reached (20 per hour)")
    _test_rate[uid] = hits + [time.time()]
    mid = make_msgid(domain=dom)
    m = EmailMessage()
    m["From"], m["To"] = frm, to
    m["Subject"] = f"Deliverability test from {dom}"
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = mid
    m.set_content(f"This is a test message sent from the Eclatrecon Panel for {dom}.\n\n"
                  "If you are using a checker such as mail-tester.com, open its page now to see the score.\n"
                  f"Message-ID: {mid}\nSent: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n")
    code, out = core.run(["/usr/sbin/sendmail", "-i", "-f", frm, "--", to], input=m.as_string(), timeout=60)
    check(code == 0, "sendmail failed: " + out)
    execute("INSERT OR REPLACE INTO mailpro_test(mid,owner_id,sender,rcpt,created) VALUES(?,?,?,?,?)", (mid, uid, frm, to, now()))
    oplog("mailpro_test_send", f"{frm} -> {to}")
    return ok({"mid": mid}, "Test message queued - log lines appear below in a few seconds")


@bp.get("/test/log")
def test_log():
    mid = request.args.get("mid") or ""
    t = query("SELECT * FROM mailpro_test WHERE mid=?", (mid,), one=True)
    check(t and (core.is_admin() or t["owner_id"] == core.me()["id"]), "Test message not found")
    if DEMO:
        age = time.time() - t["created"]
        import hashlib
        qid = hashlib.md5(mid.encode()).hexdigest()[:10].upper()
        ts = time.strftime("%b %d %H:%M:%S", time.localtime(t["created"]))
        lines = [f"{ts} mail postfix/pickup[1201]: {qid}: uid=0 from=<{t['sender']}>",
                 f"{ts} mail postfix/cleanup[1310]: {qid}: message-id={mid}",
                 f"{ts} mail opendkim[880]: {qid}: DKIM-Signature field added (s=default, d={t['sender'].split('@')[1]})",
                 f"{ts} mail postfix/qmgr[1102]: {qid}: from=<{t['sender']}>, size=1312, nrcpt=1 (queue active)"]
        if age > 3:
            lines += [f"{ts} mail postfix/smtp[1402]: {qid}: to=<{t['rcpt']}>, relay=mx.{t['rcpt'].split('@')[1]}[198.51.100.25]:25, "
                      f"delay=1.4, delays=0.05/0.01/0.6/0.7, dsn=2.0.0, status=sent (250 2.0.0 OK queued as 9F3A2B)",
                      f"{ts} mail postfix/qmgr[1102]: {qid}: removed"]
        return ok({"lines": lines, "done": age > 3})
    lines = read_log()
    needle = f"message-id={mid}"
    qids = {m.group(1) for l in lines if needle in l for m in [QID_IN.search(l)] if m}
    out = [l for l in lines if any(f" {q}:" in l for q in qids)]
    return ok({"lines": out[-200:], "done": any("removed" in l or "status=bounced" in l for l in out)})


# =========================================================================== mail log search
QID_IN = re.compile(r"(?:postfix|opendkim)[^:]*:\s([0-9A-F]{6,20}|[0-9A-Za-z]{10,20}):\s")
LINE_RE = re.compile(r"^(?P<ts>[A-Z][a-z]{2}\s+\d{1,2}\s\d\d:\d\d:\d\d|\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?)"
                     r"\s+\S+\s+(?P<svc>[\w/.-]+)(?:\[\d+\])?:\s(?P<rest>.*)$")
DSN_TEXT = {
    "2.0.0": "Delivered", "2.6.0": "Delivered",
    "4.2.2": "Recipient mailbox is full (temporary)", "4.4.1": "Could not connect to the receiving server (timeout)",
    "4.4.2": "Connection dropped by the receiving server", "4.4.3": "DNS lookup failed for the recipient domain (temporary)",
    "4.7.0": "Temporarily rejected by the receiver (greylisting, rate limit or reputation)",
    "4.7.1": "Temporarily refused by policy (greylisting or sending limit)",
    "4.7.28": "Gmail rate-limits this IP because of unusual volume",
    "5.0.0": "Permanent failure", "5.1.0": "Sender or recipient address rejected", "5.1.1": "Recipient address does not exist",
    "5.1.2": "Recipient domain does not exist or has no mail server", "5.1.3": "Malformed recipient address",
    "5.1.8": "Sender domain rejected (bad sender address or no DNS)", "5.2.0": "Recipient mailbox unavailable",
    "5.2.1": "Recipient mailbox is disabled", "5.2.2": "Recipient mailbox is full", "5.3.4": "Message is too large for the receiver",
    "5.4.1": "Recipient server rejected the address (no such user / relay denied)", "5.4.4": "Unable to route - the domain has no mail server",
    "5.4.6": "Mail loop detected", "5.5.0": "Mailbox unavailable", "5.7.0": "Rejected for security / policy reasons",
    "5.7.1": "Rejected by the receiver's policy (spam, blocklist or not allowed)", "5.7.23": "SPF check failed",
    "5.7.25": "Reverse DNS (PTR) missing or wrong for the sending IP", "5.7.26": "Failed authentication: DMARC/SPF/DKIM",
    "5.7.27": "Sender domain has a null MX", "5.7.350": "Outlook: remote server returned a message detected as spam",
    "5.7.606": "Outlook: the IP is blocked (request delisting at sender.office.com)",
}
HINTS = [(r"Connection timed out|Network is unreachable", "Outgoing port 25 is probably blocked by your VPS provider."),
         (r"spamhaus|blocklist|blacklist|listed at|RBL|DNSBL", "The server IP is on a blacklist - see the Deliverability tab."),
         (r"Host or domain name not found|Name service error", "The recipient domain has no MX/A record (typo in the address?)."),
         (r"Relay access denied", "Mail client sent without logging in - enable SMTP authentication."),
         (r"Sub-addressing", "Enable plus-addressing for this domain on the Domains tab."),
         (r"sending limit", "This mailbox reached its hourly send limit (Mailboxes tab)."),
         (r"not accepting mail", "The mailbox is suspended for incoming mail."),
         (r"Unauthenticated email|not authenticated|DKIM|DMARC policy", "Fix SPF/DKIM/DMARC on the Deliverability tab."),
         (r"Over quota|quota exceeded|mailbox is full", "The mailbox is over its quota."),
         (r"User unknown|does not exist|No such user|unknown user", "The recipient address does not exist.")]


def decode_reason(dsn, text):
    out = DSN_TEXT.get(dsn) or (DSN_TEXT.get(dsn[:1] + ".0.0") if dsn else "")
    for rx, hint in HINTS:
        if re.search(rx, text or "", re.I):
            return (out + ". " if out else "") + hint
    return out


def read_log(max_bytes=8 * 1024 * 1024):
    if DEMO:
        return demo_mail_log()
    if os.path.exists(MAIL_LOG):
        with open(MAIL_LOG, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read().decode("utf-8", "replace")
        lines = data.splitlines()
        return lines[1:] if size > max_bytes else lines
    code, out = core.run(["journalctl", "-t", "postfix/smtp", "-t", "postfix/smtpd", "-t", "postfix/qmgr", "-t", "postfix/lmtp",
                          "-t", "postfix/cleanup", "-t", "postfix/pickup", "-t", "postfix/bounce", "-t", "postfix/submission/smtpd",
                          "-t", "postfix/smtps/smtpd", "-t", "dovecot", "-t", "opendkim", "--no-pager", "-o", "short", "-n", "40000"])
    return out.splitlines() if code == 0 else []


def parse_ts(ts):
    try:
        if ts[:4].isdigit():
            from datetime import datetime
            return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
        t = time.strptime(f"{time.localtime().tm_year} {ts}", "%Y %b %d %H:%M:%S")
        v = int(time.mktime(t))
        return v - 365 * 86400 if v > time.time() + 86400 else v
    except (ValueError, OverflowError):
        return 0


def parse_log(lines):
    msgs, order, by_mid, rejects = {}, [], {}, []
    for l in lines:
        m = LINE_RE.match(l)
        if not m:
            continue
        svc, rest, t = m.group("svc"), m.group("rest"), parse_ts(m.group("ts"))
        if svc.startswith("dovecot"):
            mm = re.search(r"lmtp\(([^)]+)\).*?msgid=(<[^>]*>): (.*)$", rest)
            if mm and mm.group(2) in by_mid:
                msg = msgs[by_mid[mm.group(2)]]
                msg["events"].append({"t": t, "svc": "dovecot", "text": f"{mm.group(1)}: {mm.group(3)}"})
            continue
        if rest.startswith("NOQUEUE: reject:"):
            fr = re.search(r"from=<([^>]*)>", rest)
            to = re.search(r"to=<([^>]*)>", rest)
            code = re.search(r":\s(\d{3})\s(\d\.\d{1,3}\.\d{1,3})\s(.*?);\sfrom=", rest)
            reason = code.group(3) if code else rest[16:]
            dsn = code.group(2) if code else ""
            rejects.append({"qid": "", "time": t, "from": fr.group(1) if fr else "", "msgid": "", "client": "",
                            "size": 0, "status": "rejected",
                            "rcpts": [{"addr": to.group(1) if to else "", "status": "rejected", "dsn": dsn, "relay": "",
                                       "reason": reason, "time": t, "explain": decode_reason(dsn, reason)}],
                            "events": [{"t": t, "svc": svc, "text": rest}]})
            continue
        q = re.match(r"^([0-9A-F]{6,20}|[0-9A-Za-z]{10,20}):\s(.*)$", rest)
        if not q:
            continue
        qid, text = q.group(1), q.group(2)
        msg = msgs.get(qid)
        if not msg:
            msg = msgs[qid] = {"qid": qid, "time": t, "from": "", "msgid": "", "client": "", "size": 0,
                               "rcpts": {}, "events": [], "status": "queued"}
            order.append(qid)
        msg["events"].append({"t": t, "svc": svc.replace("postfix/", ""), "text": text})
        mm = re.match(r"client=(\S+)", text)
        if mm:
            msg["client"] = mm.group(1).rstrip(",")
        mm = re.match(r"message-id=(<[^>]*>|\S+)", text)
        if mm:
            msg["msgid"] = mm.group(1)
            by_mid[mm.group(1)] = qid
        mm = re.match(r"from=<([^>]*)>, size=(\d+)", text)
        if mm:
            msg["from"], msg["size"] = mm.group(1), int(mm.group(2))
        mm = re.match(r"uid=\d+ from=<([^>]*)>", text)
        if mm and not msg["from"]:
            msg["from"] = mm.group(1)
        mm = re.match(r"to=<([^>]*)>,(?: orig_to=<[^>]*>,)? relay=([^,]+),.*?(?:dsn=([\d.]+), )?status=(\w+)(?: \((.*)\))?$", text)
        if mm:
            addr, relay, dsn, status, reason = mm.group(1), mm.group(2), mm.group(3) or "", mm.group(4), mm.group(5) or ""
            r = msg["rcpts"].setdefault(addr.lower(), {"addr": addr.lower()})
            r.update({"status": status, "dsn": dsn, "relay": relay, "reason": reason, "time": t,
                      "explain": decode_reason(dsn, reason) if status != "sent" else ""})
        if text.startswith("reject:") or text.startswith("milter-reject:"):
            msg["status"] = "rejected"
            msg["reject"] = text
    out = []
    for qid in order:
        msg = msgs[qid]
        rc = list(msg["rcpts"].values())
        sts = {r["status"] for r in rc}
        if msg["status"] != "rejected":
            msg["status"] = ("bounced" if sts & {"bounced", "expired"} else "deferred" if "deferred" in sts
                             else "sent" if "sent" in sts else "queued")
        msg["rcpts"] = rc
        out.append(msg)
    return out + rejects


def demo_mail_log():
    doms = mail.my_domains() or ["example.com"]
    rng = random.Random(42)
    base = time.time() - 6 * 3600
    lines = []
    cases = [
        ("sent", "info@{d}", "client@gmail.com", "relay=gmail-smtp-in.l.google.com[142.250.27.26]:25, delay=1.1, delays=0.1/0.01/0.4/0.6, dsn=2.0.0, status=sent (250 2.0.0 OK  1733000000 a1si123)"),
        ("deferred", "info@{d}", "someone@yahoo.com", "relay=mta7.am0.yahoodns.net[67.195.204.72]:25, delay=4210, delays=4200/0.1/5/5, dsn=4.7.0, status=deferred (host mta7.am0.yahoodns.net[67.195.204.72] said: 421 4.7.0 [TSS04] Messages from 203.0.113.5 temporarily deferred due to unexpected volume or user complaints)"),
        ("bounced", "sales@{d}", "nobody@outlook.com", "relay=outlook-com.olc.protection.outlook.com[52.101.40.1]:25, delay=2.3, delays=0.1/0/0.9/1.3, dsn=5.1.1, status=bounced (host outlook-com.olc.protection.outlook.com[52.101.40.1] said: 550 5.5.0 Requested action not taken: mailbox unavailable (in reply to RCPT TO command))"),
        ("in", "newsletter@shop.example", "info@{d}", "relay=mail.{d}[private/dovecot-lmtp], delay=0.2, delays=0.1/0/0/0.1, dsn=2.0.0, status=sent (250 2.0.0 <info@{d}> Saved)"),
        ("bounced", "billing@{d}", "admin@typo-domain.example", "relay=none, delay=0.3, delays=0.1/0/0.2/0, dsn=5.4.4, status=bounced (Host or domain name not found. Name service error for name=typo-domain.example type=AAAA: Host not found)"),
        ("deferred", "info@{d}", "ceo@corp.example", "relay=none, delay=30, delays=0.1/0/30/0, dsn=4.4.1, status=deferred (connect to mx.corp.example[198.51.100.80]:25: Connection timed out)"),
        ("sent", "support@{d}", "user@hotmail.com", "relay=hotmail-com.olc.protection.outlook.com[52.101.10.2]:25, delay=1.9, delays=0.1/0/0.8/1, dsn=2.6.0, status=sent (250 2.6.0 <x@{d}> Queued mail for delivery)"),
        ("in", "friend@gmail.com", "sales@{d}", "relay=mail.{d}[private/dovecot-lmtp], delay=0.1, delays=0/0/0/0.1, dsn=2.0.0, status=sent (250 2.0.0 <sales@{d}> Saved)"),
    ]
    for i in range(24):
        kind, frm, to, tail = cases[i % len(cases)]
        d = doms[i % len(doms)]
        frm, to, tail = frm.format(d=d), to.format(d=d), tail.format(d=d)
        qid = "".join(rng.choice("0123456789ABCDEF") for _ in range(10))
        t = time.strftime("%b %d %H:%M:%S", time.localtime(base + i * 840))
        t2 = time.strftime("%b %d %H:%M:%S", time.localtime(base + i * 840 + 2))
        mid = f"<{qid.lower()}.{i}@{frm.split('@')[1]}>"
        src = "postfix/smtpd[2211]" if kind == "in" else "postfix/submission/smtpd[2301]"
        ipc = "209.85.220.41" if kind == "in" else "198.51.100.23"
        lines += [f"{t} mail {src}: {qid}: client=sender.example[{ipc}]" + ("" if kind == "in" else f", sasl_method=PLAIN, sasl_username={frm}"),
                  f"{t} mail postfix/cleanup[2240]: {qid}: message-id={mid}",
                  f"{t} mail postfix/qmgr[1102]: {qid}: from=<{frm}>, size={1800 + i * 337}, nrcpt=1 (queue active)",
                  f"{t2} mail postfix/{'lmtp' if kind == 'in' else 'smtp'}[2290]: {qid}: to=<{to}>, {tail}"]
        if kind == "in":
            lines.append(f"{t2} mail dovecot: lmtp({to})<2291><aBcD>: msgid={mid}: saved mail to INBOX")
        if kind != "deferred":
            lines.append(f"{t2} mail postfix/qmgr[1102]: {qid}: removed")
        if kind == "bounced":
            lines.append(f"{t2} mail postfix/bounce[2295]: {qid}: sender non-delivery notification: 7F{qid[2:]}")
    t = time.strftime("%b %d %H:%M:%S", time.localtime(base + 5000))
    lines.append(f"{t} mail postfix/smtpd[2400]: NOQUEUE: reject: RCPT from unknown[185.220.101.7]: 554 5.7.1 <spam@{doms[0]}>: "
                 f"Relay access denied; from=<bulk@spam.example> to=<x@other.example> proto=ESMTP helo=<spam.example>")
    lines.append(f"{t} mail postfix/smtpd[2401]: NOQUEUE: reject: RCPT from mail.example[203.0.113.8]: 550 5.1.1 <ghost@{doms[0]}>: "
                 f"Recipient address rejected: User unknown in virtual mailbox table; from=<a@example.org> to=<ghost@{doms[0]}> proto=ESMTP helo=<mail.example>")
    return lines


@bp.get("/logs")
def search_logs():
    q = (request.args.get("q") or "").strip().lower()[:200]
    status = request.args.get("status") or ""
    check(status in ("", "sent", "deferred", "bounced", "rejected", "queued"), "Unknown status")
    limit = max(20, min(int(request.args.get("limit") or 200), 1000))
    mine = set(mail.my_domains())
    mine |= {a["alias"] for a in query("SELECT alias, domain FROM mailpro_alias") if a["domain"] in mine}
    admin = core.is_admin()
    if not admin:
        check(mine, "You have no mail domains yet")
    msgs = parse_log(read_log())
    out = []
    dom_of = (lambda a: a.rsplit("@", 1)[-1].lower() if a else "")
    for m in reversed(msgs):
        if not admin:
            from_mine = dom_of(m["from"]) in mine
            rc = m["rcpts"] if from_mine else [r for r in m["rcpts"] if dom_of(r["addr"]) in mine]
            if not from_mine and not rc:
                continue
            if not from_mine:
                m = dict(m, rcpts=rc, client="", events=[e for e in m["events"]
                                                       if "to=<" not in e["text"] or any(r["addr"] in e["text"].lower() for r in rc)])
        if status and m["status"] != status:
            continue
        if q:
            hay = " ".join([m["qid"].lower(), m["from"].lower(), m["msgid"].lower()] + [r["addr"] for r in m["rcpts"]])
            if q not in hay:
                continue
        out.append(m)
        if len(out) >= limit:
            break
    counts = {}
    for m in out:
        counts[m["status"]] = counts.get(m["status"], 0) + 1
    return ok({"messages": out, "counts": counts, "source": "demo" if DEMO else (MAIL_LOG if os.path.exists(MAIL_LOG) else "journald")})


# =========================================================================== IMAP migration (imapsync)
def safe_remote_host(host):
    host = (host or "").strip().lower()
    check(HOSTNAME_RE.match(host) or re.match(r"^\d{1,3}(\.\d{1,3}){3}$", host), "Invalid IMAP server name")
    if core.is_admin():
        return host
    check(host != "localhost" and not host.endswith(".localhost") and "." in host, "The IMAP server must be a public address")
    if DEMO:
        return host
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise PanelError("Cannot resolve the IMAP server name")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        check(not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified),
              "The IMAP server must be a public address")
    return host


_master_lock = threading.Lock()


def master_line(name, line):
    """Add (line) or remove (None) one temporary Dovecot master login; one line per running migration."""
    path = os.path.join(PRO, "master_users")
    with _master_lock:
        keep = [l for l in core.read_file(path, "").splitlines() if l and not l.startswith(name + ":")]
        if line:
            keep.append(line)
        core.write_file(path, "".join(l + "\n" for l in keep), 0o640)
        chown(path, "root:dovecot")


@bp.get("/migrations")
def list_migrations():
    names = set(mail.my_domains())
    rows = [r for r in query("SELECT * FROM mailpro_migration ORDER BY id DESC LIMIT 100") if r["email"].split("@")[1] in names]
    for r in rows:
        t = query("SELECT status, finished FROM tasks WHERE id=?", (r["task_id"],), one=True) or {}
        r["status"], r["finished"] = t.get("status", "unknown"), t.get("finished")
    return ok({"migrations": rows, "imapsync": bool(DEMO or core.which("imapsync"))})


@bp.post("/migrate")
def migrate():
    d = core.json_body(request)
    b = box_by_email(d.get("email"))
    host = safe_remote_host(d.get("host"))
    port = int(d.get("port") or 993)
    check(1 <= port <= 65535, "Invalid port")
    sec = d.get("security") or "ssl"
    check(sec in ("ssl", "tls", "none"), "Security must be ssl, tls or none")
    ruser = str(d.get("user") or "").strip()
    pw = str(d.get("password") or "")
    check(1 <= len(ruser) <= 200 and not any(c in ruser for c in "\r\n\0"), "Enter the remote username")
    check(1 <= len(pw) <= 500 and not any(c in pw for c in "\r\n\0"), "Enter the remote password")
    check(DEMO or core.which("imapsync"), "imapsync is not installed - ask the administrator to run the Email Pro setup")
    for r in query("SELECT task_id FROM mailpro_migration WHERE email=?", (b["email"],)):
        t = query("SELECT status FROM tasks WHERE id=?", (r["task_id"],), one=True)
        check(not t or t["status"] != "running", "A migration for this mailbox is already running")
    email = b["email"]
    secrets_ = [pw]

    def step(w):
        if DEMO:
            for line in ["imapsync 2.229 (demo)", f"Host1: {host}:{port} user {ruser}", f"Host2: 127.0.0.1:143 user {email}",
                         "Folders synced: INBOX, Sent, Drafts, Archive", "Messages transferred: 1284 (412.7 MiB)",
                         "Messages skipped: 0", "Detected 0 errors"]:
                time.sleep(0.3)
                w(line)
            return
        tmp = tempfile.mkdtemp(prefix="eclat-imapsync-")
        os.chmod(tmp, 0o700)
        master_pw = core.gen_password(32)
        master = MASTER_USER + core.gen_password(6).lower()
        secrets_.append(master_pw)
        try:
            p1, p2 = os.path.join(tmp, "p1"), os.path.join(tmp, "p2")
            for p, v in ((p1, pw), (p2, master_pw)):
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as fh:
                    fh.write(v + "\n")
            master_line(master, f"{master}:{{SHA512-CRYPT}}{mail.hash_password(master_pw)}::::::allow_nets=127.0.0.1/32,::1/128")
            argv = ["imapsync", "--host1", host, "--port1", str(port), "--user1", ruser, "--passfile1", p1,
                    "--host2", "127.0.0.1", "--port2", "143", "--user2", email, "--authuser2", master,
                    "--passfile2", p2, "--authmech2", "PLAIN", "--automap", "--nolog", "--noreleasecheck",
                    "--tmpdir", tmp, "--addheader"]
            if sec == "ssl":
                argv.append("--ssl1")
            elif sec == "tls":
                argv.append("--tls1")
            w(f"Migrating {ruser} @ {host}:{port} ({sec}) into {email}")
            proc = subprocess.Popen(argv, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=core.APT_ENV)
            for line in proc.stdout:
                for s in secrets_:
                    line = line.replace(s, "********")
                w(line)
            if proc.wait() not in (0,):
                raise PanelError(f"imapsync exited with code {proc.returncode}")
        finally:
            master_line(master, None)
            shutil.rmtree(tmp, ignore_errors=True)
            core.run(["chown", "-R", "vmail:vmail", os.path.join(core.VMAIL_DIR, *email.split("@")[::-1])])

    tid = core.start_task(f"Import mail into {email}", [step])
    execute("INSERT INTO mailpro_migration(email,host,port,remote_user,security,task_id,owner_id,created) VALUES(?,?,?,?,?,?,?,?)",
            (email, host, port, ruser, sec, tid, (core.me() or {}).get("id", 0), now()))
    oplog("mailpro_migrate", f"{ruser}@{host} -> {email}")
    return ok({"task": tid}, "Migration started")


# =========================================================================== account hooks
def on_customer_delete(uid):
    doms = {d["domain"] for d in query("SELECT domain FROM mail_domains")}
    emails = {b["email"] for b in query("SELECT email FROM mailboxes")}
    for d in query("SELECT domain FROM mailpro_domain"):
        if d["domain"] not in doms:
            execute("DELETE FROM mailpro_domain WHERE domain=?", (d["domain"],))
    execute("DELETE FROM mailpro_alias WHERE domain NOT IN (SELECT domain FROM mail_domains)")
    execute("DELETE FROM mailpro_list WHERE domain NOT IN (SELECT domain FROM mail_domains)")
    for r in query("SELECT email FROM mailpro_box"):
        if r["email"] not in emails:
            execute("DELETE FROM mailpro_box WHERE email=?", (r["email"],))
    for r in query("SELECT DISTINCT email FROM mailpro_filter"):
        if r["email"] not in emails:
            execute("DELETE FROM mailpro_filter WHERE email=?", (r["email"],))
    apply()
