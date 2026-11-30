# Eclatrecon Panel

A web hosting control panel for Linux VPS servers, in the style of aaPanel, cPanel and hPanel.
It's written from scratch in Python (Flask) with a plain HTML/JS frontend, so there's no build step.
It manages Nginx, PHP-FPM, MariaDB, Let's Encrypt, UFW and cron on Ubuntu/Debian.

## Multi-user SaaS hosting

The panel has two roles:

- **Administrator** (you): manages the server, **hosting plans** and **customer accounts**. Logs in through the secret security entrance.
- **Customer**: logs in at the normal panel URL (`http://server:port/`) and sees only their own websites, databases, email, files, FTP, cron jobs and backups, within their plan's limits.

**Isolation per customer.** Each customer gets:

- a Linux user with home `/www/customers/<user>`, where their sites live in `~/<domain>`
- their own **PHP-FPM pool** running as that user, with `open_basedir` locked to their home and `exec`/`shell_exec`/`system` turned off
- a file manager and FTP that stay inside their home
- cron jobs and Git build commands that run as their user, never as root
- database and FTP names prefixed with `username_`
- email only for domains they host

**Admin tools:**

- **Plans:** websites, databases, mailboxes, FTP, cron, disk and PHP worker limits, plus SSL, Git and WordPress feature switches
- **Customers:** create (with login details to send them), change plan, reset password, **suspend** (sites offline, email off, cron stopped, login blocked), delete everything
- **Log in as** a customer for support, with a red banner and "Back to admin"
- Server-wide pages (Services, Security/SSH, App Store, PHP Manager, Terminal, panel settings) are admin-only, enforced on the server, not just hidden in the UI

Not included: billing/payments, self sign-up, resellers.

## Features

| Area | What you can do |
|---|---|
| **Claude Code** | The real Claude Code agent, built in like the desktop app. Each user (admin or customer) signs in with **their own Claude account** (Pro, Max, Team or Enterprise subscription, no API key). **Chat:** multi-turn conversations per project with a chat list, live streaming of Claude's text, thinking, tool cards (reads, edits with diffs, commands with output) and task list; model picker (Opus, Sonnet, Haiku), effort (low to max), permission modes (Plan, Ask before edits with per-file accept/revert, Auto-accept edits, Bypass for admins); `@` file mentions with a file picker, image attach (paste, drag-drop), slash commands (`/review`, `/init`, `/compact`, `/clear`, `/model`, `/effort`, `/cost`), a read-only **Review** of changes, stop button, export. **Terminal:** the full interactive Claude Code in the browser. **Security:** every run sandboxed with systemd (server read-only except the project, private /tmp, RAM/CPU/time limits, inside the customer's slice), runs as the customer's Linux user, dangerous commands blocked, "Keep passwords private", restore points with undo, daily limits per plan and an admin **Policy** |
| **Sofia AI** | An assistant that operates the whole panel for you in plain language ("create a WordPress site", "why is my site slow?", "add an email account"). Floating on every page and as a full page with history. Uses the user's own Claude login and works only through the panel API with that user's permissions (a short-lived token per conversation), so customers can never reach admin features. Anything that changes something shows an **Approve / Reject** card first (destructive actions in red); generated passwords never reach the AI; every action is logged; admin policy for tool categories and daily limits |
| **Resource limits** | Per customer (plan defaults + per-customer overrides): RAM, CPU cores, processes, disk I/O speed, disk space and inodes (real filesystem quotas when /www has usrquota), monthly bandwidth (warn or suspend). Enforced with a systemd slice per customer (`eclat-<user>.slice`); each customer gets their own PHP-FPM master per PHP version inside it; apps, cron jobs, SSH shells and Claude Code run in it too. Per-site PHP workers and per-app RAM/CPU. Admin "Resources" page with live usage and charts; customers get "Resource usage" |
| **SSH / SFTP access** | Per plan or per customer: off, chrooted SFTP only, or SSH shell. SSH key manager (generate, import, authorize), password login toggle, connection details, browser terminal running as the customer inside their limits |
| **Account Backups** | Full or partial (files, databases, email) account archives with signed manifest and checksums, AES-256 encryption, restore with an item picker or as a new customer, schedules with retention, remote storage via rclone (S3, B2, Wasabi, R2, MinIO, Google Drive, Dropbox, SFTP, FTP) |
| **Domains** | One list of main, addon, sub and alias domains; create subdomains/addons/aliases with automatic DNS records; document root; force HTTPS. Per-site PHP settings (`.user.ini`, safe allow-list), log viewer with search, live tail, download and "Ask Claude to fix", MIME types, Metrics (bandwidth, top URLs/IPs, status codes, bots), Disk Usage explorer |
| **File Manager** | Folder tree, tabs, list/grid, drag and drop, multi-select, keyboard shortcuts, resumable chunked uploads (files and folders), upload from URL, Monaco code editor with tabs, conflict detection and the last 10 versions of every file, previews (image tools, video, PDF, markdown), trash with restore, permissions matrix, zip/tar.gz/7z with preview and zip-slip protection, search by name or content, checksums, duplicates, compare files, public share links with expiry/password/download limit |
| **App Store Manager + Marketplace** | Admin controls every catalog (server software, one-click apps, Docker templates): hide, feature, rename, restrict by plan, custom categories, custom software and Docker templates. Customers on plans with "Publish apps" can publish their own apps (Git or archive source, static/PHP/Node/Python/Docker), which the admin reviews before anyone else sees them; ratings, reviews, install counts, updates |
| **API** | Personal API tokens (read-only or full, per area, expiry, IP allow-list, rate limit), call log, auto-generated API reference with "Try it", signed webhooks (site created/deleted, SSL issued, backup done, login...) |
| **Docs** | Searchable Help Center with 34 guides for every feature (admin guides hidden from customers); admins can add or override articles |
| **Log Center** | Every log in one place (panel activity, sign-ins, nginx, PHP, mail, auth, fail2ban, journal, apps, Docker, cron, tasks) with filters, regex search, live tail, download, saved searches, charts and alert rules |
| **Panel Security** | Server-side sessions (sign out other devices, idle/absolute timeouts), brute-force lockout that survives restarts plus a fail2ban jail for the panel, admin IP allow-list, password policy and expiry, new-IP login alerts, security headers + CSP, panel security audit |
| **Appearance** | 8 themes (dark, light, midnight blue, graphite, emerald, violet, high contrast, follow the system), sidebar / compact / top-navigation layouts, density, corners, font, text size, accent colour, reduce motion. Each user picks their own; admin sets defaults, branding and can force a theme for customers |
| **Site Health** | Connection check for every website: DNS (A/AAAA on 1.1.1.1 and 8.8.8.8 vs this server, nameservers, www, mail records), http/https reachability with redirect chain and speed, SSL validity/expiry/coverage, nginx config, PHP-FPM, folders and permissions, disk, recent errors, app setup. Score, one-line verdict and fix buttons |
| **Home page** | Fully customizable per user: 25 widgets, drag-and-drop, sizes, per-widget settings; admin sets defaults for admins, customers or each plan and can post an announcement to customers |
| **PHP Manager** | Install/remove PHP 5.6-8.5, default CLI version, FPM services, extensions per version with one-click bundles, php.ini form + raw editor with validation and backups, FPM pool settings, OPcache/FPM status, phpinfo, PHP version per site; customers get their own PHP page |
| **App Installer** | One-click installs of 41 apps (like Softaculous). **35 set themselves up automatically** with each app's own installer (database, site name, admin account): WordPress, WooCommerce, Joomla, Drupal (+drush), Grav, Concrete CMS, TYPO3, Winter CMS, PrestaShop, OpenCart, Magento (when OpenSearch runs), Bagisto, phpBB, Flarum, MediaWiki, DokuWiki, BookStack, Moodle, Nextcloud, ownCloud, YOURLS, FreshRSS, Kanboard, Roundcube, Invoice Ninja, Akaunting, SuiteCRM, Laravel and other frameworks. Typecho, MyBB, Matomo, Dolibarr and osTicket get a **guided setup** with every value to type (Dolibarr's is pre-filled) and a 'Finish & secure' button that removes the installer files. Every install has a **Setup & settings** screen: admin login, database details, folders, PHP, open site/admin/files, Ask Claude. Apps with a public folder (Laravel, Drupal, Symfony...) make the website serve it automatically; passwords are masked in install logs. wp-cli is downloaded automatically when missing |
| **Applications** | Host Node.js, Python (Django/Flask/FastAPI), Java/Spring, Go, Ruby, .NET, Bun, Deno or any custom command as a service under the customer's own user, connected to a domain; Node.js version manager |
| **Site tools** | Per site: URL rewrite presets for 29 frameworks/CMSs plus custom rules, run directory (`/public`), redirects and www/non-www, password-protected folders, hotlink protection, IP allow/deny, bad-bot blocking, basic WAF, rate limiting, custom error pages, index order, bandwidth limit, CORS and security headers, browser and FastCGI cache with purge, **visitor statistics** |
| **DNS Zones** | BIND9 zone editor (A, AAAA, CNAME, MX, TXT, SRV, CAA, NS) with automatic template including SPF/DKIM/DMARC, your own nameservers, DNS check (register glue records for ns1/ns2 at your registrar) |
| **Docker** | Containers, images, Compose projects, volumes and networks, plus 20 one-click templates (n8n, Uptime Kuma, Gitea, Vaultwarden, Grafana, Odoo...) with optional domain |
| **Email Tools** | Autoresponders, SpamAssassin/Rspamd spam filter with allow/deny lists, mail queue, deliverability check (MX/SPF/DKIM/DMARC/PTR), delivery tracking |
| **Email Pro** | Mailbox quota bars and hourly send limits, suspend login/incoming/outgoing, catch-all, alias domains, plus addressing, mailing lists, per-mailbox Sieve filters, IMAP migration (imapsync), deliverability center (SPF/DKIM/DMARC/MX/PTR/MTA-STS/TLS-RPT/BIMI with one-click fixes, DKIM rotation, DMARC builder, 15 blacklists, test email), Roundcube webmail at `https://<domain>/webmail/`, Thunderbird/Outlook/iPhone auto-setup, delivery log search with bounce explanations |
| **SEO studio** | Real site crawl with a 0-100 score and fixes (titles, descriptions, canonical, headings, Open Graph, structured data, alt text, broken links, redirects, mixed content, speed, compression, caching), history and CSV export; robots.txt editor, sitemap generator (daily), force https + www choice, Google/Bing/Yandex verification, IndexNow, custom error pages, security headers + HSTS, caching/brotli, WebP image conversion, Google and social card previews, content readability, hourly speed/uptime timings |
| **Developer tools** | **Deploy anything** from Git or a folder with framework auto-detection (Laravel, Symfony, WordPress, Next.js, Nuxt, Astro, Vite/React/Vue, Express/NestJS, Django, Flask, FastAPI, Rails, Go, .NET, Hugo, Docker...), builds as the site owner, releases with zero-downtime switch and rollback, push webhooks (GitHub/GitLab/Gitea); per-site .env editor, composer/npm/artisan/wp-cli/manage.py runner, Redis, staging copy and push to live, error logs; toolbox (DNS, propagation, whois, SSL, HTTP headers, port, ping, traceroute, JSON/YAML/Base64/JWT/regex/cron/chmod/hash/diff utilities) and a request inspector |
| **PostgreSQL & Redis** | PostgreSQL databases and users with backups; Redis memory, eviction policy, password and flush |
| **Security Center** | Security score with fixes, Fail2ban jails and bans, malware scanner (ClamAV + webshell heuristics) with quarantine, SSH login history with one-click IP block, automatic security updates |
| **Monitoring** | Uptime checks with response time, uptime % and SSL expiry; CPU/RAM/disk/load alerts by email or webhook |
| **Dashboard** | Live CPU, RAM, disk, load, network and disk I/O charts; system info; top processes |
| **Email + Webmail** | Mail domains, mailboxes with quotas, forwarders and catch-all, automatic **DKIM**, one-click DNS records (MX, SPF, DKIM, DMARC), **Roundcube** webmail, SMTP/IMAP/POP3 over SSL (Postfix + Dovecot + OpenDKIM) |
| **FTP accounts** | Pure-FTPd virtual users locked to a website folder, FTPS |
| **PHP Manager** | PHP 7.4 to 8.4 side by side, install/remove extensions, php.ini editor, FPM pool tuning, default CLI version |
| **Automatic backups** | Daily or weekly schedule for all sites + databases, keep the last N copies, one-click restore, download |
| **Git deploy** | Clone/pull a GitHub or GitLab repo into a site, optional build command, webhook for auto-deploy on push |
| **SSH security** | Change SSH port, block root login, key-only login (with lock-out protection) |
| **Phone & tablet** | Bottom tab bar, slide-in menu with swipe to close (phones and iPads), bottom-sheet dialogs with drag handle, safe-area support, page/dialog/toast animations, skeleton loaders, pull to refresh, offline banner, keyboard shortcuts (`?`), welcome tour, installable to the home screen |
| **2FA login** | TOTP codes (Google Authenticator, Authy) with QR setup |
| **UX** | Eclatrecon brand theme, Ctrl+K command palette, live sparklines, health score, notifications, animations, collapsible sidebar |
| **Websites** | Create PHP, static or **reverse-proxy** (Node.js/Python app) sites; aliases; PHP version per site; start/stop; edit the Nginx config (tested with `nginx -t`, rolled back if invalid); access/error logs |
| **SSL** | Free **Let's Encrypt** certificates with auto-renew, or upload a custom certificate; force HTTPS; HSTS |
| **WordPress** | One-click install (downloads WordPress, creates the DB, writes `wp-config.php` with fresh salts) |
| **Databases** | MariaDB databases and users, access host, change password, backup (`.sql.gz`), restore, import upload, phpMyAdmin link |
| **File manager** | Browse, edit (Ctrl+S), upload, download, new file/folder, rename, copy/cut/paste, chmod/chown, zip, extract zip/tar |
| **App Store** | One-click install: Nginx, MariaDB, PHP 7.4 to 8.4, phpMyAdmin, Certbot, Redis, Memcached, Node.js + PM2, Python, Composer, Docker, Fail2ban, Supervisor, Pure-FTPd. Live install logs |
| **Services** | Start/stop/restart/reload system services, view journal logs, edit PHP settings (upload size, memory, timeouts...) |
| **Security** | UFW enable/disable, port rules (single port or range, tcp/udp), allow/deny by IP, and a guard against locking yourself out |
| **Cron** | Scheduled jobs with presets, run now, per-job logs, pause/resume |
| **Terminal** | Root shell in the browser (xterm.js over WebSocket) |
| **Backups** | Site backups (`.tar.gz`) and database backups, with download and delete |
| **Panel security** | Secret **security entrance** URL, hashed passwords, login rate limiting, CSRF header check, operation log |

## Install on a VPS (Ubuntu 22.04/24.04 or Debian 11/12, fresh server recommended)

One line, as root:

```bash
curl -fsSL https://raw.githubusercontent.com/sanketgiri89/ECLATPANEL/main/get.sh | sudo bash
```

It installs everything, runs a self-test and prints your login URL, username and password. Run the same line again to update.

Or from a copy of this folder:

```bash
# copy the eclat-panel folder to the server (scp, git clone...), then:
cd eclat-panel
sudo bash install.sh
```

The installer sets up Nginx, MariaDB, PHP 8.3, Certbot, UFW and the panel as a systemd service.
At the end it prints the login URL, username and password.

Options: `PANEL_PORT=9999 PHP_VERSION=8.2 sudo -E bash install.sh`

### CLI

```
eclat info            # login URL + username
eclat reset [pass]    # reset admin password
eclat 2fa-off         # turn off two-factor login if you lose your phone
eclat port 9999       # change panel port
eclat restart | stop | start | status | log
```

## Run locally (demo mode)

On Windows or macOS the panel runs in **demo mode**: every system command is simulated,
so you can click through the whole UI safely.

```bash
pip install -r requirements.txt
cd panel
python app.py
```

The console prints the URL (including the security entrance) and the generated login.
To force demo mode on Linux, set `PANEL_DEMO=1`.

## Layout

```
install.sh              one-shot server installer
panel/app.py            Flask app, auth, CLI
panel/core.py           paths, safe command runner, SQLite, validation, background tasks
panel/modules/*.py      dashboard, sites (+SSL, WordPress, backups), databases, files,
                        firewall, cron, services, appstore, settings, terminal
panel/templates/        login / entry / main shell
panel/static/           app.js (SPA), app.css
```

CLI escapes if you lock yourself out: `eclat allowlist-off` (admin IP allow-list), `eclat unlock` (login lockouts), `eclat csp-off` (security policy), `eclat 2fa-off`.

Server paths: websites in `/www/wwwroot/<domain>`, logs in `/www/wwwlogs`, backups in
`/www/backup`, the panel in `/www/server/panel` (data in `panel/data/panel.db`).

## Security notes

- The panel runs as **root**, the same as aaPanel and cPanel. Keep the security entrance secret and use a strong password.
- All system commands run as argument lists (no shell), and every user input is validated (domains, DB names, ports, IPs, cron fields).
- For HTTPS on the panel itself, put it behind a domain (create a proxy site to `127.0.0.1:<port>` and issue SSL), then close the panel port in the firewall.

## Roadmap ideas

Resellers, Apache/OpenLiteSpeed option, WebDAV (Web Disk).

## Adding features

Drop a `panel/modules/<name>.py` with a Flask `bp` (auto-registered; `ADMIN_ONLY = True` or `ADMIN_PATHS` for
admin-only routes) and a `panel/static/views/<name>.js` that calls `EC.page({...})` or `EC.siteTab({...})`.
Modules can define `on_customer_suspend(uid, on)`, `on_customer_delete(uid)` and `on_site_delete(site)` hooks.
