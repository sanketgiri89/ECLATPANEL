---
title: The eclat command-line tool
category: Server administration
summary: Manage the panel from SSH - show the login URL, reset the password, turn off 2FA, change the port, restart.
tags: cli, eclat, ssh, command, reset password, 2fa-off, port, restart, log, info
related: install-update, troubleshooting, security
admin: true
order: 101
---
Log in to the server with SSH as root (or use `sudo`) and run `eclat` followed by a command.

| Command | What it does |
|---|---|
| `eclat info` | Show the panel URL with the security entrance, and the admin username |
| `eclat reset` | Set a new random admin password and print it |
| `eclat reset MyNewPass123` | Set a specific admin password |
| `eclat 2fa-off` | Turn off two-factor login for the admin (lost phone) |
| `eclat port 9999` | Move the panel to another port, open it in UFW and restart |
| `eclat restart` | Restart the panel |
| `eclat stop` / `eclat start` | Stop or start the panel |
| `eclat status` | Show whether the panel service is running |
| `eclat log` | Show the last 100 lines of the panel's log |

## Examples

Forgot the admin password and the entrance URL:

```bash
eclat info
eclat reset
```

The panel does not respond:

```bash
eclat status
eclat log
eclat restart
```

> **Note:** after `eclat port`, also open the new port in your VPS provider's cloud firewall if it has one.

The panel runs as the systemd service `eclatpanel`, so `systemctl` and `journalctl -u eclatpanel` work too.
