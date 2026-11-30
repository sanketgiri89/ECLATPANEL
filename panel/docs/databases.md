---
title: MySQL databases and phpMyAdmin
category: Databases
summary: Create MySQL/MariaDB databases and users, change passwords, import, back up and open phpMyAdmin.
tags: mysql, mariadb, database, phpmyadmin, sql, import, export, backup, user, password, remote access
related: postgres-redis, backups, app-installer
order: 50
---
## Create a database

1. Open **Databases** and click **New database** (or **Create new > Database**).
2. Enter the database name, user name and password. Customers' names start with their username and an underscore, for example `acme_shop`.
3. **Access permission**: keep **Local server only** unless an app on another server must connect.
4. Click **Create**.

Use these details in your app's config file (for WordPress: `wp-config.php`). The host is `localhost`.

## Manage a database

- **Password**: set a new password for the database user. Update your app's config afterwards.
- **Backup**: makes a compressed `.sql.gz` dump you can download. See [[backups]].
- **Import**: upload a `.sql` or `.sql.gz` file into the database.
- **phpMyAdmin**: browse tables and run SQL in the browser. It opens on port **888** of the server; log in with the database user and password.
- **Delete**: removes the database and its user. This can't be undone.

## Remote access

Choosing **Everyone (%)** lets the user connect from any IP. Only do this if you need it, use a strong password, and ask the administrator to open port 3306 for your IP only.

The number of databases (MySQL and PostgreSQL together) depends on your plan ([[resource-limits]]).
