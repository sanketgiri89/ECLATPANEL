---
title: Email logs and bounce reasons
category: Email
summary: Find a message by address, Message-ID or queue ID, follow its delivery step by step and read why it bounced.
tags: mail log, bounce, deferred, rejected, delivery, message-id, queue id, dsn, 550, 421, smtp error
related: email-deliverability, email-tools, troubleshooting
order: 37
---
Open **Email Pro > Mail logs**. Search for an email address, a domain, a Message-ID or a queue ID, and filter by status:

| Status | Meaning |
|---|---|
| Delivered | The receiving server accepted the message. |
| Deferred | A temporary problem; the server retries for up to 5 days. |
| Bounced | Permanent failure; the sender got a bounce message. |
| Rejected | Refused by this server before it was accepted (unknown recipient, relay denied, suspended mailbox, send limit). |

Click a message to see its timeline (received, signed, queued, delivery attempts, saved to the mailbox) and each recipient's result. Bounce codes are translated, for example:

- **5.1.1** - the recipient address does not exist.
- **4.7.0 / 4.7.28** - the receiver is rate limiting or greylisting; usually clears by itself.
- **5.7.1 / 5.7.26** - rejected as spam or for failing SPF/DKIM/DMARC: see [[email-deliverability]].
- **Connection timed out** - outgoing port 25 is probably blocked by your VPS provider.

Customers see only messages sent from or to their own domains. The log covers the last days kept by log rotation.
