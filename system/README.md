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

- `/opt/claudebot/releases/<commit>/`, `/opt/claudebot/current`: installed Python files (last 3 kept).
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
  compiles them as `nobody` to check the syntax.
- The updater waits until no Claude task runs (at most 6 hours, then `timed_out`).
The bot reports `STATUS=polling busy=N` to systemd. While `state` is `installing`,
it queues new messages and runs them once the state has changed.
- After the restart the bot must stay up for 20 seconds and report `polling`,
  otherwise the previous release comes back.
- `REQUIRES_SYSTEM` in `bot.py` above the updater's `SYSTEM_VERSION` blocks the
  installation until `install.sh` has been run again.

## Limits

The installed code is what was pushed to `main`. Whoever can push there decides what
runs after you confirm, so read the diff. The bot and Claude run as the same user, so Claude can read the bot's token and state.
