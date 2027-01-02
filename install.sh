#!/bin/sh
# Installs or updates the system part of the Claude Code bot: sudo sh install.sh
# One of these words does something else and installs nothing: check, memory, memory undo,
# nodocker, selftest, selftest full. The word docker installs and then switches containers on.
# Safe to run again. Run it only from a clone that root owns, for example in /root.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
unset CDPATH
umask 022

name=claudebot
other=termbot
url=https://github.com/drofji/rpi-tg-claude-bot
etc=/etc/$name
opt=/opt/$name
var=/var/lib/$name-update
units=/etc/systemd/system
journal=/var/lib/claudebot-docker/journal.json

die() { echo "Error: $*" >&2; exit 1; }
say() { echo "- $*"; }
ask() {
    printf '%s ' "$1" >&2
    IFS= read -r answer || die "no input"
}

case "$#:${1-}:${2-}" in
    0:: | 1:check: | 1:memory: | 2:memory:undo) ;;
    1:docker: | 1:nodocker: | 1:selftest: | 2:selftest:full) ;;
    *) die "use: sudo sh install.sh, or with one of: check, memory, memory undo, docker, nodocker, selftest, selftest full" ;;
esac

# 1. Only run from a clean clone that nobody but root can change.
[ "$(id -u)" -eq 0 ] || die "run it like this: sudo sh install.sh"
src=$(cd "$(dirname "$0")" && pwd -P)
dir=$src
while :; do
    [ -z "$(find "$dir" -maxdepth 0 \( ! -user root -o -perm -0020 -o -perm -0002 \))" ] ||
        die "$dir must belong to root and must not be writable by others. Clone to /root."
    [ "$dir" = / ] && break
    dir=$(dirname "$dir")
done
[ -z "$(find "$src" \( ! -user root -o -type l -o -perm -0020 -o -perm -0002 \) -print -quit)" ] ||
    die "the clone contains files that are not root's alone. Clone it again as root."
repo() { git -C "$src" -c core.hooksPath=/dev/null -c core.fsmonitor=false "$@"; }
origin=$(repo config --get remote.origin.url) || die "this is not a git clone"
[ "${origin%.git}" = "$url" ] || die "origin is not $url"
changes=$(repo status --porcelain) || die "git status failed"
[ -z "$changes" ] || die "the clone has local changes"
head=$(repo rev-parse --verify HEAD)
word=${1-}
# Installing in the middle of an unfinished switch could start the bot on old files.
if [ -e "$journal" ]; then
    case "$word" in
        "" | docker)
            python3 -IB "$src/system/claudebot-docker" idle ||
                die "an earlier run is not finished: sudo systemctl start claudebot-docker-recover"
            ;;
    esac
fi
if [ -n "$word" ]; then
    command -v python3 >/dev/null || die "python3 is missing"
    case "$word" in
        check | memory) exec python3 -IB "$src/system/claudebot-setup" "$@" ;;
        nodocker | selftest) exec python3 -IB "$src/system/claudebot-docker" "$@" ;;
    esac
    # docker: nothing is installed unless the computer is ready.
    python3 -IB "$src/system/claudebot-docker" preflight || exit 1
fi

for tool in git python3 setpriv systemd-run; do
    command -v "$tool" >/dev/null || die "$tool is missing"
done

# 2. User and secrets. Existing ones are kept without asking.
if ! id "$name" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash "$name"
    say "created user $name"
fi
install -d -m 700 "$etc"
if [ ! -s "$etc/token" ]; then
    stty -echo 2>/dev/null || true
    ask "Bot token from @BotFather (input hidden):"
    stty echo 2>/dev/null || true
    echo >&2
    printf '%s\n' "$answer" | grep -Eqx '[0-9]+:[A-Za-z0-9_-]{30,}' || die "that is not a bot token"
    (umask 077; printf '%s\n' "$answer" > "$etc/token")
fi

# 3. Configuration
if [ ! -e "$etc/config.env" ]; then
    id=$(systemctl show "$name" -p Environment --value 2>/dev/null | tr ' ' '\n' |
        sed -n 's/^ALLOWED_USER=//p')
    if [ -z "$id" ]; then
        ask "Your numeric Telegram user ID:"
        id=$answer
    fi
    printf '%s\n' "$id" | grep -Eqx '[0-9]{5,15}' || die "the user ID must be 5 to 15 digits"
    (umask 077; printf 'ALLOWED_USER=%s\n' "$id" > "$etc/config.env")
    if [ -e /etc/git-policy/check ]; then
        echo "COMMIT_CHECK=/etc/git-policy/check" >> "$etc/config.env"
    fi
fi

# 4. Save the old unit and state once, for "legacy".
install -d -m 755 "$opt" "$opt/releases" "$var"
install -d -m 700 "$var/private" "$var/private/backup"
backup=$var/private/backup
if [ -f "$units/$name.service" ] && [ ! -e "$backup/$name.service" ] &&
    ! grep -q "$opt/current/" "$units/$name.service"; then
    install -m 600 "$units/$name.service" "$backup/$name.service"
    say "saved the old service file"
fi
if [ ! -e "$backup/state.json" ] && [ -e "/var/lib/$name/state.json" ]; then
    # Read as the bot's user: a symlink placed there gives access to nothing else.
    if (umask 077; setpriv --reuid="$name" --regid="$(id -g "$name")" --clear-groups \
        cat "/var/lib/$name/state.json" > "$backup/state.tmp"); then
        mv "$backup/state.tmp" "$backup/state.json"
    else
        rm -f "$backup/state.tmp"
        say "could not save the old state"
    fi
fi

# 5. Updater, its units and the release of this commit
install -m 755 "$src/system/$name-update" /usr/local/bin/$name-update
for unit in "$name-update.socket" "$name-update@.service" "$name-update-install@.service" \
    "$name-update-check.service" "$name-update-check.timer"; do
    install -m 644 "$src/system/$unit" "$units/$unit"
done
# Both bots may connect: termbot as owner of the socket, claudebot through its group.
socket_access() {
    group=root
    getent group claudebot >/dev/null && group=claudebot
    owner=root
    id termbot >/dev/null 2>&1 && owner=termbot
    install -d -m 755 "$units/$1-update.socket.d"
    printf '[Socket]\nSocketUser=%s\nSocketGroup=%s\n' "$owner" "$group" \
        > "$units/$1-update.socket.d/access.conf"
}
socket_access "$name"
if [ -f "$units/$other-update.socket" ]; then
    socket_access "$other"
fi
systemctl daemon-reload
systemctl enable --quiet "$name-update.socket" "$name-update-check.timer"
systemctl restart "$name-update.socket"
if [ -f "$units/$other-update.socket" ]; then
    systemctl restart "$other-update.socket"
fi
# The release must exist before the new service file points to it.
/usr/local/bin/$name-update bootstrap "$head" ||
    die "could not prepare the release. The running bot was not changed."
systemctl start "$name-update-check.timer"

# 6. New service, then restart from outside: this script may run inside the bot.
install -m 644 "$src/system/$name.service" "$units/$name.service"
systemctl daemon-reload
systemctl enable --quiet "$name.service"
# The switch activates the release itself.
if [ "$word" = docker ]; then
    exec python3 -IB "$src/system/claudebot-docker" docker
fi
# With containers their files are renewed too, before the bot restarts.
if [ -e "$units/$name.service.d/container.conf" ]; then
    python3 -IB "$src/system/claudebot-docker" refresh
fi
systemd-run --quiet --collect --on-active=3 /usr/local/bin/$name-update activate

echo
echo "Installed. The Claude bot restarts as soon as no Claude task is running"
echo "(at the latest after 6 hours). It reports \"Updated\" when it runs."
echo "If it does not start, the previous version comes back by itself."
command -v claude >/dev/null || [ -x /home/claudebot/.local/bin/claude ] ||
    echo "Note: the claude program was not found. Install it for the user claudebot and log in."
echo "Manual way back: sudo $name-update rollback (or: legacy)"
