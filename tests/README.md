# Tests

No root and no network needed:

```
python3 -m unittest discover -s tests
```

- `test_updater.py`: the root updater with a local Git repository; paths, `systemctl`
  and the clock are passed to the constructor. Also the client side in `bot/updates.py`.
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
  `offerprojects` the real `bot.py --projects offer`.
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
- Finished chats leaving the list, their order and labels: `SweepTests` (in
  process).
- Usage gate: `LimitPauseTests` and `LimitGateTests` (in process, exact times). In
  a prompt `usage98`, `usage99`, `week99` and `full99` make `fake_claude.py`
  report those shares of the windows.
- Going on after a limit: `ResumeTests`, and `LimitGateTests` for jobs that are
  overtaken or interrupted. In a prompt `limitnow` and `limitopen` refuse the run
  with and without a reset time, `limitearly` before the transcript is written;
  `chatty` writes a long transcript.
- Signs of life: `PulseTests`, `PulseLineTests`, `StatusLineTests`, `FamilyTests`
  and `StopFamilyTests` (real processes), `HangTests`, `HangRaceTests`,
  `HangCommitTests`, `HangCheckTests`, `HangPilotTests` (`HANG_FACTOR=0.002`,
  `WATCH_TICK=0.1`), `SelfCheckTests` and `StuckStartTests`. In a prompt `mute`
  and `mutelate` stay silent until the file `speak`, `muteopen` and `busychild`
  run an idle or busy command, `partial`, `beats` and `retrying` send only those
  events. The files `mutealways`, `mutecommit` and `mutecheck` beside the log
  make every run, commit runs or checks silent.
- In-process tests do not see the updater of the machine.
- Fewer chats near a limit: `ParallelPureTests` (levels, waiting order, due jobs)
  and `SlotStateTests` (places, open requests), both in process, and `LevelTests`
  (stored usage, waiting text, `Run first`, open questions, `Stop`, restart).
- Commits: `CommitTapTests` (files on the card, quiet run, `Correct, commit and
  push`), `CommitMatterTests` (one question per project, `[[commit]]`, step
  line), `CommitShownTests` (a tap covers what was shown, deleted chats),
  `CommitLockTests` (tap while locked, `COMMIT_CHECK` switched by a file,
  `COMMIT_DELAY`), `CommitWaitTests` and `HoursEndTests` (times). `FlowCountTests`
  limits the messages and rings of a whole task.
- `StageTableTests` (step line), `NeedsCountTests` (what is counted),
  `AskAgainTests` (question sent again) and `RefreshTests` (menu updates itself;
  `REFRESH_*` shortened).
- `fake_termbot.py`: a fake approval socket (off, hanging, invalid, refusing or
  dropping). The real term bot and the real Claude CLI are not covered.

- Autopilot: `PilotPureTests` (reserves, costs, what never starts, denied
  commands) and `PilotCase` (`PILOT_EVERY=0.2`, `PILOT_NIGHT=off`, prefilled
  usage and `week_use`). `fake_claude.py`: `writefile:NAME`, `needperm`,
  `needask`, `gatecheck` (the check waits for the file `release`). That the real
  CLI applies the deny rules and hook as tested is not covered; the usage field
  `isUsingOverage` is unverified.

The shell of a run uses the same user as the bot, so a forged roadmap or state
file cannot be ruled out by any test: the bot closes the accidental path, not a
malicious one. Whether the real CLI reports verdicts as asked is unchecked.

Only a real installation can show: the socket, the service restart from inside the
sandbox, and the automatic rollback.
