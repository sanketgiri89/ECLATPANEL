"""Per-app setup recipes for the one-click installer (modules/installer.py).

Every app gets one of three setup modes:
  auto    - the panel finishes the whole setup (database, site name, admin account) with the app's own CLI
  browser - the app can only be set up in its web installer; the panel prepares everything it can and shows
            step-by-step instructions with the exact values to type
  manual  - not installable by the panel (shown as a guide)

Recipes only use values from the catalog or strictly validated input (installer.install() checks them),
and every value is shlex-quoted. Commands run as the website owner through installer.Runner.
"""
import os
import secrets
import shlex
import urllib.parse

q = shlex.quote
ALL = ("title", "admin_user", "admin_email", "admin_password")


class Ctx:
    """Everything a recipe needs. Built by installer.build_job()."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    @property
    def base(self):
        return self.url.rstrip("/")

    def sh(self, cmd, **kw):
        return self.r.sh(f"cd {q(self.target)} && {cmd}", **kw)

    def db_url(self, scheme="mysql"):
        d = self.db
        return f"{scheme}://{urllib.parse.quote(d['username'], safe='')}:{urllib.parse.quote(d['password'], safe='')}@localhost/{d['name']}"

    def php_str(self, v):
        """Value for a single-quoted PHP string (inputs are validated; escape anyway)."""
        return str(v).replace("\\", "\\\\").replace("'", "\\'")

    def yml(self, v):
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


# ------------------------------------------------------------------------------------------- recipes
def joomla(x):
    d = x.db
    x.sh(f"{x.php} installation/joomla.php install --site-name={q(x.title)} --admin-user={q(x.admin_user)} "
         f"--admin-username={q(x.admin_user)} --admin-password={q(x.admin_password)} --admin-email={q(x.admin_email)} "
         f"--db-type=mysqli --db-host=localhost --db-user={q(d['username'])} --db-pass={q(d['password'])} "
         f"--db-name={q(d['name'])} --db-prefix=jml_ --db-encryption=0")
    x.sh("rm -rf installation")


def drupal(x):
    d = x.db
    x.sh(f"{x.composer} require drush/drush --no-interaction --prefer-dist")
    x.sh(f"{x.php} vendor/bin/drush site:install standard -y --db-url={q(x.db_url())} --site-name={q(x.title)} "
         f"--site-mail={q(x.admin_email)} --account-name={q(x.admin_user)} --account-mail={q(x.admin_email)} "
         f"--account-pass={q(x.admin_password)}")
    _ = d


def grav(x):
    x.sh(f"{x.php} bin/plugin login new-user -u {q(x.admin_user)} -p {q(x.admin_password)} -e {q(x.admin_email)} "
         f"-P b -N {q(x.admin_user)} -t Administrator -l en || {x.php} bin/plugin login newuser -u {q(x.admin_user)} "
         f"-p {q(x.admin_password)} -e {q(x.admin_email)} -P b -N {q(x.admin_user)} -t Administrator -l en")
    return {"admin_user": x.admin_user}


def concrete(x):
    d = x.db
    x.sh(f"C=vendor/bin/concrete; [ -f \"$C\" ] || C=public/concrete/bin/concrete; {x.php} \"$C\" c5:install -n "
         f"--db-server=localhost --db-username={q(d['username'])} --db-password={q(d['password'])} "
         f"--db-database={q(d['name'])} --site={q(x.title)} --starting-point=atomik_full "
         f"--admin-email={q(x.admin_email)} --admin-password={q(x.admin_password)}")
    return {"admin_user": "admin"}


def typo3(x):
    d = x.db
    x.sh(f"{x.php} vendor/bin/typo3 setup -n --force --driver=mysqli --host=localhost --port=3306 "
         f"--dbname={q(d['name'])} --username={q(d['username'])} --password={q(d['password'])} "
         f"--admin-username={q(x.admin_user)} --admin-user-password={q(x.admin_password)} --admin-email={q(x.admin_email)} "
         f"--project-name={q(x.title)} --server-type=other")


def winter(x):
    x.sh(f"{x.php} artisan winter:passwd admin {q(x.admin_password)}")
    return {"admin_user": "admin"}


def prestashop(x):
    d = x.db
    adm = "admin" + secrets.token_hex(4)
    x.sh("if [ -f prestashop.zip ]; then unzip -q -o prestashop.zip && rm -f prestashop.zip; fi")
    ssl = "1" if x.scheme == "https" else "0"
    x.sh(f"{x.php} install/index_cli.php --domain={q(x.domain)} --base_uri={q('/' + x.sub + ('/' if x.sub else ''))} "
         f"--db_server=localhost --db_name={q(d['name'])} --db_user={q(d['username'])} --db_password={q(d['password'])} "
         f"--prefix=ps_ --email={q(x.admin_email)} --password={q(x.admin_password)} --firstname=Shop --lastname=Admin "
         f"--name={q(x.title)} --language=en --country=us --ssl={ssl} --newsletter=0 --send_email=0")
    x.sh(f"rm -rf install && if [ -d admin ]; then mv admin {q(adm)}; fi")
    return {"admin": f"/{adm}/", "admin_user": x.admin_email}


def opencart(x):
    d = x.db
    x.sh(f"{x.php} install/cli_install.php install --username {q(x.admin_user)} --password {q(x.admin_password)} "
         f"--email {q(x.admin_email)} --http_server {q(x.base + '/')} --db_driver mysqli --db_hostname localhost "
         f"--db_username {q(d['username'])} --db_password {q(d['password'])} --db_database {q(d['name'])} "
         f"--db_port 3306 --db_prefix oc_")
    x.sh("rm -rf install")


def magento(x):
    d = x.db
    if not x.opensearch:
        return {"pending": True, "notes": "OpenSearch is not running on 127.0.0.1:9200, so the final Magento setup "
                "was not run. Install OpenSearch, then run the command shown in Setup & settings."}
    front = "admin_" + secrets.token_hex(3)
    x.sh(f"{x.php} -d memory_limit=2G bin/magento setup:install --base-url={q(x.base + '/')} --db-host=localhost "
         f"--db-name={q(d['name'])} --db-user={q(d['username'])} --db-password={q(d['password'])} "
         f"--admin-firstname=Store --admin-lastname=Admin --admin-email={q(x.admin_email)} --admin-user={q(x.admin_user)} "
         f"--admin-password={q(x.admin_password)} --language=en_US --currency=USD --timezone=UTC --use-rewrites=1 "
         f"--search-engine=opensearch --opensearch-host=127.0.0.1 --opensearch-port=9200 --backend-frontname={front}")
    return {"admin": f"/{front}"}


def magento_cmd(x):
    d = x.db or {"name": "<db>", "username": "<user>", "password": "<password>"}
    return (f"cd {x.target} && php -d memory_limit=2G bin/magento setup:install --base-url={x.base}/ --db-host=localhost "
            f"--db-name={d['name']} --db-user={d['username']} --db-password=<db password> --admin-firstname=Store "
            f"--admin-lastname=Admin --admin-email=<email> --admin-user=<user> --admin-password=<password> "
            f"--search-engine=opensearch --opensearch-host=127.0.0.1 --opensearch-port=9200 --use-rewrites=1")


def _tinker(x, code):
    x.sh(f"{x.php} artisan tinker --execute={q(code)}")


def bagisto(x):
    x.sh(f"{x.php} artisan migrate --force && {x.php} artisan db:seed --force && {x.php} artisan storage:link || true")
    _tinker(x, "DB::table('admins')->where('id',1)->update(['name'=>'{u}','email'=>'{e}','password'=>bcrypt('{p}')]);".format(
        u=x.php_str(x.admin_user), e=x.php_str(x.admin_email), p=x.php_str(x.admin_password)))
    return {"admin_user": x.admin_email}


def phpbb(x):
    d = x.db
    yml = f"""installer:
    admin:
        name: {x.yml(x.admin_user)}
        password: {x.yml(x.admin_password)}
        email: {x.yml(x.admin_email)}
    board:
        lang: en
        name: {x.yml(x.title)}
        description: {x.yml('Welcome to ' + x.title)}
    database:
        dbms: mysqli
        dbhost: localhost
        dbport: ~
        dbuser: {x.yml(d['username'])}
        dbpasswd: {x.yml(d['password'])}
        dbname: {x.yml(d['name'])}
        table_prefix: phpbb_
    email:
        enabled: false
    server:
        cookie_secure: {'true' if x.scheme == 'https' else 'false'}
        server_protocol: {x.scheme}://
        force_server_vars: false
        server_name: {x.domain}
        server_port: {443 if x.scheme == 'https' else 80}
        script_path: {x.yml('/' + x.sub if x.sub else '/')}
    extensions: []
"""
    cfg = os.path.join(x.tmp, "phpbb-install.yml")
    x.r.put(cfg, yml, "600")
    x.sh(f"{x.php} install/phpbbcli.php install {q(cfg)}")
    x.sh("rm -rf install")


def flarum(x):
    d = x.db
    yml = f"""debug: false
baseUrl: {x.yml(x.base)}
databaseConfiguration:
  driver: mysql
  host: localhost
  port: 3306
  database: {x.yml(d['name'])}
  username: {x.yml(d['username'])}
  password: {x.yml(d['password'])}
  prefix: ''
adminUser:
  username: {x.yml(x.admin_user)}
  password: {x.yml(x.admin_password)}
  email: {x.yml(x.admin_email)}
settings:
  forum_title: {x.yml(x.title)}
"""
    cfg = os.path.join(x.tmp, "flarum-install.yml")
    x.r.put(cfg, yml, "600")
    x.sh(f"{x.php} flarum install --file={q(cfg)}")


def mediawiki(x):
    d = x.db
    x.sh(f"{x.php} maintenance/install.php --dbname={q(d['name'])} --dbuser={q(d['username'])} --dbpass={q(d['password'])} "
         f"--dbserver=localhost --dbprefix=mw_ --server={q(x.scheme + '://' + x.domain)} "
         f"--scriptpath={q('/' + x.sub if x.sub else '')} --lang=en --pass={q(x.admin_password)} {q(x.title)} {q(x.admin_user)}")


def dokuwiki(x):
    h = x.r.sh(f"P={q(x.admin_password)} {x.php} -r 'echo password_hash(getenv(\"P\"), PASSWORD_BCRYPT);'",
               show="php: hash the admin password", quiet=True).strip().splitlines()
    pw_hash = h[-1] if h and h[-1].startswith("$2") else ""
    if not pw_hash:   # demo mode, or php missing: plain md5-crypt fallback is not supported -> keep installer
        pw_hash = "$2y$10$demo.hash.only.in.demo.mode......................"
    x.r.put(os.path.join(x.target, "conf", "local.php"),
            "<?php\n" f"$conf['title'] = '{x.php_str(x.title)}';\n$conf['lang'] = 'en';\n$conf['license'] = 'cc-by-sa';\n"
            "$conf['useacl'] = 1;\n$conf['superuser'] = '@admin';\n$conf['disableactions'] = 'register';\n"
            "$conf['userewrite'] = 1;\n", "640")
    x.r.put(os.path.join(x.target, "conf", "users.auth.php"),
            "# users.auth.php - written by Eclatrecon Panel\n"
            f"{x.admin_user}:{pw_hash}:{x.admin_user}:{x.admin_email}:admin,user\n", "640")
    x.r.put(os.path.join(x.target, "conf", "acl.auth.php"), "# acl.auth.php\n*\t@ALL\t1\n*\t@user\t8\n", "640")
    x.sh("rm -f install.php")


def bookstack(x):
    _tinker(x, "DB::table('users')->where('email','admin@admin.com')->update(['name'=>'{u}','email'=>'{e}',"
               "'password'=>Hash::make('{p}')]);".format(u=x.php_str(x.admin_user), e=x.php_str(x.admin_email),
                                                         p=x.php_str(x.admin_password)))
    return {"admin_user": x.admin_email}


def moodle(x):
    d = x.db
    data = os.path.join(os.path.dirname(x.target.rstrip("/")), "moodledata-" + os.path.basename(x.target.rstrip("/")))
    x.r.sh(f"mkdir -p {q(data)} && chmod 770 {q(data)}")
    x.r.put(os.path.join(x.target, ".user.ini"), "max_input_vars = 5000\n", "644")
    short = "".join(c for c in x.title if c.isalnum())[:15] or "site"
    x.sh(f"{x.php} -d max_input_vars=5000 admin/cli/install.php --non-interactive --agree-license --lang=en "
         f"--wwwroot={q(x.base)} --dataroot={q(data)} --dbtype=mariadb --dbhost=localhost --dbname={q(d['name'])} "
         f"--dbuser={q(d['username'])} --dbpass={q(d['password'])} --prefix=mdl_ --fullname={q(x.title)} "
         f"--shortname={q(short)} --adminuser={q(x.admin_user)} --adminpass={q(x.admin_password)} "
         f"--adminemail={q(x.admin_email)}")
    x.sh("chmod 640 config.php || true")
    return {"notes": f"Moodle's data folder is {data} (outside the website). Add a cron job: php {x.target}/admin/cli/cron.php every minute."}


def nextcloud(x):
    d = x.db
    x.sh(f"{x.php} occ maintenance:install --database=mysql --database-name={q(d['name'])} --database-host=localhost "
         f"--database-user={q(d['username'])} --database-pass={q(d['password'])} "
         f"--admin-user={q(x.admin_user)} --admin-pass={q(x.admin_password)}")
    x.sh(f"{x.php} occ config:system:set trusted_domains 1 --value={q(x.domain)}")
    x.sh(f"{x.php} occ config:system:set overwrite.cli.url --value={q(x.base)} || true")
    if x.admin_email:
        x.sh(f"{x.php} occ user:setting {q(x.admin_user)} settings email {q(x.admin_email)} || true")


def yourls(x):
    # config.php was written by the installer; create the tables by calling the installer page once
    x.r.sh(f"curl -fsS -m 30 -o /dev/null -d install=1 {q(x.base + '/admin/install.php')} || true",
           show=f"POST {x.base}/admin/install.php (create the tables)")
    return {"notes": "If the admin page still asks to install, open it and press Install YOURLS once."}


def freshrss(x):
    d = x.db
    base = x.base if x.at_root else x.base + "/p"
    x.sh(f"{x.php} cli/do-install.php --default-user {q(x.admin_user)} --auth-type form --environment production "
         f"--base-url {q(base)} --language en --db-type mysql --db-host localhost --db-user {q(d['username'])} "
         f"--db-password {q(d['password'])} --db-base {q(d['name'])} --db-prefix freshrss_")
    x.sh(f"{x.php} cli/create-user.php --user {q(x.admin_user)} --password {q(x.admin_password)} "
         f"--email {q(x.admin_email)} --language en")
    x.sh("chmod -R g+w data || true")


def kanboard(x):
    x.sh(f"{x.php} cli db:migrate")
    x.sh(f"KB_U={q(x.admin_user)} KB_P={q(x.admin_password)} {x.php} -r "
         + q("$db=new PDO('sqlite:data/db.sqlite');$s=$db->prepare('UPDATE users SET username=?, password=? WHERE id=1');"
             "$s->execute([getenv('KB_U'), password_hash(getenv('KB_P'), PASSWORD_BCRYPT)]);"),
         show="set the Kanboard admin username and password")


def roundcube(x):
    cfg = ("<?php\n$config = [];\n"
           f"$config['db_dsnw'] = '{x.php_str(x.db_url('mysql'))}';\n"
           "$config['imap_host'] = 'localhost:143';\n$config['smtp_host'] = 'localhost:25';\n"
           "$config['smtp_user'] = '';\n$config['smtp_pass'] = '';\n"
           f"$config['product_name'] = '{x.php_str(x.title)}';\n"
           f"$config['des_key'] = '{secrets.token_urlsafe(18)[:24]}';\n"
           "$config['plugins'] = ['archive', 'zipdownload', 'managesieve'];\n$config['skin'] = 'elastic';\n"
           "$config['enable_installer'] = false;\n")
    x.r.put(os.path.join(x.target, "config", "config.inc.php"), cfg, "640")
    x.sh("bin/initdb.sh --dir=SQL")
    x.sh("rm -rf installer")
    return {"admin_user": "(any mailbox on this server)"}


def dolibarr(x):
    d = x.db
    forced = ("<?php\n// Pre-filled by Eclatrecon Panel - the web installer only needs a few clicks\n"
              "$force_install_noedit = 2;\n$force_install_type = 'mysqli';\n$force_install_dbserver = 'localhost';\n"
              "$force_install_port = 3306;\n"
              f"$force_install_database = '{x.php_str(d['name'])}';\n"
              f"$force_install_databaselogin = '{x.php_str(d['username'])}';\n"
              f"$force_install_databasepass = '{x.php_str(d['password'])}';\n"
              "$force_install_createdatabase = false;\n$force_install_createuser = false;\n"
              f"$force_install_main_data_root = '{x.php_str(os.path.join(x.target, 'documents'))}';\n"
              f"$force_install_dolibarrlogin = '{x.php_str(x.admin_user)}';\n"
              "$force_install_prefix = 'llx_';\n")
    x.r.put(os.path.join(x.target, "htdocs", "install", "install.forced.php"), forced, "640")


def invoiceninja(x):
    x.sh(f"{x.php} artisan migrate --force && {x.php} artisan db:seed --force")
    x.sh(f"{x.php} artisan ninja:create-account --email={q(x.admin_email)} --password={q(x.admin_password)}")
    x.sh(f"{x.php} artisan optimize || true")
    return {"admin_user": x.admin_email, "admin": "/"}


def akaunting(x):
    d = x.db
    x.sh(f"{x.php} artisan install --db-host=localhost --db-port=3306 --db-name={q(d['name'])} "
         f"--db-username={q(d['username'])} --db-password={q(d['password'])} --db-prefix=ak_ "
         f"--company-name={q(x.title)} --company-email={q(x.admin_email)} --admin-email={q(x.admin_email)} "
         f"--admin-password={q(x.admin_password)} --locale=en-GB --no-interaction")
    return {"admin_user": x.admin_email}


def suitecrm(x):
    d = x.db
    x.sh(f"{x.php} bin/console suitecrm:app:install -u {q(x.admin_user)} -p {q(x.admin_password)} "
         f"-U {q(d['username'])} -P {q(d['password'])} -H localhost -N {q(d['name'])} -S {q(x.base)} -d no")


# ------------------------------------------------------------------------------------------- recipe table
# mode, setup fields asked in the install form, recipe, extra browser-setup steps, user-name rule note
RECIPES = {
    "wordpress": {"mode": "auto", "fields": ALL},
    "woocommerce": {"mode": "auto", "fields": ALL},
    "joomla": {"mode": "auto", "fields": ALL, "run": joomla, "min_pw": 12},
    "drupal": {"mode": "auto", "fields": ALL, "run": drupal},
    "grav": {"mode": "auto", "fields": ALL, "run": grav},
    "concrete": {"mode": "auto", "fields": ("title", "admin_email", "admin_password"), "run": concrete},
    "typo3": {"mode": "auto", "fields": ALL, "run": typo3},
    "winter": {"mode": "auto", "fields": ("admin_password",), "run": winter},
    "typecho": {"mode": "browser", "fields": ALL, "guide": [
        "On the welcome screen click Start installation.",
        "Database: adapter Pdo_Mysql, host localhost, port 3306, then the database name, user and password below. "
        "Table prefix: typecho_.",
        "Create the administrator with the username, password and email below, then click Continue."]},
    "ghost": {"mode": "manual", "fields": ()},
    "woocommerce_": {},
    "prestashop": {"mode": "auto", "fields": ALL, "run": prestashop},
    "opencart": {"mode": "auto", "fields": ALL, "run": opencart},
    "magento": {"mode": "auto", "fields": ALL, "run": magento},
    "bagisto": {"mode": "auto", "fields": ALL, "run": bagisto},
    "phpbb": {"mode": "auto", "fields": ALL, "run": phpbb},
    "flarum": {"mode": "auto", "fields": ALL, "run": flarum, "user_re": r"^[A-Za-z0-9_-]{3,30}$"},
    "mybb": {"mode": "browser", "fields": ALL, "guide": [
        "Click Next through the welcome, license and requirements pages.",
        "Database: engine MySQL Improved, host localhost, and the database name, user and password below. "
        "Table prefix: mybb_.",
        "Board configuration: keep the suggested URLs, enter your forum name.",
        "Create the administrator account with the username, password and email below, then Finish."]},
    "mediawiki": {"mode": "auto", "fields": ALL, "run": mediawiki, "min_pw": 10},
    "dokuwiki": {"mode": "auto", "fields": ALL, "run": dokuwiki},
    "bookstack": {"mode": "auto", "fields": ("admin_user", "admin_email", "admin_password"), "run": bookstack},
    "moodle": {"mode": "auto", "fields": ALL, "run": moodle, "symbol": True},
    "nextcloud": {"mode": "auto", "fields": ("admin_user", "admin_email", "admin_password"), "run": nextcloud},
    "owncloud": {"mode": "auto", "fields": ("admin_user", "admin_email", "admin_password"), "run": nextcloud},
    "matomo": {"mode": "browser", "fields": ("admin_user", "admin_email", "admin_password"), "guide": [
        "Click Next on the welcome and system check pages.",
        "Database setup: server 127.0.0.1, then the login, password and database name below. Table prefix: matomo_, "
        "adapter PDO\\MYSQL. Click Next until the tables are created.",
        "Superuser: use the username, password and email below.",
        "Set up your first website (name and URL), copy the tracking code into your site, then click Continue to Matomo."]},
    "yourls": {"mode": "auto", "fields": ("title", "admin_user", "admin_password"), "run": yourls},
    "freshrss": {"mode": "auto", "fields": ("admin_user", "admin_email", "admin_password"), "run": freshrss,
                 "user_re": r"^[a-z0-9_]{3,16}$"},
    "kanboard": {"mode": "auto", "fields": ("admin_user", "admin_password"), "run": kanboard},
    "roundcube": {"mode": "auto", "fields": ("title",), "run": roundcube},
    "adminer": {"mode": "auto", "fields": ()},
    "laravel": {"mode": "auto", "fields": ()},
    "symfony": {"mode": "auto", "fields": ()},
    "codeigniter": {"mode": "auto", "fields": ()},
    "cakephp": {"mode": "auto", "fields": ()},
    "slim": {"mode": "auto", "fields": ()},
    "php-starter": {"mode": "auto", "fields": ()},
    "static-starter": {"mode": "auto", "fields": ("title",)},
    "dolibarr": {"mode": "browser", "fields": ("admin_user", "admin_password"), "run": dolibarr, "guide": [
        "The database details are already filled in for you. Click Next step on each page.",
        "On the last page create the Dolibarr administrator: login is filled in, type the password below.",
        "After setup, lock the installer: create an empty file named install.lock in the documents folder "
        "(File Manager) - Dolibarr shows this reminder too."]},
    "invoiceninja": {"mode": "auto", "fields": ("admin_email", "admin_password"), "run": invoiceninja},
    "akaunting": {"mode": "auto", "fields": ("title", "admin_email", "admin_password"), "run": akaunting},
    "suitecrm": {"mode": "auto", "fields": ALL, "run": suitecrm},
    "osticket": {"mode": "browser", "fields": ALL, "guide": [
        "Click Continue on the prerequisites page.",
        "System settings: helpdesk name and default email (any address you own).",
        "Admin user: first/last name, email, and the username and password below.",
        "Database: MySQL table prefix ost_, hostname localhost, and the database name, user and password below. "
        "Click Install Now.",
        "After installing, the panel's Settings tab can remove the setup folder for you (or delete setup/ in the File "
        "Manager) and set include/ost-config.php back to read-only (644)."]},
}
RECIPES.pop("woocommerce_", None)


def recipe(app_id):
    return RECIPES.get(app_id, {"mode": "browser", "fields": ALL})


def guide_steps(app, inst, setup_url):
    """Plain-language steps for apps that finish in the browser."""
    r = recipe(app["id"])
    steps = []
    if r.get("mode") == "manual":
        return [app.get("notes", "")]
    if setup_url:
        steps.append(f"Open the setup page: {setup_url}")
    steps += r.get("guide") or (["Follow the installer. Use the database values below when it asks for them."]
                                if inst.get("db_name") else ["Follow the installer."])
    return steps
