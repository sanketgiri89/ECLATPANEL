---
title: Customers and hosting plans
category: Server administration
summary: Sell hosting: create plans, add customer accounts, suspend, log in as a customer and delete accounts.
tags: customer, client, reseller, plan, package, suspend, impersonate, login as, isolation
related: resource-limits, security, api-tokens
admin: true
order: 100
---
## Create a plan

1. Open **Hosting Plans** and click **New plan**.
2. Set the name and price label, the limits (websites, databases, mailboxes, FTP, cron, disk, PHP workers, CPU and memory) and the features (SSL, Git, WordPress, Claude Code).
3. Save. Changing a plan later applies to every customer on it.

## Add a customer

1. Open **Customers** and click **New customer**.
2. Enter a username (lowercase letters and numbers), email and plan. A password is generated.
3. Save and send the customer the login details shown. Customers log in at the normal panel address, not the security entrance.

Each customer gets their own Linux user, home folder (`/www/customers/<user>`), PHP-FPM pool, and resource slice. They only see their own websites, databases, email, files, FTP, cron jobs, backups and API tokens.

## Manage customers

- **Change plan** or **reset password**.
- **Suspend**: websites go offline, email and cron stop, login and API tokens are blocked. **Unsuspend** reverses it.
- **Log in as**: see the panel exactly as the customer does, for support. A red banner shows you are impersonating; click **Back to admin** when done. API tokens can't be created while logged in as a customer.
- **Delete**: removes the account and everything it owns. This can't be undone.

Not built in yet: billing and self sign-up. Use your billing system and create accounts here, or automate account creation with the API ([[api-tokens]]).
