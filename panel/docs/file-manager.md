---
title: File manager
category: Files
summary: Browse, edit, upload, download, zip and extract files and change permissions in the browser.
tags: files, upload, download, edit, zip, unzip, extract, tar, chmod, permissions, rename, copy
related: ftp, websites, backups
order: 41
---
Open **File Manager** to work with the files of your websites without any extra program.

## Everyday tasks

- **Open a folder**: click it. Use the path bar at the top to go back up.
- **Upload**: click **Upload** and choose files, or drag them onto the page. Large sites are faster to upload as one `.zip` that you then extract.
- **Edit**: click a text file (HTML, CSS, PHP, `.env`...) to open the editor. Press **Ctrl S** to save.
- **New file / New folder**: buttons in the toolbar.
- **Rename, copy, cut, paste, delete**: select files with the checkboxes and use the toolbar.
- **Download**: select a file and click **Download**. Compress a folder to `.zip` first to download it in one go.
- **Compress / Extract**: make a `.zip` from the selection, or extract `.zip`, `.tar.gz` and `.tar` archives.

## Permissions

Use **Permissions** to change the mode (for example `644` for files and `755` for folders). Avoid `777`: it lets any process on the server change your files.

## Where are my files?

Customers see only their own account folder. Each website is a sub-folder named after its domain, for example `/example.com`. The administrator can browse the whole server.

> **Warning:** deleted files can't be recovered from the trash. Make a [[backups|backup]] before large changes.
