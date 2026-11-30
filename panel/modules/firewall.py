"""Firewall (UFW): port rules, IP block/allow, enable/disable, SSH port."""
import os
import re
import time

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting

bp = Blueprint("firewall", __name__, url_prefix="/api/firewall")
PORT_RE = re.compile(r"^\d{1,5}(:\d{1,5})?$")
_demo_state = {"active": True}


def ufw_args(rule):
    """Build ufw arguments (without 'ufw') for a rule dict."""
    act, port, proto, src = rule["action"], rule["port"], rule["proto"], rule["source"]
    if src:
        args = [act, "from", src]
        if port:
            args += ["to", "any", "port", port]
            if proto in ("tcp", "udp"):
                args += ["proto", proto]
        return args
    return [act, f"{port}/{proto}" if proto in ("tcp", "udp") else port]


def is_active():
    if DEMO:
        return _demo_state["active"]
    code, out = core.run(["ufw", "status"])
    return code == 0 and "Status: active" in out


@bp.get("/")
def list_rules():
    return ok({"active": is_active(), "installed": DEMO or core.which("ufw"),
               "rules": query("SELECT * FROM fw_rules ORDER BY id DESC"),
               "ssh_port": ssh_port()})


@bp.post("/")
def add_rule():
    d = core.json_body(request)
    rule = {"action": d.get("action", "allow"), "port": str(d.get("port", "")).strip(),
            "proto": d.get("proto", "tcp"), "source": (d.get("source") or "").strip(),
            "note": str(d.get("note", ""))[:200]}
    check(rule["action"] in ("allow", "deny"), "Action must be allow or deny")
    check(rule["proto"] in ("tcp", "udp", "both"), "Protocol must be tcp, udp or both")
    check(rule["port"] or rule["source"], "Enter a port or an IP address")
    if rule["port"]:
        check(PORT_RE.match(rule["port"]), "Port must be a number or range like 8000:8100")
        for p in rule["port"].split(":"):
            check(1 <= int(p) <= 65535, "Port out of range")
        if ":" in rule["port"] and rule["proto"] == "both":
            raise PanelError("Port ranges need tcp or udp")
    if rule["source"]:
        check(core.IP_RE.match(rule["source"]), "Invalid IP address / CIDR")
    core.must(["ufw"] + ufw_args(rule))
    rid = execute("INSERT INTO fw_rules(port,proto,action,source,note,created) VALUES(?,?,?,?,?,?)",
                  (rule["port"], rule["proto"], rule["action"], rule["source"], rule["note"], int(time.time())))
    oplog("fw_add", " ".join(ufw_args(rule)))
    return ok({"id": rid}, "Rule added")


@bp.post("/<int:rid>/delete")
def delete_rule(rid):
    rule = query("SELECT * FROM fw_rules WHERE id=?", (rid,), one=True)
    check(rule, "Rule not found")
    panel_port = str(get_setting("port"))
    check(not (rule["port"] in (panel_port, ssh_port()) and rule["action"] == "allow" and not rule["source"]),
          "Refusing to remove the panel/SSH port rule (you would lock yourself out)")
    core.run(["ufw", "delete"] + ufw_args(rule))
    execute("DELETE FROM fw_rules WHERE id=?", (rid,))
    oplog("fw_delete", " ".join(ufw_args(rule)))
    return ok(msg="Rule deleted")


@bp.post("/toggle")
def toggle():
    if is_active():
        core.must(["ufw", "disable"])
        _demo_state["active"] = False
        oplog("fw_disable")
        return ok({"active": False}, "Firewall disabled")
    # always keep SSH and the panel reachable before enabling
    for port in (ssh_port(), str(get_setting("port"))):
        core.run(["ufw", "allow", f"{port}/tcp"])
    core.must(["ufw", "--force", "enable"])
    _demo_state["active"] = True
    oplog("fw_enable")
    return ok({"active": True}, "Firewall enabled")


def ssh_port():
    for txt in (core.read_file(SSH_DROPIN), core.read_file("/etc/ssh/sshd_config")):
        m = re.search(r"^\s*Port\s+(\d+)", txt, re.M)
        if m:
            return m.group(1)
    return "22"


@bp.get("/status")
def raw_status():
    code, out = core.run(["ufw", "status", "verbose"])
    return ok(out or ("[demo] Status: active" if DEMO else ""))


# ----- SSH hardening (written to a drop-in that sshd reads before the main config)
SSH_DROPIN = (os.path.join(core.DATA_DIR, "demo_sshd.conf") if DEMO else "/etc/ssh/sshd_config.d/00-eclat.conf")


def ssh_settings():
    vals = {"port": ssh_port(), "password_auth": True, "root_login": "yes"}
    for src in (core.read_file("/etc/ssh/sshd_config"), core.read_file(SSH_DROPIN)):
        for k, key in (("PasswordAuthentication", "password_auth"), ("PermitRootLogin", "root_login")):
            m = re.search(rf"^\s*{k}\s+(\S+)", src, re.M | re.I)
            if m:
                vals[key] = (m.group(1).lower() == "yes") if key == "password_auth" else m.group(1).lower()
    return vals


@bp.get("/ssh")
def ssh_get():
    has_key = DEMO or bool(core.read_file("/root/.ssh/authorized_keys").strip())
    return ok({**ssh_settings(), "has_key": has_key})


@bp.post("/ssh")
def ssh_set():
    d = core.json_body(request)
    port = int(d.get("port") or 22)
    check(port == 22 or 1024 <= port <= 65535, "SSH port must be 22 or 1024-65535")
    check(str(port) != str(get_setting("port")), "SSH port cannot be the same as the panel port")
    pw = bool(d.get("password_auth", True))
    root = d.get("root_login", "yes")
    check(root in ("yes", "no", "prohibit-password"), "Invalid root login option")
    if not pw:
        check(DEMO or core.read_file("/root/.ssh/authorized_keys").strip(),
              "Add an SSH key to /root/.ssh/authorized_keys before disabling password login")
    old = core.read_file(SSH_DROPIN, None) if os.path.exists(SSH_DROPIN) else None
    core.run(["ufw", "allow", f"{port}/tcp"])
    core.write_file(SSH_DROPIN, f"# Managed by Eclatrecon Panel\nPort {port}\n"
                    f"PasswordAuthentication {'yes' if pw else 'no'}\nPermitRootLogin {root}\n", 0o644)
    code, out = core.run(["sshd", "-t"])
    if code != 0:
        if old is None:
            os.remove(SSH_DROPIN)
        else:
            core.write_file(SSH_DROPIN, old)
        raise PanelError("SSH config test failed, change reverted:\n" + out)
    core.run(["systemctl", "daemon-reload"])
    core.run(["systemctl", "restart", "ssh.socket"])  # Ubuntu 22.10+ socket activation
    core.run(["systemctl", "restart", "ssh"])
    oplog("ssh_settings", f"port={port} password={pw} root={root}")
    return ok(msg=f"SSH updated. Keep this session open and test a new login on port {port}.")
