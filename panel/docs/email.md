---
title: Email addresses, forwarders and catch-all
category: Email
summary: Add a mail domain, create mailboxes with quotas, forward mail and catch mail for unknown addresses.
tags: email, mail, mailbox, forwarder, alias, catch-all, quota, postfix, dovecot
related: email-dns, webmail, email-tools
order: 30
---
## 1. Add your mail domain

1. Open **Email > Domains** and click **Add domain**. Enter the domain, for example `example.com`.
2. A **DKIM** key is created automatically.
3. Click **DNS records** next to the domain and add the records it shows (MX, SPF, DKIM, DMARC) at your DNS provider, or let [[dns|DNS Zones]] add them if this server hosts your DNS. See [[email-dns]].

## 2. Create a mailbox

1. Open **Email > Mailboxes** and click **New mailbox** (or **Create new > Mailbox**).
2. Enter the address, a strong password and the quota (storage space).
3. Save. The password is stored only as a secure hash, so write it down or give it to the user now.

Use **Password** next to a mailbox to set a new one. The number of mailboxes you can create depends on your plan.

## Forwarders and catch-all

- **Forwarders** send a copy of mail for one address to another address, for example `sales@example.com` to `you@gmail.com`.
- A **catch-all** forwarder (`@example.com` as the source) receives mail sent to addresses that don't exist. It also collects spam, so use it with care.

## Read and send mail

Use [[webmail]] in the browser, or set up any mail app (Outlook, Apple Mail, Thunderbird, phones) with the settings shown under **Email > Settings**.

## Mail does not arrive?

- Check the MX record points to this server and the [[email-dns|SPF, DKIM and DMARC]] records are in place.
- Use the **deliverability check** in [[email-tools|Email Tools]].
- Many home and cloud networks block port 25. Outgoing mail is delivered by the server, so this only matters on the server itself.

:::admin
The mail server (Postfix, Dovecot and OpenDKIM) and Roundcube webmail are installed from the **App Store** (**Mail Server** and **Roundcube Webmail**). Ask your VPS provider to set the server's **reverse DNS (PTR)** to the mail host name, and to open port 25 if they block it.
:::
