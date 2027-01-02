"""The bot's side of the file requests to box.py: BoxFiles, the checks of the answers and what a lost or
stopped box.py does."""
import array
import ast
import errno
import fcntl
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bot import BOT, BotCase, InProcess, old_state, session, sid_of  # noqa: E402


class FileCase(InProcess):
    """A bot in process with a project "demo"; no request may be made under its lock."""

    def setUp(self):
        super().setUp()
        bot, self.logged = self.bot, []
        real = bot.log

        def log(*parts):
            self.logged.append(" ".join(str(p) for p in parts))
            real(*parts)
        bot.log = log
        self.addCleanup(lambda: self.assertFalse([x for x in self.logged if "under the lock" in x]))
        self.files = bot.BoxFiles()
        self.root = bot.PROJECTS / "demo"
        self.root.mkdir(parents=True)

    def open_files(self):
        return len(os.listdir("/proc/self/fd"))

    def box_files(self):
        """What box.py holds open, once it has settled."""
        path, last, end = f"/proc/{self.bot.box_child.pid}/fd", None, time.time() + 5
        while time.time() < end:
            count = len(os.listdir(path))
            if count == last:
                break
            last = count
            time.sleep(0.1)
        return last

    def read(self, path, **more):
        return self.files.look(self.root, [(path, more.get("start", 0), more.get("limit", 1 << 20))])[0]


# What may reach the disk without box.py. {function: (its calls, why that is allowed)}. A method call such as
# x.mkdir() is ".mkdir"; a function that is not listed must use `files`.
PURE_ACCESS = {    # the part that is also run as a tool, in Claude's shell
    "<module>": ("os.path.realpath", "the tool resolves its own folders"),
    "LocalFiles.blocked": ("os.lstat", "the tool's direct access"),
    "LocalFiles.entry": (".open os.lstat", "the tool's direct access"),
    "LocalFiles.open": ("open os.open", "the tool's direct access"),
    "LocalFiles.present": (".open", "the tool's direct access"),
    "LocalFiles.write": (".mkdir", "the tool's direct access"),
    "LocalFiles.write.run": ("os.lstat", "the tool's direct access"),
    "roadmap_read_json": ("open os.open", "the approvals in the state folder"),
    "roadmap_locked": ("os.open", "the lock of the approvals, and of the tool's writes"),
    "roadmap_store": ("open os.open os.path.lexists os.replace os.unlink tempfile.mkstemp",
                      "the approvals, and the tool's writes"),
    "approvals_set": (".mkdir", "the state folder"),
    "foreign_copy": ("os.path.realpath", "compares the two copies of the bot"),
    "roadmap_folder": (".exists .is_dir", "the tool looks for its project"),
}
BOT_ACCESS = {
    "<module>": (".read_text os.path.realpath", "the token and the folder of bot.py"),
    "box_open": (".is_file .mkdir subprocess.Popen", "starts box.py; the socket's folder in the state"),
    "box_door": ("os.chmod os.unlink", "the socket for box.py, in the state or the run folder"),
    "kb_on": (".is_file", "kb.py beside bot.py"),
    "kb_wanted": (".is_file", "kb.py beside bot.py"),
    "kb_start": (".mkdir subprocess.Popen", "kb.py, the bot's own child, in the state folder"),
    "show_group": (".is_file", "kb.py beside bot.py"),
    "show_options": (".is_file", "kb.py beside bot.py"),
    "read_outbox": (".read_text", "state"),
    "download": ("shutil.copyfileobj", "from Telegram into a file the caller opened, in memory"),
    "write_json": (".exists .mkdir .unlink open os.link os.open os.replace", "state"),
    "read_state": (".read_text", "state"),
    "load": ("os.replace", "state"),
    "load_context": (".read_text", "state"),
    "log_run": (".read_bytes os.open os.replace", "state"),
    "run_lines": (".read_text", "state"),
    "load_details": (".read_text", "state"),
    "audit_scan": (".stat", "the approvals in the state folder"),
    "usual_check": (".stat", "state"),
    "usual_work": (".stat", "state"),
    "pilot_costs": (".read_text", "state"),
    "compile_rules": ("os.path.realpath", "the folder of bot.py"),
    "term_start": (".unlink os.chmod", "the bot's socket in the state folder"),
    "update_action": (".read_text", "the updater's diff, root's own"),
    "check_lock": (".touch", "state"),
    "main": (".exists .unlink", "state"),
}
OS_CALLS = {"open", "stat", "lstat", "scandir", "listdir", "walk", "mkdir", "makedirs", "unlink", "remove",
            "rename", "replace", "link", "symlink", "readlink", "chmod"}
PATH_CALLS = {"exists", "lexists", "isfile", "isdir", "islink", "realpath", "getsize", "getmtime"}
METHODS = {"read_text", "write_text", "read_bytes", "write_bytes", "exists", "is_file", "is_dir", "is_symlink",
           "iterdir", "glob", "rglob", "mkdir", "unlink", "touch", "rmdir", "stat", "lstat", "resolve",
           "samefile", "open"}


def access(call):
    """The name of a call that reaches the disk or starts a program, or None."""
    f, parts = call.func, []
    while isinstance(f, ast.Attribute):
        parts.insert(0, f.attr)
        f = f.value
    parts.insert(0, f.id if isinstance(f, ast.Name) else "?")
    name, first, last = ".".join(parts), parts[0], parts[-1]
    if len(parts) == 1:
        return name if name == "open" else None
    if first == "os":
        direct = len(parts) == 2 and last in OS_CALLS or parts[1] == "path" and last in PATH_CALLS
        return name if direct else None
    if first in ("shutil", "tempfile", "io", "sqlite3") or name in ("subprocess.run", "subprocess.Popen"):
        return name
    # touch with one argument is the bot's own function
    return "." + last if last in METHODS and not (last == "touch" and len(call.args) == 1) else None


class DirectAccessTests(unittest.TestCase):
    """Files that Claude can write are reached through `files` only."""

    def test_no_direct_access(self):
        source = BOT.read_text()
        start = next(n for n, line in enumerate(source.split("\n"), 1) if line.startswith("import updates"))
        found = ({}, {})

        def walk(node, function):
            for child in ast.iter_child_nodes(node):
                inner = function
                if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                    inner = f"{function}.{child.name}" if function else child.name
                elif isinstance(child, ast.Call) and access(child):
                    part = found[child.lineno > start]
                    part.setdefault(function or "<module>", set()).add(access(child))
                walk(child, inner)
        walk(ast.parse(source), "")
        for calls, table in zip(found, (PURE_ACCESS, BOT_ACCESS)):
            self.assertEqual({name: " ".join(sorted(x)) for name, x in calls.items()},
                             {name: " ".join(sorted(x.split())) for name, (x, _) in table.items()})


class FilesTests(FileCase, unittest.TestCase):
    def test_look_is_like_local_files(self):
        (self.root / "f").write_bytes(b"0123456789")
        (self.root / "empty").write_bytes(b"")
        (self.root / "d").mkdir()
        (self.root / "d/x").write_bytes(b"x")
        os.symlink("d", self.root / "link")
        os.mkfifo(self.root / "pipe")
        wanted = ["", "f", ("f", 0, 100), ("f", -3, 100), ("f", 4, 2), ("f", 99, 5), ("empty", 0, 9), "d",
                  ("d/x", 0, 9), "link", "link/x", "pipe", "none", "none/deeper", "f/under"]
        self.assertEqual(self.files.look(self.root, wanted), self.bot.LocalFiles().look(self.root, wanted))
        self.assertEqual(self.read("f").data, b"0123456789")

    def test_many_paths_are_cut_into_requests(self):
        names = [f"n{i}" for i in range(250)]
        for name in names:
            (self.root / name).write_text(name)
        found = self.files.look(self.root, [(name, 0, 100) for name in names])
        self.assertEqual([e.data.decode() for e in found], names)
        self.assertEqual(self.files.digests(self.root, names),
                         [hashlib.sha1(name.encode()).hexdigest() for name in names])

    def test_digests(self):
        (self.root / "f").write_bytes(b"a")
        os.symlink("f", self.root / "link")
        self.assertEqual(self.files.digests(self.root, ["f", "link", "none"]),
                         [hashlib.sha1(b"a").hexdigest(), hashlib.sha1(b"f").hexdigest(), "gone"])

    def test_list(self):
        bot = self.bot
        self.files.list(bot.PROJECTS / "new", make=True)
        self.assertTrue((bot.PROJECTS / "new").is_dir())
        for folder in ("d", ".hidden", "skipped"):
            (self.root / folder).mkdir()
            (self.root / folder / "in").write_text("")
        (self.root / "f").write_text("")
        os.symlink("d", self.root / "linked")
        self.assertEqual(sorted(self.files.list(self.root)),
                         [(".hidden", "dir", 0), ("d", "dir", 0), ("f", "file", 0), ("linked", "linked", 0),
                          ("skipped", "dir", 0)])
        deep = self.files.list(self.root, deep=True, skip={"skipped"})
        self.assertEqual([row for row in deep if row[2]], [("in", "file", 1)])
        self.assertEqual(len(self.files.list(self.root, limit=2)), 2)
        self.assertEqual(self.files.list(self.root, "d"), [("in", "file", 0)])
        self.assertIn(("demo", "dir", 0), self.files.list(bot.PROJECTS))

    def test_write(self):
        sha = lambda data: hashlib.sha256(data).hexdigest()    # noqa: E731
        path = self.root / "a/b/f"
        self.assertEqual(self.files.write(self.root, "a/b/f", b"one", "", 0o600), "ok")
        self.assertEqual((path.read_bytes(), path.stat().st_mode & 0o777), (b"one", 0o600))
        self.assertEqual(self.files.write(self.root, "a/b/f", b"two", ""), "changed")
        self.assertEqual(self.files.write(self.root, "a/b/f", b"two", sha(b"other")), "changed")
        self.assertEqual(self.files.write(self.root, "a/b/f", b"two", sha(b"one"), lock="l"), "ok")
        self.assertEqual((path.read_bytes(), path.stat().st_mode & 0o777), (b"two", 0o600))
        with tempfile.TemporaryFile() as body:
            body.write(b"from a file")    # not flushed
            self.assertEqual(self.files.write(self.root, "g", body, ""), "ok")
        self.assertEqual((self.root / "g").read_bytes(), b"from a file")
        self.assertEqual(self.files.write(self.root, "empty", b"", ""), "ok")
        self.assertEqual((self.root / "empty").read_bytes(), b"")
        with open(self.root / "a/b/l", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.files.write(self.root, "a/b/f", b"x", sha(b"two"), lock="l"), "locked")
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["f", "l"])

    def test_make_and_remove(self):
        self.files.make(self.root, "d")
        with self.assertRaises(FileExistsError):
            self.files.make(self.root, "d")
        (self.root / "d/f").write_text("x")
        self.files.remove(self.root, "d")
        self.files.remove(self.root, "d")
        self.files.remove(self.root, "d/f")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_roots_and_paths(self):
        bot = self.bot
        self.assertEqual(self.files.look(bot.TRANSCRIPTS, ["x"])[0].kind, "")
        asked = mock.patch.object(bot, "file_ask", side_effect=AssertionError("asked"))
        asked.start()
        self.addCleanup(asked.stop)
        for root in (bot.STATE_DIR, bot.PROJECTS.parent, bot.PROJECTS / "..", self.root / "d", "/", "demo"):
            with self.subTest(root=root), self.assertRaises(ValueError):
                self.files.look(root, ["x"])
        for path in ("..", "a/../b", "/etc", "a//b", "a\0", "."):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.files.look(self.root, [path])
        for call in (self.files.make, self.files.remove):
            with self.assertRaises(ValueError):
                call(self.root, "")

    def test_a_link_in_the_way(self):
        os.symlink(self.bot.PROJECTS.parent, self.root / "out")
        with self.assertRaises(OSError):
            self.files.write(self.root, "out/f", b"x", "")
        self.assertFalse((self.bot.PROJECTS.parent / "f").exists())

    def test_put(self):
        bot = self.bot
        body = bot.memory(b"sound")
        self.addCleanup(os.close, body)
        code, out, _ = bot.box_run(["cat", "voice.oga"], temp=True, put="voice.oga", body=body)
        self.assertEqual((code, out), (0, b"sound"))
        with self.assertRaises(ValueError):
            bot.box_run(["true"], put="voice.oga", body=body)

    def test_a_request_under_the_lock_is_logged(self):
        with self.bot.lock:
            self.files.look(self.root, [""])
        self.assertIn("box asked under the lock: look", self.logged)
        self.logged.clear()
        self.bot.under_lock.clear()

    def test_many_at_once_leave_no_descriptor(self):
        (self.root / "f").write_bytes(b"content")
        self.read("f")
        before, theirs, failed = self.open_files(), self.box_files(), []

        def work():
            for _ in range(200):
                try:
                    assert self.read("f").data == b"content"
                except Exception as e:
                    failed.append(repr(e))
        threads = [threading.Thread(target=work) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(failed, [])
        self.assertEqual((self.open_files(), self.box_files(), self.bot.box_asked), (before, theirs, {}))


def entry(**changes):
    return {"kind": "file", "size": 3, "mtime": 1, "mode": 0o644, "at": 0, "length": 3, "errno": 0,
            "digest": "", **changes}


class UploadTests(BotCase):
    """Uploads are written by box.py."""

    def send_file(self, name, content, ident="f1"):
        self.tg.files[ident] = content
        self.message(document={"file_id": ident, "file_name": name, "file_size": len(content)})

    def test_uploads_as_a_link_is_an_error(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, self.tmp / "home/projects/demo/uploads")
        self.start(old_state())
        self.send_file("a.txt", b"data")
        self.said("Something failed")
        self.assertEqual(list(outside.iterdir()), [])

    def test_the_same_name_three_times_and_a_large_file(self):
        folder = self.tmp / "home/projects/demo/uploads"
        (self.tmp / "home/projects/demo/.git/info").mkdir(parents=True)
        self.start(old_state())
        for n, content in enumerate((b"one", b"two", b"three")):
            self.send_file("a.txt", content, f"f{n}")
            self.wait(lambda: len(list(folder.glob("a*"))) == n + 1, "saved")
        self.assertEqual([(folder / name).read_bytes() for name in ("a.txt", "a-1.txt", "a-2.txt")],
                         [b"one", b"two", b"three"])
        large = os.urandom(1024) * (20 * 1024)
        self.send_file("large.bin", large, "big")
        self.wait(lambda: (folder / "large.bin").exists(), "large file", 60)
        self.assertEqual((folder / "large.bin").read_bytes(), large)
        self.assertEqual((self.tmp / "home/projects/demo/.git/info/exclude").read_text(), "\n/uploads/\n")


class CloneTimeoutTests(FileCase, unittest.TestCase):
    def test_a_late_clone_leaves_nothing(self):
        bot = self.bot

        def late(args, **kwargs):
            (Path(args[-1]) / ".git").mkdir(parents=True)
            raise subprocess.TimeoutExpired(args, 1)
        done = mock.Mock()
        with mock.patch.object(bot, "box_run", late), mock.patch.object(bot, "notice"), \
                mock.patch.object(bot, "report"), mock.patch.object(bot, "finish_notice", done):
            bot.clone("https://example.com/me/tool")
            end = time.time() + 10
            while bot.clones and time.time() < end:
                time.sleep(0.02)
        self.assertIn("It took too long.", done.call_args[0][1])
        self.assertFalse((bot.PROJECTS / "tool").exists())


class UnreadTests(FileCase, unittest.TestCase):
    """What the user sees while box.py cannot answer: never that something is missing or wrong."""

    def down(self, *names):
        for name in names:
            patch = mock.patch.object(self.bot.files, name, side_effect=self.bot.BoxDown())
            patch.start()
            self.addCleanup(patch.stop)

    def test_gitignore_pages_and_buttons(self):
        bot = self.bot
        bot.files = self.files
        (self.root / ".gitignore").write_text("x\nx\n")
        scope, shown = bot.key("demo"), mock.Mock()
        bot.find_project(scope)    # the list of the projects is known
        self.down("look", "write")
        buttons = (("gi", ""), ("im", "0"), ("iv", "python"), ("ia", "python"), ("ip", ""), ("iy", ""),
                   ("id", ""), ("idy", "0"), ("ir", "python"), ("iry", "python:0"), ("if", ""))
        with mock.patch.object(bot, "show", shown), mock.patch.object(bot, "notice", shown):
            for name, rest in buttons:
                with self.subTest(name=name):
                    shown.reset_mock()
                    bot.project_action(name, f"{scope}:{rest}" if rest else scope)
                    self.assertEqual(shown.call_args[0][0], bot.UNREAD)
        self.assertEqual((self.root / ".gitignore").read_text(), "x\nx\n")

    def test_gitignore_write_lost(self):
        bot = self.bot
        self.down("write")
        with self.assertRaises(bot.IgnoreUnread):
            bot.append_lines("demo", ["a"])

    def test_needs_you_does_not_claim_that_nothing_waits(self):
        bot = self.bot
        (self.root / ".claude").mkdir()
        (self.root / ".claude/ROADMAP.json").write_text("damaged")
        line = "The task lists cannot be read right now."
        text = bot.needs_view()[0]
        self.assertIn("Nothing needs you", text)
        self.assertNotIn(line, text)
        bot.state["kb_shown"] = [2, 0, True]
        self.assertEqual(bot.key_counts()[0], 0)
        for failing in (("look",), ("list", "look")):
            with self.subTest(failing=failing):
                self.down(*failing)
                text = bot.needs_view()[0]
                self.assertIn(line, text)
                self.assertNotIn("Nothing needs you", text)
                self.assertEqual(bot.key_counts()[0], 2)


class AnswerTests(FileCase, unittest.TestCase):
    """What box.py says is not trusted."""

    def test_wrong_look_answers(self):
        bot = self.bot
        fd = bot.memory(b"abc")
        self.addCleanup(os.close, fd)
        one = [("f", 0, 10)]
        self.assertEqual(bot.entries({"found": [entry()]}, fd, one)[0].data, b"abc")
        missing = entry()
        del missing["mode"]
        wrong = [{}, {"found": None}, {"found": {}}, {"found": []}, {"found": [entry(), entry()]},
                 {"found": [None]}, {"found": [[]]}, {"found": [entry(kind="socket")]},
                 {"found": [entry(kind=None)]}, {"found": [entry(kind=[])]}, {"found": [missing]},
                 {"found": [entry(size=-1)]}, {"found": [entry(size="3")]}, {"found": [entry(size=2 ** 63)]},
                 {"found": [entry(mtime=1.5)]}, {"found": [entry(mode=True)]}, {"found": [entry(at=None)]},
                 {"found": [entry(errno=-2)]}, {"found": [entry(length=-3)]}, {"found": [entry(length=2)]},
                 {"found": [entry(length=4)]}, {"found": [entry(length=11)]}, {"found": [entry(length=0)]},
                 {"found": [entry(digest=None)]}, {"found": [entry(digest="x" * 81)]}]
        self.assertEqual(len(wrong), 25)
        for n, answer in enumerate(wrong):
            with self.subTest(n=n), self.assertRaises(OSError) as raised:
                bot.entries(answer, fd, one)
            self.assertEqual(raised.exception.errno, errno.EBADMSG)
        with self.assertRaises(OSError):    # a content that did not come
            bot.entries({"found": [entry()]}, None, one)
        with mock.patch.object(bot, "FILE_MAX", 2), self.assertRaises(OSError):
            bot.entries({"found": [entry()]}, fd, one)

    def test_wrong_list_and_write_answers(self):
        bot = self.bot
        row = ["a", "file", 0]
        wrong = [None, "a", [None], [["a", "file"]], [["", "file", 0]], [["..", "file", 0]], [["a/b", "file", 0]],
                 [["a\0", "file", 0]], [["x" * 256, "file", 0]], [[1, "file", 0]], [["a", "gone", 0]],
                 [["a", "file", 1]], [["a", "file", False]], [row] * 3]
        for names in wrong:
            with mock.patch.object(bot, "file_ask", return_value=({"op": "done", "names": names}, None)):
                with self.subTest(names=names), self.assertRaises(OSError):
                    self.files.list(self.root, limit=2)
        for state in (None, "yes", ["ok"]):
            with mock.patch.object(bot, "file_ask", return_value=({"op": "done", "state": state}, None)):
                with self.assertRaises(OSError):
                    self.files.write(self.root, "f", b"x", "")

    def test_failed_and_strange_answers_close_descriptors(self):
        bot = self.bot
        before = self.open_files()
        answers = [{"op": "failed", "errno": errno.ENOENT, "text": "no"}, {"op": "failed"},
                   {"op": "failed", "errno": "2", "text": "no"}, {"op": "failed", "errno": 2, "text": None},
                   {"op": "started"}, {}]
        for n, answer in enumerate(answers):
            with mock.patch.object(bot, "box_ask", return_value=(answer, [bot.memory(b"x")])):
                with self.subTest(n=n), self.assertRaises(OSError) as raised:
                    bot.file_ask("look")
            self.assertEqual(raised.exception.errno, errno.ENOENT if not n else errno.EBADMSG)
        with mock.patch.object(bot, "box_ask", return_value=({"op": "done"}, [bot.memory(b"x")])):
            with self.assertRaises(OSError):    # "make" has no content
                self.files.make(self.root, "d")
        self.assertEqual(self.open_files(), before)

    def read_with(self, fds, ident=7):
        """box_read gets one answer with these descriptors: (slot, dropped)."""
        bot = self.bot
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with ours, theirs:
            slot = [threading.Event(), None, [], True]
            proc = mock.Mock()
            bot.box_asked[7], bot.box_procs[99] = slot, proc
            socket.send_fds(theirs, [json.dumps({"op": "done", "re": ident}).encode()], fds)
            theirs.send(b'{"op": "exit", "id": 99, "code": 0}')    # taken only if nothing was dropped
            theirs.shutdown(socket.SHUT_WR)
            reader = threading.Thread(target=bot.box_read, args=(ours,), daemon=True)
            reader.start()
            reader.join(5)
            self.assertFalse(reader.is_alive())
        bot.box_asked.clear()
        bot.box_procs.clear()
        return slot, not proc.finish.called

    def test_only_a_sealed_memory_file_is_taken(self):
        bot = self.bot
        (self.root / "f").write_bytes(b"project file")
        project = os.open(self.root / "f", os.O_RDONLY)
        read, write = os.pipe()
        unsealed = os.memfd_create("x", os.MFD_ALLOW_SEALING)
        half = os.memfd_create("x", os.MFD_ALLOW_SEALING)
        fcntl.fcntl(half, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW)
        good = bot.memory(b"abc")
        made = [project, read, write, unsealed, half, good]
        if os.path.isdir("/dev/shm"):    # a file system in memory knows seals
            with tempfile.NamedTemporaryFile(dir="/dev/shm") as f:
                made.append(os.open(f.name, os.O_RDONLY))
        for fd in made:
            self.addCleanup(os.close, fd)
        before = self.open_files()
        for n, fds in enumerate([[project], [read], [unsealed], [half], [good, good], made[6:] or [project]]):
            with self.subTest(n=n):
                slot, dropped = self.read_with(fds)
                self.assertEqual((slot[1], slot[2], dropped), (None, [], True))
        for fds in ([good], []):
            slot, dropped = self.read_with(fds)
            self.assertEqual((slot[1]["op"], len(slot[2]), dropped), ("done", len(fds), False))
            for fd in slot[2]:
                self.assertFalse(os.get_inheritable(fd))
                os.close(fd)
        self.assertEqual(self.open_files(), before)

    def test_a_late_answer_does_not_drop(self):
        good = self.bot.memory(b"abc")
        self.addCleanup(os.close, good)
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        before = self.open_files()
        for fds in ([good], [read], []):
            slot, dropped = self.read_with(fds, ident=8)
            self.assertEqual((slot[1], dropped), (None, False))
        self.assertEqual(self.open_files(), before)


class FileWaitTests(FileCase, unittest.TestCase):
    """A box.py that is stopped, killed or missing."""

    def setUp(self):
        super().setUp()
        (self.root / "f").write_bytes(b"content")

    def stop(self):
        self.read("f")
        child = self.bot.box_child
        os.kill(child.pid, signal.SIGSTOP)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        return child

    def replaced(self, child):
        end = time.time() + 15
        while time.time() < end:
            if self.bot.box_child is not child and self.bot.box_up.is_set():
                return True
            time.sleep(0.02)
        return False

    def down(self, call, least, most):
        began = time.monotonic()
        with self.assertRaises(self.bot.BoxDown):
            call()
        self.assertTrue(least <= time.monotonic() - began < most, time.monotonic() - began)

    def test_a_stopped_box(self):
        bot = self.bot
        with mock.patch.object(bot, "FILE_LIMIT", 0.5), mock.patch.object(bot, "BOX_LIMIT", 1.0):
            child = self.stop()
            self.down(lambda: self.read("f"), 0.5, 3)
            self.down(lambda: self.read("f"), 0, 0.3)
            self.assertIsNone(child.poll())    # the file request alone does not end it
            self.assertTrue(self.replaced(child))
            self.assertEqual(self.read("f").data, b"content")

    def test_a_slow_file_request_ends_no_program(self):
        bot = self.bot
        proc = bot.BoxProcess(["sleep", "30"])
        self.assertTrue(proc.start())
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.end, 1)
        child, digest = bot.box_child, hashlib.sha256(b"content").hexdigest()
        with open(self.root / "l", "a") as held, mock.patch.object(bot, "FILE_LONG", 0.5), \
                mock.patch.object(bot, "BOX_LIMIT", 2.0):
            fcntl.flock(held, fcntl.LOCK_EX)
            self.down(lambda: self.files.write(self.root, "f", b"new", digest, lock="l"), 0.5, 3)
            self.down(lambda: self.read("f"), 0, 0.3)
            time.sleep(3)    # longer than the question to box.py may take
        self.assertEqual((bot.box_child, proc.poll()), (child, None))
        bot.box_doubt = 0.0    # the pause is over
        self.assertEqual(self.read("f").data, b"content")
        self.assertEqual((self.root / "f").read_bytes(), b"content")

    def lose_during(self, call):
        """box.py is killed while it holds the request."""
        child, found = self.stop(), []

        def work():
            try:
                found.append(call())
            except Exception as e:
                found.append(e)
        thread = threading.Thread(target=work)
        thread.start()
        end = time.time() + 5
        while not self.bot.box_asked and time.time() < end:
            time.sleep(0.01)
        time.sleep(0.1)
        child.kill()
        thread.join(30)
        self.assertFalse(thread.is_alive())
        return found[0]

    def test_a_lost_look_is_repeated(self):
        self.assertEqual(self.lose_during(lambda: self.read("f")).data, b"content")

    def test_a_lost_list_is_repeated(self):
        self.assertIn(("f", "file", 0), self.lose_during(lambda: self.files.list(self.root)))

    def test_a_lost_write_is_not_repeated(self):
        found = self.lose_during(lambda: self.files.write(self.root, "g", b"x", ""))
        self.assertIsInstance(found, self.bot.BoxDown)
        self.assertFalse((self.root / "g").exists())

    def test_killed_during_many_looks(self):
        self.read("f")
        child, found, stop = self.bot.box_child, [], threading.Event()

        def work():
            while not stop.is_set():
                try:
                    found.append(self.read("f").data)
                except Exception as e:
                    found.append(repr(e))
        threads = [threading.Thread(target=work) for _ in range(4)]
        for thread in threads:
            thread.start()
        time.sleep(0.2)
        child.kill()
        self.assertTrue(self.replaced(child))
        time.sleep(0.2)
        stop.set()
        for thread in threads:
            thread.join(30)
        self.assertEqual(set(found), {b"content"})

    def test_a_missing_box_fails_at_once(self):
        with mock.patch.object(self.bot, "BOX_FILE", self.root / "no-box.py"):
            self.down(lambda: self.read("f"), 0, 3)
            self.down(lambda: self.read("f"), 0, 0.3)
        end = time.time() + 40
        while self.bot.box_broken and time.time() < end:
            time.sleep(0.1)
        self.assertEqual(self.read("f").data, b"content")


class FileLossInProcessTests(FileCase, unittest.TestCase):
    """The user's data while box.py is missing, stopped or killed in the middle of a step."""

    def setUp(self):
        super().setUp()
        bot = self.bot
        bot.STATE_DIR.mkdir(parents=True, exist_ok=True)
        for name, value in (("BOX_DELAYS", (0.05, 0.1, 0.2, 0.2)), ("FILE_LIMIT", 0.5), ("BOX_LIMIT", 1.0)):
            self.patch(name, value)
        for name in ("send", "notice", "show", "show_check", "set_buttons"):
            self.patch(name, mock.Mock(return_value={"message_id": 1}))

    def patch(self, name, value, target=None):
        patch = mock.patch.object(target or self.bot, name, value)
        patch.start()
        self.addCleanup(patch.stop)
        return patch

    def until(self, check):
        end = time.time() + 15
        while time.time() < end:
            if check():
                return
            time.sleep(0.02)
        self.fail("timeout")

    def missing(self):
        """box.py is gone and cannot be started again, until the patch is stopped."""
        bot = self.bot
        bot.projects()    # it runs
        patch = self.patch("BOX_FILE", self.root / "no-box.py")
        bot.box_child.kill()
        self.until(lambda: bot.box_broken and not bot.box_up.is_set())
        return patch

    def back(self, patch):
        patch.stop()
        self.until(lambda: self.bot.box_up.is_set() and not self.bot.box_broken)

    def held(self, call, kill=True):
        """call() while box.py is stopped with its request; then box.py is killed, or stays stopped.
        Returns (result or exception)."""
        bot, found = self.bot, []
        bot.projects()
        child = self.stopped = bot.box_child
        os.kill(child.pid, signal.SIGSTOP)
        self.addCleanup(lambda: child.poll() is None and child.kill())

        def work():
            try:
                found.append(call())
            except Exception as e:
                found.append(e)
        thread = threading.Thread(target=work)
        thread.start()
        if kill:
            self.until(lambda: bot.box_asked or not thread.is_alive())
            child.kill()
        thread.join(30)
        self.assertFalse(thread.is_alive())
        return found[0]

    def again(self):
        """Wait for the box.py that replaces the one of held()."""
        self.until(lambda: self.bot.box_child is not self.stopped and self.bot.box_up.is_set())
        self.bot.box_doubt = 0.0

    def old_chats(self, count):
        bot = self.bot
        ids = [sid_of(n) for n in range(1, count + 1)]
        # Left the list long ago: only such a chat can be deleted (#113).
        bot.state.update(sessions={s: session("demo", 1, closed=1) for s in ids}, cleanup_since=1)
        folder = bot.TRANSCRIPTS / "x"
        folder.mkdir(parents=True, exist_ok=True)
        for sid in ids:
            (folder / f"{sid}.jsonl").write_text("talk")
            os.utime(folder / f"{sid}.jsonl", (1000, 1000))
        return ids, [folder / f"{sid}.jsonl" for sid in ids]

    def test_nothing_is_lost_while_box_is_missing(self):
        bot = self.bot
        (chat, checked, offered), paths = self.old_chats(3)
        number = bot.roadmap_add(self.root, "Feature", version="1", distinct=False)["id"]
        uid = bot.roadmap_load(self.root)["uid"]
        with bot.lock:
            cid, c = bot.new_check("demo", uid, number, checked)
        c.update(phase="commit", at=time.time(), title="Feature", total=1)
        bot.state["offers"]["o"] = {"sid": offered, "shown": False}
        job = {"id": "j", "sid": chat, "at": time.time() + 3600, "prompt": "x", "kind": "user"}
        bot.state["jobs"] = [job]
        bot.state["audit_seen"] = {"demo": {"tasks": {}}, "gone": {"tasks": {}}}
        listed = sid_of(9)    # still in the list: nothing may close it
        bot.state["sessions"][listed] = session("demo", 1)
        patch = self.missing()
        for step in (bot.cleanup_sessions, bot.sweep_sessions, bot.task_step, bot.start_due_jobs, bot.audit_scan):
            bot.last_cleanup = -1e9
            try:
                step()
            except OSError:    # the scheduler goes on after it
                pass
        self.assertEqual(set(bot.state["sessions"]), {chat, checked, offered, listed})
        self.assertNotIn("closed", bot.state["sessions"][listed])
        self.assertTrue(all(p.read_text() == "talk" for p in paths))
        self.assertEqual((list(bot.state["checks"]), list(bot.state["offers"]), bot.state["jobs"]),
                         ([cid], ["o"], [job]))
        self.assertEqual(sorted(bot.state["audit_seen"]), ["demo", "gone"])
        self.back(patch)
        bot.state["jobs"] = []
        bot.last_cleanup = -1e9
        bot.cleanup_sessions()    # the chats that nothing holds go now
        self.assertEqual(set(bot.state["sessions"]), {checked, listed})    # an offer does not hold a chat
        self.assertFalse(paths[0].exists())
        bot.audit_scan()
        self.assertNotIn("gone", bot.state["audit_seen"])

    def test_killed_during_the_cleanup_and_not_back(self):
        bot = self.bot
        ids, paths = self.old_chats(3)
        bot.projects()
        self.patch("BOX_FILE", self.root / "no-box.py")
        self.held(bot.cleanup_sessions)
        self.assertEqual(set(bot.state["sessions"]), set(ids))
        self.assertTrue(all(p.exists() for p in paths))

    def finished_work(self):
        """A task with its own check of a chat, and a change that is not committed."""
        bot = self.bot
        for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@t"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True)
        number = bot.roadmap_add(self.root, "Feature", version="1", distinct=False, origin="direct")["id"]
        bot.roadmap_change(self.root, number, lambda data, task: task.update(status="in_progress"))
        sid = bot.new_session("demo")
        bot.state["sessions"][sid]["task"] = {"id": number, "phase": "work"}
        uid = bot.roadmap_load(self.root)["uid"]
        with bot.lock:
            cid, c = bot.new_check("demo", uid, number, sid)
        c.update(title="Feature", total=1, at=time.time(), result="done")
        (self.root / "app.txt").write_text("changed\n")
        return cid, c, sid, number

    def status(self, number):
        return self.bot.roadmap_find(self.bot.roadmap_load(self.root), number)["status"]

    def test_a_done_report_while_box_is_stopped_is_verified_later(self):
        bot = self.bot
        cid, c, sid, number = self.finished_work()
        self.held(bot.task_step, kill=False)
        self.assertEqual((bot.state["checks"].get(cid), c["phase"]), (c, "reported"))
        self.assertNotIn("without Git", str(c))
        self.again()
        self.assertEqual(self.status(number), "in_progress")
        bot.task_step()
        self.assertEqual((c["phase"], c["open"], self.status(number)), ("commit", ["app.txt"], "in_progress"))
        c["polled"] = 0
        self.held(lambda: bot.task_step(sid), kill=False)    # the look at Git for the commit
        self.assertEqual((bot.state["checks"].get(cid), c["phase"]), (c, "commit"))

    def test_done_of_the_tool_while_box_is_stopped_fails(self):
        bot = self.bot
        cid, c, sid, number = self.finished_work()
        del bot.state["checks"][cid]
        found = self.held(lambda: bot.tool_done(sid, "k", {"id": number, "result": "x"}), kill=False)
        self.assertIsInstance(found, (OSError, bot.RoadmapError))
        self.assertEqual(bot.state["checks"], {})

    def test_killed_during_the_check_of_done(self):
        bot = self.bot
        cid, c, sid, number = self.finished_work()
        self.held(bot.task_step)
        self.assertIs(bot.state["checks"].get(cid), c)
        self.again()
        bot.task_step()
        self.assertEqual((c["phase"], c["open"], self.status(number)), ("commit", ["app.txt"], "in_progress"))

    def test_killed_between_approve_and_the_write(self):
        bot = self.bot
        number = bot.roadmap_add(self.root, "Feature", version="1", distinct=False)["id"]
        bot.roadmap_plan(self.root, number, {"goal": "g", "steps": ["a"], "acceptance": ["b"]})
        path = self.root / ".claude/ROADMAP.json"
        before = path.read_bytes()
        digest = bot.roadmap_digest(bot.roadmap_find(bot.roadmap_load(self.root), number))
        real, child = bot.files.write, []

        def lost(*args, **kwargs):
            if child:
                return real(*args, **kwargs)
            child.append(bot.box_child)
            os.kill(child[0].pid, signal.SIGSTOP)
            killer = threading.Timer(0.2, child[0].kill)
            killer.start()
            self.addCleanup(killer.join)
            return real(*args, **kwargs)
        bot.roadmap_approve(self.root, bot.APPROVALS_FILE, number, digest)    # the tap
        with mock.patch.object(bot.files, "write", lost):
            with self.assertRaises(bot.RoadmapError):
                bot.roadmap_start(self.root, number, bot.APPROVALS_FILE)
        self.assertEqual(path.read_bytes(), before)
        self.until(lambda: bot.box_up.is_set() and bot.box_child is not child[0])
        self.assertEqual(list(path.parent.glob("*.tmp")), [])
        bot.roadmap_approve(self.root, bot.APPROVALS_FILE, number, digest)    # the same tap again
        bot.roadmap_start(self.root, number, bot.APPROVALS_FILE)
        self.assertEqual(self.status(number), "in_progress")

    def test_an_upload_whose_download_is_cut(self):
        bot = self.bot
        sid = bot.new_session("demo")

        def cut(remote, out):
            out.write(b"half")
            raise bot.TelegramError("download: cut", True)
        self.patch("download", cut)
        self.patch("api", mock.Mock(return_value={"file_path": "a.txt"}))
        with self.assertRaises(bot.TelegramError):
            bot.receive_file({"message_id": 1, "document": {"file_id": "f", "file_name": "a.txt"}}, sid)
        self.assertEqual(list(self.root.rglob("*")), [])


if __name__ == "__main__":
    unittest.main()
