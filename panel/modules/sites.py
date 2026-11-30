"""Websites: Nginx vhosts, PHP-FPM, reverse proxy, SSL, backups, WordPress one-click."""
import os
import glob
import time
import shutil
import tarfile
import secrets
import tempfile
import urllib.request

from flask import Blueprint, request, send_file

import core
from core import ok, err, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("sites", __name__, url_prefix="/api/sites")

DEFAULT_INDEX = """<!doctype html><html><head><meta charset="utf-8"><title>{d}</title>
<style>body{{font-family:system-ui;background:#f4f7f5;display:grid;place-items:center;height:100vh;margin:0}}
.c{{text-align:center}}h1{{color:#20a53a}}</style></head><body><div class="c">
<h1>Site created successfully</h1><p>{d} is hosted by Eclatrecon Panel.</p>
<p>Upload your files to <code>{root}</code></p></div></body></html>"""


# --------------------------------------------------------------------------- helpers
def php_versions():
    if DEMO:
        return ["7.4", "8.1", "8.2", "8.3"]
    vers = [os.path.basename(os.path.dirname(p)) for p in glob.glob("/etc/php/*/fpm")]
    return sorted(vers, key=lambda v: [int(x) for x in v.split(".")])


def conf_path(domain):
    return os.path.join(core.NGINX_AVAIL, f"{domain}.conf")


def enabled_path(domain):
    return os.path.join(core.NGINX_ENABLED, f"{domain}.conf")


def ssl_paths(site):
    if site["ssl_type"] == "custom":
        d = os.path.join(core.SSL_DIR, site["domain"])
    else:
        d = f"/etc/letsencrypt/live/{site['domain']}"
    return os.path.join(d, "fullchain.pem"), os.path.join(d, "privkey.pem")


def get_site(sid):
    return core.own(query("SELECT * FROM sites WHERE id=?", (sid,), one=True), "Site")


def site_owner(site):
    u = core.user_by_id(site.get("owner_id") or 0)
    return u if u and u["role"] == "customer" else None


def php_socket(site):
    from modules.accounts import php_socket_for   # per-customer (or per-site) PHP-FPM master
    return php_socket_for(site)


def owned_backup_name(fname):
    """Customers may only touch backups of their own sites."""
    import re as _r
    m = _r.search(r"_(\d{8}_\d{6})\.tar\.gz$", fname or "")
    check(m, "Backup not found")
    core.own(query("SELECT * FROM sites WHERE domain=?", (fname[:m.start()],), one=True), "Backup")


def names(site):
    return " ".join([site["domain"]] + [a for a in site["aliases"].split() if a])


def render_vhost(site):
    root, d = site["root"], site["domain"]
    acme = f"    location ^~ /.well-known/acme-challenge/ {{ root {root}; allow all; }}\n"
    if site["type"] == "proxy":
        locs = f"""    location / {{
        proxy_pass http://127.0.0.1:{int(site['proxy_port'])};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300s;
    }}
"""
    elif site["type"] == "php" and site["php"]:
        locs = f"""    index index.php index.html index.htm;
    location / {{ try_files $uri $uri/ /index.php?$query_string; }}
    location ~ \\.php$ {{
        include snippets/fastcgi-php.conf;
        fastcgi_pass unix:{php_socket(site)};
        fastcgi_read_timeout 300;
    }}
"""
    else:
        locs = """    index index.html index.htm;
    location / { try_files $uri $uri/ =404; }
"""
    ext = os.path.join(core.VHOST_EXT_DIR, d)
    rw = os.path.join(ext, "rewrite.rules")
    if site["type"] != "proxy" and os.path.exists(rw):
        custom = core.read_file(rw).strip()
        locs = "\n".join(l for l in locs.split("\n") if not l.startswith("    location / {")) + \
            "    # URL rewrite rules\n" + "".join("    " + l + "\n" for l in custom.splitlines())
    common = f"""    root {root};
    include {ext}/*.conf;
    access_log {core.WWW_LOGS}/{d}.log;
    error_log {core.WWW_LOGS}/{d}.error.log;
    client_max_body_size 512m;
{acme}{locs}    location ~ /\\.(?!well-known) {{ deny all; }}
    location ~* \\.(jpg|jpeg|png|gif|ico|svg|webp|css|js|woff2?|ttf|mp4)$ {{ expires 30d; access_log {core.WWW_LOGS}/{d}.log; try_files $uri =404; }}
"""
    if site["type"] == "proxy":
        # static asset rule would bypass the proxy; keep it out for proxied apps
        common = common.replace(
            "    location ~* \\.(jpg|jpeg|png|gif|ico|svg|webp|css|js|woff2?|ttf|mp4)$ { expires 30d; access_log off; try_files $uri =404; }\n", "")
    header = f"# Managed by Eclatrecon Panel - {d}\n"
    if not site["ssl"]:
        return f"{header}server {{\n    listen 80;\n    listen [::]:80;\n    server_name {names(site)};\n{common}}}\n"
    cert, key = ssl_paths(site)
    ssl_block = f"""server {{
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name {names(site)};
    ssl_certificate {cert};
    ssl_certificate_key {key};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:EclatSSL:10m;
    ssl_session_timeout 1d;
    add_header Strict-Transport-Security "max-age=31536000" always;
{common}}}
"""
    if site["force_https"]:
        http_block = (f"server {{\n    listen 80;\n    listen [::]:80;\n    server_name {names(site)};\n{acme}"
                      f"    location / {{ return 301 https://$host$request_uri; }}\n}}\n")
    else:
        http_block = f"server {{\n    listen 80;\n    listen [::]:80;\n    server_name {names(site)};\n{common}}}\n"
    return header + http_block + ssl_block


def nginx_reload():
    code, out = core.run(["nginx", "-t"])
    if code != 0:
        return False, out
    core.run(["systemctl", "reload", "nginx"])
    return True, ""


def set_enabled(domain, on):
    link = enabled_path(domain)
    if os.path.lexists(link):
        os.remove(link)
    if on:
        if DEMO:
            shutil.copy(conf_path(domain), link)
        else:
            os.symlink(conf_path(domain), link)


def write_conf(site, content=None):
    """Write vhost, test nginx, roll back on failure."""
    path = conf_path(site["domain"])
    owner = site_owner(site)
    if owner and site.get("type") == "php" and site.get("php"):
        from modules.accounts import ensure_pool
        ensure_pool(owner, site["php"])
    old = core.read_file(path, None) if os.path.exists(path) else None
    core.write_file(path, content if content is not None else render_vhost(site))
    if site["enabled"]:
        set_enabled(site["domain"], True)
    good, out = nginx_reload()
    if not good:
        if old is None:
            os.remove(path)
            set_enabled(site["domain"], False)
        else:
            core.write_file(path, old)
        raise PanelError("Nginx config test failed, change reverted:\n" + out)


def parse_aliases(text, domain):
    out = []
    for a in (text or "").replace(",", " ").split():
        a = core.clean_domain(a)
        if a != domain and a not in out:
            out.append(a)
    return " ".join(out)


def site_payload(data, base=None):
    s = dict(base or {})
    typ = data.get("type", s.get("type", "php"))
    check(typ in ("php", "static", "proxy"), "Invalid site type")
    s["type"] = typ
    s["php"] = ""
    if typ == "php":
        php = data.get("php") or s.get("php") or (php_versions()[-1] if php_versions() else "")
        check(php in php_versions(), "PHP version not installed. Install it from App Store first.")
        s["php"] = php
    s["proxy_port"] = 0
    if typ == "proxy":
        try:
            port = int(data.get("proxy_port") or s.get("proxy_port") or 0)
        except ValueError:
            port = 0
        check(1 <= port <= 65535, "Enter the app port to proxy to (1-65535)")
        s["proxy_port"] = port
    if "aliases" in data:
        s["aliases"] = parse_aliases(data.get("aliases"), s["domain"])
    if "force_https" in data:
        s["force_https"] = 1 if data.get("force_https") else 0
    if "note" in data:
        s["note"] = str(data.get("note"))[:200]
    return s


# --------------------------------------------------------------------------- routes
@bp.get("/")
def list_sites():
    where, args = core.scope("s.owner_id")
    rows = query(f"SELECT s.*, COALESCE(u.username,'') AS owner FROM sites s LEFT JOIN users u ON u.id=s.owner_id "
                 f"WHERE {where} ORDER BY s.id DESC", args)
    froot = os.path.realpath(core.FILE_ROOT if core.is_admin() else core.home_of(core.me()))
    for r in rows:
        rel = os.path.relpath(os.path.realpath(r["root"]), froot).replace("\\", "/")
        r["root_v"] = "/" if rel == "." else ("/" + rel if not rel.startswith("..") else "/")
        r["ssl_expiry"] = ""
        if r["ssl"]:
            cert, _ = ssl_paths(r)
            code, out = core.run(["openssl", "x509", "-enddate", "-noout", "-in", cert])
            if code == 0 and "=" in out:
                r["ssl_expiry"] = out.split("=", 1)[1]
    return ok(rows)


@bp.get("/php")
def list_php():
    return ok(php_versions())


@bp.post("/")
def create_site():
    data = core.json_body(request)
    domain = core.clean_domain(data.get("domain"))
    check(not query("SELECT id FROM sites WHERE domain=?", (domain,), one=True), "Site already exists")
    owner = core.owner_for_new(data)
    core.check_limit("sites", owner)
    site = site_payload(data, {"domain": domain, "aliases": "", "force_https": 0, "note": ""})
    base = core.home_of(owner) if owner else core.WWW_ROOT
    site.update(root=os.path.join(base, domain), ssl=0, ssl_type="", enabled=1, owner_id=owner["id"] if owner else 0)
    os.makedirs(site["root"], exist_ok=True)
    if not os.listdir(site["root"]):
        core.write_file(os.path.join(site["root"], "index.html"),
                        DEFAULT_INDEX.format(d=domain, root=site["root"]))
    core.chown_owner(site["root"], owner)
    write_conf(site)
    sid = execute("INSERT INTO sites(domain,aliases,root,type,php,proxy_port,ssl,ssl_type,force_https,"
                  "enabled,note,created,owner_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (domain, site["aliases"], site["root"], site["type"], site["php"], site["proxy_port"],
                   0, "", site["force_https"], 1, site["note"], int(time.time()), site["owner_id"]))
    oplog("site_create", domain)
    result = {"id": sid}
    if data.get("create_db"):
        from modules.databases import create_database
        name = domain.replace(".", "_").replace("-", "_")[:16]
        if owner:
            name = f"{owner['username']}_{name}"[:32]
        result["db"] = create_database(name, name, core.gen_password(), "localhost", f"for {domain}", owner)
    return ok(result, "Site created")


@bp.post("/<int:sid>/update")
def update_site(sid):
    site = get_site(sid)
    new = site_payload(core.json_body(request), site)
    if new.get("force_https") and not new["ssl"]:
        new["force_https"] = 0
    write_conf(new)
    execute("UPDATE sites SET aliases=?,type=?,php=?,proxy_port=?,force_https=?,note=? WHERE id=?",
            (new["aliases"], new["type"], new["php"], new["proxy_port"], new["force_https"], new["note"], sid))
    oplog("site_update", site["domain"])
    return ok(msg="Site updated")


@bp.post("/<int:sid>/toggle")
def toggle_site(sid):
    site = get_site(sid)
    on = 0 if site["enabled"] else 1
    set_enabled(site["domain"], bool(on))
    nginx_reload()
    execute("UPDATE sites SET enabled=? WHERE id=?", (on, sid))
    oplog("site_start" if on else "site_stop", site["domain"])
    return ok({"enabled": on}, "Site started" if on else "Site stopped")


@bp.post("/<int:sid>/delete")
def delete_site(sid):
    site = get_site(sid)
    data = core.json_body(request)
    set_enabled(site["domain"], False)
    if os.path.exists(conf_path(site["domain"])):
        os.remove(conf_path(site["domain"]))
    nginx_reload()
    owner = site_owner(site)
    allowed = core.home_of(owner) if owner else core.WWW_ROOT
    if data.get("remove_files") and site["root"].startswith(allowed + os.sep) and os.path.isdir(site["root"]):
        shutil.rmtree(site["root"], ignore_errors=True)
    if site["ssl"] and site["ssl_type"] == "letsencrypt":
        core.run(["certbot", "delete", "--cert-name", site["domain"], "-n"])
    execute("DELETE FROM sites WHERE id=?", (sid,))
    # per-site snippets written by feature modules (rewrite, redirects, protection...)
    ext = os.path.join(core.VHOST_EXT_DIR, site["domain"])
    if os.path.isdir(ext) and os.path.basename(ext) == site["domain"]:
        shutil.rmtree(ext, ignore_errors=True)
    import sys
    for mname, m in list(sys.modules.items()):
        fn = getattr(m, "on_site_delete", None) if mname.startswith("modules.") else None
        if callable(fn):
            try:
                fn(site)
            except Exception as e:  # noqa: BLE001
                core.log.warning("%s.on_site_delete failed: %s", mname, e)
    oplog("site_delete", site["domain"])
    return ok(msg="Site deleted")


@bp.get("/<int:sid>/conf")
def get_conf(sid):
    site = get_site(sid)
    return ok(core.read_file(conf_path(site["domain"])))


@bp.post("/<int:sid>/conf")
def save_conf(sid):
    core.admin_only()
    site = get_site(sid)
    content = core.json_body(request).get("content", "")
    check(content.strip(), "Config is empty")
    write_conf(site, content)
    oplog("site_conf_edit", site["domain"])
    return ok(msg="Config saved and Nginx reloaded")


@bp.get("/<int:sid>/logs")
def site_logs(sid):
    site = get_site(sid)
    kind = ".error.log" if request.args.get("type") == "error" else ".log"
    return ok(core.tail(os.path.join(core.WWW_LOGS, site["domain"] + kind), 300))


# ----- SSL
@bp.post("/<int:sid>/ssl")
def issue_ssl(sid):
    site = get_site(sid)
    data = core.json_body(request)
    kind = data.get("type", "letsencrypt")
    core.check_feature("allow_ssl", site_owner(site), "SSL")
    if kind == "custom":
        cert, key = (data.get("cert") or "").strip(), (data.get("key") or "").strip()
        check(cert.startswith("-----BEGIN") and key.startswith("-----BEGIN"), "Paste a PEM certificate and key")
        d = os.path.join(core.SSL_DIR, site["domain"])
        core.write_file(os.path.join(d, "fullchain.pem"), cert + "\n", 0o600)
        core.write_file(os.path.join(d, "privkey.pem"), key + "\n", 0o600)
    else:
        check(site["enabled"], "Start the site before requesting a certificate")
        check(core.which("certbot") or DEMO, "certbot is not installed (App Store > Certbot)")
        email = core.get_setting("ssl_email", "")
        cmd = ["certbot", "certonly", "--webroot", "-w", site["root"], "--cert-name", site["domain"],
               "-n", "--agree-tos", "--keep-until-expiring", "--deploy-hook", "systemctl reload nginx"]
        cmd += ["-m", email] if email else ["--register-unsafely-without-email"]
        for n in names(site).split():
            if not n.startswith("*."):
                cmd += ["-d", n]
        code, out = core.run(cmd, timeout=180)
        if code != 0:
            raise PanelError("Let's Encrypt failed. Make sure the domain's DNS A record points to this "
                             "server and port 80 is open.\n\n" + out[-1500:])
    new = dict(site, ssl=1, ssl_type=kind, force_https=1 if data.get("force_https", True) else 0)
    write_conf(new)
    execute("UPDATE sites SET ssl=1, ssl_type=?, force_https=? WHERE id=?", (kind, new["force_https"], sid))
    oplog("ssl_issue", f"{site['domain']} ({kind})")
    return ok(msg="SSL enabled")


@bp.post("/<int:sid>/ssl/remove")
def remove_ssl(sid):
    site = get_site(sid)
    new = dict(site, ssl=0, force_https=0)
    write_conf(new)
    execute("UPDATE sites SET ssl=0, force_https=0, ssl_type='' WHERE id=?", (sid,))
    oplog("ssl_remove", site["domain"])
    return ok(msg="SSL disabled")


# ----- backups
def backup_dir():
    return os.path.join(core.BACKUP_DIR, "site")


def backup_file(name):
    name = os.path.basename(name or "")
    path = os.path.join(backup_dir(), name)
    check(name and os.path.isfile(path), "Backup not found")
    return path


def make_site_backup(site):
    name = f"{site['domain']}_{time.strftime('%Y%m%d_%H%M%S')}.tar.gz"
    with tarfile.open(os.path.join(backup_dir(), name), "w:gz") as tar:
        tar.add(site["root"], arcname=site["domain"])
    return name


@bp.post("/<int:sid>/backup")
def backup_site(sid):
    name = make_site_backup(get_site(sid))
    oplog("site_backup", name)
    return ok({"file": name}, "Backup created")


@bp.get("/<int:sid>/backups")
def list_backups(sid):
    site = get_site(sid)
    out = []
    for f in sorted(os.listdir(backup_dir()), reverse=True):
        if f.startswith(site["domain"] + "_"):
            st = os.stat(os.path.join(backup_dir(), f))
            out.append({"file": f, "size": st.st_size, "time": int(st.st_mtime)})
    return ok(out)


@bp.get("/backup/download")
def download_backup():
    owned_backup_name(os.path.basename(request.args.get("file") or ""))
    return send_file(backup_file(request.args.get("file")), as_attachment=True)


@bp.post("/backup/delete")
def delete_backup():
    owned_backup_name(os.path.basename(core.json_body(request).get("file") or ""))
    os.remove(backup_file(core.json_body(request).get("file")))
    return ok(msg="Backup deleted")


# ----- WordPress one-click
@bp.post("/<int:sid>/wordpress")
def install_wordpress(sid):
    site = get_site(sid)
    check(site["type"] == "php", "WordPress needs a PHP site")
    owner = site_owner(site)
    core.check_feature("allow_wp", owner, "WordPress installer")
    core.check_limit("dbs", owner)
    from modules.databases import create_database
    name = ("wp_" + site["domain"].replace(".", "_").replace("-", "_"))[:16]
    if owner:
        name = f"{owner['username']}_{name}"[:28]
    while query("SELECT id FROM databases WHERE name=?", (name,), one=True):
        name = name[:12] + secrets.token_hex(2)
    pw = core.gen_password()

    def step_db(w):
        create_database(name, name, pw, "localhost", f"WordPress {site['domain']}", owner)
        w(f"Database {name} created")

    def step_files(w):
        if DEMO:
            core.write_file(os.path.join(site["root"], "wp-config.php"), "<?php // demo\n")
            w("[demo] WordPress files simulated")
            return
        tmp = tempfile.mkdtemp()
        tgz = os.path.join(tmp, "wp.tar.gz")
        w("Downloading https://wordpress.org/latest.tar.gz ...")
        urllib.request.urlretrieve("https://wordpress.org/latest.tar.gz", tgz)
        with tarfile.open(tgz) as tar:
            tar.extractall(tmp, filter="data")
        src = os.path.join(tmp, "wordpress")
        for f in os.listdir(src):
            dst = os.path.join(site["root"], f)
            if os.path.isdir(dst):
                shutil.rmtree(dst)
            elif os.path.exists(dst):
                os.remove(dst)
            shutil.move(os.path.join(src, f), dst)
        idx = os.path.join(site["root"], "index.html")
        if os.path.exists(idx):
            os.remove(idx)
        cfg = core.read_file(os.path.join(site["root"], "wp-config-sample.php"))
        cfg = (cfg.replace("database_name_here", name).replace("username_here", name)
               .replace("password_here", pw))
        while "put your unique phrase here" in cfg:
            cfg = cfg.replace("put your unique phrase here", secrets.token_urlsafe(48), 1)
        core.write_file(os.path.join(site["root"], "wp-config.php"), cfg, 0o640)
        core.chown_owner(site["root"], owner)
        shutil.rmtree(tmp, ignore_errors=True)
        w("WordPress files installed. Open the site in a browser to finish setup.")

    tid = core.start_task(f"Install WordPress on {site['domain']}", [step_db, step_files])
    oplog("wordpress_install", site["domain"])
    return ok({"task": tid, "db": name, "db_password": pw}, "WordPress installation started")


# ----- Git deploy (clone / pull a repository into the site root, optional webhook)
import json as _json
import re as _re
import shlex as _shlex

REPO_RE = _re.compile(r"^(https://[\w.@:/~%+-]+|git@[\w.-]+:[\w./~-]+)$")
BRANCH_RE = _re.compile(r"^[\w./-]{1,100}$")
hook_bp = Blueprint("hooks", __name__)


def git_conf(sid):
    try:
        return _json.loads(core.get_setting(f"git_{sid}", "") or "{}")
    except ValueError:
        return {}


def git_deploy(site, g):
    root, q = site["root"], _shlex.quote
    owner = site_owner(site)
    tmp = f"/tmp/eclat-git-{site['id']}"
    steps = [
        f"export GIT_TERMINAL_PROMPT=0; if [ -d {q(root)}/.git ]; then git -C {q(root)} fetch --depth 1 origin {q(g['branch'])} && "
        f"git -C {q(root)} reset --hard FETCH_HEAD; else rm -rf {q(tmp)} && "
        f"git clone --depth 1 --branch {q(g['branch'])} {q(g['repo'])} {q(tmp)} && "
        f"cp -a {q(tmp)}/. {q(root)}/ && rm -rf {q(tmp)}; fi",
    ]
    steps = [core.run_as(owner, st) for st in steps]
    if g.get("after"):  # build command, e.g. composer install - runs as the site owner, never root for customers
        steps.append(core.run_as(owner, f"cd {q(root)} && {g['after']}"))
    who = owner["username"] if owner else "www-data"
    steps.insert(0, f"chown -R {who}:{who} {q(root)}")
    steps.append(f"chown -R {who}:{who} {q(root)}")
    tid = core.start_task(f"Git deploy {site['domain']} ({g['branch']})", steps)
    oplog("git_deploy", f"{site['domain']} {g['repo']}@{g['branch']}")
    return tid


@bp.get("/<int:sid>/git")
def git_get(sid):
    get_site(sid)
    g = git_conf(sid)
    return ok({**g, "installed": DEMO or core.which("git")})


@bp.post("/<int:sid>/git")
def git_save(sid):
    site = get_site(sid)
    core.check_feature("allow_git", site_owner(site), "Git deploy")
    d = core.json_body(request)
    repo, branch = (d.get("repo") or "").strip(), (d.get("branch") or "main").strip()
    check(REPO_RE.match(repo), "Repository must be an https:// or git@ URL")
    check(BRANCH_RE.match(branch), "Invalid branch name")
    after = str(d.get("after") or "").strip()
    check("\n" not in after, "Build command must be one line")
    g = git_conf(sid)
    g.update(repo=repo, branch=branch, after=after, token=g.get("token") or secrets.token_hex(16))
    core.set_setting(f"git_{sid}", _json.dumps(g))
    tid = git_deploy(site, g) if d.get("deploy") else None
    return ok({"task": tid, **g}, "Deploy started" if tid else "Saved")


@bp.post("/<int:sid>/git/deploy")
def git_deploy_now(sid):
    site, g = get_site(sid), git_conf(sid)
    check(g.get("repo"), "Set up the repository first")
    return ok({"task": git_deploy(site, g)}, "Deploy started")


@hook_bp.post("/hook/git/<int:sid>/<token>")
def git_webhook(sid, token):
    g = git_conf(sid)
    if not g.get("token") or not secrets.compare_digest(g["token"], token):
        return err("Invalid token", 403)
    site = query("SELECT * FROM sites WHERE id=?", (sid,), one=True)
    check(site, "Site not found")
    git_deploy(site, g)
    return ok(msg="Deploy started")
