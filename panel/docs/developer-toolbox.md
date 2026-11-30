---
title: Network tools, utilities and request inspector
category: Developers
summary: DNS, propagation, WHOIS, SSL chain, HTTP redirects, port checks, ping and traceroute, plus browser utilities and a webhook inspector.
tags: dns, whois, ssl, certificate, http headers, redirect, port, ping, traceroute, propagation, json, yaml, base64, jwt, regex, cron, chmod, webhook
related: developer-deploy, developer-site-tools, dns, ssl
order: 22
---
Open **Developer tools** in the menu (section *Software*).

## Network tools

These run **from this server**, so they show what the server sees:

| Tool | What you get |
| --- | --- |
| DNS lookup | A, AAAA, CNAME, MX, TXT, NS, SOA, CAA, SRV, PTR, DS, DNSKEY, HTTPS or ANY, with TTLs |
| Propagation | the same record from 10 public resolvers (Google, Cloudflare, Quad9, OpenDNS ...) and whether they agree |
| WHOIS | registrar, dates, name servers and the raw record (domains and IP addresses) |
| SSL certificate | trust result, protocol, cipher, the full chain with expiry days and names |
| HTTP headers | every redirect hop with status, timing and headers, plus a security headers check |
| Port check | open / closed / filtered for up to 10 ports |
| Ping, Traceroute | latency, loss and the network path |

Input is strictly validated, lookups are rate limited (20 per minute per account), commands never go through a shell and run as an unprivileged user. Customers cannot probe private or internal addresses.

## Utilities

Run entirely in your browser (nothing is sent to the server): JSON formatter / validator, YAML to JSON and back, Base64, URL encode / parse, JWT decoder, MD5 / SHA-1 / SHA-256, UUID, password generator, regex tester with highlights and groups, cron expression explainer with the next run times, chmod calculator, timestamp converter, diff checker, htpasswd generator (APR1) and color converter.

## Request inspector

**New inspector URL** creates a unique, unguessable address like `https://panel.example.com/hook/<token>`. Point a webhook (Stripe, GitHub, a form, your own code) at it, or any sub-path of it. Every request appears live with method, path, query, headers, client IP and body (JSON is pretty printed, forms are decoded).

- The URL answers with the status you chose (200 by default), so you can also test retries.
- The last 100 requests are kept, bodies up to 64 KB. Up to 10 inspector URLs per account.
- Delete the URL when you are done; anyone who knows it can send requests to it.
