---
title: Uptime monitoring and alerts
category: Websites
summary: Check that your websites are up, see response times and SSL expiry, and get alerts.
tags: monitor, uptime, downtime, response time, ssl expiry, alert, email, webhook, cpu, ram, disk
related: websites, ssl, webhooks
order: 15
---
## Add an uptime check

1. Open **Monitoring** and click **Add check**.
2. Enter the URL, for example `https://example.com/`, and how often to check it.
3. Save. The panel requests the page regularly and records whether it answered and how fast.

The list shows **uptime %**, the latest **response time**, a bar of recent results and the days left until the **SSL certificate** expires. Click a check to see its history.

## When a site is down

- Open the site in a browser and read the error. A **502** usually means the app behind the site is stopped ([[applications]]); a **500** is an error in the site's code (see the site's error log).
- Check that the domain still points to this server ([[dns]]).

:::admin
## Server alerts (administrator)

Under **Monitoring > Alerts** set limits for CPU, memory, disk and load. When a limit is exceeded you get an email or a webhook call, and the event appears in the panel log. Use **Send test** to check the delivery.
:::
