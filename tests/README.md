# Tests

No root and no network needed:

```
python3 -m unittest discover -s tests
```

- `test_updater.py`: the root updater with a local Git repository; paths, `systemctl`
  and the clock are passed to the constructor. Also the client side in `bot/updates.py`.
- `test_repo.py`: syntax, `systemd-analyze verify`, and a search for private data
  and non-English text.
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
