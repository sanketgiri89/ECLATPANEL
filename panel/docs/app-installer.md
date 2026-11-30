---
title: App Installer (WordPress and 40 more)
category: Apps
summary: One-click installs of WordPress, WooCommerce, Joomla, Nextcloud, Moodle, Laravel and other web apps.
tags: installer, softaculous, wordpress, woocommerce, joomla, drupal, prestashop, opencart, nextcloud, moodle, laravel, cms, shop
related: websites, databases, ssl, php
order: 60
---
The **App Installer** sets up popular web apps for you: it downloads the app, creates the database, writes the config and the right rewrite rules.

## Install an app

1. Create the website first ([[websites]]) and, ideally, turn on [[ssl|SSL]] so the app is installed with an `https://` address.
2. Open **App Installer** and pick an app, for example WordPress.
3. Choose the website and, optionally, a sub-folder (leave it empty to install at the root).
4. Fill in the admin username, password and email for the app.
5. Click **Install** and watch the log. It takes a minute or two.
6. Open the link shown when it finishes and log in to the app's admin area.

## Available apps

CMS (WordPress, Joomla, Drupal, Grav...), shops (WooCommerce, PrestaShop, OpenCart, Magento), collaboration (Nextcloud), learning (Moodle), wikis and forums (MediaWiki, phpBB, Flarum), analytics (Matomo) and frameworks (Laravel, Symfony, CodeIgniter) - 41 apps in total.

## After installing

- The **Installed apps** list shows each install with its site, folder and version.
- Keep the app up to date from its own admin area (WordPress: **Dashboard > Updates**).
- **Delete** removes the app's files and its database. Back up first.

> **Note:** installing into a folder that already has files can overwrite them. Use an empty site or sub-folder. Your plan must allow WordPress installs for WordPress-based apps.
