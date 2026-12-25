"""The Claude bot as a subprocess against a fake Telegram and a fake claude."""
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
        self.said("is active")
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
        self.assertIn(SID, self.state()["sessions"])
        self.assertTrue(list((self.tmp / "state").glob("state.json.damaged-*")))


class NetworkTests(BotCase):
    def test_retries_429_502_and_drop(self):
        self.tg.faults["sendMessage"] = ["429", "502", "drop"]
        self.start(old_state())
        self.message("/status")
        self.said("Version: 0.1.0")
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
        self.assertEqual(len(page["reply_markup"]["inline_keyboard"]), 10)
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
