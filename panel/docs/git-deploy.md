---
title: Deploy a website from Git
category: Websites
summary: Pull code from GitHub or GitLab into a site, run a build command and deploy on every push.
tags: git, github, gitlab, deploy, webhook, composer, npm, build, push
related: websites, applications, api-tokens
order: 14
---
## Connect a repository

1. Open **Websites > Manage > Git deploy**.
2. Enter the repository URL and the branch (for example `main`).
   - Public repositories work with the HTTPS URL.
   - For a private repository use an HTTPS URL with a read-only access token from GitHub or GitLab.
3. Optionally add a **build command** that runs after each pull, for example `composer install --no-dev` or `npm ci && npm run build`. It runs as your own user, never as root.
4. Click **Save**, then **Deploy now**. The log shows each step.

> **Warning:** a deploy replaces the files in the site folder with the repository content. Files that are not in Git (uploads, `.env`) are kept, but local changes to tracked files are overwritten.

## Deploy automatically on push

The Git deploy tab shows a **webhook URL** with a secret token. Add it to your repository:

- GitHub: **Settings > Webhooks > Add webhook**, paste the URL, content type `application/json`, event **Just the push event**.
- GitLab: **Settings > Webhooks**, paste the URL and tick **Push events**.

Every push to the branch now starts a deploy.

Your plan must include Git deploy (see [[resource-limits]]).
