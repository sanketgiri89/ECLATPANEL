#!/usr/bin/env bash
# Eclatrecon Panel self-test: checks that every part of the server works. Run: eclat selftest
PANEL_DIR=/www/server/panel
PASS=0; FAIL=0; WARN=0
ok()   { echo -e "  \e[32m[ OK ]\e[0m $*"; PASS=$((PASS+1)); }
bad()  { echo -e "  \e[31m[FAIL]\e[0m $*"; FAIL=$((FAIL+1)); }
warn() { echo -e "  \e[33m[WARN]\e[0m $*"; WARN=$((WARN+1)); }
svc()  { if systemctl is-active --quiet "$1"; then ok "$2 is running"; else bad "$2 is not running (systemctl status $1)"; fi; }

PORT=$(cd $PANEL_DIR && PANEL_DATA=$PANEL_DIR/data ./venv/bin/python app.py getport 2>/dev/null || echo 8888)
ENTRY=$(cd $PANEL_DIR && PANEL_DATA=$PANEL_DIR/data ./venv/bin/python -c "import core; print(core.get_setting('entry'))" 2>/dev/null)

echo "Eclatrecon Panel self-test"
echo "Services"
svc eclatpanel "Panel"
svc nginx "Nginx web server"
systemctl list-unit-files mariadb.service >/dev/null 2>&1 && svc mariadb "MariaDB database"
for v in /usr/sbin/php-fpm*; do [ -x "$v" ] || continue; n=$(basename "$v" | sed 's/php-fpm/php/'); svc "${n}-fpm" "PHP ${n#php} FPM"; done
svc cron "Cron"
systemctl list-unit-files ssh.service >/dev/null 2>&1 && svc ssh "SSH server"

echo "Panel"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$PORT/")
[ "$code" = "200" ] && ok "Panel answers on port $PORT (HTTP $code)" || bad "Panel does not answer on port $PORT (HTTP $code) - see: eclat log"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$PORT/$ENTRY")
[ "$code" = "302" ] && ok "Security entrance /$ENTRY works" || bad "Security entrance returned HTTP $code"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$PORT/api/sites/")
[ "$code" = "401" ] && ok "API refuses requests without login" || bad "API returned HTTP $code without login (expected 401)"
hdr=$(curl -sI --max-time 10 "http://127.0.0.1:$PORT/" | tr -d '\r')
echo "$hdr" | grep -qi '^x-frame-options: DENY' && ok "Security headers are sent" || warn "Security headers missing"
cd $PANEL_DIR && PANEL_DATA=$PANEL_DIR/data ./venv/bin/python - <<'PY' && ok "All panel modules load (routes registered)" || bad "Panel modules failed to load - see: eclat log"
import os, sys
os.environ["ECLAT_NO_RESOURCES"] = "1"
import app
n = len(list(app.app.url_map.iter_rules()))
assert n > 300, n
PY

echo "Web server and PHP"
nginx -t >/dev/null 2>&1 && ok "Nginx configuration is valid" || bad "nginx -t fails: run nginx -t to see why"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1/)
[ "$code" = "000" ] && bad "Nothing answers on port 80" || ok "Port 80 answers (unknown hosts are dropped on purpose)"
command -v php >/dev/null && ok "PHP CLI $(php -r 'echo PHP_VERSION;')" || bad "No PHP CLI installed"
for t in composer git curl unzip tar certbot; do command -v $t >/dev/null && ok "$t installed" || warn "$t not installed (App Store)"; done
command -v claude >/dev/null && ok "Claude Code installed" || warn "Claude Code not installed yet (App Store > Claude Code)"
command -v rclone >/dev/null && ok "rclone installed (remote backups)" || warn "rclone missing - remote backups unavailable"

echo "Database"
if command -v mariadb >/dev/null; then
  mariadb -e "SELECT 1" >/dev/null 2>&1 && ok "MariaDB accepts root connections from the panel" || bad "Panel cannot log in to MariaDB as root"
fi

echo "System"
[ -f /sys/fs/cgroup/cgroup.controllers ] && ok "cgroup v2 active (RAM/CPU limits work)" || warn "cgroup v2 not active - RAM/CPU limits will not be enforced"
findmnt -n -o OPTIONS --target /www | grep -qE 'usrquota|uquota' && ok "Disk quotas enabled on /www" || warn "Disk quotas off - the panel enforces disk limits itself"
ufw status 2>/dev/null | grep -q "$PORT" && ok "Firewall allows the panel port $PORT" || warn "Firewall rule for port $PORT not found"
free_mb=$(free -m | awk '/Mem:/{print $2}'); [ "${free_mb:-0}" -ge 1500 ] && ok "RAM: ${free_mb} MB" || warn "RAM: ${free_mb} MB - 2 GB or more recommended"
disk=$(df -h / | awk 'NR==2{print $4}'); ok "Free disk on /: $disk"
timeout 5 curl -s -o /dev/null https://api.github.com && ok "Internet access works (app downloads)" || bad "No outbound internet: app installs and SSL will fail"

echo
echo -e "Result: \e[32m$PASS passed\e[0m, \e[33m$WARN warnings\e[0m, \e[31m$FAIL failed\e[0m"
[ $FAIL -eq 0 ]
