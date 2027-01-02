# Bot

- `bot.py`: Telegram long polling, chats, Claude Code processes, schedule,
  menus. Standard library only.
- `updates.py`: update status, requests to the updater and `sd_notify`.
- `kb.py`: the knowledge base, a program of its own (see Knowledge). Standard
  library only.
- `box.py`: starts and ends programs and reads and writes project files for the
  bot, a program of its own (see Programs and files). Standard library only,
  Python 3.11 or newer (`shutil.rmtree` with `dir_fd`).

Everything new of the bot belongs into `bot.py`: the updater installs only
`bot.py`, `updates.py` and the optional files of its profile, such as `kb.py`.

`__version__` and `REQUIRES_SYSTEM` are read by the updater with a regular
expression; keep them as plain assignments at the start of a line.

## State

In `$STATE_DIRECTORY` (default `~/.claudebot`):

- `box.sock` (mode 0600): where `box.py` calls the bot; it listens only while
  one is being started.
- `details.json` (mode 0600, 30 entries): what `🔎 Details` below a message shows
  (callback `dt:ID`, the old `steps:ID` too). Missing or damaged counts as empty.
- `state.json`, previous version in `state.json.bak`. A damaged file is set
  aside as `*.damaged-<time>`. Keys are only ever added: `offset`, `project`,
  `current`, `mode`, `sessions`, `jobs`, `queues`, `uploads`, `running`,
  `marks` (chat id to the size of the transcript when the running prompt was
  handed over, or null), `interrupted`, `retry`, `skipped`, `later`, `seen_installed`, `seen_failed`,
  `usage`, `warned`, `now` (chat id to the time of the tap `Answer now`),
  `passed` (chat id to the messages passed on and not confirmed: `id`, `prompt`,
  `at`), `status_asked` (id to a status answer that still has `Ask Claude`:
  `msg`, `sid`, `at`; newest 10, a day), `first` (the chat marked `Run first`, else empty), `memory` (project to the name of its memory server),
  `routes` (open "Where does this belong?" questions with
  their messages, newest 20), `moves` (the newest 30 routed messages that "Wrong
  place" can move), `routed` (last delivery), `opened` (when you last opened a
  chat), `handoffs` (open requests to the term bot: chat, project,
  reason, id, state, count; never commands), `offers` (prompts Claude offered
  for other projects: chat, message ids, per project the prompt and the new
  chat; the newest 10), `replies` (chat id to the open question behind answer
  buttons: `token`, `labels`, `question`, `message_id`, `rows` of the other
  buttons), `roadmap_offered` (plans and finished versions already
  announced), `checks` (id to a reported task: project, roadmap uid, task id,
  work and checking chat, `phase` `reported`, `verify`, `back`, `commit`,
  `done`, `user` or `stuck`, round, points, message ids, Git base; finished ones
  14 days, at most 30; `pilot` marks a quiet check of the autopilot, `group`
  and `files` a common commit; `loose` a commit without a task, `granted`,
  `only` and `tree` (digest per file) what was tapped, `sent`, `by` and `said`
  the commit run, `mute` (time of the last signal of a commit or check run that
  was ended as silent)), `pilot` (`paused`, `run` (with `mutes`, restarts for
  silence), `trees`: project to its
  own uncommitted files, `skip`, `fails`, `report`, `digest`; `run` has `own` if it works on the bot), `week_use` (day to
  points of the weekly limit, 20 days), `active_at`, `suggestions` (ideas of Claude, 90 days), `styles`, `style`, `progress`, `input`, `whatsnew`,
  `limit_pause` (window, or `hit` for a refused run, to its reset time),
  `tidy` (tidy chat, default on), `carrier`, `carrier_parts`, `level` (only written
  so that a rollback works), `keys` (texts of earlier keyboards), `kb` (version of
  the fixed buttons), `kb_shown` (numbers on them: needs you, working chats, listed chats,
  tidy), `carrier_old` (replaced keyboard messages still to be deleted),
  `carrier_at` (when the keyboard was sent), `nostyle_keys`, `menu`
  and `notice` (message ids of the only menu and remark), `pages` (ids of the last 50 menu messages: only these are edited by a
  tap), `nav` (the live menu and its path, for `⬅️ Back`), `cards` (the last 20
  cards after answers: kind, ident, message ids), `digests` (the last 5 autopilot
  summaries: text, buttons, what was tapped), `asks` (kept message to its
  project question), `nostyle` (bot version in which Telegram refused button
  colours), `decided` (chat id to the decisions no message lists yet), `menu_files`
  (files that go with the menu page), `cleanup` (auto-delete on or off, default on), `cleanup_since` (no chat
  counts as unused since before this time), `waiting` (messages sent without an
  active chat, kept until a project is chosen: id to Telegram messages, the
  newest 10), `config` (`common`: `values`, `rules`, `instructions`;
  `projects`: name to `values`, `rules`, `instructions`, `off` = switched off
  common rule ids, `tips`; `mode`,
  `style` and `cleanup` keep their common value in the top-level keys). A chat
  may have `pilot` (unattended), `seen`, its last use, which does not affect the order, and `rules`,
  the hash of the Git, work and roadmap blocks Claude last received, and `task`
  (`id`, `phase` `plan`, `work` or `check`, `base`: HEAD and the
  changed files when work began), the roadmap task it is bound to, `closed`
  (off the list: its task is finished, or it has no task and was idle; any use
  removes it), `touched` (last opened or used by a button or reply; holds it in
  the list for `TOUCH_GRACE` seconds, a new message removes it), `term` (it got
  the term bot rules), `auto` (result rounds since your last message) and `handed`
  (got its prompt from an offer: it may not offer until your next message).
- Knowledge base, also in `state.json`: `audit_queue` (events that wait for the
  service: `op` `event` or `resolve`, `ref`, project, title, time, author; the
  newest 200), `audit_seen` (project to what was last seen of its task list:
  `uid`, file `mark`, one mark per task, digest of each mirrored task),
  `kb_since` (project to the time from which it is noted), `kb_asked`
  (`uid:task` to the time Claude was asked to save something, newest 200),
  `kb_query` (`scope`, `q`: the last search, for its pages). A session keeps `knew` (`task:phase`
  whose knowledge it has received).
- `roadmap.json` (mode 0600): the plans the user approved,
  `{uid: {task id: digest}}`.
- `inbox` in `state.json`: updates of the user that are not finished (`u`,
  `begun`, `asked`; `route` and `cur` for a message that waits for the router).
  Saved together with `offset`; an entry that was begun is
  only repeated by the user. At most 20 are kept for that.
- `outbox.json`: messages that could not be delivered, sent again later.
- `context.json` (mode 0600): `sent` (message id, chat, project; the newest
  500), `sessions` (goal, last request, last answer, task, time), `closed`
  (automatically deleted chats, 14 days, newest 50), `projects` (first
  paragraph of the README). Written without a model, secrets hidden. A missing
  or damaged file counts as empty. Deleting a chat removes its texts.
- `runs.jsonl` (mode 0600): one line of numbers per run (time, project hash,
  role, model, effort, duration, turns, tokens, cost, outcome (`ok`, `error`,
  `stopped`, `limit`, `hung`, `interrupted`; the last three do not count in
  times), `worked` (seconds without waiting for the user), denials, usage),
  no texts, names or paths; at most 4000 lines. Other roles: `route` (one per
  routed message: `sent`, `asked`, `failed`; `model` `rule` or a model),
  `wrong` (`by`), `verdict` (`ok`, `failed`, `user`, `wrong`, `round`), `pilot`
  (`done`, `stuck`) and `review`. `run_stats()` reads them; `review()` (scheduler,
  `REVIEW_EVERY`) sends only its result to a model.

Conversations themselves are kept by Claude Code in `~/.claude/projects`.

- `kb/` (mode 0700), only once the setting "Knowledge" was on: `know.db`,
  `backups/`, `admin.sock` (bot) and `run.sock` (tools of Claude).

## Knowledge

The setting `knowledge` (`on` by default, common or per project). While it is
on anywhere and `kb.py` is beside `bot.py`, `kb_watch()` runs
`kb.py --serve --dir $STATE_DIRECTORY/kb` as a child with only `PATH`, `LANG`,
`HOME` and `TZ`. It ends when its stdin closes. A crashed service starts again
after 1, 5, 30, then 300 s (from the start again after 10 minutes of life).
With `CLAUDEBOT_RUN` the bot starts and stops nothing: the service runs in its
own container, which systemd looks after; the sockets are `admin/admin.sock` and
`kb/run.sock` below that folder.

`kb_call()` sends one request to `admin.sock` and never raises; it is never
called under `lock`. A run of a
project with the setting on is registered with its `BOT_KEY`, task and role
(`work`, `plan`, `check`, `autopilot`) and ended afterwards; a changed task
registers the same key again, and so does a restarted service; the registration
also names the areas and files of the bound task (`kb_task`). Claude gets
`--mcp-config` with the server `know` (`kb.py --mcp`, key and socket in
`KB_KEY` and `KB_SOCKET`, not in the arguments) and the permission
`mcp__know__*`. The run of a commit tap and the small model calls get nothing.

What the bot notes and shows (section `Knowledge base` of `bot.py`; none of it
while `kb_on()` is false, and `audit_since` then forgets what was seen):

- The thread `audit_loop` compares each changed task list with
  `audit_seen` (`audit_changes`), mirrors the tasks (op `task`, labelled with
  their English terms) and sends the queue in order. Check results, commits,
  handed work and the autopilot are noted where they happen. No title or text of
  the user is sent in these; only the search (`block`) carries file names and
  words of the task.
- `follow()` adds `<knowledge-rules>` (`knowledge_block`, part of the digest of
  the rules, replaces `<memory-rules>`) and `<task-knowledge>` (`task_knowledge`:
  op `block` with the terms, areas, file names and, without terms, words of the
  task; `knowledge_text` renders at most 1,400 characters). The block is not part
  of the digest; `visible()` removes both. A tool that binds a task during a run
  (`bound_extra`: direct order, `start`) appends the same block to its answer and
  asks for missing terms; `note` asks too (`ROADMAP_TERMS`, set with the tools).
  A check gets no records of its own task and, with wishes or decisions, the rule
  to name contradictions as `conflicts` in its verdict (`conflict_points`: each
  is one more failed point; only ids kept in the check's `rules_shown` count).
  On a verdict `add_replaced` asks `saved` for the wishes the task replaced and
  adds them as points for the user; accepted pairs are kept in `kb_asked`. `ask_to_save` (op `saved`) turns the
  first `done` back if the notes match `DECIDED` and nothing was saved.
- Pages (ops `areas`, `records`, `record`, `audit`, `doubt`, all through
  `knowledge_fetch`, which turns a failed or odd answer into a text). Callbacks,
  the first part always the project: `kn:S[:page]` areas, `kna:S:REF:page`
  records of an area (REF: 8 characters of the SHA-1 of its path), `knq:S`
  search, `knf:S:page` results, `knt:S:TASK:page` records of a task, `knr:S:ID`
  one record, `knu:S:a|o:page` audit, `knx:S:ID` doubt. A run that called
  `mcp__know__save` asks `saved` with its run key for the `Details`
  (`saved_lines`, kept as `saved` in `details.json`).

Command line of `kb.py`:

- `--serve --dir DIR`: the service
- `--mcp`: the tools for Claude (`KB_SOCKET`, `KB_KEY`)
- `--check --dir DIR`: integrity and counts
- `--restore FILE --dir DIR`: put a backup back, only while the service is
  stopped (setting off everywhere, or bot stopped); the replaced file is kept
- `--measure`: times with random records

## Programs and files

`box.py SOCKET` starts Claude and the short programs (Git, `/usage`, model
calls, voice, clone, `COMMIT_CHECK`, the release check). The bot runs it as its
child, as the same user. Started directly are only `box.py` itself and
`kb.py --serve`. It also reads and writes every file that Claude can write:
project folders and transcripts.

One `SOCK_SEQPACKET` connection carries one JSON object in each packet, at most
256 KiB. `stdin`, `stdout` and `stderr` are pipes that `box.py` makes and hands
over (`SCM_RIGHTS`). `id` is the number of a program, `re` the number of the
request answered.

| from | message | meaning |
|---|---|---|
| box | `hello` version | first packet, version 2 |
| bot | `start` id, args, cwd, temp, env, in, err, key | `env` adds to the environment of `box.py`; `temp`: a new empty folder; `err`: `out`, `pipe` or `null`; `put`: with `temp`, the name of a file written into it first (contents as memfd) |
| box | `started` re, pid, start | with the pipes: stdin (if `in`), stdout, stderr (if `pipe`) |
| box | `failed` re, errno, text, file | raised in the bot like the error of `Popen` |
| box | `exit` id, code | negative: signal |
| bot | `signal` id, sig | to the process group, not answered |
| bot | `end` re, id, grace, family | TERM, then KILL; `family`: also what the run started |
| bot | `used` re, ids | CPU seconds of everything below each |
| bot | `sweep` re, left | end what a lost `box.py` left behind |
| bot | `look` re, root, paths, digest | at most 100 `[path, start, limit]`: kind, size, time, mode and, with a limit, content; `digest`: SHA-1 instead (at most 20) |
| bot | `list` re, root, path, make, deep, skip, limit | names, kinds and levels of a folder; `make` creates the root; `deep` adds the folders below |
| bot | `write` re, root, path, expect, mode, lock | replaces a file if its SHA-256 is still `expect` (empty: it must not exist); `ok`, `changed` or `locked` |
| bot | `make` re, root, path | one new folder, which must not exist |
| bot | `remove` re, root, path | a file, a link itself or a whole folder; missing is fine |

`end`, `used`, `sweep` and the file requests are answered with `done`, a file
request that fails as a whole with `failed`. Whatever comes from `box.py` is
checked; a wrong packet drops the connection.

Files:

- Contents travel as sealed memory files (memfd) in both directions. The bot
  accepts only a descriptor sealed against writing and resizing, so it never
  holds one of a project file.
- Roots are only `PROJECTS_DIR`, a folder directly in it, or the transcripts.
  Paths below a root are relative, without `.`, `..` or NUL, and no link below
  the root is followed. A project folder that is a link works. A root that is,
  holds or lies in the state folder is refused.
- `ROADMAP.json`: whoever replaces it holds `flock` on `ROADMAP.lock` and has
  compared the content while holding it. The bot holds no lock across requests;
  after `changed` it reads again. `--roadmap` runs on Claude's side and keeps
  direct access (`LocalFiles`).
- Limits: 64 MiB of contents for each request (of a larger transcript only the
  end is shown), 16 MiB for `ROADMAP.json`, 1 MiB for `.gitignore` and
  `.git/info/exclude`.
- The bot's own files (state folder, its code, the token, `/run` sockets) are
  still read directly.
- `box.py` runs four file requests at once and finishes queued writes when the
  bot goes.
- A failure is an error, never "not there". `projects()` then returns
  `known_projects()`, the list last seen, which is no proof that another
  project is gone; where absence would delete something it raises. While
  project files cannot be read, the `.gitignore` pages and `Needs you` say so
  in one line.
- `box.py` runs as the same user: without containers this is no additional
  protection.


In `bot.py` (section `Programs`): `BoxProcess` is used like a `Popen`,
`box_run()` runs a short program to its end, `box_used()` asks for processor
time, `files` (`BoxFiles`) reads and writes files. Never call `start()`, `end()`, `wait()`, `signal()`, `box_ask()`,
`box_used()`, `box_run()`, `file_ask()` or `files` while holding `lock`.

- Lost (it ends, sends wrong data or does not answer for 60 s): every program
  counts as ended. A chat that was working says "The bot lost this chat." and
  offers `Continue`; a finished answer is still delivered. A new `box.py` starts
  after 0.2, 1, 5 or 30 s, and nothing new starts before what the old one left
  has been ended.
- File requests during a loss wait for the new `box.py`; `look` and `list` are
  asked once more, a write whose answer was lost raises and is not repeated.
  From the third failed start in a row they fail at once.
- A file request without an answer (15 s; 60 s for writes, removals and
  digests) fails alone, further ones fail at once for 30 s, and a probe
  replaces `box.py` if it does not answer for 60 s.
- `box.py` ends all its programs when the connection closes, so also when the
  bot dies.
- Health: the bot reports `polling` only after `box.py` has answered once
  (`main()` waits up to 5 s for it). Without a working `box.py` the menu still
  works, starting a program fails with an error, and a new release is rolled
  back by the updater.

### In containers (`CLAUDEBOT_RUN`)

`box.py` and `kb.py` then run in containers of their own and the bot starts
neither. `bot.sock` and `box.sock` are in `$CLAUDEBOT_RUN/bot` (mode 0660);
the bot listens on `box.sock` and accepts only a `box.py` running as the user
`CLAUDEBOT_CLAUDE_UID`. A lost one is awaited again after 0.2, 1, 2 or 5 s.
Claude gets no `ROADMAP_APPROVALS`: `--roadmap show` asks the bot. What comes
from the container is limited: 64 MiB of output of a program, 64 MiB for one
line, 32 calls on `bot.sock` at once.

When a container is missing or restarting:

- Starting a program and file requests wait up to `BOX_WAIT`, then fail.
- Chats that were working end as lost and offer `Continue`.
- Knowledge tools ask Claude to try again; runs are registered again once the
  service is back.
- Menu, settings and updates keep working. At the start the bot reports
  `polling` only once `box.py` has called.
- After `BOX_TELL` without `box.py` the user is told once for each outage, with
  the command that shows the log of the container.

## Behaviour

- Developer switch: setting `develop` (common only), read by `develop_on()`
  before any look at the disk. `is_bot_source()` and `own_project()` find the
  sources, `is_bot()` is the wider check (name or updater file) behind
  `pilot_never()`. `setting_offered()` decides what a settings page holds
  (`develop` and `review` on the page `dev`); `set_develop()` removes the stored
  autopilot values of the bot's folders (before switching on, after switching
  off). Ideas about the bot (`SELF_RULE`, `tool_suggest`) and the review
  (`review_target()`) need it.
- A run gets `BOT_TOOL`, the real path of the running `bot.py`; `foreign_copy()`
  makes the tools (`--roadmap`, `--termbot`, `--projects`) of any other copy
  refuse.
- Autopilot page: `pilot_view()` (disk, never under the lock) gives per project
  why it cannot be used and whether it is on; `pilot_label()` (state only) is
  the `off`/`on`/`paused` of the menu button. The run in `state["pilot"]` has
  `own` (it works on the bot; missing = no), so ending it needs no disk.
  Unattended runs there get further deny rules (`compile_rules`).
- Autopilot (section `Autopilot` of `bot.py`, setting `autopilot`, per project
  only): `pilot_tick` (scheduler, `PILOT_EVERY`, own thread, one at a time) drives
  `state["pilot"]["run"]`; `pilot_gate` checks limits, `pilot_blocked` the project.
  `pilot_watch` ends running runs. Unattended runs have `progress.pilot`: rules
  `PILOT_DENY`, requests denied, nothing sent. Behaviour: see the root README.
- `➕ New project` makes the folder itself. Creating or cloning a project drops
  stored settings of an earlier project with the same name.
- The Git page runs `git` from `PATH` in its own thread (one job per project,
  counted as busy), without a terminal prompt and with redacted output. `.gitignore`
  is appended to; adding and removing lines replaces the file atomically. Removing
  works only if it still matches the preview (digest), never on a symlink or a
  non-UTF-8 file.
- The chat view reads only the last 2 MB of a transcript. Opening a chat
  sends its shown request
  again (same request id, the old message is deleted).
- Requests of one chat are shown one at a time (`open_request`, `settle`):
  the oldest is the front, the others are `waiting` (no message, no time limit).
  With the tidy chat a decided permission message is handed over to the next
  request; its allow and deny buttons count only after `TAP_GUARD`. The counter lives in
  `series` (memory only). `close_requests` marks all as `dropped` first.
- A permission request higher than `REQUEST_LINES` (`whole_request`, `unread`)
  is cut: `Allow`, `Deny` and `Read all` (`rq:ID:v`, `read_all`). `y` is accepted
  and noted as `(not read in full)`; `decide` refuses `a` for it, and `Always`
  skips waiting ones. `item["read"]` is set only after the whole request was
  shown. `where_line` (task or chat) is read once when the request is made,
  outside the lock. Permission messages are sent with `full=True`. Decided
  permission requests become receipt lines (`put_receipt`); questions and
  plans keep their text (`kept_text`).
- Signal: every event of the CLI except `keep_alive` and `tool_progress` sets
  `Progress.signal`; `--include-partial-messages` (`PARTIAL_EVENTS`) makes each
  piece of a message one. `pulse()` (pure) turns silence, processor use (from
  `/proc`, read by `box.py`, commands only), open tools and their own time limits, and open
  requests into the status line.
- `watcher` (own thread, every `WATCH_TICK`): two `hung` readings in a row call
  `cut_hung` (autopilot: `pilot_mute`), or `tell_silent` with `silence` =
  `tell` (callback `hung:SID`). `cut_hung` refuses with an open request or a
  fresh signal. `after_hang` puts `UNSTUCK` (or the prompt, if it never
  arrived) first in the queue, at most `HANG_RESTARTS` times in a row; a stop,
  a usage limit and a finished result win.
- `terminate(proc, family=True)` (Stop, time limit, cut) also ends what the run
  started: its descendants and every process with its `BOT_KEY`. `box.py` does
  it.
- A dead worker thread is cleaned up by `worker_lost`. `guard` ends the process
  with status 1 if `lock` cannot be taken for `LOCK_WAIT`, after leaving the file
  `stuck` in the state folder; the next start reports it and systemd does the
  restart.
- A due job stays in `jobs` until `pass_on` removes it in the same save as what
  replaces it. Limit jobs start one at a time: `resumed` holds the next one until
  Claude answers in the one before (`RESUME_WAIT`, 120 s, at most). While an
  update is installed they wait.
- Long work: `<long-rules>` (`long_text`, not for checks and the autopilot)
  asks for a `[[long: MINUTES | step; step]]` line; `take_long` removes it and
  keeps the last usable one. `step_of` counts from the plan of the task, else the
  to-do list. `usual_work` reads `worked` from `runs.jsonl`; `long_line`,
  `limit_pace` and `stacked` build the work message.
- `why_waits` (pure, from `wait_facts`) is the one reason shown for a chat that
  stands still; `commit_holds` looks up locked commits outside the lock.
- Busy chats: `why_not_now` decides what is offered. Callbacks `now:SID`
  (`answer_now`), `pass:SID` (`pass_now`), `sq:ID` (`ask_claude`). `Answer now`
  notes `now`, ends the run and orders the queue (`behind_answer`): the user's
  messages, `GO_ON`, the bot's own requests. The message of that run carries
  `<user-interrupted>` at its end while `GO_ON` waits (also for a usage pause).
  The order and the mark are saved together, so a crash keeps one of both;
  after a restart the chat is interrupted and `Continue` follows that order.
- Pass it on: the message is written to the running CLI with its own `uuid`
  (`--replay-user-messages`) and marked in `passed`. It leaves the queue only
  with proof of receipt: the replay event with that `uuid`, or after the run its
  entry in the transcript (`settle_passed`). Without proof it goes next.
- Status questions (`status_question`: the whole message is a known phrase; or
  the router's kind `status` for a short one) are answered by `answer_status`.
- While working, the status `polling busy=N` is reported to systemd; the updater
  installs only when N is 0.
- Old inline buttons and old keyboard labels keep working.
- Router: `route` queues a plain message with its inbox entry (not begun, so a
  restart routes it again); one thread handles the queue in order. `quick_target`
  decides without a model, else `ask_router` runs `claude -p` in an empty
  temporary folder, in its own process group, killed on timeout and shutdown
  (10 s, then the other model 8 s; a failed one is skipped for 1 h, both: 10 min;
  none while a task waits for a usage limit). A confidence under 80 asks. Entries
  are released only once the message is delivered or saved in `routes` or
  `waiting`. Files without a caption wait in memory with their entry. Runs are
  logged with role `route`.
- Replies (`take_reply`): every message that belongs to a chat is recorded
  (`send(about=sid)`, `remember`). Quotations and notes go to Claude as
  `<quoted-message>` and `<session-context>` blocks without angle brackets in
  their content; `visible()` removes them.
- `run_profile` picks model and effort: `planmodel`/`planeffort` while a task is
  planned, else `model`/`effort`.
- Formatting: `tidy` turns Claude's Markdown into lines before `chunks`; fenced
  code only loses its list indentation. Lines starting with `> ` become a quote, lines starting
  with `FOLD` (a private-use character, removed from all incoming text) an
  expandable one, `CODE` after `FOLD` marks a line of code in it; `pieces` keeps
  the prefix. `fold` shortens long answers (setting `fold`), `fit` holds every
  message of `send`, `show` and `replace` to `MAX_LINES` (`height`) unless
  `full`; opened permission requests pass it (`stacked` does the same for the
  work message). `tile` and `fact` build the screens. If Telegram refuses the
  HTML, `post_html` tries without quotes, then as plain text. Fenced code and
  whole-line commands (`bare_command`) become monospace that copies with a tap.
- The active chat determines the active project. Looking at a project changes
  nothing. A new chat is always created in a chosen project; with only one
  project folder it is chosen without asking.
- Queued prompts are joined into one (`next_batch`, `joined`): up to the next
  slash command, only with the same prompt style, at most 20000 characters.
- Every 10 minutes, if switched on, chats unused for 12 hours are deleted
  with their transcript. Chats that are running or have queued or scheduled
  messages, or a task in progress (or unreadable), are kept.
- Going on by itself: `whose_turn` (pure) says who moves next, from the `turn`
  of the task binding (`ended`, `n`, `step`, `halt`, `wait`). `go_on` starts a
  job of kind `go`, at most `GO_MOST` times without a new finished step, called
  after a run, after a commit card and by `go_tick` (every `GO_EVERY` seconds).
  `turn_case` is shared with the pages; `turn_needs`, `chat_moves` (a fact of
  `why_waits`, the only source of the words) and the chat
  buttons show the result, `go_tapped` is the button. `[[wait: ...]]` is read by
  `split_wait`. A task in progress without a chat: `rmi`, `rmin`, `rmj:...:open`.
- `sweep_sessions` takes finished chats off the list (`session_state`): task done
  or dropped, or, with auto-delete on, idle for `rest_age`: 10 minutes if nothing
  was ever written (`untouched`, also the open chat), 30 minutes if solved
  (`over`), else 2 hours. Chats of a task in progress or an unreadable list stay,
  as do those that wait for the user. Everything that can wait in a chat must be
  part of `session_open`. It runs after each run, with the task checks and after
  a task is finished or dropped by a button. A closed chat comes back only if its
  task is in progress or its plan waits and no other chat has it. Roadmaps are
  read outside the lock.
- `expired` deletes only what left the list, 12 hours after `closed` (autopilot
  and check chats: 12 hours unused). `show_closed` (`closed:PAGE`) lists them.
- `split_done` reads `[[done]]`, asked for only in chats without a task; `over`
  is set if nothing is asked, refused, offered or left uncommitted (`solved`);
  `[[commit]]` without a question sets it too, the commit card holds the chat.
  `ask` marks a question without buttons (`asks_user`, listed in Needs you).
  Both are removed when the next run starts, except the run after a commit tap.
  `task["ok"]`: plan approved, not started.
- Taking a task: `take_order` (pure) recognises the order, `take_message` picks
  the task and chat, `take_now` starts, plans or reserves (`wants`, started by
  `take_wanted`, after a restart by `take_all_wanted`). `take_task` gives a task
  to a chat under the lock `taking` (taken before `lock`): `task_holder` says who
  has it, `chat_for` picks a chat, another one gets `TaskTaken`. `about` holds
  the tasks Claude added or planned in a chat. The new chat page is
  `show_new_chat` with `free_tasks` (`tn:`, `tw:`). The buttons of "Which task?" (`tt:`, `tz:`) go on with the text order: a plan
  without approval is reserved and gets its card. "Something is wrong" also goes through `take_task`; if another
  chat has the task by now, the words go there.
- Decisions of the user are noted in `decided` when they are made (a quiet check
  run: `choices` of its check; a job after a usage limit: `decided`) until a
  "Details" has them.
- An open answer question is `replies[sid]`; its `rid` names the stored
  "Details" of the message. `close_answer` notes the user's answer there as
  `choice`: from then on the message ends with it and has no buttons. Only
  `deliver_message` passes `typed` to `submit`.
- Height: `height`, `fold` (answers), `fit` (guard of `send`, `show`,
  `replace`; also leaves at most one folded quote) and `tucked(top, rest, tail)`
  for pages: `rest` goes into the quote only if the whole is too high. A new
  page puts state, target and warnings into `top`. `dp:SID:1` and `dp:SID:0`
  open and close `Details` on a chat page (`show_chat_details`).
- With `tidy`, `deliver` and `finish_message` close the menu (`nav.close` while it
  is younger than `MENU_GRACE` or waits for input; the scheduler closes it).
- With `tidy`, only message ids the bot recorded itself, or the id of the
  message just handled, are deleted. A failed delete or edit changes nothing
  else.
- One message carries the fixed buttons (`send_keyboard`, state `carrier`),
  because a client may drop the keyboard with its message. It is sent once per
  `KEYBOARD` version, again for `/start` and when its numbers change, never
  edited; `remove_message` refuses it and the old one goes only after the new one
  was sent: new id and old ids (`carrier_old`) are saved together, then
  `drop_old_keyboards` deletes them, also at the next start. No other message carries a reply keyboard, also not from the outbox.
  `keys_lock` lets one at a time be sent; never take it while holding `lock`.
- State of a chat in lists: `look_of` turns the kind of `why_waits` (or, without
  a reason, what the chat does) into a key of `LOOKS`: icon, word and group
  (`works`, `you`, `auto`, `rest`). No other place chooses an icon for a chat.
  `rest_end` tells when chats that rest go on, `summary_lines` counts the groups,
  `chats_view` draws the page; its key has no running minutes, so that
  `refresh_menu` edits an open page only after a real change.
- Numbers on the keyboard: `renew_keys` (refresher thread) replaces the message.
  A new `Needs you` number must hold `KEYS_SETTLE` (20 s), replacements are
  `KEYS_GAP` (30 s) apart and counts are taken every `KEYS_COUNT` (10 s) at most;
  nothing within `REFRESH_QUIET` of a user action or while input is awaited. A
  smaller `Needs you` number or list of chats uses `KEYS_SOON` (2 s) instead of
  all these times, unless the last replacement failed. `Chats` shows
  working/listed: chats that work now (`session_state`) and all of `chat_list`.
  A new working number and a longer list must hold `KEYS_CHATS` (20 s). A `kb_shown` of an earlier version (no total) is read with total -1
  and replaced. With tidy chat a message older than `CARRIER_AGE` (40 h)
  is replaced too, as Telegram may refuse to delete it after 48 h. `button_target`
  accepts a fixed label with any number, current or not; anything else is text.
- Menu pages are drawn by `show` with inline buttons; `bk:FALLBACK` goes back
  along `nav`, else to the fallback. New callbacks: `bk`, `newp:PAGE` (projects
  of New), `npl:ID:PAGE` (projects for a kept message), `projs:PAGE`,
  `tasks:PAGE`, `stp:PAGE` (styles), `stops` (kept for old buttons), `dt:ID`, `rq:ID:m` and `rq:ID:b`
  (More and back), `pj:ID:l:0` (choose an offer), `ap:l:PAGE`. `lv:*` buttons of
  earlier versions open the matching page; lists have 6 entries a page.
- Progress (`show_tasks`, page `tasks`): `project_progress` reads all task lists
  first, then the state. `sides_of` says for each task whether you, Claude or
  nobody moves next (chat by `task_sides`, as on Chats; else `check_side`; else
  left without a chat); the task lists use it too (`task_group`, `count_lines`
  over `task_counts`). `task_colour`, `task_group`, `check_side`, `bar_cells`,
  `open_counts` and `percent` are pure.
- Cards: after a run `next_card` sends at most one (plan, offer, idea, finished
  version); the rest stays unmarked and is listed in Needs you. An offer is
  final once marked `shown`. An open task check is its own card.
- Decided cards: `settle_message` edits the last part to one line (`one_line`),
  forgets the card and removes the other parts in a tidy chat; if the edit
  fails, a notice carries the line. Check cards keep their text (`tap_card`,
  key `tapped` of the check, dropped with the next question); `tap_digest` does
  the same for the autopilot summary, `tapped_below` for Retry, Continue and
  Send again (also noted as `choice` of the stored details).
- Sound: `send`, `notice` and `show` are silent unless `sound=True`; only answers,
  questions, permission requests and errors ring.
- Colours are never stored: `keyboard` derives them from the callback
  (`button_style`), one green or blue button per message. If Telegram refuses
  `style`, `api` repeats once without and remembers it in `nostyle`, for the
  reply keyboard separately in `nostyle_keys`.
- Reply buttons only send their text. Fixed labels are in `BUTTONS`, the others
  in state `keys` (text to callback data, newest 300), written before the
  keyboard is sent. An unknown text that looks like a chat button is refused
  instead of going to Claude.
- Only the reporter thread replaces the progress message (`Progress.move`);
  `end_progress` also covers a run that ends during the move. With Tidy chat off an old
  progress message is not deleted but edited to a last line (`retire_progress`). A move happens at
  most every 2 s, and only after the user wrote to that chat.
- `submit(line=, move=)` notes in `arrivals` (memory only) what the work message
  says about a prompt and its undo; `take_arrivals` hands them to the run of
  that prompt. Routed messages of one batch are merged into the newest move.
  `hold_for_limit` renames the prompts, so that they are found again. Without a
  work message the undo is sent as a notice.
- A progress message is edited by its own thread, at most every 4 s (more slowly
  after a Telegram 429), so Claude's output is always read.
- The prompt style is appended to the user message as a
  `<prompt-style name="…">` block, not as a system prompt, to keep the session's
  prompt cache. `visible()` removes it wherever a prompt is shown.
- Answer buttons (`qa:TOKEN:INDEX`): `split_reply` takes the closing
  `[[reply: …]]` line out of Claude's text (also in history), `yes_no` is the
  fallback. An entry in `replies` is taken once under the lock; `submit`,
  `deliver` and deleting a chat remove it and the buttons.
- Command rules reach Claude as `permissions` in `--settings`. Rules with hours
  and deny rules for Bash are also checked by a `PreToolUse` hook,
  `bot.py --hook <base64 JSON>`, which reads no environment and no state. The
  JSON is a list of rules, or `{"rules": […], "agents": {…}}`; for `Agent` calls
  the hook then fills a missing model or effort (`updatedInput`) and refuses
  calls made inside a helper. It runs before every matching tool, so only
  the few modules it needs are imported before it exits.
- Git settings (`<git-rules>`, projects with Git) and work settings
  (`<work-rules>`, all projects) are appended to the user message only when the
  chat has not got them yet (one hash for both; again after compaction);
  `visible()` removes them.
- `bot.py --roadmap CMD` is a tool without settings and state (exit codes: 0 ok,
  1 refused or open tasks, 2 usage, 3 not found, 4 file unusable, 5 locked,
  6 own tracker). `follow()` sets `ROADMAP_DIR` and `ROADMAP_APPROVALS`, not for
  a project with its own tracker.
- Progress line: `renew_stage` caches stage and `progress_line` on the
  `Progress`; a finished Bash call with `--roadmap` marks them stale and the
  reporter renews them once. `runs.jsonl` lines may carry `task` (number only);
  `usual_check` reads the `check` runs from it.
- Optional task key `step` (plan step finished last), set by `note ID --step N`.
  "Still open" of a maybe done task is kept in `roadmap_offered` as
  `uid:id:still` with the number of moves.
- `bot.py --roadmap note ID` (text on stdin) adds to the optional task key
  `notes` (`at`, `text`; last 20, 500 characters, secrets blanked; format stays
  1, not part of the approval). `task_notes` puts them into `<roadmap-task>` in
  the phases `plan` and `work`, up to 4000 characters, outside the digest of the
  blocks, so a new note alone sends nothing again.
- `<memory-rules>`: `note_memory` reads `tools` and `mcp_servers` of the
  `system/init` event and keeps the server with `mem_search` and `mem_save` per
  project in the state key `memory` (forgotten only when no server is
  `pending`). Not added for autopilot runs, checks and commands.
- Compaction is Claude Code's own; on `compact_boundary` the blocks are sent
  again with the next message. The Compact button is gone, `/compact` and the
  old button label still work.
- `roadmap_delete` (buttons `rmk:`, `rmky:` with a digest of title, text, plan
  and state) removes a task and its approval; `next_id` stays. The tool refuses
  `delete`.
- `roadmap_outside` (buttons `rmf:`, `rmfy:` with the same digest) marks an
  unstarted task done for work outside the roadmap, without any check. It sets
  the key `outside` (removed by Reopen); such a task never counts as unapproved.
- `start`, `done`, `add` with `"now": true`, `suggest` and `verdict` of that tool go
  through `bot.sock` to the bot (`TASK_OPS`); outside a run they are refused.
  A task keeps the extra key `origin: direct`; the file format stays 1.
- `task_step` moves a check on at the end of a run; the scheduler repeats it
  every `TASK_EVERY` seconds (restarts, commits made later). Git is looked at
  every `PUSH_POLL` seconds while something is missing (`git_done`).
- Needs you: `needs_items` gives what is counted and what can wait. `refresher`
  (own thread, woken by `menu_dirty` from `save`, requests and `menu_tick`)
  edits an open menu, "Needs you" or list of chats when its list changed (`refresh_menu`:
  never a new message, `nav` stays). `menu_draw` keeps it apart from `show`;
  never take it while holding `lock`. `ask_again` resends an answer question.
- `stage` (pure) and `stage_of` (reads the disk, never under the lock) give the
  step line.
- Commit: only `commit_lead` of a project has a card, for `commit_asking`
  (`group`, `listed`: the files drawn). `grant_commit` stores exactly those.
  `send_commit` sends one request for all granted checks to one idle chat
  (`commit_request`), waits while `commit_blocked`, asks again if a file changed
  (`tree`) and withdraws the tap if all chats are gone. `commit_over` judges the
  run, which is quiet (`progress.quiet`) and never joined with a user message.
  `[[commit]]` (`split_commit`, `offer_commit`) makes a `loose` check.
- Unless the tracker is the project's own, `compile_rules` allows that command and
  denies editing `ROADMAP.json` and the state folder. In phase `check` the edit
  tools, `git commit` and `git push` are denied too, in the normal work mode.
  In phase `plan` every run
  of the chat (also queued and typed messages) has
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
- Tools of a run: `bot.py --termbot submit|status` and `bot.py --projects
  list|offer` talk to `bot.sock` (0600) in the state folder, with `BOT_SOCKET`
  and a per-run `BOT_KEY`.
- Offers: `<project-rules>` is added when the setting is on and there is another
  project. An offer is saved when the tool is called and shown after the run
  (buttons `pj:`); `npa:` starts one chat per project named in a waiting
  message.
- Term bot: only the running bot
  opens the term bot's socket. `hello` (2 s) at start, when settings open and every
  sixth poll. A request is saved as `sending` before it is sent and never sent
  again. Results become jobs of kind `termbot`; they run alone, after a `limit`
  job of the chat. `<termbot-rules>` is appended last, only while active.
- Usage comes from `rate_limit_event` in the stream and from
  `claude -p /usage` (in an empty directory, at most every 5 minutes, or every
  30 s with Refresh).
- The gate: `note_pause` and `limit_hit` fill `limit_pause`, `limit_until` is the
  latest reset plus `LIMIT_DELAY`. `submit`, `worker` and a run that waited for a
  slot turn prompts into `limit` jobs (`hold_queue`); `ask_router` and
  `pilot_gate` make no model call. From 45 % `usage_tick` keeps the numbers
  fresh while there is work.
- Places: `allowed_parallel` gives the number of chats from the stored usage and
  `MAX_PARALLEL`. `take_slot` gives a free place to the first of `wait_order`
  (callback `first:ID` sets `first`); a chat with an open request holds none.
  A `limit` job may carry its `step`. `pilot_gate` starts nothing while a level
  is active.

## Environment

Required: `ALLOWED_USER` (your numeric Telegram ID) and `CREDENTIALS_DIRECTORY`
(contains the file `token`).

Optional:

- `PROJECTS_DIR` (default `~/projects`)
- `STATE_DIRECTORY` (set by systemd)
- `MAX_PARALLEL` (default 5): most chats working at the same time, others wait;
  usage levels can lower it
- `COMMIT_CHECK`: program whose non-zero exit code makes the Git page show
  "Commit/push: blocked" and keeps the bot from asking for a commit
- `VOICE_DIR`, `VOICE_LANGUAGES`: see [`../voice`](../voice)
- `CLAUDE_BIN` (default `claude`), `TELEGRAM_API`
- `BOX_WAIT` (default 20 s): how long a start or a file request waits for
  `box.py`
- `CLAUDEBOT_RUN` (e.g. `/run/claudebot`) and `CLAUDEBOT_CLAUDE_UID` (e.g.
  `1234`): set by the installer when `box.py` and `kb.py` run in containers; see
  Programs and files
- `BOX_TELL` (default 180 s): with `CLAUDEBOT_RUN`, so long without `box.py`
  before the user is told
- `ROUTE_MODEL` (`haiku`, `sonnet` or `off`, default `haiku`): default of the
  setting "Choosing the chat"
- `TASK_EVERY` (default 60 s), `PUSH_POLL` (default 300 s): looks at open task
  checks and at Git while a commit or push is missing
- `AUDIT_EVERY` (default 10 s): between two looks at the task lists for the
  knowledge base; lower only for tests
- `PILOT_EVERY` (default 60 s): steps of the autopilot; `PILOT_NIGHT=off`: its
  summaries also at night (tests)
- `MENU_GRACE` (default 60 s): a menu used more recently stays open after an
  answer until it has been idle this long
- `COMMIT_DELAY` (default 120 s): a remembered commit starts this long after
  the lock ended
- `REFRESH_SETTLE` (1), `REFRESH_GAP` (3), `REFRESH_QUIET` (5), `REFRESH_TICK`
  (10): seconds for the self-updating menu; lower only for tests
- `KEYS_SETTLE` (20), `KEYS_CHATS` (20), `KEYS_GAP` (30), `KEYS_COUNT` (10), `KEYS_SOON` (2): seconds for the numbers
  on the keyboard; lower only for tests
- `KB_TICK` (1 s, between two looks at the knowledge service), `KB_FACTOR` (1,
  scales its restart delays); lower only for tests
- `TAP_GUARD` (default 1 s): see requests under Behaviour; lower only for tests
- `TERMBOT_SOCKET` (default `/run/termbot-approval.sock`), `TERMBOT_POLL`
  (default 10 s between status checks; lower only for tests)
- Timing in seconds, mainly for tests: `SCHEDULER_TICK` (5), `RETRY_DELAY` (2),
  `EXIT_GRACE` (30), `CLONE_TIMEOUT` (900), `PROGRESS_EVERY` (4),
  `PROGRESS_IDLE` (15), `IDLE_CLOSE` (0.3), `BACKGROUND_TIME` (3600, silence
  of background work after the answer), `TIME_FACTOR` (1, scales the answer and
  task time limits), `WATCH_TICK` (5), `LOCK_WAIT` (300), `HANG_FACTOR` (1,
  scales the times of the signal), `PASS_GRACE` (15, stdin stays open at
  least this long after a message was passed on)

Claude and other child processes do not get `ALLOWED_USER`,
`CREDENTIALS_DIRECTORY`, `NOTIFY_SOCKET`, `STATE_DIRECTORY`, `TELEGRAM_API`,
`COMMIT_CHECK`, `MAX_PARALLEL`, `TASK_EVERY`, `PUSH_POLL`, `TERMBOT_SOCKET`, `TERMBOT_POLL`,
`ROUTE_MODEL`, `PILOT_EVERY`, `PILOT_NIGHT`, `TAP_GUARD`, `MENU_GRACE`,
`TOUCH_GRACE`, `COMMIT_DELAY`, `GO_EVERY`, `HANG_FACTOR`, `WATCH_TICK`, `LOCK_WAIT`,
`AUDIT_EVERY`, `KB_TICK`, `KB_FACTOR`, `BOX_WAIT`, `BOX_TELL`, `PASS_GRACE`,
`CLAUDEBOT_RUN`, `CLAUDEBOT_CLAUDE_UID` or
`REFRESH_*`.
