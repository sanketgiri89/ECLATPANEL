"""Security Center: Fail2ban manager, malware scanner (ClamAV + PHP webshell heuristics),
SSH login history with one-click IP blocking, and a server security checklist."""
import os
import re
import json
import time
import random
import shutil
import subprocess

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting, set_setting

bp = Blueprint("secext", __name__, url_prefix="/api/secext")
ADMIN_ONLY = True

JAIL_FILE = (os.path.join(core.SERVER_DIR, "fail2ban", "jail.d", "eclat.local") if DEMO
             else "/etc/fail2ban/jail.d/eclat.local")
QUARANTINE = os.path.join(core.SERVER_DIR, "quarantine")
AUTO_UPG = "/etc/apt/apt.conf.d/20auto-upgrades"
IPV4_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
IP_ONLY_RE = re.compile(r"^(\d{1,3}(\.\d{1,3}){3}|[0-9a-fA-F:]{2,39})$")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS sec_scans (
    id INTEGER PRIMARY KEY, engine TEXT, target TEXT, status TEXT DEFAULT 'running', task_id INTEGER DEFAULT 0,
    files INTEGER DEFAULT 0, findings TEXT DEFAULT '[]', created INTEGER, finished INTEGER DEFAULT 0);
""")

# --------------------------------------------------------------------------- fail2ban
# name -> (label, defaults{maxretry,bantime,findtime}, extra jail lines)
JAILS = {
    "sshd": ("SSH brute force", {"maxretry": 5, "bantime": 3600, "findtime": 600}, []),
    "nginx-http-auth": ("Nginx basic-auth failures", {"maxretry": 5, "bantime": 3600, "findtime": 600},
                        [f"logpath = {core.WWW_LOGS}/*.error.log"]),
    "nginx-botsearch": ("Nginx vulnerability scanners", {"maxretry": 10, "bantime": 86400, "findtime": 600},
                        [f"logpath = {core.WWW_LOGS}/*.error.log"]),
    "postfix": ("Postfix SMTP abuse", {"maxretry": 5, "bantime": 3600, "findtime": 600}, ["mode = more"]),
    "dovecot": ("Dovecot IMAP/POP3 login failures", {"maxretry": 5, "bantime": 3600, "findtime": 600}, []),
    "pure-ftpd": ("Pure-FTPd login failures", {"maxretry": 5, "bantime": 3600, "findtime": 600}, []),
}
# The panel records failed logins only in its SQLite log (no log file), so there is no "eclatpanel" jail.

_demo_f2b = {"installed": True, "running": True,
             "banned": {"sshd": ["45.155.205.233", "193.32.162.81", "218.92.0.112"],
                        "nginx-botsearch": ["185.220.101.4"], "postfix": ["141.98.11.20"]}}


def f2b_installed():
    return _demo_f2b["installed"] if DEMO else core.which("fail2ban-client")


def f2b_running():
    if DEMO:
        return _demo_f2b["running"]
    code, out = core.run(["systemctl", "is-active", "fail2ban"])
    return out.strip() == "active"


def jail_conf():
    try:
        conf = json.loads(get_setting("secext_jails") or "{}")
    except ValueError:
        conf = {}
    out = {}
    for name, (_, dflt, _) in JAILS.items():
        c = conf.get(name) or {}
        out[name] = {"enabled": bool(c.get("enabled", name == "sshd")),
                     **{k: int(c.get(k, v)) for k, v in dflt.items()}}
    return out


def write_jails(conf):
    lines = ["# Managed by Eclatrecon Panel (Security Center) - changes here are overwritten", ""]
    for name, c in conf.items():
        lines.append(f"[{name}]")
        lines.append(f"enabled = {'true' if c['enabled'] else 'false'}")
        lines += [f"maxretry = {c['maxretry']}", f"bantime = {c['bantime']}", f"findtime = {c['findtime']}"]
        lines += JAILS[name][2]
        if name == "sshd" and not DEMO and not os.path.exists("/var/log/auth.log"):
            lines.append("backend = systemd")   # Debian 12+ logs sshd only to the journal
        lines.append("")
    core.write_file(JAIL_FILE, "\n".join(lines), 0o644)


def jail_banned(name):
    if DEMO:
        return list(_demo_f2b["banned"].get(name, []))
    code, out = core.run(["fail2ban-client", "status", name])
    if code != 0:
        return None
    m = re.search(r"Banned IP list:\s*(.*)", out)
    return m.group(1).split() if m else []


def active_jails():
    if DEMO:
        return {n for n, c in jail_conf().items() if c["enabled"]}
    code, out = core.run(["fail2ban-client", "status"])
    m = re.search(r"Jail list:\s*(.*)", out) if code == 0 else None
    return {j.strip() for j in m.group(1).split(",") if j.strip()} if m else set()


def check_jail(name):
    check(name in JAILS, "Unknown jail")
    return name


def check_ip(ip):
    ip = (ip or "").strip()
    check(IP_ONLY_RE.match(ip), "Invalid IP address")
    if IPV4_RE.match(ip):
        check(all(0 <= int(p) <= 255 for p in ip.split(".")), "Invalid IP address")
    return ip


@bp.get("/fail2ban")
def f2b_status():
    inst = bool(f2b_installed())
    running = inst and f2b_running()
    conf, act = jail_conf(), (active_jails() if running else set())
    jails = []
    for name, (label, _, _) in JAILS.items():
        banned = jail_banned(name) if name in act else []
        jails.append({"name": name, "label": label, **conf[name], "active": name in act, "banned": banned or []})
    return ok({"installed": inst, "running": running, "jails": jails, "file": JAIL_FILE})


@bp.post("/fail2ban/jail")
def f2b_jail():
    core.admin_only()
    d = core.json_body(request)
    name = check_jail(d.get("name"))
    conf = jail_conf()
    c = conf[name]
    if "enabled" in d:
        c["enabled"] = bool(d["enabled"])
    for k, lo, hi in (("maxretry", 1, 100), ("bantime", 60, 31536000), ("findtime", 60, 604800)):
        if d.get(k) not in (None, ""):
            v = int(d[k])
            check(lo <= v <= hi, f"{k} must be between {lo} and {hi}")
            c[k] = v
    set_setting("secext_jails", json.dumps(conf))
    write_jails(conf)
    if not DEMO and f2b_installed():
        code, out = core.run(["fail2ban-client", "reload"])
        if code != 0:
            raise PanelError("Fail2ban reload failed: " + out)
    oplog("f2b_jail", f"{name} enabled={c['enabled']} maxretry={c['maxretry']} bantime={c['bantime']}")
    return ok(msg=f"Jail {name} {'enabled' if c['enabled'] else 'disabled'}")


@bp.post("/fail2ban/unban")
def f2b_unban():
    core.admin_only()
    d = core.json_body(request)
    name, ip = check_jail(d.get("jail")), check_ip(d.get("ip"))
    if DEMO:
        lst = _demo_f2b["banned"].get(name, [])
        if ip in lst:
            lst.remove(ip)
    else:
        core.must(["fail2ban-client", "set", name, "unbanip", ip])
    oplog("f2b_unban", f"{ip} ({name})")
    return ok(msg=f"{ip} unbanned")


@bp.post("/fail2ban/ban")
def f2b_ban():
    core.admin_only()
    d = core.json_body(request)
    name, ip = check_jail(d.get("jail") or "sshd"), check_ip(d.get("ip"))
    check(ip != client_ip(), "Refusing to ban your own IP address")
    if DEMO:
        _demo_f2b["banned"].setdefault(name, [])
        if ip not in _demo_f2b["banned"][name]:
            _demo_f2b["banned"][name].append(ip)
    else:
        core.must(["fail2ban-client", "set", name, "banip", ip])
    oplog("f2b_ban", f"{ip} ({name})")
    return ok(msg=f"{ip} banned in {name}")


@bp.post("/fail2ban/install")
def f2b_install():
    core.admin_only()
    from modules import appstore
    app = appstore.BY_KEY["fail2ban"]
    conf = jail_conf()

    def write_conf(log):
        write_jails(conf)
        log(f"wrote {JAIL_FILE}")
    steps = list(app["install"]) + [write_conf] + ([] if DEMO else ["fail2ban-client reload || systemctl restart fail2ban"])
    if DEMO:
        _demo_f2b.update(installed=True, running=True)
        appstore._demo_installed.add("fail2ban")
    tid = core.start_task(f"Install {app['name']}", steps)
    oplog("app_install", app["name"])
    return ok({"task": tid}, "Install started")


@bp.post("/fail2ban/service")
def f2b_service():
    core.admin_only()
    act = core.json_body(request).get("action")
    check(act in ("start", "stop", "restart"), "Invalid action")
    if DEMO:
        _demo_f2b["running"] = act != "stop"
    else:
        core.must(["systemctl", act, "fail2ban"])
    oplog("f2b_" + act)
    return ok(msg=f"Fail2ban {act}ed" if act != "stop" else "Fail2ban stopped")


# --------------------------------------------------------------------------- malware scanner
PHP_EXT = (".php", ".phtml", ".php3", ".php4", ".php5", ".php7", ".phar", ".inc", ".suspected")
SKIP_DIRS = {".git", "node_modules", ".svn", ".cache"}
SIGS = [
    ("eval(base64_decode)", re.compile(rb"eval\s*\(\s*(base64_decode|gzinflate|gzuncompress|str_rot13|strrev|gzdecode)\s*\(", re.I)),
    ("gzinflate(base64_decode)", re.compile(rb"(gzinflate|gzuncompress|gzdecode)\s*\(\s*base64_decode\s*\(", re.I)),
    ("eval of request data", re.compile(rb"eval\s*\(\s*\$_(POST|GET|REQUEST|COOKIE|SERVER)", re.I)),
    ("assert of request data", re.compile(rb"assert\s*\(\s*\$_(POST|GET|REQUEST|COOKIE)", re.I)),
    ("preg_replace /e", re.compile(rb"preg_replace\s*\(\s*['\"](.).{0,200}?\1[imsxuU]*e[imsxuU]*['\"]\s*,", re.I | re.S)),
    ("shell exec of request data", re.compile(rb"(system|shell_exec|passthru|exec|popen|proc_open|pcntl_exec)\s*\(\s*\$_(POST|GET|REQUEST|COOKIE)", re.I)),
    ("variable function from request", re.compile(rb"\$_(POST|GET|REQUEST|COOKIE)\s*\[[^\]]{1,40}\]\s*\(\s*\$_(POST|GET|REQUEST|COOKIE)", re.I)),
    ("create_function", re.compile(rb"create_function\s*\(\s*['\"]{2}", re.I)),
    ("known webshell", re.compile(rb"(FilesMan|c99shell|r57shell|b374k|WSO\s+\d|IndoXploit|Mr\.?\s?Spongebob|AnonymousFox)", re.I)),
    ("long encoded payload", re.compile(rb"['\"][A-Za-z0-9+/=]{2000,}['\"]")),
    ("hex-escaped code", re.compile(rb"(\\x[0-9a-fA-F]{2}){40,}")),
]


def site_roots(target):
    sites = query("SELECT id, domain, root FROM sites ORDER BY domain")
    if target in ("", "all", None):
        return [(s["domain"], s["root"]) for s in sites]
    s = query("SELECT id, domain, root FROM sites WHERE id=?", (int(target),), one=True)
    check(s, "Site not found")
    return [(s["domain"], s["root"])]


def heuristic_file(path):
    hits = []
    try:
        if os.path.getsize(path) > 3 * 1024 * 1024:
            return hits
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return hits
    for label, rx in SIGS:
        if rx.search(data):
            hits.append(label)
    norm = path.replace("\\", "/")
    if "/wp-content/uploads/" in norm and norm.lower().endswith(PHP_EXT):
        hits.append("PHP file in uploads folder")
    return hits


def demo_findings(roots):
    if not roots:
        return []
    dom, root = roots[0]
    return [{"path": os.path.join(root, "wp-content", "uploads", "2026", "11", "cache.php"), "sig": "eval(base64_decode), PHP file in uploads folder", "engine": "heuristic"},
            {"path": os.path.join(root, "wp-includes", "class-wp-xmlrpc.bak.php"), "sig": "Php.Webshell.WSO-1 (ClamAV)", "engine": "clamav"},
            {"path": os.path.join(root, "tmp", "x.php"), "sig": "shell exec of request data", "engine": "heuristic"}]


def finish_scan(sid, files, findings, status="done"):
    execute("UPDATE sec_scans SET status=?, files=?, findings=?, finished=? WHERE id=?",
            (status, files, json.dumps(findings), int(time.time()), sid))


@bp.get("/malware")
def malware_overview():
    scans = query("SELECT id, engine, target, status, task_id, files, created, finished, findings FROM sec_scans "
                  "ORDER BY id DESC LIMIT 20")
    for s in scans:
        f = json.loads(s.pop("findings") or "[]")
        s["infected"] = sum(1 for x in f if x.get("state", "found") == "found")
    q = []
    if os.path.isdir(QUARANTINE):
        for n in sorted(os.listdir(QUARANTINE), reverse=True):
            if n.endswith(".meta"):
                meta = json.loads(core.read_file(os.path.join(QUARANTINE, n)) or "{}")
                q.append({"id": n[:-5], **meta})
    return ok({"clamav": bool(DEMO or core.which("clamscan")),
               "sites": query("SELECT id, domain FROM sites ORDER BY domain"),
               "scans": scans, "quarantine": q[:100]})


@bp.get("/malware/<int:sid>")
def malware_scan(sid):
    s = query("SELECT * FROM sec_scans WHERE id=?", (sid,), one=True)
    check(s, "Scan not found")
    s["findings"] = json.loads(s["findings"] or "[]")
    return ok(s)


@bp.post("/malware/scan")
def malware_start():
    core.admin_only()
    d = core.json_body(request)
    engine = d.get("engine", "heuristic")
    check(engine in ("heuristic", "clamav"), "Unknown scan engine")
    roots = site_roots(str(d.get("site") or "all"))
    check(roots, "No websites to scan")
    if engine == "clamav":
        check(DEMO or core.which("clamscan"), "ClamAV is not installed - install it from the App Store")
    label = "all websites" if len(roots) > 1 or str(d.get("site") or "all") == "all" else roots[0][0]
    sid = execute("INSERT INTO sec_scans(engine,target,status,created) VALUES(?,?,?,?)",
                  (engine, label, "running", int(time.time())))

    def heuristic(log):
        n, found = 0, []
        for dom, root in roots:
            log(f"scanning {dom}: {root}")
            for base, dirs, files in os.walk(root):
                dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
                for fn in files:
                    if not fn.lower().endswith(PHP_EXT):
                        continue
                    p = os.path.join(base, fn)
                    n += 1
                    hits = heuristic_file(p)
                    if hits:
                        found.append({"path": p, "sig": ", ".join(hits), "engine": "heuristic"})
                        log(f"SUSPICIOUS {p}: {', '.join(hits)}")
        if DEMO and not found:
            found = [x for x in demo_findings(roots) if x["engine"] == "heuristic"]
            for x in found:
                log(f"SUSPICIOUS {x['path']}: {x['sig']} [demo sample]")
        log(f"{n} PHP files checked, {len(found)} suspicious")
        finish_scan(sid, n, found)

    def clam(log):
        found, n = [], 0
        if DEMO:
            time.sleep(0.5)
            found = [{**x, "sig": x["sig"]} for x in demo_findings(roots)]
            n = random.randint(800, 4000)
            for x in found:
                log(f"{x['path']}: {x['sig']} FOUND")
            log(f"Scanned files: {n}\nInfected files: {len(found)} [demo]")
            finish_scan(sid, n, found)
            return
        cmd = ["clamscan", "-ri", "--no-summary"]
        for x in SKIP_DIRS:
            cmd.append(f"--exclude-dir=/{re.escape(x)}/")
        cmd += ["--max-filesize=50M", "--max-scansize=200M"] + [r for _, r in roots]
        log("$ " + " ".join(cmd))
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout:
            line = line.rstrip("\n")
            log(line)
            m = re.match(r"^(.*): (.+) FOUND$", line)
            if m:
                found.append({"path": m.group(1), "sig": m.group(2) + " (ClamAV)", "engine": "clamav"})
        rc = p.wait()   # 0 = clean, 1 = infected, 2 = error
        finish_scan(sid, n, found, "done" if rc in (0, 1) else "failed")
        if rc not in (0, 1):
            raise PanelError(f"clamscan exited with code {rc}")
        log(f"{len(found)} infected file(s)")

    tid = core.start_task(f"Malware scan ({'ClamAV' if engine == 'clamav' else 'heuristic'}): {label}",
                          [clam if engine == "clamav" else heuristic])
    execute("UPDATE sec_scans SET task_id=? WHERE id=?", (tid, sid))
    oplog("malware_scan", f"{engine} {label}")
    return ok({"task": tid, "scan": sid}, "Scan started")


def inside_site(path):
    real = os.path.realpath(path)
    for s in query("SELECT root FROM sites"):
        root = os.path.realpath(s["root"])
        if real.startswith(root.rstrip(os.sep) + os.sep):
            return real
    raise PanelError("File is not inside a website folder")


@bp.post("/malware/action")
def malware_action():
    core.admin_only()
    d = core.json_body(request)
    s = query("SELECT * FROM sec_scans WHERE id=?", (int(d.get("scan") or 0),), one=True)
    check(s, "Scan not found")
    act = d.get("action")
    check(act in ("quarantine", "delete", "ignore"), "Invalid action")
    findings = json.loads(s["findings"] or "[]")
    item = next((x for x in findings if x["path"] == d.get("path")), None)
    check(item, "That file is not in this scan's results")   # only act on paths the scanner reported
    check(item.get("state", "found") == "found", "Already handled")
    path = item["path"]
    if act != "ignore" and os.path.exists(path):
        real = inside_site(path)
        if act == "quarantine":
            os.makedirs(QUARANTINE, exist_ok=True)
            qid = f"{int(time.time())}_{random.randint(1000, 9999)}"
            shutil.move(real, os.path.join(QUARANTINE, qid + ".bin"))
            if not DEMO:
                os.chmod(os.path.join(QUARANTINE, qid + ".bin"), 0o000)
            core.write_file(os.path.join(QUARANTINE, qid + ".meta"),
                            json.dumps({"path": real, "sig": item["sig"], "time": int(time.time())}))
        else:
            os.remove(real)
    elif act == "quarantine":   # file already gone (or demo sample): still record it
        os.makedirs(QUARANTINE, exist_ok=True)
        qid = f"{int(time.time())}_{random.randint(1000, 9999)}"
        core.write_file(os.path.join(QUARANTINE, qid + ".meta"),
                        json.dumps({"path": path, "sig": item["sig"], "time": int(time.time()), "missing": True}))
    item["state"] = {"quarantine": "quarantined", "delete": "deleted", "ignore": "ignored"}[act]
    execute("UPDATE sec_scans SET findings=? WHERE id=?", (json.dumps(findings), s["id"]))
    oplog("malware_" + act, path)
    return ok(msg=f"File {item['state']}")


QID_RE = re.compile(r"^\d{9,11}_\d{4}$")


@bp.post("/malware/quarantine/<qid>/<action>")
def quarantine_action(qid, action):
    core.admin_only()
    check(QID_RE.match(qid), "Invalid quarantine id")
    check(action in ("restore", "delete"), "Invalid action")
    meta_p, bin_p = os.path.join(QUARANTINE, qid + ".meta"), os.path.join(QUARANTINE, qid + ".bin")
    check(os.path.exists(meta_p), "Quarantine item not found")
    meta = json.loads(core.read_file(meta_p) or "{}")
    if action == "restore":
        check(os.path.exists(bin_p), "The quarantined file content is missing")
        check(not os.path.exists(meta["path"]), "A file already exists at the original location")
        dest = meta["path"]
        inside_site(os.path.dirname(dest) + os.sep + "x")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(bin_p, dest)
        if not DEMO:
            os.chmod(dest, 0o644)
    elif os.path.exists(bin_p):
        os.remove(bin_p)
    os.remove(meta_p)
    oplog("quarantine_" + action, meta.get("path", qid))
    return ok(msg="Restored" if action == "restore" else "Deleted")


# --------------------------------------------------------------------------- SSH login history
ACCEPT_RE = re.compile(r"^(\w{3}\s+\d+\s[\d:]{8}|\S+T[\d:.+-]+)\s.*Accepted (\w+) for (\S+) from (\S+) port")
FAIL_RE = re.compile(r"^(\w{3}\s+\d+\s[\d:]{8}|\S+T[\d:.+-]+)\s.*Failed (?:password|publickey) .*?"
                     r"(?:for (?:invalid user )?(\S+) |user (\S+) )?from (\S+)")


def client_ip():
    return request.headers.get("X-Real-IP") or request.remote_addr or ""


def demo_logins():
    now = int(time.time())
    succ = [{"user": "root", "ip": "103.21.58.14", "time": now - 600, "tty": "pts/0", "method": "publickey", "still": True},
            {"user": "root", "ip": "103.21.58.14", "time": now - 86400, "tty": "pts/1", "method": "publickey", "still": False},
            {"user": "deploy", "ip": "49.36.112.7", "time": now - 2 * 86400, "tty": "pts/0", "method": "password", "still": False},
            {"user": "root", "ip": "103.21.58.14", "time": now - 5 * 86400, "tty": "pts/0", "method": "publickey", "still": False}]
    failed = [{"ip": "218.92.0.112", "count": 1843, "users": ["root", "admin"], "last": now - 40},
              {"ip": "45.155.205.233", "count": 612, "users": ["root", "ubuntu", "test"], "last": now - 300},
              {"ip": "193.32.162.81", "count": 227, "users": ["oracle", "postgres", "git"], "last": now - 3600},
              {"ip": "61.177.172.140", "count": 95, "users": ["root"], "last": now - 7200},
              {"ip": "180.101.88.240", "count": 14, "users": ["admin"], "last": now - 86400}]
    return succ, failed


def parse_time(stamp):
    for fmt in ("%b %d %H:%M:%S %Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            s = stamp if fmt.startswith("%Y") else f"{stamp} {time.localtime().tm_year}"
            return int(time.mktime(time.strptime(s[:19] if fmt.startswith("%Y") else " ".join(s.split()), fmt)))
        except ValueError:
            continue
    return 0


def auth_lines(n=20000):
    if os.path.exists("/var/log/auth.log"):
        return core.tail("/var/log/auth.log", n).splitlines()
    code, out = core.run(["journalctl", "-u", "ssh", "-u", "sshd", "--no-pager", "-o", "short-iso", "-n", str(n)])
    return out.splitlines() if code == 0 else []


@bp.get("/ssh-logins")
def ssh_logins():
    blocked = {r["source"] for r in query("SELECT source FROM fw_rules WHERE action='deny' AND source<>''")}
    if DEMO:
        succ, failed = demo_logins()
    else:
        succ, failed = [], {}
        code, out = core.run(["last", "-n", "50", "-i", "-F", "-w"])
        if code == 0:
            for line in out.splitlines():
                p = line.split()
                if len(p) < 9 or p[0] in ("reboot", "wtmp", "shutdown") or not p[1].startswith(("pts", "tty")):
                    continue
                t = 0
                try:
                    t = int(time.mktime(time.strptime(" ".join(p[3:8]), "%a %b %d %H:%M:%S %Y")))
                except ValueError:
                    pass
                succ.append({"user": p[0], "tty": p[1], "ip": p[2], "time": t, "method": "",
                             "still": "still logged in" in line})
        lines = auth_lines()
        if not succ:
            for line in lines:
                m = ACCEPT_RE.match(line)
                if m:
                    succ.append({"user": m.group(3), "ip": m.group(4), "time": parse_time(m.group(1)),
                                 "method": m.group(2), "tty": "", "still": False})
            succ = succ[::-1][:50]
        for line in lines:
            m = FAIL_RE.match(line)
            if not m or not IP_ONLY_RE.match(m.group(4) or ""):
                continue
            ip, user = m.group(4), m.group(2) or m.group(3) or ""
            r = failed.setdefault(ip, {"ip": ip, "count": 0, "users": [], "last": 0})
            r["count"] += 1
            r["last"] = max(r["last"], parse_time(m.group(1)))
            if user and user not in r["users"] and len(r["users"]) < 8:
                r["users"].append(user)
        failed = sorted(failed.values(), key=lambda x: -x["count"])[:100]
    banned = set()
    if f2b_installed() and f2b_running():
        for j in active_jails():
            if j in JAILS:
                banned.update(jail_banned(j) or [])
    for f in failed:
        f["blocked"] = f["ip"] in blocked
        f["banned"] = f["ip"] in banned
    return ok({"success": succ, "failed": failed, "you": client_ip()})


@bp.post("/block-ip")
def block_ip():
    """Deny an IP in UFW using the firewall module's own rule format (shows up on the Firewall page)."""
    core.admin_only()
    from modules import firewall
    d = core.json_body(request)
    ip = check_ip(d.get("ip"))
    check(ip != client_ip(), "Refusing to block your own IP address")
    check(not query("SELECT id FROM fw_rules WHERE action='deny' AND source=?", (ip,), one=True), "IP is already blocked")
    rule = {"action": "deny", "port": "", "proto": "both", "source": ip,
            "note": str(d.get("note") or "Blocked from Security Center")[:200]}
    core.must(["ufw", "insert", "1"] + firewall.ufw_args(rule))   # insert first so it wins over allow rules
    execute("INSERT INTO fw_rules(port,proto,action,source,note,created) VALUES(?,?,?,?,?,?)",
            (rule["port"], rule["proto"], rule["action"], rule["source"], rule["note"], int(time.time())))
    oplog("fw_add", " ".join(firewall.ufw_args(rule)))
    return ok(msg=f"{ip} blocked in the firewall")


# --------------------------------------------------------------------------- checklist
EOL_PHP = {"5.6", "7.0", "7.1", "7.2", "7.3", "7.4", "8.0", "8.1"}
_demo_auto = {"on": False}


def auto_updates_on():
    if DEMO:
        return _demo_auto["on"]
    code, out = core.run(["dpkg-query", "-W", "-f=${Status}", "unattended-upgrades"])
    return "install ok installed" in out and 'Unattended-Upgrade "1"' in core.read_file(AUTO_UPG)


@bp.get("/checklist")
def checklist():
    from modules import firewall, sites as sites_mod
    ssh = firewall.ssh_settings()
    entry = get_setting("entry") or ""
    admin_2fa = bool(query("SELECT id FROM users WHERE role='admin' AND totp_enabled=1", one=True))
    no_ssl = [s["domain"] for s in query("SELECT domain FROM sites WHERE ssl=0 AND enabled=1 ORDER BY domain")]
    phps = sites_mod.php_versions()
    eol = [v for v in phps if v in EOL_PHP]
    eol_used = sorted({s["php"] for s in query("SELECT php FROM sites WHERE type='php'") if s["php"] in EOL_PHP})
    f2b = bool(f2b_installed()) and f2b_running()
    items = [
        {"key": "entry", "label": "Panel security entrance set", "ok": len(entry) >= 6, "weight": 10,
         "detail": "The admin login is hidden behind a secret URL path." if len(entry) >= 6 else "Set a secret login path.",
         "fix": "#settings"},
        {"key": "2fa", "label": "Two-factor login enabled for the admin", "ok": admin_2fa, "weight": 15,
         "detail": "Admin login needs a 6-digit code." if admin_2fa else "Anyone with the password can log in.",
         "fix": "#settings"},
        {"key": "root", "label": "SSH root password login disabled", "ok": ssh["root_login"] != "yes", "weight": 10,
         "detail": f"PermitRootLogin = {ssh['root_login']}", "fix": "#firewall"},
        {"key": "pwauth", "label": "SSH password authentication disabled (keys only)", "ok": not ssh["password_auth"],
         "weight": 10, "detail": "Password logins are " + ("allowed" if ssh["password_auth"] else "disabled"),
         "fix": "#firewall"},
        {"key": "ssh_port", "label": "SSH on a non-default port", "ok": str(ssh["port"]) != "22", "weight": 5,
         "detail": f"SSH port {ssh['port']}", "fix": "#firewall"},
        {"key": "fw", "label": "Firewall enabled", "ok": bool(firewall.is_active()), "weight": 15,
         "detail": "UFW is " + ("active" if firewall.is_active() else "inactive"), "fix": "#firewall"},
        {"key": "f2b", "label": "Fail2ban running", "ok": f2b, "weight": 10,
         "detail": "Brute-force IPs are banned automatically." if f2b else "Install/start Fail2ban below.",
         "fix": "#security-center"},
        {"key": "auto", "label": "Automatic security updates", "ok": auto_updates_on(), "weight": 10,
         "detail": "unattended-upgrades installs security patches daily.", "action": "auto_updates"},
        {"key": "ssl", "label": "All websites use SSL", "ok": not no_ssl, "weight": 10,
         "detail": ("Without SSL: " + ", ".join(no_ssl[:6]) + (" ..." if len(no_ssl) > 6 else "")) if no_ssl else "Every site has a certificate.",
         "fix": "#sites"},
        {"key": "php", "label": "No end-of-life PHP versions", "ok": not eol, "weight": 5,
         "detail": (f"Installed EOL: {', '.join(eol)}" + (f" (used by sites: {', '.join(eol_used)})" if eol_used else ""))
         if eol else "All installed PHP versions receive security fixes.", "fix": "#php"},
    ]
    total = sum(i["weight"] for i in items)
    score = round(100 * sum(i["weight"] for i in items if i["ok"]) / total)
    return ok({"score": score, "items": items})


@bp.post("/auto-updates")
def enable_auto_updates():
    core.admin_only()
    from modules.appstore import APT
    conf = 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\nAPT::Periodic::AutocleanInterval "7";\n'

    def write(log):
        if DEMO:
            _demo_auto["on"] = True
            log("[demo] would write " + AUTO_UPG)
            return
        core.write_file(AUTO_UPG, conf, 0o644)
        log("wrote " + AUTO_UPG)
    tid = core.start_task("Enable automatic security updates",
                          [f"{APT} install unattended-upgrades", write,
                           "systemctl enable --now unattended-upgrades || true"])
    oplog("auto_updates_enable")
    return ok({"task": tid}, "Started")
