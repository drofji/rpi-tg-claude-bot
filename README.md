# rpi-tg-claude-bot

Use [Claude Code](https://code.claude.com/) on a Raspberry Pi from a private
Telegram chat. The bot serves exactly one Telegram user.

## Features

- Commands only you may run can go to a term bot for your approval
  ([Commands to the term bot](#commands-to-the-term-bot))
- A message meant for other projects: Claude can offer to start sessions there
  ([Prompts for other projects](#prompts-for-other-projects))
- Projects (folders under `~/projects`: new local folder, new Git repository or
  clone) and several
  sessions per project; history, export, rename, delete; Claude compacts
  long sessions by itself.
- Sessions of all projects in one list, grouped by project.
- Reply to a message of the bot to write to its session ([Replies](#replies)).
- Just write: the message goes to the session it belongs to, or the bot asks
  ([Choosing the session](#choosing-the-session)).
- Sessions unused for 12 hours are deleted automatically (can be switched off).
- Messages are queued per session and go to Claude together when it is free; a
  limited number of sessions run in parallel.
- A roadmap per project: versions and tasks, planned with Claude and started
  only after your approval.
- Tasks are recorded, checked and closed for you; done means committed and
  pushed ([Tasks](#tasks)).
- Autopilot, off by default: approved tasks start by themselves while your
  limits allow it ([Autopilot](#autopilot)).
- A Git page per project, `.gitignore` templates and scripted tips.
- Settings for all projects or one, command rules, Git rules.
- Work settings: subagents and their models, own instructions, profiles.
- Claude's requests for permission and its questions as buttons.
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
#COMMIT_CHECK=/path/to/program   # exit code other than 0: "blocked", no commit is asked for
```

Restart after a change: `sudo systemctl restart claudebot`. All variables are
listed in [`bot/README.md`](bot/README.md).

## Commands and buttons

The buttons below the chat are a nested menu. One message carries them; it is
replaced when you move to another level, and `⬅️` / `🏠` buttons name where they
lead. `/menu` or `/start` bring the menu back if it is ever missing.

- **Main:** `🗺 Tasks`, `📁 Projects` / `🔔 Needs you`, `⛔ Stop` / `🌙 Autopilot`, `⋯ More`.
  Its text shows project, session, mode, running tasks, limits and how much
  waits for you.
- **🔔 Needs you:** open questions and requests, plans to approve, tasks to
  check or commit, kept messages, ideas, offers and interrupted sessions.
- **🗺 Tasks:** one line per project with a roadmap (open, in progress, waiting
  for approval) and a button for up to 8 of them.
- **💬 Sessions:** the 6 last used sessions, `📋 All sessions`, `➕ New`.
- **A session:** `📜 History`, `✏️ Rename` / `🗑 Delete`,
  `➕ New here`, `⛔ Stop` (and `▶️ Continue` after an interruption).
- **📁 Projects:** up to 8 projects, `➕ New project`, `📋 All projects`.
- **A project:** its 5 newest sessions, `➕ New here`, `🌿 Git`, `📄 .gitignore`,
  `⚙️ Project settings`, `🗺 Roadmap`, `💡 Tips`.
- **🎛 Settings** and **⚙️ Project settings:** the groups; a group opens as a
  page with buttons under the message, edited in place.
- **⋯ More:** `💬 Sessions`, `➕ New`, `🎛 Settings` / `⏰ Send later`,
  `🕒 Scheduled`, `📊 Usage` / `🔄 Updates`, `ℹ️ Status`, `❓ Help`. Cloning is in
  the project choice and under `➕ New project`.

Commands: `/menu`, `/projects`, `/new`, `/sessions`, `/rename`, `/history`,
`/compact`, `/delete`, `/stop`, `/status`, `/mode`, `/newproject`, `/clone`,
`/in`, `/at`, `/jobs`, `/settings`, `/style`, `/usage`, `/roadmap`, `/help`.

Settings shows one line of current values per group:
🤖 Model & style (work mode, main model, thinking effort, prompt style; by
default Opus and medium), 👥 Subagents, 📝 Working habits, 🌿 Git,
🔐 Permissions (command rules) and 🧹 Chat & sessions (auto-delete, longest task
time, Tidy chat, progress detail). Every option page explains the setting; after
a choice you return to the group with `✅ Saved`.

## Answers and screens

Screens and answers are made of short blocks (quotes) with bold labels, so that
they fit a phone. An answer starts with its status, the session title and one
line with project, time and counters. An answer of more than 900 characters or
22 lines shows its beginning; the rest is in parts that open with a tap, one per
heading. Code stays outside them, so it can be copied, and a closing question
stays visible. Shell commands arrive as monospace text that copies with a tap,
without a final newline or a leading `$`. Errors are never folded. Settings → Chat & sessions → `Long
answers` → `full` shows everything open. Claude's lists and tables are shown as
readable lines.

## Answer buttons

When an answer ends with a question, buttons below it let you reply with one
tap. Claude is asked to name the answers in a last line
`[[reply: Yes | No | Only commit]]` (2 to 6 answers of up to 40 characters);
the bot hides that line and shows the buttons. Without it, a closing yes-or-no
question gets `Yes` / `No` (also in Russian or German). Open questions and "or"
questions get none.

A tap sends the answer, with the question quoted, to the session that asked,
also if another one is active. The buttons stop counting as soon as that session
gets a new message or answer or is deleted, and none are shown while messages
are still waiting. Switch: Settings → Working habits → `Answer buttons` (on by
default, can differ per project).

## Replies

A Telegram reply to a message of the bot, or to one of your own that went to a
session, is delivered to that session: text, files, voice messages and albums.
The active session stays as it is; `→ project · title` shows where the reply
went. A reply to an open question answers it. Claude also gets the passage you
replied to (the part you selected, or the message unless it is the session's
latest answer; at most 500 characters), marked as a quotation. A reply to a
session that was deleted automatically starts a new one with short notes of the
old one; after a deletion by you there are no notes. A reply to a message the
bot does not know (it keeps the newest 500) counts as a normal message. A
pending input of the bot is not cancelled by a reply.

If the bot stops while it handles a message, it does not repeat it by itself:
after the start it offers `🔁 Send again` or `✖️ Dismiss`.

## Choosing the session

A plain message goes to the session it belongs to. The active session, which the
keyboard buttons act on, does not change; `→ project · title` shows the way.
Simple rules decide first and cost nothing: a reply, an album, the only
session, a session you have just opened, the rest of a split text, a short
follow-up. Otherwise the simplest Claude model is asked once (about 3 s). For
that your message and short notes on projects and sessions (title, last request
and answer, recognised secrets hidden) go to Claude, and the call uses your
limit. It can only choose a target; it never starts commands or approvals.

- If it is unsure, the bot asks `📍 Where does this belong?` and keeps the
  message until you choose.
- `↩️ Wrong place` moves the message: a queued one is removed from the wrong
  session, a task running for it alone is stopped. Otherwise that session has
  already worked on it and its changes stay.
- A file without a caption waits for your next words.
- If no model answers, the message goes to the active session, and the bot says
  so.

Settings → Chat & sessions → `Choosing the session` (common only):
`Simplest model (Haiku)` (default), `Sonnet` or `Off, always the active one`. If
the chosen model fails, the other one is tried. The default can be set with
`ROUTE_MODEL` (`haiku`, `sonnet`, `off`).

## Sessions

Opening a session shows its state (working, waiting for your answer, queued,
paused by a usage limit, interrupted or idle), your last message and Claude's
last answer, both shortened (`📜 History` shows more). A working task's progress
message and open questions move below it. In lists `⏳` marks a working session
and `❓` one that needs your answer.

## .gitignore

`🌿 Git` → `📄 .gitignore` shows the rules that are in the file now. Templates
matching the project come first (`💡 recommended`), marked `✅` complete, `◐`
partly or `➕` not added. A template page shows which lines are there, which are
covered by another rule and which are new; adding only appends the new ones.
`Remove these lines` removes only lines below the heading the bot wrote, and
`Remove duplicates` keeps the last copy of each repeated rule, so Git ignores
the same files. Both show the lines first and ask.

## Tidy chat

On by default (Settings → Chat & sessions → Tidy chat). It keeps the chat short:

- Old menu messages are removed: there is the message with the keyboard and at
  most one page with buttons. Tapped button texts, commands and short answers to
  the bot's own questions are removed once they worked. Short remarks replace
  each other.
- Claude's questions share one message, which ends as a short result. A decided
  permission or plan shrinks to one line. The progress message moves below it
  and shows what you chose. The answer sums up the decisions, and their
  messages are removed. A stopped or failed task keeps them.
- A queued message moves the progress message down, which lists what waits.
  When the task ends, all waiting messages are sent as one prompt (commands run
  alone; `Settings` → `Chat & sessions` → `Queued messages` → `one by one` turns
  this off). A message with the time tells which ones were taken and how many.
- Voice messages become their
  text, files sent in a row share one `Saved` message, and Git and clone jobs
  turn their waiting message into the result.

Your messages to Claude, its answers and warnings are never removed. Telegram
lets bots delete messages only for 48 hours; an older menu just loses its
buttons. Switched off, every message stays.

The active session determines the active project.

- `➕ New` asks in which project the new session should start (with only one
  project it starts at once).
- A message, file or voice message sent while no session is active is kept until
  you choose the project, then sent there. `Cancel` discards it.
- Opening a project changes nothing; only opening or creating a session does.
- `📋 All sessions` lists the sessions of all projects, grouped by project, the
  most recently used project first.

Auto-delete (on by default) removes sessions unused for 12 hours together with
their history, without a message. Running sessions and sessions with queued or
scheduled messages are kept, as are sessions of open task checks. Sessions of
finished tasks are closed and go after 12 hours in any case. After the update that added this, and after
switching it on again, nothing is deleted for 12 hours.

- `/menu`, `/projects`, `/new`, `/sessions`, `/history`, `/status`, `/mode`
- `/settings`, `/style`, `/usage`, `/help`
- `/rename Title`, `/compact`, `/delete`, `/stop`
- `/newproject Name`, `/clone URL` (without a URL the bot asks for it)
- `/in 5h Text`, `/at 18:30 Text`, `/at 24.12. 09:00 Text`, `/jobs`
  (at most 365 days ahead; without text Claude continues where it left off)

Any other text, including other slash commands, goes to Claude.

Compaction needs no button: Claude Code compacts a long session by itself, and
`/compact [words]` still does it by hand. What matters is kept outside the
session: [progress notes](#progress-notes) on roadmap tasks and, if you have
connected one, a [memory tool](#memory-tool).

## Settings

`🎛 Settings` holds the common values for all projects. A project can differ:
`📁 Projects` → project → `⚙️ Project settings`. It lists what differs from the
common settings; in its groups `📌` marks a value only this project has.
`Use the common value` and `Reset all to common` go back.

Git settings (commit and push: when asked, when work is finished or never;
message style and language; author; blocked hours) apply to projects with a Git
repository. They are added to your message when Claude does not have them yet.
Blocked hours use the system's local time and accept own input such as
`Mon-Fri 08:00-17:00`. Stricter rules of the system still apply.

## Work settings

`👥 Subagents` and `📝 Working habits` set how Claude works, for all projects or
one:

- **Subagents**: Delegate the work (default), Claude decides or None.
- **Subagent** model and effort (Sonnet, low) and **planner** model and effort
  (Opus, high). The planner values also apply to sessions that plan a roadmap
  task; there `Like the main session` means the main model and effort.
  For subagents `Like the main session` sets nothing.
- Subagents at once (2), subagents of subagents (no), plan big tasks first
  (yes), short answers for the phone (yes: Claude is asked to answer on one screen), check work before finishing (yes),
  keep READMEs current (no), [answer buttons](#answer-buttons) (yes).
- **Claude inside Claude** (`claude` run in the shell): ask (default), allow or
  deny. An own command rule for `claude *` wins.
- **Own instructions**: free text, up to 1500 characters. The common and the
  project's text are both sent.
- **Profiles**: 💸 Sparing (the defaults), ⚖️ Balanced, 🔬 Thorough, 🧍 Alone.
  The values are shown before they are set.

Claude gets these as text with the first message of a session, again after a
change or a compaction. On top of that the bot enforces by script: `None` denies
the `Agent` tool, nested subagents are refused, and a missing model or effort of
`general-purpose`, `claude`, `Explore` and `Plan` subagents is filled in (values
Claude chose stay). The number of subagents at once is **only asked of Claude**,
not enforced.

These are on by default, also after an update: Claude delegates to subagents and
asks before it runs `claude`. This changes how your limits are used; choose
`Subagents` → `None` or `Claude decides` if you prefer.

## Projects and Git

`➕ New project` creates a local folder, a folder with Git (branch `main`) or a
clone. Names may use letters, digits, spaces and `. _ -`, up to 64 characters.
A message that waits for a project can be sent to the new one.

`🌿 Git` on a project page shows branch, changes, ahead and behind, and the
remote. Without Git it offers `Add Git`. Buttons:

- `Commit all` lists the files first, warns about names that look like secrets
  and commits only if the list is still the same when you send the message.
- `Pull` (fast-forward only), `Push` (asks first), `Set remote` (`https://` or
  `git@`, never with a password or token in the URL).

Nothing is ever forced, and the bot never deletes a project. Your blocked hours
apply to `Commit all` (only with a remote) and `Push`. A commit or push setting
of "never" binds Claude only, not your own buttons. Git is run as `git` from
`PATH`; a refusal from your system is shown to you.

`📄 .gitignore` offers templates for common kinds of projects. After a preview
only missing lines are appended; nothing is removed, and a symlink is not
touched. With `Private dot files`, your `!` exceptions are repeated after `.*`.

`💡 Tips` on the project page point out missing Git, `.gitignore` lines, README
or remote, and files that look like secrets. Each can be hidden per project.
The checks are simple file name rules and can miss things.

## Roadmap

`🗺 Roadmap` (project and session pages, or `/roadmap`) keeps versions and tasks
of a project in `.claude/ROADMAP.json`. The order of the versions is the order of
work. If Git does not ignore the file, the screen warns and offers to fix
`.gitignore`; it is never changed silently.

- `➕ Add`: the first line is the title, more lines describe the task.
- `📝 Plan now`: Claude reads the code, asks what it cannot find out and saves a
  plan (goal, done when, steps). Meanwhile the session cannot edit files.
- The plan arrives as a message: `✅ Approve and start`, `✅ Approve only`,
  `✏️ Change` or `➡️ Later version`. An approval counts for exactly that plan;
  any later change of title, text or plan voids it.
- `🔓 End planning` unlocks the session without approving anything.
- A task page shows everything about a task, also of done or dropped tasks and
  closed versions, including its history.
- `☑️ Already done` on a task that is not started yet (idea, being planned or
  planned) marks it done after a second tap, for work that happened outside the
  roadmap. The bot checks neither the work nor Git. `↩️ Reopen` takes it back.
- `🗑 Delete` on a task page removes the task and its approval for good, after a
  confirmation (`✖ Drop` keeps it in the history instead). Its number is not used
  again. A session bound to the task is released; while it still has work, stop
  it first.
- When the last task of a version is done, closing is offered. Closing makes no
  tag, release or version bump; open tasks are moved first.

Claude uses the same data through a command of the bot, for example
`/usr/bin/python3 -I /path/to/bot.py --roadmap list`. It can add, plan and start
an approved task, and report it done; the bot decides whether it is (see
[Tasks](#tasks)). Approving, closing and deleting are only yours. `done`, direct
`start`, orders, ideas and verdicts work only inside a run of the bot. `start`
binds the session to the task; a session bound to another open task is refused.

A project with `.claude/issues.json` or `.claude/issues.py` has its own tracker:
the bot only shows it, runs its release check and can start a discussion.

## Progress notes

While working on a task, Claude records after each step what is done, what was
decided and what comes next (`bot.py --roadmap note ID`, text on standard
input, at most 500 characters; the last 20 are kept). Recognised passwords and
tokens are blanked out. Notes do not change the status or your approval. The task
page and `show ID` list them; a new or compacted session of the task gets them
again with the plan. The session that checks a task does not.

## Memory tool

If a connected MCP server offers both `mem_search` and `mem_save`, the bot notes
this for the project (from the next message on) and asks Claude to search it
before larger work and to save lasting decisions, pitfalls and your wishes
there. Progress and plans stay in the roadmap. Autopilot runs and task checks
are not asked. The bot writes nothing into it itself and installs nothing;
without such a server nothing changes.

## Tasks

- **Recording:** for a small, clear change Claude records your order as a task
  ("Direct order") and starts at once. Larger work is added, planned and waits
  for your approval. A title much like an open task is refused.
- **Checking:** a direct order is checked by its own session. An approved plan is
  checked by a second session that cannot edit, commit or push and reports on
  every acceptance point. A failed point goes back to the work session. After two
  verifications you decide: one more round, accept, or say what to do. A task
  that waits for commit and is reported done with changed files is checked
  again. A checking session may also not stash, reset, check out, rebase, merge
  or pull. The message about a finished task counts only the points a check
  found true, else it says who vouched for it.
- **Your check:** what only a person can judge comes to you with `✅ Correct` and
  `❌ Wrong`. After `❌`, or as a reply to that message (text, file or voice),
  what you write goes to the session and the task is in progress again. The
  approval stays.
- **Git:** done means committed and pushed; the bot asks the server itself
  (`git ls-remote`). Files that were changed before the task and are unchanged
  do not count, nor does the roadmap file. Without a repository or remote that
  part is not needed. If something is missing, one message offers
  `💾 Commit and push` (only then does the bot ask Claude to do it, and only when
  your settings and the machine's lock allow it), `Not part of it` and
  `✅ Done without it`. The bot never commits or pushes itself.
- **Closing:** the session of a finished task is closed, unless something of it
  is still open. If only answer buttons keep it open, it is closed once they are
  gone or after 12 hours without use. A reply to its messages, or any other use,
  opens it again.
  `❌ Something is wrong` on the done message restarts the work; a plain reply
  does not.
- **Ideas:** Claude may suggest up to 2 per run (for this project or this bot);
  `➕ Add` records one, `✖️ No` blocks it for 90 days.

## Autopilot

Off until you switch it on for a project (`🌙 Autopilot`, or Settings of the
project). It never works on this bot's own project. Turning it on lists the
tasks that will start.

**What starts:** an approved plan of the current version (move it to a later
version to hold it back), one unattended run at a time, only in a Git project
with a commit, with a clean tree or with exactly the uncommitted files of its
own checked work, and with no running, queued, interrupted or unfinished work
there. At most 3 tasks of a project wait for a commit. When in doubt nothing
starts, and the page says why.

**The reserve for you** (both limits must be known and under 10 minutes old):

- 5-hour window: 15 % stay free if it resets within 45 minutes, else 50 % if you
  wrote or tapped in the last 2 hours, else 30 %.
- Week: 1.2 × your usual daily use (median of 14 days; 12 % while there is less
  than 5 days of history) × days left, between 10 and 100 %.
- A run is expected to cost the 75th percentile of the last 20 runs (10 % / 2 %
  for work and 4 % / 1 % for a check until 5 are known).
- A running run is ended at 85 % of the 5-hour window or 95 % of the week, after
  2 hours, and when an update waits. It goes on later.
- One more task slot must stay free for you: with `MAX_PARALLEL=1` nothing starts.

**What an unattended run may not do:** commit, push, stash, reset, check out,
switch, restore, clean, rebase, merge, pull, cherry-pick, `sudo`, `gh`, start
another Claude or update the bot; use the term bot or offers; start or record
another task; approve anything. Every permission request and question is denied.
It sends no messages.

**Afterwards:** a second unattended session checks the task. A task not reported
done gets a second attempt, then it waits for you; three failures in a row pause
the autopilot. One summary (at most every 3 hours, 08:00-22:00) lists what is
done and what needs you. `💾 Commit and push` starts one attended run that
commits the checked tasks of a project.

**You always win:** `⛔ Stop` on its session and `⏸ Pause` work at once and last
across restarts; `▶️ Resume` goes on. `⏸ Pause` on a task page keeps that task
from starting. If you write to its session, the task becomes yours; if you work
in the same project meanwhile, nothing is built on its result. After a restart
it goes on by itself; other sessions still wait for your tap.

**Limit:** these locks are permission rules and a hook. They stop the usual
commands, not a shell script or program that does the same in another way, and
the shell runs as the bot's user, so approvals can still be forged.

## Command rules

`Permissions` → `📜 Command rules`: ✅ allow, ❓ ask or ⛔ deny a command, for all
projects or one, optionally only at certain hours. `npm *` means every `npm`
command; a tool name such as `WebFetch` works too. Deny wins over ask, ask over
allow. A project rule replaces the common rule with the same pattern, and a
project can switch a common rule off. `💡 Suggestions` adds common rules with
one tap; nothing is on by default. It also has sets, which show their rules
before `Add all` and never replace a rule you have:

- 👀 Read-only without asking: `git status`, `diff`, `log`, `show`, `ls`, `wc`
  and similar; `--output`, which writes a file, is still asked.
- 🛟 Ask before risky: `rm -r`, forced push, `git reset --hard`, `git clean`,
  `sudo`, system package installs, `chmod -R`, `dd`, `mkfs`, `shutdown`,
  `systemctl`.
- 🔒 Protect secrets: Claude may not read `.env*` files (also examples), private
  keys or `~/.ssh` with its Read tool; shell commands are not covered by this.

With hours, ✅ and ❓ rules deny the command outside the window; a ⛔ rule with
hours counts only inside it.

This is a guard rail against mistakes, **not a security boundary**: what scripts,
aliases or other programs run is not seen, and ❓ and ✅ rules do not recognise
forms such as `git -C folder ...`.

## Approvals and questions

When Claude needs permission, the bot shows the complete command or change (long
ones as a file) with `Allow once`, `Deny` and `Deny and say why`. Where Claude
suggests a rule, `Always in this project` stores exactly the rules shown. Only a
button gives permission, never a text message. `Permissions` → `Approvals` →
`deny automatically` turns the questions for permission off.

Several requests of one session come one at a time in one message, marked
`Request 2 of 3`. The next one's time limit starts when it is shown, and a tap
right after it appears is ignored. `Always` also allows waiting requests covered
by the stored rules. Stopping the task denies all of them. Without the tidy chat
each request gets its own message, still one after the other.

Claude's questions come one at a time with a button per option, `Own answer` and
`Skip`; a plain text message answers a question of the active session. A plan
can be approved to go on in Auto or asking before commands (both only for this
task), or sent back with a comment.

Without an answer a request is denied after the `Answer time limit` (default
1 h). A waiting task keeps its place among the parallel ones. `Sessions` →
`Longest task time` stops a task that works too long (waiting does not count);
queued messages still run. Background work keeps a task open and is ended after
1 h of silence, or soon if messages are queued and only shell commands are left.

## Prompts for other projects

When your message is clearly work for other projects that exist already, Claude
leaves that part alone and hands the bot one prompt per project. After the
answer the bot shows them. **Nothing starts until you tap.**

- `▶️ name` starts a new session in that project, `▶️ Start all` all open ones.
  Your active session does not change; `↪️ Open` switches to the new one.
- `👁 Read` shows the whole prompt exactly as it will be sent.
- `💬 Do it here` gives the prompts back to the session that asked, `✖️ Dismiss`
  drops them.
- A stopped task or one that hit the usage limit offers nothing. Offers stay
  usable after new messages and restarts; the newest 10 are kept.

Without a session, projects your message names are listed first (marked 🎯) when
the bot asks where to start. With 2 to 5 of them one button sends the message to
a new session in each.

Setting: Settings -> Chat & sessions -> `Prompts for other projects` (`on` by
default, per project). It controls Claude's offers only.

## Commands to the term bot

Commands only you may run (`sudo`, system changes) can also be sent to a separate
terminal bot, where you approve them. It needs a term bot on the same machine
that offers the approval socket, with intake switched on. Without one, nothing
changes.

- Setting: Settings -> Permissions -> `Commands to term bot` (`on` by default, per
  project). Your choice is kept while the term bot is away; the page says if it
  is not found or its intake is off.
- Claude writes the commands in the chat as always and submits one request with
  the whole series. The bot adds whether it was sent, and appends commands that
  are missing from the answer. Claude cannot approve anything.
- When the request is done, failed, rejected or expired, the result goes into the
  same session and Claude continues. After three results in a row, or a rejected,
  expired or unclear one, Claude can submit again only after you write. One open
  request per session.
- Refused: more than 10 commands, more than 32 KB, control or invisible
  characters, apparent passwords or tokens, commands your Git rules block, and
  requests while a roadmap task is being planned. The secret filter is best
  effort.
- Same-user caveat: processes of the bot's user (also Claude's shell) can read
  the key of a run. The worst case is a request assigned to the wrong session,
  never an approval.

Protocol (v1): Unix socket `/run/termbot-approval.sock`, one JSON line per
connection in each direction, at most 32 KB per request.

```
{"v":1,"op":"hello"}                  -> {"ok":true,"v":1,"enabled":true}
{"v":1,"op":"submit","project":"...","reason":"...","description":"...","commands":["..."]}
                                      -> {"ok":true,"id":"..."}
{"v":1,"op":"status","id":"..."}      -> {"ok":true,"state":"pending","exit_codes":[]}
{"v":1,"op":"cancel","id":"..."}      -> {"ok":true}     (only while pending)
error                                 -> {"ok":false,"error":"unavailable"}
```

States: `pending`, `running`, `done`, `failed`, `rejected`, `expired`. Errors:
`bad_request`, `disabled`, `too_many`, `not_found`, `unavailable`. Limits:
project 100, reason 200, description 1000 characters, 10 commands of 2000.

## Statistics and self-review

`📊 Usage` → `📈 Statistics` shows the last 7 or 30 days: runs (share that ended
well, median time, denials), tasks (passed at the first check, reported wrong),
the choice of the session (by rule, by model, asked, wrong place) and the
autopilot (done, stuck, points of the 5-hour window per task). A group with
fewer than 10 samples says `too few`. Only a model's choice has a
`↩️ Wrong place` button, so the rules' count stays 0.

`Weekly self-review` (Settings → Chat & sessions, common, off by default) makes
one short Sonnet call without tools at most once a week, after 30 new runs, when
the limits allow it and the autopilot has nothing to start. It reads only the
numbers of the statistics, no texts or names, and may offer at most 2 ideas for
the bot; this needs the bot's own repository as a project
(`rpi-tg-claude-bot`). Nothing is added or started without your tap. A session
working on a task that came from an idea cannot suggest further ideas for the
bot.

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
- The planning lock of the roadmap stops Claude's editing tools in every work
  mode, not the shell or other tools (for example MCP servers) that can write:
  there you rely on the permission questions and your rules. Claude runs as the
  same user as the bot, so a shell command could forge the roadmap, an approval
  or the environment. The bot checks its own approvals and marks a task that is
  in progress without one as "started without your approval". The same holds for
  task checks: the shell runs as the bot's user, so forged files stay possible.
  The bot removes the accidental path, not a malicious one.
- In Auto mode, instructions hidden in files or web pages may mislead Claude.
- Messages and files pass through Telegram's servers.
- The state folder keeps short notes of sessions (first and last request, last
  answer, with recognised secrets hidden) and unhandled messages as received,
  including those waiting for your choice of a session.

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
