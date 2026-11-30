---
title: Webmail and mail app settings
category: Email
summary: Read mail in the browser with Roundcube, or set up Outlook, Apple Mail, Thunderbird or a phone.
tags: webmail, roundcube, imap, pop3, smtp, outlook, thunderbird, iphone, android, ports
related: email, email-dns, troubleshooting
order: 32
---
## Webmail

Click **Open webmail** on the **Email** page (or search "webmail" with Ctrl K). Webmail runs on port **8090** of the server, for example `http://your-server:8090/`. Log in with the **full email address** and the mailbox password.

## Mail app settings

| Setting | Value |
|---|---|
| Username | the full email address |
| Password | the mailbox password |
| Incoming (IMAP) | the mail server host name, port **993**, SSL/TLS |
| Incoming (POP3) | the mail server host name, port **995**, SSL/TLS |
| Outgoing (SMTP) | the mail server host name, port **465** (SSL/TLS) or **587** (STARTTLS), authentication on |

The exact host name is shown on the **Email** page under the connection settings.

- Use **IMAP** if you read mail on more than one device: messages stay on the server.
- Use **POP3** only if you want to download mail to one computer.

## Common problems

- **Login failed**: use the full address as the username. Reset the password under **Email > Mailboxes** if needed.
- **Certificate warning**: use the host name shown on the Email page, not the bare IP.
- **Can't send**: turn on SMTP authentication in the app and use port 465 or 587, not 25.
