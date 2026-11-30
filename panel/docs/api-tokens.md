---
title: API tokens and the REST API
category: Developers
summary: Create API tokens with limited scopes, call the panel's API with curl, Python or JavaScript, and read the call log.
tags: api, token, rest, bearer, curl, python, javascript, automation, scope, rate limit, integration
related: webhooks, account-security, customers-plans
order: 110
---
Everything you can do in the panel goes through a JSON API under `/api/`. With an **API token** your scripts, CI pipelines or billing system can call it without a browser.

## Create a token

1. Open **API > Tokens** and click **New token**.
2. Give it a **name** that says where it is used, for example "deploy script".
3. Choose the **access**:
   - **Read only**: can only read (GET requests).
   - **Full**: can also create, change and delete.
4. Choose the **areas** the token may use (websites, databases, email, DNS, files, backups, apps, cron, monitoring, account) or **All areas**.
5. Optionally set an **expiry** and an **IP allow-list** (one IP or range per line, for example `203.0.113.7` or `10.0.0.0/24`).
6. Click **Create** and **copy the token now**. It looks like `ecl_12_...` and is shown only once. The panel stores only a fingerprint of it.

## Call the API

Send the token in the `Authorization` header:

```bash
curl -s -H "Authorization: Bearer $ECLAT_TOKEN" https://panel.example.com:8888/api/sites/
```

```python
import os, requests
r = requests.get("https://panel.example.com:8888/api/sites/",
                 headers={"Authorization": "Bearer " + os.environ["ECLAT_TOKEN"]}, timeout=30)
print(r.json()["data"])
```

Every response is JSON: `{"status": true, "msg": "...", "data": ...}`. On errors `status` is `false` and `msg` explains why.

| HTTP status | Meaning |
|---|---|
| 401 | Token missing, wrong, expired or revoked |
| 403 | Outside the token's scope, wrong IP, admin-only endpoint, or suspended account |
| 429 | Rate limit: 120 requests per minute per token |

**API > Reference** lists every endpoint you can use, with ready-to-copy curl, Python and JavaScript examples and a **Try it** button for GET requests.

## Good practice

- One token per script or integration, with the smallest access that works, and an expiry date.
- Store tokens in environment variables or a secret manager, never in a public Git repository.
- **Revoke** a token as soon as it is no longer needed or might have leaked. It stops working immediately.
- **API > Log** shows every call: time, token, method, path, status and IP.

## What tokens can't do

Tokens act as your account, within your plan. They can't log in, change your password or 2FA, create other tokens, or log in as a customer. Customers' tokens can't reach server administration endpoints; for those you need a token created by the administrator. Tokens of suspended accounts stop working.

See also [[webhooks]] to get notified when things happen.
