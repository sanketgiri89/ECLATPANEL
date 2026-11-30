"""Dashboard: live system stats."""
import os
import time
import socket
import platform

import psutil
from flask import Blueprint

import core
from core import ok, query

bp = Blueprint("dashboard", __name__, url_prefix="/api/dashboard")
psutil.cpu_percent(interval=None)  # prime


def os_name():
    txt = core.read_file("/etc/os-release")
    for line in txt.splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return f"{platform.system()} {platform.release()}"


@bp.get("/stats")
def stats():
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    try:
        load = os.getloadavg()
    except (AttributeError, OSError):
        load = (0.0, 0.0, 0.0)
    disks = []
    for p in psutil.disk_partitions(all=False):
        if p.fstype in ("squashfs", "tmpfs", "overlay") or "loop" in p.device:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except (PermissionError, OSError):
            continue
        disks.append({"mount": p.mountpoint, "total": u.total, "used": u.used, "percent": u.percent})
    net = psutil.net_io_counters()
    dio = psutil.disk_io_counters()
    return ok({
        "time": time.time(),
        "hostname": socket.gethostname(),
        "os": os_name(),
        "kernel": platform.release(),
        "uptime": int(time.time() - psutil.boot_time()),
        "cpu": {"percent": psutil.cpu_percent(interval=None), "cores": psutil.cpu_count(),
                "model": platform.processor() or platform.machine(), "load": load},
        "mem": {"total": vm.total, "used": vm.total - vm.available, "percent": vm.percent},
        "swap": {"total": sw.total, "used": sw.used, "percent": sw.percent},
        "disks": disks,
        "net": {"sent": net.bytes_sent, "recv": net.bytes_recv},
        "io": {"read": dio.read_bytes if dio else 0, "write": dio.write_bytes if dio else 0},
        "counts": counts(),
    }) if core.is_admin() else ok({"time": time.time(), "counts": counts()})


def counts():
    w, a = core.scope()
    q = lambda t, extra="": query(f"SELECT COUNT(*) n FROM {t} WHERE {w}{extra}", a, one=True)["n"]  # noqa: E731
    from modules.mail import my_domains
    doms = my_domains()
    return {"sites": q("sites"), "databases": q("databases"), "cron": q("cron_jobs"),
            "firewall": query("SELECT COUNT(*) n FROM fw_rules", one=True)["n"] if core.is_admin() else 0,
            "running": q("sites", " AND enabled=1"), "stopped": q("sites", " AND enabled=0"), "ssl": q("sites", " AND ssl=1"),
            "mailboxes": sum(1 for b in query("SELECT domain FROM mailboxes") if b["domain"] in doms),
            "ftp": q("ftp_users"),
            "customers": query("SELECT COUNT(*) n FROM users WHERE role='customer'", one=True)["n"] if core.is_admin() else 0}


@bp.get("/processes")
def processes():
    procs = []
    for p in psutil.process_iter(["pid", "name", "username", "cpu_percent", "memory_info"]):
        i = p.info
        procs.append({"pid": i["pid"], "name": i["name"], "user": i["username"] or "",
                      "cpu": i["cpu_percent"] or 0,
                      "mem": i["memory_info"].rss if i["memory_info"] else 0})
    procs.sort(key=lambda x: x["mem"], reverse=True)
    return ok(procs[:40])
