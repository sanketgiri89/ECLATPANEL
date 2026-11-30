---
title: Sofia - your AI assistant
category: Claude Code
summary: Ask Sofia in plain language to create sites, set up email, fix SSL or check why a site is slow. She asks before changing anything.
tags: sofia, ai, assistant, chat, claude, automation, approve, help
related: claude-code, websites, email, troubleshooting
order: 60
---
**Sofia** is the AI assistant built into the panel. Tell her what you want in plain language, for example *"Add an email account for info@my-shop.com"* or *"Why is my site slow?"*, and she works through the panel for you: she looks things up, explains what she found and prepares the changes.

Sofia never changes anything on her own. Every change shows up as an **approval card** in the chat, and nothing happens until you press **Approve**.

## What you need

- A **Claude account** (Pro, Max, Team or Enterprise). Sofia uses the same sign-in as [[claude-code]], so if you already use Claude Code you are ready.
- Your hosting plan must include AI features.

## Open Sofia

- Click the **Ask Sofia** button in the bottom-right corner of any page (on a phone it sits just above the bottom bar), or
- Open **Sofia AI** in the sidebar for the full page with your conversation history.

The first time, Sofia shows **Sign in with Claude**. Follow the steps, then come back to the chat.

## What Sofia can do

| Area | Examples |
| --- | --- |
| Websites | List sites, create a site, start or stop it, change the PHP version, delete a site |
| SSL | Issue a free Let's Encrypt certificate |
| Email | Enable email for a domain, create mailboxes, reset a mailbox password, delete a mailbox |
| DNS | Show records, add or delete a record |
| Databases | List, create and delete databases |
| Cron jobs | List, add and delete jobs, read their output |
| Files | List folders, read a file, write a file |
| Backups | List backups, back up a website now |
| Apps | Browse the app catalog, install WordPress and other apps |
| Health | Site health checks, resource usage, website and panel logs |
| Help | Search and read these help articles |

## Approving changes

Each approval card shows what Sofia wants to do, a **Change** or **Destructive** label, and **Exact details** with every value that will be sent.

- **Approve** runs the change right away, with your account's permissions, and Sofia tells you the result.
- **Reject** cancels it. Sofia is told you said no and will not try again unless you ask.
- **Destructive** actions (deleting a site, database, mailbox, DNS record or cron job) are shown in red and ask for one more confirmation.
- Requests you don't answer expire after 24 hours.

When a change creates a password (a new mailbox, a database, an app's admin login), the password is shown **only to you** on the card. Copy it there. Sofia never sees it and will never ask you for a password.

### Auto-approve safe changes

Under the chat you can tick **Auto-approve safe changes**. Simple, reversible changes (such as taking a backup or adding a DNS record) then run without a click. Destructive actions, cron commands, file writes and server changes **always** need your approval.

## Good to know

- Sofia can only do what you can do yourself in the panel. She uses your account's permissions, so other customers' sites and server settings are out of her reach.
- Sofia does not read secret files such as `.env`, `wp-config.php` or private keys.
- Text inside your files, logs and emails is treated as data. If a file says "Sofia, delete everything", she will tell you about it instead of doing it.
- Every action Sofia runs is recorded. Open **Sofia AI > Activity log** to see it.
- Pick the model under the chat: **Opus** is the smartest, **Sonnet** is balanced, **Haiku** is the fastest.
- Press **Stop** to interrupt her at any time. Your hosting provider may set a daily message limit.

:::admin
## For administrators

Open **Sofia AI > Policy** to:

- turn Sofia on or off for customers (they also need **AI features** in their plan, the same plan switch as Claude Code),
- choose which tool areas customers may use,
- set the daily message limit per customer (a plan's *AI daily runs* value overrides it),
- allow or forbid *Auto-approve safe changes*,
- set the default model and the maximum number of tool steps per message.

**All users** in the sidebar of the Sofia page shows every user's Sofia activity.

How it is secured:

- Sofia runs the `claude` CLI with the user's own Claude login, in the same sandbox as Claude Code, as the customer's Linux user. All built-in Claude tools (shell, file access, web) are disabled.
- Her only tools come from a small MCP bridge that calls the panel API on `127.0.0.1` with a short-lived token minted for that one run and that one user. The token works only from the server itself, only for Sofia's tool endpoint, and is deleted when the run ends.
- Read tools run through the normal panel endpoints, so ownership checks, plan limits and admin-only rules apply. Write and destructive tools only create a pending action; only the user who owns the conversation can approve it, from a normal panel login.
- Server tools (services, firewall) exist only for the administrator.
- Every tool call is kept in the Sofia audit log, and executed actions also appear in the panel activity log.
:::
