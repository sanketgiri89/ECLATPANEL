"""Developer tools.

A. Deploy anything: point at a git repository (https or SSH with a generated deploy key) or an existing folder,
   detect the framework, review the proposed plan (runtime + version, install / build / start commands, document
   root, port, environment) and deploy it as the site owner in a background task. Git deploys are release based:
       <site root>/releases/<YYYYmmddHHMMSS>/   one checkout per deploy (last N kept)
       <site root>/shared/                      .env and persistent folders (storage, uploads ...) symlinked in
       <site root>/current -> releases/<x>      switched atomically (PHP / static sites)
   App processes (Node, Python, Ruby, Go, .NET, Docker) are blue/green: two runtime apps (modules/runtimes.py)
   on two ports; the new release starts on the idle slot, must answer a health check, then nginx is switched to it
   (graceful reload) and the old slot is stopped -> zero downtime, and a failed release never goes live.
   Redeploy, signed webhook (GitHub / GitLab / Gitea compatible) and one-click rollback reuse the saved recipe.
B. Per-site developer tab: .env editor (masked), allow-listed composer / npm / artisan / wp-cli / manage.py runner,
   Redis (dedicated per-site instance or shared server instance with its own DB index), staging copy
   (files + database, WordPress search-replace) and push to live, error log tail.
C. Network toolbox (DNS, propagation, whois, SSL chain, HTTP redirect chain, port check, ping, traceroute) with strict
   validation, rate limits, unprivileged execution and SSRF protection for customers, plus a request inspector:
   public URLs /hook/<token> that record incoming requests (the /hook/ prefix is already public in app.py).
"""
import os
import re
import ssl
import json
import time
import hmac
import shlex
import base64
import socket
import shutil
import hashlib
import secrets
import threading
import ipaddress
import subprocess
import http.client
import urllib.parse
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, request, jsonify

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO
from modules import sites, runtimes

bp = Blueprint("devtools", __name__, url_prefix="/api/devtools")
hook_bp = Blueprint("devtools_hooks", __name__)
# Public, unauthenticated routes of this module (all under /hook/, which app.py's guard already lets through):
PUBLIC_ROUTES = ("/hook/deploy/<rid>", "/hook/<token>", "/hook/<token>/<path>")

DT_DIR = os.path.join(core.SERVER_DIR, "panel", "devtools")
os.makedirs(DT_DIR, exist_ok=True)

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS dev_keys (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, name TEXT, pubkey TEXT, path TEXT, fingerprint TEXT,
    created INTEGER);
CREATE TABLE IF NOT EXISTS dev_recipes (
    id INTEGER PRIMARY KEY, site_id INTEGER UNIQUE, owner_id INTEGER DEFAULT 0, source TEXT, repo TEXT DEFAULT '',
    branch TEXT DEFAULT '', key_id INTEGER DEFAULT 0, folder TEXT DEFAULT '', framework TEXT DEFAULT '',
    plan TEXT DEFAULT '{}', secret TEXT, keep INTEGER DEFAULT 5, current TEXT DEFAULT '', slot TEXT DEFAULT '',
    app_a INTEGER DEFAULT 0, app_b INTEGER DEFAULT 0, queued INTEGER DEFAULT 0, auto INTEGER DEFAULT 1,
    migrate INTEGER DEFAULT 0, created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS dev_deploys (
    id INTEGER PRIMARY KEY, recipe_id INTEGER, site_id INTEGER, owner_id INTEGER DEFAULT 0, task_id INTEGER DEFAULT 0,
    release TEXT DEFAULT '', commit_sha TEXT DEFAULT '', message TEXT DEFAULT '', via TEXT DEFAULT 'manual',
    status TEXT DEFAULT 'running', started INTEGER, finished INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS dev_site (
    site_id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, redis TEXT DEFAULT '', redis_db INTEGER DEFAULT 0,
    staging_id INTEGER DEFAULT 0, staging_of INTEGER DEFAULT 0, live_db TEXT DEFAULT '', stg_db TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS dev_bins (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, token TEXT UNIQUE, name TEXT, status INTEGER DEFAULT 200,
    created INTEGER);
CREATE TABLE IF NOT EXISTS dev_bin_reqs (
    id INTEGER PRIMARY KEY, bin_id INTEGER, time INTEGER, method TEXT, path TEXT, query TEXT, headers TEXT,
    body TEXT, ip TEXT, size INTEGER, ctype TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS dev_bin_reqs_bin ON dev_bin_reqs(bin_id);
""")

q = shlex.quote
REPO_RE = re.compile(r"^(https://[\w.@:/~%+-]+|git@[\w.-]+:[\w./~-]+|ssh://git@[\w.-]+(:\d{1,5})?/[\w./~-]+)$")
BRANCH_RE = re.compile(r"^(?!-)[\w./-]{1,100}$")
REL_RE = re.compile(r"^\d{14}$")
SUBPATH_RE = re.compile(r"^[A-Za-z0-9_.@+-]+(/[A-Za-z0-9_.@+-]+)*$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,127}$")
ARG_RE = re.compile(r"^[@A-Za-z0-9][A-Za-z0-9._/:^~=<>*@+-]{0,120}$")
HEALTH_RE = re.compile(r"^/[A-Za-z0-9._~/?&=%-]{0,200}$")
MAX_KEYS = 20
SECRET_HINT = re.compile(r"(PASS|SECRET|KEY|TOKEN|PRIVATE|SALT|AUTH|CREDENTIAL|DSN|_URL$)", re.I)


# =========================================================================== owner / execution helpers
def site_owner(site):
    return sites.site_owner(site)


def runner_name(owner):
    return owner["username"] if owner else "www-data"


def base_of(owner):
    return core.home_of(owner) if owner else core.WWW_ROOT


def home_for(owner):
    """HOME for builds: the customer's home, or a www-data owned cache folder for admin sites."""
    return core.home_of(owner) if owner else os.path.join(DT_DIR, "home")


def under(path, base, equal=False):
    p, b = os.path.realpath(path), os.path.realpath(base)
    return (equal and p == b) or p.startswith(b.rstrip(os.sep) + os.sep)


def ensure_admin_dirs():
    """www-data owned work folders for admin-owned sites (builds never run as root)."""
    for d in ("home", "probe", "keys", "redis"):
        p = os.path.join(DT_DIR, d)
        os.makedirs(p, exist_ok=True)
        if not DEMO:
            core.run(["chown", "www-data:www-data", p])
            os.chmod(p, 0o750)


def priv_argv(owner):
    """argv prefix that drops to the owner's Linux user (never root)."""
    if DEMO:
        return []
    return ["runuser", "-u", runner_name(owner), "--"]


def mkdir_as(owner, path):
    if DEMO:
        os.makedirs(path, exist_ok=True)
        return
    code, out = core.run(priv_argv(owner) + ["mkdir", "-p", path], timeout=30)
    check(code == 0, f"Could not create {path}: {out[-300:]}")


def write_as(owner, path, content, mode=0o640):
    """Write a file inside the owner's area as root without following symlinks; chowned to the owner."""
    base = base_of(owner) if under(path, base_of(owner)) else (home_for(owner) if under(path, home_for(owner)) else DT_DIR)
    mkdir_as(owner, os.path.dirname(path))
    runtimes.safe_write(path, content, mode, runner_name(owner), base)


def read_safe(path, base, limit=2 * 1024 * 1024):
    """Read a file the owner controls: refuses symlinks and anything outside base."""
    if not os.path.isfile(path) or (not DEMO and os.path.islink(path)) or not under(path, base):
        return None
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as f:
            return f.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return None


def tail_safe(path, base, lines=300):
    if not os.path.isfile(path) or (not DEMO and os.path.islink(path)) or not under(path, base):
        return ""
    return core.tail(path, lines)


def script_env(owner, plan=None, workdir=None):
    """Shell prefix: HOME, caches, PATH with the chosen PHP / Node / Python versions."""
    home = home_for(owner)
    parts = [f"export HOME={q(home)} COMPOSER_HOME={q(os.path.join(home, '.composer'))} "
             f"npm_config_cache={q(os.path.join(home, '.npm'))} GIT_TERMINAL_PROMPT=0 CI=1"]
    dirs = []
    plan = plan or {}
    if plan.get("php"):
        dirs.append(php_shim(plan["php"]))
    if plan.get("node"):
        try:
            b = runtimes.resolve_version("node", plan["node"])["bin"]
            if b:
                dirs.append(b)
        except PanelError:
            pass
    if plan.get("python"):
        try:
            v = runtimes.resolve_version("python", plan["python"])
            py = os.path.join(v["bin"], "python" + v["id"]) if re.match(r"^3[.][0-9]+$", v["id"]) else "python3"
            parts.append(f"export PYTHON={q(py)}")
        except PanelError:
            parts.append("export PYTHON=python3")
    if plan.get("runtime") in ("go", "ruby", "dotnet") and plan.get("version"):
        try:
            b = runtimes.resolve_version(plan["runtime"], plan["version"])["bin"]
            if b:
                dirs.append(b)
        except PanelError:
            pass
    if workdir:
        dirs = [os.path.join(workdir, "node_modules", ".bin"), os.path.join(workdir, "venv", "bin")] + dirs
    if dirs:
        parts.append(f"export PATH={q(':'.join(dirs))}:\"$PATH\"")
    return "; ".join(parts) + "; "


def php_shim(ver):
    """Folder with php -> /usr/bin/php<ver>, so `php` and `composer` (#!/usr/bin/env php) use the site's PHP."""
    d = os.path.join(DT_DIR, "shims", f"php{ver}")
    link = os.path.join(d, "php")
    if not DEMO and core.PHP_RE.match(ver or "") and not os.path.lexists(link) and os.path.exists(f"/usr/bin/php{ver}"):
        os.makedirs(d, exist_ok=True)
        os.symlink(f"/usr/bin/php{ver}", link)
        core.run(["chmod", "755", os.path.join(DT_DIR, "shims"), d])
        core.run(["chmod", "711", DT_DIR])
    return d


def as_owner(owner, script):
    """Shell string (for bash -c) that runs script as the site owner: customers inside their resource slice."""
    if owner:
        from modules.cron import in_slice
        return in_slice(owner, script, pipe=True)
    return f"runuser -u www-data -- bash -c {q(script)}"


class Sh:
    """Streams commands to a task log as the site owner; secrets are masked in the log."""

    def __init__(self, w, owner, plan=None, workdir=None, hide=()):
        self.w, self.owner, self.plan, self.workdir = w, owner, plan or {}, workdir
        self.hide = sorted({h for h in hide if h and len(h) >= 4}, key=len, reverse=True)

    def mask(self, s):
        for h in self.hide:
            s = s.replace(h, "********")
        return s

    def __call__(self, script, show=None, demo="", cwd=None, root=False, timeout=3600, ok_fail=False):
        cwd = cwd or self.workdir
        self.w("$ " + self.mask(show or script))
        if DEMO:
            time.sleep(0.12)
            for line in (demo or "[demo mode] simulated").splitlines():
                self.w(line)
            return demo
        body = (f"cd {q(cwd)} && " if cwd else "") + script
        full = f"bash -c {q(body)}" if root else as_owner(self.owner, script_env(self.owner, self.plan, cwd) + body)
        p = subprocess.Popen(["bash", "-c", full], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, text=True, env=core.APT_ENV)
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        out = []
        try:
            for line in p.stdout:
                line = self.mask(line.rstrip("\n"))
                out.append(line)
                if len(out) > 400:
                    out.pop(0)
                self.w(line)
            rc = p.wait()
        finally:
            timer.cancel()
        if rc != 0 and not ok_fail:
            raise PanelError(f"command failed with exit code {rc}")
        return "\n".join(out)


def admin_task_owner(tid, owner):
    """Tasks started from a webhook have no logged-in user; give the log to the site owner."""
    execute("UPDATE tasks SET owner_id=? WHERE id=?", (owner["id"] if owner else 0, tid))


# =========================================================================== framework detection
def jload(text):
    try:
        v = json.loads(text or "")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def pick_php(constraint):
    vers = sites.php_versions()
    if not vers:
        return ""
    m = re.search(r"(\d)\.(\d)", constraint or "")
    if m:
        floor = (int(m.group(1)), int(m.group(2)))
        ok_ = [v for v in vers if tuple(int(x) for x in v.split(".")) >= floor]
        if ok_:
            return ok_[-1]
    return vers[-1]


def pick_node(engines):
    vers = runtimes.detect_versions("node")
    if not vers:
        return ""
    m = re.search(r"(\d{2})", engines or "")
    if m:
        for v in vers:
            if v["id"].isdigit() and int(v["id"]) >= int(m.group(1)):
                return v["id"]
    return vers[0]["id"]


def pick_version(rt):
    vers = runtimes.detect_versions(rt)
    return vers[0]["id"] if vers else ""


def pm_cmds(top, pkg):
    """(install, run-prefix) for the lockfile's package manager."""
    if "pnpm-lock.yaml" in top:
        return "corepack enable --install-directory ~/.local/bin 2>/dev/null; PATH=~/.local/bin:$PATH pnpm install --frozen-lockfile", "pnpm"
    if "yarn.lock" in top:
        return "corepack enable --install-directory ~/.local/bin 2>/dev/null; PATH=~/.local/bin:$PATH yarn install --frozen-lockfile", "yarn"
    if "bun.lockb" in top or "bun.lock" in top:
        return "bun install", "bun run"
    if "package-lock.json" in top or "npm-shrinkwrap.json" in top:
        return "npm ci", "npm run"
    return "npm install", "npm run"


FRAMEWORKS = [
    # key, label, kind
    ("laravel", "Laravel", "php"), ("symfony", "Symfony", "php"), ("codeigniter", "CodeIgniter 4", "php"),
    ("wordpress", "WordPress", "php"), ("php", "Plain PHP", "php"), ("static", "Static HTML", "static"),
    ("vite", "Vite (React / Vue / Svelte / Preact)", "static"), ("cra", "Create React App", "static"),
    ("angular", "Angular", "static"), ("vue-cli", "Vue CLI", "static"), ("gatsby", "Gatsby", "static"),
    ("astro", "Astro (static)", "static"), ("astro-ssr", "Astro (SSR)", "app"), ("next", "Next.js", "app"),
    ("next-static", "Next.js (static export)", "static"), ("nuxt", "Nuxt", "app"), ("nuxt-static", "Nuxt (generate)", "static"),
    ("remix", "Remix", "app"), ("sveltekit", "SvelteKit (node)", "app"), ("nest", "NestJS", "app"),
    ("node", "Node.js server (Express / Fastify / Koa)", "app"), ("django", "Django", "app"), ("flask", "Flask", "app"),
    ("fastapi", "FastAPI", "app"), ("rails", "Ruby on Rails", "app"), ("go", "Go binary", "app"),
    ("dotnet", ".NET (ASP.NET Core)", "app"), ("hugo", "Hugo", "static"), ("jekyll", "Jekyll", "static"),
    ("docker", "Dockerfile", "docker"), ("compose", "Docker Compose", "compose"),
]
FW = {k: (l, kind) for k, l, kind in FRAMEWORKS}


def detect(files, read):
    """files: set of repo-relative paths; read(path) -> text or None. Returns (framework_key, ctx dict)."""
    top = {f for f in files if "/" not in f}
    pkg = jload(read("package.json")) if "package.json" in top else {}
    deps = {}
    for k in ("dependencies", "devDependencies"):
        if isinstance(pkg.get(k), dict):
            deps.update(pkg[k])
    comp = jload(read("composer.json")) if "composer.json" in top else {}
    creq = comp.get("require") if isinstance(comp.get("require"), dict) else {}
    pyreq = ""
    for f in ("requirements.txt", "pyproject.toml", "Pipfile"):
        if f in top:
            pyreq += (read(f) or "").lower() + "\n"
    gem = (read("Gemfile") or "") if "Gemfile" in top else ""
    ctx = {"top": top, "pkg": pkg, "deps": deps, "comp": comp, "creq": creq, "pyreq": pyreq, "files": files}
    astro_cfg = next((read(f) or "" for f in top if f.startswith("astro.config.")), "")
    next_cfg = next((read(f) or "" for f in top if f.startswith("next.config.")), "")
    nuxt_cfg = next((read(f) or "" for f in top if f.startswith("nuxt.config.")), "")
    svk_cfg = next((read(f) or "" for f in top if f.startswith("svelte.config.")), "")
    ctx.update(astro_cfg=astro_cfg, next_cfg=next_cfg, nuxt_cfg=nuxt_cfg)

    if "artisan" in top and ("laravel/framework" in creq or "laravel/lumen-framework" in creq):
        return "laravel", ctx
    if "symfony/framework-bundle" in creq or ("symfony.lock" in top and "bin/console" in files):
        return "symfony", ctx
    if "spark" in top and ("codeigniter4/framework" in creq or "codeigniter4/codeigniter4" in creq or "app/Config/App.php" in files):
        return "codeigniter", ctx
    if "wp-config-sample.php" in top or "wp-load.php" in top or "wp-settings.php" in top:
        return "wordpress", ctx
    if "next" in deps:
        return ("next-static" if re.search(r"output\s*:\s*['\"]export['\"]", next_cfg) else "next"), ctx
    if "nuxt" in deps or "nuxt3" in deps:
        return ("nuxt-static" if re.search(r"(ssr\s*:\s*false|nitro\s*:\s*\{[^}]*preset\s*:\s*['\"]static)", nuxt_cfg) else "nuxt"), ctx
    if any(d.startswith("@remix-run/") for d in deps):
        return "remix", ctx
    if "astro" in deps:
        return ("astro-ssr" if re.search(r"output\s*:\s*['\"](server|hybrid)['\"]", astro_cfg) or "@astrojs/node" in deps
                else "astro"), ctx
    if "@sveltejs/kit" in deps:
        return ("sveltekit" if "@sveltejs/adapter-node" in deps or "adapter-node" in svk_cfg else "vite"), ctx
    if "@nestjs/core" in deps:
        return "nest", ctx
    if "@angular/core" in deps:
        return "angular", ctx
    if "gatsby" in deps:
        return "gatsby", ctx
    if "react-scripts" in deps:
        return "cra", ctx
    if "@vue/cli-service" in deps:
        return "vue-cli", ctx
    if "vite" in deps and not any(x in deps for x in ("express", "fastify", "koa", "@hapi/hapi")):
        return "vite", ctx
    if pkg and (any(x in deps for x in ("express", "fastify", "koa", "@hapi/hapi", "hono", "socket.io"))
                or (pkg.get("scripts") or {}).get("start")):
        return "node", ctx
    if "manage.py" in top and ("django" in pyreq or not pyreq):
        return "django", ctx
    if "fastapi" in pyreq:
        return "fastapi", ctx
    if "flask" in pyreq:
        return "flask", ctx
    if "rails" in gem and ("config/application.rb" in files or "bin/rails" in files):
        return "rails", ctx
    if "jekyll" in gem or ("_config.yml" in top and ("_posts" in {f.split("/")[0] for f in files} or "_layouts" in {f.split("/")[0] for f in files})):
        return "jekyll", ctx
    if ({"hugo.toml", "hugo.yaml", "hugo.json"} & top) or ("config.toml" in top and any(f.startswith(("content/", "layouts/", "themes/")) for f in files)):
        return "hugo", ctx
    if "go.mod" in top:
        return "go", ctx
    if any(f.endswith(".csproj") for f in top) or any(f.endswith(".sln") for f in top):
        return "dotnet", ctx
    if {"compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml"} & top:
        return "compose", ctx
    if "Dockerfile" in top:
        return "docker", ctx
    if "composer.json" in top or any(f.endswith(".php") for f in top):
        return "php", ctx
    if pkg and (pkg.get("scripts") or {}).get("build"):
        return "vite", ctx
    return "static", ctx


def _find(files, pattern, default=""):
    rx = re.compile(pattern)
    hits = sorted((f for f in files if rx.search(f)), key=lambda f: (f.count("/"), f))
    return hits[0] if hits else default


def make_plan(fw, ctx, domain=""):
    """Default plan for a framework: commands are run as the site owner in the release folder."""
    top, pkg, deps, files = ctx.get("top", set()), ctx.get("pkg", {}), ctx.get("deps", {}), ctx.get("files", set())
    label, kind = FW.get(fw, FW["static"])
    scripts = pkg.get("scripts") or {}
    install, run = pm_cmds(top, pkg) if pkg else ("", "npm run")
    eng = ((pkg.get("engines") or {}).get("node") if isinstance(pkg.get("engines"), dict) else "") or ""
    url = f"https://{domain}" if domain else ""
    p = {"framework": fw, "label": label, "kind": kind, "runtime": "", "version": "", "php": "", "node": "",
         "python": "", "install": "", "build": "", "start": "", "docroot": "", "port": 0, "preset": "",
         "migrate": "", "shared": [], "env": [], "health": "/", "notes": [], "container_port": 0}

    def env(**kw):
        p["env"] += [{"key": k, "value": str(v)} for k, v in kw.items()]

    php_c = (ctx.get("creq") or {}).get("php", "")
    if kind == "php":
        p.update(runtime="php", php=pick_php(php_c), version="")
        p["install"] = "composer install --no-dev --no-interaction --prefer-dist --optimize-autoloader" if "composer.json" in top else ""
        if fw == "laravel":
            p.update(docroot="public", preset="laravel", shared=["storage"],
                     migrate="php artisan migrate --force",
                     build=("(php artisan storage:link >/dev/null 2>&1 || true) && php artisan config:cache && php artisan route:cache "
                            "&& php artisan view:cache"))
            if pkg and scripts.get("build"):
                p["node"] = pick_node(eng)
                p["build"] = f"{install} && {run} build && " + p["build"]
            env(APP_NAME="Laravel", APP_ENV="production", APP_DEBUG="false", APP_URL=url,
                APP_KEY="base64:" + base64.b64encode(secrets.token_bytes(32)).decode(), LOG_CHANNEL="daily")
        elif fw == "symfony":
            p.update(docroot="public", preset="symfony", shared=["var/log"],
                     migrate="php bin/console doctrine:migrations:migrate --no-interaction --allow-no-migration",
                     build="APP_ENV=prod php bin/console cache:clear && APP_ENV=prod php bin/console cache:warmup")
            env(APP_ENV="prod", APP_DEBUG="0", APP_SECRET=secrets.token_hex(16))
        elif fw == "codeigniter":
            p.update(docroot="public", preset="codeigniter", shared=["writable"], migrate="php spark migrate --all")
            env(CI_ENVIRONMENT="production", **{"app.baseURL": url + "/"})
        elif fw == "wordpress":
            p.update(preset="wordpress", shared=["wp-content/uploads"], install=p["install"])
            if "wp-config.php" not in top:
                p["shared"].append("wp-config.php")
                p["notes"].append("wp-config.php is kept in shared/ (not in the repository): create it once, or use a "
                                  "database from the wizard and finish setup in the browser.")
        else:
            p.update(preset="default" if "composer.json" in top else "plain",
                     docroot="public" if any(f.startswith("public/") and f.endswith("index.php") for f in files) else "")
    elif fw in ("vite", "cra", "angular", "vue-cli", "gatsby", "astro", "next-static", "nuxt-static"):
        p.update(runtime="node", node=pick_node(eng), install=install, preset="spa" if fw in ("vite", "cra", "angular", "vue-cli") else "static")
        build = "build"
        if fw == "nuxt-static":
            build = "generate" if "generate" in scripts else "build"
        p["build"] = f"{run} {build}" if (build in scripts or not scripts) else "npx vite build"
        out = {"vite": "dist", "cra": "build", "vue-cli": "dist", "gatsby": "public", "astro": "dist", "next-static": "out",
               "nuxt-static": ".output/public"}.get(fw, "dist")
        if fw == "angular":
            proj = ""
            ang = jload(ctx.get("read", lambda _: "")("angular.json")) if "angular.json" in top else {}
            if isinstance(ang.get("projects"), dict) and ang["projects"]:
                proj = ang.get("defaultProject") or next(iter(ang["projects"]))
            out = f"dist/{proj}/browser" if proj else "dist"
            p["notes"].append("Angular 17+ builds to dist/<project>/browser; older versions to dist/<project> - adjust the output folder if needed.")
        p["docroot"] = out
        if fw == "vite" and "@sveltejs/kit" in deps:
            p["docroot"] = "build"
            p["notes"].append("SvelteKit static: use @sveltejs/adapter-static (output: build).")
    elif fw == "hugo":
        p.update(runtime="", build="hugo --minify", docroot="public", preset="static")
        p["notes"].append("Needs the hugo binary on the server (apt install hugo).")
    elif fw == "jekyll":
        p.update(runtime="ruby", version=pick_version("ruby"), install="bundle config set --local path vendor/bundle && bundle install",
                 build="JEKYLL_ENV=production bundle exec jekyll build", docroot="_site", preset="static")
    elif fw == "static":
        p.update(preset="static", docroot="public" if "index.html" not in top and any(f.startswith("public/index.html") for f in files) else "")
    elif kind == "app":
        p["port"] = 0   # allocated at deploy time
        if fw in ("next", "nuxt", "remix", "astro-ssr", "sveltekit", "nest", "node"):
            p.update(runtime="node", node=pick_node(eng), version=pick_node(eng), install=install)
            start = {"next": "node_modules/.bin/next start -H 127.0.0.1 -p $PORT", "nuxt": "node .output/server/index.mjs",
                     "remix": f"{run} start", "astro-ssr": "node dist/server/entry.mjs", "sveltekit": "node build",
                     "nest": "node dist/main.js"}.get(fw)
            if fw == "node":
                main = pkg.get("main") if isinstance(pkg.get("main"), str) else ""
                if scripts.get("start"):
                    start = f"{run} start"
                else:
                    start = "node " + (main or next((f for f in ("server.js", "app.js", "index.js", "main.js") if f in top), "index.js"))
            p["start"] = start
            if scripts.get("build") or fw in ("next", "nuxt", "remix", "astro-ssr", "sveltekit", "nest"):
                p["build"] = f"{run} build"
            env(NODE_ENV="production")
        elif fw in ("django", "flask", "fastapi"):
            v = pick_version("python")
            p.update(runtime="python", python=v, version=v)
            req = "if [ -f requirements.txt ]; then venv/bin/pip install -r requirements.txt; elif [ -f pyproject.toml ]; then venv/bin/pip install .; fi"
            server = "uvicorn" if fw == "fastapi" else "gunicorn"
            p["install"] = f"$PYTHON -m venv venv && venv/bin/pip install -q --upgrade pip wheel && {req} && venv/bin/pip install -q {server}"
            if fw == "django":
                wsgi = _find(files, r"(^|/)wsgi\.py$", "project/wsgi.py")
                mod = wsgi[:-3].replace("/", ".")
                p["start"] = f"gunicorn -w 2 -b 127.0.0.1:$PORT {mod}:application"
                p["build"] = "venv/bin/python manage.py collectstatic --noinput"
                p["migrate"] = "venv/bin/python manage.py migrate --noinput"
                env(DJANGO_DEBUG="False", DEBUG="False", SECRET_KEY=secrets.token_urlsafe(40), DJANGO_SECRET_KEY="",
                    ALLOWED_HOSTS=domain or "*")
                p["env"] = [e for e in p["env"] if e["value"] != ""]
            elif fw == "fastapi":
                f = next((x for x in ("main.py", "app/main.py", "src/main.py", "app.py", "api/main.py") if x in files), "main.py")
                p["start"] = f"uvicorn {f[:-3].replace('/', '.')}:app --host 127.0.0.1 --port $PORT --proxy-headers"
            else:
                f = next((x for x in ("wsgi.py", "app.py", "main.py", "application.py", "app/__init__.py") if x in files), "app.py")
                mod = f[:-3].replace("/", ".").replace(".__init__", "")
                p["start"] = f"gunicorn -w 2 -b 127.0.0.1:$PORT {mod}:app"
                env(FLASK_ENV="production")
        elif fw == "rails":
            v = pick_version("ruby")
            p.update(runtime="ruby", version=v, install="bundle config set --local path vendor/bundle && bundle config set --local without 'development test' && bundle install",
                     build="bundle exec rails assets:precompile", start="bundle exec puma -b tcp://127.0.0.1:$PORT -e production",
                     migrate="bundle exec rails db:migrate")
            env(RAILS_ENV="production", SECRET_KEY_BASE=secrets.token_hex(64), RAILS_SERVE_STATIC_FILES="1", RAILS_LOG_TO_STDOUT="1")
        elif fw == "go":
            v = pick_version("go")
            p.update(runtime="go", version=v, install="go mod download", build="go build -o app .", start="./app")
            p["notes"].append("The program must listen on 127.0.0.1:$PORT (the PORT environment variable).")
        elif fw == "dotnet":
            v = pick_version("dotnet")
            proj = next((f for f in sorted(top) if f.endswith(".csproj")), "App.csproj")
            p.update(runtime="dotnet", version=v, build="dotnet publish -c Release -o publish",
                     start=f"dotnet publish/{proj[:-7]}.dll --urls http://127.0.0.1:$PORT")
    elif kind in ("docker", "compose"):
        p["runtime"] = "docker"
        df = (ctx.get("read", lambda _: "")("Dockerfile") or "") if "Dockerfile" in top else ""
        m = re.search(r"(?im)^\s*EXPOSE\s+(\d{2,5})", df)
        p["container_port"] = int(m.group(1)) if m else 8080
        if kind == "compose":
            p["notes"].append("Compose: publish the web service on 127.0.0.1:<port> in your compose file and enter that port.")
            p["port"] = 0
        p["notes"].append("Docker deploys are available to the server administrator only.")
    if kind == "app":
        p["notes"].append("Blue/green: the new release starts on a second port and must answer before traffic is switched.")
    return p


# =========================================================================== deploy keys
def key_dir(owner):
    return os.path.join(core.home_of(owner), ".eclat", "keys") if owner else os.path.join(DT_DIR, "keys")


def get_key(kid):
    return core.own(query("SELECT * FROM dev_keys WHERE id=?", (kid,), one=True), "Deploy key")


def git_env(owner, key):
    """Environment entries for git as the owner (deploy key over SSH, never prompt)."""
    envs = ["GIT_TERMINAL_PROMPT=0", f"HOME={home_for(owner)}"]
    if key:
        kh = os.path.join(os.path.dirname(key["path"]), "known_hosts")
        envs.append(f"GIT_SSH_COMMAND=ssh -i {q(key['path'])} -o IdentitiesOnly=yes -o BatchMode=yes "
                    f"-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile={q(kh)}")
    return envs


def git_env_shell(owner, key):
    return "export " + " ".join(q(e) for e in git_env(owner, key)) + "; "


@bp.get("/keys")
def list_keys():
    where, args = core.scope()
    return ok(query(f"SELECT id, owner_id, name, pubkey, fingerprint, created FROM dev_keys WHERE {where} ORDER BY id DESC", args))


@bp.post("/keys")
def create_key():
    d = core.json_body(request)
    owner = core.owner_for_new(d)
    name = re.sub(r"[^A-Za-z0-9 ._@-]", "", str(d.get("name") or "deploy key"))[:40] or "deploy key"
    n = query("SELECT COUNT(*) n FROM dev_keys WHERE owner_id=?", (owner["id"] if owner else 0,), one=True)["n"]
    check(n < MAX_KEYS, f"Up to {MAX_KEYS} deploy keys per account")
    from modules.shell import generate_ed25519
    comment = f"eclat-deploy-{runner_name(owner)}"
    priv, pub = generate_ed25519(comment, "")
    if not DEMO and not owner:
        ensure_admin_dirs()
    fname = f"deploy-{secrets.token_hex(6)}"
    path = os.path.join(key_dir(owner), fname)
    mkdir_as(owner, key_dir(owner))
    if not DEMO:
        core.run(priv_argv(owner) + ["chmod", "700", key_dir(owner)])
    write_as(owner, path, priv if priv.endswith("\n") else priv + "\n", 0o600)
    blob = pub.split()[1]
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(blob)).digest()).decode().rstrip("=")
    kid = execute("INSERT INTO dev_keys(owner_id,name,pubkey,path,fingerprint,created) VALUES(?,?,?,?,?,?)",
                  (owner["id"] if owner else 0, name, pub, path, fp, int(time.time())))
    oplog("deploy_key_create", name)
    return ok({"id": kid, "pubkey": pub, "fingerprint": fp, "name": name},
              "Deploy key created - add the public key to your repository as a read-only deploy key")


@bp.post("/keys/<int:kid>/delete")
def delete_key(kid):
    k = get_key(kid)
    used = query("SELECT COUNT(*) n FROM dev_recipes WHERE key_id=?", (kid,), one=True)["n"]
    check(not used, "This key is used by a deployment - change the deployment first")
    if os.path.isfile(k["path"]) and not os.path.islink(k["path"]):
        os.remove(k["path"])
    execute("DELETE FROM dev_keys WHERE id=?", (kid,))
    return ok(msg="Deploy key deleted")


# =========================================================================== probing (detect)
DEMO_REPOS = {
    "laravel": ({"artisan", "composer.json", "composer.lock", "package.json", "vite.config.js", "public/index.php",
                 "app/Http/Kernel.php", "routes/web.php", "storage/logs/.gitignore", ".env.example"},
                {"composer.json": '{"require":{"php":"^8.2","laravel/framework":"^11.0"}}',
                 "package.json": '{"scripts":{"build":"vite build","dev":"vite"},"devDependencies":{"vite":"^5.0","laravel-vite-plugin":"^1.0"}}'}),
    "next": ({"package.json", "package-lock.json", "next.config.mjs", "app/page.tsx", "public/favicon.ico"},
             {"package.json": '{"scripts":{"dev":"next dev","build":"next build","start":"next start"},"dependencies":{"next":"14.2.5","react":"18.3.1"},"engines":{"node":">=20"}}'}),
    "django": ({"manage.py", "requirements.txt", "mysite/settings.py", "mysite/wsgi.py", "polls/views.py"},
               {"requirements.txt": "Django==5.0.6\npsycopg[binary]\n"}),
    "vite": ({"package.json", "package-lock.json", "vite.config.ts", "index.html", "src/main.tsx"},
             {"package.json": '{"scripts":{"build":"tsc && vite build"},"dependencies":{"react":"18.3.1"},"devDependencies":{"vite":"5.3.1"}}'}),
}


def demo_probe(repo):
    r = repo.lower()
    key = next((k for k in DEMO_REPOS if k in r), "laravel" if "php" in r else "next" if "node" in r or "next" in r else "vite")
    files, texts = DEMO_REPOS[key]
    return set(files), (lambda name: texts.get(name)), {"sha": secrets.token_hex(4) + "abc", "message": "Initial commit"}


def probe_git(owner, repo, branch, key):
    """Blob-less clone as the owner, list files and read the few files detection needs."""
    if DEMO:
        return demo_probe(repo)
    check(core.which("git"), "Git is not installed on the server (App Store > Git)")
    if not owner:
        ensure_admin_dirs()
    base = os.path.join(core.home_of(owner), "tmp") if owner else os.path.join(DT_DIR, "probe")
    mkdir_as(owner, base)
    d = os.path.join(base, f"eclat-probe-{secrets.token_hex(5)}")
    pre = priv_argv(owner) + ["env"] + git_env(owner, key)
    try:
        code, out = core.run(pre + ["git", "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--no-checkout",
                                    "--single-branch", "--branch", branch, "--", repo, d], timeout=120)
        check(code == 0, "Could not read the repository: " + out[-700:])
        code, out = core.run(pre + ["git", "-C", d, "ls-tree", "-r", "--name-only", "HEAD"], timeout=60)
        check(code == 0, "Could not list files: " + out[-300:])
        files = set(out.splitlines()[:20000])
        cache = {}

        def read(name):
            if name not in files:
                return None
            if name not in cache:
                c, o = core.run(pre + ["git", "-C", d, "show", f"HEAD:{name}"], timeout=30)
                cache[name] = o[:200000] if c == 0 else None
            return cache[name]
        for f in ("package.json", "composer.json", "requirements.txt", "pyproject.toml", "Gemfile", "Dockerfile",
                  "angular.json") + tuple(f for f in files if "/" not in f and f.split(".")[0] in ("next", "astro", "nuxt", "svelte")
                                          and ".config." in f):
            read(f)
        c, o = core.run(pre + ["git", "-C", d, "log", "-1", "--format=%h%x09%s"], timeout=30)
        parts = o.split("\t", 1) if c == 0 else ["", ""]
        return files, read, {"sha": parts[0][:40], "message": (parts[1] if len(parts) > 1 else "")[:200]}
    finally:
        core.run(priv_argv(owner) + ["rm", "-rf", "--", d], timeout=120)


def probe_folder(owner, folder):
    base = base_of(owner)
    files = set()
    root_len = len(folder.rstrip(os.sep)) + 1
    for dp, dns, fns in os.walk(folder):
        depth = dp[root_len:].count(os.sep) + (1 if len(dp) >= root_len else 0)
        dns[:] = [x for x in dns if x not in ("node_modules", ".git", "vendor", "venv", "releases", "shared", ".cache")
                  and not os.path.islink(os.path.join(dp, x))][:200]
        if depth > 3:
            dns[:] = []
        for fn in fns[:500]:
            files.add(os.path.join(dp, fn)[root_len:].replace(os.sep, "/"))
        if len(files) > 8000:
            break
    return files, (lambda name: read_safe(os.path.join(folder, *name.split("/")), base, 400000) if name in files else None), {}


def resolve_folder(owner, raw):
    """Existing folder inside the owner's base (customer home, or /www/wwwroot for the admin)."""
    base = base_of(owner)
    raw = str(raw or "").strip().replace("\\", "/")
    nb = os.path.normpath(base).replace("\\", "/")
    if raw.startswith("~/"):
        raw = raw[2:]
    if raw == nb or raw.startswith(nb + "/"):
        raw = raw[len(nb):]
    raw = raw.strip("/")
    check(raw and SUBPATH_RE.match(raw) and ".." not in raw.split("/"), f"Folder must be inside {base}")
    full = os.path.join(base, *raw.split("/"))
    check(under(full, base) and os.path.isdir(full), f"Folder not found: {full}")
    return full


def clean_source(d, owner):
    src = "folder" if d.get("source") == "folder" else "git"
    out = {"source": src, "repo": "", "branch": "", "key": None, "folder": ""}
    if src == "git":
        repo = str(d.get("repo") or "").strip()
        check(REPO_RE.match(repo) and not repo.startswith("-"), "Repository must be an https://, git@host:path or ssh:// URL")
        branch = str(d.get("branch") or "main").strip()
        check(BRANCH_RE.match(branch), "Invalid branch name")
        out.update(repo=repo, branch=branch)
        if d.get("key_id"):
            k = get_key(int(d["key_id"]))
            check((k["owner_id"] or 0) == (owner["id"] if owner else 0), "The deploy key belongs to another account")
            out["key"] = k
        elif repo.startswith(("git@", "ssh://")):
            raise PanelError("SSH repository URLs need a deploy key - generate one first, or use the https URL")
    else:
        out["folder"] = resolve_folder(owner, d.get("folder"))
    return out


def versions_meta():
    return {"php": sites.php_versions(),
            "node": [{"id": v["id"], "label": v["label"]} for v in runtimes.detect_versions("node")],
            "python": [{"id": v["id"], "label": v["label"]} for v in runtimes.detect_versions("python")],
            "ruby": [{"id": v["id"], "label": v["label"]} for v in runtimes.detect_versions("ruby")],
            "go": [{"id": v["id"], "label": v["label"]} for v in runtimes.detect_versions("go")],
            "dotnet": [{"id": v["id"], "label": v["label"]} for v in runtimes.detect_versions("dotnet")]}


@bp.get("/meta")
def meta():
    where, args = core.scope("s.owner_id")
    rows = query(f"SELECT s.id, s.domain, s.type, s.owner_id, COALESCE(r.id,0) AS recipe FROM sites s "
                 f"LEFT JOIN dev_recipes r ON r.site_id=s.id WHERE {where} ORDER BY s.domain", args)
    return ok({"frameworks": [{"key": k, "label": l, "kind": kind} for k, l, kind in FRAMEWORKS
                              if core.is_admin() or kind not in ("docker", "compose")],
               "presets": PRESET_KEYS, "versions": versions_meta(), "sites": rows, "admin": core.is_admin(),
               "git": DEMO or core.which("git"), "docker": DEMO or core.which("docker"),
               "base": "~" if not core.is_admin() else core.WWW_ROOT})


PRESET_KEYS = ["", "default", "laravel", "symfony", "codeigniter", "wordpress", "plain", "spa", "static", "drupal",
               "yii2", "cakephp", "slim", "lumen"]


@bp.post("/detect")
def detect_route():
    d = core.json_body(request)
    owner = core.owner_for_new(d)
    if d.get("site_id"):
        site = sites.get_site(int(d["site_id"]))
        owner = site_owner(site)
    src = clean_source(d, owner)
    if src["source"] == "git":
        files, read, head = probe_git(owner, src["repo"], src["branch"], src["key"])
    else:
        files, read, head = probe_folder(owner, src["folder"])
    fw, ctx = detect(files, read)
    ctx["read"] = read
    domain = str(d.get("domain") or "").strip().lower()
    if not core.is_admin() and FW[fw][1] in ("docker", "compose"):
        fw = "static"
    plan = make_plan(fw, ctx, domain)
    sample = sorted(files, key=lambda f: (f.count("/"), f))[:60]
    return ok({"framework": fw, "plan": plan, "files": sample, "count": len(files), "head": head,
               "versions": versions_meta()}, f"Detected {FW[fw][0]}")


@bp.post("/plan")
def plan_for():
    """Default plan for a framework picked by hand in the wizard."""
    d = core.json_body(request)
    fw = d.get("framework")
    check(fw in FW, "Unknown framework")
    check(core.is_admin() or FW[fw][1] not in ("docker", "compose"), "Docker deploys are for the administrator only")
    return ok(make_plan(fw, {"top": set(), "files": set(), "deps": {}, "pkg": {}}, str(d.get("domain") or "")))


# =========================================================================== plan validation
def one_line(v, what, n=1500):
    v = str(v or "").strip()
    check(len(v) <= n and not any(c in v for c in "\n\r\x00"), f"{what} must be a single line")
    return v


def clean_sub(v, what):
    v = str(v or "").strip().strip("/").replace("\\", "/")
    if not v:
        return ""
    check(SUBPATH_RE.match(v) and not any(x in (".", "..") for x in v.split("/")), f"{what}: use a relative folder like public or dist")
    return v


def valid_plan(raw, owner):
    p = dict(raw or {})
    fw = p.get("framework")
    check(fw in FW, "Choose a framework")
    kind = FW[fw][1]
    check(core.is_admin() or kind not in ("docker", "compose"), "Docker deploys are for the administrator only")
    out = {"framework": fw, "label": FW[fw][0], "kind": kind, "runtime": str(p.get("runtime") or "")}
    for k in ("install", "build", "start", "migrate"):
        out[k] = one_line(p.get(k), k.capitalize() + " command")
    out["docroot"] = clean_sub(p.get("docroot"), "Document root")
    out["shared"] = [clean_sub(x, "Shared path") for x in (p.get("shared") or [])][:10]
    out["shared"] = [x for x in out["shared"] if x]
    out["preset"] = p.get("preset") if p.get("preset") in PRESET_KEYS else ""
    h = str(p.get("health") or "/").strip()
    check(HEALTH_RE.match(h), "Health check path must start with /")
    out["health"] = h
    out["env"] = []
    keys = set()
    for it in (p.get("env") or [])[:100]:
        k, v = str((it or {}).get("key", "")).strip(), str((it or {}).get("value", ""))
        if not k:
            continue
        check(ENV_KEY_RE.match(k), f"Invalid variable name {k}")
        check(k not in keys, f"Duplicate variable {k}")
        check(len(v) <= 4096 and not any(c in v for c in "\n\r\x00"), f"{k} must be a single line")
        keys.add(k)
        out["env"].append({"key": k, "value": v})
    out["php"] = out["node"] = out["python"] = out["version"] = ""
    if kind == "php":
        php = str(p.get("php") or "")
        check(php in sites.php_versions(), "PHP version not installed - install it from the PHP manager / App Store")
        out["php"] = php
    if p.get("node") or (kind in ("static", "app") and out["runtime"] == "node"):
        out["node"] = runtimes.resolve_version("node", str(p.get("node") or p.get("version") or ""))["id"]
    if kind == "app":
        rt = out["runtime"]
        check(rt in ("node", "python", "ruby", "go", "dotnet"), "Unsupported runtime")
        ver = str(p.get("version") or p.get(rt) or "")
        out["version"] = runtimes.resolve_version(rt, ver)["id"]
        if rt == "node":
            out["node"] = out["version"]
        if rt == "python":
            out["python"] = out["version"]
        check(out["start"], "Enter the start command")
    if kind == "static" and out["runtime"] == "ruby":
        out["version"] = runtimes.resolve_version("ruby", str(p.get("version") or ""))["id"]
    if kind in ("docker", "compose"):
        try:
            cp = int(p.get("container_port") or 0)
        except (TypeError, ValueError):
            cp = 0
        check(kind == "compose" or 1 <= cp <= 65535, "Container port (EXPOSE) must be 1-65535")
        out["container_port"] = cp
        if kind == "compose":
            try:
                port = int(p.get("port") or 0)
            except (TypeError, ValueError):
                port = 0
            check(1024 <= port <= 65535, "Enter the host port your compose file publishes on 127.0.0.1")
            out["port"] = port
    return out


# =========================================================================== sites
def create_site_row(owner, domain, typ="static", php="", root=None, www=True):
    """Same as sites.create_site (plan limit, vhost test) without a request context."""
    check(not query("SELECT id FROM sites WHERE domain=?", (domain,), one=True), "A website with this domain already exists")
    core.check_limit("sites", owner)
    base = base_of(owner)
    aliases = f"www.{domain}" if www and not domain.startswith(("www.", "*.")) and domain.count(".") == 1 else ""
    site = {"domain": domain, "aliases": aliases, "root": root or os.path.join(base, domain), "type": typ, "php": php,
            "proxy_port": 0, "ssl": 0, "ssl_type": "", "force_https": 0, "enabled": 1, "note": "Deployed with Developer tools",
            "owner_id": owner["id"] if owner else 0}
    check(under(site["root"], base), "Invalid site folder")
    fresh = not os.path.isdir(site["root"])
    mkdir_as(owner, site["root"]) if owner else os.makedirs(site["root"], exist_ok=True)
    if not os.listdir(site["root"]) and typ != "proxy":
        core.write_file(os.path.join(site["root"], "index.html"), sites.DEFAULT_INDEX.format(d=domain, root=site["root"]))
    core.chown_owner(site["root"], owner)
    try:
        sites.write_conf(site)
    except Exception:
        if fresh:
            shutil.rmtree(site["root"], ignore_errors=True)
        raise
    sid = execute("INSERT INTO sites(domain,aliases,root,type,php,proxy_port,ssl,ssl_type,force_https,enabled,note,created,"
                  "owner_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (domain, aliases, site["root"], typ, php, 0, 0, "", 0, 1, site["note"], int(time.time()), site["owner_id"]))
    oplog("site_create", f"{domain} (developer tools)")
    return query("SELECT * FROM sites WHERE id=?", (sid,), one=True)


def set_site_mode(site, typ, php="", port=0):
    new = dict(site, type=typ, php=php if typ == "php" else "", proxy_port=port if typ == "proxy" else 0)
    sites.write_conf(new)
    execute("UPDATE sites SET type=?, php=?, proxy_port=? WHERE id=?", (new["type"], new["php"], new["proxy_port"], site["id"]))
    return new


def apply_docroot(site, preset, rundir, w=lambda _: None):
    """URL rewrite preset + run directory through siteext (when installed)."""
    try:
        from modules import siteext
    except ImportError:
        if rundir:
            w("Note: modules/siteext is missing - set the document root manually")
        return
    try:
        if preset:
            siteext.apply_rewrite(site["id"], preset, rundir)
        else:
            cfg = siteext.load_cfg(site["id"])
            cfg["rewrite"]["rundir"] = siteext.clean_rundir(site, rundir, create=False) if rundir else ""
            siteext.regenerate(site, cfg)
        w(f"Document root: {site['root']}/{rundir}" if rundir else f"Document root: {site['root']}")
    except Exception as e:  # noqa: BLE001
        w(f"Note: could not set the document root / rewrite preset: {e}")


def reload_php(site, w=lambda _: None):
    """Clear opcache / realpath cache after a release switch."""
    if site["type"] != "php" or not site.get("php"):
        return
    owner = site_owner(site)
    if owner:
        from modules.accounts import php_service
        unit = php_service(owner["username"], site["php"])
    else:
        unit = f"php{site['php']}-fpm"
    code, out = core.run(["systemctl", "reload", unit], timeout=60)
    w(f"Reloaded {unit}" if code == 0 else f"Note: reload of {unit} failed: {out[-200:]}")


# =========================================================================== recipes and deploys
def get_recipe(rid):
    r = core.own(query("SELECT * FROM dev_recipes WHERE id=?", (rid,), one=True), "Deployment")
    r["plan"] = jload(r["plan"])
    return r


def recipe_for_site(sid):
    r = query("SELECT * FROM dev_recipes WHERE site_id=?", (sid,), one=True)
    if r:
        r["plan"] = jload(r["plan"])
    return r


def site_root(site):
    return site["root"]


def releases_dir(site):
    return os.path.join(site_root(site), "releases")


def list_releases(site):
    d = releases_dir(site)
    if not os.path.isdir(d):
        return []
    return sorted([x for x in os.listdir(d) if REL_RE.match(x)], reverse=True)


def work_dir(site, recipe):
    """Folder that holds the application code right now."""
    if recipe and recipe["source"] == "git":
        cur = recipe.get("current")
        if cur and REL_RE.match(cur):
            return os.path.join(releases_dir(site), cur)
        return os.path.join(site_root(site), "current")
    if recipe and recipe["source"] == "folder" and recipe.get("folder"):
        return recipe["folder"]
    return site_root(site)


def env_file(site, recipe):
    if recipe and recipe["source"] == "git":
        return os.path.join(site_root(site), "shared", ".env")
    return os.path.join(work_dir(site, recipe), ".env")


def slug_for(domain):
    s = re.sub(r"[^a-z0-9]+", "-", domain.lower()).strip("-")[:24].strip("-")
    if not s or not s[0].isalpha():
        s = "s" + s[:23]
    return s


_locks = {}
_locks_guard = threading.Lock()


def recipe_lock(rid):
    with _locks_guard:
        return _locks.setdefault(rid, threading.Lock())


def demo_install(cmd):
    if "composer" in cmd:
        return ("Installing dependencies from lock file\nVerifying lock file contents can be installed on current platform.\n"
                "Package operations: 112 installs, 0 updates, 0 removals\n  - Downloading laravel/framework (v11.9.2)\n"
                "Generating optimized autoload files\n> @php artisan package:discover --ansi\n   INFO  Discovering packages.")
    if "pip" in cmd:
        return "Collecting Django==5.0.6\nInstalling collected packages: sqlparse, asgiref, Django, gunicorn\nSuccessfully installed Django-5.0.6 gunicorn-22.0.0"
    if "npm" in cmd or "pnpm" in cmd or "yarn" in cmd:
        return "added 387 packages, and audited 388 packages in 14s\n\n142 packages are looking for funding\nfound 0 vulnerabilities"
    if "bundle" in cmd:
        return "Fetching gem metadata from https://rubygems.org/.........\nBundle complete! 18 Gemfile dependencies, 92 gems now installed."
    return ""


def demo_build(cmd):
    if "artisan" in cmd and "run build" not in cmd:
        return "   INFO  Configuration cached successfully.\n   INFO  Routes cached successfully.\n   INFO  Blade templates cached successfully."
    if "next" in cmd or ("run build" in cmd and "artisan" not in cmd):
        return ("> build\n> next build\n\n  Creating an optimized production build ...\n  Compiled successfully\n"
                "  Generating static pages (8/8)\nRoute (app)                Size     First Load JS\n/ (Static)                 5.2 kB   92.4 kB")
    if "vite" in cmd or "run build" in cmd:
        return "vite v5.3.1 building for production...\n  142 modules transformed.\ndist/index.html  0.46 kB\ndist/assets/index-4f2a.js  143.21 kB\n  built in 2.41s"
    if "artisan" in cmd:
        return "   INFO  Configuration cached successfully.\n   INFO  Routes cached successfully.\n   INFO  Blade templates cached successfully."
    return ""


def start_deploy(recipe, via="manual", rollback_to=None):
    """Start a deploy task (or queue one if a deploy of this recipe is running). Returns (task_id, deploy_id)."""
    site = query("SELECT * FROM sites WHERE id=?", (recipe["site_id"],), one=True)
    check(site, "The website of this deployment no longer exists")
    owner = site_owner(site)
    lock = recipe_lock(recipe["id"])
    if not lock.acquire(blocking=False):
        execute("UPDATE dev_recipes SET queued=1 WHERE id=?", (recipe["id"],))
        return 0, 0
    rel = rollback_to or time.strftime("%Y%m%d%H%M%S")
    did = execute("INSERT INTO dev_deploys(recipe_id,site_id,owner_id,release,via,status,started) VALUES(?,?,?,?,?,?,?)",
                  (recipe["id"], site["id"], recipe["owner_id"], rel if recipe["source"] == "git" else "", via, "running",
                   int(time.time())))

    def job(w):
        status = "failed"
        try:
            if rollback_to:
                do_rollback(w, recipe, site, owner, rollback_to, did)
            elif recipe["source"] == "git":
                deploy_git(w, recipe, site, owner, rel, did)
            else:
                deploy_folder(w, recipe, site, owner, did)
            status = "success"
        finally:
            execute("UPDATE dev_deploys SET status=?, finished=? WHERE id=?", (status, int(time.time()), did))
            execute("UPDATE dev_recipes SET updated=? WHERE id=?", (int(time.time()), recipe["id"]))
            lock.release()
            again = query("SELECT queued FROM dev_recipes WHERE id=?", (recipe["id"],), one=True)
            if again and again["queued"]:
                execute("UPDATE dev_recipes SET queued=0 WHERE id=?", (recipe["id"],))
                w("A newer push arrived during this deploy - starting another deploy")
                try:
                    start_deploy(get_recipe_raw(recipe["id"]), "webhook")
                except Exception as e:  # noqa: BLE001
                    w(f"Could not start the queued deploy: {e}")

    title = ("Rollback " if rollback_to else "Deploy ") + site["domain"] + (f" to {rollback_to}" if rollback_to else "")
    try:
        tid = core.start_task(title, [job])
    except Exception:
        lock.release()
        raise
    admin_task_owner(tid, owner)
    execute("UPDATE dev_deploys SET task_id=? WHERE id=?", (tid, did))
    return tid, did


def get_recipe_raw(rid):
    r = query("SELECT * FROM dev_recipes WHERE id=?", (rid,), one=True)
    check(r, "Deployment not found")
    r["plan"] = jload(r["plan"])
    return r


def write_shared_env(owner, site, recipe, sh):
    """Create shared/.env from the plan on the first deploy (later edits happen in the Developer tab)."""
    path = env_file(site, recipe)
    if os.path.exists(path) or not recipe["plan"].get("env"):
        return
    write_as(owner, path, env_write("", recipe["plan"]["env"]), 0o640)
    sh.w(f"Wrote {path} ({len(recipe['plan']['env'])} variables)")


def link_shared(sh, recipe, site, rdir):
    """Move persistent folders to shared/ on the first deploy, then symlink them (and .env) into the release."""
    root = site_root(site)
    shared = os.path.join(root, "shared")
    cmds = [f"mkdir -p {q(shared)}"]
    plan = recipe["plan"]
    if plan.get("framework") == "laravel":
        cmds.append(f"mkdir -p {q(shared)}/storage/app/public {q(shared)}/storage/framework/cache/data "
                    f"{q(shared)}/storage/framework/sessions {q(shared)}/storage/framework/views {q(shared)}/storage/logs")
    for sp in plan.get("shared") or []:
        src, dst = os.path.join(rdir, *sp.split("/")), os.path.join(shared, *sp.split("/"))
        cmds.append(f"if [ ! -e {q(dst)} ]; then mkdir -p {q(os.path.dirname(dst))}; if [ -e {q(src)} ]; then cp -a {q(src)} {q(dst)}; "
                    f"elif [ {q(os.path.basename(sp))} = wp-config.php ]; then :; else mkdir -p {q(dst)}; fi; fi")
        cmds.append(f"if [ -e {q(dst)} ]; then rm -rf {q(src)} && mkdir -p {q(os.path.dirname(src))} && ln -sfn {q(dst)} {q(src)}; fi")
    cmds.append(f"if [ -f {q(shared)}/.env ]; then ln -sfn {q(shared)}/.env {q(rdir)}/.env; fi")
    sh(" && ".join(cmds), show="link shared files (.env" + "".join(", " + s for s in plan.get("shared") or []) + ")",
       demo="linked shared/.env" + "".join(f"\nlinked shared/{s}" for s in plan.get("shared") or []))


def run_build_steps(sh, plan, rdir, migrate):
    if plan.get("install"):
        sh(plan["install"], cwd=rdir, demo=demo_install(plan["install"]))
    if plan.get("build"):
        pre = "set -a; [ -f .env ] && . ./.env; set +a; " if plan.get("runtime") == "node" or plan.get("node") else ""
        sh(pre + plan["build"], show=plan["build"], cwd=rdir, demo=demo_build(plan["build"]))
    if migrate and plan.get("migrate"):
        sh(plan["migrate"], cwd=rdir, demo="   INFO  Running migrations.\n  2024_06_01_000000_create_orders_table ... 18ms DONE")


def switch_current(sh, site, rel):
    root = site_root(site)
    sh(f"ln -sfn releases/{rel} current.next && mv -Tf current.next current", cwd=root,
       show=f"ln -sfn releases/{rel} current (atomic)", demo=f"current -> releases/{rel}")


def prune_releases(sh, site, recipe, keep_extra=()):
    rels = list_releases(site)
    keep = max(2, int(recipe.get("keep") or 5))
    cur = query("SELECT current FROM dev_recipes WHERE id=?", (recipe["id"],), one=True)["current"]
    old = [r for r in rels[keep:] if r != cur and r not in keep_extra]
    if old:
        sh("rm -rf -- " + " ".join(q(f"releases/{r}") for r in old), cwd=site_root(site),
           show=f"remove {len(old)} old release(s)", demo=f"removed {len(old)} old release(s)")
        if DEMO:
            for r in old:
                shutil.rmtree(os.path.join(releases_dir(site), r), ignore_errors=True)


def deploy_git(w, recipe, site, owner, rel, did):
    plan = recipe["plan"]
    key = query("SELECT * FROM dev_keys WHERE id=?", (recipe["key_id"],), one=True) if recipe["key_id"] else None
    root = site_root(site)
    rdir = os.path.join(releases_dir(site), rel)
    hide = [e["value"] for e in plan.get("env") or [] if SECRET_HINT.search(e["key"])]
    sh = Sh(w, owner, plan, rdir, hide)
    w(f"Release {rel}: {recipe['repo']} ({recipe['branch']}) -> {site['domain']} [{plan.get('label')}]")
    if not owner and not DEMO:
        ensure_admin_dirs()
        core.run(["chown", "www-data:www-data", root])
    mkdir_as(owner, releases_dir(site))
    if DEMO:
        os.makedirs(rdir, exist_ok=True)
        core.write_file(os.path.join(rdir, "index.html"), f"<!doctype html><title>{site['domain']}</title><h1>Release {rel}</h1>")
        for sub in ("public", "dist", "build", "out", "_site"):
            core.write_file(os.path.join(rdir, sub, "index.html"), f"<h1>Release {rel}</h1>")
    sh(git_env_shell(owner, key) + f"git clone --quiet --depth 1 --single-branch --branch {q(recipe['branch'])} -- "
       f"{q(recipe['repo'])} {q(rdir)} && git -C {q(rdir)} log -1 --format='commit %h: %s'",
       show=f"git clone --depth 1 --branch {recipe['branch']} {re.sub(r'//[^@/]+@', '//***@', recipe['repo'])} releases/{rel}",
       cwd=root, demo="commit 3f9a2c1: Update landing page copy")
    if not DEMO:
        code, out = core.run(priv_argv(owner) + ["git", "-C", rdir, "log", "-1", "--format=%h%x09%s"], timeout=30)
        if code == 0 and "\t" in out:
            sha, msg = out.split("\t", 1)
            execute("UPDATE dev_deploys SET commit_sha=?, message=? WHERE id=?", (sha[:40], msg[:200], did))
    else:
        execute("UPDATE dev_deploys SET commit_sha=?, message=? WHERE id=?", (secrets.token_hex(4)[:7], "Update landing page copy", did))
    write_shared_env(owner, site, recipe, sh)
    link_shared(sh, recipe, site, rdir)
    try:
        if plan["kind"] in ("docker", "compose"):
            activate_docker(sh, recipe, site, rel, rdir, recipe.get("migrate"))
        else:
            run_build_steps(sh, plan, rdir, recipe.get("migrate") and plan["kind"] != "app")
            if plan["kind"] == "app":
                if recipe.get("migrate") and plan.get("migrate"):
                    sh(plan["migrate"], cwd=rdir, demo="Operations to perform:\n  Apply all migrations: admin, auth, polls\nRunning migrations:\n  No migrations to apply.")
                activate_app(sh, recipe, site, rel, rdir)
            else:
                if plan.get("docroot") and not DEMO:
                    check(os.path.isdir(os.path.join(rdir, *plan["docroot"].split("/"))),
                          f"Document root / build output '{plan['docroot']}' was not found in the release")
                switch_current(sh, site, rel)
                execute("UPDATE dev_recipes SET current=? WHERE id=?", (rel, recipe["id"]))
                activate_web(sh, recipe, site, plan, f"current/{plan['docroot']}" if plan.get("docroot") else "current")
    except Exception:
        live = query("SELECT current FROM dev_recipes WHERE id=?", (recipe["id"],), one=True)["current"]
        if live != rel:
            w(f"Deploy failed - release {rel} is discarded, the live site keeps running {live or 'the previous files'}")
            if DEMO:
                shutil.rmtree(rdir, ignore_errors=True)
            else:
                core.run(priv_argv(owner) + ["rm", "-rf", "--", rdir], timeout=300)
        raise
    prune_releases(sh, site, recipe)
    w(f"Live: release {rel}")


def activate_web(sh, recipe, site, plan, rundir):
    site = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
    if plan["kind"] == "php":
        if site["type"] != "php" or site["php"] != plan["php"]:
            site = set_site_mode(site, "php", plan["php"])
            sh.w(f"Website type: PHP {plan['php']}")
    elif site["type"] != "static":
        site = set_site_mode(site, "static")
        sh.w("Website type: static")
    apply_docroot(site, plan.get("preset"), rundir, sh.w)
    reload_php(site, sh.w)
    stop_slots(recipe, sh.w)


def stop_slots(recipe, w):
    for col in ("app_a", "app_b"):
        a = query("SELECT * FROM runtime_apps WHERE id=?", (recipe.get(col) or 0,), one=True)
        if a and a["state"] == "running":
            runtimes.systemctl("stop", runtimes.unit_name(a))
            runtimes.systemctl("disable", runtimes.unit_name(a))
            execute("UPDATE runtime_apps SET state='stopped', enabled=0 WHERE id=?", (a["id"],))
            w(f"Stopped app {a['name']} (no longer needed)")


# ----- blue/green app processes
def pick_ports(n, exclude=()):
    used = {r["port"] for r in query("SELECT port FROM runtime_apps")}
    used |= {r["proxy_port"] for r in query("SELECT proxy_port FROM sites WHERE type='proxy'")}
    for r in query("SELECT plan FROM dev_recipes"):
        pl = jload(r["plan"])
        used |= {pl.get("port_a"), pl.get("port_b")}
    used |= set(exclude)
    out = []
    for p in range(runtimes.PORT_MIN, runtimes.PORT_MAX + 1):
        if p not in used and not runtimes.port_in_use(p):
            out.append(p)
            if len(out) == n:
                return out
    raise PanelError("No free ports left in 3000-3999")


def ensure_slots(recipe, site, owner, rdir):
    """Two runtime apps (blue/green) for this site, created through runtimes.py helpers."""
    plan = recipe["plan"]
    apps = [query("SELECT * FROM runtime_apps WHERE id=?", (recipe.get(c) or 0,), one=True) for c in ("app_a", "app_b")]
    if all(apps):
        return apps
    if owner:
        n = query("SELECT COUNT(*) n FROM runtime_apps WHERE owner_id=?", (owner["id"],), one=True)["n"]
        check(n + sum(1 for a in apps if not a) <= runtimes.MAX_APPS_PER_CUSTOMER,
              f"Blue/green deploys need 2 app slots; your account can run {runtimes.MAX_APPS_PER_CUSTOMER} apps")
    slug = slug_for(site["domain"])
    ports = pick_ports(2)
    env = json.dumps(app_env(plan))
    out = []
    for i, (col, sfx) in enumerate((("app_a", "blue"), ("app_b", "green"))):
        if apps[i]:
            out.append(apps[i])
            continue
        name = f"{slug}-{sfx}"
        while query("SELECT id FROM runtime_apps WHERE name=?", (name,), one=True):
            name = f"{slug[:18]}-{secrets.token_hex(2)}-{sfx[0]}"
        app = {"id": 0, "name": name, "runtime": plan["runtime"], "version": plan["version"], "root": rdir,
               "command": plan["start"], "port": ports[i], "env": env, "mode": "production",
               "owner_id": owner["id"] if owner else 0, "state": "stopped", "enabled": 0, "created": int(time.time()),
               "site_id": 0}
        app["id"] = execute("INSERT INTO runtime_apps(name,runtime,version,root,command,port,env,mode,site_id,state,enabled,"
                            "owner_id,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (name, app["runtime"], app["version"], rdir, app["command"], app["port"], env, "production", 0,
                             "stopped", 0, app["owner_id"], app["created"]))
        execute(f"UPDATE dev_recipes SET {col}=? WHERE id=?", (app["id"], recipe["id"]))
        recipe[col] = app["id"]
        oplog("app_create", f"{name} ({app['runtime']}) :{app['port']} (deploy slot)")
        out.append(app)
    return out


def app_env(plan):
    items = []
    for e in plan.get("env") or []:
        if runtimes.ENV_KEY_RE.match(e["key"]) and e["key"].upper() not in runtimes.RESERVED_ENV:
            items.append({"key": e["key"], "value": e["value"]})
    return items


def live_env(site, recipe):
    """Variables for the app process: the current .env (edited in the Developer tab), else the plan's."""
    items = read_env_items(site, recipe)
    return app_env({"env": items} if items else recipe["plan"])


def wait_healthy(port, path, host, w, timeout=90):
    if DEMO:
        w(f"Health check http://127.0.0.1:{port}{path} -> 200 OK")
        return True
    deadline, last = time.time() + timeout, ""
    while time.time() < deadline:
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", path, headers={"Host": host, "User-Agent": "EclatPanel-Deploy/1.0"})
            st = c.getresponse().status
            c.close()
            if st < 500:
                w(f"Health check http://127.0.0.1:{port}{path} -> {st}")
                return True
            last = f"HTTP {st}"
        except OSError as e:
            last = str(e)
        time.sleep(1.5)
    w(f"Health check failed after {timeout}s: {last}")
    return False


def activate_app(sh, recipe, site, rel, rdir, rollback=False):
    plan = recipe["plan"]
    owner = site_owner(site)
    a, b = ensure_slots(recipe, site, owner, rdir)
    cur_slot = recipe.get("slot") or ""
    live, idle = (a, b) if cur_slot == "a" else (b, a) if cur_slot == "b" else (None, a)
    new_slot = "a" if idle["id"] == a["id"] else "b"
    idle = dict(idle, root=rdir, command=plan["start"], version=plan["version"], runtime=plan["runtime"],
                env=json.dumps(live_env(site, recipe)), mode="production")
    sh.w(f"Starting release {rel} on idle slot {idle['name']} (port {idle['port']})")
    if not DEMO:
        mkdir_as(owner, os.path.join(rdir, "logs"))
    runtimes.write_unit(idle)
    execute("UPDATE runtime_apps SET root=?, command=?, version=?, runtime=?, env=? WHERE id=?",
            (rdir, idle["command"], idle["version"], idle["runtime"], idle["env"], idle["id"]))
    runtimes.systemctl("enable", runtimes.unit_name(idle))
    try:
        runtimes.set_state(idle, "restart")
        healthy = wait_healthy(idle["port"], plan.get("health") or "/", site["domain"], sh.w)
    except PanelError as e:
        sh.w(str(e))
        healthy = False
    execute("UPDATE runtime_apps SET enabled=1 WHERE id=?", (idle["id"],))
    if not healthy:
        log = os.path.join(rdir, "logs", "app.log")
        sh.w("--- last lines of the app log ---\n" + tail_safe(log, base_of(owner), 25))
        runtimes.systemctl("stop", runtimes.unit_name(idle))
        runtimes.systemctl("disable", runtimes.unit_name(idle))
        execute("UPDATE runtime_apps SET state='stopped', enabled=0 WHERE id=?", (idle["id"],))
        raise PanelError("The new release did not become healthy; traffic stays on the current release")
    site = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
    set_site_mode(site, "proxy", port=idle["port"])
    execute("UPDATE runtime_apps SET site_id=0 WHERE id IN (?,?)", (a["id"], b["id"]))
    execute("UPDATE runtime_apps SET site_id=? WHERE id=?", (site["id"], idle["id"]))
    sh.w(f"Traffic switched: {site['domain']} -> 127.0.0.1:{idle['port']} (nginx graceful reload)")
    execute("UPDATE dev_recipes SET slot=?, current=? WHERE id=?", (new_slot, rel, recipe["id"]))
    recipe.update(slot=new_slot, current=rel)
    if not DEMO and os.path.isdir(site_root(site)):
        switch_current(sh, site, rel)
    if live:
        time.sleep(0 if DEMO else 3)   # let in-flight requests on the old slot finish
        runtimes.systemctl("stop", runtimes.unit_name(live))
        runtimes.systemctl("disable", runtimes.unit_name(live))
        execute("UPDATE runtime_apps SET state='stopped', enabled=0 WHERE id=?", (live["id"],))
        sh.w(f"Stopped previous slot {live['name']}")


# ----- docker (admin only)
def activate_docker(sh, recipe, site, rel, rdir, migrate):
    plan = recipe["plan"]
    check(DEMO or core.which("docker"), "Docker is not installed (App Store > Docker)")
    slug = "eclat-" + slug_for(site["domain"])
    envf = os.path.join(site_root(site), "shared", ".env")
    if plan["kind"] == "compose":
        sh(f"docker compose -p {q(slug)} up -d --build --remove-orphans", cwd=rdir, root=True,
           demo=f" Container {slug}-web-1  Started")
        if not wait_healthy(plan["port"], plan.get("health") or "/", site["domain"], sh.w):
            raise PanelError("The compose project did not answer on the configured port")
        site = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
        set_site_mode(site, "proxy", port=plan["port"])
        execute("UPDATE dev_recipes SET current=?, slot='a' WHERE id=?", (rel, recipe["id"]))
        switch_current(sh, site, rel)
        return
    pl = dict(plan)
    if not pl.get("port_a"):
        pl["port_a"], pl["port_b"] = pick_ports(2)
        execute("UPDATE dev_recipes SET plan=? WHERE id=?", (json.dumps(pl), recipe["id"]))
        recipe["plan"] = pl
    cur = recipe.get("slot") or ""
    new = "b" if cur == "a" else "a"
    port = pl["port_" + new]
    image = f"{slug}:{rel}"
    name_new, name_old = f"{slug}-{new}", f"{slug}-{cur}" if cur else ""
    sh(f"docker build --pull -t {q(image)} .", cwd=rdir, root=True, demo="Step 1/9 : FROM node:20-alpine\n...\nSuccessfully tagged " + image)
    envarg = f"--env-file {q(envf)} " if DEMO or os.path.isfile(envf) else ""
    sh(f"docker rm -f {q(name_new)} >/dev/null 2>&1; docker run -d --name {q(name_new)} --restart unless-stopped "
       f"-p 127.0.0.1:{int(port)}:{int(pl['container_port'])} {envarg}{q(image)}", root=True, demo=secrets.token_hex(32))
    if not wait_healthy(port, plan.get("health") or "/", site["domain"], sh.w):
        sh(f"docker logs --tail 30 {q(name_new)}; docker rm -f {q(name_new)}", root=True, ok_fail=True)
        raise PanelError("The new container did not become healthy; traffic stays on the current release")
    site = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
    set_site_mode(site, "proxy", port=port)
    sh.w(f"Traffic switched to container {name_new} (127.0.0.1:{port})")
    execute("UPDATE dev_recipes SET slot=?, current=? WHERE id=?", (new, rel, recipe["id"]))
    switch_current(sh, site, rel)
    if name_old:
        time.sleep(0 if DEMO else 3)
        sh(f"docker rm -f {q(name_old)}", root=True, ok_fail=True, demo=name_old)


def deploy_folder(w, recipe, site, owner, did):
    """Folder source: install/build in place, then (re)start. No releases, so no rollback."""
    plan = recipe["plan"]
    folder = recipe["folder"]
    hide = [e["value"] for e in plan.get("env") or [] if SECRET_HINT.search(e["key"])]
    sh = Sh(w, owner, plan, folder, hide)
    w(f"Deploy {folder} -> {site['domain']} [{plan.get('label')}]")
    if not os.path.exists(os.path.join(folder, ".env")) and plan.get("env"):
        write_as(owner, os.path.join(folder, ".env"), env_write("", plan["env"]), 0o640)
        w("Wrote .env")
    if plan["kind"] in ("docker", "compose"):
        rel = time.strftime("%Y%m%d%H%M%S")
        activate_docker(sh, recipe, site, rel, folder, recipe.get("migrate"))
        return
    run_build_steps(sh, plan, folder, recipe.get("migrate"))
    if plan["kind"] == "app":
        owner_ = site_owner(site)
        a, _b = ensure_slots(recipe, site, owner_, folder)
        a = dict(a, root=folder, command=plan["start"], version=plan["version"], env=json.dumps(live_env(site, recipe)))
        runtimes.write_unit(a)
        execute("UPDATE runtime_apps SET root=?, command=?, version=?, env=? WHERE id=?", (folder, a["command"], a["version"], a["env"], a["id"]))
        runtimes.systemctl("enable", runtimes.unit_name(a))
        runtimes.set_state(a, "restart")
        execute("UPDATE runtime_apps SET enabled=1 WHERE id=?", (a["id"],))
        if not wait_healthy(a["port"], plan.get("health") or "/", site["domain"], w):
            raise PanelError("The app did not answer the health check - see its log in Applications")
        s = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
        set_site_mode(s, "proxy", port=a["port"])
        execute("UPDATE runtime_apps SET site_id=? WHERE id=?", (site["id"], a["id"]))
        execute("UPDATE dev_recipes SET slot='a' WHERE id=?", (recipe["id"],))
        w(f"{site['domain']} -> 127.0.0.1:{a['port']}")
        return
    s = query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True)
    rel_root = os.path.relpath(folder, s["root"]).replace("\\", "/")
    check(not rel_root.startswith(".."), "The folder must be the website folder or inside it")
    rundir = "/".join(x for x in (("" if rel_root == "." else rel_root), plan.get("docroot") or "") if x)
    activate_web(sh, recipe, s, plan, rundir)


def do_rollback(w, recipe, site, owner, rel, did):
    plan = recipe["plan"]
    rdir = os.path.join(releases_dir(site), rel)
    check(os.path.isdir(rdir), f"Release {rel} no longer exists")
    sh = Sh(w, owner, plan, rdir)
    old = query("SELECT commit_sha, message FROM dev_deploys WHERE release=? AND recipe_id=? AND status='success' "
                "ORDER BY id LIMIT 1", (rel, recipe["id"]), one=True)
    if old:
        execute("UPDATE dev_deploys SET commit_sha=?, message=? WHERE id=?", (old["commit_sha"], "Rollback: " + (old["message"] or ""), did))
    w(f"Rolling back {site['domain']} to release {rel}")
    if plan["kind"] == "app":
        activate_app(sh, recipe, site, rel, rdir, rollback=True)
    elif plan["kind"] == "docker":
        recipe2 = dict(recipe)
        cur = recipe.get("slot") or ""
        new = "b" if cur == "a" else "a"
        slug = "eclat-" + slug_for(site["domain"])
        pl = recipe["plan"]
        port = pl["port_" + new]
        envf = os.path.join(site_root(site), "shared", ".env")
        envarg = f"--env-file {q(envf)} " if DEMO or os.path.isfile(envf) else ""
        sh(f"docker image inspect {q(slug + ':' + rel)} >/dev/null 2>&1 || docker build -t {q(slug + ':' + rel)} .", cwd=rdir, root=True)
        sh(f"docker rm -f {q(slug + '-' + new)} >/dev/null 2>&1; docker run -d --name {q(slug + '-' + new)} --restart unless-stopped "
           f"-p 127.0.0.1:{int(port)}:{int(pl['container_port'])} {envarg}{q(slug + ':' + rel)}", root=True)
        check(wait_healthy(port, pl.get("health") or "/", site["domain"], w), "Rollback container is not healthy")
        set_site_mode(query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True), "proxy", port=port)
        execute("UPDATE dev_recipes SET slot=?, current=? WHERE id=?", (new, rel, recipe2["id"]))
        switch_current(sh, site, rel)
        if cur:
            sh(f"docker rm -f {q(slug + '-' + cur)}", root=True, ok_fail=True)
    elif plan["kind"] == "compose":
        sh(f"docker compose -p {q('eclat-' + slug_for(site['domain']))} up -d --build --remove-orphans", cwd=rdir, root=True)
        execute("UPDATE dev_recipes SET current=? WHERE id=?", (rel, recipe["id"]))
        switch_current(sh, site, rel)
    else:
        switch_current(sh, site, rel)
        execute("UPDATE dev_recipes SET current=? WHERE id=?", (rel, recipe["id"]))
        reload_php(query("SELECT * FROM sites WHERE id=?", (site["id"],), one=True), w)
    w(f"Live: release {rel}")


# ----- routes
def recipe_view(r, site=None):
    site = site or query("SELECT * FROM sites WHERE id=?", (r["site_id"],), one=True) or {}
    last = query("SELECT * FROM dev_deploys WHERE recipe_id=? ORDER BY id DESC LIMIT 1", (r["id"],), one=True)
    plan = r["plan"] if isinstance(r["plan"], dict) else jload(r["plan"])
    return {"id": r["id"], "site_id": r["site_id"], "domain": site.get("domain", ""), "source": r["source"],
            "repo": re.sub(r"//[^@/]+@", "//***@", r["repo"] or ""), "branch": r["branch"], "folder": r["folder"],
            "key_id": r["key_id"], "framework": r["framework"], "label": plan.get("label", r["framework"]),
            "kind": plan.get("kind"), "plan": plan, "current": r["current"], "slot": r["slot"], "auto": r["auto"],
            "migrate": r["migrate"], "keep": r["keep"], "owner_id": r["owner_id"], "created": r["created"],
            "updated": r["updated"], "last": last, "webhook": f"/hook/deploy/{r['id']}",
            "apps": [x for x in (r.get("app_a"), r.get("app_b")) if x]}


@bp.get("/deploy/")
def list_recipes():
    where, args = core.scope("r.owner_id")
    rows = query(f"SELECT r.* FROM dev_recipes r WHERE {where} ORDER BY r.updated DESC", args)
    for r in rows:
        r["plan"] = jload(r["plan"])
    return ok([recipe_view(r) for r in rows])


@bp.post("/deploy/")
def create_recipe():
    d = core.json_body(request)
    target = d.get("target") or "new"
    if target == "site":
        site = sites.get_site(int(d.get("site_id") or 0))
        owner = site_owner(site)
        check(not recipe_for_site(site["id"]), "This website already has a deployment - redeploy it from its Developer tab")
    else:
        owner = core.owner_for_new(d)
        site = None
    src = clean_source(d, owner)
    plan = valid_plan(d.get("plan"), owner)
    if src["source"] == "git" and not DEMO:
        check(core.which("git"), "Git is not installed on the server (App Store > Git)")
    if plan["kind"] in ("docker", "compose"):
        core.admin_only()
    if plan["kind"] == "app" and owner:
        n = query("SELECT COUNT(*) n FROM runtime_apps WHERE owner_id=?", (owner["id"],), one=True)["n"]
        check(n + 2 <= runtimes.MAX_APPS_PER_CUSTOMER,
              f"App deployments use 2 application slots (blue/green); this account has {runtimes.MAX_APPS_PER_CUSTOMER - n} "
              f"of {runtimes.MAX_APPS_PER_CUSTOMER} free. Remove an app in Applications first.")
    db_info = None
    if target != "site":
        domain = core.clean_domain(d.get("domain"))
        check(not domain.startswith("*."), "Wildcard domains cannot be deployed to")
        if src["source"] == "git":
            core.check_feature("allow_git", owner, "Git deploy")
        site = create_site_row(owner, domain, "static", root=None, www=bool(d.get("www", True)))
    else:
        if src["source"] == "git":
            core.check_feature("allow_git", owner, "Git deploy")
    if src["source"] == "folder":
        check(under(src["folder"], site["root"], equal=True) or under(site["root"], src["folder"], equal=True) or plan["kind"] in ("app", "docker", "compose"),
              "For PHP / static sites the folder must be the website folder or inside it")
    if d.get("create_db"):
        from modules.databases import create_database
        name = re.sub(r"[^a-z0-9_]", "_", site["domain"].split(".")[0].lower())[:12] + "_" + secrets.token_hex(2)
        db_info = create_database(name, name, core.gen_password(20), "localhost", f"deploy {site['domain']}", owner)
        dbenv = {"DB_CONNECTION": "mysql", "DB_HOST": "127.0.0.1", "DB_PORT": "3306", "DB_DATABASE": db_info["name"],
                 "DB_USERNAME": db_info["username"], "DB_PASSWORD": db_info["password"],
                 "DATABASE_URL": f"mysql://{db_info['username']}:{db_info['password']}@127.0.0.1:3306/{db_info['name']}"}
        have = {e["key"] for e in plan["env"]}
        plan["env"] += [{"key": k, "value": v} for k, v in dbenv.items() if k not in have]
    secret = secrets.token_hex(20)
    rid = execute("INSERT INTO dev_recipes(site_id,owner_id,source,repo,branch,key_id,folder,framework,plan,secret,keep,"
                  "auto,migrate,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (site["id"], site["owner_id"], src["source"], src["repo"], src["branch"],
                   src["key"]["id"] if src["key"] else 0, src["folder"], plan["framework"], json.dumps(plan), secret,
                   max(2, min(int(d.get("keep") or 5), 20)), 1 if d.get("auto", True) else 0,
                   1 if d.get("migrate") else 0, int(time.time()), int(time.time())))
    oplog("deploy_create", f"{site['domain']} {plan['framework']} ({src['source']})")
    tid, did = start_deploy(get_recipe_raw(rid), "initial")
    return ok({"id": rid, "site_id": site["id"], "task": tid, "deploy": did, "secret": secret, "db": db_info,
               "webhook": f"/hook/deploy/{rid}"}, "Deployment started")


@bp.get("/deploy/<int:rid>")
def recipe_detail(rid):
    r = get_recipe(rid)
    site = query("SELECT * FROM sites WHERE id=?", (r["site_id"],), one=True) or {}
    v = recipe_view(r, site)
    v["secret"] = r["secret"]
    v["history"] = query("SELECT * FROM dev_deploys WHERE recipe_id=? ORDER BY id DESC LIMIT 30", (rid,))
    rels = list_releases(site) if site else []
    v["releases"] = rels
    for h in v["history"]:
        h["available"] = bool(h["release"]) and h["release"] in rels and h["status"] == "success"
    v["versions"] = versions_meta()
    return ok(v)


@bp.post("/deploy/<int:rid>/redeploy")
def redeploy(rid):
    r = get_recipe(rid)
    if "migrate" in core.json_body(request):
        execute("UPDATE dev_recipes SET migrate=? WHERE id=?", (1 if core.json_body(request).get("migrate") else 0, rid))
        r = get_recipe(rid)
    tid, did = start_deploy(r, "manual")
    oplog("deploy_run", str(rid))
    return ok({"task": tid, "deploy": did}, "Deploy started" if tid else "A deploy is running - another one is queued")


@bp.post("/deploy/<int:rid>/rollback")
def rollback(rid):
    r = get_recipe(rid)
    check(r["source"] == "git", "Rollback needs a git (release based) deployment")
    rel = str(core.json_body(request).get("release") or "")
    site = query("SELECT * FROM sites WHERE id=?", (r["site_id"],), one=True)
    if not rel:   # previous successful release
        rels = [x["release"] for x in query("SELECT release FROM dev_deploys WHERE recipe_id=? AND status='success' AND release<>? "
                                            "ORDER BY id DESC", (rid, r["current"] or ""))]
        rel = next((x for x in rels if x in list_releases(site)), "")
        check(rel, "There is no previous release to roll back to")
    check(REL_RE.match(rel) and rel in list_releases(site), "Release not found")
    check(rel != r["current"], "That release is already live")
    tid, did = start_deploy(r, "rollback", rollback_to=rel)
    check(tid, "A deploy is running - try again when it has finished")
    oplog("deploy_rollback", f"{rid} -> {rel}")
    return ok({"task": tid, "deploy": did, "release": rel}, f"Rolling back to {rel}")


@bp.post("/deploy/<int:rid>/update")
def update_recipe(rid):
    r = get_recipe(rid)
    d = core.json_body(request)
    site = query("SELECT * FROM sites WHERE id=?", (r["site_id"],), one=True)
    owner = site_owner(site)
    plan = r["plan"]
    if "plan" in d:
        newp = valid_plan(dict(plan, **(d.get("plan") or {})), owner)
        for k in ("port_a", "port_b"):
            if plan.get(k):
                newp[k] = plan[k]
        plan = newp
    if r["source"] == "git" and ("repo" in d or "branch" in d or "key_id" in d):
        src = clean_source({"source": "git", "repo": d.get("repo") or r["repo"], "branch": d.get("branch") or r["branch"],
                            "key_id": d.get("key_id", r["key_id"])}, owner)
        execute("UPDATE dev_recipes SET repo=?, branch=?, key_id=? WHERE id=?",
                (src["repo"], src["branch"], src["key"]["id"] if src["key"] else 0, rid))
    keep = max(2, min(int(d.get("keep") or r["keep"] or 5), 20))
    execute("UPDATE dev_recipes SET plan=?, framework=?, keep=?, auto=?, migrate=?, updated=? WHERE id=?",
            (json.dumps(plan), plan["framework"], keep, 1 if d.get("auto", r["auto"]) else 0,
             1 if d.get("migrate", r["migrate"]) else 0, int(time.time()), rid))
    oplog("deploy_update", str(rid))
    return ok(msg="Saved - redeploy to apply build changes")


@bp.post("/deploy/<int:rid>/secret")
def rotate_secret(rid):
    get_recipe(rid)
    s = secrets.token_hex(20)
    execute("UPDATE dev_recipes SET secret=? WHERE id=?", (s, rid))
    return ok({"secret": s}, "New webhook secret - update it in GitHub / GitLab")


@bp.post("/deploy/<int:rid>/delete")
def delete_recipe(rid):
    r = get_recipe(rid)
    check(not recipe_lock(rid).locked(), "A deploy is running")
    for col in ("app_a", "app_b"):
        a = query("SELECT * FROM runtime_apps WHERE id=?", (r.get(col) or 0,), one=True)
        if a and a["id"] and not (r["slot"] == ("a" if col == "app_a" else "b")):
            runtimes.remove_app(a, False)
    execute("DELETE FROM dev_recipes WHERE id=?", (rid,))
    oplog("deploy_delete", str(rid))
    return ok(msg="Deployment removed. The website and the live release keep running.")


@bp.get("/deploy/<int:rid>/log/<int:did>")
def deploy_log(rid, did):
    get_recipe(rid)
    dep = query("SELECT * FROM dev_deploys WHERE id=? AND recipe_id=?", (did, rid), one=True)
    check(dep, "Deploy not found")
    return ok({"status": dep["status"], "log": core.tail(os.path.join(core.TASK_LOG_DIR, f"{dep['task_id']}.log"), 600)})


# ----- webhook (public: /hook/ is excluded from the login guard in app.py)
def _sig_ok(secret, body):
    gh = request.headers.get("X-Hub-Signature-256", "")
    if gh.startswith("sha256="):
        return hmac.compare_digest(gh[7:], hmac.new(secret.encode(), body, hashlib.sha256).hexdigest())
    gitea = request.headers.get("X-Gitea-Signature") or request.headers.get("X-Gogs-Signature") or ""
    if gitea:
        return hmac.compare_digest(gitea, hmac.new(secret.encode(), body, hashlib.sha256).hexdigest())
    gl = request.headers.get("X-Gitlab-Token")
    if gl is not None:
        return hmac.compare_digest(gl, secret)
    tok = request.args.get("token") or request.headers.get("X-Eclat-Token") or ""
    return bool(tok) and hmac.compare_digest(tok, secret)


_hook_hits = {}


def _hook_rate(key, n=30, per=60):
    now = time.time()
    dq = _hook_hits.setdefault(key, deque())
    while dq and now - dq[0] > per:
        dq.popleft()
    if len(dq) >= n:
        return False
    dq.append(now)
    if len(_hook_hits) > 5000:
        _hook_hits.clear()
    return True


@hook_bp.route("/hook/deploy/<int:rid>", methods=["POST"])
def deploy_webhook(rid):
    if not _hook_rate(f"deploy:{rid}", 20) or not _hook_rate("ip:" + (request.remote_addr or ""), 120):
        return jsonify({"ok": False, "msg": "rate limited"}), 429
    if (request.content_length or 0) > 5 * 1024 * 1024:
        return jsonify({"ok": False, "msg": "payload too large"}), 413
    r = query("SELECT * FROM dev_recipes WHERE id=?", (rid,), one=True)
    body = request.get_data(cache=True) or b""
    if not r or not _sig_ok(r["secret"], body):
        return jsonify({"ok": False, "msg": "invalid signature"}), 403
    ev = request.headers.get("X-GitHub-Event") or request.headers.get("X-Gitlab-Event") or request.headers.get("X-Gitea-Event") or ""
    if ev == "ping":
        return jsonify({"ok": True, "msg": "pong"})
    if not r["auto"]:
        return jsonify({"ok": True, "msg": "auto deploy is off for this site"}), 202
    payload = jload(body.decode("utf-8", errors="replace"))
    ref = payload.get("ref") or ""
    if ref and r["branch"] and ref not in (f"refs/heads/{r['branch']}", r["branch"]):
        return jsonify({"ok": True, "msg": f"ignored push to {ref}"}), 202
    r["plan"] = jload(r["plan"])
    try:
        tid, did = start_deploy(r, "webhook")
    except PanelError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400
    core.log.info("deploy webhook %s -> task %s", rid, tid)
    return jsonify({"ok": True, "msg": "deploy started" if tid else "deploy queued", "task": tid}), 202


# =========================================================================== .env editor
ENV_LINE = re.compile(r"^\s*(export\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*=\s*(.*)$")


def env_unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        inner = v[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\") if v[0] == '"' else inner
    return re.sub(r"\s+#.*$", "", v)


def env_quote(v):
    if v == "" or re.match(r"^[A-Za-z0-9_./:@+,=-]+$", v):
        return v
    if "$" in v and "'" not in v:
        return "'" + v + "'"
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def env_parse(text):
    items = []
    for line in (text or "").splitlines():
        m = ENV_LINE.match(line)
        if m:
            items.append({"key": m.group(2), "value": env_unquote(m.group(3))})
    return items


def env_write(existing, items):
    """Rewrite a .env keeping comments and order: changed keys in place, removed keys dropped, new keys appended."""
    want = {i["key"]: i["value"] for i in items}
    out, seen = [], set()
    for line in (existing or "").splitlines():
        m = ENV_LINE.match(line)
        if not m:
            out.append(line)
            continue
        k = m.group(2)
        if k not in want or k in seen:
            continue
        seen.add(k)
        out.append(f"{m.group(1) or ''}{k}={env_quote(want[k])}")
    for i in items:
        if i["key"] not in seen:
            out.append(f"{i['key']}={env_quote(i['value'])}")
            seen.add(i["key"])
    return "\n".join(out).rstrip("\n") + "\n"


def read_env_items(site, recipe):
    owner = site_owner(site)
    path = env_file(site, recipe)
    txt = read_safe(path, base_of(owner))
    return env_parse(txt) if txt else []


def mask(v):
    if not v:
        return ""
    if len(v) <= 4:
        return "****"
    return v[:2] + "*" * min(12, len(v) - 4) + v[-2:]


@bp.get("/site/<int:sid>/env")
def env_get(sid):
    site = sites.get_site(sid)
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    path = env_file(site, recipe)
    txt = read_safe(path, base_of(owner))
    if txt is None and DEMO:
        txt = ("APP_NAME=Shop\nAPP_ENV=production\nAPP_KEY=base64:7d2Pq0b1wJ1t1r8y8i4hY2V4cGxlX2tleV9mb3JfZGVtbw==\n"
               "APP_DEBUG=false\nAPP_URL=https://" + site["domain"] + "\n\nDB_CONNECTION=mysql\nDB_HOST=127.0.0.1\n"
               "DB_DATABASE=shop\nDB_USERNAME=shop\nDB_PASSWORD=Xr8vT2qLm9Pz\nMAIL_MAILER=smtp\nSTRIPE_SECRET=sk_live_51Hx\n")
    items = env_parse(txt or "")
    for i in items:
        i["secret"] = bool(SECRET_HINT.search(i["key"]))
        i["masked"] = mask(i["value"]) if i["secret"] else i["value"]
        i["len"] = len(i["value"])
        del i["value"]
    return ok({"path": path, "exists": txt is not None, "items": items})


@bp.get("/site/<int:sid>/env/reveal")
def env_reveal(sid):
    site = sites.get_site(sid)
    key = request.args.get("key") or ""
    check(ENV_KEY_RE.match(key), "Invalid key")
    items = read_env_items(site, recipe_for_site(sid))
    if not items and DEMO:
        return ok({"key": key, "value": "demo-" + key.lower()})
    v = next((i["value"] for i in items if i["key"] == key), None)
    check(v is not None, "Variable not found")
    oplog("env_reveal", f"{site['domain']} {key}")
    return ok({"key": key, "value": v})


@bp.post("/site/<int:sid>/env")
def env_save(sid):
    site = sites.get_site(sid)
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    path = env_file(site, recipe)
    check(under(path, base_of(owner)), "Unsafe .env location")
    old_txt = read_safe(path, base_of(owner)) or ""
    old = {i["key"]: i["value"] for i in env_parse(old_txt)}
    d = core.json_body(request)
    items, keys = [], set()
    for it in (d.get("items") or [])[:200]:
        k = str((it or {}).get("key", "")).strip()
        if not k:
            continue
        check(ENV_KEY_RE.match(k), f"Invalid variable name: {k}")
        check(k not in keys, f"Duplicate variable {k}")
        v = it.get("value")
        if v is None:      # unchanged (masked in the browser)
            check(k in old, f"{k}: enter a value")
            v = old[k]
        v = str(v)
        check(len(v) <= 8192 and not any(c in v for c in "\n\r\x00"), f"{k} must be a single line")
        keys.add(k)
        items.append({"key": k, "value": v})
    write_as(owner, path, env_write(old_txt, items), 0o640)
    if recipe and recipe["plan"].get("kind") == "app":   # app processes get the variables through systemd too
        envj = json.dumps(app_env({"env": items}))
        live = None
        for col, sl in (("app_a", "a"), ("app_b", "b")):
            a = query("SELECT * FROM runtime_apps WHERE id=?", (recipe.get(col) or 0,), one=True)
            if a:
                execute("UPDATE runtime_apps SET env=? WHERE id=?", (envj, a["id"]))
                a["env"] = envj
                runtimes.write_unit(a)
                if recipe["slot"] == sl:
                    live = a
        if live and d.get("restart", True):
            runtimes.set_state(live, "restart")
    oplog("env_save", f"{site['domain']} ({len(items)} vars)")
    return ok({"path": path}, "Environment saved" + (" and app restarted" if recipe and recipe["plan"].get("kind") == "app" and d.get("restart", True) else ""))


# =========================================================================== developer tab: overview + command runner
def tools_for(site, recipe):
    wd = work_dir(site, recipe)
    exists = (lambda f: True) if DEMO else (lambda f: os.path.exists(os.path.join(wd, f)))
    plan = (recipe or {}).get("plan") or {}
    fw = plan.get("framework", "")
    docroot = os.path.join(wd, plan.get("docroot") or "")
    t = []
    if exists("composer.json") and (not DEMO or fw in ("laravel", "symfony", "codeigniter", "php", "wordpress", "")):
        t.append("composer")
    if exists("package.json") and (not DEMO or fw not in ("wordpress", "django", "flask", "fastapi")):
        t.append("npm")
    if exists("artisan") and (not DEMO or fw in ("laravel", "")):
        t.append("artisan")
    if (os.path.exists(os.path.join(docroot, "wp-config.php")) or os.path.exists(os.path.join(wd, "wp-config.php"))
            or os.path.exists(os.path.join(docroot, "wp-load.php")) or (DEMO and fw in ("wordpress", ""))):
        t.append("wp")
    if exists("manage.py") and (not DEMO or fw in ("django", "")):
        t.append("manage")
    return t


COMMANDS = {
    "composer": [("install", "install --no-interaction --prefer-dist --optimize-autoloader"),
                 ("install --no-dev", "install --no-dev --no-interaction --prefer-dist --optimize-autoloader"),
                 ("update", "update --no-interaction"), ("dump-autoload -o", "dump-autoload -o"),
                 ("require <package>", "require --no-interaction {arg}"), ("remove <package>", "remove --no-interaction {arg}"),
                 ("outdated --direct", "outdated --direct"), ("show --direct", "show --direct"), ("validate", "validate"),
                 ("audit", "audit"), ("diagnose", "diagnose")],
    "npm": [("install", "install"), ("ci", "ci"), ("run <script>", "run {arg}"), ("update", "update"),
            ("outdated", "outdated"), ("audit", "audit"), ("audit fix", "audit fix"), ("ls --depth=0", "ls --depth=0"),
            ("install <package>", "install {arg}"), ("uninstall <package>", "uninstall {arg}")],
    "artisan": [(c, c) for c in ("about", "migrate --force", "migrate:status", "migrate:rollback --force", "db:seed --force",
                                 "optimize", "optimize:clear", "config:cache", "config:clear", "route:cache", "route:clear",
                                 "route:list", "view:cache", "view:clear", "cache:clear", "event:cache", "queue:restart",
                                 "queue:failed", "queue:retry all", "schedule:run", "schedule:list", "storage:link",
                                 "key:generate --force", "down", "up")],
    "wp": [(c, c) for c in ("core version", "core check-update", "core update", "core update-db", "core verify-checksums",
                            "plugin list", "plugin update --all", "theme list", "theme update --all", "language core update",
                            "cache flush", "transient delete --expired", "rewrite flush", "cron event run --due-now",
                            "user list", "option get siteurl", "option get home", "db check", "db optimize",
                            "maintenance-mode status", "maintenance-mode activate", "maintenance-mode deactivate")]
          + [("plugin install <slug> --activate", "plugin install {arg} --activate"), ("plugin deactivate <slug>", "plugin deactivate {arg}"),
             ("plugin activate <slug>", "plugin activate {arg}")],
    "manage": [(c, c) for c in ("check", "check --deploy", "migrate --noinput", "showmigrations", "makemigrations --check --dry-run",
                                "collectstatic --noinput", "clearsessions", "diffsettings", "sendtestemail --admins")],
}
TOOL_LABEL = {"composer": "Composer", "npm": "npm", "artisan": "Artisan", "wp": "WP-CLI", "manage": "manage.py"}


def demo_cmd_out(tool, cmd):
    if tool == "artisan" and "migrate:status" in cmd:
        return "  Migration name .................................................. Batch / Status\n  0001_01_01_000000_create_users_table ................................ [1] Ran\n  2024_06_01_000000_create_orders_table ............................... [2] Ran"
    if tool == "wp" and "plugin list" in cmd:
        return "+----------------+----------+--------+---------+\n| name           | status   | update | version |\n+----------------+----------+--------+---------+\n| akismet        | active   | none   | 5.3.3   |\n| woocommerce    | active   | available | 9.0.2 |\n+----------------+----------+--------+---------+"
    if tool == "wp" and "core version" in cmd:
        return "6.6.1"
    if tool == "composer" and "outdated" in cmd:
        return "Direct dependencies required in composer.json:\nlaravel/framework v11.9.2 ~ v11.21.0 The Laravel Framework."
    if tool == "manage" and cmd.startswith("check"):
        return "System check identified no issues (0 silenced)."
    if tool == "npm" and "outdated" in cmd:
        return "Package  Current  Wanted  Latest\nnext      14.2.5  14.2.13  15.0.3\nreact     18.3.1   18.3.1  19.0.0"
    return demo_install(TOOL_LABEL[tool].lower() + " " + cmd) or "Done."


@bp.get("/site/<int:sid>")
def site_info(sid):
    site = sites.get_site(sid)
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    plan = (recipe or {}).get("plan") or {}
    wd = work_dir(site, recipe)
    node = ""
    if plan.get("node"):
        node = next((v["label"] for v in runtimes.detect_versions("node") if v["id"] == plan["node"]), plan["node"])
    elif runtimes.detect_versions("node"):
        node = runtimes.detect_versions("node")[0]["label"]
    info = {"site": {k: site[k] for k in ("id", "domain", "type", "php", "proxy_port", "root", "owner_id")},
            "recipe": recipe_view(recipe, site) if recipe else None, "workdir": wd, "env_path": env_file(site, recipe),
            "php": site["php"] or plan.get("php", ""), "node": node,
            "python": plan.get("python", ""), "runtime": plan.get("runtime", ""), "tools": tools_for(site, recipe),
            "commands": {t: [c[0] for c in COMMANDS[t]] for t in COMMANDS},
            "labels": TOOL_LABEL, "scripts": [], "redis": redis_state(site),
            "staging": staging_state(site), "is_staging": bool(query("SELECT 1 FROM dev_site WHERE staging_of>0 AND site_id=?", (sid,), one=True)),
            "apps": [], "owner": runner_name(owner)}
    pkg = jload(read_safe(os.path.join(wd, "package.json"), base_of(owner), 200000) or "")
    info["scripts"] = sorted((pkg.get("scripts") or {}).keys())[:40] if isinstance(pkg.get("scripts"), dict) else []
    if DEMO and not info["scripts"]:
        info["scripts"] = ["build", "dev", "lint", "test"]
    if recipe:
        for col in ("app_a", "app_b"):
            a = query("SELECT id, name, port, state FROM runtime_apps WHERE id=?", (recipe.get(col) or 0,), one=True)
            if a:
                info["apps"].append(a)
    return ok(info)


@bp.post("/site/<int:sid>/run")
def run_command(sid):
    site = sites.get_site(sid)
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    d = core.json_body(request)
    tool, label = d.get("tool"), str(d.get("cmd") or "")
    check(tool in COMMANDS, "Unknown tool")
    check(tool in tools_for(site, recipe), f"{TOOL_LABEL[tool]} is not available for this site")
    tpl = next((c[1] for c in COMMANDS[tool] if c[0] == label), None)
    check(tpl is not None, "Command not allowed")
    args = tpl.split()
    if "{arg}" in tpl:
        arg = str(d.get("arg") or "").strip()
        check(ARG_RE.match(arg) and not arg.startswith("-"), "Argument: a package / script name (letters, digits, @ / . _ - : ^ ~)")
        args = [arg if a == "{arg}" else a for a in args]
    plan = dict((recipe or {}).get("plan") or {})
    plan.setdefault("php", site["php"])
    if not plan.get("php"):
        plan["php"] = site["php"] or (sites.php_versions()[-1] if sites.php_versions() else "")
    wd = work_dir(site, recipe)
    if tool == "wp":
        docroot = os.path.join(wd, plan.get("docroot") or "")
        wd = docroot if os.path.exists(os.path.join(docroot, "wp-load.php")) or DEMO else wd
    exe = {"composer": ["composer"], "npm": ["npm"], "artisan": ["php", "artisan"], "wp": ["wp"],
           "manage": ["venv/bin/python" if os.path.exists(os.path.join(wd, "venv")) else "python3", "manage.py"]}[tool]
    if tool == "npm":
        top = set(os.listdir(wd)) if os.path.isdir(wd) else set()
        if "pnpm-lock.yaml" in top:
            exe = ["pnpm"]
        elif "yarn.lock" in top:
            exe = ["yarn"]
    script = " ".join(q(x) for x in exe + args)
    shown = f"{' '.join(exe + args)}"

    def job(w):
        Sh(w, owner, plan, wd)(script, show=shown, demo=demo_cmd_out(tool, " ".join(args)))
    tid = core.start_task(f"{TOOL_LABEL[tool]} {label.split('<')[0].strip()} on {site['domain']}", [job])
    oplog("dev_command", f"{site['domain']}: {shown}")
    return ok({"task": tid}, "Started")


@bp.post("/site/<int:sid>/restart")
def restart_app(sid):
    sites.get_site(sid)   # ownership
    recipe = recipe_for_site(sid)
    check(recipe and recipe["plan"].get("kind") == "app" and recipe["slot"], "This site has no app process")
    a = query("SELECT * FROM runtime_apps WHERE id=?", (recipe["app_a" if recipe["slot"] == "a" else "app_b"],), one=True)
    check(a, "App not found")
    runtimes.set_state(a, "restart")
    oplog("app_restart", a["name"])
    return ok(msg=f"{a['name']} restarted")


# =========================================================================== error logs
@bp.get("/site/<int:sid>/errors")
def site_errors(sid):
    site = sites.get_site(sid)
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    base = base_of(owner)
    src = request.args.get("src") or "nginx"
    n = max(20, min(int(request.args.get("lines") or 200), 2000))
    wd = work_dir(site, recipe)
    plan = (recipe or {}).get("plan") or {}
    sources = ["nginx"]
    if recipe and plan.get("kind") == "app":
        sources.append("app")
    if plan.get("framework") == "laravel" or os.path.isdir(os.path.join(wd, "storage", "logs")):
        sources.append("laravel")
    if plan.get("framework") == "wordpress" or os.path.exists(os.path.join(wd, plan.get("docroot") or "", "wp-content")):
        sources.append("wordpress")
    if DEMO:
        sources = sorted(set(sources) | {"app" if plan.get("kind") == "app" else "laravel" if plan.get("framework") != "wordpress" else "wordpress"},
                         key=["nginx", "app", "laravel", "wordpress"].index)
    check(src in ("nginx", "app", "laravel", "wordpress"), "Unknown log")
    text, path = "", ""
    if src == "nginx":
        path = os.path.join(core.WWW_LOGS, site["domain"] + ".error.log")
        text = core.tail(path, n)
    elif src == "app" and recipe:
        a = query("SELECT * FROM runtime_apps WHERE id=?", (recipe["app_a" if recipe["slot"] != "b" else "app_b"],), one=True)
        if a:
            path = os.path.join(a["root"], "logs", "app.log")
            text = tail_safe(path, base, n)
    elif src == "laravel":
        d = os.path.join(site_root(site), "shared", "storage", "logs") if recipe and recipe["source"] == "git" else os.path.join(wd, "storage", "logs")
        logs = sorted((f for f in (os.listdir(d) if os.path.isdir(d) else []) if f.endswith(".log")),
                      key=lambda f: os.path.getmtime(os.path.join(d, f)), reverse=True)
        if logs:
            path = os.path.join(d, logs[0])
            text = tail_safe(path, base, n)
    elif src == "wordpress":
        path = os.path.join(wd, plan.get("docroot") or "", "wp-content", "debug.log")
        text = tail_safe(path, base, n)
    if DEMO and not text.strip():
        t = time.strftime("%Y/%m/%d %H:%M:%S")
        text = {"nginx": f"{t} [error] 1234#1234: *88 FastCGI sent in stderr: \"PHP message: PHP Warning:  Undefined array key \"id\" in "
                         f"{wd}/app/Http/Controllers/OrderController.php on line 42\" while reading response header from upstream, "
                         f"client: 203.0.113.7, server: {site['domain']}, request: \"GET /orders HTTP/2.0\"\n"
                         f"{t} [error] 1234#1234: *91 open() \"{wd}/public/favicon.png\" failed (2: No such file or directory)",
                "app": "Error: connect ECONNREFUSED 127.0.0.1:6379\n    at TCPConnectWrap.afterConnect [as oncomplete] (node:net:1606:16)\n"
                       "[" + time.strftime("%Y-%m-%d %H:%M:%S") + "] Server listening on http://127.0.0.1:3001",
                "laravel": "[" + time.strftime("%Y-%m-%d %H:%M:%S") + "] production.ERROR: SQLSTATE[42S02]: Base table or view not found: "
                           "1146 Table 'shop.coupons' doesn't exist {\"exception\":\"[object] (Illuminate\\\\Database\\\\QueryException(code: 42S02)\"}\n"
                           "#0 /vendor/laravel/framework/src/Illuminate/Database/Connection.php(813)",
                "wordpress": "[" + time.strftime("%d-%b-%Y %H:%M:%S UTC") + "] PHP Deprecated:  Creation of dynamic property WC_Cart::$coupon_discount_totals "
                             "is deprecated in /wp-content/plugins/woocommerce/includes/class-wc-cart.php on line 1203"}[src]
    return ok({"src": src, "sources": sources, "path": path, "log": text})


# =========================================================================== redis
def redis_unit(site):
    return f"eclat-redis-site{site['id']}.service"


def redis_dir(site, owner):
    return os.path.join(core.home_of(owner), ".eclat", "redis", str(site["id"])) if owner else os.path.join(DT_DIR, "redis", str(site["id"]))


def redis_state(site):
    row = query("SELECT * FROM dev_site WHERE site_id=?", (site["id"],), one=True) or {}
    owner = site_owner(site)
    mode = row.get("redis") or ""
    st = {"mode": mode, "db": row.get("redis_db") or 0, "installed": bool(DEMO or core.which("redis-server")),
          "shared_allowed": not owner, "socket": "", "status": ""}
    if mode == "dedicated":
        st["socket"] = os.path.join(redis_dir(site, owner), "redis.sock")
        if DEMO:
            st["status"] = "active"
        else:
            code, out = core.run(["systemctl", "is-active", redis_unit(site)], timeout=10)
            st["status"] = out.strip() or "unknown"
    return st


def dev_site_row(site):
    if not query("SELECT 1 FROM dev_site WHERE site_id=?", (site["id"],), one=True):
        execute("INSERT INTO dev_site(site_id,owner_id) VALUES(?,?)", (site["id"], site["owner_id"] or 0))


def set_env_keys(site, recipe, updates, remove=()):
    owner = site_owner(site)
    path = env_file(site, recipe)
    old = read_safe(path, base_of(owner)) or ""
    items = [i for i in env_parse(old) if i["key"] not in updates and i["key"] not in remove]
    items += [{"key": k, "value": v} for k, v in updates.items()]
    write_as(owner, path, env_write(old, items), 0o640)


REDIS_KEYS = ("REDIS_URL", "REDIS_HOST", "REDIS_PORT", "REDIS_PASSWORD", "REDIS_DB", "REDIS_SCHEME", "REDIS_PATH", "REDIS_SOCKET")


@bp.post("/site/<int:sid>/redis")
def redis_set(sid):
    site = sites.get_site(sid)
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    mode = core.json_body(request).get("mode") or ""
    check(mode in ("", "shared", "dedicated"), "Invalid mode")
    check(mode != "shared" or not owner, "Shared Redis is reserved for administrator sites; use a dedicated instance")
    check(not mode or DEMO or core.which("redis-server"), "Redis is not installed (App Store > Redis)")
    dev_site_row(site)
    row = query("SELECT * FROM dev_site WHERE site_id=?", (sid,), one=True)
    # tear down the current mode
    if row["redis"] == "dedicated" and mode != "dedicated":
        unit = redis_unit(site)
        core.run(["systemctl", "disable", "--now", unit], timeout=60)
        up = os.path.join(runtimes.UNIT_DIR, unit)
        if os.path.exists(up):
            os.remove(up)
        core.run(["systemctl", "daemon-reload"], timeout=60)
    env = {}
    if mode == "shared":
        used = {r["redis_db"] for r in query("SELECT redis_db FROM dev_site WHERE redis='shared' AND site_id<>?", (sid,))}
        db = row["redis_db"] if row["redis"] == "shared" and row["redis_db"] else next((i for i in range(1, 16) if i not in used), 0)
        check(db, "All 15 shared Redis databases are in use - use a dedicated instance")
        pw = ""
        try:
            from modules import dbext
            pw = dbext.conf_get().get("requirepass") or ""
        except Exception:  # noqa: BLE001
            pass
        env = {"REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379", "REDIS_DB": str(db), "REDIS_PASSWORD": pw or "null",
               "REDIS_URL": f"redis://{(':' + urllib.parse.quote(pw) + '@') if pw else ''}127.0.0.1:6379/{db}"}
        execute("UPDATE dev_site SET redis='shared', redis_db=? WHERE site_id=?", (db, sid))
    elif mode == "dedicated":
        d = redis_dir(site, owner)
        if not owner and not DEMO:
            ensure_admin_dirs()
        mkdir_as(owner, d)
        if not DEMO:
            core.run(priv_argv(owner) + ["chmod", "750", d])
        sock = os.path.join(d, "redis.sock")
        user = runner_name(owner)
        try:
            maxmem = int(core.json_body(request).get("maxmemory") or 64)
        except (TypeError, ValueError):
            maxmem = 64
        maxmem = max(16, min(maxmem, 1024))
        slice_line = f"Slice=eclat-{user}.slice\n" if owner else ""
        unit = f"""# Managed by Eclatrecon Panel - dedicated Redis for {site['domain']}
[Unit]
Description=Redis for {site['domain']}
After=network.target

[Service]
Type=simple
User={user}
Group={user}
{slice_line}ExecStart=/usr/bin/redis-server --port 0 --unixsocket {sock} --unixsocketperm 770 --dir {d} --maxmemory {maxmem}mb --maxmemory-policy allkeys-lru --save "" --appendonly no --daemonize no
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
MemoryMax={maxmem * 2}M

[Install]
WantedBy=multi-user.target
"""
        core.write_file(os.path.join(runtimes.UNIT_DIR, redis_unit(site)), unit, 0o644)
        core.run(["systemctl", "daemon-reload"], timeout=60)
        code, out = core.run(["systemctl", "enable", "--now", redis_unit(site)], timeout=60)
        check(code == 0, "Could not start Redis: " + out[-400:])
        env = {"REDIS_SCHEME": "unix", "REDIS_PATH": sock, "REDIS_SOCKET": sock, "REDIS_HOST": sock, "REDIS_PORT": "0",
               "REDIS_PASSWORD": "null", "REDIS_URL": f"unix://{sock}"}
        execute("UPDATE dev_site SET redis='dedicated', redis_db=0 WHERE site_id=?", (sid,))
    else:
        execute("UPDATE dev_site SET redis='', redis_db=0 WHERE site_id=?", (sid,))
    try:
        set_env_keys(site, recipe, env, remove=[k for k in REDIS_KEYS if k not in env])
    except PanelError as e:
        core.log.warning("redis env update failed: %s", e)
    oplog("site_redis", f"{site['domain']} {mode or 'off'}")
    return ok(redis_state(site), {"": "Redis disabled", "shared": "Shared Redis database assigned",
                                  "dedicated": "Dedicated Redis started"}[mode] + " - connection settings written to .env")


def on_site_delete(site):
    """Called by sites.delete_site: stop per-site Redis, forget recipes/staging links (files are handled by sites)."""
    row = query("SELECT * FROM dev_site WHERE site_id=?", (site["id"],), one=True)
    if row and row["redis"] == "dedicated":
        core.run(["systemctl", "disable", "--now", redis_unit(site)], timeout=60)
        up = os.path.join(runtimes.UNIT_DIR, redis_unit(site))
        if os.path.exists(up):
            os.remove(up)
    r = query("SELECT * FROM dev_recipes WHERE site_id=?", (site["id"],), one=True)
    if r:
        for col in ("app_a", "app_b"):
            a = query("SELECT * FROM runtime_apps WHERE id=?", (r[col] or 0,), one=True)
            if a:
                runtimes.remove_app(a, False)
        execute("DELETE FROM dev_recipes WHERE id=?", (r["id"],))
    execute("DELETE FROM dev_site WHERE site_id=?", (site["id"],))
    execute("UPDATE dev_site SET staging_id=0 WHERE staging_id=?", (site["id"],))


# =========================================================================== staging
def staging_state(site):
    row = query("SELECT * FROM dev_site WHERE site_id=?", (site["id"],), one=True) or {}
    sid = row.get("staging_id") or 0
    st = query("SELECT id, domain FROM sites WHERE id=?", (sid,), one=True) if sid else None
    return {"id": st["id"] if st else 0, "domain": st["domain"] if st else "", "db": row.get("stg_db") or "",
            "live_db": row.get("live_db") or "", "name": "staging." + site["domain"]}


def find_db(site, wd, docroot):
    """Database used by the site (WordPress wp-config.php or .env DB_DATABASE), must belong to the same owner."""
    owner = site_owner(site)
    base = base_of(owner)
    name, kind, prefix = "", "", "wp_"
    cfg = read_safe(os.path.join(docroot, "wp-config.php"), base) or read_safe(os.path.join(wd, "wp-config.php"), base)
    if cfg:
        m = re.search(r"define\(\s*['\"]DB_NAME['\"]\s*,\s*['\"]([^'\"]+)['\"]", cfg)
        name, kind = (m.group(1) if m else ""), "wordpress"
        mp = re.search(r"\$table_prefix\s*=\s*['\"]([A-Za-z0-9_]{1,20})['\"]", cfg)
        prefix = mp.group(1) if mp else "wp_"
    else:
        envp = os.path.join(site_root(site), "shared", ".env") if os.path.exists(os.path.join(site_root(site), "shared", ".env")) else os.path.join(wd, ".env")
        items = {i["key"]: i["value"] for i in env_parse(read_safe(envp, base) or "")}
        name, kind = items.get("DB_DATABASE", ""), "env"
    if DEMO and not name:
        row = query("SELECT * FROM databases WHERE owner_id=? LIMIT 1", (site["owner_id"] or 0,), one=True)
        name, kind = (row["name"] if row else ""), (kind or "env")
    row = query("SELECT * FROM databases WHERE name=?", (name,), one=True) if name else None
    if row and (row["owner_id"] or 0) != (site["owner_id"] or 0):
        row = None
    return row, kind, prefix


def stg_paths(site, recipe):
    wd = work_dir(site, recipe)
    docroot = (recipe or {}).get("plan", {}).get("docroot") or ""
    return wd, os.path.join(wd, docroot)


def search_replace_steps(sh, kind, db, prefix, path, old_host, new_host):
    if kind != "wordpress" or not db:
        return
    pre = prefix if re.match(r"^[A-Za-z0-9_]{1,20}$", prefix or "") else "wp_"
    sql = (f"UPDATE `{pre}options` SET option_value=REPLACE(option_value,'//{old_host}','//{new_host}') "
           f"WHERE option_name IN ('siteurl','home')")
    sh(f"if command -v wp >/dev/null 2>&1; then wp search-replace {q('//' + old_host)} {q('//' + new_host)} --all-tables-with-prefix "
       f"--skip-columns=guid --precise --path={q(path)}; else echo 'wp-cli not installed - updating siteurl/home only'; exit 3; fi",
       show=f"wp search-replace //{old_host} //{new_host} --all-tables-with-prefix --skip-columns=guid",
       demo="Success: Made 1,284 replacements.", ok_fail=True, cwd=path)
    sh(f"mysql -uroot {q(db)} -e {q(sql)}", root=True, show=f"UPDATE {pre}options siteurl/home -> //{new_host}", demo="ok")


def copy_db_step(sh, src, dst):
    check(core.NAME_RE.match(src) and core.NAME_RE.match(dst), "Invalid database name")
    sh(f"set -o pipefail; mysqldump -uroot --single-transaction --routines --triggers --add-drop-table {q(src)} | mysql -uroot {q(dst)}",
       root=True, show=f"mysqldump {src} | mysql {dst}", demo=f"copied {src} -> {dst}")


def rewrite_db_config(owner, site_dir, docroot, kind, db, w):
    """Point the copied config (wp-config.php or .env) at another database."""
    base = base_of(owner)
    if kind == "wordpress":
        for p in (os.path.join(docroot, "wp-config.php"), os.path.join(site_dir, "wp-config.php")):
            txt = read_safe(p, base)
            if txt is None:
                continue
            for k, v in (("DB_NAME", db["name"]), ("DB_USER", db["username"]), ("DB_PASSWORD", db["password"])):
                txt = re.sub(r"(define\(\s*['\"]" + k + r"['\"]\s*,\s*)(['\"])[^'\"]*\2", lambda m: m.group(1) + "'" + v.replace("'", "\\'") + "'", txt)
            write_as(owner, p, txt, 0o640)
            w(f"Updated database settings in {p}")
            return
    p = os.path.join(site_dir, ".env")
    txt = read_safe(p, base)
    if txt is None:
        return
    items = env_parse(txt)
    upd = {"DB_DATABASE": db["name"], "DB_USERNAME": db["username"], "DB_PASSWORD": db["password"]}
    items = [dict(i, value=upd.get(i["key"], i["value"])) for i in items]
    write_as(owner, p, env_write(txt, items), 0o640)
    w(f"Updated database settings in {p}")


def remove_site_row(s):
    """Delete a website the same way sites.delete_site does (used for staging copies)."""
    sites.set_enabled(s["domain"], False)
    if os.path.exists(sites.conf_path(s["domain"])):
        os.remove(sites.conf_path(s["domain"]))
    sites.nginx_reload()
    owner = site_owner(s)
    allowed = base_of(owner)
    if s["root"].startswith(allowed + os.sep) and os.path.isdir(s["root"]) and not os.path.islink(s["root"]):
        shutil.rmtree(s["root"], ignore_errors=True)
    execute("DELETE FROM sites WHERE id=?", (s["id"],))
    ext = os.path.join(core.VHOST_EXT_DIR, s["domain"])
    if os.path.isdir(ext) and os.path.basename(ext) == s["domain"]:
        shutil.rmtree(ext, ignore_errors=True)
    import sys
    for mname, m in list(sys.modules.items()):
        fn = getattr(m, "on_site_delete", None) if mname.startswith("modules.") else None
        if callable(fn):
            try:
                fn(s)
            except Exception as e:  # noqa: BLE001
                core.log.warning("%s.on_site_delete failed: %s", mname, e)
    oplog("site_delete", s["domain"])


@bp.post("/site/<int:sid>/staging/create")
def staging_create(sid):
    site = sites.get_site(sid)
    check(site["type"] in ("php", "static"), "Staging copies are available for PHP and static websites")
    check(not query("SELECT 1 FROM dev_site WHERE site_id=? AND staging_of>0", (sid,), one=True), "This website is itself a staging copy")
    check(not staging_state(site)["id"], "A staging copy already exists")
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    d = core.json_body(request)
    sdomain = "staging." + site["domain"]
    check(core.DOMAIN_RE.match(sdomain), "Domain too long for a staging subdomain")
    wd, docroot = stg_paths(site, recipe)
    db, kind, prefix = find_db(site, wd, docroot)
    want_db = bool(d.get("copy_db", True)) and db is not None
    if want_db:
        core.check_limit("dbs", owner)
    stg = create_site_row(owner, sdomain, site["type"], site["php"], root=None, www=False)
    dev_site_row(site)
    dev_site_row(stg)
    execute("UPDATE dev_site SET staging_id=?, live_db=? WHERE site_id=?", (stg["id"], db["name"] if db else "", sid))
    execute("UPDATE dev_site SET staging_of=? WHERE site_id=?", (sid, stg["id"]))
    rundir = (recipe or {}).get("plan", {}).get("docroot") or ""
    preset = (recipe or {}).get("plan", {}).get("preset") or ""
    if not recipe:
        try:
            from modules import siteext
            cfg = siteext.load_cfg(sid)
            rundir, preset = cfg["rewrite"].get("rundir") or "", cfg["rewrite"].get("preset") or ""
        except Exception:  # noqa: BLE001
            pass
    stg_db = {}

    def job(w):
        sh = Sh(w, owner, None, stg["root"])
        src = wd if os.path.isdir(wd) or DEMO else site["root"]
        w(f"Copying files {src} -> {stg['root']}")
        sh(f"rm -f {q(stg['root'])}/index.html; cp -a{'L' if recipe and recipe['source'] == 'git' else ''} {q(src)}/. {q(stg['root'])}/"
           f" && rm -rf {q(stg['root'])}/.git {q(stg['root'])}/releases {q(stg['root'])}/shared {q(stg['root'])}/current",
           show=f"cp -a {src}/. {stg['root']}/", demo="copied 4,812 files (212 MB)")
        if recipe and recipe["source"] == "git" and os.path.exists(os.path.join(site["root"], "shared", ".env")):
            sh(f"rm -f {q(stg['root'])}/.env && cp {q(site['root'])}/shared/.env {q(stg['root'])}/.env", show="copy shared/.env")
        if want_db:
            from modules.databases import create_database
            name = (db["name"][:26] + "_stg")[:32]
            if owner and not name.startswith(owner["username"] + "_"):
                name = (owner["username"] + "_" + name)[:32]
            while query("SELECT id FROM databases WHERE name=?", (name,), one=True):
                name = name[:27] + secrets.token_hex(2)
            info = create_database(name, name, core.gen_password(20), "localhost", f"staging of {site['domain']}", owner)
            stg_db.update(info)
            execute("UPDATE dev_site SET stg_db=? WHERE site_id=?", (info["name"], sid))
            w(f"Created database {info['name']}")
            copy_db_step(sh, db["name"], info["name"])
            sd = os.path.join(stg["root"], rundir) if rundir else stg["root"]
            rewrite_db_config(owner, stg["root"], sd, kind, info, w)
            search_replace_steps(sh, kind, info["name"], prefix, sd, site["domain"], sdomain)
        if kind == "env" and (DEMO or os.path.exists(os.path.join(stg["root"], ".env"))):
            set_env_keys(stg, None, {"APP_URL": f"http://{sdomain}"})
        noindex = os.path.join(core.VHOST_EXT_DIR, sdomain, "devtools-staging.conf")
        core.write_file(noindex, 'add_header X-Robots-Tag "noindex, nofollow" always;\n')
        s2 = query("SELECT * FROM sites WHERE id=?", (stg["id"],), one=True)
        try:
            sites.write_conf(s2)
        except PanelError:
            os.remove(noindex)
            raise
        apply_docroot(s2, preset, rundir, w)
        core.chown_owner(stg["root"], owner)
        w(f"Staging ready: http://{sdomain} (search engines are told not to index it)")
    tid = core.start_task(f"Create staging for {site['domain']}", [job])
    oplog("staging_create", sdomain)
    return ok({"task": tid, "site_id": stg["id"], "domain": sdomain}, "Creating staging copy")


@bp.post("/site/<int:sid>/staging/push")
def staging_push(sid):
    site = sites.get_site(sid)
    st = staging_state(site)
    check(st["id"], "There is no staging copy")
    stg = query("SELECT * FROM sites WHERE id=?", (st["id"],), one=True)
    recipe = recipe_for_site(sid)
    owner = site_owner(site)
    d = core.json_body(request)
    files, dbs = bool(d.get("files", True)), bool(d.get("db", False))
    check(files or dbs, "Choose files and/or database")
    wd, docroot = stg_paths(site, recipe)
    live_db, kind, prefix = find_db(site, wd, docroot)
    stg_db = query("SELECT * FROM databases WHERE name=?", (st["db"],), one=True) if st["db"] else None
    check(not dbs or (live_db and stg_db), "Database push needs the live and staging databases")
    check(not recipe or recipe["source"] == "git" or recipe["plan"].get("kind") in ("php", "static"), "Unsupported deployment type")
    rel = time.strftime("%Y%m%d%H%M%S")

    def job(w):
        sh = Sh(w, owner, None, site["root"])
        w("Safety backup of the live site first")
        try:
            name = sites.make_site_backup(site)
            w(f"Files backup: {name}")
            if live_db and dbs:
                from modules.databases import make_db_backup
                w(f"Database backup: {make_db_backup(live_db)}")
        except Exception as e:  # noqa: BLE001
            raise PanelError(f"Backup failed, nothing was changed: {e}")
        excl = ["wp-config.php", ".env", ".git", ".user.ini"]
        if files:
            if recipe and recipe["source"] == "git":
                rdir = os.path.join(releases_dir(site), rel)
                sh(f"mkdir -p {q(rdir)} && cp -a {q(stg['root'])}/. {q(rdir)}/ && rm -f "
                   + " ".join(q(os.path.join(rdir, x)) for x in (".env", "wp-config.php")),
                   show=f"cp -a {stg['root']}/. releases/{rel}/", demo="copied 4,812 files")
                link_shared(sh, recipe, site, rdir)
                switch_current(sh, site, rel)
                execute("UPDATE dev_recipes SET current=? WHERE id=?", (rel, recipe["id"]))
                execute("INSERT INTO dev_deploys(recipe_id,site_id,owner_id,release,message,via,status,started,finished) "
                        "VALUES(?,?,?,?,?,?,?,?,?)", (recipe["id"], sid, recipe["owner_id"], rel, "Pushed from staging",
                                                      "staging", "success", int(time.time()), int(time.time())))
                reload_php(site, w)
            else:
                ex = " ".join(f"--exclude={q(x)}" for x in excl)
                tx = " ".join(f"--exclude=./{q(x)}" for x in excl)
                sh(f"if command -v rsync >/dev/null 2>&1; then rsync -a --delete {ex} {q(stg['root'])}/ {q(site['root'])}/; "
                   f"else tar -C {q(stg['root'])} {tx} -cf - . | tar -C {q(site['root'])} -xf -; fi",
                   show=f"rsync -a --delete (keeps wp-config.php, .env) {stg['root']}/ -> {site['root']}/", demo="sent 212 MB")
        if dbs:
            copy_db_step(sh, stg_db["name"], live_db["name"])
            sd = os.path.join(work_dir(site, recipe), (recipe or {}).get("plan", {}).get("docroot") or "")
            search_replace_steps(sh, kind, live_db["name"], prefix, sd, stg["domain"], site["domain"])
        w(f"Staging pushed to {site['domain']}")
    tid = core.start_task(f"Push staging to {site['domain']}", [job])
    oplog("staging_push", f"{site['domain']} files={files} db={dbs}")
    return ok({"task": tid}, "Pushing staging to live")


@bp.post("/site/<int:sid>/staging/delete")
def staging_delete(sid):
    site = sites.get_site(sid)
    st = staging_state(site)
    check(st["id"], "There is no staging copy")
    stg = query("SELECT * FROM sites WHERE id=?", (st["id"],), one=True)
    if st["db"] and core.json_body(request).get("drop_db", True):
        row = query("SELECT * FROM databases WHERE name=?", (st["db"],), one=True)
        if row and (row["owner_id"] or 0) == (site["owner_id"] or 0):
            from modules.databases import mysql
            try:
                mysql(f"DROP DATABASE IF EXISTS `{row['name']}`;DROP USER IF EXISTS '{row['username']}'@'{row['host']}';")
            except PanelError as e:
                core.log.warning("staging db drop: %s", e)
            execute("DELETE FROM databases WHERE id=?", (row["id"],))
    if stg:
        remove_site_row(stg)
    execute("UPDATE dev_site SET staging_id=0, stg_db='' WHERE site_id=?", (sid,))
    oplog("staging_delete", st["domain"])
    return ok(msg="Staging copy deleted")


# =========================================================================== network toolbox
_rl = {}
_rl_lock = threading.Lock()


def rate_limit(cost=1):
    u = core.me() or {"id": 0}
    limit = 60 if core.is_admin() else 20
    now = time.time()
    with _rl_lock:
        dq = _rl.setdefault(u["id"], deque())
        while dq and now - dq[0] > 60:
            dq.popleft()
        check(len(dq) + cost <= limit, "Too many lookups - wait a minute and try again")
        for _ in range(cost):
            dq.append(now)


def clean_host(v, allow_ip=True):
    v = str(v or "").strip().lower()
    for p in ("http://", "https://"):
        if v.startswith(p):
            v = v[len(p):]
    v = v.split("/")[0]
    if v.startswith("[") and "]" in v:
        v = v[1:v.index("]")]
    elif v.count(":") == 1:
        v = v.split(":")[0]
    v = v.rstrip(".")
    try:
        ip = ipaddress.ip_address(v)
        check(allow_ip, "Enter a domain name")
        return str(ip)
    except ValueError:
        pass
    try:
        v = v.encode("idna").decode() if any(ord(c) > 127 for c in v) else v
    except UnicodeError:
        raise PanelError("Invalid domain")
    check(core.DOMAIN_RE.match(v) and not v.startswith("*."), "Enter a valid domain name or IP address")
    return v


def is_public(ip):
    a = ipaddress.ip_address(ip)
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified
                or (a.version == 6 and a.ipv4_mapped and not is_public(str(a.ipv4_mapped))))


def resolve_target(host):
    """Resolve once; customers may not probe internal addresses (SSRF). Returns the IP to connect to."""
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        if DEMO:
            return "93.184.216.34"
        try:
            ips = sorted({x[4][0] for x in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)}, key=lambda i: ":" in i)
        except socket.gaierror:
            raise PanelError(f"{host} does not resolve")
    check(ips, f"{host} does not resolve")
    if not core.is_admin():
        check(all(is_public(i) for i in ips), "Internal / private addresses can only be checked by the administrator")
    return ips[0]


def unpriv(argv):
    if DEMO or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return argv
    return ["runuser", "-u", "nobody", "--"] + argv


DNS_TYPES = ("A", "AAAA", "CNAME", "MX", "TXT", "NS", "SOA", "CAA", "SRV", "PTR", "DS", "DNSKEY", "HTTPS")
RESOLVERS = [("Google", "8.8.8.8"), ("Cloudflare", "1.1.1.1"), ("Quad9", "9.9.9.9"), ("OpenDNS", "208.67.222.222"),
             ("AdGuard", "94.140.14.14"), ("Control D", "76.76.2.0"), ("CleanBrowsing", "185.228.168.9"),
             ("Neustar UltraDNS", "64.6.64.6"), ("Yandex", "77.88.8.8"), ("Comodo", "8.26.56.26")]
DEMO_DNS = {"A": ["93.184.216.34"], "AAAA": ["2606:2800:220:1:248:1893:25c8:1946"], "MX": ["10 mail.{d}."],
            "NS": ["ns1.{d}.", "ns2.{d}."], "TXT": ['"v=spf1 mx a ip4:93.184.216.34 -all"', '"google-site-verification=3fQ_demo"'],
            "SOA": ["ns1.{d}. hostmaster.{d}. 2024112901 3600 900 1209600 300"], "CAA": ['0 issue "letsencrypt.org"'],
            "CNAME": [], "SRV": [], "PTR": ["server.{d}."], "DS": [], "DNSKEY": [], "HTTPS": []}


def dns_query(name, rtype, server=None, timeout=4):
    import dns.resolver
    import dns.reversename
    r = dns.resolver.Resolver(configure=server is None)
    if server:
        r.nameservers = [server]
    r.lifetime = timeout
    r.timeout = timeout
    qname = dns.reversename.from_address(name) if rtype == "PTR" else name
    t0 = time.time()
    try:
        ans = r.resolve(qname, rtype, raise_on_no_answer=False)
        recs = [x.to_text() for x in ans] if ans.rrset is not None else []
        return {"records": recs, "ttl": ans.rrset.ttl if ans.rrset is not None else 0, "ms": int((time.time() - t0) * 1000), "error": ""}
    except dns.resolver.NXDOMAIN:
        return {"records": [], "ttl": 0, "ms": int((time.time() - t0) * 1000), "error": "NXDOMAIN"}
    except Exception as e:  # noqa: BLE001
        return {"records": [], "ttl": 0, "ms": int((time.time() - t0) * 1000), "error": type(e).__name__}


@bp.post("/net/dns")
def net_dns():
    rate_limit()
    d = core.json_body(request)
    rtype = str(d.get("type") or "A").upper()
    check(rtype in DNS_TYPES + ("ANY",), "Unknown record type")
    name = clean_host(d.get("name"), allow_ip=rtype == "PTR")
    types = ("A", "AAAA", "CNAME", "MX", "NS", "TXT", "SOA", "CAA") if rtype == "ANY" else (rtype,)
    if DEMO:
        return ok({"name": name, "results": [{"type": t, "records": [x.format(d=name) for x in DEMO_DNS.get(t, [])], "ttl": 300,
                                              "ms": 18 + i * 3, "error": "" if DEMO_DNS.get(t) else "no records"}
                                             for i, t in enumerate(types)]})
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(lambda t: dict(dns_query(name, t), type=t), types))
    return ok({"name": name, "results": res})


@bp.post("/net/propagation")
def net_propagation():
    rate_limit(3)
    d = core.json_body(request)
    rtype = str(d.get("type") or "A").upper()
    check(rtype in ("A", "AAAA", "CNAME", "MX", "NS", "TXT", "CAA"), "Unknown record type")
    name = clean_host(d.get("name"), allow_ip=False)
    if DEMO:
        base = [x.format(d=name) for x in DEMO_DNS.get(rtype, [])] or ["(none)"]
        out = []
        for i, (label, ip) in enumerate(RESOLVERS):
            recs = ["93.184.216.12"] if rtype == "A" and i in (4, 8) else base
            out.append({"resolver": label, "ip": ip, "records": recs, "ms": 9 + i * 7, "error": "", "ttl": 300})
        return ok({"name": name, "type": rtype, "results": out})
    with ThreadPoolExecutor(max_workers=10) as ex:
        res = list(ex.map(lambda r: dict(dns_query(name, rtype, r[1], 4), resolver=r[0], ip=r[1]), RESOLVERS))
    return ok({"name": name, "type": rtype, "results": res})


WHOIS_KEYS = ("Registrar:", "Registrar URL:", "Creation Date:", "Updated Date:", "Registry Expiry Date:", "Expiration Date:",
              "Registrar Registration Expiration Date:", "Name Server:", "Domain Status:", "DNSSEC:", "OrgName:", "Organization:",
              "country:", "Country:", "NetRange:", "CIDR:", "netname:", "descr:", "origin:", "OriginAS:")


@bp.post("/net/whois")
def net_whois():
    rate_limit(2)
    name = clean_host(core.json_body(request).get("name"))
    if DEMO:
        out = (f"   Domain Name: {name.upper()}\n   Registry Domain ID: 2336799_DOMAIN_COM-VRSN\n   Registrar WHOIS Server: whois.example-registrar.com\n"
               "   Registrar URL: http://www.example-registrar.com\n   Updated Date: 2024-08-14T07:01:34Z\n   Creation Date: 1995-08-14T04:00:00Z\n"
               "   Registry Expiry Date: 2025-08-13T04:00:00Z\n   Registrar: Example Registrar, Inc.\n   Domain Status: clientDeleteProhibited\n"
               f"   Name Server: NS1.{name.upper()}\n   Name Server: NS2.{name.upper()}\n   DNSSEC: signedDelegation\n")
    else:
        check(core.which("whois"), "whois is not installed (apt install whois)")
        code, out = core.run(unpriv(["whois", "--", name]), timeout=25)
        check(code in (0, 1) and out, "whois failed: " + (out or "no answer")[-300:])
    summary = []
    for line in out.splitlines():
        s = line.strip()
        for k in WHOIS_KEYS:
            if s.startswith(k) and s[len(k):].strip():
                summary.append([k.rstrip(":"), s[len(k):].strip()])
                break
    seen, uniq = set(), []
    for k, v in summary:
        if (k, v.lower()) not in seen:
            seen.add((k, v.lower()))
            uniq.append([k, v])
    return ok({"name": name, "summary": uniq[:30], "raw": out[:30000]})


def _parse_certs(pem_text):
    certs = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", pem_text, re.S)
    out = []
    for pem in certs[:8]:
        code, txt = core.run(["openssl", "x509", "-noout", "-subject", "-issuer", "-dates", "-serial", "-fingerprint", "-sha256",
                              "-ext", "subjectAltName", "-nameopt", "RFC2253"], input=pem, timeout=15)
        if code != 0:
            code, txt = core.run(["openssl", "x509", "-noout", "-subject", "-issuer", "-dates", "-serial", "-fingerprint", "-sha256"],
                                 input=pem, timeout=15)
        info = {"subject": "", "issuer": "", "not_before": "", "not_after": "", "serial": "", "sha256": "", "san": [], "days": None}
        for line in txt.splitlines():
            line = line.strip()
            if line.startswith("subject="):
                info["subject"] = line[8:].strip()
            elif line.startswith("issuer="):
                info["issuer"] = line[7:].strip()
            elif line.startswith("notBefore="):
                info["not_before"] = line[10:]
            elif line.startswith("notAfter="):
                info["not_after"] = line[9:]
            elif line.startswith("serial="):
                info["serial"] = line[7:]
            elif "Fingerprint=" in line:
                info["sha256"] = line.split("=", 1)[1]
            elif line.startswith("DNS:") or ", DNS:" in line:
                info["san"] = [x.strip()[4:] for x in line.split(",") if x.strip().startswith("DNS:")][:100]
        try:
            info["days"] = int((ssl.cert_time_to_seconds(info["not_after"]) - time.time()) // 86400)
        except (ValueError, TypeError):
            pass
        out.append(info)
    return out


@bp.post("/net/ssl")
def net_ssl():
    rate_limit(2)
    d = core.json_body(request)
    host = clean_host(d.get("host"))
    try:
        port = int(d.get("port") or 443)
    except (TypeError, ValueError):
        port = 443
    check(1 <= port <= 65535, "Invalid port")
    if DEMO:
        now = time.time()
        fmt = lambda t: time.strftime("%b %d %H:%M:%S %Y GMT", time.gmtime(t))
        chain = [{"subject": f"CN={host}", "issuer": "CN=R11,O=Let's Encrypt,C=US", "not_before": fmt(now - 30 * 86400),
                  "not_after": fmt(now + 59 * 86400), "serial": "04A1F3C0D2E9B7", "sha256": "3B:9F:...:A2", "san": [host, "www." + host], "days": 59},
                 {"subject": "CN=R11,O=Let's Encrypt,C=US", "issuer": "CN=ISRG Root X1,O=Internet Security Research Group,C=US",
                  "not_before": fmt(now - 260 * 86400), "not_after": fmt(now + 835 * 86400), "serial": "8A7D3E", "sha256": "59:1E:...:7C", "san": [], "days": 835}]
        return ok({"host": host, "port": port, "ip": "93.184.216.34", "trusted": True, "verify_error": "", "protocol": "TLSv1.3",
                   "cipher": "TLS_AES_256_GCM_SHA384", "hostname_match": True, "chain": chain})
    ip = resolve_target(host)
    res = {"host": host, "port": port, "ip": ip, "trusted": False, "verify_error": "", "protocol": "", "cipher": "",
           "hostname_match": False, "chain": []}
    ctx = ssl.create_default_context()
    sni = None if re.match(r"^[\d.]+$|:", host) else host
    try:
        with socket.create_connection((ip, port), timeout=8) as s:
            with ctx.wrap_socket(s, server_hostname=sni or host) as t:
                res.update(trusted=True, hostname_match=True, protocol=t.version() or "", cipher=(t.cipher() or [""])[0])
    except ssl.SSLCertVerificationError as e:
        res["verify_error"] = e.verify_message or str(e)
    except (OSError, ssl.SSLError) as e:
        res["verify_error"] = str(e)[:300]
    if not res["protocol"]:
        try:
            ctx2 = ssl.create_default_context()
            ctx2.check_hostname = False
            ctx2.verify_mode = ssl.CERT_NONE
            with socket.create_connection((ip, port), timeout=8) as s:
                with ctx2.wrap_socket(s, server_hostname=sni) as t:
                    res.update(protocol=t.version() or "", cipher=(t.cipher() or [""])[0])
        except (OSError, ssl.SSLError) as e:
            check(False, f"TLS connection to {host}:{port} failed: {str(e)[:200]}")
    argv = ["openssl", "s_client", "-connect", f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}", "-showcerts"]
    if sni:
        argv += ["-servername", sni]
    code, out = core.run(argv, input="", timeout=20)
    res["chain"] = _parse_certs(out)
    return ok(res)


class _SNIHTTPS(http.client.HTTPSConnection):
    """Connect to a fixed IP but send SNI / verify for the real host name."""

    def __init__(self, ip, port, sni, **kw):
        super().__init__(ip, port, **kw)
        self._sni = sni

    def connect(self):
        sock = socket.create_connection((self.host, self.port), self.timeout)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self.sock = ctx.wrap_socket(sock, server_hostname=self._sni)


@bp.post("/net/http")
def net_http():
    rate_limit(2)
    d = core.json_body(request)
    url = str(d.get("url") or "").strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    method = "GET" if d.get("method") == "GET" else "HEAD"
    hops = []
    if DEMO:
        u = urllib.parse.urlsplit(url)
        host = clean_host(u.hostname or "")
        hops = [{"url": f"http://{host}/", "status": 301, "reason": "Moved Permanently", "ms": 42, "ip": "93.184.216.34",
                 "headers": [["Server", "nginx"], ["Location", f"https://{host}/"], ["Content-Length", "162"]]},
                {"url": f"https://{host}/", "status": 301, "reason": "Moved Permanently", "ms": 61, "ip": "93.184.216.34",
                 "headers": [["Server", "nginx"], ["Location", f"https://www.{host}/"], ["Strict-Transport-Security", "max-age=31536000"]]},
                {"url": f"https://www.{host}/", "status": 200, "reason": "OK", "ms": 88, "ip": "93.184.216.34",
                 "headers": [["Server", "nginx"], ["Content-Type", "text/html; charset=UTF-8"], ["Cache-Control", "max-age=600"],
                             ["Strict-Transport-Security", "max-age=31536000"], ["X-Frame-Options", "SAMEORIGIN"],
                             ["Content-Security-Policy", "default-src 'self'"], ["X-Content-Type-Options", "nosniff"]]}]
        return ok({"hops": hops, "final": hops[-1]["url"]})
    for _ in range(10):
        u = urllib.parse.urlsplit(url)
        check(u.scheme in ("http", "https") and u.hostname, "Enter an http(s) URL")
        host = clean_host(u.hostname)
        port = u.port or (443 if u.scheme == "https" else 80)
        ip = resolve_target(host)
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        conn = _SNIHTTPS(ip, port, host, timeout=10) if u.scheme == "https" else http.client.HTTPConnection(ip, port, timeout=10)
        t0 = time.time()
        try:
            hostport = host if port in (80, 443) else f"{host}:{port}"
            conn.request(method, path, headers={"Host": hostport, "User-Agent": "Mozilla/5.0 (EclatPanel HTTP inspector)",
                                                "Accept": "*/*"})
            r = conn.getresponse()
            r.read(65536) if method == "GET" else None
        except (OSError, http.client.HTTPException) as e:
            hops.append({"url": url, "status": 0, "reason": str(e)[:200], "ms": int((time.time() - t0) * 1000), "ip": ip, "headers": []})
            break
        finally:
            conn.close()
        hops.append({"url": url, "status": r.status, "reason": r.reason, "ms": int((time.time() - t0) * 1000), "ip": ip,
                     "headers": [[k, v[:2000]] for k, v in r.getheaders()][:80]})
        loc = r.getheader("Location")
        if r.status in (301, 302, 303, 307, 308) and loc:
            url = urllib.parse.urljoin(url, loc)
            continue
        break
    return ok({"hops": hops, "final": hops[-1]["url"] if hops else url})


@bp.post("/net/port")
def net_port():
    rate_limit()
    d = core.json_body(request)
    host = clean_host(d.get("host"))
    ports = []
    for p in str(d.get("ports") or d.get("port") or "").replace(",", " ").split()[:10]:
        check(p.isdigit() and 1 <= int(p) <= 65535, f"Invalid port {p}")
        ports.append(int(p))
    check(ports, "Enter one or more ports (up to 10)")
    ip = resolve_target(host)

    def probe(p):
        if DEMO:
            return {"port": p, "open": p in (22, 80, 443, 3306 if core.is_admin() else 443), "ms": 12 + p % 30, "error": ""}
        t0 = time.time()
        try:
            with socket.create_connection((ip, p), timeout=4):
                return {"port": p, "open": True, "ms": int((time.time() - t0) * 1000), "error": ""}
        except OSError as e:
            return {"port": p, "open": False, "ms": int((time.time() - t0) * 1000),
                    "error": "timed out (filtered)" if isinstance(e, socket.timeout) else (e.strerror or str(e))[:80]}
    with ThreadPoolExecutor(max_workers=10) as ex:
        res = list(ex.map(probe, ports))
    return ok({"host": host, "ip": ip, "results": res})


@bp.post("/net/ping")
def net_ping():
    rate_limit(2)
    host = clean_host(core.json_body(request).get("host"))
    ip = resolve_target(host)
    if DEMO:
        rows = "\n".join(f"64 bytes from {ip}: icmp_seq={i} ttl=56 time={11.2 + i * 0.37:.1f} ms" for i in range(1, 5))
        out = (f"PING {host} ({ip}) 56(84) bytes of data.\n{rows}\n\n--- {host} ping statistics ---\n"
               "4 packets transmitted, 4 received, 0% packet loss, time 3004ms\nrtt min/avg/max/mdev = 11.2/11.8/12.3/0.41 ms")
    else:
        check(core.which("ping"), "ping is not installed (apt install iputils-ping)")
        code, out = core.run(unpriv(["ping", "-c", "4", "-W", "2", "-i", "0.5", "-n", ip]), timeout=20)
        out = out.replace(ip, f"{ip}", 1)
    m = re.search(r"(\d+)% packet loss", out)
    a = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)", out)
    return ok({"host": host, "ip": ip, "output": out[:8000], "loss": int(m.group(1)) if m else None,
               "avg": float(a.group(2)) if a else None})


@bp.post("/net/traceroute")
def net_traceroute():
    rate_limit(4)
    host = clean_host(core.json_body(request).get("host"))
    ip = resolve_target(host)
    if DEMO:
        hops = ["10.0.0.1", "172.16.4.1", "195.66.224.21", "62.115.43.18", "213.248.70.2", "93.184.216.34"]
        out = f"traceroute to {host} ({ip}), 20 hops max, 60 byte packets\n" + "\n".join(
            f"{i + 1:>2}  {h}  {1.1 + i * 3.4:.3f} ms" for i, h in enumerate(hops))
    else:
        check(core.which("traceroute"), "traceroute is not installed (apt install traceroute)")
        code, out = core.run(unpriv(["traceroute", "-n", "-w", "2", "-q", "1", "-m", "20", ip]), timeout=60)
    return ok({"host": host, "ip": ip, "output": out[:12000]})


# =========================================================================== request inspector
TOKEN_RE = re.compile(r"^[a-f0-9]{32}$")
MAX_BINS = 10
MAX_REQS = 100
MAX_BODY = 64 * 1024


def get_bin(bid):
    return core.own(query("SELECT * FROM dev_bins WHERE id=?", (bid,), one=True), "Inspector")


@bp.get("/bins")
def bins_list():
    where, args = core.scope("b.owner_id")
    rows = query(f"SELECT b.*, (SELECT COUNT(*) FROM dev_bin_reqs r WHERE r.bin_id=b.id) AS n, "
                 f"(SELECT MAX(time) FROM dev_bin_reqs r WHERE r.bin_id=b.id) AS last FROM dev_bins b WHERE {where} ORDER BY b.id DESC", args)
    return ok(rows)


@bp.post("/bins")
def bins_create():
    u = core.me() or {"id": 0}
    oid = 0 if core.is_admin() else u["id"]
    n = query("SELECT COUNT(*) n FROM dev_bins WHERE owner_id=?", (oid,), one=True)["n"]
    check(n < MAX_BINS, f"Up to {MAX_BINS} inspector URLs per account - delete one first")
    d = core.json_body(request)
    name = re.sub(r"[^A-Za-z0-9 ._-]", "", str(d.get("name") or "Webhook test"))[:40] or "Webhook test"
    try:
        status = int(d.get("status") or 200)
    except (TypeError, ValueError):
        status = 200
    check(status in (200, 201, 202, 204, 400, 401, 403, 404, 410, 429, 500, 502, 503), "Unsupported response status")
    tok = secrets.token_hex(16)
    bid = execute("INSERT INTO dev_bins(owner_id,token,name,status,created) VALUES(?,?,?,?,?)", (oid, tok, name, status, int(time.time())))
    if DEMO:
        now = int(time.time())
        samples = [("POST", "", {"Content-Type": "application/json", "User-Agent": "GitHub-Hookshot/7c2a1b9", "X-GitHub-Event": "push",
                                 "X-Hub-Signature-256": "sha256=5b1c...e0"}, '{"ref":"refs/heads/main","after":"3f9a2c1","pusher":{"name":"dev"}}'),
                   ("POST", "plan=pro", {"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Stripe/1.0"}, "id=evt_1PZ&type=invoice.paid"),
                   ("GET", "ping=1", {"User-Agent": "curl/8.5.0", "Accept": "*/*"}, "")]
        for i, (m, qs, h, b) in enumerate(samples):
            execute("INSERT INTO dev_bin_reqs(bin_id,time,method,path,query,headers,body,ip,size,ctype) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (bid, now - 60 * (i + 1), m, f"/hook/{tok}", qs, json.dumps(list(h.items())), b, "203.0.113.%d" % (10 + i),
                     len(b), h.get("Content-Type", "")))
    oplog("inspector_create", name)
    return ok({"id": bid, "token": tok, "url": f"/hook/{tok}"}, "Inspector URL created")


@bp.post("/bins/<int:bid>/delete")
def bins_delete(bid):
    get_bin(bid)
    execute("DELETE FROM dev_bin_reqs WHERE bin_id=?", (bid,))
    execute("DELETE FROM dev_bins WHERE id=?", (bid,))
    return ok(msg="Inspector deleted")


@bp.post("/bins/<int:bid>/clear")
def bins_clear(bid):
    get_bin(bid)
    execute("DELETE FROM dev_bin_reqs WHERE bin_id=?", (bid,))
    return ok(msg="Requests cleared")


@bp.get("/bins/<int:bid>/requests")
def bins_requests(bid):
    b = get_bin(bid)
    try:
        since = int(request.args.get("since") or 0)
    except ValueError:
        since = 0
    rows = query("SELECT * FROM dev_bin_reqs WHERE bin_id=? AND id>? ORDER BY id DESC LIMIT ?", (bid, since, MAX_REQS))
    for r in rows:
        try:
            r["headers"] = json.loads(r["headers"] or "[]")
        except ValueError:
            r["headers"] = []
    return ok({"bin": b, "requests": rows})


@hook_bp.route("/hook/<token>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
@hook_bp.route("/hook/<token>/<path:sub>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def inspector_hook(token, sub=""):
    if not TOKEN_RE.match(token or ""):
        return jsonify({"ok": False, "msg": "not found"}), 404
    if not _hook_rate("bin:" + token, 60) or not _hook_rate("ip:" + (request.remote_addr or ""), 120):
        return jsonify({"ok": False, "msg": "rate limited"}), 429
    b = query("SELECT * FROM dev_bins WHERE token=?", (token,), one=True)
    if not b:
        return jsonify({"ok": False, "msg": "not found"}), 404
    size = request.content_length or 0
    raw = request.stream.read(MAX_BODY) if size or request.method in ("POST", "PUT", "PATCH", "DELETE") else b""
    try:
        from modules import panelsec
        ip = panelsec.client_ip()
    except Exception:  # noqa: BLE001
        ip = request.remote_addr or ""
    headers = [[k, v[:4000]] for k, v in request.headers.items()][:100]
    body = raw.decode("utf-8", errors="replace")
    execute("INSERT INTO dev_bin_reqs(bin_id,time,method,path,query,headers,body,ip,size,ctype) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (b["id"], int(time.time()), request.method, request.path[:500], request.query_string.decode("latin-1")[:2000],
             json.dumps(headers), body, ip, max(size, len(raw)), (request.content_type or "")[:200]))
    execute("DELETE FROM dev_bin_reqs WHERE bin_id=? AND id NOT IN (SELECT id FROM dev_bin_reqs WHERE bin_id=? ORDER BY id DESC LIMIT ?)",
            (b["id"], b["id"], MAX_REQS))
    st = b["status"] or 200
    if st == 204 or request.method == "HEAD":
        return "", st
    return jsonify({"ok": st < 400, "received": True, "id": token[:8]}), st


def on_customer_delete(uid):
    for b in query("SELECT id FROM dev_bins WHERE owner_id=?", (uid,)):
        execute("DELETE FROM dev_bin_reqs WHERE bin_id=?", (b["id"],))
    execute("DELETE FROM dev_bins WHERE owner_id=?", (uid,))
    execute("DELETE FROM dev_keys WHERE owner_id=?", (uid,))
