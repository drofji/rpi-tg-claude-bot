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
  `interrupted`, `retry`, `skipped`, `later`, `seen_installed`, `seen_failed`.
- `outbox.json`: messages that could not be delivered, sent again later.

Conversations themselves are kept by Claude Code in `~/.claude/projects`.

## Behaviour

- While working, the status `polling busy=N` is reported to systemd; the updater
  installs only when N is 0.
- Old inline buttons and old German keyboard labels keep working.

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
  `EXIT_GRACE` (30), `CLONE_TIMEOUT` (900)

Claude and other child processes do not get `ALLOWED_USER`,
`CREDENTIALS_DIRECTORY`, `NOTIFY_SOCKET`, `STATE_DIRECTORY`, `TELEGRAM_API`,
`COMMIT_CHECK` or `MAX_PARALLEL`.
