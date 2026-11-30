---
title: Create and manage websites
category: Websites
summary: Add a website, connect a domain, choose PHP, static or proxy, and start, stop or delete it.
tags: site, website, domain, vhost, nginx, alias, www, proxy, static, php, logs
related: ssl, dns, php, site-tools, file-manager
order: 10
---
Every website has a domain, a folder for its files and a type.

## Add a website

1. Open **Websites** and click **Add site** (or **Create new > Website**).
2. Enter the domain, for example `example.com`. Extra names such as `www.example.com` go in **Aliases**.
3. Choose the type:
   - **PHP**: WordPress, Laravel and most CMSs. Pick the PHP version.
   - **Static**: plain HTML, CSS and JavaScript, or a built single-page app.
   - **Reverse proxy**: sends visitors to an app that listens on a local port. For apps you run from the panel use [[applications]] instead, which sets this up for you.
4. Optionally tick **Create a database** to get a MySQL database for the site at the same time.
5. Click **Create**. A placeholder `index.html` is put in the site folder.

Your files live in the site folder shown in the list (for customers: `~/<domain>` inside your account). Upload them with the [[file-manager|File Manager]], [[ftp|FTP]] or [[git-deploy|Git]], or install an app with the [[app-installer|App Installer]].

## Point the domain at the server

The site only answers once the domain resolves to this server. At your DNS provider (or in [[dns|DNS Zones]] if this server hosts your DNS) create:

| Type | Name | Value |
|---|---|---|
| A | `@` | the server IP |
| A (or CNAME) | `www` | the server IP (or `example.com`) |

DNS changes can take from a few minutes to a few hours to reach everyone.

## Manage a website

Click **Manage** next to a site to open its settings:

- **Domains**: aliases and a note.
- **Runtime**: site type, PHP version or proxy port.
- **SSL**: free certificates and force HTTPS ([[ssl]]).
- **Rewrite, redirects, protection, cache**: per-site tools ([[site-tools]]).
- **Git deploy**: pull code from GitHub or GitLab ([[git-deploy]]).
- **Nginx config**: edit the server block directly. The panel tests it with `nginx -t` and rolls back if it is invalid.
- **Logs**: the access and error logs. The error log is the first place to look when a site shows an error.
- **Backups**: one-click backup and download ([[backups]]).
- **Claude Code**: ask Claude to explain or change the site's code ([[claude-code]]).

## Stop or delete a website

- **Stop** takes the site offline without deleting anything. **Start** brings it back.
- **Delete** removes the site configuration. You can choose to delete its files and database too. Make a backup first if you might need them.

> **Note:** your hosting plan sets how many websites you can create. See [[resource-limits]].
