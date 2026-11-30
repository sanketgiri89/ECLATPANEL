---
title: Rewrite rules, redirects and site protection
category: Websites
summary: URL rewrite presets, redirects, password-protected folders, IP rules, caching, headers and visitor statistics.
tags: rewrite, redirect, 301, htaccess, www, password, protect, hotlink, waf, cache, cors, headers, statistics, error pages
related: websites, ssl, php
order: 12
---
Open **Websites > Manage** and use the tabs below. Every change is tested before it goes live, and rolled back if the web server rejects it.

## Rewrite

Nginx does not read `.htaccess` files. Instead pick a **preset** for your app (WordPress, Laravel, Drupal, Joomla, Magento and more than 20 others) or write custom rules.

- **Run directory**: serve the site from a sub-folder such as `/public` (Laravel, Symfony).
- After you change the preset, test a few pages of the site.

## Redirects

- Add a **301** (permanent) or **302** (temporary) redirect from a path to another URL.
- Choose **www** or **non-www** as the main address so search engines see one version of the site.

## Protection

- **Password-protected folders**: ask for a username and password before showing a folder, for example `/admin`.
- **IP allow / deny**: let only some IPs in, or block abusive ones.
- **Hotlink protection**: stop other sites from embedding your images.
- **Bad-bot blocking**, a basic **WAF** (blocks common attack patterns) and **rate limiting**.

## Advanced

- **Custom error pages** (404, 500...), index file order and a bandwidth limit.
- **CORS** and **security headers** (HSTS, X-Frame-Options and friends).
- **Browser cache** and **FastCGI cache** for PHP sites, with a **Purge** button. Purge after you change content if visitors still see the old version.

## Statistics

A simple visitor report from the access log: visits, top pages, referrers, browsers and status codes for the last days.

> **Tip:** if a site breaks after a change, undo the last rule you added first. The site's **Logs** tab shows the error log.
