"""The bot with CLAUDEBOT_RUN: box.py and kb.py run outside it, as in their containers. The test starts
both and starts them again when they end, as systemd does."""
import errno
import hashlib
import json
import os
import socket
import stat
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bot import (BOT, CODE, DEMO, RUN_CODE, SID, BotCase, InProcess, alive, box_pid, children,  # noqa: E402
                      old_state, switch_on)

LOST = "The bot lost this chat."
GONE = "Claude's container does not run."
# box.py without the deferred commits of this machine
BOX = "import sys; sys.path.insert(0, sys.argv[1]); import box; box.LATER = '/nonexistent'; " \
      "sys.exit(box.main(sys.argv[2]))"


class Unit:
    """A program that is started again whenever it ends, while "on"."""

    def __init__(self, args, env, log, on=True):
        self.args, self.env, self.log = args, env, log
        self.on, self.over, self.proc, self.started = on, False, None, 0
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        with open(self.log, "a") as log:
            while not self.over:
                if self.on and (self.proc is None or self.proc.poll() is not None):
                    # stdin stays open: kb.py ends when it closes
                    self.proc = subprocess.Popen(self.args, env=self.env, stdin=subprocess.PIPE, stdout=log,
                                                 stderr=log)
                    self.started += 1
                time.sleep(0.1)

    def kill(self):
        self.proc.kill()
        self.proc.wait(5)

    def stop(self):
        self.over = True
        self.thread.join(5)
        if self.proc:
            self.proc.stdin.close()
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)


class OutsideCase(BotCase):
    box_on = True
    uid = 0     # added to our own: anything else than 0 is a stranger

    def setUp(self):
        super().setUp()
        self.run_ = self.tmp / "run"
        for name in ("bot", "admin", "kb"):
            (self.run_ / name).mkdir(parents=True)
        self.env = {**self.env, "CLAUDEBOT_RUN": str(self.run_), "BOX_WAIT": "2",
                    "CLAUDEBOT_CLAUDE_UID": str(os.getuid() + self.uid)}
        inside = {"PATH": os.environ["PATH"], "HOME": str(self.tmp / "home"),
                  "FAKE_CLAUDE_LOG": str(self.tmp / "claude.log"), "FAKE_BOT_CODE": str(CODE),
                  "CLAUDEBOT_CONTAINER": "1"}
        self.box = Unit([sys.executable, "-I", "-c", BOX, str(BOT.parent), str(self.run_ / "bot" / "box.sock")],
                        inside, self.tmp / "box.log", self.box_on)
        self.kb = Unit([sys.executable, "-I", str(BOT.parent / "kb.py"), "--serve", "--dir", str(self.tmp / "kbdata"),
                        "--admin-dir", str(self.run_ / "admin"), "--tools-dir", str(self.run_ / "kb")],
                       {"PATH": os.environ["PATH"], "HOME": str(self.tmp / "home")}, self.tmp / "kb.log.unit")
        self.addCleanup(self.box.stop)    # after the bot: cleanups run backwards
        self.addCleanup(self.kb.stop)
        self.addCleanup(self.kill)

    def tearDown(self):
        # the bot starts neither program, and keeps no knowledge of its own
        if self.proc:
            own = [Path(f"/proc/{p}/cmdline").read_bytes() for p in children(self.proc.pid) if alive(p)]
            self.assertEqual([x for x in own if b"box.py" in x or b"kb.py" in x], [])
        self.assertFalse((self.tmp / "state" / "kb").exists())
        self.assertFalse((self.tmp / "state" / "box.sock").exists())
        self.assertFalse((self.tmp / "state" / "bot.sock").exists())
        super().tearDown()

    def begin(self, knowledge=False):
        self.start(switch_on(old_state()) if knowledge else old_state())

    def mode(self, path):
        return stat.S_IMODE(os.stat(self.run_ / path).st_mode)

    def count(self, part):
        return len([t for t in self.tg.texts() if part in t])

    def polling(self):
        return [x for x in self.notified() if x.startswith("polling")]

    def claude_log(self):
        return [json.loads(x) for x in (self.tmp / "claude.log").read_text().splitlines()]

    def run_key(self):
        """The key of the running Claude, which is also its knowledge key."""
        self.wait(self.claude_calls, "claude")
        return self.claude_log()[-1]["kb"][1]

    def find(self, key):
        """One knowledge search through the shim, as Claude makes it."""
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "find", "arguments": {}}}
        ran = subprocess.run([sys.executable, "-I", str(BOT.parent / "kb.py"), "--mcp"], capture_output=True,
                             input=json.dumps(call) + "\n", text=True, timeout=20,
                             env={"KB_SOCKET": str(self.run_ / "kb" / "run.sock"), "KB_KEY": key})
        return json.loads(ran.stdout.splitlines()[0])["result"]


class OutsideTests(OutsideCase):
    def test_answer_socket_modes_and_environment(self):
        self.begin()
        self.message("hello")
        self.said("answer to hello")
        self.assertEqual((self.mode("bot/bot.sock"), self.mode("bot/box.sock")), (0o660, 0o660))
        self.wait((self.run_ / "kb" / "run.sock").exists, "kb")
        call = self.claude_log()[-1]
        self.assertEqual(call["roadmap"], [str(self.tmp / "home/projects/demo"), None])
        self.assertNotIn("CLAUDEBOT_RUN", call["env"])
        self.assertTrue(self.polling())

    def test_stop(self):
        self.begin()
        self.message("slow")
        self.wait(self.claude_calls, "claude")
        self.message("/stop")
        self.said("Stopped.")

    def test_upload(self):
        self.begin()
        self.tg.files["f1"] = b"data"
        self.message(document={"file_id": "f1", "file_name": "a.txt", "file_size": 4}, caption="read it")
        path = self.tmp / "home/projects/demo/uploads/a.txt"
        self.wait(path.exists, "upload")
        self.wait(self.claude_calls, "claude")
        self.assertEqual(path.read_bytes(), b"data")

    def test_task_list(self):
        (self.tmp / "home/projects/demo/.git").mkdir()
        self.begin(knowledge=True)
        self.message("slow")
        self.tool(self.run_key(), "add", stdin=json.dumps({"title": "Paint", "version": "0.9"}))
        (self.tmp / "release").touch()
        self.said("answer to slow")
        self.message("/roadmap")
        self.wait(lambda: [t for t in self.tg.texts() if "0 of 1 done" in t], "list")

    def tool(self, key, *args, stdin=""):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp / "home"), "BOT_KEY": key,
               "ROADMAP_DIR": str(self.tmp / "home/projects/demo"),
               "BOT_SOCKET": str(self.run_ / "bot" / "bot.sock")}
        ran = subprocess.run([sys.executable, "-I", "-c", RUN_CODE, str(CODE), str(BOT), "--roadmap", *args],
                             input=stdin, capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(ran.returncode, 0, (args, ran.stdout, ran.stderr))
        return ran.stdout

    def test_show_an_approved_and_a_changed_plan(self):
        (self.tmp / "home/projects/demo/.git").mkdir()
        self.begin(knowledge=True)
        self.message("slow")
        key = self.run_key()
        self.tool(key, "add", stdin=json.dumps({"title": "Paint", "version": "0.9"}))
        plan = {"goal": "It works", "acceptance": ["shown"], "steps": ["write it"]}
        self.tool(key, "plan", "1", stdin=json.dumps(plan))
        self.assertIn('"approved": false', self.tool(key, "show", "1"))
        data = json.loads((self.tmp / "home/projects/demo/.claude/ROADMAP.json").read_text())
        task = data["tasks"][0]
        digest = hashlib.sha256(json.dumps([task["title"], task["text"], task["plan"]],
                                           sort_keys=True).encode()).hexdigest()
        (self.tmp / "state" / "roadmap.json").write_text(json.dumps({data["uid"]: {"1": digest}}))
        self.assertIn('"approved": true', self.tool(key, "show", "1"))
        self.tool(key, "plan", "1", stdin=json.dumps({**plan, "steps": ["other"]}))
        self.assertIn('"approved": false', self.tool(key, "show", "1"))

    def test_knowledge_tools(self):
        (self.tmp / "kbsave.json").write_text(json.dumps(
            {"title": "The door is blue", "short": "The front door of the demo is painted blue.",
             "area": "demo", "kind": "fact"}))
        self.begin(knowledge=True)
        self.wait((self.run_ / "admin" / "admin.sock").exists, "kb")
        self.assertEqual((self.mode("admin/admin.sock"), self.mode("kb/run.sock")), (0o660, 0o660))
        self.message("kbsave")
        self.said("answer to kbsave")
        answer = json.loads((self.tmp / "kb.log").read_text().splitlines()[0])["result"]
        self.assertFalse(answer.get("isError"), answer)

    def test_kb_killed_and_back(self):
        self.begin(knowledge=True)
        self.message("slow")
        key = self.run_key()
        self.wait(lambda: not self.find(key).get("isError"), "registered")
        self.kb.kill()
        self.wait(lambda: self.kb.started == 2 and not self.find(key).get("isError"),
                  "registered again", 30)

    def test_box_killed_during_a_run(self):
        self.begin()
        self.message("slow")
        self.wait(self.claude_calls, "claude")
        self.box.kill()
        self.said(LOST)
        (self.tmp / "release").touch()
        self.press(f"cont:{SID}", text="x")
        self.said("answer to Continue the last task")
        self.assertEqual((self.count(LOST), self.count(GONE)), (1, 0))

    def test_the_33rd_connection_is_closed(self):
        self.begin()
        self.message("hello")
        self.said("answer to hello")
        path, held = str(self.run_ / "bot" / "bot.sock"), []
        try:
            for _ in range(33):
                held.append(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
                held[-1].connect(path)
            held[-1].settimeout(2)
            self.assertEqual(held[-1].recv(100), b"")
            held[0].settimeout(0.2)
            self.assertRaises(TimeoutError, held[0].recv, 100)
        finally:
            for one in held:
                one.close()
        time.sleep(0.5)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as again:    # the places are free again
            again.settimeout(5)
            again.connect(path)
            again.sendall(b'{"op": "x", "key": "x"}\n')
            self.assertIn(b"unknown or finished run", again.recv(200))


class OutsideMissingTests(OutsideCase):
    box_on = False
    env = {"BOX_TELL": "1"}

    def test_missing_at_the_start_and_back(self):
        self.env = {**self.env, "BOX_WAIT": "1"}
        self.begin()
        self.message("/menu")
        self.wait(lambda: self.tg.of("sendMessage"), "menu")
        self.said(GONE)
        time.sleep(3)
        self.assertEqual((self.count(GONE), self.polling()), (1, []))
        [told] = [p for p in self.tg.of("sendMessage") if GONE in p["text"]]
        self.assertFalse(told.get("disable_notification"))
        self.box.on = True
        self.wait(self.polling, "polling", 20)
        self.message("hello")
        self.said("answer to hello")


class OutsideStrangerTests(OutsideCase):
    uid = 1
    env = {"BOX_TELL": "1"}

    def test_another_user_is_refused(self):
        self.env = {**self.env, "BOX_WAIT": "1"}
        self.begin()
        self.said(GONE)
        self.assertGreater(self.box.started, 1)    # each one was hung up on and ended
        self.assertEqual((self.polling(), box_pid(self.run_ / "bot" / "box.sock")), ([], None))


class OutsideLimitTests(InProcess, unittest.TestCase):
    """What a hostile container could send without end. box.py is a child here; RUN is set afterwards."""

    def setUp(self):
        super().setUp()
        self.bot.box_run(["true"])
        self.bot.FILE_MAX = 100_000

    def test_endless_output(self):
        self.assertEqual(len(self.bot.box_run(["head", "-c", "300000", "/dev/zero"])[1]), 300_000)
        self.bot.RUN = "set"
        with self.assertRaises(OSError) as caught:
            self.bot.box_run(["yes"])
        self.assertEqual(caught.exception.errno, errno.EFBIG)

    def test_endless_line(self):
        self.bot.RUN = "set"
        proc = self.bot.BoxProcess(["sh", "-c", "echo first; head -c 300000 /dev/zero; sleep 30"])
        proc.start()
        began = time.monotonic()
        self.assertEqual(list(self.bot.lines(proc, lambda: False)), ["first"])
        self.assertLess(time.monotonic() - began, 15)
        self.assertIsNotNone(proc.poll())
        proc.stdout.close()

    def test_texts(self):
        self.assertNotIn("container", str(self.bot.BoxDown()))
        status = {"installed": "abc", "candidate": "abc"}
        self.assertNotIn("Containers", self.bot.update_section("claudebot", status)[0])
        self.bot.RUN = "set"
        self.assertIn("container does not answer", str(self.bot.BoxDown()))
        self.assertIn("\nContainers: on\n", self.bot.update_section("claudebot", status)[0])
        self.assertNotIn("Containers", self.bot.update_section("termbot", status)[0])
        with mock.patch.object(self.bot, "term_active", return_value=True):
            self.assertIn("/var/lib/claudebot-home", self.bot.term_block("demo", {}))


if __name__ == "__main__":
    unittest.main()
