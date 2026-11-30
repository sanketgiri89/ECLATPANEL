"""Log Center: one viewer for every log on the server.

Sources (a source id is "<kind>[:<arg>]"; clients never send file paths - paths are resolved server-side
from ids that are checked for ownership, then confined to an allowed folder):
    panel                 panel activity (op log table)             admin: all, customer: own
    logins                panel sign-in history (panelsec)          admin: all, customer: own
    nginx-access:<site>   nginx access log of a site                owner
    nginx-error:<site>    nginx error log of a site                 owner
    php-error:<uid>       ~/logs/php-error.log of a customer        owner
    php-fpm:<ver>         /var/log/php<ver>-fpm.log                 admin
    mail                  /var/log/mail.log                         admin; customer: lines of own domains only
    auth | fail2ban | syslog | panel-auth                           admin
    cron:<job>            cron job output                           owner
    app:<id>              Applications (eclat-app-*) output         owner
    task:<id>             panel background task log                 owner
    journal:<unit>        journalctl -u <unit> -o json              admin
    docker:<name>         docker logs                               admin

Reading never loads a whole file: pages are read backwards from an offset in 64 KB chunks with a byte and
time budget; live tail reads forward from an offset. Regex search is guarded (length, nested-quantifier and
back-reference rejection, per-line truncation, `regex` module timeout when installed, request deadline).
Alert rules are evaluated by a background thread and notify through the panel bell (op log rows of the
rule owner) and optionally email / webhook (modules.monitor helpers).
"""
import os
import re
import csv
import io
import json
import time
import random
import calendar
import threading

from flask import Blueprint, request, Response

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting, set_setting

try:
    import regex as _rx      # optional: supports a matching timeout
except ImportError:          # pragma: no cover
    _rx = None

bp = Blueprint("logcenter", __name__, url_prefix="/api/logcenter")
ADMIN_PATHS = ("/api/logcenter/admin",)

DEMO_DIR = os.path.join(core.SERVER_DIR, "logdemo")
SYS_LOGS = {"mail": "/var/log/mail.log", "auth": "/var/log/auth.log", "fail2ban": "/var/log/fail2ban.log",
            "syslog": "/var/log/syslog"}
LR_CONF = os.path.join(core.SERVER_DIR, "logrotate.d", "eclat-panel") if DEMO else "/etc/logrotate.d/eclat-panel"
LR_DIR = os.path.dirname(LR_CONF)
LR_STATUS = os.path.join(DEMO_DIR, "logrotate.status") if DEMO else "/var/lib/logrotate/status"

SRC_RE = re.compile(r"^[a-z][a-z0-9-]{1,19}(?::[A-Za-z0-9@._-][A-Za-z0-9@._:-]{0,119})?$")
UNIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@._:-]{0,99}$")
DOCKER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
CURSOR_RE = re.compile(r"^[A-Za-z0-9=;_.:-]{1,400}$")

CHUNK = 64 * 1024
PAGE_BUDGET = 32 * 1024 * 1024        # bytes scanned per page request
STATS_BUDGET = 64 * 1024 * 1024
DOWNLOAD_BUDGET = 256 * 1024 * 1024
TAIL_MAX = 1024 * 1024
LINE_MAX = 8192                       # characters kept per line
MATCH_MAX = 4096                      # characters searched per line

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS lc_saved (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, name TEXT, source TEXT, params TEXT DEFAULT '{}', created INTEGER);
CREATE TABLE IF NOT EXISTS lc_alerts (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, name TEXT, source TEXT, match TEXT DEFAULT '', regex INTEGER DEFAULT 0,
    level TEXT DEFAULT '', status TEXT DEFAULT '', threshold INTEGER DEFAULT 0, window INTEGER DEFAULT 5,
    cooldown INTEGER DEFAULT 30, email INTEGER DEFAULT 0, webhook INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1,
    state TEXT DEFAULT '{}', last_fired INTEGER DEFAULT 0, fired_count INTEGER DEFAULT 0, last_error TEXT DEFAULT '',
    created INTEGER);
CREATE TABLE IF NOT EXISTS lc_alert_hits (id INTEGER PRIMARY KEY, alert_id INTEGER, time INTEGER, count INTEGER, sample TEXT);
CREATE INDEX IF NOT EXISTS lc_alert_hits_a ON lc_alert_hits(alert_id, id);
CREATE INDEX IF NOT EXISTS logs_time ON logs(time);
""")

RET_DEFAULTS = {"oplog_days": 180, "logins_days": 365, "hits_days": 90, "keep": 14, "freq": "daily", "maxsize": 100}


# =========================================================================== parsing
MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}
NGX_RE = re.compile(r'^(\S+) \S+ (\S+) \[(\d{2})/(\w{3})/(\d{4}):(\d{2}):(\d{2}):(\d{2}) ([+-]\d{4})\] '
                    r'"((?:[^"\\]|\\.)*)" (\d{3}) (\d+|-)(?: "((?:[^"\\]|\\.)*)" "((?:[^"\\]|\\.)*)")?')
NGX_ERR_RE = re.compile(r"^(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2}) \[(\w+)\]")
ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:[.,]\d+)?(Z|[+-]\d{2}:?\d{2})?")
SYSLOG_RE = re.compile(r"^(\w{3}) +(\d{1,2}) (\d{2}):(\d{2}):(\d{2}) ")
PHP_TS_RE = re.compile(r"^\[(\d{2})-(\w{3})-(\d{4}) (\d{2}):(\d{2}):(\d{2})(?: ([A-Za-z_/+-]+))?\]")
ERR_W = re.compile(r"\b(error|err|fatal|crit|critical|emerg|emergency|alert|panic|exception|traceback|failed|failure|"
                   r"denied|refused|segfault|reject|rejected)\b", re.I)
WARN_W = re.compile(r"\b(warn|warning|deprecated|notice|timeout|timed out|retry|retrying|ban|deferred)\b", re.I)


def _local(y, mo, d, h, mi, s):
    try:
        return int(time.mktime((y, mo, d, h, mi, s, 0, 0, -1)))
    except (OverflowError, ValueError):
        return None


def _utc(y, mo, d, h, mi, s, off_min=0):
    try:
        return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)) - off_min * 60
    except (OverflowError, ValueError):
        return None


def parse_ts(line):
    m = ISO_RE.match(line)
    if m:
        y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
        tz = m.group(7)
        if tz is None:
            return _local(y, mo, d, h, mi, s)
        if tz == "Z":
            return _utc(y, mo, d, h, mi, s)
        tz = tz.replace(":", "")
        off = (int(tz[1:3]) * 60 + int(tz[3:5])) * (1 if tz[0] == "+" else -1)
        return _utc(y, mo, d, h, mi, s, off)
    m = NGX_ERR_RE.match(line)
    if m:
        return _local(*(int(x) for x in m.groups()[:6]))
    m = SYSLOG_RE.match(line)
    if m and m.group(1) in MONTHS:
        now = time.time()
        y = time.localtime(now).tm_year
        t = _local(y, MONTHS[m.group(1)], int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)))
        if t and t > now + 86400:
            t = _local(y - 1, MONTHS[m.group(1)], int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)))
        return t
    m = PHP_TS_RE.match(line)
    if m and m.group(2) in MONTHS:
        args = (int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)), int(m.group(4)), int(m.group(5)), int(m.group(6)))
        return _utc(*args) if (m.group(7) or "").upper() == "UTC" else _local(*args)
    return None


def guess_level(text):
    if ERR_W.search(text[:600]):
        return "error"
    if WARN_W.search(text[:600]):
        return "warn"
    return "info"


def parse_nginx(line):
    m = NGX_RE.match(line)
    if not m:
        return {"t": parse_ts(line), "lv": guess_level(line), "m": line}
    ip, user, d, mon, y, h, mi, s, tz, req, status, size, ref, ua = m.groups()
    off = (int(tz[1:3]) * 60 + int(tz[3:5])) * (1 if tz[0] == "+" else -1)
    t = _utc(int(y), MONTHS.get(mon, 1), int(d), int(h), int(mi), int(s), off)
    parts = req.split(" ")
    method, path, proto = (parts + ["", "", ""])[:3] if len(parts) >= 2 else ("", req, "")
    st = int(status)
    lv = "error" if st >= 500 else "warn" if st >= 400 else "info"
    return {"t": t, "lv": lv, "m": line,
            "c": {"ip": ip, "user": user, "method": method[:16], "path": path[:2000], "proto": proto[:16], "status": st,
                  "bytes": 0 if size == "-" else int(size), "ref": (ref or "")[:500], "ua": (ua or "")[:500]}}


def parse_line(line, fmt):
    if len(line) > LINE_MAX:
        line = line[:LINE_MAX] + " [...]"
    if fmt == "nginx":
        return parse_nginx(line)
    if fmt == "nginx_error":
        m = NGX_ERR_RE.match(line)
        if m:
            lvl = m.group(7).lower()
            lv = "error" if lvl in ("error", "crit", "alert", "emerg") else "warn" if lvl == "warn" else "info"
            return {"t": _local(*(int(x) for x in m.groups()[:6])), "lv": lv, "m": line}
    if fmt == "task":
        lv = "error" if line.startswith("ERROR") or "finished: failed" in line else "info"
        return {"t": None, "lv": lv, "m": line}
    return {"t": parse_ts(line), "lv": guess_level(line), "m": line}


# =========================================================================== search filter
NESTED_Q = re.compile(r"\((?:[^()\\]|\\.)*(?:[*+]|\{\d*,?\d*\})(?:[^()\\]|\\.)*\)\s*(?:[*+]|\{\d*,?\d*\})")
ALT_Q = re.compile(r"\((?:[^()\\]|\\.)*\|(?:[^()\\]|\\.)*\)\s*(?:[*+]|\{\d*,\d*\})")
BACKREF = re.compile(r"\\[1-9]|\(\?P=|\\k<|\\g<")
BIGREP = re.compile(r"\{\s*\d{3,}|,\s*\d{3,}\s*\}")
STATUS_RE = re.compile(r"^([1-5]xx|[1-5]\d\d)$")


def compile_search(q, use_regex, case):
    if not q:
        return None
    check(len(q) <= 200, "Search text is too long (max 200 characters)")
    if not use_regex:
        return ("sub", q if case else q.lower(), case)
    check(not BACKREF.search(q), "Back-references are not allowed in log searches")
    check(not NESTED_Q.search(q) and not ALT_Q.search(q),
          "This regular expression repeats a repeated group (catastrophic backtracking risk) - simplify it")
    check(not BIGREP.search(q), "Repetition counts above 99 are not allowed")
    check(q.count("(") <= 10 and q.count("*") + q.count("+") <= 12, "Regular expression is too complex")
    mod = _rx or re
    try:
        pat = mod.compile(q, 0 if case else mod.IGNORECASE)
    except Exception as e:  # noqa: BLE001 - re.error / regex.error
        raise PanelError(f"Invalid regular expression: {e}")
    return ("rx", pat, case)


def find_spans(search, text):
    text = text[:MATCH_MAX]
    if search[0] == "sub":
        needle = search[1]
        hay = text if search[2] else text.lower()
        spans, i = [], hay.find(needle)
        while i >= 0 and len(spans) < 20:
            spans.append([i, i + len(needle)])
            i = hay.find(needle, i + max(1, len(needle)))
        return spans
    pat = search[1]
    try:
        it = pat.finditer(text, timeout=0.25) if _rx is not None else pat.finditer(text)
        spans = []
        for m in it:
            if m.end() > m.start():
                spans.append([m.start(), m.end()])
            if len(spans) >= 20:
                break
        return spans
    except TimeoutError:
        raise PanelError("Regular expression is too slow on this log - simplify it")


class Filter:
    def __init__(self, args, domains=None):
        g = args.get
        self.search = compile_search(str(g("q") or "")[:1000], str(g("regex") or "") in ("1", "true", "on"),
                                     str(g("case") or "") in ("1", "true", "on"))
        lv = {x for x in str(g("level") or "").split(",") if x}
        check(lv <= {"error", "warn", "info"}, "Unknown level")
        self.levels = lv or None
        st = str(g("status") or "").strip().lower()
        check(not st or STATUS_RE.match(st), "Status filter: 2xx, 3xx, 4xx, 5xx or a code like 404")
        self.status = st
        self.t_from = self._num(g("from"))
        self.t_to = self._num(g("to"))
        rng = str(g("range") or "")
        if rng and not self.t_from:
            secs = {"15m": 900, "1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800, "30d": 2592000}.get(rng)
            if secs:
                self.t_from = int(time.time()) - secs
        self.dom = None
        if domains is not None:
            self.dom = re.compile("|".join(r"(?<![A-Za-z0-9-])" + re.escape(d) + r"(?![A-Za-z0-9-]|\.[A-Za-z0-9])"
                                           for d in domains) or r"(?!x)x", re.I)

    @staticmethod
    def _num(v):
        if v in (None, ""):
            return None
        try:
            return int(float(v))
        except (TypeError, ValueError):
            raise PanelError("Invalid time")

    def match(self, e):
        """Return highlight spans ([] when no search) if the entry passes, else None."""
        if self.dom is not None and not self.dom.search(e["m"]):
            return None
        if self.levels and e["lv"] not in self.levels:
            return None
        if self.status:
            st = (e.get("c") or {}).get("status")
            if not isinstance(st, int):
                return None
            if self.status.endswith("xx"):
                if str(st)[0] != self.status[0]:
                    return None
            elif str(st) != self.status:
                return None
        t = e.get("t")
        if t is not None:
            if self.t_from and t < self.t_from:
                return None
            if self.t_to and t > self.t_to:
                return None
        if self.search:
            spans = find_spans(self.search, e["m"])
            return spans or None
        return []

    def older_than_range(self, e):
        return self.t_from is not None and e.get("t") is not None and e["t"] < self.t_from - 300


# =========================================================================== sources
def _int_arg(arg):
    check(arg.isdigit() and len(arg) < 12, "Log source not found")
    return int(arg)


def sys_path(name):
    return os.path.join(DEMO_DIR, name + ".log") if DEMO else SYS_LOGS[name]


def user_domains(uid):
    rows = query("SELECT domain FROM mail_domains WHERE owner_id=?", (uid,))
    rows += query("SELECT domain FROM sites WHERE owner_id=?", (uid,))
    return sorted({r["domain"] for r in rows if core.DOMAIN_RE.match(r["domain"] or "")})


def resolve(src, user=None):
    """Turn a source id into a source dict for `user` (None = admin / background). Raises if not allowed."""
    check(isinstance(src, str) and SRC_RE.match(src), "Log source not found")
    kind, _, arg = src.partition(":")
    admin = user is None or user.get("role") == "admin"
    uid = None if admin else user["id"]

    def need_admin():
        check(admin, "Log source not found")

    s = {"id": src, "kind": "file", "fmt": "generic", "base": None, "domains": None}
    if kind == "panel" and not arg:
        return {**s, "kind": "db", "fmt": "panel", "label": "Panel activity", "uid": uid}
    if kind == "logins" and not arg:
        return {**s, "kind": "db", "fmt": "logins", "label": "Panel sign-ins", "uid": uid}
    if kind in ("nginx-access", "nginx-error"):
        site = query("SELECT id, domain, owner_id FROM sites WHERE id=?", (_int_arg(arg),), one=True)
        check(site and (admin or site["owner_id"] == uid) and core.DOMAIN_RE.match(site["domain"] or ""), "Log source not found")
        err_ = kind == "nginx-error"
        return {**s, "fmt": "nginx_error" if err_ else "nginx", "base": core.WWW_LOGS,
                "path": os.path.join(core.WWW_LOGS, site["domain"] + (".error.log" if err_ else ".log")),
                "label": f"{site['domain']} - {'errors' if err_ else 'access'}", "site": site["domain"]}
    if kind == "php-error":
        u = core.user_by_id(_int_arg(arg))
        check(u and u["role"] == "customer" and (admin or u["id"] == uid), "Log source not found")
        home = core.home_of(u)
        return {**s, "base": home, "path": os.path.join(home, "logs", "php-error.log"), "label": f"PHP errors - {u['username']}"}
    if kind == "php-fpm":
        need_admin()
        check(core.PHP_RE.match(arg), "Log source not found")
        p = os.path.join(DEMO_DIR, f"php{arg}-fpm.log") if DEMO else f"/var/log/php{arg}-fpm.log"
        return {**s, "path": p, "label": f"PHP-FPM {arg}"}
    if kind == "mail" and not arg:
        doms = None
        if not admin:
            doms = user_domains(uid)
            check(doms, "Log source not found")
        return {**s, "path": sys_path("mail"), "label": "Mail log", "domains": doms}
    if kind in ("auth", "fail2ban", "syslog") and not arg:
        need_admin()
        label = {"auth": "Auth / SSH log", "fail2ban": "Fail2ban log", "syslog": "System log"}[kind]
        if kind == "auth" and not DEMO and not os.path.exists(SYS_LOGS["auth"]):
            return {**s, "kind": "journal", "fmt": "journal", "units": ["ssh", "sshd"], "label": label}
        if kind == "syslog" and not DEMO and not os.path.exists(SYS_LOGS["syslog"]):
            return {**s, "kind": "journal", "fmt": "journal", "units": [], "label": label}
        return {**s, "path": sys_path(kind), "label": label}
    if kind == "panel-auth" and not arg:
        need_admin()
        from modules import panelsec
        return {**s, "path": panelsec.AUTH_LOG, "label": "Panel failed logins (fail2ban)"}
    if kind == "cron":
        jid = _int_arg(arg)
        job = query("SELECT id, name, owner_id FROM cron_jobs WHERE id=?", (jid,), one=True)
        check(job and (admin or job["owner_id"] == uid), "Log source not found")
        from modules import cron
        owner = core.user_by_id(job["owner_id"]) if job["owner_id"] else None
        base = core.home_of(owner) if owner else os.path.join(core.WWW_LOGS, "cron")
        return {**s, "path": cron.log_path(jid), "base": base, "label": f"Cron - {job['name']}"}
    if kind == "app":
        try:
            app = query("SELECT id, name, root, owner_id FROM runtime_apps WHERE id=?", (_int_arg(arg),), one=True)
        except Exception:  # noqa: BLE001 - table missing
            app = None
        check(app and (admin or app["owner_id"] == uid), "Log source not found")
        owner = core.user_by_id(app["owner_id"]) if app["owner_id"] else None
        base = core.home_of(owner) if owner and owner["role"] == "customer" else app["root"]
        return {**s, "path": os.path.join(app["root"], "logs", "app.log"), "base": base,
                "label": f"App - {app['name']}", "unit": f"eclat-app-{app['name']}.service"}
    if kind == "task":
        tid = _int_arg(arg)
        t = query("SELECT id, name, owner_id FROM tasks WHERE id=?", (tid,), one=True)
        check(t and (admin or t["owner_id"] == uid), "Log source not found")
        return {**s, "fmt": "task", "path": os.path.join(core.TASK_LOG_DIR, f"{tid}.log"), "base": core.TASK_LOG_DIR,
                "label": f"Task #{tid} - {t['name']}"}
    if kind == "journal":
        need_admin()
        check(UNIT_RE.match(arg), "Invalid unit name")
        return {**s, "kind": "journal", "fmt": "journal", "units": [arg], "label": f"journal: {arg}"}
    if kind == "docker":
        need_admin()
        check(DOCKER_RE.match(arg), "Invalid container name")
        return {**s, "kind": "docker", "fmt": "docker", "name": arg, "label": f"Docker: {arg}"}
    raise PanelError("Log source not found")


def open_log(src):
    """Open a file source read-only, refusing paths outside the allowed folder and symlinked files."""
    p = src["path"]
    base = src.get("base")
    if base:
        rp, rb = os.path.realpath(p), os.path.realpath(base)
        check(rp.startswith(rb.rstrip(os.sep) + os.sep), "Log path is outside the allowed folder")
        if not DEMO:
            check(rp == os.path.abspath(p), "Refusing to read a symlinked log file")
    if not os.path.exists(p):
        return None
    check(os.path.isfile(p), "Not a log file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(p, flags)
    except OSError as e:
        raise PanelError(f"Cannot open log: {e.strerror}")
    return os.fdopen(fd, "rb")


def list_sources():
    u = core.me()
    admin = core.is_admin()
    where, args = core.scope()
    groups = []
    panel = [{"id": "panel", "label": "Panel activity"}, {"id": "logins", "label": "Panel sign-ins"}]
    if admin:
        panel.append({"id": "panel-auth", "label": "Panel failed logins (fail2ban)"})
    tasks = query(f"SELECT id, name, status FROM tasks WHERE {where} ORDER BY id DESC LIMIT 25", args)
    groups.append({"group": "Panel", "items": panel})
    sites = query(f"SELECT id, domain FROM sites WHERE {where} ORDER BY domain", args)
    web = []
    for s in sites:
        web += [{"id": f"nginx-access:{s['id']}", "label": f"{s['domain']} - access", "fmt": "nginx"},
                {"id": f"nginx-error:{s['id']}", "label": f"{s['domain']} - errors"}]
    if web:
        groups.append({"group": "Websites (nginx)", "items": web})
    php, vers = [], []
    custs = query("SELECT id, username FROM users WHERE role='customer' ORDER BY username") if admin else [u]
    for cu in custs:
        php.append({"id": f"php-error:{cu['id']}", "label": f"PHP errors - {cu['username']}"})
    if admin:
        from modules import sites as sites_mod
        try:
            vers = sites_mod.php_versions()
        except Exception:  # noqa: BLE001
            vers = []
        php += [{"id": f"php-fpm:{v}", "label": f"PHP-FPM {v}"} for v in vers]
    if php:
        groups.append({"group": "PHP", "items": php})
    system = []
    if admin or user_domains(u["id"]):
        system.append({"id": "mail", "label": "Mail log" + ("" if admin else " (your domains)")})
    if admin:
        system += [{"id": "auth", "label": "Auth / SSH log"}, {"id": "fail2ban", "label": "Fail2ban log"},
                   {"id": "syslog", "label": "System log"}]
    if system:
        groups.append({"group": "System", "items": system})
    cron = query(f"SELECT id, name FROM cron_jobs WHERE {where} ORDER BY id", args)
    if cron:
        groups.append({"group": "Cron jobs", "items": [{"id": f"cron:{j['id']}", "label": j["name"] or f"Job {j['id']}"} for j in cron]})
    try:
        apps = query(f"SELECT id, name FROM runtime_apps WHERE {where} ORDER BY name", args)
    except Exception:  # noqa: BLE001
        apps = []
    if apps:
        groups.append({"group": "Applications", "items": [{"id": f"app:{a['id']}", "label": a["name"]} for a in apps]})
    if admin:
        units = ["nginx", "eclatpanel", "mysql", "mariadb", "postgresql", "redis-server", "postfix", "dovecot", "ssh",
                 "fail2ban", "docker", "cron", "pure-ftpd"]
        units += [f"php{v}-fpm" for v in vers]
        units += [f"eclat-app-{a['name']}" for a in apps]
        groups.append({"group": "systemd journal", "items": [{"id": f"journal:{x}", "label": x} for x in units],
                       "custom": "journal"})
        groups.append({"group": "Docker containers", "items": [{"id": f"docker:{n}", "label": n} for n in docker_names()],
                       "custom": "docker"})
    if tasks:
        groups.append({"group": "Panel tasks", "items": [{"id": f"task:{t['id']}", "label": f"#{t['id']} {t['name']} ({t['status']})"}
                                                         for t in tasks]})
    return groups


def docker_names():
    if DEMO:
        return ["eclat-redis", "uptime-kuma", "n8n"]
    if not core.which("docker"):
        return []
    code, out = core.run(["docker", "ps", "-a", "--format", "{{.Names}}"], timeout=15)
    return [n for n in out.split() if DOCKER_RE.match(n)][:100] if code == 0 else []


# =========================================================================== readers
def iter_back(f, end, budget):
    """Yield (offset, bytes) for each line in f[0:end], newest first. Stops after `budget` bytes."""
    pos, buf, scanned = end, b"", 0
    while pos > 0:
        if scanned >= budget:
            return
        n = min(CHUNK, pos)
        pos -= n
        f.seek(pos)
        chunk = f.read(n)
        scanned += n
        buf = chunk + buf
        parts = buf.split(b"\n")
        buf = parts[0]
        if len(buf) > 4 * 1024 * 1024:        # absurdly long line without newline: cut it
            buf = buf[-LINE_MAX:]
        off = pos + len(parts[0]) + 1
        offs = []
        for ln in parts[1:]:
            offs.append(off)
            off += len(ln) + 1
        for ln, o in zip(reversed(parts[1:]), reversed(offs)):
            if ln.strip():
                yield o, ln
    if buf.strip():
        yield 0, buf


def complete_end(f):
    """Offset just after the last newline (a half-written last line is left for the next tail)."""
    f.seek(0, 2)
    size = f.tell()
    if size == 0:
        return 0
    f.seek(max(0, size - CHUNK))
    data = f.read()
    i = data.rfind(b"\n")
    if i < 0:
        return size if size <= CHUNK else max(0, size - CHUNK)
    return size - len(data) + i + 1


def _dec(b):
    return b.decode("utf-8", errors="replace").rstrip("\r")


def entry_out(e, spans, off):
    o = {"o": off, "t": e.get("t"), "lv": e["lv"], "m": e["m"]}
    if e.get("c"):
        o["c"] = e["c"]
    if spans:
        o["h"] = spans
    return o


def read_file_page(src, filt, before, limit, budget, deadline):
    f = open_log(src)
    if f is None:
        return {"lines": [], "before": None, "end": 0, "size": 0, "partial": False, "missing": True}
    with f:
        f.seek(0, 2)
        size = f.tell()
        end_ok = complete_end(f)
        end = min(before, end_ok) if before is not None else end_ok
        out, last_off, reached_start, partial = [], end, True, False
        for off, raw in iter_back(f, end, budget):
            last_off = off
            e = parse_line(_dec(raw), src["fmt"])
            if filt.older_than_range(e):
                reached_start = True
                last_off = 0
                break
            spans = filt.match(e)
            if spans is not None:
                out.append(entry_out(e, spans, off))
                if len(out) >= limit:
                    reached_start = off == 0
                    break
            if time.time() > deadline:
                partial, reached_start = True, off == 0
                break
        else:
            reached_start = last_off == 0 or end == 0
            if not reached_start:
                partial = True
        nb = None if reached_start or last_off <= 0 else last_off - 1
        return {"lines": out[::-1], "before": nb, "end": end_ok, "size": size, "partial": partial,
                "scanned": end - (last_off if nb is not None else 0)}


def read_file_tail(src, filt, after):
    f = open_log(src)
    if f is None:
        return {"lines": [], "after": 0, "reset": False}
    with f:
        f.seek(0, 2)
        size = f.tell()
        reset = False
        if after is None or after > size:
            reset = after is not None
            after = max(0, size - CHUNK) if after is None else 0
        f.seek(after)
        data = f.read(min(TAIL_MAX, size - after))
        i = data.rfind(b"\n")
        if i < 0:
            return {"lines": [], "after": after, "reset": reset}
        data = data[:i + 1]
        out, off = [], after
        for raw in data.split(b"\n"):
            if raw.strip():
                e = parse_line(_dec(raw), src["fmt"])
                spans = filt.match(e)
                if spans is not None:
                    out.append(entry_out(e, spans, off))
            off += len(raw) + 1
        return {"lines": out[-2000:], "after": after + len(data), "reset": reset}


# --------------------------------------------------------------------------- db sources
def db_rows(src, after=None, before=None, limit=1000, t_from=None, t_to=None):
    conds, args = [], []
    if src["fmt"] == "panel":
        sql = "SELECT l.id, l.time, l.action, l.detail, l.user_id, COALESCE(u.username,'system') AS user FROM logs l LEFT JOIN users u ON u.id=l.user_id"
        idc, tc, uc = "l.id", "l.time", "l.user_id"
    else:
        sql = "SELECT * FROM psec_logins"
        idc, tc, uc = "id", "time", "user_id"
    if src["uid"] is not None:
        conds.append(f"{uc}=?")
        args.append(src["uid"])
    if after is not None:
        conds.append(f"{idc}>?")
        args.append(after)
    if before is not None:
        conds.append(f"{idc}<?")
        args.append(before)
    if t_from:
        conds.append(f"{tc}>=?")
        args.append(t_from)
    if t_to:
        conds.append(f"{tc}<=?")
        args.append(t_to)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += f" ORDER BY {idc} {'ASC' if after is not None else 'DESC'} LIMIT {int(limit)}"
    try:
        return query(sql, tuple(args))
    except Exception:  # noqa: BLE001 - psec_logins missing before panelsec is loaded
        return []


def db_entry(src, r):
    if src["fmt"] == "panel":
        a = r["action"] or ""
        lv = "error" if "fail" in a else "warn" if re.search(r"delete|clear|revoke|signout|suspend|disable|ban|block", a) else "info"
        return {"t": r["time"], "lv": lv, "m": f"[{r['user']}] {a} {r['detail'] or ''}".strip(),
                "c": {"user": r["user"], "action": a, "detail": r["detail"] or ""}}
    from modules.panelsec import short_ua
    lv = "info" if r["ok"] else "warn"
    msg = (f"{'Signed in' if r['ok'] else 'FAILED sign-in'} {r['username']} from {r['ip']}"
           f"{' with 2FA' if r['twofa'] else ''}{' (' + r['reason'] + ')' if r['reason'] else ''} - {short_ua(r['ua'])}")
    return {"t": r["time"], "lv": lv, "m": msg,
            "c": {"user": r["username"], "ip": r["ip"], "ok": bool(r["ok"]), "twofa": bool(r["twofa"]), "reason": r["reason"]}}


def read_db_page(src, filt, before, limit, deadline):
    out, cur, done, scanned = [], before, False, 0
    while not done and len(out) < limit and scanned < 200000 and time.time() < deadline:
        rows = db_rows(src, before=cur, limit=1000, t_from=filt.t_from, t_to=filt.t_to)
        if not rows:
            done = True
            break
        for r in rows:
            scanned += 1
            cur = r["id"]
            e = db_entry(src, r)
            spans = filt.match(e)
            if spans is not None:
                out.append(entry_out(e, spans, r["id"]))
                if len(out) >= limit:
                    break
        if len(rows) < 1000 and len(out) < limit:
            done = True
    top = db_rows(src, limit=1)
    return {"lines": out[::-1], "before": None if done else cur, "end": top[0]["id"] if top else 0,
            "partial": not done and len(out) < limit}


def read_db_tail(src, filt, after):
    if after is None:
        top = db_rows(src, limit=1)
        return {"lines": [], "after": top[0]["id"] if top else 0, "reset": False}
    rows = db_rows(src, after=after, limit=2000)
    out = []
    for r in rows:
        e = db_entry(src, r)
        spans = filt.match(e)
        if spans is not None:
            out.append(entry_out(e, spans, r["id"]))
    return {"lines": out, "after": rows[-1]["id"] if rows else after, "reset": False}


# --------------------------------------------------------------------------- journal / docker
def _demo_cmd_lines(src, n, since=None):
    rnd = random.Random(src["id"])
    now = int(time.time())
    name = src.get("name") or ((src.get("units") or ["system"])[0] if src.get("units") else "system")
    cur = (lambda t: str(t)) if src["kind"] == "docker" else (lambda t: f"demo{t}")
    msgs = [("info", f"Started {name}."), ("info", f"{name}: worker process ready"), ("info", "Reloading configuration"),
            ("warn", "Deprecated option in configuration file ignored"), ("info", "Accepted connection from 127.0.0.1"),
            ("error", "Connection refused while contacting upstream"), ("info", "Health check passed"),
            ("warn", "Slow request: 2.4s"), ("info", "Job completed successfully")]
    out = []
    span = 86400 * 2
    for i in range(min(n, 400)):
        t = now - span + int(span * i / 400) + rnd.randint(0, 60)
        lv, m = rnd.choice(msgs)
        if since is None or t > since:
            out.append({"t": t, "lv": lv, "m": m, "cur": cur(t)})
    if since is not None and since < now and random.random() < 0.5:   # live tail in demo: a fresh line now and then
        out.append({"t": now, "lv": "info", "m": f"{name}: heartbeat ok", "cur": cur(now)})
    return out[-n:]


def journal_entries(src, n, since=None, until=None, cursor=None):
    if DEMO:
        since_t = None
        if cursor and cursor.startswith("demo"):
            since_t = int(cursor[4:] or 0)
        elif since:
            since_t = since
        return _demo_cmd_lines(src, n, since_t)
    cmd = ["journalctl", "--no-pager", "-o", "json", "-n", str(int(n))]
    for u in src.get("units") or []:
        cmd += ["-u", u]
    if since:
        cmd += ["--since", f"@{int(since)}"]
    if until:
        cmd += ["--until", f"@{int(until)}"]
    if cursor:
        check(CURSOR_RE.match(cursor), "Invalid cursor")
        cmd += ["--after-cursor", cursor]
    code, out = core.run(cmd, timeout=30)
    if code not in (0, 1):
        raise PanelError(out[:300] or "journalctl failed")
    res = []
    for line in out.splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        msg = j.get("MESSAGE", "")
        if isinstance(msg, list):
            msg = bytes(x & 255 for x in msg).decode("utf-8", errors="replace")
        msg = str(msg)
        ident = j.get("SYSLOG_IDENTIFIER") or j.get("_COMM") or ""
        pid = j.get("_PID") or j.get("SYSLOG_PID")
        prio = int(j.get("PRIORITY") or 6) if str(j.get("PRIORITY") or "6").isdigit() else 6
        lv = "error" if prio <= 3 else "warn" if prio == 4 else "info"
        if lv == "info":
            lv = "error" if ERR_W.search(msg[:300]) and prio <= 5 else lv
        t = int(int(j.get("__REALTIME_TIMESTAMP") or 0) / 1e6) or None
        txt = f"{ident}[{pid}]: {msg}" if ident and pid else (f"{ident}: {msg}" if ident else msg)
        res.append({"t": t, "lv": lv, "m": txt[:LINE_MAX], "cur": j.get("__CURSOR", "")})
    return res


def docker_entries(src, n, since=None):
    if DEMO:
        return _demo_cmd_lines(src, n, int(since) if since else None)
    if not core.which("docker"):
        raise PanelError("Docker is not installed")
    cmd = ["docker", "logs", "--timestamps", "--tail", str(int(n))]
    if since:
        cmd += ["--since", f"{since:.6f}"]
    cmd.append(src["name"])
    code, out = core.run(cmd, timeout=30)
    check(code == 0, out[:300] or "docker logs failed")
    res = []
    for line in out.splitlines():
        ts, _, msg = line.partition(" ")
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?Z$", ts)
        t = None
        if m:
            t = _utc(*(int(x) for x in m.groups()[:6])) + float(m.group(7) or 0)
        else:
            msg = line
        res.append({"t": t, "lv": guess_level(msg), "m": msg[:LINE_MAX], "cur": f"{t:.6f}" if t else ""})
    return res


def cmd_entries(src, n, since=None, cursor=None):
    if src["kind"] == "journal":
        return journal_entries(src, n, since=since, cursor=cursor)
    return docker_entries(src, n, since=float(cursor) if cursor else since)


def read_cmd_page(src, filt, limit):
    n = max(limit * 5, 2000) if (filt.search or filt.levels or filt.status) else limit
    ents = cmd_entries(src, min(n, 20000), since=filt.t_from)
    out = []
    for i, e in enumerate(ents):
        spans = filt.match(e)
        if spans is not None:
            out.append(entry_out(e, spans, i))
    last = ents[-1]["cur"] if ents else ""
    return {"lines": out[-limit:], "before": None, "end": last, "partial": False}


def read_cmd_tail(src, filt, after):
    if after is None:
        ents = cmd_entries(src, 1)
        return {"lines": [], "after": ents[-1]["cur"] if ents else "", "reset": False}
    after = str(after)
    if src["kind"] == "docker":
        check(re.match(r"^\d+(\.\d+)?$", after), "Invalid position")
    elif not after.startswith("demo"):
        check(CURSOR_RE.match(after), "Invalid position")
    ents = cmd_entries(src, 2000, cursor=after)
    if src["kind"] == "docker":
        ents = [e for e in ents if e["t"] and e["t"] > float(after)]
    out = []
    for i, e in enumerate(ents):
        spans = filt.match(e)
        if spans is not None:
            out.append(entry_out(e, spans, i))
    return {"lines": out, "after": ents[-1]["cur"] if ents else after, "reset": False}


# --------------------------------------------------------------------------- dispatch
def src_and_filter(args, user=None):
    if user is None:
        user = core.me()
    src = resolve(str(args.get("source") or ""), user)
    if DEMO:
        ensure_demo(src)
    return src, Filter(args, src.get("domains"))


def read_page(src, filt, before=None, limit=300, budget=PAGE_BUDGET, seconds=4.0):
    deadline = time.time() + seconds
    if src["kind"] == "file":
        b = None if before in (None, "") else int(before)
        return read_file_page(src, filt, b, limit, budget, deadline)
    if src["kind"] == "db":
        return read_db_page(src, filt, None if before in (None, "") else int(before), limit, deadline)
    return read_cmd_page(src, filt, limit)


def read_tail(src, filt, after):
    if src["kind"] == "file":
        if DEMO:
            demo_traffic(src)
        return read_file_tail(src, filt, None if after in (None, "") else int(after))
    if src["kind"] == "db":
        return read_db_tail(src, filt, None if after in (None, "") else int(after))
    return read_cmd_tail(src, filt, after or None)


def _pos_arg(v, name):
    if v in (None, ""):
        return None
    check(re.match(r"^\d{1,18}$", str(v)), f"Invalid {name}")
    return int(v)


# =========================================================================== endpoints: viewer
@bp.get("/sources")
def sources():
    if DEMO:
        ensure_demo()
    return ok({"groups": list_sources(), "admin": core.is_admin(), "regex_timeout": _rx is not None})


@bp.get("/read")
def read():
    src, filt = src_and_filter(request.args)
    limit = max(20, min(int(request.args.get("limit") or 300), 2000))
    res = read_page(src, filt, _pos_arg(request.args.get("before"), "offset"), limit)
    res.update(source=src["id"], label=src["label"], fmt=src["fmt"], kind=src["kind"])
    return ok(res)


@bp.get("/tail")
def tail():
    src, filt = src_and_filter(request.args)
    after = request.args.get("after")
    if src["kind"] in ("file", "db"):
        after = _pos_arg(after, "offset")
    return ok(read_tail(src, filt, after))


@bp.get("/stats")
def stats():
    src, filt = src_and_filter(request.args)
    hours = max(1, min(int(request.args.get("hours") or 24), 168))
    now = int(time.time())
    start = (now - hours * 3600) // 3600 * 3600
    buckets = {start + i * 3600: {"t": start + i * 3600, "error": 0, "warn": 0, "info": 0} for i in range(hours + 1)}
    filt.t_from = start
    deadline = time.time() + 5
    partial = False
    if src["kind"] == "db":
        rows = db_rows(src, limit=50000, t_from=start)
        ents = (db_entry(src, r) for r in rows)
    elif src["kind"] == "file":
        f = open_log(src)
        ents = []
        if f:
            with f:
                f.seek(0, 2)
                for off, raw in iter_back(f, f.tell(), STATS_BUDGET):
                    e = parse_line(_dec(raw), src["fmt"])
                    if filt.older_than_range(e):
                        break
                    ents.append(e)
                    if time.time() > deadline:
                        partial = True
                        break
    else:
        ents = cmd_entries(src, 20000, since=start)
    for e in ents:
        if e.get("t") is None or filt.match(e) is None:
            continue
        b = buckets.get(int(e["t"]) // 3600 * 3600)
        if b:
            b[e["lv"]] += 1
    return ok({"buckets": sorted(buckets.values(), key=lambda x: x["t"]), "partial": partial})


@bp.get("/download")
def download():
    src, filt = src_and_filter(request.args)
    fmt = request.args.get("format") or "txt"
    check(fmt in ("txt", "csv"), "Format: txt or csv")
    res = read_page(src, filt, _pos_arg(request.args.get("before"), "offset"), 100000, DOWNLOAD_BUDGET, 20.0)
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", src["id"]) + time.strftime("-%Y%m%d-%H%M")
    if fmt == "txt":
        body = "\n".join(x["m"] for x in res["lines"]) + "\n"
        mime = "text/plain"
    else:
        buf = io.StringIO()
        w = csv.writer(buf)
        cols = ["ip", "method", "path", "status", "bytes", "ref", "ua"] if src["fmt"] == "nginx" else []
        w.writerow(["time", "level"] + (cols or ["message"]))
        for x in res["lines"]:
            ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(x["t"])) if x.get("t") else ""
            if cols and x.get("c"):
                w.writerow([ts, x["lv"]] + [x["c"].get(k, "") for k in cols])
            else:
                w.writerow([ts, x["lv"], x["m"]])
        body, mime = buf.getvalue(), "text/csv"
    oplog("log_download", src["label"])
    return Response(body, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"',
                                                  "X-Partial": "1" if res.get("partial") else "0"})


# --------------------------------------------------------------------------- saved searches
SAVED_KEYS = ("q", "regex", "case", "level", "status", "range")


@bp.get("/saved")
def saved_list():
    u = core.me()
    rows = query("SELECT * FROM lc_saved WHERE owner_id=? ORDER BY name", (u["id"] if u["role"] == "customer" else 0,))
    for r in rows:
        r["params"] = json.loads(r["params"] or "{}")
    return ok(rows)


@bp.post("/saved")
def saved_add():
    d = core.json_body(request)
    name = str(d.get("name") or "").strip()[:80]
    check(name, "Name required")
    src = resolve(str(d.get("source") or ""), core.me())
    params = {k: str(d.get(k) or "")[:300] for k in SAVED_KEYS}
    Filter(params)        # validates the search (regex guard etc.)
    where, args = core.scope()
    check(query(f"SELECT COUNT(*) n FROM lc_saved WHERE {where}", args, one=True)["n"] < 100, "At most 100 saved searches")
    u = core.me()
    sid = execute("INSERT INTO lc_saved(owner_id,name,source,params,created) VALUES(?,?,?,?,?)",
                  (u["id"] if u["role"] == "customer" else 0, name, src["id"], json.dumps(params), int(time.time())))
    return ok({"id": sid}, "Search saved")


@bp.post("/saved/<int:sid>/delete")
def saved_delete(sid):
    core.own(query("SELECT * FROM lc_saved WHERE id=?", (sid,), one=True), "Saved search")
    execute("DELETE FROM lc_saved WHERE id=?", (sid,))
    return ok(msg="Deleted")


# =========================================================================== alerts
def alert_payload(d, user):
    name = str(d.get("name") or "").strip()[:80]
    check(name, "Name required")
    src = resolve(str(d.get("source") or ""), user)
    match = str(d.get("match") or "")[:200]
    rx = bool(d.get("regex")) and d.get("regex") not in ("0", "false")
    level = str(d.get("level") or "")
    status = str(d.get("status") or "").strip().lower()
    Filter({"q": match, "regex": "1" if rx else "", "level": level, "status": status})
    check(match or level or status, "Give the rule something to match: text, level or HTTP status")
    threshold = int(d.get("threshold") or 0)
    window = int(d.get("window") or 5)
    cooldown = int(d.get("cooldown") or 30)
    check(0 <= threshold <= 100000, "Threshold: 0-100000")
    check(1 <= window <= 1440, "Window: 1-1440 minutes")
    check(1 <= cooldown <= 10080, "Cooldown: 1-10080 minutes")
    admin = user["role"] == "admin"
    webhook = bool(d.get("webhook")) and admin       # customers cannot point the server at arbitrary URLs
    return {"name": name, "source": src["id"], "match": match, "regex": int(rx), "level": level, "status": status,
            "threshold": threshold, "window": window, "cooldown": cooldown, "email": int(bool(d.get("email"))),
            "webhook": int(webhook)}


def alert_label(r, user):
    try:
        return resolve(r["source"], user)["label"]
    except PanelError:
        return r["source"]


@bp.get("/alerts")
def alerts_list():
    where, args = core.scope()
    rows = query(f"SELECT * FROM lc_alerts WHERE {where} ORDER BY id DESC", args)
    u = core.me()
    for r in rows:
        r["label"] = alert_label(r, u)
        r.pop("state", None)
        r["hits"] = query("SELECT time, count, sample FROM lc_alert_hits WHERE alert_id=? ORDER BY id DESC LIMIT 5", (r["id"],))
    from modules import monitor
    mc = monitor.alert_conf()
    return ok({"rules": rows, "email": u.get("email") if u["role"] == "customer" else mc.get("email"),
               "webhook": bool(mc.get("webhook")) if u["role"] == "admin" else None})


@bp.post("/alerts")
def alerts_add():
    u = core.me()
    p = alert_payload(core.json_body(request), u)
    where, args = core.scope()
    check(query(f"SELECT COUNT(*) n FROM lc_alerts WHERE {where}", args, one=True)["n"] < 50, "At most 50 alert rules")
    p["owner_id"] = u["id"] if u["role"] == "customer" else 0
    p["created"] = int(time.time())
    cols = ",".join(p)
    aid = execute(f"INSERT INTO lc_alerts({cols}) VALUES({','.join('?' * len(p))})", tuple(p.values()))
    oplog("log_alert_add", p["name"])
    return ok({"id": aid}, "Alert rule added")


def get_alert(aid):
    return core.own(query("SELECT * FROM lc_alerts WHERE id=?", (aid,), one=True), "Alert rule")


@bp.post("/alerts/<int:aid>/update")
def alerts_update(aid):
    get_alert(aid)
    p = alert_payload(core.json_body(request), core.me())
    sets = ",".join(f"{k}=?" for k in p)
    execute(f"UPDATE lc_alerts SET {sets}, state='{{}}', last_error='' WHERE id=?", tuple(p.values()) + (aid,))
    return ok(msg="Alert rule saved")


@bp.post("/alerts/<int:aid>/toggle")
def alerts_toggle(aid):
    a = get_alert(aid)
    execute("UPDATE lc_alerts SET enabled=?, state='{}' WHERE id=?", (0 if a["enabled"] else 1, aid))
    return ok(msg="Paused" if a["enabled"] else "Enabled")


@bp.post("/alerts/<int:aid>/delete")
def alerts_delete(aid):
    a = get_alert(aid)
    execute("DELETE FROM lc_alerts WHERE id=?", (aid,))
    execute("DELETE FROM lc_alert_hits WHERE alert_id=?", (aid,))
    oplog("log_alert_delete", a["name"])
    return ok(msg="Deleted")


def rule_filter(r):
    return Filter({"q": r["match"], "regex": "1" if r["regex"] else "", "level": r["level"], "status": r["status"]})


@bp.post("/alerts/<int:aid>/test")
def alerts_test(aid):
    r = get_alert(aid)
    u = core.me()
    src = resolve(r["source"], u)
    if DEMO:
        ensure_demo(src)
    filt = rule_filter(r)
    filt.t_from = int(time.time()) - r["window"] * 60
    res = read_page(src, filt, None, 5000, PAGE_BUDGET, 5.0)
    n = len(res["lines"])
    fire = n > r["threshold"]
    msg = f"{n} matching line(s) in the last {r['window']} min - " + ("the rule would fire" if fire else "below the threshold")
    if core.json_body(request).get("notify"):
        sent = fire_alert(r, n, (res["lines"][-1]["m"] if res["lines"] else "(test)"), label=src["label"], test=True)
        msg += f". Test notification sent ({', '.join(['bell'] + sent)})"
    return ok({"count": n, "fire": fire, "sample": [x["m"] for x in res["lines"][-5:]]}, msg)


def fire_alert(r, count, sample, label="", test=False):
    text = (f"{'[TEST] ' if test else ''}Log alert \"{r['name']}\": {count} matching line(s) in {r['window']} min"
            f" on {label or r['source']}")
    execute("INSERT INTO logs(time,action,detail,user_id) VALUES(?,?,?,?)",
            (int(time.time()), "log_alert", (text + " | " + sample)[:500], r["owner_id"]))
    if not test:
        execute("INSERT INTO lc_alert_hits(alert_id,time,count,sample) VALUES(?,?,?,?)", (r["id"], int(time.time()), count, sample[:500]))
    sent = []
    if r["email"] or r["webhook"]:
        try:
            from modules import monitor
            mc = monitor.alert_conf()
            email = ""
            if r["email"]:
                if r["owner_id"]:
                    email = (core.user_by_id(r["owner_id"]) or {}).get("email") or ""
                else:
                    email = mc.get("email") or ""
            hook = mc.get("webhook") if r["webhook"] and not r["owner_id"] else ""
            if email or hook:
                body = text + "\n\nLatest matching line:\n" + sample[:2000]
                s, errs = monitor.notify(text, {**mc, "email": email, "webhook": hook or ""}, body)
                sent += s
        except Exception as e:  # noqa: BLE001
            core.log.warning("log alert notify failed: %s", e)
    return sent


def read_new(src, pos):
    """Entries appended since pos (offset / id / cursor). First call returns ([], current end)."""
    filt = Filter({})
    if src["kind"] == "file":
        res = read_file_tail(src, filt, pos if isinstance(pos, int) else None)
        return ([] if pos is None else res["lines"]), res["after"]
    if src["kind"] == "db":
        res = read_db_tail(src, filt, pos if isinstance(pos, int) else None)
        return res["lines"], res["after"]
    res = read_cmd_tail(src, filt, pos or None)
    return res["lines"], res["after"]


def eval_alert(r):
    owner = core.user_by_id(r["owner_id"]) if r["owner_id"] else None
    if r["owner_id"] and (not owner or owner.get("status") == "suspended"):
        return
    src = resolve(r["source"], owner)
    try:
        state = json.loads(r["state"] or "{}")
    except ValueError:
        state = {}
    ents, pos = read_new(src, state.get("pos"))
    filt = rule_filter(r)
    now = int(time.time())
    win = r["window"] * 60
    hits = [h for h in state.get("hits", []) if h > now - win]
    sample = state.get("sample", "")
    for e in ents:
        if filt.match(e) is not None:
            t = int(e["t"]) if e.get("t") and abs(e["t"] - now) < 86400 else now
            if t > now - win:
                hits.append(t)
                sample = e["m"][:500]
    hits = hits[-5000:]
    last = r["last_fired"]
    if hits and len(hits) > r["threshold"] and now - last >= r["cooldown"] * 60:
        fire_alert(r, len(hits), sample, src["label"])
        execute("UPDATE lc_alerts SET last_fired=?, fired_count=fired_count+1 WHERE id=?", (now, r["id"]))
    execute("UPDATE lc_alerts SET state=?, last_error='' WHERE id=?",
            (json.dumps({"pos": pos, "hits": hits, "sample": sample}), r["id"]))


def alerts_tick():
    for r in query("SELECT * FROM lc_alerts WHERE enabled=1"):
        try:
            eval_alert(r)
        except Exception as e:  # noqa: BLE001
            execute("UPDATE lc_alerts SET last_error=? WHERE id=?", (str(e)[:300], r["id"]))


# =========================================================================== retention / rotation
def ret_conf():
    try:
        c = json.loads(get_setting("lc_retention") or "{}")
    except ValueError:
        c = {}
    return {**RET_DEFAULTS, **c}


def prune(c=None):
    c = c or ret_conf()
    now = int(time.time())
    n = {}
    with core.db() as db:
        if c["oplog_days"]:
            n["oplog"] = db.execute("DELETE FROM logs WHERE time<?", (now - c["oplog_days"] * 86400,)).rowcount
        if c["logins_days"]:
            try:
                n["logins"] = db.execute("DELETE FROM psec_logins WHERE time<?", (now - c["logins_days"] * 86400,)).rowcount
            except Exception:  # noqa: BLE001
                n["logins"] = 0
        if c["hits_days"]:
            n["hits"] = db.execute("DELETE FROM lc_alert_hits WHERE time<?", (now - c["hits_days"] * 86400,)).rowcount
    return n


def rotation_files():
    files = []
    pats = [(core.WWW_LOGS, ".log"), (os.path.join(core.WWW_LOGS, "cron"), ".log")]
    for d, ext in pats:
        if os.path.isdir(d):
            files += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(ext)]
    for u in query("SELECT username FROM users WHERE role='customer'"):
        d = os.path.join(core.CUSTOMERS_DIR, u["username"], "logs")
        if os.path.isdir(d):
            files += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".log")]
    from modules import panelsec
    files.append(panelsec.AUTH_LOG)
    return files


def rotation_status():
    status = {}
    for line in core.read_file(LR_STATUS).splitlines():
        m = re.match(r'^"?([^"]+)"?\s+(\d{4})-(\d{1,2})-(\d{1,2})', line)
        if m:
            status[m.group(1)] = _local(int(m.group(2)), int(m.group(3)), int(m.group(4)), 0, 0, 0)
    out = []
    for p in rotation_files():
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({"path": p, "size": st.st_size, "mtime": int(st.st_mtime), "rotated": status.get(p, 0)})
    out.sort(key=lambda x: -x["size"])
    confs = {}
    for name in ("nginx", "eclat-panel", "rsyslog", "fail2ban"):
        confs[name] = os.path.exists(os.path.join(LR_DIR, name)) or (DEMO and name != "eclat-panel")
    rows = {"oplog": query("SELECT COUNT(*) n, MIN(time) oldest FROM logs", one=True)}
    try:
        rows["logins"] = query("SELECT COUNT(*) n, MIN(time) oldest FROM psec_logins", one=True)
    except Exception:  # noqa: BLE001
        rows["logins"] = {"n": 0, "oldest": None}
    return {"files": out[:60], "total": sum(f["size"] for f in out), "confs": confs, "conf_path": LR_CONF,
            "installed": os.path.exists(LR_CONF), "logrotate": DEMO or core.which("logrotate"), "tables": rows}


def logrotate_conf(c):
    from modules import panelsec
    common = (f"    {c['freq']}\n    rotate {int(c['keep'])}\n    maxsize {int(c['maxsize'])}M\n    missingok\n"
              "    notifempty\n    compress\n    delaycompress\n")
    out = ["# Managed by Eclatrecon Panel (Log Center) - changes here are overwritten", ""]
    out.append(f"{core.WWW_LOGS}/*.log {core.WWW_LOGS}/cron/*.log {{\n{common}    sharedscripts\n"
               "    postrotate\n        [ -s /run/nginx.pid ] && kill -USR1 $(cat /run/nginx.pid) || true\n    endscript\n}\n")
    out.append(f"{panelsec.AUTH_LOG} {{\n{common}    create 0640 root adm\n}}\n")
    for u in query("SELECT username FROM users WHERE role='customer' ORDER BY username"):
        if not core.USER_RE.match(u["username"] or ""):
            continue
        home = os.path.join(core.CUSTOMERS_DIR, u["username"])
        out.append(f"{home}/logs/*.log {{\n    su {u['username']} {u['username']}\n{common}    copytruncate\n}}\n")
    return "\n".join(out)


@bp.get("/admin/retention")
def retention_get():
    core.admin_only()
    return ok({"conf": ret_conf(), **rotation_status()})


@bp.post("/admin/retention")
def retention_save():
    core.admin_only()
    d = core.json_body(request)
    c = ret_conf()
    lim = {"oplog_days": (0, 3650), "logins_days": (0, 3650), "hits_days": (0, 3650), "keep": (1, 365), "maxsize": (1, 10240)}
    for k, (lo, hi) in lim.items():
        if k in d and d[k] not in ("", None):
            v = int(d[k])
            check(lo <= v <= hi, f"{k}: {lo}-{hi}")
            c[k] = v
    if "freq" in d:
        check(d["freq"] in ("daily", "weekly", "monthly"), "Frequency: daily, weekly or monthly")
        c["freq"] = d["freq"]
    set_setting("lc_retention", json.dumps(c))
    oplog("log_retention", f"op log {c['oplog_days']}d, sign-ins {c['logins_days']}d")
    return ok(c, "Retention saved")


@bp.post("/admin/retention/prune")
def retention_prune():
    core.admin_only()
    n = prune()
    oplog("log_prune", ", ".join(f"{k}: {v}" for k, v in n.items()))
    return ok(n, "Removed " + ", ".join(f"{v} {k} rows" for k, v in n.items()))


@bp.post("/admin/rotation/install")
def rotation_install():
    core.admin_only()
    c = ret_conf()
    txt = logrotate_conf(c)
    old = core.read_file(LR_CONF, None) if os.path.exists(LR_CONF) else None
    core.write_file(LR_CONF, txt, 0o644)
    if not DEMO and core.which("logrotate"):
        code, out = core.run(["logrotate", "-d", LR_CONF], timeout=60)
        if code != 0:
            if old is None:
                os.remove(LR_CONF)
            else:
                core.write_file(LR_CONF, old, 0o644)
            raise PanelError("logrotate rejected the config: " + out[-400:])
    oplog("log_rotation_install", LR_CONF)
    return ok({"conf": txt}, "Log rotation installed" + (" (demo)" if DEMO else ""))


# =========================================================================== background thread
_started = False
_slock = threading.Lock()


def _loop():
    time.sleep(10)
    last_prune = 0
    while True:
        try:
            alerts_tick()
            if time.time() - last_prune > 6 * 3600:
                last_prune = time.time()
                prune()
                from modules import panelsec
                panelsec.prune_sessions()
        except Exception:  # noqa: BLE001
            core.log.exception("logcenter loop error")
        time.sleep(60)


def start():
    global _started
    with _slock:
        if _started or os.environ.get("ECLAT_NO_LOGALERTS") == "1":
            return
        _started = True
    threading.Thread(target=_loop, name="eclat-logcenter", daemon=True).start()


# =========================================================================== demo data
UAS = ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
       "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile Safari/604.1",
       "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "curl/8.5.0",
       "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"]
PATHS = ["/", "/about", "/contact", "/blog/hello-world", "/wp-login.php", "/api/v1/items", "/images/logo.svg",
         "/css/app.css", "/js/app.js", "/.env", "/checkout", "/search?q=shoes", "/favicon.ico"]


def _nginx_line(rnd, t):
    p = rnd.choice(PATHS)
    st = 404 if p in ("/.env", "/wp-login.php") else rnd.choices([200, 200, 200, 304, 301, 404, 500, 502], [50, 20, 10, 6, 4, 6, 2, 2])[0]
    ts = time.strftime("%d/%b/%Y:%H:%M:%S +0000", time.gmtime(t))
    ip = f"{rnd.randint(11, 223)}.{rnd.randint(0, 255)}.{rnd.randint(0, 255)}.{rnd.randint(1, 254)}"
    return (f'{ip} - - [{ts}] "{"POST" if p == "/checkout" else "GET"} {p} HTTP/1.1" {st} {rnd.randint(200, 90000)} '
            f'"-" "{rnd.choice(UAS)}"')


def _write_demo(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def ensure_demo(src=None):
    """Realistic sample logs for demo mode (only created when missing)."""
    if not DEMO:
        return
    now = int(time.time())
    rnd = random.Random(42)
    for s in query("SELECT domain FROM sites"):
        if not core.DOMAIN_RE.match(s["domain"] or ""):
            continue
        acc = os.path.join(core.WWW_LOGS, s["domain"] + ".log")
        if not os.path.exists(acc):
            _write_demo(acc, [_nginx_line(rnd, now - 172800 + i * 58) for i in range(2980)])
        err = os.path.join(core.WWW_LOGS, s["domain"] + ".error.log")
        if not os.path.exists(err):
            lines = []
            for i in range(240):
                t = time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(now - 172800 + i * 720))
                lines.append(rnd.choice([
                    f"{t} [error] 1234#1234: *{i} open() \"/www/wwwroot/{s['domain']}/.env\" failed (2: No such file or directory), client: 45.155.205.233, server: {s['domain']}",
                    f"{t} [error] 1234#1234: *{i} upstream timed out (110: Connection timed out) while reading response header from upstream, client: 103.21.58.14, server: {s['domain']}",
                    f"{t} [warn] 1234#1234: *{i} an upstream response is buffered to a temporary file, client: 49.36.112.7, server: {s['domain']}",
                    f"{t} [notice] 1234#1234: signal process started"]))
            _write_demo(err, lines)
    for u in query("SELECT username FROM users WHERE role='customer'"):
        p = os.path.join(core.CUSTOMERS_DIR, u["username"], "logs", "php-error.log")
        if os.path.isdir(os.path.dirname(os.path.dirname(p))) and not os.path.exists(p):
            lines = []
            for i in range(120):
                t = time.strftime("%d-%b-%Y %H:%M:%S UTC", time.gmtime(now - 86400 * 2 + i * 1400))
                lines.append(rnd.choice([f"[{t}] PHP Warning:  Undefined array key \"id\" in /www/customers/{u['username']}/public_html/index.php on line 42",
                                         f"[{t}] PHP Fatal error:  Uncaught Error: Call to undefined function mysql_connect() in /www/customers/{u['username']}/public_html/db.php:7",
                                         f"[{t}] PHP Deprecated:  strftime() is deprecated in /www/customers/{u['username']}/public_html/lib.php on line 88"]))
            _write_demo(p, lines)
    sys_t = lambda t: time.strftime("%b %d %H:%M:%S", time.localtime(t)).replace(" 0", "  ", 1)  # noqa: E731
    mail = os.path.join(DEMO_DIR, "mail.log")
    if not os.path.exists(mail):
        doms = [r["domain"] for r in query("SELECT domain FROM mail_domains")] or ["example.com"]
        lines = []
        for i in range(600):
            t, d, q = now - 172800 + i * 288, rnd.choice(doms), f"{rnd.randint(0x10000, 0xfffff):X}"
            lines.append(rnd.choice([
                f"{sys_t(t)} mail postfix/smtp[2211]: {q}: to=<info@{d}>, relay=gmail-smtp-in.l.google.com[142.250.1.27]:25, delay=1.2, status=sent (250 2.0.0 OK)",
                f"{sys_t(t)} mail postfix/smtpd[2190]: connect from unknown[{rnd.randint(11, 223)}.{rnd.randint(0, 255)}.1.{rnd.randint(1, 254)}]",
                f"{sys_t(t)} mail postfix/smtp[2213]: {q}: to=<sales@{d}>, relay=none, delay=30, status=deferred (connect to mx.{d}[203.0.113.9]:25: Connection timed out)",
                f"{sys_t(t)} mail dovecot: imap-login: Login: user=<admin@{d}>, method=PLAIN, rip=103.21.58.14, TLS",
                f"{sys_t(t)} mail dovecot: auth: Error: passwd-file(admin@{d},45.155.205.233): unknown user",
                f"{sys_t(t)} mail postfix/smtpd[2190]: NOQUEUE: reject: RCPT from unknown[141.98.11.20]: 554 5.7.1 <spam@other.net>: Relay access denied"]))
        _write_demo(mail, lines)
    auth = os.path.join(DEMO_DIR, "auth.log")
    if not os.path.exists(auth):
        lines = []
        for i in range(800):
            t = now - 172800 + i * 216
            ip = rnd.choice(["218.92.0.112", "45.155.205.233", "193.32.162.81", "103.21.58.14"])
            lines.append(rnd.choice([f"{sys_t(t)} vps sshd[{900 + i}]: Failed password for root from {ip} port {rnd.randint(30000, 65000)} ssh2",
                                     f"{sys_t(t)} vps sshd[{900 + i}]: Failed password for invalid user admin from {ip} port 51122 ssh2",
                                     f"{sys_t(t)} vps sshd[{900 + i}]: Accepted publickey for root from 103.21.58.14 port 50022 ssh2: ED25519 SHA256:x",
                                     f"{sys_t(t)} vps sshd[{900 + i}]: pam_unix(sshd:session): session opened for user root(uid=0) by (uid=0)",
                                     f"{sys_t(t)} vps CRON[{900 + i}]: pam_unix(cron:session): session closed for user root"]))
        _write_demo(auth, lines)
    f2b = os.path.join(DEMO_DIR, "fail2ban.log")
    if not os.path.exists(f2b):
        lines = []
        for i in range(200):
            t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 172800 + i * 864)) + ",123"
            ip = rnd.choice(["218.92.0.112", "45.155.205.233", "193.32.162.81", "61.177.172.140"])
            lines.append(rnd.choice([f"{t} fail2ban.filter  [812]: INFO    [sshd] Found {ip} - {t[:19]}",
                                     f"{t} fail2ban.actions [812]: NOTICE  [sshd] Ban {ip}",
                                     f"{t} fail2ban.actions [812]: NOTICE  [sshd] Unban {ip}",
                                     f"{t} fail2ban.actions [812]: NOTICE  [eclat-panel] Ban {ip}"]))
        _write_demo(f2b, lines)
    sysl = os.path.join(DEMO_DIR, "syslog.log")
    if not os.path.exists(sysl):
        _write_demo(sysl, [f"{sys_t(now - 86400 + i * 300)} vps systemd[1]: " + rnd.choice(
            ["Started Daily apt download activities.", "Starting Cleanup of Temporary Directories...",
             "nginx.service: Reloaded A high performance web server.", "Failed to start Redis (exit code 1).",
             "eclatpanel.service: Consumed 3.211s CPU time."]) for i in range(288)])
    for v in ("8.2", "8.3"):
        p = os.path.join(DEMO_DIR, f"php{v}-fpm.log")
        if not os.path.exists(p):
            _write_demo(p, [f"[{time.strftime('%d-%b-%Y %H:%M:%S', time.localtime(now - 86400 + i * 900))}] " + rnd.choice(
                ["NOTICE: fpm is running, pid 812", "NOTICE: ready to handle connections",
                 "WARNING: [pool www] server reached pm.max_children setting (5), consider raising it",
                 "WARNING: [pool acme] child 2231 exited on signal 9 (SIGKILL) after 52.1 seconds from start"]) for i in range(96)])
    from modules import panelsec
    if not os.path.exists(panelsec.AUTH_LOG):
        _write_demo(panelsec.AUTH_LOG, [f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now - 7200 + i * 400))} eclat-panel[auth]: "
                                        f"Failed login for user=admin from 45.155.205.233 reason=password" for i in range(12)])


def demo_traffic(src):
    """Demo mode: append a few fresh lines to nginx logs so live tail shows movement."""
    if src["fmt"] != "nginx" or random.random() > 0.6:
        return
    try:
        with open(src["path"], "a", encoding="utf-8", newline="\n") as f:
            rnd = random.Random()
            for _ in range(rnd.randint(1, 3)):
                f.write(_nginx_line(rnd, int(time.time())) + "\n")
    except OSError:
        pass


start()
