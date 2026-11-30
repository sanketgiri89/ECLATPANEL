"""Uptime monitor (HTTP/HTTPS checks with history, uptime %, SSL expiry) and server resource alerts
(CPU/RAM/disk/load thresholds -> email / webhook + panel log). A background thread runs both."""
import os
import re
import ssl
import json
import time
import random
import socket
import smtplib
import threading
import urllib.request
import urllib.error
from email.message import EmailMessage
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor

import psutil
from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting, set_setting

bp = Blueprint("monitor", __name__, url_prefix="/api/monitor")
ADMIN_PATHS = ("/api/monitor/alerts",)

KEEP = 500
INTERVALS = (1, 5, 15)
MAX_CUSTOMER_CHECKS = 20
UA = "EclatPanel-Monitor/1.0 (+uptime check)"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS mon_checks (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, name TEXT, url TEXT, interval INTEGER DEFAULT 5,
    expect INTEGER DEFAULT 200, keyword TEXT DEFAULT '', timeout INTEGER DEFAULT 10, enabled INTEGER DEFAULT 1,
    synthetic INTEGER DEFAULT 0, status TEXT DEFAULT 'pending', last_code INTEGER DEFAULT 0, last_ms INTEGER DEFAULT 0,
    last_error TEXT DEFAULT '', last_check INTEGER DEFAULT 0, ssl_days INTEGER, ssl_checked INTEGER DEFAULT 0,
    changed INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS mon_results (
    id INTEGER PRIMARY KEY, check_id INTEGER, time INTEGER, ok INTEGER, code INTEGER, ms INTEGER, error TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS mon_results_c ON mon_results(check_id, id);
CREATE TABLE IF NOT EXISTS mon_hourly (check_id INTEGER, hour INTEGER, up INTEGER DEFAULT 0, total INTEGER DEFAULT 0,
    PRIMARY KEY (check_id, hour));
CREATE TABLE IF NOT EXISTS mon_alert_log (
    id INTEGER PRIMARY KEY, time INTEGER, metric TEXT, value REAL, threshold REAL, message TEXT, sent TEXT DEFAULT '');
""")

core.add_column("mon_checks", "suspended", "INTEGER DEFAULT 0")

ALERT_DEFAULTS = {"enabled": False, "cpu": 90, "ram": 90, "disk": 90, "load": 0, "duration": 2, "cooldown": 30,
                  "email": "", "webhook": "", "telegram_chat": "", "notify_checks": True,
                  "smtp_host": "", "smtp_port": 587, "smtp_user": "", "smtp_pass": "", "smtp_from": ""}


# --------------------------------------------------------------------------- helpers
def alert_conf():
    try:
        c = json.loads(get_setting("monitor_alerts") or "{}")
    except ValueError:
        c = {}
    return {**ALERT_DEFAULTS, **c}


def syslog(action, detail, user_id=0):
    """Panel log entry from the background thread (no request user)."""
    execute("INSERT INTO logs(time,action,detail,user_id) VALUES(?,?,?,?)", (int(time.time()), action, detail, user_id))


def allowed_hosts(user):
    hosts = set()
    for s in query("SELECT domain, aliases FROM sites WHERE owner_id=?", (user["id"],)):
        hosts.add(s["domain"])
        hosts.update(a for a in (s["aliases"] or "").split() if a)
    return hosts


def clean_url(url, owner):
    url = (url or "").strip()
    check(len(url) <= 500, "URL too long")
    u = urlparse(url)
    check(u.scheme in ("http", "https") and u.hostname, "URL must start with http:// or https://")
    check(not u.username and not u.password, "URLs with credentials are not allowed")
    host = u.hostname.lower()
    check(core.DOMAIN_RE.match(host) or (core.IP_RE.match(host) and core.is_admin()), "Invalid host name")
    if owner:   # customers may only monitor their own websites (also prevents probing internal services)
        hosts = allowed_hosts(owner)
        check(host in hosts, "You can only monitor your own websites: " + (", ".join(sorted(hosts)) or "(no sites yet)"))
    return url


def payload(d, owner):
    name = str(d.get("name") or "").strip()[:80]
    url = clean_url(d.get("url"), owner)
    interval = int(d.get("interval") or 5)
    check(interval in INTERVALS, "Interval must be 1, 5 or 15 minutes")
    expect = int(d.get("expect") or 200)
    check(100 <= expect <= 599, "Expected status must be 100-599")
    timeout = int(d.get("timeout") or 10)
    check(2 <= timeout <= 60, "Timeout must be 2-60 seconds")
    kw = str(d.get("keyword") or "").strip()
    check(len(kw) <= 200 and "\n" not in kw, "Keyword: max 200 characters")
    return {"name": name or urlparse(url).hostname, "url": url, "interval": interval, "expect": expect,
            "timeout": timeout, "keyword": kw}


def get_check(cid):
    return core.own(query("SELECT * FROM mon_checks WHERE id=?", (cid,), one=True), "Check")


def ssl_days(host, port, timeout):
    ctx = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as s:
            cert = s.getpeercert()
    exp = ssl.cert_time_to_seconds(cert["notAfter"])
    return int((exp - time.time()) // 86400)


class _Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 5


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):   # 3xx is returned as the status (raised as HTTPError)
        return None


_opener = urllib.request.build_opener(_Redirects())
# customer checks never follow redirects, so a customer site cannot bounce the probe to internal services
_opener_strict = urllib.request.build_opener(_NoRedirects())


def http_probe(c):
    """Returns (ok, code, ms, error)."""
    t0 = time.time()
    code, err, body = 0, "", b""
    try:
        req = urllib.request.Request(c["url"], headers={"User-Agent": UA, "Accept": "*/*"})
        with (_opener_strict if c.get("owner_id") else _opener).open(req, timeout=c["timeout"]) as r:
            code = r.status
            if c["keyword"]:
                body = r.read(1024 * 1024)
    except urllib.error.HTTPError as e:
        code = e.code
        if c["keyword"]:
            try:
                body = e.read(1024 * 1024)
            except Exception:  # noqa: BLE001
                body = b""
    except urllib.error.URLError as e:
        err = str(e.reason)[:200]
    except (socket.timeout, TimeoutError):
        err = "timed out"
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"[:200]
    ms = int((time.time() - t0) * 1000)
    if err:
        return False, 0, ms, err
    if code != c["expect"]:
        return False, code, ms, f"expected HTTP {c['expect']}, got {code}"
    if c["keyword"] and c["keyword"].encode() not in body:
        return False, code, ms, f"keyword \"{c['keyword']}\" not found"
    return True, code, ms, ""


def synthetic_probe(c):
    rng = random.Random(f"{c['id']}-{int(time.time() // 60)}")
    base = 80 + (c["id"] * 37) % 300
    down = rng.random() < (0.08 if "staging" in c["url"] else 0.015)
    if down:
        return False, rng.choice([0, 502, 503]), rng.randint(3000, 10000), rng.choice(
            ["timed out", "expected HTTP 200, got 502", "expected HTTP 200, got 503"])
    return True, c["expect"], max(20, int(rng.gauss(base, base * 0.25))), ""


def record(c, okv, code, ms, err, when=None):
    now = when or int(time.time())
    execute("INSERT INTO mon_results(check_id,time,ok,code,ms,error) VALUES(?,?,?,?,?,?)",
            (c["id"], now, 1 if okv else 0, code, ms, err))
    execute("INSERT INTO mon_hourly(check_id,hour,up,total) VALUES(?,?,?,1) ON CONFLICT(check_id,hour) "
            "DO UPDATE SET up=up+excluded.up, total=total+1", (c["id"], now // 3600, 1 if okv else 0))
    return now


def prune(cid):
    execute("DELETE FROM mon_results WHERE check_id=? AND id NOT IN "
            "(SELECT id FROM mon_results WHERE check_id=? ORDER BY id DESC LIMIT ?)", (cid, cid, KEEP))
    execute("DELETE FROM mon_hourly WHERE check_id=? AND hour < ?", (cid, int(time.time()) // 3600 - 24 * 31))


def run_check(c):
    c = dict(c)
    okv, code, ms, err = synthetic_probe(c) if c["synthetic"] else http_probe(c)
    now = record(c, okv, code, ms, err)
    sd, sc = c["ssl_days"], c["ssl_checked"]
    if c["url"].startswith("https://") and now - (c["ssl_checked"] or 0) > 3600:
        sc = now
        if c["synthetic"]:
            sd = 20 + (c["id"] * 13) % 70
        else:
            u = urlparse(c["url"])
            try:
                sd = ssl_days(u.hostname, u.port or 443, c["timeout"])
            except Exception:  # noqa: BLE001
                sd = None
    status = "up" if okv else "down"
    changed = c["changed"] if status == c["status"] else now
    execute("UPDATE mon_checks SET status=?, last_code=?, last_ms=?, last_error=?, last_check=?, ssl_days=?, "
            "ssl_checked=?, changed=? WHERE id=?", (status, code, ms, err, now, sd, sc, changed, c["id"]))
    prune(c["id"])
    if c["status"] in ("up", "down") and status != c["status"]:
        msg = f"{c['name']} ({c['url']}) is {'DOWN: ' + err if status == 'down' else 'back UP'}"
        syslog(f"monitor_{status}", msg, c["owner_id"])
        conf = alert_conf()
        if c["owner_id"] == 0 and conf["notify_checks"] and (conf["email"] or conf["webhook"]):
            notify(f"[Uptime] {msg}", conf)
    return {"ok": okv, "code": code, "ms": ms, "error": err}


def uptime(cid, hours):
    since = int(time.time()) // 3600 - hours + 1
    r = query("SELECT SUM(up) up, SUM(total) total FROM mon_hourly WHERE check_id=? AND hour>=?", (cid, since), one=True)
    return round(100.0 * r["up"] / r["total"], 2) if r and r["total"] else None


# --------------------------------------------------------------------------- notifications
def send_email(subject, body, conf):
    to = conf["email"]
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = conf["smtp_from"] or f"eclatpanel@{socket.getfqdn()}"
    msg["To"] = to
    msg.set_content(body)
    if DEMO:
        return "email (demo)"
    if conf["smtp_host"]:
        port = int(conf["smtp_port"] or 587)
        cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
        with cls(conf["smtp_host"], port, timeout=20) as s:
            if port != 465:
                s.starttls(context=ssl.create_default_context())
            if conf["smtp_user"]:
                s.login(conf["smtp_user"], conf["smtp_pass"])
            s.send_message(msg)
    else:
        code, out = core.run(["/usr/sbin/sendmail", "-t", "-oi"], input=msg.as_string(), timeout=30)
        if code != 0:
            raise PanelError("sendmail failed: " + out)
    return "email"


def send_webhook(text, conf):
    url = conf["webhook"]
    data = {"text": text, "content": text}            # Slack/Mattermost use "text", Discord uses "content"
    if conf.get("telegram_chat"):
        data = {"chat_id": conf["telegram_chat"], "text": text}
    if DEMO:
        return "webhook (demo)"
    req = urllib.request.Request(url, data=json.dumps(data).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read(1000)
    return "webhook"


def notify(text, conf, body=None):
    sent, errs = [], []
    if conf["email"]:
        try:
            sent.append(send_email(text, body or text, conf))
        except Exception as e:  # noqa: BLE001
            errs.append(f"email: {e}")
    if conf["webhook"]:
        try:
            sent.append(send_webhook(text, conf))
        except Exception as e:  # noqa: BLE001
            errs.append(f"webhook: {e}")
    if errs:
        syslog("monitor_notify_failed", "; ".join(errs)[:500])
    return sent, errs


# --------------------------------------------------------------------------- resource alerts
_breach = {}      # metric -> consecutive breaching samples
_last_alert = {}  # metric -> time of last alert


def sample():
    try:
        load = os.getloadavg()[0]
    except (AttributeError, OSError):
        load = 0.0
    try:
        disk = psutil.disk_usage("/" if not DEMO else os.path.abspath(os.sep)).percent
    except OSError:
        disk = 0.0
    return {"cpu": psutil.cpu_percent(interval=None), "ram": psutil.virtual_memory().percent, "disk": disk,
            "load": round(load, 2), "cores": psutil.cpu_count() or 1}


def check_resources():
    conf = alert_conf()
    if not conf["enabled"]:
        _breach.clear()
        return
    s = sample()
    for metric, label, unit in (("cpu", "CPU usage", "%"), ("ram", "Memory usage", "%"), ("disk", "Disk usage", "%"),
                                ("load", "Load average (1m)", "")):
        thr = float(conf.get(metric) or 0)
        if thr <= 0:
            continue
        if s[metric] >= thr:
            _breach[metric] = _breach.get(metric, 0) + 1
        else:
            _breach[metric] = 0
            continue
        if _breach[metric] < max(1, int(conf["duration"])):
            continue
        if time.time() - _last_alert.get(metric, 0) < int(conf["cooldown"]) * 60:
            continue
        _last_alert[metric] = time.time()
        host = socket.gethostname()
        msg = f"[{host}] {label} is {s[metric]}{unit} (threshold {thr:g}{unit})"
        sent, errs = notify(msg, conf, msg + f"\n\nCPU {s['cpu']}% | RAM {s['ram']}% | Disk {s['disk']}% | Load {s['load']}"
                                           f"\nSent by {core.PANEL_NAME}.")
        execute("INSERT INTO mon_alert_log(time,metric,value,threshold,message,sent) VALUES(?,?,?,?,?,?)",
                (int(time.time()), metric, s[metric], thr, msg, ", ".join(sent) + (" | failed: " + "; ".join(errs) if errs else "")))
        execute("DELETE FROM mon_alert_log WHERE id NOT IN (SELECT id FROM mon_alert_log ORDER BY id DESC LIMIT 500)")
        syslog("resource_alert", msg)


# --------------------------------------------------------------------------- background worker
_started = False
_lock = threading.Lock()
_running = set()


def _tick(pool):
    now = int(time.time())
    for c in query("SELECT * FROM mon_checks WHERE enabled=1 AND suspended=0"):
        if c["id"] in _running or now - (c["last_check"] or 0) < c["interval"] * 60 - 5:
            continue
        _running.add(c["id"])

        def job(c=c):
            try:
                run_check(c)
            except Exception:  # noqa: BLE001
                core.log.exception("monitor check %s failed", c["id"])
            finally:
                _running.discard(c["id"])
        pool.submit(job)


def _loop():
    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="eclat-mon")
    last_res = 0
    time.sleep(5)
    while True:
        try:
            _tick(pool)
            if time.time() - last_res >= 60:
                last_res = time.time()
                check_resources()
        except Exception:  # noqa: BLE001
            core.log.exception("monitor loop error")
        time.sleep(15)


def start():
    global _started
    with _lock:
        if _started or os.environ.get("ECLAT_NO_MONITOR") == "1":
            return
        _started = True
    threading.Thread(target=_loop, name="eclat-monitor", daemon=True).start()


def seed_demo():
    if not DEMO or query("SELECT id FROM mon_checks LIMIT 1", one=True):
        return
    now = int(time.time())
    for owner, name, url, iv in ((0, "example.com", "https://example.com/", 1), (0, "App API health", "https://app.example.com/health", 5),
                                 (0, "Staging", "https://staging.example.com/", 15), (2, "acme.test", "https://acme.test/", 5)):
        if owner and not core.user_by_id(owner):
            continue
        cid = execute("INSERT INTO mon_checks(owner_id,name,url,interval,expect,timeout,synthetic,status,created) "
                      "VALUES(?,?,?,?,200,10,1,'up',?)", (owner, name, url, iv, now))
        c = query("SELECT * FROM mon_checks WHERE id=?", (cid,), one=True)
        # back-fill a week of hourly stats and the most recent results for the charts
        rng = random.Random(cid)
        for h in range(7 * 24):
            total = 60 // iv
            down = 0 if rng.random() > 0.04 else rng.randint(1, max(1, total // 4))
            execute("INSERT OR REPLACE INTO mon_hourly(check_id,hour,up,total) VALUES(?,?,?,?)",
                    (cid, now // 3600 - h, total - down, total))
        base = 80 + (cid * 37) % 300
        with core.db() as dbc:
            dbc.executemany("INSERT INTO mon_results(check_id,time,ok,code,ms,error) VALUES(?,?,?,?,?,?)",
                            [(cid, now - (120 - i) * iv * 60, 0 if rng.random() < 0.02 else 1, 200,
                              max(20, int(rng.gauss(base, base * 0.25))), "") for i in range(120)])
        execute("UPDATE mon_checks SET last_check=?, last_ms=?, last_code=200, ssl_days=?, ssl_checked=?, changed=? WHERE id=?",
                (now - 30, base, 20 + (cid * 13) % 70, now, now - 3 * 86400, cid))
        del c


try:
    seed_demo()
except Exception:  # noqa: BLE001
    core.log.exception("monitor demo seed failed")
start()


# --------------------------------------------------------------------------- routes: checks
def with_stats(c, n=60):
    rs = query("SELECT time, ok, ms, code FROM mon_results WHERE check_id=? ORDER BY id DESC LIMIT ?", (c["id"], n))
    c["recent"] = rs[::-1]
    c["uptime24"], c["uptime7"] = uptime(c["id"], 24), uptime(c["id"], 24 * 7)
    oks = [r["ms"] for r in rs if r["ok"]]
    c["avg_ms"] = int(sum(oks) / len(oks)) if oks else None
    return c


@bp.get("/")
def list_checks():
    where, args = core.scope("c.owner_id")
    rows = query(f"SELECT c.*, COALESCE(u.username,'') AS owner FROM mon_checks c LEFT JOIN users u ON u.id=c.owner_id "
                 f"WHERE {where} ORDER BY c.id", args)
    rows = [with_stats(r) for r in rows]
    hosts = None if core.is_admin() else sorted(allowed_hosts(core.me()))
    return ok({"checks": rows, "hosts": hosts, "admin": core.is_admin(), "intervals": INTERVALS})


@bp.post("/")
def add_check():
    d = core.json_body(request)
    owner = core.owner_for_new(d)
    p = payload(d, owner)
    if owner:
        n = query("SELECT COUNT(*) n FROM mon_checks WHERE owner_id=?", (owner["id"],), one=True)["n"]
        check(n < MAX_CUSTOMER_CHECKS, f"Up to {MAX_CUSTOMER_CHECKS} checks per account")
    cid = execute("INSERT INTO mon_checks(owner_id,name,url,interval,expect,keyword,timeout,enabled,synthetic,created) "
                  "VALUES(?,?,?,?,?,?,?,1,0,?)", (owner["id"] if owner else 0, p["name"], p["url"], p["interval"],
                                                  p["expect"], p["keyword"], p["timeout"], int(time.time())))
    oplog("monitor_add", p["url"])
    return ok({"id": cid}, "Check added - first result within a minute")


@bp.post("/<int:cid>/update")
def update_check(cid):
    c = get_check(cid)
    owner = core.user_by_id(c["owner_id"]) if c["owner_id"] else None
    p = payload(core.json_body(request), owner if owner and owner["role"] == "customer" else None)
    execute("UPDATE mon_checks SET name=?, url=?, interval=?, expect=?, keyword=?, timeout=?, synthetic=0, ssl_checked=0 "
            "WHERE id=?", (p["name"], p["url"], p["interval"], p["expect"], p["keyword"], p["timeout"], cid))
    return ok(msg="Check updated")


@bp.post("/<int:cid>/toggle")
def toggle_check(cid):
    get_check(cid)
    execute("UPDATE mon_checks SET enabled=1-enabled WHERE id=?", (cid,))
    return ok(msg="Updated")


@bp.post("/<int:cid>/delete")
def delete_check(cid):
    c = get_check(cid)
    execute("DELETE FROM mon_results WHERE check_id=?", (cid,))
    execute("DELETE FROM mon_hourly WHERE check_id=?", (cid,))
    execute("DELETE FROM mon_checks WHERE id=?", (cid,))
    oplog("monitor_delete", c["url"])
    return ok(msg="Check deleted")


@bp.post("/<int:cid>/run")
def run_now(cid):
    c = get_check(cid)
    check(cid not in _running, "A check is already running")
    _running.add(cid)
    try:
        r = run_check(c)
    finally:
        _running.discard(cid)
    return ok(r, "Up" if r["ok"] else f"Down: {r['error']}")


@bp.get("/<int:cid>/history")
def history(cid):
    c = with_stats(get_check(cid), KEEP)
    c["hourly"] = query("SELECT hour, up, total FROM mon_hourly WHERE check_id=? AND hour>=? ORDER BY hour",
                        (cid, int(time.time()) // 3600 - 24 * 7 + 1))
    c["incidents"] = query("SELECT time, code, ms, error FROM mon_results WHERE check_id=? AND ok=0 ORDER BY id DESC LIMIT 50", (cid,))
    return ok(c)


# --------------------------------------------------------------------------- routes: alerts (admin)
def public_conf(c):
    c = dict(c)
    c["smtp_pass"] = "********" if c.get("smtp_pass") else ""
    return c


@bp.get("/alerts")
def alerts_get():
    core.admin_only()
    return ok({"settings": public_conf(alert_conf()), "current": sample(),
               "log": query("SELECT * FROM mon_alert_log ORDER BY id DESC LIMIT 100")})


@bp.post("/alerts")
def alerts_save():
    core.admin_only()
    d = core.json_body(request)
    c = alert_conf()
    c["enabled"] = bool(d.get("enabled"))
    c["notify_checks"] = bool(d.get("notify_checks"))
    for k, lo, hi in (("cpu", 0, 100), ("ram", 0, 100), ("disk", 0, 100), ("load", 0, 1000), ("duration", 1, 30),
                      ("cooldown", 1, 1440)):
        if k in d and str(d[k]).strip() != "":
            v = float(d[k])
            check(lo <= v <= hi, f"{k}: must be between {lo} and {hi}")
            c[k] = v if k == "load" else int(v)
    email = str(d.get("email", c["email"]) or "").strip()
    check(not email or (EMAIL_RE.match(email) and len(email) < 200), "Invalid email address")
    c["email"] = email
    hook = str(d.get("webhook", c["webhook"]) or "").strip()
    if hook:
        u = urlparse(hook)
        check(u.scheme == "https" and u.hostname and core.DOMAIN_RE.match(u.hostname.lower()) and len(hook) < 500,
              "Webhook URL must be an https:// URL with a public host name")
    c["webhook"] = hook
    tg = str(d.get("telegram_chat", c["telegram_chat"]) or "").strip()
    check(not tg or re.match(r"^-?\d{1,20}$|^@[A-Za-z0-9_]{4,64}$", tg), "Telegram chat id: a number or @channel")
    c["telegram_chat"] = tg
    host = str(d.get("smtp_host", c["smtp_host"]) or "").strip().lower()
    check(not host or core.DOMAIN_RE.match(host) or core.IP_RE.match(host) or host == "localhost", "Invalid SMTP host")
    c["smtp_host"] = host
    c["smtp_port"] = int(d.get("smtp_port") or c["smtp_port"] or 587)
    check(1 <= c["smtp_port"] <= 65535, "Invalid SMTP port")
    c["smtp_user"] = str(d.get("smtp_user", c["smtp_user"]) or "").strip()[:200]
    if d.get("smtp_pass") and d["smtp_pass"] != "********":
        c["smtp_pass"] = str(d["smtp_pass"])[:200]
    frm = str(d.get("smtp_from", c["smtp_from"]) or "").strip()
    check(not frm or EMAIL_RE.match(frm), "Invalid From address")
    c["smtp_from"] = frm
    set_setting("monitor_alerts", json.dumps(c))
    oplog("monitor_alerts", "enabled" if c["enabled"] else "disabled")
    return ok(msg="Alert settings saved")


@bp.post("/alerts/test")
def alerts_test():
    core.admin_only()
    conf = alert_conf()
    check(conf["email"] or conf["webhook"], "Add an email address or webhook URL first")
    sent, errs = notify(f"[{socket.gethostname()}] Test alert from {core.PANEL_NAME}", conf)
    check(not errs, "; ".join(errs))
    return ok(msg="Test notification sent: " + ", ".join(sent))


@bp.post("/alerts/log/clear")
def alerts_clear():
    core.admin_only()
    execute("DELETE FROM mon_alert_log")
    return ok(msg="Alert log cleared")


# --------------------------------------------------------------------------- account hooks
def on_customer_suspend(uid, on):
    """Suspended customers' checks pause; their own enabled/paused choice is kept for unsuspend."""
    execute("UPDATE mon_checks SET suspended=? WHERE owner_id=?", (1 if on else 0, uid))


def on_customer_delete(uid):
    for c in query("SELECT id FROM mon_checks WHERE owner_id=?", (uid,)):
        execute("DELETE FROM mon_results WHERE check_id=?", (c["id"],))
        execute("DELETE FROM mon_hourly WHERE check_id=?", (c["id"],))
    execute("DELETE FROM mon_checks WHERE owner_id=?", (uid,))
