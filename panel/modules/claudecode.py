"""Claude Code: Anthropic's coding agent, working on a website's or app's source code.

Every panel user signs in with their OWN Claude account (claude auth login - a Claude Pro/Max/Team
subscription, no API key). Credentials live in /www/server/claude/<user> (CLAUDE_CONFIG_DIR), outside the
customer's home, so PHP code on their sites can't read the login token.

Two ways to use it:
  * Chat     - a desktop-style multi-turn conversation per project. Every message runs the real CLI:
               `claude -p --output-format stream-json --verbose --input-format stream-json` with the message
               (text + optional base64 images) written to stdin as a stream-json user message. Follow-ups resume
               the same Claude session (`--resume <session_id>`). Events are streamed live over the WebSocket
               /ws/claude-chat (polling fallback: GET /runs/<id>?offset=).
  * Terminal - the full interactive Claude Code in a browser terminal (WebSocket + PTY).

Composer options: model (opus/sonnet/haiku aliases), effort (`--effort` when the installed CLI has it, otherwise
MAX_THINKING_TOKENS), permission mode, @file mentions, image attachments, error-log attachment, slash commands
(/review /init /compact handled here; /clear /model /effort /cost in the browser).

Permission modes. -p mode can't stop and ask, so "Ask before edits" = acceptEdits + a restore point + a per-file
review after the turn (Accept all / Revert all / revert one file). "Auto-accept edits" = acceptEdits (changes are
marked accepted but can still be undone). "Plan" = read-only. "Bypass" = bypassPermissions (admin only, and only
when the policy allows it).

Security model
  * Runs as the customer's own Linux user (root for the admin), inside the customer's resource slice.
  * Sandbox (systemd-run): the whole filesystem is read-only except the chosen project folder and the user's
    Claude config folder; private /tmp; no privilege escalation; kernel/cgroup settings protected; RAM, CPU,
    process and time limits per run. The admin may open an unsandboxed "full server" terminal for themselves.
  * Admin policy: which modes customers get, whether Claude may run commands or use the web, secret-file
    protection (.env, wp-config.php, keys), daily run limit, turn limit, timeouts.
  * The prompt is passed on stdin (never on the command line, so other users can't see it in `ps`).
  * Uploaded images live in /www/server/claude/.uploads/<user>/ (root only, 0600, hidden from every sandbox) and
    are deleted when the run ends.
"""
import os
import re
import json
import time
import uuid
import base64
import shutil
import signal
import difflib
import tarfile
import threading
import subprocess

from flask import Blueprint, request, session, Response

import core
from core import ok, query, execute, check, oplog, PanelError, DEMO

bp = Blueprint("claudecode", __name__, url_prefix="/api/claudecode")
ADMIN_PATHS = ("/api/claudecode/policy",)

CFG_ROOT = os.path.join(core.SERVER_DIR, "claude")
UPLOAD_ROOT = os.path.join(CFG_ROOT, ".uploads")
RUN_DIR = os.path.join(core.DATA_DIR, "claude_runs")
for _d in (CFG_ROOT, UPLOAD_ROOT, RUN_DIR):
    os.makedirs(_d, exist_ok=True)
if not DEMO:
    os.chmod(UPLOAD_ROOT, 0o700)

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS claude_runs (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, project TEXT, project_name TEXT, cwd TEXT,
    prompt TEXT, mode TEXT, session_id TEXT DEFAULT '', status TEXT DEFAULT 'running', cost REAL DEFAULT 0,
    turns INTEGER DEFAULT 0, pid INTEGER DEFAULT 0, created INTEGER, finished INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS claude_chats (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, project TEXT, project_name TEXT, cwd TEXT,
    title TEXT DEFAULT '', session_id TEXT DEFAULT '', model TEXT DEFAULT '', effort TEXT DEFAULT '',
    mode TEXT DEFAULT 'default', seed TEXT DEFAULT '', created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS claude_uploads (
    id TEXT PRIMARY KEY, owner_id INTEGER DEFAULT 0, name TEXT, mime TEXT, size INTEGER, created INTEGER);
""")
for _c, _d in (("model", "TEXT DEFAULT ''"), ("changes", "TEXT DEFAULT ''"), ("snapshot", "INTEGER DEFAULT 0"),
               ("undone", "INTEGER DEFAULT 0"), ("unit", "TEXT DEFAULT ''"), ("chat_id", "INTEGER DEFAULT 0"),
               ("effort", "TEXT DEFAULT ''"), ("kind", "TEXT DEFAULT 'chat'"), ("review", "TEXT DEFAULT ''"),
               ("reverted", "TEXT DEFAULT ''"), ("in_tokens", "INTEGER DEFAULT 0"), ("out_tokens", "INTEGER DEFAULT 0"),
               ("duration_ms", "INTEGER DEFAULT 0")):
    core.add_column("claude_runs", _c, _d)
core.add_column("plans", "allow_ai", "INTEGER DEFAULT 1")
core.add_column("plans", "ai_daily_runs", "INTEGER DEFAULT 0")   # 0 = use the server-wide policy

# mode key -> (--permission-mode value, edits files, needs review after)
MODES = {"default": ("acceptEdits", True, True),
         "acceptEdits": ("acceptEdits", True, False),
         "plan": ("plan", False, False),
         "bypass": ("bypassPermissions", True, False)}
LEGACY_MODES = {"ask": "plan", "edit": "acceptEdits"}
MODELS = {"": None, "sonnet": "sonnet", "opus": "opus", "haiku": "haiku"}
EFFORTS = {"": None, "low": 0, "medium": 8000, "high": 32000, "max": 63999}   # MAX_THINKING_TOKENS fallback
COMMANDS = ("", "review", "init", "compact")
BIN_PATHS = ("/usr/bin/claude", "/usr/local/bin/claude", "/root/.local/bin/claude")
SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
UPLOAD_RE = re.compile(r"^[a-f0-9]{32}$")
IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}
IMAGE_MAX, IMAGES_PER_MSG = 5 * 1024 * 1024, 5
POLICY_DEFAULT = {"sandbox": True, "snapshots": True, "customer_edit": True, "customer_bash": False,
                  "web_tools": True, "hide_secrets": True, "allow_bypass": False, "max_turns": 60, "timeout_min": 30,
                  "mem_mb": 2048, "cpu": 1.0, "daily_runs": 100}
# Commands Claude may never run, whatever the user allows (permission rule syntax)
DENY_BASH = ["Bash(sudo *)", "Bash(su *)", "Bash(ssh *)", "Bash(scp *)", "Bash(crontab *)", "Bash(systemctl *)",
             "Bash(shutdown *)", "Bash(reboot *)", "Bash(mkfs *)", "Bash(dd *)", "Bash(chmod 777 *)",
             "Bash(curl * | sh)", "Bash(curl * | bash)", "Bash(wget * | sh)"]
SECRET_GLOBS = ["**/.env", "**/.env.*", "**/wp-config.php", "**/*.pem", "**/*.key", "**/id_rsa*", "**/.ssh/**",
                "**/auth.json", "**/.npmrc", "**/.git-credentials"]
SKIP_DIRS = {"node_modules", "vendor", ".git", ".cache", "__pycache__", ".venv", "venv", ".next", ".nuxt",
             ".eclat-versions", ".trash"}
SNAP_MAX_FILES, SNAP_MAX_BYTES, DIFF_MAX = 20000, 300 * 1024 * 1024, 400 * 1024
TOOL_RESULT_MAX = 6000      # characters of a tool result kept in the chat log
REVIEW_DIFF_MAX = 60000     # characters of diff sent with /review
_procs = {}      # run id -> Popen
_results = {}    # run id -> final result text (for /compact)
_files_cache = {}
_caps = {}

REVIEW_PROMPT = (
    "Do a careful code review{what}. Do not modify any files. Report your findings in Markdown grouped under the "
    "headings **Critical**, **Warnings** and **Suggestions** (leave out empty groups). For every finding give the "
    "file and line, what is wrong, why it matters, and the exact fix. Look for bugs, security problems (injection, "
    "XSS, auth, secrets, unsafe file handling), performance problems and code that will break on edge cases. End "
    "with a one-line verdict.")
INIT_PROMPT = (
    "Please analyze this codebase and create a CLAUDE.md file in the project root (improve it if it already "
    "exists). It is read by future Claude Code sessions, so include: the commands to build, test, lint and run "
    "the project; the high-level architecture and the main folders and files; the coding conventions in use; and "
    "anything a developer must be careful with. Keep it concise and specific to this project.")
COMPACT_PROMPT = (
    "Summarize our conversation so far so that it can be continued in a fresh conversation. Include the goal, "
    "the decisions made, the files that were changed or are relevant (with paths), the current state and the "
    "next steps. Be concise but complete. Do not change any files.")


# --------------------------------------------------------------------------- policy & helpers
def policy():
    p = dict(POLICY_DEFAULT)
    try:
        p.update(json.loads(core.get_setting("claude_policy") or "{}"))
    except (ValueError, TypeError):
        pass
    return p


def claude_bin():
    if DEMO:
        return "claude"
    return shutil.which("claude") or next((p for p in BIN_PATHS if os.path.exists(p)), None)


def need_bin():
    b = claude_bin()
    check(b, "Claude Code is not installed on this server. The administrator can install it from the App Store.")
    return b


def allowed(user):
    if user["role"] == "customer":
        p = core.plan_of(user)
        check(p and p.get("allow_ai", 1), "Claude Code is not included in your hosting plan")


def is_cust(user):
    return user["role"] == "customer"


def acct_name(user):
    return user["username"] if is_cust(user) else "_admin"


def _own(path, user):
    if not DEMO and is_cust(user):
        core.run(["chown", "-R", f"{user['username']}:{user['username']}", path])


def cfg_dir(user):
    d = os.path.join(CFG_ROOT, acct_name(user))
    os.makedirs(os.path.join(d, "home"), exist_ok=True)
    if not DEMO:
        _own(d, user)
        os.chmod(d, 0o700)
    return d


def env_for(user, extra=None):
    cfg = cfg_dir(user)
    env = {"HOME": os.path.join(cfg, "home"), "CLAUDE_CONFIG_DIR": cfg, "TERM": "xterm-256color", "LANG": "C.UTF-8",
           "PATH": "/usr/local/bin:/usr/bin:/bin", "DISABLE_AUTOUPDATER": "1",
           "USER": user["username"] if is_cust(user) else "root"}
    env.update(extra or {})
    return env


def cmd_for(user, args, extra_env=None):
    """argv that runs claude as the right Linux user (no sandbox) - used for sign in/out and status."""
    b = need_bin()
    if is_cust(user) and not DEMO:
        env = [f"{k}={v}" for k, v in env_for(user, extra_env).items()]
        return ["runuser", "-u", user["username"], "--", "env", "-i", *env, b, *args]
    return [b, *args]


def sandbox_argv(user, args, cwd, unit, pty=False, full=False, extra_env=None):
    """argv that runs claude in a locked-down transient systemd unit (falls back to cmd_for without systemd)."""
    b = need_bin()
    pol = policy()
    sr = shutil.which("systemd-run") if not DEMO else None
    if DEMO or not sr or not (pol["sandbox"] or is_cust(user)):
        return cmd_for(user, args, extra_env)
    env = env_for(user, extra_env)
    a = [sr, "--quiet", "--collect", "--wait", "--pty" if pty else "--pipe", f"--unit={unit}",
         "-p", f"WorkingDirectory={cwd}", "-p", f"MemoryMax={int(pol['mem_mb'])}M",
         "-p", f"CPUQuota={int(float(pol['cpu']) * 100)}%", "-p", "TasksMax=512",
         "-p", f"RuntimeMaxSec={int(pol['timeout_min']) * 60 if not pty else 4 * 3600}"]
    if is_cust(user):
        a += [f"--uid={user['username']}", f"--gid={user['username']}", f"--slice=eclat-{user['username']}.slice"]
    if not (full and not is_cust(user)):
        a += ["-p", "ProtectSystem=strict", "-p", "ProtectHome=yes", "-p", "PrivateTmp=yes",
              "-p", "NoNewPrivileges=yes", "-p", "RestrictSUIDSGID=yes", "-p", "LockPersonality=yes",
              "-p", "ProtectKernelTunables=yes", "-p", "ProtectKernelModules=yes", "-p", "ProtectKernelLogs=yes",
              "-p", "ProtectControlGroups=yes", "-p", "ProtectClock=yes", "-p", "ProtectHostname=yes",
              "-p", f"ReadWritePaths={cwd}", "-p", f"ReadWritePaths={env['CLAUDE_CONFIG_DIR']}"]
        hide = [core.DATA_DIR, "/etc/shadow", "/etc/gshadow", "/etc/ssh", "/etc/letsencrypt",
                os.path.join(core.SERVER_DIR, "panel")]
        # every other user's Claude folder, and the image upload store (.uploads), are invisible
        hide += [os.path.join(CFG_ROOT, d) for d in os.listdir(CFG_ROOT) if d != acct_name(user)]
        for h in hide:
            a += ["-p", f"InaccessiblePaths=-{h}"]
    for k, v in env.items():
        a += ["-E", f"{k}={v}"]
    return a + [b, *args]


def stop_unit(unit):
    if unit and not DEMO and shutil.which("systemctl"):
        core.run(["systemctl", "stop", unit], timeout=30)


def cli_caps():
    """What the installed claude CLI supports (checked once from `claude --help`, re-checked every 6 hours)."""
    if _caps and time.time() - _caps.get("t", 0) < 6 * 3600:
        return _caps
    caps = {"t": time.time(), "effort": False, "effort_levels": [], "partial": False, "version": ""}
    if DEMO:
        caps.update(partial=True, version="demo")
    else:
        b = claude_bin()
        if b:
            env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "DISABLE_AUTOUPDATER": "1", "LANG": "C.UTF-8"}
            try:
                txt = subprocess.run([b, "--help"], capture_output=True, text=True, timeout=25, env=env, cwd="/").stdout or ""
                ver = subprocess.run([b, "--version"], capture_output=True, text=True, timeout=25, env=env, cwd="/").stdout or ""
            except (OSError, subprocess.SubprocessError):
                txt, ver = "", ""
            caps["version"] = ver.strip()[:60]
            caps["partial"] = "--include-partial-messages" in txt
            m = re.search(r"--effort\b(.*?)(?:\n\s*-{1,2}[a-zA-Z]|\Z)", txt, re.S)
            if m:
                caps["effort"] = True
                lv = [x for x in ("low", "medium", "high", "xhigh", "max") if re.search(r"\b" + x + r"\b", m.group(1))]
                caps["effort_levels"] = lv or ["low", "medium", "high"]
    _caps.clear()
    _caps.update(caps)
    return _caps


def effort_args(effort):
    """(extra CLI args, extra env) for an effort level."""
    if not effort:
        return [], {}
    caps = cli_caps()
    if caps["effort"]:
        lv = caps["effort_levels"]
        if effort in lv:
            return ["--effort", effort], {}
        if effort == "max":
            return ["--effort", next(x for x in ("max", "xhigh", "high", "medium", "low") if x in lv or x == "low")], {}
        return ["--effort", "high" if "high" in lv else lv[-1]], {}
    return [], {"MAX_THINKING_TOKENS": str(EFFORTS[effort])}


def demo_login_file(user):
    return os.path.join(cfg_dir(user), ".demo-login.json")


def auth_status(user):
    if DEMO:
        try:
            return {"logged_in": True, **json.loads(core.read_file(demo_login_file(user)))}
        except (OSError, ValueError, TypeError):
            return {"logged_in": False}
    if not claude_bin():
        return {"logged_in": False}
    try:
        p = subprocess.run(cmd_for(user, ["auth", "status"]), capture_output=True, text=True, timeout=25,
                           env=env_for(user), cwd="/")
        data = {}
        try:
            data = json.loads(p.stdout or "{}")
        except ValueError:
            pass
        method = data.get("authMethod") or ("claude.ai" if p.returncode == 0 else "none")
        return {"logged_in": p.returncode == 0 and method != "none", "method": method,
                "email": data.get("email") or data.get("emailAddress") or "",
                "plan": data.get("subscriptionType") or data.get("organizationName") or ""}
    except (OSError, subprocess.SubprocessError, PanelError):
        return {"logged_in": False}


def projects(user):
    """Folders this user may point Claude Code at: their websites, applications and home folder."""
    out = []
    where, args = core.scope()
    for s in query(f"SELECT id, domain, root, owner_id FROM sites WHERE {where} ORDER BY domain", args):
        out.append({"key": f"site:{s['id']}", "name": s["domain"], "kind": "Website", "path": s["root"], "domain": s["domain"]})
    try:
        for a in query(f"SELECT id, name, root, owner_id FROM runtime_apps WHERE {where} ORDER BY name", args):
            out.append({"key": f"app:{a['id']}", "name": a["name"], "kind": "Application", "path": a["root"]})
    except Exception:  # noqa: BLE001 - Applications module not present
        pass
    if is_cust(user):
        out.append({"key": "home", "name": "My home folder", "kind": "Folder", "path": core.home_of(user)})
    return out


def resolve(user, key):
    p = next((x for x in projects(user) if x["key"] == key), None)
    check(p, "Choose a website or application")
    path = os.path.realpath(p["path"])
    if is_cust(user):
        home = os.path.realpath(core.home_of(user))
        check(path == home or path.startswith(home + os.sep), "That folder is outside your account")
    if DEMO:
        os.makedirs(path, exist_ok=True)
    check(os.path.isdir(path), "The project folder does not exist yet")
    return p, path


def log_path(rid):
    return os.path.join(RUN_DIR, f"{int(rid)}.jsonl")


def snap_path(rid):
    return os.path.join(RUN_DIR, f"{int(rid)}.snap.tar.gz")


def get_run(rid):
    return core.own(query("SELECT * FROM claude_runs WHERE id=?", (rid,), one=True), "Conversation")


def get_chat(cid):
    return core.own(query("SELECT * FROM claude_chats WHERE id=?", (cid,), one=True), "Chat")


def runs_today(uid):
    t0 = int(time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1)))
    return query("SELECT COUNT(*) n FROM claude_runs WHERE owner_id=? AND created>=?", (uid, t0), one=True)["n"]


def daily_limit(user):
    if not is_cust(user):
        return 0
    p = core.plan_of(user) or {}
    return int(p.get("ai_daily_runs") or policy()["daily_runs"] or 0)


def _emit(rid, ev):
    with open(log_path(rid), "a", encoding="utf-8") as f:
        f.write(json.dumps(ev) + "\n")


def _rm(*paths):
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


def modes_for(user):
    pol = policy()
    edit = not is_cust(user) or pol["customer_edit"]
    out = ["plan"]
    if edit:
        out = ["default", "acceptEdits", "plan"]
    if not is_cust(user) and pol["allow_bypass"]:
        out.append("bypass")
    return out


def _migrate_legacy():
    """Older single-message runs (no chat) become chats, grouped by Claude session."""
    try:
        rows = query("SELECT * FROM claude_runs WHERE chat_id=0 OR chat_id IS NULL ORDER BY id")
    except Exception:  # noqa: BLE001
        return
    by_sid = {}
    for r in rows:
        key = (r["owner_id"], r["project"], r["session_id"]) if r["session_id"] else None
        cid = by_sid.get(key) if key else None
        if not cid:
            cid = execute("INSERT INTO claude_chats(owner_id,project,project_name,cwd,title,session_id,model,mode,created,updated) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?)", (r["owner_id"], r["project"], r["project_name"], r["cwd"],
                                                          (r["prompt"] or "Chat")[:80], r["session_id"] or "", r["model"] or "",
                                                          LEGACY_MODES.get(r["mode"], r["mode"] or "plan"), r["created"], r["created"]))
            if key:
                by_sid[key] = cid
        execute("UPDATE claude_runs SET chat_id=?, mode=? WHERE id=?", (cid, LEGACY_MODES.get(r["mode"], r["mode"]), r["id"]))
    # runs left "running" by a panel restart can never finish
    execute("UPDATE claude_runs SET status='stopped', pid=0 WHERE status='running' AND created<?", (int(time.time()) - 6 * 3600,))


_migrate_legacy()


# --------------------------------------------------------------------------- restore points
def manifest(root, limit=True):
    out, total = {}, 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d))]
        for f in files:
            p = os.path.join(dirpath, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            out[os.path.relpath(p, root).replace(os.sep, "/")] = [st.st_size, int(st.st_mtime)]
            total += st.st_size
            if limit and (len(out) > SNAP_MAX_FILES or total > SNAP_MAX_BYTES):
                return None
    return out


def make_snapshot(rid, root):
    m = manifest(root)
    if m is None:
        return None
    with tarfile.open(snap_path(rid), "w:gz", compresslevel=3) as t:
        for rel in m:
            try:
                t.add(os.path.join(root, rel), arcname=rel, recursive=False)
            except OSError:
                pass
    if not DEMO:
        os.chmod(snap_path(rid), 0o600)
    with open(snap_path(rid) + ".json", "w", encoding="utf-8") as f:
        json.dump(m, f)
    return m


def diff_changes(rid, root):
    try:
        with open(snap_path(rid) + ".json", encoding="utf-8") as f:
            before = json.load(f)
    except (OSError, ValueError):
        return None
    after = manifest(root, limit=False) or {}
    added = sorted(k for k in after if k not in before)
    deleted = sorted(k for k in before if k not in after)
    changed = sorted(k for k in after if k in before and after[k] != before[k])
    return {"added": added[:500], "changed": changed[:500], "deleted": deleted[:500],
            "total": len(added) + len(deleted) + len(changed)}


def safe_target(root, rel):
    rel = str(rel).replace("\\", "/")
    check(rel and not rel.startswith("/") and ".." not in rel.split("/"), "Invalid path")
    rroot = os.path.realpath(root)
    tgt = os.path.realpath(os.path.join(rroot, rel))
    check(tgt.startswith(rroot + os.sep), "Invalid path")
    return tgt


def old_bytes(rid, rel):
    try:
        with tarfile.open(snap_path(rid), "r:gz") as t:
            m = t.getmember(rel)
            if not m.isfile():
                return None
            return t.extractfile(m).read()
    except (KeyError, OSError, tarfile.TarError):
        return None


def file_diff(rid, cwd, rel):
    """(binary, unified diff text) of one file: restore point of run rid vs now."""
    tgt = safe_target(cwd, rel)
    old = old_bytes(rid, rel) or b""
    new = b""
    if os.path.isfile(tgt) and not os.path.islink(tgt):
        with open(tgt, "rb") as f:
            new = f.read(DIFF_MAX + 1)
    if len(old) > DIFF_MAX or len(new) > DIFF_MAX or b"\0" in old[:8000] or b"\0" in new[:8000]:
        return True, ""
    a = old.decode("utf-8", "replace").splitlines()
    b = new.decode("utf-8", "replace").splitlines()
    diff = list(difflib.unified_diff(a, b, f"before/{rel}", f"after/{rel}", lineterm="", n=3))
    return False, "\n".join(diff[:3000])


def prune_snapshots(uid, keep=20):
    rows = query("SELECT id FROM claude_runs WHERE owner_id=? AND snapshot=1 ORDER BY id DESC", (uid,))
    for r in rows[keep:]:
        _rm(snap_path(r["id"]), snap_path(r["id"]) + ".json")
        execute("UPDATE claude_runs SET snapshot=0 WHERE id=?", (r["id"],))


def _jl(s, default):
    try:
        v = json.loads(s or "null")
        return default if v is None else v
    except ValueError:
        return default


def restore_file(r, rel, owner):
    """Put one file of run r back as it was before the run (removes it if the run created it)."""
    ch = _jl(r["changes"], {})
    tgt = safe_target(r["cwd"], rel)
    if rel in ch.get("added", []):
        if os.path.isfile(tgt) or os.path.islink(tgt):
            os.remove(tgt)
        return "removed"
    data = old_bytes(r["id"], rel)
    check(data is not None, "This file is not in the restore point")
    os.makedirs(os.path.dirname(tgt), exist_ok=True)
    if os.path.islink(tgt):
        os.remove(tgt)
    with open(tgt, "wb") as f:
        f.write(data)
    core.chown_owner(tgt, owner)
    return "restored"


# --------------------------------------------------------------------------- chat runs (headless)
def _finish(rid, status):
    execute("UPDATE claude_runs SET status=?, finished=?, pid=0 WHERE id=? AND status='running'",
            (status, int(time.time()), rid))
    _procs.pop(rid, None)


def _after(rid, cwd):
    r = query("SELECT * FROM claude_runs WHERE id=?", (rid,), one=True)
    if not r:
        return
    if r["snapshot"]:
        ch = diff_changes(rid, cwd)
        if ch is not None:
            review = ("pending" if r["mode"] == "default" else "accepted") if ch["total"] else ""
            execute("UPDATE claude_runs SET changes=?, review=? WHERE id=?", (json.dumps(ch), review, rid))
            _emit(rid, {"type": "panel_changes", "review": review, **ch})
    text = _results.pop(rid, None)
    if r["kind"] == "compact" and text:
        old = query("SELECT * FROM claude_chats WHERE id=?", (r["chat_id"],), one=True)
        if old:
            now = int(time.time())
            new = execute("INSERT INTO claude_chats(owner_id,project,project_name,cwd,title,model,effort,mode,seed,created,updated) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (old["owner_id"], old["project"], old["project_name"], old["cwd"],
                                                            ((old["title"] or "Chat")[:70] + " (continued)"), old["model"],
                                                            old["effort"], old["mode"], text[:20000], now, now))
            _emit(rid, {"type": "panel_compact", "chat_id": new})


def _track(rid, ev, chat_id):
    if ev.get("session_id") and ev.get("type") in ("system", "result"):
        execute("UPDATE claude_runs SET session_id=? WHERE id=?", (ev["session_id"], rid))
        if chat_id and SID_RE.match(str(ev["session_id"])):
            execute("UPDATE claude_chats SET session_id=?, updated=? WHERE id=?", (ev["session_id"], int(time.time()), chat_id))
    if ev.get("type") == "result":
        u = ev.get("usage") or {}
        tin = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
        execute("UPDATE claude_runs SET cost=?, turns=?, in_tokens=?, out_tokens=?, duration_ms=? WHERE id=?",
                (float(ev.get("total_cost_usd") or 0), int(ev.get("num_turns") or 0), tin,
                 int(u.get("output_tokens") or 0), int(ev.get("duration_ms") or 0), rid))
        if isinstance(ev.get("result"), str):
            _results[rid] = ev["result"]


def _slim(line):
    """Parse one stream-json line and shrink it for the chat log (None = drop)."""
    try:
        ev = json.loads(line)
    except ValueError:
        return {"type": "panel_text", "text": line[:4000]}
    if not isinstance(ev, dict):
        return None
    t = ev.get("type")
    if t == "stream_event":   # --include-partial-messages: keep only text / thinking deltas
        e = ev.get("event") or {}
        d = e.get("delta") or {}
        if e.get("type") == "content_block_delta" and d.get("type") == "text_delta":
            return {"type": "delta", "k": "text", "t": d.get("text", "")}
        if e.get("type") == "content_block_delta" and d.get("type") == "thinking_delta":
            return {"type": "delta", "k": "thinking", "t": d.get("thinking", "")}
        return None
    if t == "user":           # tool results: keep the start of the output only
        msg = ev.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            out = []
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    c = b.get("content")
                    if isinstance(c, list):
                        c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
                    c = str(c or "")
                    out.append({"type": "tool_result", "tool_use_id": b.get("tool_use_id"), "is_error": bool(b.get("is_error")),
                                "content": c[:TOOL_RESULT_MAX] + ("\n..." if len(c) > TOOL_RESULT_MAX else "")})
            return {"type": "user", "message": {"content": out}} if out else None
        return None
    if t == "system" and ev.get("subtype") == "init":
        return {k: ev.get(k) for k in ("type", "subtype", "session_id", "model", "cwd", "permissionMode", "claude_code_version")}
    return ev


def _prepare(rid, mode, cwd, uid):
    edits, review = MODES[mode][1], MODES[mode][2]
    if DEMO and edits:
        _demo_seed(cwd)
    if edits and (policy()["snapshots"] or review):
        _emit(rid, {"type": "panel_info", "text": "Saving a restore point of the project..."})
        m = make_snapshot(rid, cwd)
        if m is None:
            _emit(rid, {"type": "panel_info", "text": "Project is too large for a restore point (over 20,000 files or 300 MB), so review and Undo won't be available for this run."})
        else:
            execute("UPDATE claude_runs SET snapshot=1 WHERE id=?", (rid,))
            prune_snapshots(uid)


def _stdin_message(prompt, images):
    content = [{"type": "text", "text": prompt}]
    for im in images:
        content.append({"type": "image", "source": {"type": "base64", "media_type": im["mime"], "data": im["data"]}})
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"


def _worker(rid, chat_id, argv, env, cwd, prompt, images, mode, uid, timeout):
    try:
        _prepare(rid, mode, cwd, uid)
        if query("SELECT status FROM claude_runs WHERE id=?", (rid,), one=True)["status"] != "running":
            return
        try:
            p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True)
        except OSError as e:
            _emit(rid, {"type": "panel_error", "text": f"Could not start Claude Code: {e}"})
            _finish(rid, "failed")
            return
        _procs[rid] = p
        execute("UPDATE claude_runs SET pid=? WHERE id=?", (p.pid, rid))
        try:
            p.stdin.write(_stdin_message(prompt, images))
            p.stdin.close()
        except OSError:
            pass
        images = None
        timer = threading.Timer(timeout + 60, lambda: _kill_pid(p.pid))
        timer.daemon = True
        timer.start()
        with open(log_path(rid), "a", encoding="utf-8") as f:
            for line in p.stdout:
                line = line.rstrip("\n")
                if not line.strip():
                    continue
                ev = _slim(line)
                if ev is None:
                    continue
                f.write(json.dumps(ev) + "\n")
                f.flush()
                _track(rid, ev, chat_id)
        code = p.wait()
        timer.cancel()
        _after(rid, cwd)
        _finish(rid, "done" if code == 0 else ("stopped" if code < 0 else "failed"))
    except Exception as e:  # noqa: BLE001 - never leave a run "running"
        _emit(rid, {"type": "panel_error", "text": f"Internal error: {e}"})
        _finish(rid, "failed")
    finally:
        _delete_uploads(rid)


def _attach_logs(user, proj):
    out = []
    if proj.get("domain"):
        out.append(("Web server error log", os.path.join(core.WWW_LOGS, proj["domain"] + ".error.log")))
    if is_cust(user):
        out.append(("PHP error log", os.path.join(core.home_of(user), "logs", "php-error.log")))
    text = ""
    for label, p in out:
        t = core.tail(p, 60) if os.path.exists(p) else ""
        if t.strip():
            text += f"\n\n--- {label} (last lines) ---\n{t.strip()[-6000:]}"
    return text or "\n\n(The error logs are empty.)"


# --------------------------------------------------------------------------- image uploads
def _upload_dir(user):
    d = os.path.join(UPLOAD_ROOT, acct_name(user))
    os.makedirs(d, exist_ok=True)
    if not DEMO:
        os.chmod(d, 0o700)
    return d


def _upload_file(user, up):
    return os.path.join(_upload_dir(user), up["id"] + IMAGE_TYPES[up["mime"]])


def _sniff(head):
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def _read_upload(user, up):
    """Read an uploaded image safely (no symlinks, regular file, same size and type as uploaded)."""
    p = _upload_file(user, up)
    fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    try:
        st = os.fstat(fd)
        check(st.st_size == up["size"] and st.st_size <= IMAGE_MAX, "An attached image changed; attach it again")
        with os.fdopen(fd, "rb") as f:
            fd = None
            data = f.read(IMAGE_MAX + 1)
    finally:
        if fd is not None:
            os.close(fd)
    check(_sniff(data[:16]) == up["mime"], "An attached image is not a valid picture")
    return data


_run_uploads = {}   # run id -> [(user, upload row)] - deleted when the run ends


def _delete_uploads(rid):
    for user, up in _run_uploads.pop(rid, []):
        _rm(_upload_file(user, up))
        execute("DELETE FROM claude_uploads WHERE id=?", (up["id"],))


def _clean_uploads(user):
    old = query("SELECT * FROM claude_uploads WHERE owner_id=? AND created<?", (user["id"], int(time.time()) - 3 * 3600))
    for up in old:
        _rm(_upload_file(user, up))
        execute("DELETE FROM claude_uploads WHERE id=?", (up["id"],))


@bp.post("/upload")
def upload():
    u = core.me()
    allowed(u)
    f = request.files.get("file")
    check(f, "Choose an image")
    data = f.read(IMAGE_MAX + 1)
    check(len(data) <= IMAGE_MAX, "Images can be at most 5 MB")
    mime = _sniff(data[:16])
    check(mime, "Only PNG, JPEG, GIF and WebP images can be attached")
    _clean_uploads(u)
    pending = query("SELECT COUNT(*) n FROM claude_uploads WHERE owner_id=?", (u["id"],), one=True)["n"]
    check(pending < 20, "Too many images waiting to be sent. Send or remove some first.")
    up = {"id": uuid.uuid4().hex, "mime": mime, "size": len(data)}
    path = _upload_file(u, up)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
    name = re.sub(r"[^\w.\- ]", "_", os.path.basename(f.filename or "image"))[:80]
    execute("INSERT INTO claude_uploads(id,owner_id,name,mime,size,created) VALUES(?,?,?,?,?,?)",
            (up["id"], u["id"], name, mime, len(data), int(time.time())))
    return ok({"id": up["id"], "name": name, "mime": mime, "size": len(data)})


@bp.post("/upload/<uid_>/delete")
def upload_delete(uid_):
    u = core.me()
    check(UPLOAD_RE.match(uid_), "Invalid image")
    up = query("SELECT * FROM claude_uploads WHERE id=? AND owner_id=?", (uid_, u["id"]), one=True)
    if up:
        _rm(_upload_file(u, up))
        execute("DELETE FROM claude_uploads WHERE id=?", (uid_,))
    return ok(msg="Removed")


# --------------------------------------------------------------------------- project files (@ mentions)
def _file_list(cwd):
    hit = _files_cache.get(cwd)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    out = []
    for dirpath, dirs, files in os.walk(cwd):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d)))
        rel = os.path.relpath(dirpath, cwd).replace(os.sep, "/")
        if rel != ".":
            out.append(rel + "/")
        for f in sorted(files):
            out.append((f if rel == "." else f"{rel}/{f}"))
        if len(out) > 20000:
            break
    _files_cache[cwd] = (time.time(), out)
    if len(_files_cache) > 50:
        _files_cache.pop(next(iter(_files_cache)))
    return out


@bp.get("/files")
def list_files():
    u = core.me()
    allowed(u)
    _, cwd = resolve(u, request.args.get("project", ""))
    q = (request.args.get("q") or "").strip().lower().lstrip("@")[:200]
    files = _file_list(cwd)
    if not q:
        top = [f for f in files if f.count("/") == 0 or (f.endswith("/") and f.count("/") == 1)]
        return ok({"files": top[:40], "total": len(files)})
    scored = []
    for f in files:
        lf = f.lower()
        base = lf.rstrip("/").rsplit("/", 1)[-1]
        if base.startswith(q):
            s = 0
        elif q in base:
            s = 1
        elif q in lf:
            s = 2
        else:
            continue
        scored.append((s, len(f), f))
        if len(scored) > 4000:
            break
    scored.sort()
    return ok({"files": [x[2] for x in scored[:40]], "total": len(files)})


# --------------------------------------------------------------------------- status / policy / auth
@bp.get("/")
def status():
    u = core.me()
    allowed(u)
    where, args = core.scope()
    runs = query(f"SELECT id, chat_id, project, project_name, prompt, mode, model, session_id, status, cost, turns, created "
                 f"FROM claude_runs WHERE {where} AND status='running' ORDER BY id DESC LIMIT 10", args)
    pol = policy()
    lim = daily_limit(u)
    installed = bool(claude_bin())
    caps = cli_caps() if installed else {}
    return ok({"installed": installed, "auth": auth_status(u), "projects": projects(u), "runs": runs,
               "demo": DEMO, "admin": not is_cust(u), "today": runs_today(u["id"]), "limit": lim,
               "can_edit": not is_cust(u) or pol["customer_edit"], "can_bash": not is_cust(u) or pol["customer_bash"],
               "web_tools": pol["web_tools"], "sandbox": pol["sandbox"] or is_cust(u), "hide_secrets": pol["hide_secrets"],
               "snapshots": pol["snapshots"], "modes": modes_for(u), "models": list(MODELS), "efforts": list(EFFORTS),
               "effort_native": bool(caps.get("effort")), "streaming": bool(caps.get("partial")),
               "cli_version": caps.get("version", ""), "max_images": IMAGES_PER_MSG, "image_max": IMAGE_MAX})


@bp.get("/policy")
def get_policy():
    core.admin_only()
    return ok(policy())


@bp.post("/policy")
def set_policy():
    core.admin_only()
    d = core.json_body(request)
    p = policy()
    for k in ("sandbox", "snapshots", "customer_edit", "customer_bash", "web_tools", "hide_secrets", "allow_bypass"):
        if k in d:
            p[k] = d[k] in (True, 1, "1", "true", "on")
    for k, lo, hi in (("max_turns", 1, 500), ("timeout_min", 1, 240), ("mem_mb", 256, 65536), ("daily_runs", 0, 10000)):
        if k in d:
            try:
                p[k] = max(lo, min(int(d[k]), hi))
            except (TypeError, ValueError):
                raise PanelError(f"{k} must be a number")
    if "cpu" in d:
        try:
            p["cpu"] = max(0.1, min(float(d["cpu"]), 64.0))
        except (TypeError, ValueError):
            raise PanelError("CPU must be a number")
    core.set_setting("claude_policy", json.dumps(p))
    oplog("claude_policy", json.dumps(p))
    return ok(p, "Claude Code policy saved")


@bp.post("/logout")
def logout():
    u = core.me()
    allowed(u)
    if DEMO:
        _rm(demo_login_file(u))
    else:
        subprocess.run(cmd_for(u, ["auth", "logout"]), capture_output=True, timeout=30, env=env_for(u), cwd="/")
    oplog("claude_logout", u["username"])
    return ok(msg="Signed out of Claude")


# --------------------------------------------------------------------------- chats
def _chat_changes(chat_id, cwd):
    """Files changed by the chat's runs that are still in place: rel -> earliest run id holding the original."""
    out = {}
    for r in query("SELECT id, changes, reverted, undone, snapshot FROM claude_runs WHERE chat_id=? AND snapshot=1 "
                   "AND undone=0 ORDER BY id", (chat_id,)):
        ch = _jl(r["changes"], {})
        rev = set(_jl(r["reverted"], []))
        for k in ("added", "changed", "deleted"):
            for rel in ch.get(k, []):
                if rel not in rev and rel not in out:
                    out[rel] = r["id"]
    return out


def _review_prompt(chat, focus):
    files = _chat_changes(chat["id"], chat["cwd"]) if chat else {}
    extra = f"\n\nFocus especially on: {focus}" if focus else ""
    if not files:
        return REVIEW_PROMPT.format(what=" of this whole project (start with the main entry points and the code most "
                                         "exposed to user input)") + extra
    parts, size = [], 0
    for rel, rid in files.items():
        try:
            binary, d = file_diff(rid, chat["cwd"], rel)
        except PanelError:
            continue
        piece = f"(binary file changed: {rel})" if binary else (d or f"(no textual difference: {rel})")
        if size + len(piece) > REVIEW_DIFF_MAX:
            parts.append(f"... diff truncated; also review these files directly: {', '.join(list(files)[len(parts):][:50])}")
            break
        parts.append(piece)
        size += len(piece)
    return (REVIEW_PROMPT.format(what=" of the changes made in this conversation. Read the changed files for context. "
                                      "Here is the diff of the changes") + extra + "\n\n```diff\n" + "\n\n".join(parts) + "\n```")


def start_run(u, d):
    """Validate a chat message and start Claude on it. Returns (run id, chat id)."""
    pol = policy()
    command = str(d.get("command") or "")
    check(command in COMMANDS, "Unknown command")
    prompt = str(d.get("prompt") or "").strip()
    check(prompt or command or d.get("images"), "Type what you want Claude to do")
    check(len(prompt) <= 20000, "Message is too long (20,000 characters max)")
    mode = LEGACY_MODES.get(d.get("mode"), d.get("mode") or "default")
    check(mode in MODES, "Unknown permission mode")
    if command in ("review", "compact"):
        mode = "plan"
    elif command == "init" and not MODES[mode][1]:
        mode = "default"
    check(mode in modes_for(u), "Bypass permissions is not allowed" if mode == "bypass"
          else "Your hosting provider allows Plan mode (read only) only")
    edits = MODES[mode][1]
    allow_bash = bool(d.get("allow_bash")) and edits
    check(not allow_bash or not is_cust(u) or pol["customer_bash"], "Running commands is turned off by your hosting provider")
    model = str(d.get("model") or "")
    check(model in MODELS, "Unknown model")
    effort = str(d.get("effort") or "")
    check(effort in EFFORTS, "Unknown effort level")

    cid = int(d.get("chat_id") or 0)
    chat = get_chat(cid) if cid else None
    proj, cwd = resolve(u, chat["project"] if chat else str(d.get("project") or ""))
    check(command != "compact" or (chat and chat["session_id"]), "There is nothing to compact yet")
    check(auth_status(u)["logged_in"], "Sign in with your Claude account first")
    if chat:
        busy = query("SELECT id FROM claude_runs WHERE chat_id=? AND status='running'", (chat["id"],), one=True)
        check(not busy, "Claude is still working in this chat. Wait for it or press Stop.")
    n_busy = query("SELECT COUNT(*) n FROM claude_runs WHERE owner_id=? AND status='running'", (u["id"],), one=True)["n"]
    check(n_busy < (2 if is_cust(u) else 4), "Too many Claude chats are running at once. Wait for one to finish or stop it.")
    lim = daily_limit(u)
    check(not lim or runs_today(u["id"]) < lim, f"You have used all {lim} Claude requests for today. The limit resets at midnight.")

    # @ files
    files = d.get("files") or []
    check(isinstance(files, list) and len(files) <= 30, "Too many attached files")
    refs = []
    for rel in files:
        rel = str(rel).rstrip("/")
        tgt = safe_target(cwd, rel)
        check(os.path.exists(tgt), f"File not found: {rel}")
        refs.append(rel)
    # images
    ids = d.get("images") or []
    check(isinstance(ids, list) and len(ids) <= IMAGES_PER_MSG, f"Attach at most {IMAGES_PER_MSG} images")
    ups = []
    for i in ids:
        check(isinstance(i, str) and UPLOAD_RE.match(i), "Invalid image")
        up = query("SELECT * FROM claude_uploads WHERE id=? AND owner_id=?", (i, u["id"]), one=True)
        check(up, "An attached image has expired; attach it again")
        ups.append(up)
    images = [{"mime": up["mime"], "data": base64.b64encode(_read_upload(u, up)).decode()} for up in ups]

    # build the prompt
    shown = prompt
    if command == "review":
        full = _review_prompt(chat, prompt)
        shown = "/review" + (f" {prompt}" if prompt else "")
    elif command == "init":
        full = INIT_PROMPT + (f"\n\nAlso: {prompt}" if prompt else "")
        shown = "/init" + (f" {prompt}" if prompt else "")
    elif command == "compact":
        full = COMPACT_PROMPT + (f"\n\nFocus on: {prompt}" if prompt else "")
        shown = "/compact" + (f" {prompt}" if prompt else "")
    else:
        full = prompt or "Look at the attached image(s)."
    if refs:
        full += "\n\nFiles I am referring to: " + " ".join("@" + r for r in refs)
    if d.get("attach_logs"):
        full += _attach_logs(u, proj)

    now = int(time.time())
    if not chat:
        cid = execute("INSERT INTO claude_chats(owner_id,project,project_name,cwd,title,model,effort,mode,created,updated) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?)", (u["id"], proj["key"], proj["name"], cwd, shown[:80], model, effort,
                                                      mode, now, now))
        chat = get_chat(cid)
    else:
        execute("UPDATE claude_chats SET model=?, effort=?, mode=?, updated=?, title=CASE WHEN title='' THEN ? ELSE title END "
                "WHERE id=?", (model, effort, mode if command == "" else chat["mode"], now, shown[:80], cid))
    if not chat["session_id"] and chat["seed"]:
        full = ("Context: this continues an earlier conversation. Summary of it:\n\n" + chat["seed"] + "\n\n---\n\n" + full)

    rid = execute("INSERT INTO claude_runs(owner_id,project,project_name,cwd,prompt,mode,model,effort,kind,chat_id,session_id,"
                  "status,created,unit) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (u["id"], proj["key"], proj["name"], cwd, shown[:2000], mode, model, effort, command or "chat", cid,
                   "", "running", now, ""))
    unit = f"eclat-claude-{rid}"
    execute("UPDATE claude_runs SET unit=? WHERE id=?", (unit, rid))
    _emit(rid, {"type": "panel_user", "text": shown, "files": refs, "images": [up["name"] for up in ups],
                "attached_logs": bool(d.get("attach_logs")), "mode": mode, "model": model, "effort": effort,
                "kind": command or "chat"})
    _run_uploads[rid] = [(u, up) for up in ups]
    oplog("claude_ask", f"{proj['name']} ({mode}{', ' + command if command else ''}{', commands' if allow_bash else ''})")
    timeout = int(pol["timeout_min"]) * 60
    if DEMO:
        threading.Thread(target=_demo_worker, args=(rid, cid, shown, mode, chat["session_id"], cwd, u["id"], command,
                                                    allow_bash, len(ups), effort, model, refs), daemon=True).start()
        return rid, cid

    args = ["-p", "--output-format", "stream-json", "--verbose", "--input-format", "stream-json",
            "--max-turns", str(int(pol["max_turns"])), "--permission-mode", MODES[mode][0]]
    if cli_caps().get("partial"):
        args.append("--include-partial-messages")
    if MODELS[model]:
        args += ["--model", MODELS[model]]
    e_args, e_env = effort_args(effort)
    args += e_args
    if chat["session_id"] and SID_RE.match(chat["session_id"]):
        args += ["--resume", chat["session_id"]]
    deny = list(DENY_BASH)
    if not allow_bash:
        deny.append("Bash")
    if not pol["web_tools"]:
        deny += ["WebFetch", "WebSearch"]
    hide = d.get("hide_secrets", True) if not is_cust(u) else (d.get("hide_secrets", True) or pol["hide_secrets"])
    if hide:
        deny += [f"{t}({g})" for g in SECRET_GLOBS for t in ("Read", "Edit", "Write")]
    if allow_bash:
        args += ["--allowedTools", "Bash"]
    args += ["--disallowedTools", *deny]   # variadic flag last; the prompt goes on stdin
    if mode == "bypass":
        e_env["IS_SANDBOX"] = "1"           # lets bypassPermissions run as root inside the systemd sandbox
    argv = sandbox_argv(u, args, cwd, unit, extra_env=e_env)
    threading.Thread(target=_worker, args=(rid, cid, argv, env_for(u, e_env), cwd, full, images, mode, u["id"],
                                           timeout), daemon=True).start()
    return rid, cid


@bp.post("/send")
def send():
    u = core.me()
    allowed(u)
    rid, cid = start_run(u, core.json_body(request))
    return ok({"id": rid, "chat_id": cid})


@bp.post("/ask")   # older clients
def ask():
    u = core.me()
    allowed(u)
    d = core.json_body(request)
    if d.get("session_id") and not d.get("chat_id"):
        r = query("SELECT chat_id FROM claude_runs WHERE owner_id=? AND session_id=? ORDER BY id DESC LIMIT 1",
                  (u["id"], str(d["session_id"])), one=True)
        d["chat_id"] = r["chat_id"] if r else 0
    rid, cid = start_run(u, d)
    return ok({"id": rid, "chat_id": cid})


def _chat_row(c):
    agg = query("SELECT COUNT(*) n, COALESCE(SUM(cost),0) cost, COALESCE(SUM(turns),0) turns, "
                "SUM(status='running') running, SUM(review='pending') pending FROM claude_runs WHERE chat_id=?",
                (c["id"],), one=True)
    return {"id": c["id"], "title": c["title"] or "New chat", "project": c["project"], "project_name": c["project_name"],
            "updated": c["updated"], "created": c["created"], "model": c["model"], "effort": c["effort"], "mode": c["mode"],
            "messages": agg["n"], "cost": round(agg["cost"] or 0, 4), "turns": agg["turns"] or 0,
            "running": bool(agg["running"]), "pending": int(agg["pending"] or 0), "session": bool(c["session_id"]),
            "seeded": bool(c["seed"])}


@bp.get("/chats")
def list_chats():
    u = core.me()
    allowed(u)
    where, args = core.scope()
    proj = request.args.get("project", "")
    sql = f"SELECT * FROM claude_chats WHERE {where}"
    if proj:
        sql += " AND project=?"
        args = (*args, proj)
    q = (request.args.get("q") or "").strip()
    if q:
        sql += " AND title LIKE ?"
        args = (*args, f"%{q[:80]}%")
    rows = query(sql + " ORDER BY updated DESC LIMIT 200", args)
    return ok([_chat_row(c) for c in rows])


def _run_view(r, deltas=False):
    events = []
    try:
        with open(log_path(r["id"]), encoding="utf-8") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "delta" and not deltas:
                    continue
                events.append(ev)
    except OSError:
        pass
    return {"id": r["id"], "status": r["status"], "mode": LEGACY_MODES.get(r["mode"], r["mode"]), "model": r["model"],
            "effort": r["effort"], "kind": r["kind"] or "chat", "cost": r["cost"], "turns": r["turns"],
            "in_tokens": r["in_tokens"], "out_tokens": r["out_tokens"], "duration_ms": r["duration_ms"],
            "changes": _jl(r["changes"], None), "snapshot": bool(r["snapshot"]), "undone": bool(r["undone"]),
            "review": r["review"] or "", "reverted": _jl(r["reverted"], []), "created": r["created"], "events": events}


@bp.get("/chats/<int:cid>")
def chat_detail(cid):
    c = get_chat(cid)
    runs = query("SELECT * FROM claude_runs WHERE chat_id=? ORDER BY id DESC LIMIT 40", (cid,))[::-1]
    return ok({"chat": _chat_row(c), "runs": [_run_view(r) for r in runs]})


@bp.post("/chats/<int:cid>/rename")
def chat_rename(cid):
    get_chat(cid)
    title = re.sub(r"\s+", " ", str(core.json_body(request).get("title") or "")).strip()[:80]
    check(title, "Enter a name")
    execute("UPDATE claude_chats SET title=? WHERE id=?", (title, cid))
    return ok(msg="Renamed")


def _delete_run_files(rid):
    _rm(log_path(rid), snap_path(rid), snap_path(rid) + ".json")


@bp.post("/chats/<int:cid>/delete")
def chat_delete(cid):
    get_chat(cid)
    for r in query("SELECT * FROM claude_runs WHERE chat_id=?", (cid,)):
        if r["status"] == "running":
            _kill(r)
        _delete_run_files(r["id"])
    execute("DELETE FROM claude_runs WHERE chat_id=?", (cid,))
    execute("DELETE FROM claude_chats WHERE id=?", (cid,))
    return ok(msg="Chat deleted")


def _export_md(title, project_name, runs):
    md = [f"# Claude Code - {title}", f"_Project: {project_name}_", ""]
    for r in runs:
        md.append(f"_{time.strftime('%Y-%m-%d %H:%M', time.localtime(r['created'] or 0))} - {r['mode']}"
                  f"{' - ' + r['model'] if r.get('model') else ''}{' - effort ' + r['effort'] if r.get('effort') else ''}_")
        try:
            with open(log_path(r["id"]), encoding="utf-8") as f:
                for line in f:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    t = ev.get("type")
                    if t == "panel_user":
                        md += ["", "## You", ev.get("text", "")]
                        if ev.get("files"):
                            md.append("Files: " + ", ".join(f"`{x}`" for x in ev["files"]))
                        md.append("")
                    elif t == "assistant":
                        for b in (ev.get("message") or {}).get("content", []):
                            if b.get("type") == "text":
                                md += ["## Claude", b.get("text", ""), ""]
                            elif b.get("type") == "tool_use":
                                i = b.get("input") or {}
                                md.append(f"- `{b.get('name')}` {i.get('file_path') or i.get('pattern') or i.get('command') or i.get('url') or ''}")
                    elif t == "result":
                        md += ["", f"_Done: {ev.get('num_turns', 0)} turns, ${float(ev.get('total_cost_usd') or 0):.4f}, "
                                   f"{round((ev.get('duration_ms') or 0) / 1000)}s_", ""]
                    elif t == "panel_changes":
                        md += ["", "### Files changed"] + [f"- added `{x}`" for x in ev.get("added", [])] + \
                              [f"- changed `{x}`" for x in ev.get("changed", [])] + [f"- deleted `{x}`" for x in ev.get("deleted", [])] + [""]
        except OSError:
            pass
    return "\n".join(md)


def _md_response(text, name, ident):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:40]
    return Response(text, mimetype="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="claude-{name}-{ident}.md"'})


@bp.get("/chats/<int:cid>/export")
def chat_export(cid):
    c = get_chat(cid)
    runs = query("SELECT * FROM claude_runs WHERE chat_id=? ORDER BY id", (cid,))
    return _md_response(_export_md(c["title"] or "Chat", c["project_name"], runs), c["project_name"], f"chat{cid}")


# --------------------------------------------------------------------------- runs
def read_events(rid, off):
    lines = []
    try:
        with open(log_path(rid), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        pass
    events = []
    for line in lines[off:]:
        try:
            events.append(json.loads(line))
        except ValueError:
            events.append({"type": "panel_text", "text": line})
    return events


@bp.get("/runs/<int:rid>")
def run_events(rid):
    get_run(rid)
    off = max(0, int(request.args.get("offset", 0) or 0))
    events = read_events(rid, off)
    r = query("SELECT * FROM claude_runs WHERE id=?", (rid,), one=True)
    v = _run_view(r)
    v.update(events=events, offset=off + len(events), session_id=r["session_id"], project=r["project"], chat_id=r["chat_id"])
    return ok(v)


@bp.get("/runs/<int:rid>/diff")
def run_diff(rid):
    r = get_run(rid)
    check(r["snapshot"], "No restore point for this run")
    binary, diff = file_diff(rid, r["cwd"], request.args.get("path", ""))
    return ok({"binary": binary, "diff": diff})


@bp.post("/runs/<int:rid>/undo")
def run_undo(rid):
    r = get_run(rid)
    check(r["status"] != "running", "Wait until Claude has finished")
    check(r["snapshot"] and not r["undone"], "This run can't be undone")
    ch = _jl(r["changes"], {})
    check(ch, "No changes recorded")
    owner = core.user_by_id(r["owner_id"])
    restored = removed = 0
    for rel in ch.get("changed", []) + ch.get("deleted", []):
        data = old_bytes(rid, rel)
        if data is None:
            continue
        tgt = safe_target(r["cwd"], rel)
        os.makedirs(os.path.dirname(tgt), exist_ok=True)
        if os.path.islink(tgt):
            os.remove(tgt)
        with open(tgt, "wb") as f:
            f.write(data)
        core.chown_owner(tgt, owner)
        restored += 1
    for rel in ch.get("added", []):
        tgt = safe_target(r["cwd"], rel)
        if os.path.isfile(tgt) or os.path.islink(tgt):
            os.remove(tgt)
            removed += 1
    execute("UPDATE claude_runs SET undone=1, review='reverted' WHERE id=?", (rid,))
    oplog("claude_undo", f"{r['project_name']} run {rid}")
    return ok({"restored": restored, "removed": removed}, f"Reverted: {restored} file(s) restored, {removed} new file(s) removed")


@bp.post("/runs/<int:rid>/revert")
def run_revert_file(rid):
    r = get_run(rid)
    check(r["status"] != "running", "Wait until Claude has finished")
    check(r["snapshot"] and not r["undone"], "This run can't be reverted")
    rel = str(core.json_body(request).get("path") or "")
    ch = _jl(r["changes"], {})
    check(rel in ch.get("added", []) + ch.get("changed", []) + ch.get("deleted", []), "That file was not changed by this run")
    rev = _jl(r["reverted"], [])
    check(rel not in rev, "Already reverted")
    what = restore_file(r, rel, core.user_by_id(r["owner_id"]))
    rev.append(rel)
    review = "reverted" if len(rev) >= ch.get("total", 0) else r["review"]
    execute("UPDATE claude_runs SET reverted=?, review=?, undone=? WHERE id=?",
            (json.dumps(rev), review, 1 if review == "reverted" else 0, rid))
    oplog("claude_revert", f"{r['project_name']} run {rid}: {rel}")
    return ok({"reverted": rev, "review": review}, f"{rel} {'removed' if what == 'removed' else 'restored'}")


@bp.post("/runs/<int:rid>/accept")
def run_accept(rid):
    r = get_run(rid)
    check(r["status"] != "running", "Wait until Claude has finished")
    if r["review"] == "pending":
        execute("UPDATE claude_runs SET review='accepted' WHERE id=?", (rid,))
    return ok(msg="Changes accepted")


def _kill_pid(pid):
    if pid and not DEMO:
        try:
            os.killpg(pid, signal.SIGTERM)
        except (OSError, AttributeError):
            pass


def _kill(r):
    p = _procs.get(r["id"])
    stop_unit(r.get("unit"))
    _kill_pid(p.pid if p else r["pid"])
    _finish(r["id"], "stopped")


@bp.post("/runs/<int:rid>/stop")
def stop_run(rid):
    r = get_run(rid)
    if r["status"] == "running":
        _kill(r)
    return ok(msg="Stopped")


@bp.post("/runs/<int:rid>/delete")
def delete_run(rid):
    r = get_run(rid)
    if r["status"] == "running":
        _kill(r)
    execute("DELETE FROM claude_runs WHERE id=?", (rid,))
    _delete_run_files(rid)
    return ok(msg="Message deleted")


@bp.get("/runs/<int:rid>/export")
def export_run(rid):
    r = get_run(rid)
    return _md_response(_export_md(r["prompt"][:60] or "Chat", r["project_name"], [r]), r["project_name"], rid)


# --------------------------------------------------------------------------- project notes (CLAUDE.md)
@bp.get("/notes")
def get_notes():
    u = core.me()
    allowed(u)
    _, cwd = resolve(u, request.args.get("project", ""))
    p = os.path.join(cwd, "CLAUDE.md")
    return ok({"text": core.read_file(p) if os.path.isfile(p) and not os.path.islink(p) else "", "exists": os.path.isfile(p)})


@bp.post("/notes")
def save_notes():
    u = core.me()
    allowed(u)
    d = core.json_body(request)
    _, cwd = resolve(u, str(d.get("project") or ""))
    text = str(d.get("text") or "")
    check(len(text) <= 64000, "Project notes are too long (64 KB max)")
    p = os.path.join(cwd, "CLAUDE.md")
    check(not os.path.islink(p), "CLAUDE.md is a link; refusing to write")
    core.write_file(p, text, 0o644)
    _own(p, u)
    oplog("claude_notes", cwd)
    return ok(msg="Project notes saved")


# --------------------------------------------------------------------------- demo mode
DEMO_INDEX = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>My site</title>
  <link rel="stylesheet" href="assets/style.css">
</head>
<body>
  <h1>Welcome</h1>
  <p>Hello world</p>
</body>
</html>
"""


def _demo_seed(cwd):
    p = os.path.join(cwd, "index.html")
    if not os.path.exists(p):
        core.write_file(p, DEMO_INDEX)


def _demo_worker(rid, cid, prompt, mode, sid, cwd, uid, command, allow_bash, n_images, effort, model, refs):
    try:
        _demo_run(rid, cid, prompt, mode, sid, cwd, uid, command, allow_bash, n_images, effort, model, refs)
    except Exception as e:  # noqa: BLE001
        _emit(rid, {"type": "panel_error", "text": f"Demo error: {e}"})
        _finish(rid, "failed")
    finally:
        _delete_uploads(rid)


def _demo_run(rid, cid, prompt, mode, sid, cwd, uid, command, allow_bash, n_images, effort, model, refs):
    _prepare(rid, mode, cwd, uid)
    sid = sid or f"demo-{uuid.uuid4().hex[:12]}"
    edits = MODES[mode][1]
    idx = os.path.join(cwd, "index.html")
    css = os.path.join(cwd, "assets", "eclat-demo.css")
    t0 = time.time()
    seq = [("ev", {"type": "system", "subtype": "init", "session_id": sid, "cwd": cwd,
                   "model": {"opus": "claude-opus-4", "haiku": "claude-haiku-4"}.get(model, "claude-sonnet-4"),
                   "permissionMode": MODES[mode][0], "claude_code_version": "demo"})]

    def text(t):
        out = []
        words = re.findall(r"\S+\s*|\s+", t)
        for i in range(0, len(words), 4):
            out.append(("delta", {"type": "delta", "k": "text", "t": "".join(words[i:i + 4])}))
        out.append(("ev", {"type": "assistant", "message": {"content": [{"type": "text", "text": t}]}}))
        return out

    def tool(tid, name, inp, result, err=False):
        return [("ev", {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}),
                ("wait", 0.5),
                ("ev", {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": err,
                                                                 "content": result}]}})]

    think = ("The user wants: " + prompt[:160] + ". I should look at the project structure first, read the main page, "
             "then decide what to change." + (f" They attached {n_images} image(s); I'll use them as a reference." if n_images else ""))
    if effort:
        think += f" Effort is set to {effort}, so I'll be {'brief' if effort == 'low' else 'thorough'}."
    seq += [("delta", {"type": "delta", "k": "thinking", "t": think[:80]}), ("delta", {"type": "delta", "k": "thinking", "t": think[80:]}),
            ("ev", {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": think}]}})]
    if command == "review":
        seq += tool("t1", "Grep", {"pattern": "\\$_(GET|POST)", "path": cwd}, "index.html: no matches")
        seq += tool("t2", "Read", {"file_path": idx}, DEMO_INDEX)
        seq += text("## Code review\n\n**Warnings**\n\n- `index.html:4` - the `<title>` is generic; search engines show it in results. "
                    "Use the site name.\n- `index.html` - there is no `<meta name=\"viewport\">`, so phones render the desktop layout.\n\n"
                    "**Suggestions**\n\n- Add a `description` meta tag.\n\n| Severity | Count |\n|---|---|\n| Critical | 0 |\n| Warnings | 2 |\n"
                    "| Suggestions | 1 |\n\n> Verdict: safe to ship after adding the viewport tag. *(demo mode)*")
    elif command == "compact":
        seq += text("**Summary of the conversation so far** (demo)\n\n- Goal: improve the home page of this site.\n"
                    "- Changed: `index.html` (title), added `assets/eclat-demo.css`.\n- Next: review the changes on a phone.")
    else:
        seq += [("ev", {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "todo1", "name": "TodoWrite", "input": {"todos": [
            {"content": "Explore the project", "status": "in_progress", "activeForm": "Exploring the project"},
            {"content": "Make the change", "status": "pending", "activeForm": "Making the change"},
            {"content": "Summarize", "status": "pending", "activeForm": "Summarizing"}]}}]}}), ("wait", 0.4)]
        seq += tool("t1", "Glob", {"pattern": "**/*.{html,php,css,js}"}, "index.html\nassets/style.css")
        seq += tool("t2", "Read", {"file_path": idx}, "\n".join(f"{i + 1:>5}\t{x}" for i, x in enumerate(DEMO_INDEX.splitlines())))
        for r in refs[:2]:
            seq += tool(f"tr{r}", "Read", {"file_path": os.path.join(cwd, r)}, "(file contents)")
        if edits:
            seq += [("ev", {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "todo2", "name": "TodoWrite", "input": {"todos": [
                {"content": "Explore the project", "status": "completed", "activeForm": "Exploring the project"},
                {"content": "Make the change", "status": "in_progress", "activeForm": "Making the change"},
                {"content": "Summarize", "status": "pending", "activeForm": "Summarizing"}]}}]}})]
            seq += [("ev", {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t3", "name": "Edit", "input": {
                "file_path": idx, "old_string": "  <title>My site</title>\n  <link rel=\"stylesheet\" href=\"assets/style.css\">",
                "new_string": "  <title>My site - Home</title>\n  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
                              "  <link rel=\"stylesheet\" href=\"assets/style.css\">\n  <link rel=\"stylesheet\" href=\"assets/eclat-demo.css\">"}}]}}),
                    ("do", "edit"), ("ev", {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t3", "content": "The file has been updated."}]}})]
            seq += [("ev", {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t4", "name": "Write", "input": {
                "file_path": css, "content": "/* Added by Claude (demo) */\nbody { font-family: system-ui, sans-serif; }\nh1 { color: #c20000; }\n"}}]}}),
                    ("do", "write"), ("ev", {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t4", "content": f"File created successfully at: {css}"}]}})]
            if allow_bash:
                seq += tool("t5", "Bash", {"command": "ls -la assets", "description": "List the assets folder"},
                            "total 8\n-rw-r--r-- 1 web web 120 eclat-demo.css\n-rw-r--r-- 1 web web 512 style.css")
            seq += [("ev", {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "todo3", "name": "TodoWrite", "input": {"todos": [
                {"content": "Explore the project", "status": "completed", "activeForm": "Exploring the project"},
                {"content": "Make the change", "status": "completed", "activeForm": "Making the change"},
                {"content": "Summarize", "status": "completed", "activeForm": "Summarizing"}]}}]}})]
            seq += text("This is **demo mode**, so Claude isn't really connected - but the edits below are real files in the project, "
                        "so you can try the **Changes** review.\n\nI made two changes:\n\n1. `index.html` - better `<title>` and a "
                        "viewport tag so the page scales on phones.\n2. `assets/eclat-demo.css` - a new stylesheet:\n\n```css\n"
                        "h1 { color: #c20000; }\n```\n\nOpen **Changes** to see the diff, then *Accept* or *Revert*.")
        else:
            seq += text("This is **demo mode** (plan mode: nothing is changed).\n\n### Plan\n\n1. Add a viewport `<meta>` tag to `index.html`.\n"
                        "2. Give the page a descriptive `<title>`.\n3. Move inline styles into `assets/style.css`.\n\n"
                        "Switch to *Ask before edits* or *Auto-accept edits* and say **do it** to apply the plan.")
    seq.append(("ev", {"type": "result", "subtype": "success", "is_error": False, "session_id": sid, "num_turns": 6 if edits else 3,
                       "total_cost_usd": 0.0412 if edits else 0.0187, "result": "", "usage": {"input_tokens": 18240, "output_tokens": 912}}))
    summary_text = ""
    for kind, ev in seq:
        row = query("SELECT status FROM claude_runs WHERE id=?", (rid,), one=True)
        if not row or row["status"] != "running":
            return
        if kind == "wait":
            time.sleep(ev)
            continue
        if kind == "do":
            if ev == "edit":
                s = core.read_file(idx)
                if "<title>My site</title>" in s:
                    s = s.replace("  <title>My site</title>\n  <link rel=\"stylesheet\" href=\"assets/style.css\">",
                                  "  <title>My site - Home</title>\n  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
                                  "  <link rel=\"stylesheet\" href=\"assets/style.css\">\n  <link rel=\"stylesheet\" href=\"assets/eclat-demo.css\">")
                else:
                    s += f"<!-- edited by Claude (demo) {time.strftime('%H:%M:%S')} -->\n"
                core.write_file(idx, s)
            else:
                core.write_file(css, "/* Added by Claude (demo) */\nbody { font-family: system-ui, sans-serif; }\nh1 { color: #c20000; }\n")
            continue
        time.sleep(0.07 if kind == "delta" else 0.55)
        if ev.get("type") == "assistant":
            for b in ev["message"]["content"]:
                if b.get("type") == "text":
                    summary_text = b["text"]
        if ev.get("type") == "result":
            ev["duration_ms"] = int((time.time() - t0) * 1000)
            ev["result"] = summary_text
        _emit(rid, ev)
        _track(rid, ev, cid)
    _after(rid, cwd)
    _finish(rid, "done")


# --------------------------------------------------------------------------- WebSockets
def _ws_stream(ws, u, rid, off):
    """Push a run's events to the browser as they are written; ends when the run is finished."""
    r = get_run(rid)
    pos, line_no = 0, 0
    path = log_path(rid)
    idle_after_done = 0
    while True:
        batch = []
        try:
            with open(path, encoding="utf-8") as f:
                f.seek(pos)
                while True:
                    line = f.readline()
                    if not line or not line.endswith("\n"):
                        break
                    pos = f.tell()
                    line_no += 1
                    if line_no <= off:
                        continue
                    try:
                        batch.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        st = query("SELECT status FROM claude_runs WHERE id=?", (rid,), one=True)
        status = st["status"] if st else "deleted"
        if batch or status != "running":
            ws.send(json.dumps({"events": batch, "offset": max(off, line_no), "status": status}))
        if status != "running" and not batch:
            idle_after_done += 1
            if idle_after_done > 1:
                return
        msg = ws.receive(timeout=0.25)
        if msg:
            try:
                m = json.loads(msg)
            except ValueError:
                m = {}
            if m.get("t") == "stop":
                r = query("SELECT * FROM claude_runs WHERE id=?", (rid,), one=True)
                if r and r["status"] == "running":
                    _kill(r)


def init_ws(app):
    from flask_sock import Sock
    from urllib.parse import urlparse
    sock = Sock(app)

    def _ok(ws):
        from flask import g
        origin = request.headers.get("Origin", "")
        u = getattr(g, "user", None)
        if not session.get("uid") or not u or (origin and urlparse(origin).netloc != request.host):
            return None
        return u

    @sock.route("/ws/claude-chat")
    def claude_chat_ws(ws):
        u = _ok(ws)
        if not u:
            return
        try:
            allowed(u)
            _ws_stream(ws, u, int(request.args.get("run", 0) or 0), max(0, int(request.args.get("offset", 0) or 0)))
        except PanelError as e:
            try:
                ws.send(json.dumps({"error": str(e)}))
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001 - socket closed by the browser
            pass

    @sock.route("/ws/claude")
    def claude_ws(ws):
        u = _ok(ws)
        if not u:
            return
        try:
            allowed(u)
            action = request.args.get("action", "code")
            if action == "login":
                oplog("claude_login", u["username"])
                if DEMO:
                    return _demo_term(ws, u, "login", "")
                from modules.terminal import pty_run
                return pty_run(ws, cmd_for(u, ["auth", "login"]), env_for(u)["HOME"], env_for(u))
            proj, cwd = resolve(u, request.args.get("project", ""))
            lim = daily_limit(u)
            check(not lim or runs_today(u["id"]) < lim, f"You have used all {lim} Claude requests for today.")
            args = []
            if request.args.get("resume") and SID_RE.match(request.args["resume"]):
                args = ["--resume", request.args["resume"]]
            elif request.args.get("continue") == "1":
                args = ["--continue"]
            if request.args.get("model") in MODELS and MODELS[request.args.get("model")]:
                args += ["--model", MODELS[request.args["model"]]]
            pol = policy()
            deny = list(DENY_BASH)
            if is_cust(u) and not pol["customer_bash"]:
                deny.append("Bash")
            if not pol["web_tools"]:
                deny += ["WebFetch", "WebSearch"]
            if is_cust(u) and pol["hide_secrets"]:
                deny += [f"{t}({g})" for g in SECRET_GLOBS for t in ("Read", "Edit", "Write")]
            args += ["--disallowedTools", *deny]
            full = request.args.get("full") == "1" and not is_cust(u)
            oplog("claude_terminal", f"{u['username']}: {proj['name']}{' (full server access)' if full else ''}")
            if DEMO:
                return _demo_term(ws, u, "code", proj["name"])
            from modules.terminal import pty_run
            unit = f"eclat-claude-t{u['id']}-{int(time.time())}"
            try:
                pty_run(ws, sandbox_argv(u, args, cwd, unit, pty=True, full=full), cwd, env_for(u))
            finally:
                stop_unit(unit)
        except PanelError as e:
            try:
                ws.send(f"\r\n\x1b[31m{e}\x1b[0m\r\n")
            except Exception:  # noqa: BLE001
                pass


def _demo_term(ws, u, action, label):
    out = ws.send
    if action == "login":
        out("\x1b[1mClaude Code\x1b[0m sign in (demo mode)\r\n\r\n"
            "Open this link in your browser and approve access with your Claude account:\r\n\r\n"
            "\x1b[36mhttps://claude.ai/oauth/authorize?code=true&client_id=demo&state=demo\x1b[0m\r\n\r\n"
            "Paste code here if prompted > ")
        code = ""
        while True:
            raw = ws.receive()
            if raw is None:
                return
            msg = json.loads(raw)
            if msg.get("t") != "i":
                continue
            for ch in msg.get("d", ""):
                if ch in "\r\n":
                    if code.strip():
                        core.write_file(demo_login_file(u), json.dumps({"method": "claude.ai", "email": "you@example.com",
                                                                        "plan": "Claude Max (demo)"}), 0o600)
                        out("\r\n\r\n\x1b[32mLogin successful.\x1b[0m You can close this window.\r\n")
                        time.sleep(1)
                        return   # flask-sock closes the socket when the handler returns
                elif ch == "\x7f":
                    if code:
                        code = code[:-1]
                        out("\b \b")
                else:
                    code += ch
                    out("*")
    out(f"\x1b[38;5;209m* Claude Code\x1b[0m  (demo mode - not connected to Claude)\r\n"
        f"\x1b[2m  cwd: {label}  - sandboxed: only this folder is writable\x1b[0m\r\n\r\n> ")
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
                if line.strip():
                    out(f"\r\n\r\n\x1b[38;5;209m*\x1b[0m On your server Claude Code would now work on: {line}\r\n\r\n> ")
                else:
                    out("\r\n> ")
                line = ""
            elif ch == "\x7f":
                if line:
                    line = line[:-1]
                    out("\b \b")
            else:
                line += ch
                out(ch)


# --------------------------------------------------------------------------- account hooks
def on_customer_suspend(uid, on):
    if on:
        for r in query("SELECT * FROM claude_runs WHERE owner_id=? AND status='running'", (uid,)):
            _kill(r)


def on_customer_delete(uid):
    u = core.user_by_id(uid)
    for r in query("SELECT * FROM claude_runs WHERE owner_id=?", (uid,)):
        if r["status"] == "running":
            _kill(r)
        _delete_run_files(r["id"])
    execute("DELETE FROM claude_runs WHERE owner_id=?", (uid,))
    execute("DELETE FROM claude_chats WHERE owner_id=?", (uid,))
    execute("DELETE FROM claude_uploads WHERE owner_id=?", (uid,))
    if u:
        shutil.rmtree(os.path.join(CFG_ROOT, u["username"]), ignore_errors=True)
        shutil.rmtree(os.path.join(UPLOAD_ROOT, u["username"]), ignore_errors=True)
