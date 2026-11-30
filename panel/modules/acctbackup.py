"""Full account backups + remote backup destinations (cPanel Backup Wizard / JetBackup style).

One archive per account (a customer, or the administrator's own items, account name "admin"):

    <account>_<kind>_<YYYYmmdd_HHMMSS>.tar[.enc]          kind = full | home | databases | email
      manifest.json               format, version, created, account, item lists, counts, sha256 per part,
                                  HMAC-SHA256 signature made with this panel's private key
      home.tar.gz                 customer: the whole home (minus tmp/), admin: admin site + app folders under /www
      meta/databases.json         database names, users, passwords
      mysql/<db>.sql.gz           mysqldump per MySQL/MariaDB database
      pgsql/<db>.sql.gz           pg_dump --clean per PostgreSQL database
      mail/settings.json          mail domains, mailboxes (password hashes), forwarders, autoresponders, spam rules
      mail/boxes/<email>.tar.gz   maildir per mailbox
      mail/dkim/<domain>.tar.gz   DKIM keys
      dns/zones.json              zones + records
      cron/jobs.json              cron jobs
      sites/sites.json            website rows + site_ext settings
      sites/vhost/<domain>.tar.gz per-site nginx snippets (core.VHOST_EXT_DIR/<domain>)
      ssl/<domain>.json           certificate chain + private key
      apps/apps.json              runtime apps (Node.js / Python / ... services)

Encryption: the whole .tar is run through `openssl enc -aes-256-cbc -pbkdf2 -salt` with a passphrase the user
keeps (decrypt by hand with `openssl enc -d -aes-256-cbc -pbkdf2 -in X.tar.enc -out X.tar`). The panel stores
only a hint - except for scheduled encrypted backups, whose passphrase must sit in a root-only 0600 key file.

Restores verify every sha256 before touching anything. Archives a customer could have tampered with (not signed
by this panel for that account) never restore nginx snippets or DKIM keys, and an unsigned archive is never
restored into the administrator's items without an explicit "trust" flag. Customer home files are extracted by a
child process running as the customer's Linux user; absolute paths, `..` and links are rejected/skipped.

Remote destinations use rclone with one config file per destination (0600) in DATA_DIR/acctbackup/rclone.
Incremental backups are not implemented: every archive is self-contained.
"""
import os
import re
import sys
import json
import time
import gzip
import hmac
import shlex
import shutil
import socket
import hashlib
import tarfile
import secrets
import tempfile
import threading
import ipaddress
import subprocess
from contextlib import contextmanager

from flask import Blueprint, request, send_file

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("acctbackup", __name__, url_prefix="/api/acctbackup")
ADMIN_PATHS = ("/api/acctbackup/settings", "/api/acctbackup/import")

FORMAT, VERSION = "eclat-acctbackup", 1
KINDS = {"full": ("home", "mysql", "pgsql", "mail", "dns", "cron", "sites", "ssl", "apps"),
         "home": ("home",), "databases": ("mysql", "pgsql"), "email": ("mail",)}
KIND_LABEL = {"full": "Full account", "home": "Home files", "databases": "Databases", "email": "Email"}
PART_TOP = {"home.tar.gz", "meta", "mysql", "pgsql", "mail", "dns", "cron", "sites", "ssl", "apps"}
ACCOUNT_RE = re.compile(r"^[a-z][a-z0-9]{2,15}$")
FILE_RE = re.compile(r"^([a-z][a-z0-9]{2,15})_(full|home|databases|email)_(\d{8}_\d{6})\.tar(\.enc)?$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
PART_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
PWHASH_RE = re.compile(r"^\$(1|5|6|2[abxy]?|y|7)\$[A-Za-z0-9./$=+-]{8,300}$")
FWD_SRC_RE = re.compile(r"^([a-z0-9._%+-]{1,64})?@([a-z0-9-]+\.)+[a-z]{2,63}$")
DEFINER_RE = re.compile(rb"DEFINER\s*=\s*`[^`]*`@`[^`]*`\s*|DEFINER\s*=\s*'[^']*'@'[^']*'\s*|DEFINER\s*=\s*[A-Za-z0-9_.%]+@[A-Za-z0-9_.%]+\s*")
HOME_SKIP = {"tmp", ".cache"}

ROOT = os.path.join(core.BACKUP_DIR, "accounts")          # archives: ROOT/<account>/<file>
WORK = os.path.join(ROOT, ".work")
STATE = os.path.join(core.DATA_DIR, "acctbackup")         # hmac key, rclone configs, schedule key files
RCLONE_DIR = os.path.join(STATE, "rclone")
KEY_DIR = os.path.join(STATE, "keys")
DEMO_REMOTE = os.path.join(core.SERVER_DIR, "demo-remote")
CRON = os.path.join(os.path.dirname(core.CRON_FILE), "eclatpanel-acctbackup")
for _d in (ROOT, WORK, STATE, RCLONE_DIR, KEY_DIR):
    os.makedirs(_d, exist_ok=True)
    if not DEMO:
        os.chmod(_d, 0o700)

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS acct_backups (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, account TEXT, kind TEXT, file TEXT UNIQUE, size INTEGER DEFAULT 0,
    parts TEXT DEFAULT '[]', items TEXT DEFAULT '{}', counts TEXT DEFAULT '{}', encrypted INTEGER DEFAULT 0,
    hint TEXT DEFAULT '', signed INTEGER DEFAULT 0, schedule_id INTEGER DEFAULT 0, dest_id INTEGER DEFAULT 0,
    remote_status TEXT DEFAULT '', remote_at INTEGER DEFAULT 0, origin TEXT DEFAULT 'local', note TEXT DEFAULT '',
    expires INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS acct_schedules (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, scope TEXT DEFAULT 'account', kind TEXT DEFAULT 'full',
    freq TEXT DEFAULT 'daily', at TEXT DEFAULT '02:30', dow INTEGER DEFAULT 6, dom INTEGER DEFAULT 1,
    keep INTEGER DEFAULT 7, keep_remote INTEGER DEFAULT 7, dest_id INTEGER DEFAULT 0, encrypt INTEGER DEFAULT 0,
    hint TEXT DEFAULT '', enabled INTEGER DEFAULT 1, last_run INTEGER DEFAULT 0, last_status TEXT DEFAULT '',
    created INTEGER);
CREATE TABLE IF NOT EXISTS acct_dests (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, name TEXT, type TEXT, conf TEXT DEFAULT '{}',
    shared INTEGER DEFAULT 0, last_test INTEGER DEFAULT 0, last_ok INTEGER DEFAULT 0, last_msg TEXT DEFAULT '',
    created INTEGER);
""")

DEFAULT_CONF = {"customer_dests": "off", "plans": [], "on_delete": "keep", "keep_days": 30,
                "max_archives": 10, "max_schedules": 3}

_busy = set()
_busy_lock = threading.Lock()


# --------------------------------------------------------------------------- small helpers
def conf():
    try:
        return {**DEFAULT_CONF, **json.loads(core.get_setting("acctbackup_conf", "{}"))}
    except ValueError:
        return dict(DEFAULT_CONF)


def write_secret(path, text):
    """Create/replace a file that is 0600 from the first byte (never world-readable, even briefly)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if not DEMO:
        os.chmod(path, 0o600)


def hmac_key():
    p = os.path.join(STATE, "hmac.key")
    if not os.path.exists(p):
        write_secret(p, secrets.token_hex(32))
    return core.read_file(p).strip().encode()


def sign(manifest):
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return hmac.new(hmac_key(), json.dumps(body, sort_keys=True, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def table_exists(t):
    return bool(query("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (t,), one=True))


def jl(v, default):
    try:
        return json.loads(v) if v else default
    except ValueError:
        return default


def is_customer(u):
    return bool(u) and u.get("role") == "customer"


def account_of(user):
    return user["username"] if is_customer(user) else "admin"


def uid_of(user):
    return user["id"] if is_customer(user) else 0


def admin_base():
    return os.path.dirname(core.WWW_ROOT)       # /www


def base_of(user):
    return core.home_of(user) if is_customer(user) else admin_base()


def under(path, base):
    path, base = os.path.realpath(path), os.path.realpath(base)
    return path == base or path.startswith(base + os.sep)


def user_for_account(acct):
    if acct == "admin":
        return None
    u = query("SELECT * FROM users WHERE username=? AND role='customer'", (acct,), one=True)
    check(u, f"The account {acct} no longer exists - restore it as a new customer instead")
    return u


def mkwork():
    p = os.path.join(WORK, secrets.token_hex(8))
    os.makedirs(p)
    return p


def safe_parts(name):
    n = (name or "").replace("\\", "/")
    check(not n.startswith("/") and not (len(n) > 1 and n[1] == ":") and "\x00" not in n,
          f"Unsafe path in archive: {n[:200]}")
    parts = [x for x in n.split("/") if x not in ("", ".")]
    check(parts and ".." not in parts, f"Unsafe path in archive: {n[:200]}")
    return parts


def load_json(wd, rel, default):
    p = os.path.join(wd, *rel.split("/"))
    if not os.path.isfile(p):
        return default
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except ValueError:
        return default


def dump_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)


@contextmanager
def busy(acct):
    with _busy_lock:
        check(acct not in _busy, f"Another backup or restore of {acct} is already running")
        _busy.add(acct)
    try:
        yield
    finally:
        with _busy_lock:
            _busy.discard(acct)


def valid_pass(pw):
    pw = str(pw or "")
    check(8 <= len(pw) <= 256 and not any(c in pw for c in "\r\n\x00"),
          "Passphrase: 8-256 characters on one line")
    return pw


def owns_site_domain(uid, domain):
    for s in query("SELECT domain, aliases FROM sites WHERE owner_id=?", (uid,)):
        names = [s["domain"]] + (s["aliases"] or "").split()
        names += [n[4:] for n in names if n.startswith("www.")]
        if domain in names:
            return True
    return False


# --------------------------------------------------------------------------- safe extraction
# This source runs in-process (root extraction into panel-controlled folders) and as a child process with the
# customer's uid/gid (home files), so a crafted archive can never write outside what that user could write anyway.
EXTRACT_SRC = r'''
import os, sys, json, tarfile
def _parts(name):
    n = name.replace("\\", "/")
    if n.startswith("/") or (len(n) > 1 and n[1] == ":") or "\x00" in n:
        return None
    p = [x for x in n.split("/") if x not in ("", ".")]
    if not p or ".." in p:
        return None
    return p
def _dir(dest, parts):
    cur = dest
    for x in parts:
        cur = os.path.join(cur, x)
        if os.path.islink(cur):
            return None
        if not os.path.exists(cur):
            os.mkdir(cur, 0o755)
        elif not os.path.isdir(cur):
            return None
    return cur
def extract(fileobj, dest, prefixes=None, mode="r:gz"):
    done = skipped = 0
    if os.path.islink(dest):
        raise ValueError("destination is a symlink")
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(fileobj=fileobj, mode=mode) as t:
        for m in t:
            p = _parts(m.name)
            if p is None:
                raise ValueError("unsafe path in archive: " + m.name[:200])
            rel = "/".join(p)
            if prefixes and not any(rel == q or rel.startswith(q + "/") for q in prefixes):
                continue
            if not (m.isfile() or m.isdir()):
                skipped += 1
                continue
            if m.isdir():
                if _dir(dest, p) is None:
                    skipped += 1
                continue
            parent = _dir(dest, p[:-1])
            if parent is None:
                skipped += 1
                continue
            target = os.path.join(parent, p[-1])
            if os.path.islink(target):
                os.unlink(target)
            elif os.path.isdir(target):
                skipped += 1
                continue
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            fd = os.open(target, flags, 0o644)
            src = t.extractfile(m)
            with os.fdopen(fd, "wb") as out:
                while True:
                    b = src.read(1 << 20)
                    if not b:
                        break
                    out.write(b)
            try:
                os.chmod(target, m.mode & 0o777)
                os.utime(target, (m.mtime, m.mtime))
            except OSError:
                pass
            done += 1
    return done, skipped
if __name__ == "__main__":
    try:
        d, s = extract(sys.stdin.buffer, sys.argv[1], json.loads(sys.argv[2]) or None, "r|gz")
    except Exception as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(2)
    print(json.dumps({"done": d, "skipped": s}))
'''
_ns = {"__name__": "acctbackup_extract"}
exec(compile(EXTRACT_SRC, "acctbackup_extract", "exec"), _ns)  # noqa: S102 - our own constant source
_extract = _ns["extract"]


def validate_tgz(tgz):
    """Reject the whole part if any member has an absolute path or `..`; returns (member names, links)."""
    names, links = [], 0
    try:
        with tarfile.open(tgz, "r:gz") as t:
            for m in t:
                p = safe_parts(m.name)
                if m.issym() or m.islnk():
                    links += 1
                    continue
                names.append("/".join(p))
    except (tarfile.TarError, OSError, EOFError) as e:
        raise PanelError(f"Damaged archive part {os.path.basename(tgz)}: {e}")
    return names, links


def extract_root(tgz, dest, prefixes=None):
    validate_tgz(tgz)
    with open(tgz, "rb") as f:
        try:
            return _extract(f, dest, prefixes)
        except ValueError as e:
            raise PanelError(str(e))


def extract_as(user, tgz, dest, prefixes=None):
    """Extract as the customer's Linux user (production): a hostile archive gains nothing over a shell login."""
    py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
    with open(tgz, "rb") as f:
        p = subprocess.run([py, "-I", "-c", EXTRACT_SRC, dest, json.dumps(prefixes or [])], stdin=f,
                           capture_output=True, user=user["username"], group=user["username"], extra_groups=[],
                           umask=0o022, cwd="/", timeout=12 * 3600)
    lines = p.stdout.decode(errors="replace").strip().splitlines()
    try:
        res = json.loads(lines[-1]) if lines else {}
    except ValueError:
        res = {}
    if p.returncode != 0 or "error" in res:
        raise PanelError("Extract failed: " + (res.get("error") or p.stderr.decode(errors="replace")[-500:]))
    return res.get("done", 0), res.get("skipped", 0)


def tar_filter(counter):
    def f(ti):
        if not (ti.isfile() or ti.isdir() or ti.issym()):
            return None
        if ti.isfile():
            counter[0] += 1
            counter[1] += ti.size
        return ti
    return f


def tar_dir(src, out, counter=None):
    counter = counter if counter is not None else [0, 0]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with tarfile.open(out, "w:gz") as t:
        if os.path.isdir(src) and not os.path.islink(src):
            for name in sorted(os.listdir(src)):
                t.add(os.path.join(src, name), arcname=name, filter=tar_filter(counter))
    return counter


# --------------------------------------------------------------------------- encryption
DEMO_MAGIC = b"Salted__"


def encrypt(src, dst, pw):
    if DEMO:   # demo: real file with an openssl-like header so the flow (and wrong passphrases) can be tried
        salt = secrets.token_bytes(8)
        with open(src, "rb") as i, open(dst, "wb") as o:
            o.write(DEMO_MAGIC + salt + hashlib.sha256(salt + pw.encode()).digest())
            shutil.copyfileobj(i, o)
        return
    code, out = core.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", src, "-out", dst,
                          "-pass", "stdin"], input=pw + "\n", timeout=12 * 3600)
    if code != 0:
        raise PanelError("Encryption failed: " + out[-300:])
    os.chmod(dst, 0o600)


def decrypt(src, dst, pw):
    if DEMO:
        with open(src, "rb") as i:
            head = i.read(48)
            check(head[:8] == DEMO_MAGIC and hmac.compare_digest(head[16:48], hashlib.sha256(head[8:16] + pw.encode()).digest()),
                  "Wrong passphrase (or the file is damaged)")
            with open(dst, "wb") as o:
                shutil.copyfileobj(i, o)
        return
    code, out = core.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", src, "-out", dst,
                          "-pass", "stdin"], input=pw + "\n", timeout=12 * 3600)
    if code != 0:
        if os.path.exists(dst):
            os.remove(dst)
        raise PanelError("Wrong passphrase (or the file is damaged)")


# --------------------------------------------------------------------------- inventory
def inventory(uid):
    inv = {"sites": query("SELECT * FROM sites WHERE owner_id=? ORDER BY domain", (uid,)),
           "mysql": query("SELECT * FROM databases WHERE owner_id=? ORDER BY name", (uid,)),
           "pgsql": query("SELECT * FROM pg_databases WHERE owner_id=? ORDER BY name", (uid,)) if table_exists("pg_databases") else [],
           "mail_domains": query("SELECT * FROM mail_domains WHERE owner_id=? ORDER BY domain", (uid,)),
           "mailboxes": [], "forwards": [],
           "zones": query("SELECT * FROM dns_zones WHERE owner_id=? ORDER BY domain", (uid,)) if table_exists("dns_zones") else [],
           "cron": query("SELECT * FROM cron_jobs WHERE owner_id=? ORDER BY id", (uid,)),
           "apps": query("SELECT * FROM runtime_apps WHERE owner_id=? ORDER BY name", (uid,)) if table_exists("runtime_apps") else []}
    for d in inv["mail_domains"]:
        inv["mailboxes"] += query("SELECT * FROM mailboxes WHERE domain=? ORDER BY email", (d["domain"],))
        inv["forwards"] += query("SELECT * FROM mail_forwards WHERE source LIKE ?", ("%@" + d["domain"],))
    return inv


def inventory_summary(user):
    inv = inventory(uid_of(user))
    return {"account": account_of(user), "sites": [s["domain"] for s in inv["sites"]],
            "mysql": [d["name"] for d in inv["mysql"]], "pgsql": [d["name"] for d in inv["pgsql"]],
            "mail": [b["email"] for b in inv["mailboxes"]], "dns": [z["domain"] for z in inv["zones"]],
            "cron": len(inv["cron"]), "apps": [a["name"] for a in inv["apps"]],
            "ssl": [s["domain"] for s in inv["sites"] if s["ssl"]]}


# --------------------------------------------------------------------------- backup
def pipe_to_gzip(cmd, path, what):
    with tempfile.TemporaryFile() as errf:
        with gzip.open(path, "wb") as f:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf, cwd="/")
            shutil.copyfileobj(p.stdout, f)
            rc = p.wait()
        if rc != 0:
            errf.seek(0)
            os.remove(path)
            raise PanelError(f"{what} failed: " + errf.read().decode(errors="replace")[-800:])


def dump_mysql(name, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if DEMO:
        with gzip.open(path, "wt") as f:
            f.write(f"-- demo mysqldump of {name}\nDROP TABLE IF EXISTS `demo`;\nCREATE TABLE `demo` (id INT);\n")
        return
    pipe_to_gzip(["mysqldump", "-uroot", "--single-transaction", "--routines", "--triggers",
                  "--default-character-set=utf8mb4", name], path, f"mysqldump {name}")


def dump_pg(name, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if DEMO:
        with gzip.open(path, "wt") as f:
            f.write(f"-- demo pg_dump of {name}\nDROP TABLE IF EXISTS demo;\nCREATE TABLE demo (id int);\n")
        return
    pipe_to_gzip(["runuser", "-u", "postgres", "--", "pg_dump", "--no-owner", "--no-acl", "--clean", "--if-exists", name],
                 path, f"pg_dump {name}")


def home_part(user, inv, out, log):
    base = base_of(user)
    counter = [0, 0]
    with tarfile.open(out, "w:gz") as t:
        if is_customer(user):
            if os.path.isdir(base):
                for name in sorted(os.listdir(base)):
                    if name not in HOME_SKIP:
                        t.add(os.path.join(base, name), arcname=name, filter=tar_filter(counter))
        else:   # administrator: only the admin's own site and app folders, never all of /www
            roots, seen = sorted({r for r in [s["root"] for s in inv["sites"]] + [a["root"] for a in inv["apps"]] if r}), []
            for r in roots:
                if not os.path.isdir(r) or not under(r, base) or os.path.realpath(r) == os.path.realpath(base):
                    log(f"  skip folder {r} (missing or outside {base})")
                    continue
                if any(r == s or r.startswith(s + os.sep) for s in seen):
                    continue
                seen.append(r)
                t.add(r, arcname=os.path.relpath(r, base).replace("\\", "/"), filter=tar_filter(counter))
    log(f"  home files: {counter[0]} files, {counter[1]} bytes")
    return counter


def rel_to(path, base):
    try:
        rel = os.path.relpath(path, base).replace("\\", "/")
    except ValueError:
        return ""
    return "" if rel.startswith("..") or rel == "." else rel


def build(user, kind, log, passphrase="", hint="", schedule_id=0, dest_id=0, note="", origin="local"):
    """Create one archive for this account; returns the acct_backups row id."""
    check(kind in KINDS, "Unknown backup type")
    acct, uid, parts = account_of(user), uid_of(user), KINDS[kind]
    from modules import sites as S
    with busy(acct):
        inv = inventory(uid)
        base = base_of(user)
        work = mkwork()
        try:
            files, items, counts = {}, {"home": False}, {}

            def add(rel, path):
                files[rel] = path

            log(f"Backing up account '{acct}' ({KIND_LABEL[kind]})")
            if "home" in parts:
                out = os.path.join(work, "home.tar.gz")
                c = home_part(user, inv, out, log)
                add("home.tar.gz", out)
                items["home"] = True
                counts["home_files"], counts["home_bytes"] = c
            if "mysql" in parts or "pgsql" in parts:
                meta = {"mysql": [{k: d[k] for k in ("name", "username", "password", "host", "note")} for d in inv["mysql"]],
                        "pgsql": [{k: d[k] for k in ("name", "username", "password", "note")} for d in inv["pgsql"]]}
                dump_json(os.path.join(work, "meta", "databases.json"), meta)
                add("meta/databases.json", os.path.join(work, "meta", "databases.json"))
            if "mysql" in parts:
                items["mysql"] = []
                for d in inv["mysql"]:
                    p = os.path.join(work, "mysql", f"{d['name']}.sql.gz")
                    dump_mysql(d["name"], p)
                    add(f"mysql/{d['name']}.sql.gz", p)
                    items["mysql"].append(d["name"])
                    log(f"  mysql {d['name']}: {os.path.getsize(p)} bytes")
            if "pgsql" in parts:
                items["pgsql"] = []
                for d in inv["pgsql"]:
                    p = os.path.join(work, "pgsql", f"{d['name']}.sql.gz")
                    dump_pg(d["name"], p)
                    add(f"pgsql/{d['name']}.sql.gz", p)
                    items["pgsql"].append(d["name"])
                    log(f"  postgresql {d['name']}: {os.path.getsize(p)} bytes")
            if "mail" in parts:
                from modules import mail as M
                emails = [b["email"] for b in inv["mailboxes"]]
                st = {"domains": [{"domain": d["domain"], "dkim": d["dkim"]} for d in inv["mail_domains"]],
                      "mailboxes": [{k: b[k] for k in ("email", "domain", "pw_hash", "quota_mb", "enabled")} for b in inv["mailboxes"]],
                      "forwards": [{"source": f["source"], "dest": f["dest"]} for f in inv["forwards"]],
                      "autoresp": [], "spam": []}
                if table_exists("mail_autoresp"):
                    st["autoresp"] = [r for r in query("SELECT * FROM mail_autoresp") if r["email"] in emails]
                if table_exists("mail_spam"):
                    doms = {d["domain"] for d in inv["mail_domains"]}
                    st["spam"] = [r for r in query("SELECT * FROM mail_spam") if r["target"] in emails or r["target"] in doms]
                dump_json(os.path.join(work, "mail", "settings.json"), st)
                add("mail/settings.json", os.path.join(work, "mail", "settings.json"))
                for e in emails:
                    local, dom = e.split("@")
                    p = os.path.join(work, "mail", "boxes", f"{e}.tar.gz")
                    c = tar_dir(os.path.join(core.VMAIL_DIR, dom, local), p)
                    add(f"mail/boxes/{e}.tar.gz", p)
                    log(f"  mailbox {e}: {c[0]} messages/files")
                for d in inv["mail_domains"]:
                    kd = M.key_dir(d["domain"])
                    if d["dkim"] and os.path.isdir(kd):
                        p = os.path.join(work, "mail", "dkim", f"{d['domain']}.tar.gz")
                        tar_dir(kd, p)
                        add(f"mail/dkim/{d['domain']}.tar.gz", p)
                items["mail"] = emails
                items["mail_domains"] = [d["domain"] for d in inv["mail_domains"]]
            if "dns" in parts:
                zones = [{"domain": z["domain"], "records": [{k: r[k] for k in ("name", "type", "ttl", "priority", "weight", "port", "value")}
                                                             for r in query("SELECT * FROM dns_records WHERE zone_id=? ORDER BY id", (z["id"],))]}
                         for z in inv["zones"]]
                dump_json(os.path.join(work, "dns", "zones.json"), zones)
                add("dns/zones.json", os.path.join(work, "dns", "zones.json"))
                items["dns"] = [z["domain"] for z in zones]
                log(f"  dns: {len(zones)} zone(s)")
            if "cron" in parts:
                jobs = [{k: j[k] for k in ("name", "schedule", "command", "enabled")} for j in inv["cron"]]
                dump_json(os.path.join(work, "cron", "jobs.json"), jobs)
                add("cron/jobs.json", os.path.join(work, "cron", "jobs.json"))
                items["cron"] = len(jobs)
                log(f"  cron: {len(jobs)} job(s)")
            if "sites" in parts:
                ext = {}
                if table_exists("site_ext"):
                    ext = {r["site_id"]: r["data"] for r in query("SELECT * FROM site_ext")}
                rows = []
                for s in inv["sites"]:
                    rows.append({**{k: s[k] for k in ("domain", "aliases", "type", "php", "proxy_port", "ssl", "ssl_type",
                                                      "force_https", "enabled", "note")},
                                 "rel": rel_to(s["root"], base), "ext": ext.get(s["id"])})
                    vd = os.path.join(core.VHOST_EXT_DIR, s["domain"])
                    if os.path.isdir(vd) and os.listdir(vd):
                        p = os.path.join(work, "sites", "vhost", f"{s['domain']}.tar.gz")
                        tar_dir(vd, p)
                        add(f"sites/vhost/{s['domain']}.tar.gz", p)
                dump_json(os.path.join(work, "sites", "sites.json"), rows)
                add("sites/sites.json", os.path.join(work, "sites", "sites.json"))
                items["sites"] = [s["domain"] for s in inv["sites"]]
                log(f"  websites: {len(rows)} site config(s)")
            if "ssl" in parts:
                items["ssl"] = []
                for s in inv["sites"]:
                    if not s["ssl"]:
                        continue
                    cert, key = S.ssl_paths(s)
                    fc, pk = core.read_file(cert, ""), core.read_file(key, "")
                    if DEMO and not fc:
                        fc = "-----BEGIN CERTIFICATE-----\nDEMO\n-----END CERTIFICATE-----\n"
                        pk = "-----BEGIN PRIVATE KEY-----\nDEMO\n-----END PRIVATE KEY-----\n"
                    if not fc or not pk:
                        log(f"  ssl {s['domain']}: certificate files not found, skipped")
                        continue
                    p = os.path.join(work, "ssl", f"{s['domain']}.json")
                    dump_json(p, {"type": s["ssl_type"], "fullchain": fc, "privkey": pk})
                    add(f"ssl/{s['domain']}.json", p)
                    items["ssl"].append(s["domain"])
            if "apps" in parts:
                sid2dom = {s["id"]: s["domain"] for s in inv["sites"]}
                apps = [{**{k: a[k] for k in ("name", "runtime", "version", "command", "port", "mode", "state")},
                         "env": jl(a["env"], []), "rel": rel_to(a["root"], base), "domain": sid2dom.get(a["site_id"], "")}
                        for a in inv["apps"]]
                dump_json(os.path.join(work, "apps", "apps.json"), apps)
                add("apps/apps.json", os.path.join(work, "apps", "apps.json"))
                items["apps"] = [a["name"] for a in apps]
                log(f"  runtime apps: {len(apps)}")

            for k in ("sites", "mysql", "pgsql", "mail", "dns", "apps", "ssl", "mail_domains"):
                if k in items:
                    counts[k] = len(items[k])
            if "cron" in items:
                counts["cron"] = items["cron"]
            manifest = {"format": FORMAT, "version": VERSION, "panel": core.VERSION, "host": socket.gethostname(),
                        "account": acct, "owner_id": uid, "kind": kind, "created": int(time.time()),
                        "encrypted": bool(passphrase), "items": items, "counts": counts,
                        "parts": {rel: {"sha256": sha256_file(p), "size": os.path.getsize(p)} for rel, p in sorted(files.items())}}
            manifest["signature"] = sign(manifest)
            mpath = os.path.join(work, "manifest.json")
            dump_json(mpath, manifest)

            outdir = os.path.join(ROOT, acct)
            os.makedirs(outdir, exist_ok=True)
            while True:
                name = f"{acct}_{kind}_{time.strftime('%Y%m%d_%H%M%S')}.tar"
                if not any(os.path.exists(os.path.join(outdir, name + x)) for x in ("", ".enc")) and \
                        not query("SELECT id FROM acct_backups WHERE file IN (?,?)", (name, name + ".enc"), one=True):
                    break
                time.sleep(1)
            tmp = os.path.join(work, name)
            with tarfile.open(tmp, "w") as t:
                t.add(mpath, arcname="manifest.json")
                for rel in sorted(files):
                    t.add(files[rel], arcname=rel)
            if passphrase:
                name += ".enc"
                encrypt(tmp, os.path.join(outdir, name), passphrase)
                log("  encrypted with AES-256-CBC (PBKDF2) - keep your passphrase safe, the panel does not store it")
            else:
                shutil.move(tmp, os.path.join(outdir, name))
            final = os.path.join(outdir, name)
            if not DEMO:
                os.chmod(final, 0o600)
            size = os.path.getsize(final)
            rid = execute("INSERT INTO acct_backups(owner_id,account,kind,file,size,parts,items,counts,encrypted,hint,signed,"
                          "schedule_id,dest_id,origin,note,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (uid, acct, kind, name, size, json.dumps(sorted({r.split("/")[0].replace(".tar.gz", "") for r in files})),
                           json.dumps(items), json.dumps(counts), 1 if passphrase else 0, str(hint)[:100], 1,
                           schedule_id, dest_id or 0, origin, str(note)[:200], manifest["created"]))
            log(f"Archive {name} ({size} bytes, {len(files)} parts, sha256 manifest signed)")
        finally:
            shutil.rmtree(work, ignore_errors=True)
    if dest_id:
        upload_row(rid, dest_id, log)
    return rid


# --------------------------------------------------------------------------- restore
def unpack(tar_path, wd):
    """Extract the outer archive (regular files only), check every sha256 and the signature."""
    os.makedirs(wd, exist_ok=True)
    got = {}
    try:
        with tarfile.open(tar_path, "r:") as t:
            for m in t:
                p = safe_parts(m.name)
                if m.isdir():
                    continue
                check(m.isfile(), f"Unexpected entry in archive: {m.name[:200]}")
                rel = "/".join(p)
                check(rel == "manifest.json" or p[0] in PART_TOP, f"Unexpected file in archive: {rel[:200]}")
                check(rel not in got, f"Duplicate entry in archive: {rel[:200]}")
                dst = os.path.join(wd, *p)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with t.extractfile(m) as s, open(dst, "wb") as o:
                    shutil.copyfileobj(s, o)
                got[rel] = dst
    except tarfile.TarError as e:
        raise PanelError(f"Not a valid account backup archive ({e})")
    check("manifest.json" in got, "Not an account backup (manifest.json missing)")
    try:
        with open(got["manifest.json"], encoding="utf-8") as f:
            manifest = json.load(f)
    except ValueError:
        raise PanelError("manifest.json is damaged")
    check(isinstance(manifest, dict) and manifest.get("format") == FORMAT, "Not an Eclatrecon account backup")
    check(int(manifest.get("version") or 0) <= VERSION, "This archive was made by a newer panel version")
    parts = manifest.get("parts")
    check(isinstance(parts, dict), "manifest.json has no part list")
    extra = set(got) - {"manifest.json"} - set(parts)
    check(not extra, f"Files not listed in the manifest: {', '.join(sorted(extra))[:300]}")
    for rel, info in parts.items():
        check(rel in got, f"Part missing from archive: {rel}")
        check(isinstance(info, dict) and hmac.compare_digest(sha256_file(got[rel]), str(info.get("sha256", ""))),
              f"Checksum mismatch: {rel} - the archive is damaged or was modified")
    signed = hmac.compare_digest(str(manifest.get("signature", "")), sign(manifest))
    return manifest, signed


def read_manifest(tar_path):
    """Manifest of a plain (not encrypted) archive without unpacking it."""
    try:
        with tarfile.open(tar_path, "r:") as t:
            m = t.getmember("manifest.json")
            check(m.isfile() and m.size < 4 * 1024 * 1024, "manifest.json is invalid")
            manifest = json.load(t.extractfile(m))
    except (KeyError, tarfile.TarError, ValueError, OSError):
        raise PanelError("Not a valid account backup archive")
    check(isinstance(manifest, dict) and manifest.get("format") == FORMAT, "Not an Eclatrecon account backup")
    return manifest


def norm_sel(sel, items):
    sel = sel if isinstance(sel, dict) else {}

    def pick(k):
        v, avail = sel.get(k), [str(x) for x in (items.get(k) or [])]
        if v is True or v == "all":
            return avail
        if isinstance(v, list):
            want = {str(x) for x in v}
            return [x for x in avail if x in want]
        return []
    return {"home": bool(sel.get("home")) and bool(items.get("home")), "sites": pick("sites"), "mysql": pick("mysql"),
            "pgsql": pick("pgsql"), "mail": pick("mail"), "dns": pick("dns"), "apps": pick("apps"),
            "cron": bool(sel.get("cron")) and int(items.get("cron") or 0) > 0}


def map_name(ctx, name, limit):
    """Database / db-user name for the target account (customers' names carry their username_ prefix)."""
    name = str(name or "")
    if ctx["target"] is None:
        return name
    pre = ctx["acct"] + "_"
    if name.startswith(pre):
        return name[:limit]
    old = ctx["old"]
    if old and old != "admin" and name.startswith(old + "_"):
        return (pre + name[len(old) + 1:])[:limit]
    return (pre + name)[:limit]


def site_root(ctx, rel, dom):
    base = ctx["base"]
    parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p]
    good = parts and all(PART_RE.match(p) and p not in (".", "..") for p in parts)
    if not good:
        parts = [dom] if ctx["target"] else ["wwwroot", dom]
    root = os.path.join(base, *parts)
    if not ctx["target"]:
        for bad in (core.SERVER_DIR, core.BACKUP_DIR, core.CUSTOMERS_DIR, core.WWW_LOGS):
            if under(root, bad):
                root = os.path.join(core.WWW_ROOT, dom)
    check(under(root, base) and os.path.realpath(root) != os.path.realpath(base), "Invalid website folder")
    return root


def r_home(ctx, wd, sel, sites_json):
    tgz = os.path.join(wd, "home.tar.gz")
    if not os.path.exists(tgz):
        return
    if sel["home"]:
        prefixes = None
    else:
        prefixes = [s.get("rel") for s in sites_json if s.get("domain") in sel["sites"] and s.get("rel")]
        if not prefixes:
            return
    names, links = validate_tgz(tgz)
    if prefixes:
        prefixes = [p for p in prefixes if all(PART_RE.match(x) for x in p.split("/"))
                    and any(n == p or n.startswith(p + "/") for n in names)]
        if not prefixes:
            return
    base = ctx["base"]
    os.makedirs(base, exist_ok=True)
    if ctx["target"] and not DEMO:
        done, skipped = extract_as(ctx["target"], tgz, base, prefixes)
    else:
        done, skipped = extract_root(tgz, base, prefixes)
        if not ctx["target"]:
            for s in sites_json:
                p = os.path.join(base, *(s.get("rel") or "-").split("/"))
                if s.get("rel") and os.path.isdir(p) and (prefixes is None or s.get("rel") in prefixes):
                    core.chown_owner(p, None)
    what = "all home files" if prefixes is None else "files of " + ", ".join(prefixes)
    ctx["log"](f"  restored {what}: {done} files" + (f", {skipped + links} links/special files skipped" if skipped or links else ""))


def r_sites(ctx, wd, sel, sites_json):
    from modules import sites as S
    for s in sites_json:
        dom = str(s.get("domain") or "")
        if dom not in sel["sites"]:
            continue
        try:
            dom = core.clean_domain(dom)
            row = query("SELECT * FROM sites WHERE domain=?", (dom,), one=True)
            if row and row["owner_id"] != ctx["uid"]:
                ctx["warn"](f"website {dom}: belongs to another account on this server, skipped")
                continue
            if not row:
                core.check_limit("sites", ctx["target"])
                root = site_root(ctx, s.get("rel"), dom)
                typ = s.get("type") if s.get("type") in ("php", "static", "proxy") else "static"
                php = ""
                if typ == "php":
                    vers = S.php_versions()
                    php = s.get("php") if s.get("php") in vers else (vers[-1] if vers else "")
                    if not php:
                        typ = "static"
                port = 0
                if typ == "proxy":
                    try:
                        port = int(s.get("proxy_port") or 0)
                    except (TypeError, ValueError):
                        port = 0
                    check(1 <= port <= 65535, "invalid proxy port")
                aliases = []
                for a in S.parse_aliases(str(s.get("aliases") or ""), dom).split():
                    if not query("SELECT id FROM sites WHERE domain=? OR (' '||aliases||' ') LIKE ?", (a, f"% {a} %"), one=True):
                        aliases.append(a)
                os.makedirs(root, exist_ok=True)
                core.chown_owner(root, ctx["target"])
                site = {"domain": dom, "aliases": " ".join(aliases), "root": root, "type": typ, "php": php,
                        "proxy_port": port, "ssl": 0, "ssl_type": "", "force_https": 0, "enabled": 1,
                        "note": str(s.get("note") or "")[:200], "owner_id": ctx["uid"]}
                S.write_conf(site)
                sid = execute("INSERT INTO sites(domain,aliases,root,type,php,proxy_port,ssl,ssl_type,force_https,enabled,note,"
                              "created,owner_id) VALUES(?,?,?,?,?,?,0,'',0,1,?,?,?)",
                              (dom, site["aliases"], root, typ, php, port, site["note"], int(time.time()), ctx["uid"]))
                row = query("SELECT * FROM sites WHERE id=?", (sid,), one=True)
                ctx["log"](f"  website {dom}: created ({typ}{' ' + php if php else ''}) at {root}")
            else:
                ctx["log"](f"  website {dom}: already exists, settings kept")
            vt = os.path.join(wd, "sites", "vhost", f"{dom}.tar.gz")
            if os.path.exists(vt):
                if ctx["privileged"]:
                    r_vhost(ctx, row, vt, s.get("ext"))
                else:
                    ctx["warn"](f"website {dom}: custom nginx rules not restored (archive is not signed by this panel)")
            sp = os.path.join(wd, "ssl", f"{dom}.json")
            if os.path.exists(sp) and s.get("ssl"):
                r_ssl(ctx, row, load_json(wd, f"ssl/{dom}.json", {}), s)
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"website {dom}: {e}")


def r_vhost(ctx, site, tgz, ext_data):
    from modules import sites as S
    d = os.path.join(core.VHOST_EXT_DIR, site["domain"])
    bak = d + ".restore-bak"
    shutil.rmtree(bak, ignore_errors=True)
    if os.path.isdir(d):
        shutil.move(d, bak)
    try:
        extract_root(tgz, d)
        S.write_conf(query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True))
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        if os.path.isdir(bak):
            shutil.move(bak, d)
        raise
    shutil.rmtree(bak, ignore_errors=True)
    if ext_data and table_exists("site_ext") and isinstance(ext_data, str) and isinstance(jl(ext_data, None), dict):
        execute("INSERT INTO site_ext(site_id,data,updated) VALUES(?,?,?) ON CONFLICT(site_id) DO UPDATE SET "
                "data=excluded.data, updated=excluded.updated", (site["id"], ext_data, int(time.time())))
    ctx["log"](f"  website {site['domain']}: nginx rules restored")


def r_ssl(ctx, site, info, s):
    from modules import sites as S
    dom = site["domain"]
    try:
        core.check_feature("allow_ssl", ctx["target"], "SSL")
        fc, pk = str(info.get("fullchain") or ""), str(info.get("privkey") or "")
        check(fc.startswith("-----BEGIN") and "-----BEGIN" in pk and "PRIVATE KEY" in pk and len(fc) < 65536 and len(pk) < 65536,
              "certificate data is invalid")
        typ = "custom"
        if info.get("type") == "letsencrypt" and not DEMO and os.path.exists(f"/etc/letsencrypt/live/{dom}/fullchain.pem"):
            typ = "letsencrypt"
        else:
            d = os.path.join(core.SSL_DIR, dom)
            core.write_file(os.path.join(d, "fullchain.pem"), fc, 0o644)
            write_secret(os.path.join(d, "privkey.pem"), pk)
        cur = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
        new = dict(cur, ssl=1, ssl_type=typ, force_https=1 if s.get("force_https") else 0)
        try:
            S.write_conf(new)
        except Exception:
            S.write_conf(cur)
            raise
        execute("UPDATE sites SET ssl=1, ssl_type=?, force_https=? WHERE id=?", (typ, new["force_https"], site["id"]))
        extra = " (re-issue Let's Encrypt from the SSL tab to get auto-renewal)" if info.get("type") == "letsencrypt" and typ == "custom" else ""
        ctx["log"](f"  ssl {dom}: certificate installed{extra}")
    except Exception as e:  # noqa: BLE001
        ctx["err"](f"ssl {dom}: {e}")


def feed(cmd, gz, env, run_user=None, filt=None):
    """Stream a .sql.gz into a client (as the customer's Linux user when given, so `\\!` shell escapes gain nothing)."""
    kw = {"user": run_user, "group": run_user, "extra_groups": []} if run_user else {}
    with tempfile.TemporaryFile() as errf:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errf, env=env, cwd="/", **kw)
        try:
            with gzip.open(gz, "rb") as f:
                for line in f:
                    p.stdin.write(filt.sub(b"", line) if filt is not None else line)
            p.stdin.close()
        except BrokenPipeError:
            pass
        rc = p.wait()
        if rc != 0:
            errf.seek(0)
            raise PanelError("import failed: " + errf.read().decode(errors="replace")[-600:])


def r_mysql(ctx, wd, sel, meta):
    from modules import databases as D
    rows = {r.get("name"): r for r in meta.get("mysql", []) if isinstance(r, dict)}
    for name in sel["mysql"]:
        try:
            src = rows.get(name, {})
            tname, tuser = map_name(ctx, name, 32), map_name(ctx, src.get("username") or name, 32)
            check(core.NAME_RE.match(tname) and core.NAME_RE.match(tuser), "invalid database name")
            row = query("SELECT * FROM databases WHERE name=?", (tname,), one=True)
            if row and row["owner_id"] != ctx["uid"]:
                ctx["warn"](f"mysql {tname}: belongs to another account, skipped")
                continue
            if not row:
                pw = str(src.get("password") or "")
                pw = pw if core.DB_PASS_RE.match(pw) else core.gen_password()
                host = str(src.get("host") or "localhost")
                host = host if core.HOST_RE.match(host) else "localhost"
                D.create_database(tname, tuser, pw, host, f"restored from {ctx['file']}", ctx["target"])
                row = query("SELECT * FROM databases WHERE name=?", (tname,), one=True)
                ctx["log"](f"  mysql {tname}: database and user {tuser} created")
            gz = os.path.join(wd, "mysql", f"{name}.sql.gz")
            if DEMO:
                ctx["log"](f"  mysql {tname}: [demo] import simulated")
                continue
            env = dict(core.APT_ENV)
            if ctx["target"] is None:
                feed(["mysql", "-uroot", tname], gz, env)
            else:
                env["MYSQL_PWD"] = row["password"]
                cmd = ["mysql", "-u", row["username"]] + ([] if row["host"] == "localhost" else ["-h", "127.0.0.1"]) + [tname]
                feed(cmd, gz, env, ctx["acct"], DEFINER_RE)
            ctx["log"](f"  mysql {tname}: imported")
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"mysql {name}: {e}")


def pg_create(ctx, name, user, pw):
    from modules import dbext as X
    owner = ctx["target"]
    X.check_db_limit(owner)
    oid = ctx["uid"]
    check(not query("SELECT id FROM pg_databases WHERE username=? AND owner_id<>?", (user, oid), one=True),
          "that database username belongs to another account")
    if not DEMO:
        if X.psql("SELECT 1 FROM pg_roles WHERE rolname = :'u';", u=user).strip() == "1":
            check(query("SELECT id FROM pg_databases WHERE username=? AND owner_id=?", (user, oid), one=True),
                  "that PostgreSQL role already exists on the server")
            X.psql('ALTER ROLE :"u" WITH LOGIN PASSWORD :\'pw\';', u=user, pw=pw)
        else:
            X.psql('CREATE ROLE :"u" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :\'pw\';', u=user, pw=pw)
        X.psql('CREATE DATABASE :"db" OWNER :"u" ENCODING \'UTF8\' TEMPLATE template0;', db=name, u=user)
        X.psql('REVOKE ALL ON DATABASE :"db" FROM PUBLIC;', db=name)
    execute("INSERT INTO pg_databases(name,username,password,owner_id,note,created) VALUES(?,?,?,?,?,?)",
            (name, user, pw, oid, f"restored from {ctx['file']}", int(time.time())))
    if not DEMO:
        execute("UPDATE pg_databases SET password=? WHERE username=?", (pw, user))


def r_pgsql(ctx, wd, sel, meta):
    from modules import dbext as X
    rows = {r.get("name"): r for r in meta.get("pgsql", []) if isinstance(r, dict)}
    for name in sel["pgsql"]:
        try:
            src = rows.get(name, {})
            tname = X.valid_ident(map_name(ctx, name, 63), "Database name")
            tuser = X.valid_ident(map_name(ctx, src.get("username") or name, 63), "Username")
            row = query("SELECT * FROM pg_databases WHERE name=?", (tname,), one=True)
            if row and row["owner_id"] != ctx["uid"]:
                ctx["warn"](f"postgresql {tname}: belongs to another account, skipped")
                continue
            if not row:
                pw = str(src.get("password") or "")
                pw = pw if core.DB_PASS_RE.match(pw) else core.gen_password()
                pg_create(ctx, tname, tuser, pw)
                row = query("SELECT * FROM pg_databases WHERE name=?", (tname,), one=True)
                ctx["log"](f"  postgresql {tname}: database and role {tuser} created")
            if DEMO:
                ctx["log"](f"  postgresql {tname}: [demo] import simulated")
                continue
            env = dict(core.APT_ENV, PGPASSWORD=row["password"])
            cmd = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=0", "-h", "127.0.0.1", "-U", row["username"], "-d", tname]
            feed(cmd, os.path.join(wd, "pgsql", f"{name}.sql.gz"), env, ctx["acct"] if ctx["target"] else "postgres")
            ctx["log"](f"  postgresql {tname}: imported")
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"postgresql {name}: {e}")


def r_mail(ctx, wd, sel):
    if not sel["mail"]:
        return
    from modules import mail as M
    st = load_json(wd, "mail/settings.json", {})
    wanted = set(sel["mail"])
    dom_rows = {d.get("domain"): d for d in st.get("domains", []) if isinstance(d, dict)}
    ok_doms = []
    for dom in sorted({e.split("@")[-1] for e in wanted}):
        try:
            dom = core.clean_domain(dom)
            row = query("SELECT * FROM mail_domains WHERE domain=?", (dom,), one=True)
            if row and row["owner_id"] != ctx["uid"]:
                ctx["warn"](f"mail domain {dom}: belongs to another account, skipped")
                continue
            if not row:
                if ctx["target"]:
                    check(owns_site_domain(ctx["uid"], dom), "restore or add the website for this domain first")
                dkim = 0
                dk = os.path.join(wd, "mail", "dkim", f"{dom}.tar.gz")
                if os.path.exists(dk) and ctx["privileged"]:
                    extract_root(dk, M.key_dir(dom))
                    if not DEMO:
                        core.run(["chown", "-R", "opendkim:opendkim", os.path.join(M.ETC, "keys")])
                    dkim = 1
                elif dom_rows.get(dom, {}).get("dkim"):
                    dkim = 1 if M.make_dkim(dom) else 0
                execute("INSERT INTO mail_domains(domain,dkim,created,owner_id) VALUES(?,?,?,?)",
                        (dom, dkim, int(time.time()), ctx["uid"]))
                ctx["log"](f"  mail domain {dom}: added" + (" (DKIM keys regenerated - update the DNS record)" if dkim and not ctx["privileged"] else ""))
            ok_doms.append(dom)
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"mail domain {dom}: {e}")
    restored = []
    for b in st.get("mailboxes", []):
        if not isinstance(b, dict):
            continue
        email = str(b.get("email") or "").lower()
        if email not in wanted or email.split("@")[-1] not in ok_doms:
            continue
        try:
            check(M.EMAIL_RE.match(email), "invalid address")
            local, dom = email.split("@")
            h = str(b.get("pw_hash") or "")
            check(PWHASH_RE.match(h), "invalid password hash")
            try:
                quota = max(10, min(int(b.get("quota_mb") or 1024), 1024 * 1024))
            except (TypeError, ValueError):
                quota = 1024
            ex = query("SELECT * FROM mailboxes WHERE email=?", (email,), one=True)
            if ex:
                execute("UPDATE mailboxes SET pw_hash=?, quota_mb=? WHERE id=?", (h, quota, ex["id"]))
            else:
                core.check_limit("mail", ctx["target"])
                execute("INSERT INTO mailboxes(email,domain,pw_hash,quota_mb,enabled,created) VALUES(?,?,?,?,1,?)",
                        (email, dom, h, quota, int(time.time())))
            tgz = os.path.join(wd, "mail", "boxes", f"{email}.tar.gz")
            n = 0
            if os.path.exists(tgz):
                dest = os.path.join(core.VMAIL_DIR, dom, local)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                n, _ = extract_root(tgz, dest)
                if not DEMO:
                    core.run(["chown", "-R", "vmail:vmail", os.path.join(core.VMAIL_DIR, dom)])
            restored.append(email)
            ctx["log"](f"  mailbox {email}: restored ({n} files)")
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"mailbox {email}: {e}")
    for f in st.get("forwards", []):
        try:
            src, dst = str(f.get("source") or "").lower(), str(f.get("dest") or "").lower()
            if src.split("@")[-1] not in ok_doms or not FWD_SRC_RE.match(src) or not M.EMAIL_RE.match(dst):
                continue
            if not query("SELECT id FROM mail_forwards WHERE source=? AND dest=?", (src, dst), one=True):
                execute("INSERT INTO mail_forwards(source,dest,created) VALUES(?,?,?)", (src, dst, int(time.time())))
                ctx["log"](f"  forwarder {src} -> {dst}: restored")
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"forwarder: {e}")
    sieve = set()
    num = lambda v, lo, hi, d: max(lo, min(int(v), hi)) if str(v).lstrip("-").isdigit() else d  # noqa: E731
    if table_exists("mail_autoresp"):
        for r in st.get("autoresp", []):
            if not isinstance(r, dict) or r.get("email") not in restored:
                continue
            execute("INSERT INTO mail_autoresp(email,enabled,subject,body,start_date,end_date,days,updated) VALUES(?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(email) DO UPDATE SET enabled=excluded.enabled, subject=excluded.subject, body=excluded.body, "
                    "start_date=excluded.start_date, end_date=excluded.end_date, days=excluded.days, updated=excluded.updated",
                    (r["email"], 1 if r.get("enabled") else 0, str(r.get("subject") or "")[:200], str(r.get("body") or "")[:5000],
                     str(r.get("start_date") or "")[:10], str(r.get("end_date") or "")[:10],
                     num(r.get("days", 1), 1, 30, 1), int(time.time())))
            sieve.add(r["email"])
    if table_exists("mail_spam"):
        for r in st.get("spam", []):
            if not isinstance(r, dict) or not (r.get("target") in restored or r.get("target") in ok_doms):
                continue
            execute("INSERT INTO mail_spam(target,kind,enabled,threshold,move_junk,allow,deny,updated) VALUES(?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(target) DO UPDATE SET kind=excluded.kind, enabled=excluded.enabled, threshold=excluded.threshold, "
                    "move_junk=excluded.move_junk, allow=excluded.allow, deny=excluded.deny, updated=excluded.updated",
                    (r["target"], "domain" if r.get("kind") == "domain" else "mailbox", 1 if r.get("enabled") else 0,
                     num(r.get("threshold", 5), 1, 20, 5), 1 if r.get("move_junk") else 0,
                     str(r.get("allow") or "")[:5000], str(r.get("deny") or "")[:5000], int(time.time())))
            sieve |= {b for b in restored if b == r["target"] or b.endswith("@" + str(r["target"]))}
    if sieve:
        try:
            from modules import mailext as MX
            for e in sorted(sieve):
                MX.write_sieve(e)
        except Exception as e:  # noqa: BLE001
            ctx["warn"](f"sieve filters: {e}")
    M.rebuild()


def r_dns(ctx, wd, sel):
    if not sel["dns"] or not table_exists("dns_zones"):
        return
    from modules import dns as Z
    for z in load_json(wd, "dns/zones.json", []):
        dom = str((z or {}).get("domain") or "")
        if dom not in sel["dns"]:
            continue
        try:
            dom = core.clean_domain(dom)
            row = query("SELECT * FROM dns_zones WHERE domain=?", (dom,), one=True)
            if row and row["owner_id"] != ctx["uid"]:
                ctx["warn"](f"dns zone {dom}: belongs to another account, skipped")
                continue
            if ctx["target"]:
                check(owns_site_domain(ctx["uid"], dom), "restore or add the website for this domain first")
            if not row:
                zid = execute("INSERT INTO dns_zones(domain,owner_id,serial,created) VALUES(?,?,?,?)",
                              (dom, ctx["uid"], 0, int(time.time())))
                row = query("SELECT * FROM dns_zones WHERE id=?", (zid,), one=True)
            else:
                execute("DELETE FROM dns_records WHERE zone_id=?", (row["id"],))
            added = bad = 0
            for r in z.get("records", [])[:2000]:
                try:
                    v = Z.clean_record(r if isinstance(r, dict) else {}, row)
                    execute("INSERT INTO dns_records(zone_id,name,type,ttl,priority,weight,port,value,created) VALUES(?,?,?,?,?,?,?,?,?)",
                            (row["id"], v["name"], v["type"], v["ttl"], v["priority"], v["weight"], v["port"], v["value"], int(time.time())))
                    added += 1
                except PanelError:
                    bad += 1
            Z.apply_zone(query("SELECT * FROM dns_zones WHERE id=?", (row["id"],), one=True), conf=True)
            ctx["log"](f"  dns zone {dom}: {added} records" + (f", {bad} invalid skipped" if bad else ""))
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"dns zone {dom}: {e}")


def r_cron(ctx, wd, sel):
    if not sel["cron"]:
        return
    from modules import cron as C
    n = 0
    for j in load_json(wd, "cron/jobs.json", []):
        try:
            name, sched, cmd = C.payload(j if isinstance(j, dict) else {})
            if query("SELECT id FROM cron_jobs WHERE owner_id=? AND schedule=? AND command=?", (ctx["uid"], sched, cmd), one=True):
                continue
            core.check_limit("cron", ctx["target"])
            execute("INSERT INTO cron_jobs(name,schedule,command,enabled,created,owner_id) VALUES(?,?,?,?,?,?)",
                    (name, sched, cmd, 1 if j.get("enabled", 1) else 0, int(time.time()), ctx["uid"]))
            n += 1
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"cron job {str((j or {}).get('name'))[:60]}: {e}")
    C.write_crontab()
    ctx["log"](f"  cron: {n} job(s) restored")


def r_apps(ctx, wd, sel):
    if not sel["apps"] or not table_exists("runtime_apps"):
        return
    from modules import runtimes as R
    for a in load_json(wd, "apps/apps.json", []):
        name = str((a or {}).get("name") or "")
        if name not in sel["apps"]:
            continue
        try:
            check(R.NAME_RE.match(name), "invalid app name")
            if query("SELECT id FROM runtime_apps WHERE name=?", (name,), one=True):
                ctx["warn"](f"app {name}: an app with this name already exists, skipped")
                continue
            if ctx["target"]:
                n = query("SELECT COUNT(*) n FROM runtime_apps WHERE owner_id=?", (ctx["uid"],), one=True)["n"]
                check(n < R.MAX_APPS_PER_CUSTOMER, f"limit of {R.MAX_APPS_PER_CUSTOMER} apps reached")
            rt = a.get("runtime")
            check(rt in R.RUNTIMES, "unknown runtime")
            try:
                ver = R.resolve_version(rt, str(a.get("version") or ""))["id"]
            except PanelError:
                ver = R.resolve_version(rt, "")["id"]
                ctx["warn"](f"app {name}: {rt} {a.get('version')} is not installed, using {ver}")
            root = R.resolve_root(a.get("rel") or "", ctx["target"], name)
            command = R.valid_command(a.get("command"))
            env = R.valid_env(a.get("env") or [])
            try:
                port = R.valid_port(a.get("port"))
                check(not R.port_in_use(port), "port busy")
            except PanelError:
                port = R.free_port()
            site = query("SELECT id FROM sites WHERE domain=? AND owner_id=?", (str(a.get("domain") or ""), ctx["uid"]), one=True)
            app = {"id": 0, "name": name, "runtime": rt, "version": ver, "root": root, "command": command, "port": port,
                   "env": json.dumps(env), "mode": "development" if a.get("mode") == "development" else "production",
                   "owner_id": ctx["uid"], "state": "stopped", "enabled": 1, "created": int(time.time()),
                   "site_id": site["id"] if site else 0}
            os.makedirs(os.path.join(root, "logs"), exist_ok=True)
            core.chown_owner(root, ctx["target"])
            R.write_unit(app)
            app["id"] = execute("INSERT INTO runtime_apps(name,runtime,version,root,command,port,env,mode,site_id,state,enabled,"
                                "owner_id,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (name, rt, ver, root, command, port, app["env"], app["mode"], app["site_id"], "stopped", 1,
                                 ctx["uid"], app["created"]))
            R.systemctl("enable", R.unit_name(app))
            R.sync_site_port(app)
            ctx["log"](f"  app {name}: restored on port {port} (start it from Applications)")
        except Exception as e:  # noqa: BLE001
            ctx["err"](f"app {name}: {e}")


def do_restore(rid, target, sel_raw, passphrase, trust, actor_admin, log):
    row = query("SELECT * FROM acct_backups WHERE id=?", (rid,), one=True)
    check(row, "Archive not found")
    acct = account_of(target)
    with busy(acct):
        work = mkwork()
        try:
            src = archive_path(row)
            check(os.path.isfile(src), "The archive file is missing")
            tar_path = src
            if row["encrypted"]:
                check(passphrase, "Enter the passphrase of this encrypted archive")
                tar_path = os.path.join(work, "archive.tar")
                decrypt(src, tar_path, passphrase)
                log("Archive decrypted")
            wd = os.path.join(work, "x")
            manifest, signed = unpack(tar_path, wd)
            log(f"Manifest OK: {len(manifest['parts'])} parts, every sha256 checksum matches")
            signed_ok = signed and manifest.get("account") == row["account"]
            if not actor_admin:
                signed_ok = signed_ok and row["account"] == acct
            log("Signature: " + ("valid (made by this panel)" if signed_ok else "NOT signed by this panel for this account"))
            if target is None and not signed_ok and not trust:
                raise PanelError("This archive was not made by this panel for the administrator account. "
                                 "Tick 'Trust this archive' to restore it into the administrator's items anyway.")
            errors, warns = [], []
            ctx = {"target": target, "uid": uid_of(target), "acct": acct, "base": base_of(target),
                   "old": str(manifest.get("account") or ""), "privileged": signed_ok or (actor_admin and trust),
                   "file": row["file"], "log": log}
            ctx["err"] = lambda m: (errors.append(m), log("  ERROR " + m))
            ctx["warn"] = lambda m: (warns.append(m), log("  WARNING " + m))
            items = manifest.get("items") if isinstance(manifest.get("items"), dict) else {}
            sel = norm_sel(sel_raw, items)
            what = [k for k in ("home", "cron") if sel[k]] + [f"{k} ({len(sel[k])})" for k in ("sites", "mysql", "pgsql", "mail", "dns", "apps") if sel[k]]
            log(f"Restoring into account '{acct}': " + (", ".join(what) or "nothing selected"))
            if target:
                os.makedirs(ctx["base"], exist_ok=True)
            sites_json = [s for s in load_json(wd, "sites/sites.json", []) if isinstance(s, dict)]
            meta = load_json(wd, "meta/databases.json", {})
            meta = meta if isinstance(meta, dict) else {}
            r_home(ctx, wd, sel, sites_json)
            r_sites(ctx, wd, sel, sites_json)
            r_mysql(ctx, wd, sel, meta)
            r_pgsql(ctx, wd, sel, meta)
            r_mail(ctx, wd, sel)
            r_dns(ctx, wd, sel)
            r_cron(ctx, wd, sel)
            r_apps(ctx, wd, sel)
            log(f"Restore finished: {len(errors)} error(s), {len(warns)} warning(s)")
            if errors:
                raise PanelError(f"{len(errors)} item(s) could not be restored - see the log above")
        finally:
            shutil.rmtree(work, ignore_errors=True)


def create_customer(n):
    """Admin 'restore as a new customer': same rules as Customers > Add."""
    from modules import accounts as A
    from werkzeug.security import generate_password_hash
    n = n if isinstance(n, dict) else {}
    username = str(n.get("username") or "").strip().lower()
    check(core.USER_RE.match(username) and username not in A.RESERVED,
          "Username: 3-16 lowercase letters/numbers, starting with a letter")
    check(not query("SELECT id FROM users WHERE username=?", (username,), one=True), "Username already taken")
    if not DEMO:
        code, _ = core.run(["id", username])
        check(code != 0, "A system user with that name already exists")
    email = str(n.get("email") or "").strip()
    check(not email or re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email), "Invalid email")
    pw = str(n.get("password") or "") or core.gen_password(12)
    check(len(pw) >= 8, "Password must be at least 8 characters")
    try:
        plan = query("SELECT * FROM plans WHERE id=?", (int(n.get("plan_id") or 0),), one=True)
    except (TypeError, ValueError):
        plan = None
    check(plan, "Choose a plan for the new customer")
    cid = execute("INSERT INTO users(username,pw_hash,role,email,plan_id,status,note,created) VALUES(?,?,?,?,?,?,?,?)",
                  (username, generate_password_hash(pw), "customer", email, plan["id"], "active",
                   "restored from backup", int(time.time())))
    try:
        A.provision(core.user_by_id(cid))
    except PanelError:
        execute("DELETE FROM users WHERE id=?", (cid,))
        raise
    oplog("customer_add", f"{username} ({plan['name']}) from backup")
    return core.user_by_id(cid), pw


# --------------------------------------------------------------------------- archives
def archive_path(row):
    acct, f = str(row.get("account") or ""), str(row.get("file") or "")
    m = FILE_RE.match(f)
    check(ACCOUNT_RE.match(acct) and m and m.group(1) == acct, "Invalid archive name")
    return os.path.join(ROOT, acct, f)


def get_archive(rid):
    row = query("SELECT * FROM acct_backups WHERE id=?", (rid,), one=True)
    if not core.is_admin():
        u = core.me()
        check(row and row["owner_id"] == u["id"] and not row["expires"] and row["account"] == u["username"], "Backup not found")
    check(row, "Backup not found")
    return row


def view_row(r, users=None, dests=None):
    out = dict(r)
    for k, d in (("parts", []), ("items", {}), ("counts", {})):
        out[k] = jl(r[k], d)
    out["kind_label"] = KIND_LABEL.get(r["kind"], r["kind"])
    out["owner"] = (users or {}).get(r["owner_id"], "") if r["owner_id"] else ""
    out["dest_name"] = (dests or {}).get(r["dest_id"], "") if r["dest_id"] else ""
    out["exists"] = os.path.isfile(os.path.join(ROOT, r["account"], r["file"])) if ACCOUNT_RE.match(r["account"] or "") else False
    return out


def delete_row(row, remote=False, log=None):
    try:
        p = archive_path(row)
        if os.path.exists(p):
            os.remove(p)
    except PanelError:
        pass
    if remote and row["dest_id"] and row["remote_status"] == "uploaded":
        dest = query("SELECT * FROM acct_dests WHERE id=?", (row["dest_id"],), one=True)
        if dest:
            try:
                remote_del(dest, row["account"], row["file"])
            except PanelError as e:
                if log:
                    log(f"  remote delete failed: {e}")
    execute("DELETE FROM acct_backups WHERE id=?", (row["id"],))


def purge_expired():
    now = int(time.time())
    for r in query("SELECT * FROM acct_backups WHERE expires>0 AND expires<?", (now,)):
        delete_row(r)


def prune_local(sid, acct, keep, log):
    rows = query("SELECT * FROM acct_backups WHERE schedule_id=? AND account=? AND expires=0 ORDER BY created DESC, id DESC",
                 (sid, acct))
    for r in rows[max(1, keep):]:
        delete_row(r)
        log(f"  retention: removed {r['file']}")


def register_archive(path, acct, origin, dest_id=0, note=""):
    """Add a fetched / uploaded archive file (already at ROOT/<acct>/<file>) to the list."""
    fname = os.path.basename(path)
    m = FILE_RE.match(fname)
    check(m and m.group(1) == acct, "Invalid archive name")
    owner = query("SELECT id FROM users WHERE username=? AND role='customer'", (acct,), one=True)
    items, counts, parts, signed, created = {}, {}, [], 0, int(time.mktime(time.strptime(m.group(3), "%Y%m%d_%H%M%S")))
    if not m.group(4):
        man = read_manifest(path)
        items = man.get("items") if isinstance(man.get("items"), dict) else {}
        counts = man.get("counts") if isinstance(man.get("counts"), dict) else {}
        parts = sorted({str(r).split("/")[0].replace(".tar.gz", "") for r in (man.get("parts") or {})})
        signed = 1 if hmac.compare_digest(str(man.get("signature", "")), sign(man)) and man.get("account") == acct else 0
    if not DEMO:
        os.chmod(path, 0o600)
    return execute("INSERT INTO acct_backups(owner_id,account,kind,file,size,parts,items,counts,encrypted,signed,dest_id,"
                   "remote_status,origin,note,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (owner["id"] if owner else 0, acct, m.group(2), fname, os.path.getsize(path), json.dumps(parts),
                    json.dumps(items), json.dumps(counts), 1 if m.group(4) else 0, signed, dest_id,
                    "uploaded" if dest_id else "", origin, note[:200], created))


# --------------------------------------------------------------------------- remote destinations (rclone)
DEST_TYPES = {"sftp": "SFTP", "ftp": "FTP / FTPS", "s3": "S3-compatible", "drive": "Google Drive", "dropbox": "Dropbox"}
S3_PROVIDERS = {"aws": ("AWS", "Amazon S3"), "b2": ("Other", "Backblaze B2"), "wasabi": ("Wasabi", "Wasabi"),
                "r2": ("Cloudflare", "Cloudflare R2"), "minio": ("Minio", "MinIO"), "other": ("Other", "Other S3-compatible")}
SECRET_FIELDS = {"sftp": ("pass", "key_pem"), "ftp": ("pass",), "s3": ("access_key_id", "secret_access_key"),
                 "drive": ("token", "client_secret"), "dropbox": ("token", "client_secret")}
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
RUSER_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,64}$")
RPATH_RE = re.compile(r"^/?[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*/?$")
BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
REGION_RE = re.compile(r"^[a-z0-9-]{0,40}$")
ENDPOINT_RE = re.compile(r"^(https?://)?([A-Za-z0-9.-]+)(:\d{1,5})?/?$")
KEYID_RE = re.compile(r"^[A-Za-z0-9/+=._-]{4,256}$")
NOSPACE_RE = re.compile(r"^\S{4,1024}$")
CLIENT_RE = re.compile(r"^[A-Za-z0-9._-]{0,200}$")
FOLDER_RE = re.compile(r"^[A-Za-z0-9_-]{0,100}$")
PEM_RE = re.compile(r"^[A-Za-z0-9+/=\-\s:,.]+$")
RC_FLAGS = ["--contimeout", "20s", "--timeout", "120s", "--retries", "2", "--low-level-retries", "3"]


def conf_file(did):
    return os.path.join(RCLONE_DIR, f"dest-{int(did)}.conf")


def read_rc(did):
    out = {}
    for line in core.read_file(conf_file(did)).splitlines():
        if " = " in line and not line.startswith("["):
            k, v = line.split(" = ", 1)
            out[k.strip()] = v
    return out


def obscure(pw):
    if DEMO:
        return "demo-" + hashlib.sha256(pw.encode()).hexdigest()[:24]
    code, out = core.run(["rclone", "obscure", "-"], input=pw)
    check(code == 0 and out.strip(), "rclone is not installed (or failed): " + out[-200:])
    return out.strip().splitlines()[-1]


def check_public_host(host):
    """Customer-defined destinations must not point the server at itself or the private network."""
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        if DEMO:
            return
        try:
            ips = {ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, None)}
        except (socket.gaierror, ValueError):
            raise PanelError(f"Cannot resolve {host}")
    check(ips and all(ip.is_global for ip in ips), "That host is a private or local address")


def dest_payload(typ, d, customer):
    """Validate -> (public conf stored in the database, secrets given now in rclone config form)."""
    def s(k, n=300):
        v = str(d.get(k) or "").strip()
        check(len(v) <= n and not any(c in v for c in "\r\n\x00"), f"{k}: invalid value")
        return v

    pub, sec = {}, {}
    path = s("path", 200)
    check(not path or (RPATH_RE.match(path) and ".." not in path.split("/")), "Folder: letters, digits, . _ - and / only")
    if typ in ("sftp", "ftp"):
        host = s("host", 253).lower()
        check(HOSTNAME_RE.match(host), "Enter a valid host name or IP")
        if customer:
            check_public_host(host)
        try:
            port = int(d.get("port") or (22 if typ == "sftp" else 21))
        except (TypeError, ValueError):
            port = 0
        check(1 <= port <= 65535, "Invalid port")
        user = s("user", 64)
        check(RUSER_RE.match(user), "Enter the login user name")
        pub.update(host=host, port=port, user=user, path=path)
        if typ == "ftp":
            pub["tls"] = bool(d.get("tls"))
        pw = str(d.get("pass") or "")
        if pw:
            check(len(pw) <= 256 and not any(c in pw for c in "\r\n\x00"), "Invalid password")
            sec["pass"] = obscure(pw)
        if typ == "sftp" and str(d.get("key_pem") or "").strip():
            pem = str(d.get("key_pem")).strip().replace("\r\n", "\n")
            check(len(pem) < 16384 and pem.startswith("-----BEGIN") and "PRIVATE KEY-----" in pem and PEM_RE.match(pem),
                  "Paste an unencrypted private key in PEM/OpenSSH format")
            sec["key_pem"] = pem.replace("\n", "\\n")
    elif typ == "s3":
        prov = d.get("provider") if d.get("provider") in S3_PROVIDERS else "aws"
        region = s("region", 40).lower()
        check(REGION_RE.match(region), "Invalid region")
        bucket = s("bucket", 63)
        check(BUCKET_RE.match(bucket), "Enter a valid bucket name (lowercase)")
        endpoint = s("endpoint", 300)
        if not endpoint:
            if prov == "b2":
                check(region, "Enter the B2 region (e.g. us-west-004)")
                endpoint = f"https://s3.{region}.backblazeb2.com"
            elif prov == "wasabi":
                endpoint = f"https://s3.{region or 'us-east-1'}.wasabisys.com"
            elif prov != "aws":
                raise PanelError("Enter the endpoint URL" + (" (https://<account id>.r2.cloudflarestorage.com)" if prov == "r2" else ""))
        if endpoint:
            m = ENDPOINT_RE.match(endpoint)
            check(m, "Invalid endpoint URL")
            if customer:
                check_public_host(m.group(2))
        if prov == "aws":
            check(region, "Enter the AWS region (e.g. eu-central-1)")
        pub.update(provider=prov, region=region or ("auto" if prov == "r2" else ""), endpoint=endpoint, bucket=bucket, path=path)
        kid, ksec = s("access_key_id", 256), str(d.get("secret_access_key") or "").strip()
        if kid:
            check(KEYID_RE.match(kid), "Invalid access key ID")
            sec["access_key_id"] = kid
        if ksec:
            check(NOSPACE_RE.match(ksec), "Invalid secret access key")
            sec["secret_access_key"] = ksec
    elif typ in ("drive", "dropbox"):
        cid = s("client_id", 200)
        check(CLIENT_RE.match(cid), "Invalid client ID")
        pub.update(client_id=cid, path=path)
        if typ == "drive":
            fid = s("root_folder_id", 100)
            check(FOLDER_RE.match(fid), "Invalid folder ID")
            pub["root_folder_id"] = fid
        tok = str(d.get("token") or "").strip()
        if tok:
            try:
                tj = json.loads(tok)
            except ValueError:
                raise PanelError("Token must be the JSON printed by `rclone authorize`")
            check(isinstance(tj, dict) and tj.get("access_token"), "Token must be the JSON printed by `rclone authorize`")
            sec["token"] = json.dumps(tj, separators=(",", ":"))
        csec = str(d.get("client_secret") or "").strip()
        if csec:
            check(NOSPACE_RE.match(csec) and len(csec) <= 300, "Invalid client secret")
            sec["client_secret"] = csec
    else:
        raise PanelError("Unknown destination type")
    return pub, sec


def render_rc(did, typ, pub, sec):
    lines = [f"[d{int(did)}]"]

    def kv(k, v):
        v = str(v if v is not None else "")
        if v != "":
            check(not any(c in v for c in "\r\n\x00"), "Invalid configuration value")
            lines.append(f"{k} = {v}")
    if typ == "sftp":
        kv("type", "sftp"); kv("host", pub["host"]); kv("user", pub["user"]); kv("port", pub["port"])  # noqa: E702
        kv("pass", sec.get("pass")); kv("key_pem", sec.get("key_pem"))  # noqa: E702
        kv("shell_type", "none"); kv("md5sum_command", "none"); kv("sha1sum_command", "none")  # noqa: E702
    elif typ == "ftp":
        kv("type", "ftp"); kv("host", pub["host"]); kv("user", pub["user"]); kv("port", pub["port"])  # noqa: E702
        kv("pass", sec.get("pass")); kv("explicit_tls", "true" if pub.get("tls") else "false")  # noqa: E702
    elif typ == "s3":
        kv("type", "s3"); kv("provider", S3_PROVIDERS[pub["provider"]][0]); kv("env_auth", "false")  # noqa: E702
        kv("access_key_id", sec.get("access_key_id")); kv("secret_access_key", sec.get("secret_access_key"))  # noqa: E702
        kv("region", pub.get("region")); kv("endpoint", pub.get("endpoint")); kv("acl", "private")  # noqa: E702
        kv("no_check_bucket", "true")
    elif typ == "drive":
        kv("type", "drive"); kv("scope", "drive"); kv("client_id", pub.get("client_id"))  # noqa: E702
        kv("client_secret", sec.get("client_secret")); kv("token", sec.get("token"))  # noqa: E702
        kv("root_folder_id", pub.get("root_folder_id"))
    elif typ == "dropbox":
        kv("type", "dropbox"); kv("client_id", pub.get("client_id"))  # noqa: E702
        kv("client_secret", sec.get("client_secret")); kv("token", sec.get("token"))  # noqa: E702
    return "\n".join(lines) + "\n"


def rpath(dest, *extra):
    c = jl(dest["conf"], {})
    segs = [c["bucket"]] if dest["type"] == "s3" and c.get("bucket") else []
    p = str(c.get("path") or "")
    lead = "/" if p.startswith("/") and dest["type"] in ("sftp", "ftp") else ""
    segs += [x for x in p.split("/") if x] + [str(e) for e in extra if e]
    return f"d{dest['id']}:" + lead + "/".join(segs)


def demo_dir(remote):
    tail = remote.split(":", 1)[1]
    return os.path.join(DEMO_REMOTE, remote.split(":", 1)[0], *[x for x in tail.split("/") if x])


def rclone(dest, args, timeout=300):
    if not core.which("rclone"):
        raise PanelError("rclone is not installed on this server (App Store > rclone, or: curl https://rclone.org/install.sh | bash)")
    return core.run(["rclone", "--config", conf_file(dest["id"])] + RC_FLAGS + args, timeout=timeout)


def remote_test(dest):
    if DEMO:
        os.makedirs(demo_dir(rpath(dest)), exist_ok=True)
        return True, "Connected (demo mode: a local folder stands in for the remote)"
    code, out = rclone(dest, ["mkdir", rpath(dest)], 90)
    if code != 0:
        return False, out[-500:] or "connection failed"
    code, out = rclone(dest, ["lsf", "--max-depth", "1", rpath(dest)], 90)
    return code == 0, ("Connected, folder is reachable" if code == 0 else out[-500:])


def remote_put(dest, local, account):
    remote = rpath(dest, account, os.path.basename(local))
    if DEMO:
        os.makedirs(os.path.dirname(demo_dir(remote)), exist_ok=True)
        shutil.copyfile(local, demo_dir(remote))
        return
    code, out = rclone(dest, ["copyto", local, remote], 24 * 3600)
    check(code == 0, "Upload failed: " + out[-500:])


def remote_list(dest, account):
    out_rows = []
    if DEMO:
        d = demo_dir(rpath(dest, account))
        names = [(f, os.path.getsize(os.path.join(d, f))) for f in os.listdir(d)] if os.path.isdir(d) else []
    else:
        code, out = rclone(dest, ["lsjson", "--files-only", rpath(dest, account)], 300)
        if code != 0:
            low = out.lower()
            if "not found" in low or "doesn't exist" in low or "no such" in low:
                return []
            raise PanelError("Listing failed: " + out[-500:])
        try:
            names = [(e.get("Name", ""), int(e.get("Size") or 0)) for e in json.loads(out or "[]")]
        except ValueError:
            raise PanelError("Listing failed: unexpected rclone output")
    for name, size in names:
        m = FILE_RE.match(name)
        if m and m.group(1) == account:
            out_rows.append({"file": name, "size": size, "kind": m.group(2), "encrypted": bool(m.group(4)),
                             "time": int(time.mktime(time.strptime(m.group(3), "%Y%m%d_%H%M%S")))})
    out_rows.sort(key=lambda r: r["time"], reverse=True)
    return out_rows


def remote_get(dest, account, fname, local):
    remote = rpath(dest, account, fname)
    if DEMO:
        check(os.path.isfile(demo_dir(remote)), "Remote file not found")
        shutil.copyfile(demo_dir(remote), local)
        return
    code, out = rclone(dest, ["copyto", remote, local], 24 * 3600)
    check(code == 0, "Download failed: " + out[-500:])


def remote_del(dest, account, fname):
    remote = rpath(dest, account, fname)
    if DEMO:
        if os.path.isfile(demo_dir(remote)):
            os.remove(demo_dir(remote))
        return
    code, out = rclone(dest, ["deletefile", remote], 300)
    check(code == 0, "Remote delete failed: " + out[-500:])


def remote_prune(dest, account, kind, keep, log):
    files = [f for f in remote_list(dest, account) if f["kind"] == kind]
    for f in files[max(1, keep):]:
        remote_del(dest, account, f["file"])
        log(f"  remote retention: removed {f['file']}")


def upload_row(rid, dest_id, log):
    row = query("SELECT * FROM acct_backups WHERE id=?", (rid,), one=True)
    dest = query("SELECT * FROM acct_dests WHERE id=?", (dest_id,), one=True)
    check(row and dest, "Destination not found")
    log(f"Uploading {row['file']} to {dest['name']} ({DEST_TYPES.get(dest['type'])})")
    try:
        remote_put(dest, archive_path(row), row["account"])
    except Exception as e:
        execute("UPDATE acct_backups SET dest_id=?, remote_status='failed' WHERE id=?", (dest_id, rid))
        raise PanelError(f"Archive kept locally, but the upload failed: {e}")
    execute("UPDATE acct_backups SET dest_id=?, remote_status='uploaded', remote_at=? WHERE id=?", (dest_id, int(time.time()), rid))
    log("  uploaded")


def dest_allowed(user):
    """May this customer add their own destinations? (admin setting, or a plan column allow_remote_backup)"""
    if not is_customer(user):
        return True
    c, p = conf(), core.plan_of(user) or {}
    if p.get("allow_remote_backup"):
        return True
    return c["customer_dests"] == "all" or (c["customer_dests"] == "plans" and user.get("plan_id") in c["plans"])


def get_dest(did, use=False):
    r = query("SELECT * FROM acct_dests WHERE id=?", (did,), one=True)
    if r and not core.is_admin():
        mine = r["owner_id"] == core.me()["id"]
        if not (mine or (use and r["shared"] and r["owner_id"] == 0)):
            r = None
    check(r, "Destination not found")
    return r


def usable_by(dest, user):
    return dest and (dest["owner_id"] == uid_of(user) or (dest["shared"] and dest["owner_id"] == 0) or not is_customer(user))


def mask(k, v):
    if not v:
        return ""
    return ("••••" + v[-4:]) if k == "access_key_id" and len(v) > 8 else "••••••••"


def dest_view(r, users):
    full = core.is_admin() or r["owner_id"] == (core.me() or {}).get("id")
    v = {"id": r["id"], "name": r["name"], "type": r["type"], "type_label": DEST_TYPES.get(r["type"], r["type"]),
         "shared": bool(r["shared"]), "owner_id": r["owner_id"], "owner": users.get(r["owner_id"], ""), "mine": full,
         "last_test": r["last_test"], "last_ok": bool(r["last_ok"])}
    if not full:
        v["summary"] = "Provided by your host"
        return v
    c = jl(r["conf"], {})
    stored = read_rc(r["id"])
    v["conf"] = c
    v["secrets"] = {k: mask(k, stored.get(k, "")) for k in SECRET_FIELDS.get(r["type"], ())}
    v["last_msg"] = r["last_msg"]
    if r["type"] in ("sftp", "ftp"):
        v["summary"] = f"{c.get('user')}@{c.get('host')}:{c.get('port')} {c.get('path') or '/'}"
    elif r["type"] == "s3":
        v["summary"] = f"{S3_PROVIDERS.get(c.get('provider'), ('', 'S3'))[1]} - {c.get('bucket')}/{c.get('path') or ''}"
    else:
        v["summary"] = f"{DEST_TYPES[r['type']]} - /{c.get('path') or ''}"
    return v


def remote_account(d):
    if not core.is_admin():
        return core.me()["username"]
    acct = str(d.get("account") or "admin")
    check(ACCOUNT_RE.match(acct), "Invalid account name")
    return acct


# --------------------------------------------------------------------------- schedules
def due(s, now):
    try:
        h, m = (int(x) for x in s["at"].split(":"))
    except (ValueError, AttributeError):
        return False
    for back in range(0, 32):
        day = time.localtime(now - back * 86400)
        cand = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, h, m, 0, 0, 0, -1))
        if cand > now:
            continue
        if s["freq"] == "weekly" and day.tm_wday != s["dow"]:
            continue
        if s["freq"] == "monthly" and day.tm_mday != s["dom"]:
            continue
        return (s["last_run"] or 0) < cand
    return False


def sched_key(sid):
    return os.path.join(KEY_DIR, f"sched-{int(sid)}.key")


def run_schedule(s, log):
    if s["scope"] == "server":
        targets = [None] + query("SELECT * FROM users WHERE role='customer' ORDER BY username")
    else:
        u = core.user_by_id(s["owner_id"]) if s["owner_id"] else None
        check(not s["owner_id"] or u, "The account of this schedule no longer exists")
        targets = [u]
    dest = query("SELECT * FROM acct_dests WHERE id=?", (s["dest_id"],), one=True) if s["dest_id"] else None
    pw = core.read_file(sched_key(s["id"])).strip() if s["encrypt"] else ""
    check(not s["encrypt"] or pw, "The passphrase key file of this schedule is missing - edit the schedule and set it again")
    fails = 0
    for u in targets:
        acct = account_of(u)
        use = bool(dest) and (s["owner_id"] == 0 or usable_by(dest, u))
        try:
            build(u, s["kind"], log, passphrase=pw, hint=s["hint"], schedule_id=s["id"],
                  dest_id=dest["id"] if use else 0, note=f"schedule #{s['id']}")
        except Exception as e:  # noqa: BLE001
            fails += 1
            log(f"ERROR {acct}: {e}")
        prune_local(s["id"], acct, s["keep"], log)
        if use and s["keep_remote"]:
            try:
                remote_prune(dest, acct, s["kind"], s["keep_remote"], log)
            except Exception as e:  # noqa: BLE001
                log(f"  remote retention failed: {e}")
    check(not fails, f"{fails} account(s) failed")


def run_due(log=None):
    """Called every 10 minutes by /etc/cron.d/eclatpanel-acctbackup."""
    log = log or (lambda m: print(time.strftime("[%Y-%m-%d %H:%M:%S] ") + m, flush=True))
    lockf = None
    try:
        import fcntl
        lockf = open(os.path.join(STATE, "run.lock"), "w")
        try:
            fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
    except ImportError:
        pass
    try:
        purge_expired()
        now = time.time()
        for s in query("SELECT * FROM acct_schedules WHERE enabled=1 ORDER BY id"):
            if not due(s, now):
                continue
            execute("UPDATE acct_schedules SET last_run=? WHERE id=?", (int(now), s["id"]))
            log(f"schedule #{s['id']} ({s['scope']}, {s['kind']}) starting")
            try:
                run_schedule(s, log)
                status = "ok"
            except Exception as e:  # noqa: BLE001
                status = str(e)[:300]
            execute("UPDATE acct_schedules SET last_status=? WHERE id=?", (status, s["id"]))
            log(f"schedule #{s['id']}: {status}")
    finally:
        if lockf:
            lockf.close()


def write_cron():
    if not query("SELECT id FROM acct_schedules WHERE enabled=1 LIMIT 1", one=True):
        if os.path.exists(CRON):
            os.remove(CRON)
        return
    py = shlex.quote(sys.executable)
    code = "import core; core.init_db(); import modules.acctbackup as m; m.run_due()"
    line = (f"*/10 * * * * root cd {shlex.quote(core.BASE_DIR)} && PANEL_DATA={shlex.quote(core.DATA_DIR)} {py} -c "
            f"{shlex.quote(code)} >> {shlex.quote(os.path.join(core.WWW_LOGS, 'acctbackup.log'))} 2>&1\n")
    core.write_file(CRON, "# Managed by Eclatrecon Panel - account backup schedules\n" + line, 0o644)


def sched_view(s, users, dests):
    out = dict(s)
    out["owner"] = users.get(s["owner_id"], "") if s["owner_id"] else ""
    out["dest_name"] = dests.get(s["dest_id"], "") if s["dest_id"] else ""
    out["kind_label"] = KIND_LABEL.get(s["kind"], s["kind"])
    out["has_key"] = os.path.exists(sched_key(s["id"])) if s["encrypt"] else False
    return out


# --------------------------------------------------------------------------- routes
def resolve_target(uid):
    if not core.is_admin():
        return core.me()
    try:
        uid = int(uid or 0)
    except (TypeError, ValueError):
        uid = 0
    if not uid:
        return None
    u = core.user_by_id(uid)
    check(u and u["role"] == "customer", "Unknown customer")
    return u


def usernames():
    return {u["id"]: u["username"] for u in query("SELECT id, username FROM users")}


@bp.get("/")
def overview():
    purge_expired()
    admin = core.is_admin()
    users = usernames()
    dests = {d["id"]: d["name"] for d in query("SELECT id, name FROM acct_dests")}
    if admin:
        uid = request.args.get("uid", "")
        if uid == "":
            rows = query("SELECT * FROM acct_backups ORDER BY created DESC, id DESC")
        else:
            try:
                rows = query("SELECT * FROM acct_backups WHERE owner_id=? ORDER BY created DESC, id DESC", (int(uid),))
            except ValueError:
                rows = []
    else:
        u = core.me()
        rows = query("SELECT * FROM acct_backups WHERE owner_id=? AND account=? AND expires=0 ORDER BY created DESC, id DESC",
                     (u["id"], u["username"]))
    out = {"archives": [view_row(r, users, dests) for r in rows], "admin": admin, "account": account_of(core.me()),
           "kinds": KIND_LABEL, "busy": sorted(_busy), "rclone": DEMO or core.which("rclone"),
           "can_add_dest": dest_allowed(core.me()), "demo": DEMO}
    out["total"] = sum(r["size"] for r in out["archives"])
    if admin:
        out["customers"] = [{"id": u["id"], "username": u["username"], "status": u["status"]}
                            for u in query("SELECT * FROM users WHERE role='customer' ORDER BY username")]
        out["plans"] = [{"id": p["id"], "name": p["name"]} for p in query("SELECT id, name FROM plans ORDER BY id")]
        out["conf"] = conf()
    else:
        c = conf()
        n = query("SELECT COUNT(*) n FROM acct_backups WHERE owner_id=? AND schedule_id=0 AND expires=0", (core.me()["id"],), one=True)["n"]
        out["limits"] = {"archives": n, "max_archives": c["max_archives"], "max_schedules": c["max_schedules"]}
    return ok(out)


@bp.get("/inventory")
def inventory_view():
    return ok(inventory_summary(resolve_target(request.args.get("uid"))))


@bp.post("/backup")
def backup_now():
    d = core.json_body(request)
    user = resolve_target(d.get("uid"))
    kind = d.get("kind")
    check(kind in KINDS, "Choose what to back up")
    pw = valid_pass(d.get("passphrase")) if d.get("encrypt") else ""
    hint = str(d.get("hint") or "").strip()[:100]
    check(not pw or pw not in hint, "The hint must not contain the passphrase")
    dest_id = int(d.get("dest_id") or 0)
    if dest_id:
        check(core.is_admin() or usable_by(get_dest(dest_id, use=True), user), "Destination not found")
        get_dest(dest_id, use=True)
    if is_customer(user) and not core.is_admin():
        c = conf()
        n = query("SELECT COUNT(*) n FROM acct_backups WHERE owner_id=? AND schedule_id=0 AND expires=0", (user["id"],), one=True)["n"]
        check(n < c["max_archives"], f"You can keep {c['max_archives']} manual backups - delete an old one first")
    acct = account_of(user)
    check(acct not in _busy, f"A backup or restore of {acct} is already running")
    note = str(d.get("note") or "").strip()[:200]
    tid = core.start_task(f"{KIND_LABEL[kind]} backup: {acct}",
                          [lambda w: build(user, kind, w, pw, hint, 0, dest_id, note)])
    oplog("acctbackup_create", f"{acct} {kind}")
    return ok({"task": tid}, "Backup started")


@bp.get("/<int:rid>")
def archive_detail(rid):
    row = get_archive(rid)
    return ok(view_row(row, usernames(), {d["id"]: d["name"] for d in query("SELECT id, name FROM acct_dests")}))


@bp.post("/<int:rid>/inspect")
def inspect(rid):
    """Decrypt (encrypted archives) and read + verify the manifest, to list what can be restored."""
    row = get_archive(rid)
    work = mkwork()
    try:
        path = archive_path(row)
        check(os.path.isfile(path), "The archive file is missing")
        if row["encrypted"]:
            pw = str(core.json_body(request).get("passphrase") or "")
            check(pw, "Enter the passphrase")
            decrypt(path, os.path.join(work, "a.tar"), pw)
            path = os.path.join(work, "a.tar")
        manifest, signed = unpack(path, os.path.join(work, "x"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    items = manifest.get("items") if isinstance(manifest.get("items"), dict) else {}
    signed = signed and manifest.get("account") == row["account"]
    execute("UPDATE acct_backups SET items=?, counts=?, signed=? WHERE id=?",
            (json.dumps(items), json.dumps(manifest.get("counts") or {}), 1 if signed else 0, rid))
    return ok({"items": items, "counts": manifest.get("counts") or {}, "signed": signed, "account": manifest.get("account"),
               "created": manifest.get("created"), "host": manifest.get("host"), "parts": len(manifest.get("parts") or {})},
              "Checksums verified")


@bp.get("/<int:rid>/download")
def download(rid):
    row = get_archive(rid)
    path = archive_path(row)
    check(os.path.isfile(path), "The archive file is missing")
    oplog("acctbackup_download", row["file"])
    return send_file(path, as_attachment=True, download_name=row["file"])


@bp.post("/<int:rid>/delete")
def delete_archive(rid):
    row = get_archive(rid)
    delete_row(row, remote=bool(core.json_body(request).get("remote")))
    oplog("acctbackup_delete", row["file"])
    return ok(msg="Backup deleted")


@bp.post("/<int:rid>/upload")
def upload_archive(rid):
    row = get_archive(rid)
    did = int(core.json_body(request).get("dest_id") or 0)
    dest = get_dest(did, use=True)
    owner = core.user_by_id(row["owner_id"]) if row["owner_id"] else None
    check(usable_by(dest, owner) or core.is_admin(), "Destination not found")
    tid = core.start_task(f"Upload {row['file']} to {dest['name']}", [lambda w: upload_row(rid, did, w)])
    return ok({"task": tid}, "Upload started")


@bp.post("/<int:rid>/restore")
def restore_archive(rid):
    row = get_archive(rid)
    d = core.json_body(request)
    actor_admin = core.is_admin()
    created = None
    if d.get("mode") == "new":
        core.admin_only()
        target, pw = create_customer(d.get("new"))
        created = {"id": target["id"], "username": target["username"], "password": pw}
    elif actor_admin:
        target = user_for_account(row["account"])
    else:
        target = core.me()
    acct = account_of(target)
    check(acct not in _busy, f"A backup or restore of {acct} is already running")
    passphrase = str(d.get("passphrase") or "")
    check(not row["encrypted"] or passphrase, "Enter the passphrase of this encrypted archive")
    trust = actor_admin and bool(d.get("trust"))
    sel = d.get("parts") if isinstance(d.get("parts"), dict) else {}
    if created and not sel:
        sel = {k: True for k in ("home", "sites", "mysql", "pgsql", "mail", "dns", "cron", "apps")}
    tid = core.start_task(f"Restore {row['file']} into {acct}",
                          [lambda w: do_restore(rid, target, sel, passphrase, trust, actor_admin, w)])
    oplog("acctbackup_restore", f"{row['file']} -> {acct}")
    return ok({"task": tid, "customer": created}, "Restore started")


@bp.post("/import")
def import_archive():
    """Admin: add an archive file (e.g. downloaded from another server running this panel)."""
    core.admin_only()
    up = request.files.get("file")
    check(up, "Choose an archive file")
    fname = os.path.basename(up.filename or "")
    m = FILE_RE.match(fname)
    check(m, "File name must look like <account>_<full|home|databases|email>_<YYYYmmdd_HHMMSS>.tar[.enc]")
    acct = m.group(1)
    path = os.path.join(ROOT, acct, fname)
    check(not os.path.exists(path) and not query("SELECT id FROM acct_backups WHERE file=?", (fname,), one=True),
          "An archive with this name already exists")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    up.save(path)
    try:
        rid = register_archive(path, acct, "upload", note="uploaded")
    except PanelError:
        os.remove(path)
        raise
    oplog("acctbackup_import", fname)
    return ok({"id": rid}, "Archive added")


# ----- schedules
@bp.get("/schedules")
def list_schedules():
    users = usernames()
    dests = {d["id"]: d["name"] for d in query("SELECT id, name FROM acct_dests")}
    where, args = core.scope()
    rows = query(f"SELECT * FROM acct_schedules WHERE {where} ORDER BY id", args)
    if not core.is_admin():
        rows = [r for r in rows if r["scope"] == "account"]
    return ok([sched_view(r, users, dests) for r in rows])


@bp.post("/schedules")
def save_schedule():
    d = core.json_body(request)
    sid = int(d.get("id") or 0)
    base = None
    if sid:
        base = query("SELECT * FROM acct_schedules WHERE id=?", (sid,), one=True)
        core.own(base, "Schedule")
    if core.is_admin():
        scope = "server" if d.get("scope") == "server" else "account"
        owner = None if scope == "server" else resolve_target(d.get("uid"))
    else:
        scope, owner = "account", core.me()
        if not sid:
            n = query("SELECT COUNT(*) n FROM acct_schedules WHERE owner_id=?", (owner["id"],), one=True)["n"]
            check(n < conf()["max_schedules"], f"You can have {conf()['max_schedules']} backup schedules")
    kind = d.get("kind")
    check(kind in KINDS, "Choose what to back up")
    freq = d.get("freq") if d.get("freq") in ("daily", "weekly", "monthly") else "daily"
    at = str(d.get("at") or "")
    check(HHMM_RE.match(at), "Time must be HH:MM (24h, server time)")
    try:
        dow, dom = max(0, min(int(d.get("dow") or 0), 6)), max(1, min(int(d.get("dom") or 1), 28))
        keep, keep_remote = max(1, min(int(d.get("keep") or 7), 100)), max(0, min(int(d.get("keep_remote") or 0), 100))
    except (TypeError, ValueError):
        raise PanelError("Numbers only, please")
    dest_id = int(d.get("dest_id") or 0)
    if dest_id:
        dest = get_dest(dest_id, use=True)
        check(scope == "server" or usable_by(dest, owner), "Destination not found")
    encrypt = bool(d.get("encrypt"))
    hint = str(d.get("hint") or "").strip()[:100]
    pw = str(d.get("passphrase") or "")
    if encrypt and pw:
        valid_pass(pw)
        check(pw not in hint, "The hint must not contain the passphrase")
    if encrypt and not pw:
        check(sid and os.path.exists(sched_key(sid)), "Enter a passphrase for encrypted backups")
    vals = (owner["id"] if is_customer(owner) else 0, scope, kind, freq, at, dow, dom, keep, keep_remote, dest_id,
            1 if encrypt else 0, hint, 1 if d.get("enabled", True) else 0)
    if sid:
        execute("UPDATE acct_schedules SET owner_id=?,scope=?,kind=?,freq=?,at=?,dow=?,dom=?,keep=?,keep_remote=?,dest_id=?,"
                "encrypt=?,hint=?,enabled=? WHERE id=?", vals + (sid,))
    else:
        sid = execute("INSERT INTO acct_schedules(owner_id,scope,kind,freq,at,dow,dom,keep,keep_remote,dest_id,encrypt,hint,"
                      "enabled,last_run,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals + (int(time.time()), int(time.time())))
    if encrypt and pw:
        write_secret(sched_key(sid), pw)
    elif not encrypt and os.path.exists(sched_key(sid)):
        os.remove(sched_key(sid))
    write_cron()
    oplog("acctbackup_schedule", f"#{sid} {scope} {kind} {freq} {at}")
    return ok({"id": sid}, "Schedule saved")


def get_schedule(sid):
    s = core.own(query("SELECT * FROM acct_schedules WHERE id=?", (sid,), one=True), "Schedule")
    check(core.is_admin() or s["scope"] == "account", "Schedule not found")
    return s


@bp.post("/schedules/<int:sid>/delete")
def delete_schedule(sid):
    get_schedule(sid)
    execute("DELETE FROM acct_schedules WHERE id=?", (sid,))
    if os.path.exists(sched_key(sid)):
        os.remove(sched_key(sid))
    write_cron()
    return ok(msg="Schedule deleted (its archives are kept)")


@bp.post("/schedules/<int:sid>/toggle")
def toggle_schedule(sid):
    get_schedule(sid)
    execute("UPDATE acct_schedules SET enabled=1-enabled WHERE id=?", (sid,))
    write_cron()
    return ok(msg="Updated")


@bp.post("/schedules/<int:sid>/run")
def run_schedule_now(sid):
    s = get_schedule(sid)

    def step(w):
        execute("UPDATE acct_schedules SET last_run=? WHERE id=?", (int(time.time()), sid))
        try:
            run_schedule(s, w)
            execute("UPDATE acct_schedules SET last_status='ok' WHERE id=?", (sid,))
        except Exception as e:
            execute("UPDATE acct_schedules SET last_status=? WHERE id=?", (str(e)[:300], sid))
            raise
    tid = core.start_task(f"Backup schedule #{sid} ({KIND_LABEL[s['kind']]})", [step])
    return ok({"task": tid}, "Started")


# ----- destinations
@bp.get("/dests")
def list_dests():
    users = usernames()
    if core.is_admin():
        rows = query("SELECT * FROM acct_dests ORDER BY id")
    else:
        rows = query("SELECT * FROM acct_dests WHERE owner_id=? OR (owner_id=0 AND shared=1) ORDER BY id", (core.me()["id"],))
    return ok({"dests": [dest_view(r, users) for r in rows], "types": DEST_TYPES,
               "providers": {k: v[1] for k, v in S3_PROVIDERS.items()}, "can_add": dest_allowed(core.me()),
               "rclone": bool(DEMO or core.which("rclone"))})


@bp.post("/dests")
def save_dest():
    d = core.json_body(request)
    did = int(d.get("id") or 0)
    customer = not core.is_admin()
    if did:
        row = get_dest(did)
        typ = row["type"]
    else:
        check(dest_allowed(core.me()), "Your plan does not include your own remote backup destinations")
        typ = d.get("type")
        check(typ in DEST_TYPES, "Choose a destination type")
        if customer:
            n = query("SELECT COUNT(*) n FROM acct_dests WHERE owner_id=?", (core.me()["id"],), one=True)["n"]
            check(n < 5, "You can have up to 5 destinations")
    name = str(d.get("name") or "").strip()[:60]
    check(name and not any(c in name for c in "\r\n<>"), "Enter a name")
    pub, sec = dest_payload(typ, d, customer)
    stored = read_rc(did) if did else {}
    merged = {k: stored.get(k, "") for k in SECRET_FIELDS[typ]}
    merged.update(sec)
    for k in d.get("clear") or []:
        if k in merged and k in ("pass", "key_pem", "client_secret"):
            merged[k] = ""
    if typ == "sftp":
        check(merged["pass"] or merged["key_pem"], "Enter a password or a private key")
    elif typ == "ftp":
        check(merged["pass"], "Enter the FTP password")
    elif typ == "s3":
        check(merged["access_key_id"] and merged["secret_access_key"], "Enter the access key ID and secret")
    else:
        check(merged["token"], "Paste the token JSON from `rclone authorize`")
    shared = 1 if (not customer and d.get("shared")) else 0
    if did:
        execute("UPDATE acct_dests SET name=?, conf=?, shared=? WHERE id=?", (name, json.dumps(pub), shared, did))
    else:
        did = execute("INSERT INTO acct_dests(owner_id,name,type,conf,shared,created) VALUES(?,?,?,?,?,?)",
                      (core.me()["id"] if customer else 0, name, typ, json.dumps(pub), shared, int(time.time())))
    write_secret(conf_file(did), render_rc(did, typ, pub, merged))
    oplog("acctbackup_dest", f"{name} ({typ})")
    return ok({"id": did}, "Destination saved")


@bp.post("/dests/<int:did>/delete")
def delete_dest(did):
    r = get_dest(did)
    execute("DELETE FROM acct_dests WHERE id=?", (did,))
    execute("UPDATE acct_schedules SET dest_id=0 WHERE dest_id=?", (did,))
    if os.path.exists(conf_file(did)):
        os.remove(conf_file(did))
    oplog("acctbackup_dest_delete", r["name"])
    return ok(msg="Destination removed (files already uploaded stay on the remote)")


@bp.post("/dests/<int:did>/test")
def test_dest(did):
    r = get_dest(did)
    good, msg = remote_test(r)
    execute("UPDATE acct_dests SET last_test=?, last_ok=?, last_msg=? WHERE id=?", (int(time.time()), 1 if good else 0, msg[:500], did))
    check(good, "Connection failed: " + msg)
    return ok({"ok": True}, msg)


@bp.get("/dests/<int:did>/files")
def dest_files(did):
    r = get_dest(did, use=True)
    acct = remote_account(request.args)
    local = {x["file"] for x in query("SELECT file FROM acct_backups")}
    rows = remote_list(r, acct)
    for x in rows:
        x["local"] = x["file"] in local
    return ok({"account": acct, "files": rows})


@bp.post("/dests/<int:did>/fetch")
def dest_fetch(did):
    r = get_dest(did, use=True)
    d = core.json_body(request)
    acct = remote_account(d)
    fname = os.path.basename(str(d.get("file") or ""))
    m = FILE_RE.match(fname)
    check(m and m.group(1) == acct, "Invalid archive name")
    check(not query("SELECT id FROM acct_backups WHERE file=?", (fname,), one=True), "This archive is already in the local list")
    if not core.is_admin():
        c = conf()
        n = query("SELECT COUNT(*) n FROM acct_backups WHERE owner_id=? AND schedule_id=0 AND expires=0", (core.me()["id"],), one=True)["n"]
        check(n < c["max_archives"], f"You can keep {c['max_archives']} manual backups - delete an old one first")

    def step(w):
        path = os.path.join(ROOT, acct, fname)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".part"
        w(f"Downloading {fname} from {r['name']}")
        try:
            remote_get(r, acct, fname, tmp)
            os.replace(tmp, path)
            rid = register_archive(path, acct, "remote", r["id"], f"fetched from {r['name']}")
        except Exception:
            for p in (tmp, path):
                if os.path.exists(p) and not query("SELECT id FROM acct_backups WHERE file=?", (fname,), one=True):
                    os.remove(p)
            raise
        w(f"Done - archive #{rid} is in the list, ready to restore or download")
    tid = core.start_task(f"Fetch {fname}", [step])
    return ok({"task": tid}, "Download started")


@bp.post("/dests/<int:did>/remove")
def dest_remove(did):
    r = get_dest(did, use=True)
    d = core.json_body(request)
    acct = remote_account(d)
    fname = os.path.basename(str(d.get("file") or ""))
    m = FILE_RE.match(fname)
    check(m and m.group(1) == acct, "Invalid archive name")
    remote_del(r, acct, fname)
    execute("UPDATE acct_backups SET remote_status='' WHERE file=? AND dest_id=?", (fname, did))
    oplog("acctbackup_remote_delete", f"{r['name']}: {fname}")
    return ok(msg="Remote copy deleted")


# ----- admin settings
@bp.get("/settings")
def get_settings():
    core.admin_only()
    return ok(conf())


@bp.post("/settings")
def save_settings():
    core.admin_only()
    d = core.json_body(request)
    c = conf()
    c["customer_dests"] = d.get("customer_dests") if d.get("customer_dests") in ("off", "all", "plans") else "off"
    plan_ids = {p["id"] for p in query("SELECT id FROM plans")}
    c["plans"] = sorted({int(x) for x in (d.get("plans") or []) if str(x).isdigit() and int(x) in plan_ids})
    c["on_delete"] = "delete" if d.get("on_delete") == "delete" else "keep"
    try:
        c["keep_days"] = max(1, min(int(d.get("keep_days") or 30), 365))
        c["max_archives"] = max(1, min(int(d.get("max_archives") or 10), 100))
        c["max_schedules"] = max(0, min(int(d.get("max_schedules") or 3), 20))
    except (TypeError, ValueError):
        raise PanelError("Numbers only, please")
    core.set_setting("acctbackup_conf", json.dumps(c))
    oplog("acctbackup_settings", json.dumps(c))
    return ok(c, "Settings saved")


# --------------------------------------------------------------------------- account hooks (accounts.py ext_hook)
def on_customer_delete(uid):
    """Keep the customer's archives for N days (admin-only, as orphans) or delete them now, per the admin setting.
    Archives are re-owned by the admin (owner_id 0) so a future customer that reuses this id never sees them."""
    c = conf()
    for r in query("SELECT * FROM acct_backups WHERE owner_id=?", (uid,)):
        if c["on_delete"] == "delete":
            delete_row(r)
        else:
            execute("UPDATE acct_backups SET owner_id=0, expires=? WHERE id=?",
                    (int(time.time()) + c["keep_days"] * 86400, r["id"]))
    for s in query("SELECT id FROM acct_schedules WHERE owner_id=?", (uid,)):
        if os.path.exists(sched_key(s["id"])):
            os.remove(sched_key(s["id"]))
    execute("DELETE FROM acct_schedules WHERE owner_id=?", (uid,))
    for dst in query("SELECT id FROM acct_dests WHERE owner_id=?", (uid,)):
        if os.path.exists(conf_file(dst["id"])):
            os.remove(conf_file(dst["id"]))
        execute("UPDATE acct_schedules SET dest_id=0 WHERE dest_id=?", (dst["id"],))
    execute("DELETE FROM acct_dests WHERE owner_id=?", (uid,))
    write_cron()
