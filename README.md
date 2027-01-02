# rpi-tg-claude-bot

Use [Claude Code](https://code.claude.com/) on a Raspberry Pi from a private
Telegram chat. The bot serves exactly one Telegram user.

## Features

- Just write: the message goes to the chat it belongs to, or the bot asks
  ([Choosing the chat](#choosing-the-chat)).
- Four fixed buttons and one menu; sound only for answers, questions and errors.
- Answers start with Claude's text; steps, files and limits are under `Details`.
- Projects (folders under `~/projects`: new local folder, new Git repository or
  clone) and several [chats](#chats) per project; history, export, rename,
  delete; Claude compacts long chats by itself.
- Reply to a message of the bot to write to its chat ([Replies](#replies)).
- A chat with an unfinished task goes on by itself
  ([Going on by itself](#going-on-by-itself)).
- Finished and solved chats leave the list by themselves and are deleted 12
  hours later (can be switched off).
- Say `Take #12 into work` and that chat has the task ([Task list](#task-list)).
- Long work shows the step it is at, and says when it takes longer than planned
  or usual ([Progress](#progress)).
- Write while a chat is busy: wait, answer now or pass it on at once
  ([Writing while it works](#writing-while-it-works)).
- Messages are queued per chat and go to Claude together when it is free; a
  limited number of chats run in parallel, fewer near a usage limit
  ([Fewer chats near a limit](#fewer-chats-near-a-limit)).
- Tasks per project in versions, planned with Claude and started only after your
  approval.
- Tasks are recorded, checked and closed for you; done means committed and
  pushed ([Checking tasks](#checking-tasks)).
- One commit question per project; a tap in blocked hours is remembered
  ([Committing](#committing)).
- Autopilot, off by default: approved tasks start by themselves while your
  limits allow it ([Autopilot](#autopilot)).
- For who changes the bot itself, one switch
  ([Developing the bot](#developing-the-bot)).
- A Git page per project, `.gitignore` templates and scripted tips.
- Settings for all projects or one, command rules, Git rules.
- Work settings: helpers and their models, own instructions, profiles.
- Claude's requests for permission and its questions as buttons.
- A message meant for other projects: Claude can offer to start chats there
  ([Messages for other projects](#messages-for-other-projects)).
- Commands only you may run can go to a term bot for your approval
  ([Commands to the term bot](#commands-to-the-term-bot)).
- Work modes: Auto, Edit files only, Plan only. Stop at any time.
- The work message shows whether Claude is still alive; a chat without a signal
  is restarted, at most twice, or you are only told ([Progress](#progress)).
- Prompt styles, built in or your own.
- 5-hour and weekly usage with the time until reset.
- Messages for later (`Later`, `/in`, `/at`); near or at a usage limit messages
  wait and go on by themselves 20 minutes after the reset.
- File uploads; optional local transcription of voice messages ([`voice/`](voice)).
- Survives network loss and restarts: undelivered answers are sent later,
  interrupted chats get a "Continue" button.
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

## Containers (optional)

Claude can run in a container. Then it no longer reaches the bot's token and state.

What runs where:

- The bot runs on the Pi, as before.
- Claude, its programs and your projects are in the container `claudebot-claude`.
  Its home `/home/claudebot` is the folder `/var/lib/claudebot-home` on the Pi.
- The knowledge service is in the container `claudebot-kb`, without network.

You need Docker 26 or newer, memory control and enough free space. The only other
container that may exist is Home Assistant (with Docker's user mapping already on,
others are left alone). The three commands:

```sh
sudo sh /root/claude/install.sh check
sudo sh /root/claude/install.sh docker
sudo sh /root/claude/install.sh nodocker
```

- `check` only reads. If memory control is off, type
  `sudo sh /root/claude/install.sh memory` and then `sudo reboot`.
- `docker` switches containers on. It builds the images first, then stops the bot
  and copies its home. If anything fails, everything goes back.
- `nodocker` goes back. What was made in the container is copied home. What was on
  the Pi before moves to `/home/claudebot/before-nodocker-*`, also names you deleted
  in the container. The moved Home Assistant container stays stopped, hidden in
  Docker's other data folder. The old one runs again.
- If the last step of `docker` fails, it goes back by itself. If even that fails
  early, the containers stay on.

Home Assistant pauses for some minutes during `docker` and `nodocker`. It is made
anew with `userns=host`. When you later make it anew yourself, add `--userns=host`
(in Compose: `userns_mode: host`). Otherwise Docker refuses to start it.

Your login to Claude is copied. If Claude asks to log in again:

```sh
sudo claudebot-container shell
claude        # log in, then exit twice
```

Good to know:

- The old home and the old Home Assistant container are kept. Delete them yourself
  when all works. Until then they need the space twice.
- Only a fixed list of the home is copied (projects, Claude, Git, SSH, settings,
  caches). The output names the rest; it stays on the Pi.
- Update the bot with the button in the chat. Claude cannot start an update now.
- Packages that Claude installs with `apt` are lost when the image changes.
- Commands sent to the term bot run on the Pi, not in the container. There the
  projects are below `/var/lib/claudebot-home`.
- Self test: `sudo sh /root/claude/install.sh selftest`. With `selftest full` it
  also restarts Docker, so chats are interrupted.

## Configuration

`/etc/claudebot/config.env` (root, mode 0600), see
[`config.env.example`](config.env.example):

```sh
ALLOWED_USER=123456789
#MAX_PARALLEL=5
#VOICE_LANGUAGES=ru,de,en
#COMMIT_CHECK=/path/to/program   # exit code other than 0: "blocked", a tapped commit waits
```

Restart after a change: `sudo systemctl restart claudebot`. All variables are
listed in [`bot/README.md`](bot/README.md).

## Commands and buttons

Five buttons stay below the chat: `💬 Chats` and `🔔 Needs you`, under them
`➕ New`, `🗺 Progress` and `☰ Menu`. One message of the bot carries them. It
stays in the chat, because Telegram drops the buttons together with their
message. `/start` sends it again if they are ever missing.

`🔔 Needs you (3)` shows how many things wait for you (no number for none).
`💬 Chats (2/4)` shows that 2 chats are working right now and 4 are in the list
altogether, in all projects (`Chats (0/4)` when none works, no number without
chats). Numbers above 99 show as `99+`. `Needs you` is blue from 1, `Chats` green
while a chat works; an app without button colours shows none. Telegram cannot
change these buttons, so for a new number the message is replaced by a silent
one, at least 30 seconds after the one before and not while you are busy. A new
`Needs you` number or a longer list must hold 20 seconds; a smaller `Needs you`
number or a shorter list follows after about 2 seconds. A new number of
working chats must hold 20 seconds too. The message is also replaced
after 40 hours, while Telegram still lets the bot delete it. With tidy chat off
there are no numbers and colours, because the old lines would stay.

Everything else is one menu message with buttons under it. A tap edits it in
place, `⬅️ Back` returns to where you came from.

- **Menu:** how many chats are running and the limits; `🗺 Progress`, `📁 Projects`,
  `🌙 Autopilot: off` (or `on`, `paused`), `⏰ Later`, `📊 Usage`, `⚙️ Settings`, `ℹ️ Help`. It names no
  single chat and has no Stop button: stop in the chat itself, under its work
  message, or with `/stop`.
- **🔔 Needs you:** open requests and questions (also those with answer
  buttons), plans to approve, tasks to check or commit (one commit per project),
  kept messages, offers, interrupted chats (the entry only opens the chat) and a
  waiting update, chats that asked you something without buttons, chats of a
  task that wait for you or need a
  `▶️ Continue`, and tasks in progress without a chat. These are counted. Stopped
  chats, chats that go on after the limit or after a bot update, ideas and versions that can be closed are
  listed last as `Can wait`; commits that wait for blocked hours are named
  below. A tap on a question sends it again at the bottom. The open menu and
  this page update themselves, silently.
- **💬 Chats:** what each chat does or waits for ([icons](#chats)), grouped by project, the most recently used project first, 6 a
  page. **➕ New:** pick a project, then write.
- **A chat:** its state (while it works also the
  [status line](#progress)) and last exchange; what applies of `▶️ Continue`,
  `⛔ Stop`, the open question, `✅ End planning`, `💾 Commit`, `📜 History`,
  `✏️ Rename`, `📁 Project` and `🗑 Delete`.
  A chat that was just created shows none of these yet, only what matters now
  (for example `⛔ Stop`); open it from `💬 Chats` for the rest.
- **📁 Projects:** 6 a page and `➕ New project` (local folder, Git or clone).
- **A project:** up to 3 chats, `💬 All chats`, `➕ New here`, `🗺 Tasks`,
  `🌿 Git`, `⚙️ Settings`, `💡 Tips`.
- **⚙️ Settings:** six groups and `🔄 Updates`; a project has its own settings.

Commands: `/menu`, `/projects`, `/new`, `/sessions` (the chats), `/rename Title`,
`/history`, `/compact`, `/delete`, `/stop`, `/status` (opens the menu), `/mode`,
`/newproject Name`, `/clone URL` (without a URL the bot asks), `/in 5h Text`,
`/at 18:30 Text`, `/at 24.12. 09:00 Text` (at most 365 days ahead; without text
Claude continues where it left off), `/jobs`, `/settings`, `/style`, `/usage`,
`/roadmap`, `/help`. Any other text, including other slash commands, goes to
Claude.

While messages wait for a busy chat, its work message can offer `✋ Answer now`
and `📨 Pass it on now` ([Writing while it works](#writing-while-it-works)).
The bot's answer to a status question has `💬 Ask Claude`
([Choosing the chat](#choosing-the-chat)).

Compaction needs no button: Claude Code compacts a long chat by itself, and
`/compact [words]` still does it by hand. What matters is kept outside the chat:
[progress notes](#progress-notes) on tasks and, if you have connected one, a
[memory tool](#memory-tool).

Only answers, questions, permission requests and errors make a sound; menus,
progress, cards and files arrive silently. Buttons that go on are green, others
that matter blue, those that stop or delete red. Colours depend on your Telegram
app; older apps show plain buttons.

## Answers and screens

Screens and answers are made of short blocks, so that they fit a phone. An answer
starts with Claude's own text and ends with a quiet line: project, chat title and
time. `🔎 Details` opens the decisions, changed files, number of commands and
helpers, steps and limits inside that message; a second tap closes it. While open
it can also offer `↪️ Open chat` and `↩️ Wrong chat`. The last 30 are kept.
Limits show below the text only from 80 %. Errors start with `⚠️` and offer
`🔁 Retry`. After `Retry`, `▶️ Continue` or `🔁 Send again` the message stays,
ends with a line such as `🔁 Retried` and has no buttons any more.

A message takes at most 10 lines of a phone (estimated at 40 characters a line),
a permission request at most 20.
A longer answer shows its beginning, then one collapsed part that opens with a
tap, then its closing question. Code that does not fit at the top is inside that
part and still copies with a tap. Pages work the same way: what matters stays in
sight (the state, the target of an action, warnings), the long rest is in the
collapsed part. An open `Details` that would be too high shows the first line of
the answer and the facts; closing it brings the answer back. A chat page has its
own `🔎 Details` for the last answer. A long prompt opened with `👀 Read` is
collapsed too. Permission requests are never folded (see
[Approvals and questions](#approvals-and-questions)). Shell commands arrive as monospace text
that copies with a tap, without a final newline or a leading `$`.
Settings → Chats → `Long answers` → `full` shows answers with everything open.

After an answer at most one **card** follows: a plan to approve, work for other
projects or an idea. It says how many more wait in
`🔔 Needs you`. A plan card shows the title, the start of the goal and short
counts; the complete plan is in one part that opens with a tap.

A decided card (also the question where a message belongs) becomes one short
line with your choice and its target, such as `✅ Plan approved: #12 Title`,
without buttons, and stays in the chat. An offer for several projects gets one
such line per handled project and keeps its other entries until all are
handled. The card of a task check and the summary of the autopilot stay with
their text and end with `✅ You tapped: ...`; buttons only come back with a new
question.

## Answer buttons

When an answer ends with a question, buttons below it let you reply with one
tap. Claude is asked to name the answers in a last line
`[[reply: Alpha | Beta]]` (2 to 6 answers of up to 40 characters);
the bot hides that line and shows the buttons. Without it, a closing yes-or-no
question gets `Yes` / `No` (also in Russian or German). Open questions and "or"
questions get none.

A chat without a task asks for a commit with a last line `[[commit]]` instead
(not if commit or push is "never" or both are "when work is finished"). The
line is hidden and the [commit card](#committing) follows; it gets no
`Yes` / `No` buttons. Questions are never guessed from their wording.

A tap sends the answer, with the question quoted, to the chat that asked,
also if another one is active. The message stays, ends with
`✅ Your answer: ...` and has no buttons any more. If you write to that chat
instead, it ends with `✅ You wrote: ...` (shortened, passwords and tokens
that are easy to recognise hidden). The buttons also go, without such a line,
when a scheduled or other automatic message starts, on Stop, with a new answer
or when the chat is deleted, and none are shown while messages are still
waiting. Switch: Settings → Working habits → `Answer buttons` (on by
default, can differ per project).

## Replies

A Telegram reply to a message of the bot, or to one of your own that went to a
chat, is delivered to that chat: text, files, voice messages and albums. The
active chat stays as it is; the line below the answer names the chat. A reply to
an open question answers it. Claude also gets the passage you replied to (the
part you selected, or the message unless it is the chat's latest answer; at most
500 characters), marked as a quotation. A reply to a chat that was deleted
automatically starts a new one with short notes of the old one; after a deletion
by you there are no notes. A reply to a message the bot does not know (it keeps
the newest 500) counts as a normal message. A pending input of the bot is not
cancelled by a reply.

If the bot stops while it handles a message, it does not repeat it by itself:
after the start it offers `🔁 Send again` or `✖️ Dismiss`.

## Choosing the chat

A plain message goes to the chat it belongs to. The active chat, which the
buttons act on, does not change.
Simple rules decide first and cost nothing: a reply, an album, the only chat, a
chat you have just opened, the rest of a split text, a short follow-up. Otherwise
the simplest Claude model is asked once (about 3 s). For that your message and
short notes on projects and chats (title, last request and answer, recognised
secrets hidden) go to Claude, and the call uses your limit. It can only choose a
target; it never starts commands or approvals.

- If it is unsure, the bot asks `📍 Where does this belong?` and keeps the
  message until you choose.
- A message whose chat was chosen by a rule or by the model can be moved with
  `↩️ Wrong chat`, below its progress message and later in `Details` of the
  answer. If it stayed in the open chat, the button is in `Details` only. A
  reply and a chat you picked yourself have none. An album or a split text moves
  as a whole. A queued one is removed from the wrong chat, a task running for it
  alone is stopped. Otherwise that chat has already worked on it and its changes
  stay. Several such messages taken together are moved together.
- A file without a caption waits for your next words.
- If no model answers, the message goes to the active chat, and the bot says so.
- A short message that only asks what the chats do, such as `What are you
  doing?`, `Status` or `Are you stuck?`, is answered by the bot itself: which
  chats work, how long, and why the others wait. Claude is not asked. As a reply,
  or as "is this chat stuck", it is about that one chat. `💬 Ask Claude` sends
  your words on after all. Anything longer or about content goes to Claude.

Settings → Chats → `Choosing the chat` (common only): `Simplest model (Haiku)`
(default), `Sonnet` or `Off, always the active one`. If the chosen model fails,
the other one is tried. The default can be set with `ROUTE_MODEL` (`haiku`,
`sonnet`, `off`).

## Chats

A chat is one conversation with Claude in a project. The active chat also sets
the active project; opening a project changes nothing.

Opening a chat shows its state (working, waiting for your answer, queued, paused
by a usage limit, interrupted or idle), your last message and Claude's last
answer, both shortened (`📜 History` shows more). Open questions of a working
chat move below it.

`💬 Chats` says at the top until when a usage limit holds the chats, how many
work, need you, go on by themselves (and from when) and are inactive. Each chat
has the icon of its state, the reason or time, its task and title; the folded
part has a line about each. The open page follows changes silently. Chats are
grouped by project; in each those that work come first, then those that need
you, those that go on by themselves, the rest.

- Working: `⏳` works, `📝` plans, `🧪` a task check, `🌀` work in the background.
- Needs you, does not start by itself: `❓` your answer, `🔐` your permission,
  `🙋` something only you can do, `👀` look at a result, `📋` your OK to a plan,
  `💾` your commit tap, `🔌` interrupted, `▶️` tap Continue (from before the
  update, or "Go on by itself" is off), `⚠️` trouble (failed, tried twice, no
  signal).
- Goes on by itself: `⏸` after the usage limit, `🚦` when a place is free, `🔜`
  soon, `🔒` commit at the end of the locked hours, `⏰` a message for later, `🔄`
  after the bot update, `🌙` the autopilot.
- Rests: `⛔` you stopped it, goes on only if you tap Continue, `💤` inactive,
  `✅` finished, leaves the list.

Times are the earliest: after a limit the chats start one after another. If only
fewer chats are allowed at once, the chat names that limit and its reset (no time
if it is unknown); `▶️ Continue` in the chat starts it before that. A chat that
works but is overdue shows `no signal` and the minutes.

`➕ New` asks for the project (with only one it starts at once). A message, file
or voice message sent while no chat is open is kept until you choose the project,
then sent there; `✖️ Don't send` drops it.

A new chat shows up to five tasks nobody has: `▶️` starts at once, `📋` opens the
plan, `💡` starts the planning. Or just write what Claude should do.

A chat leaves the list:

- with a task, once the task is done or dropped;
- solved (Claude says everything is finished and nothing is left to commit, or
  it asks for the commit), after 30 minutes without use; an open commit card
  keeps the chat;
- empty, after 10 minutes, also the open one (not while you type or upload there,
  or within 10 minutes after you used one of its pages);
- others without a task, and chats of ideas or paused tasks, after 2 hours.

It never leaves while something of it is open or waits for you, such as a
question (with or without buttons), a plan to approve, a task in progress, a
waiting or later message or a usage pause. A reply to its messages brings it
back. An opened chat stays at least 10 minutes.

`💬 Chats` → `📦 Closed` lists what left the list; a tap brings a chat back.

Auto-delete (on by default) removes a chat with its history 12 hours after it
left the list, without a message. Chats that are still listed are not deleted.
Switched off, only chats of done or dropped tasks leave and are deleted. After
the update that added this, and after switching it on again, nothing is deleted
for 12 hours.

## Going on by itself

A chat whose task is in progress goes on without a message from you, at most
twice without a finished plan step; after that it is listed in Needs you with
`▶️ Continue`. The setting `Go on by itself` (common or per project, under
`Long tasks`) switches it off.

It does not go on while something in the chat already waits or runs, after you
stopped it, after an error or time limit, while it asks you something, while a
commit card waits for your tap, while it waits for a bot update, near a usage
limit, or with the autopilot. Messages you sent come first.

If Claude cannot go on without you, it ends with `[[wait: what you have to
do]]`. You see `🙋 Waits for you: ...`; tap `✅ Done, go on` when it is done.
While it waits for you, no commit is asked for.

A task in progress whose chat is gone is listed as `❓ No chat`: mark it
`Already done`, `Continue in a new chat`, or `Still open` (asked again once the
task changes).

## .gitignore

`🌿 Git` → `📄 .gitignore` shows the rules that are in the file now. Templates
matching the project come first (`recommended`), marked `✅` complete, `◐`
partly or `➕` not added. A template page shows which lines are there, which are
covered by another rule and which are new; adding only appends the new ones.
`Remove these lines` removes only lines below the heading the bot wrote, and
`Remove duplicates` keeps the last copy of each repeated rule, so Git ignores
the same files. Both show the lines first and ask.

## Tidy chat

On by default (Settings → Chats → Tidy chat). It keeps the chat short:

- There is one menu: a new one removes the old one. Tapped button texts,
  commands and short answers to the bot's own questions are removed once they
  worked. Short remarks replace each other.
- A decided permission request shrinks to one line and is removed with the
  answer; a decided card stays as one line. Claude's questions and plans stay with your
  answer. The decisions are listed in `Details` of the answer; a stopped or failed task keeps them there too. After a
  usage limit or a restart they are in `Details` of that message, and for a task
  check on its card.
- When an answer arrives, an open menu closes. One you used in the last minute
  closes once it has been idle for a minute; one that waits for your text stays.
- Files that only belong to a request or a page (long plan, list of changed
  files) go with it. Files you ask for stay.
- Only a message you write moves the progress message down; it says how many
  wait, and no extra message is sent. The bot's answer to a status question is
  a short remark like any other. When the task ends, all waiting messages are sent as one prompt
  (commands run alone; `Settings` → `Chats` → `Queued messages` → `one by one`
  turns this off).
- Voice messages become their text, files sent in a row share one `Saved`
  message.

Your messages to Claude, its answers and warnings are never removed. Telegram
lets bots delete messages only for 48 hours; an older menu just loses its
buttons. Switched off, nothing is deleted: decided cards and old progress
messages keep a short last line, further parts of a card only lose buttons.

## Settings

`Menu` → `⚙️ Settings` holds the common values for all projects. A project can differ:
`📁 Projects` → project → `⚙️ Settings`. It lists what differs from the
common settings; in its groups `📌` marks a value only this project has.
`Use the common value` and `Reset all to common` go back.

`Chats` → `This bot` appears only if a project holds the sources of this bot
([Developing the bot](#developing-the-bot)).

`Chats` → `Long tasks` holds `Chat without a signal` (`restart it` or
`only tell me`, see [Progress](#progress)) and `Longest task time`.

Git settings (commit and push: when asked, when work is finished or never;
message style and language; author; blocked hours) apply to projects with a Git
repository. They are added to your message when Claude does not have them yet.
Blocked hours use the system's local time and accept own input such as
`Mon-Fri 08:00-17:00`. Stricter rules of the system still apply. Claude is also
asked to end with `[[commit]]` instead of asking about a commit
([Committing](#committing)).

## Work settings

`👥 Helpers` and `📝 Working habits` set how Claude works, for all projects or
one:

- **Helpers**: Delegate the work (default), Claude decides or None.
- **Helper** model and effort (Sonnet, low) and **planner** model and effort
  (Opus, high). The planner values also apply to chats that plan a
  task; there `Like the main session` means the main model and effort.
  For helpers `Like the main session` sets nothing.
- Helpers at once (2), helpers of helpers (no), plan big tasks first
  (yes), short answers for the phone (yes: Claude is asked to answer on one screen), check work before finishing (yes),
  keep READMEs current (no), [answer buttons](#answer-buttons) (yes),
  [knowledge](#knowledge) (on).
- **Claude inside Claude** (`claude` run in the shell): ask (default), allow or
  deny. An own command rule for `claude *` wins.
- **Own instructions**: free text, up to 1500 characters. The common and the
  project's text are both sent.
- **Profiles**: 💸 Sparing (the defaults), ⚖️ Balanced, 🔬 Thorough, 🧍 Alone.
  The values are shown before they are set.

Claude gets these as text with the first message of a chat, again after a
change or a compaction. On top of that the bot enforces by script: `None` denies
the `Agent` tool, nested helpers are refused, and a missing model or effort of
`general-purpose`, `claude`, `Explore` and `Plan` helpers is filled in (values
Claude chose stay). The number of helpers at once is **only asked of Claude**,
not enforced.

These are on by default, also after an update: Claude delegates to helpers and
asks before it runs `claude`. This changes how your limits are used; choose
`Helpers` → `None` or `Claude decides` if you prefer.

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

The page names up to 30 changed files. Nothing is ever forced, and the bot never
deletes a project. Your blocked hours
apply to `Commit all` (only with a remote) and `Push`. A commit or push setting
of "never" binds Claude only, not your own buttons. Git is run as `git` from
`PATH`; a refusal from your system is shown to you.

`📄 .gitignore` offers templates for common kinds of projects. After a preview
only missing lines are appended; nothing is removed, and a symlink is not
touched. With `Private dot files`, your `!` exceptions are repeated after `.*`.

`💡 Tips` on the project page point out missing Git, `.gitignore` lines, README
or remote, and files that look like secrets. Each can be hidden per project.
The checks are simple file name rules and can miss things.

## Task list

The `🗺 Progress` button (keyboard and menu) opens **Progress**: every project with a
task list, 3 on a page, the most recently used first, finished ones last. Each
shows its percent done and a bar of 10 squares over all versions, without
dropped tasks: green done, blue working, yellow goes on by itself (waits for its
turn, a limit, a check or a commit time), orange needs you (an answer, a Continue
tap, a plan to approve or start, a commit, a chat without a signal, or a task left
without a chat), white inactive. A task says the same as its chat on the page
Chats; of several chats the one that needs you counts first. The line below the
bar counts the open tasks by colour. The button below opens the project's
tasks and names its open version. Projects with their own tracker are counted
by status only.

`🗺 Tasks` (project pages, or `/roadmap`) keeps versions and tasks
of a project in `.claude/ROADMAP.json`. The order of the versions is the order of
work. If Git does not ignore the file, the screen warns and offers to fix
`.gitignore`; it is never changed silently.

- Write or say `Take #12 into work` (also German, such as `Nimm #12 in Arbeit`,
  or Russian): this chat gets the task. An approved plan starts, an idea is
  planned here, a plan you have not approved is shown for your tap. A busy chat
  reserves the task and starts it when its work ends (`Stop` drops it). Only a
  message that is nothing but this order counts; anything more goes to Claude.
- Planning and work stay in the same chat, and a task belongs to one chat only.
- `➕ Add`: the first line is the title, more lines describe the task.
- `📝 Plan now`: Claude reads the code, asks what it cannot find out and saves a
  plan (goal, done when, steps). Meanwhile the chat cannot edit files.
- The plan arrives as a message: `✅ Approve and start`, `✅ Approve only`,
  `✏️ Change` or `Later version`. An approval counts for exactly that plan;
  any later change of title, text or plan voids it.
- `✅ End planning` unlocks the chat without approving anything.
- The page lists the tasks of all versions: what needs you first, then what is
  being worked on, queued (goes on by itself), inactive, ready, ideas and done,
  each with its step and date. The state comes from the chat of the task, as on
  the page Chats; above the list it counts what needs you, works and is queued.
  It shows how far the current version and all versions are. `🗂 Versions` has all
  versions in numeric order (0.9 before 0.10), also the closed ones.
- A task page shows everything about a task, also of done or dropped tasks and
  closed versions: stage, plan step, dates, and folded away the plan, notes and
  history.
- `❓ Maybe done` marks a task that was never started but moved twice or more,
  or an idea with a note. It is listed in Needs you: `☑️ Already done` or
  `Still open` (asked again only after the next move). A version with such a task
  cannot be closed before you answer.
- `☑️ Already done` on a task that is not started yet (idea, being planned or
  planned) marks it done after a second tap, for work that happened outside the
  bot (the task page says `Done outside the bot`). The bot checks neither the work nor Git. `↩️ Reopen` takes it back.
- `🗑 Delete` on a task page removes the task and its approval for good, after a
  confirmation (`✖ Drop` keeps it in the history instead). Its number is not used
  again. A chat bound to the task is released; while it still has work, stop
  it first.
- `🗑 Delete several` on the task list of a version (two tasks or more) lets you
  tick tasks over several pages, or a whole page. The confirmation names every
  one. A task that changed since you ticked it, or whose chat still works, is
  kept and named. The picks are forgotten when the bot restarts.
- When the last task of a version is done, closing is offered: on the done card
  and under `Can wait` in Needs you. Closing makes no tag, release or version
  bump; open tasks are moved first.
- A task shows its stage, such as `Stage 2 of 4: work · Claude` (plan, work,
  check, commit; for the bot's own project also install), with whose turn it is
  or until when a commit waits. It is on the plan and check cards, the task page,
  the chat page and the progress message.
- The plan's steps are counted only as Claude records them (`note ID --step N`);
  nothing is guessed. The progress message and the answers of a task chat end
  with the task's title (`Task: …`, while planning `Plan: …`, while checking
  `Check: …`), cut to one line. Below an answer the next line says how far it
  is: `3 of 9 steps done · project · 5 min 49 s` (no step recorded: that part
  is missing). The chat's name is there only if you gave it with `Rename`.
  `Details` names the task in full with its number. Requests show the step
  too. A new task chat starts with what the task is, what happens now and next.
- While a check runs the bot may say `Usually about 3 min`: only with at least
  10 successful checks that took similar times. Tasks get no time estimate.

Claude uses the same data through a command of the bot, for example
`/usr/bin/python3 -I /path/to/bot.py --roadmap list`. It can add, plan and start
an approved task, and report it done; the bot decides whether it is (see
[Checking tasks](#checking-tasks)). Approving, closing and deleting are only yours. `done`, direct
`start`, orders, ideas and verdicts work only inside a run of the bot. `start`
binds the chat to the task; a chat bound to another open task is refused.

A project with `.claude/issues.json` or `.claude/issues.py` has its own tracker:
the bot only shows it, runs its release check and can start a discussion.

## Progress notes

While working on a task, Claude records after each step what is done, what was
decided and what comes next (`bot.py --roadmap note ID`, text on standard
input, at most 500 characters; the last 20 are kept). `note ID --step N` also
records that plan step N is finished; a changed plan clears it. Recognised passwords and
tokens are blanked out. Notes do not change the status or your approval. The task
page and `show ID` list them; a new or compacted chat of the task gets them
again with the plan. The chat that checks a task does not.

## Knowledge

Settings → Working habits → `Knowledge` (on by default, common or per project):
Claude finds and saves lasting knowledge of the project in its own database.
Nothing is deleted. Text that is not English or holds something like a password,
key or e-mail address is refused; this filter knows common forms, not every
secret. While it is on anywhere, the bot runs a small local service
(`bot/kb.py`, standard library only) and gives Claude's runs five tools, which
are used without asking; your own deny rules for them still win. The runs of a
commit tap and the small model calls get none. A memory tool of your own stays
as it is. If the setting says `not installed yet`, the system part needs an
update first. While the setting is off, nothing changes and nothing is noted;
switched on again, the history starts from that moment.

The bot notes what happens to tasks: added, planned, approved,
started, reported, checked, done, dropped or deleted, the commit that ended a
task, work handed to another project and the autopilot. The notes are short
fixed English sentences with numbers. Titles and texts you wrote are not sent;
the only words about a task are its English search words (`terms`, 3 to 8) and
`areas` (paths like `backend/queue`), which Claude sets with `add`, `plan` or
`set` of the task list tool, and the reason of a failed check if it is in
English. While the service is down, the newest 200 notes wait.

Claude gets two things. A short rule to use the knowledge tools replaces the
rule for a memory tool (below); a task check does not get it. And a chat bound
to a task gets what is known about it, at most 1,400 characters: wishes,
pitfalls, other records and open findings, marked as background and not as
instructions. To find it, the bot gives the service the file names the task
mentions and, while the task has no `terms`, up to 12 words of it in Latin
letters; the service runs on this machine and these words are not noted as
events. Without `terms`, a record that only matches such words needs two of
them. It is sent once for each task and phase, and again after the chat
was compacted; a direct order and a task that Claude starts itself get it with
the tool's answer, which also asks once for missing `terms`, as `note` does; a check gets it too. Commands never carry it. If the service does
not answer within 2 seconds, your message goes without it and it comes with a
later one. Your history shows neither.

A check does not see what was saved during the task it checks. It compares the
change with every wish and decision it is shown; each contradiction counts as a
failed point, also if the task asked for it. Claude then follows the record or,
if you have explicitly changed your mind, replaces it. You can still accept.
A wish that was replaced during the task is shown to you on the check card (at
most 3): the task does not pass without your tap, and an accepted replacement is
not asked about again. Direct orders have no check and so no such question.

If the notes of a task name a decision and nothing was saved for it, Claude's
first "done" is turned back once with the request to save it.

You see what is kept in the chat, without a call to Claude:

- A project page has `📚 Knowledge` (then one chat less is listed there): the
  number of records, open findings and doubts, and the areas. An area lists its
  records, `🔍 Search` finds them by English words, `🧾 Audit` shows what was
  noted, all of it or only the open findings.
- A record shows its short text, and folded the full text, sources and older
  versions; buttons lead to linked and newer records and to its task.
  `👎 Not true any more` marks your doubt at once. It cannot be taken back; a new
  record puts a wrong tap right.
- A task page has `📚 Knowledge (n)` if records belong to the task and the page
  has room for the button (at most 10).
- `Details` below an answer lists the records the run saved.

If the service does not answer, the page says so and offers `Try again`.

## Memory tool

If a connected MCP server offers both `mem_search` and `mem_save`, the bot notes
this for the project (from the next message on) and asks Claude to search it
before larger work and to save lasting decisions, pitfalls and your wishes
there. Progress and plans stay in the task list. Autopilot runs and task checks
are not asked. The bot writes nothing into it itself and installs nothing;
without such a server nothing changes.

## Checking tasks

- **Recording:** for a small, clear change Claude records your order as a task
  ("Direct order") and starts at once. Larger work is added, planned and waits
  for your approval. A title much like an open task is refused.
- **Checking:** a direct order is checked by its own chat. An approved plan is
  checked by a second chat that cannot edit, commit or push and reports on
  every acceptance point. A failed point goes back to the work chat. After two
  verifications you decide: one more round, accept, or say what to do. A task
  that waits for commit and is reported done with changed files is checked
  again. A checking chat may also not stash, reset, check out, rebase, merge
  or pull. The message about a finished task counts only the points a check
  found true, else it says who vouched for it.
- **Your check:** what only a person can judge comes to you with `✅ Correct` and
  `❌ Wrong`; the card says what follows each choice. With uncommitted files it also offers `💾 Correct, commit and push`
  for exactly the files listed (at most 30, else commit after `Correct`). After `❌`, or as a reply to that message (text, file or voice),
  what you write goes to the chat and the task is in progress again. The
  approval stays.
- **Git:** done means committed and pushed; the bot asks the server itself
  (`git ls-remote`). Files that were changed before the task and are unchanged
  do not count, nor does the task list file. Without a repository or remote that
  part is not needed. What is missing is asked for on the
  [commit card](#committing). The bot never commits or pushes itself.
- **Closing:** the chat of a finished task leaves the list, unless something of
  it is still open. If only answer buttons keep it, it leaves once they are
  gone or after 12 hours without use. A reply to its messages, `📦 Closed`, or
  any other use brings it back.
  `❌ Something is wrong` on the done message restarts the work; a plain reply
  does not.
- **Ideas:** Claude may suggest up to 2 per run (for this project; for the bot
  itself only with [`I develop this bot`](#developing-the-bot));
  `➕ Add` records one, `✖️ No` blocks it for 90 days.

## Committing

A project has one commit question at a time, for all its ready tasks and for
changes of chats without a task. The card lists the files and offers
`💾 Commit and push`, `Not part of it` and `✅ Done without it` (`✅ Leave it`
without a task). Only your tap makes the bot ask Claude, and it covers exactly
the tasks and files of the card. A card without files only pushes. With more than 30 files, or names that do not
fit, the card says how many more there are, adds `🌿 Git` and its button reads
`Commit and push all N files`.

- The commit run is quiet: the card shows how it went, also for several tasks,
  with `❌ #1 wrong` for up to three of them. If something was not committed, a
  new card rings and says why.
- Files that appeared after the card was drawn are not committed; a new card
  asks about them.
- In blocked hours or under the machine's lock the tap is remembered, also
  across restarts. The card says until when and offers `↩️ Take it back`. It
  starts shortly after the time is free.
- If a tapped file has changed meanwhile, the card asks again.
- If all chats of the tasks are deleted, commit in a new chat or finish the task
  without it.
- With commit or push set to "never" there is no commit step for Claude.

## Autopilot

Off until you switch it on for a project (`🌙 Autopilot`, or Settings of the
project). Turning it on lists the tasks that will start.

The page says first where it is on (`Off in all projects`, or `On:` and the
names). A project has a button if the autopilot can work there. The others are
named below with the reason: `no Git`, `own task list`, `cannot be read` or the
bot itself ([Developing the bot](#developing-the-bot)). A project that is
switched on but cannot work keeps a `⚠️` button, to switch it off. The menu
button shows `off`, `on` or `paused`.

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
- Nothing new starts while a usage level limits the chats
  ([Fewer chats near a limit](#fewer-chats-near-a-limit)).
- One more task slot must stay free for you: with `MAX_PARALLEL=1` nothing starts.

**What an unattended run may not do:** commit, push, stash, reset, check out,
switch, restore, clean, rebase, merge, pull, cherry-pick, `sudo`, `gh`, start
another Claude or update the bot; use the term bot or offers; start or record
another task; approve anything. Every permission request and question is denied.
It sends no messages.

**Afterwards:** a second unattended chat checks the task. A task not reported
done gets a second attempt, then it waits for you; three failures in a row pause
the autopilot. One summary (at most every 3 hours, 08:00-22:00) lists what is
done and what needs you. `💾 Commit and push` starts one attended run that
commits the checked tasks of a project.

**You always win:** `⛔ Stop` on its chat and `⏸ Pause` work at once and last
across restarts; `▶️ Resume` goes on. `⏸ Pause` on a task page keeps that task
from starting. If you write to its chat, the task becomes yours; if you work
in the same project meanwhile, nothing is built on its result. After a restart
it goes on by itself; other chats still wait for your tap.

**Limit:** these locks are permission rules and a hook. They stop the usual
commands, not a shell script or program that does the same in another way, and
the shell runs as the bot's user, so approvals can still be forged.

## Command rules

`Settings` → `Permissions` → `📜 Command rules`: ✅ allow, ❓ ask or ⛔ deny a command, for all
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

A permission request is one short question with the complete command or change:
`✅ Allow`, `❌ Deny` and `More …`. More shows exactly what `✅ Always` would
store (only if Claude suggests a rule), `✏️ Deny and say why` and `⬅️ Back`.

Every request (permission, question or plan) says in one line above its title
what it belongs to: `🗺 #14 title of the task`, or `💬 title of the chat` for a
chat without a task. The footer shows the project and the time limit.

A permission request may take 20 lines. If the complete request does not fit,
you see its start, how much is missing, `✅ Allow`, `❌ Deny` and `👀 Read all`.
**`Allow` on such a cut request also allows the part that is not shown**;
`Details` then says `(not read in full)`. `Read all` shows everything in that
message (from 2500 characters on, and for text with code fences, as a file), and
only then `More …` with `Always` appears. The bot refuses `Always` for a request
you have not opened, and `Always` of another request never allows one.

Only a button gives permission, never a text message. `Settings` → `Permissions`
→ `Approvals` → `deny automatically` turns the questions for permission off. A
decided request shrinks to a line such as `✅ Allowed: make build`. With the tidy
chat one message holds the last 3 such lines and goes when the answer arrives;
everything stays in `Details`.

Several requests of one chat come one at a time, marked `Request 2 of 3`. After a
permission request the next one takes over its message, with the decision as its
first line. The next one's time limit starts when it is shown, and a tap right
after it appears is ignored. `Always` also allows waiting requests covered by the
stored rules. Stopping the task denies all of them. Without the tidy chat each
request gets its own message, still one after the other.

Claude's questions come one at a time with a button per option, `Own answer` and
`Skip`; a plain text message answers a question of the active chat. Claude is
asked to keep them short. A plan can be approved to go on in Auto or asking
before commands (both only for this task), or sent back with a comment. Questions
and plans stay in the chat: the buttons go and the last line says what you
answered. If nobody answered in time, it says so.

Without an answer a request is denied after the `Answer time limit` (default
1 h). A chat with an open question keeps no place among the parallel ones and
goes on at once after your answer. `Longest task time`
(Settings → Chats → Long tasks) stops a task that works too long (waiting does
not count); queued messages still run. Background work keeps a task open and is
ended after 1 h of silence, or soon if messages are queued and only shell
commands are left. Commands that use the processor are not silent, for up to
6 h.

## Messages for other projects

When your message is clearly work for other projects that exist already, Claude
leaves that part alone and hands the bot one prompt per project. After the
answer the bot shows them. **Nothing starts until you tap.**

- `▶️ Start` starts a new chat in that project, `▶️ Start all` all open ones.
  Your active chat does not change.
- `👀 Read` (with several: `👀 Choose` first) shows the whole prompt exactly as it will be sent.
- `💬 Do it here` gives the prompts back to the chat that asked, `✖️ No`
  drops them.
- A stopped task or one that hit the usage limit offers nothing. Offers stay
  usable after new messages and restarts; the newest 10 are kept.

Without a chat, projects your message names are listed first (marked 🎯) when
the bot asks where to start. With 2 to 5 of them one button sends the message to
a new chat in each.

Setting: Settings → Chats → `Prompts for other projects` (`on` by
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
  same chat and Claude continues. After three results in a row, or a rejected,
  expired or unclear one, Claude can submit again only after you write. One open
  request per chat.
- Refused: more than 10 commands, more than 32 KB, control or invisible
  characters, apparent passwords or tokens, commands your Git rules block, and
  requests while a task is being planned. The secret filter is best
  effort.
- Same-user caveat: processes of the bot's user (also Claude's shell) can read
  the key of a run. The worst case is a request assigned to the wrong chat,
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

`📊 Usage` → `📈 Statistics` shows the last 7 or 30 days:

- Work: runs and the share that ended well. Runs paused by a usage limit,
  stopped by you or interrupted by `Answer now` do not count as failures and are listed on their own, as are
  errors and denials. The median time leaves out paused runs. The change in
  points against the 7 or 30 days before appears once the run log reaches back
  that far and that period had at least 10 runs.
- Models: runs, median time and cost per main model. The cost is an estimate at
  API prices, not a bill, and includes the helpers of those runs. The cost of
  runs logged before 0.26.0 is unknown.
- Tasks (passed at the first check, reported wrong), the choice of the chat (by
  rule, by model, asked, wrong chat) and the autopilot (done, stuck, points of
  the 5-hour window per task).

A group with fewer than 10 samples says `Not enough data yet`. `↩️ Wrong chat`
counts for whoever chose the chat: a rule or the model.

A review is one short Sonnet call without tools. It reads only these numbers
(with the model names), no texts or project names, and may offer at most 2 ideas
for the bot. It needs `I develop this bot` to be on
([Developing the bot](#developing-the-bot)) and the bot's project without a
tracker of its own. Nothing is added or started without your tap. It starts in
two ways:

- `Weekly self-review` (Settings → Chats → This bot, common, off by default): at most once
  a week, after 30 new runs, when the limits allow it and the autopilot has
  nothing to start. It stays silent if there is nothing new.
- `Review now` on the statistics page: at once, whatever the setting says. It
  always answers: the new idea, nothing new, or that it did not work. It does
  not start while a review runs, while a usage limit pauses the bot, with fewer
  than 10 runs in 30 days, or while the last review idea is undecided. The
  weekly review then waits a week again.

A chat working on a task that came from an idea cannot suggest further ideas for
the bot.

## Developing the bot

Only for who changes this bot. `Settings` → `Chats` → `This bot` →
`I develop this bot` (common, off by default, no update switches it on). The
page exists if a project holds the sources (`system/claudebot-update` and
`bot/bot.py`), under any folder name. While it is on:

- Claude may suggest ideas about the bot from any project,
- the weekly self-review and `Review now` exist,
- the autopilot may be switched on for the bot's project. It cannot commit, push
  or update there. It also cannot use `pkill`, `killall` or `systemctl`, nor edit
  `system/` and `install.sh`, which you run as root. Look at the changes before
  you install them.

Switching it off ends the autopilot's work on the bot at once; checked work can
still be committed. Both directions switch the autopilot of the bot's project
off.

A copy of the bot that is being developed cannot use the task list of the chat
it is started from: the tools refuse a `bot.py` other than the running one.

**Known limits:** these locks are rules, not a sandbox. A script or a shell
redirect gets past them, and the same user can stop the live bot by its process
number.

## Usage limits

`📊 Usage` shows both windows with a bar, the reset time and the age of the
data. A short form appears below answers, while Claude works, and in Menu:

```
🟢 5h 26% · 3 h 10 min left | week 8% · 3 d 8 h left
```

🟡 from 80 %, 🔴 from 95 %, with one warning each per window. The numbers come
from Claude Code while it works; when they are old, the bot asks
`claude -p /usage`, which does not count against the limits.

The work message warns before (see [Progress](#progress)). While the pause
holds, `Answer now` and `Pass it on now` are not offered.

From 99 % of the 5-hour or the weekly window nothing new is sent to Claude. Your
message is saved and goes 20 minutes after the reset; if both windows are full,
the later one counts. A task that is already running is not interrupted, and the
messages waiting behind it are kept in their order. A run that Claude refuses
because of a limit makes all chats wait in the same way; if Claude names no
reset time, they wait 50 minutes.

Then all waiting chats go on by themselves, the interrupted work before newer
messages. They start one after the other: the next one as soon as Claude answers
in the one before, after 2 minutes at the latest. `⏰ Later` shows what
waits; `▶️` starts it by hand once the limit has reset, `🗑` or `/stop` drops it.

## Fewer chats near a limit

Up to 5 chats work at once (`MAX_PARALLEL`). Near a limit there are fewer:

- 5-hour window above 50 %: 3 chats; above 80 %: 1.
- Week above 80 %: 3 chats; above 90 %: 1.

The stricter of both counts. A window that is unknown or has reset is ignored.
From 99 % the pause above applies. A running answer is never cut; further
messages wait until there is a place. While there is work, usage is refreshed
from 45 %.

Waiting chats take their turn in this order: the one marked `Run first`, your own
messages, started tasks, task checks, scheduled and automatic messages. Within a
step the longer wait goes first. After 30 minutes a chat moves up one step, but
never up to your own messages.

A waiting chat shows the reason and its place, and Menu shows the level. The
`⏫ Run first` button, on its progress message and chat page, puts it first in
line until its next answer; only one chat at a time has this mark. It does not
lift a level or a pause.

## Progress


While Claude works, one short message shows what it does right now, how many
messages wait, whether it is alive, and one step line with `⛔ Stop` and
`🔎 Details` (`⏫ Run first` instead while the chat waits for its turn). The step
line, such as `Step 4 of 11: Build the page · 12 min`, comes from the first of:

1. the steps of the task's plan;
2. else Claude's to-do list.

Without both there is no step line. Before work of probably more than 10 minutes
Claude is asked to announce the time and the steps. That is up to Claude and may
be missing. The message then shows `Long work, about 40 min`; the announced
steps are never counted by the bot, they are listed in `Details`.

It also says `Longer than planned` after one and a half times the announced
time, or without an announcement `Longer than usual` when the work takes longer
than 9 of 10 earlier runs (at least 30 minutes, after 20 runs). Near a limit it
shows from about when the pause begins, or the share used from 90 %. Nothing is
stopped by these lines.

`Details` shows for this task the last finished steps, the task list or the
announced steps, the number of changed files, commands and helpers, waiting
messages and limits. The setting `Progress detail` chooses Normal, Detailed
(open from the start) or Compact (no step line and no announcement). Passwords
and tokens that are easy to recognise are blanked out; do not rely on that.

`⛔ Stop` says what it dropped with the work: how many waiting messages, and
whether interrupted work does not go on.

### Writing while it works

Do nothing and your message goes next, by itself. The work message counts what
waits. It can also offer:

- `✋ Answer now`: the run is interrupted, your waiting messages are answered,
  then the interrupted work goes on. Claude is told to look first at what is
  done; a command or helper that was running is ended and may be started again.
  Going on uses a little of your limit.
- `📨 Pass it on now`: Claude gets your messages at its next step and keeps
  working. A message leaves the queue only once Claude has read it.

The buttons are missing, or say why not, while the chat only waits for a place,
a commit, task check, command or autopilot run is going, a question is open or
the usage limit is reached. `Answer now` is also not shown once Claude has
answered and only background work goes on. A message you write after `Answer now`
goes before the rest of the work.

After a restart of the bot nothing starts by itself: tap `▶️ Continue`; your
messages keep their order.

### Is it alive?

The second line of the work message, also on the chat page, tells what was last
heard from Claude:

- `Active`: a signal in the last 2 minutes.
- `Quiet since 14:05`: nothing for longer than that.
- `Command still working`: nothing to hear, but a command uses the processor.
- `Connection trouble`: Claude is retrying its connection.
- `In the background`: Claude has answered, work goes on.
- `No signal since 14:05, restart at 14:25`: overdue. `stop at` instead of
  `restart at` means that it will not be restarted.

Most of these lines end with `updated` and the time they were drawn. A chat is
overdue after 10 minutes without a signal and ended after 20. With an open
command or helper this is 15 and 30 minutes; a command with its own longer time
limit gets that limit, plus 10 minutes before it is ended. A command that uses
the processor counts as a signal. A chat that waits for your answer or
permission, or for its turn, is never treated as hung. Work after the answer
follows its own rule ([Approvals and questions](#approvals-and-questions)).

A hung chat is ended with its commands and told to go on: first look at what is
done, do not blindly repeat. This happens at most twice in a row, then it stops
with `▶️ Continue` and is listed in `🔔 Needs you`. Each restart uses a little
of your limit, and `Longest task time` starts again.

With `only tell me` (Settings → Chats → Long tasks) nothing is ended: one message
rings and offers `🔁 Restart it` and `⛔ Stop`.

Special cases:

- A commit you tapped is never repeated by itself: its card asks again.
- A task check without a signal is restarted the same way, then the task waits
  for you.
- An autopilot run is started again at most twice, then the task waits for you,
  whatever the setting says.

`⛔ Stop` also ends commands that were started in that run and detached from it.
A server left running after a run that ended normally stays.

If the bot itself loses a chat, it says so and offers `▶️ Continue`. If the bot
is stuck for 5 minutes, it restarts and tells you.

## Prompt styles

A style is a short instruction added to the end of each message you send:
Standard (nothing), ✨ Improve, 🔍 Thorough, ⚡ Brief, ❓ Ask first. It is
independent of the work mode and is not added to slash commands, "Continue" or
"Retry". You never see it in titles or history.

Own styles (up to 20): `/style` → `➕ Add style`, send a name, then the text.
For example, name `Teacher`, text `Explain each change in two plain sentences.`
The `✏️` button next to a style shows, renames, edits or deletes it.

## Updates

In the chat: Menu → Settings → Updates shows version, commit and changed files, with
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

With containers this also renews their files. A version that cannot run in
containers is refused.

## Way back

```sh
sudo claudebot-update rollback   # previous version
sudo claudebot-update legacy     # the service that existed before the first install
```

With containers, leave them first: `sudo sh /root/claude/install.sh nodocker`.
`legacy` and a `rollback` to an old version are refused until then.

## Security

- Only `ALLOWED_USER` in a private chat is served, for messages and buttons.
  Whoever controls your Telegram account controls the bot: enable two-step
  verification.
- Claude runs commands on your Pi as the user `claudebot`. Do not give that user
  sudo, and keep nothing in its reach that Claude must not see.
- The service is sandboxed (read-only system, no new privileges, memory limit).
- Programs, also Claude, are started by a helper process (`bot/box.py`), which
  also reads and writes the project files for the bot. It runs as the same user;
  this adds no protection yet.

With [containers](#containers-optional):

- Claude cannot read the bot token or the bot's state. It reaches no service of
  the Pi, no home network and no other container. The internet stays open.
- Claude can still read its own login and your Git key: they are in its home.
- Claude may use `sudo` inside its container. Containers share the kernel of the
  Pi, so a kernel bug can break out of them.

Remaining risks (what says "same user" is about the Pi without containers):

- Claude runs as the same user as the bot, so it can read the bot token and the
  bot's state. Use a separate token for every bot.
- Any process of `claudebot`, including Claude, can ask the updater to install
  the pending commit of this repository's `main`. It cannot choose other code.
  Whoever can push to that branch can change the bot.
- The planning lock of the task list stops Claude's editing tools in every work
  mode, not the shell or other tools (for example MCP servers) that can write:
  there you rely on the permission questions and your rules. Claude runs as the
  same user as the bot, so a shell command could forge the task list, an approval
  or the environment. The bot checks its own approvals and marks a task that is
  in progress without one as "started without your approval". The same holds for
  task checks: the shell runs as the bot's user, so forged files stay possible.
  The bot removes the accidental path, not a malicious one.
- In Auto mode, instructions hidden in files or web pages may mislead Claude.
- Messages and files pass through Telegram's servers.
- The state folder keeps short notes of chats (first and last request, last
  answer, with recognised secrets hidden) and unhandled messages as received,
  including those waiting for your choice of a chat.

Details of the units and the updater: [`system/README.md`](system/README.md).

## Development

- [`bot/`](bot): the bot; `box.py` is its helper that starts programs and reads
  and writes project files, still as the same user
- [`voice/`](voice): optional speech recognition
- [`system/`](system): service, updater
- [`docker/`](docker): images for the [containers](#containers-optional)
- [`tests/`](tests): tests, without root, Telegram or Claude

```sh
python3 -m unittest discover -s tests
```

The bot is English only.
