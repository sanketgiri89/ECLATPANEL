---
title: Email Pro - mailboxes, catch-all, alias domains and lists
category: Email
summary: Quotas and send limits, suspending a mailbox, catch-all, plus addressing, alias domains, mailing lists, webmail and mail app setup.
tags: email pro, catch-all, alias domain, plus addressing, quota, send limit, suspend, mailing list, webmail, roundcube, autoconfig, autodiscover, iphone profile
related: email, email-deliverability, email-filters-migration, email-logs, webmail
order: 34
---
Open **Email Pro** in the sidebar (under Email). It works on the mail domains and mailboxes you created on the **Email** page.

## Mailboxes

Each mailbox card shows the **storage used** against its quota (read live from the mail server) and how many recipients it **sent in the last hour** against its send limit.

- **Settings**: change the quota, the hourly send limit, and suspend the mailbox:
  - **Suspend login**: IMAP, POP3, SMTP and webmail logins are refused (open sessions are closed). Mail still arrives.
  - **Suspend incoming**: senders get "mailbox not accepting mail". The owner can still log in and read old mail.
  - **Suspend outgoing**: the account can read mail but cannot send.
- **Connect app**: server names and ports, plus downloads for an **iPhone / iPad / Mac profile** and a **Thunderbird config**. The profile does not contain the password; the device asks for it.
- **Webmail** opens Roundcube with the address already filled in (when webmail is on for the domain).

> The send limit counts recipients per hour for mail sent with the mailbox login (mail apps and webmail). A message to 10 people counts as 10. Your hosting plan may cap the limit.

## Domains

- **Catch-all**: mail for addresses that do not exist goes to the address you choose instead of bouncing. Real mailboxes, forwarders and lists keep working. Catch-alls attract spam, so use them only when needed.
- **Plus addressing**: `name+shop@example.com` is delivered to `name@example.com`. Handy for signing up to sites and filtering.
- **Mail app auto-setup**: serves Thunderbird autoconfig and Outlook autodiscover from the domain's website, so mail apps find the settings from the email address alone. Needs a website for the domain on this server.
- **MTA-STS**: publishes a policy that tells other servers to always use TLS. Start with *Testing*. See [[email-deliverability]].
- **Alias domains**: mail to `anything@alias.com` is delivered to the same mailbox at the main domain (`anything@main.com`). Point the alias domain's MX record to this server too.

## Mailing lists

A mailing list is one address (for example `team@example.com`) that delivers a copy to every member.

| Who can post | Effect |
|---|---|
| Members and owners | Only members and owners may send to the list |
| Owners only | Announcement list: only owners may send |
| Anyone | Open list, anyone on the internet can send |

Limits of the built-in lists: there is no archive, no subscribe/unsubscribe page and no digest; members are managed here. Posting rights are checked against the message sender address, which can be forged, so do not rely on them for anything secret. Up to 1000 members per list.

## Webmail

On the **Webmail** tab, turn webmail on per domain. It is then available at `https://your-domain/webmail/` using that website's SSL certificate. Log in with the full email address and the mailbox password. Issue SSL for the website first.

:::admin
If Roundcube is not installed yet, click **Install webmail**. It downloads Roundcube, creates a MariaDB database `eclat_roundcube` (SQLite when MariaDB is not installed) and enables the Filters (ManageSieve), archive and zip plugins. An existing App Store Roundcube is reused.
:::
