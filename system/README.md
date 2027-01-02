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
  as the same user, or in Claude's container.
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
  updater's profile block, as regular files of at most 4 MB, UTF-8 encoded, and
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

## Containers

Optional. Plain `install.sh` installs nothing of it; once they are on, it renews
their files. The [main README](../README.md#containers-optional) says what they do.

```
sudo sh /root/claude/install.sh check
sudo sh /root/claude/install.sh docker
sudo sh /root/claude/install.sh nodocker
sudo sh /root/claude/install.sh selftest
```

Containers are on while `/etc/systemd/system/claudebot.service.d/container.conf`
exists.

### Files

In the clone:

- `claudebot-setup`: behind `check`, `memory` and `memory undo`.
- `claudebot-docker` (`/usr/local/sbin`): switches on and off, renews, recovers.
- `claudebot-selftest` (`/usr/local/sbin`): proves the containers.
- `claudebot-container` (`/usr/local/bin`): `args NAME`, `run NAME`, `stop NAME`,
  `shell`.
- `claudebot-firewall` (`/usr/local/bin`) and `.service`: an own nftables table
  `inet claudebot`, loaded before Docker. Commands `apply`, `check`, `print`,
  `remove`. Containers reach no service of the computer, no home network and no
  other container.
- `claudebot-kb.service`, `claudebot-claude.service`: one unit per container.
- `claudebot-docker-recover.service`: finishes or undoes a switch after a power cut.
- `claudebot-container-bot.service`: not used yet.
- `../docker/`: the two images.

Written on the Pi: the drop-in above, `/etc/tmpfiles.d/claudebot.conf`,
`userns-remap` in `/etc/docker/daemon.json`, the users `claudebot-kb` and
`dockremap`.

### Steps

`docker` first checks, then runs in the unit `claudebot-docker-run`; closing the
terminal does not stop it. Each step is noted before it begins, so it can be undone.

1. Start the installed version without containers.
2. Build the images. Note the other container.
3. Wait until the bot is idle, stop it and `git-later.timer`.
4. Copy the home and the knowledge base, and compare.
5. Switch Docker's user mapping on. Home Assistant is made anew.
6. Install units and firewall, test the containers while the bot is off.
7. Start the bot with the containers and test again.

`nodocker` stops the bot and the containers, copies back, swaps the folders and
switches Docker back. Nothing is deleted: what was on the Pi before is in
`/home/claudebot/before-nodocker-*`, the container folders are renamed to
`*.before-*`. Names you deleted in the container move there too. The moved Home
Assistant container stays stopped, hidden in Docker's other data folder. If Home
Assistant was changed since, Docker keeps the mapping.

If the last step of `docker` fails, it goes back by itself. If even that fails
early, the containers stay on.

With user mapping already on before, other containers are not touched.

### Folders

- `/var/lib/claudebot-home`: Claude's home.
- `/var/lib/claudebot-kb`: the knowledge base.
- `/var/lib/claudebot-docker`: `journal.json`, `log`, `selftest.json`, copies.
- `/run/claudebot`: the sockets between the bot and the containers.

### Limits

- Claude: 5000 MiB RAM, 2048 processes, 3.5 processors.
- Knowledge: 256 MiB RAM, 64 processes, half a processor.
- The bot: 600 MB RAM.
- Bridges `cb-bot` (10.213.71.0/28) and `cb-claude` (10.213.71.16/28), DNS
  9.9.9.9 and 1.1.1.1, user and group 1001 inside, image version 1.
- Containers share one kernel with the computer.
- Claude can read its own login and Git key.
- The public address of the router counts as internet: its login page must not
  answer there.
- Whoever may use Docker is as good as root.

### Repair by hand

```
sudo journalctl -u claudebot-claude -n 20
sudo journalctl -u claudebot-docker-run -n 50
sudo systemctl start claudebot-docker-recover
sudo claudebot-container shell
```

The first shows why a container does not run, the second what the switch did.
`recover` repeats an unfinished or stuck switch or way back. `shell` opens Claude's
container.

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

## Limits

The installed code is what was pushed to `main`. Whoever can push there decides what
runs after you confirm, so read the diff. Without containers the bot and Claude run
as the same user, so Claude can read the bot's token and state.
