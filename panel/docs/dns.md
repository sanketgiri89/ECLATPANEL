---
title: DNS zones and records
category: Domains and DNS
summary: Point a domain at the server and manage A, CNAME, MX, TXT and other records.
tags: dns, zone, record, a, aaaa, cname, mx, txt, srv, caa, ns, nameserver, propagation, ttl
related: nameservers, websites, email-dns, ssl
order: 20
---
DNS turns your domain name into the server's address. You can keep DNS at your domain registrar or another DNS provider, or let this server host it in **DNS Zones**.

## Option 1: keep DNS where it is

At your DNS provider add an **A** record for `@` (the domain itself) and for `www` with this server's IP address. For email also add the records shown under **Email** ([[email-dns]]).

## Option 2: host DNS on this server

1. Open **DNS Zones** and click **Add zone**. Enter your domain.
2. The zone is filled from a template: A records for the domain and `www`, MX for mail, and SPF, DKIM and DMARC records.
3. At your domain registrar, change the domain's **nameservers** to the two names shown at the top of the DNS page (for example `ns1.yourhost.com` and `ns2.yourhost.com`).
4. Use **Check** on the zone to see whether the world already sees the new nameservers.

Nameserver changes can take up to 24 to 48 hours.

## Record types

| Type | Use it for | Example value |
|---|---|---|
| A | IPv4 address of a name | `203.0.113.10` |
| AAAA | IPv6 address | `2001:db8::10` |
| CNAME | Alias of another name | `example.com.` |
| MX | Mail server for the domain | `10 mail.example.com.` |
| TXT | SPF, DKIM, DMARC, site verification | `v=spf1 mx a ~all` |
| SRV | Services such as SIP or XMPP | `10 5 5060 sip.example.com.` |
| CAA | Which CAs may issue certificates | `0 issue "letsencrypt.org"` |
| NS | Delegate a sub-domain | `ns1.other-dns.com.` |

- **Name**: `@` means the domain itself; `www` means `www.example.com`.
- **TTL**: how long other servers cache the record. Lower it (for example 300) a day before moving a site, raise it again afterwards.

Every change is validated before the zone is reloaded, so a typo can't take the whole zone down.

See [[nameservers]] for running your own branded nameservers.
