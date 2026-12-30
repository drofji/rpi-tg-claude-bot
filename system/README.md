# System files

`install.sh` installs these files as root. Updates never install them: when they
change, pull as root and run `install.sh` again (read the changes first).

- `claudebot.service`: the bot.
- `claudebot-update`: root updater and client (`/usr/local/bin`).
- `claudebot-update.socket`, `claudebot-update@.service`: requests from unprivileged users.
- `claudebot-update-install@.service`: one installation, in its own cgroup.
- `claudebot-update-check.service`, `.timer`: check 3 minutes after boot and every 12 hours;
  also finishes an installation that was interrupted.

## Paths (root owned)

- `/opt/claudebot/releases/<commit>/`, `/opt/claudebot/current`: installed Python files (last 3 kept):
  `bot.py`, `updates.py`, and `kb.py` and `box.py` when the commit has them. The
  bot starts its programs and reads and writes project files through `box.py`,
  as the same user.
- `/var/lib/claudebot-update/`: `status.json`, `candidate.diff` (world readable);
  `private/` holds the bare clone, lock, transaction and the backup of the old unit.
- `/etc/claudebot/config.env`: settings, mode 0600.
- `/run/claudebot-update.sock`: mode 0660, owner `termbot`, group `claudebot`
  (set by `install.sh` in a drop-in; `root` where the user does not exist).

## Commands

```
claudebot-update status | check | update
sudo claudebot-update install HASH | rollback | legacy
```

`rollback` returns to the previous release. `legacy` restores the service file that
existed before the first installation. `bootstrap` and `activate` are used by `install.sh`.

## Permissions

Every member of the socket's group may install, but only the reviewed candidate:
the hash must equal `candidate` in `status.json`.

The socket takes one line: `check` or `install <40 hex>`. The answer is one JSON line.

## Updating

- Root never executes code from the repository. It copies only the files named in the
  updater's profile block, as regular files of at most 1 MB, UTF-8 encoded, and
  compiles them as `nobody` to check the syntax. Optional files (`kb.py`, `box.py`)
  may be absent for the updater; if present, the same checks apply. From 0.32.0
  the bot needs `box.py`.
- System version 2 added the optional files. A release that an older updater made of
  the same commit is completed by `install.sh`.
- The updater waits until no Claude task runs (at most 6 hours, then `timed_out`).
The bot reports `STATUS=polling busy=N` to systemd. While `state` is `installing`,
it queues new messages and runs them once the state has changed.
- After the restart the bot must stay up for 20 seconds and report `polling`,
  otherwise the previous release comes back.
- `REQUIRES_SYSTEM` in `bot.py` above the updater's `SYSTEM_VERSION` blocks the
  installation until `install.sh` has been run again.

## Containers (not installed yet)

These files are prepared for running the bot, Claude and the knowledge service in
containers. **Nothing installs or uses them yet**; plain `install.sh` is unchanged.
(`box.py` is in use, for programs and project files, as a child of the bot with
the same user, not in a container.)

- `claudebot-setup`: behind `install.sh check`, `memory` and `memory undo` (these
  three work today).
- `claudebot-firewall`, `claudebot-firewall.service`: an own nftables table
  `inet claudebot`, loaded before Docker. Commands `apply`, `check`, `print`,
  `remove`. Containers reach no service of the computer, no home network and no
  other container.
- `claudebot-container`: `args NAME` (shows the Docker arguments, no root),
  `run NAME`, `stop NAME`; names `bot`, `claude`, `kb`. `run` refuses while the
  program it starts has no line `CONTAINER = 1`; no program has it yet.
- `claudebot-kb.service`, `claudebot-claude.service`,
  `claudebot-container-bot.service`: one unit per container. The last one is meant
  to replace `claudebot.service`, never to run beside it.
- `../docker/`: the two images.

Constants: bridges `cb-bot` (10.213.71.0/28) and `cb-claude` (10.213.71.16/28), DNS
9.9.9.9 and 1.1.1.1, Claude's user and group 1001 inside, image version 1.

### Memory control

The Raspberry Pi starts without memory control, so memory limits do nothing.

```
sudo sh /root/claude/install.sh check
sudo sh /root/claude/install.sh memory
sudo reboot
sudo sh /root/claude/install.sh memory undo
```

`check` only reads. `memory` adds `cgroup_enable=memory` to
`/boot/firmware/cmdline.txt` and keeps `cmdline.txt.before-claudebot` beside it.
Own memory limits of other services start to count then. `memory undo` removes the
word again. If the Pi does not start: put the card into a computer and copy
`cmdline.txt.before-claudebot` over `cmdline.txt`.

### Limits

- Containers share one kernel with the computer.
- The public address of the router counts as internet: its login page must not
  answer there.
- Whoever may use Docker is as good as root.

## Limits

The installed code is what was pushed to `main`. Whoever can push there decides what
runs after you confirm, so read the diff. The bot and Claude run as the same user, so Claude can read the bot's token and state.
