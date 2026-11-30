---
title: Claude Code - chat, review and commands
category: Claude Code
summary: Chats, models, effort, permission modes, @files, images, reviewing changes and slash commands.
tags: claude, chat, model, opus, sonnet, haiku, effort, thinking, plan mode, review, diff, revert, accept, images, screenshot, slash commands, init, compact
related: claude-code, claude-code-modes, backups
order: 72
---
The **Chat** tab works like the Claude Code desktop app. Every message runs the real Claude Code on the server, in the project folder you picked, with your own Claude account.

## Chats

- The list on the left holds your chats for the selected project. On a tablet or phone, tap the panel icon at the top left to open it.
- **New chat** starts a fresh conversation. Every message in a chat continues the same Claude session, so Claude remembers what you discussed.
- Use the menu (three lines) at the top right of a chat to **rename**, **export as Markdown**, see the **cost and tokens**, or **delete** it. Deleting a chat never changes your files.

## The message box

| Control | What it does |
|---|---|
| Picture button, paste or drag and drop | Attach up to 5 images (PNG, JPEG, GIF, WebP, 5 MB each), for example a screenshot of a broken page. Images are deleted from the server when Claude has finished. |
| `@` button or typing `@` | Pick a file or folder of the project. It is shown as a chip and Claude reads it. |
| Options button | Attach the site's error logs, let Claude run commands (if your plan allows it), quick actions. |
| Mode | See below. |
| Model | **Opus** (smartest), **Sonnet** (balanced), **Haiku** (fastest), or the default of your Claude account. |
| Effort | How long Claude thinks before answering: Low, Medium, High, Max, or Auto. Higher effort is slower and uses more of your Claude usage. |

Press **Enter** to send and **Shift+Enter** for a new line (on phones use the send button). While Claude works, the send button becomes **Stop**.

## Permission modes

- **Ask before edits** (default). Claude Code in the panel can't pause in the middle of a run to ask you, so instead the panel saves a restore point, lets Claude make its edits, and then shows a **Changes** card: look at the diff of each file and press **Accept all**, **Revert all**, or **Revert** on single files. Until you decide, the chat shows "to review".
- **Auto-accept edits**. Claude edits files directly. The changes are listed and can still be reverted.
- **Plan mode**. Read only: Claude explores, explains and plans, but changes nothing.
- **Bypass permissions**. Only for the server administrator and only when the Claude Code policy allows it. Every tool is allowed except the always-blocked commands; the sandbox still applies.

## Review

Press **Review** (or type `/review`) to let Claude review the changes made in this chat, read only. If nothing was changed it reviews the whole project. Findings come grouped as Critical, Warnings and Suggestions with the file, line and fix. Add text after `/review` to focus it, for example `/review the login form`.

## Slash commands

| Command | What it does |
|---|---|
| `/review [focus]` | Code review (read only) |
| `/init` | Claude writes or improves `CLAUDE.md`, the project notes it reads in every chat |
| `/compact [focus]` | Summarizes the chat and continues in a new chat that starts with that summary |
| `/clear` | Starts a new chat |
| `/model opus` | Switches the model (`opus`, `sonnet`, `haiku`, `default`) |
| `/effort high` | Sets the effort (`low`, `medium`, `high`, `max`, `auto`) |
| `/cost` | Shows turns, tokens, time and the cost Claude Code reports for this chat |
| `/help` | Lists the commands |

## Limits and safety

- Your hosting plan may limit the number of Claude requests per day; the counter is at the top of the page.
- Claude only works inside the selected project. Passwords files such as `.env` and `wp-config.php` are hidden from Claude when your provider turns that on.
- The cost shown is what Claude Code reports. With a Claude subscription it counts against your plan's usage limits rather than being billed.
