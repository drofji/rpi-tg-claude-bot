# Bot

- `bot.py`: Telegram long polling, sessions, Claude Code processes, schedule,
  menus. Standard library only.
- `updates.py`: update status, requests to the updater and `sd_notify`.

Everything new belongs into `bot.py`: the updater installs only these two files.

`__version__` and `REQUIRES_SYSTEM` are read by the updater with a regular
expression; keep them as plain assignments at the start of a line.

## State

In `$STATE_DIRECTORY` (default `~/.claudebot`):

- `state.json`, previous version in `state.json.bak`. A damaged file is set
  aside as `*.damaged-<time>`. Keys are only ever added: `offset`, `project`,
  `current`, `mode`, `sessions`, `jobs`, `queues`, `uploads`, `running`,
  `interrupted`, `retry`, `skipped`, `later`, `seen_installed`, `seen_failed`,
  `usage`, `warned`, `roadmap_offered` (plans and finished versions already
  announced), `styles`, `style`, `progress`, `input`, `whatsnew`,
  `tidy` (tidy chat, default on), `carrier`, `carrier_parts`, `level`, `keys` (the
  keyboard menu), `menu` and `notice` (message ids of the only
  menu and remark), `cleanup` (auto-delete on or off, default on), `cleanup_since` (no session
  counts as unused since before this time), `waiting` (messages sent without an
  active session, kept until a project is chosen: id to Telegram messages, the
  newest 10), `config` (`common`: `values`, `rules`, `instructions`;
  `projects`: name to `values`, `rules`, `instructions`, `off` = switched off
  common rule ids, `tips`; `mode`,
  `style` and `cleanup` keep their common value in the top-level keys). A session
  may have `seen`, its last use, which does not affect the order, and `rules`,
  the hash of the Git, work and roadmap blocks Claude last received, and `task`
  (`id`, `phase` `plan` or `work`), the roadmap task it is bound to.
- `roadmap.json` (mode 0600): the plans the user approved,
  `{uid: {task id: digest}}`.
- `outbox.json`: messages that could not be delivered, sent again later.

Conversations themselves are kept by Claude Code in `~/.claude/projects`.

## Behaviour

- `➕ New project` makes the folder itself. Creating or cloning a project drops
  stored settings of an earlier project with the same name.
- The Git page runs `git` from `PATH` in its own thread (one job per project,
  counted as busy), without a terminal prompt and with redacted output. `.gitignore`
  is appended to; removing lines replaces the file atomically, only if it still
  matches the preview (digest), never a symlink or a non-UTF-8 file.
- The session view reads only the last 2 MB of a transcript. Opening a session
  moves its progress message (reporter thread) and sends its open requests
  again (same request id, the old message is deleted).
- While working, the status `polling busy=N` is reported to systemd; the updater
  installs only when N is 0.
- Old inline buttons and old keyboard labels keep working.
- Formatting: `tidy` turns Claude's Markdown into lines before `chunks`; fenced
  code is not touched. Lines starting with `> ` become a quote, lines starting
  with `FOLD` (a private-use character, removed from all incoming text) an
  expandable one; `pieces` keeps the prefix. `fold` shortens long answers
  (setting `fold`), `tile` and `fact` build the screens. If Telegram refuses the
  HTML, `post_html` tries without quotes, then as plain text.
- The active session determines the active project. Looking at a project changes
  nothing. A new session is always created in a chosen project; with only one
  project folder it is chosen without asking.
- Queued prompts are joined into one (`next_batch`, `joined`): up to the next
  slash command, only with the same prompt style, at most 20000 characters.
- Every 10 minutes, if switched on, sessions unused for 12 hours are deleted
  with their transcript. Sessions that are running or have queued or scheduled
  messages are kept.
- With `tidy`, only message ids the bot recorded itself, or the id of the
  message just handled, are deleted. A failed delete or edit changes nothing
  else.
- Exactly one message carries the reply keyboard (`open_level`, state
  `carrier`, `carrier_parts`, `level`), because a client may drop the keyboard
  with its message. `remove_message` refuses it; the old one is deleted only
  after the new one was sent. No other message carries a reply keyboard, also
  not from the outbox.
- Reply buttons only send their text. Fixed labels are in `BUTTONS`, the others
  in state `keys` (text to callback data, newest 300), written before the
  keyboard is sent. An unknown text that looks like a session button is refused
  instead of going to Claude.
- Only the reporter thread replaces the progress message (`Progress.move`);
  `end_progress` also covers a run that ends during the move. A move happens at
  most every 2 s.
- A progress message is edited by its own thread, at most every 4 s (more slowly
  after a Telegram 429), so Claude's output is always read.
- The prompt style is appended to the user message as a
  `<prompt-style name="…">` block, not as a system prompt, to keep the session's
  prompt cache. `visible()` removes it wherever a prompt is shown.
- Command rules reach Claude as `permissions` in `--settings`. Rules with hours
  and deny rules for Bash are also checked by a `PreToolUse` hook,
  `bot.py --hook <base64 JSON>`, which reads no environment and no state. The
  JSON is a list of rules, or `{"rules": […], "agents": {…}}`; for `Agent` calls
  the hook then fills a missing model or effort (`updatedInput`) and refuses
  calls made inside a subagent. It runs before every matching tool, so only
  the few modules it needs are imported before it exits.
- Git settings (`<git-rules>`, projects with Git) and work settings
  (`<work-rules>`, all projects) are appended to the user message only when the
  session has not got them yet (one hash for both; again after compaction);
  `visible()` removes them.
- `bot.py --roadmap CMD` is a tool without settings and state (exit codes: 0 ok,
  1 refused or open tasks, 2 usage, 3 not found, 4 file unusable, 5 locked,
  6 own tracker). `follow()` sets `ROADMAP_DIR` and `ROADMAP_APPROVALS`, not for
  a project with its own tracker.
- `roadmap_delete` (buttons `rmk:`, `rmky:` with a digest of title, text, plan
  and state) removes a task and its approval; `next_id` stays. The tool refuses
  `delete`.
- With a roadmap or a bound session, `compile_rules` allows that command and
  denies editing `ROADMAP.json` and the state folder. In phase `plan` every run
  of the session (also queued and typed messages) has
  `--permission-mode default`, and `Edit`, `Write`, `NotebookEdit` and
  `ExitPlanMode` are denied by permission rules and by the hook. Only
  approve-and-start or "End planning" end the phase.
- `<roadmap-rules>` and `<roadmap-task>` are appended like the Git rules.
  `offer_plans` announces new plans and finished versions after a run.
- Claude is run with stream-json input and `--permission-prompt-tool stdio`.
  Its `control_request` lines (permissions, `AskUserQuestion`, `ExitPlanMode`)
  become messages; a thread per process writes to stdin. Open requests live in
  memory only and count as denied after a restart.
- Stdin is closed after a result once nothing more is expected; with background
  tasks every result is sent as it arrives.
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
  `PROGRESS_IDLE` (15), `IDLE_CLOSE` (0.3), `BACKGROUND_TIME` (3600),
  `TIME_FACTOR` (1, scales the answer and task time limits)

Claude and other child processes do not get `ALLOWED_USER`,
`CREDENTIALS_DIRECTORY`, `NOTIFY_SOCKET`, `STATE_DIRECTORY`, `TELEGRAM_API`,
`COMMIT_CHECK` or `MAX_PARALLEL`.
