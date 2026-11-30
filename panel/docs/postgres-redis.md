---
title: PostgreSQL and Redis
category: Databases
summary: Create PostgreSQL databases and users, and tune the Redis cache.
tags: postgresql, postgres, psql, redis, cache, eviction, flush
related: databases, applications
order: 51
---
## PostgreSQL

1. Open **PostgreSQL & Redis** and choose the PostgreSQL tab.
2. Click **New database**, enter a name, user and password, and create it.
3. Connect from your app with host `localhost`, port `5432`, and the user and password you set.

You can change the password, back up (with download) and delete databases from the same list. PostgreSQL databases count towards the same database limit as MySQL.

## Redis

Redis is a fast in-memory cache used by WordPress cache plugins, Laravel queues, Node.js and Python apps. Connect to `127.0.0.1:6379` (with the password, if one is set).

:::admin
## Redis settings (administrator)

- **Max memory** and **eviction policy** (`allkeys-lru` is a good default for a cache).
- **Password**: set one if more than one customer uses Redis. Every app then needs it.
- **Flush** empties the cache. Apps rebuild it automatically, but the site may be slow for a moment.

PostgreSQL and Redis are installed from the App Store.
:::
