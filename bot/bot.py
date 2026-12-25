#!/usr/bin/env python3
# LANGUAGE RULE: this bot is ALWAYS in English. Every message, button, command description, log line and comment must be written in English, whatever language the user or developer writes in.
"""Telegram front end for the Claude Code CLI. Standard library only."""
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
from pathlib import Path

# realpath: the running release must not change when the "current" symlink moves.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import updates  # noqa: E402

__version__ = "0.1.0"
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
    "projects": "Choose a project",
    "new": "New session in the current project",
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
}
BUTTONS = {
    "📁 Projects": "projects",
    "💬 Sessions": "sessions",
    "➕ New session": "new",
    "⛔ Stop": "stop",
    "ℹ️ Status": "status",
    "☰ Menu": "menu",
}
# Keyboards of earlier versions stay usable.
LEGACY_BUTTONS = {
    "📁 Projekte": "projects",
    "➕ Neue Session": "new",
    "⛔ Stopp": "stop",
    "☰ Menü": "menu",
}
NEW_TITLE = "New session"
UNNAMED = (NEW_TITLE, "Neue Session")
CONTINUE = "Continue the last task exactly where you left off."
LATER = {"1h": "in 1 h", "3h": "in 3 h", "8am": "tomorrow 08:00"}
YEAR = 365 * 86400
PAGE = 8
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
polled = False
last_report = None
closing = False


def redact(text):
    return str(text).replace(TOKEN, "***") if TOKEN else str(text)


def log(*parts):
    print(redact(" ".join(str(p) for p in parts)), flush=True)


def child_env():
    return {k: v for k, v in os.environ.items() if k not in PRIVATE_ENV}


# ---------------------------------------------------------------- Telegram

class TelegramError(RuntimeError):
    def __init__(self, message, network=False):
        super().__init__(redact(message))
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
                raise TelegramError(f"{what}: {e.code} {body.get('description')}", temporary) from None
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
    labels = list(BUTTONS)
    return {"keyboard": [[{"text": t} for t in labels[i:i + 3]] for i in range(0, len(labels), 3)],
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


def show(text, rows=None):
    """Menus and confirmations replace the message whose button was pressed."""
    message_id, view.edit = getattr(view, "edit", None), None
    if message_id and units(text) < 3500:
        try:
            api("editMessageText", _attempts=2, chat_id=ALLOWED, message_id=message_id,
                text=to_html(text), parse_mode="HTML", link_preview_options={"is_disabled": True},
                reply_markup=keyboard(rows or []))
            view.shown = message_id
            return
        except TelegramError as e:
            if "not modified" in str(e):
                return
            log("edit failed:", e)
    msg = send(text, rows)
    view.shown = msg["message_id"] if msg else None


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
                    ("interrupted", {}), ("retry", {}), ("skipped", {})):
    state.setdefault(name, empty)
if state["mode"] not in MODES:
    state["mode"] = "auto"
queues = state["queues"]    # session id -> waiting prompts
uploads = state["uploads"]  # session id -> files to mention in the next message


def save():
    with lock:
        write_json(STATE_FILE, state, BACKUP_FILE)


def projects():
    PROJECTS.mkdir(parents=True, exist_ok=True)
    return sorted(p.name for p in PROJECTS.iterdir() if p.is_dir() and not p.name.startswith("."))


def key(name):
    return hashlib.sha1(name.encode()).hexdigest()[:12]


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
        content = content.strip()
        if content and not content.startswith(("<command-", "<local-command")):
            out.append((e["type"], content))
    return out


def resume_prompt(sid, prompt):
    """Do not repeat a prompt that Claude has already received."""
    seen = any(r == "user" and t == prompt.strip() for r, t in history(sid)[-6:])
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


# ---------------------------------------------------------------- Claude

def describe(block):
    i = block.get("input") or {}
    detail = (i.get("description") or i.get("command") or i.get("file_path")
              or i.get("pattern") or i.get("url") or i.get("query") or "")
    return f"🔧 {block.get('name')}: {str(detail).splitlines()[0][:120] if detail else ''}"


def submit(sid, prompt, announce=True):
    with lock:
        if sid not in state["sessions"]:
            return
        queued = sid in running
        if queued:
            queues.setdefault(sid, []).append(prompt)
        else:
            running[sid] = None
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


def status_message(sid, text, message_id=None):
    """Create or update the progress message; a failure never stops the task."""
    params = dict(chat_id=ALLOWED, text=f"⏳ {label(sid)}\n{text}",
                  reply_markup=keyboard([[("⛔ Stop", f"stop:{sid}")]]))
    if message_id:
        quiet("editMessageText", message_id=message_id, **params)
        return message_id
    msg = quiet("sendMessage", **params)
    return msg and msg["message_id"]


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
            s["title"] = " ".join(prompt.split())[:40]
        s["updated"] = time.time()
        save()
        full = len(slots) >= MAX_PARALLEL
    status = status_message(sid, f"Waiting for a free slot ({MAX_PARALLEL} tasks are running)."
                            if full else "Claude is working …")
    with lock:
        waited = full
        while len(slots) >= MAX_PARALLEL and sid not in stopped:
            waited = True
            slot_free.wait(0.5)
        if sid not in stopped:
            slots.add(sid)
    if waited and status and sid not in stopped:
        status_message(sid, "Claude is working …", status)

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

    result, compacted, noise, last_edit, start = None, None, [], 0.0, time.time()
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
                tools = [b for b in e["message"].get("content", []) if b.get("type") == "tool_use"]
                if status and tools and time.time() - last_edit > 3:
                    last_edit = time.time()
                    status_message(sid, describe(tools[-1]), status)
        try:
            proc.wait(EXIT_GRACE)
        except subprocess.TimeoutExpired:
            terminate(proc, 2)
    if closing:
        return
    if status:
        quiet("deleteMessage", chat_id=ALLOWED, message_id=status)

    with lock:
        was_stopped = sid in stopped
    if was_stopped:
        send(f"⛔ {label(sid)}\nStopped.")
        return
    if limited and not credits and (result is None or result.get("is_error")):
        return max(reset or 0, time.time() + 60) if reset else time.time() + 1800
    if result is None:
        text = "\n".join(noise) or f"Claude exited with code {proc.returncode}."
        send(f"⚠️ {label(sid)}\n{text}", [offer_retry(sid, prompt)])
        return
    text = result.get("result") or "\n".join(map(str, result.get("errors") or []))
    if compacted is not None:
        before = compacted.get("pre_tokens")
        text = "🗜 Session compacted." + (f" Before: {before} tokens." if before else "")
    denied = result.get("permission_denials") or []
    if denied:
        text += "\n\n🚫 Not allowed: " + ", ".join(sorted({str(d.get("tool_name")) for d in denied}))
    icon, rows = "✅", []
    if result.get("is_error"):
        icon, rows = "⚠️", [offer_retry(sid, prompt)]
    if sid != state["current"]:
        rows.append([("↪️ Open this session", f"use:{sid}")])
    send(f"{icon} **{label(sid)}** ({int(time.time() - start)} s)\n\n{text or 'Done.'}", rows or None)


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
            start.append(j)
            if j["kind"] == "limit":
                break
        if start:
            save()
    for j in start:
        if j["sid"] in state["sessions"]:
            send(f"🕒 {label(j['sid'])}\nStarting: {j['prompt'][:200]}")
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
        for step in (flush_outbox, start_due_jobs, announce_update):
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
    send(f"🕒 Scheduled for {when(at)} in {label(sid)}:\n{prompt[:500]}", [[("🕒 Scheduled", "jobs")]])


def schedule(sid, parsed):
    if not parsed:
        return send("Usage (at most 365 days ahead):\n/in 5h Finish the tests\n/in 1h30m Text\n"
                    "/at 18:30 Text\n/at 24.12. 09:00 Text\n\n"
                    "Without text Claude continues where it left off.")
    confirm_job(sid, parsed[0], parsed[1] or CONTINUE)


def take_later(sid, text):
    """If "Send later" was chosen, schedule this message instead of sending it."""
    with lock:
        later = state.get("later")
        if not later or later["sid"] != sid:
            return False
        del state["later"]
        save()
    confirm_job(sid, later_time(later["choice"]), with_uploads(sid, text))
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
                       f"{j['prompt'][:200]}" for n, j in enumerate(jobs, 1))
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
        submit(sid, with_uploads(sid, caption))
    else:
        send(f"📎 Saved: uploads/{target.name}\nNow write what Claude should do with it.")


def receive_voice(msg, sid):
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
        submit(sid, with_uploads(sid, text))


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
    tasks = [label(s) for s in list(running)]
    show(f"**Claude Code** {__version__}\nProject: {state['project'] or 'none'}\n"
         f"Session: {title(cur)}\nMode: {MODES[state['mode']][0]}\n"
         f"Running: {', '.join(tasks) or 'nothing'}\n\n"
         "Just write, your message goes to Claude.",
         [[("📁 Projects", "projects"), ("💬 Sessions", "sessions")],
          [("➕ New session", "new"), ("📜 History", "history")],
          [("🕒 Scheduled", "jobs"), ("⚙️ Mode", "mode")],
          [("⋯ More", "more")]])


def show_more():
    show("**More**",
         [[("🗜 Compact", "compact"), ("🗑 Delete session", "delete")],
          [("📥 Clone project", "clone"), ("⏰ Send later", "in")],
          [("🔄 Updates", "upd"), ("ℹ️ Status", "status")],
          [("⬅️ Back", "menu")]])


def show_projects():
    names = projects()
    rows = [[(("✅ " if n == state["project"] else "📁 ") + n, f"p:{key(n)}")] for n in names]
    show("Choose a project. Add more with /clone URL" if names else
         "No projects yet. Add one with /clone URL", rows or None)


def show_sessions(page=0):
    if not state["project"]:
        return show_projects()
    items = project_sessions(state["project"])
    pages = max(1, (len(items) + PAGE - 1) // PAGE)
    page = min(max(page, 0), pages - 1)
    rows = []
    for sid, s in items[page * PAGE:(page + 1) * PAGE]:
        mark = "✅" if sid == state["current"] else "⏳" if sid in running else "💬"
        updated = time.strftime("%d.%m. %H:%M", time.localtime(s["updated"]))
        rows.append([(f"{mark} {title(sid)} ({updated})", f"use:{sid}"), ("🗑", f"del:{sid}")])
    nav = ([("‹ Newer", f"sess:{page - 1}")] if page else []) + \
          ([("Older ›", f"sess:{page + 1}")] if page < pages - 1 else [])
    if nav:
        rows.append(nav)
    rows.append([("➕ New session", "new")])
    count = f" ({page + 1}/{pages})" if pages > 1 else ""
    show(f"Sessions in **{state['project']}**{count}\nRename the current one: /rename Text", rows)


def show_history(sid):
    items = history(sid)
    if not items:
        return send("This session has no history yet.")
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


def delete(sid):
    if sid in running or sid in lanes:
        return send("This session is working. Stop it first with /stop.")
    name = label(sid)
    path = transcript(sid)
    if path:
        path.unlink()
        shutil.rmtree(path.with_suffix(""), ignore_errors=True)
    drop_jobs(lambda j: j["sid"] == sid)
    with lock:
        state["sessions"].pop(sid, None)
        for store in (queues, uploads, state["interrupted"]):
            store.pop(sid, None)
        if state["current"] == sid:
            rest = project_sessions(state["project"])
            state["current"] = rest[0][0] if rest else None
        save()
    show(f"🗑 Deleted: {name}\nCurrent: {label(state['current']) if state['current'] else 'no session'}")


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
    tasks = [label(s) for s in list(running)]
    branch = "-"
    if state["project"]:
        try:
            r = subprocess.run(["git", "-C", str(PROJECTS / state["project"]), "status", "-sb"],
                               capture_output=True, text=True, errors="replace", timeout=20, env=child_env())
            branch = "\n".join(r.stdout.splitlines()[:15]) or "not a git repository"
        except (OSError, subprocess.SubprocessError) as e:
            log("git status failed:", repr(e))
    show(f"Version: {__version__}\nProject: {state['project'] or 'none'}\n"
         f"Session: {label(state['current']) if state['current'] else 'none'}\n"
         f"Mode: {MODES[state['mode']][0]}\n"
         f"Running: {', '.join(tasks) or 'nothing'}\n"
         f"{commit_line()}```\n{branch}\n```", [[("⬅️ Back", "menu")]])


def show_modes():
    text = "**Work mode**\n\n" + "\n".join(f"{t}: {why}" for t, why in MODES.values())
    show(text, [[(("✅ " if m == state["mode"] else "") + t, f"m:{m}")] for m, (t, _) in MODES.items()]
         + [[("⬅️ Back", "menu")]])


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
    if not name.startswith("later") and state.pop("later", None):
        save()
    if name in ("use", "del", "delyes", "export") and arg not in state["sessions"]:
        return send("This session no longer exists.")
    if name in ("history", "compact", "delete", "in", "at", "later", "rename") and not cur:
        return send("No active session. Choose a project first with /projects.")
    if name in ("start", "menu", "help"):
        show_menu()
    elif name == "more":
        show_more()
    elif name == "projects":
        show_projects()
    elif name == "p":
        project = next((n for n in projects() if key(n) == arg), None)
        if not project:
            return send("This project no longer exists.")
        rest = project_sessions(project)
        with lock:
            state["project"], state["current"] = project, rest[0][0] if rest else None
            save()
        if not rest:
            new_session(project)
        show(f"📁 **{project}** is active.\nSession: {title(state['current'])}",
             [[("💬 Sessions", "sessions"), ("➕ New session", "new")]])
    elif name == "new":
        if not state["project"]:
            return show_projects()
        new_session(state["project"])
        show(f"➕ New session in **{state['project']}**. What should Claude do?")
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
            state["current"], state["project"] = arg, state["sessions"][arg]["project"]
            save()
        show(f"↪️ Active: **{label(arg)}**", [[("📜 History", "history")]])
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
        if not prompts or arg not in state["sessions"]:
            return send("Nothing to continue.")
        quiet("editMessageReplyMarkup", chat_id=ALLOWED, message_id=view.source)
        for prompt in prompts:
            submit(arg, prompt, announce=False)
    elif name == "retry":
        with lock:
            item = state["retry"].pop(arg, None)
            save()
        if not item or item["sid"] not in state["sessions"]:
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
        view.source = msg.get("message_id")
        if not str(msg.get("text", "")).startswith(NO_EDIT):
            view.edit = view.source
        name, _, arg = cb.get("data", "").partition(":")
        action(name, arg)
        return
    if any(msg.get(k) for k in ("document", "photo", "video", "audio", "voice", "animation")):
        if not state["project"]:
            return show_projects()
        sid = state["current"] if state["current"] in state["sessions"] else new_session(state["project"])
        if msg.get("voice"):
            send("🎙 Transcribing …")
            return in_lane(sid, lambda: receive_voice(msg, sid))
        return in_lane(sid, lambda: receive_file(msg, sid))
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
    # Everything else, including other slash commands, goes to Claude Code.
    if not state["project"]:
        return show_projects()
    sid = state["current"] if state["current"] in state["sessions"] else new_session(state["project"])

    def deliver():
        if not take_later(sid, text):
            submit(sid, text if text.startswith("/") else with_uploads(sid, text))
    with lock:
        behind = sid in lanes    # a file or voice message of this session comes first
    if behind:
        in_lane(sid, deliver)
    else:
        deliver()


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
