---
title: Claude Code - sign in and get started
category: Claude Code
summary: Use Anthropic's AI coding agent on your website's code with your own Claude account.
tags: claude, ai, anthropic, assistant, code, sign in, login, subscription, pro, max
related: claude-code-modes, websites, applications
order: 70
---
**Claude Code** is Anthropic's AI coding agent. In the panel it works directly on the files of one of your websites or apps: it can explain how the code works, find bugs and, if you allow it, make changes.

## What you need

- A **Claude account** with a Pro, Max, Team or Enterprise subscription. No API key is needed.
- Claude Code installed on the server. If the page says it is not installed, the server administrator installs it from the App Store.
- Your hosting plan must include Claude Code.

## Sign in

Each panel user signs in with their **own** Claude account.

1. Open **Claude Code** in the sidebar and click **Sign in with Claude**.
2. Click **Open Claude sign-in**, log in to Claude in the new tab and approve access.
3. Claude shows a code. Copy it, paste it into the panel and click **Send code**.

Your sign-in is stored on the server for your panel account only, in a place your websites can't read. Click **Sign out** on the Claude Code page to remove it.

## Your first request

1. Pick the **project** at the top: one of your websites or applications. Claude only works inside that folder.
2. Set the mode to **Plan mode** for your first questions (Claude reads and plans but changes nothing), for example:
   - "Explain how this site is structured."
   - "Why does the contact form not send email?"
3. Press **Send** and watch Claude read files and answer.

When you are happy with the plan, switch to **Ask before edits** (you accept or revert each changed file afterwards) or **Auto-accept edits** and ask it to make the change. Pick the model (Opus, Sonnet, Haiku) and effort level next to the mode. Type `@` to attach a file and paste or drop screenshots. See [[claude-code-chat]] for everything in the chat. See [[claude-code-modes]] for the difference between the modes and between chat and terminal.

You can also start Claude from a website: **Websites > Manage > Claude Code**.

> **Tip:** take a [[backups|backup]] of the site (or use [[git-deploy|Git]]) before asking for large changes, so you can go back.

:::admin
The administrator installs Claude Code from the App Store and can switch it on or off per hosting plan, and set usage policy for customers on the Claude Code page.
:::
