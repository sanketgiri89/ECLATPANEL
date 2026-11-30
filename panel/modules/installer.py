"""One-click web app installer (Softaculous style): CMS, shops, forums, wikis, frameworks...

Every install runs as a background task. Shell steps run as the website owner (core.run_as) and only
ever contain values from the catalog below or strictly validated input, always shlex-quoted.
"""
import os
import re
import json
import time
import shlex
import shutil
import secrets
import subprocess
import urllib.request

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("installer", __name__, url_prefix="/api/installer")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS installs (
    id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, app TEXT, name TEXT, version TEXT DEFAULT '',
    site_id INTEGER, domain TEXT, path TEXT, subdir TEXT DEFAULT '', url TEXT DEFAULT '', admin_url TEXT DEFAULT '',
    db_id INTEGER DEFAULT 0, db_name TEXT DEFAULT '', db_user TEXT DEFAULT '', status TEXT DEFAULT 'installing',
    task_id INTEGER DEFAULT 0, created INTEGER);
""")
for _c, _d in (("admin_user", "TEXT DEFAULT ''"), ("admin_email", "TEXT DEFAULT ''"), ("admin_pass", "TEXT DEFAULT ''"),
               ("db_pass", "TEXT DEFAULT ''"), ("setup_mode", "TEXT DEFAULT ''"), ("setup_done", "INTEGER DEFAULT 0"),
               ("notes", "TEXT DEFAULT ''"), ("run_dir", "TEXT DEFAULT ''"), ("php", "TEXT DEFAULT ''")):
    core.add_column("installs", _c, _d)
from modules import _installer_recipes as recipes  # noqa: E402

GH = "https://github.com/"
# ------------------------------------------------------------------------------------------- catalog
# method: archive (url, fmt, src_sub) | github (repo, asset regex or "zipball", fmt, src_sub) | composer (package,
#         repo_url) | git (repo, branch, composer_install) | file (url -> index.php) | wordpress | starter | manual
# cli: wp | env (Laravel style .env) | nextcloud | yourls ; post: shell commands run in the install dir as owner
CATALOG = [
    # ---- CMS / Blogs
    {"id": "wordpress", "name": "WordPress", "cat": "CMS / Blogs", "logo": "wordpress", "version": "latest",
     "desc": "The world's most popular CMS for blogs and business websites.", "min_php": "7.4", "db": True,
     "method": "wordpress", "cli": "wp", "rewrite": "wordpress", "admin": "/wp-admin/", "setup": "/wp-admin/install.php"},
    {"id": "joomla", "name": "Joomla", "cat": "CMS / Blogs", "icon": "globe", "version": "latest 5.x",
     "desc": "Flexible CMS with multilingual sites and a big extension directory.", "min_php": "8.1", "db": True,
     "method": "github", "repo": "joomla/joomla-cms", "asset": r"Stable-Full_Package\.zip$", "fmt": "zip",
     "rewrite": "joomla", "admin": "/administrator/", "setup": "/installation/"},
    {"id": "drupal", "name": "Drupal", "cat": "CMS / Blogs", "icon": "globe", "version": "latest",
     "desc": "Enterprise-grade CMS for structured content and large sites.", "min_php": "8.3", "db": True,
     "method": "composer", "package": "drupal/recommended-project", "run_dir": "web",
     "rewrite": "drupal", "admin": "/user/login", "setup": "/core/install.php"},
    {"id": "grav", "name": "Grav (with Admin)", "cat": "CMS / Blogs", "icon": "file", "version": "latest",
     "desc": "Fast flat-file CMS - no database needed.", "min_php": "7.3", "db": False,
     "method": "archive", "url": "https://getgrav.org/download/core/grav-admin/latest", "fmt": "zip",
     "rewrite": "grav", "admin": "/admin", "setup": "/admin"},
    {"id": "concrete", "name": "Concrete CMS", "cat": "CMS / Blogs", "icon": "grid", "version": "latest 9.x",
     "desc": "In-context editing CMS for marketing sites.", "min_php": "8.0", "db": True,
     "method": "composer", "package": "concretecms/composer", "run_dir": "public", "rewrite": "laravel",
     "admin": "/dashboard", "setup": "/"},
    {"id": "typo3", "name": "TYPO3", "cat": "CMS / Blogs", "icon": "grid", "version": "latest LTS",
     "desc": "Enterprise open-source CMS (composer distribution).", "min_php": "8.2", "db": True,
     "method": "composer", "package": "typo3/cms-base-distribution", "run_dir": "public", "rewrite": "typo3",
     "admin": "/typo3/", "setup": "/typo3/install.php"},
    {"id": "winter", "name": "Winter CMS (October CMS fork)", "cat": "CMS / Blogs", "icon": "code", "version": "latest",
     "desc": "Laravel-based CMS, the community fork of October CMS.", "min_php": "8.1", "db": True,
     "method": "composer", "package": "wintercms/winter", "cli": "env", "rewrite": "laravel",
     "post": ["{php} artisan key:generate --force", "{php} artisan winter:up"], "admin": "/backend"},
    {"id": "typecho", "name": "Typecho", "cat": "CMS / Blogs", "icon": "file", "version": "latest",
     "desc": "Tiny, fast PHP blogging platform.", "min_php": "7.4", "db": True,
     "method": "archive", "url": GH + "typecho/typecho/releases/latest/download/typecho.zip", "fmt": "zip",
     "rewrite": "typecho", "admin": "/admin/", "setup": "/install.php"},
    {"id": "ghost", "name": "Ghost", "cat": "CMS / Blogs", "icon": "file", "version": "latest 5.x",
     "desc": "Modern Node.js publishing platform with newsletters and memberships.", "min_php": "", "db": True,
     "method": "manual", "notes": "Ghost runs on Node.js, not PHP, so it is installed as a Docker app. The server "
     "administrator opens Docker > Templates > Ghost, enters your domain and clicks Deploy; then open https://your-domain/ghost "
     "to create the owner account. Customers: ask your hosting provider to deploy it for you."},
    # ---- E-commerce
    {"id": "woocommerce", "name": "WooCommerce", "cat": "E-commerce", "logo": "wordpress", "version": "latest",
     "desc": "WordPress plus the WooCommerce store plugin, ready to sell.", "min_php": "7.4", "db": True,
     "method": "wordpress", "plugin": "woocommerce", "cli": "wp", "rewrite": "wordpress", "admin": "/wp-admin/",
     "setup": "/wp-admin/install.php"},
    {"id": "prestashop", "name": "PrestaShop", "cat": "E-commerce", "icon": "tag", "version": "latest",
     "desc": "Feature-rich open-source online store.", "min_php": "7.2", "db": True,
     "method": "github", "repo": "PrestaShop/PrestaShop", "asset": r"^prestashop_[\d.]+\.zip$", "fmt": "zip",
     "rewrite": "prestashop", "admin": "/admin/", "setup": "/"},
    {"id": "opencart", "name": "OpenCart", "cat": "E-commerce", "icon": "tag", "version": "latest",
     "desc": "Lightweight shopping cart with many themes.", "min_php": "8.0", "db": True,
     "method": "github", "repo": "opencart/opencart", "asset": r"^opencart-[\d.]+\.zip$", "fmt": "zip", "src_sub": "upload",
     "post": ["[ -f config-dist.php ] && cp -n config-dist.php config.php || true",
              "[ -f admin/config-dist.php ] && cp -n admin/config-dist.php admin/config.php || true"],
     "rewrite": "opencart", "admin": "/admin/", "setup": "/install/"},
    {"id": "magento", "name": "Magento 2 (Open Source via Mage-OS)", "cat": "E-commerce", "icon": "tag", "version": "latest",
     "desc": "Enterprise e-commerce platform.", "min_php": "8.2", "db": True, "heavy": "Needs 4 GB RAM + OpenSearch",
     "method": "composer", "package": "mage-os/project-community-edition", "repo_url": "https://repo.mage-os.org/",
     "run_dir": "pub", "rewrite": "magento2", "admin": "/admin",
     "notes": "Magento needs OpenSearch running on 127.0.0.1:9200 for the automatic setup."},
    {"id": "bagisto", "name": "Bagisto", "cat": "E-commerce", "icon": "tag", "version": "latest",
     "desc": "Laravel-based e-commerce framework.", "min_php": "8.2", "db": True,
     "method": "composer", "package": "bagisto/bagisto", "run_dir": "public", "cli": "env", "rewrite": "laravel",
     "post": ["{php} artisan key:generate --force"], "admin": "/admin"},
    # ---- Forums / Community
    {"id": "phpbb", "name": "phpBB", "cat": "Forums / Community", "icon": "users", "version": "3.3.15",
     "desc": "Classic, battle-tested forum software.", "min_php": "7.2", "db": True,
     "method": "archive", "url": "https://download.phpbb.com/pub/release/3.3/3.3.15/phpBB-3.3.15.zip", "fmt": "zip",
     "rewrite": "phpbb", "admin": "/adm/", "setup": "/install/"},
    {"id": "flarum", "name": "Flarum", "cat": "Forums / Community", "icon": "users", "version": "latest",
     "desc": "Delightfully simple modern forum.", "min_php": "8.1", "db": True,
     "method": "composer", "package": "flarum/flarum", "run_dir": "public", "rewrite": "flarum", "admin": "/admin",
     "setup": "/"},
    {"id": "mybb", "name": "MyBB", "cat": "Forums / Community", "icon": "users", "version": "latest 1.8",
     "desc": "Free, extensible forum software.", "min_php": "7.0", "db": True,
     "method": "github", "repo": "mybb/mybb", "asset": r"^mybb_\d+\.zip$", "fmt": "zip", "src_sub": "Upload",
     "post": ["[ -f inc/config.default.php ] && cp -n inc/config.default.php inc/config.php || true",
              "chmod 666 inc/config.php inc/settings.php 2>/dev/null || true"],
     "rewrite": "default", "admin": "/admin/", "setup": "/install/"},
    # ---- Wiki / Docs / Education
    {"id": "mediawiki", "name": "MediaWiki", "cat": "Wiki / Docs / Education", "icon": "list", "version": "1.43.1 LTS",
     "desc": "The wiki engine behind Wikipedia.", "min_php": "8.1", "db": True,
     "method": "archive", "url": "https://releases.wikimedia.org/mediawiki/1.43/mediawiki-1.43.1.tar.gz", "fmt": "tar.gz",
     "rewrite": "mediawiki", "admin": "/index.php/Special:SpecialPages", "setup": "/mw-config/"},
    {"id": "dokuwiki", "name": "DokuWiki", "cat": "Wiki / Docs / Education", "icon": "list", "version": "stable",
     "desc": "Simple wiki that stores pages as plain files - no database.", "min_php": "7.4", "db": False,
     "method": "archive", "url": "https://download.dokuwiki.org/src/dokuwiki/dokuwiki-stable.tgz", "fmt": "tar.gz",
     "rewrite": "dokuwiki", "admin": "/doku.php?do=admin", "setup": "/install.php"},
    {"id": "bookstack", "name": "BookStack", "cat": "Wiki / Docs / Education", "icon": "archive", "version": "release",
     "desc": "Organise documentation into shelves, books and pages.", "min_php": "8.2", "db": True,
     "method": "git", "repo": "https://github.com/BookStackApp/BookStack.git", "branch": "release", "composer_install": True,
     "run_dir": "public", "cli": "env", "rewrite": "laravel",
     "post": ["{php} artisan key:generate --force", "{php} artisan migrate --force"], "admin": "/login"},
    {"id": "moodle", "name": "Moodle", "cat": "Wiki / Docs / Education", "icon": "users", "version": "4.5 LTS",
     "desc": "Learning management system for courses and schools.", "min_php": "8.1", "db": True,
     "method": "archive", "url": "https://download.moodle.org/download.php/direct/stable405/moodle-latest-405.tgz",
     "fmt": "tar.gz", "rewrite": "moodle", "admin": "/admin/", "setup": "/install.php"},
    # ---- Collaboration / Files
    {"id": "nextcloud", "name": "Nextcloud", "cat": "Collaboration / Files", "icon": "folder", "version": "latest",
     "desc": "Self-hosted file sync, calendar, contacts and office.", "min_php": "8.1", "db": True,
     "method": "archive", "url": "https://download.nextcloud.com/server/releases/latest.zip", "fmt": "zip",
     "rewrite": "nextcloud", "admin": "/settings/admin", "setup": "/"},
    {"id": "owncloud", "name": "ownCloud", "cat": "Collaboration / Files", "icon": "folder", "version": "latest stable",
     "desc": "Enterprise file sync and share.", "min_php": "7.4", "db": True,
     "method": "archive", "url": "https://download.owncloud.com/server/stable/owncloud-complete-latest.tar.bz2",
     "fmt": "tar.bz2", "rewrite": "nextcloud", "admin": "/settings/admin", "setup": "/"},
    # ---- Analytics / Tools
    {"id": "matomo", "name": "Matomo", "cat": "Analytics / Tools", "icon": "activity", "version": "latest",
     "desc": "Privacy-friendly Google Analytics alternative.", "min_php": "7.2", "db": True,
     "method": "archive", "url": "https://builds.matomo.org/matomo-latest.zip", "fmt": "zip",
     "rewrite": "default", "admin": "/", "setup": "/"},
    {"id": "yourls", "name": "YOURLS", "cat": "Analytics / Tools", "icon": "forward", "version": "latest",
     "desc": "Your own URL shortener with stats.", "min_php": "8.1", "db": True,
     "method": "github", "repo": "YOURLS/YOURLS", "asset": "zipball", "fmt": "zip", "cli": "yourls",
     "rewrite": "yourls", "admin": "/admin/", "setup": "/admin/install.php"},
    {"id": "freshrss", "name": "FreshRSS", "cat": "Analytics / Tools", "icon": "inbox", "version": "latest",
     "desc": "Self-hosted RSS feed aggregator.", "min_php": "8.1", "db": True,
     "method": "github", "repo": "FreshRSS/FreshRSS", "asset": "zipball", "fmt": "zip", "run_dir": "p",
     "rewrite": "default", "admin": "/p/i/?c=configure", "setup": "/p/"},
    {"id": "kanboard", "name": "Kanboard", "cat": "Analytics / Tools", "icon": "grid", "version": "latest",
     "desc": "Minimalist Kanban project management (SQLite by default).", "min_php": "8.1", "db": False,
     "method": "github", "repo": "kanboard/kanboard", "asset": "zipball", "fmt": "zip", "rewrite": "default",
     "admin": "/"},
    {"id": "roundcube", "name": "Roundcube (standalone)", "cat": "Analytics / Tools", "logo": "roundcube", "version": "latest",
     "desc": "Browser webmail client for any IMAP server.", "min_php": "7.3", "db": True,
     "method": "github", "repo": "roundcube/roundcubemail", "asset": r"-complete\.tar\.gz$", "fmt": "tar.gz",
     "rewrite": "default", "admin": "/", "setup": "/installer/"},
    {"id": "adminer", "name": "Adminer", "cat": "Analytics / Tools", "icon": "db", "version": "latest",
     "desc": "Single-file database manager. Install it in a subfolder.", "min_php": "7.4", "db": False,
     "method": "file", "url": "https://www.adminer.org/latest.php", "rewrite": "", "admin": "/"},
    # ---- Frameworks / Starters
    {"id": "laravel", "name": "Laravel", "cat": "Frameworks / Starters", "icon": "code", "version": "latest",
     "desc": "The PHP framework for web artisans (composer create-project).", "min_php": "8.2", "db": True,
     "method": "composer", "package": "laravel/laravel", "run_dir": "public", "cli": "env", "rewrite": "laravel",
     "post": ["{php} artisan key:generate --force", "{php} artisan migrate --force"], "admin": ""},
    {"id": "symfony", "name": "Symfony", "cat": "Frameworks / Starters", "icon": "code", "version": "latest",
     "desc": "Symfony skeleton application.", "min_php": "8.2", "db": False,
     "method": "composer", "package": "symfony/skeleton", "run_dir": "public", "rewrite": "laravel", "admin": ""},
    {"id": "codeigniter", "name": "CodeIgniter 4", "cat": "Frameworks / Starters", "icon": "code", "version": "latest",
     "desc": "Small-footprint PHP framework (appstarter).", "min_php": "8.1", "db": False,
     "method": "composer", "package": "codeigniter4/appstarter", "run_dir": "public", "rewrite": "laravel", "admin": "",
     "post": ["[ -f env ] && cp -n env .env || true"]},
    {"id": "cakephp", "name": "CakePHP", "cat": "Frameworks / Starters", "icon": "code", "version": "latest",
     "desc": "Rapid development framework (cakephp/app).", "min_php": "8.1", "db": False,
     "method": "composer", "package": "cakephp/app", "run_dir": "webroot", "rewrite": "laravel", "admin": ""},
    {"id": "slim", "name": "Slim", "cat": "Frameworks / Starters", "icon": "code", "version": "latest",
     "desc": "Micro framework skeleton for APIs.", "min_php": "8.1", "db": False,
     "method": "composer", "package": "slim/slim-skeleton", "run_dir": "public", "rewrite": "laravel", "admin": ""},
    {"id": "php-starter", "name": "Plain PHP starter", "cat": "Frameworks / Starters", "logo": "php", "version": "1.0",
     "desc": "A clean index.php with a tiny front controller and .env-free config.", "min_php": "7.4", "db": False,
     "method": "starter", "starter": "php", "rewrite": "laravel", "admin": ""},
    {"id": "static-starter", "name": "Static HTML starter", "cat": "Frameworks / Starters", "icon": "file", "version": "1.0",
     "desc": "A responsive one-page HTML/CSS template to start from.", "min_php": "", "db": False,
     "method": "starter", "starter": "static", "rewrite": "", "admin": ""},
    # ---- Business
    {"id": "dolibarr", "name": "Dolibarr ERP/CRM", "cat": "Business", "icon": "archive", "version": "latest",
     "desc": "Modular ERP and CRM for small businesses.", "min_php": "7.1", "db": True,
     "method": "github", "repo": "Dolibarr/dolibarr", "asset": "zipball", "fmt": "zip", "run_dir": "htdocs",
     "post": ["touch htdocs/conf/conf.php && chmod 666 htdocs/conf/conf.php", "mkdir -p documents"],
     "rewrite": "default", "admin": "/", "setup": "/install/"},
    {"id": "invoiceninja", "name": "Invoice Ninja", "cat": "Business", "icon": "file", "version": "latest v5",
     "desc": "Invoices, quotes, payments and time tracking.", "min_php": "8.2", "db": True, "heavy": "Heavy: 2 GB RAM recommended",
     "method": "github", "repo": "invoiceninja/invoiceninja", "asset": r"^invoiceninja\.tar$", "fmt": "tar",
     "run_dir": "public", "cli": "env", "rewrite": "laravel", "post": ["{php} artisan key:generate --force"],
     "admin": "/", "setup": "/setup"},
    {"id": "akaunting", "name": "Akaunting", "cat": "Business", "icon": "activity", "version": "latest",
     "desc": "Online accounting software for small businesses.", "min_php": "8.1", "db": True,
     "method": "archive", "url": "https://akaunting.com/download.php?version=latest", "fmt": "zip",
     "rewrite": "laravel", "admin": "/", "setup": "/install"},
    {"id": "suitecrm", "name": "SuiteCRM 8", "cat": "Business", "icon": "users", "version": "latest 8.x",
     "desc": "Open-source CRM (Salesforce alternative).", "min_php": "8.1", "db": True,
     "method": "github", "repo": "salesagility/SuiteCRM-Core", "asset": r"^SuiteCRM-[\d.]+\.zip$", "fmt": "zip",
     "run_dir": "public", "rewrite": "laravel", "admin": "/", "setup": "/#/install"},
    {"id": "osticket", "name": "osTicket", "cat": "Business", "icon": "inbox", "version": "latest",
     "desc": "Support ticket system for help desks.", "min_php": "8.0", "db": True,
     "method": "github", "repo": "osTicket/osTicket", "asset": r"^osTicket-v[\d.]+\.zip$", "fmt": "zip", "src_sub": "upload",
     "post": ["cp -n include/ost-sampleconfig.php include/ost-config.php && chmod 666 include/ost-config.php"],
     "rewrite": "default", "admin": "/scp/", "setup": "/setup/"},
]
BY_ID = {a["id"]: a for a in CATALOG}
CATEGORIES = ["CMS / Blogs", "E-commerce", "Forums / Community", "Wiki / Docs / Education", "Collaboration / Files",
              "Analytics / Tools", "Frameworks / Starters", "Business"]

SUB_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,40}(/[A-Za-z0-9_-][A-Za-z0-9._-]{0,40}){0,3}$")
ADMIN_USER_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
TITLE_RE = re.compile(r"^[^\x00-\x1f\"'`$\\<>]{1,80}$")
SAFE_URL_RE = re.compile(r"^https://(github\.com|objects\.githubusercontent\.com|api\.github\.com|codeload\.github\.com)/[A-Za-z0-9._~%/+\-=?&]+$")


# ------------------------------------------------------------------------------------------- helpers
def tools():
    names = ["curl", "tar", "unzip", "bzip2", "git", "composer", "wp", "php"]
    return {n: bool(DEMO or shutil.which(n)) for n in names}


def needed_tools(app):
    m, fmt = app["method"], app.get("fmt", "")
    need = []
    if m in ("archive", "github", "file", "wordpress"):
        need.append("curl")
    if fmt == "zip" or app.get("plugin"):
        need.append("unzip")
    if fmt.startswith("tar") or m == "wordpress":
        need.append("tar")
    if fmt == "tar.bz2":
        need.append("bzip2")
    if m == "composer" or app.get("composer_install"):
        need += ["composer", "php", "unzip"]
    if m == "git":
        need.append("git")
    if app.get("cli") == "env" or any("{php}" in p for p in app.get("post", [])) or \
            recipes.recipe(app["id"]).get("run"):
        need.append("php")
    return list(dict.fromkeys(need))


TOOL_HINT = {"composer": "Install Composer from the App Store.", "git": "Install Git from the App Store.",
             "php": "Install a PHP version from the App Store.",
             "unzip": "Run: apt-get install -y unzip", "bzip2": "Run: apt-get install -y bzip2",
             "curl": "Run: apt-get install -y curl", "tar": "Run: apt-get install -y tar"}


def ver_tuple(v):
    try:
        return tuple(int(x) for x in str(v).split(".")[:2])
    except ValueError:
        return (0, 0)


def public_app(a):
    t = tools()
    missing = [n for n in needed_tools(a) if not t.get(n)]
    return {k: a.get(k, "") for k in ("id", "name", "cat", "desc", "version", "min_php", "db", "method", "run_dir",
                                       "admin", "setup", "notes", "heavy", "logo", "icon", "cli", "plugin")} | {
        "missing": missing, "missing_hint": " ".join(TOOL_HINT.get(m, "") for m in missing).strip(),
        "composer": a["method"] == "composer" or bool(a.get("composer_install")),
        "setup_mode": recipes.recipe(a["id"]).get("mode", "browser"),
        "fields": list(recipes.recipe(a["id"]).get("fields", recipes.ALL)),
        "min_pw": recipes.recipe(a["id"]).get("min_pw", 8), "symbol": bool(recipes.recipe(a["id"]).get("symbol"))}


def site_owner(site):
    u = core.user_by_id(site.get("owner_id") or 0)
    return u if u and u["role"] == "customer" else None


def get_install(iid):
    return core.own(query("SELECT * FROM installs WHERE id=?", (iid,), one=True), "Installation")


DEFAULT_MARK = "hosted by Eclatrecon Panel"


def is_effectively_empty(path):
    """Empty, or only the panel's default index.html / .well-known / .user.ini."""
    if not os.path.isdir(path):
        return True
    for f in os.listdir(path):
        if f in (".well-known", ".user.ini"):
            continue
        if f == "index.html" and DEFAULT_MARK in core.read_file(os.path.join(path, f))[:4000]:
            continue
        return False
    return True


def within(path, base):
    path, base = os.path.realpath(path), os.path.realpath(base)
    return path == base or path.startswith(base + os.sep)


def php_bin(site):
    v = site.get("php") or ""
    if not DEMO and v and shutil.which(f"php{v}"):
        return f"php{v}"
    return "php"


def env_prefix(owner):
    if owner:
        h = core.home_of(owner)
        return f"export HOME={shlex.quote(h)} COMPOSER_HOME={shlex.quote(os.path.join(h, '.composer'))}; "
    return "export COMPOSER_ALLOW_SUPERUSER=1; "


class Runner:
    """Runs fixed shell strings as the site owner, streaming output to the task log."""

    def __init__(self, w, owner, secrets_=()):
        self.owner = owner
        hide = sorted({x for x in secrets_ if x and len(x) >= 4}, key=len, reverse=True)

        def masked(line):
            for x in hide:
                line = line.replace(x, "********")
            return w(line)
        self.w = masked

    def sh(self, cmd, show=None, input=None, ok_fail=False, quiet=False):
        self.w("$ " + (show or cmd))
        if DEMO:
            time.sleep(0.15)
            self.w("[demo mode] simulated")
            return ""
        full = core.run_as(self.owner, env_prefix(self.owner) + cmd)
        p = subprocess.Popen(["bash", "-c", full], stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=core.APT_ENV)
        if input is not None:
            p.stdin.write(input)
            p.stdin.close()
        out = []
        for line in p.stdout:
            out.append(line)
            if not quiet:
                self.w(line)
        if p.wait() != 0 and not ok_fail:
            raise PanelError(f"step failed (exit {p.returncode})")
        return "".join(out)

    def put(self, path, content, mode="640"):
        """Write a file with the owner's privileges (never follow customer symlinks as root)."""
        self.w(f"writing {path}")
        if DEMO or not self.owner:
            core.write_file(path, content)
            if not DEMO:
                os.chmod(path, int(mode, 8))
            return
        self.sh(f"cat > {shlex.quote(path)} && chmod {mode} {shlex.quote(path)}", input=content)

    def get(self, path):
        if DEMO or not self.owner:
            return core.read_file(path)
        return self.sh(f"cat {shlex.quote(path)} 2>/dev/null || true", show=f"read {path}", quiet=True)


def gh_release(repo, asset):
    """Resolve a GitHub 'latest release' asset (or the source zipball). Returns (url, tag)."""
    if DEMO:
        return f"https://github.com/{repo}/releases/latest/download/demo.zip", "demo"
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "eclat-panel-installer"})
    with urllib.request.urlopen(req, timeout=30) as r:
        rel = json.load(r)
    tag = str(rel.get("tag_name", ""))[:40]
    if asset == "zipball":
        url = rel.get("zipball_url", "")
    else:
        url = next((a["browser_download_url"] for a in rel.get("assets", []) if re.search(asset, a.get("name", ""))), "")
    check(url and SAFE_URL_RE.match(url), f"No downloadable release asset found for {repo}")
    return url, tag


def set_env(text, values):
    lines = text.splitlines()
    for k, v in values.items():
        line = f'{k}="{v}"' if any(c in v for c in " #") else f"{k}={v}"
        for i, l in enumerate(lines):
            if re.match(rf"^#?\s*{k}=", l):
                lines[i] = line
                break
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"


PHP_STARTER = """<?php
// Plain PHP starter - installed by Eclatrecon Panel
declare(strict_types=1);
$path = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$routes = [
    '/' => fn() => '<h1>It works!</h1><p>Edit <code>index.php</code> to start building.</p>',
    '/about' => fn() => '<h1>About</h1><p>A tiny front controller: add routes in the $routes array.</p>',
];
http_response_code(isset($routes[$path]) ? 200 : 404);
$body = isset($routes[$path]) ? $routes[$path]() : '<h1>404</h1><p>Page not found.</p>';
?><!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PHP starter</title><style>body{font-family:system-ui,sans-serif;max-width:720px;margin:60px auto;padding:0 16px;line-height:1.6}
code{background:#f1f1f1;padding:2px 6px;border-radius:4px}</style></head>
<body><?= $body ?><p><small>PHP <?= PHP_VERSION ?></small></p></body></html>
"""

STATIC_STARTER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><link rel="stylesheet" href="style.css"></head>
<body><header><nav><b>{title}</b><span><a href="#about">About</a><a href="#contact">Contact</a></span></nav></header>
<main><section class="hero"><h1>{title}</h1><p>Your new site is live. Replace this page with your own content.</p></section>
<section id="about"><h2>About</h2><p>Edit <code>index.html</code> and <code>style.css</code> with the File Manager or FTP.</p></section>
<section id="contact"><h2>Contact</h2><p>hello@{domain}</p></section></main>
<footer>&copy; {title}</footer></body></html>
"""
STATIC_CSS = """*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;color:#1d1d1f;line-height:1.6}
nav{display:flex;justify-content:space-between;align-items:center;max-width:960px;margin:auto;padding:18px 16px}
nav a{margin-left:18px;color:inherit;text-decoration:none}main{max-width:960px;margin:auto;padding:0 16px}
.hero{padding:80px 0}.hero h1{font-size:clamp(32px,6vw,56px);margin:0}section{padding:32px 0;border-top:1px solid #eee}
footer{text-align:center;padding:32px;color:#888}code{background:#f3f3f3;padding:2px 6px;border-radius:4px}
"""


def apply_rewrite(site_id, preset, w, run_dir=""):
    if not preset:
        return
    try:
        from modules import siteext  # built separately; optional
        siteext.apply_rewrite(site_id, preset, run_dir if run_dir else None)
        w(f"Applied '{preset}' URL rewrite rules to the website")
        if run_dir:
            w(f"The website now serves its files from the app's public folder '{run_dir}/' automatically")
    except (ImportError, AttributeError):
        w(f"Note: URL rewrite presets are not available on this panel - add the '{preset}' rules manually if pretty URLs fail")
    except Exception as e:  # noqa: BLE001
        w(f"Note: could not apply '{preset}' rewrite rules: {e}")


# ------------------------------------------------------------------------------------------- install job
def build_job(app, site, owner, target, at_root, ctx, iid):
    q = shlex.quote
    php = php_bin(site)
    composer_path = shutil.which("composer") or "/usr/local/bin/composer"
    composer = f"{php} {q(composer_path)}"
    base_tmp = os.path.join(core.home_of(owner), "tmp") if owner else "/tmp"
    tmp = os.path.join(base_tmp, f"eclat-inst-{secrets.token_hex(6)}")
    src = os.path.join(tmp, "src")
    root_flag = "" if owner else " --allow-root"
    wp_bin = shutil.which("wp")
    wp_phar = os.path.join(tmp, "wp-cli.phar")
    wp_cli = wp_bin or wp_phar
    db0 = ctx.get("db") or {}

    def job(w):
        r = Runner(w, owner, (db0.get("password", ""), ctx.get("admin_password", "")))
        version = app.get("version", "")
        try:
            w(f"Installing {app['name']} into {target} (PHP {site.get('php') or '-'}, running as "
              f"{owner['username'] if owner else 'root/www-data'})")
            r.sh(f"mkdir -p {q(src)} {q(target)}")
            m = app["method"]
            use_wp = m == "wordpress"
            if use_wp and not wp_bin and not DEMO:   # no wp-cli on the server: fetch the official phar for this install
                r.sh(f"curl -fsSL --retry 2 -o {q(wp_phar)} https://raw.githubusercontent.com/wp-cli/builds/gh-pages/phar/wp-cli.phar")
            wpx = q(wp_cli) if (wp_bin or DEMO) else f"{php} {q(wp_phar)}"
            # ---- 1. fetch into tmp/src
            if m in ("archive", "github", "file") or (m == "wordpress" and not use_wp):
                url = app.get("url") or "https://wordpress.org/latest.tar.gz"
                fmt = app.get("fmt") or ("tar.gz" if m == "wordpress" else "zip")
                if m == "github":
                    w(f"Resolving latest release of {app['repo']} ...")
                    url, tag = gh_release(app["repo"], app["asset"])
                    version = tag or version
                    w(f"Release {tag}: {url}")
                if m == "file":
                    r.sh(f"curl -fsSL --retry 2 -o {q(os.path.join(src, 'index.php'))} {q(url)}")
                else:
                    pkg = os.path.join(tmp, "pkg." + fmt)
                    x = os.path.join(tmp, "x")
                    r.sh(f"curl -fsSL --retry 2 -o {q(pkg)} {q(url)}")
                    r.sh(f"mkdir -p {q(x)}")
                    if fmt == "zip":
                        r.sh(f"unzip -q {q(pkg)} -d {q(x)}")
                    else:
                        flag = {"tar.gz": "-xzf", "tar.bz2": "-xjf", "tar": "-xf"}[fmt]
                        r.sh(f"tar {flag} {q(pkg)} -C {q(x)} --no-same-owner")
                    # pick the folder to install from: src_sub, or a single top-level folder
                    sub = app.get("src_sub")
                    if sub:
                        pick = (f"d=$(find {q(x)} -maxdepth 2 -type d -name {q(sub)} | head -n1); "
                                f"[ -n \"$d\" ] || {{ echo 'folder {sub} not found in package'; exit 1; }}; ")
                    else:
                        pick = (f"set -- {q(x)}/* {q(x)}/.[!.]*; d={q(x)}; n=$(ls -A {q(x)} | wc -l); "
                                f"if [ \"$n\" = 1 ] && [ -d \"$1\" ]; then d=\"$1\"; fi; ")
                    r.sh(pick + f"cp -a \"$d\"/. {q(src)}/")
            elif m == "wordpress":
                r.sh(f"{wpx} core download --path={q(src)}{root_flag}")
            elif m == "composer":
                repo = f" --repository-url={q(app['repo_url'])}" if app.get("repo_url") else ""
                r.sh(f"rmdir {q(src)} && {composer} create-project --no-interaction --prefer-dist{repo} "
                     f"{q(app['package'])} {q(src)}")
            elif m == "git":
                r.sh(f"rmdir {q(src)} && git clone --depth 1 --branch {q(app.get('branch', 'master'))} "
                     f"{q(app['repo'])} {q(src)}")
            if app.get("composer_install"):
                r.sh(f"cd {q(src)} && {composer} install --no-dev --no-interaction --prefer-dist")
            # ---- 2. move into place
            if m != "starter":
                r.sh(f"cp -a {q(src)}/. {q(target)}/")
            default_idx = os.path.join(target, "index.html")
            if os.path.isfile(default_idx) and DEFAULT_MARK in core.read_file(default_idx)[:4000]:
                r.sh(f"rm -f {q(default_idx)}")
            if m == "starter":
                if app["starter"] == "php":
                    r.put(os.path.join(target, "index.php"), PHP_STARTER, "644")
                else:
                    title = ctx.get("title") or site["domain"]
                    r.put(os.path.join(target, "index.html"), STATIC_STARTER.format(title=title, domain=site["domain"]), "644")
                    r.put(os.path.join(target, "style.css"), STATIC_CSS, "644")
            if DEMO:  # leave something real on disk so the demo installations list has files
                marker = os.path.join(target, "index.php" if app.get("min_php") else "index.html")
                if not os.path.exists(marker):
                    core.write_file(marker, f"<?php // demo install of {app['name']}\n" if marker.endswith(".php")
                                    else f"<!-- demo install of {app['name']} -->\n")
            # ---- 3. permissions
            r.sh(f"find {q(target)} -type d -exec chmod 755 {{}} + && find {q(target)} -type f -exec chmod 644 {{}} +")
            if not owner:
                core.chown_owner(target, None)
            # ---- 4. configure
            db = ctx.get("db")
            cli = app.get("cli")
            if cli == "wp" and db:
                if use_wp:
                    wp = f"{wpx} --path={q(target)}{root_flag}"
                    r.sh(f"{wp} config create --dbname={q(db['name'])} --dbuser={q(db['username'])} --dbhost=localhost "
                         f"--prompt=dbpass", input=db["password"] + "\n",
                         show=f"wp config create --dbname={db['name']} --dbuser={db['username']} (password from stdin)")
                    if ctx.get("admin_user"):
                        r.sh(f"{wp} core install --url={q(ctx['url'])} --title={q(ctx['title'])} "
                             f"--admin_user={q(ctx['admin_user'])} --admin_email={q(ctx['admin_email'])} "
                             f"--skip-email --prompt=admin_password", input=ctx["admin_password"] + "\n",
                             show=f"wp core install --url={ctx['url']} --admin_user={ctx['admin_user']} (password from stdin)")
                    if app.get("plugin"):
                        r.sh(f"{wp} plugin install {q(app['plugin'])} --activate")
                else:
                    cfg = r.get(os.path.join(target, "wp-config-sample.php"))
                    cfg = (cfg.replace("database_name_here", db["name"]).replace("username_here", db["username"])
                           .replace("password_here", db["password"]))
                    while "put your unique phrase here" in cfg:
                        cfg = cfg.replace("put your unique phrase here", secrets.token_urlsafe(48), 1)
                    r.put(os.path.join(target, "wp-config.php"), cfg, "640")
                    if app.get("plugin"):
                        purl = f"https://downloads.wordpress.org/plugin/{app['plugin']}.latest-stable.zip"
                        pz = os.path.join(tmp, "plugin.zip")
                        r.sh(f"curl -fsSL -o {q(pz)} {q(purl)} && unzip -q -o {q(pz)} -d "
                             f"{q(os.path.join(target, 'wp-content', 'plugins'))}")
                        w(f"{app['plugin']} plugin copied - activate it in wp-admin > Plugins after setup")
                    w("wp-cli not installed: finish the WordPress setup in the browser")
            elif cli == "env":
                envp = os.path.join(target, ".env")
                text = r.get(envp)
                if not text.strip():
                    text = r.get(os.path.join(target, ".env.example")) or "APP_NAME=App\n"
                vals = {"APP_URL": ctx["url"], "APP_ENV": "production", "APP_DEBUG": "false"}
                if db:
                    vals.update({"DB_CONNECTION": "mysql", "DB_HOST": "127.0.0.1", "DB_PORT": "3306",
                                 "DB_DATABASE": db["name"], "DB_USERNAME": db["username"], "DB_PASSWORD": db["password"]})
                r.put(envp, set_env(text, vals), "640")
            elif cli == "yourls" and db:
                sample = os.path.join(target, "user", "config-sample.php")
                cfg = r.get(sample)
                if cfg or DEMO:
                    rep = {"'YOURLS_DB_USER', 'your db user name'": f"'YOURLS_DB_USER', '{db['username']}'",
                           "'YOURLS_DB_PASS', 'your db password'": f"'YOURLS_DB_PASS', '{db['password']}'",
                           "'YOURLS_DB_NAME', 'yourls'": f"'YOURLS_DB_NAME', '{db['name']}'",
                           "'YOURLS_SITE', 'http://your-own-domain-here.com'": f"'YOURLS_SITE', '{ctx['url'].rstrip('/')}'",
                           "'YOURLS_COOKIEKEY', 'modify this text with something random'":
                               f"'YOURLS_COOKIEKEY', '{secrets.token_hex(24)}'"}
                    for a, b in rep.items():
                        cfg = cfg.replace(a, b)
                    if ctx.get("admin_user"):
                        cfg = re.sub(r"\$yourls_user_passwords = \[.*?\];",
                                     f"$yourls_user_passwords = [ '{ctx['admin_user']}' => '{ctx['admin_password']}' ];",
                                     cfg, flags=re.S)
                    r.put(os.path.join(target, "user", "config.php"), cfg, "640")
            for cmd in app.get("post", []):
                c = cmd.replace("{php}", php)
                r.sh(f"cd {q(target)} && {c}")
            # ---- 4b. finish the app's own setup (admin account, site name, tables) where the app has a CLI
            rec = recipes.recipe(app["id"])
            result = {}
            if rec.get("run") and not DEMO:
                w(f"Running {app['name']} setup ...")
                x = recipes.Ctx(r=r, php=php, composer=composer, target=target, db=db, url=ctx["url"], domain=site["domain"],
                                sub=ctx.get("sub", ""), scheme=ctx["url"].split(":")[0], title=ctx.get("title") or app["name"],
                                admin_user=ctx.get("admin_user", ""), admin_email=ctx.get("admin_email", ""),
                                admin_password=ctx.get("admin_password", ""), at_root=at_root, site=site, tmp=tmp,
                                opensearch=ctx.get("opensearch", False))
                result = rec["run"](x) or {}
            elif rec.get("run"):
                w(f"[demo mode] {app['name']} setup simulated: site name, admin account and database tables")
            done = rec.get("mode") == "auto" and not result.get("pending")
            execute("UPDATE installs SET setup_done=?, admin_user=COALESCE(NULLIF(?, ''), admin_user), notes=? WHERE id=?",
                    (1 if done else 0, result.get("admin_user", ""), result.get("notes", "") or app.get("notes", ""), iid))
            if result.get("admin"):
                execute("UPDATE installs SET admin_url=? WHERE id=?", (ctx["url"].rstrip("/") + result["admin"], iid))
            if result.get("notes"):
                w("Note: " + result["notes"])
            # ---- 5. web server
            if at_root:
                apply_rewrite(site["id"], app.get("rewrite") or ("default" if app.get("run_dir") else ""), w,
                              app.get("run_dir", ""))
            else:
                if app.get("rewrite"):
                    w(f"Installed in a subfolder: site-wide '{app['rewrite']}' rewrite rules were not applied.")
                if app.get("run_dir"):
                    execute("UPDATE installs SET url=? WHERE id=?", (ctx["url"].rstrip("/") + "/" + app["run_dir"] + "/", iid))
                    w(f"NOTE: the public folder is {app['run_dir']}/ - open {ctx['url'].rstrip('/')}/{app['run_dir']}/ "
                      f"or install at the site root and point the document root there.")
            execute("UPDATE installs SET status='installed', version=? WHERE id=?", (version, iid))
            if not done and app.get("setup"):
                w(f"Finish setup in the browser: {ctx['url'].rstrip('/')}{app['setup']} "
                  f"(open Setup & settings in My installations for step-by-step help)")
            if db:
                w(f"Database: {db['name']}  user: {db['username']}  host: localhost (see Setup & settings for the password)")
            w(f"{app['name']} installed: {ctx['url']}")
        except Exception:
            execute("UPDATE installs SET status='failed' WHERE id=?", (iid,))
            raise
        finally:
            try:
                r.sh(f"rm -rf {q(tmp)}", ok_fail=True)
            except Exception:  # noqa: BLE001
                pass

    return job


# ------------------------------------------------------------------------------------------- routes
def managed_catalog():
    """CATALOG with App Store Manager overrides applied (customers never get hidden / plan-restricted apps)."""
    try:
        from modules import marketplace
        return marketplace.apply_catalog("installer", CATALOG, key="id"), marketplace.custom_categories("installer")
    except ImportError:
        return list(CATALOG), []


@bp.get("/catalog")
def catalog():
    apps, extra = managed_catalog()
    out = []
    for a in apps:
        x = public_app(a)
        x.update({"hidden": a.get("hidden", False), "featured": a.get("featured", False), "color": a.get("color", ""),
                  "plans_only": a.get("plans_only", []) if core.is_admin() else []})
        out.append(x)
    cats = list(CATEGORIES) + [c for c in extra if c not in CATEGORIES]
    cats += [c for c in dict.fromkeys(x["cat"] for x in out) if c not in cats]
    return ok({"apps": out, "categories": [c for c in cats if any(x["cat"] == c for x in out)], "tools": tools(),
               "hints": TOOL_HINT})


@bp.get("/")
def list_installs():
    where, args = core.scope("i.owner_id")
    rows = query(f"SELECT i.*, COALESCE(u.username,'') AS owner FROM installs i LEFT JOIN users u ON u.id=i.owner_id "
                 f"WHERE {where} ORDER BY i.id DESC", args)
    for r in rows:
        r["updatable"] = r["app"] in ("wordpress", "woocommerce") and r["status"] == "installed"
        r.pop("admin_pass", None)
        r.pop("db_pass", None)
    return ok(rows)


SECURE_STEPS = {   # "Finish & secure" for apps whose web installer leaves files behind
    "osticket": "rm -rf setup && chmod 644 include/ost-config.php",
    "mybb": "rm -rf install && chmod 644 inc/config.php inc/settings.php 2>/dev/null; true",
    "typecho": "rm -f install.php",
    "dolibarr": "mkdir -p documents && touch documents/install.lock && rm -f htdocs/install/install.forced.php && "
                "chmod 444 htdocs/conf/conf.php",
    "matomo": "true",
    "yourls": "true",
}


@bp.get("/<int:iid>")
def install_details(iid):
    """Everything the Setup & settings screen shows (owner/admin only)."""
    i = get_install(iid)
    app = BY_ID.get(i["app"], {"id": i["app"], "name": i["name"]})
    setup = (i["url"].rstrip("/") + app["setup"]) if app.get("setup") and not i["setup_done"] else ""
    if i["run_dir"] and setup and i["url"].rstrip("/").endswith("/" + i["run_dir"]):
        setup = i["url"].rstrip("/") + app["setup"]
    i["steps"] = recipes.guide_steps(app, i, setup) if not i["setup_done"] else []
    i["setup_url"] = setup
    i["secure"] = i["app"] in SECURE_STEPS and not i["setup_done"]
    i["magento_cmd"] = recipes.magento_cmd(recipes.Ctx(target=i["path"], url=i["url"], db={
        "name": i["db_name"], "username": i["db_user"], "password": ""})) if i["app"] == "magento" and not i["setup_done"] else ""
    i["app_notes"] = app.get("notes", "")
    i["file_path"] = i["path"]
    return ok(i)


@bp.post("/<int:iid>/setup-done")
def mark_setup_done(iid):
    """Mark the browser setup as finished; for some apps also remove the installer files left behind."""
    i = get_install(iid)
    if i["app"] in SECURE_STEPS and i["status"] == "installed":
        site = core.own(query("SELECT * FROM sites WHERE id=?", (i["site_id"],), one=True), "Site")
        check(within(i["path"], site["root"]), "Invalid installation path")
        owner = site_owner(site)
        if not DEMO:
            code, out = core.run(["bash", "-c", core.run_as(owner, f"cd {shlex.quote(i['path'])} && {SECURE_STEPS[i['app']]}")])
            check(code == 0, "Could not tidy up the installer files: " + out[-300:])
    execute("UPDATE installs SET setup_done=1 WHERE id=?", (iid,))
    oplog("app_setup_done", i["url"])
    return ok(msg="Setup marked as finished" + (" and installer files removed" if i["app"] in SECURE_STEPS else ""))


@bp.post("/<int:iid>/forget")
def forget_secrets(iid):
    get_install(iid)
    execute("UPDATE installs SET admin_pass='', db_pass='' WHERE id=?", (iid,))
    return ok(msg="Saved passwords removed from the panel")


@bp.post("/install")
def install():
    d = core.json_body(request)
    app = BY_ID.get(str(d.get("app", "")))
    check(app, "Unknown app")
    try:
        from modules import marketplace
        marketplace.check_allowed("installer", app["id"], app["name"])   # hidden / plan-restricted in App Store Manager
    except ImportError:
        pass
    check(app["method"] != "manual", f"{app['name']} cannot be installed automatically - see its instructions")
    from modules.sites import get_site
    try:
        site = get_site(int(d.get("site_id") or 0))   # 404 unless the current user owns it
    except (TypeError, ValueError):
        raise PanelError("Choose a website")
    owner = site_owner(site)
    check(site["type"] != "proxy", "This website is a reverse proxy - choose a PHP website")
    if app.get("min_php"):
        check(site["type"] == "php" and site.get("php"), f"{app['name']} needs a PHP website")
        check(ver_tuple(site["php"]) >= ver_tuple(app["min_php"]),
              f"{app['name']} needs PHP {app['min_php']}+; this website uses PHP {site['php']}. "
              f"Change it in Websites > Manage > Runtime.")
    if app["method"] == "wordpress":
        core.check_feature("allow_wp", owner, "WordPress installer")
    if app["method"] == "git":
        core.check_feature("allow_git", owner, "Git deployment")
    t = tools()
    missing = [n for n in needed_tools(app) if not t.get(n)]
    check(not missing, f"{app['name']} needs {', '.join(missing)} on the server. " +
          " ".join(TOOL_HINT.get(m, "") for m in missing))

    sub = str(d.get("subdir") or "").strip().strip("/")
    if sub:
        check(SUB_RE.match(sub) and ".." not in sub.split("/") and "." not in sub.split("/"),
              "Subfolder: letters, numbers, . _ - and / only (no ..)")
    target = os.path.join(site["root"], *sub.split("/")) if sub else site["root"]
    allowed = core.home_of(owner) if owner else None
    check(within(target, site["root"]), "Invalid subfolder")
    if allowed:
        check(within(target, allowed), "Invalid install path")
    check(not query("SELECT id FROM installs WHERE path=? AND status<>'failed'", (target,), one=True),
          "Another app is already installed in that folder - delete it first")
    if not is_effectively_empty(target):
        check(d.get("overwrite"), "The target folder is not empty. Choose another subfolder or tick 'Overwrite existing files'.")

    ctx = {"title": "", "admin_user": "", "admin_email": "", "admin_password": "", "sub": sub}
    scheme = "https" if site.get("ssl") else "http"
    ctx["url"] = f"{scheme}://{site['domain']}/" + (sub + "/" if sub else "")
    rec = recipes.recipe(app["id"])
    fields = rec.get("fields", recipes.ALL)
    if "title" in fields:
        ctx["title"] = str(d.get("title") or app["name"] + " site").strip()[:80]
        check(TITLE_RE.match(ctx["title"]), "Site title contains characters that are not allowed")
    if "admin_user" in fields:
        ctx["admin_user"] = str(d.get("admin_user") or "").strip()
        user_re = re.compile(rec["user_re"]) if rec.get("user_re") else ADMIN_USER_RE
        check(user_re.match(ctx["admin_user"]), "Admin username: 3-32 letters, numbers, . _ -" if not rec.get("user_re")
              else f"Admin username is not valid for {app['name']} (letters, numbers, - and _ only)")
    if "admin_email" in fields:
        ctx["admin_email"] = str(d.get("admin_email") or "").strip()
        check(EMAIL_RE.match(ctx["admin_email"]), "Enter a valid admin email")
    if "admin_password" in fields:
        ctx["admin_password"] = str(d.get("admin_password") or "").strip()
        check(core.DB_PASS_RE.match(ctx["admin_password"]),
              "Admin password: 8-64 chars, letters/numbers and !@#%^*()_+-=.,:~ only")
        check(len(ctx["admin_password"]) >= rec.get("min_pw", 8),
              f"{app['name']} needs an admin password of at least {rec.get('min_pw', 8)} characters")
        if rec.get("symbol") or rec.get("mode") == "auto":
            pw = ctx["admin_password"]
            check(any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw),
                  "Admin password needs upper and lower case letters and a number")
            check(not rec.get("symbol") or any(not c.isalnum() for c in pw),
                  f"{app['name']} needs a symbol in the admin password, for example ! or #")
    if app["id"] == "magento" and not DEMO:
        import socket
        try:
            socket.create_connection(("127.0.0.1", 9200), timeout=2).close()
            ctx["opensearch"] = True
        except OSError:
            ctx["opensearch"] = False

    # database (created now so plan limits / errors show immediately)
    db = None
    db_id = 0
    if app["db"] and (d.get("create_db", True) or rec.get("mode") == "auto"):
        from modules.databases import create_database
        base = re.sub(r"[^a-z0-9]", "", app["id"])[:8]
        name = f"{base}_{secrets.token_hex(2)}"
        while query("SELECT id FROM databases WHERE name IN (?,?)", (name, f"{owner['username']}_{name}" if owner else name), one=True):
            name = f"{base}_{secrets.token_hex(2)}"
        db = create_database(name, name, core.gen_password(), "localhost", f"{app['name']} on {site['domain']}", owner)
        row = query("SELECT id FROM databases WHERE name=?", (db["name"],), one=True)
        db_id = row["id"] if row else 0
    ctx["db"] = db

    iid = execute("INSERT INTO installs(owner_id,app,name,version,site_id,domain,path,subdir,url,admin_url,db_id,db_name,"
                  "db_user,status,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (owner["id"] if owner else 0, app["id"], app["name"], app.get("version", ""), site["id"], site["domain"],
                   target, sub, ctx["url"], (ctx["url"].rstrip("/") + app["admin"]) if app.get("admin") else "",
                   db_id, db["name"] if db else "", db["username"] if db else "", "installing", int(time.time())))
    tid = core.start_task(f"Install {app['name']} on {site['domain']}/{sub}".rstrip("/"),
                          [build_job(app, site, owner, target, not sub, ctx, iid)])
    execute("UPDATE installs SET task_id=?, admin_user=?, admin_email=?, admin_pass=?, db_pass=?, setup_mode=?, run_dir=?, "
            "php=? WHERE id=?", (tid, ctx["admin_user"], ctx["admin_email"], ctx["admin_password"],
                                 db["password"] if db else "", rec.get("mode", "browser"), app.get("run_dir", ""),
                                 site.get("php") or "", iid))
    oplog("app_install", f"{app['name']} -> {ctx['url']}")
    return ok({"task": tid, "id": iid, "url": ctx["url"], "db": db, "setup_mode": rec.get("mode", "browser"),
               "setup": (ctx["url"].rstrip("/") + app["setup"]) if app.get("setup") else "",
               "run_dir": app.get("run_dir", ""), "notes": app.get("notes", "")},
              f"Installing {app['name']}")


@bp.post("/<int:iid>/delete")
def delete_install(iid):
    inst = get_install(iid)
    d = core.json_body(request)
    site = query("SELECT * FROM sites WHERE id=?", (inst["site_id"],), one=True)
    path = inst["path"]
    if d.get("remove_files", True) and site:
        core.own(site, "Site")
        owner = site_owner(site)
        check(within(path, site["root"]), "Installation path is outside the website - files not removed")
        if owner:
            check(within(path, core.home_of(owner)), "Invalid installation path")
        q = shlex.quote
        if DEMO:
            if os.path.isdir(path):
                if os.path.realpath(path) == os.path.realpath(site["root"]):
                    for f in os.listdir(path):
                        p = os.path.join(path, f)
                        shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
                else:
                    shutil.rmtree(path, ignore_errors=True)
        else:
            if os.path.realpath(path) == os.path.realpath(site["root"]):
                cmd = f"find {q(path)} -mindepth 1 -delete"
            else:
                cmd = f"rm -rf -- {q(path)}"
            code, out = core.run(["bash", "-c", core.run_as(owner, cmd)])
            check(code == 0, "Could not remove files: " + out[-500:])
    dropped = False
    if d.get("drop_db") and inst["db_id"]:
        from modules import databases
        dbrow = query("SELECT * FROM databases WHERE id=?", (inst["db_id"],), one=True)
        if dbrow and dbrow["name"] == inst["db_name"]:
            databases.get_db(inst["db_id"])        # ownership check
            databases.delete(inst["db_id"])        # drops DB + user, removes the row
            dropped = True
    execute("DELETE FROM installs WHERE id=?", (iid,))
    oplog("app_uninstall", f"{inst['name']} {inst['url']}")
    return ok({"db_dropped": dropped}, "Installation deleted")


@bp.post("/<int:iid>/update")
def update_install(iid):
    inst = get_install(iid)
    check(inst["app"] in ("wordpress", "woocommerce"), "Automatic updates are only available for WordPress")
    site = core.own(query("SELECT * FROM sites WHERE id=?", (inst["site_id"],), one=True), "Site")
    owner = site_owner(site)
    check(within(inst["path"], site["root"]), "Invalid installation path")
    pre = env_prefix(owner)
    if shutil.which("wp") or DEMO:
        wpb = shlex.quote(shutil.which("wp") or "wp")
    else:   # no wp-cli: use the official phar, downloaded into the owner's tmp folder for this update
        phar = os.path.join(core.home_of(owner) if owner else "/tmp", "tmp" if owner else "", "eclat-wp-cli.phar")
        pre += (f"curl -fsSL -o {shlex.quote(phar)} https://raw.githubusercontent.com/wp-cli/builds/gh-pages/phar/wp-cli.phar && ")
        wpb = f"{php_bin(site)} {shlex.quote(phar)}"
    wp = f"{wpb} --path={shlex.quote(inst['path'])}" + ("" if owner else " --allow-root")
    tid = core.start_task(f"Update WordPress on {inst['domain']}",
                          [core.run_as(owner, pre + f"{wp} core update && {wp} core update-db && {wp} core version")])
    execute("UPDATE installs SET version='latest' WHERE id=?", (iid,))
    oplog("app_update", inst["url"])
    return ok({"task": tid}, "Update started")


def on_site_delete(site):
    """Forget installations that lived in a deleted website."""
    execute("DELETE FROM installs WHERE site_id=?", (site["id"],))
