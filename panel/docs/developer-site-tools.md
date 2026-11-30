---
title: Website developer tab
category: Developers
summary: Edit .env, run composer / npm / artisan / wp-cli / manage.py, add Redis, use a staging copy and read error logs.
tags: env, environment, composer, npm, artisan, wp-cli, django, redis, staging, error log, developer
related: developer-deploy, developer-toolbox, postgres-redis
order: 21
---
Open **Websites > Manage > Developer**.

## Overview

Shows the PHP and Node.js versions, the Linux user the site runs as, the code folder and the `.env` path. If the site was deployed from Git you can **Redeploy**, open **History & rollback** and restart the app process.

## Environment

Edits the site's `.env` file (for Git deployments: `shared/.env`, linked into every release).

- Values that look secret (passwords, keys, tokens, URLs with credentials) are **masked**. Leave a masked field empty to keep its value, or click the eye to reveal it.
- **Paste .env** adds or updates many variables at once.
- The file is written as the site's user with mode 640. For app processes the variables are also passed to the service and the app is restarted.

## Commands

Runs common commands in the code folder, as the site's user, with the site's PHP / Node versions, and streams the output:

| Tool | Examples |
| --- | --- |
| Composer | install, update, dump-autoload, require / remove a package, outdated, audit |
| npm / pnpm / yarn | install, ci, run a script from package.json, outdated, audit |
| Artisan | migrate, migrate:status, optimize, config:cache, queue:restart, storage:link |
| WP-CLI | core / plugin / theme updates, cache flush, rewrite flush, cron, maintenance mode |
| manage.py | check, migrate, collectstatic, showmigrations |

Only listed commands can run. Package and script names are validated.

## Redis

- **Dedicated instance** - a private `redis-server` for this website, running as the site's user on a unix socket, with a memory cap. Connection settings (`REDIS_URL`, `REDIS_SCHEME=unix`, `REDIS_PATH` ...) are written to `.env`.
:::admin
- **Shared server Redis** (administrator websites only) - a separate database index on the server's Redis (`127.0.0.1:6379`); requires Redis from the App Store.
:::

## Staging

**Create staging copy** makes `staging.<your domain>` with a copy of the files and, optionally, the database (a new database is created and `wp-config.php` / `.env` are pointed at it). WordPress URLs are search-replaced, and the staging site sends `X-Robots-Tag: noindex`. Add a DNS record for the staging name.

**Push staging to live** first backs up the live files and database, then copies files (keeping the live `wp-config.php` and `.env`) and/or the database. Git-deployed sites receive the staging files as a new release, so you can roll back.

## Error log

Tails the Nginx / PHP error log, the app process log, Laravel's `storage/logs` and WordPress `wp-content/debug.log`. Tick **Follow** to refresh every 3 seconds.
