---
title: Cron jobs (scheduled tasks)
category: Apps
summary: Run a command or script automatically every few minutes, hourly, daily or at reboot.
tags: cron, schedule, crontab, task, automatic, wp-cron, artisan schedule
related: applications, backups, troubleshooting
order: 64
---
## Add a cron job

1. Open **Cron Jobs** and click **Add cron job** (or **Create new > Cron job**).
2. Give it a name and pick a **schedule** preset, or type your own five-field schedule.
3. Enter the **command**, for example:
   - `php /www/customers/acme/example.com/artisan schedule:run` (Laravel)
   - `curl -s https://example.com/wp-cron.php > /dev/null` (WordPress)
   - `/bin/bash ~/scripts/cleanup.sh`
4. Save.

Customers' jobs run as their own user, inside their account.

## Schedule format

```
*  *  *  *  *
|  |  |  |  +-- day of week (0-7, Sunday = 0 or 7)
|  |  |  +----- month (1-12)
|  |  +-------- day of month (1-31)
|  +----------- hour (0-23)
+-------------- minute (0-59)
```

| Schedule | Meaning |
|---|---|
| `*/5 * * * *` | every 5 minutes |
| `0 * * * *` | every hour |
| `0 2 * * *` | every day at 02:00 (server time) |
| `0 3 * * 0` | every Sunday at 03:00 |
| `@reboot` | once when the server starts |

## Check that it works

- **Run now** runs the job immediately.
- **Log** shows the output of the last runs. Errors such as "command not found" mean the path is wrong; use full paths.
- **Pause / Resume** stops a job without deleting it.

Your plan sets how many cron jobs you can have ([[resource-limits]]).
