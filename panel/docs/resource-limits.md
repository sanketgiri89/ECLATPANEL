---
title: Hosting plan and resource limits
category: Getting started
summary: What your plan includes, how disk, CPU and memory limits work, and what happens when you reach them.
tags: plan, limit, quota, disk, cpu, memory, ram, workers, upgrade, usage, suspended
related: getting-started, customers-plans, troubleshooting
order: 6
---
Every hosting account has a **plan** that sets how much you can create and use.

## What the plan limits

| Limit | Meaning |
|---|---|
| Websites | Number of websites |
| Databases | MySQL and PostgreSQL databases together |
| Mailboxes | Email accounts |
| FTP accounts | FTP users |
| Cron jobs | Scheduled tasks |
| Disk space | Files, databases, email and backups together |
| PHP workers | How many PHP requests can run at the same time |
| Features | SSL, Git deploy, WordPress / App Installer, Claude Code |

Your usage is shown on the **Dashboard** and in the sidebar (disk usage).

## CPU and memory

Everything that runs for your account (PHP, applications, cron jobs, Claude Code) shares the CPU and memory your plan allows. If you hit the limit, the server slows your processes down rather than stopping them; memory-hungry apps may be restarted.

If your site is slow:

- Turn on caching ([[site-tools]]) or a cache plugin.
- Look for heavy cron jobs or stuck applications.
- Ask your provider about a bigger plan.

## When you reach a limit

Creating one more item shows a message such as "Your Starter plan allows 1 websites". Delete something you no longer need, or ask your hosting provider to upgrade your plan.

## Suspended account

If the account is suspended, websites go offline, email stops and you can't log in or use API tokens. Contact your hosting provider.

:::admin
## For administrators

Plans are edited under **Hosting Plans** ([[customers-plans]]). Each customer's processes run in their own systemd slice (`eclat-<username>.slice`) so CPU and memory limits apply to everything they start.
:::
