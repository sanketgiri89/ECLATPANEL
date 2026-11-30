"""Per-website tools (cPanel / aaPanel style): URL rewrite presets, run directory, redirects,
protection (directory privacy, hotlink, IP rules, bad bots, basic WAF, rate limit), advanced nginx
options (index, error pages, bandwidth limit, CORS, security headers, gzip, browser cache, FastCGI
micro cache) and visitor statistics parsed from the site's access log.

Settings live in the `site_ext` table (JSON per site). Every change regenerates the snippets under
core.VHOST_EXT_DIR/<domain>/ (+ the http-level zones file) and calls sites.write_conf(); on an nginx
test failure all files are restored.
"""
import os
import re
import json
import time
import gzip
import random
import hashlib
import secrets
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO
from modules import sites

bp = Blueprint("siteext", __name__, url_prefix="/api/siteext")

core.ensure_schema("CREATE TABLE IF NOT EXISTS site_ext (site_id INTEGER PRIMARY KEY, data TEXT DEFAULT '{}', updated INTEGER)")

if DEMO:
    LIMITS_CONF = os.path.join(core.SERVER_DIR, "nginx", "conf.d", "eclat-limits.conf")
    CACHE_ROOT = os.path.join(core.SERVER_DIR, "cache", "fastcgi")
else:
    LIMITS_CONF = "/etc/nginx/conf.d/eclat-limits.conf"
    CACHE_ROOT = "/var/cache/nginx/eclat"

SOCK = "__PHP_SOCK__"          # replaced with the site's PHP-FPM socket when the vhost is rendered
FILES = ("rewrite.rules", "siteext-redirects.conf", "siteext-protect.conf", "siteext-adv.conf", "siteext.json")

PHP_PATHINFO = ("location ~ [^/]\\.php(/|$) {\n"
                "    fastcgi_split_path_info ^(.+?\\.php)(/.*)$;\n"
                "    if (!-f $document_root$fastcgi_script_name) { return 404; }\n"
                "    include fastcgi_params;\n"
                "    fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;\n"
                "    fastcgi_param PATH_INFO $fastcgi_path_info;\n"
                "    fastcgi_pass unix:" + SOCK + ";\n"
                "    fastcgi_read_timeout 300;\n}")


def deny(*paths):
    return "\n".join(f"location ^~ {p} {{ deny all; }}" for p in paths)


FRONT = "location / {{ try_files $uri $uri/ {}; }}"
# key: (label, rules, suggested run directory, needs php path-info)
PRESETS = {
    "default": ("Default (PHP front controller)", FRONT.format("/index.php?$query_string"), "", False),
    "wordpress": ("WordPress", FRONT.format("/index.php?$args") + "\nrewrite /wp-admin$ $scheme://$host$uri/ permanent;\n"
                  "location = /xmlrpc.php { deny all; }", "", False),
    "laravel": ("Laravel", FRONT.format("/index.php?$query_string") + "\nlocation = /favicon.ico { access_log off; log_not_found off; }\n"
                "location = /robots.txt { access_log off; log_not_found off; }", "public", False),
    "symfony": ("Symfony", FRONT.format("/index.php$is_args$args").replace("$uri/ ", ""), "public", False),
    "codeigniter": ("CodeIgniter", FRONT.format("/index.php$is_args$args") + "\n" + deny("/app/", "/system/", "/writable/"), "public", True),
    "yii2": ("Yii2", FRONT.format("/index.php$is_args$args"), "web", False),
    "cakephp": ("CakePHP", FRONT.format("/index.php?$args"), "webroot", False),
    "slim": ("Slim", FRONT.format("/index.php$is_args$args"), "public", False),
    "lumen": ("Lumen", FRONT.format("/index.php?$query_string"), "public", False),
    "drupal": ("Drupal", "location / { try_files $uri /index.php?$query_string; }\n"
               "location @rewrite { rewrite ^ /index.php; }\n"
               "location ^~ /sites/default/files/private/ { internal; }\n"
               "location = /core/install.php { deny all; }\n" + deny("/vendor/"), "", False),
    "joomla": ("Joomla", FRONT.format("/index.php?$args") + "\n" + deny("/administrator/cache/", "/administrator/logs/", "/logs/", "/tmp/"), "", False),
    "magento2": ("Magento 2", FRONT.format("/index.php$is_args$args") + "\n"
                 "location ^~ /static/ {\n    expires max;\n    location ~ ^/static/version\\d*/ { rewrite ^/static/version\\d*/(.*)$ /static/$1 last; }\n"
                 "    if (!-f $request_filename) { rewrite ^/static/(version\\d*/)?(.*)$ /static.php?resource=$2 last; }\n}\n"
                 "location ^~ /media/ { try_files $uri $uri/ /get.php$is_args$args; }\n"
                 + deny("/media/customer/", "/media/downloadable/", "/media/import/", "/app/", "/var/", "/setup/", "/update/"), "pub", False),
    "opencart": ("OpenCart", "location / { try_files $uri $uri/ @opencart; }\n"
                 "location @opencart { rewrite ^/(.+)$ /index.php?_route_=$1 last; }\n"
                 "rewrite ^/sitemap.xml$ /index.php?route=extension/feed/google_sitemap last;\n"
                 + deny("/system/storage/", "/system/logs/"), "", False),
    "prestashop": ("PrestaShop", "rewrite ^/api/?(.*)$ /webservice/dispatcher.php?url=$1 last;\n"
                   "rewrite ^/([0-9])(-[_a-zA-Z0-9-]*)?(-[0-9]+)?/.+\\.jpg$ /img/p/$1/$1$2$3.jpg last;\n"
                   "rewrite ^/([0-9])([0-9])(-[_a-zA-Z0-9-]*)?(-[0-9]+)?/.+\\.jpg$ /img/p/$1/$2/$1$2$3$4.jpg last;\n"
                   "rewrite ^/c/([0-9]+)(-[.*_a-zA-Z0-9-]*)(-[0-9]+)?/.+\\.jpg$ /img/c/$1$2$3.jpg last;\n"
                   + FRONT.format("/index.php?$args") + "\n" + deny("/app/", "/config/", "/var/", "/vendor/", "/translations/"), "", False),
    "whmcs": ("WHMCS-style", FRONT.format("/index.php?$query_string") + "\n" + deny("/vendor/", "/crons/", "/attachments/", "/downloads/", "/templates_c/"), "", False),
    "plain": ("Plain PHP (no front controller)", "location / { try_files $uri $uri/ =404; }", "", False),
    "nextcloud": ("Nextcloud", "location = /robots.txt { allow all; log_not_found off; access_log off; }\n"
                  "location = /.well-known/carddav { return 301 /remote.php/dav/; }\n"
                  "location = /.well-known/caldav { return 301 /remote.php/dav/; }\n"
                  "location ^~ /.well-known { return 301 /index.php$request_uri; }\n"
                  + deny("/build/", "/tests/", "/config/", "/lib/", "/3rdparty/", "/templates/", "/data/") + "\n"
                  "location / { try_files $uri $uri/ /index.php$request_uri; }", "", True),
    "mediawiki": ("MediaWiki", "location / { try_files $uri $uri/ @rewrite; }\n"
                  "location @rewrite { rewrite ^/(.*)$ /index.php?title=$1&$args; }\n" + deny("/maintenance/", "/cache/", "/includes/"), "", False),
    "phpbb": ("phpBB", "location / { try_files $uri $uri/ @rewriteapp; }\n"
              "location @rewriteapp { rewrite ^(.*)$ /app.php/$1 last; }\n"
              "location = /config.php { deny all; }\nlocation = /common.php { deny all; }\n"
              + deny("/cache/", "/files/", "/includes/", "/store/", "/vendor/", "/images/avatars/upload/"), "", True),
    "moodle": ("Moodle", "location / { try_files $uri $uri/ =404; }\n" + deny("/dataroot/", "/moodledata/") +
               "\nlocation = /config.php { deny all; }", "", True),
    "discuz": ("Discuz!", "rewrite ^([^\\.]*)/topic-(.+)\\.html$ $1/portal.php?mod=topic&topic=$2 last;\n"
               "rewrite ^([^\\.]*)/article-([0-9]+)-([0-9]+)\\.html$ $1/portal.php?mod=view&aid=$2&page=$3 last;\n"
               "rewrite ^([^\\.]*)/forum-(\\w+)-([0-9]+)\\.html$ $1/forum.php?mod=forumdisplay&fid=$2&page=$3 last;\n"
               "rewrite ^([^\\.]*)/thread-([0-9]+)-([0-9]+)-([0-9]+)\\.html$ $1/forum.php?mod=viewthread&tid=$2&extra=page%3D$4&page=$3 last;\n"
               "rewrite ^([^\\.]*)/group-([0-9]+)-([0-9]+)\\.html$ $1/forum.php?mod=group&fid=$2&page=$3 last;\n"
               "rewrite ^([^\\.]*)/space-(username|uid)-(.+)\\.html$ $1/home.php?mod=space&$2=$3 last;\n"
               "rewrite ^([^\\.]*)/blog-([0-9]+)-([0-9]+)\\.html$ $1/home.php?mod=space&uid=$2&do=blog&id=$3 last;\n"
               "location / { try_files $uri $uri/ =404; }", "", False),
    "thinkphp": ("ThinkPHP", "location / {\n    if (!-e $request_filename) { rewrite ^(.*)$ /index.php?s=$1 last; }\n}", "public", True),
    "typecho": ("Typecho", "location / {\n    if (!-e $request_filename) { rewrite ^(.*)$ /index.php$1 last; }\n}", "", True),
    "grav": ("Grav", FRONT.format("/index.php?$query_string") + "\n"
             + deny("/user/accounts/", "/user/config/", "/cache/", "/logs/", "/backup/", "/system/", "/vendor/", "/bin/"), "", False),
    "october": ("October / Winter CMS", "location / { try_files $uri /index.php$is_args$args; }\n"
                "location ^~ /storage/app/uploads/public/ { try_files $uri =404; }\n"
                "location ^~ /storage/app/media/ { try_files $uri =404; }\n"
                "location ^~ /storage/app/resized/ { try_files $uri =404; }\n"
                "location ^~ /storage/temp/public/ { try_files $uri =404; }\n"
                + deny("/storage/", "/vendor/", "/config/", "/bootstrap/", "/tests/"), "", False),
    "kirby": ("Kirby", FRONT.format("/index.php$is_args$args") + "\n" + deny("/content/", "/site/", "/kirby/"), "", False),
    "spa": ("SPA (React / Vue / Angular history mode)", "location / { try_files $uri $uri/ /index.html; }", "", False),
    "static": ("Static site", "location / { try_files $uri $uri/ =404; }", "", False),
    "yourls": ("YOURLS", "location / { try_files $uri $uri/ /yourls-loader.php$is_args$args; }\n" + deny("/user/", "/includes/"), "", False),
    "dokuwiki": ("DokuWiki", "location / { try_files $uri $uri/ @dokuwiki; }\n"
                 "location @dokuwiki { rewrite ^/_media/(.*) /lib/exe/fetch.php?media=$1 last; "
                 "rewrite ^/_detail/(.*) /lib/exe/detail.php?media=$1 last; rewrite ^/_export/([^/]+)/(.*) /doku.php?do=export_$1&id=$2 last; "
                 "rewrite ^/(.*) /doku.php?id=$1&$args last; }\n" + deny("/data/", "/conf/", "/bin/", "/inc/", "/vendor/"), "", False),
    "flarum": ("Flarum", FRONT.format("/index.php?$query_string") + "\n" + deny("/vendor/", "/storage/"), "public", False),
    "typo3": ("TYPO3", FRONT.format("/index.php$is_args$args") + "\n" + deny("/fileadmin/_temp_/", "/typo3conf/"), "public", False),
    "custom": ("Custom rules", "", "", False),
}

# directives a customer may use in custom rewrite rules (admin is unrestricted)
CUSTOM_OK = {"location", "try_files", "rewrite", "return", "if", "set", "break", "index", "expires",
             "add_header", "deny", "allow", "error_page", "internal", "autoindex", "default_type", "charset",
             "log_not_found", "limit_except", "valid_referers", "gzip_static", "etag", "types", "rewrite_log"}

PATH_RE = re.compile(r"^/[A-Za-z0-9._~%/-]{0,200}$")
URL_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?(/[^\s;{}\"'$\\`<>]*)?$")
ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?$")
RUNDIR_RE = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$")
HTUSER_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
EXT_RE = re.compile(r"^[a-z0-9]{1,8}$")
BOT_RE = re.compile(r"^[A-Za-z0-9._ -]{2,40}$")
INDEX_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
EXPIRES = ("off", "1h", "12h", "1d", "7d", "30d", "90d", "365d", "max")
ERROR_CODES = ("403", "404", "500", "502", "503")
DEFAULT_BOTS = ["AhrefsBot", "SemrushBot", "MJ12bot", "DotBot", "BLEXBot", "PetalBot", "Bytespider", "MegaIndex",
                "serpstatbot", "DataForSeoBot", "zgrab", "masscan", "sqlmap", "nikto", "python-requests"]


def defaults():
    return {
        "rewrite": {"preset": "", "custom": "", "rundir": ""},
        "redirects": {"rules": [], "www": ""},
        "protect": {"dirs": [], "hotlink": {"on": False, "domains": "", "exts": "jpg jpeg png gif webp svg mp4 mp3"},
                    "ip": {"mode": "deny", "list": []}, "bots": {"on": False, "list": list(DEFAULT_BOTS)},
                    "waf": False, "rate": {"on": False, "rps": 10, "burst": 20}},
        "adv": {"index": "", "errors": {}, "limit": {"on": False, "rate_kb": 0, "conn": 0},
                "cors": {"on": False, "origin": "*"}, "sec_headers": False, "gzip": False, "expires": "30d",
                "fcgi": {"on": False, "valid": 10}},
    }


def merge(base, over):
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            merge(base[k], v)
        else:
            base[k] = v
    return base


def load_cfg(sid):
    row = query("SELECT data FROM site_ext WHERE site_id=?", (sid,), one=True)
    try:
        return merge(defaults(), json.loads(row["data"]) if row else {})
    except ValueError:
        return defaults()


def save_cfg(sid, cfg):
    execute("INSERT INTO site_ext(site_id,data,updated) VALUES(?,?,?) ON CONFLICT(site_id) DO UPDATE SET "
            "data=excluded.data, updated=excluded.updated", (sid, json.dumps(cfg), int(time.time())))


def ext_dir(site):
    return os.path.join(core.VHOST_EXT_DIR, site["domain"])


def as_bool(v):
    return v in (True, 1, "1", "true", "on", "yes")


def as_int(v, lo, hi, name):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise PanelError(f"{name} must be a number")
    check(lo <= n <= hi, f"{name} must be between {lo} and {hi}")
    return n


def words(v):
    if isinstance(v, list):
        v = " ".join(str(x) for x in v)
    return [w for w in re.split(r"[\s,]+", str(v or "")) if w]


def nx_re(s):
    """Escape literal text for a PCRE inside an nginx config (input already validated)."""
    return re.escape(s).replace("\\ ", "\\s")


# --------------------------------------------------------------------------- htpasswd (apr1 md5-crypt)
ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def apr1(password, salt=None):
    salt = salt or "".join(secrets.choice(ITOA64) for _ in range(8))
    pw, s, magic = password.encode(), salt.encode(), b"$apr1$"
    ctx = pw + magic + s
    fin = hashlib.md5(pw + s + pw).digest()
    for pl in range(len(pw), 0, -16):
        ctx += fin[:min(16, pl)]
    i = len(pw)
    while i:
        ctx += b"\0" if i & 1 else pw[:1]
        i >>= 1
    fin = hashlib.md5(ctx).digest()
    for i in range(1000):
        c = pw if i & 1 else fin
        if i % 3:
            c += s
        if i % 7:
            c += pw
        c += fin if i & 1 else pw
        fin = hashlib.md5(c).digest()

    def to64(v, n):
        out = ""
        for _ in range(n):
            out += ITOA64[v & 0x3f]
            v >>= 6
        return out
    f = fin
    enc = "".join(to64((f[a] << 16) | (f[b] << 8) | f[c], 4) for a, b, c in ((0, 6, 12), (1, 7, 13), (2, 8, 14), (3, 9, 15), (4, 10, 5)))
    return f"$apr1${salt}${enc}{to64(f[11], 2)}"


def dir_slug(path):
    return re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_") or "root"


# --------------------------------------------------------------------------- snippet builders
def build_rewrite(site, cfg):
    r = cfg["rewrite"]
    if not r.get("preset") or site["type"] == "proxy":
        return None
    if r["preset"] == "custom":
        rules = r.get("custom", "").strip()
    else:
        _, rules, _, pathinfo = PRESETS[r["preset"]]
        if pathinfo and site["type"] == "php":
            rules += "\n" + PHP_PATHINFO
    return f"# {PRESETS[r['preset']][0]} (Eclatrecon Panel)\n{rules}\n" if rules else None


def build_redirects(site, cfg):
    rd, out = cfg["redirects"], []
    d = site["domain"]
    if rd.get("www") == "to_root":
        out.append(f"if ($host = www.{d}) {{ return 301 $scheme://{d}$request_uri; }}")
    elif rd.get("www") == "to_www":
        out.append(f"if ($host = {d}) {{ return 301 $scheme://www.{d}$request_uri; }}")
    for r in rd.get("rules", []):
        code, target, keep = int(r["code"]), r["target"], r.get("keep")
        flag = "permanent" if code == 301 else "redirect"
        if not r["src"]:   # whole domain (keep ACME challenges reachable)
            tgt = target.rstrip("/") + "$request_uri" if keep else target
            out.append(f'if ($request_uri !~ "^/\\.well-known/acme-challenge/") {{ return {code} {tgt}; }}')
            continue
        base = r["src"].rstrip("/")
        if keep:
            out.append(f"rewrite ^{nx_re(base)}(/.*)?$ {target.rstrip('/')}$1 {flag};")
        else:
            out.append(f"rewrite ^{nx_re(base)}/?$ {target} {flag};")
    return "# Redirects (Eclatrecon Panel)\n" + "\n".join(out) + "\n" if out else None


def build_protect(site, cfg, files):
    p, out = cfg["protect"], []
    ip = p["ip"]
    if ip.get("list"):
        if ip.get("mode") == "allow":
            out += [f"allow {a};" for a in ip["list"]] + ["deny all;"]
        else:
            out += [f"deny {a};" for a in ip["list"]]
    if p["bots"].get("on") and p["bots"].get("list"):
        out.append(f'if ($http_user_agent ~* "({"|".join(nx_re(b) for b in p["bots"]["list"])})") {{ return 403; }}')
    if p.get("waf"):
        out += [
            '# basic WAF',
            'if ($query_string ~* "(union(\\s|%20|\\+|/\\*.*\\*/)+(all(\\s|%20|\\+)+)?select|select(\\s|%20|\\+)+.*(\\s|%20|\\+)from|'
            'insert(\\s|%20|\\+)+into|drop(\\s|%20|\\+)+(table|database)|information_schema|sleep\\(|benchmark\\(|load_file\\(|into(\\s|%20|\\+)+outfile)") { return 403; }',
            'if ($query_string ~* "((<|%3C)(\\s|%20)*(script|iframe|svg|img|object|embed)|javascript:|vbscript:|onerror(\\s|%20)*=|onload(\\s|%20)*=|document\\.cookie)") { return 403; }',
            'if ($request_uri ~* "(\\.\\./|\\.\\.%2f|%2e%2e%2f|%2e%2e/|/etc/passwd|proc/self/environ|%00)") { return 403; }',
            'location ~* (^|/)(\\.env|\\.git|\\.svn|\\.hg|\\.DS_Store|\\.htpasswd|\\.user\\.ini|composer\\.(json|lock)|package(-lock)?\\.json|yarn\\.lock|'
            'wp-config\\.php\\.(bak|old|save|swp|orig|txt)|web\\.config|phpinfo\\.php)$ { deny all; }',
            'location ~* \\.(sql|sqlite|sqlite3|bak|old|swp|orig|dist)$ { deny all; }',
        ]
    if p["rate"].get("on"):
        out += [f"limit_req zone=eclat_req_{site['id']} burst={int(p['rate']['burst'])} nodelay;", "limit_req_status 429;"]
    hl = p["hotlink"]
    if hl.get("on") and hl.get("exts"):
        exts = "|".join(words(hl["exts"]))
        out.append(f"location ~* \\.({exts})$ {{\n    valid_referers none blocked server_names {' '.join(words(hl.get('domains')))};\n"
                   f"    if ($invalid_referer) {{ return 403; }}\n    expires 30d;\n    try_files $uri =404;\n}}".replace(" ;", ";"))
    for dd in p.get("dirs", []):
        if not dd.get("users"):
            continue
        hp = os.path.join(ext_dir(site), f"htpasswd-{dir_slug(dd['path'])}")
        files[hp] = "".join(f"{u['user']}:{u['hash']}\n" for u in dd["users"])
        loc = dd["path"].rstrip("/") + "/"
        inner = f"    auth_basic \"Restricted area\";\n    auth_basic_user_file {hp.replace(os.sep, '/')};\n"
        if site["type"] == "php" and site.get("php"):
            inner += ("    try_files $uri $uri/ /index.php?$query_string;\n"
                      f"    location ~ \\.php$ {{\n        include snippets/fastcgi-php.conf;\n"
                      f"        fastcgi_pass unix:{sites.php_socket(site)};\n    }}\n")
        elif site["type"] == "proxy":
            inner += (f"    proxy_pass http://127.0.0.1:{int(site['proxy_port'])};\n    proxy_set_header Host $host;\n"
                      "    proxy_set_header X-Real-IP $remote_addr;\n    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
                      "    proxy_set_header X-Forwarded-Proto $scheme;\n")
        else:
            inner += "    try_files $uri $uri/ =404;\n"
        out.append(f"location ^~ {loc} {{\n{inner}}}")
    return "# Protection (Eclatrecon Panel)\n" + "\n".join(out) + "\n" if out else None


def build_adv(site, cfg):
    a, out = cfg["adv"], []
    for code, page in sorted(a.get("errors", {}).items()):
        out.append(f"error_page {code} {page};")
    lim = a["limit"]
    if lim.get("on"):
        if lim.get("rate_kb"):
            out.append(f"limit_rate {int(lim['rate_kb'])}k;")
        if lim.get("conn"):
            out += [f"limit_conn eclat_conn_{site['id']} {int(lim['conn'])};", "limit_conn_status 503;"]
    if a["cors"].get("on"):
        out += [f'add_header Access-Control-Allow-Origin "{a["cors"].get("origin") or "*"}" always;',
                'add_header Access-Control-Allow-Methods "GET, POST, PUT, PATCH, DELETE, OPTIONS" always;',
                'add_header Access-Control-Allow-Headers "Authorization, Content-Type, X-Requested-With" always;',
                "if ($request_method = OPTIONS) { return 204; }"]
    if a.get("sec_headers"):
        out += ['add_header X-Frame-Options "SAMEORIGIN" always;', 'add_header X-Content-Type-Options "nosniff" always;',
                'add_header Referrer-Policy "strict-origin-when-cross-origin" always;',
                'add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;']
    if a.get("gzip"):
        out += ["gzip on;", "gzip_vary on;", "gzip_proxied any;", "gzip_comp_level 5;", "gzip_min_length 1024;",
                "gzip_types text/plain text/css text/xml text/javascript application/javascript application/json "
                "application/xml application/rss+xml image/svg+xml font/ttf font/otf;"]
    if a["fcgi"].get("on") and site["type"] == "php":
        out += ["# FastCGI micro cache",
                "set $eclat_nocache 0;",
                "if ($request_method = POST) { set $eclat_nocache 1; }",
                'if ($query_string != "") { set $eclat_nocache 1; }',
                'if ($request_uri ~* "(/wp-admin/|/wp-login\\.php|/xmlrpc\\.php|/admin|/login|/cart|/checkout|/my-account|/feed)") { set $eclat_nocache 1; }',
                'if ($http_cookie ~* "(wordpress_logged_in|wp-postpass|comment_author|woocommerce_items_in_cart|PHPSESSID|laravel_session)") { set $eclat_nocache 1; }',
                f"fastcgi_cache eclat_fc_{site['id']};",
                'fastcgi_cache_key "$scheme$request_method$host$request_uri";',
                f"fastcgi_cache_valid 200 301 302 {int(a['fcgi']['valid'])}s;",
                "fastcgi_cache_use_stale error timeout updating http_500 http_503;",
                "fastcgi_cache_lock on;",
                "fastcgi_cache_bypass $eclat_nocache;",
                "fastcgi_no_cache $eclat_nocache;",
                "add_header X-Eclat-Cache $upstream_cache_status;"]
    return "# Advanced (Eclatrecon Panel)\n" + "\n".join(out) + "\n" if out else None


def build_overrides(site, cfg):
    o = {}
    if cfg["rewrite"].get("rundir") and site["type"] != "proxy":
        o["rundir"] = cfg["rewrite"]["rundir"]
    if cfg["adv"].get("index") and site["type"] != "proxy":
        o["index"] = cfg["adv"]["index"]
    if cfg["adv"].get("expires", "30d") != "30d":
        o["expires"] = cfg["adv"]["expires"]
    return json.dumps(o) if o else None


def cache_dir(site):
    return os.path.join(CACHE_ROOT, site["domain"])


def build_limits(override_sid=None, override_cfg=None):
    """http-level zones for every site (rate limit, connection limit, FastCGI cache)."""
    lines = ["# Managed by Eclatrecon Panel (per-site tools) - http level zones"]
    rows = {r["site_id"]: r for r in query("SELECT site_id FROM site_ext")}
    if override_sid:
        rows[override_sid] = {"site_id": override_sid}
    for sid in sorted(rows):
        s = query("SELECT * FROM sites WHERE id=?", (sid,), one=True)
        if not s:
            continue
        cfg = override_cfg if sid == override_sid else load_cfg(sid)
        if cfg["protect"]["rate"].get("on"):
            lines.append(f"limit_req_zone $binary_remote_addr zone=eclat_req_{sid}:10m rate={int(cfg['protect']['rate']['rps'])}r/s;")
        if cfg["adv"]["limit"].get("on") and cfg["adv"]["limit"].get("conn"):
            lines.append(f"limit_conn_zone $binary_remote_addr zone=eclat_conn_{sid}:10m;")
        if cfg["adv"]["fcgi"].get("on") and s["type"] == "php":
            cd = cache_dir(s)
            os.makedirs(cd, exist_ok=True)
            if not DEMO:
                core.run(["chown", "www-data:www-data", cd])
            lines.append(f"fastcgi_cache_path {cd.replace(os.sep, '/')} levels=1:2 keys_zone=eclat_fc_{sid}:32m max_size=512m inactive=60m use_temp_path=off;")
    return "\n".join(lines) + "\n"


def snapshot(paths):
    return {p: (core.read_file(p, None) if os.path.exists(p) else None) for p in paths}


def restore(snap):
    for p, content in snap.items():
        if content is None:
            if os.path.exists(p):
                os.remove(p)
        else:
            core.write_file(p, content)


def regenerate(site, cfg, save=True):
    """Write all snippets for this site from cfg, test + reload nginx, roll everything back on failure."""
    d = ext_dir(site)
    files = {os.path.join(d, f): None for f in FILES}
    for old in (os.listdir(d) if os.path.isdir(d) else []):
        if old.startswith("htpasswd-"):
            files[os.path.join(d, old)] = None
    files[os.path.join(d, "rewrite.rules")] = build_rewrite(site, cfg)
    files[os.path.join(d, "siteext-redirects.conf")] = build_redirects(site, cfg)
    files[os.path.join(d, "siteext-protect.conf")] = build_protect(site, cfg, files)
    files[os.path.join(d, "siteext-adv.conf")] = build_adv(site, cfg)
    files[os.path.join(d, "siteext.json")] = build_overrides(site, cfg)
    files[LIMITS_CONF] = build_limits(site["id"], cfg)
    snap = snapshot(files)
    try:
        for p, content in files.items():
            if content is None:
                if os.path.exists(p):
                    os.remove(p)
            else:
                core.write_file(p, content, 0o640 if os.path.basename(p).startswith("htpasswd-") else 0o644)
                if os.path.basename(p).startswith("htpasswd-") and not DEMO:
                    core.run(["chown", "root:www-data", p])
        sites.write_conf(site)
    except Exception:
        restore(snap)
        raise
    if save:
        save_cfg(site["id"], cfg)


def apply_rewrite(site_id, preset_key, rundir=None):
    """Internal API (e.g. the one-click installer): set a rewrite preset on a site, no ownership check.
    rundir=None keeps the current run directory; pass "" to clear it or e.g. "public"."""
    check(preset_key in PRESETS and preset_key != "custom", "Unknown rewrite preset")
    site = query("SELECT * FROM sites WHERE id=?", (site_id,), one=True)
    check(site, "Site not found")
    cfg = load_cfg(site_id)
    cfg["rewrite"]["preset"] = preset_key
    if rundir is not None:
        cfg["rewrite"]["rundir"] = clean_rundir(site, rundir, create=True)
    regenerate(site, cfg)
    return True


def clean_rundir(site, v, create=False):
    v = str(v or "").strip().strip("/")
    if not v:
        return ""
    check(RUNDIR_RE.match(v) and ".." not in v.split("/"), "Run directory must be a sub folder like public or web")
    full = os.path.realpath(os.path.join(site["root"], v))
    check(full.startswith(os.path.realpath(site["root"]) + os.sep), "Run directory must be inside the site folder")
    if create and not os.path.isdir(full):
        os.makedirs(full, exist_ok=True)
    return v


# --------------------------------------------------------------------------- vhost overrides
# render_vhost always emits `root <site root>;`, a fixed index list and `expires 30d` for assets; nginx
# rejects duplicate root directives in one block, so those three settings are applied by post-processing
# the rendered vhost (stored in <ext>/siteext.json). The PHP socket placeholder is resolved here too.
_orig_render = getattr(sites.render_vhost, "_siteext_orig", sites.render_vhost)


def render_vhost(site):
    out = _orig_render(site)
    d = os.path.join(core.VHOST_EXT_DIR, site["domain"])
    if SOCK in out:
        out = out.replace(SOCK, sites.php_socket(site))
    try:
        o = json.loads(core.read_file(os.path.join(d, "siteext.json"), "") or "{}")
    except ValueError:
        o = {}
    if o.get("rundir") and site["type"] != "proxy":
        new_root = site["root"].rstrip("/\\") + "/" + o["rundir"]
        out = out.replace(f"    root {site['root']};\n", f"    root {new_root};\n")
    if o.get("index") and site["type"] != "proxy":
        out = re.sub(r"(?m)^    index [^;\n]*;$", lambda m: "    index " + o["index"] + ";", out)
    if o.get("expires"):
        out = out.replace("{ expires 30d; access_log off;", "{ expires " + o["expires"] + "; access_log off;")
    # keep the PHP socket of protected directories in sync with the site's current PHP version
    pf = os.path.join(d, "siteext-protect.conf")
    if site["type"] == "php" and site.get("php") and os.path.exists(pf):
        txt = core.read_file(pf)
        new = re.sub(r"fastcgi_pass unix:[^;]+;", lambda m: f"fastcgi_pass unix:{sites.php_socket(site)};", txt)
        if new != txt:
            core.write_file(pf, new)
    return out


render_vhost._siteext_orig = _orig_render
sites.render_vhost = render_vhost


# --------------------------------------------------------------------------- validation of input
def validate_custom(text):
    text = str(text or "").replace("\r", "")
    check(text.strip(), "Enter your custom rules")
    check(len(text) <= 20000, "Custom rules are too long")
    # tokenizer following nginx's own rules (ngx_conf_read_token): braces only count between tokens or
    # when "{" ends a word; "}" inside a word, quoted strings and comments are literal; "${" is a variable.
    depth, i, n, word, expect, directives = 0, 0, len(text), False, True, []
    while i < n:
        ch = text[i]
        if word:
            if ch == "\\":
                i += 1
            elif ch == "$" and text[i + 1:i + 2] == "{":
                i += 1
            elif ch in " \t\n;":
                word, expect = False, ch == ";" or expect
            elif ch == "{":
                word, expect, depth = False, True, depth + 1
        elif ch == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "{" or ch == "}":
            depth += 1 if ch == "{" else -1
            expect = True
            check(depth >= 0, "Unbalanced braces in custom rules")
        elif ch == ";":
            expect = True
        elif ch in "\"'":
            start = i
            i += 1
            while i < n and text[i] != ch:
                i += 2 if text[i] == "\\" else 1
            check(i < n, "Unterminated quoted string in custom rules")
            if expect:
                directives.append(text[start:i + 1])
                expect = False
        elif ch not in " \t\n":
            word = True
            if expect:
                directives.append(re.match(r"[^\s;{]*", text[i:]).group(0))
                expect = False
        i += 1
    check(depth == 0, "Unbalanced braces in custom rules")
    if not core.is_admin():
        for d in directives:
            if d not in CUSTOM_OK:
                raise PanelError(f"Directive '{d[:40]}' is not allowed in custom rules")
    return text.strip()


def public_cfg(cfg):
    c = json.loads(json.dumps(cfg))
    for d in c["protect"]["dirs"]:
        d["users"] = [u["user"] for u in d.get("users", [])]
    return c


def ctx(sid):
    site = sites.get_site(sid)   # ownership check (customers: only their own sites)
    return site, load_cfg(sid)


# --------------------------------------------------------------------------- routes
@bp.get("/presets")
def presets():
    return ok([{"key": k, "label": v[0], "rules": v[1], "rundir": v[2]} for k, v in PRESETS.items()])


@bp.get("/<int:sid>")
def get_ext(sid):
    site, cfg = ctx(sid)
    rw = os.path.join(ext_dir(site), "rewrite.rules")
    return ok({"cfg": public_cfg(cfg), "type": site["type"], "domain": site["domain"],
               "presets": [{"key": k, "label": v[0], "rules": v[1], "rundir": v[2]} for k, v in PRESETS.items()],
               "rules": core.read_file(rw) if os.path.exists(rw) else "",
               "cache_dir": cache_dir(site) if cfg["adv"]["fcgi"].get("on") else ""})


@bp.post("/<int:sid>/rewrite")
def save_rewrite(sid):
    site, cfg = ctx(sid)
    check(site["type"] != "proxy", "Rewrite rules apply to PHP and static sites (not reverse proxies)")
    d = core.json_body(request)
    preset = d.get("preset") or ""
    check(preset == "" or preset in PRESETS, "Unknown preset")
    cfg["rewrite"]["preset"] = preset
    if preset == "custom":
        cfg["rewrite"]["custom"] = validate_custom(d.get("custom"))
    if "rundir" in d:
        cfg["rewrite"]["rundir"] = clean_rundir(site, d.get("rundir"), create=as_bool(d.get("create_dir", True)))
    regenerate(site, cfg)
    oplog("site_rewrite", f"{site['domain']} {preset or 'default'}")
    return ok(msg="Rewrite rules saved and Nginx reloaded")


@bp.post("/<int:sid>/redirects")
def save_redirects(sid):
    site, cfg = ctx(sid)
    d = core.json_body(request)
    www = d.get("www", cfg["redirects"].get("www", ""))
    check(www in ("", "to_www", "to_root"), "Invalid www option")
    rules = []
    for r in (d.get("rules") if isinstance(d.get("rules"), list) else cfg["redirects"]["rules"])[:100]:
        src = str(r.get("src") or "").strip()
        if src in ("*", "/*"):
            src = ""
        target = str(r.get("target") or "").strip()
        check(src == "" or PATH_RE.match(src), f"Invalid source path: {src} (must start with /)")
        check(URL_RE.match(target), f"Invalid target URL: {target or '(empty)'} - use a full http(s):// URL")
        code = int(r.get("code") or 301)
        check(code in (301, 302), "Redirect type must be 301 or 302")
        if src == "":
            host = target.split("://", 1)[1].split("/")[0].split(":")[0].lower()
            check(host not in sites.names(site).split(), "A whole-domain redirect to this same site would loop")
        rules.append({"src": src, "target": target, "code": code, "keep": as_bool(r.get("keep"))})
    cfg["redirects"] = {"rules": rules, "www": www}
    regenerate(site, cfg)
    oplog("site_redirects", f"{site['domain']} ({len(rules)} rules)")
    msg = "Redirects saved"
    if www == "to_root" and f"www.{site['domain']}" not in site["aliases"].split():
        msg += f" - add www.{site['domain']} as an alias so it reaches this site"
    return ok(msg=msg)


@bp.post("/<int:sid>/protect")
def save_protect(sid):
    site, cfg = ctx(sid)
    d = core.json_body(request)
    p = cfg["protect"]
    if "hotlink" in d:
        h = d["hotlink"] or {}
        doms = []
        for x in words(h.get("domains")):
            x = x.lower()
            check(core.DOMAIN_RE.match(x), f"Invalid domain: {x}")
            doms.append(x)
        exts = [x.lower().lstrip(".") for x in words(h.get("exts"))]
        check(all(EXT_RE.match(x) and x not in ("php", "phtml", "html", "htm") for x in exts), "Invalid file extension list")
        check(exts or not as_bool(h.get("on")), "Enter at least one file extension")
        p["hotlink"] = {"on": as_bool(h.get("on")), "domains": " ".join(doms), "exts": " ".join(exts)}
    if "ip" in d:
        i = d["ip"] or {}
        mode = i.get("mode") or "deny"
        check(mode in ("deny", "allow"), "Invalid IP mode")
        lst = words(i.get("list"))[:500]
        for a in lst:
            check(core.IP_RE.match(a), f"Invalid IP or CIDR: {a}")
        p["ip"] = {"mode": mode, "list": lst}
    if "bots" in d:
        b = d["bots"] or {}
        lst = [x.strip() for x in (b.get("list") if isinstance(b.get("list"), list) else str(b.get("list") or "").splitlines()) if x.strip()][:200]
        for x in lst:
            check(BOT_RE.match(x), f"Invalid user agent entry: {x[:40]}")
        p["bots"] = {"on": as_bool(b.get("on")), "list": lst}
    if "waf" in d:
        p["waf"] = as_bool(d["waf"])
    if "rate" in d:
        r = d["rate"] or {}
        on = as_bool(r.get("on"))
        p["rate"] = {"on": on, "rps": as_int(r.get("rps", 10), 1, 10000, "Requests per second"),
                     "burst": as_int(r.get("burst", 20), 0, 100000, "Burst")}
    regenerate(site, cfg)
    oplog("site_protect", site["domain"])
    return ok(msg="Protection settings saved")


@bp.post("/<int:sid>/protect/dir")
def add_dir_user(sid):
    site, cfg = ctx(sid)
    d = core.json_body(request)
    path = "/" + str(d.get("path") or "").strip().strip("/")
    check(PATH_RE.match(path) and ".." not in path, "Invalid folder path (e.g. /admin)")
    user, pw = str(d.get("user") or "").strip(), str(d.get("password") or "")
    check(HTUSER_RE.match(user), "Username: letters, digits, . _ - (max 32)")
    check(6 <= len(pw) <= 128, "Password must be 6-128 characters")
    dirs = cfg["protect"]["dirs"]
    entry = next((x for x in dirs if x["path"] == path), None)
    if not entry:
        check(len(dirs) < 50, "Too many protected folders")
        entry = {"path": path, "users": []}
        dirs.append(entry)
    entry["users"] = [u for u in entry["users"] if u["user"] != user] + [{"user": user, "hash": apr1(pw)}]
    regenerate(site, cfg)
    oplog("site_dirprivacy", f"{site['domain']}{path} +{user}")
    return ok(msg=f"{path} is now password protected")


@bp.post("/<int:sid>/protect/dir/delete")
def del_dir_user(sid):
    site, cfg = ctx(sid)
    d = core.json_body(request)
    path, user = str(d.get("path") or ""), str(d.get("user") or "")
    dirs = cfg["protect"]["dirs"]
    entry = next((x for x in dirs if x["path"] == path), None)
    check(entry, "Protected folder not found")
    if user:
        entry["users"] = [u for u in entry["users"] if u["user"] != user]
    if not user or not entry["users"]:
        dirs.remove(entry)
    regenerate(site, cfg)
    oplog("site_dirprivacy", f"{site['domain']}{path} -{user or 'all'}")
    return ok(msg="Removed")


@bp.post("/<int:sid>/advanced")
def save_advanced(sid):
    site, cfg = ctx(sid)
    d = core.json_body(request)
    a = cfg["adv"]
    if "index" in d:
        idx = words(d.get("index"))[:10]
        check(all(INDEX_RE.match(x) for x in idx), "Index documents: file names only (e.g. index.php index.html)")
        a["index"] = " ".join(idx)
    if "errors" in d:
        errs = {}
        for code, page in (d.get("errors") or {}).items():
            page = str(page or "").strip()
            if not page:
                continue
            check(str(code) in ERROR_CODES, "Unsupported error code")
            check(PATH_RE.match(page) and ".." not in page, f"Error page for {code} must be a path in the site, like /404.html")
            errs[str(code)] = page
        a["errors"] = errs
    if "limit" in d:
        lim = d.get("limit") or {}
        a["limit"] = {"on": as_bool(lim.get("on")), "rate_kb": as_int(lim.get("rate_kb") or 0, 0, 10485760, "Speed limit"),
                      "conn": as_int(lim.get("conn") or 0, 0, 100000, "Connections per IP")}
    if "cors" in d:
        co = d.get("cors") or {}
        origin = str(co.get("origin") or "*").strip()
        check(origin == "*" or ORIGIN_RE.match(origin), "CORS origin must be * or a URL like https://app.example.com")
        a["cors"] = {"on": as_bool(co.get("on")), "origin": origin}
    for k in ("sec_headers", "gzip"):
        if k in d:
            a[k] = as_bool(d[k])
    if "expires" in d:
        check(d["expires"] in EXPIRES, "Invalid browser cache duration")
        a["expires"] = d["expires"]
    if "fcgi" in d:
        f = d.get("fcgi") or {}
        on = as_bool(f.get("on"))
        check(not on or site["type"] == "php", "FastCGI cache is only for PHP sites")
        a["fcgi"] = {"on": on, "valid": as_int(f.get("valid") or 10, 1, 86400, "Cache time")}
    regenerate(site, cfg)
    oplog("site_advanced", site["domain"])
    return ok(msg="Advanced settings saved")


@bp.post("/<int:sid>/cache/purge")
def purge_cache(sid):
    site, _ = ctx(sid)
    cd, n = cache_dir(site), 0
    if os.path.isdir(cd):
        for f in os.listdir(cd):
            p = os.path.join(cd, f)
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
            n += 1
    oplog("site_cache_purge", site["domain"])
    return ok({"removed": n}, "Cache purged")


# --------------------------------------------------------------------------- statistics
LOG_RE = re.compile(r'^(\S+) \S+ \S+ \[([^\]]+)\] "(?:(\S+) (\S+)(?: \S+)?|[^"]*)" (\d{3}) (\d+|-)(?: "([^"]*)" "([^"]*)")?')
MAX_READ = 24 * 1024 * 1024


def browser_of(ua):
    u = ua.lower()
    if not ua or ua == "-":
        return "Unknown"
    if re.search(r"bot|crawl|spider|slurp|facebookexternalhit|bingpreview", u):
        return "Bots / crawlers"
    if u.startswith(("curl", "wget", "python", "go-http", "java/", "okhttp", "libwww")):
        return "Scripts / tools"
    for key, name in (("edg/", "Edge"), ("opr/", "Opera"), ("samsungbrowser", "Samsung Internet"), ("firefox/", "Firefox"),
                      ("chrome/", "Chrome"), ("crios", "Chrome"), ("safari/", "Safari"), ("msie", "Internet Explorer"), ("trident/", "Internet Explorer")):
        if key in u:
            return name
    return "Other"


def demo_log(path, domain):
    rnd = random.Random(domain)
    pages = ["/", "/", "/", "/about/", "/contact/", "/blog/", "/blog/hello-world/", "/blog/nginx-tuning/", "/pricing/",
             "/shop/", "/shop/cart/", "/wp-login.php", "/feed/", "/docs/getting-started/", "/sitemap.xml", "/robots.txt",
             "/assets/app.css", "/assets/app.js", "/images/hero.webp", "/images/logo.svg", "/favicon.ico", "/api/v1/status"]
    missing = ["/old-page.html", "/wp-admin/install.php", "/.env", "/backup.zip", "/phpmyadmin/", "/blog/removed-post/", "/xmlrpc.php"]
    refs = ["-", "-", "-", "https://www.google.com/", "https://www.google.com/", "https://www.bing.com/", "https://duckduckgo.com/",
            "https://t.co/", "https://www.facebook.com/", "https://news.ycombinator.com/", f"https://{domain}/", f"https://{domain}/blog/"]
    uas = ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
           "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
           "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_6) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
           "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
           "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
           "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
           "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/26.0 Chrome/122.0.0.0 Mobile Safari/537.36",
           "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
           "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
           "Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)", "curl/8.5.0"]
    ips = [f"{rnd.randint(11, 223)}.{rnd.randint(0, 255)}.{rnd.randint(0, 255)}.{rnd.randint(1, 254)}" for _ in range(160)]
    now = datetime.now()
    lines = []
    for day in range(15, -1, -1):
        base = (now - timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
        count = int(rnd.randint(140, 260) * (1.25 if base.weekday() < 5 else 0.8) * (1 + (15 - day) * 0.03))
        for _ in range(count):
            t = base + timedelta(seconds=rnd.randint(0, 86399))
            if t > now:
                continue
            ip = ips[min(int(rnd.expovariate(1 / 25)), len(ips) - 1)]
            if rnd.random() < 0.06:
                page, status, size = rnd.choice(missing), 404, rnd.randint(150, 600)
            else:
                page = rnd.choice(pages)
                status = rnd.choices([200, 304, 301, 403, 500], [86, 7, 4, 2, 1])[0]
                size = 0 if status == 304 else rnd.randint(800, 380000 if page.endswith((".webp", ".js")) else 60000)
            method = "POST" if page in ("/wp-login.php", "/contact/") and rnd.random() < 0.3 else "GET"
            lines.append((t, f'{ip} - - [{t.strftime("%d/%b/%Y:%H:%M:%S")} +0000] "{method} {page} HTTP/1.1" {status} {size} '
                             f'"{rnd.choice(refs)}" "{rnd.choice(uas)}"'))
    lines.sort()
    core.write_file(path, "\n".join(l for _, l in lines) + "\n")


def read_lines(path):
    if not os.path.exists(path):
        return []
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rb") as f:
        if not path.endswith(".gz"):
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - MAX_READ))
            if size > MAX_READ:
                f.readline()
        data = f.read(MAX_READ)
    return data.decode("utf-8", errors="replace").splitlines()


def compute_stats(site, days):
    base = os.path.join(core.WWW_LOGS, site["domain"] + ".log")
    if DEMO and (not os.path.exists(base) or os.path.getsize(base) == 0):
        demo_log(base, site["domain"])
    since = (datetime.now() - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    day_keys = [(since + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
    per_day = {k: {"hits": 0, "bytes": 0, "ips": set()} for k in day_keys}
    pages, refs, ips, statuses, uas, browsers, nf = Counter(), Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
    total = {"hits": 0, "bytes": 0, "pages": 0}
    visitors = set()
    own = {site["domain"]} | set(site["aliases"].split())
    for path in (base + ".2.gz", base + ".1", base):
        for line in read_lines(path):
            m = LOG_RE.match(line)
            if not m:
                continue
            ip, ts, method, url, status, size, ref, ua = m.groups()
            try:
                t = datetime.strptime(ts.split()[0], "%d/%b/%Y:%H:%M:%S")
            except ValueError:
                continue
            if t < since:
                continue
            k = t.strftime("%Y-%m-%d")
            if k not in per_day:
                continue
            b = int(size) if size and size.isdigit() else 0
            pd = per_day[k]
            pd["hits"] += 1
            pd["bytes"] += b
            pd["ips"].add(ip)
            visitors.add(ip)
            total["hits"] += 1
            total["bytes"] += b
            statuses[status] += 1
            url = (url or "-").split("?")[0][:200]
            if not re.search(r"\.(css|js|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|map)$", url, re.I):
                pages[url] += 1
                total["pages"] += 1
            if status == "404":
                nf[url] += 1
            ips[ip] += 1
            if ref and ref != "-":
                host = re.sub(r"^https?://", "", ref).split("/")[0].lower()
                if host not in own and host.replace("www.", "", 1) not in own:
                    refs[ref[:200]] += 1
            ua = ua or "-"
            uas[ua[:200]] += 1
            browsers[browser_of(ua)] += 1
    top = lambda c, n=10: [{"k": k, "n": v} for k, v in c.most_common(n)]  # noqa: E731
    return {
        "days": days, "hits": total["hits"], "pages": total["pages"], "bytes": total["bytes"], "visitors": len(visitors),
        "daily": [{"day": k, "hits": per_day[k]["hits"], "visitors": len(per_day[k]["ips"]), "bytes": per_day[k]["bytes"]} for k in day_keys],
        "top_pages": top(pages), "top_refs": top(refs), "top_ips": top(ips), "status": top(statuses, 20),
        "top_uas": top(uas, 8), "browsers": top(browsers, 10), "not_found": top(nf, 15),
        "log": base, "demo": DEMO,
    }


@bp.get("/<int:sid>/stats")
def stats(sid):
    site, _ = ctx(sid)
    try:
        days = int(request.args.get("days") or 14)
    except ValueError:
        days = 14
    days = max(1, min(days, 31))
    return ok(compute_stats(site, days))


def on_site_delete(site):
    """Called by sites.delete_site: drop stored settings (snippet folder is removed by sites.py)."""
    execute("DELETE FROM site_ext WHERE site_id=?", (site["id"],))
