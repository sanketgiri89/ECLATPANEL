---
title: Backups and restore
category: Backups
summary: Back up websites and databases, download copies, restore with one click and schedule automatic backups.
tags: backup, restore, download, schedule, automatic, retention, tar.gz, sql.gz
related: websites, databases, file-manager
order: 80
---
## Back up now

- **A website**: open **Websites > Manage > Backups** and click **Back up now**. The whole site folder is saved as a `.tar.gz` file.
- **A database**: on the **Databases** page click **Backup** next to the database. It is saved as a compressed `.sql.gz` dump.

## See, download and delete backups

Open **Backups** in the sidebar. You see every backup of your websites and databases with its date and size.

- **Download** keeps a copy on your own computer. Keep at least one copy outside the server: a backup on the same server does not help if the server is lost.
- **Delete** removes old copies to free disk space (backups count towards your disk usage).

## Restore

1. Open **Backups** and click **Restore** next to the copy you want.
2. Confirm. The website files (or database) are replaced with the content of the backup.

The website or database must still exist. If you deleted it, create it again with the same name first, then restore.

> **Warning:** restoring overwrites the current files or data. If unsure, back up the current state first.

:::admin
## Automatic backups (administrator)

1. Open **Backups > Schedule**.
2. Turn it on, choose **daily** or **weekly**, the time, and what to include (websites, databases).
3. Set **Keep the last N copies**; older copies are deleted automatically.
4. **Run now** starts a full backup immediately.

Backups are stored in `/www/backup` on the server. Copy them off the server regularly (for example with rsync or an object-storage tool).
:::
