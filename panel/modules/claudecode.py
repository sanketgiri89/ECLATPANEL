"""Claude Code: Anthropic's coding agent, working on a website's or app's source code.

Every panel user signs in with their OWN Claude account (claude auth login - a Claude Pro/Max/Team
subscription, no API key). Credentials live in /www/server/claude/<user> (CLAUDE_CONFIG_DIR), outside the
customer's home, so PHP code on their sites can't read the login token.

Two ways to use it:
  * Chat     - `claude -p --output-format stream-json` in the project folder, streamed into the panel
               (works well on a phone). Follow-up messages resume the same Claude session.
  * Terminal - the full interactive Claude Code in a browser terminal (WebSocket + PTY).

Security model
  * Runs as the customer's own Linux user (root for the admin), inside the customer's resource slice.
  * Sandbox (systemd-run): the whole filesystem is read-only except the chosen project folder and the user's
    Claude config folder; private /tmp; no privilege escalation; kernel/cgroup settings protected; RAM, CPU,
    process and time limits per run. The admin may open an unsandboxed "full server" terminal for themselves.
  * Admin policy: which modes customers get, whether Claude may run commands or use the web, secret-file
    protection (.env, wp-config.php, keys), daily run limit, turn limit, timeouts.
  * Restore points: before an "Edit files" run the project is snapshotted; afterwards the panel lists every
    added/changed/deleted file with a diff, and one click undoes the whole run.
  * The prompt is passed on stdin (never on the command line, so other users can't see it in `ps`).
"""
import os
import re
import json
import time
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
RUN_DIR = os.path.join(core.DATA_DIR, "claude_runs")
os.makedirs(CFG_ROOT, exist_ok=True)
os.makedirs(RUN_DIR, exist_ok=True)

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS claude_runs (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, project TEXT, project_name TEXT, cwd TEXT,
    prompt TEXT, mode TEXT, session_id TEXT DEFAULT '', status TEXT DEFAULT 'running', cost REAL DEFAULT 0,
    turns INTEGER DEFAULT 0, pid INTEGER DEFAULT 0, created INTEGER, finished INTEGER DEFAULT 0);
""")
for _c, _d in (("model", "TEXT DEFAULT ''"), ("changes", "TEXT DEFAULT ''"), ("snapshot", "INTEGER DEFAULT 0"),
               ("undone", "INTEGER DEFAULT 0"), ("unit", "TEXT DEFAULT ''")):
    core.add_column("claude_runs", _c, _d)
core.add_column("plans", "allow_ai", "INTEGER DEFAULT 1")
core.add_column("plans", "ai_daily_runs", "INTEGER DEFAULT 0")   # 0 = use the server-wide policy

MODES = {"ask": ["--permission-mode", "plan"],          # read-only: explain, review, plan
         "edit": ["--permission-mode", "acceptEdits"]}  # may create and edit files in the project
MODELS = {"": None, "sonnet": "sonnet", "opus": "opus", "haiku": "haiku"}
BIN_PATHS = ("/usr/bin/claude", "/usr/local/bin/claude", "/root/.local/bin/claude")
SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
POLICY_DEFAULT = {"sandbox": True, "snapshots": True, "customer_edit": True, "customer_bash": False,
                  "web_tools": True, "hide_secrets": True, "max_turns": 60, "timeout_min": 30,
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
_procs = {}   # run id -> Popen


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


def env_for(user):
    cfg = cfg_dir(user)
    return {"HOME": os.path.join(cfg, "home"), "CLAUDE_CONFIG_DIR": cfg, "TERM": "xterm-256color", "LANG": "C.UTF-8",
            "PATH": "/usr/local/bin:/usr/bin:/bin", "DISABLE_AUTOUPDATER": "1",
            "USER": user["username"] if is_cust(user) else "root"}


def cmd_for(user, args):
    """argv that runs claude as the right Linux user (no sandbox) - used for sign in/out and status."""
    b = need_bin()
    if is_cust(user) and not DEMO:
        env = [f"{k}={v}" for k, v in env_for(user).items()]
        return ["runuser", "-u", user["username"], "--", "env", "-i", *env, b, *args]
    return [b, *args]


def sandbox_argv(user, args, cwd, unit, pty=False, full=False):
    """argv that runs claude in a locked-down transient systemd unit (falls back to cmd_for without systemd)."""
    b = need_bin()
    pol = policy()
    sr = shutil.which("systemd-run") if not DEMO else None
    if DEMO or not sr or not (pol["sandbox"] or is_cust(user)):
        return cmd_for(user, args)
    env = env_for(user)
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
        hide += [os.path.join(CFG_ROOT, d) for d in os.listdir(CFG_ROOT) if d != acct_name(user)]
        for h in hide:
            a += ["-p", f"InaccessiblePaths=-{h}"]
    for k, v in env.items():
        a += ["-E", f"{k}={v}"]
    return a + [b, *args]


def stop_unit(unit):
    if unit and not DEMO and shutil.which("systemctl"):
        core.run(["systemctl", "stop", unit], timeout=30)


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


def prune_snapshots(uid, keep=20):
    rows = query("SELECT id FROM claude_runs WHERE owner_id=? AND snapshot=1 ORDER BY id DESC", (uid,))
    for r in rows[keep:]:
        for p in (snap_path(r["id"]), snap_path(r["id"]) + ".json"):
            try:
                os.remove(p)
            except OSError:
                pass
        execute("UPDATE claude_runs SET snapshot=0 WHERE id=?", (r["id"],))


# --------------------------------------------------------------------------- chat runs (headless)
def _finish(rid, status):
    execute("UPDATE claude_runs SET status=?, finished=?, pid=0 WHERE id=? AND status='running'",
            (status, int(time.time()), rid))
    _procs.pop(rid, None)


def _after(rid, cwd):
    r = query("SELECT snapshot FROM claude_runs WHERE id=?", (rid,), one=True)
    if r and r["snapshot"]:
        ch = diff_changes(rid, cwd)
        if ch is not None:
            execute("UPDATE claude_runs SET changes=? WHERE id=?", (json.dumps(ch), rid))
            _emit(rid, {"type": "panel_changes", **ch})


def _track(rid, line):
    try:
        ev = json.loads(line)
    except ValueError:
        return
    if ev.get("session_id"):
        execute("UPDATE claude_runs SET session_id=? WHERE id=? AND session_id=''", (ev["session_id"], rid))
    if ev.get("type") == "result":
        execute("UPDATE claude_runs SET cost=?, turns=? WHERE id=?",
                (float(ev.get("total_cost_usd") or 0), int(ev.get("num_turns") or 0), rid))


def _prepare(rid, mode, cwd, uid):
    if mode == "edit" and policy()["snapshots"]:
        _emit(rid, {"type": "panel_info", "text": "Saving a restore point of the project..."})
        m = make_snapshot(rid, cwd)
        if m is None:
            _emit(rid, {"type": "panel_info", "text": "Project is too large for a restore point (over 20,000 files or 300 MB), so Undo won't be available for this run."})
        else:
            execute("UPDATE claude_runs SET snapshot=1 WHERE id=?", (rid,))
            prune_snapshots(uid)


def _worker(rid, argv, env, cwd, prompt, mode, uid, timeout):
    _prepare(rid, mode, cwd, uid)
    if query("SELECT status FROM claude_runs WHERE id=?", (rid,), one=True)["status"] != "running":
        return
    lp = log_path(rid)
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
        p.stdin.write(prompt)
        p.stdin.close()
    except OSError:
        pass
    timer = threading.Timer(timeout + 60, lambda: _kill_pid(p.pid))
    timer.daemon = True
    timer.start()
    with open(lp, "a", encoding="utf-8") as f:
        for line in p.stdout:
            line = line.rstrip("\n")
            if not line:
                continue
            if not line.startswith("{"):
                line = json.dumps({"type": "panel_text", "text": line})
            f.write(line + "\n")
            f.flush()
            _track(rid, line)
    code = p.wait()
    timer.cancel()
    _after(rid, cwd)
    _finish(rid, "done" if code == 0 else ("stopped" if code < 0 else "failed"))


def _demo_worker(rid, prompt, mode, sid, project_name, cwd, uid):
    _prepare(rid, mode, cwd, uid)
    sid = sid or f"demo-{rid}-{int(time.time())}"
    edit = mode == "edit"
    events = [
        {"type": "system", "subtype": "init", "session_id": sid, "model": "claude", "cwd": project_name},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": f"I'll look at the project first to answer: “{prompt.splitlines()[0][:120]}”"}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Glob", "input": {"pattern": "**/*.{php,html,css,js}"}}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "index.php"}}]}},
    ]
    if edit:
        events += [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Write", "input": {"file_path": "assets/eclat-demo.css"}}]}},
                   {"type": "demo_write"}]
    events += [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": (
            "This is **demo mode**: Claude isn't really connected. On your server, Claude Code reads and edits the "
            "real files in this project.\n\n" + ("I added `assets/eclat-demo.css` so you can try **Changes** and **Undo**:\n\n```css\nbody { color: #111; }\n```" if edit else
                                                  "Here is what the project contains:\n\n- `index.php` - the home page\n- `assets/style.css` - styles\n- `assets/app.js` - scripts"))}]}},
        {"type": "result", "subtype": "success", "session_id": sid, "num_turns": 4 if edit else 3,
         "total_cost_usd": 0.0412 if edit else 0.0187, "duration_ms": 9200, "result": "ok"},
    ]
    for ev in events:
        time.sleep(0.6)
        row = query("SELECT status FROM claude_runs WHERE id=?", (rid,), one=True)
        if not row or row["status"] != "running":
            return
        if ev["type"] == "demo_write":
            os.makedirs(os.path.join(cwd, "assets"), exist_ok=True)
            with open(os.path.join(cwd, "assets", "eclat-demo.css"), "a", encoding="utf-8") as f:
                f.write(f"/* added by Claude (demo) {time.strftime('%H:%M:%S')} */\nbody {{ color: #111; }}\n")
            continue
        line = json.dumps(ev)
        _emit(rid, ev)
        _track(rid, line)
    _after(rid, cwd)
    _finish(rid, "done")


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


@bp.get("/")
def status():
    u = core.me()
    allowed(u)
    where, args = core.scope()
    runs = query(f"SELECT id, project, project_name, prompt, mode, model, session_id, status, cost, turns, created, "
                 f"snapshot, undone, changes FROM claude_runs WHERE {where} ORDER BY id DESC LIMIT 40", args)
    for r in runs:
        try:
            r["changed"] = json.loads(r.pop("changes") or "{}").get("total", 0)
        except ValueError:
            r["changed"] = 0
    pol = policy()
    lim = daily_limit(u)
    return ok({"installed": bool(claude_bin()), "auth": auth_status(u), "projects": projects(u), "runs": runs,
               "demo": DEMO, "admin": not is_cust(u), "today": runs_today(u["id"]), "limit": lim,
               "can_edit": not is_cust(u) or pol["customer_edit"], "can_bash": not is_cust(u) or pol["customer_bash"],
               "web_tools": pol["web_tools"], "sandbox": pol["sandbox"] or is_cust(u), "hide_secrets": pol["hide_secrets"],
               "snapshots": pol["snapshots"]})


@bp.get("/policy")
def get_policy():
    core.admin_only()
    return ok(policy())


@bp.post("/policy")
def set_policy():
    core.admin_only()
    d = core.json_body(request)
    p = policy()
    for k in ("sandbox", "snapshots", "customer_edit", "customer_bash", "web_tools", "hide_secrets"):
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
        try:
            os.remove(demo_login_file(u))
        except OSError:
            pass
    else:
        subprocess.run(cmd_for(u, ["auth", "logout"]), capture_output=True, timeout=30, env=env_for(u), cwd="/")
    oplog("claude_logout", u["username"])
    return ok(msg="Signed out of Claude")


@bp.post("/ask")
def ask():
    u = core.me()
    allowed(u)
    pol = policy()
    d = core.json_body(request)
    prompt = str(d.get("prompt") or "").strip()
    check(prompt, "Type what you want Claude to do")
    check(len(prompt) <= 20000, "Message is too long (20,000 characters max)")
    mode = d.get("mode") if d.get("mode") in MODES else "ask"
    check(mode == "ask" or not is_cust(u) or pol["customer_edit"], "Your hosting provider allows Ask mode only")
    allow_bash = bool(d.get("allow_bash")) and mode == "edit"
    check(not allow_bash or not is_cust(u) or pol["customer_bash"], "Running commands is turned off by your hosting provider")
    model = str(d.get("model") or "")
    check(model in MODELS, "Unknown model")
    proj, cwd = resolve(u, str(d.get("project") or ""))
    check(auth_status(u)["logged_in"], "Sign in with your Claude account first")
    busy = query("SELECT id FROM claude_runs WHERE owner_id=? AND status='running'", (u["id"],), one=True)
    check(not busy, "Claude is still working on your last message. Wait for it or press Stop.")
    lim = daily_limit(u)
    check(not lim or runs_today(u["id"]) < lim, f"You have used all {lim} Claude requests for today. The limit resets at midnight.")
    sid = str(d.get("session_id") or "")
    check(not sid or SID_RE.match(sid), "Invalid session")
    full_prompt = prompt + (_attach_logs(u, proj) if d.get("attach_logs") else "")
    rid = execute("INSERT INTO claude_runs(owner_id,project,project_name,cwd,prompt,mode,model,session_id,status,created,unit) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (u["id"], proj["key"], proj["name"], cwd, prompt[:2000], mode, model,
                                                    "", "running", int(time.time()), ""))
    unit = f"eclat-claude-{rid}"
    execute("UPDATE claude_runs SET unit=? WHERE id=?", (unit, rid))
    _emit(rid, {"type": "panel_user", "text": prompt, "attached_logs": bool(d.get("attach_logs"))})
    oplog("claude_ask", f"{proj['name']} ({mode}{', commands' if allow_bash else ''})")
    if DEMO:
        threading.Thread(target=_demo_worker, args=(rid, full_prompt, mode, sid, proj["name"], cwd, u["id"]), daemon=True).start()
        return ok({"id": rid})
    args = ["-p", "--output-format", "stream-json", "--verbose", "--max-turns", str(int(pol["max_turns"])), *MODES[mode]]
    if MODELS[model]:
        args += ["--model", MODELS[model]]
    if sid:
        args += ["--resume", sid]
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
    argv = sandbox_argv(u, args, cwd, unit)
    threading.Thread(target=_worker, args=(rid, argv, env_for(u), cwd, full_prompt, mode, u["id"],
                                           int(pol["timeout_min"]) * 60), daemon=True).start()
    return ok({"id": rid})


@bp.get("/runs/<int:rid>")
def run_events(rid):
    get_run(rid)
    off = max(0, int(request.args.get("offset", 0) or 0))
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
    r = query("SELECT * FROM claude_runs WHERE id=?", (rid,), one=True)
    try:
        ch = json.loads(r["changes"] or "null")
    except ValueError:
        ch = None
    return ok({"status": r["status"], "session_id": r["session_id"], "cost": r["cost"], "turns": r["turns"],
               "project": r["project"], "mode": r["mode"], "model": r["model"], "events": events, "offset": off + len(events),
               "changes": ch, "snapshot": bool(r["snapshot"]), "undone": bool(r["undone"])})


@bp.get("/runs/<int:rid>/diff")
def run_diff(rid):
    r = get_run(rid)
    check(r["snapshot"], "No restore point for this run")
    rel = request.args.get("path", "")
    tgt = safe_target(r["cwd"], rel)
    old = old_bytes(rid, rel) or b""
    new = b""
    if os.path.isfile(tgt) and not os.path.islink(tgt):
        with open(tgt, "rb") as f:
            new = f.read(DIFF_MAX + 1)
    if len(old) > DIFF_MAX or len(new) > DIFF_MAX or b"\0" in old[:8000] or b"\0" in new[:8000]:
        return ok({"binary": True, "diff": ""})
    a = old.decode("utf-8", "replace").splitlines()
    b = new.decode("utf-8", "replace").splitlines()
    diff = list(difflib.unified_diff(a, b, f"before/{rel}", f"after/{rel}", lineterm="", n=3))
    return ok({"binary": False, "diff": "\n".join(diff[:3000])})


@bp.post("/runs/<int:rid>/undo")
def run_undo(rid):
    r = get_run(rid)
    check(r["status"] != "running", "Wait until Claude has finished")
    check(r["snapshot"] and not r["undone"], "This run can't be undone")
    try:
        ch = json.loads(r["changes"] or "{}")
    except ValueError:
        ch = {}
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
    execute("UPDATE claude_runs SET undone=1 WHERE id=?", (rid,))
    oplog("claude_undo", f"{r['project_name']} run {rid}")
    return ok({"restored": restored, "removed": removed}, f"Undone: {restored} file(s) restored, {removed} new file(s) removed")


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
    for p in (log_path(rid), snap_path(rid), snap_path(rid) + ".json"):
        try:
            os.remove(p)
        except OSError:
            pass
    return ok(msg="Conversation deleted")


@bp.get("/runs/<int:rid>/export")
def export_run(rid):
    r = get_run(rid)
    md = [f"# Claude Code - {r['project_name']}", f"_{time.strftime('%Y-%m-%d %H:%M', time.localtime(r['created']))} - "
          f"{'Edit files' if r['mode'] == 'edit' else 'Ask only'}_", ""]
    try:
        with open(log_path(rid), encoding="utf-8") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "panel_user":
                    md += ["## You", ev.get("text", ""), ""]
                elif ev.get("type") == "assistant":
                    for b in ev.get("message", {}).get("content", []):
                        if b.get("type") == "text":
                            md += ["## Claude", b.get("text", ""), ""]
                        elif b.get("type") == "tool_use":
                            i = b.get("input") or {}
                            md.append(f"- `{b.get('name')}` {i.get('file_path') or i.get('pattern') or i.get('command') or ''}")
                elif ev.get("type") == "panel_changes":
                    md += ["", "## Files changed"] + [f"- added `{x}`" for x in ev.get("added", [])] + \
                          [f"- changed `{x}`" for x in ev.get("changed", [])] + [f"- deleted `{x}`" for x in ev.get("deleted", [])]
    except OSError:
        pass
    name = re.sub(r"[^A-Za-z0-9._-]", "_", r["project_name"])[:40]
    return Response("\n".join(md), mimetype="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="claude-{name}-{rid}.md"'})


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


# --------------------------------------------------------------------------- interactive terminal
def init_ws(app):
    from flask_sock import Sock
    from urllib.parse import urlparse
    sock = Sock(app)

    @sock.route("/ws/claude")
    def claude_ws(ws):
        from flask import g
        origin = request.headers.get("Origin", "")
        u = getattr(g, "user", None)
        if not session.get("uid") or not u or (origin and urlparse(origin).netloc != request.host):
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
    out(f"\x1b[38;5;209m✳ Claude Code\x1b[0m  (demo mode - not connected to Claude)\r\n"
        f"\x1b[2m  cwd: {label}  · sandboxed: only this folder is writable\x1b[0m\r\n\r\n> ")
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
                    out(f"\r\n\r\n\x1b[38;5;209m●\x1b[0m On your server Claude Code would now work on: {line}\r\n\r\n> ")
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
        for p in (log_path(r["id"]), snap_path(r["id"]), snap_path(r["id"]) + ".json"):
            try:
                os.remove(p)
            except OSError:
                pass
    execute("DELETE FROM claude_runs WHERE owner_id=?", (uid,))
    if u:
        shutil.rmtree(os.path.join(CFG_ROOT, u["username"]), ignore_errors=True)
