---
title: Deploy any website from Git
category: Developers
summary: Detect the framework, build, release with zero downtime, deploy on push and roll back in one click.
tags: deploy, git, github, gitlab, webhook, laravel, next.js, nuxt, django, rails, docker, rollback, release, zero downtime
related: git-deploy, applications, developer-site-tools, developer-toolbox
order: 20
---
## What it does

**Developer tools > Deployments > Deploy a website** (or **Create new > Deploy from Git**) turns a repository or a folder into a running website:

1. **Source** - a Git repository (https URL, or an SSH URL with a generated deploy key) and a branch, or an existing folder on the server.
2. **Detect** - the panel reads the files and recognises the framework:
   Laravel, Symfony, CodeIgniter, WordPress, plain PHP, static HTML, Vite (React / Vue / Svelte / Preact), Create React App, Angular, Vue CLI, Gatsby, Next.js (server or static export), Nuxt (server or generate), Remix, SvelteKit, Astro (static or SSR), Express / Fastify / Koa, NestJS, Django, Flask, FastAPI, Ruby on Rails, Go, .NET, Hugo, Jekyll, and (administrator only) Dockerfile and Docker Compose.
3. **Review the plan** - runtime and version, install / build / start commands, document root or build output folder, URL rewrite preset, environment variables, migrations. Everything is editable.
4. **Deploy** - runs in the background as the website's own Linux user (never root) and shows a live log.

## Releases and zero downtime

Git deployments are release based:

| Path | Purpose |
| --- | --- |
| `releases/<date-time>/` | one fresh checkout per deploy (the last 5 are kept, configurable) |
| `shared/` | `.env` and persistent folders such as `storage` or `wp-content/uploads` |
| `current` | symlink to the live release |

- **PHP and static sites**: the new release is installed and built next to the live one, then `current` is switched atomically and PHP-FPM is reloaded. Visitors never see a half-deployed site.
- **App processes** (Node, Python, Ruby, Go, .NET): two app slots (blue / green) on two ports. The new release starts on the idle slot and must answer a **health check**; only then is Nginx switched to it (graceful reload) and the old slot stopped. A release that fails to start never receives traffic.
- A failed build is discarded; the live release keeps running.

## Deploy on push

Open the deployment (**History**) to see the **webhook URL** and **secret**:

- **GitHub**: Settings > Webhooks > Add webhook. Payload URL, content type `application/json`, the secret, event *Just the push event*. The signature (`X-Hub-Signature-256`) is verified.
- **GitLab**: Settings > Webhooks. URL, the secret as *Secret token*, *Push events*.
- **Gitea / Forgejo**: the secret is verified with HMAC SHA-256.

Pushes to other branches are ignored. A push that arrives while a deploy is running is queued and deployed right after.

## Roll back

**History** lists every deploy with its commit, trigger and log. **Roll back** switches to the previous release (or any kept release) without rebuilding. App processes switch slots with the same health check.

## Private repositories

Use **Deploy keys > Generate key** (or *Generate a new deploy key* in the wizard), add the public key to the repository as a **read-only deploy key**, and use the `git@github.com:owner/repo.git` URL. The private key is stored in your account and only readable by your Linux user.

> **Note:** folder deployments build in place. They have no releases, so no rollback.

:::admin
## Administrator notes

- Docker and Docker Compose plans are administrator-only. A Dockerfile is built per release and run on `127.0.0.1:<port>` with blue / green switching; compose projects are brought up with `docker compose up -d --build`.
- Admin-owned sites build as `www-data` with HOME in `/www/server/panel/devtools/home`.
- Customer builds run inside the customer's resource slice (`eclat-<user>.slice`) through `systemd-run`.
- Blue / green uses two app slots, so a customer needs 2 of their 5 application slots per app deployment.
:::
