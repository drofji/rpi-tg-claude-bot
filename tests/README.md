# Tests

No root and no network needed:

```
python3 -m unittest discover -s tests
```

- `test_updater.py`: the root updater with a local Git repository; paths, `systemctl`
  and the clock are passed to the constructor. Also the client side in `bot/updates.py`.
- `test_setup.py` (`system/claudebot-setup` and the words of `install.sh`, which
  also runs as a whole with every program replaced),
  `test_firewall.py` (`system/claudebot-firewall`; the real load only where an own
  network namespace is allowed) and `test_container.py`
  (`system/claudebot-container` with a fake Docker, the units' constants and the
  Dockerfiles). Real Docker is not covered.
- `test_docker.py`: `system/claudebot-docker` on the fake computer of
  `fake_machine.py`, with failures and power cuts at every step.
- `test_selftest.py`: `system/claudebot-selftest` with fake commands; the part that
  runs inside a container is only compiled.
- `test_outside.py`: a running bot with `box.py` and `kb.py` started outside of
  it, as with containers.
- `test_box.py`: `bot/box.py` on its own: processes and families, the protocol
  with the real program, ending, command line.
- `BoxClientTests` (in process, the bot's side of `box.py`), `BoxLossTests` and
  `BoxLossPilotTests` (a running bot; `box.py` or the bot dies, or `box.py` is
  missing). Every bot and every Git call in process runs through `box.py`;
  `end_box()` ends the one of a bot loaded in process.
- `test_files.py`: the bot's side of the file requests: every operation against
  the real `box.py`, wrong and late answers, a stopped or killed `box.py`,
  uploads, and what the bot does while files cannot be read.
- Guards against direct access to files that Claude can write:
  `DirectAccessTests` checks the source of `bot.py` against a table of allowed
  calls; every started bot writes any access of its own below `~/projects` or
  `~/.claude` into `direct.log`, which must not exist after a test. A request to
  `box.py` under `lock` fails a test too.
- `test_kb.py`: the knowledge base `bot/kb.py` on its own.
- `test_repo.py`: syntax, `systemd-analyze verify`, and a search for private data
  and non-English text.
- `test_bot.py` compiles `bot.py` once into a temporary folder and every started
  bot runs that code (removed at the end); a changed bot is picked up by the next
  test run, not by one that is already running.
- After every test with a bot, `check_chat()` looks at all messages it sent or
  edited: at most 4 buttons (10 on menu pages), one green or blue button, delete
  buttons alone, menus, progress, files and the keyboard silent, one icon a
  line, no internal words (chat, not session) outside code, and no other reply
  keyboard than the four buttons. Rule 7: at most 10 lines of a phone (permission
  requests 20) and one
  folded quote, counted by the test itself; exempt are requests opened with
  `Read all` or `More` and, with `Long answers: full`, answers. Rule 8: a message
  that loses its last choice buttons says what happened; exempt only where just
  the buttons go (question withdrawn untapped, old button, failed edit, old
  question whose choice another message names). A test that must break a rule sets
  `unchecked` to its number and says why.
- `fake_telegram.py` keeps every message with `silent` and `styles`;
  `no_style = True` refuses button colours like an older Bot API. Nested quotes and
  tags inside code are refused. `history` is
  never cleared.
- `UpdateFrom018Tests` starts the bot on a full state of 0.18.0 and 0.19.0;
  `CleanChatTests` checks what stays in the chat after a run, and that nothing
  is deleted with Tidy chat off.
- `fake_*.py` and the other tests: the bot itself, against local stand-ins. In a
  prompt, `roadmapplan:ID`, `roadmapdone:ID`, `taskdone:ID`, `tasknow`, `suggest`
  and `verdict:ID:ok|bad|see` make `fake_claude.py` call the
  real `bot.py --roadmap`, `termsubmit` the real `bot.py --termbot submit`,
  `offerprojects` the real `bot.py --projects offer`. They call the `bot.py` in
  `BOT_TOOL`, as Claude does, since the tools of another copy refuse.
  `test_bot.py` drops the variables of a chat of the bot (`ROADMAP_DIR`,
  `BOT_SOCKET`, `BOT_TOOL` and so on) when it is loaded.
  `init.json` (tools and MCP servers) is sent as the init event; `earlycompact`
  and `autocompact` report a compaction before or after the first answer.
- The bot writes `state.json`, `context.json`, `runs.jsonl` and `outbox.json`
  into the temporary state folder of each test. In a prompt, `cost` makes
  `fake_claude.py` report turns, tokens and cost.
- The router is off (`ROUTE_MODEL=off`) except in `RouterTests`. For a call with
  `--json-schema`, `fake_claude.py` logs to `route.log` and answers from
  `route.json` (part of the text to targets; `error`: models that fail; `slow`).
- Statistics, self-review and no chains of ideas: `LearningTests` (in process,
  the model call is replaced; no real review was ever run).
- Finished chats leaving the list, their times, order and labels: `SweepTests` (in
  process). `DoneMarkerTests` and `OverTests` (`[[done]]`, questions without
  buttons), `SolvedErrorTests` (Git cannot be read), `ClosedPageTests`.
- Taking a task: `TakeTaskTests`, `TakeOrderPureTests`, `TakeMessageTests`,
  `PilotHolderTests` (in process), `TakeNowTests`, `PlannerChatTests` and
  `NewChatPageTests` (real processes). In a prompt `taskstart:ID` and
  `taskadd:TITLE` make `fake_claude.py` call the task tool.
- Usage gate: `LimitPauseTests` and `LimitGateTests` (in process, exact times). In
  a prompt `usage98`, `usage99`, `week99` and `full99` make `fake_claude.py`
  report those shares of the windows.
- Going on after a limit: `ResumeTests`, and `LimitGateTests` for jobs that are
  overtaken or interrupted. In a prompt `limitnow` and `limitopen` refuse the run
  with and without a reset time, `limitearly` before the transcript is written;
  `chatty` writes a long transcript.
- Going on by itself: `TurnPureTests`, `WaitMarkerTests`, `GoOnTests`,
  `GoOnRaceTests`, `GoOnRestartTests`, `GoOnCommitTests`, `TurnShownTests`,
  `GoneChatTests`. `answers.txt` holds one answer per run of `fake_claude.py`.
  Test bots use `GO_EVERY=3600`; tests of something else switch `goeson` off
  (`stay_still`).
- Chats page: `LookTests` (one icon per state), `RestEndTests`, `ChatPageTests`
  (whole pages with a fixed clock); its refresh is in `RefreshTests`.
- Signs of life: `PulseTests`, `PulseLineTests`, `StatusLineTests`, `FamilyTests`
  and `StopFamilyTests` (real processes), `HangTests`, `HangRaceTests`,
  `HangCommitTests`, `HangCheckTests`, `HangPilotTests` (`HANG_FACTOR=0.002`,
  `WATCH_TICK=0.1`), `SelfCheckTests` and `StuckStartTests`. In a prompt `mute`
  and `mutelate` stay silent until the file `speak`, `muteopen` and `busychild`
  run an idle or busy command, `partial`, `beats` and `retrying` send only those
  events. The files `mutealways`, `mutecommit` and `mutecheck` beside the log
  make every run, commit runs or checks silent.
- Long work and busy chats: `LongLineTests`, `LongRunTests`, `StepLineTests`,
  `WarnTests`, `BusyPureTests`, `BusyMessageTests`, `BusyRoutedTests`,
  `AnswerNow*Tests`, `StopCountTests`, `WhyWaitsTests` and `StatusAsk*Tests`. In
  a prompt `announce` makes `fake_claude.py` announce long work (`announce.txt`
  gives the line), `unread` hangs once before anything is written down, and the
  file `stubborn` makes a `slow` run ignore the first signal. Passing on
  (`PassOn*Tests`, `PassRoutedTests`): `lateread` reads a passed message only
  after its answer, `deaf` never, `silentread` without telling the bot; passed
  lines are logged to `passed.log`.
- In-process tests do not see the updater of the machine.
- Fewer chats near a limit: `ParallelPureTests` (levels, waiting order, due jobs)
  and `SlotStateTests` (places, open requests), both in process, and `LevelTests`
  (stored usage, waiting text, `Run first`, open questions, `Stop`, restart).
- Task list and progress: `TaskPageTests`, `WhereLineTests` and `TaskProgressTests`
  (progress line, first message of a task chat, usual check time, run log).
- Commits: `CommitTapTests` (files on the card, quiet run, `Correct, commit and
  push`), `CommitMatterTests` (one question per project, `[[commit]]`, step
  line), `CommitShownTests` (a tap covers what was shown, deleted chats),
  `CommitLockTests` (tap while locked, `COMMIT_CHECK` switched by a file,
  `COMMIT_DELAY`), `CommitWaitTests` and `HoursEndTests` (times). `FlowCountTests`
  limits the messages and rings of a whole task.
- `StageTableTests` (step line), `NeedsCountTests` (what is counted),
  `AskAgainTests` (question sent again) and `RefreshTests` (menu updates itself;
  `REFRESH_*` shortened).
- Progress page: `ProgressPurePageTests` (bar, percent, colours, count line, in
  process), `ProgressStateTests` (each chat state as on Chats, in process) and
  `ProgressPageTests`.
- Keyboard numbers: `KeyPureTests` (labels, colours, text), `KeyNumberTests`
  (replacement by a running bot), `KeyRenewTests` (hold times, gap, old message)
  and `KeyLeftoverTests` (stop before the deletion, working chats only, a silent
  chat on the Progress page).
- Knowledge base: the other tests run with the setting off unless they set it
  (`CODE` and `InProcess` change the default); `KnowledgeDefaultTests` uses the
  bot as shipped (`SHIPPED`). `KnowledgeTests`, `KnowledgeMissingTests` and
  `KnowledgeUnitTests` (runs and service), on a copy of `bot.py` beside a small
  fake `kb.py` (`die` and `broken` in its folder crash it or keep it from
  starting). What the bot notes and shows is tested against `fake_kb.py`, which
  stands in for the admin socket while the bot's own `kb.py` only waits
  (`WithFakeKb`): `RoadmapLabelTests` (terms and areas), `AuditChangeTests` and
  `AuditQueueTests` (in process), `AuditFlowTests` and `AuditPilotTests`
  (`AUDIT_EVERY=0.1`), `KnowledgePureTests` (in process), `KnowledgeRunTests`
  (what a message carries; a plain file in place of the socket is a service that
  is down), `SaveQuestionTests` and `KnowledgeCheckTests` (what the checker
  gets), `KnowledgePageTests` (pages, search, doubt, odd answers),
  `KnowledgeButtonTests` (the limit of 10 buttons) and `KnowledgeDetailsTests`.
  `KnowledgeRealTests` runs the real `kb.py` as the child of the bot
  (`fake_claude.py`: `kbsave`, with `kbsave.json` it saves through the MCP server).
- `fake_termbot.py`: a fake approval socket (off, hanging, invalid, refusing or
  dropping). The real term bot and the real Claude CLI are not covered.

- Autopilot: `PilotPureTests` (reserves, costs, what never starts, denied
  commands) and `PilotCase` (`PILOT_EVERY=0.2`, `PILOT_NIGHT=off`, prefilled
  usage and `week_use`). `fake_claude.py`: `errored` (the answer is an error result), `writefile:NAME`, `needperm`,
  `needask`, `gatecheck` (the check waits for the file `release`). That the real
  CLI applies the deny rules and hook as tested is not covered; the usage field
  `isUsingOverage` is unverified.

The shell of a run uses the same user as the bot, so a forged roadmap or state
file cannot be ruled out by any test: the bot closes the accidental path, not a
malicious one. Whether the real CLI reports verdicts as asked is unchecked.

Only a real installation can show: the socket, the service restart from inside the
sandbox, and the automatic rollback.
