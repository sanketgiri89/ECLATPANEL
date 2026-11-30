---
title: Your own nameservers and glue records
category: Domains and DNS
summary: Run branded nameservers such as ns1.yourhost.com, register glue records and open port 53.
tags: nameserver, ns1, ns2, glue, child nameserver, host record, bind, port 53, registrar
related: dns, troubleshooting
admin: true
order: 21
---
By default each zone uses `ns1.<domain>` and `ns2.<domain>`. Hosting companies usually use one shared pair instead, such as `ns1.yourhost.com` and `ns2.yourhost.com`, that all customers point their domains to.

## Set up shared nameservers

1. **Register glue records** at the registrar of `yourhost.com`. The menu is called *glue records*, *child nameservers*, *host records* or *register nameserver*. Create `ns1.yourhost.com` and `ns2.yourhost.com` with this server's IP address. A second IP (or second server) for `ns2` is recommended.
2. In **DNS Zones**, add a zone for `yourhost.com` and make sure it has A records for `ns1` and `ns2`.
3. Open **DNS Zones > Settings**, enter `ns1.yourhost.com` and `ns2.yourhost.com` and the server IP, then save. The panel rebuilds every zone with the new NS records.
4. Open port **53, TCP and UDP**, in the server firewall (Security page) and in your VPS provider's cloud firewall.
5. Customers now set their domains' nameservers to `ns1.yourhost.com` and `ns2.yourhost.com`.

## Why glue records?

`ns1.yourhost.com` lives inside the zone it serves. Without glue, resolvers would need to ask `ns1.yourhost.com` where `ns1.yourhost.com` is. The glue record stored at the registry breaks that loop.

## Check it

- Use **Check** on a zone: it compares the public nameservers with the expected ones.
- From any computer: `dig NS example.com +short` and `dig @ns1.yourhost.com example.com A`.

Zones are served by BIND9. Zone files are rebuilt with a new serial on every change and validated with `named-checkzone`. Use **Rebuild** in the DNS settings if you edited files by hand.
