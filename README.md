# rpi-tg-claude-bot

Use [Claude Code](https://code.claude.com/) on a Raspberry Pi from a private
Telegram chat. The bot serves exactly one Telegram user.

## Features

- Projects (folders under `~/projects`, add with `/clone URL`) and several
  sessions per project; history, export, rename, compact, delete.
- Sessions of all projects in one list, grouped by project.
- Sessions unused for 12 hours are deleted automatically (can be switched off).
- Messages are queued per session; a limited number of sessions run in parallel.
- Work modes: Auto, Edit files only, Plan only. Stop at any time.
- Live progress while Claude works, and the list of steps afterwards.
- Prompt styles, built in or your own.
- 5-hour and weekly usage with the time until reset.
- Scheduled messages ("Send later", `/in`, `/at`); after a usage limit the task
  continues by itself once the limit resets.
- File uploads; optional local transcription of voice messages ([`voice/`](voice)).
- Survives network loss and restarts: undelivered answers are sent later,
  interrupted tasks get a "Continue" button.
- Updates from the chat or the command line, with automatic rollback.

## Requirements

- Raspberry Pi OS or Debian with systemd, `git`, `setpriv` (util-linux).
- Python 3.11 or newer: `python3 --version`. The bot needs no packages;
  only the optional voice feature does.
- The Claude Code CLI, installed for the user `claudebot` and logged in with
  **your own** account.

You are responsible for following Anthropic's terms for your account. Do not
share your account or give others access through this bot.

## Create the Telegram bot

1. In Telegram, open `@BotFather`, send `/newbot` and follow the steps.
2. Keep the token secret. The installer asks for it without showing it.
3. Find your numeric user ID, for example by asking `@userinfobot` (a third
   party bot). The installer asks for it.
4. Send your new bot `/start` once it is installed.

## Install

As a user with sudo. The clone must belong to root, so use `/root`:

```sh
sudo git clone https://github.com/drofji/rpi-tg-claude-bot /root/claude
sudo sh /root/claude/install.sh
```

The script runs as root: read it first. It can be run again safely. It creates
the user `claudebot` if needed, stores token and settings in `/etc/claudebot`,
installs the service and the updater, and restarts the bot once no Claude task
is running.

Then install Claude Code for that user and log in:

```sh
sudo -u claudebot -i
# install Claude Code as described at https://code.claude.com/docs, then:
claude        # log in, then exit
```

## Configuration

`/etc/claudebot/config.env` (root, mode 0600), see
[`config.env.example`](config.env.example):

```sh
ALLOWED_USER=123456789
#MAX_PARALLEL=3
#VOICE_LANGUAGES=ru,de,en
#COMMIT_CHECK=/path/to/program   # exit code other than 0: Status shows "blocked"
```

Restart after a change: `sudo systemctl restart claudebot`. All variables are
listed in [`bot/README.md`](bot/README.md).

## Commands and buttons

Keyboard: `📁 Projects`, `💬 Sessions`, `➕ New` / `🎛 Settings`, `📊 Usage`,
`⛔ Stop` / `☰ Menu`.

Menu: Stop buttons for running tasks, Projects, Sessions, New session, History,
Prompt style, Work mode, Send later, Scheduled, and under More: Compact, Delete
session, Clone project, Updates, Usage, Status.
Settings: Work mode, Prompt style, Progress detail, Auto-delete after 12 h.

The active session determines the active project.

- `➕ New` asks in which project the new session should start (with only one
  project it starts at once).
- A message, file or voice message sent while no session is active is kept until
  you choose the project, then sent there. `Cancel` discards it.
- `📁 Projects` lists the projects, most recently used first. Tapping one shows
  its sessions and `➕ New session here`; looking changes nothing.
- `💬 Sessions` lists the sessions of all projects, grouped by project, the most
  recently used project first. Tap a session to continue it.

Auto-delete (on by default) removes sessions unused for 12 hours together with
their history, without a message. Running sessions and sessions with queued or
scheduled messages are kept. After the update that added this, and after
switching it on again, nothing is deleted for 12 hours.

- `/menu`, `/projects`, `/new`, `/sessions`, `/history`, `/status`, `/mode`
- `/settings`, `/style`, `/usage`, `/help`
- `/rename Title`, `/compact`, `/delete`, `/stop`
- `/clone URL`
- `/in 5h Text`, `/at 18:30 Text`, `/at 24.12. 09:00 Text`, `/jobs`
  (at most 365 days ahead; without text Claude continues where it left off)

Any other text, including other slash commands, goes to Claude.

## Usage limits

`📊 Usage` shows both windows with a bar, the reset time and the age of the
data. A short form appears below answers, while Claude works, and in Menu and
Status:

```
🟢 5h 26% · 3 h 10 min left | week 8% · 3 d 8 h left
```

🟡 from 80 %, 🔴 from 95 %, with one warning each per window. The numbers come
from Claude Code while it works; when they are old, the bot asks
`claude -p /usage`, which does not count against the limits.

## Progress

The progress message shows the current step, the last finished steps (✓/✗), the
task list, the number of changed files, commands and agents, running subagents
and queued messages. Its `🔎` button switches between Normal, Detailed and
Compact. Passwords and tokens that are easy to recognise are blanked out; do not
rely on that. `🧾 Steps` below an answer lists all steps (last 20 runs, until the
bot restarts).

## Prompt styles

A style is a short instruction added to the end of each message you send:
Standard (nothing), ✨ Improve, 🔍 Thorough, ⚡ Brief, ❓ Ask first. It is
independent of the work mode and is not added to slash commands, "Continue" or
"Retry". You never see it in titles or history.

Own styles (up to 20): `/style` → `➕ Add style`, send a name, then the text.
For example, name `Teacher`, text `Explain each change in two plain sentences.`
The `✏️` button next to a style shows, renames, edits or deletes it.

## Updates

In the chat: Menu → More → Updates shows version, commit and changed files, with
Install, Skip and View changes. On the Pi:

```sh
claudebot-update status
claudebot-update check
claudebot-update update
```

The update installs exactly the reviewed commit, waits until no task is running,
and goes back to the previous version if the new one does not start.

Changes to system files (`system/`, `install.sh`) are never installed by an
update. Review them, then:

```sh
sudo git -C /root/claude pull
sudo sh /root/claude/install.sh
```

## Way back

```sh
sudo claudebot-update rollback   # previous version
sudo claudebot-update legacy     # the service that existed before the first install
```

## Security

- Only `ALLOWED_USER` in a private chat is served, for messages and buttons.
  Whoever controls your Telegram account controls the bot: enable two-step
  verification.
- Claude runs commands on your Pi as the user `claudebot`. Do not give that user
  sudo, and keep nothing in its reach that Claude must not see.
- The service is sandboxed (read-only system, no new privileges, memory limit).

Remaining risks:

- Claude runs as the same user as the bot, so it can read the bot token and the
  bot's state. Use a separate token for every bot.
- Any process of `claudebot`, including Claude, can ask the updater to install
  the pending commit of this repository's `main`. It cannot choose other code.
  Whoever can push to that branch can change the bot.
- In Auto mode, instructions hidden in files or web pages may mislead Claude.
- Messages and files pass through Telegram's servers.

Details of the units and the updater: [`system/README.md`](system/README.md).

## Development

- [`bot/`](bot): the bot
- [`voice/`](voice): optional speech recognition
- [`system/`](system): service, updater
- [`tests/`](tests): tests, without root, Telegram or Claude

```sh
python3 -m unittest discover -s tests
```

The bot is English only.
