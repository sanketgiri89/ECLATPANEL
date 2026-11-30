"""System services: status, start/stop/restart, logs, PHP config."""
import os
import glob

from flask import Blueprint, request

import core
from core import ok, oplog, check, PanelError, DEMO

bp = Blueprint("services", __name__, url_prefix="/api/services")

KNOWN = [
    ("nginx", "Nginx", "Web server"),
    ("mariadb", "MariaDB", "MySQL database server"),
    ("mysql", "MySQL", "MySQL database server"),
    ("postgresql", "PostgreSQL", "SQL database server"),
    ("postfix", "Postfix", "SMTP mail server"),
    ("dovecot", "Dovecot", "IMAP / POP3 mail server"),
    ("opendkim", "OpenDKIM", "DKIM mail signing"),
    ("redis-server", "Redis", "In-memory cache"),
    ("varnish", "Varnish", "HTTP cache"),
    ("clamav-daemon", "ClamAV", "Antivirus"),
    ("netdata", "Netdata", "Monitoring"),
    ("memcached", "Memcached", "Object cache"),
    ("docker", "Docker", "Containers"),
    ("fail2ban", "Fail2ban", "Brute-force protection"),
    ("supervisor", "Supervisor", "Process manager"),
    ("cron", "Cron", "Scheduled tasks"),
    ("ssh", "SSH", "Remote shell"),
    ("ufw", "UFW", "Firewall"),
    ("pure-ftpd", "Pure-FTPd", "FTP server"),
    ("eclatpanel", "Eclatrecon Panel", "This control panel"),
]
_demo = {}


def unit_exists(name):
    if DEMO:
        return name not in ("mysql", "docker", "postgresql", "varnish", "clamav-daemon", "netdata")
    code, out = core.run(["systemctl", "list-unit-files", f"{name}.service", "--no-legend"])
    return code == 0 and name in out


def services():
    out = []
    phps = [os.path.basename(os.path.dirname(p)) for p in glob.glob("/etc/php/*/fpm")] if not DEMO else ["8.1", "8.3"]
    items = KNOWN[:1] + [(f"php{v}-fpm", f"PHP {v}", "PHP-FPM") for v in sorted(phps)] + KNOWN[1:]
    for name, title, desc in items:
        if not unit_exists(name):
            continue
        if DEMO:
            state = _demo.get(name, "active")
        else:
            _, state = core.run(["systemctl", "is-active", name])
        out.append({"name": name, "title": title, "desc": desc, "state": state.strip() or "unknown"})
    return out


@bp.get("/")
def list_services():
    return ok(services())


@bp.post("/<name>/<action>")
def control(name, action):
    check(action in ("start", "stop", "restart", "reload"), "Invalid action")
    allowed = {s["name"] for s in services()}
    check(name in allowed, "Unknown service")
    if name == "nginx" and action in ("restart", "reload"):
        code, out = core.run(["nginx", "-t"])
        if code != 0:
            raise PanelError("Nginx config test failed:\n" + out)
    core.must(["systemctl", action, name], timeout=90)
    if DEMO:
        _demo[name] = "inactive" if action == "stop" else "active"
    oplog("service_" + action, name)
    return ok(msg=f"{name}: {action} OK")


@bp.get("/<name>/log")
def service_log(name):
    check(name in {s["name"] for s in services()}, "Unknown service")
    code, out = core.run(["journalctl", "-u", name, "-n", "200", "--no-pager"])
    return ok(out or "[demo] no logs")


# ----- PHP settings (php.ini quick edit)
PHP_KEYS = ["upload_max_filesize", "post_max_size", "memory_limit", "max_execution_time",
            "max_input_time", "max_input_vars", "display_errors", "date.timezone"]


def php_ini(v):
    check(core.PHP_RE.match(v or ""), "Invalid PHP version")
    return os.path.join(core.SERVER_DIR, "demo_php.ini") if DEMO else f"/etc/php/{v}/fpm/php.ini"


@bp.get("/php/<v>")
def php_get(v):
    txt = core.read_file(php_ini(v))
    vals = {}
    for line in txt.splitlines():
        s = line.strip()
        for k in PHP_KEYS:
            if s.startswith(k) and "=" in s and s.split("=")[0].strip() == k:
                vals[k] = s.split("=", 1)[1].strip()
    return ok({"values": vals, "keys": PHP_KEYS})


@bp.post("/php/<v>")
def php_set(v):
    path = php_ini(v)
    data = core.json_body(request).get("values", {})
    lines = core.read_file(path).splitlines()
    for k, val in data.items():
        check(k in PHP_KEYS, f"Unknown key {k}")
        val = str(val).strip()
        check(val and all(c.isalnum() or c in "/_-." for c in val), f"Invalid value for {k}")
        found = False
        for i, line in enumerate(lines):
            s = line.strip().lstrip(";").strip()
            if s.startswith(k) and "=" in s and s.split("=")[0].strip() == k:
                lines[i] = f"{k} = {val}"
                found = True
                break
        if not found:
            lines.append(f"{k} = {val}")
    core.write_file(path, "\n".join(lines) + "\n")
    core.run(["systemctl", "restart", f"php{v}-fpm"])
    oplog("php_config", v)
    return ok(msg=f"PHP {v} settings saved and restarted")
