---
title: Troubleshooting common problems
category: Troubleshooting
summary: Fixes for the most common problems - site not loading, 502/500 errors, SSL failures, email in spam, uploads, logins.
tags: error, problem, fix, 502, 500, 403, 404, bad gateway, not loading, ssl, spam, upload, login, slow, disk full
related: websites, ssl, dns, email-dns, applications, cli
order: 120
---
## The website does not load

1. **Is the domain pointing here?** Look up the domain's A record (for example with an online DNS checker). It must show this server's IP. New records can take a while to spread.
2. **Is the site started?** On **Websites**, a stopped site has a red tag. Click **Start**.
3. **Is there an error?** Open **Websites > Manage > Logs** and read the error log.

## Common error pages

| Error | Usual cause | What to do |
|---|---|---|
| **502 Bad Gateway** | The app behind the site is not running, or PHP is overloaded | Start or restart the app in [[applications]]; for PHP sites check the error log |
| **500 Internal Server Error** | An error in the site's code or config | Read the site's error log; undo the last change |
| **403 Forbidden** | No index file, or wrong file permissions | Upload an `index.php` or `index.html`; set files to 644 and folders to 755 |
| **404 Not Found** on every page except the home page | Missing rewrite rules | Pick your app's preset under **Manage > Rewrite** ([[site-tools]]) |
| **Too many redirects** | HTTPS forced twice (panel and app or CDN) | Turn off one of them, for example Force HTTPS or the CDN's redirect |

## SSL certificate fails

The domain and every alias must point to this server and port 80 must be open. See [[ssl]].

## Email goes to spam or is not delivered

Add SPF, DKIM and DMARC records and run the deliverability check. See [[email-dns]] and [[email-tools]].

## Upload fails or files are too large

- Increase the PHP upload limits ([[php]]), or upload a `.zip` with the [[file-manager|File Manager]] and extract it.
- For very large files use [[ftp|FTP]].

## "Your plan allows ..." message

You reached a plan limit. Delete something unused or ask for a bigger plan ([[resource-limits]]).

## Can't log in

- Check the username and password (they are case-sensitive). After 5 wrong tries, wait 10 minutes.
- Lost your 2FA phone? Customers contact their provider; the administrator runs `eclat 2fa-off`.
- "This hosting account is suspended": contact your hosting provider.

:::admin
## Administrator checks

- **Panel not reachable**: `eclat status`, `eclat log`, `eclat restart`. Check that the panel port is open in UFW and in the provider's cloud firewall. `eclat info` shows the correct URL with the security entrance.
- **Forgot the entrance or password**: `eclat info`, then `eclat reset`.
- **Disk full**: delete old backups, prune Docker images ([[docker]]), check `/www/wwwlogs` for large logs.
- **A service keeps failing**: open **Services**, read its log, fix the config, then restart.
- **Nginx config error after a manual edit**: the panel validates with `nginx -t` and restores the last good config; run `nginx -t` in the terminal to see the exact line.
:::

Still stuck? Contact your hosting provider (or the server administrator) with the exact error message and the time it happened.
