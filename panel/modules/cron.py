"""Cron jobs, written to /etc/cron.d/eclatpanel."""
import os
import re
import time
import shlex

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check

bp = Blueprint("cron", __name__, url_prefix="/api/cron")
FIELD_RE = re.compile(r"^[\d*/,\-]+$")
MACROS = {"@reboot", "@hourly", "@daily", "@weekly", "@monthly", "@yearly"}


def valid_schedule(s):
    s = " ".join((s or "").split())
    if s in MACROS:
        return s
    parts = s.split(" ")
    check(len(parts) == 5 and all(FIELD_RE.match(p) for p in parts),
          "Schedule must be 5 cron fields (e.g. */5 * * * *) or @daily, @hourly...")
    return s


def log_path(jid):
    """Customer jobs run as their Linux user, so their log lives in their own home."""
    j = query("SELECT owner_id FROM cron_jobs WHERE id=?", (jid,), one=True)
    u = core.user_by_id(j["owner_id"]) if j and j["owner_id"] else None
    if u:
        return os.path.join(core.home_of(u), "logs", f"cron-{jid}.log")
    return os.path.join(core.WWW_LOGS, "cron", f"{jid}.log")


def in_slice(user, script, pipe=False):
    """Command line that runs a shell script as the customer inside their resource-limit slice
    (eclat-<user>.slice), so cron jobs count against their RAM/CPU/process limits. The script (and any
    redirection in it) runs as the customer, never as root."""
    u = user["username"]
    if not core.DEMO and not core.which("systemd-run"):
        return f"runuser -u {u} -- bash -c {shlex.quote(script)}"
    return (f"systemd-run --slice=eclat-{u}.slice --uid={u} --gid={u} --quiet --wait --collect"
            f"{' --pipe' if pipe else ''} -p WorkingDirectory={shlex.quote(core.home_of(user))} "
            f"/bin/bash -c {shlex.quote(script)}")


def write_crontab():
    lines = ["# Managed by Eclatrecon Panel - do not edit by hand",
             "SHELL=/bin/bash", "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", ""]
    users = {u["id"]: u for u in query("SELECT * FROM users WHERE role='customer' AND status='active'")}
    for j in query("SELECT * FROM cron_jobs WHERE enabled=1 ORDER BY id"):
        if j["owner_id"] and j["owner_id"] not in users:
            continue  # suspended or deleted customer
        lines.append(f"# {j['id']}: {j['name']}")
        if j["owner_id"]:   # customer: inside their slice, as their user (the log redirect too)
            script = f"( {j['command']} ) >> {shlex.quote(log_path(j['id']))} 2>&1"
            lines.append(f"{j['schedule']} root {in_slice(users[j['owner_id']], script)}")
        else:
            lines.append(f"{j['schedule']} root ( {j['command']} ) >> {log_path(j['id'])} 2>&1")
    core.write_file(core.CRON_FILE, "\n".join(lines) + "\n", 0o644)


def payload(d):
    name = str(d.get("name", "")).strip()[:100]
    cmd = str(d.get("command", "")).strip()
    check(name, "Enter a name")
    check(cmd and "\n" not in cmd and "\r" not in cmd, "Enter a single-line command")
    return name, valid_schedule(d.get("schedule")), cmd


def get_job(jid):
    return core.own(query("SELECT * FROM cron_jobs WHERE id=?", (jid,), one=True), "Cron job")


@bp.get("/")
def list_jobs():
    where, args = core.scope()
    return ok(query(f"SELECT * FROM cron_jobs WHERE {where} ORDER BY id DESC", args))


@bp.post("/")
def add_job():
    body = core.json_body(request)
    name, sched, cmd = payload(body)
    owner = core.owner_for_new(body)
    core.check_limit("cron", owner)
    jid = execute("INSERT INTO cron_jobs(name,schedule,command,enabled,created,owner_id) VALUES(?,?,?,1,?,?)",
                  (name, sched, cmd, int(time.time()), owner["id"] if owner else 0))
    write_crontab()
    oplog("cron_add", name)
    return ok({"id": jid}, "Cron job added")


@bp.post("/<int:jid>/update")
def update_job(jid):
    get_job(jid)
    name, sched, cmd = payload(core.json_body(request))
    execute("UPDATE cron_jobs SET name=?,schedule=?,command=? WHERE id=?", (name, sched, cmd, jid))
    write_crontab()
    return ok(msg="Cron job updated")


@bp.post("/<int:jid>/toggle")
def toggle_job(jid):
    get_job(jid)
    execute("UPDATE cron_jobs SET enabled=1-enabled WHERE id=?", (jid,))
    write_crontab()
    return ok(msg="Updated")


@bp.post("/<int:jid>/delete")
def delete_job(jid):
    get_job(jid)
    lp = log_path(jid)
    execute("DELETE FROM cron_jobs WHERE id=?", (jid,))
    write_crontab()
    if os.path.exists(lp):
        os.remove(lp)
    oplog("cron_delete", str(jid))
    return ok(msg="Cron job deleted")


@bp.post("/<int:jid>/run")
def run_now(jid):
    j = get_job(jid)
    owner = core.user_by_id(j["owner_id"]) if j["owner_id"] else None
    if owner and owner.get("role") == "customer":
        step = in_slice(owner, f"( {j['command']} ) 2>&1 | tee -a {shlex.quote(log_path(jid))}", pipe=True)
    else:
        step = f"( {j['command']} ) 2>&1 | tee -a {log_path(jid)}"
    tid = core.start_task(f"Run cron: {j['name']}", [step])
    return ok({"task": tid}, "Started")


@bp.get("/<int:jid>/log")
def job_log(jid):
    get_job(jid)
    return ok(core.tail(log_path(jid), 300))


@bp.post("/<int:jid>/log/clear")
def clear_log(jid):
    get_job(jid)
    core.write_file(log_path(jid), "")
    return ok(msg="Log cleared")
