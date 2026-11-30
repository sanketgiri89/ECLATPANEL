---
title: Welcome to the panel
category: Getting started
summary: A quick tour of the panel and the first things to set up.
tags: start, tour, overview, dashboard, first steps
related: websites, ssl, email, account-security
order: 1
---
Eclatrecon Panel lets you run websites, email, databases and apps on a Linux server from your browser. Everything you see is yours: other accounts on the same server can't see or change your files.

## Find your way around

- The **sidebar** groups pages into Hosting (websites, databases, email, files, FTP, backups, cron) and System (logs, settings, API, help).
- Press **Ctrl K** (or **/**) anywhere to search pages and actions, for example "SSL" or "new database".
- The **Create new** button at the top of every page makes a website, database, mailbox, FTP account or cron job in one step.
- On a phone the sidebar becomes a bottom tab bar and tables turn into cards.

## First steps

1. **Add your website** under Websites. See [[websites]].
2. **Point your domain** at the server: create an A record for the domain and for `www` with the server IP (see [[dns]]).
3. **Turn on HTTPS** with a free Let's Encrypt certificate ([[ssl]]).
4. **Create email addresses** for your domain ([[email]]) and add the DKIM, SPF and DMARC records ([[email-dns]]).
5. **Install an app** such as WordPress with the [[app-installer|App Installer]], or upload your own files with the [[file-manager|File Manager]] or [[ftp|FTP]].
6. **Turn on two-factor login** in Settings ([[account-security]]).

:::admin
## For the server administrator

You log in through the secret **security entrance** URL that the installer printed (run `eclat info` on the server to see it again). Before you add customers:

1. Install the software you need from the **App Store** (mail server, extra PHP versions, phpMyAdmin, Redis, Docker...). See [[app-store]].
2. Set the email address used for Let's Encrypt in **Settings**.
3. Create **hosting plans**, then **customers** ([[customers-plans]]).
4. Check the **Security Center** score ([[security]]).
:::

> **Tip:** every page has help in this Help Center. Use the search box at the top, or browse by category.
