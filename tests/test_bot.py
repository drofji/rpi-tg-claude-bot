"""The Claude bot as a subprocess against a fake Telegram and a fake claude."""
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
from fake_telegram import FakeTelegram  # noqa: E402

BOT = TESTS.parent / "bot" / "bot.py"
USER = 123456789
TOKEN = "test-token"

# Runs bot.py with an "updates" module controlled by files of the test.
LAUNCHER = r"""
import json, os, runpy, sys, types
from pathlib import Path
box = Path(os.environ["FAKE_UPDATES"])
def record(*line):
    with open(box / "log", "a") as f:
        f.write(json.dumps(line) + "\n")
def read(name):
    try:
        return json.loads((box / (name + ".json")).read_text())
    except (OSError, ValueError):
        return None
fake = types.ModuleType("updates")
fake.notify = lambda status=None, ready=False: record("notify", status, ready)
fake.installed = lambda name: (box / (name + ".json")).exists()
fake.read_status = read
fake.request = lambda name, line: record("request", name, line) or {"ok": True}
fake.diff_path = lambda name: str(box / "diff") if (box / "diff").exists() else None
sys.modules["updates"] = fake
runpy.run_path(sys.argv[1], run_name="__main__")
"""


class BotCase(unittest.TestCase):
    env = {}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="claudebot-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name in ("home/projects/demo", "state", "credentials", "updates"):
            (self.tmp / name).mkdir(parents=True)
        (self.tmp / "credentials" / "token").write_text(TOKEN)
        self.tg = FakeTelegram()
        self.addCleanup(self.tg.close)
        self.proc = None
        self.addCleanup(self.kill)

    def start(self, state=None):
        if state is not None:
            self.write_state(state)
        env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp / "home"),
               "STATE_DIRECTORY": str(self.tmp / "state"),
               "CREDENTIALS_DIRECTORY": str(self.tmp / "credentials"),
               "ALLOWED_USER": str(USER), "TELEGRAM_API": self.tg.url,
               "CLAUDE_BIN": str(TESTS / "fake_claude.py"),
               "FAKE_CLAUDE_LOG": str(self.tmp / "claude.log"),
               "FAKE_UPDATES": str(self.tmp / "updates"),
               "PROGRESS_EVERY": "0.1", "PROGRESS_IDLE": "0.3",
               "SCHEDULER_TICK": "0.1", "RETRY_DELAY": "0.02", "EXIT_GRACE": "0.5", **self.env}
        self.output = open(self.tmp / "bot.log", "a")
        self.proc = subprocess.Popen([sys.executable, "-B", "-c", LAUNCHER, str(BOT)], env=env,
                                     stdout=self.output, stderr=subprocess.STDOUT)
        self.wait(lambda: self.tg.of("deleteMyCommands"), "bot start")

    def kill(self):
        (self.tmp / "release").touch()
        if self.proc:
            self.proc.terminate()
            self.proc.wait(5)
            self.output.close()
            self.proc = None

    def restart(self):
        self.proc.terminate()
        self.proc.wait(5)
        self.output.close()
        self.tg.calls.clear()
        self.start()

    def wait(self, check, what="condition", timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            value = check()
            if value:
                return value
            time.sleep(0.02)
        log = (self.tmp / "bot.log").read_text() if (self.tmp / "bot.log").exists() else ""
        self.fail(f"timeout: {what}\nsent: {self.tg.texts()}\n{log[-3000:]}")

    def said(self, part, count=1):
        return self.wait(lambda: len([t for t in self.tg.texts() if part in t]) >= count, f"message {part!r}")

    def message(self, text=None, sender=USER, chat="private", **extra):
        if text is not None:
            extra["text"] = text
        extra.setdefault("date", int(time.time()))    # Telegram always sends it
        self.tg.push(message={"from": {"id": sender}, "chat": {"id": sender, "type": chat}, **extra})

    def press(self, data, sender=USER, text="menu", message_id=7):
        self.tg.push(callback_query={"id": "c", "data": data, "from": {"id": sender}, "message": {
            "message_id": message_id, "text": text, "chat": {"id": USER, "type": "private"}}})

    def sync(self):
        """Wait until the bot has handled everything pushed so far."""
        self.wait(lambda: any(p["offset"] >= self.tg.next_update for p in self.tg.of("getUpdates")), "sync")

    def state(self):
        return json.loads((self.tmp / "state" / "state.json").read_text())

    def write_state(self, state):
        (self.tmp / "state" / "state.json").write_text(json.dumps(state))

    def claude_calls(self):
        try:
            return [json.loads(x) for x in (self.tmp / "claude.log").read_text().splitlines()]
        except OSError:
            return []

    def updates_log(self):
        try:
            return [json.loads(x) for x in (self.tmp / "updates" / "log").read_text().splitlines()]
        except OSError:
            return []

    def notified(self):
        return [x[1] for x in self.updates_log() if x[0] == "notify" and x[1]]

    def status(self, name="claudebot", **values):
        (self.tmp / "updates" / f"{name}.json").write_text(json.dumps(values))


def old_state(**extra):
    """State as version before 0.1.0 wrote it, with invented data."""
    sessions = {f"{n:08d}-0000-0000-0000-000000000000":
                {"project": "demo", "title": "Neue Session", "created": n, "updated": n}
                for n in range(1, 11)}
    return {"offset": 0, "project": "demo", "current": "00000010-0000-0000-0000-000000000000",
            "mode": "auto", "sessions": sessions, **extra}


SID = "00000010-0000-0000-0000-000000000000"


class TaskTests(BotCase):
    def test_answer_arguments_environment_and_busy(self):
        self.start()
        self.press("p:" + __import__("hashlib").sha1(b"demo").hexdigest()[:12])
        self.said("No sessions yet")
        self.message("hello there")
        self.said("answer to hello there")
        self.said("demo · hello there")
        call = self.claude_calls()[0]
        self.assertEqual(call["args"][:4], ["-p", "--output-format", "stream-json", "--verbose"])
        self.assertEqual(call["args"][4:8], ["--permission-mode", "auto", "--permission-prompts", "none"])
        self.assertEqual(call["args"][8], "--session-id")
        for name in ("ALLOWED_USER", "CREDENTIALS_DIRECTORY", "STATE_DIRECTORY", "TELEGRAM_API"):
            self.assertNotIn(name, call["env"])
        self.wait(lambda: self.notified()[-1:] == ["polling busy=0"], "idle")
        self.assertEqual(self.notified(), ["polling busy=0", "polling busy=1", "polling busy=0"])
        self.assertEqual(self.updates_log()[0], ["notify", None, True])

    def test_queue_stop_and_later_message(self):
        self.start(old_state())
        self.message("slow one")
        self.wait(self.claude_calls, "claude")
        self.message("two")
        self.said("queued")
        self.message("⛔ Stopp")
        self.said("Stopped.")
        self.message("three")
        self.said("answer to three")
        self.assertEqual([c["prompt"] for c in self.claude_calls()], ["slow one", "three"])

    def test_child_holding_stdout_does_not_block(self):
        self.start(old_state())
        self.message("hang please")
        self.said("answer to hang please")
        self.message("next")
        self.said("answer to next")

    def test_errors_offer_retry(self):
        self.start(old_state())
        self.message("noresult")
        self.said("something broke")
        rid = next(iter(self.state()["retry"]))
        self.press(f"retry:{rid}", text="⚠️ x")
        self.said("something broke", 2)
        self.press(f"retry:{rid}")
        self.said("Nothing to retry")

    def test_usage_limit_is_held(self):
        self.start(old_state())
        self.message("limit")
        self.said("Usage limit reached")
        job = self.state()["jobs"][0]
        self.assertEqual((job["kind"], job["prompt"]), ("limit", "Continue the last task exactly where you left off."))

    def test_installing_becomes_a_job(self):
        self.status(state="installing")
        self.start(old_state())
        self.message("wait for me")
        self.said("update is being installed")
        self.assertEqual(self.state()["jobs"][0]["kind"], "update")
        time.sleep(0.4)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(self.notified()[-2:], ["polling busy=1", "polling busy=0"])
        self.status(state="idle")
        self.said("answer to wait for me")


class SlotTests(BotCase):
    env = {"MAX_PARALLEL": "1"}

    def test_other_sessions_wait_visibly(self):
        self.start(old_state())
        self.message("slow one")
        self.wait(self.claude_calls, "claude")
        self.message("➕ Neue Session")
        self.said("New session in")
        self.message("two")
        self.said("Waiting for a free slot")
        self.assertEqual(len(self.claude_calls()), 1)
        (self.tmp / "release").touch()
        self.said("answer to two")


class RestartTests(BotCase):
    def test_restart_offers_to_continue(self):
        self.start(old_state())
        self.message("slow one")
        self.wait(self.claude_calls, "claude")
        self.message("two")
        self.said("queued")
        self.restart()
        self.said("Interrupted by a restart")
        self.assertEqual(len(self.claude_calls()), 1)
        (self.tmp / "release").touch()
        self.press(f"cont:{SID}", text="⚠️ x")
        self.said("answer to two")
        self.assertEqual([c["prompt"] for c in self.claude_calls()][1:],
                         ["Continue the last task exactly where you left off.", "two"])

    def test_damaged_state_uses_backup(self):
        self.start(old_state())
        self.press("m:plan")
        self.said("Mode: 📋")
        self.sync()
        self.kill()
        (self.tmp / "state" / "state.json").write_text("{ broken")
        self.start()
        self.said("state file was damaged")
        self.wait((self.tmp / "state" / "state.json").exists, "state written again")
        self.assertIn(SID, self.state()["sessions"])
        self.assertTrue(list((self.tmp / "state").glob("state.json.damaged-*")))


class NetworkTests(BotCase):
    def test_retries_429_502_and_drop(self):
        self.tg.faults["sendMessage"] = ["429", "502", "drop"]
        self.start(old_state())
        self.message("/status")
        self.said("Version: 0.4.0")
        self.assertNotIn(TOKEN, (self.tmp / "bot.log").read_text())

    def test_undelivered_answer_goes_to_outbox(self):
        self.start(old_state())
        self.message("slow one")
        self.wait(self.claude_calls, "claude")
        self.wait(lambda: self.tg.of("editMessageText"), "progress")
        self.tg.faults["sendMessage"] = ["drop"] * 6
        (self.tmp / "release").touch()
        self.said("answer to slow one")
        self.wait(lambda: json.loads((self.tmp / "state" / "outbox.json").read_text()) == [], "empty outbox")

    def test_task_starts_without_status_message_and_bad_markup(self):
        self.start(old_state())
        self.tg.faults["sendMessage"] = ["drop", "drop", "400"]
        self.message("hello")
        self.said("answer to hello")


class CompatibilityTests(BotCase):
    def test_every_old_button_and_callback(self):
        self.start(old_state(jobs=[{"id": "abc", "sid": SID, "at": 4e9, "kind": "user",
                                    "prompt": "Setze die letzte Aufgabe genau dort fort."}]))
        other = "00000001-0000-0000-0000-000000000000"
        for data in ("projects", "sessions", "new", "history", "compact", "delete", "jobs", "mode",
                     "status", "clone", "in", "cancel", "stop", f"use:{other}", f"del:{other}",
                     f"export:{other}", f"stop:{other}", "m:acceptEdits", "p:nothing",
                     f"delyes:{other}", "jobdel:abc", "menu", "more", "sess:1", "upd"):
            self.press(data)
        for text in ("📁 Projekte", "💬 Sessions", "➕ Neue Session", "⛔ Stopp", "ℹ️ Status", "☰ Menü",
                     "📁 Projects", "➕ New session", "⛔ Stop", "☰ Menu"):
            self.message(text)
        self.sync()
        log = (self.tmp / "bot.log").read_text()
        self.assertNotIn("handler failed", log)
        self.assertNotIn(other, self.state()["sessions"])
        self.assertEqual(self.state()["jobs"], [])
        self.assertEqual(self.state()["mode"], "acceptEdits")
        keyboard = [p["reply_markup"] for p in self.tg.of("sendMessage")
                    if "keyboard" in p.get("reply_markup", {})][0]["keyboard"]
        self.assertEqual(keyboard[0][0]["text"], "📁 Projects")

    def test_menus_edit_and_answers_stay(self):
        self.start(old_state())
        self.press("sessions")
        self.wait(lambda: self.tg.of("editMessageText"), "edit")
        page = self.tg.of("editMessageText")[0]
        self.assertIn("(1/2)", page["text"])
        self.assertEqual(len(page["reply_markup"]["inline_keyboard"]), 11)
        self.assertIn("New session", json.dumps(page["reply_markup"]))
        self.press(f"use:{SID}", text="✅ demo · answer")
        self.said("Active:")
        self.assertEqual(len(self.tg.of("editMessageText")), 1)
        self.message("/rename My work")
        self.said("Renamed")
        self.assertEqual(self.state()["sessions"][SID]["title"], "My work")

    def test_strangers_are_ignored(self):
        self.start(old_state())
        for _ in range(3):
            self.message("/status", sender=111)
        self.message("/status", chat="group")
        self.press("m:plan", sender=111)
        self.sync()
        self.assertEqual(self.tg.texts(), [])
        self.assertEqual(self.state()["mode"], "auto")
        self.assertEqual((self.tmp / "bot.log").read_text().count("ignored update"), 1)


class ScheduleTests(BotCase):
    def test_times(self):
        self.start(old_state())
        for bad in ("/in 99999999999999h x", "/in 400d x", "/at 31.02. 10:00 x", "/at 25:00"):
            self.message(bad)
        self.said("Usage", 4)
        self.assertEqual(self.state().get("jobs", []), [])
        self.message("/in 1std 30min a")
        self.message("/at 24.12. 09:00 b")
        self.said("Scheduled for", 2)
        first, second = self.state()["jobs"]
        self.assertAlmostEqual(first["at"] - time.time(), 5400, delta=30)
        self.assertLess(second["at"] - time.time(), 367 * 86400)

    def test_send_later_and_due_job(self):
        self.start(old_state())
        self.press("in")
        self.said("Send later")
        self.press("later:3h")
        self.said("write the message now")
        self.message("do it then")
        self.said("Scheduled for")
        self.assertAlmostEqual(self.state()["jobs"][0]["at"] - time.time(), 10800, delta=30)
        self.assertEqual(self.claude_calls(), [])
        self.message("/in 0m right away")
        self.said("answer to right away")


class FileTests(BotCase):
    def test_download_does_not_block_and_keeps_order(self):
        self.tg.files["f1"] = b"data"
        self.tg.delays["f1"] = 0.6
        self.start(old_state())
        self.message(document={"file_id": "f1", "file_name": "a b.txt", "file_size": 4})
        self.message("read it")
        self.message("/status")
        self.said("Version:")
        self.assertEqual(self.claude_calls(), [])
        self.said("answer to read it")
        self.assertIn("Uploaded files: uploads/a_b.txt", self.claude_calls()[0]["prompt"])
        self.assertEqual((self.tmp / "home/projects/demo/uploads/a_b.txt").read_bytes(), b"data")

    def test_long_answers_are_split_safely(self):
        import ast
        source = ast.parse(BOT.read_text())
        wanted = [n for n in source.body if getattr(n, "name", "") in ("units", "pieces", "chunks")]
        scope = {}
        exec(compile(ast.Module(wanted, []), str(BOT), "exec"), scope)
        text = "intro\n```python\n" + "x = '😀😀'\n" * 900 + "```\n" + "😀" * 5000
        parts = list(scope["chunks"](text))
        self.assertGreater(len(parts), 3)
        for part in parts:
            self.assertLessEqual(scope["units"](part), 3500)
            self.assertEqual(part.count("```") % 2, 0, part[:80])
        self.assertEqual("".join(parts).count("😀"), text.count("😀"))


class FeatureCase(BotCase):
    def buttons(self, params):
        return [b["callback_data"] for row in params.get("reply_markup", {}).get("inline_keyboard", [])
                for b in row]

    def last(self, part):
        self.said(part)
        with self.tg.cond:
            return [p for m, p in self.tg.calls
                    if m in ("sendMessage", "editMessageText") and part in p["text"]][-1]


class UsageTests(FeatureCase):
    def test_answer_line_warning_and_missing_windows(self):
        self.start(old_state())
        self.message("tools")
        answer = self.last("answer to tools")["text"]
        self.assertTrue(answer.endswith("\n\n🟢 5h 25% · 3 h 10 min left | week 8% · 3 d 8 h left"), answer)
        self.assertIn("files 1 · commands 3 · agents 1", answer)
        self.message("usage80")
        self.said("🟡 5-hour window: 85% used")
        self.message("usage80 again")
        self.said("answer to usage80 again")
        self.message("usage96")
        self.said("🔴 5-hour window: 96% used")
        self.said("answer to usage96")
        self.assertEqual(len([t for t in self.tg.texts() if "5-hour window: " in t]), 2)

    def test_view_refresh_and_past_reset(self):
        self.start(old_state(usage={"five_hour": {"utilization": 0.9, "resetsAt": 1000}, "at": 1000}))
        self.message("📊 Usage")
        view = self.last("26%")
        self.assertIn("week", view["text"].lower())
        self.assertIn("usagerefresh", self.buttons(view))
        self.assertIn(" 0%", [t for t in self.tg.texts() if "Usage" in t and "5-hour" in t][0])
        self.press("usagerefresh", text="📊 Usage")
        self.said("Just refreshed")
        calls = (self.tmp / "usage.log").read_text().splitlines()
        self.assertEqual(len(calls), 1)
        call = json.loads(calls[0])
        self.assertEqual(call["args"], ["-p", "/usage", "--output-format", "json", "--no-session-persistence"])
        self.assertEqual(call["files"], [])
        self.assertEqual(self.claude_calls(), [])

    def test_broken_usage_output(self):
        for n, output in enumerate(("nonsense", '{"result": 5}', '{"result": "Current session: .% used"}')):
            with self.subTest(n):
                (self.tmp / "usage.out").write_text(output)
                if not self.proc:
                    self.start(old_state())
                else:
                    self.restart()
                self.message("/usage")
                self.said("No data yet")
                self.sync()
        self.assertNotIn("handler failed", (self.tmp / "bot.log").read_text())


class ProgressTests(FeatureCase):
    def test_content_detail_steps_and_no_late_edit(self):
        self.start(old_state())
        self.message("slow tools")
        text = self.last("🤖 Search the code")["text"]
        for part in ("⏳ demo · slow tools · ", "✓ 🔧 Bash: ls", "✗ 🔧 Bash: curl", "📋 1/2 Fix the bug",
                     "files 1 · commands 3 · agents 1", "grep sub-step", "▶ 🔧 Agent: Search", "🟢 5h 25%"):
            self.assertIn(part, text)
        for secret in ("abc123", "hunter2", "pw1", "✓ 🔧 Bash: grep"):
            self.assertNotIn(secret, text)
        self.message("second")
        self.said("📨 1 queued")
        self.press(f"progress:{SID}", text="⏳ x")
        self.said("Interim thought.")
        self.assertEqual(self.state()["progress"], "detailed")
        self.press(f"progress:{SID}", text="⏳ x")
        self.wait(lambda: "✓" not in self.tg.texts()[-1], "compact")
        (self.tmp / "release").touch()
        self.said("answer to second")
        edits = len(self.tg.of("editMessageText"))
        time.sleep(0.6)
        self.assertEqual(len(self.tg.of("editMessageText")), edits)
        answer = [p for p in self.tg.of("sendMessage") if "answer to slow tools" in p["text"]][0]
        data = [d for d in self.buttons(answer) if d.startswith("steps:")][0]
        self.press(data, text="✅ x")
        self.said("✗ 🔧 Bash: curl", 2)
        self.press("steps:gone", text="✅ x")
        self.said("no longer available")

    def test_hanging_telegram_never_blocks(self):
        self.tg.delays["editMessageText"] = 5
        self.start(old_state())
        self.message("slow")
        self.wait(self.claude_calls, "claude")
        time.sleep(0.5)
        began = time.time()
        (self.tmp / "release").touch()
        self.said("answer to slow")
        self.assertLess(time.time() - began, 3)


class StyleTests(FeatureCase):
    def test_block_is_sent_but_never_shown(self):
        self.start(old_state(style="improve"))
        self.message("tools please")
        self.said("answer to")
        prompt = self.claude_calls()[0]["prompt"]
        self.assertTrue(prompt.startswith('tools please\n\n<prompt-style name="✨ Improve">\n'))
        self.assertTrue(prompt.endswith("\n</prompt-style>"))
        self.assertEqual(self.state()["sessions"][SID]["title"], "tools please")
        for text in ("/compact", "/unknown x", "/in 1h later", "/jobs", "/history"):
            self.message(text)
        self.said("Scheduled for")
        self.sync()
        self.press(f"export:{SID}")
        self.wait(lambda: self.tg.of("sendDocument"), "export")
        self.wait(lambda: len(self.claude_calls()) == 3, "commands")
        self.assertEqual([c["prompt"] for c in self.claude_calls()[1:]], ["/compact", "/unknown x"])
        self.assertIn("<prompt-style", self.state()["jobs"][0]["prompt"])
        shown = [t for t in self.tg.texts() if "answer to" not in t]
        shown.append(self.tg.of("sendDocument")[0]["body"].replace("answer to tools please\n", ""))
        for text in shown[:-1]:
            self.assertNotIn("prompt-style", text)
        self.assertIn("## You\n\ntools please\n\n##", shown[-1])

    def test_own_styles(self):
        self.start(old_state())
        self.press("stadd")
        self.said("Send the name")
        self.message("x" * 31)
        self.said("too long")
        self.message("Pirate")
        self.said("Send the instruction text")
        self.message("Talk like a pirate.")
        self.said("saved and selected")
        style = self.state()["style"]
        self.assertTrue(style.startswith("u"))
        self.message("hello")
        self.said("answer to hello")
        self.assertIn('<prompt-style name="Pirate">\nTalk like a pirate.', self.claude_calls()[0]["prompt"])
        self.press(f"stt:{style}")
        self.message("Be calm.")
        self.said("Be calm.")
        self.press(f"std:{style}")
        self.said("Delete the style")
        self.press(f"stdy:{style}")
        self.sync()
        self.assertEqual((self.state()["styles"], self.state()["style"]), ({}, "std"))
        for cancel in ("☰ Menu", "/status", None):
            self.press("stadd")
            if cancel:
                self.message(cancel)
            else:
                self.message(document={"file_id": "f", "file_name": "f.txt"})
            self.sync()
            self.assertNotIn("input", self.state())
        self.press("later:1h")
        self.press("stadd")
        self.sync()
        self.assertNotIn("later", self.state())

    def test_expired_input_goes_to_claude(self):
        self.start(old_state(input={"kind": "name", "until": 1}))
        self.message("normal message")
        self.said("answer to normal message")


class InterfaceTests(FeatureCase):
    def test_menu_settings_help_and_news(self):
        old = old_state()
        self.start(old)
        self.message("slow")
        self.wait(self.claude_calls, "claude")
        self.message("☰ Menu")
        menu = self.last("Prompt style: Standard")
        self.assertEqual(self.buttons(menu)[0], f"stop:{SID}")
        self.message("🎛 Settings")
        self.assertEqual(self.buttons(self.last("Settings</b>"))[:3],
                         ["mode", "style", "detail"])
        self.message("/help")
        self.assertLessEqual(len(self.last("How it works")["text"].split("\n")), 12)
        self.assertEqual(len([t for t in self.tg.texts() if "new in 0.4.0" in t]), 1)
        keys = [p["reply_markup"] for p in self.tg.of("sendMessage")
                if "keyboard" in p.get("reply_markup", {})][0]["keyboard"]
        self.assertEqual([[b["text"] for b in row] for row in keys][1], ["🎛 Settings", "📊 Usage", "⛔ Stop"])

    def test_state_of_0_1_0(self):
        self.start(old_state(queues={}, uploads={}, running={}, interrupted={}, retry={}, skipped={}, jobs=[]))
        self.message("➕ New session")
        self.said("New session in")    # one project: no question
        demo = hashlib.sha1(b"demo").hexdigest()[:12]
        self.press("p:" + demo)
        self.assertIn(f"np:{demo}", self.buttons(self.last("Tap a session")))
        self.assertEqual(self.state().get("style"), "std")


def sid_of(n):
    return f"{n:08d}-0000-0000-0000-000000000000"


def session(project, updated, **extra):
    return {"project": project, "title": f"T{int(updated)}", "created": updated, "updated": updated, **extra}


def rows(call):
    markup = call["reply_markup"]
    markup = json.loads(markup) if isinstance(markup, str) else markup
    return [[b["callback_data"] for b in row] for row in markup["inline_keyboard"]]


class SessionListTests(BotCase):
    def test_groups_headers_pages_and_project_button(self):
        (self.tmp / "home/projects/other").mkdir()
        sessions = {sid_of(n): session("demo", n) for n in range(1, 11)}
        sessions[sid_of(20)] = session("other", 20)
        sessions[sid_of(0)] = session("other", 0.5)
        self.start(old_state(sessions=sessions))
        demo, other = (f"p:{hashlib.sha1(n).hexdigest()[:12]}" for n in (b"demo", b"other"))

        def view(data, part):
            self.tg.calls.clear()
            self.press(data)
            self.said(part)
            return rows([p for m in ("sendMessage", "editMessageText") for p in self.tg.of(m)
                         if part in p["text"]][-1])

        def used(n):
            return [f"use:{sid_of(n)}", f"del:{sid_of(n)}"]

        first = view("sessions", "(1/2)")
        self.assertEqual(first[:4], [[other], used(20), used(0), [demo]])
        self.assertEqual(first[4:10], [used(n) for n in range(10, 4, -1)])
        second = view("sess:1", "(2/2)")
        self.assertEqual(second[:5], [[demo]] + [used(n) for n in range(4, 0, -1)][:4])
        opened = view(demo, "Tap a session")
        self.assertIn(used(10), opened)

    def test_project_page_pages_and_changes_nothing(self):
        (self.tmp / "home/projects/other").mkdir()
        sessions = {sid_of(n): session("demo", 100 + n) for n in range(1, 11)}
        sessions[sid_of(20)] = session("other", 20)
        self.start(old_state(sessions=sessions, current=sid_of(20), project="other"))
        demo = hashlib.sha1(b"demo").hexdigest()[:12]
        self.press("p:" + demo)
        self.said("10 sessions (1/2)")
        first = rows(self.tg.of("editMessageText")[-1])
        self.assertEqual(first[0], [f"use:{sid_of(10)}", f"del:{sid_of(10)}"])
        self.assertEqual(first[8:], [[f"pp:{demo}:1"], [f"np:{demo}"], ["sessions", "projects"]])
        self.press(f"pp:{demo}:1")
        self.said("(2/2)")
        self.assertEqual(rows(self.tg.of("editMessageText")[-1])[:3],
                         [[f"use:{sid_of(2)}", f"del:{sid_of(2)}"], [f"use:{sid_of(1)}", f"del:{sid_of(1)}"],
                          [f"pp:{demo}:0"]])
        self.sync()
        state = self.state()
        self.assertEqual((state["current"], state["project"]), (sid_of(20), "other"))
        self.assertEqual(set(state["sessions"]), set(sessions))
        self.assertNotIn("seen", state["sessions"][sid_of(10)])


class ProjectChoiceTests(FeatureCase):
    def setUp(self):
        super().setUp()
        for name in ("alpha", "other", "zulu"):
            (self.tmp / "home/projects" / name).mkdir()

    def empty(self, **extra):
        return old_state(sessions={}, current=None, project=None, **extra)

    def np(self, project, pid=None):
        return f"np:{hashlib.sha1(project.encode()).hexdigest()[:12]}" + (f":{pid}" if pid else "")

    def pid(self):
        return next(iter(self.wait(lambda: self.state().get("waiting"), "waiting")))

    def prompts(self, count):
        self.wait(lambda: len(self.claude_calls()) >= count, "claude")
        time.sleep(0.3)
        return [c["prompt"] for c in self.claude_calls()]

    def test_picker_order_and_choice(self):
        sessions = {sid_of(1): session("demo", 10), sid_of(2): session("other", 20)}
        self.start(old_state(sessions=sessions, current=sid_of(1)))
        self.message("➕ New")
        view = self.last("In which project")
        self.assertEqual(rows(view), [[self.np("other"), self.np("demo")], [self.np("alpha"), self.np("zulu")],
                                      ["clone"], ["cancel"]])
        self.assertEqual(view["reply_markup"]["inline_keyboard"][0][1]["text"], "✅ demo")
        self.press(self.np("zulu"))
        self.said("What should Claude do?")
        self.sync()
        state = self.state()
        self.assertEqual(state["sessions"][state["current"]]["project"], "zulu")
        self.assertEqual(state["project"], "zulu")
        self.press("np:gone")
        self.said("no longer exists")
        self.press("projects")
        view = self.last("Tap a project")
        self.assertEqual([r[0]["text"] for r in view["reply_markup"]["inline_keyboard"][:4]],
                         ["✅ zulu (1)", "📁 other (1)", "📁 demo (1)", "📁 alpha (0)"])

    def test_message_is_kept_and_sent_once(self):
        self.start(self.empty())
        self.message("first")
        view = self.last("In which project")
        pid = self.pid()
        data = self.buttons(view)
        self.assertIn(self.np("demo", pid), data)
        self.assertEqual(data[-1], f"npcancel:{pid}")
        self.assertLessEqual(max(len(d.encode()) for d in data), 64)
        self.message("second")
        self.said("Your 2 messages")
        self.assertEqual((self.state()["sessions"], self.claude_calls()), ({}, []))
        self.press(self.np("demo", pid))
        self.press(self.np("demo", pid))
        self.said("Already sent or cancelled.")
        self.said("answer to second")
        self.assertEqual(self.prompts(2), ["first", "second"])
        self.assertEqual(len(self.state()["sessions"]), 1)
        self.assertEqual(self.state()["waiting"], {})

    def test_forgotten_message_is_not_sent_with_a_new_one(self):
        self.start(self.empty(waiting={"0ld": [{"text": "forgotten", "date": int(time.time()) - 7200}]}))
        self.message("fresh")
        self.said("Your message will be sent there")
        self.sync()
        waiting = self.state()["waiting"]
        self.assertEqual([[m["text"] for m in w] for w in waiting.values()], [["forgotten"], ["fresh"]])
        self.press(self.np("demo", list(waiting)[1]))
        self.said("answer to fresh")
        self.assertEqual(self.prompts(1), ["fresh"])
        self.assertEqual(list(self.state()["waiting"]), ["0ld"])

    def test_file_then_text_keep_order(self):
        self.tg.files["f1"] = b"data"
        self.tg.delays["f1"] = 0.5
        self.start(self.empty())
        self.message(document={"file_id": "f1", "file_name": "a.txt", "file_size": 4})
        self.message("read it")
        self.said("Your 2 messages")
        self.press(self.np("other", self.pid()))
        self.said("answer to read it")
        self.assertIn("Uploaded files: uploads/a.txt", self.claude_calls()[0]["prompt"])
        self.assertTrue((self.tmp / "home/projects/other/uploads/a.txt").exists())

    def test_cancel_and_missing_project(self):
        self.start(self.empty())
        self.message("never mind")
        pid = self.pid()
        self.press(self.np("gone", pid))
        self.said("This project no longer exists.")
        self.sync()
        self.assertIn(pid, self.state()["waiting"])
        self.press(f"npcancel:{pid}")
        self.said("not sent")
        self.press(self.np("demo", pid))
        self.said("Already sent or cancelled.")
        self.assertEqual((self.state()["waiting"], self.state()["sessions"]), ({}, {}))
        self.assertEqual(self.claude_calls(), [])

    def test_restart_before_the_choice(self):
        self.start(self.empty())
        self.message("/unknown x")
        pid = self.pid()
        self.sync()
        self.restart()
        self.press(self.np("demo", pid))
        self.assertEqual(self.prompts(1), ["/unknown x"])

    def test_auto_deleted_session_leads_to_the_picker(self):
        self.start(old_state(sessions={sid_of(1): session("demo", 1)}, current=sid_of(1), cleanup_since=1))
        self.wait(lambda: not self.state()["sessions"], "cleanup")
        self.message("fresh start")
        self.said("In which project")
        self.assertEqual((self.state()["sessions"], self.claude_calls()), ({}, []))


class CleanupTests(BotCase):
    def transcript(self, sid, age):
        path = self.tmp / "home/.claude/projects/x" / f"{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
        os.utime(path, (time.time() - age, time.time() - age))
        return path

    def test_deletes_only_unused_sessions(self):
        now = time.time()
        old, recent, seen, written, job = (sid_of(n) for n in range(1, 6))
        sessions = {old: session("demo", 1), recent: session("demo", now - 3600),
                    seen: session("demo", 2, seen=now - 3600), written: session("demo", 3),
                    job: session("demo", 4)}
        gone, kept = self.transcript(old, 13 * 3600), self.transcript(written, 3600)
        self.start(old_state(sessions=sessions, current=old, cleanup_since=1,
                             jobs=[{"id": "j", "sid": job, "at": now + 3600, "prompt": "x", "kind": "user"}]))
        self.wait(lambda: old not in self.state()["sessions"] and not gone.exists(), "cleanup")
        self.assertEqual(set(self.state()["sessions"]), {recent, seen, written, job})
        self.assertTrue(kept.exists())
        self.assertIsNone(self.state()["current"])
        self.message("fresh start")
        self.said("answer to fresh start")
        current = self.state()["current"]
        self.assertNotIn(current, sessions)
        self.assertEqual(self.state()["sessions"][current]["project"], "demo")

    def test_grace_period_after_update(self):
        before = time.time()
        self.start(old_state())
        time.sleep(0.5)
        self.assertEqual(len(self.state()["sessions"]), 10)
        since = self.state()["cleanup_since"]
        self.assertGreaterEqual(since, before)
        self.restart()
        self.assertEqual(self.state()["cleanup_since"], since)

    def test_switch_off_and_on(self):
        self.start(old_state(cleanup=False, cleanup_since=1))
        time.sleep(0.5)
        self.assertEqual(len(self.state()["sessions"]), 10)
        before = time.time()
        self.press("cleanup")
        self.said("Settings")
        self.sync()
        time.sleep(0.5)
        self.assertTrue(self.state()["cleanup"])
        self.assertGreaterEqual(self.state()["cleanup_since"], before)
        self.assertEqual(len(self.state()["sessions"]), 10)
        self.press("cleanup")
        self.sync()
        self.assertFalse(self.state()["cleanup"])


class CleanupProtectionTests(unittest.TestCase):
    """In process: a task that runs for more than 12 hours cannot be waited for."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="claudebot-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "token").write_text(TOKEN)
        env = {"HOME": str(tmp), "STATE_DIRECTORY": str(tmp / "state"),
               "CREDENTIALS_DIRECTORY": str(tmp), "ALLOWED_USER": str(USER)}
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "path", list(sys.path)):
            spec = importlib.util.spec_from_file_location("bot_under_test", BOT)
            self.bot = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.bot)

    def test_busy_sessions_are_kept_and_one_failure_stops_nothing(self):
        bot = self.bot
        ids = [sid_of(n) for n in range(1, 8)]
        running, lane, queued, scheduled, later, broken, idle = ids
        bot.state.update(sessions={s: session("demo", 1) for s in ids}, cleanup_since=1,
                         later={"sid": later, "choice": "1h"},
                         jobs=[{"id": "j", "sid": scheduled, "at": 0, "prompt": "x", "kind": "user"}])
        bot.running[running], bot.lanes[lane], bot.queues[queued] = None, [], ["x"]

        def remove(sid):
            if sid == broken:
                raise OSError("no")
        with mock.patch.object(bot, "remove_transcript", remove), mock.patch.object(bot, "log") as log:
            bot.cleanup_sessions()
        self.assertEqual(set(bot.state["sessions"]), {running, lane, queued, scheduled, later})
        log.assert_called_with("unused sessions deleted:", 2)


class UpdateTests(BotCase):
    def test_view_install_skip_and_result(self):
        new = "b" * 40
        self.status(state="idle", installed="a" * 40, installed_version="0.1.0", candidate=new,
                    candidate_version="0.2.0", subject="Better", files=["bot.py"])
        (self.tmp / "updates" / "diff").write_text("+x")
        self.start(old_state())
        self.press("upd")
        self.said("New: 0.2.0")
        self.assertNotIn("Terminal bot", self.tg.texts()[-1])
        markup = json.dumps(self.tg.of("editMessageText")[-1]["reply_markup"])
        for data in (f"updyes:{new}", f"updskip:{new}", "upddiff"):
            self.assertIn(data, markup)
        self.press("upddiff")
        self.wait(lambda: self.tg.of("sendDocument"), "diff")
        self.press(f"updskip:{new}")
        self.said("Skipped.")
        self.press(f"updyes:{new}")
        self.said("Installing")
        self.assertIn(["request", "claudebot", f"install {new}"], self.updates_log())
        self.status(state="idle", installed=new, installed_version="0.2.0", candidate=new, result="ok")
        self.said("Updated to 0.2.0")
        self.status(state="idle", installed=new, candidate="c" * 40, failed="c" * 40, result="rolled_back")
        self.said("previous version restored")

    def test_terminal_bot_section(self):
        self.status("termbot", state="idle", installed="a" * 40, candidate="d" * 40)
        self.start(old_state())
        self.press("upd")
        self.said("Terminal bot")
        self.press("updterm")
        self.said("Confirm the update in the Terminal bot")


class RealUpdatesTests(unittest.TestCase):
    """The bot with the real updates module, watched through NOTIFY_SOCKET."""

    @unittest.skipUnless((BOT.parent / "updates.py").exists(), "updates.py missing")
    def test_notify(self):
        case = BotCase("run")
        case.setUp()
        self.addCleanup(case.doCleanups)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(sock.close)
        sock.bind(str(case.tmp / "notify"))
        sock.settimeout(8)
        env = {"PATH": os.environ["PATH"], "HOME": str(case.tmp / "home"),
               "STATE_DIRECTORY": str(case.tmp / "state"),
               "CREDENTIALS_DIRECTORY": str(case.tmp / "credentials"), "ALLOWED_USER": str(USER),
               "TELEGRAM_API": case.tg.url, "NOTIFY_SOCKET": str(case.tmp / "notify")}
        proc = subprocess.Popen([sys.executable, "-B", "-I", str(BOT)], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait, 5)
        self.addCleanup(proc.send_signal, signal.SIGTERM)
        seen = b""
        while b"STATUS=polling busy=0" not in seen:
            seen += sock.recv(4096) + b"\n"
        self.assertIn(b"READY=1", seen)


if __name__ == "__main__":
    unittest.main()
