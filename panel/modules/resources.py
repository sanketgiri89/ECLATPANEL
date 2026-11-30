"""Resource limits per customer (like CloudLinux LVE), enforced with systemd slices + cgroup v2.

Every customer gets `eclat-<username>.slice` (a child of eclat.slice) with MemoryHigh/MemoryMax, CPUQuota,
TasksMax and IO bandwidth limits on the /www device. Everything the panel starts for a customer runs inside
it: their own php-fpm masters (modules/accounts.py), runtime apps (modules/runtimes.py) and cron jobs
(modules/cron.py, through systemd-run). Disk space and inodes use filesystem quotas when /www has usrquota
enabled, and always a panel-side check that blocks new sites/uploads when the account is over its quota.
Bandwidth is counted per site from the nginx access logs; over the monthly limit the panel either warns
or suspends the sites with a "bandwidth limit exceeded" page (admin setting).

Usage is sampled every minute into res_samples (kept 7 days); limit hits (memory.events, cpu.stat
throttling, pids.events, disk/inode/bandwidth/IO thresholds) are stored in res_events.
"""
import os
import re
import math
import time
import threading

from flask import Blueprint, request, session

import core
from core import ok, query, execute, oplog, check, admin_only, PanelError, DEMO

bp = Blueprint("resources", __name__, url_prefix="/api/resources")
ADMIN_PATHS = ("/api/resources/overview", "/api/resources/customer", "/api/resources/settings")

MB = 1024 * 1024
GB = 1024 * MB
KEEP_DAYS = 7
UNIT_DIR = os.path.join(core.SERVER_DIR, "systemd") if DEMO else "/etc/systemd/system"
CGROUP_PARENT = "/sys/fs/cgroup/eclat.slice"
WWW_BASE = os.path.dirname(core.WWW_ROOT)            # /www - device for IO limits and quotas
BW_SNIPPET = "zz-eclat-bandwidth.conf"
os.makedirs(UNIT_DIR, exist_ok=True)

# key, label, type, default (plan default when the column is missing)
LIMITS = [("disk_mb", "Disk space (MB)", int, 5120), ("inodes", "Inodes (files)", int, 0),
          ("mem_mb", "RAM (MB)", int, 1024), ("cpu_cores", "CPU cores", float, 1.0),
          ("max_procs", "Processes", int, 100), ("io_mbps", "Disk I/O (MB/s)", int, 0),
          ("bandwidth_gb", "Bandwidth (GB / month)", int, 0), ("php_workers", "PHP workers", int, 5)]
LIMIT_KEYS = [k for k, *_ in LIMITS]
MAXV = {"disk_mb": 100_000_000, "inodes": 1_000_000_000, "mem_mb": 4_000_000, "cpu_cores": 1024,
        "max_procs": 1_000_000, "io_mbps": 100_000, "bandwidth_gb": 10_000_000, "php_workers": 1000}

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS user_limits (
    user_id INTEGER PRIMARY KEY, disk_mb INTEGER, inodes INTEGER, mem_mb INTEGER, cpu_cores REAL,
    max_procs INTEGER, io_mbps INTEGER, bandwidth_gb INTEGER, php_workers INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS res_overrides (
    kind TEXT, ref_id INTEGER, php_workers INTEGER, mem_mb INTEGER, cpu_cores REAL, updated INTEGER,
    PRIMARY KEY (kind, ref_id));
CREATE TABLE IF NOT EXISTS res_samples (
    user_id INTEGER, t INTEGER, mem INTEGER, cpu REAL, procs INTEGER, io_r INTEGER, io_w INTEGER,
    disk INTEGER, inodes INTEGER);
CREATE INDEX IF NOT EXISTS res_samples_ut ON res_samples(user_id, t);
CREATE TABLE IF NOT EXISTS res_events (id INTEGER PRIMARY KEY, user_id INTEGER, t INTEGER, kind TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS res_events_ut ON res_events(user_id, t);
CREATE TABLE IF NOT EXISTS res_bw (domain TEXT, month TEXT, owner_id INTEGER, bytes INTEGER DEFAULT 0,
    PRIMARY KEY (domain, month));
CREATE TABLE IF NOT EXISTS res_bw_state (path TEXT PRIMARY KEY, ino INTEGER, offset INTEGER);
CREATE TABLE IF NOT EXISTS res_bw_block (domain TEXT PRIMARY KEY, owner_id INTEGER, since INTEGER);
""")


# --------------------------------------------------------------------------- limits
def _user(x):
    if isinstance(x, dict):
        return x
    if isinstance(x, int):
        return core.user_by_id(x)
    return query("SELECT * FROM users WHERE username=?", (str(x),), one=True)


def _customer(x):
    u = _user(x)
    return u if u and u.get("role") == "customer" else None


def slice_name(user):
    """systemd slice of a customer: eclat-<username>.slice (child of eclat.slice)."""
    name = user if isinstance(user, str) else user["username"]
    check(core.USER_RE.match(name or ""), "Invalid username")
    return f"eclat-{name}.slice"


def slice_path(user):
    return os.path.join(UNIT_DIR, slice_name(user))


def _num(t, v):
    return round(float(v), 2) if t is float else int(v)


def limits_detail(user):
    """Plan values, the admin's per-customer overrides (None = use plan) and the effective result."""
    user = _customer(user)
    plan = (core.plan_of(user) or {}) if user else {}
    ov = query("SELECT * FROM user_limits WHERE user_id=?", (user["id"],), one=True) if user else None
    eff, planv, over = {}, {}, {}
    for k, _, t, d in LIMITS:
        pv = plan.get(k)
        planv[k] = _num(t, pv if pv is not None else d)
        over[k] = None if not ov or ov.get(k) is None else _num(t, ov[k])
        eff[k] = over[k] if over[k] is not None else planv[k]
    eff["php_workers"] = max(1, eff["php_workers"])
    return {"plan": planv, "override": over, "effective": eff, "plan_name": plan.get("name", "-")}


def effective_limits(user):
    """Effective limits of a customer (plan overridden by user_limits). 0 = unlimited.
    The administrator (and unknown users) are not limited: every value is 0."""
    if not _customer(user):
        return {k: 0 for k in LIMIT_KEYS}
    return limits_detail(user)["effective"]


def site_php_workers(site_id):
    r = query("SELECT php_workers FROM res_overrides WHERE kind='site' AND ref_id=?", (int(site_id),), one=True)
    return int(r["php_workers"]) if r and r["php_workers"] else 0


def app_limits(app_id):
    r = query("SELECT mem_mb, cpu_cores FROM res_overrides WHERE kind='app' AND ref_id=?", (int(app_id),), one=True)
    return {"mem_mb": int(r["mem_mb"] or 0) if r else 0, "cpu_cores": float(r["cpu_cores"] or 0) if r else 0.0}


def unit_limit_lines(app):
    """[Service] lines for a runtime app unit: its customer's slice + the app's own RAM/CPU cap."""
    out = ""
    owner = _customer(app.get("owner_id") or 0)
    if owner:
        out += f"Slice={slice_name(owner)}\n"
    lim = app_limits(app["id"]) if app.get("id") else {"mem_mb": 0, "cpu_cores": 0}
    if lim["mem_mb"]:
        out += f"MemoryHigh={int(lim['mem_mb'] * 0.9)}M\nMemoryMax={lim['mem_mb']}M\n"
    if lim["cpu_cores"]:
        out += f"CPUQuota={int(round(lim['cpu_cores'] * 100))}%\n"
    return out


def slice_props(lim):
    """Properties for the slice; unlimited values reset the property (usable with set-property)."""
    mem, cpu, procs, io = lim["mem_mb"], lim["cpu_cores"], lim["max_procs"], lim["io_mbps"]
    return [f"MemoryHigh={int(mem * 0.9)}M" if mem else "MemoryHigh=infinity",
            f"MemoryMax={mem}M" if mem else "MemoryMax=infinity",
            f"CPUQuota={int(round(cpu * 100))}%" if cpu else "CPUQuota=",
            f"TasksMax={procs}" if procs else "TasksMax=infinity",
            f"IOReadBandwidthMax={WWW_BASE} {io}M" if io else "IOReadBandwidthMax=",
            f"IOWriteBandwidthMax={WWW_BASE} {io}M" if io else "IOWriteBandwidthMax="]


def render_slice(user, lim):
    u = user["username"]
    props = [p for p in slice_props(lim) if not p.endswith("=")]
    return "\n".join([
        f"# Managed by Eclatrecon Panel - resource limits of customer {u}. Change them in the panel (Resources).",
        "[Unit]", f"Description=Eclat customer {u}", "Before=slices.target", "",
        "[Slice]", "CPUAccounting=yes", "MemoryAccounting=yes", "TasksAccounting=yes", "IOAccounting=yes",
        *props, ""])


def apply_limits(user, force=True):
    """Write the slice unit, apply it live, set the disk quota and refresh the PHP pools of a customer."""
    user = _customer(user)
    if not user:
        return None
    lim = effective_limits(user)
    name, path = slice_name(user), slice_path(user)
    content = render_slice(user, lim)
    changed = core.read_file(path) != content
    if changed:
        core.write_file(path, content, 0o644)
        core.run(["systemctl", "daemon-reload"])
    if changed or force:
        core.run(["systemctl", "start", name])
        code, out = core.run(["systemctl", "set-property", "--runtime", name] + slice_props(lim))
        if code != 0:
            core.log.warning("set-property %s failed: %s", name, out)
    quota = apply_quota(user, lim)
    from modules import accounts
    accounts.sync_pools(user)
    _disk.pop(user["id"], None)
    return {"slice": name, "unit_path": path, "changed": changed, "quota": quota}


def remove_limits(user):
    name = slice_name(user)
    core.run(["systemctl", "stop", name])
    if os.path.exists(slice_path(user)):
        os.remove(slice_path(user))
    core.run(["systemctl", "daemon-reload"])
    qi = quota_info()
    if qi["available"]:
        core.run(["setquota", "-u", user["username"], "0", "0", "0", "0", qi["mount"]])


# --------------------------------------------------------------------------- disk quotas
_q = {"t": 0, "v": None}


def quota_info(refresh=False):
    """Can we use real filesystem quotas on /www? (cached 5 minutes)"""
    if _q["v"] and not refresh and time.time() - _q["t"] < 300:
        return _q["v"]
    if DEMO:
        v = {"available": False, "tools": False, "mount": "/www", "device": "/dev/vda1", "fstype": "ext4",
             "options": "rw,relatime", "usrquota": False, "prjquota": False,
             "reason": "Demo mode: filesystem quotas are simulated. The panel-side disk check is active."}
    else:
        code, out = core.run(["findmnt", "-n", "-o", "TARGET,SOURCE,FSTYPE,OPTIONS", "--target", WWW_BASE])
        parts = out.split() if code == 0 else []
        mount, dev, fstype, opts = (parts + ["/", "?", "?", ""])[:4] if len(parts) < 4 else parts[:4]
        ol = opts.split(",")
        usr = any(o in ("usrquota", "uquota", "quota", "uqnoenforce") or o.startswith("usrjquota") for o in ol)
        prj = any(o in ("prjquota", "pquota", "pqnoenforce") for o in ol)
        tools = core.which("setquota") and core.which("quota")
        on = False
        if tools and fstype == "xfs" and core.which("xfs_quota"):
            _, st = core.run(["xfs_quota", "-x", "-c", "state -u", mount])
            on = "Enforcement: ON" in st
        elif tools and core.which("quotaon"):
            _, st = core.run(["quotaon", "-p", "-u", mount])
            on = re.search(r"user quota on .* is on", st) is not None
        if not tools:
            reason = "The quota tools are not installed (apt install quota). The panel-side disk check is used."
        elif on:
            reason = f"User quotas are enforced by the kernel on {mount} ({dev}, {fstype})."
        elif usr:
            reason = (f"{mount} is mounted with usrquota but quotas are off. Run: quotacheck -cum {mount} && "
                      f"quotaon -v {mount}")
        else:
            reason = (f"{mount} ({dev}, {fstype}) is not mounted with usrquota, so disk limits are only checked "
                      f"by the panel. Add usrquota to its options in /etc/fstab, remount, then run quotacheck/quotaon.")
        v = {"available": bool(tools and on), "tools": bool(tools), "mount": mount, "device": dev, "fstype": fstype,
             "options": opts, "usrquota": usr or on, "prjquota": prj, "reason": reason}
    _q.update(t=time.time(), v=v)
    return v


def apply_quota(user, lim):
    qi = quota_info()
    if not qi["available"]:
        return {"mode": "panel", "ok": True, "msg": qi["reason"]}
    blocks = int(lim["disk_mb"]) * 1024            # setquota block limits are 1 KiB units
    ino = int(lim["inodes"])
    code, out = core.run(["setquota", "-u", user["username"], str(blocks), str(blocks), str(ino), str(ino), qi["mount"]])
    return {"mode": "quota", "ok": code == 0, "msg": out or "Quota set"}


_disk = {}   # uid -> (time, bytes, inodes)


def _seed(user):
    return sum(map(ord, user["username"])) % 97


def disk_usage(user, max_age=600):
    """(bytes, inodes) used by a customer; real quotas when enabled, otherwise du (cached)."""
    c = _disk.get(user["id"])
    if c and time.time() - c[0] < max_age:
        return c[1], c[2]
    from modules import accounts
    b = i = None
    if DEMO:
        lim, s = effective_limits(user), _seed(user)
        real = accounts.disk_used(user)
        b = max(real, int((lim["disk_mb"] or 10240) * MB * (0.18 + (s % 60) / 100)))
        i = int((lim["inodes"] or 400000) * (0.1 + (s % 50) / 100))
    else:
        if quota_info()["available"]:
            code, out = core.run(["quota", "-w", "-p", "-u", user["username"]])
            for line in out.splitlines()[2:]:
                f = line.split()
                if len(f) >= 9:
                    try:
                        b, i = int(f[1].rstrip("*")) * 1024, int(f[5].rstrip("*"))
                    except ValueError:
                        pass
                    break
        if b is None:
            b = accounts.disk_used(user)
        if i is None:
            code, out = core.run(["du", "-s", "--inodes", core.home_of(user)])
            try:
                i = int(out.split()[0]) if code == 0 else 0
            except (ValueError, IndexError):
                i = 0
    _disk[user["id"]] = (time.time(), b, i)
    return b, i


def over_quota_msg(user, extra=0):
    lim = effective_limits(user)
    b, i = disk_usage(user, max_age=300)
    if lim["disk_mb"] and b + extra >= lim["disk_mb"] * MB:
        return (f"Your account is over its disk quota ({b / GB:.2f} GB used of {lim['disk_mb'] / 1024:.2f} GB). "
                "Delete files or upgrade your plan.")
    if lim["inodes"] and i >= lim["inodes"]:
        return f"Your account has reached its file limit ({i:,} of {lim['inodes']:,} files). Delete files first."
    return ""


# --------------------------------------------------------------------------- live usage
_prev = {}      # uid -> previous raw counters
_lock = threading.Lock()


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _kv(text):
    out = {}
    for line in text.splitlines():
        p = line.split()
        if len(p) == 2:
            try:
                out[p[0]] = int(p[1])
            except ValueError:
                pass
    return out


def _raw(user):
    """Raw counters from cgroup v2 (fallback: systemctl show)."""
    cg = os.path.join(CGROUP_PARENT, slice_name(user))
    if os.path.isdir(cg):
        cpu = _kv(_read(os.path.join(cg, "cpu.stat")))
        rd = wr = 0
        for line in _read(os.path.join(cg, "io.stat")).splitlines():
            for tok in line.split()[1:]:
                k, _, v = tok.partition("=")
                if k == "rbytes":
                    rd += int(v or 0)
                elif k == "wbytes":
                    wr += int(v or 0)

        def one(name):
            try:
                return int(_read(os.path.join(cg, name)).strip() or 0)
            except ValueError:
                return 0
        return {"mem": one("memory.current"), "cpu_us": cpu.get("usage_usec", 0), "procs": one("pids.current"),
                "io_r": rd, "io_w": wr, "thr": cpu.get("nr_throttled", 0), "thr_us": cpu.get("throttled_usec", 0),
                "mev": _kv(_read(os.path.join(cg, "memory.events"))), "pev": _kv(_read(os.path.join(cg, "pids.events")))}
    code, out = core.run(["systemctl", "show", slice_name(user), "-p", "MemoryCurrent", "-p", "CPUUsageNSec",
                          "-p", "TasksCurrent", "-p", "IOReadBytes", "-p", "IOWriteBytes"])
    kv = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)

    def num(k):
        try:
            v = int(kv.get(k, "0"))
            return 0 if v > 1 << 60 else v     # [not set] / UINT64_MAX
        except ValueError:
            return 0
    return {"mem": num("MemoryCurrent"), "cpu_us": num("CPUUsageNSec") // 1000, "procs": num("TasksCurrent"),
            "io_r": num("IOReadBytes"), "io_w": num("IOWriteBytes"), "thr": 0, "thr_us": 0, "mev": {}, "pev": {}}


def add_event(uid, kind, detail, t=None, dedupe=0):
    """Store a limit-hit event; with dedupe (seconds) skip it if the same kind was logged recently."""
    t = int(t or time.time())
    if dedupe and query("SELECT id FROM res_events WHERE user_id=? AND kind=? AND t>=?", (uid, kind, t - dedupe), one=True):
        return
    execute("INSERT INTO res_events(user_id,t,kind,detail) VALUES(?,?,?,?)", (uid, t, kind, detail[:300]))


def _live(user):
    uid = user["id"]
    with _lock:
        now, raw = time.monotonic(), _raw(user)
        prev = _prev.get(uid)
        if not prev:     # first reading: take a second one shortly after to get rates
            time.sleep(0.3)
            prev, now, raw = {"t": now, **raw}, time.monotonic(), _raw(user)
        dt = max(0.001, now - prev["t"])
        rate = lambda k: max(0, int((raw[k] - prev[k]) / dt))  # noqa: E731
        snap = {"t": int(time.time()), "mem": raw["mem"], "procs": raw["procs"],
                "cpu": round(max(0.0, (raw["cpu_us"] - prev["cpu_us"]) / 1e6 / dt * 100), 1),
                "io_r": rate("io_r"), "io_w": rate("io_w")}
        # limit hits since the last reading
        if prev.get("mev") is not None:
            dmax = raw["mev"].get("max", 0) - prev["mev"].get("max", 0)
            dkill = raw["mev"].get("oom_kill", 0) - prev["mev"].get("oom_kill", 0)
            if dmax > 0 or dkill > 0:
                add_event(uid, "memory", f"Memory limit reached {max(dmax, 0)} time(s)"
                          + (f", {dkill} process(es) killed (out of memory)" if dkill > 0 else ""))
            dthr = raw["thr"] - prev["thr"]
            if dthr > 0:
                add_event(uid, "cpu", f"CPU limit reached: throttled {dthr} time(s), "
                          f"{(raw['thr_us'] - prev['thr_us']) / 1e6:.1f} s held back")
            dp = raw["pev"].get("max", 0) - prev["pev"].get("max", 0)
            if dp > 0:
                add_event(uid, "procs", f"Process limit reached: {dp} new process(es) refused")
        _prev[uid] = {"t": now, **raw}
    return snap


def _demo_point(user, t, lim=None):
    """Realistic, smooth fake usage for demo mode (a function of time, so charts are consistent)."""
    lim = lim or effective_limits(user)
    s = _seed(user)
    ph = t / 1500 + s
    spike = (int(t // 3600) + s) % 23 == 0
    memf = 0.36 + 0.2 * math.sin(ph) + 0.08 * math.sin(ph * 3.1 + s)
    cpuf = 0.16 + 0.12 * math.sin(ph * 1.7) + 0.12 * max(0.0, math.sin(ph * 5.3))
    if spike:
        memf, cpuf = 0.97, 0.99
    mem_cap, cpu_cap = (lim["mem_mb"] or 2048) * MB, (lim["cpu_cores"] or 2) * 100
    io_cap = (lim["io_mbps"] or 20) * 1_000_000
    procs = int((lim["max_procs"] or 200) * (0.08 + 0.06 * (1 + math.sin(ph * 0.8)))) + 3
    return {"t": int(t), "mem": int(mem_cap * max(0.05, min(memf, 0.99))), "cpu": round(cpu_cap * max(0.01, min(cpuf, 1)), 1),
            "procs": procs, "io_r": int(io_cap * (0.05 + 0.04 * (1 + math.sin(ph * 2.3)))),
            "io_w": int(io_cap * (0.02 + 0.03 * (1 + math.sin(ph * 1.3 + 1))))}


def snapshot(user, record=True):
    """Current usage of a customer: RAM, CPU %, processes, IO rates, disk, inodes, bandwidth this month."""
    lim = effective_limits(user)
    snap = _demo_point(user, time.time(), lim) if DEMO else _live(user)
    snap["disk"], snap["inodes"] = disk_usage(user)
    snap["bw"] = bw_used(user)
    if record and not DEMO:
        uid = user["id"]
        if lim["disk_mb"] and snap["disk"] >= lim["disk_mb"] * MB:
            add_event(uid, "disk", f"Disk quota reached: {snap['disk'] / GB:.2f} GB of {lim['disk_mb'] / 1024:.2f} GB",
                      dedupe=86400)
        if lim["inodes"] and snap["inodes"] >= lim["inodes"]:
            add_event(uid, "inodes", f"File limit reached: {snap['inodes']:,} of {lim['inodes']:,}", dedupe=86400)
        if lim["io_mbps"] and max(snap["io_r"], snap["io_w"]) >= lim["io_mbps"] * 1_000_000 * 0.95:
            add_event(uid, "io", f"Disk I/O limit reached ({lim['io_mbps']} MB/s)", dedupe=600)
    return snap


def history(user, hours):
    """Averaged + peak series for charts (about 240 points)."""
    hours = max(1, min(int(hours or 24), 24 * KEEP_DAYS))
    end = int(time.time())
    start = end - hours * 3600
    bucket = max(60, (hours * 3600 // 240) // 60 * 60)
    if DEMO:
        lim = effective_limits(user)
        out = []
        for b in range(start - start % bucket, end, bucket):
            pts = [_demo_point(user, b + k * bucket / 3, lim) for k in range(3)]
            out.append({"t": b, "mem": sum(p["mem"] for p in pts) // 3, "mem_max": max(p["mem"] for p in pts),
                        "cpu": round(sum(p["cpu"] for p in pts) / 3, 1), "cpu_max": max(p["cpu"] for p in pts),
                        "procs": max(p["procs"] for p in pts), "io_r": pts[0]["io_r"], "io_w": pts[0]["io_w"]})
        return {"bucket": bucket, "points": out}
    rows = query("SELECT (t/?)*? AS b, AVG(mem) mem, MAX(mem) mem_max, AVG(cpu) cpu, MAX(cpu) cpu_max, MAX(procs) procs, "
                 "AVG(io_r) io_r, AVG(io_w) io_w FROM res_samples WHERE user_id=? AND t>=? GROUP BY b ORDER BY b",
                 (bucket, bucket, user["id"], start))
    return {"bucket": bucket, "points": [{"t": r["b"], "mem": int(r["mem"] or 0), "mem_max": int(r["mem_max"] or 0),
                                          "cpu": round(r["cpu"] or 0, 1), "cpu_max": round(r["cpu_max"] or 0, 1),
                                          "procs": int(r["procs"] or 0), "io_r": int(r["io_r"] or 0),
                                          "io_w": int(r["io_w"] or 0)} for r in rows]}


def events(user, hours=24 * KEEP_DAYS, limit=200):
    since = int(time.time()) - int(hours) * 3600
    rows = query("SELECT t, kind, detail FROM res_events WHERE user_id=? AND t>=? ORDER BY t DESC LIMIT ?",
                 (user["id"], since, limit))
    if DEMO:   # the spikes drawn by _demo_point are reported as limit hits
        s, now = _seed(user), int(time.time())
        lim = effective_limits(user)
        for h in range(now // 3600, (now - hours * 3600) // 3600, -1):
            if (h + s) % 23 == 0 and h * 3600 <= now:
                rows.append({"t": h * 3600 + 420, "kind": "memory", "detail": f"Memory limit reached 3 time(s) ({lim['mem_mb']} MB)"})
                rows.append({"t": h * 3600 + 400, "kind": "cpu", "detail": "CPU limit reached: throttled 214 time(s), 9.6 s held back"})
                if s % 2:
                    rows.append({"t": h * 3600 + 900, "kind": "procs", "detail": "Process limit reached: 2 new process(es) refused"})
        rows.sort(key=lambda r: -r["t"])
    return rows[:limit]


def hit_counts(user, hours=24):
    out = {}
    for e in events(user, hours):
        out[e["kind"]] = out.get(e["kind"], 0) + 1
    return out


# --------------------------------------------------------------------------- bandwidth
LOG_RE = re.compile(r'\[(\d{2})/(\w{3})/(\d{4}):[^\]]*\] "[^"]*" \d{3} (\d+)')
MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}


def month_key(t=None):
    return time.strftime("%Y-%m", time.localtime(t or time.time()))


def _demo_site_bw(site):
    s = sum(map(ord, site["domain"])) % 89
    day = time.localtime().tm_mday
    return int((0.3 + s / 25) * GB * day / 30)


def site_bw(site, month=None):
    if DEMO:
        return _demo_site_bw(site)
    r = query("SELECT bytes FROM res_bw WHERE domain=? AND month=?", (site["domain"], month or month_key()), one=True)
    return int(r["bytes"]) if r else 0


def bw_used(user, month=None):
    if DEMO:
        lim = effective_limits(user)
        sites = query("SELECT domain FROM sites WHERE owner_id=?", (user["id"],))
        tot = sum(_demo_site_bw(s) for s in sites)
        if lim["bandwidth_gb"]:
            tot = min(tot, int(lim["bandwidth_gb"] * GB * (0.12 + _seed(user) % 60 / 100)))
        return tot
    r = query("SELECT SUM(bytes) n FROM res_bw WHERE owner_id=? AND month=?", (user["id"], month or month_key()), one=True)
    return int(r["n"] or 0)


def scan_bandwidth(max_bytes=256 * MB):
    """Add bytes sent (combined log format, $body_bytes_sent) of new access-log lines to res_bw."""
    for s in query("SELECT domain, owner_id FROM sites"):
        path = os.path.join(core.WWW_LOGS, f"{s['domain']}.log")
        try:
            st = os.stat(path)
        except OSError:
            continue
        state = query("SELECT * FROM res_bw_state WHERE path=?", (path,), one=True)
        off = state["offset"] if state and state["ino"] == st.st_ino and st.st_size >= state["offset"] else 0
        if st.st_size == off:
            continue
        sums = {}
        with open(path, "rb") as f:
            f.seek(off)
            data = f.read(max_bytes)
        end = data.rfind(b"\n")
        if end < 0:
            continue
        for line in data[:end].decode("utf-8", "replace").splitlines():
            m = LOG_RE.search(line)
            if m and m.group(2) in MONTHS:
                k = f"{m.group(3)}-{MONTHS[m.group(2)]:02d}"
                sums[k] = sums.get(k, 0) + int(m.group(4))
        for k, n in sums.items():
            execute("INSERT INTO res_bw(domain,month,owner_id,bytes) VALUES(?,?,?,?) ON CONFLICT(domain,month) "
                    "DO UPDATE SET bytes=bytes+excluded.bytes, owner_id=excluded.owner_id", (s["domain"], k, s["owner_id"], n))
        execute("INSERT INTO res_bw_state(path,ino,offset) VALUES(?,?,?) ON CONFLICT(path) DO UPDATE SET "
                "ino=excluded.ino, offset=excluded.offset", (path, st.st_ino, off + end + 1))
    execute("DELETE FROM res_bw WHERE month < ?", (month_key(time.time() - 400 * 86400),))


BW_PAGE = ("<!doctype html><html><head><meta charset=utf-8><meta name=viewport content=\"width=device-width\">"
           "<title>Bandwidth limit exceeded</title></head><body style=\"font-family:system-ui,sans-serif;background:#0b0b0f;"
           "color:#f2efe9;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0\"><div style="
           "\"max-width:520px;padding:24px;text-align:center\"><h1 style=\"font-weight:600\">Bandwidth limit exceeded</h1>"
           "<p style=\"color:#8d8a84\">This website has used all of its monthly data transfer. It will be back at the "
           "start of next month, or as soon as the owner upgrades the hosting plan.</p></div></body></html>")


def _bw_snippet_path(domain):
    return os.path.join(core.VHOST_EXT_DIR, domain, BW_SNIPPET)


def block_sites(user):
    from modules import sites as sites_mod
    for s in query("SELECT * FROM sites WHERE owner_id=?", (user["id"],)):
        if query("SELECT domain FROM res_bw_block WHERE domain=?", (s["domain"],), one=True):
            continue
        p = _bw_snippet_path(s["domain"])
        core.write_file(p, f"# Managed by Eclatrecon Panel - monthly bandwidth limit exceeded\n"
                           f"default_type text/html;\nadd_header Retry-After 86400 always;\nreturn 509 '{BW_PAGE}';\n")
        try:
            sites_mod.write_conf(s)
        except PanelError as e:
            os.remove(p)
            core.log.warning("bandwidth block of %s failed: %s", s["domain"], e)
            continue
        execute("INSERT OR REPLACE INTO res_bw_block(domain,owner_id,since) VALUES(?,?,?)",
                (s["domain"], user["id"], int(time.time())))


def unblock_sites(owner_id):
    from modules import sites as sites_mod
    for b in query("SELECT * FROM res_bw_block WHERE owner_id=?", (owner_id,)):
        p = _bw_snippet_path(b["domain"])
        if os.path.exists(p):
            os.remove(p)
        s = query("SELECT * FROM sites WHERE domain=?", (b["domain"],), one=True)
        if s:
            try:
                sites_mod.write_conf(s)
            except PanelError as e:
                core.log.warning("bandwidth unblock of %s failed: %s", b["domain"], e)
        execute("DELETE FROM res_bw_block WHERE domain=?", (b["domain"],))


def enforce_bandwidth():
    action = core.get_setting("res_bw_action", "warn")
    mk = month_key()
    for u in query("SELECT * FROM users WHERE role='customer'"):
        lim = effective_limits(u)
        used = bw_used(u)
        over = bool(lim["bandwidth_gb"]) and used >= lim["bandwidth_gb"] * GB
        if over:
            start = int(time.mktime(time.strptime(mk + "-01", "%Y-%m-%d")))
            add_event(u["id"], "bandwidth", f"Monthly bandwidth limit reached: {used / GB:.1f} GB of {lim['bandwidth_gb']} GB"
                      + (" - websites suspended until next month" if action == "suspend" else ""),
                      dedupe=int(time.time()) - start + 1)
        if over and action == "suspend" and u["status"] == "active":
            block_sites(u)
        elif not over or action != "suspend":
            unblock_sites(u["id"])


# --------------------------------------------------------------------------- sampler
_started = False


def sync_all():
    """Write slices/quotas and migrate PHP pools to per-customer masters (startup, idempotent)."""
    for u in query("SELECT * FROM users WHERE role='customer'"):
        try:
            apply_limits(u, force=False)
        except Exception as e:  # noqa: BLE001
            core.log.warning("resource limits for %s: %s", u["username"], e)


def sample_all():
    t = int(time.time())
    for u in query("SELECT * FROM users WHERE role='customer'"):
        try:
            s = snapshot(u)
            execute("INSERT INTO res_samples(user_id,t,mem,cpu,procs,io_r,io_w,disk,inodes) VALUES(?,?,?,?,?,?,?,?,?)",
                    (u["id"], t, s["mem"], s["cpu"], s["procs"], s["io_r"], s["io_w"], s["disk"], s["inodes"]))
        except Exception as e:  # noqa: BLE001
            core.log.warning("resource sample for %s failed: %s", u["username"], e)


def prune():
    cut = int(time.time()) - KEEP_DAYS * 86400
    execute("DELETE FROM res_samples WHERE t<?", (cut,))
    execute("DELETE FROM res_events WHERE t<?", (cut - 23 * 86400,))   # events are kept 30 days


def _loop():
    time.sleep(8)
    sync_all()
    if DEMO:
        return
    last_bw = last_prune = 0
    while True:
        t0 = time.time()
        try:
            sample_all()
            if t0 - last_bw >= 300:
                last_bw = t0
                scan_bandwidth()
                enforce_bandwidth()
            if t0 - last_prune >= 3600:
                last_prune = t0
                prune()
        except Exception:  # noqa: BLE001
            core.log.exception("resource sampler error")
        time.sleep(max(5.0, 60 - (time.time() - t0)))


def start():
    global _started
    if _started or os.environ.get("ECLAT_NO_RESOURCES") == "1":
        return
    _started = True
    threading.Thread(target=_loop, name="eclat-resources", daemon=True).start()


start()


# --------------------------------------------------------------------------- panel-side quota guard
# Requests that create files for a customer are refused while the account is over its disk/inode quota
# (always active, also when kernel quotas are enforced: gives a clear message instead of a write error).
GUARDED = re.compile(r"^/api/(sites/?|sites/\d+/(wordpress|git/deploy)|files/(upload|create|copy|extract|compress)"
                     r"|installer/install|runtimes/?|runtimes/\d+/install|docker/.*/install)$")


def _quota_guard():
    if request.method != "POST" or not GUARDED.match(request.path):
        return None
    # runs before app.py's login guard (registered earlier), so look the user up from the session
    u = core.me() or core.user_by_id(session.get("uid") or 0)
    if not u or u.get("role") != "customer":
        return None
    extra = request.content_length or 0 if request.path.endswith("/upload") else 0
    msg = over_quota_msg(u, extra)
    return core.err(msg, 403) if msg else None


def init_ws(app):
    """Called by app.py for feature modules at startup (named for WebSocket routes): registers the quota guard."""
    app.before_request(_quota_guard)


# --------------------------------------------------------------------------- API
def detail(user, hours, admin_view):
    d = limits_detail(user)
    snap = snapshot(user, record=False)
    sites = query("SELECT id, domain, type, php FROM sites WHERE owner_id=? ORDER BY domain", (user["id"],))
    for s in sites:
        s["php_workers"] = site_php_workers(s["id"]) or None
        s["bw"] = site_bw(s)
    apps = []
    try:
        apps = query("SELECT id, name, runtime, state, site_id FROM runtime_apps WHERE owner_id=? ORDER BY name", (user["id"],))
        for a in apps:
            a.update(app_limits(a["id"]))
    except Exception:  # noqa: BLE001 - runtimes module not installed
        pass
    out = {"user": {"id": user["id"], "username": user["username"], "status": user["status"], "plan": d["plan_name"]},
           "limits": d["effective"], "plan_limits": d["plan"], "overrides": d["override"], "usage": snap,
           "history": history(user, hours), "events": events(user, max(hours, 24)), "hits24": hit_counts(user, 24),
           "sites": sites, "apps": apps, "slice": slice_name(user), "demo": DEMO,
           "bw_blocked": [r["domain"] for r in query("SELECT domain FROM res_bw_block WHERE owner_id=?", (user["id"],))],
           "month": month_key(), "quota_mode": "quota" if quota_info()["available"] else "panel"}
    if admin_view:
        out["slice_unit"] = core.read_file(slice_path(user)) or render_slice(user, d["effective"])
        out["quota"] = quota_info()
    return out


def _hours():
    try:
        return int(request.args.get("hours", 24))
    except ValueError:
        return 24


@bp.get("/overview")
def overview():
    admin_only()
    out = []
    for u in query("SELECT * FROM users WHERE role='customer' ORDER BY username"):
        d = limits_detail(u)
        try:
            snap = snapshot(u, record=False)
        except Exception as e:  # noqa: BLE001
            core.log.warning("usage of %s: %s", u["username"], e)
            snap = {"mem": 0, "cpu": 0, "procs": 0, "io_r": 0, "io_w": 0, "disk": 0, "inodes": 0, "bw": 0}
        out.append({"id": u["id"], "username": u["username"], "status": u["status"], "plan": d["plan_name"],
                    "limits": d["effective"], "custom": any(v is not None for v in d["override"].values()),
                    "usage": snap, "hits24": hit_counts(u, 24)})
    return ok({"customers": out, "quota": quota_info(), "bw_action": core.get_setting("res_bw_action", "warn"),
               "demo": DEMO})


@bp.get("/customer/<int:uid>")
def customer_detail(uid):
    admin_only()
    u = _customer(uid)
    check(u, "Customer not found")
    return ok(detail(u, _hours(), True))


def _limit_payload(d):
    vals = {}
    for k, label, t, _ in LIMITS:
        v = d.get(k)
        if v is None or str(v).strip() == "":
            vals[k] = None
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise PanelError(f"{label} must be a number")
        check(0 <= v <= MAXV[k], f"{label} is out of range")
        vals[k] = round(v, 2) if t is float else int(v)
    if vals["php_workers"] is not None:
        check(vals["php_workers"] >= 1, "PHP workers must be at least 1")
    if vals["mem_mb"]:
        check(vals["mem_mb"] >= 64, "RAM must be at least 64 MB (or 0 for unlimited)")
    return vals


@bp.post("/customer/<int:uid>/limits")
def set_limits(uid):
    admin_only()
    u = _customer(uid)
    check(u, "Customer not found")
    vals = _limit_payload(core.json_body(request))
    cols = LIMIT_KEYS
    execute(f"INSERT OR REPLACE INTO user_limits(user_id,{','.join(cols)},updated) VALUES(?,{','.join('?' * len(cols))},?)",
            [uid] + [vals[k] for k in cols] + [int(time.time())])
    res = apply_limits(u)
    oplog("limits_update", u["username"])
    return ok(res, "Limits saved and applied")


@bp.post("/customer/<int:uid>/apply")
def reapply(uid):
    admin_only()
    u = _customer(uid)
    check(u, "Customer not found")
    quota_info(refresh=True)
    return ok(apply_limits(u), "Limits applied")


@bp.get("/settings")
def get_settings():
    admin_only()
    return ok({"bw_action": core.get_setting("res_bw_action", "warn"), "quota": quota_info(refresh=True)})


@bp.post("/settings")
def save_settings():
    admin_only()
    d = core.json_body(request)
    act = d.get("bw_action", "warn")
    check(act in ("warn", "suspend"), "Choose warn or suspend")
    core.set_setting("res_bw_action", act)
    if not DEMO:
        enforce_bandwidth()
    elif act == "warn":
        for u in query("SELECT DISTINCT owner_id FROM res_bw_block"):
            unblock_sites(u["owner_id"])
    oplog("limits_settings", f"bandwidth: {act}")
    return ok(msg="Settings saved")


@bp.post("/settings/scan")
def scan_now():
    admin_only()
    if not DEMO:
        scan_bandwidth()
        enforce_bandwidth()
    return ok(msg="Bandwidth counters updated")


@bp.get("/me")
def my_usage():
    u = core.me()
    if not u or u.get("role") != "customer":
        return ok({"admin": True})
    return ok(detail(u, _hours(), False))


def _site_info(sid):
    from modules import sites as sites_mod
    site = sites_mod.get_site(sid)            # 404 unless the caller owns it
    owner = _customer(site.get("owner_id") or 0)
    lim = effective_limits(owner) if owner else None
    apps = []
    try:
        from modules import runtimes
        for a in query("SELECT * FROM runtime_apps WHERE site_id=?", (sid,)):
            st = runtimes.status_of(a)
            apps.append({"id": a["id"], "name": a["name"], "runtime": a["runtime"], "state": st["status"],
                         "mem": st["mem"], "cpu": st["cpu"], **app_limits(a["id"])})
    except Exception:  # noqa: BLE001
        pass
    return site, owner, {"site_id": sid, "domain": site["domain"], "type": site["type"], "php": site["php"],
                         "owner": owner["username"] if owner else None,
                         "php_workers": site_php_workers(sid) or None,
                         "account_php_workers": lim["php_workers"] if lim else None,
                         "account_limits": lim, "bw": site_bw(site), "month": month_key(),
                         "bw_blocked": bool(query("SELECT domain FROM res_bw_block WHERE domain=?", (site["domain"],), one=True)),
                         "apps": apps, "can_edit": core.is_admin()}


@bp.get("/site/<int:sid>")
def site_limits(sid):
    return ok(_site_info(sid)[2])


@bp.post("/site/<int:sid>")
def set_site_limits(sid):
    admin_only()
    site, owner, _ = _site_info(sid)
    check(owner, "Per-site limits apply to customer websites (admin sites use the shared PHP pool)")
    v = core.json_body(request).get("php_workers")
    if v is None or str(v).strip() == "" or str(v).strip() == "0":
        execute("DELETE FROM res_overrides WHERE kind='site' AND ref_id=?", (sid,))
    else:
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise PanelError("PHP workers must be a number")
        check(1 <= v <= MAXV["php_workers"], "PHP workers must be between 1 and 1000")
        execute("INSERT INTO res_overrides(kind,ref_id,php_workers,updated) VALUES('site',?,?,?) ON CONFLICT(kind,ref_id) "
                "DO UPDATE SET php_workers=excluded.php_workers, updated=excluded.updated", (sid, v, int(time.time())))
    if site["type"] == "php" and site["php"]:
        from modules import sites as sites_mod
        sites_mod.write_conf(site)         # regenerates the pool (ensure_pool) and the vhost
    oplog("limits_site", site["domain"])
    return ok(_site_info(sid)[2], "Website limits saved")


@bp.post("/app/<int:aid>")
def set_app_limits(aid):
    admin_only()
    from modules import runtimes
    app = runtimes.get_app(aid)
    d = core.json_body(request)
    vals = {}
    for k, t, hi in (("mem_mb", int, 4_000_000), ("cpu_cores", float, 1024)):
        v = d.get(k)
        if v is None or str(v).strip() == "":
            vals[k] = 0
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise PanelError(f"{k} must be a number")
        check(0 <= v <= hi, f"{k} is out of range")
        vals[k] = round(v, 2) if t is float else int(v)
    if vals["mem_mb"]:
        check(vals["mem_mb"] >= 32, "RAM must be at least 32 MB (or empty for no app limit)")
    if not vals["mem_mb"] and not vals["cpu_cores"]:
        execute("DELETE FROM res_overrides WHERE kind='app' AND ref_id=?", (aid,))
    else:
        execute("INSERT INTO res_overrides(kind,ref_id,mem_mb,cpu_cores,updated) VALUES('app',?,?,?,?) ON CONFLICT(kind,ref_id) "
                "DO UPDATE SET mem_mb=excluded.mem_mb, cpu_cores=excluded.cpu_cores, updated=excluded.updated",
                (aid, vals["mem_mb"], vals["cpu_cores"], int(time.time())))
    runtimes.write_unit(app)
    m, c = vals["mem_mb"], vals["cpu_cores"]
    core.run(["systemctl", "set-property", "--runtime", runtimes.unit_name(app),
              f"MemoryMax={m}M" if m else "MemoryMax=infinity", f"MemoryHigh={int(m * 0.9)}M" if m else "MemoryHigh=infinity",
              f"CPUQuota={int(round(c * 100))}%" if c else "CPUQuota="])
    oplog("limits_app", app["name"])
    return ok(app_limits(aid), "App limits saved")


# --------------------------------------------------------------------------- hooks
def on_customer_delete(uid):
    u = _customer(uid)
    if u:
        unblock_sites(uid)
        remove_limits(u)
    for t, col in (("user_limits", "user_id"), ("res_samples", "user_id"), ("res_events", "user_id"),
                   ("res_bw", "owner_id"), ("res_bw_block", "owner_id")):
        execute(f"DELETE FROM {t} WHERE {col}=?", (uid,))
    execute("DELETE FROM res_overrides WHERE kind='site' AND ref_id NOT IN (SELECT id FROM sites)")
    _disk.pop(uid, None)
    _prev.pop(uid, None)


def on_site_delete(site):
    execute("DELETE FROM res_overrides WHERE kind='site' AND ref_id=?", (site["id"],))
    execute("DELETE FROM res_bw_block WHERE domain=?", (site["domain"],))
    p = _bw_snippet_path(site["domain"])
    if os.path.exists(p):
        os.remove(p)
