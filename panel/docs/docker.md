---
title: Docker containers
category: Apps
summary: Manage containers, images, Compose projects, volumes and networks, and install one-click templates.
tags: docker, container, image, compose, volume, network, n8n, uptime kuma, gitea, vaultwarden, grafana, odoo
related: applications, websites, security
admin: true
order: 62
---
Docker is for the server administrator only (containers can reach the whole server). Install **Docker** from the App Store first.

## One-click templates

1. Open **Docker > Templates** and pick an app (n8n, Uptime Kuma, Gitea, Vaultwarden, Grafana, Odoo and more).
2. Optionally enter a **domain**: a reverse-proxy website is created for it, so you can add SSL.
3. Click **Install**. The template becomes a Compose project you can edit later.

## Containers

- **Start, stop, restart, remove** from the list. **Logs** shows the output; **Inspect** shows the full configuration.
- **Run container** starts a new container from an image with ports, volumes and environment variables.

## Compose projects

Create a project, paste a `docker-compose.yml`, then **Up**, **Down**, **Pull** or **Restart** it. Files are stored under `/www/server/docker/<project>`.

## Images, volumes and networks

Pull and remove images, remove unused volumes and networks, and **Prune** to free disk space. Volumes hold data: removing one deletes it.

> **Important:** publish container ports only on `127.0.0.1` and reach them through a website (reverse proxy) with SSL. Docker writes its own firewall rules, so a port published on `0.0.0.0` is open to the internet even if UFW blocks it.
