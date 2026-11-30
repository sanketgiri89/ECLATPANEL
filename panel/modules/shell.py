"""SSH / SFTP access for customers (cPanel "SSH Access") and a browser terminal that runs as the customer.

Access modes (per customer, only when the plan or an admin override allows SSH):
  off   - member of group eclat-nossh: sshd refuses the account (DenyUsers * in a Match block)
  sftp  - member of eclat-sftp: chrooted internal-sftp, no shell, no forwarding
  ssh   - member of eclat-ssh: login shell /bin/bash (no forwarding), unprivileged Linux user

Chroot design: sshd's ChrootDirectory must be root-owned and not group/other-writable along the whole path,
but customer homes are /www/customers/<u> owned <u>:<u> 750 (PHP-FPM, cron, nginx group access depend on it).
So the chroot is a root-owned skeleton /www/sftpjail/<u>/ that mirrors the real path, and the real home is
bind-mounted into it by a systemd .mount unit:
    /www/sftpjail/<u>                      root:root 755  <- ChrootDirectory
    /www/sftpjail/<u>/www/customers/<u>    bind mount of /www/customers/<u> (user-owned, unchanged)
Inside SFTP the customer therefore sees the same absolute path as everywhere else in the panel.

sshd config lives in a drop-in that only contains Match blocks. Every write is checked with `sshd -t` and by
comparing root's effective config (`sshd -T -C user=root,...`) before/after; any difference rolls back.
authorized_keys is written *as the customer* (runuser), so a symlinked ~/.ssh can never trick root.
"""
import os
import re
import json
import time
import base64
import shutil
import socket
import struct
import hashlib
import tempfile
import threading

from flask import Blueprint, request, session

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("ssh", __name__, url_prefix="/api/ssh")
ADMIN_PATHS = ("/api/ssh/admin",)

core.add_column("plans", "allow_ssh", "INTEGER DEFAULT 0")
core.ensure_schema("""
CREATE TABLE IF NOT EXISTS ssh_access (
    owner_id INTEGER PRIMARY KEY, mode TEXT DEFAULT 'off', password_auth INTEGER DEFAULT 0,
    has_password INTEGER DEFAULT 0, override INTEGER DEFAULT -1, applied TEXT DEFAULT '', updated INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS ssh_keys (
    id INTEGER PRIMARY KEY, owner_id INTEGER, name TEXT, type TEXT, bits INTEGER DEFAULT 0, pubkey TEXT,
    fingerprint TEXT, authorized INTEGER DEFAULT 1, created INTEGER);
""")

MODES = ("off", "sftp", "ssh")
GROUPS = {"off": "eclat-nossh", "sftp": "eclat-sftp", "ssh": "eclat-ssh"}
if DEMO:
    _DEMO_DIR = os.path.join(core.SERVER_DIR, "panel", "demo-ssh")
    DROPIN = os.path.join(_DEMO_DIR, "sshd_config.d", "eclat.conf")
    MAIN_CONF = os.path.join(_DEMO_DIR, "sshd_config")
    JAIL_ROOT = "/www/sftpjail"
    UNIT_DIR = os.path.join(_DEMO_DIR, "systemd")
else:
    DROPIN = "/etc/ssh/sshd_config.d/eclat.conf"
    MAIN_CONF = "/etc/ssh/sshd_config"
    JAIL_ROOT = "/www/sftpjail"
    UNIT_DIR = "/etc/systemd/system"
NOLOGIN = "/usr/sbin/nologin"
MAX_KEYS = 50
_cfg_lock = threading.Lock()
_sessions = {}          # uid -> set of open browser-shell websockets
_sess_lock = threading.Lock()


# --------------------------------------------------------------------------- state
def access_row(uid):
    r = query("SELECT * FROM ssh_access WHERE owner_id=?", (uid,), one=True)
    if not r:
        execute("INSERT OR IGNORE INTO ssh_access(owner_id,updated) VALUES(?,?)", (uid, int(time.time())))
        r = query("SELECT * FROM ssh_access WHERE owner_id=?", (uid,), one=True)
    return r


def plan_allows(user):
    p = core.plan_of(user)
    return bool(p and p.get("allow_ssh"))


def allowed(user, row=None):
    row = row or access_row(user["id"])
    if row["override"] in (0, 1):
        return bool(row["override"])
    return plan_allows(user)


def effective(user, row=None, force_off=False):
    row = row or access_row(user["id"])
    if force_off or user.get("status") == "suspended" or not allowed(user, row):
        return "off"
    return row["mode"] if row["mode"] in MODES else "off"


def target(d=None):
    """The customer an request acts on: always yourself as a customer; admins pick one with cid."""
    u = core.me()
    if u and u.get("role") == "customer":
        return u
    try:
        cid = int((d or {}).get("cid") or request.args.get("cid") or 0)
    except (TypeError, ValueError):
        cid = 0
    check(cid, "Choose a customer")
    c = core.user_by_id(cid)
    check(c and c["role"] == "customer", "Customer not found")
    return c


def need_allowed(user):
    if core.me() and core.me().get("role") == "customer":
        check(user.get("status") != "suspended", "This hosting account is suspended")
        check(allowed(user), "SSH access is not included in your plan - contact your hosting provider")


# --------------------------------------------------------------------------- public keys
KEY_TYPES = {"ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
             "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com"}
NAME_RE = re.compile(r"^[A-Za-z0-9 ._@+-]{1,40}$")
COMMENT_RE = re.compile(r"^[\x21-\x7e][\x20-\x7e]{0,199}$")
GEN_COMMENT_RE = re.compile(r"^[A-Za-z0-9@._+-]{1,64}$")


def _rd(buf, off):
    check(off + 4 <= len(buf), "Invalid public key data")
    n = struct.unpack(">I", buf[off:off + 4])[0]
    check(n <= 16384 and off + 4 + n <= len(buf), "Invalid public key data")
    return buf[off + 4:off + 4 + n], off + 4 + n


def _from_rfc4716(text):
    lines, body, cont = text.strip().splitlines(), [], False
    check(lines[-1].strip().startswith("---- END SSH2 PUBLIC KEY"), "Invalid SSH2 public key block")
    for ln in lines[1:-1]:
        ln = ln.strip()
        if cont or (":" in ln and not body):
            cont = ln.endswith("\\")
            continue
        body.append(ln)
    blob = "".join(body)
    try:
        ktype, _ = _rd(base64.b64decode(blob, validate=True), 0)
    except (ValueError, TypeError):
        raise PanelError("Invalid SSH2 public key block")
    return f"{ktype.decode('ascii', 'replace')} {blob}"


def parse_pubkey(text):
    """Strictly validate one OpenSSH public key. Returns dict(type, bits, line, fingerprint, comment)."""
    text = (text or "").strip()
    check(text, "Paste a public key")
    check(len(text) <= 16384, "Key is too long")
    check("PRIVATE KEY" not in text, "That is a PRIVATE key. Paste the public key (the .pub file) instead.")
    if text.startswith("---- BEGIN SSH2 PUBLIC KEY"):
        text = _from_rfc4716(text)
    check("\n" not in text and "\r" not in text, "Paste exactly one public key on a single line")
    parts = text.split(None, 2)
    check(len(parts) >= 2 and parts[0] in KEY_TYPES,
          "Unsupported key. Use an ssh-ed25519, ecdsa-sha2-* or ssh-rsa public key without options")
    try:
        blob = base64.b64decode(parts[1], validate=True)
    except (ValueError, TypeError):
        raise PanelError("The key data is not valid base64")
    ktype, off = _rd(blob, 0)
    check(ktype.decode("ascii", "replace") == parts[0], "Key type does not match the key data")
    kt, bits = parts[0], 0
    if kt == "ssh-ed25519":
        pk, off = _rd(blob, off)
        check(len(pk) == 32, "Invalid ed25519 key")
        bits = 256
    elif kt == "ssh-rsa":
        e, off = _rd(blob, off)
        n, off = _rd(blob, off)
        check(e and n, "Invalid RSA key")
        bits = int.from_bytes(n, "big").bit_length()
        check(bits >= 2048, f"RSA keys must be at least 2048 bits (this one is {bits})")
        check(bits <= 16384, "RSA key is too large")
    elif kt.startswith("ecdsa-sha2-") or kt == "sk-ecdsa-sha2-nistp256@openssh.com":
        curve, off = _rd(blob, off)
        want = kt.split("-")[-1].split("@")[0]
        check(curve.decode("ascii", "replace") == want, "Invalid ECDSA key (curve mismatch)")
        q, off = _rd(blob, off)
        check(q[:1] == b"\x04", "Invalid ECDSA key point")
        bits = {"nistp256": 256, "nistp384": 384, "nistp521": 521}[want]
    elif kt == "sk-ssh-ed25519@openssh.com":
        pk, off = _rd(blob, off)
        check(len(pk) == 32, "Invalid security-key ed25519 key")
        bits = 256
    if kt.startswith("sk-"):
        app, off = _rd(blob, off)
        check(app.startswith(b"ssh:"), "Invalid security-key application")
    check(off == len(blob), "Unexpected trailing data in the key")
    comment = parts[2].strip() if len(parts) > 2 else ""
    check(not comment or COMMENT_RE.match(comment), "Key comment contains unsupported characters")
    b64 = base64.b64encode(blob).decode()
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    return {"type": kt, "bits": bits, "fingerprint": fp, "comment": comment,
            "line": f"{kt} {b64}" + (f" {comment}" if comment else "")}


def _gen_crypto(comment, passphrase):
    """Generate with the cryptography package (no command line, no temp files). None if unavailable."""
    try:
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization as s
    except ImportError:
        return None
    k = Ed25519PrivateKey.generate()
    enc = s.BestAvailableEncryption(passphrase.encode()) if passphrase else s.NoEncryption()
    try:
        priv = k.private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, enc).decode()
    except UnsupportedAlgorithm:   # passphrase needs the bcrypt module
        return None
    pub = k.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode()
    return priv, f"{pub} {comment}"


def generate_ed25519(comment, passphrase):
    """Return (private_key_text, public_line). The private key is never written anywhere permanent.

    With a passphrase the cryptography package is preferred, so the passphrase never appears on a command line
    (other local users could read it from /proc). Otherwise ssh-keygen runs in a private 0700 temp dir.
    """
    if passphrase:
        res = _gen_crypto(comment, passphrase)
        if res:
            return res
    if not DEMO and core.which("ssh-keygen"):
        tmp = tempfile.mkdtemp(prefix="eclat-kg-")   # 0700, root
        try:
            path = os.path.join(tmp, "key")
            core.must(["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase or "", "-C", comment, "-f", path],
                      timeout=30)
            return core.read_file(path), core.read_file(path + ".pub").strip()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    res = _gen_crypto(comment, passphrase)
    check(res, "Key generation needs ssh-keygen (apt install openssh-client)"
          + (" or python3-bcrypt for passphrases" if passphrase else ""))
    return res


def key_rows(uid):
    return query("SELECT id,name,type,bits,fingerprint,authorized,created,pubkey FROM ssh_keys WHERE owner_id=? "
                 "ORDER BY id", (uid,))


def write_authorized(user):
    """Rewrite ~/.ssh/authorized_keys from the authorized keys in the database, running as the customer."""
    keys = query("SELECT pubkey FROM ssh_keys WHERE owner_id=? AND authorized=1 ORDER BY id", (user["id"],))
    content = ("# Managed by Eclatrecon Panel (SSH Access). Manual changes are replaced.\n"
               + "".join(k["pubkey"] + "\n" for k in keys))
    home = core.home_of(user)
    if DEMO:
        core.write_file(os.path.join(home, ".ssh", "authorized_keys"), content)
        return
    check(os.path.isdir(home), "The customer's home folder does not exist")
    script = ('umask 077; d="$1/.ssh"; mkdir -p "$d" && chmod 700 "$d" && '
              'cat > "$d/.authorized_keys.eclat" && chmod 600 "$d/.authorized_keys.eclat" && '
              'mv -f "$d/.authorized_keys.eclat" "$d/authorized_keys"')
    code, out = core.run(["runuser", "-u", user["username"], "--", "sh", "-c", script, "sh", home],
                         input=content, timeout=30)
    if code != 0:
        raise PanelError("Could not write authorized_keys: " + out)


# --------------------------------------------------------------------------- sshd configuration
def _sshd():
    return shutil.which("sshd") or ("/usr/sbin/sshd" if os.path.exists("/usr/sbin/sshd") else None)


def sshd_installed():
    return DEMO or bool(_sshd())


def include_ok():
    if DEMO:
        return True
    return bool(re.search(r"^\s*Include\s+/etc/ssh/sshd_config\.d/\*\.conf", core.read_file(MAIN_CONF), re.M | re.I))


def render_config():
    pw_users = []
    for r in query("SELECT a.*, u.username, u.status, u.plan_id, u.role, u.id uid FROM ssh_access a "
                   "JOIN users u ON u.id=a.owner_id WHERE u.role='customer' AND a.password_auth=1 AND a.has_password=1"):
        u = {"id": r["uid"], "username": r["username"], "status": r["status"], "plan_id": r["plan_id"], "role": r["role"]}
        if core.USER_RE.match(u["username"]) and effective(u, r) != "off":
            pw_users.append(u["username"])
    out = ["# Managed by Eclatrecon Panel (SSH Access). Do not edit - changes are overwritten.",
           "# Only Match blocks for panel customers live here; root/admin settings are never touched.", "",
           f"Match Group {GROUPS['off']}",
           "    DenyUsers *", "    PubkeyAuthentication no", "    PasswordAuthentication no",
           "    DisableForwarding yes", ""]
    if pw_users:
        out += [f"Match User {','.join(sorted(pw_users))} Group {GROUPS['sftp']},{GROUPS['ssh']}",
                "    PasswordAuthentication yes", ""]
    out += [f"Match Group {GROUPS['sftp']}",
            f"    ChrootDirectory {JAIL_ROOT}/%u",
            "    ForceCommand internal-sftp -d %d",
            "    DisableForwarding yes", "    PermitTTY no", "    PermitTunnel no", "    PermitUserRC no",
            "    PasswordAuthentication no", "",
            f"Match Group {GROUPS['ssh']}",
            "    DisableForwarding yes", "    PermitTunnel no", "    PermitUserRC no",
            "    PasswordAuthentication no", ""]
    return "\n".join(out)


def _root_view():
    code, out = core.run([_sshd() or "sshd", "-T", "-C", "user=root,host=localhost,addr=127.0.0.1"])
    return out if code == 0 else None


def reload_sshd():
    for unit in ("ssh.service", "sshd.service"):
        code, _ = core.run(["systemctl", "try-reload-or-restart", unit])
        if code == 0:
            return


def ensure_groups():
    for g in GROUPS.values():
        core.run(["groupadd", "-f", "-r", g])


def write_config():
    """Write the drop-in; validate; roll back on any failure or any change to root's effective config."""
    with _cfg_lock:
        new = render_config()
        old = core.read_file(DROPIN, None) if os.path.exists(DROPIN) else None
        if old == new:
            return
        if DEMO:
            core.write_file(DROPIN, new)
            return
        check(_sshd(), "OpenSSH server is not installed (apt install openssh-server)")
        check(include_ok(), "/etc/ssh/sshd_config has no 'Include /etc/ssh/sshd_config.d/*.conf' line. "
                            "Add it at the top of the file, then try again.")
        ensure_groups()
        before = _root_view()
        core.write_file(DROPIN, new, 0o644)

        def rollback():
            if old is None:
                os.remove(DROPIN)
            else:
                core.write_file(DROPIN, old, 0o644)

        code, out = core.run([_sshd(), "-t"])
        if code != 0:
            rollback()
            raise PanelError("SSH config test failed, change reverted:\n" + out)
        after = _root_view()
        if before is not None and after != before:
            rollback()
            raise PanelError("Refusing to apply: the change would alter root's SSH settings (reverted)")
        reload_sshd()


def ssh_port():
    if not DEMO and _sshd():
        code, out = core.run([_sshd(), "-T", "-C", "user=nobody,host=localhost,addr=127.0.0.1"])
        m = re.search(r"^port (\d+)", out or "", re.M) if code == 0 else None
        if m:
            return m.group(1)
    try:
        from modules.firewall import ssh_port as fw_port
        return str(fw_port())
    except Exception:  # noqa: BLE001
        return "22"


def public_host():
    h = request.host if request else ""
    if h.startswith("["):
        h = h[1:].split("]")[0]
    else:
        h = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    if not h or h in ("localhost", "127.0.0.1", "::1"):
        h = core.get_setting("public_host") or socket.gethostname()
    return h


# --------------------------------------------------------------------------- chroot jail (SFTP mode)
def _jail(user):
    home = core.home_of(user)
    base = f"{JAIL_ROOT}/{user['username']}"
    where = base + home
    check(re.match(r"^/[a-z0-9/]+$", where), "Unexpected home path for the SFTP jail")
    unit = where.strip("/").replace("/", "-") + ".mount"
    return home, base, where, unit


def _mounted(path):
    """True if path is a mount point. os.path.ismount() misses bind mounts within one filesystem."""
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            for line in f:
                if line.split(" ")[4] == path:   # jail paths are [a-z0-9/] only: no octal escapes to decode
                    return True
    except (OSError, IndexError):
        return os.path.ismount(path)
    return False


def _root_dir(path):
    """mkdir path owned root:root 755, refusing symlinks."""
    if not os.path.isdir(path):
        os.mkdir(path, 0o755)
    st = os.lstat(path)
    check(not os.path.islink(path), f"{path} is a symlink - refusing to use it")
    if st.st_uid != 0 or st.st_gid != 0:
        os.chown(path, 0, 0)
    os.chmod(path, 0o755)


def setup_jail(user):
    if DEMO:
        return
    home, base, where, unit = _jail(user)
    check(os.path.isdir(home), "The customer's home folder does not exist")
    st = os.stat(os.path.dirname(JAIL_ROOT))
    check(st.st_uid == 0 and not st.st_mode & 0o022,
          f"{os.path.dirname(JAIL_ROOT)} must be owned by root and not group/world writable for SFTP chroot")
    # create JAIL_ROOT, base and every mirror component, all root-owned
    path = JAIL_ROOT
    _root_dir(path)
    for comp in where[len(JAIL_ROOT):].strip("/").split("/"):
        path = f"{path}/{comp}"
        if _mounted(path):
            break
        _root_dir(path)
    core.write_file(os.path.join(UNIT_DIR, unit),
                    f"[Unit]\nDescription=Eclatrecon SFTP jail for {user['username']}\n"
                    "After=local-fs.target\n\n"
                    f"[Mount]\nWhat={home}\nWhere={where}\nType=none\nOptions=bind\n\n"
                    "[Install]\nWantedBy=multi-user.target\n", 0o644)
    core.run(["systemctl", "daemon-reload"])
    code, out = core.run(["systemctl", "enable", "--now", unit])
    check(code == 0 and _mounted(where), "Could not mount the SFTP jail: " + (out or "not mounted"))


def teardown_jail(user):
    if DEMO:
        return
    home, base, where, unit = _jail(user)
    upath = os.path.join(UNIT_DIR, unit)
    if os.path.exists(upath) or _mounted(where):
        core.run(["systemctl", "disable", "--now", unit])
        if os.path.exists(upath):
            os.remove(upath)
        core.run(["systemctl", "daemon-reload"])
    if _mounted(where):
        core.run(["umount", where])
    if _mounted(where):
        return  # still mounted: never remove anything below it
    # remove the empty skeleton bottom-up (rmdir only - never recursive deletes)
    path = where
    while len(path) > len(base) - 1 and path.startswith(base):
        try:
            os.rmdir(path)
        except OSError:
            break
        path = os.path.dirname(path)


# --------------------------------------------------------------------------- applying a customer's state
def kill_sessions(user):
    with _sess_lock:
        socks = list(_sessions.get(user["id"], ()))
    for ws in socks:
        try:
            ws.send("\r\n\x1b[31mSSH access was changed by the panel - session closed.\x1b[0m\r\n")
            ws.close()
        except Exception:  # noqa: BLE001
            pass
    if not DEMO:
        # sshd session processes run as the user after privilege separation ("sshd: user@pts/0", "sshd-session: ...")
        core.run(["pkill", "-KILL", "-u", user["username"], "-f", "^sshd"])


def apply_user(user, force_off=False, rewrite=True):
    """Bring the Linux account in line with the stored mode. Idempotent."""
    check(core.USER_RE.match(user["username"]), "Invalid customer username")
    row = access_row(user["id"])
    eff = effective(user, row, force_off)
    u = user["username"]
    if not DEMO:
        ensure_groups()
        if eff == "sftp":
            setup_jail(user)
        for mode, g in GROUPS.items():
            core.run(["gpasswd", "-a" if mode == eff else "-d", u, g])
        core.run(["usermod", "-s", "/bin/bash" if eff == "ssh" else NOLOGIN, u])
        if eff == "off" or not row["password_auth"]:
            core.run(["usermod", "-L", u])
        elif row["has_password"]:
            core.run(["usermod", "-U", u])
        if eff != "sftp":
            teardown_jail(user)
    if rewrite:
        write_config()
    if row["applied"] and row["applied"] != eff:
        kill_sessions(user)
    execute("UPDATE ssh_access SET applied=?, updated=? WHERE owner_id=?", (eff, int(time.time()), user["id"]))
    return eff


def reconcile(user):
    """Re-apply if the plan, an override or suspension changed what is allowed since the last apply."""
    row = access_row(user["id"])
    # applied == '' (never applied, e.g. a new customer) also triggers: every customer must end up in a group,
    # otherwise a key dropped into ~/.ssh/authorized_keys via the file manager could be used for port forwarding.
    if effective(user, row) != row["applied"]:
        try:
            apply_user(user)
        except PanelError as e:
            core.log.warning("ssh reconcile %s: %s", user["username"], e)


def reconcile_all():
    for c in query("SELECT * FROM users WHERE role='customer'"):
        if core.USER_RE.match(c["username"]):
            reconcile(c)


if not DEMO:   # bring every customer into a known SSH state once at startup (new customers, plan changes)
    threading.Thread(target=lambda: (time.sleep(5), reconcile_all()), daemon=True).start()


# hooks called by modules/accounts.py
def on_customer_create(uid):
    """Not called by accounts.py yet (see report); reconcile() covers it meanwhile."""
    user = core.user_by_id(uid)
    if user and user.get("role") == "customer":
        apply_user(user)


def on_customer_plan_change(uid):
    on_customer_create(uid)


def on_customer_suspend(uid, on):
    user = core.user_by_id(uid)
    if not user or user.get("role") != "customer":
        return
    apply_user(user, force_off=bool(on))
    if on:
        kill_sessions(user)


def on_customer_delete(uid):
    user = core.user_by_id(uid)
    if not user or user.get("role") != "customer" or not core.USER_RE.match(user["username"]):
        return
    kill_sessions(user)
    if not DEMO:
        teardown_jail(user)
        for g in GROUPS.values():
            core.run(["gpasswd", "-d", user["username"], g])
        core.run(["usermod", "-L", "-s", NOLOGIN, user["username"]])
    execute("DELETE FROM ssh_keys WHERE owner_id=?", (uid,))
    execute("DELETE FROM ssh_access WHERE owner_id=?", (uid,))
    try:
        write_config()
    except PanelError as e:
        core.log.warning("ssh config after delete: %s", e)


# --------------------------------------------------------------------------- API
def state(user):
    row = access_row(user["id"])
    home, port, host = core.home_of(user), ssh_port(), public_host()
    eff = effective(user, row)
    u = user["username"]
    keys = key_rows(user["id"])
    for k in keys:
        k["comment"] = (k.pop("pubkey").split(None, 2) + [""])[2]
    return {"customer": {"id": user["id"], "username": u, "status": user.get("status")},
            "allowed": allowed(user, row), "plan_allows": plan_allows(user), "override": row["override"],
            "mode": row["mode"], "effective": eff, "password_auth": bool(row["password_auth"]),
            "has_password": bool(row["has_password"]), "keys": keys,
            "terminal": allowed(user, row) and user.get("status") != "suspended",
            "info": {"host": host, "port": port, "username": u, "home": home,
                     "sftp": f"sftp -P {port} {u}@{host}",
                     "scp": f"scp -P {port} ./index.html {u}@{host}:{home}/",
                     "ssh": f"ssh -p {port} {u}@{host}",
                     "rsync": f'rsync -avz -e "ssh -p {port}" ./site/ {u}@{host}:{home}/example.com/'}}


@bp.get("/")
def get_state():
    u = core.me()
    if u["role"] == "customer" or request.args.get("cid"):
        t = target()
        reconcile(t)
        return ok(state(core.user_by_id(t["id"])))
    plans = query("SELECT id,name,allow_ssh FROM plans ORDER BY id")
    pmap = {p["id"]: p for p in plans}
    out = []
    for c in query("SELECT * FROM users WHERE role='customer' ORDER BY id DESC"):
        reconcile(c)
        row = access_row(c["id"])
        nk = query("SELECT COUNT(*) n FROM ssh_keys WHERE owner_id=?", (c["id"],), one=True)["n"]
        out.append({"id": c["id"], "username": c["username"], "status": c["status"],
                    "plan": pmap.get(c["plan_id"], {}).get("name", "-"), "plan_allows": plan_allows(c),
                    "override": row["override"], "allowed": allowed(c, row), "mode": row["mode"],
                    "effective": effective(c, row), "password_auth": bool(row["password_auth"]), "keys": nk})
    return ok({"admin": True, "customers": out, "plans": plans,
               "server": {"installed": sshd_installed(), "include_ok": include_ok(), "port": ssh_port(),
                          "host": public_host(), "dropin": DROPIN, "jail_root": JAIL_ROOT}})


@bp.post("/mode")
def set_mode():
    d = core.json_body(request)
    t = target(d)
    need_allowed(t)
    mode = d.get("mode")
    check(mode in MODES, "Mode must be off, sftp or ssh")
    access_row(t["id"])
    old = access_row(t["id"])["mode"]
    execute("UPDATE ssh_access SET mode=? WHERE owner_id=?", (mode, t["id"]))
    try:
        eff = apply_user(t)
    except PanelError:
        execute("UPDATE ssh_access SET mode=? WHERE owner_id=?", (old, t["id"]))
        raise
    oplog("ssh_mode", f"{t['username']}: {mode}")
    label = {"off": "SSH and SFTP access turned off", "sftp": "SFTP-only access enabled", "ssh": "SSH shell access enabled"}
    msg = label[mode] if eff == mode else f"Saved. Access stays off until SSH is allowed for {t['username']}."
    return ok(state(core.user_by_id(t["id"])), msg)


@bp.post("/password")
def set_password():
    d = core.json_body(request)
    t = target(d)
    need_allowed(t)
    enable = d.get("enable") in (True, 1, "1", "true", "on")
    if enable:
        pw = d.get("password") or ""
        check(10 <= len(pw) <= 128, "Password must be 10-128 characters")
        check(all(32 <= ord(ch) < 127 for ch in pw), "Use printable ASCII characters only")
        check(t["username"].lower() not in pw.lower(), "Password must not contain the username")
        if not DEMO:
            code, out = core.run(["chpasswd"], input=f"{t['username']}:{pw}\n")
            check(code == 0, "Could not set the password: " + out)
        execute("UPDATE ssh_access SET password_auth=1, has_password=1 WHERE owner_id=?", (t["id"],))
    else:
        if not DEMO:
            core.run(["usermod", "-L", t["username"]])
        execute("UPDATE ssh_access SET password_auth=0 WHERE owner_id=?", (t["id"],))
    apply_user(t)
    oplog("ssh_password", f"{t['username']}: {'on' if enable else 'off'}")
    return ok(state(core.user_by_id(t["id"])), "Password login enabled" if enable else "Password login disabled")


def _add_key(t, name, info, authorize=True):
    check(NAME_RE.match(name or ""), "Key name: 1-40 letters, numbers, spaces or . _ @ + -")
    n = query("SELECT COUNT(*) n FROM ssh_keys WHERE owner_id=?", (t["id"],), one=True)["n"]
    check(n < MAX_KEYS, f"At most {MAX_KEYS} keys per account")
    check(not query("SELECT id FROM ssh_keys WHERE owner_id=? AND fingerprint=?", (t["id"], info["fingerprint"]),
                    one=True), "This key is already added")
    kid = execute("INSERT INTO ssh_keys(owner_id,name,type,bits,pubkey,fingerprint,authorized,created) "
                  "VALUES(?,?,?,?,?,?,?,?)", (t["id"], name, info["type"], info["bits"], info["line"],
                                              info["fingerprint"], 1 if authorize else 0, int(time.time())))
    if authorize:
        try:
            write_authorized(t)
        except PanelError:
            execute("DELETE FROM ssh_keys WHERE id=?", (kid,))
            raise
    oplog("ssh_key_add", f"{t['username']}: {name} {info['fingerprint']}")
    return kid


@bp.post("/keys")
def add_key():
    d = core.json_body(request)
    t = target(d)
    need_allowed(t)
    info = parse_pubkey(d.get("pubkey"))
    name = (d.get("name") or info["comment"] or "key").strip()[:40]
    name = re.sub(r"[^A-Za-z0-9 ._@+-]", "_", name)
    _add_key(t, name, info, d.get("authorize", True) not in (False, 0, "0", "false"))
    return ok(state(core.user_by_id(t["id"])), "Key added")


@bp.post("/keys/generate")
def gen_key():
    d = core.json_body(request)
    t = target(d)
    need_allowed(t)
    name = (d.get("name") or "").strip()
    check(NAME_RE.match(name), "Key name: 1-40 letters, numbers, spaces or . _ @ + -")
    pp = d.get("passphrase") or ""
    check(not pp or 8 <= len(pp) <= 128, "Passphrase must be 8-128 characters (or empty)")
    check(all(32 <= ord(ch) < 127 for ch in pp), "Passphrase: printable ASCII only")
    comment = f"{t['username']}@{re.sub(r'[^A-Za-z0-9._-]', '-', name)}"[:64]
    check(GEN_COMMENT_RE.match(comment), "Invalid key name")
    priv, pub = generate_ed25519(comment, pp)
    info = parse_pubkey(pub)
    _add_key(t, name, info, True)
    # the private key is returned once and never stored on the server
    return ok({"private_key": priv, "public_key": info["line"], "fingerprint": info["fingerprint"],
               "filename": "id_ed25519_" + re.sub(r"[^A-Za-z0-9_-]", "_", name)[:30]},
              "Key generated - download the private key now, it is not stored on the server")


def get_key(kid):
    k = query("SELECT * FROM ssh_keys WHERE id=?", (kid,), one=True)
    k = core.own(k, "Key")
    owner = core.user_by_id(k["owner_id"])
    check(owner and owner["role"] == "customer", "Key not found")
    return k, owner


@bp.post("/keys/<int:kid>/authorize")
def authorize_key(kid):
    k, owner = get_key(kid)
    on = core.json_body(request).get("on") in (True, 1, "1", "true", "on")
    if on:
        need_allowed(owner)
    execute("UPDATE ssh_keys SET authorized=? WHERE id=?", (1 if on else 0, kid))
    try:
        write_authorized(owner)
    except PanelError:
        execute("UPDATE ssh_keys SET authorized=? WHERE id=?", (k["authorized"], kid))
        raise
    oplog("ssh_key_authorize" if on else "ssh_key_deauthorize", f"{owner['username']}: {k['name']}")
    return ok(state(owner), "Key authorized" if on else "Key deauthorized")


@bp.post("/keys/<int:kid>/delete")
def delete_key(kid):
    k, owner = get_key(kid)
    execute("DELETE FROM ssh_keys WHERE id=?", (kid,))
    if k["authorized"]:
        write_authorized(owner)
    oplog("ssh_key_delete", f"{owner['username']}: {k['name']}")
    return ok(state(owner), "Key deleted")


# ----- admin
@bp.post("/admin/allow")
def admin_allow():
    core.admin_only()
    d = core.json_body(request)
    t = target(d)
    try:
        ov = int(d.get("override"))
    except (TypeError, ValueError):
        ov = -2
    check(ov in (-1, 0, 1), "override must be -1 (follow plan), 0 (deny) or 1 (allow)")
    access_row(t["id"])
    execute("UPDATE ssh_access SET override=? WHERE owner_id=?", (ov, t["id"]))
    apply_user(t)
    oplog("ssh_override", f"{t['username']}: {ov}")
    return ok(msg={-1: "Following the plan", 0: "SSH blocked for this customer", 1: "SSH allowed for this customer"}[ov])


@bp.post("/admin/plan")
def admin_plan():
    core.admin_only()
    d = core.json_body(request)
    try:
        pid = int(d.get("plan_id") or 0)
    except (TypeError, ValueError):
        pid = 0
    p = query("SELECT * FROM plans WHERE id=?", (pid,), one=True)
    check(p, "Plan not found")
    on = 1 if d.get("allow") in (True, 1, "1", "true", "on") else 0
    execute("UPDATE plans SET allow_ssh=? WHERE id=?", (on, pid))
    errors = []
    for c in query("SELECT * FROM users WHERE role='customer' AND plan_id=?", (pid,)):
        try:
            apply_user(c)
        except PanelError as e:
            errors.append(f"{c['username']}: {e}")
    oplog("ssh_plan", f"{p['name']}: {on}")
    check(not errors, "Saved, but some accounts failed to update:\n" + "\n".join(errors))
    return ok(msg=f"SSH {'included in' if on else 'removed from'} the {p['name']} plan")


@bp.post("/admin/reapply")
def admin_reapply():
    core.admin_only()
    errors = []
    for c in query("SELECT * FROM users WHERE role='customer'"):
        try:
            apply_user(c, rewrite=False)
        except PanelError as e:
            errors.append(f"{c['username']}: {e}")
    write_config()
    oplog("ssh_reapply", f"{len(errors)} errors")
    check(not errors, "Some accounts failed:\n" + "\n".join(errors))
    return ok(msg="SSH configuration rebuilt for all customers")


# --------------------------------------------------------------------------- browser terminal (/ws/shell)
def shell_argv(user):
    u, home = user["username"], core.home_of(user)
    env = {"HOME": home, "USER": u, "LOGNAME": u, "SHELL": "/bin/bash", "TERM": "xterm-256color",
           "LANG": "C.UTF-8", "PATH": "/usr/local/bin:/usr/bin:/bin"}
    if core.which("systemd-run") and os.path.isdir("/run/systemd/system"):
        argv = ["systemd-run", "--pty", "--quiet", "--wait", "--collect", f"--uid={u}", f"--gid={u}",
                f"--slice=eclat-{u}.slice", "-p", f"WorkingDirectory={home}", "-p", "NoNewPrivileges=yes"]
        for k, v in env.items():
            argv += ["-E", f"{k}={v}"]
        return argv + ["/bin/bash", "-l"], "/"
    return ["runuser", "-u", u, "--", "env", "-i", *[f"{k}={v}" for k, v in env.items()], "/bin/bash", "-l"], home


def demo_shell(ws, user):
    u, home = user["username"], core.home_of(user)
    prompt = f"\x1b[32m{u}@eclat\x1b[0m:\x1b[34m~\x1b[0m$ "
    ws.send(f"\r\n\x1b[2mEclatrecon Panel - shell for {u} (demo mode, commands are simulated)\x1b[0m\r\n{prompt}")
    fake = {"whoami": u, "pwd": home, "id": f"uid=1001({u}) gid=1001({u}) groups=1001({u}),998(eclat-ssh)",
            "ls": "example.com  logs  tmp", "uname -a": "Linux eclat 6.8.0-49-generic x86_64 GNU/Linux",
            "hostname": "eclat", "php -v": "PHP 8.3.6 (cli)", "df -h ~": "Filesystem  Size  Used Avail Use%\r\n/dev/vda1    80G   21G   59G  27%",
            "help": "Demo shell: try whoami, pwd, id, ls, uname -a, php -v, df -h ~, date, exit"}
    line = ""
    while True:
        raw = ws.receive()
        if raw is None:
            return
        msg = json.loads(raw)
        if msg.get("t") != "i":
            continue
        for ch in msg.get("d", ""):
            if ch in "\r\n":
                cmd = line.strip()
                line = ""
                if cmd == "exit":
                    ws.send("\r\nlogout\r\n")
                    ws.close()
                    return
                if cmd == "clear":
                    ws.send("\x1b[2J\x1b[H" + prompt)
                    continue
                res = time.strftime("%a %b %d %H:%M:%S UTC %Y") if cmd == "date" else fake.get(cmd)
                if res is None and cmd:
                    res = f"[demo] {cmd}: not executed in demo mode"
                ws.send("\r\n" + (res + "\r\n" if res else "") + prompt)
            elif ch == "\x7f":
                if line:
                    line = line[:-1]
                    ws.send("\b \b")
            elif ch == "\x03":
                line = ""
                ws.send("^C\r\n" + prompt)
            elif ch >= " ":
                line += ch
                ws.send(ch)


def init_ws(app):
    from flask_sock import Sock
    from urllib.parse import urlparse
    sock = Sock(app)

    @sock.route("/ws/shell")
    def shell_ws(ws):
        from flask import g
        origin = request.headers.get("Origin", "")
        me = getattr(g, "user", None)
        if not session.get("uid") or not me or (origin and urlparse(origin).netloc != request.host):
            ws.close()
            return
        user = None
        try:
            if me["role"] == "admin":
                user = target()               # admin opens a customer's shell with ?cid=
                via = f"admin {me['username']}"
            else:
                user = me
                via = f"impersonated by admin #{session.get('imp_admin')}" if session.get("imp_admin") else "customer"
                check(user.get("status") != "suspended", "This hosting account is suspended")
                if not session.get("imp_admin"):
                    check(allowed(user), "SSH access is not included in your plan - contact your hosting provider")
            check(core.USER_RE.match(user["username"]), "Invalid customer username")
            check(DEMO or os.path.isdir(core.home_of(user)), "The customer's home folder does not exist")
            oplog("shell_open", f"{user['username']} ({via})")
            with _sess_lock:
                _sessions.setdefault(user["id"], set()).add(ws)
            if DEMO:
                demo_shell(ws, user)
            else:
                from modules.terminal import pty_run
                argv, cwd = shell_argv(user)
                pty_run(ws, argv, cwd, {"TERM": "xterm-256color", "LANG": "C.UTF-8",
                                        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"})
        except PanelError as e:
            try:
                ws.send(f"\r\n\x1b[31m{e}\x1b[0m\r\n")
                ws.close()
            except Exception:  # noqa: BLE001
                pass
        finally:
            if user:
                with _sess_lock:
                    _sessions.get(user["id"], set()).discard(ws)
