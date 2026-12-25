#!/usr/bin/env python3
# LANGUAGE RULE: this bot is ALWAYS in English. Every message, button, command description, log line and comment must be written in English, whatever language the user or developer writes in.
"""Telegram front end for the Claude Code CLI. Standard library only."""
import base64
import json
import re
import shlex
import sys
import time

# ---------------------------------------------------------------- Command rules, also run as a hook
# Everything up to the hook's exit is pure: no environment, no state. Only the imports above: the hook
# runs before every command, the rest is imported after it.

DAYS = "Mon Tue Wed Thu Fri Sat Sun".split()
PUNCTUATION = ";&|()<>\n`"
WRAPPERS = {"env": ("-u", "-C"), "command": (), "exec": (), "nohup": (), "nice": ("-n",),
            "sudo": ("-u", "-g", "-p", "-C", "-h", "-r", "-t"), "timeout": ("-s", "-k"),
            "xargs": ("-n", "-I", "-P", "-L", "-d", "-a", "-E", "-s")}    # options that take a value
SHELLS = ("bash", "sh", "dash", "zsh")
LEADING = ("if", "then", "else", "elif", "do", "while", "until", "!", "{", "time", "$")
GIT_VALUES = ("-C", "-c", "--git-dir", "--work-tree", "--namespace")


def parse_hours(text):
    """'Mon-Fri 8-17' -> (weekdays 0-6, from minute, to minute), or None."""
    day = "(?:" + "|".join(DAYS) + ")"
    span = f"{day}(?:\\s*-\\s*{day})?"
    m = re.fullmatch(rf"(?:(daily|{span}(?:\s*,\s*{span})*)\s+)?(\d{{1,2}})(?::(\d\d))?\s*-\s*"
                     rf"(\d{{1,2}})(?::(\d\d))?", str(text).strip(), re.I)
    if not m:
        return None
    start_h, start_m, end_h, end_m = (int(x or 0) for x in m.groups()[1:])
    start, end = start_h * 60 + start_m, end_h * 60 + end_m
    if start_m > 59 or end_m > 59 or start >= 1440 or end > 1440 or start == end:
        return None
    days = set()
    if not m[1] or m[1].lower() == "daily":
        days.update(range(7))
    else:
        names = [d.lower() for d in DAYS]
        for part in m[1].lower().split(","):
            first, _, last = part.partition("-")
            a = names.index(first.strip())
            b = names.index(last.strip()) if last else a
            days.update((a + n) % 7 for n in range((b - a) % 7 + 1))
    return frozenset(days), start, end


def hours_text(parsed):
    days, start, end = parsed
    runs = []
    for day in sorted(days):
        if runs and runs[-1][-1] == day - 1:
            runs[-1].append(day)
        else:
            runs.append([day])
    names = []
    for run_ in runs:
        if len(run_) > 2:
            names.append(f"{DAYS[run_[0]]}-{DAYS[run_[-1]]}")
        else:
            names += [DAYS[d] for d in run_]
    return f"{','.join(names)} {start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}"


def in_hours(text, now=None):
    parsed = parse_hours(text)
    if not parsed:
        return False
    days, start, end = parsed
    now = now or time.localtime()
    day, minute = now.tm_wday, now.tm_hour * 60 + now.tm_min
    if start < end:
        return day in days and start <= minute < end
    # Overnight hours belong to the day they start.
    return day in days and minute >= start or (day - 1) % 7 in days and minute < end


def shell_commands(text, depth=0):
    """The simple commands in a shell line as token lists; ValueError if it cannot be split."""
    if depth > 5:
        raise ValueError("nested too deeply")
    text = text.replace("\\\n", "")
    text = re.sub(r"((?<!<)<<(?!<)-?\s*(['\"]?)(\w+)\2[^\n]*\n).*?\n\s*\3(?=\s|\)|$)", r"\1", text,
                  flags=re.S)    # the content of here-documents is data
    lexer = shlex.shlex(text, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace, lexer.commenters, lexer.whitespace_split = " \t\r", "", True
    commands, words, redirect = [], [], False
    for token in lexer:
        if token and not token.strip(PUNCTUATION):
            redirect = "<" in token or ">" in token
            if not redirect:
                commands += command_variants(words, depth)
                words = []
            continue
        if redirect:    # the target of a redirect
            redirect = False
            continue
        words.append(token)
        inner = []
        if "$(" in token:
            inner.append(token[token.index("$(") + 2:token.rfind(")")])
        elif "`" in token:
            inner += token.split("`")[1::2]
        for part in inner:
            commands += shell_commands(part, depth + 1)
    return commands + command_variants(words, depth)


def command_variants(words, depth):
    """A command as written and as what it really runs (without wrappers and git options)."""
    found = []
    while words:
        while words and (words[0] in LEADING or re.match(r"[A-Za-z_]\w*=", words[0])):
            words = words[1:]
        if not words:
            break
        program, rest = words[0].rsplit("/", 1)[-1], words[1:]
        found.append([program] + rest)
        if program == "git":
            n = 0
            while n < len(rest) and rest[n].startswith("-"):
                n += 2 if rest[n] in GIT_VALUES else 1
            if n:
                found.append(["git"] + rest[n:])
        if program in SHELLS:
            flag = next((n for n, w in enumerate(rest) if re.fullmatch(r"-[a-z]*c[a-z]*", w)), None)
            if flag is not None:
                script = next((w for w in rest[flag + 1:] if not w.startswith("-")), "")
                found += shell_commands(script, depth + 1)
        if program == "eval":
            found += shell_commands(" ".join(rest), depth + 1)
        if program not in WRAPPERS:
            break
        n = 0
        while n < len(rest) and (rest[n].startswith("-") or re.match(r"[A-Za-z_]\w*=", rest[n])):
            n += 2 if rest[n] in WRAPPERS[program] else 1
        words = rest[n + (program == "timeout"):]
    return found


def rule_matches(pattern, tool, given):
    """Does a rule such as 'Bash(git push *)', 'WebFetch' or 'mcp__x*' cover this tool call?"""
    name, bracket, content = pattern.partition("(")
    content = content[:-1]
    if name != "Bash" or tool != "Bash":
        if bracket:
            return False    # left to the native rule
        if name.endswith("*"):
            return tool.startswith(name[:-1])
        return tool == name or name.startswith("mcp__") and tool.startswith(name + "__")
    if not bracket:
        return True
    regex = re.escape(re.sub(r"[\"']", "", content)).replace(r"\*", ".*")
    if regex.endswith(r"\ .*"):
        regex = regex[:-4] + r"(\s.*)?"
    command = str(given.get("command") or "")
    try:
        found = shell_commands(command)
    except Exception:    # cannot be split: look for the words anywhere
        words = re.findall(r"[^\s\"';&|()<>$`]+", command)
        found = []
        for n in range(len(words)):
            found += [words[n:]] + command_variants(words[n:][:1] + words[n + 1:], 5)[1:2]
    return any(re.fullmatch(regex, re.sub(r"[\"']", "", " ".join(tokens)), re.S) for tokens in found)


def hook_decision(rules, event, now=None):
    """The reason why the rules block this tool call, or None."""
    tool = str(event.get("tool_name") or "")
    given = event.get("tool_input")
    given = given if isinstance(given, dict) else {}
    for rule in rules:
        deny, hours = rule["action"] == "deny", rule.get("hours")
        if hours and in_hours(hours, now) != deny or not hours and not deny:
            continue
        if rule_matches(rule["pattern"], tool, given):
            why = f"is {'not allowed' if deny else 'allowed only'}" + (f" {hours}" if hours else "")
            return (f"Blocked by a rule in the Telegram bot: `{rule['pattern']}` {why}. "
                    "Do not work around this, tell the user.")
    return None


def agent_input(agents, given):
    """The input of an Agent call with the missing model and effort filled in, or None if unchanged."""
    kind = given.get("subagent_type")
    role = "planner" if kind == "Plan" else "worker" if kind in (None, "", "general-purpose", "claude",
                                                                  "Explore") else None
    wanted = agents.get(role) if role else None
    missing = {k: v for k, v in (wanted or {}).items() if not given.get(k)}
    return {**given, **missing} if missing else None


def hook_answer(config, event, now=None):
    """What the hook has to say about a tool call, or None. config: the rules, or {"rules", "agents"}."""
    rules, agents = (config, None) if isinstance(config, list) else (config.get("rules", []), config.get("agents"))
    reason = hook_decision(rules, event, now)
    call = agents and event.get("tool_name") == "Agent"
    if not reason and call and event.get("agent_id") and not agents.get("nested", True):
        reason = ("Blocked by a setting in the Telegram bot: subagents must not start subagents. "
                  "Do this part yourself.")
    if reason:
        return {"permissionDecision": "deny", "permissionDecisionReason": reason}
    given = event.get("tool_input")
    updated = agent_input(agents, given) if call and isinstance(given, dict) else None
    return {"updatedInput": updated} if updated else None


def hook_main(argument):
    """PreToolUse hook: print a deny decision, a changed input or nothing. Never fails."""
    try:
        answer = hook_answer(json.loads(base64.b64decode(argument)), json.load(sys.stdin))
        if answer:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **answer}}))
    except Exception:
        pass
    return 0


if __name__ == "__main__" and sys.argv[1:2] == ["--hook"]:
    sys.exit(hook_main(sys.argv[2] if len(sys.argv) > 2 else ""))

import collections  # noqa: E402
import datetime  # noqa: E402
import fnmatch  # noqa: E402
import hashlib  # noqa: E402
import html  # noqa: E402
import http.client  # noqa: E402
import os  # noqa: E402
import queue  # noqa: E402
import select  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
import uuid  # noqa: E402
import zoneinfo  # noqa: E402
from pathlib import Path  # noqa: E402

# realpath: the running release must not change when the "current" symlink moves.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import updates  # noqa: E402

__version__ = "0.6.0"
REQUIRES_SYSTEM = 1


def number(name, default):
    try:
        return type(default)(os.environ.get(name) or default)
    except ValueError:
        return default


HOME = Path.home()
PROJECTS = Path(os.environ.get("PROJECTS_DIR") or HOME / "projects")
STATE_DIR = Path(os.environ.get("STATE_DIRECTORY") or HOME / ".claudebot")
STATE_FILE = STATE_DIR / "state.json"
BACKUP_FILE = STATE_DIR / "state.json.bak"
OUTBOX_FILE = STATE_DIR / "outbox.json"
TRANSCRIPTS = HOME / ".claude" / "projects"
CLAUDE = os.environ.get("CLAUDE_BIN") or "claude"
API = os.environ.get("TELEGRAM_API") or "https://api.telegram.org"
VOICE = Path(os.environ.get("VOICE_DIR") or HOME / ".local/share/claudebot-voice")
COMMIT_CHECK = os.environ.get("COMMIT_CHECK")
MAX_PARALLEL = max(1, number("MAX_PARALLEL", 3))
TICK = number("SCHEDULER_TICK", 5.0)
RETRY_DELAY = number("RETRY_DELAY", 2.0)
EXIT_GRACE = number("EXIT_GRACE", 30.0)
CLONE_TIMEOUT = number("CLONE_TIMEOUT", 900.0)
PROGRESS_EVERY = number("PROGRESS_EVERY", 4.0)    # least time between two progress edits
PROGRESS_IDLE = number("PROGRESS_IDLE", 15.0)     # edit at least this often (running time)
IDLE_CLOSE = number("IDLE_CLOSE", 0.3)            # quiet time after an answer before stdin is closed
BACKGROUND_TIME = number("BACKGROUND_TIME", 3600.0)    # longest silence of background work
TIME_FACTOR = number("TIME_FACTOR", 1.0)          # shortens the answer and task limits in tests
ALLOWED = int(os.environ["ALLOWED_USER"])
TOKEN = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "token").read_text("utf-8-sig").strip()

# Never handed to child processes.
PRIVATE_ENV = ("CREDENTIALS_DIRECTORY", "ALLOWED_USER", "NOTIFY_SOCKET", "STATE_DIRECTORY",
               "TELEGRAM_API", "COMMIT_CHECK", "MAX_PARALLEL")

MODES = {
    "auto": ("🤖 Auto", "Claude works on its own, risky actions are checked."),
    "acceptEdits": ("✏️ Edit files only", "Claude may only edit files."),
    "plan": ("📋 Plan only", "Claude plans and changes nothing."),
}
COMMANDS = {
    "menu": "Main menu",
    "projects": "Projects and their sessions",
    "new": "New session in a chosen project",
    "sessions": "Show and switch sessions",
    "rename": "Rename the session: /rename Text",
    "history": "History of the current session",
    "compact": "Compact the session",
    "delete": "Delete the current session",
    "stop": "Stop the running task",
    "status": "Show status",
    "mode": "Choose the work mode",
    "newproject": "Create a project: /newproject NAME",
    "clone": "Add a project: /clone URL",
    "in": "Send later: /in 5h Text",
    "at": "Send at a time: /at 18:30 Text",
    "jobs": "Scheduled messages",
    "settings": "Settings",
    "style": "Choose the prompt style",
    "usage": "Usage limits",
    "help": "Short guide",
}
KEYBOARD = (("📁 Projects", "💬 Sessions", "➕ New"),
            ("🎛 Settings", "📊 Usage", "⛔ Stop"),
            ("☰ Menu",))
BUTTONS = {
    "📁 Projects": "projects",
    "💬 Sessions": "sessions",
    "➕ New": "new",
    "🎛 Settings": "settings",
    "📊 Usage": "usage",
    "⛔ Stop": "stop",
    "☰ Menu": "menu",
}
# Keyboards of earlier versions stay usable.
LEGACY_BUTTONS = {
    "➕ New session": "new",
    "ℹ️ Status": "status",
    "📁 Projekte": "projects",
    "➕ Neue Session": "new",
    "⛔ Stopp": "stop",
    "☰ Menü": "menu",
}
ANSWER_IN = " Answer in the language of the user's message."
STYLES = {    # id: (name, instruction)
    "std": ("Standard", ""),
    "improve": ("✨ Improve", "First rewrite the request into a precise task (goal, context, limits, "
                "acceptance criteria), show it in at most 5 lines, then carry it out. Do not change its "
                "meaning or add scope. Name real ambiguities." + ANSWER_IN),
    "thorough": ("🔍 Thorough", "Check carefully, consider edge cases and test your work. "
                 "Say what you could not verify." + ANSWER_IN),
    "brief": ("⚡ Brief", "Give the shortest useful answer." + ANSWER_IN),
    "ask": ("❓ Ask first", "If anything is unclear, first ask at most 3 questions and change "
            "nothing." + ANSWER_IN),
}
MAX_STYLES, MAX_NAME, MAX_TEXT, INPUT_TIME = 20, 30, 2000, 600
BLOCK = re.compile(r'\n*<prompt-style name="[^"\n]*">\n.*?\n</prompt-style>\s*$', re.S)
DETAILS = {"normal": "Normal", "detailed": "Detailed", "compact": "Compact"}
REMOTE_URL = re.compile(r"(?:https://[\w.-]+/|git@[\w.-]+:)[\w./-]*?([\w.-]+?)(?:\.git)?/?")    # no credentials
WINDOWS = {"five_hour": ("5h", "5-hour window"), "seven_day": ("week", "Week (all models)")}
MODELS = {"default": "Default", "opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku"}
EFFORTS = {"default": "Default", "low": "Low", "medium": "Medium", "high": "High"}
WHEN = {"asked": "when I ask", "done": "when work is finished", "never": "never"}
WORK_HOURS = "Mon-Fri 08:00-17:00"
WORKERS = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus", "default": "Like the session"}
YES_NO = {"yes": "yes", "no": "no"}
GROUPS = {"claude": "🤖 Claude", "work": "🤝 Work", "git": "🌿 Git", "perm": "🔐 Permissions",
          "sess": "💬 Sessions"}
SETTINGS = {    # name: (title, group, {value: label}, default); every one can differ per project
    "mode": ("Work mode", "claude", {k: v[0] for k, v in MODES.items()}, "auto"),
    "style": ("Prompt style", "claude", None, "std"),    # options: built-in and own styles
    "model": ("Model", "claude", MODELS, "default"),
    "effort": ("Effort", "claude", EFFORTS, "default"),
    "delegate": ("Subagents", "work",
                 {"sparing": "Delegate the work", "auto": "Claude decides", "off": "None"}, "sparing"),
    "execmodel": ("Worker model", "work", WORKERS, "sonnet"),
    "execeffort": ("Worker effort", "work", EFFORTS, "low"),
    "planmodel": ("Planner model", "work", WORKERS, "opus"),
    "planeffort": ("Planner effort", "work", EFFORTS, "medium"),
    "parallel": ("Subagents at once", "work", {n: n for n in "1234"}, "2"),
    "nested": ("Subagents of subagents", "work", YES_NO, "no"),
    "planfirst": ("Plan big tasks first", "work", YES_NO, "yes"),
    "subsessions": ("Claude inside Claude", "work", {"ask": "ask", "allow": "allow", "deny": "deny"}, "ask"),
    "phone": ("Short answers for the phone", "work", YES_NO, "yes"),
    "verify": ("Check work before finishing", "work", YES_NO, "yes"),
    "readme": ("Keep READMEs current", "work", YES_NO, "no"),
    "commit": ("Commit", "git", WHEN, "asked"),
    "push": ("Push", "git", WHEN, "asked"),
    "message": ("Commit messages", "git", {"short": "one short line", "free": "free"}, "short"),
    "language": ("Message language", "git",
                 {"same": "like earlier commits", "en": "English", "chat": "like the chat"}, "same"),
    "author": ("Author", "git", {"me": "only me, no mention of Claude", "free": "free"}, "me"),
    "hours": ("Commit/push blocked", "git", {"off": "never", WORK_HOURS: "Mon-Fri 08-17"}, "off"),
    "approvals": ("Approvals", "perm", {"ask": "ask me", "deny": "deny automatically"}, "ask"),
    "answer": ("Answer time limit", "perm", {"15m": "15 min", "1h": "1 h", "6h": "6 h"}, "1h"),
    "cleanup": ("Auto-delete after 12 h", "sess", {"on": "on", "off": "off"}, "on"),
    "tasktime": ("Longest task time", "sess",
                 {"off": "no limit", "30m": "30 min", "1h": "1 h", "3h": "3 h", "6h": "6 h"}, "off"),
}
SECONDS = {"15m": 900, "30m": 1800, "1h": 3600, "3h": 10800, "6h": 21600}
ACTIONS = {"allow": "✅", "ask": "❓", "deny": "⛔"}
SUGGESTIONS = (("ask", "rm -rf *"), ("ask", "git push --force *"), ("ask", "git reset --hard *"),
               ("ask", "sudo *"), ("deny", "shutdown *"), ("deny", "reboot *"), ("deny", "mkfs*"),
               ("allow", "npm test *"), ("allow", "git status *"), ("allow", "git diff *"))
MAX_RULES = 100
MAX_OWN = 1500    # characters of own instructions per scope
DELEGATION = ("delegate", "execmodel", "execeffort", "planmodel", "planeffort", "parallel", "nested",
              "planfirst")    # what a profile sets
PROFILES = tuple((name, {**{n: SETTINGS[n][3] for n in DELEGATION}, **changes}) for name, changes in (
    ("💸 Sparing", {}),
    ("⚖️ Balanced", {"delegate": "auto", "execeffort": "medium", "planeffort": "high", "parallel": "3"}),
    ("🔬 Thorough", {"execmodel": "opus", "execeffort": "high", "planeffort": "high", "parallel": "3"}),
    ("🧍 Alone", {"delegate": "off"})))
# Only what can really only read; where an option writes a file, an ask rule covers it.
RULE_SETS = {    # id: (name, ((action, pattern), ...))
    "read": ("👀 Read-only without asking",
             tuple(("allow", p) for p in ("git status *", "git diff *", "git log *", "git show *",
                                          "git ls-files *", "git rev-parse *", "ls *", "pwd", "wc *", "du *",
                                          "df *", "stat *", "which *"))
             + tuple(("ask", f"git {what} *--output*") for what in ("diff", "log", "show"))),
    "risky": ("🛟 Ask before risky",
              tuple(("ask", p) for p in (
                  "rm -r *", "rm -R *", "rm -rf *", "rm -fr *", "rm --recursive *", "git push *--force*",
                  "git push -f *", "git push * -f *", "git reset --hard *", "git clean *", "sudo *",
                  "apt install *", "apt remove *", "apt purge *", "apt-get install *", "apt-get remove *",
                  "apt-get purge *", "dpkg -i *", "snap install *", "npm install -g *", "npm i -g *",
                  "pip install *--break-system-packages*", "chmod -R *", "chmod * -R *", "dd *", "mkfs*",
                  "shutdown *", "reboot *", "systemctl *"))),
    "secrets": ("🔒 Protect secrets",
                tuple(("deny", f"Read({p})") for p in (
                    "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/id_rsa*", "**/id_ecdsa*",
                    "**/id_ed25519*", "~/.ssh/**"))),
}
GIT_SENTENCES = {
    "commit": "- Commit: ", "push": "- Push: ",
    "when": {"asked": "only when the user asks.",
             "done": "when a piece of work is finished and tested, without asking.", "never": "never."},
    "message": {"short": "- Commit messages: one short, concrete line of at most about 70 characters."},
    "language": {"same": "- Language of commit messages: that of the earlier commits.",
                 "en": "- Language of commit messages: English.",
                 "chat": "- Language of commit messages: that of the chat."},
    "author": {"me": "- The user is the only author: no Co-Authored-By line, no mention of Claude, "
                     "do not change the Git identity."},
}
RULES_BLOCK = re.compile(r'\n*<git-rules>\n.*?\n</git-rules>\s*$', re.S)
WORK_BLOCK = re.compile(r'\n*<work-rules>\n.*?\n</work-rules>\s*$', re.S)
HELP = """**How it works**
Just write: your message goes to Claude in the current session.
📁 Projects: sessions, 🌿 Git, ⚙️ own settings, ➕ New project. 💬 Sessions: all of them.
➕ New: fresh session, you choose the project.
🎛 Settings: mode, style, subagents, Git, permissions. 📊 Usage: your limits.
🔐 Claude asks for permission and shows questions with buttons.
⛔ Stop: end the running task. ☰ Menu: everything else.
/newproject Name or /clone URL adds a project. /rename Title renames the session.
/in 5h Text or /at 18:30 Text sends a message later.
Files and voice messages can be sent directly."""
WHATS_NEW = """**What's new in 0.6.0**
🤝 Settings → Work: subagents, their models, own instructions, profiles.
On by default: Claude delegates to subagents and asks before running `claude`.
📜 Command rules → 💡 Suggestions: ready-made sets.
From 0.5.0: approvals and questions with buttons, project settings, Git rules.
From 0.4.0: choose the project of a new session; unused ones go after 12 h."""
NEW_TITLE = "New session"
UNNAMED = (NEW_TITLE, "Neue Session")
CONTINUE = "Continue the last task exactly where you left off."
LATER = {"1h": "in 1 h", "3h": "in 3 h", "8am": "tomorrow 08:00"}
YEAR = 365 * 86400
PAGE = 8
MAX_WAITING = 10    # unanswered project choices that keep their messages
WAITING_TIME = 3600    # messages this close together share one choice
CLEANUP_AGE = 12 * 3600    # sessions unused this long are deleted (if switched on)
CLEANUP_EVERY = 600
# Messages starting with these carry results and are never overwritten by a menu.
NO_EDIT = ("✅", "⚠", "⏸", "⏳", "🔐", "❓", "📋")

lock = threading.RLock()
slot_free = threading.Condition(lock)
voice_lock = threading.Lock()    # one transcription at a time
report_lock = threading.Lock()
outbox_lock = threading.RLock()
view = threading.local()         # message that the current button press may edit
running = {}      # session id -> Popen, or None while starting
stopped = set()
resumed = set()   # sessions restarted after a usage limit, one at a time
lanes = {}        # session id -> input waiting behind a download or transcription
slots = set()     # sessions that currently run Claude
clones = set()
git_busy = set()    # projects with a Git command of the Git page running
ignore_picks = {}    # project -> chosen .gitignore templates
started_at = {}   # session id -> start of the running task
progresses = {}   # session id -> Progress
run_steps = {}    # id -> (title, steps) of the last finished runs
requests = {}     # id -> open permission request, question or plan of a running task
answered = collections.deque(maxlen=100)    # ids closed recently: a second tap stays silent
stop_notes = {}   # session id -> why the bot stopped it
views = {}        # message id -> name of the view it shows
usage_refresh = {"running": False, "tried": 0.0}
polled = False
last_report = None
last_cleanup = float("-inf")    # time.monotonic() of the last cleanup
closing = False


def redact(text):
    return str(text).replace(TOKEN, "***") if TOKEN else str(text)


def log(*parts):
    print(redact(" ".join(str(p) for p in parts)), flush=True)


def child_env():
    return {k: v for k, v in os.environ.items() if k not in PRIVATE_ENV}


# ---------------------------------------------------------------- Telegram

class TelegramError(RuntimeError):
    def __init__(self, message, network=False, code=None, retry_after=0):
        super().__init__(redact(message))
        self.code, self.retry_after = code, retry_after
        self.network = network    # True: worth sending again later


def request(req, what, timeout=30, attempts=4):
    """One Telegram request with retries for network trouble and flood limits."""
    for attempt in range(attempts):
        last = attempt == attempts - 1
        wait = RETRY_DELAY * 2 ** attempt
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)["result"]
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read())
            except (ValueError, OSError, http.client.HTTPException):
                body = {}
            retry = (body.get("parameters") or {}).get("retry_after")
            temporary = e.code == 429 or e.code >= 500
            if not temporary or last:
                raise TelegramError(f"{what}: {e.code} {body.get('description')}", temporary,
                                    e.code, retry or 0) from None
            if retry:
                wait = retry + min(1, RETRY_DELAY)
        except (OSError, ValueError, KeyError, http.client.HTTPException) as e:
            if last:
                raise TelegramError(f"{what}: {e!r}", True) from None
        time.sleep(wait)


def api(method, _timeout=30, _attempts=4, **params):
    req = urllib.request.Request(f"{API}/bot{TOKEN}/{method}", json.dumps(params).encode(),
                                 {"Content-Type": "application/json"})
    return request(req, method, _timeout, _attempts)


def quiet(method, **params):
    """A call whose failure does not matter."""
    try:
        return api(method, _attempts=2, **params)
    except TelegramError as e:
        log("ignored:", e)


def to_html(text):
    """Small Markdown subset to Telegram HTML."""
    out = []
    for i, part in enumerate(re.split(r"```[^\n`]*\n?(.*?)```", text, flags=re.S)):
        part = html.escape(part, quote=False)
        if i % 2:
            out.append(f"<pre>{part}</pre>")
        else:
            part = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", part)
            part = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", part)
            out.append(re.sub(r"(?m)^#{1,6} +(.+)$", r"<b>\1</b>", part))
    return "".join(out)


def units(text):
    """Length as Telegram counts it (UTF-16 code units)."""
    return len(text.encode("utf-16-le", "replace")) // 2


def pieces(line, size):
    while units(line) > size:
        cut = size
        while units(line[:cut]) > size:
            cut -= (units(line[:cut]) - size + 1) // 2
        space = line.rfind(" ", cut // 2, cut)
        cut = space + 1 if space > 0 else cut
        yield line[:cut]
        line = line[cut:]
    yield line


def chunks(text, size=3500):
    """Split for Telegram; a code block that is cut gets closed and opened again."""
    current, fence = [], None
    length = 0

    def body():
        return "\n".join(current + (["```"] if fence else [])).strip("\n")
    for line in text.split("\n"):
        for piece in pieces(line, size - 100):
            if current and length + units(piece) + 5 > size and current != [fence]:
                yield body()
                current = [fence] if fence else []
                length = units(fence) + 1 if fence else 0
            current.append(piece)
            length += units(piece) + 1
            if piece.count("```") % 2:
                fence = None if fence else piece[piece.index("```"):][:40]
    if body().strip():
        yield body()


def keyboard(rows):
    return {"inline_keyboard": [[{"text": t[:60], "callback_data": d} for t, d in row]
                                for row in rows]}


def reply_keyboard():
    return {"keyboard": [[{"text": t} for t in row] for row in KEYBOARD],
            "resize_keyboard": True, "is_persistent": True}


def send_part(part, markup, attempts=4):
    try:
        return api("sendMessage", _attempts=attempts, chat_id=ALLOWED, text=to_html(part),
                   parse_mode="HTML", link_preview_options={"is_disabled": True}, **markup)
    except TelegramError as e:
        if e.network:
            raise
        return api("sendMessage", _attempts=attempts, chat_id=ALLOWED, text=part, **markup)


def send(text, rows=None):
    """Send a message. What cannot be delivered now is kept in the outbox."""
    parts = list(chunks(text)) or ["(empty)"]
    markups = [{}] * (len(parts) - 1) + [{"reply_markup": keyboard(rows) if rows else reply_keyboard()}]
    msg = None
    for n, part in enumerate(parts):
        try:
            msg = send_part(part, markups[n])
        except TelegramError as e:
            log("send failed:", e)
            if not e.network:
                raise
            with outbox_lock:
                box = read_outbox() + [[p, m] for p, m in zip(parts[n:], markups[n:])]
                write_json(OUTBOX_FILE, box[-100:])
            return None
    return msg


def read_outbox():
    try:
        box = json.loads(OUTBOX_FILE.read_text("utf-8"))
        return box if isinstance(box, list) else []
    except (OSError, ValueError):
        return []


def flush_outbox():
    with outbox_lock:
        box = read_outbox()
        while box:
            try:
                send_part(*box[0], attempts=1)
            except TelegramError as e:
                if e.network:
                    return
                log("dropped undeliverable message:", e)
            box.pop(0)
            write_json(OUTBOX_FILE, box)


def show(text, rows=None, name=None):
    """Menus and confirmations replace the message whose button was pressed."""
    message_id, view.edit = getattr(view, "edit", None), None
    if message_id and units(text) < 3500:
        try:
            api("editMessageText", _attempts=2, chat_id=ALLOWED, message_id=message_id,
                text=to_html(text), parse_mode="HTML", link_preview_options={"is_disabled": True},
                reply_markup=keyboard(rows or []))
            view.shown = message_id
            views[message_id] = name
            return
        except TelegramError as e:
            if "not modified" in str(e):
                views[message_id] = name
                return
            log("edit failed:", e)
    msg = send(text, rows)
    view.shown = msg["message_id"] if msg else None
    if msg:
        views[view.shown] = name
        for old in list(views)[:-50]:
            views.pop(old, None)


def send_file(name, content, kind="text/markdown"):
    b = uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{ALLOWED}\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
            f"Content-Type: {kind}; charset=utf-8\r\n\r\n").encode()
    body += content.encode("utf-8", "replace") + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"{API}/bot{TOKEN}/sendDocument", body,
                                 {"Content-Type": f"multipart/form-data; boundary={b}"})
    request(req, "sendDocument", 60)


def download(remote, out):
    for attempt in range(3):
        try:
            out.seek(0)
            out.truncate()
            with urllib.request.urlopen(f"{API}/file/bot{TOKEN}/{remote}", timeout=120) as r:
                shutil.copyfileobj(r, out)
            out.flush()
            return
        except (OSError, http.client.HTTPException) as e:
            if attempt == 2:
                raise TelegramError(f"download: {e!r}", True) from None
            time.sleep(RETRY_DELAY)


# ---------------------------------------------------------------- State

def write_json(path, data, backup=None):
    """Durable atomic write; the previous version survives as the backup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    if backup and path.exists():
        try:
            backup.unlink(missing_ok=True)
            os.link(path, backup)
        except OSError as e:
            log("backup failed:", e)
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_state(path):
    data = json.loads(path.read_text("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        raise ValueError("not a state file")
    return data


def load():
    """Return (state, warning)."""
    warning = None
    for path in (STATE_FILE, BACKUP_FILE):
        try:
            return read_state(path), warning
        except FileNotFoundError:
            continue
        except ValueError as e:
            aside = path.with_name(f"{path.name}.damaged-{int(time.time())}")
            os.replace(path, aside)
            log("damaged state file moved to", aside.name, repr(e))
            warning = "⚠️ The state file was damaged and has been set aside."
    return {"offset": 0, "project": None, "current": None, "mode": "auto", "sessions": {}}, warning


state, load_warning = load()
for name, empty in (("offset", 0), ("project", None), ("current", None), ("mode", "auto"),
                    ("jobs", []), ("queues", {}), ("uploads", {}), ("running", {}),
                    ("interrupted", {}), ("retry", {}), ("skipped", {}),
                    ("usage", {}), ("warned", {}), ("styles", {}), ("style", "std"), ("progress", "normal"),
                    ("cleanup", True), ("waiting", {})):
    state.setdefault(name, empty)
if state["mode"] not in MODES:
    state["mode"] = "auto"
if state["style"] not in STYLES and state["style"] not in state["styles"]:
    state["style"] = "std"
if state["progress"] not in DETAILS:
    state["progress"] = "normal"
if "whatsnew" not in state and not state["sessions"]:
    state["whatsnew"] = __version__    # a new installation has nothing to compare with
queues = state["queues"]    # session id -> waiting prompts
uploads = state["uploads"]  # session id -> files to mention in the next message


def save():
    with lock:
        write_json(STATE_FILE, state, BACKUP_FILE)


if "cleanup_since" not in state:
    state["cleanup_since"] = time.time()    # nothing is deleted sooner than 12 hours from now
    save()    # at once, so that restarts do not extend it


def projects():
    PROJECTS.mkdir(parents=True, exist_ok=True)
    return sorted(p.name for p in PROJECTS.iterdir() if p.is_dir() and not p.name.startswith("."))


def key(name):
    return hashlib.sha1(name.encode()).hexdigest()[:12]


def find_project(project_key):
    return next((n for n in projects() if key(n) == project_key), None)


def ordered_projects():
    """Most recently used first; projects without sessions last, by name."""
    last = {}
    with lock:
        for s in state["sessions"].values():
            last[s["project"]] = max(last.get(s["project"], 0), s["updated"])
    return sorted(projects(), key=lambda n: (-last.get(n, 0), n.lower()))


# ---------------------------------------------------------------- Settings

def valid_rule(rule):
    return isinstance(rule, dict) and isinstance(rule.get("id"), str) and isinstance(rule.get("pattern"), str) \
        and rule.get("action") in ACTIONS and isinstance(rule.get("hours"), (str, type(None)))


def scope_config(found=None):
    """The settings of one scope; anything of the wrong type is replaced by the empty form."""
    found = found if isinstance(found, dict) else {}

    def items(name, test):
        value = found.get(name)
        return [x for x in value if test(x)] if isinstance(value, list) else []
    values, extra = found.get("values"), found.get("instructions")
    return {"values": values if isinstance(values, dict) else {}, "rules": items("rules", valid_rule),
            "off": items("off", lambda x: isinstance(x, str)), "tips": items("tips", lambda x: isinstance(x, str)),
            "instructions": extra if isinstance(extra, str) and len(extra) <= MAX_OWN else ""}


def clean_config(found):
    found = found if isinstance(found, dict) else {}
    own = found.get("projects") if isinstance(found.get("projects"), dict) else {}
    return {"common": scope_config(found.get("common")),
            "projects": {name: scope_config(value) for name, value in own.items()}}


state["config"] = clean_config(state.get("config"))


def project_config(project, create=False):
    """project None: the common scope. Without create a missing one is not stored."""
    if project is None:
        return state["config"]["common"]
    own = state["config"]["projects"]
    if create:
        return own.setdefault(project, scope_config())
    return own.get(project) or scope_config()


def options(name):
    if name == "style":
        return {k: style_name(k) for k in list(STYLES) + list(state["styles"])}
    return SETTINGS[name][2]


def valid(name, value):
    return isinstance(value, str) and (value in options(name) or name == "hours" and bool(parse_hours(value)))


def common_value(name):
    if name in ("mode", "style"):
        value = state[name]
    elif name == "cleanup":
        value = "on" if state["cleanup"] else "off"
    else:
        value = state["config"]["common"]["values"].get(name)
    return value if valid(name, value) else SETTINGS[name][3]


def is_own(project, name):
    return bool(project) and valid(name, project_config(project)["values"].get(name))


def effective(project, name):
    return project_config(project)["values"][name] if is_own(project, name) else common_value(name)


def value_label(name, value):
    return options(name).get(value, value)


def marked(project, name):
    """The value in effect, marked if the project has its own."""
    return value_label(name, effective(project, name)) + (" 📌" if is_own(project, name) else "")


def set_value(project, name, value):
    """project None sets the common value; value None removes the project's own one."""
    with lock:
        if project is None and name in ("mode", "style"):
            state[name] = value
        elif project is None and name == "cleanup":
            state["cleanup"] = value == "on"
        elif value is None:
            project_config(project, True)["values"].pop(name, None)
        else:
            project_config(project, True)["values"][name] = value
        if name == "cleanup":    # it may just have been switched on: a new grace period
            state["cleanup_since"] = time.time()
        save()


def overriding(name):
    return [p for p in projects() if is_own(p, name)]


# ---------------------------------------------------------------- Git

def is_repo(project):
    return (PROJECTS / project / ".git").exists()    # never let git search parent folders


def run_git(project, *args, timeout=20):
    """(exit code, output)"""
    try:
        proc = subprocess.Popen(["git", "-C", str(PROJECTS / project), *args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                env={**child_env(), "GIT_TERMINAL_PROMPT": "0"})
        try:
            out, code = proc.communicate(timeout=timeout)[0], proc.returncode
        except subprocess.TimeoutExpired:
            signal_group(proc, signal.SIGKILL)
            out, code = proc.communicate()[0], 124
    except OSError as e:
        return 127, hide_secrets(str(e))
    return code, hide_secrets(out.decode("utf-8", "replace"))


def has_remote(project):
    if not is_repo(project):
        return False
    code, out = run_git(project, "remote")
    return code == 0 and bool(out.strip())


def git_text(project):
    """The user's Git settings for Claude; empty without a repository."""
    if not is_repo(project):
        return ""
    text = ["<git-rules>", "The user's settings for Git in this project, made in the Telegram bot. They replace "
            "earlier git-rules blocks. Stricter rules of this system or project still apply."]
    for name in ("commit", "push"):
        text.append(GIT_SENTENCES[name] + GIT_SENTENCES["when"][effective(project, name)])
    for name in ("message", "language", "author"):
        line = GIT_SENTENCES[name].get(effective(project, name))
        if line:
            text.append(line)
    hours = effective(project, "hours")
    if hours != "off":
        text.append(f"- Blocked {hours} local time: push, and commit if the repository has a remote. "
                    "Do not work around it, say what is left to do.")
    return "\n\n" + "\n".join(text + ["</git-rules>"])


def git_rules(project):
    if not is_repo(project):
        return []
    rules = [{"pattern": f"Bash(git {what} *)", "action": "deny", "hours": None}
             for what in ("commit", "push") if effective(project, what) == "never"]
    hours = effective(project, "hours")
    if hours != "off":
        blocked = ("commit", "push") if has_remote(project) else ("push",)
        rules += [{"pattern": f"Bash(git {what} *)", "action": "deny", "hours": hours} for what in blocked]
    return rules


# ---------------------------------------------------------------- Work rules

def subagent(model, effort):
    """'model sonnet, effort low' for the text to Claude."""
    text = "the same model as this session" if model == "default" else f"model {model}"
    return text if effort == "default" else f"{text}, effort {effort}"


def work_text(project):
    """The user's settings for how Claude works."""
    with lock:
        value = {n: effective(project, n) for n, s in SETTINGS.items() if s[1] == "work"}
        own = [("Own instructions of the user", state["config"]["common"]["instructions"]),
               ("Own instructions of the user for this project",
                project_config(project)["instructions"] if project else "")]
    worker = subagent(value["execmodel"], value["execeffort"])
    planner = subagent(value["planmodel"], value["planeffort"])
    text = ["<work-rules>", "The user's settings from the Telegram bot. They replace rules about the same topics "
            "in CLAUDE.md files (except stricter system-wide ones) and earlier work-rules blocks."]
    delegate = value["delegate"]
    if delegate == "sparing":
        text.append("- The user explicitly wants you to work with subagents (Agent tool) to keep this session's "
                    f"context small: give execution (writing code or texts, search, analysis) to a subagent with "
                    f"{worker}; planning to one with {planner}; decide, check the results and answer yourself. "
                    "Give complete, unambiguous orders and ask for a short report. Answer simple questions directly.")
    elif delegate == "auto":
        text.append(f"- Use subagents when it helps: for execution with {worker}; for planning with {planner}.")
    else:
        text.append("- Do not start subagents.")
    if delegate != "off":
        if value["planfirst"] == "yes":
            text.append("- Big tasks: first let a planner subagent plan, then decide, then have it executed.")
        text.append(f"- At most {value['parallel']} subagents at once.")
        if value["nested"] == "no":
            text.append("- Subagents start no subagents.")
    for name, line in (("phone", "- The user reads this on a phone in Telegram: keep it short, no tables."),
                       ("verify", "- Run tests or checks before saying something is done; report failures honestly."),
                       ("readme", "- Update the README of what you changed.")):
        if value[name] == "yes":
            text.append(line)
    for heading, extra in own:
        extra = re.sub(r"</?(work|git)-rules>", "", extra).strip()
        if extra:
            text.append(f"{heading}:\n{extra}")
    return "\n\n" + "\n".join(text + ["</work-rules>"])


def agent_settings(project):
    """What the hook enforces for Agent calls; empty if there is nothing to do."""
    if effective(project, "delegate") == "off":
        return {}    # the Agent tool is denied altogether
    found = {}
    for role, prefix in (("worker", "exec"), ("planner", "plan")):
        chosen = {k: effective(project, prefix + k) for k in ("model", "effort")}
        chosen = {k: v for k, v in chosen.items() if v != "default"}
        if chosen:
            found[role] = chosen
    if effective(project, "nested") == "no":
        found["nested"] = False
    return found


def work_rules(project, rules):
    """The rules that follow from the work settings; an own rule for the same pattern wins."""
    found = []
    if effective(project, "delegate") == "off":
        found.append({"pattern": "Agent", "action": "deny", "hours": None})
    action = effective(project, "subsessions")
    if action != "allow" and not any(r["pattern"] == "Bash(claude *)" for r in rules):
        found.append({"pattern": "Bash(claude *)", "action": action, "hours": None})
    return found


# ---------------------------------------------------------------- Command rules

def parse_pattern(text):
    """'npm *' -> 'Bash(npm *)'; 'Tool' and 'Tool(...)' stay. None if not usable."""
    text = text.strip()
    if not text or len(text) > 200 or not text.isprintable() or re.fullmatch(r"[A-Za-z]+\(\s*\)", text):
        return None
    if re.fullmatch(r"[A-Z][A-Za-z]*(\(.+\))?|mcp__[\w-]+\*?", text):
        return re.sub(r"^(Bash\(.+):\*\)$", r"\1 *)", text)
    text = re.sub(r":\*$", " *", text)
    if " " not in text and "*" not in text:
        text += " *"    # one word means every call of this program
    return f"Bash({text})"


def is_everything(pattern):
    return bool(re.fullmatch(r"Bash(\([\s*:]*\))?", pattern))


def effective_rules(project):
    """[(rule, own)]: the common ones the project neither switched off nor replaced, then its own."""
    common = state["config"]["common"]["rules"]
    if not project:
        return [(r, False) for r in common]
    config = project_config(project)
    replaced = {r["pattern"] for r in config["rules"]}
    return [(r, False) for r in common if r["id"] not in config["off"] and r["pattern"] not in replaced] \
        + [(r, True) for r in config["rules"]]


def compile_rules(project):
    """The --settings for a run, or None if there is nothing to enforce."""
    repository = git_rules(project)    # runs git: before taking the lock
    with lock:
        rules = [dict(r) for r, _ in effective_rules(project)]
        rules += work_rules(project, rules) + repository
        agents = agent_settings(project)
    permissions, hook = {}, []
    for rule in rules:
        action, pattern, hours = rule["action"], rule["pattern"], rule.get("hours")
        if not (action == "deny" and hours):
            found = permissions.setdefault(action, [])
            if pattern not in found:
                found.append(pattern)
        # The hook also repeats plain deny rules: the native ones miss e.g. "git -C . commit".
        if hours or action == "deny" and pattern.startswith("Bash"):
            item = {"pattern": pattern, "action": action, "hours": hours}
            if item not in hook:
                hook.append(item)
    settings = {"permissions": permissions} if permissions else {}
    if hook or agents:
        tools = {r["pattern"].partition("(")[0] for r in hook} | ({"Agent"} if agents else set())
        matcher = "|".join(sorted(tools, reverse=True)) if tools <= {"Bash", "Agent"} else "*"
        snapshot = {"rules": hook, "agents": agents} if agents else hook
        snapshot = base64.b64encode(json.dumps(snapshot).encode()).decode()
        command = f"/usr/bin/python3 -I {shlex.quote(os.path.realpath(__file__))} --hook {snapshot}"
        settings["hooks"] = {"PreToolUse": [{"matcher": matcher, "hooks": [
            {"type": "command", "command": command, "timeout": 10}]}]}
    return settings or None


def active_project():
    """The project of the active session, or None."""
    s = state["sessions"].get(state["current"])
    return s["project"] if s else None


def new_session(project):
    sid = str(uuid.uuid4())
    with lock:
        state["sessions"][sid] = {"project": project, "title": NEW_TITLE,
                                  "created": time.time(), "updated": time.time()}
        state["project"], state["current"] = project, sid
        save()
    return sid


def project_sessions(project):
    items = [(k, v) for k, v in state["sessions"].items() if v["project"] == project]
    return sorted(items, key=lambda x: -x[1]["updated"])


def grouped_sessions():
    """All sessions, project by project; the most recently used project first."""
    groups = {}
    with lock:
        for sid, s in sorted(state["sessions"].items(), key=lambda x: -x[1]["updated"]):
            groups.setdefault(s["project"], []).append((sid, s))
    return [item for group in groups.values() for item in group]


def touch(sid):
    """Note that a session is in use; False if it no longer exists."""
    with lock:
        s = state["sessions"].get(sid)
        if s:
            s["seen"] = time.time()
            save()
        return bool(s)


def open_session():
    """The current session, marked as in use, or a new one in the only project.
    None if there is no project or the user has to choose one."""
    with lock:
        sid = state["current"]
        if touch(sid):
            return sid
        names = projects()
        return new_session(names[0]) if len(names) == 1 else None


def title(sid):
    s = state["sessions"].get(sid)
    if not s:
        return "none"
    return NEW_TITLE if s["title"] in UNNAMED else s["title"]


def label(sid):
    s = state["sessions"].get(sid)
    return f"{s['project']} · {title(sid)}" if s else "deleted session"


def transcript(sid):
    return next(iter(TRANSCRIPTS.glob(f"*/{sid}.jsonl")), None)


def history(sid):
    """(role, text) pairs from the transcript Claude Code itself keeps."""
    path, out = transcript(sid), []
    if not path:
        return out
    for line in path.read_text("utf-8", "replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") not in ("user", "assistant") or e.get("isMeta") or e.get("isSidechain"):
            continue
        content = e.get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
        content = (visible(content) if e["type"] == "user" else content).strip()
        if content and not content.startswith(("<command-", "<local-command")):
            out.append((e["type"], content))
    return out


def resume_prompt(sid, prompt):
    """Do not repeat a prompt that Claude has already received."""
    seen = any(r == "user" and t == visible(prompt).strip() for r, t in history(sid)[-6:])
    return CONTINUE if seen else prompt


# ---------------------------------------------------------------- Busy count

def busy():
    with lock:
        return len(running) + len(lanes) + len(clones) + len(git_busy)


def report():
    """Tell systemd (and so the updater) how much work is in progress."""
    global last_report
    with report_lock:
        if not polled:
            return
        status = f"polling busy={busy()}"
        if status != last_report:
            last_report = status
            updates.notify(status)


def installing():
    return (updates.read_status("claudebot") or {}).get("state") == "installing"


# ---------------------------------------------------------------- Prompt styles

def visible(prompt):
    """A prompt as the user wrote it, without the style, Git and work blocks."""
    return BLOCK.sub("", RULES_BLOCK.sub("", WORK_BLOCK.sub("", prompt)))


def style_name(style):
    if style in STYLES:
        return STYLES[style][0]
    return state["styles"].get(style, {}).get("name", "Standard")


def styled(sid, prompt):
    """Attach the chosen style to a new message of the user. Never to commands."""
    s = state["sessions"].get(sid)
    style = effective(s["project"] if s else None, "style")
    text = STYLES[style][1] if style in STYLES else state["styles"].get(style, {}).get("text", "")
    if not text or prompt.startswith("/") or prompt == CONTINUE:
        return prompt
    # Part of the message, not of the system prompt: that would drop the prompt cache.
    name = re.sub(r'["<>\n]', "", style_name(style))
    text = text.replace("</prompt-style>", "")
    return f'{prompt}\n\n<prompt-style name="{name}">\n{text}\n</prompt-style>'


# ---------------------------------------------------------------- Usage limits

def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def record_usage(found):
    """found: window -> (fraction used, reset time or None)."""
    if not found:
        return
    warnings = []
    with lock:
        for name, (used, reset) in found.items():
            old = state["usage"].get(name) or {}
            known = old.get("resetsAt")
            # /usage rounds to minutes: keep the exact time if it means the same one.
            if known and (reset is None and known > time.time() or reset and abs(reset - known) < 600):
                reset = known
            state["usage"][name] = {"utilization": used, "resetsAt": reset}
            level = 95 if used >= 0.95 else 80 if used >= 0.8 else 0
            seen_reset, seen_level = state["warned"].get(name) or (0, 0)
            if abs((reset or 0) - seen_reset) >= 600:
                seen_level = 0
            if level > seen_level and not (reset and reset <= time.time()):
                state["warned"][name] = [reset or 0, level]
                left = f", resets in {duration(reset - time.time())}" if reset else ""
                warnings.append(f"{'🔴' if level == 95 else '🟡'} {WINDOWS[name][1]}: "
                                f"{round(used * 100)}% used{left}.")
        state["usage"]["at"] = time.time()
        save()
    if warnings:    # sent aside: the caller may be reading Claude's output
        threading.Thread(target=send, args=("\n".join(warnings),), daemon=True).start()


def usage_from_event(info):
    windows = info.get("unifiedWindows")
    found = {}
    for name in WINDOWS:
        window = windows.get(name) if isinstance(windows, dict) else None
        if isinstance(window, dict) and is_number(window.get("utilization")):
            reset = window.get("resetsAt")
            found[name] = (window["utilization"], reset if is_number(reset) else None)
    record_usage(found)


def parse_reset(text):
    """'resets Dec 25, 7:40am (Europe/Berlin)' -> timestamp, or None if in doubt."""
    m = re.search(r"resets ([A-Z][a-z]{2}) (\d{1,2}), (\d{1,2})(?::(\d\d))?(am|pm) \(([\w/+-]+)\)", text)
    if not m:
        return None
    try:
        month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(m[1]) + 1
        hour = int(m[3]) % 12 + (12 if m[5] == "pm" else 0)
        zone = zoneinfo.ZoneInfo(m[6])
        now = time.time()
        year = time.localtime(now).tm_year
        for y in (year, year + 1, year - 1):
            ts = datetime.datetime(y, month, int(m[2]), hour, int(m[4] or 0), tzinfo=zone).timestamp()
            if now - 3600 <= ts <= now + 8 * 86400:
                return ts
    except Exception:
        pass
    return None


def parse_usage(text):
    found = {}
    for name, head in (("five_hour", "Current session"), ("seven_day", "Current week (all models)")):
        m = re.search(re.escape(head) + r":\s*(\d{1,3}(?:\.\d+)?)% used([^\n]*)", str(text))
        if m:
            found[name] = (float(m[1]) / 100, parse_reset(m[2]))
    return found


def fetch_usage():
    """Ask Claude Code for the limits; this costs none of them."""
    try:
        with tempfile.TemporaryDirectory() as folder:
            r = subprocess.run([CLAUDE, "-p", "/usage", "--output-format", "json", "--no-session-persistence"],
                               cwd=folder, env=child_env(), capture_output=True, text=True,
                               errors="replace", timeout=60, stdin=subprocess.DEVNULL, start_new_session=True)
        found = parse_usage(json.loads(r.stdout)["result"])
        if not found:
            log("usage: nothing understood")
        record_usage(found)
    except Exception as e:
        log("usage failed:", type(e).__name__, e)


def refresh_usage(forced=False, done=None):
    """Start a refresh in the background if one is due; return True if started."""
    with lock:
        now = time.time()
        if usage_refresh["running"] or now - usage_refresh["tried"] < (30 if forced else 300):
            return False
        if not forced and now - state["usage"].get("at", 0) < 600:
            return False
        usage_refresh.update(running=True, tried=now)

    def job():
        try:
            fetch_usage()
            if done:
                done()
        except Exception as e:
            log("usage view failed:", repr(e))
        finally:
            usage_refresh["running"] = False
    threading.Thread(target=job, daemon=True).start()
    return True


def duration(seconds):
    minutes = max(0, int(seconds // 60))
    if minutes >= 1440:
        return f"{minutes // 1440} d {minutes % 1440 // 60} h"
    if minutes >= 60:
        return f"{minutes // 60} h {minutes % 60} min"
    return f"{minutes} min"


def usage_windows():
    """(name, percent, reset time or None) of every known window."""
    for name in WINDOWS:
        window = state["usage"].get(name)
        if window:
            used, reset = window["utilization"], window.get("resetsAt")
            if reset and reset <= time.time():
                used, reset = 0, None
            yield name, round(used * 100), reset


def mark(percent):
    return "🔴" if percent >= 95 else "🟡" if percent >= 80 else "🟢"


def usage_line():
    parts, highest = [], 0
    for name, percent, reset in usage_windows():
        highest = max(highest, percent)
        parts.append(f"{WINDOWS[name][0]} {percent}%" + (f" · {duration(reset - time.time())} left" if reset else ""))
    return f"{mark(highest)} " + " | ".join(parts) if parts else ""


def show_usage(note=""):
    text = ["📊 **Usage**"]
    for name, percent, reset in usage_windows():
        filled = min(10, round(percent / 10))
        block = f"\n**{WINDOWS[name][1]}**\n{mark(percent)} {'▓' * filled}{'░' * (10 - filled)} {percent}%"
        if reset:
            block += f"\nResets {when(reset)} ({duration(reset - time.time())} left)"
        text.append(block)
    if len(text) == 1:
        text.append("No data yet.")
    elif state["usage"].get("at"):
        text.append(f"\nData from {duration(time.time() - state['usage']['at'])} ago.")
    if note:
        text.append(note)
    show("\n".join(text), [[("🔄 Refresh", "usagerefresh"), ("⬅️ Back", "menu")]], "usage")


def open_usage(forced=False):
    """Show what is known and replace it once fresh data has arrived."""
    pending = []

    def done():
        message_id = pending[0] if pending else None
        if message_id and views.get(message_id) == "usage":
            view.edit = message_id
            show_usage()
    ready = threading.Event()

    def later():
        ready.wait(30)
        done()
    started = refresh_usage(forced, later)
    note = ""
    if forced:
        note = "Refreshing …" if started else "Just refreshed, try again in a moment."
    show_usage(note)
    pending.append(getattr(view, "shown", None))
    ready.set()


# ---------------------------------------------------------------- Requests
# Claude asks over its stdout and waits for the reply on stdin. Nothing here calls
# Telegram or writes to the pipe while holding `lock`.

class Channel:
    """Claude's stdin. A thread of its own writes, so nobody waits for a full pipe."""

    def __init__(self, pipe):
        self.pipe, self.closed = pipe, False
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        threading.Thread(target=self.drain, daemon=True).start()

    def drain(self):
        try:
            while True:
                data = self.queue.get()
                if data is None:
                    break
                self.pipe.write(data)
                self.pipe.flush()
        except (OSError, ValueError):
            self.closed = True
        try:
            self.pipe.close()
        except (OSError, ValueError):
            pass

    def write(self, data):
        line = (json.dumps(data) + "\n").encode("ascii")
        with self.lock:
            if not self.closed:
                self.queue.put(line)

    def close(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self.queue.put(None)

    def prompt(self, text):
        self.write({"type": "user", "message": {"role": "user", "content": text}})

    def answer(self, ident, response):
        self.write({"type": "control_response",
                    "response": {"subtype": "success", "request_id": ident, "response": response}})

    def refuse(self, ident, error):
        self.write({"type": "control_response",
                    "response": {"subtype": "error", "request_id": ident, "error": error}})


def deny(message):
    return {"behavior": "deny", "message": message}


def visible_text(text):
    """Nothing invisible in what the user approves: control characters are shown as escapes."""
    return "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in str(text))


def plain(text, size):
    """One line of Claude's own words that cannot open a code block."""
    return shorten(" ".join(visible_text(text).split()).replace("```", "'''"), size)


def request_body(tool, given):
    """(the complete call as shown to the user, short further options)"""
    body, extra = None, ""
    if tool == "Bash" and isinstance(given.get("command"), str):
        body = given["command"]
        rest = {k: v for k, v in given.items() if k not in ("command", "description")}
        if rest:
            extra = "Options: " + json.dumps(rest, ensure_ascii=False)
    elif tool == "Write" and set(given) == {"file_path", "content"}:
        body = f"{given['file_path']}\n\n{given['content']}"
    elif tool == "Edit" and {"file_path", "old_string", "new_string"} <= set(given) \
            <= {"file_path", "old_string", "new_string", "replace_all"}:
        old, new = (str(given[k]).split("\n") for k in ("old_string", "new_string"))
        body = "\n".join([str(given["file_path"]), ""] + ["- " + x for x in old] + ["+ " + x for x in new])
        if given.get("replace_all"):
            extra = "Replaces every occurrence."
    if body is None:
        body = json.dumps(given, indent=1, ensure_ascii=False)
    if units(extra) > 200:
        body, extra = f"{body}\n\n{extra}", ""
    return visible_text(redact(body)), visible_text(redact(extra))


def suggested_rules(project, request):
    """(patterns, rules) that "Always" would allow; nothing if an ask rule wanted the question."""
    patterns, rules = [], []
    if request.get("decision_reason_type") == "rule":
        return patterns, rules
    with lock:    # never replace a rule the user already has
        known = {r["pattern"] for r, _ in effective_rules(project)}
    found = request.get("permission_suggestions")
    for suggestion in found if isinstance(found, list) else []:
        if not isinstance(suggestion, dict) or suggestion.get("type") != "addRules" \
                or suggestion.get("behavior") != "allow" or not isinstance(suggestion.get("rules"), list):
            continue
        for rule in suggestion["rules"]:
            if not isinstance(rule, dict) or not isinstance(rule.get("toolName"), str):
                continue
            content = rule.get("ruleContent")
            if content is not None and not isinstance(content, str):
                continue
            pattern = parse_pattern(rule["toolName"] + (f"({content})" if content else ""))
            if pattern and "```" not in pattern and not is_everything(pattern) \
                    and pattern not in known and pattern not in patterns:
                patterns.append(pattern)
                rules.append({k: rule[k] for k in ("toolName", "ruleContent") if k in rule})
    if units("\n".join(patterns)) > 400:    # what cannot be shown is not offered
        return [], []
    return patterns, rules


def question_list(given):
    """The questions of AskUserQuestion, or None if they cannot be shown."""
    found = given.get("questions")
    if not isinstance(found, list) or not found:
        return None
    for q in found:
        if not isinstance(q, dict) or not isinstance(q.get("question"), str) or not q["question"] \
                or not isinstance(q.get("options"), list) \
                or not all(isinstance(o, dict) and isinstance(o.get("label"), str) for o in q["options"]):
            return None
    return found


def answer_deadline(project):
    return time.time() + SECONDS[effective(project, "answer")] * TIME_FACTOR


def open_request(sid, channel, progress, event):
    """Called by the thread that reads Claude: registers, another thread shows it."""
    ident, request = event.get("request_id"), event.get("request")
    if not isinstance(request, dict) or request.get("subtype") != "can_use_tool":
        return channel.refuse(ident, "Unsupported request")
    tool, given = str(request.get("tool_name")), request.get("input")
    if not isinstance(given, dict):
        return channel.answer(ident, deny("The request could not be shown."))
    project = state["sessions"][sid]["project"]
    kind, patterns, rules = "permission", [], []
    if tool == "AskUserQuestion":
        kind = "question"
        if not question_list(given):
            return channel.answer(ident, deny("The question could not be shown. Ask in plain text."))
    elif tool == "ExitPlanMode":
        kind = "plan"
    elif effective(project, "approvals") == "deny":
        return channel.answer(ident, deny("Approvals are switched off in the bot, so this is not allowed. "
                                          "Do not retry."))
    else:
        patterns, rules = suggested_rules(project, request)
    rid = uuid.uuid4().hex[:10]
    item = {"rid": rid, "sid": sid, "project": project, "ident": ident, "tool": tool, "input": given,
            "kind": kind, "channel": channel, "progress": progress, "agent": bool(request.get("agent_id")),
            "description": str(request.get("description") or given.get("description") or ""),
            "deadline": answer_deadline(project), "message_id": None, "text": "", "shown": False,
            "index": 0, "answers": {}, "chosen": [], "patterns": patterns, "rules": rules, "closed": {}}
    with lock:
        if channel.closed or closing:
            return    # nothing can be answered any more
        if sid in stopped:
            return channel.answer(ident, deny("The task was stopped."))
        progress.wait(1)
        requests[rid] = item
    threading.Thread(target=present, args=(rid,), daemon=True).start()


def question_rows(item):
    rid, n = item["rid"], item["index"]
    q = item["input"]["questions"][n]
    rows = [[(("✅ " if i in item["chosen"] else "") + plain(o["label"], 55), f"rq:{rid}:o:{n}:{i}")]
            for i, o in enumerate(q["options"][:20])]
    if q.get("multiSelect"):
        rows.append([("Done", f"rq:{rid}:d:{n}")])
    return rows + [[("✏️ Own answer", f"rq:{rid}:w:{n}"), ("Skip", f"rq:{rid}:s:{n}")]]


def compose(item):
    """(message text, button rows, file as (name, content) or None)"""
    rid, kind, given = item["rid"], item["kind"], item["input"]
    name = label(item["sid"]).replace("```", "'''")
    until = time.strftime("%H:%M", time.localtime(item["deadline"]))
    file = None
    if kind == "question":
        questions, n = item["input"]["questions"], item["index"]
        q = questions[n]
        head = f"❓ **{name}** asks"
        if len(questions) > 1:
            head += f" ({n + 1}/{len(questions)})"
        if q.get("header"):
            head += f" · {plain(q['header'], 40)}"
        body = [visible_text(q["question"]).replace("```", "'''")]
        for o in q["options"]:
            why = o.get("description")
            body.append(f"• {o['label']}" + (f": {why}" if why else ""))
        body = visible_text("\n".join(body)).replace("```", "'''")
        if units(body) > 2500:
            file = ("question.txt", body)
            body = f"{len(body)} characters, complete in the file above."
        hint = "Choose any, then tap Done." if q.get("multiSelect") else "Tap an answer."
        if item["sid"] == state["current"]:
            hint += " A text message counts as your own answer."
        return (f"{head}\n{body}\n\n{hint}\nWithout an answer it is closed at {until}.",
                question_rows(item), file)
    if kind == "plan":
        body = visible_text(given.get("plan") or json.dumps(given, indent=1, ensure_ascii=False))
        if units(body) > 2500:
            file = ("plan.md", body)
            body = f"{len(body)} characters, complete in the file above."
        rows = [[("✅ Approve, continue in Auto", f"rq:{rid}:y")],
                [("✏️ Approve, ask before commands", f"rq:{rid}:e")],
                [("🔁 Keep planning", f"rq:{rid}:w")]]
        return (f"📋 **{name}** has a plan\n{body}\n\nAn approval counts until this task is done.\n"
                f"Without an answer it is not approved at {until}.", rows, file)
    body, extra = request_body(item["tool"], given)
    head = f"🔐 **{name}** wants to use {plain(item['tool'], 60)}" + (" (subagent)" if item["agent"] else "")
    out = [head]
    if item["description"]:
        out.append(plain(item["description"], 200))
    if units(body) > 2500 or "```" in body:
        file = ("request.txt", body)
        out.append(f"{len(body)} characters, complete in the file above.")
    else:
        out.append(f"```\n{body}\n```")
    if extra:
        out.append(extra.replace("```", "'''"))
    rows = [[("✅ Allow once", f"rq:{rid}:y"), ("❌ Deny", f"rq:{rid}:n")]]
    if item["patterns"]:
        out.append(f'"Always" would allow in {item["project"]}:\n```\n' + "\n".join(item["patterns"]) + "\n```")
        rows.append([("✅ Always in this project", f"rq:{rid}:a")])
    rows.append([("✏️ Deny and say why", f"rq:{rid}:w")])
    out.append(f"Without an answer it is denied at {until}.")
    return "\n".join(out), rows, file


def present(rid):
    """Send an open request to the user. What cannot be shown is denied."""
    with lock:
        item = requests.get(rid)
        if not item:
            return
        index = item["index"]
    try:
        text, rows, file = compose(item)
        with lock:
            if index in item["closed"]:
                return
            item["text"] = text
        if file:
            send_file(*file, "text/plain")
        msg = send(text, rows)
    except Exception as e:
        log("request could not be shown:", type(e).__name__, e)
        return settle(rid, "⛔ Denied, the request could not be shown.", deny("The request could not be shown."))
    if not msg:
        return    # waits in the outbox
    with lock:
        note = item["closed"].get(index)
        if note is None:
            item["message_id"], item["shown"] = msg["message_id"], True
    if note is not None:    # closed while it was being sent
        close_message(msg["message_id"], text, note)


def close_message(message_id, text, note):
    """Show the decision below the request and take its buttons away."""
    if message_id and text:
        quiet("editMessageText", chat_id=ALLOWED, message_id=message_id,
              text=to_html(text + "\n\n" + shorten(note, 300).replace("```", "'''")), parse_mode="HTML",
              link_preview_options={"is_disabled": True}, reply_markup={"inline_keyboard": []})


def settle(rid, note, response=None):
    """The only way to end a request. False if it was closed already."""
    with lock:
        item = requests.pop(rid, None)
        if not item:
            return False
        answered.append(rid)
        item["closed"][item["index"]] = note
        message_id, text = item["message_id"], item["text"]
        item["progress"].wait(-1)
    if response:
        item["channel"].answer(item["ident"], response)
    log("request closed:", item["tool"], response["behavior"] if response else "without reply")
    close_message(message_id, text, note)
    return True


def close_requests(sid, note):
    with lock:
        found = [rid for rid, item in requests.items() if item["sid"] == sid]
    for rid in found:
        settle(rid, note, deny("The task has ended, this was not allowed."))


def close_request(channel, ident):
    """Claude no longer waits for this one."""
    with lock:
        found = [rid for rid, item in requests.items() if item["channel"] is channel and item["ident"] == ident]
    for rid in found:
        settle(rid, "⛔ No longer needed.")


def answer_question(rid, index, text, skipped=False):
    """Take the answer to question `index`; a second tap finds another index."""
    with lock:
        item = requests.get(rid)
        if not item or item["kind"] != "question" or item["index"] != index:
            return
        questions = item["input"]["questions"]
        q = questions[index]
        if q.get("multiSelect") and not skipped:
            chosen = [q["options"][i]["label"] for i in sorted(item["chosen"])]
            text = ", ".join(chosen + [text] if text else chosen)
        item["answers"][q["question"]] = text
        note = "➡️ Skipped." if skipped else f"➡️ {text}"
        more = index + 1 < len(questions)
        if (state.get("input") or {}).get("id") == rid:
            del state["input"]
            save()
        if more:
            item["closed"][index] = note
            old = (item["message_id"], item["text"])
            item.update(index=index + 1, chosen=[], message_id=None, text="", shown=False,
                        deadline=answer_deadline(item["project"]))
    if more:
        close_message(*old, note)
        threading.Thread(target=present, args=(rid,), daemon=True).start()
    else:
        settle(rid, note, {"behavior": "allow",
                           "updatedInput": {**item["input"], "answers": item["answers"]}})


def decide(rid, code):
    """A button that settles a permission request or a plan."""
    with lock:
        item = requests.get(rid)
    if not item:
        return
    kind, allow = item["kind"], {"behavior": "allow", "updatedInput": item["input"]}
    if kind == "permission" and code == "y":
        settle(rid, "✅ Allowed once.", allow)
    elif kind == "permission" and code == "n":
        settle(rid, "❌ Denied.", deny("The user denied this. Do not try it another way."))
    elif kind == "permission" and code == "a" and item["patterns"]:
        with lock:    # only for the request that is still open
            if rid not in requests:
                return
            stored = [p for p in item["patterns"] if add_rule(item["project"], p, "allow")]
        allow["updatedPermissions"] = [{"type": "addRules", "rules": item["rules"], "behavior": "allow",
                                        "destination": "session"}]
        note = f"✅ Always allowed in {item['project']}: {', '.join(stored)}"
        if len(stored) < len(item["patterns"]):
            note = "✅ Allowed. Not every rule was stored, the project has too many."
        settle(rid, note, allow)
    elif kind == "plan" and code in ("y", "e"):
        mode = "auto" if code == "y" else "acceptEdits"
        allow["updatedPermissions"] = [{"type": "setMode", "mode": mode, "destination": "session"}]
        settle(rid, "✅ Approved, continues in Auto." if code == "y" else
               "✅ Approved, asks before commands.", allow)
    elif kind == "plan" and code == "n":
        settle(rid, "❌ Not approved.", deny("The user does not approve the plan. Do not carry it out. "
                                            "Stop and wait for the next message."))


def request_action(arg):
    """A button below a request: RID:CODE[:QUESTION[:OPTION]]."""
    rid, code, *rest = (arg.split(":") + [""])[:4]
    numbers = [int(x) for x in rest if x.isdigit()]
    with lock:
        item = requests.get(rid)
        gone = not item and rid in answered
    if not item:
        if gone:
            return
        quiet("editMessageReplyMarkup", chat_id=ALLOWED, message_id=view.source,
              reply_markup={"inline_keyboard": []})
        return send("No longer open.")
    touch(item["sid"])
    question = item["kind"] == "question"
    if question and (not numbers or numbers[0] != item["index"]):
        return
    with lock:
        if item["message_id"] is None:    # sent from the outbox
            item["message_id"], item["shown"] = view.source, True
    if code == "w":
        kind = {"permission": "reason", "plan": "changes", "question": "reply"}[item["kind"]]
        rows = [[("No comment", f"rq:{rid}:n")]] if item["kind"] == "plan" else []
        return ask_input(kind, cancel="cancel", until=item["deadline"], rows=rows, id=rid, q=item["index"])
    if not question:
        with lock:
            if (state.get("input") or {}).get("id") == rid:
                del state["input"]
                save()
        return decide(rid, code)
    n = item["index"]
    q = item["input"]["questions"][n]
    if code == "o" and len(numbers) == 2 and numbers[1] < len(q["options"]):
        if not q.get("multiSelect"):
            return answer_question(rid, n, q["options"][numbers[1]]["label"])
        with lock:
            item["chosen"] = sorted(set(item["chosen"]) ^ {numbers[1]})
        quiet("editMessageReplyMarkup", chat_id=ALLOWED, message_id=view.source,
              reply_markup=keyboard(question_rows(item)))
    elif code == "d" and q.get("multiSelect"):
        if not item["chosen"]:
            return send("Choose something or tap Skip.")
        answer_question(rid, n, "")
    elif code == "s":
        answer_question(rid, n, "(The user skipped this question. Decide yourself.)", skipped=True)


def input_request(pending, text):
    """The typed reason, answer or change for the request whose button asked for it."""
    with lock:
        item = requests.get(pending.get("id"))
        stale = item and item["kind"] == "question" and item["index"] != pending.get("q")
    if not item or stale:
        send("That request is no longer open, your text goes to Claude as a message.")
        return False
    touch(item["sid"])
    if item["kind"] == "question":
        answer_question(item["rid"], item["index"], text)
    elif item["kind"] == "plan":
        settle(item["rid"], f"🔁 Keep planning: {text}",
               deny(f"The user wants to keep planning: {text} Revise the plan and call ExitPlanMode again."))
    else:
        settle(item["rid"], f"❌ Denied: {text}", deny(f"The user denied this and says: {text}"))
    return True


def answer_by_text(text):
    """A plain message while a question of the active session is shown answers it."""
    sid = state["current"]
    with lock:
        if (state.get("later") or {}).get("sid") == sid:
            return False
        item = next((i for i in requests.values()
                     if i["sid"] == sid and i["kind"] == "question" and i["shown"]), None)
        if not item:
            return False
        rid, index = item["rid"], item["index"]
    touch(sid)
    send("➡️ Taken as your answer to the question.")
    answer_question(rid, index, text)
    return True


def expire_requests():
    with lock:
        due = [(rid, item["kind"]) for rid, item in requests.items() if time.time() >= item["deadline"]]
    for rid, kind in due:
        if kind == "question":
            why = ("The user did not answer in time. Do not ask again; decide yourself if that is safe, "
                   "otherwise say what is missing.")
        else:
            why = ("No answer in time, so this was not allowed. Do not retry it; finish what is possible "
                   "and say what is missing.")
        settle(rid, "⌛ No answer in time, denied.", deny(why))


def end_task(sid):
    """Stop the run of a session; its open requests count as denied."""
    with lock:
        if sid not in running:
            return
        stopped.add(sid)
        slot_free.notify_all()
        proc = running.get(sid)
    if proc:    # even if Claude has exited, its children may still run
        threading.Thread(target=terminate, args=(proc,), daemon=True).start()
    close_requests(sid, "⛔ Closed, the task was stopped.")


def expire_tasks():
    for sid, progress in list(progresses.items()):
        with lock:
            s = state["sessions"].get(sid)
            if not s or sid in stopped or progresses.get(sid) is not progress or not progress.began:
                continue
            limit = effective(s["project"], "tasktime")
            if limit == "off" or progress.working() <= SECONDS[limit] * TIME_FACTOR:
                continue
            stop_notes[sid] = f"Stopped after {value_label('tasktime', limit)} (longest task time)."
            stopped.add(sid)
        end_task(sid)


# ---------------------------------------------------------------- Progress

SECRETS = (
    (re.compile(r"(?i)((?:password|passwd|token|secret|api[_-]?key)\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s&;\"']+)"),
     r"\1***"),
    (re.compile(r"(?i)(bearer\s+)[\w.~+/=-]+"), r"\1***"),
    (re.compile(r"(https?://)[^/\s@]+@"), r"\1***@"),
)


def hide_secrets(text):
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return redact(text)


def shorten(text, size=80):
    return text if len(text) <= size else text[:size - 1] + "…"


def describe(block):
    i = block.get("input") or {}
    detail = (i.get("description") or i.get("command") or i.get("file_path")
              or i.get("pattern") or i.get("url") or i.get("query") or "")
    detail = hide_secrets(str(detail)).strip().split("\n")[0]
    # Paths inside a project are shown without the leading folders.
    if detail.startswith(f"{PROJECTS}/"):
        detail = detail[len(str(PROJECTS)) + 1:].partition("/")[2] or detail
    return shorten(f"🔧 {block.get('name')}: {detail}")


class Progress:
    """What one run is doing, collected from Claude's stream-json events."""

    def __init__(self):
        self.lock = threading.Lock()
        self.start = time.time()
        self.note = "Claude is working …"
        self.steps = []      # main steps: {"id", "text", "ok": None, True or False}
        self.agents_now = {}  # tool id -> [description, current step]
        self.tasks = {}      # id -> [subject, status]
        self.created = {}    # tool id of TaskCreate -> provisional task id
        self.files = set()
        self.commands = self.agents = 0
        self.text = ""
        self.force = False
        # Time spent waiting for the user does not count as work.
        self.open, self.waited, self.since, self.began, self.resumed = 0, 0.0, None, None, 0.0

    def wait(self, change):
        with self.lock:
            before, self.open = self.open, max(0, self.open + change)
            if not before and self.open:
                self.since = time.time()
            elif before and not self.open:
                self.resumed = time.time()
                self.waited += self.resumed - self.since
                self.since = None
            self.force = True

    def working(self):
        now = time.time()
        with self.lock:
            return now - (self.began or now) - self.waited - (now - self.since if self.since else 0)

    def feed(self, event):
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            return
        parent = event.get("parent_tool_use_id")
        with self.lock:
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    self.tool(block, parent)
                elif block.get("type") == "tool_result":
                    self.result(block)
                elif block.get("type") == "text" and event.get("type") == "assistant" and not parent:
                    self.text = str(block.get("text") or "").strip() or self.text

    def tool(self, block, parent):
        name, ident = block.get("name"), block.get("id")
        args = block.get("input") if isinstance(block.get("input"), dict) else {}
        if name == "Bash":
            self.commands += 1
        elif name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            self.files.add(args.get("file_path") or args.get("notebook_path"))
        elif name in ("Task", "Agent"):
            self.agents += 1
        if parent:    # belongs to a subagent, not a step of its own
            if parent in self.agents_now:
                self.agents_now[parent][1] = describe(block)
        elif name == "TodoWrite":
            todos = args.get("todos") if isinstance(args.get("todos"), list) else []
            self.tasks = {str(n): [str(t.get("content", "")), t.get("status")]
                          for n, t in enumerate(todos, 1) if isinstance(t, dict)}
        elif name == "TaskCreate":
            self.created[ident] = str(len(self.tasks) + 1)
            self.tasks[self.created[ident]] = [str(args.get("subject", "")), "pending"]
        elif name == "TaskUpdate":
            task = self.tasks.get(str(args.get("taskId")))
            if task:
                task[:] = [str(args.get("subject") or task[0]), args.get("status") or task[1]]
                if task[1] == "deleted":
                    del self.tasks[str(args.get("taskId"))]
        else:
            self.steps.append({"id": ident, "text": describe(block), "ok": None})
            if name in ("Task", "Agent"):
                self.agents_now[ident] = [shorten(hide_secrets(str(args.get("description", "agent"))), 50), ""]

    def result(self, block):
        ident = block.get("tool_use_id")
        self.agents_now.pop(ident, None)
        given = self.created.pop(ident, None)
        real = re.search(r"#(\d+)", str(block.get("content")))
        if given and real and given in self.tasks:
            self.tasks[real[1]] = self.tasks.pop(given)
        for step in self.steps:
            if step["id"] == ident:
                step["ok"] = not block.get("is_error")

    def counters(self):
        found = (("files", len(self.files)), ("commands", self.commands), ("agents", self.agents))
        return " · ".join(f"{name} {n}" for name, n in found if n)

    def lines(self):
        marks = {True: "✓", False: "✗", None: "·"}
        return [f"{marks[s['ok']]} {s['text']}" for s in list(self.steps)]

    def body(self, sid, detail):
        with self.lock:
            current = next((s for s in reversed(self.steps) if s["ok"] is None), None)
            out = [f"▶ {current['text']}" if current else self.note]
            if self.open:
                out.insert(0, "🔐 Waiting for your answer")
            if detail != "compact":
                done = [line for s, line in zip(self.steps, self.lines()) if s["ok"] is not None]
                out += done[-(10 if detail == "detailed" else 4):]
                if self.tasks:
                    finished = sum(t[1] == "completed" for t in self.tasks.values())
                    active = next((t[0] for t in self.tasks.values() if t[1] == "in_progress"), "")
                    out.append(shorten(f"📋 {finished}/{len(self.tasks)} {active}", 100))
                if self.counters():
                    out.append(self.counters())
                for description, step in list(self.agents_now.values())[:5]:
                    out.append(shorten(f"🤖 {description}: {step or 'starting'}", 100))
                if queues.get(sid):
                    out.append(f"📨 {len(queues[sid])} queued")
                if detail == "detailed" and self.text:
                    out.append("\n" + shorten(hide_secrets(self.text), 500))
        text = "\n".join(out)
        limits = usage_line()
        while units(text) > 3200:
            text = text[:len(text) - 100] + "…"
        return text + (f"\n\n{limits}" if limits else "")


def progress_params(sid, progress, body):
    head = f"⏳ {label(sid)} · {elapsed(time.time() - progress.start)}"
    rows = [[("⛔ Stop", f"stop:{sid}"), (f"🔎 {DETAILS[state['progress']]}", f"progress:{sid}")]]
    return dict(chat_id=ALLOWED, text=f"{head}\n{body}", reply_markup=keyboard(rows))


def elapsed(seconds):
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds < 3600 else duration(seconds)


def report_progress(sid, progress, message_id, done, body):
    """Own thread: only the newest state is sent, and Claude's output is never held up."""
    last, gap, blocked = time.time(), PROGRESS_EVERY, 0.0
    while not done.wait(min(0.2, PROGRESS_EVERY)):
        try:
            now = time.time()
            if now < blocked:
                continue
            new = progress.body(sid, state["progress"])
            since = now - last
            if not (progress.force or new != body and since >= gap or since >= PROGRESS_IDLE):
                continue
            if progress.note.startswith("Waiting") and not since >= PROGRESS_IDLE:
                continue
            progress.force = False
            if done.is_set():
                break
            last, body = now, new
            api("editMessageText", _timeout=10, _attempts=1, message_id=message_id,
                **progress_params(sid, progress, new))
        except TelegramError as e:
            if e.code == 429:
                gap = min(60, gap * 2)
                blocked = time.time() + max(e.retry_after, gap)
                body = None
        except Exception as e:
            log("progress failed:", repr(e))


def submit(sid, prompt, announce=True):
    with lock:
        if sid not in state["sessions"]:
            return
        queued = sid in running
        if queued:
            queues.setdefault(sid, []).append(prompt)
        else:
            running[sid] = None
            started_at[sid] = time.time()
            state["running"][sid] = prompt
        save()
    if queued:
        if announce:
            with lock:
                asking = any(item["sid"] == sid for item in requests.values())
            send("⏳ This session is waiting for your answer above. Your message is queued." if asking else
                 "⏳ This session is still working. Your message is queued.")
        return
    report()    # first report the work, then look whether an update is being installed
    if installing():
        with lock:
            running.pop(sid, None)
            state["running"].pop(sid, None)
            add_job(sid, time.time(), prompt, "update")
        report()
        send("⏳ An update is being installed. Your message runs after the restart.")
        return
    threading.Thread(target=worker, args=(sid, prompt), daemon=True).start()


def offer_retry(sid, prompt, text="🔁 Retry"):
    rid = uuid.uuid4().hex[:12]
    with lock:
        state["retry"][rid] = {"sid": sid, "prompt": prompt}
        for old in list(state["retry"])[:-10]:
            del state["retry"][old]
        save()
    return [(text, f"retry:{rid}")]


def worker(sid, prompt):
    while prompt is not None and not closing:
        with lock:
            state["running"][sid] = prompt
            save()
        try:
            until = run(sid, prompt)
            if until:
                hold_for_limit(sid, prompt, until)
        except Exception as e:
            log("run failed:", repr(e))
            try:
                send(f"⚠️ {label(sid)}\nInternal error: {redact(e)}", [offer_retry(sid, prompt)])
            except Exception as e2:
                log("send failed:", repr(e2))
        if closing:
            return
        with lock:
            stopped.discard(sid)    # a stop never reaches messages sent after it
            stop_notes.pop(sid, None)
            if sid in state["sessions"]:
                state["sessions"][sid]["seen"] = time.time()
            slots.discard(sid)
            slot_free.notify_all()
            q = queues.get(sid)
            prompt = q.pop(0) if q else None
            if prompt is None:
                queues.pop(sid, None)
                running.pop(sid, None)
                state["running"].pop(sid, None)
            save()
        report()


def signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def terminate(proc, grace=8):
    """End the whole process group, including children that outlive Claude."""
    signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(grace)
    except subprocess.TimeoutExpired:
        pass
    signal_group(proc, signal.SIGKILL)
    proc.wait()


def lines(proc, done):
    """Output lines of Claude. A leftover process holding stdout open is ended."""
    fd, buffer, deadline = proc.stdout.fileno(), b"", None
    while True:
        if select.select([fd], [], [], 0.2)[0]:
            data = os.read(fd, 65536)
            if not data:
                break
            *complete, buffer = (buffer + data).split(b"\n")
            for line in complete:
                yield line.decode("utf-8", "replace")
        if done() or proc.poll() is not None:    # done() is polled all the time
            deadline = deadline or time.time() + EXIT_GRACE
        else:    # a new turn has started
            deadline = None
        if deadline and time.time() > deadline:
            terminate(proc, 2)
            break
    if buffer:
        yield buffer.decode("utf-8", "replace")


def run(sid, prompt):
    s = state["sessions"][sid]
    is_command = prompt.startswith("/")
    with lock:
        if s["title"] in UNNAMED and not is_command:
            s["title"] = " ".join(visible(prompt).split())[:40]
        s["updated"] = time.time()
        save()
        full = len(slots) >= MAX_PARALLEL
    progress = progresses[sid] = Progress()
    if full:
        progress.note = f"Waiting for a free slot ({MAX_PARALLEL} tasks are running)."
    body = progress.body(sid, state["progress"])
    # A failure here never stops the task.
    sent = quiet("sendMessage", **progress_params(sid, progress, body))
    status = sent and sent["message_id"]
    done = threading.Event()
    reporter = None
    if status:
        reporter = threading.Thread(target=report_progress, args=(sid, progress, status, done, body), daemon=True)
        reporter.start()
    try:
        return follow(sid, prompt, s, progress)
    finally:
        done.set()
        progresses.pop(sid, None)
        if reporter:
            reporter.join(1)
        if status and not closing:
            quiet("deleteMessage", chat_id=ALLOWED, message_id=status)


def follow(sid, prompt, s, progress):
    """Run Claude and send the answer; return a time if a usage limit was hit."""
    with lock:
        while len(slots) >= MAX_PARALLEL and sid not in stopped:
            progress.force = True    # show the change as soon as a slot is free
            slot_free.wait(0.5)
        if sid not in stopped:
            slots.add(sid)
    progress.note = "Claude is working …"

    project = s["project"]
    args = [CLAUDE, "-p", "--output-format", "stream-json", "--verbose",
            "--permission-mode", effective(project, "mode"),
            "--input-format", "stream-json", "--permission-prompt-tool", "stdio",
            "--resume" if transcript(sid) else "--session-id", sid]
    for name in ("model", "effort"):
        if effective(project, name) != "default":
            args += [f"--{name}", effective(project, name)]
    settings = compile_rules(project)
    if settings:
        args += ["--settings", json.dumps(settings)]
    # Git and work rules are part of a message, and only sent when this session has not got them yet.
    block = "" if prompt.startswith("/") else git_text(project) + work_text(project)
    digest = hashlib.sha1(block.encode()).hexdigest()[:12] if block else None
    if not block or s.get("rules") == digest:
        block = digest = None
    message = prompt + (block or "")
    with lock:
        proc = None
        if sid not in stopped:
            proc = subprocess.Popen(args, cwd=PROJECTS / s["project"], env=child_env(),
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            running[sid] = proc

    result, compacted, noise, start = None, None, [], time.time()
    limited, reset, credits = False, None, False
    channel, turn, tasks, active_at = None, True, {}, time.time()
    sent, ended, senders = False, [], []

    def finished():
        """Polled while Claude runs; closes stdin once nothing more is expected."""
        quiet_for = time.time() - max(active_at, progress.resumed)
        if not channel.closed and not progress.open:
            if turn or not tasks:    # a silent turn must not keep the run open for good
                limit = BACKGROUND_TIME if turn else IDLE_CLOSE
            else:
                shells = all(kind == "local_bash" for kind, _ in tasks.values())
                limit = EXIT_GRACE if shells and queues.get(sid) else BACKGROUND_TIME
            if quiet_for >= limit:
                ended[:] = [name for _, name in tasks.values()]
                channel.close()
        return channel.closed and (not turn or quiet_for >= BACKGROUND_TIME)

    def post(found, note=""):
        """Send an answer while Claude goes on; the order is kept."""
        previous = senders[-1] if senders else None

        def work():
            if previous:
                previous.join()
            try:
                deliver(sid, prompt, found, compacted, progress, start, note)
            except Exception as e:
                log("answer not sent:", repr(e))
        senders.append(threading.Thread(target=work, daemon=True))
        senders[-1].start()

    if proc:
        channel = Channel(proc.stdin)
        progress.began = time.time()
        try:
            channel.prompt(message)
            for line in lines(proc, finished):
                try:
                    e = json.loads(line)
                    kind = e.get("type")
                except (ValueError, AttributeError):
                    noise = (noise + [line.strip()])[-15:]
                    continue
                if kind == "keep_alive":
                    continue
                active_at = time.time()
                if kind == "control_request":
                    try:
                        open_request(sid, channel, progress, e)
                    except Exception as error:
                        log("request not understood:", repr(error))
                        channel.refuse(e.get("request_id"), "The bot could not handle this request.")
                    continue
                if kind == "control_cancel_request":
                    close_request(channel, e.get("request_id"))
                    continue
                try:
                    progress.feed(e)
                    if kind == "rate_limit_event":
                        usage_from_event(e.get("rate_limit_info") or {})
                except Exception as error:
                    log("event not understood:", repr(error))
                if kind == "assistant" and digest:    # Claude has received the rules
                    with lock:
                        s["rules"], digest = digest, None
                        save()
                subtype = e.get("subtype")
                if kind == "system" and subtype == "init" \
                        or kind == "assistant" and not e.get("parent_tool_use_id"):
                    turn, progress.note = True, "Claude is working …"
                if kind == "system" and subtype == "background_tasks_changed":
                    found = e.get("tasks")
                    if isinstance(found, list) and all(isinstance(t, dict) for t in found):
                        tasks = {str(t.get("task_id")): (str(t.get("task_type")),
                                                        str(t.get("description") or t.get("task_type")))
                                 for t in found}
                if kind == "result":
                    turn = False
                    # After background work an empty result may follow the real one.
                    if result is not None and e.get("num_turns") == 0 \
                            and not (e.get("result") or e.get("errors") or e.get("is_error")):
                        continue
                    if result is not None and not sent:
                        post(result)
                    result, sent = e, False
                    if tasks:
                        progress.note = "Background tasks are running …"
                        post(result, "🔄 Still running in the background: " + task_names(n for _, n in tasks.values()))
                        sent = True
                elif subtype == "compact_boundary":
                    compacted = e.get("compact_metadata") or {}
                    with lock:    # the summary may have dropped them
                        if s.pop("rules", None):
                            save()
                elif kind == "rate_limit_event":
                    info = e.get("rate_limit_info") or {}
                    if info.get("status") == "rejected":
                        limited, reset = True, info.get("resetsAt") or reset
                        credits = info.get("errorCode") == "credits_required"
                elif kind == "assistant":
                    limited = limited or e.get("error") == "rate_limit"
        finally:
            with lock:
                progress.began = None    # the task time ends here
            channel.close()
            close_requests(sid, "⛔ Closed, the task has ended.")
        try:
            proc.wait(EXIT_GRACE)
        except subprocess.TimeoutExpired:
            terminate(proc, 2)
    for sender in senders:
        sender.join()
    if closing:
        return

    with lock:
        was_stopped = sid in stopped
        why = stop_notes.get(sid)
    if was_stopped:
        if why:
            send(f"⛔ {label(sid)}\n{why}", [offer_retry(sid, CONTINUE, "▶️ Continue")])
        else:
            send(f"⛔ {label(sid)}\nStopped.")
        return
    if limited and not credits and (result is None or result.get("is_error")):
        return max(reset or 0, time.time() + 60) if reset else time.time() + 1800
    note = f"⚠️ Background tasks were ended: {task_names(ended)}" if ended else ""
    if result is None:
        rows = step_rows(sid, progress)
        limits = usage_line()
        limits = f"\n\n{limits}" if limits else ""
        text = "\n".join(noise) or f"Claude exited with code {proc.returncode}."
        send(f"⚠️ {label(sid)}\n{text}{limits}", [offer_retry(sid, prompt)] + rows)
    elif not sent:
        deliver(sid, prompt, result, compacted, progress, start, note)
    elif note:
        send(f"⚠️ {label(sid)}\n{note}")
    elif turn and proc.returncode:
        send(f"⚠️ {label(sid)}\nClaude stopped unexpectedly (code {proc.returncode}).",
             [offer_retry(sid, CONTINUE)])


def task_names(names):
    return shorten(", ".join(hide_secrets(" ".join(n.split())) for n in names), 200)


def step_rows(sid, progress):
    if not progress.steps:
        return []
    rid = uuid.uuid4().hex[:12]
    with lock:
        run_steps[rid] = (label(sid), progress.lines())
        for old in list(run_steps)[:-20]:
            del run_steps[old]
    return [[("🧾 Steps", f"steps:{rid}")]]


def deliver(sid, prompt, result, compacted, progress, start, note=""):
    """Send one answer of a run."""
    rows = step_rows(sid, progress)
    limits = usage_line()
    limits = f"\n\n{limits}" if limits else ""
    text = result.get("result") or "\n".join(map(str, result.get("errors") or []))
    if compacted is not None and prompt.startswith("/compact"):    # not when Claude did it by itself
        before = compacted.get("pre_tokens")
        text = "🗜 Session compacted." + (f" Before: {before} tokens." if before else "")
    denied = {str(d.get("tool_name")) for d in result.get("permission_denials") or []}
    denied -= {"AskUserQuestion", "ExitPlanMode"}    # the user saw these
    if denied:
        text += "\n\n🚫 Not allowed: " + ", ".join(sorted(denied))
    icon = "✅"
    if result.get("is_error"):
        icon = "⚠️"
        rows.insert(0, offer_retry(sid, prompt))
    if sid != state["current"]:
        rows.append([("↪️ Open this session", f"use:{sid}")])
    counters = f"\n{progress.counters()}" if progress.counters() else ""
    send(f"{icon} **{label(sid)}** ({int(time.time() - start)} s){counters}\n\n{text or 'Done.'}"
         + (f"\n\n{note}" if note else "") + limits, rows or None)


# ---------------------------------------------------------------- Schedule

def when(ts):
    try:
        day, now = time.localtime(ts), time.time()
        clock = time.strftime("%H:%M", day)
        for offset, name in ((0, "today"), (86400, "tomorrow")):
            if day[:3] == time.localtime(now + offset)[:3]:
                return f"{name} {clock}"
        return time.strftime("%d.%m. %H:%M", day)
    except (OverflowError, ValueError, OSError):
        return "?"


def add_job(sid, at, prompt, kind="user"):
    with lock:
        state["jobs"].append({"id": uuid.uuid4().hex[:12], "sid": sid, "at": at,
                              "prompt": prompt, "kind": kind})
        save()


def hold_for_limit(sid, prompt, until):
    """Resume this session, then its waiting messages, once the limit resets."""
    first = resume_prompt(sid, prompt)
    with lock:
        waiting = queues.pop(sid, [])
        for n, p in enumerate([first] + waiting):
            add_job(sid, until + 30 + n / 1000, p, "limit")
    minutes = max(1, round((until + 30 - time.time()) / 60))
    hours, minutes = divmod(minutes, 60)
    left = f"{hours} h {minutes} min" if hours else f"{minutes} min"
    send(f"⏸ {label(sid)}\nUsage limit reached. I continue automatically {when(until + 30)} (in {left}).",
         [[("🕒 Scheduled", "jobs")]])


def start_due_jobs():
    with lock:
        due = sorted((j for j in state["jobs"] if j["at"] <= time.time()), key=lambda j: j["at"])
    if not due:
        return
    updating = any(j["kind"] == "update" for j in due) and installing()
    with lock:
        resumed.intersection_update(running)
        start = []
        for j in due:
            if j not in state["jobs"] or (j["kind"] == "update" and updating):
                continue
            if j["kind"] == "limit":
                if resumed or j["sid"] in running:
                    continue
                resumed.add(j["sid"])
            state["jobs"].remove(j)
            touch(j["sid"])    # without its job the session must not look unused
            start.append(j)
            if j["kind"] == "limit":
                break
        if start:
            save()
    for j in start:
        if j["sid"] in state["sessions"]:
            send(f"🕒 {label(j['sid'])}\nStarting: {visible(j['prompt'])[:200]}")
            submit(j["sid"], j["prompt"], announce=False)


def announce_update():
    """Say once that an update succeeded or was rolled back."""
    status = updates.read_status("claudebot")
    # Without a result nothing has been installed and checked yet.
    if not status or status.get("state") != "idle" or not status.get("result"):
        return
    installed, failed = status.get("installed"), status.get("failed")
    with lock:
        old, old_failed = state.get("seen_installed"), state.get("seen_failed")
        if (old, old_failed) == (installed, failed):
            return
        state["seen_installed"], state["seen_failed"] = installed, failed
        save()
    if failed and failed != old_failed and status["result"] == "rolled_back":
        send("⚠️ Update failed, previous version restored.")
    elif installed != old and status["result"] in ("ok", "ok_offline"):
        send(f"✅ Updated to {status.get('installed_version') or __version__}")


def scheduler():
    while True:
        time.sleep(TICK)
        for step in (flush_outbox, start_due_jobs, announce_update, cleanup_sessions,
                     expire_requests, expire_tasks):
            try:
                step()
            except Exception as e:
                log("scheduler failed:", repr(e))


def parse_in(text):
    """(timestamp, prompt); None if not understood or more than a year ahead."""
    m = re.match(r"((?:\d+\s*(?:d|h|std|min|m)\b\s*|\d+[dhm](?=\d))+)(.*)", text, re.S | re.I)
    if not m:
        return None
    unit = {"d": 86400, "h": 3600, "std": 3600, "min": 60, "m": 60}
    found = re.findall(r"(\d+)\s*(std|min|d|h|m)", m[1], re.I)
    if any(len(n) > 9 for n, _ in found):
        return None
    secs = sum(int(n) * unit[u.lower()] for n, u in found)
    if secs > YEAR:
        return None
    return time.time() + secs, m[2].strip()


def parse_at(text):
    m = re.match(r"(?:(\d{1,2})\.(\d{1,2})\.\s+)?(\d{1,2}):(\d{2})\b\s*(.*)", text, re.S)
    if not m:
        return None
    now = time.localtime()
    day, month = int(m[1] or now.tm_mday), int(m[2] or now.tm_mon)
    hour, minute = int(m[3]), int(m[4])
    if hour > 23 or minute > 59 or not 1 <= month <= 12 or not 1 <= day <= 31:
        return None

    def stamp(year, d):
        return time.mktime((year, month, d, hour, minute, 0, 0, 0, -1))
    year = now.tm_year
    ts = stamp(year, day)
    if ts <= time.time():
        if m[1]:
            year += 1
            ts = stamp(year, day)
        else:
            ts = stamp(year, day + 1)
    if m[1] and time.localtime(ts)[1:3] != (month, day):
        return None    # no such date, e.g. 31.02.
    return ts, m[5].strip()


def later_time(choice):
    if choice == "8am":
        now = time.localtime()
        return time.mktime((now.tm_year, now.tm_mon, now.tm_mday + 1, 8, 0, 0, 0, 0, -1))
    return time.time() + {"1h": 3600, "3h": 10800}[choice]


def confirm_job(sid, at, prompt):
    add_job(sid, at, prompt)
    send(f"🕒 Scheduled for {when(at)} in {label(sid)}:\n{visible(prompt)[:500]}", [[("🕒 Scheduled", "jobs")]])


def schedule(sid, parsed):
    if not parsed:
        return send("Usage (at most 365 days ahead):\n/in 5h Finish the tests\n/in 1h30m Text\n"
                    "/at 18:30 Text\n/at 24.12. 09:00 Text\n\n"
                    "Without text Claude continues where it left off.")
    confirm_job(sid, parsed[0], styled(sid, parsed[1]) if parsed[1] else CONTINUE)


def take_later(sid, text):
    """If "Send later" was chosen, schedule this message instead of sending it."""
    with lock:
        later = state.get("later")
        if not later or later["sid"] != sid:
            return False
        del state["later"]
        save()
    confirm_job(sid, later_time(later["choice"]), styled(sid, with_uploads(sid, text)))
    return True


def show_later():
    show("⏰ **Send later**\nChoose a time, then write the message.\nOr use /in 5h Text, /at 18:30 Text.",
         [[(text, f"later:{k}") for k, text in LATER.items()], [("Cancel", "cancel")]])


def show_jobs():
    jobs = sorted(state["jobs"], key=lambda j: j["at"])
    if not jobs:
        return show("Nothing scheduled. New: /in 5h Text or /at 18:30 Text", [[("⬅️ Back", "menu")]])
    notes = {"limit": " (after limit)", "update": " (after update)"}
    text = "\n\n".join(f"{n}. {when(j['at'])} · {label(j['sid'])}{notes.get(j['kind'], '')}\n"
                       f"{visible(j['prompt'])[:200]}" for n, j in enumerate(jobs, 1))
    rows = [[(f"🗑 Remove {n}", f"jobdel:{j['id']}")] for n, j in enumerate(jobs, 1)]
    show("🕒 **Scheduled**\n\n" + text, rows + [[("⬅️ Back", "menu")]])


def drop_jobs(test):
    with lock:
        before = len(state["jobs"])
        state["jobs"] = [j for j in state["jobs"] if not test(j)]
        save()
        return before - len(state["jobs"])


# ---------------------------------------------------------------- Input

def in_lane(sid, task):
    """Run slow input in the background and keep the order within a session."""
    with lock:
        if sid in lanes:
            lanes[sid].append(task)
            return
        lanes[sid] = []
    report()

    def work(task):
        while task:
            try:
                task()
            except Exception as e:
                log("input failed:", type(e).__name__, e)
                try:
                    send(f"⚠️ Error: {redact(e)}")
                except Exception as e2:
                    log("send failed:", repr(e2))
            with lock:
                if lanes[sid]:
                    task = lanes[sid].pop(0)
                else:
                    del lanes[sid]
                    task = None
        report()
    threading.Thread(target=work, args=(task,), daemon=True).start()


def with_uploads(sid, text):
    with lock:
        files = uploads.pop(sid, [])
        if files:
            save()
    return text + "\n\nUploaded files: " + ", ".join(files) if files else text


def receive_file(msg, sid):
    touch(sid)
    kind = next((k for k in ("document", "video", "audio", "voice", "animation") if msg.get(k)), None)
    f = msg[kind] if kind else msg["photo"][-1]
    if f.get("file_size", 0) > 20 * 1024 * 1024:
        return send("The file is too large. Telegram lets bots load at most 20 MB.")
    remote = api("getFile", file_id=f["file_id"])["file_path"]
    name = re.sub(r"[^\w.-]+", "_", f.get("file_name") or Path(remote).name).lstrip(".") or "file"
    root = PROJECTS / state["sessions"][sid]["project"]
    folder = root / "uploads"
    folder.mkdir(exist_ok=True)
    target, n = folder / name, 1
    while target.exists():
        target, n = folder / f"{Path(name).stem}-{n}{Path(name).suffix}", n + 1
    try:
        with open(target, "wb") as out:
            download(remote, out)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    exclude = root / ".git" / "info" / "exclude"
    if (root / ".git").is_dir():
        exclude.parent.mkdir(exist_ok=True)
        old = exclude.read_text() if exclude.exists() else ""
        if "/uploads/" not in old.splitlines():
            exclude.write_text(old.rstrip("\n") + "\n/uploads/\n")
    with lock:
        uploads.setdefault(sid, []).append(f"uploads/{target.name}")
        save()
    caption = (msg.get("caption") or "").strip()
    if caption:
        submit(sid, styled(sid, with_uploads(sid, caption)))
    else:
        send(f"📎 Saved: uploads/{target.name}\nNow write what Claude should do with it.")


def receive_voice(msg, sid):
    touch(sid)
    f = msg["voice"]
    if f.get("file_size", 0) > 20 * 1024 * 1024:
        return send("The file is too large. Telegram lets bots load at most 20 MB.")
    try:
        remote = api("getFile", file_id=f["file_id"])["file_path"]
        with tempfile.NamedTemporaryFile(suffix=".oga") as tmp:
            download(remote, tmp)
            with voice_lock:
                r = subprocess.run([str(VOICE / "venv/bin/python"), str(VOICE / "transcribe.py"), tmp.name],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=600, env=child_env(), stdin=subprocess.DEVNULL)
        if r.returncode:
            raise RuntimeError(f"transcribe.py: code {r.returncode}: {r.stderr.strip()[-800:]}")
    except Exception as e:
        log("transcription failed:", repr(e))
        send("⚠️ Speech recognition failed, saving the recording as a file.")
        return receive_file(msg, sid)
    # Spoken text is never a command, neither for the bot nor for Claude Code.
    text = r.stdout.strip().lstrip("/ \n")
    if not text:
        return send("🎙 No speech detected.")
    send(f"🎙 {text}")
    caption = (msg.get("caption") or "").strip()
    text = f"{text}\n\n{caption}" if caption else text
    if not take_later(sid, text):
        submit(sid, styled(sid, with_uploads(sid, text)))


def stop(sid):
    waiting = drop_jobs(lambda j: j["sid"] == sid and j["kind"] in ("limit", "update"))
    with lock:
        if state["interrupted"].pop(sid, None):
            waiting += 1
        if sid in lanes:
            waiting += len(lanes[sid])
            lanes[sid].clear()
        queues.pop(sid, None)
        save()
        active = sid in running
        if active:
            stopped.add(sid)
            slot_free.notify_all()
        stop_notes.pop(sid, None)
    if not active:
        if waiting:
            send("⛔ Waiting messages discarded.")
        return bool(waiting)
    end_task(sid)
    return True


# ---------------------------------------------------------------- Views

def show_menu():
    cur = state["current"]
    project = active_project()
    refresh_usage()
    with lock:
        tasks = [(sid, time.time() - started_at.get(sid, time.time())) for sid in running]
    lines_ = "".join(f"\n⏳ {label(sid)} ({elapsed(t)})" for sid, t in tasks)
    limits = usage_line()
    show(f"**Claude Code** {__version__}\nProject: {project or 'none'}\n"
         f"Session: {title(cur)}\nWork mode: {marked(project, 'mode')}\n"
         f"Prompt style: {marked(project, 'style')}\n"
         f"Running: {len(tasks) or 'nothing'}{lines_}\n"
         + (f"{limits}\n" if limits else "") + "\nJust write, your message goes to Claude.",
         [[(f"⛔ Stop: {title(sid)}", f"stop:{sid}")] for sid, _ in tasks[:3]] +
         [[("📁 Projects", "projects"), ("💬 Sessions", "sessions")],
          [("➕ New session", "new"), ("📜 History", "history")],
          [("✨ Prompt style", "style"), ("⚙️ Work mode", "mode")],
          [("⏰ Send later", "in"), ("🕒 Scheduled", "jobs")],
          [("⋯ More", "more")]])


def show_more():
    show("**More**",
         [[("🗜 Compact", "compact"), ("🗑 Delete session", "delete")],
          [("➕ New project", "newproj"), ("🔄 Updates", "upd")],
          [("📊 Usage", "usage"), ("ℹ️ Status", "status")],
          [("⬅️ Back", "menu")]])


def scope_of(project):
    return key(project) if project else "-"


def resolve_scope(scope):
    """(found, project or None for the common scope); tells the user if the project is gone."""
    if scope == "-":
        return True, None
    project = find_project(scope)
    if not project:
        send("This project no longer exists.")
    return bool(project), project


def show_settings():
    show("🎛 **Settings**\nThey apply to all projects. A project can differ: 📁 project → ⚙️ Project settings.",
         [[(title_, f"sg:-:{group}")] for group, title_ in GROUPS.items()]
         + [[(f"Progress detail: {DETAILS[state['progress']]}", "detail")], [("⬅️ Back", "menu")]])


def show_project_settings(project):
    if not project:
        return show_settings()
    config, scope = project_config(project), key(project)
    own = sum(is_own(project, name) for name in SETTINGS)
    rows = [[(title_, f"sg:{scope}:{group}")] for group, title_ in GROUPS.items()]
    if own or config["rules"] or config["off"] or config["instructions"]:
        rows.append([("🌐 Reset all to common", f"sr:{scope}")])
    rows.append([("⬅️ Back", f"p:{scope}")])
    show(f"⚙️ **{project}** settings\n🌐 common · 📌 only this project\n"
         f"Own values: {own}, command rules: {len(config['rules'])}", rows)


def show_group(project, group):
    scope, rows = scope_of(project), []
    for name, (title_, its_group, _, _) in SETTINGS.items():
        if its_group != group:
            continue
        text = f"{title_}: {value_label(name, effective(project, name))}"
        if project:
            text = ("📌 " if is_own(project, name) else "🌐 ") + text
        elif overriding(name):
            text += f" · 📌 {len(overriding(name))}"
        view_name = name if not project and name in ("mode", "style") else f"so:{scope}:{name}"
        rows.append([(text, view_name)])
    if group == "work":
        rows.append([("✏️ Own instructions" + (": set" if project_config(project)["instructions"] else ""),
                      f"wv:{scope}"), ("⚡ Profiles", f"wp:{scope}")])
    if group == "perm":
        rows.append([(f"📜 Command rules ({len(effective_rules(project))})", f"ru:{scope}")])
    rows.append([("⬅️ Back", f"sg:{scope}" if project else "settings")])
    text = [f"⚙️ **{project}** · {GROUPS[group]}" if project else f"🎛 **{GROUPS[group]}**"]
    if project:
        text.append("🌐 common · 📌 only this project")
    if group == "work":
        text.append("Claude gets these with the first message of a session and after changes. "
                    "Stricter rules of the system still apply.")
    if group == "git":
        text.append("Claude gets these rules in projects with Git. Stricter rules of the system still apply.")
    if group == "perm":
        text.append("Rules for the commands Claude may run.")
    show("\n".join(text), rows)


def show_options(project, name):
    title_, group, _, _ = SETTINGS[name]
    scope = scope_of(project)
    mine = is_own(project, name)
    current = effective(project, name)
    choices = dict(options(name))
    custom = current if name == "hours" and current not in choices and (mine or not project) else None
    if custom:
        choices[custom] = custom
    rows = []
    if project:
        check = "" if mine else "✅ "
        rows.append([(f"{check}🌐 Use common ({value_label(name, common_value(name))})", f"sv:{scope}:{name}:~")])
    for value, text in choices.items():
        check = "✅ " if value == current and (mine or not project) else ""
        rows.append([(check + text, f"sv:{scope}:{name}:{value}")])
    if name == "hours":
        rows.append([("✏️ Own hours", f"sv:{scope}:{name}:own")])
    rows.append([("⬅️ Back", f"sg:{scope}:{group}")])
    text = [f"**{title_}**" + (f" · {project}" if project else "")]
    if name == "mode":
        text += [f"{t}: {why}" for t, why in MODES.values()]
    if name in DELEGATION[1:] and effective(project, "delegate") == "off":
        text.append("Subagents are off, so this has no effect.")
    if not project and overriding(name):
        text.append("📌 Own value in: " + ", ".join(overriding(name)))
    show("\n".join(text), rows)


def settings_action(name, arg):
    scope, _, rest = arg.partition(":")    # hours contain colons: split only from the left
    found, project = resolve_scope(scope)
    if not found:
        return
    if name == "sg":
        return show_group(project, rest) if rest in GROUPS else show_project_settings(project)
    if name in ("sr", "sry"):
        if not project:
            return show_settings()
        if name == "sr":
            config = project_config(project)
            count = sum(is_own(project, n) for n in SETTINGS)
            extra = " and remove its own instructions" if config["instructions"] else ""
            return show(f"Reset {count} settings and {len(config['rules'])} command rules of **{project}** "
                        f"to common{extra}?", [[("🌐 Yes, reset", f"sry:{scope}"), ("Cancel", f"sg:{scope}")]])
        with lock:
            project_config(project, True).update(values={}, rules=[], off=[], instructions="")
            state["cleanup_since"] = time.time()
            save()
        return show_project_settings(project)
    setting, _, value = rest.partition(":")
    if setting not in SETTINGS:
        return send("This option no longer exists.")
    if name == "so":
        return show_options(project, setting)
    if value == "own" and setting == "hours":
        return ask_input("hours", cancel=f"so:{scope}:hours", scope=scope)
    if value == "~" and project:
        set_value(project, setting, None)
    elif valid(setting, value):
        if setting == "hours" and value != "off":
            value = hours_text(parse_hours(value))
        set_value(project, setting, value)
    else:
        return send("This option no longer exists.")
    show_group(project, SETTINGS[setting][1])


def set_instructions(project, text):
    with lock:
        project_config(project, True)["instructions"] = text
        save()


def show_instructions(project, note=""):
    scope = scope_of(project)
    own = project_config(project)["instructions"]
    common = state["config"]["common"]["instructions"]
    rows = [[("✏️ Edit" if own else "➕ Add", f"we:{scope}")] + ([("🗑 Clear", f"wc:{scope}")] if own else [])]
    rows.append([("⬅️ Back", f"sg:{scope}:work")])
    text = [f"{note}✏️ **Own instructions**" + (f" · {project}" if project else ""),
            "Claude gets the common and the project's text, both."]
    if project:
        text.append(f"🌐 Common:\n{common}" if common else "🌐 Common: none")
        text.append(f"📌 This project:\n{own}" if own else "📌 This project: none")
    else:
        text.append(own or "None yet.")
    show("\n".join(text), rows)


def input_instructions(pending, text):
    found, project = resolve_scope(pending["scope"])
    if found:
        set_instructions(project, text)
        show_instructions(project, "Saved.\n")
    return True


def profile_matches(project, values):
    if values["delegate"] == "off":
        return effective(project, "delegate") == "off"
    return all(effective(project, n) == v for n, v in values.items())


def show_profiles(project):
    scope = scope_of(project)
    rows = [[(("✅ " if profile_matches(project, values) else "") + name, f"wp:{scope}:{n}")]
            for n, (name, values) in enumerate(PROFILES)]
    rows.append([("⬅️ Back", f"sg:{scope}:work")])
    show("⚡ **Profiles**" + (f" · {project}" if project else "")
         + "\nOne tap sets how subagents are used. You see the values first.", rows)


def work_action(name, arg):
    scope, _, rest = arg.partition(":")
    found, project = resolve_scope(scope)
    if not found:
        return
    if name == "wv":
        show_instructions(project)
    elif name == "we":
        ask_input("instructions", cancel=f"wv:{scope}", scope=scope)
    elif name == "wc":
        show("Clear the own instructions" + (f" of **{project}**" if project else "") + "?",
             [[("🗑 Yes, clear", f"wcy:{scope}"), ("Cancel", f"wv:{scope}")]])
    elif name == "wcy":
        set_instructions(project, "")
        show_instructions(project)
    elif rest.isdigit() and int(rest) < len(PROFILES):
        title_, values = PROFILES[int(rest)]
        if name == "wy":
            for setting, value in values.items():
                set_value(project, setting, value)
            return show_group(project, "work")
        text = [f"**{title_}**" + (f" · {project}" if project else " · all projects")]
        text += [f"{SETTINGS[n][0]}: {value_label(n, v)}" for n, v in values.items()]
        show("\n".join(text), [[("✅ Set", f"wy:{scope}:{rest}"), ("Cancel", f"wp:{scope}")]])
    else:
        show_profiles(project)


def rule_line(rule, mark_):
    return f"{mark_}{ACTIONS[rule['action']]}{'🕒' if rule['hours'] else ''} {rule['pattern']}"


def show_rules(project, page=0):
    scope, items = scope_of(project), []
    if project:
        config = project_config(project)
        replaced = {r["pattern"] for r in config["rules"]}
        items = [(r, "🚫 " if r["id"] in config["off"] else "🌐 ")
                 for r in state["config"]["common"]["rules"] if r["pattern"] not in replaced]
        items += [(r, "📌 ") for r in config["rules"]]
    else:
        items = [(r, "") for r in state["config"]["common"]["rules"]]
    shown, nav, count = paginate(items, page, f"ru:{scope}", ("‹ Back", "More ›"))
    rows = [[(shorten(rule_line(r, m), 58), f"rv:{scope}:{r['id']}")] for r, m in shown] + nav
    rows.append([("➕ Add", f"rn:{scope}"), ("💡 Suggestions", f"rs:{scope}")])
    rows.append([("⬅️ Back", f"sg:{scope}:perm")])
    text = [f"📜 **Command rules**{count}" + (f" · {project}" if project else ""),
            "✅ allow · ❓ ask me · ⛔ deny · 🕒 certain hours", "⛔ wins over ❓, ❓ wins over ✅."]
    if project:
        text.append("🌐 common · 📌 only this project · 🚫 switched off here")
    if not items:
        text.append("No rules yet.")
    show("\n".join(text), rows)


def find_rule(project, ident):
    """(rule, belongs to this scope) or (None, False)."""
    for rule in project_config(project)["rules"]:
        if rule["id"] == ident:
            return rule, True
    if project:
        for rule in state["config"]["common"]["rules"]:
            if rule["id"] == ident:
                return rule, False
    return None, False


def rule_effect(rule):
    action, hours = rule["action"], rule["hours"]
    if not hours:
        return {"allow": "✅ Claude may run this without asking.", "ask": "❓ Claude has to ask you first.",
                "deny": "⛔ Claude may not run this."}[action]
    if action == "deny":
        return f"⛔ Denied {hours}, otherwise as if there were no rule."
    return f"{'✅ Allowed' if action == 'allow' else '❓ Asks first'} {hours}, denied at other times."


def show_rule(project, ident, note=""):
    scope = scope_of(project)
    rule, own = find_rule(project, ident)
    if not rule:
        return send("This rule no longer exists.")
    rows = []
    if own:
        rows.append([(("• " if rule["action"] == a else "") + f"{ACTIONS[a]} {a.capitalize()}",
                      f"ra:{scope}:{ident}:{a}") for a in ACTIONS])
        rows.append([("🕒 Hours", f"rh:{scope}:{ident}"), ("🗑 Delete", f"rd:{scope}:{ident}")])
    else:
        off = ident in project_config(project)["off"]
        rows.append([("Switch on here" if off else "🚫 Switch off here", f"rx:{scope}:{ident}")])
        if not off:
            rows.append([("📌 Change only here", f"rc:{scope}:{ident}")])
    rows.append([("⬅️ Back", f"ru:{scope}")])
    text = [f"{note}\n📜 **Command rule**" if note else "📜 **Command rule**",
            f"```\n{rule['pattern']}\n```", rule_effect(rule)]
    if project:
        if own:
            text.append("📌 Only this project.")
        elif ident in project_config(project)["off"]:
            text.append("🌐 Common rule, 🚫 switched off here.")
        else:
            text.append("🌐 Common rule.")
    show("\n".join(text), rows)


def add_rule(project, pattern, action="ask", hours=None):
    """The new rule's id, the existing one with this pattern, or None if the scope is full."""
    with lock:
        rules = project_config(project, True)["rules"]
        same = next((r for r in rules if r["pattern"] == pattern), None)
        if same:
            return same["id"]
        if len(rules) >= MAX_RULES:
            return None
        ident = uuid.uuid4().hex[:8]
        rules.append({"id": ident, "pattern": pattern, "action": action, "hours": hours})
        save()
    return ident


def change_rule(project, ident, **values):
    with lock:
        rule, own = find_rule(project, ident)
        if own:
            rule.update(values)
            save()


def too_many_rules():
    send(f"At most {MAX_RULES} rules. Delete one first.")


def show_suggestions(project):
    scope = scope_of(project)
    have = {r["pattern"] for r, _ in effective_rules(project)}
    rows = []
    for n, (action, text) in enumerate(SUGGESTIONS):
        mark_ = "✓ " if parse_pattern(text) in have else ""
        rows.append([(f"{mark_}{ACTIONS[action]} {text}", f"rs:{scope}:{n}")])
    rows += [[(f"Set: {title_}", f"rs:{scope}:{ident}")] for ident, (title_, _) in RULE_SETS.items()]
    rows.append([("⬅️ Back", f"ru:{scope}")])
    show("💡 **Suggestions**\nTap one to add it. ✓ is already there. A set shows its rules first.", rows)


def missing_rules(project, ident):
    """The rules of a set whose pattern has no rule yet: existing ones are never replaced."""
    have = {r["pattern"] for r, _ in effective_rules(project)}
    found = [(action, parse_pattern(text)) for action, text in RULE_SETS[ident][1]]
    return [(action, pattern) for action, pattern in found if pattern not in have]


def show_rule_set(project, ident):
    scope = scope_of(project)
    have = {r["pattern"] for r, _ in effective_rules(project)}
    lines_ = [f"{'✓ ' if parse_pattern(text) in have else ''}{ACTIONS[action]} {parse_pattern(text)}"
              for action, text in RULE_SETS[ident][1]]
    rows = [[("➕ Add all", f"rs:{scope}:{ident}:add")]] if missing_rules(project, ident) else []
    rows.append([("⬅️ Back", f"rs:{scope}")])
    show(f"**{RULE_SETS[ident][0]}**" + (f" · {project}" if project else "")
         + "\n✓ there is already a rule, it stays as it is.\n```\n" + "\n".join(lines_) + "\n```", rows)


def add_rule_set(project, ident):
    with lock:
        missing = missing_rules(project, ident)
        if len(project_config(project)["rules"]) + len(missing) > MAX_RULES:
            return too_many_rules()
        for action, pattern in missing:
            add_rule(project, pattern, action)
    show_rule_set(project, ident)


def show_rule_hours(project, ident):
    scope = scope_of(project)
    rule, own = find_rule(project, ident)
    if not own:
        return send("This rule no longer exists.")
    name, bracket, _ = rule["pattern"].partition("(")
    if bracket and name != "Bash":
        return send("Hours work only for commands and whole tools.")
    show(f"🕒 When does this rule count?\n```\n{rule['pattern']}\n```",
         [[("No time limit", f"rh:{scope}:{ident}:off")], [("Mon-Fri 08-17", f"rh:{scope}:{ident}:work")],
          [("✏️ Own hours", f"rh:{scope}:{ident}:own")], [("⬅️ Back", f"rv:{scope}:{ident}")]])


def rule_action(name, arg):
    scope, _, rest = arg.partition(":")
    found, project = resolve_scope(scope)
    if not found:
        return
    if name == "ru":
        return show_rules(project, int(rest) if rest.isdigit() else 0)
    if name == "rn":
        return ask_input("rule", cancel=f"ru:{scope}", scope=scope)
    if name == "rs":
        ident, _, add = rest.partition(":")
        if ident in RULE_SETS:
            return add_rule_set(project, ident) if add == "add" else show_rule_set(project, ident)
        if rest.isdigit() and int(rest) < len(SUGGESTIONS):
            action, text = SUGGESTIONS[int(rest)]
            pattern = parse_pattern(text)
            if pattern not in {r["pattern"] for r, _ in effective_rules(project)} \
                    and not add_rule(project, pattern, action):
                return too_many_rules()
        return show_suggestions(project)
    ident, _, choice = rest.partition(":")
    rule, own = find_rule(project, ident)
    if not rule or not own and name not in ("rv", "rx", "rc"):
        return send("This rule no longer exists.")
    if name == "rv":
        show_rule(project, ident)
    elif name == "ra" and choice in ACTIONS:
        if choice == "allow" and is_everything(rule["pattern"]):
            return show("This lets Claude run **every** command without asking. Sure?",
                        [[("✅ Yes", f"ry:{scope}:{ident}"), ("Cancel", f"rv:{scope}:{ident}")]])
        change_rule(project, ident, action=choice)
        show_rule(project, ident)
    elif name == "ry":
        change_rule(project, ident, action="allow")
        show_rule(project, ident)
    elif name == "rh":
        if choice == "own":
            return ask_input("rulehours", cancel=f"rv:{scope}:{ident}", scope=scope, id=ident)
        if choice not in ("off", "work"):
            return show_rule_hours(project, ident)
        change_rule(project, ident, hours=WORK_HOURS if choice == "work" else None)
        show_rule(project, ident)
    elif name == "rd":
        with lock:
            project_config(project)["rules"].remove(rule)
            if not project:
                for config in state["config"]["projects"].values():
                    config["off"] = [x for x in config["off"] if x != ident]
            save()
        show_rules(project)
    elif name == "rx" and not own:
        with lock:
            off = project_config(project, True)["off"]
            off.remove(ident) if ident in off else off.append(ident)
            save()
        show_rule(project, ident)
    elif name == "rc" and not own:
        copy = add_rule(project, rule["pattern"], rule["action"], rule["hours"])
        if not copy:
            return too_many_rules()
        show_rule(project, copy)


def input_hours(pending, text):
    found, project = resolve_scope(pending["scope"])
    parsed = parse_hours(text)
    if not found:
        return True
    if not parsed:
        ask_input(pending["kind"], "Not understood. ", pending["cancel"],
                  **{k: pending[k] for k in ("scope", "id") if k in pending})
    elif pending["kind"] == "hours":
        set_value(project, "hours", hours_text(parsed))
        show_group(project, "git")
    else:
        change_rule(project, pending["id"], hours=hours_text(parsed))
        show_rule(project, pending["id"])
    return True


def input_rule(pending, text):
    found, project = resolve_scope(pending["scope"])
    if not found:
        return True
    pattern = parse_pattern(text)
    if not pattern:
        ask_input("rule", "Not usable. ", pending["cancel"], scope=pending["scope"])
        return True
    existed = any(r["pattern"] == pattern for r in project_config(project)["rules"])
    ident = add_rule(project, pattern)
    if not ident:
        too_many_rules()
    else:
        show_rule(project, ident, "This rule exists already:" if existed else "Added. Choose what should happen:")
    return True


REQUEST_INPUTS = ("reason", "changes", "reply")    # their handler tells when the request is gone
INPUT_HANDLERS = {"hours": input_hours, "rulehours": input_hours, "rule": input_rule,
                  "instructions": input_instructions,
                  **dict.fromkeys(REQUEST_INPUTS, input_request)}
INPUTS = {    # kind: (what to send, longest text)
    "reason": ("the reason", 3000),
    "changes": ("what should change in the plan", 3000),
    "reply": ("your answer", 3000),
    "name": (f"the name (at most {MAX_NAME} characters)", MAX_NAME),
    "rename": (f"the name (at most {MAX_NAME} characters)", MAX_NAME),
    "text": (f"the instruction text (at most {MAX_TEXT} characters)", MAX_TEXT),
    "retext": (f"the instruction text (at most {MAX_TEXT} characters)", MAX_TEXT),
    "instructions": (f"your instructions for Claude (at most {MAX_OWN} characters)", MAX_OWN),
    "hours": (f"the hours, for example {WORK_HOURS}", 60),
    "rulehours": (f"the hours, for example {WORK_HOURS}", 60),
    "rule": ("the command, for example npm * or rm -rf *. A tool name such as WebFetch works too", 200),
    "project": ("the name of the project", 64),
    "clone": ("the URL, for example https://github.com/NAME/PROJECT", 300),
    "remote": ("the URL of the remote, for example https://github.com/NAME/PROJECT", 300),
    "commit": ("the commit message", 2000),
}


def next_detail():
    order = list(DETAILS)
    with lock:
        state["progress"] = order[(order.index(state["progress"]) + 1) % len(order)]
        save()
    for progress in list(progresses.values()):
        progress.force = True


def show_styles():
    rows, project = [], active_project()
    for style in list(STYLES) + list(state["styles"]):
        check = "✅ " if style == state["style"] else ""
        row = [(check + style_name(style), f"st:{style}")]
        if style in state["styles"]:
            row.append(("✏️", f"stv:{style}"))
        rows.append(row)
    rows.append([("➕ Add style", "stadd"), ("⬅️ Back", "settings")])
    show("**Prompt style**\nAdded to your messages. Standard changes nothing." + own_note(project, "style"), rows)


def own_note(project, name):
    return f"\n📌 {project} uses its own: {value_label(name, effective(project, name))}" \
        if is_own(project, name) else ""


def show_style(style):
    item = state["styles"][style]
    show(f"**{item['name']}**\n\n{item['text']}",
         [[("Rename", f"stn:{style}"), ("Edit text", f"stt:{style}")],
          [("🗑 Delete", f"std:{style}"), ("⬅️ Back", "style")]])


def ask_input(kind, note="", cancel="stcancel", until=None, rows=(), **extra):
    """The next text message of the user is the requested input."""
    with lock:
        state.pop("later", None)
        state["input"] = {"kind": kind, "until": until or time.time() + INPUT_TIME, "cancel": cancel, **extra}
        save()
    show(f"{note}Send {INPUTS[kind][0]}.", [*rows, [("Cancel", cancel)]])


def take_input(text):
    """Use this message for the input that was asked for. False if it belongs to Claude."""
    with lock:
        pending = state.pop("input", None)
        if pending:
            save()
    if not pending or pending["until"] < time.time() and pending["kind"] not in REQUEST_INPUTS:
        return False
    kind, style = pending["kind"], pending.get("id")
    extra = {k: v for k, v in pending.items() if k not in ("kind", "until", "cancel")}
    if kind in INPUT_HANDLERS:
        if len(text.strip()) > INPUTS[kind][1]:
            ask_input(kind, "That is too long. ", pending["cancel"], **extra)
            return True
        return INPUT_HANDLERS[kind](pending, text.strip())
    name = " ".join(text.split())
    if kind in ("name", "rename") and len(name) > MAX_NAME:
        ask_input(kind, "That is too long. ", **extra)
    elif kind in ("text", "retext") and len(text) > MAX_TEXT:
        ask_input(kind, "That is too long. ", **extra)
    elif kind == "name":
        ask_input("text", name=name)
    elif kind == "text":
        if len(state["styles"]) >= MAX_STYLES:
            return send(f"At most {MAX_STYLES} own styles. Delete one first.") or True
        style = "u" + uuid.uuid4().hex[:8]
        with lock:
            state["styles"][style] = {"name": pending["name"], "text": text}
            state["style"] = style
            save()
        send(f"✨ Style **{pending['name']}** saved and selected.", [[("Prompt style", "style")]])
    elif style in state["styles"]:
        with lock:
            state["styles"][style]["name" if kind == "rename" else "text"] = name if kind == "rename" else text
            save()
        show_style(style)
    return True


def style_action(name, arg):
    if name == "style":
        return show_styles()
    if name == "stadd":
        if len(state["styles"]) >= MAX_STYLES:
            return send(f"At most {MAX_STYLES} own styles. Delete one first.")
        return ask_input("name")
    if name == "stcancel":
        return show_styles()
    if name == "st" and (arg in STYLES or arg in state["styles"]):
        with lock:
            state["style"] = arg
            save()
        return show_styles()
    if arg not in state["styles"]:
        return send("This style no longer exists.")
    if name == "stv":
        show_style(arg)
    elif name == "stn":
        ask_input("rename", id=arg)
    elif name == "stt":
        ask_input("retext", id=arg)
    elif name == "std":
        show(f"Delete the style **{style_name(arg)}**?",
             [[("🗑 Yes, delete", f"stdy:{arg}"), ("Cancel", f"stv:{arg}")]])
    elif name == "stdy":
        with lock:
            del state["styles"][arg]
            if state["style"] == arg:
                state["style"] = "std"
            for config in state["config"]["projects"].values():
                if config["values"].get("style") == arg:
                    del config["values"]["style"]
            save()
        show_styles()


def show_steps(rid):
    if rid not in run_steps:
        return send("The steps of this run are no longer available.")
    name, steps = run_steps[rid]
    send(f"🧾 {name}\n" + "\n".join(steps))


def project_mark(name):
    return "✅ " if name == active_project() else "📁 "


def show_projects():
    names = ordered_projects()
    rows = [[(f"{project_mark(n)}{shorten(n, 45)} ({len(project_sessions(n))})", f"p:{key(n)}")]
            for n in names]
    rows.append([("➕ New project", "newproj"), ("💬 Sessions", "sessions")])
    show("Tap a project to see its sessions or start one." if names else
         "No projects yet. Create one with ➕ New project.", rows)


def session_row(sid, s):
    icon = "✅" if sid == state["current"] else "⏳" if sid in running else "💬"
    updated = time.strftime("%d.%m. %H:%M", time.localtime(s["updated"]))
    return [(f"{icon} {title(sid)} ({updated})", f"use:{sid}"), ("🗑", f"del:{sid}")]


def paginate(items, page, callback, names=("‹ Newer", "Older ›")):
    """(items of this page, navigation rows, " (2/3)" or "")."""
    pages = max(1, (len(items) + PAGE - 1) // PAGE)
    page = min(max(page, 0), pages - 1)
    nav = ([(names[0], f"{callback}:{page - 1}")] if page else []) + \
          ([(names[1], f"{callback}:{page + 1}")] if page < pages - 1 else [])
    count = f" ({page + 1}/{pages})" if pages > 1 else ""
    return items[page * PAGE:(page + 1) * PAGE], [nav] if nav else [], count


def show_sessions(page=0):
    """All sessions grouped by project."""
    items = grouped_sessions()
    if not items and not state["project"]:
        return show_projects()
    shown, nav, count = paginate(items, page, "sess")
    rows, group = [], None
    for sid, s in shown:
        if s["project"] != group:
            group = s["project"]
            rows.append([(f"📁 {group}", f"p:{key(group)}")])
        rows.append(session_row(sid, s))
    rows += nav + [[("➕ New session", "new")]]
    text = f"Sessions of all projects{count}\n"
    text += ("Tap one to continue it, or a project to see only its sessions. "
             "Rename the current one: /rename Text") if items else "No sessions yet."
    if state["cleanup"]:
        text += "\nSessions unused for 12 hours are deleted automatically."
    show(text, rows)


def show_project(project, page=0, note="", extra=()):
    """The sessions of one project. Looking changes nothing."""
    with lock:
        items = project_sessions(project)
    shown, nav, count = paginate(items, page, f"pp:{key(project)}")
    rows = [session_row(sid, s) for sid, s in shown] + nav
    rows.append([("➕ New session here", f"np:{key(project)}")])
    rows.append([("🌿 Git", f"gg:{key(project)}"), ("⚙️ Project settings", f"sg:{key(project)}")])
    found = len(tips(project))
    if found:
        rows.append([(f"💡 {found} tip{'' if found == 1 else 's'}", f"tp:{key(project)}")])
    rows += [*extra, [("⬅️ All sessions", "sessions"), ("📁 Projects", "projects")]]
    number_of = f"{len(items)} session{'' if len(items) == 1 else 's'}{count}"
    hint = "Tap a session to continue it." if items else "No sessions yet."
    show((f"{note}\n" if note else "") + f"📁 **{project}**\n{project_kind(project)} · {number_of}\n{hint}", rows)


# ---------------------------------------------------------------- New sessions

def ask_project(pid=None, note=""):
    """Let the user choose where a new session starts; pid names kept messages."""
    suffix = f":{pid}" if pid else ""
    buttons = [(project_mark(n) + n, f"np:{key(n)}{suffix}") for n in ordered_projects()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows += [[("➕ New project", "newproj")], [("Cancel", f"npcancel:{pid}" if pid else "cancel")]]
    text = note + "In which project should the new session start?"
    if pid:
        count = len(state["waiting"].get(pid, []))
        what = "Your message" if count == 1 else f"Your {count} messages"
        text += f"\n📨 {what} will be sent there."
    show(text, rows)


def new_in_project(project):
    new_session(project)
    show(f"➕ New session in **{project}**. What should Claude do?")


def choose_new():
    names = projects()
    if not names:
        show_projects()
    elif len(names) == 1:
        new_in_project(names[0])
    else:
        ask_project()


def hold_message(msg):
    """Keep a message until the user has chosen a project for it."""
    with lock:
        waiting = state["waiting"]
        pid = next(reversed(waiting), None)
        # An old, forgotten message must not be sent along with a new one.
        if not pid or time.time() - waiting[pid][-1].get("date", 0) > WAITING_TIME:
            pid = uuid.uuid4().hex[:8]
        waiting.setdefault(pid, []).append(msg)
        for old in list(waiting)[:-MAX_WAITING]:
            del waiting[old]
        save()
    ask_project(pid)


def send_waiting(project, pid):
    """Start a session in the chosen project and deliver the kept messages."""
    with lock:
        messages = state["waiting"].get(pid)
        if messages and project:
            del state["waiting"][pid]
            sid = new_session(project)    # saves both changes at once
    if not messages:
        return send("Already sent or cancelled.")
    if not project:
        return ask_project(pid, "This project no longer exists.\n")
    show(f"➕ New session in **{project}**.")
    for msg in messages:
        try:
            deliver_message(msg, sid)
        except Exception as e:    # the others must still arrive
            log("delivery failed:", repr(e))
            send(f"⚠️ A message could not be delivered: {redact(e)}")


def drop_waiting(pid):
    with lock:
        messages = state["waiting"].pop(pid, None)
        save()
    if not messages:
        return send("Already sent or cancelled.")
    show("Cancelled. " + ("The message was" if len(messages) == 1 else f"{len(messages)} messages were")
         + " not sent.")


def show_history(sid):
    items = history(sid)
    if not items:
        return send("This session has no history yet. Write a message to start it.")
    texts = [("👤 " if r == "user" else "🤖 ") + (t if len(t) < 500 else t[:500] + " …")
             for r, t in items[-10:]]
    send(f"📜 **{label(sid)}** (last {len(texts)} of {len(items)})\n\n" + "\n\n".join(texts),
         [[("📄 Full history as file", f"export:{sid}")]])


def export(sid):
    text = f"# {label(sid)}\n\n" + "\n\n".join(
        f"## {'You' if r == 'user' else 'Claude'}\n\n{t}" for r, t in history(sid))
    send_file(f"session-{sid[:8]}.md", text)


def ask_delete(sid):
    show(f"Delete session **{label(sid)}** and its history for good?",
         [[("🗑 Yes, delete", f"delyes:{sid}"), ("Cancel", "cancel")]])


def remove_transcript(sid):
    path = transcript(sid)
    if path:
        path.unlink()
        shutil.rmtree(path.with_suffix(""), ignore_errors=True)


def forget(sid):
    """Remove everything the state knows about a session."""
    with lock:
        drop_jobs(lambda j: j["sid"] == sid)
        state["sessions"].pop(sid, None)
        for store in (queues, uploads, state["interrupted"]):
            store.pop(sid, None)
        save()


def delete(sid):
    if sid in running or sid in lanes:
        return send("This session is working. Stop it first with /stop.")
    name, project = label(sid), state["sessions"][sid]["project"]
    remove_transcript(sid)
    with lock:
        forget(sid)
        if state["current"] == sid:
            rest = project_sessions(state["project"])
            state["current"] = rest[0][0] if rest else None
        save()
    show(f"🗑 Deleted: {name}\nCurrent: {label(state['current']) if state['current'] else 'no session'}",
         [[(f"📁 {project}", f"p:{key(project)}"), ("💬 Sessions", "sessions")]])


def expired(sid):
    """Unused for too long and nothing is waiting for it. Call with the lock held."""
    s, limit = state["sessions"].get(sid), time.time() - CLEANUP_AGE
    if not s or max(s["updated"], s.get("seen", 0), state["cleanup_since"]) >= limit:
        return False
    if effective(s["project"], "cleanup") == "off":
        return False
    if sid in running or sid in lanes or sid in queues or (state.get("later") or {}).get("sid") == sid \
            or any(j["sid"] == sid for j in state["jobs"]):
        return False
    path = transcript(sid)    # last, because it searches the disk
    return not path or path.stat().st_mtime < limit


def cleanup_sessions():
    """Delete sessions unused for 12 hours, looking at most every 10 minutes."""
    global last_cleanup
    if time.monotonic() - last_cleanup < CLEANUP_EVERY:
        return
    last_cleanup = time.monotonic()
    with lock:
        found = list(state["sessions"])
    count = 0
    for sid in found:
        try:
            with lock:    # a message cannot arrive between the check and the removal
                if not expired(sid):
                    continue
                if state["current"] == sid:
                    state["current"] = None
                forget(sid)
            count += 1
            remove_transcript(sid)
        except Exception as e:
            log("cleanup failed:", repr(e))
    if count:
        log("unused sessions deleted:", count)


def clone_name(url):
    """The folder a URL would be cloned to, or None if it is not accepted."""
    m = REMOTE_URL.fullmatch(url)
    return m[1] if m and not m[1].startswith(".") else None


def clone(url):
    name = clone_name(url)
    if not name:
        return send("Usage: /clone https://github.com/NAME/PROJECT")
    with lock:
        if project_exists(name):
            return send(f"{name} already exists.")
        clones.add(name)
    report()
    send(f"⏳ Cloning {name} …")

    def job():
        try:
            PROJECTS.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen(["git", "clone", "--", url, str(PROJECTS / name)],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, start_new_session=True,
                                    env={**child_env(), "GIT_TERMINAL_PROMPT": "0"})
            try:
                error = proc.communicate(timeout=CLONE_TIMEOUT)[1].decode("utf-8", "replace")
            except subprocess.TimeoutExpired:
                signal_group(proc, signal.SIGKILL)
                proc.communicate()
                shutil.rmtree(PROJECTS / name, ignore_errors=True)
                error = "Timed out."
            if proc.returncode:
                send(f"⚠️ Cloning failed:\n{hide_secrets(error).strip()[-800:]}")
            else:
                forget_project(name)
                send(f"✅ {name} is here.", [[(f"📁 Open {name}", f"p:{key(name)}")]] + waiting_row(name))
        except Exception as e:
            log("clone failed:", repr(e))
            send(f"⚠️ Cloning failed: {redact(e)}")
        finally:
            with lock:
                clones.discard(name)
            report()
    threading.Thread(target=job, daemon=True).start()


def commit_line():
    if not COMMIT_CHECK:
        return ""
    try:
        code = subprocess.run([COMMIT_CHECK], capture_output=True, timeout=10, env=child_env()).returncode
    except (OSError, subprocess.SubprocessError) as e:
        log("commit check failed:", repr(e))
        return ""
    return f"Commit/push: {'🔒 blocked' if code else '🔓 allowed'}\n"


def show_status():
    refresh_usage()
    tasks = [label(s) for s in list(running)]
    branch, project = "-", active_project()
    if project:
        try:
            r = subprocess.run(["git", "-C", str(PROJECTS / project), "status", "-sb"],
                               capture_output=True, text=True, errors="replace", timeout=20, env=child_env())
            branch = "\n".join(r.stdout.splitlines()[:15]) or "not a git repository"
        except (OSError, subprocess.SubprocessError) as e:
            log("git status failed:", repr(e))
    show(f"Version: {__version__}\nProject: {project or 'none'}\n"
         f"Session: {label(state['current']) if state['current'] else 'none'}\n"
         f"Mode: {marked(project, 'mode')}\n"
         f"Prompt style: {marked(project, 'style')}\n"
         f"Running: {', '.join(tasks) or 'nothing'}\n"
         f"{commit_line()}```\n{branch}\n```" + (f"\n{usage_line()}" if usage_line() else ""),
         [[("⬅️ Back", "menu")]])


def show_modes():
    text = "**Work mode**\n\n" + "\n".join(f"{t}: {why}" for t, why in MODES.values()) \
        + own_note(active_project(), "mode")
    show(text, [[(("✅ " if m == state["mode"] else "") + t, f"m:{m}")] for m, (t, _) in MODES.items()]
         + [[("⬅️ Back", "settings")]])


# ---------------------------------------------------------------- New projects

def project_exists(name):
    path = PROJECTS / name
    return path.is_symlink() or path.exists() or name in clones


def valid_name(text):
    """The text as the folder name of a new project, or None."""
    name = text.strip()
    if not re.fullmatch(r"\w[\w .-]{0,63}", name) or name[-1] in " ." or len(name.encode()) > 200:
        return None
    return name


def forget_project(name):
    """A new project must not get the settings of an earlier one with the same name."""
    with lock:
        ignore_picks.pop(name, None)
        if state["config"]["projects"].pop(name, None) is not None:
            save()


def waiting_row(project):
    with lock:
        pid = next(reversed(state["waiting"]), None)
    return [[("📨 Send the waiting message here", f"np:{key(project)}:{pid}")]] if pid else []


def create_project(text, git):
    """Create the folder and show it; returns why not, or None."""
    name = valid_name(text)
    if not name:
        return "Use letters, digits, space, . _ - (at most 64 characters, starting with a letter or digit)."
    with lock:
        PROJECTS.mkdir(parents=True, exist_ok=True)
        if project_exists(name):
            return f"{name} already exists."
        (PROJECTS / name).mkdir()
    forget_project(name)
    note = "✅ Created."
    if git:
        code, out = run_git(name, "init", "-b", "main")
        if code:
            note = f"⚠️ The folder was created, but Git failed:\n{out.strip()[-800:]}"
    show_project(name, note=note, extra=waiting_row(name))
    return None


def show_new_project():
    show("➕ **New project**", [[("📂 Local folder", "nk:local")], [("🌿 Local with Git", "nk:git")],
                               [("📥 Clone from URL", "nk:clone")], [("⬅️ Back", "projects")]])


def input_project(pending, text):
    problem = create_project(text, git=pending.get("what") == "git")
    if problem:
        ask_input("project", problem + "\n", pending["cancel"], what=pending.get("what"))
    return True


def input_clone(pending, text):
    if clone_name(text):
        clone(text)
    else:
        ask_input("clone", "Not accepted (no passwords or tokens in the URL). ", pending["cancel"])
    return True


# ---------------------------------------------------------------- Git page

def git_blocked(project, what):
    """Why the user's hours forbid a commit or push now, or ""."""
    hours = effective(project, "hours")
    if hours == "off" or not in_hours(hours) or what == "commit" and not has_remote(project):
        return ""
    return f"🔒 Blocked {hours} (your setting)."


def git_info(project):
    """What the Git page shows, or None if git fails."""
    code, out = run_git(project, "-c", "core.quotePath=false", "status", "--porcelain=v2", "--branch",
                        "--untracked-files=all", timeout=10)
    if code:
        return None
    info = {"branch": "?", "upstream": None, "ahead": 0, "behind": 0, "commits": True,
            "files": [], "paths": [], "conflicts": False}
    entries = []
    fields = {"1": 8, "2": 9, "u": 10, "?": 1}    # spaces before the path
    for line in out.split("\n"):
        word, _, rest = line.partition(" ")
        if word == "#":
            what, _, value = rest.partition(" ")
            if what == "branch.head":
                info["branch"] = value
            elif what == "branch.upstream":
                info["upstream"] = value
            elif what == "branch.oid":
                info["commits"] = value != "(initial)"
            elif what == "branch.ab":
                m = re.fullmatch(r"\+(\d+) -(\d+)", value)
                if m:
                    info["ahead"], info["behind"] = int(m[1]), int(m[2])
        elif word in fields:
            parts = line.split(" ", fields[word])
            if len(parts) <= fields[word]:
                continue
            path = parts[-1].split("\t")[0]
            entries.append(line)
            info["paths"].append(path)
            info["files"].append(f"{'??' if word == '?' else parts[1]} {path}")
            info["conflicts"] = info["conflicts"] or word == "u"
    info["digest"] = hashlib.sha1("\n".join(entries).encode()).hexdigest()[:12]
    code, out = run_git(project, "remote", "get-url", "origin", timeout=10)
    info["remote"] = out.strip().split("\n")[-1] if not code else ""
    return info


def project_kind(project):
    if not is_repo(project):
        return "📂 local"
    return "🌿 Git with remote" if has_remote(project) else "🌿 Git, no remote"


def show_git(project):
    scope = key(project)
    end = [[("📄 .gitignore", f"gi:{scope}")], [("⬅️ Back", f"p:{scope}")]]
    if not is_repo(project):
        return show(f"🌿 **{project}**\nThis project has no Git.", [[("➕ Add Git", f"ga:{scope}")]] + end)
    info = git_info(project)
    if not info:
        return show(f"🌿 **{project}**\nGit status failed.", end)
    text = [f"🌿 **{project}**", f"Branch: {info['branch']}", f"Changes: {len(info['files'])}"]
    if info["upstream"]:
        text.append(f"Ahead {info['ahead']} · behind {info['behind']}")
    text.append(f"Remote: {info['remote'] or 'none'}")
    blocked = git_blocked(project, "push")
    if blocked:
        text.append(blocked)
    with lock:
        if any(state["sessions"].get(sid, {}).get("project") == project for sid in running):
            text.append("⏳ Claude is working in this project.")
    buttons = []
    if info["files"]:
        buttons.append(("💾 Commit all", f"gc:{scope}"))
    if info["upstream"]:
        buttons.append(("⬇️ Pull", f"gl:{scope}"))
    if (info["remote"] or info["upstream"]) and info["commits"]:
        buttons.append(("⬆️ Push", f"gu:{scope}"))
    rows = [buttons] if buttons else []
    show("\n".join(text), rows + [[("🔗 Set remote", f"gr:{scope}")]] + end)


def git_job(project, heading, *commands):
    """Run Git commands one after another in the background, stopping at the first failure."""
    with lock:
        taken = project in git_busy
        git_busy.add(project)
    if taken:
        return send("Git is still working in this project.")
    report()
    show(f"⏳ {heading} in {project} …")

    def job():
        try:
            code, output = 0, ""
            for command in commands:
                code, out = run_git(project, *command, timeout=120)
                output += out + ("Timed out.\n" if code == 124 else "")
                if code:
                    break
            result = f"⚠️ {heading} failed" if code else f"✅ {heading}"
            tail = output.strip()[-800:]
            send(f"{result} · {project}" + (f"\n```\n{tail}\n```" if tail else ""),
                 [[("🌿 Git", f"gg:{key(project)}")]])
        except Exception as e:
            log("git job failed:", repr(e))
            send(f"⚠️ {heading} failed: {redact(e)}")
        finally:
            with lock:
                git_busy.discard(project)
            report()
    threading.Thread(target=job, daemon=True).start()


def ask_commit(project, note=""):
    blocked = git_blocked(project, "commit")
    if blocked:
        return send(blocked)
    info = git_info(project)
    if not info or not info["files"]:
        return show_git(project)
    if info["conflicts"]:
        return send("There are merge conflicts. Solve them first, for example with Claude.")
    files = info["files"]
    text = [f"{note}**Commit all in {project}**", "```", *[shorten(f, 100) for f in files[:40]]]
    if len(files) > 40:
        text.append(f"and {len(files) - 40} more (full list in the file)")
        send_file("changed-files.txt", "\n".join(files), "text/plain")
    text.append("```")
    secret = [shorten(p, 100) for p in info["paths"] if looks_secret(p)]
    if secret:
        text.append("⚠️ These look like secrets: " + ", ".join(secret[:20])
                    + (f" and {len(secret) - 20} more" if len(secret) > 20 else ""))
    ask_input("commit", "\n".join(text) + "\n", f"gg:{key(project)}", scope=key(project), digest=info["digest"])


def input_commit(pending, text):
    found, project = resolve_scope(pending["scope"])
    if not found or not project:
        return True
    blocked = git_blocked(project, "commit")
    info = None if blocked else git_info(project)
    if blocked:
        send(blocked)
    elif not info or info["digest"] != pending["digest"]:
        ask_commit(project, "The files changed meanwhile, nothing was committed.\n")
    else:
        git_job(project, "Commit", ("add", "-A"), ("commit", "-m", text))
    return True


def input_remote(pending, text):
    found, project = resolve_scope(pending["scope"])
    if not found or not project or not is_repo(project):
        return True
    if not REMOTE_URL.fullmatch(text):
        ask_input("remote", "Not accepted (https or git@, no passwords or tokens in the URL). ",
                  pending["cancel"], scope=pending["scope"])
        return True
    exists = not run_git(project, "remote", "get-url", "origin")[0]
    code, out = run_git(project, "remote", "set-url" if exists else "add", "origin", text)
    if code:
        send(f"⚠️ Setting the remote failed:\n{out.strip()[-800:]}")
    else:
        show_git(project)
    return True


def push(project, confirmed):
    blocked = git_blocked(project, "push")
    if blocked:
        return send(blocked)
    info = git_info(project)
    if not info or not (info["remote"] or info["upstream"]) or not info["commits"]:
        return show_git(project)
    if confirmed:
        return git_job(project, "Push", ("push",) if info["upstream"] else ("push", "-u", "origin", "HEAD"))
    what = f"{info['ahead']} commits of " if info["upstream"] else ""
    show(f"Push {what}{info['branch']} to {info['upstream'] or info['remote']}?",
         [[("⬆️ Yes, push", f"guy:{key(project)}"), ("Cancel", f"gg:{key(project)}")]])


# ---------------------------------------------------------------- .gitignore

IGNORES = {    # id: (label, lines); "private" stays first, it starts with ".*"
    "private": ("Private dot files", (".*", "!.gitignore")),
    "general": ("General", ("*.log", "*.tmp", "*.bak", "*~", "*.swp", "Thumbs.db", "Desktop.ini", ".DS_Store",
                            ".idea/", ".vscode/")),
    "python": ("Python", ("__pycache__/", "*.py[cod]", ".venv/", "venv/", "build/", "dist/", "*.egg-info/",
                          ".pytest_cache/", ".coverage", ".env")),
    "django": ("Django", ("local_settings.py", "db.sqlite3", "db.sqlite3-journal", "/media/", "/staticfiles/")),
    "node": ("Node", ("node_modules/", "dist/", "build/", "coverage/", "npm-debug.log*", "yarn-error.log*",
                      ".env", ".env.*", "!.env.example")),
    "go": ("Go", ("bin/", "*.exe", "*.test", "*.out", "vendor/")),
    "rust": ("Rust", ("target/", "**/*.rs.bk", "*.pdb", ".env", "debug/")),
    "java": ("Java/Kotlin", ("*.class", "*.jar", "*.war", "target/", "build/", ".gradle/", "out/")),
    "c": ("C/C++", ("*.o", "*.obj", "*.a", "*.so", "*.dll", "*.exe", "*.out", "build/")),
    "dotnet": (".NET", ("bin/", "obj/", "*.user", "*.suo", ".vs/", "packages/")),
    "php": ("PHP", ("vendor/", "composer.phar", ".env", ".phpunit.result.cache", "*.cache")),
    "ruby": ("Ruby", ("*.gem", ".bundle/", "vendor/bundle/", "coverage/", "tmp/", "log/", ".env")),
    "flutter": ("Flutter", (".dart_tool/", "build/", ".flutter-plugins", ".flutter-plugins-dependencies",
                            ".packages")),
    "terraform": ("Terraform", (".terraform/", "*.tfstate", "*.tfstate.*", "*.tfvars", "crash.log")),
    "arduino": ("PlatformIO/Arduino", (".pio/", "build/", "*.hex", "*.elf", "*.bin")),
    "latex": ("LaTeX", ("*.aux", "*.log", "*.out", "*.toc", "*.synctex.gz", "*.fls", "*.fdb_latexmk")),
}


def ignore_text(project):
    """The .gitignore ("" if there is none), or None if it must not be touched."""
    path = PROJECTS / project / ".gitignore"
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):    # a symlink would lead elsewhere
            return None
        return path.read_bytes().decode("utf-8", "replace")
    except FileNotFoundError:
        return ""
    except OSError as e:
        log("cannot read .gitignore:", repr(e))
        return None


def missing_lines(text, ids):
    """The lines to append to this .gitignore for the chosen templates."""
    old = [line.rstrip() for line in text.split("\n")]
    have, added = set(old), []
    for ident, (label_, lines) in IGNORES.items():
        if ident not in ids:
            continue
        new = [line for line in lines if line not in have]
        if ".*" in new:
            # The last match wins: the user's exceptions must come after ".*" again.
            kept = [line for line in dict.fromkeys(old) if line.startswith("!")]
            new = [".*", *kept, *[line for line in new[1:] if line not in kept]]
        if new:
            have.update(new)
            added += [f"# {label_}", *new]
    return added


def append_lines(project, lines):
    """Append to .gitignore without ever changing what is there; False if refused."""
    text = ignore_text(project)
    if text is None:
        return False
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(PROJECTS / project / ".gitignore", flags, 0o666)
        with os.fdopen(fd, "ab") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return False
            start = "\n" if text and not text.endswith("\n") else ""
            f.write((start + "".join(line + "\n" for line in lines)).encode())
    except OSError as e:
        log("cannot write .gitignore:", repr(e))
        return False
    return True


def picks(project):
    with lock:
        found = ignore_picks.get(project)
    return found if found is not None else ignore_picks.setdefault(project, {*detect_types(project), "general"})


REFUSED = ".gitignore is not a normal file, the bot does not touch it."


def show_ignore(project):
    scope, chosen = key(project), picks(project)
    buttons = [(("✅ " if i in chosen else "") + label_, f"gt:{scope}:{i}") for i, (label_, _) in IGNORES.items()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows += [[("👁 Preview", f"gp:{scope}")], [("⬅️ Back", f"gg:{scope}")]]
    show(f"📄 **.gitignore** · {project}\nChoose templates. Only missing lines are added.", rows)


def preview_ignore(project):
    scope, text = key(project), ignore_text(project)
    back = [("⬅️ Back", f"gi:{scope}")]
    if text is None:
        return show(REFUSED, [back])
    lines = missing_lines(text, picks(project))
    if not lines:
        return show("Everything is already there." if picks(project) else "Nothing chosen.", [back])
    block = "\n".join(lines)
    show(f"```\n{block}\n```\n{len(lines)} lines are added at the end, nothing is removed.",
         [[("✅ Write", f"gw:{scope}")], back])


def write_ignore(project):
    text = ignore_text(project)
    lines = missing_lines(text, picks(project)) if text is not None else []
    if text is None or lines and not append_lines(project, lines):
        return send(REFUSED)
    note = " Files that are already tracked stay tracked." if is_repo(project) else ""
    show(f"✅ {len(lines)} lines added to .gitignore.{note}", [[("🌿 Git", f"gg:{key(project)}")]])


# ---------------------------------------------------------------- Types and tips

SKIPPED_FOLDERS = ("node_modules", "venv", "vendor", "target", "build", "dist", "__pycache__")
SCAN_LIMIT = 500
TYPES = {    # type: patterns of file names that show it
    "python": ("requirements.txt", "pyproject.toml", "setup.py", "*.py"),
    "django": ("manage.py",),
    "node": ("package.json",),
    "go": ("go.mod",),
    "rust": ("Cargo.toml",),
    "java": ("pom.xml", "build.gradle*", "*.kt"),
    "c": ("CMakeLists.txt", "*.c", "*.cpp"),
    "dotnet": ("*.csproj", "*.sln"),
    "php": ("composer.json", "*.php"),
    "ruby": ("Gemfile",),
    "flutter": ("pubspec.yaml",),
    "terraform": ("*.tf",),
    "arduino": ("platformio.ini", "*.ino"),
    "latex": ("*.tex",),
}


def scan(project):
    """File names of the top two levels, bounded; symlinks are not followed."""
    names, folders = [], [(PROJECTS / project, True)]
    seen = 0
    for folder, top in folders:    # grows while it is read: the top level first
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    seen += 1
                    if seen > SCAN_LIMIT:
                        return names
                    if entry.is_dir(follow_symlinks=False):
                        if top and not entry.name.startswith(".") and entry.name not in SKIPPED_FOLDERS:
                            folders.append((entry.path, False))
                    elif entry.is_file(follow_symlinks=False):
                        names.append(entry.name)
        except OSError as e:
            log("scan failed:", repr(e))
    return names


def detect_types(project):
    names = scan(project)
    return [t for t, patterns in TYPES.items() if any(fnmatch.fnmatchcase(n, p) for n in names for p in patterns)]


def looks_secret(path):
    name = path.rstrip('"').rsplit("/", 1)[-1].lower()
    if name.startswith(".env."):
        return name.rsplit(".", 1)[-1] not in ("example", "sample", "template", "dist")
    return name in (".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials.json", ".netrc") \
        or name.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx"))


def ignore_entry(path):
    return "/" + re.sub(r"([*?\[\\])", r"\\\1", path)


def secret_files(project):
    """(tracked, not ignored) files that look like secrets."""
    found = []
    for args in (("ls-files",), ("ls-files", "-o", "--exclude-standard")):
        code, out = run_git(project, "-c", "core.quotePath=false", *args)
        found.append([] if code else [p for p in out.split("\n") if p and looks_secret(p)])
    return found


def tip_git(project):
    if not is_repo(project):
        return "git", "This project has no Git.", "➕ Add Git"


def tip_ignore(project):
    text = ignore_text(project)
    if text is None:
        return None
    types = detect_types(project)
    if not (PROJECTS / project / ".gitignore").exists():
        return "ignore", "There is no .gitignore.", "📄 .gitignore"
    if missing_lines(text, types):
        labels = ", ".join(IGNORES[t][0] for t in types)
        return "ignore", f".gitignore lacks usual lines for: {labels}.", "📄 .gitignore"


def tip_secrets(project):
    if not is_repo(project):
        return None
    tracked, loose = secret_files(project)
    names = sorted(set(tracked + loose))
    if not names:
        return None
    text = "These look like secrets and are not ignored: " + ", ".join(shorten(n, 60) for n in names[:10]) \
        + (f" and {len(names) - 10} more." if len(names) > 10 else ".")
    if tracked:
        text += " Tracked files also need `git rm --cached` (not done automatically)."
    old = (ignore_text(project) or "").split("\n")
    open_ = [n for n in names if not n.startswith('"') and ignore_entry(n) not in old]
    ident = "secrets-" + hashlib.sha1("\n".join(names).encode()).hexdigest()[:6]    # a new file shows again
    return ident, text, "🙈 Ignore them" if open_ and ignore_text(project) is not None else None


def tip_readme(project):
    if not any(p.name.lower().startswith("readme") for p in (PROJECTS / project).iterdir()):
        return "readme", "There is no README.", "📝 Create README"


def tip_remote(project):
    if is_repo(project) and not has_remote(project):
        return "remote", "Git has no remote: the history exists only on this device.", None


def tips(project):
    """[(id, text, action label or None)] without the hidden ones."""
    with lock:
        hidden = set(project_config(project)["tips"])
    found = []
    for check in (tip_git, tip_ignore, tip_secrets, tip_readme, tip_remote):
        try:
            tip = check(project)
        except Exception as e:    # one broken check must not hide the page
            log("tip failed:", repr(e))
            continue
        if tip and tip[0] not in hidden:
            found.append(tip)
    return found


def show_tips(project):
    scope = key(project)
    found = tips(project)
    text = [f"💡 **{project}** · tips"] if found else [f"💡 **{project}**: no tips."]
    rows = []
    for number_, (ident, tip, label_) in enumerate(found, 1):
        text.append(f"{number_}. {tip}")
        row = [(f"{number_} · {label_}", f"ta:{scope}:{ident}")] if label_ else []
        rows.append(row + [(f"✖️ Hide {number_}", f"tx:{scope}:{ident}")])
    show("\n\n".join(text), rows + [[("⬅️ Back", f"p:{scope}")]])


def apply_tip(project, ident):
    if not any(i == ident and label_ for i, _, label_ in tips(project)):
        return show_tips(project)
    if ident == "git":
        return add_git(project)
    if ident == "ignore":
        return show_ignore(project)
    if ident == "readme":
        try:
            with open(PROJECTS / project / "README.md", "x", encoding="utf-8") as f:    # never overwrites
                f.write(f"# {project}\n")
        except FileExistsError:
            pass
    elif ident.startswith("secrets-"):
        tracked, loose = secret_files(project)
        old = (ignore_text(project) or "").split("\n")
        lines = [ignore_entry(n) for n in sorted(set(tracked + loose)) if not n.startswith('"')]
        if not append_lines(project, [line for line in lines if line not in old]):
            return send(REFUSED)
    show_tips(project)


def add_git(project):
    if not is_repo(project):
        code, out = run_git(project, "init", "-b", "main")
        if code:
            return send(f"⚠️ Git failed:\n{out.strip()[-800:]}")
    show_git(project)


def project_action(name, arg):
    """Buttons of the Git page, the .gitignore pages and the tips."""
    project_key, _, rest = arg.partition(":")
    project = find_project(project_key)
    if not project:
        return send("This project no longer exists.")
    if name == "gg":
        return show_git(project)
    if name == "ga":
        return add_git(project)
    if name == "gi":
        return show_ignore(project)
    if name == "gt":
        if rest in IGNORES:
            picks(project).symmetric_difference_update({rest})
        return show_ignore(project)
    if name == "gp":
        return preview_ignore(project)
    if name == "gw":
        return write_ignore(project)
    if name == "tp":
        return show_tips(project)
    if name == "ta":
        return apply_tip(project, rest)
    if name == "tx":
        with lock:
            hidden = project_config(project, True)["tips"]
            if rest and rest not in hidden:
                hidden.append(rest)
                del hidden[:-50]
                save()
        return show_tips(project)
    if not is_repo(project):
        return show_git(project)
    if name == "gr":
        ask_input("remote", cancel=f"gg:{project_key}", scope=project_key)
    elif name == "gc":
        ask_commit(project)
    elif name == "gl":
        git_job(project, "Pull", ("pull", "--ff-only"))
    else:
        push(project, confirmed=name == "guy")


INPUT_HANDLERS.update(project=input_project, clone=input_clone, commit=input_commit, remote=input_remote)


# ---------------------------------------------------------------- Updates

BOTS = {"claudebot": ("Claude bot", "/root/claude"), "termbot": ("Terminal bot", "/root/term")}


def short(commit):
    return str(commit or "?")[:7]


def update_section(name, status):
    """Text and buttons for one bot."""
    heading, clone_dir = BOTS[name]
    if not status:
        return f"**{heading}**\nNo information yet.", []
    text = [f"**{heading}** {status.get('installed_version') or '?'} ({short(status.get('installed'))})"]
    new, rows = status.get("candidate"), []
    if status.get("error"):
        text.append(f"⚠️ Last check failed: {str(status['error'])[:200]}")
    if status.get("result") == "timed_out":
        text.append("⚠️ The last install gave up waiting for running tasks.")
    elif status.get("result") == "local_changes":
        text.append("⚠️ Not installed: the installed files were changed locally.")
    if status.get("system_changed") or status.get("state") == "needs_root":
        text.append(f"⚠️ System files changed. Review them, then as root:\n"
                    f"```\nsudo git -C {clone_dir} pull\nsudo sh {clone_dir}/install.sh\n```")
    if not new or new == status.get("installed"):
        text.append("Up to date.")
        return "\n".join(text), rows
    text.append(f"New: {status.get('candidate_version') or '?'} ({short(new)}) {status.get('subject') or ''}")
    files = status.get("files") or []
    if files:
        text.append("Files: " + ", ".join(map(str, files[:10])))
    if status.get("rewritten"):
        text.append("⚠️ The history of the repository was rewritten.")
    if status.get("state") == "waiting":
        text.append("⏳ Will install when current tasks finish.")
    elif status.get("state") == "installing":
        text.append("⏳ Installing …")
    else:
        failed = status.get("failed") == new
        if failed:
            text.append("⚠️ Installing this version failed before.")
        allowed = status.get("state") != "needs_root"
        if name == "claudebot":
            row = []
            if allowed:
                row.append(("🔁 Retry" if failed else "⬇️ Install", f"updyes:{new}"))
            if state["skipped"].get(name) == new:
                text.append("Skipped.")
            else:
                row.append(("Skip", f"updskip:{new}"))
            rows = [row] if row else []
            if updates.diff_path(name):
                rows.append([("View changes", "upddiff")])
        elif allowed:
            rows = [[("Ask Terminal bot to confirm", "updterm")]]
    return "\n".join(text), rows


def show_updates(note=""):
    texts, rows = [], []
    for name in BOTS:
        if name == "claudebot" or updates.installed(name):
            text, buttons = update_section(name, updates.read_status(name))
            texts.append(text)
            rows += buttons
    show("\n\n".join([note] * bool(note) + texts), rows + [[("⬅️ Back", "more")]])


def ask(name, line):
    """Send a request to the updater; return an error text or None."""
    try:
        answer = updates.request(name, line)
    except Exception as e:
        answer = {"error": repr(e)}
    log("update request:", name, line.split()[0], answer)
    if not isinstance(answer, dict):
        return "no answer"
    error = answer.get("error")
    if error or answer.get("ok") is False:
        return str(error or answer.get("result") or "rejected")[:200]


def check_updates():
    """Fetching can take minutes, so it runs beside the main loop."""
    show("🔄 Checking for updates …")
    message_id = getattr(view, "shown", None)

    def job():
        errors = [ask(n, "check") for n in BOTS if n == "claudebot" or updates.installed(n)]
        view.edit = message_id
        errors = [e for e in errors if e and e != "busy"]
        show_updates(f"⚠️ Check failed: {errors[0]}" if errors else "")

    def safe():
        try:
            job()
        except Exception as e:
            log("update check failed:", repr(e))
    threading.Thread(target=safe, daemon=True).start()


def update_action(name, arg):
    if name == "upd":
        check_updates()
    elif name == "updyes":
        if not re.fullmatch(r"[0-9a-f]{40}", arg):
            return send("Unknown version.")
        error = ask("claudebot", f"install {arg}")
        if error:
            return show_updates(f"⚠️ Cannot install: {error}")
        show("⏳ Will install when current tasks finish." if busy() else "⏳ Installing …")
    elif name == "updskip":
        with lock:
            state["skipped"]["claudebot"] = arg
            save()
        show_updates()
    elif name == "upddiff":
        path = updates.diff_path("claudebot")
        if not path:
            return send("No changes to show.")
        send_file("changes.diff", Path(path).read_text("utf-8", "replace"), "text/plain")
    elif name == "updterm":
        error = ask("termbot", "check")
        show_updates(f"⚠️ {error}" if error else "Asked. Confirm the update in the Terminal bot.")


# ---------------------------------------------------------------- Dispatch

def action(name, arg=""):
    cur = state["current"] if state["current"] in state["sessions"] else None
    if name not in ("progress", "rq"):    # switching the detail must not cancel a pending input
        dropped = [state.pop(k, None) for k in ("input",) + (() if name == "later" else ("later",))]
        if any(dropped):
            save()
    if name in ("use", "del", "delyes", "export") and arg not in state["sessions"]:
        return send("This session no longer exists.")
    if name in ("history", "compact", "delete", "in", "at", "later", "rename") and not cur:
        return send("No active session. Use ➕ New or 💬 Sessions.")
    if name in ("history", "compact", "delete", "in", "at", "later", "rename") and not touch(cur):
        return send("This session no longer exists.")
    if name in ("start", "menu"):
        show_menu()
    elif name == "help":
        send(HELP)
    elif name == "settings":
        show_settings()
    elif name == "cleanup":    # button of earlier versions
        set_value(None, "cleanup", "off" if state["cleanup"] else "on")
        show_settings()
    elif name in ("sg", "so", "sv", "sr", "sry"):
        settings_action(name, arg)
    elif name in ("wv", "we", "wc", "wcy", "wp", "wy"):
        work_action(name, arg)
    elif name in ("ru", "rv", "rn", "ra", "rh", "rd", "rx", "rc", "ry", "rs"):
        rule_action(name, arg)
    elif name == "detail":
        next_detail()
        show_settings()
    elif name == "progress":
        next_detail()
    elif name == "rq":
        request_action(arg)
    elif name == "usage":
        open_usage()
    elif name == "usagerefresh":
        open_usage(forced=True)
    elif name == "steps":
        show_steps(arg)
    elif name == "style" or name in ("st", "stv", "stn", "stt", "std", "stdy", "stadd", "stcancel"):
        style_action(name, arg)
    elif name == "more":
        show_more()
    elif name == "projects":
        show_projects()
    elif name in ("p", "pp"):
        project_key, _, page = arg.partition(":")
        project = find_project(project_key)
        if not project:
            return send("This project no longer exists.")
        show_project(project, int(page) if page.isdigit() else 0)
    elif name == "new":
        choose_new()
    elif name == "np":
        project_key, _, pid = arg.partition(":")
        project = find_project(project_key)
        if pid:
            send_waiting(project, pid)
        elif project:
            new_in_project(project)
        else:
            send("This project no longer exists.")
    elif name == "npcancel":
        drop_waiting(arg)
    elif name == "sessions":
        show_sessions()
    elif name == "sess" and arg.isdigit():
        show_sessions(int(arg))
    elif name == "rename":
        new = " ".join(arg.split())[:40]
        if not new:
            return send("Usage: /rename New title")
        with lock:
            state["sessions"][cur]["title"] = new
            save()
        send(f"✏️ Renamed: {label(cur)}")
    elif name == "use":
        with lock:
            if not touch(arg):
                return send("This session no longer exists.")
            state["current"], state["project"] = arg, state["sessions"][arg]["project"]
            save()
        project = state["sessions"][arg]["project"]
        show(f"↪️ Active: **{label(arg)}**",
             [[("📜 History", "history"), (f"➕ New in {project}", f"np:{key(project)}")]])
    elif name == "history":
        show_history(cur)
    elif name == "export":
        export(arg)
    elif name == "compact":
        if not transcript(cur):
            return send("This session is still empty.")
        submit(cur, f"/compact {arg}".strip())
    elif name == "delete":
        ask_delete(cur)
    elif name == "del":
        ask_delete(arg)
    elif name == "delyes":
        delete(arg)
    elif name == "cancel":
        show("Cancelled, nothing changed.")
    elif name == "stop":
        if not stop(arg or cur):
            send("Nothing is running here.")
    elif name == "cont":
        with lock:
            prompts = state["interrupted"].pop(arg, None)
            save()
        if not prompts or not touch(arg):
            return send("Nothing to continue.")
        quiet("editMessageReplyMarkup", chat_id=ALLOWED, message_id=view.source)
        for prompt in prompts:
            submit(arg, prompt, announce=False)
    elif name == "retry":
        with lock:
            item = state["retry"].pop(arg, None)
            save()
        if not item or not touch(item["sid"]):
            return send("Nothing to retry.")
        quiet("editMessageReplyMarkup", chat_id=ALLOWED, message_id=view.source)
        submit(item["sid"], item["prompt"])
    elif name == "status":
        show_status()
    elif name == "mode":
        show_modes()
    elif name == "m" and arg in MODES:
        with lock:
            state["mode"] = arg
            save()
        show(f"Mode: {MODES[arg][0]}\n{MODES[arg][1]}" + own_note(active_project(), "mode"),
             [[("⬅️ Back", "menu")]])
    elif name == "clone":
        if arg:
            clone(arg)
        else:
            ask_input("clone", cancel="projects")
    elif name == "newproj":
        show_new_project()
    elif name == "nk":
        if arg == "clone":
            ask_input("clone", cancel="newproj")
        elif arg in ("local", "git"):
            ask_input("project", cancel="newproj", what=arg)
    elif name == "newproject":
        if arg:
            problem = create_project(arg, git=False)
            if problem:
                send(problem)
        else:
            show_new_project()
    elif name in ("gg", "ga", "gr", "gc", "gl", "gu", "guy", "gi", "gt", "gp", "gw", "tp", "ta", "tx"):
        project_action(name, arg)
    elif name == "in":
        if arg:
            schedule(cur, parse_in(arg))
        else:
            show_later()
    elif name == "at":
        schedule(cur, parse_at(arg))
    elif name == "later" and arg in LATER:
        with lock:
            state["later"] = {"sid": cur, "choice": arg}
            save()
        show(f"⏰ {LATER[arg]}: write the message now.", [[("Cancel", "cancel")]])
    elif name == "jobs":
        show_jobs()
    elif name == "jobdel":
        removed = drop_jobs(lambda j: j["id"] == arg)
        show("🗑 Removed." if removed else "Already started or removed.", [[("🕒 Scheduled", "jobs")]])
    elif name.startswith("upd"):
        update_action(name, arg)
    else:
        return False
    return True


last_ignored = 0.0


def welcome():
    """Once, at the first use after an update."""
    if state.get("whatsnew") != __version__:
        with lock:
            state["whatsnew"] = __version__
            save()
        send(WHATS_NEW)


def is_media(msg):
    return any(msg.get(k) for k in ("document", "photo", "video", "audio", "voice", "animation"))


def deliver_message(msg, sid):
    """Hand a text, file or voice message to a session, keeping their order."""
    if is_media(msg):
        if msg.get("voice"):
            send("🎙 Transcribing …")
            return in_lane(sid, lambda: receive_voice(msg, sid))
        return in_lane(sid, lambda: receive_file(msg, sid))
    text = msg["text"].strip()

    def deliver():
        if not take_later(sid, text):
            submit(sid, text if text.startswith("/") else styled(sid, with_uploads(sid, text)))
    with lock:
        behind = sid in lanes    # a file or voice message of this session comes first
    if behind:
        in_lane(sid, deliver)
    else:
        deliver()


def route(msg):
    """Deliver to the active session, or ask where the new one should start."""
    sid = open_session()
    if sid:
        deliver_message(msg, sid)
    else:
        hold_message(msg)    # also without any project: one can be created for it


def handle(update):
    global last_ignored
    view.edit = view.source = None
    cb = update.get("callback_query")
    msg = cb.get("message", {}) if cb else update.get("message")
    if not msg:
        return
    sender = (cb or msg).get("from", {}).get("id")
    if sender != ALLOWED or msg.get("chat", {}).get("type") != "private":
        if time.time() - last_ignored > 60:
            last_ignored = time.time()
            log("ignored update from", sender)
        return
    if cb:
        quiet("answerCallbackQuery", callback_query_id=cb["id"])
        welcome()
        view.source = msg.get("message_id")
        if not str(msg.get("text", "")).startswith(NO_EDIT):
            view.edit = view.source
        name, _, arg = cb.get("data", "").partition(":")
        action(name, arg)
        return
    welcome()
    if is_media(msg):
        if state.pop("input", None):
            save()
        return route(msg)
    text = (msg.get("text") or "").strip()
    if not text:
        return send("I only understand text and files.")
    button = BUTTONS.get(text) or LEGACY_BUTTONS.get(text)
    if button:
        action(button)
        return
    m = re.match(r"/(\w+)(?:@\w+)?(?:\s+(.*))?$", text, re.S)
    if m and (m[1].lower() in COMMANDS or m[1].lower() in ("start", "help")):
        action(m[1].lower(), (m[2] or "").strip())
        return
    if text.startswith("/"):
        if state.pop("input", None):
            save()
    elif take_input(text) or answer_by_text(text):
        return
    # Everything else, including other slash commands, goes to Claude Code.
    route(msg)


# ---------------------------------------------------------------- Start

def recover():
    """Offer to continue what a restart interrupted; never continue by itself."""
    with lock:
        cut = dict(state["running"])
    for sid, prompt in cut.items():
        with lock:
            waiting = queues.pop(sid, [])
            state["running"].pop(sid, None)
            if sid not in state["sessions"]:
                continue
            state["interrupted"][sid] = [resume_prompt(sid, prompt)] + waiting
            state["sessions"][sid]["seen"] = time.time()
            save()
        send(f"⚠️ {label(sid)}\nInterrupted by a restart."
             + (f" {len(waiting)} queued message(s) are kept." if waiting else ""),
             [[("▶️ Continue", f"cont:{sid}")]])
    with lock:
        state["running"].clear()
        queues.clear()
        save()


def shutdown(*_):
    """Leave the state as it is, so the next start knows what was interrupted."""
    global closing
    closing = True
    for proc in list(running.values()):
        if proc:
            signal_group(proc, signal.SIGTERM)
    os._exit(0)


def main():
    global polled
    signal.signal(signal.SIGTERM, shutdown)
    updates.notify(ready=True)
    log("bot started", __version__)
    started = False
    while True:
        try:
            if not started:
                # Everything that needs the network waits until Telegram answers.
                batch = api("getUpdates", 30, 1, offset=state["offset"], timeout=0,
                            allowed_updates=["message", "callback_query"])
            else:
                batch = api("getUpdates", 70, 1, offset=state["offset"], timeout=50,
                            allowed_updates=["message", "callback_query"])
        except TelegramError as e:
            log("getUpdates failed:", e)
            time.sleep(min(5, RETRY_DELAY * 2))
            continue
        if not started:
            started = polled = True
            report()
            quiet("deleteMyCommands")
            try:
                if load_warning:
                    send(load_warning)
                recover()
            except Exception as e:
                log("recovery failed:", repr(e))
            threading.Thread(target=scheduler, daemon=True).start()
        for u in batch:
            with lock:
                state["offset"] = u["update_id"] + 1
                save()
            try:
                handle(u)
            except Exception as e:
                log("handler failed:", repr(e))
                try:
                    send(f"⚠️ Error: {redact(e)}")
                except Exception as e2:
                    log("send failed:", repr(e2))


if __name__ == "__main__":
    main()
