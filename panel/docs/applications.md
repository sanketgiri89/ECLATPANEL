---
title: Node.js, Python and other applications
category: Apps
summary: Run Node.js, Python (Django, Flask, FastAPI), Java, Go, Ruby, .NET, Bun or Deno apps as services with a domain.
tags: node, nodejs, npm, python, django, flask, fastapi, gunicorn, uvicorn, java, spring, go, ruby, dotnet, bun, deno, pm2, app, service, port
related: websites, git-deploy, cron, claude-code
order: 61
---
**Applications** keeps a long-running app (an API, a Next.js server, a Django site, a bot) running as a background service, restarts it if it crashes and connects it to a domain.

## Create an application

1. Upload the app's code into your account (for example with [[git-deploy|Git]], the [[file-manager|File Manager]] or [[ftp|FTP]]).
2. Open **Applications** and click **New application**.
3. Choose the **runtime** (Node.js, Python, Java, Go, Ruby, .NET, Bun, Deno or a custom command) and the version.
4. Set the **app folder** and the **start command**. Presets fill in common ones, for example `npm start`, `gunicorn app:app` or `uvicorn main:app`.
5. Set the **port** your app listens on. Your app must listen on `127.0.0.1` and that port (many frameworks read the `PORT` environment variable).
6. Add **environment variables** such as `NODE_ENV=production` or database passwords. They are stored privately, outside the public folders.
7. Save, then click **Install dependencies** (`npm install`, `pip install -r requirements.txt`...) and **Start**.

## Connect a domain

Choose a website in the app's **Domain** setting. The website becomes a reverse proxy to your app, so visitors to the domain reach it. Turn on [[ssl|SSL]] for the website as usual.

## Logs and troubleshooting

- **Logs** shows what the app prints. Most start-up errors (missing module, wrong port, syntax error) are visible there.
- If the domain shows **502 Bad Gateway**, the app is not running or listens on a different port.
- **Restart** after you change code or environment variables.

Customers' apps run as their own Linux user and within their plan's resource limits ([[resource-limits]]).

:::admin
The **Node.js versions** manager installs extra Node.js versions for all users. Runtimes such as Python, Go and Docker come from the App Store.
:::
