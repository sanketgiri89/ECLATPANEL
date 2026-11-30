#!/usr/bin/env bash
# Eclatrecon Panel installer - Ubuntu 22.04/24.04, Debian 11/12
# Usage (from the project folder):   sudo bash install.sh
# Options:  PANEL_PORT=8888  PHP_VERSION=8.3  SKIP_PHP=1  SKIP_MARIADB=1
set -euo pipefail

PANEL_DIR=/www/server/panel
PANEL_PORT=${PANEL_PORT:-8888}
PHP_VERSION=${PHP_VERSION:-8.3}
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APT="apt-get -o DPkg::Lock::Timeout=600 -y"
export DEBIAN_FRONTEND=noninteractive

green() { echo -e "\e[32m$*\e[0m"; }
red() { echo -e "\e[31m$*\e[0m"; }

[ "$(id -u)" -eq 0 ] || { red "Please run as root (sudo bash install.sh)"; exit 1; }
. /etc/os-release
case "$ID" in ubuntu|debian) ;; *) red "Unsupported OS: $ID (Ubuntu/Debian only)"; exit 1;; esac
[ -f "$SRC_DIR/panel/app.py" ] || { red "Run this script from the eclat-panel folder"; exit 1; }

green "==> [1/7] Installing base packages"
apt-get update
$APT install curl wget unzip bzip2 zip tar dnsutils unattended-upgrades ca-certificates gnupg lsb-release cron ufw python3 python3-venv python3-pip \
  nginx certbot openssl quota
# Email Pro (DKIM, sieve filters, IMAP import), SEO studio (WebP), developer tools
$APT install opendkim opendkim-tools webp whois traceroute iputils-ping rsync git || echo "Some optional packages failed to install"
$APT install imapsync 2>/dev/null || echo "imapsync not available - email import unavailable"
$APT install dovecot-sieve dovecot-managesieved 2>/dev/null || true
# SSH/SFTP for customers: make sure sshd reads drop-ins (the panel writes /etc/ssh/sshd_config.d/eclat.conf)
$APT install openssh-server
grep -qE '^\s*Include\s+/etc/ssh/sshd_config.d/\*\.conf' /etc/ssh/sshd_config || sed -i '1i Include /etc/ssh/sshd_config.d/*.conf' /etc/ssh/sshd_config
# rclone for remote backups (S3, B2, Wasabi, R2, Google Drive, Dropbox, SFTP, FTP) - the apt package is too old
command -v rclone >/dev/null || curl -fsSL https://rclone.org/install.sh | bash || echo "rclone install failed - remote backups unavailable"

green "==> [2/7] Installing MariaDB"
if [ "${SKIP_MARIADB:-0}" != "1" ]; then
  $APT install mariadb-server mariadb-client
  systemctl enable --now mariadb
fi

green "==> [3/7] Installing PHP ${PHP_VERSION}"
if [ "${SKIP_PHP:-0}" != "1" ]; then
  if ! ls /etc/apt/sources.list.d/ | grep -qiE 'ondrej|sury|php'; then
    if [ "$ID" = "ubuntu" ]; then
      $APT install software-properties-common && add-apt-repository -y ppa:ondrej/php
    else
      curl -sSL https://packages.sury.org/php/README.txt | bash -x
    fi
    apt-get update
  fi
  P=php${PHP_VERSION}
  $APT install $P-fpm $P-cli $P-mysql $P-curl $P-gd $P-mbstring $P-xml $P-zip $P-intl $P-bcmath $P-soap $P-opcache || true
  systemctl enable --now ${P}-fpm || true
fi

green "==> [4/7] Creating directories"
mkdir -p /var/cache/nginx/eclat /www/server/docker /www/server/quarantine /www/wwwroot /www/wwwlogs/cron /www/backup/site /www/backup/database /www/server /www/customers
chmod 755 /www/customers
chown www-data:www-data /www/wwwroot

# Resource limits (modules/resources.py): customers run in eclat-<user>.slice (cgroup v2), their PHP in
# eclat-php-<user>-<ver>.service masters. Disk limits use user quotas on /www when that filesystem has usrquota.
mkdir -p /etc/eclat/php /var/log/eclat-php
[ -f /sys/fs/cgroup/cgroup.controllers ] || red "Note: cgroup v2 is not active - RAM/CPU/IO limits need a systemd distro with the unified hierarchy"
WWW_MNT=$(findmnt -n -o TARGET --target /www || echo /)
if findmnt -n -o OPTIONS --target /www | grep -qE 'usrquota|usrjquota|uquota'; then
  quotacheck -cum "$WWW_MNT" 2>/dev/null || true
  quotaon -v "$WWW_MNT" 2>/dev/null || true
else
  echo "Disk quotas: $WWW_MNT is not mounted with usrquota - the panel checks disk usage itself."
  echo "  To enforce them in the kernel: add usrquota to $WWW_MNT in /etc/fstab, mount -o remount $WWW_MNT,"
  echo "  then: quotacheck -cum $WWW_MNT && quotaon -v $WWW_MNT   (XFS: add uquota and reboot)"
fi

green "==> [5/7] Installing panel to ${PANEL_DIR}"
mkdir -p "$PANEL_DIR"
tar -C "$SRC_DIR/panel" --exclude=./data --exclude=./.claude --exclude=__pycache__ -cf - . | tar -C "$PANEL_DIR" -xf -
cp "$SRC_DIR"/requirements.txt "$PANEL_DIR"/
python3 -m venv "$PANEL_DIR/venv"
"$PANEL_DIR/venv/bin/pip" install -q --upgrade pip
"$PANEL_DIR/venv/bin/pip" install -q -r "$PANEL_DIR/requirements.txt"
"$PANEL_DIR/venv/bin/pip" install -q regex || true   # regex search timeouts in the Log Center
mkdir -p "$PANEL_DIR/data" && chmod 700 "$PANEL_DIR/data"
cd "$PANEL_DIR"
PANEL_PORT=$PANEL_PORT PANEL_DATA=$PANEL_DIR/data ./venv/bin/python app.py getport >/dev/null

# nginx: tidy default site and a catch-all that hides unknown hosts
rm -f /etc/nginx/sites-enabled/default
cat > /etc/nginx/sites-available/00-default.conf <<'EOF'
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;
    return 444;
}
EOF
ln -sf /etc/nginx/sites-available/00-default.conf /etc/nginx/sites-enabled/00-default.conf
mkdir -p /etc/nginx/conf.d
# only add a directive if the distro's nginx.conf does not already set it (Ubuntu already has "gzip on;")
: > /etc/nginx/conf.d/eclat-tuning.conf
add_nginx() { grep -qE "^\s*$1\s" /etc/nginx/nginx.conf || echo "$1 $2;" >> /etc/nginx/conf.d/eclat-tuning.conf; }
add_nginx server_tokens off
add_nginx gzip on
add_nginx gzip_comp_level 5
add_nginx gzip_min_length 256
add_nginx gzip_types "text/plain text/css application/json application/javascript text/xml application/xml image/svg+xml"
if nginx -t; then
  systemctl enable --now nginx && systemctl reload nginx
else
  red "nginx configuration test failed - removing the panel's tuning file and retrying"
  rm -f /etc/nginx/conf.d/eclat-tuning.conf
  if nginx -t; then systemctl enable --now nginx && systemctl reload nginx; else red "nginx still fails: run nginx -t to see why"; fi
fi

green "==> [6/7] Creating service"
cat > /etc/systemd/system/eclatpanel.service <<EOF
[Unit]
Description=Eclatrecon Panel
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$PANEL_DIR
Environment=PANEL_DATA=$PANEL_DIR/data
ExecStart=/bin/bash -c 'exec $PANEL_DIR/venv/bin/gunicorn -k gthread --threads 64 -w 1 --timeout 600 -b 0.0.0.0:\$($PANEL_DIR/venv/bin/python app.py getport) app:app'
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /usr/local/bin/eclat <<EOF
#!/usr/bin/env bash
cd $PANEL_DIR
export PANEL_DATA=$PANEL_DIR/data
case "\$1" in
  start|stop|restart|status) systemctl \$1 eclatpanel ;;
  log) journalctl -u eclatpanel -n 100 --no-pager ;;
  info) PANEL_PUBLIC_IP=\$(curl -s4 --max-time 5 https://api.ipify.org || hostname -I | awk '{print \$1}') ./venv/bin/python app.py info ;;
  reset) ./venv/bin/python app.py reset \$2 ;;
  2fa-off) ./venv/bin/python app.py 2fa-off ;;
  default) ./venv/bin/python app.py default ;;
  allowlist-off|unlock|csp-off) ./venv/bin/python app.py \$1 ;;
  selftest) /usr/local/bin/eclat-selftest ;;
  port) ./venv/bin/python app.py port \$2 && ufw allow \$2/tcp && systemctl restart eclatpanel ;;
  *) echo "usage: eclat {start|stop|restart|status|log|info|reset [password]|port N|2fa-off|allowlist-off|unlock|csp-off|selftest}" ;;
esac
EOF
chmod +x /usr/local/bin/eclat
install -m 755 "$SRC_DIR/selftest.sh" /usr/local/bin/eclat-selftest
systemctl daemon-reload
systemctl enable --now eclatpanel

green "==> [7/7] Firewall"
SSH_PORT=$( (sshd -T 2>/dev/null || true) | awk '/^port /{print $2; exit}')
SSH_PORT=${SSH_PORT:-22}
ufw allow "$SSH_PORT"/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow "$PANEL_PORT"/tcp
ufw --force enable

IP=$(curl -s4 --max-time 5 https://api.ipify.org || hostname -I | awk '{print $1}')
ENTRY=$(cd $PANEL_DIR && PANEL_DATA=$PANEL_DIR/data ./venv/bin/python -c "import core; print(core.get_setting('entry'))")
echo
green "=================================================================="
green " Eclatrecon Panel installed!"
echo  " URL:   http://$IP:$PANEL_PORT/$ENTRY"
cd $PANEL_DIR && PANEL_DATA=$PANEL_DIR/data ./venv/bin/python app.py default | sed 's/^/ /'
echo  " Change the password after first login (Settings > Account)."
echo  " Manage with:  eclat info | eclat reset | eclat restart | eclat log | eclat selftest"
echo  " If your VPS provider has a cloud firewall, open TCP $PANEL_PORT, 80, 443 there too."
green "=================================================================="

echo
green "==> Self-test"
sleep 3
/usr/local/bin/eclat-selftest || red "Some checks failed - see above (eclat selftest runs them again)"

echo
green "=================================================================="
green " Your Eclatrecon Panel login"
echo  " URL:   http://$IP:$PANEL_PORT/$ENTRY"
cd $PANEL_DIR && PANEL_DATA=$PANEL_DIR/data ./venv/bin/python app.py default | sed 's/^/ /'
echo  " Show again any time:  eclat default    New password:  eclat reset"
green "=================================================================="
