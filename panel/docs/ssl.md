---
title: Free SSL certificates (HTTPS)
category: Websites
summary: Secure a website with a free Let's Encrypt certificate or your own certificate, and force HTTPS.
tags: ssl, tls, https, letsencrypt, certificate, certbot, hsts, renew, padlock
related: websites, dns, troubleshooting
order: 11
---
HTTPS encrypts the connection between visitors and your site and shows the padlock in the browser.

## Get a free Let's Encrypt certificate

Before you start, the domain (and every alias, such as `www`) must already point to this server, and the site must be running.

1. Open **Websites** and click **Enable SSL** next to the site (or **Manage > SSL**).
2. Keep **Let's Encrypt (free)** selected and leave **Force HTTPS** ticked.
3. Click **Get free certificate**. It usually takes 10 to 30 seconds.

Certificates last 90 days and **renew automatically**. You don't need to do anything.

## Use your own certificate

If you bought a certificate (for example a wildcard certificate):

1. Go to **Manage > SSL** and choose **Custom certificate**.
2. Paste the certificate (with the intermediate chain below it) and the private key, both in PEM format (they start with `-----BEGIN`).
3. Click **Save**. Remember to replace it before it expires.

## Force HTTPS

With **Force HTTPS** on, visitors who type `http://` are redirected to `https://`. Switch it on or off under **Manage > SSL**.

## If it fails

The error message shows what Let's Encrypt saw. The usual causes:

- The domain's A record does not point to this server yet, or points to an old server. Check it in [[dns]] or with an online DNS lookup.
- An alias such as `www` has no DNS record. Remove the alias or add the record.
- Port 80 is closed by a firewall (the server firewall or your VPS provider's cloud firewall).
- Too many attempts: Let's Encrypt limits repeated failures. Wait an hour and try again.

Your hosting plan must include SSL (see [[resource-limits]]).

:::admin
Let's Encrypt needs **Certbot** (installed by the installer, or from the App Store). Set the contact email for expiry warnings in **Settings**.
:::
