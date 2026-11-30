---
title: Claude Code - chat vs terminal, ask vs edit
category: Claude Code
summary: Choose between chat and the full terminal, and between read-only answers and letting Claude edit files.
tags: claude, chat, terminal, ask, edit, read only, permissions, commands, bash, history, session
related: claude-code, backups, git-deploy
order: 71
---
## Chat or terminal?

| | Chat | Terminal |
|---|---|---|
| What it is | A chat in the panel. Claude's steps (files read, edits made) appear as cards | The complete interactive Claude Code in a browser terminal |
| Best for | Most tasks, and phones | Power users who know Claude Code's commands and shortcuts |
| Follow-ups | Each message continues the same conversation until you click **New chat** | Like using Claude Code on your own computer |
| History | Saved under **History**; reopen and continue any chat | Not saved in the panel |

## Ask only vs Edit files (chat)

- **Ask only**: Claude reads your code and answers, explains or plans, but **changes nothing**. Safe for exploring.
- **Edit files**: Claude may create and edit files in the project folder. Use it once you know what you want changed.
- **Let Claude run commands** (shown in Edit mode, if your plan allows it): Claude may also run shell commands in the project, for example `npm run build` or tests. Commands run as your own user, inside your account, never as root.

A good routine: ask first ("how would you add a dark mode?"), then switch to Edit files ("do it").

## Writing good requests

- Say **what** and **where**: "On the contact page, make the submit button full-width on phones."
- Paste the exact **error message** from the site's error log.
- Ask for small steps and check the site after each one.

## Limits and safety

- Claude only sees the project folder you picked, and runs as your Linux user, so it can't touch other accounts.
- Usage counts against your own Claude subscription. Your provider may also set a daily request limit, shown on the Claude Code page.
- Changes are real files on your live site. Keep a [[backups|backup]] or use [[git-deploy|Git]] so you can undo.
