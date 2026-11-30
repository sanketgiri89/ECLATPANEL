---
title: PHP versions and settings
category: Websites
summary: Choose the PHP version per website and change PHP limits such as upload size and memory.
tags: php, version, 8.3, 8.4, 7.4, fpm, extension, php.ini, upload_max_filesize, memory_limit, opcache
related: websites, app-installer, troubleshooting
order: 13
---
Each website can use its own PHP version, from 7.4 to 8.4, side by side.

## Change a site's PHP version

1. Open **Websites > Manage > Runtime**.
2. Pick the PHP version and click **Save**.
3. Test the site. Older apps may need an older version; new apps usually want 8.2 or newer.

Only versions installed on the server are listed.

## Common PHP limits

| Setting | What it does |
|---|---|
| `upload_max_filesize` / `post_max_size` | Largest file you can upload through your app |
| `memory_limit` | Memory one PHP request may use |
| `max_execution_time` | Seconds a request may run |

Customers' PHP runs in a separate pool as their own user, locked to their account folder, and functions such as `exec` and `shell_exec` are turned off for safety. The number of PHP workers comes from your plan ([[resource-limits]]).

:::admin
## PHP Manager (administrator)

- **PHP Manager** in the sidebar installs or removes PHP versions and extensions (`gd`, `imagick`, `intl`, `redis`...), sets the default command-line version and tunes each FPM pool.
- **Services > PHP settings** edits the common `php.ini` limits above for a version.
- New PHP versions come from the App Store as well.
:::
