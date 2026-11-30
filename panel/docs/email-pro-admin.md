---
title: Email Pro server setup (admin)
category: Email
summary: What the Email Pro setup installs and changes in Postfix and Dovecot, and how send limits, suspensions and lists are enforced.
tags: email pro, setup, postfix, dovecot, policy daemon, send limit, rate limit, master user, sieve_before, opendkim, imapsync
related: email-pro, email-deliverability, email-filters-migration
admin: true
order: 38
---
Open **Email Pro > Setup** and click **Set up Email Pro** once after installing the Mail Server from the App Store. It is safe to run again.

## What it installs

Packages: `opendkim opendkim-tools dovecot-sieve dovecot-managesieved imapsync dnsutils python3` (plus the App Store Sieve configuration if missing).

## What it changes

| Where | Change |
|---|---|
| `/etc/eclat-mail/pro/` | `virtual` (alias map: identity entries, lists, alias domains, catch-alls), `alias_domains`, `policy.json`, `deny_login`, `master_users`, `policyd.py`, `sync.py` |
| Postfix `main.cf` | `virtual_alias_maps` adds `pro/virtual`; `virtual_alias_domains`; `recipient_delimiter = +`; `check_policy_service inet:127.0.0.1:10040` first in `smtpd_recipient_restrictions`; `smtpd_end_of_data_restrictions`; `smtpd_policy_service_default_action = DUNNO` |
| Postfix `master.cf` | submission and smtps use `$eclat_mua_rcpt` (policy check, then `permit_sasl_authenticated, reject`) |
| Dovecot | `conf.d/98-eclat-pro.conf`: deny passdb for suspended logins, a master passdb used only during migrations, `sieve_before` for per-mailbox filters |
| systemd | `eclat-mailpolicy.service` (policy daemon, runs as `postfix`), `eclat-mailpro-sync.path` (rebuilds `pro/virtual` whenever the Email page rewrites mailboxes or forwarders) |

## How things are enforced

- **Send limits and suspended sending**: the policy daemon counts recipients per hour per SASL login at end of message and answers `DEFER 4.7.1` above the limit. Counters live in memory and reset when the daemon restarts. Mail sent by PHP through `sendmail` does not log in, so it is not counted. If the daemon is down Postfix continues (`DUNNO`), so mail never stops because of it.
- **Suspended incoming, plus addressing, list posting**: checked by the same daemon at RCPT time.
- **Suspended login**: Dovecot deny passdb (also blocks SMTP AUTH); open sessions are kicked with `doveadm kick`.
- **Catch-all**: implemented as `@domain` in the virtual map with an identity entry for every mailbox so real mailboxes keep receiving. A catch-all forwarder made on the Email page takes priority.
- **Migration**: imapsync logs in to Dovecot with a random one-time master user (`allow_nets=127.0.0.1`) that is removed when the task ends.
- **DKIM rotation** keeps the `default` selector (OpenDKIM KeyTable written by the Email page); the previous key is kept as `keys/<domain>.old-<time>`.

Defaults on the Setup tab: the default hourly send limit per mailbox (0 = unlimited) and the host name shown to mail apps. A plan can cap customers with a `mail_send_hour` value; `max_mail_lists` and `max_mail_aliases` limit lists and alias domains (defaults: the plan's mailbox limit and 10).
