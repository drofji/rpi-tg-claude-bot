#!/usr/bin/env python3
# LANGUAGE RULE: this bot is ALWAYS in English. Every message, button, command description, log line and comment must be written in English, whatever language the user or developer writes in.
"""Telegram front end for the Claude Code CLI. Standard library only."""
import datetime
import hashlib
import html
import http.client
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zoneinfo
from pathlib import Path

# realpath: the running release must not change when the "current" symlink moves.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import updates  # noqa: E402

__version__ = "0.4.0"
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
WINDOWS = {"five_hour": ("5h", "5-hour window"), "seven_day": ("week", "Week (all models)")}
HELP = """**How it works**
Just write: your message goes to Claude in the current session.
📁 Projects: see the sessions of a folder. 💬 Sessions: all of them.
➕ New: fresh session, you choose the project.
🎛 Settings: work mode, prompt style, progress detail.
📊 Usage: your 5-hour and weekly limits.
⛔ Stop: end the running task. ☰ Menu: everything else.
/clone URL adds a project. /rename Title renames the session.
/in 5h Text or /at 18:30 Text sends a message later.
Files and voice messages can be sent directly."""
WHATS_NEW = """**What's new in 0.4.0**
➕ New sessions ask for the project.
📁 Tapping a project shows its sessions.
💬 Sessions shows all projects, grouped by project.
🧹 Sessions unused for 12 hours are deleted together with their history.
You can switch this off in 🎛 Settings."""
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
NO_EDIT = ("✅", "⚠", "⏸", "⏳")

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
started_at = {}   # session id -> start of the running task
progresses = {}   # session id -> Progress
run_steps = {}    # id -> (title, steps) of the last finished runs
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
        return len(running) + len(lanes) + len(clones)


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
    """A prompt as the user wrote it, without the style block."""
    return BLOCK.sub("", prompt)


def style_name(style):
    if style in STYLES:
        return STYLES[style][0]
    return state["styles"].get(style, {}).get("name", "Standard")


def styled(prompt):
    """Attach the chosen style to a new message of the user. Never to commands."""
    style = state["style"]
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


# ---------------------------------------------------------------- Progress

SECRETS = (
    (re.compile(r"(?i)((?:password|passwd|token|secret|api[_-]?key)\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s&;\"']+)"),
     r"\1***"),
    (re.compile(r"(?i)(bearer\s+)[\w.~+/=-]+"), r"\1***"),
    (re.compile(r"(https?://)[^/\s@]+:[^/\s@]+@"), r"\1***@"),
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
        return [f"{marks[s['ok']]} {s['text']}" for s in self.steps]

    def body(self, sid, detail):
        with self.lock:
            current = next((s for s in reversed(self.steps) if s["ok"] is None), None)
            out = [f"▶ {current['text']}" if current else self.note]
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
            send("⏳ This session is still working. Your message is queued.")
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


def offer_retry(sid, prompt):
    rid = uuid.uuid4().hex[:12]
    with lock:
        state["retry"][rid] = {"sid": sid, "prompt": prompt}
        for old in list(state["retry"])[:-10]:
            del state["retry"][old]
        save()
    return [("🔁 Retry", f"retry:{rid}")]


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
        if deadline is None and (done() or proc.poll() is not None):
            deadline = time.time() + EXIT_GRACE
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

    args = [CLAUDE, "-p", "--output-format", "stream-json", "--verbose",
            "--permission-mode", state["mode"], "--permission-prompts", "none",
            "--resume" if transcript(sid) else "--session-id", sid]
    with lock:
        proc = None
        if sid not in stopped:
            proc = subprocess.Popen(args, cwd=PROJECTS / s["project"], env=child_env(),
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            running[sid] = proc

    result, compacted, noise, start = None, None, [], time.time()
    limited, reset, credits = False, None, False
    if proc:
        try:
            proc.stdin.write(prompt.encode("utf-8", "replace"))
            proc.stdin.close()
        except BrokenPipeError:
            pass
        for line in lines(proc, lambda: result is not None):
            try:
                e = json.loads(line)
                kind = e.get("type")
            except (ValueError, AttributeError):
                noise = (noise + [line.strip()])[-15:]
                continue
            try:
                progress.feed(e)
                if kind == "rate_limit_event":
                    usage_from_event(e.get("rate_limit_info") or {})
            except Exception as error:
                log("event not understood:", repr(error))
            if kind == "result":
                result = e
            elif e.get("subtype") == "compact_boundary":
                compacted = e.get("compact_metadata") or {}
            elif kind == "rate_limit_event":
                info = e.get("rate_limit_info") or {}
                if info.get("status") == "rejected":
                    limited, reset = True, info.get("resetsAt") or reset
                    credits = info.get("errorCode") == "credits_required"
            elif kind == "assistant":
                limited = limited or e.get("error") == "rate_limit"
        try:
            proc.wait(EXIT_GRACE)
        except subprocess.TimeoutExpired:
            terminate(proc, 2)
    if closing:
        return

    with lock:
        was_stopped = sid in stopped
    if was_stopped:
        send(f"⛔ {label(sid)}\nStopped.")
        return
    if limited and not credits and (result is None or result.get("is_error")):
        return max(reset or 0, time.time() + 60) if reset else time.time() + 1800
    rows = []
    if progress.steps:
        rid = uuid.uuid4().hex[:12]
        with lock:
            run_steps[rid] = (label(sid), progress.lines())
            for old in list(run_steps)[:-20]:
                del run_steps[old]
        rows.append([("🧾 Steps", f"steps:{rid}")])
    limits = usage_line()
    limits = f"\n\n{limits}" if limits else ""
    if result is None:
        text = "\n".join(noise) or f"Claude exited with code {proc.returncode}."
        send(f"⚠️ {label(sid)}\n{text}{limits}", [offer_retry(sid, prompt)] + rows)
        return
    text = result.get("result") or "\n".join(map(str, result.get("errors") or []))
    if compacted is not None:
        before = compacted.get("pre_tokens")
        text = "🗜 Session compacted." + (f" Before: {before} tokens." if before else "")
    denied = result.get("permission_denials") or []
    if denied:
        text += "\n\n🚫 Not allowed: " + ", ".join(sorted({str(d.get("tool_name")) for d in denied}))
    icon = "✅"
    if result.get("is_error"):
        icon = "⚠️"
        rows.insert(0, offer_retry(sid, prompt))
    if sid != state["current"]:
        rows.append([("↪️ Open this session", f"use:{sid}")])
    counters = f"\n{progress.counters()}" if progress.counters() else ""
    send(f"{icon} **{label(sid)}** ({int(time.time() - start)} s){counters}\n\n{text or 'Done.'}{limits}",
         rows or None)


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
        for step in (flush_outbox, start_due_jobs, announce_update, cleanup_sessions):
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
    confirm_job(sid, parsed[0], styled(parsed[1]) if parsed[1] else CONTINUE)


def take_later(sid, text):
    """If "Send later" was chosen, schedule this message instead of sending it."""
    with lock:
        later = state.get("later")
        if not later or later["sid"] != sid:
            return False
        del state["later"]
        save()
    confirm_job(sid, later_time(later["choice"]), styled(with_uploads(sid, text)))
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
        submit(sid, styled(with_uploads(sid, caption)))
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
        submit(sid, styled(with_uploads(sid, text)))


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
        proc = running.get(sid)
    if not active:
        if waiting:
            send("⛔ Waiting messages discarded.")
        return bool(waiting)
    if proc:    # even if Claude has exited, its children may still run
        threading.Thread(target=terminate, args=(proc,), daemon=True).start()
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
         f"Session: {title(cur)}\nWork mode: {MODES[state['mode']][0]}\n"
         f"Prompt style: {style_name(state['style'])}\n"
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
          [("📥 Clone project", "clone"), ("🔄 Updates", "upd")],
          [("📊 Usage", "usage"), ("ℹ️ Status", "status")],
          [("⬅️ Back", "menu")]])


def show_settings():
    show("🎛 **Settings**",
         [[(f"Work mode: {MODES[state['mode']][0]}", "mode")],
          [(f"Prompt style: {style_name(state['style'])}", "style")],
          [(f"Progress detail: {DETAILS[state['progress']]}", "detail")],
          [(f"Auto-delete after 12 h: {'on' if state['cleanup'] else 'off'}", "cleanup")],
          [("⬅️ Back", "menu")]])


def toggle_cleanup():
    with lock:
        state["cleanup"] = not state["cleanup"]
        if state["cleanup"]:
            state["cleanup_since"] = time.time()
        save()


def next_detail():
    order = list(DETAILS)
    with lock:
        state["progress"] = order[(order.index(state["progress"]) + 1) % len(order)]
        save()
    for progress in list(progresses.values()):
        progress.force = True


def show_styles():
    rows = []
    for style in list(STYLES) + list(state["styles"]):
        check = "✅ " if style == state["style"] else ""
        row = [(check + style_name(style), f"st:{style}")]
        if style in state["styles"]:
            row.append(("✏️", f"stv:{style}"))
        rows.append(row)
    rows.append([("➕ Add style", "stadd"), ("⬅️ Back", "settings")])
    show("**Prompt style**\nAdded to your messages. Standard changes nothing.", rows)


def show_style(style):
    item = state["styles"][style]
    show(f"**{item['name']}**\n\n{item['text']}",
         [[("Rename", f"stn:{style}"), ("Edit text", f"stt:{style}")],
          [("🗑 Delete", f"std:{style}"), ("⬅️ Back", "style")]])


def ask_input(kind, note="", **extra):
    """The next text message of the user is a style name or text."""
    with lock:
        state.pop("later", None)
        state["input"] = {"kind": kind, "until": time.time() + INPUT_TIME, **extra}
        save()
    what = f"the name (at most {MAX_NAME} characters)" if kind in ("name", "rename") \
        else f"the instruction text (at most {MAX_TEXT} characters)"
    show(f"{note}Send {what}.", [[("Cancel", "stcancel")]])


def take_input(text):
    """Use this message for the style being edited. False if none is expected."""
    with lock:
        pending = state.pop("input", None)
        if pending:
            save()
    if not pending or pending["until"] < time.time():
        return False
    kind, style = pending["kind"], pending.get("id")
    extra = {k: v for k, v in pending.items() if k not in ("kind", "until")}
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
    rows.append([("📥 Clone project", "clone"), ("💬 Sessions", "sessions")])
    show("Tap a project to see its sessions or start one." if names else
         "No projects yet. Add one with /clone URL", rows)


def session_row(sid, s):
    icon = "✅" if sid == state["current"] else "⏳" if sid in running else "💬"
    updated = time.strftime("%d.%m. %H:%M", time.localtime(s["updated"]))
    return [(f"{icon} {title(sid)} ({updated})", f"use:{sid}"), ("🗑", f"del:{sid}")]


def paginate(items, page, callback):
    """(items of this page, navigation rows, " (2/3)" or "")."""
    pages = max(1, (len(items) + PAGE - 1) // PAGE)
    page = min(max(page, 0), pages - 1)
    nav = ([("‹ Newer", f"{callback}:{page - 1}")] if page else []) + \
          ([("Older ›", f"{callback}:{page + 1}")] if page < pages - 1 else [])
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


def show_project(project, page=0):
    """The sessions of one project. Looking changes nothing."""
    with lock:
        items = project_sessions(project)
    shown, nav, count = paginate(items, page, f"pp:{key(project)}")
    rows = [session_row(sid, s) for sid, s in shown] + nav
    rows.append([("➕ New session here", f"np:{key(project)}")])
    rows.append([("⬅️ All sessions", "sessions"), ("📁 Projects", "projects")])
    number_of = f"{len(items)} session{'' if len(items) == 1 else 's'}{count}"
    hint = "Tap a session to continue it." if items else "No sessions yet."
    show(f"📁 **{project}**\n{number_of}\n{hint}", rows)


# ---------------------------------------------------------------- New sessions

def ask_project(pid=None, note=""):
    """Let the user choose where a new session starts; pid names kept messages."""
    suffix = f":{pid}" if pid else ""
    buttons = [(project_mark(n) + n, f"np:{key(n)}{suffix}") for n in ordered_projects()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows += [[("📥 Clone project", "clone")], [("Cancel", f"npcancel:{pid}" if pid else "cancel")]]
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
    if sid in running or sid in lanes or sid in queues or (state.get("later") or {}).get("sid") == sid \
            or any(j["sid"] == sid for j in state["jobs"]):
        return False
    path = transcript(sid)    # last, because it searches the disk
    return not path or path.stat().st_mtime < limit


def cleanup_sessions():
    """Delete sessions unused for 12 hours, looking at most every 10 minutes."""
    global last_cleanup
    if not state["cleanup"] or time.monotonic() - last_cleanup < CLEANUP_EVERY:
        return
    last_cleanup = time.monotonic()
    with lock:
        found = list(state["sessions"])
    count = 0
    for sid in found:
        try:
            with lock:    # a message cannot arrive between the check and the removal
                if not state["cleanup"] or not expired(sid):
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


def clone(url):
    m = re.fullmatch(r"(?:https://[\w.-]+/|git@[\w.-]+:)[\w./-]*?([\w.-]+?)(?:\.git)?/?", url)
    if not m or m[1].startswith("."):
        return send("Usage: /clone https://github.com/NAME/PROJECT")
    name = m[1]
    with lock:
        if (PROJECTS / name).exists() or name in clones:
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
                send(f"⚠️ Cloning failed:\n{error.strip()[-800:]}")
            else:
                send(f"✅ {name} is here.", [[(f"📁 Open {name}", f"p:{key(name)}")]])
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
         f"Mode: {MODES[state['mode']][0]}\n"
         f"Prompt style: {style_name(state['style'])}\n"
         f"Running: {', '.join(tasks) or 'nothing'}\n"
         f"{commit_line()}```\n{branch}\n```" + (f"\n{usage_line()}" if usage_line() else ""),
         [[("⬅️ Back", "menu")]])


def show_modes():
    text = "**Work mode**\n\n" + "\n".join(f"{t}: {why}" for t, why in MODES.values())
    show(text, [[(("✅ " if m == state["mode"] else "") + t, f"m:{m}")] for m, (t, _) in MODES.items()]
         + [[("⬅️ Back", "settings")]])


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
    if name != "progress":    # switching the detail must not cancel a pending input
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
    elif name == "cleanup":
        toggle_cleanup()
        show_settings()
    elif name == "detail":
        next_detail()
        show_settings()
    elif name == "progress":
        next_detail()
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
        show(f"Mode: {MODES[arg][0]}\n{MODES[arg][1]}", [[("⬅️ Back", "menu")]])
    elif name == "clone":
        clone(arg)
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
            submit(sid, text if text.startswith("/") else styled(with_uploads(sid, text)))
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
    elif projects():
        hold_message(msg)
    else:
        show_projects()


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
    elif take_input(text):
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
