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
  prompt, `roadmapplan:ID` and `roadmapdone:ID` make `fake_claude.py` call the
  real `bot.py --roadmap`, `termsubmit` the real `bot.py --termbot submit`,
  `offerprojects` the real `bot.py --projects offer`.
- The bot writes `state.json`, `context.json`, `runs.jsonl` and `outbox.json`
  into the temporary state folder of each test. In a prompt, `cost` makes
  `fake_claude.py` report turns, tokens and cost.
- The router is off (`ROUTE_MODEL=off`) except in `RouterTests`. For a call with
  `--json-schema`, `fake_claude.py` logs to `route.log` and answers from
  `route.json` (part of the text to targets; `error`: models that fail; `slow`).
- `fake_termbot.py`: a fake approval socket (off, hanging, invalid, refusing or
  dropping). The real term bot and the real Claude CLI are not covered.

Only a real installation can show: the socket, the service restart from inside the
sandbox, and the automatic rollback.
