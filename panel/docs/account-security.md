---
title: Your password and two-factor login
category: Getting started
summary: Change your password, turn on two-factor login (2FA) and review account activity.
tags: password, 2fa, totp, authenticator, login, account, security, activity log
related: getting-started, api-tokens, troubleshooting
order: 5
---
## Change your password

1. Open **Settings** in the sidebar (or the account menu at the top right).
2. In the **Account** section enter your current password and the new one.
3. Click **Save**.

Use a long, unique password. A password manager makes this easy.

## Turn on two-factor login (2FA)

Two-factor login asks for a 6-digit code from your phone after your password, so a stolen password alone is not enough.

1. Install an authenticator app such as Google Authenticator, Microsoft Authenticator, Authy or 1Password.
2. Go to **Settings > Two-factor login** and click **Enable**.
3. Scan the QR code with the app (or type the secret key).
4. Enter the 6-digit code the app shows and confirm.

From now on the login page asks for a code after your password.

> **Important:** if you lose your phone you can't log in. Customers should contact their hosting provider. The server administrator can turn 2FA off from the server with `eclat 2fa-off`.

## See what happened on your account

**Logs** shows everything done in the panel by your account: logins, sites created, passwords changed and so on. The bell icon at the top shows the latest entries.

## API tokens and 2FA

API tokens skip the login page and 2FA, so treat them like passwords. Give each token only the access it needs and an expiry date. See [[api-tokens]].
