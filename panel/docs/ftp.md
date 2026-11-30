---
title: FTP, FTPS and SFTP access
category: Files
summary: Create FTP accounts locked to one folder and connect with FileZilla using encrypted FTPS.
tags: ftp, ftps, sftp, filezilla, upload, developer, port 21, passive
related: file-manager, websites, troubleshooting
order: 40
---
FTP accounts let you (or a developer) upload files with a program such as **FileZilla** or **WinSCP**. Each account is locked inside one folder.

## Create an FTP account

1. Open **FTP Accounts** and click **Create FTP account** (or **Create new > FTP account**).
2. Choose a username and keep the generated password (or type your own).
3. Pick the **folder**: one website's folder, or your whole account folder.
4. Click **Create account**.

Give a developer an account for just the website they work on, and delete it when the job is done.

## Connect with FileZilla

| Setting | Value |
|---|---|
| Host | the server host name or IP (shown on the FTP page) |
| Port | **21** |
| Protocol | FTP, with **Require explicit FTP over TLS** (FTPS) |
| Logon type | Normal, with the FTP username and password |

Always choose **explicit FTP over TLS**: plain FTP sends the password unencrypted. Accept the certificate the first time FileZilla asks.

## SFTP

SFTP is a different protocol that runs over SSH (port 22). Hosting accounts use FTP/FTPS, which gives the same result. The server administrator can use SFTP with the server's SSH login.

## Problems connecting

- **Connection timed out after login / directory listing failed**: the passive FTP ports are blocked. The administrator must open them in the server firewall and any cloud firewall.
- **Login incorrect**: check the username, or set a new password with **Password** on the FTP page.
- **Permission denied on upload**: you are outside the folder the account is locked to, or the file belongs to another user.

Your plan sets how many FTP accounts you can create ([[resource-limits]]).
