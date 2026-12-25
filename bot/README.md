# Bot

- `bot.py`: Telegram long polling, sessions, Claude Code processes, schedule,
  menus. Standard library only.
- `updates.py`: update status, requests to the updater and `sd_notify`.

`__version__` and `REQUIRES_SYSTEM` are read by the updater with a regular
expression; keep them as plain assignments at the start of a line.

## State

In `$STATE_DIRECTORY` (default `~/.claudebot`):

- `state.json`, previous version in `state.json.bak`. A damaged file is set
  aside as `*.damaged-<time>`. Keys are only ever added: `offset`, `project`,
  `current`, `mode`, `sessions`, `jobs`, `queues`, `uploads`, `running`,
  `interrupted`, `retry`, `skipped`, `later`, `seen_installed`, `seen_failed`,
  `usage`, `warned`, `styles`, `style`, `progress`, `input`, `whatsnew`,
  `cleanup` (auto-delete on or off, default on), `cleanup_since` (no session
  counts as unused since before this time), `waiting` (messages sent without an
  active session, kept until a project is chosen: id to Telegram messages, the
  newest 10). A session may have `seen`, its last
  use, which does not affect the order.
- `outbox.json`: messages that could not be delivered, sent again later.

Conversations themselves are kept by Claude Code in `~/.claude/projects`.

## Behaviour

- While working, the status `polling busy=N` is reported to systemd; the updater
  installs only when N is 0.
- Old inline buttons and old keyboard labels keep working.
- The active session determines the active project. Looking at a project changes
  nothing. A new session is always created in a chosen project; with only one
  project folder it is chosen without asking.
- Every 10 minutes, if switched on, sessions unused for 12 hours are deleted
  with their transcript. Sessions that are running or have queued or scheduled
  messages are kept.
- A progress message is edited by its own thread, at most every 4 s (more slowly
  after a Telegram 429), so Claude's output is always read.
- The prompt style is appended to the user message as a
  `<prompt-style name="…">` block, not as a system prompt, to keep the session's
  prompt cache. `visible()` removes it wherever a prompt is shown.
- Usage comes from `rate_limit_event` in the stream and from
  `claude -p /usage` (in an empty directory, at most every 5 minutes, or every
  30 s with Refresh).

## Environment

Required: `ALLOWED_USER` (your numeric Telegram ID) and `CREDENTIALS_DIRECTORY`
(contains the file `token`).

Optional:

- `PROJECTS_DIR` (default `~/projects`)
- `STATE_DIRECTORY` (set by systemd)
- `MAX_PARALLEL` (default 3): tasks running at the same time, others wait
- `COMMIT_CHECK`: program whose non-zero exit code makes Status show
  "Commit/push: blocked"
- `VOICE_DIR`, `VOICE_LANGUAGES`: see [`../voice`](../voice)
- `CLAUDE_BIN` (default `claude`), `TELEGRAM_API`
- Timing in seconds, mainly for tests: `SCHEDULER_TICK` (5), `RETRY_DELAY` (2),
  `EXIT_GRACE` (30), `CLONE_TIMEOUT` (900), `PROGRESS_EVERY` (4),
  `PROGRESS_IDLE` (15)

Claude and other child processes do not get `ALLOWED_USER`,
`CREDENTIALS_DIRECTORY`, `NOTIFY_SOCKET`, `STATE_DIRECTORY`, `TELEGRAM_API`,
`COMMIT_CHECK` or `MAX_PARALLEL`.
