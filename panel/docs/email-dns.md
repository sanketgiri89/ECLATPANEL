---
title: DKIM, SPF and DMARC
category: Email
summary: The DNS records that stop your email landing in spam, and how to add them.
tags: dkim, spf, dmarc, mx, ptr, reverse dns, spam, deliverability, txt
related: email, dns, email-tools
order: 31
---
Big mail providers (Gmail, Outlook, Yahoo) check three DNS records to decide whether mail really comes from your domain. Without them your mail is likely to go to spam or be rejected.

## The records

| Record | Name | What it proves |
|---|---|---|
| MX | `@` | Which server receives mail for the domain |
| SPF (TXT) | `@` | Which servers may send mail for the domain, e.g. `v=spf1 mx a ~all` |
| DKIM (TXT) | `mail._domainkey` | A signature on each message, made with a key only this server has |
| DMARC (TXT) | `_dmarc` | What receivers should do if SPF or DKIM fail, e.g. `v=DMARC1; p=quarantine` |

## Add them

1. Open **Email > Domains** and click **DNS records** next to the domain. The exact values for your domain are shown, ready to copy.
2. If this server hosts your DNS ([[dns]]), new zones already contain them. Otherwise add each record at your DNS provider.
3. Wait for DNS to update (usually minutes), then run the **deliverability check** in [[email-tools|Email Tools]]. It checks MX, SPF, DKIM, DMARC and reverse DNS.

## Good to know

- Only **one** SPF record is allowed per domain. If you also send through another service (newsletters, Google Workspace), merge it into one record, e.g. `v=spf1 mx a include:_spf.google.com ~all`.
- Start DMARC with `p=none` to watch reports, then move to `quarantine` or `reject`.
- **Reverse DNS (PTR)** for the server IP should match the mail host name. Only the VPS provider can set it.
