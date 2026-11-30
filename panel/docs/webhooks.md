---
title: Webhooks
category: Developers
summary: Get an HTTPS call when a website is created or deleted, SSL is issued, a backup finishes or someone logs in.
tags: webhook, events, hmac, signature, notify, integration, slack, zapier, n8n
related: api-tokens, monitoring
order: 111
---
A webhook sends a signed JSON message to your URL when something happens in your account.

## Add a webhook

1. Open **API > Webhooks** and click **Add webhook**.
2. Enter an **https://** URL on a public server. Private and local addresses are refused.
3. Tick the **events** you want: website created, website deleted, SSL issued, backup finished, panel login, API token created, app installed.
4. Save and **copy the signing secret**. It is shown once.
5. Click **Test** to send a `ping` event and check the **Deliveries** list.

## What you receive

```json
{"event": "site.created", "time": 1767225600, "data": {"site_id": 7, "domain": "example.com", "owner_id": 2}}
```

Headers: `X-Eclat-Event`, `X-Eclat-Delivery`, `X-Eclat-Timestamp` and `X-Eclat-Signature`.

Failed deliveries are retried twice (after 10 seconds and after 1 minute). Answer with any 2xx status to confirm.

## Verify the signature

The signature is `sha256=` followed by the HMAC-SHA256 of `<timestamp>.<raw body>` with your secret. Check it before trusting the message, and reject old timestamps:

```python
import hmac, hashlib, time

def verify(secret, headers, raw_body):
    ts = headers["X-Eclat-Timestamp"]
    if abs(time.time() - int(ts)) > 300:
        return False
    mac = hmac.new(secret.encode(), ts.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + mac, headers["X-Eclat-Signature"])
```

:::admin
Administrators receive events for resources they own, and can tick **All accounts** to also receive customers' events.
:::
