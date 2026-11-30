---
title: App Store, services and the terminal
category: Server administration
summary: Install server software in one click, start and stop services, read their logs and use the root terminal.
tags: app store, install, nginx, mariadb, redis, docker, certbot, services, systemctl, restart, terminal, shell, root
related: install-update, php, security, docker
admin: true
order: 103
---
## App Store

The **App Store** installs server software with live logs: Nginx, MariaDB, PHP 7.4 to 8.4, phpMyAdmin, Certbot, Redis, Memcached, Node.js, Python, Composer, Docker, PostgreSQL, the mail server and Roundcube webmail, Pure-FTPd, Fail2ban, Supervisor, Claude Code and more.

1. Open **App Store** and click **Install** on an item.
2. Watch the log. Installs run in the background, so you can leave the page; the task keeps running.
3. Some items can also be **uninstalled** or **updated** from the same card.

## Services

**Services** lists the system services with their state.

- **Start, Stop, Restart, Reload** a service. Reload (when available) applies config changes without dropping connections.
- **Logs** shows the latest journal lines, the first place to look when a service fails.
- **PHP settings** edits common `php.ini` limits per PHP version.

## Terminal

**Terminal** is a root shell in the browser. Anything you run there runs as root on the server, so be careful with commands copied from the internet.

> **Warning:** stopping Nginx takes every website offline; stopping MariaDB breaks every site that uses a database.
