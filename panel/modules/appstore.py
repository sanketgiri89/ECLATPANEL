"""App Store: one-click install of server software + background task logs."""
import os

from flask import Blueprint

import core
from core import ok, query, oplog, check, DEMO

bp = Blueprint("appstore", __name__, url_prefix="/api/apps")

APT = "apt-get -o DPkg::Lock::Timeout=600 -y"
PHP_REPO = ("if ! ls /etc/apt/sources.list.d/ | grep -qiE 'ondrej|sury|php'; then "
            "if grep -qi ubuntu /etc/os-release; then " + APT + " install software-properties-common && "
            "add-apt-repository -y ppa:ondrej/php; else " + APT + " install curl lsb-release ca-certificates && "
            "curl -sSL https://packages.sury.org/php/README.txt | bash -x; fi; fi && apt-get update")
PHP_EXT = "fpm cli mysql curl gd mbstring xml zip intl bcmath soap opcache imagick redis readline"

PMA = r"""set -e
cd /tmp && rm -rf pma_x pma.zip
curl -fsSL -o pma.zip https://www.phpmyadmin.net/downloads/phpMyAdmin-latest-all-languages.zip
""" + APT + r""" install unzip
unzip -q pma.zip -d pma_x && rm -rf /www/server/phpmyadmin && mkdir -p /www/server
mv pma_x/phpMyAdmin-* /www/server/phpmyadmin && rm -rf pma_x pma.zip
cd /www/server/phpmyadmin && cp config.sample.inc.php config.inc.php
sed -i "s|\$cfg\['blowfish_secret'\] = '';|\$cfg['blowfish_secret'] = '$(head -c 32 /dev/urandom | base64 | tr -dc A-Za-z0-9 | head -c 32)';|" config.inc.php
mkdir -p tmp && chown -R www-data:www-data /www/server/phpmyadmin
PHPV=$(ls /etc/php | sort -V | tail -1)
cat > /etc/nginx/sites-available/phpmyadmin.conf <<EOF
server {
    listen 888;
    root /www/server/phpmyadmin;
    index index.php;
    location / { try_files \$uri \$uri/ =404; }
    location ~ \.php$ { include snippets/fastcgi-php.conf; fastcgi_pass unix:/run/php/php$PHPV-fpm.sock; }
    location ~ /(libraries|setup|templates|tmp) { deny all; }
}
EOF
ln -sf /etc/nginx/sites-available/phpmyadmin.conf /etc/nginx/sites-enabled/phpmyadmin.conf
nginx -t && systemctl reload nginx
ufw allow 888/tcp || true
echo "phpMyAdmin available at http://SERVER_IP:888 (log in with a database user)"
"""


MAIL = r"""set -e
HOST=$(hostname -f)
echo "postfix postfix/mailname string $HOST" | debconf-set-selections
echo "postfix postfix/main_mailer_type string 'Internet Site'" | debconf-set-selections
""" + APT + r""" install postfix dovecot-core dovecot-imapd dovecot-pop3d dovecot-lmtpd opendkim opendkim-tools ssl-cert openssl
getent group vmail >/dev/null || groupadd -g 5000 vmail
id vmail >/dev/null 2>&1 || useradd -u 5000 -g vmail -s /usr/sbin/nologin -d /var/vmail -m vmail
mkdir -p /var/vmail && chown -R vmail:vmail /var/vmail
mkdir -p /etc/eclat-mail/keys && cd /etc/eclat-mail
touch domains mailboxes aliases users KeyTable SigningTable
printf "127.0.0.1\nlocalhost\n::1\n" > TrustedHosts
chown root:dovecot users && chmod 640 users && chown -R opendkim:opendkim keys
postconf -e "myhostname = $HOST" "mydestination = localhost" "inet_interfaces = all" "inet_protocols = all" \
  "virtual_mailbox_domains = texthash:/etc/eclat-mail/domains" \
  "virtual_mailbox_maps = texthash:/etc/eclat-mail/mailboxes" \
  "virtual_alias_maps = texthash:/etc/eclat-mail/aliases" \
  "virtual_transport = lmtp:unix:private/dovecot-lmtp" \
  "smtpd_sasl_type = dovecot" "smtpd_sasl_path = private/auth" "smtpd_sasl_auth_enable = yes" \
  "smtpd_tls_cert_file = /etc/ssl/certs/ssl-cert-snakeoil.pem" "smtpd_tls_key_file = /etc/ssl/private/ssl-cert-snakeoil.key" \
  "smtpd_tls_security_level = may" "smtp_tls_security_level = may" "smtpd_tls_auth_only = yes" \
  "smtpd_recipient_restrictions = permit_sasl_authenticated, permit_mynetworks, reject_unauth_destination" \
  "milter_default_action = accept" "smtpd_milters = inet:127.0.0.1:8891" "non_smtpd_milters = inet:127.0.0.1:8891" \
  "message_size_limit = 52428800" "mailbox_size_limit = 0"
postconf -M submission/inet="submission inet n - y - - smtpd"
postconf -P "submission/inet/syslog_name=postfix/submission" "submission/inet/smtpd_tls_security_level=encrypt" \
  "submission/inet/smtpd_sasl_auth_enable=yes" "submission/inet/smtpd_recipient_restrictions=permit_sasl_authenticated,reject"
postconf -M smtps/inet="smtps inet n - y - - smtpd"
postconf -P "smtps/inet/syslog_name=postfix/smtps" "smtps/inet/smtpd_tls_wrappedmode=yes" \
  "smtps/inet/smtpd_sasl_auth_enable=yes" "smtps/inet/smtpd_recipient_restrictions=permit_sasl_authenticated,reject"
sed -i 's/^!include auth-system.conf.ext/#!include auth-system.conf.ext/' /etc/dovecot/conf.d/10-auth.conf
cat > /etc/dovecot/conf.d/99-eclat.conf <<'EOF'
protocols = imap pop3 lmtp
mail_location = maildir:~/Maildir
first_valid_uid = 5000
auth_mechanisms = plain login
disable_plaintext_auth = yes
passdb {
  driver = passwd-file
  args = scheme=SHA512-CRYPT username_format=%u /etc/eclat-mail/users
}
userdb {
  driver = passwd-file
  args = username_format=%u /etc/eclat-mail/users
  default_fields = uid=vmail gid=vmail home=/var/vmail/%d/%n
}
service lmtp {
  unix_listener /var/spool/postfix/private/dovecot-lmtp {
    mode = 0600
    user = postfix
    group = postfix
  }
}
service auth {
  unix_listener /var/spool/postfix/private/auth {
    mode = 0660
    user = postfix
    group = postfix
  }
}
ssl = yes
ssl_cert = </etc/ssl/certs/ssl-cert-snakeoil.pem
ssl_key = </etc/ssl/private/ssl-cert-snakeoil.key
mail_plugins = $mail_plugins quota
plugin {
  quota = maildir:User quota
}
protocol imap {
  mail_plugins = $mail_plugins imap_quota
}
EOF
cat > /etc/opendkim.conf <<'EOF'
Syslog yes
UMask 007
Mode sv
Canonicalization relaxed/simple
KeyTable refile:/etc/eclat-mail/KeyTable
SigningTable refile:/etc/eclat-mail/SigningTable
ExternalIgnoreList /etc/eclat-mail/TrustedHosts
InternalHosts /etc/eclat-mail/TrustedHosts
Socket inet:8891@127.0.0.1
PidFile /run/opendkim/opendkim.pid
UserID opendkim
EOF
systemctl enable opendkim dovecot postfix
systemctl restart opendkim dovecot postfix
for p in 25 465 587 143 993 110 995; do ufw allow $p/tcp || true; done
echo "Mail server ready. Add a mail domain in the Email page and create its DNS records."
echo "Note: many VPS providers block outgoing port 25 until you ask them to open it."
"""

ROUNDCUBE = r"""set -e
RC=1.6.9
""" + APT + r""" install unzip
PHPV=$(ls /etc/php | sort -V | tail -1)
[ -n "$PHPV" ] || { echo "Install a PHP version first"; exit 1; }
""" + APT + r""" install php$PHPV-sqlite3 php$PHPV-intl php$PHPV-mbstring php$PHPV-xml php$PHPV-zip php$PHPV-curl php$PHPV-gd
cd /tmp && rm -rf rc.tgz roundcubemail-$RC
curl -fsSL -o rc.tgz https://github.com/roundcube/roundcubemail/releases/download/$RC/roundcubemail-$RC-complete.tar.gz
tar xzf rc.tgz && rm -rf /www/server/roundcube && mkdir -p /www/server && mv roundcubemail-$RC /www/server/roundcube && rm -f rc.tgz
cd /www/server/roundcube && mkdir -p db
KEY=$(head -c 48 /dev/urandom | base64 | tr -dc A-Za-z0-9 | head -c 24)
cat > config/config.inc.php <<EOF
<?php
\$config = [];
\$config['db_dsnw'] = 'sqlite:////www/server/roundcube/db/roundcube.db?mode=0640';
\$config['imap_host'] = 'localhost:143';
\$config['smtp_host'] = 'tls://localhost:587';
\$config['smtp_user'] = '%u';
\$config['smtp_pass'] = '%p';
\$config['imap_conn_options'] = ['ssl' => ['verify_peer' => false, 'verify_peer_name' => false]];
\$config['smtp_conn_options'] = ['ssl' => ['verify_peer' => false, 'verify_peer_name' => false]];
\$config['support_url'] = '';
\$config['product_name'] = 'Webmail';
\$config['des_key'] = '$KEY';
\$config['plugins'] = ['archive', 'zipdownload', 'markasjunk', 'managesieve'];
\$config['skin'] = 'elastic';
\$config['enable_installer'] = false;
EOF
php$PHPV bin/initdb.sh --dir=SQL || true
rm -rf installer
chown -R www-data:www-data /www/server/roundcube
cat > /etc/nginx/sites-available/roundcube.conf <<EOF
server {
    listen 8090;
    root /www/server/roundcube;
    index index.php;
    client_max_body_size 50m;
    location / { try_files \$uri \$uri/ /index.php?\$query_string; }
    location ~ \.php$ { include snippets/fastcgi-php.conf; fastcgi_pass unix:/run/php/php$PHPV-fpm.sock; }
    location ~ ^/(config|temp|logs|db|bin|SQL)/ { deny all; }
    location ~ /\. { deny all; }
}
EOF
ln -sf /etc/nginx/sites-available/roundcube.conf /etc/nginx/sites-enabled/roundcube.conf
nginx -t && systemctl reload nginx
ufw allow 8090/tcp || true
echo "Webmail ready at http://SERVER_IP:8090 - log in with a full email address and its password."
echo "Tip: create a Proxy website such as webmail.yourdomain.com -> port 8090 and enable SSL."
"""

PUREFTPD = r"""set -e
""" + APT + r""" install pure-ftpd
touch /etc/pure-ftpd/pureftpd.passwd
pure-pw mkdb || true
echo "/etc/pure-ftpd/pureftpd.pdb" > /etc/pure-ftpd/conf/PureDB
ln -sf ../conf/PureDB /etc/pure-ftpd/auth/50pure
echo "no" > /etc/pure-ftpd/conf/PAMAuthentication
echo "no" > /etc/pure-ftpd/conf/UnixAuthentication
echo "yes" > /etc/pure-ftpd/conf/ChrootEveryone
echo "39000 40000" > /etc/pure-ftpd/conf/PassivePortRange
echo "1" > /etc/pure-ftpd/conf/TLS
[ -f /etc/ssl/private/pure-ftpd.pem ] || openssl req -x509 -nodes -days 3650 -newkey rsa:2048 -subj "/CN=$(hostname -f)" \
  -keyout /etc/ssl/private/pure-ftpd.pem -out /etc/ssl/private/pure-ftpd.pem
chmod 600 /etc/ssl/private/pure-ftpd.pem
systemctl enable pure-ftpd && systemctl restart pure-ftpd
ufw allow 21/tcp || true
ufw allow 39000:40000/tcp || true
"""


BIND9 = r"""set -e
apt-get update
""" + APT + r""" install bind9 bind9-utils dnsutils || """ + APT + r""" install bind9 bind9utils dnsutils
mkdir -p /etc/bind/eclat && chown root:bind /etc/bind/eclat && chmod 775 /etc/bind/eclat
touch /etc/bind/named.conf.eclat
grep -q 'named.conf.eclat' /etc/bind/named.conf.local || echo 'include "/etc/bind/named.conf.eclat";' >> /etc/bind/named.conf.local
named-checkconf
systemctl enable named 2>/dev/null || systemctl enable bind9 || true
systemctl restart named 2>/dev/null || systemctl restart bind9
ufw allow 53/tcp || true
ufw allow 53/udp || true
echo "BIND9 ready. Set your nameserver names in DNS Zones > Settings and register them (glue records) at your registrar."
"""

DOTNET = r"""set -e
apt-get update
if ! """ + APT + r""" install dotnet-sdk-8.0; then
  . /etc/os-release
  curl -fsSL -o /tmp/msprod.deb "https://packages.microsoft.com/config/$ID/$VERSION_ID/packages-microsoft-prod.deb"
  dpkg -i /tmp/msprod.deb && rm -f /tmp/msprod.deb
  apt-get update && """ + APT + r""" install dotnet-sdk-8.0
fi
dotnet --info | head -n 5
"""

SIEVE = r"""set -e
""" + APT + r""" install dovecot-sieve dovecot-managesieved
cat > /etc/dovecot/conf.d/99-zz-eclat-sieve.conf <<'EOF'
protocols = $protocols sieve
protocol lmtp {
  mail_plugins = $mail_plugins sieve
}
plugin {
  sieve = file:~/sieve;active=~/.dovecot.sieve
}
service managesieve-login {
  inet_listener sieve {
    port = 4190
  }
}
EOF
doveconf -n >/dev/null
systemctl restart dovecot
ufw allow 4190/tcp || true
echo "Sieve filters enabled. Roundcube users can manage filters under Settings > Filters."
"""

MONGODB = r"""set -e
""" + APT + r""" install gnupg curl ca-certificates
. /etc/os-release
curl -fsSL https://www.mongodb.org/static/pgp/server-8.0.asc | gpg --batch --yes -o /usr/share/keyrings/mongodb-server-8.0.gpg --dearmor
if [ "$ID" = "debian" ]; then
  echo "deb [ signed-by=/usr/share/keyrings/mongodb-server-8.0.gpg ] https://repo.mongodb.org/apt/debian $VERSION_CODENAME/mongodb-org/8.0 main" > /etc/apt/sources.list.d/mongodb-org-8.0.list
else
  echo "deb [ arch=amd64,arm64 signed-by=/usr/share/keyrings/mongodb-server-8.0.gpg ] https://repo.mongodb.org/apt/ubuntu $VERSION_CODENAME/mongodb-org/8.0 multiverse" > /etc/apt/sources.list.d/mongodb-org-8.0.list
fi
apt-get update
""" + APT + r""" install mongodb-org
systemctl enable --now mongod
echo "MongoDB listens on 127.0.0.1:27017 only. Enable authentication before exposing it."
"""


def php_item(v):
    pk = " ".join(f"php{v}-{e}" for e in PHP_EXT.split())
    return {"key": f"php{v.replace('.', '')}", "name": f"PHP {v}", "cat": "Runtime",
            "desc": "PHP-FPM with common extensions (mysql, gd, curl, mbstring, intl, imagick, redis...)",
            "detect": f"/etc/php/{v}/fpm",
            "install": [PHP_REPO, f"{APT} install {pk}", f"systemctl enable --now php{v}-fpm"],
            "uninstall": [f"{APT} purge 'php{v}-*'", f"{APT} autoremove"]}


CATALOG = [
    {"key": "nginx", "name": "Nginx", "cat": "Web server", "desc": "High performance web server and reverse proxy",
     "detect": "/usr/sbin/nginx", "install": [f"apt-get update && {APT} install nginx", "systemctl enable --now nginx"],
     "uninstall": None},
    {"key": "mariadb", "name": "MariaDB", "cat": "Database", "desc": "MySQL-compatible database server",
     "detect": "/usr/bin/mariadb", "install": [f"apt-get update && {APT} install mariadb-server mariadb-client",
                                               "systemctl enable --now mariadb"], "uninstall": None},
] + [php_item(v) for v in ("8.5", "8.4", "8.3", "8.2", "8.1", "8.0", "7.4")] + [
    {"key": "phpmyadmin", "name": "phpMyAdmin", "cat": "Database", "desc": "Web UI for MySQL/MariaDB on port 888",
     "detect": "/www/server/phpmyadmin", "install": [PMA],
     "uninstall": ["rm -rf /www/server/phpmyadmin /etc/nginx/sites-enabled/phpmyadmin.conf "
                   "/etc/nginx/sites-available/phpmyadmin.conf && systemctl reload nginx"]},
    {"key": "certbot", "name": "Certbot (Let's Encrypt)", "cat": "Security", "desc": "Free SSL certificates with auto renew",
     "detect": "/usr/bin/certbot", "install": [f"{APT} install certbot"], "uninstall": [f"{APT} purge certbot"]},
    {"key": "redis", "name": "Redis", "cat": "Cache", "desc": "In-memory key/value store",
     "detect": "/usr/bin/redis-server", "install": [f"{APT} install redis-server", "systemctl enable --now redis-server"],
     "uninstall": [f"{APT} purge redis-server"]},
    {"key": "memcached", "name": "Memcached", "cat": "Cache", "desc": "Distributed memory object cache",
     "detect": "/usr/bin/memcached", "install": [f"{APT} install memcached"], "uninstall": [f"{APT} purge memcached"]},
    {"key": "nodejs", "name": "Node.js 22 LTS + PM2", "cat": "Runtime", "desc": "Run Node apps (use a Proxy site to publish them)",
     "detect": "/usr/bin/node", "install": ["curl -fsSL https://deb.nodesource.com/setup_22.x | bash -",
                                            f"{APT} install nodejs", "npm install -g pm2"],
     "uninstall": [f"{APT} purge nodejs"]},
    {"key": "python", "name": "Python 3 tools", "cat": "Runtime", "desc": "python3, pip, venv for Python apps",
     "detect": "/usr/bin/pip3", "install": [f"{APT} install python3-pip python3-venv"], "uninstall": None},
    {"key": "composer", "name": "Composer", "cat": "Runtime", "desc": "PHP dependency manager",
     "detect": "/usr/local/bin/composer",
     "install": ["curl -sS https://getcomposer.org/installer | php -- --install-dir=/usr/local/bin --filename=composer"],
     "uninstall": ["rm -f /usr/local/bin/composer"]},
    {"key": "docker", "name": "Docker", "cat": "Runtime", "desc": "Container engine with compose plugin",
     "detect": "/usr/bin/docker", "install": ["curl -fsSL https://get.docker.com | sh"], "uninstall": None},
    {"key": "fail2ban", "name": "Fail2ban", "cat": "Security", "desc": "Blocks IPs that brute-force SSH",
     "detect": "/usr/bin/fail2ban-client", "install": [f"{APT} install fail2ban", "systemctl enable --now fail2ban"],
     "uninstall": [f"{APT} purge fail2ban"]},
    {"key": "supervisor", "name": "Supervisor", "cat": "Tools", "desc": "Keep background workers running",
     "detect": "/usr/bin/supervisorctl", "install": [f"{APT} install supervisor"], "uninstall": [f"{APT} purge supervisor"]},
    {"key": "pureftpd", "name": "Pure-FTPd", "cat": "Tools", "desc": "FTP/FTPS server with virtual users (powers the FTP page)",
     "detect": "/usr/bin/pure-pw", "install": [PUREFTPD], "uninstall": [f"{APT} purge pure-ftpd"]},
    {"key": "mailserver", "name": "Mail Server", "cat": "Email",
     "desc": "Postfix + Dovecot + OpenDKIM: SMTP, IMAP, POP3, DKIM signing (powers the Email page)",
     "detect": "/etc/dovecot/conf.d/99-eclat.conf", "install": [MAIL],
     "uninstall": [f"{APT} purge dovecot-core dovecot-imapd dovecot-pop3d dovecot-lmtpd opendkim opendkim-tools"]},
    {"key": "roundcube", "name": "Roundcube Webmail", "cat": "Email", "desc": "Modern webmail in the browser on port 8090",
     "detect": "/www/server/roundcube", "install": [ROUNDCUBE],
     "uninstall": ["rm -rf /www/server/roundcube /etc/nginx/sites-enabled/roundcube.conf "
                   "/etc/nginx/sites-available/roundcube.conf && systemctl reload nginx"]},
    {"key": "postgresql", "name": "PostgreSQL", "cat": "Database", "desc": "Advanced open-source SQL database",
     "detect": "/usr/bin/psql", "install": [f"{APT} install postgresql postgresql-contrib", "systemctl enable --now postgresql"],
     "uninstall": None},
    {"key": "adminer", "name": "Adminer", "cat": "Database", "desc": "Single-file DB manager (MySQL, PostgreSQL, SQLite) on port 889",
     "detect": "/www/server/adminer/index.php",
     "install": ["mkdir -p /www/server/adminer && curl -fsSL -o /www/server/adminer/index.php "
                 "https://github.com/vrana/adminer/releases/download/v4.8.1/adminer-4.8.1.php && "
                 "chown -R www-data:www-data /www/server/adminer && PHPV=$(ls /etc/php | sort -V | tail -1) && "
                 "printf 'server {\\n listen 889;\\n root /www/server/adminer;\\n index index.php;\\n "
                 "location ~ \\\\.php$ { include snippets/fastcgi-php.conf; fastcgi_pass unix:/run/php/php%s-fpm.sock; }\\n}\\n' "
                 "$PHPV > /etc/nginx/sites-available/adminer.conf && ln -sf /etc/nginx/sites-available/adminer.conf "
                 "/etc/nginx/sites-enabled/adminer.conf && nginx -t && systemctl reload nginx && (ufw allow 889/tcp || true)"],
     "uninstall": ["rm -rf /www/server/adminer /etc/nginx/sites-enabled/adminer.conf "
                   "/etc/nginx/sites-available/adminer.conf && systemctl reload nginx"]},
    {"key": "go", "name": "Go", "cat": "Runtime", "desc": "Go programming language toolchain",
     "detect": "/usr/bin/go", "install": [f"{APT} install golang-go"], "uninstall": [f"{APT} purge golang-go"]},
    {"key": "java", "name": "Java (OpenJDK 21)", "cat": "Runtime", "desc": "Run Java / Spring Boot apps",
     "detect": "/usr/bin/java", "install": [f"{APT} install openjdk-21-jre-headless || {APT} install default-jre-headless"],
     "uninstall": None},
    {"key": "git", "name": "Git", "cat": "Tools", "desc": "Deploy sites straight from GitHub/GitLab",
     "detect": "/usr/bin/git", "install": [f"{APT} install git"], "uninstall": None},
    {"key": "varnish", "name": "Varnish Cache", "cat": "Cache", "desc": "HTTP accelerator / page cache",
     "detect": "/usr/sbin/varnishd", "install": [f"{APT} install varnish"], "uninstall": [f"{APT} purge varnish"]},
    {"key": "clamav", "name": "ClamAV", "cat": "Security", "desc": "Antivirus scanner for uploads and mail",
     "detect": "/usr/bin/clamscan", "install": [f"{APT} install clamav clamav-daemon"],
     "uninstall": [f"{APT} purge clamav clamav-daemon"]},
    {"key": "netdata", "name": "Netdata", "cat": "Monitoring", "desc": "Real-time, per-second server monitoring on port 19999",
     "detect": "/usr/sbin/netdata", "install": [f"{APT} install netdata"], "uninstall": [f"{APT} purge netdata"]},
    # ---- additions: DNS, runtimes, mail filtering, media tools
    {"key": "bind9", "name": "BIND9 DNS Server", "cat": "DNS",
     "desc": "Authoritative DNS server for your own nameservers (powers the DNS Zones page)",
     "detect": "/usr/sbin/named", "install": [BIND9], "uninstall": [f"{APT} purge bind9"]},
    {"key": "claudecode", "name": "Claude Code", "cat": "Tools",
     "desc": "Anthropic's AI coding agent. Users sign in with their own Claude account and work on their site code",
     "detect": "/usr/bin/claude",
     "install": [f"command -v npm >/dev/null || (curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && {APT} install nodejs)",
                 "npm install -g @anthropic-ai/claude-code", "claude --version"],
     "uninstall": ["npm uninstall -g @anthropic-ai/claude-code"]},
    {"key": "rclone", "name": "rclone", "cat": "Tools",
     "desc": "Remote backup storage: S3, Backblaze B2, Wasabi, R2, Google Drive, Dropbox, SFTP, FTP",
     "detect": "/usr/bin/rclone", "install": ["curl -fsSL https://rclone.org/install.sh | bash", "rclone version"],
     "uninstall": ["rm -f /usr/bin/rclone /usr/local/share/man/man1/rclone.1"]},
    {"key": "wpcli", "name": "WP-CLI", "cat": "Tools", "desc": "Command line tool to manage WordPress sites",
     "detect": "/usr/local/bin/wp",
     "install": ["curl -fsSL -o /usr/local/bin/wp https://raw.githubusercontent.com/wp-cli/builds/gh-pages/phar/wp-cli.phar"
                 " && chmod +x /usr/local/bin/wp && wp --allow-root --version"],
     "uninstall": ["rm -f /usr/local/bin/wp"]},
    {"key": "ruby", "name": "Ruby + Bundler", "cat": "Runtime", "desc": "Ruby language, gem and bundler for Ruby / Rails apps",
     "detect": "/usr/bin/ruby", "install": [f"{APT} install ruby-full build-essential zlib1g-dev", "gem install bundler"],
     "uninstall": [f"{APT} purge ruby-full"]},
    {"key": "dotnet", "name": ".NET SDK 8", "cat": "Runtime", "desc": "Build and run ASP.NET Core / .NET 8 apps",
     "detect": "/usr/bin/dotnet", "install": [DOTNET], "uninstall": [f"{APT} purge 'dotnet-sdk-8.0' 'dotnet-*' 'aspnetcore-*'"]},
    {"key": "bun", "name": "Bun", "cat": "Runtime", "desc": "Fast JavaScript runtime, bundler and package manager",
     "detect": "/usr/local/bin/bun",
     "install": [f"{APT} install unzip curl", "curl -fsSL https://bun.sh/install | BUN_INSTALL=/usr/local bash"],
     "uninstall": ["rm -f /usr/local/bin/bun /usr/local/bin/bunx"]},
    {"key": "deno", "name": "Deno", "cat": "Runtime", "desc": "Secure TypeScript / JavaScript runtime",
     "detect": "/usr/local/bin/deno",
     "install": [f"{APT} install unzip curl", "curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh -s -- -y"],
     "uninstall": ["rm -f /usr/local/bin/deno"]},
    {"key": "tomcat", "name": "Tomcat 10", "cat": "Web server", "desc": "Java servlet container on port 8080 (Ubuntu 24.04+ / Debian 12+)",
     "detect": "/usr/share/tomcat10",
     "install": [f"apt-get update && {APT} install openjdk-17-jre-headless || {APT} install default-jre-headless",
                 f"{APT} install tomcat10 tomcat10-admin || {{ echo 'tomcat10 is not packaged for this OS release "
                 "(needs Ubuntu 24.04+ or Debian 12+)'; exit 1; }",
                 "systemctl enable --now tomcat10"],
     "uninstall": [f"{APT} purge tomcat10 tomcat10-admin"]},
    {"key": "spamassassin", "name": "SpamAssassin", "cat": "Email", "desc": "Rule-based spam filter daemon (spamd) for incoming mail",
     "detect": "/usr/bin/spamassassin",
     "install": [f"{APT} install spamassassin spamc",
                 "systemctl enable --now spamd 2>/dev/null || systemctl enable --now spamassassin",
                 "sa-update || true"],
     "uninstall": [f"{APT} purge spamassassin spamc"]},
    {"key": "sieve", "name": "Dovecot Sieve / ManageSieve", "cat": "Email",
     "desc": "Server-side mail filters and vacation replies (Pigeonhole); enables Roundcube filters on port 4190",
     "detect": "/etc/dovecot/conf.d/99-zz-eclat-sieve.conf", "install": [SIEVE],
     "uninstall": ["rm -f /etc/dovecot/conf.d/99-zz-eclat-sieve.conf", f"{APT} purge dovecot-sieve dovecot-managesieved",
                   "systemctl restart dovecot || true"]},
    {"key": "rspamd", "name": "Rspamd", "cat": "Email", "desc": "Fast modern spam filter (optional alternative to SpamAssassin)",
     "detect": "/usr/bin/rspamd", "install": [f"apt-get update && {APT} install --no-install-recommends rspamd",
                                              "systemctl enable --now rspamd"],
     "uninstall": [f"{APT} purge rspamd"]},
    {"key": "mongodb", "name": "MongoDB 8.0", "cat": "Database",
     "desc": "NoSQL document database from the official MongoDB repository (heavy: 2 GB+ RAM recommended)",
     "detect": "/usr/bin/mongod", "install": [MONGODB],
     "uninstall": [f"{APT} purge 'mongodb-org*'", "rm -f /etc/apt/sources.list.d/mongodb-org-8.0.list"]},
    {"key": "zip", "name": "Zip / Unzip", "cat": "Tools", "desc": "Create and extract .zip archives (used by File Manager)",
     "detect": "/usr/bin/zip", "install": [f"{APT} install zip unzip"], "uninstall": None},
    {"key": "imagemagick", "name": "ImageMagick", "cat": "Tools", "desc": "Image conversion and resizing for PHP apps and scripts",
     "detect": "/usr/bin/convert", "install": [f"{APT} install imagemagick"], "uninstall": [f"{APT} purge imagemagick"]},
    {"key": "ffmpeg", "name": "FFmpeg", "cat": "Tools", "desc": "Audio / video conversion and streaming toolkit",
     "detect": "/usr/bin/ffmpeg", "install": [f"{APT} install ffmpeg"], "uninstall": [f"{APT} purge ffmpeg"]},
]
BY_KEY = {a["key"]: a for a in CATALOG}
_demo_installed = {"nginx", "mariadb", "php83", "php81", "certbot", "phpmyadmin", "mailserver", "roundcube", "pureftpd"}


def installed(app):
    if DEMO:
        return app["key"] in _demo_installed
    return os.path.exists(app["detect"])


def all_items():
    """Built-in catalog + admin-defined custom server software (App Store Manager)."""
    try:
        from modules import marketplace
        return CATALOG + marketplace.custom_software_items()
    except ImportError:
        return list(CATALOG)


def find_item(key):
    return BY_KEY.get(key) or next((a for a in all_items() if a["key"] == key), None)


def catalog_view():
    """Catalog with App Store Manager overrides (name / description / category / featured / hidden / order)."""
    try:
        from modules import marketplace
        return marketplace.apply_catalog("appstore", all_items())
    except ImportError:
        return all_items()


@bp.get("/")
def list_apps():
    running = {t["name"]: t["id"] for t in query("SELECT id,name FROM tasks WHERE status='running'")}
    out = []
    for a in catalog_view():
        orig = find_item(a["key"]) or a
        out.append({"key": a["key"], "name": a["name"], "cat": a["cat"], "desc": a["desc"],
                    "installed": installed(a), "removable": bool(a["uninstall"]),
                    "hidden": a.get("hidden", False), "featured": a.get("featured", False),
                    "custom": bool(a.get("custom")), "color": a.get("color", ""),
                    "task": running.get(f"Install {orig['name']}") or running.get(f"Uninstall {orig['name']}")})
    return ok(out)


@bp.post("/<key>/<action>")
def app_action(key, action):
    core.admin_only()
    app = find_item(key)
    check(app, "Unknown app")
    check(action in ("install", "uninstall"), "Invalid action")
    steps = app["install"] if action == "install" else app["uninstall"]
    check(steps, "This app cannot be uninstalled from the panel")
    if DEMO:
        (_demo_installed.add if action == "install" else _demo_installed.discard)(key)
    if app.get("custom"):
        steps = [lambda w: w("NOTE: custom script defined in App Store Manager - runs as root")] + list(steps)
    tid = core.start_task(f"{action.capitalize()} {app['name']}", steps)
    oplog(f"app_{action}", app["name"])
    return ok({"task": tid}, f"{action.capitalize()} started")


@bp.get("/tasks")
def tasks():
    return ok(query("SELECT * FROM tasks ORDER BY id DESC LIMIT 50"))


@bp.get("/tasks/<int:tid>")
def task_log(tid):
    t = core.own(query("SELECT * FROM tasks WHERE id=?", (tid,), one=True), "Task")
    t["log"] = core.tail(os.path.join(core.TASK_LOG_DIR, f"{tid}.log"), 400)
    return ok(t)
