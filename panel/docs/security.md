---
title: Server security - firewall, Fail2ban, malware and SSH
category: Security
summary: Harden the server with the Security Center checklist, firewall rules, Fail2ban, malware scans and SSH settings.
tags: security, firewall, ufw, port, fail2ban, ban, malware, clamav, webshell, ssh, root login, keys, entrance, updates
related: account-security, cli, troubleshooting
admin: true
order: 90
---
## Start with the checklist

Open **Security Center > Checklist**. It scores the server and lists what to fix, most important first: two-factor login, SSH keys, firewall, Fail2ban, automatic security updates. Each item has a **Fix** button that takes you to the right page.

## Firewall (Security page)

- The firewall (UFW) blocks every port except the ones you allow. The installer opens SSH, 80, 443 and the panel port.
- **Add rule**: a port or range (for example `8000:8100`), TCP or UDP, allow or deny, optionally only for one IP.
- **Block an IP**: deny all traffic from an address or range.
- The panel refuses changes that would lock you out of SSH or the panel.
- Your VPS provider may have a separate **cloud firewall**. Ports must be open in both.

## Fail2ban

Fail2ban watches log files and bans IPs that keep failing to log in (SSH, mail, FTP, the panel). In **Security Center > Fail2ban** you can install it, change each jail's retry count and ban time, and ban or unban IPs by hand.

## Malware scanner

**Security Center > Malware scan** scans website folders with ClamAV and with checks for PHP web shells. Found files can be moved to **quarantine** (and restored if they were false alarms) or deleted.

## SSH

- **SSH logins** shows recent successful and failed logins; block an attacking IP with one click.
- On the **Security** page you can change the SSH port, block root login and allow key-only login. Test a new SSH session before closing the current one.

## Panel login

- Keep the **security entrance** URL secret: the admin login only works through it. `eclat info` shows it.
- Turn on [[account-security|two-factor login]].
- Put the panel behind HTTPS: create a proxy website for a panel host name pointing to `127.0.0.1:<panel port>`, issue SSL, then close the panel port in the firewall.
- Review **API tokens** regularly and revoke unused ones ([[api-tokens]]).
