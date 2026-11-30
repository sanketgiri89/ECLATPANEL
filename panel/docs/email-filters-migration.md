---
title: Email filters and mail migration
category: Email
summary: Sort, forward, flag or delete incoming mail with filter rules, and import a mailbox from Gmail, Outlook or another server.
tags: filter, rules, sieve, move to folder, forward, discard, imap, migration, import, imapsync, gmail, outlook, transfer
related: email-pro, email-tools, webmail
order: 36
---
## Filters

Open **Email Pro > Filters** and pick a mailbox. A filter has up to five conditions and one action:

- **Conditions**: From, To/Cc, Subject, Reply-To, List-Id or Sender *contains*, *does not contain*, *is exactly*, *begins with* or *ends with* a text. Match *all* or *any* of them.
- **Actions**: move to a folder (created automatically; use `.` for subfolders such as `Clients.Acme`), move and mark read, forward, forward and keep a copy, mark as read, flag, or delete silently.
- **Stop here** (on by default): later filters, the spam rules and the autoresponder are skipped for that message.

Filters run in the order shown (use the arrows) and before the spam filter and autoresponder from [[email-tools]]. **View script** shows the generated Sieve script.

## Import mail from another server

Open **Email Pro > Migration**:

1. Choose the mailbox to copy into (create it on the Email page first).
2. Pick the old provider or type its IMAP server, port and security.
3. Enter the username and password of the old account. Gmail, Google Workspace, Microsoft 365 and Yahoo need an **app password**.
4. Click **Start import** and watch the log.

All folders are copied with their dates and read/unread state. Mail already in the mailbox is kept, and running the import again copies only new messages, so you can import once now and again right after switching the MX record.

The password is used only by the import task. It is written to a temporary file readable only by root, deleted when the task ends, never stored by the panel and masked in the log.
