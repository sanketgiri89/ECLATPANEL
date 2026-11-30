---
title: Autoresponders, spam filter and delivery tracking
category: Email
summary: Out-of-office replies, spam filtering with allow and deny lists, deliverability checks and mail logs.
tags: autoresponder, vacation, out of office, spam, spamassassin, rspamd, blacklist, whitelist, queue, tracking
related: email, email-dns, webmail
order: 33
---
Open **Email Tools** in the sidebar.

## Autoresponders

1. Choose a mailbox and click **Add autoresponder**.
2. Write the subject and message, and optionally a start and end date.
3. Save. Senders get the reply once per period, so they aren't flooded.

## Spam filter

- Turn the spam filter on for a mailbox and pick how strict it is. Spam is moved to the **Junk** folder.
- Add addresses or whole domains to the **allow list** (never spam) or **deny list** (always spam).

## Deliverability check

Enter a domain to test its MX, SPF, DKIM, DMARC and reverse DNS records. Fix anything shown in red, see [[email-dns]].

## Delivery tracking

Search the mail log by address to see whether a message was delivered, deferred or bounced, and why.

:::admin
Administrators also see the **mail queue** (retry or delete stuck messages) and the global spam settings.
:::
