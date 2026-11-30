---
title: Email deliverability center
category: Email
summary: Score your domain, fix SPF, DKIM, DMARC, MX, MTA-STS and TLS-RPT with one click, rotate DKIM, check blacklists and send a test message.
tags: deliverability, spf, dkim, dmarc, mx, ptr, rdns, mta-sts, tls-rpt, bimi, blacklist, rbl, dnsbl, spam, mail-tester, inbox
related: email-pro, email-dns, email-logs, dns
order: 35
---
Open **Email Pro > Deliverability** and pick a domain. The page looks up the public DNS and gives a score.

## The checks

| Check | What it means |
|---|---|
| MX | Where other servers deliver your mail. Must point to `mail.<domain>`. |
| Mail host | `mail.<domain>` must resolve to this server. |
| SPF | One TXT record listing the servers allowed to send for the domain. Two SPF records count as an error. |
| DKIM | Public key that verifies the signature on your outgoing mail. Required by Gmail and Outlook for bulk senders. |
| DMARC | What receivers do with mail that fails SPF/DKIM, and where to send reports. |
| Reverse DNS | The server IP must point back to the mail host name. Set by your VPS provider, not in a DNS zone. |
| MTA-STS | Optional. Tells senders to require TLS when delivering to you. |
| TLS-RPT | Optional. Daily TLS failure reports from Google, Microsoft and others. |
| BIMI | Optional. Your logo next to messages in supporting mail apps. |

## Fix

If the domain's DNS zone is hosted on this panel (**DNS Zones**), each failing record has a **Fix** button that writes the correct record into the zone. Existing SPF records are merged (your other `include:` entries are kept). If the DNS is elsewhere, click a record name or value to copy it and add it at your DNS provider.

## DKIM key

**Generate key** creates a 2048-bit key; **Rotate key** replaces it. After rotating, the new TXT record must be visible before receivers can verify new mail, so rotation updates the zone automatically when it is hosted here. Rotate once or twice a year.

## DMARC policy builder

Choose a policy and report addresses; the record is shown live. A safe path: `p=none` for two weeks while reading reports, then `quarantine`, then `reject`.

## MTA-STS

Fix publishes `_mta-sts` and `mta-sts.<domain>` and turns the policy on in *Testing* mode. The policy file is served by your website, so also add `mta-sts.<domain>` as an alias of the website and issue SSL for it. Switch to *Enforce* on the Domains tab once TLS-RPT reports look clean.

## Blacklist check

Checks the server IP against 15 DNS blacklists. "Could not query" means the list refused the lookup (Spamhaus blocks big public resolvers); it is not a listing. Follow the **Delist** link for listed entries after fixing the cause (a hacked site or mailbox sending spam).

## Test message

Send a message from one of your mailboxes to your own Gmail/Outlook, or to the address shown on mail-tester.com for a full spam report. The SMTP log lines for that exact message appear below the form, so you see whether it was signed, sent or deferred.
