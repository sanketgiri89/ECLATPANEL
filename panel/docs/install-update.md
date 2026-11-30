---
title: Install and update the panel on a VPS
category: Server administration
summary: Install on a fresh Ubuntu or Debian server, open the right ports, log in the first time and update later.
tags: install, update, upgrade, vps, ubuntu, debian, install.sh, requirements, port, first login
related: cli, security, app-store, troubleshooting
admin: true
order: 102
---
## Requirements

- A fresh **Ubuntu 22.04 / 24.04** or **Debian 11 / 12** server (64-bit), with root access.
- At least 1 GB RAM (2 GB or more if you host email or many sites) and 20 GB disk.
- A public IP address. A domain name is recommended for SSL and email.

## Install

1. Copy the `eclat-panel` folder to the server (with `scp`, `git clone` or an archive).
2. Run the installer as root:

```bash
cd eclat-panel
sudo bash install.sh
```

Options: `PANEL_PORT=9999 PHP_VERSION=8.2 sudo -E bash install.sh`. Set `SKIP_PHP=1` or `SKIP_MARIADB=1` to skip those parts.

The installer sets up Nginx, MariaDB, PHP, Certbot and the UFW firewall, installs the panel to `/www/server/panel` as the `eclatpanel` service and prints the **login URL** (with the secret security entrance), the **username** and the **password**.

## First login

1. Open the URL the installer printed, for example `http://203.0.113.10:8888/abc123de`.
2. Log in and change the password in **Settings**. Turn on two-factor login.
3. If your VPS provider has a cloud firewall, open TCP 80, 443 and the panel port there too.
4. Install more software from the **App Store** ([[app-store]]).

## Update

1. Download or pull the new version of the `eclat-panel` folder on the server.
2. Run the installer again: `sudo bash install.sh`.

The panel's data (`/www/server/panel/data`: database, settings, keys) is kept; only the program files are replaced and the service restarted. Websites, databases and email are not touched. Taking a server snapshot before updating is still a good idea.

## Try it without a server

On Windows or macOS, `python app.py` in the `panel` folder starts the panel in **demo mode**: every system command is simulated, so you can click through everything safely.
