"""box.py: process families and the protocol, with a small bot side of the socket."""
import array
import errno
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import select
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

ROOT = Path(__file__).resolve().parent.parent
BOX_FILE = ROOT / "bot" / "box.py"
spec = importlib.util.spec_from_file_location("box", BOX_FILE)
box = importlib.util.module_from_spec(spec)
spec.loader.exec_module(box)


def alive(pid):
    """Runs and is not only waiting to be reaped."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except OSError:
        return False


def kill_pid(pid):
    if alive(pid):
        os.kill(pid, signal.SIGKILL)


def gone(*pids, seconds=5):
    end = time.time() + seconds
    while any(map(alive, pids)) and time.time() < end:
        time.sleep(0.05)
    return not any(map(alive, pids))


# Starts (a) a child in a session of its own, (b) an orphan, (c) a child that ignores SIGTERM; then waits.
FAMILY = r"""
import os, signal, subprocess, sys, time
from pathlib import Path
box = Path(sys.argv[1])
def note(name, pid):
    (box / (name + ".tmp")).write_text(str(pid))
    (box / (name + ".tmp")).rename(box / name)
a = subprocess.Popen(["sleep", "60"], start_new_session=True)
note("a", a.pid)
if os.fork() == 0:
    os.setsid()
    if os.fork() == 0:
        note("b", os.getpid())
        os.execvp("sleep", ["sleep", "60"])
    os._exit(0)
os.wait()
c = subprocess.Popen([sys.executable, "-c",
                      "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                      "open(sys.argv[1], 'w').close(); time.sleep(60)", str(box / "deaf")])
while not (box / "deaf").exists():
    time.sleep(0.02)
note("c", c.pid)
time.sleep(60)
"""


def noted(test, folder):
    """The pids that FAMILY has written down."""
    end = time.time() + 8
    while not all((folder / n).exists() for n in "abc") and time.time() < end:
        time.sleep(0.02)
    pids = {n: int((folder / n).read_text()) for n in "abc"}
    for pid in pids.values():
        test.addCleanup(kill_pid, pid)
    return pids


def temporary(test):
    folder = Path(tempfile.mkdtemp(prefix="claudebot-box-"))
    test.addCleanup(shutil.rmtree, folder, True)
    return folder


def family_here(test, key):
    """A family that is our own child, not one of box.py."""
    folder = temporary(test)
    proc = subprocess.Popen([sys.executable, "-c", FAMILY, str(folder)], start_new_session=True,
                            env={**os.environ, "BOT_KEY": key})
    proc.key = key
    test.addCleanup(proc.wait)
    test.addCleanup(proc.kill)
    return proc, noted(test, folder)


class ProcessTests(unittest.TestCase):
    def test_processes_and_below(self):
        child = subprocess.Popen(["sleep", "30"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        table = box.processes()
        self.assertEqual(table[child.pid][0], os.getpid())
        self.assertIn(child.pid, box.below(table, os.getpid()))
        self.assertNotIn(os.getpid(), box.below(table, os.getpid()))
        loop = {1: (2, 0, 0, "S"), 2: (1, 0, 0, "S"), 3: (2, 0, 0, "S")}
        self.assertEqual(sorted(box.below(loop, 1)), [2, 3])


class FamilyTests(unittest.TestCase):
    """Stopping ends everything a run started."""

    def test_family_ends_all_others_live(self):
        other = subprocess.Popen(["sleep", "60"], env={**os.environ, "BOT_KEY": "abcd"}, start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        proc, pids = family_here(self, "abc")
        box.terminate(proc, 1, True)
        self.assertTrue(gone(*pids.values()), {n: alive(p) for n, p in pids.items()})
        self.assertIsNone(other.poll())

    def test_without_family_a_session_of_its_own_lives(self):
        proc, pids = family_here(self, "abc")
        box.terminate(proc, 1)
        self.assertTrue(alive(pids["a"]))

    def test_a_reused_pid_is_left_alone(self):
        child = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        proc = mock.Mock(pid=child.pid + 1, key=None)
        box.end_family(proc, {child.pid: box.processes()[child.pid][1] - 1})
        self.assertIsNone(child.poll())


class Run:
    """One started program as the bot sees it."""

    def __init__(self, answer, fds, feed):
        self.id, self.pid, self.born, self.count = answer["re"], answer["pid"], answer["start"], len(fds)
        files = [os.fdopen(fd, "wb" if n == 0 and feed else "rb", 0) for n, fd in enumerate(fds)]
        self.stdin = files.pop(0) if feed else None
        self.stdout = files.pop(0)
        self.stderr = files.pop(0) if files else None
        self.files = [f for f in (self.stdin, self.stdout, self.stderr) if f]

    def line(self):
        if not select.select([self.stdout], [], [], 10)[0]:
            raise AssertionError("no output")
        return self.stdout.readline()


class Peer:
    """The bot's side of the socket."""

    def __init__(self, test, env=None):
        self.test, self.number, self.early, self.runs = test, 0, [], []
        self.state = temporary(test)
        path = str(self.state / "box.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as door:
            door.bind(path)
            door.listen(1)
            door.settimeout(20)
            self.child = subprocess.Popen([sys.executable, "-I", str(BOX_FILE), path], stdin=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE, start_new_session=True,
                                          env={**os.environ, **(env or {})})
            test.addCleanup(self.close)
            self.link = door.accept()[0]
        self.link.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 2 * box.MESSAGE)
        self.link.settimeout(20)
        self.hello = self.read()[0]

    def close(self):
        """The end of the connection ends all programs; what is left is ours to kill."""
        if getattr(self, "link", None):
            self.link.close()
        try:
            self.child.wait(15)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        self.child.stderr.close()
        for run in self.runs:
            for f in run.files:
                f.close()

    def read(self):
        data, extra, flags, _ = self.link.recvmsg(box.MESSAGE + 1, socket.CMSG_SPACE(12), socket.MSG_CMSG_CLOEXEC)
        fds = array.array("i")
        for level, kind, raw in extra:
            if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                fds.frombytes(raw[:len(raw) // 4 * 4])
        self.test.assertTrue(data, "box.py closed the connection")
        self.test.assertFalse(flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC))
        return json.loads(data), list(fds)

    def wait_for(self, key, value):
        """The first message with this "re" or "id"; others stay for later."""
        for n, (message, fds) in enumerate(self.early):
            if message.get(key) == value:
                del self.early[n]
                return message, fds
        while True:
            message, fds = self.read()
            if message.get(key) == value:
                return message, fds
            self.early.append((message, fds))

    def send(self, fds=(), **message):
        socket.send_fds(self.link, [json.dumps(message).encode()], list(fds))

    def post(self, op, body=None, **fields):
        """Send a request without waiting; body: the bytes for a memory file. Returns its number."""
        self.number += 1
        fds = [] if body is None else [memory(body)]
        try:
            self.send(fds, op=op, re=self.number, **fields)
        finally:
            for fd in fds:
                os.close(fd)
        return self.number

    def answer(self, number):
        """(message, content of the memory file that came with it or None)."""
        message, fds = self.wait_for("re", number)
        data = None
        try:
            self.test.assertLessEqual(len(fds), 1)
            for fd in fds:
                self.test.assertEqual(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & box.SEALS, box.SEALS)
                data = os.pread(fd, os.fstat(fd).st_size, 0)
        finally:
            for fd in fds:
                os.close(fd)
        return message, data

    def file(self, op, body=None, **fields):
        return self.answer(self.post(op, body, **fields))

    def ask(self, op, **fields):
        self.number += 1
        self.send(op=op, re=self.number, **fields)
        return self.wait_for("re", self.number)[0]

    def request(self, args, cwd=None, temp=False, env=None, feed=False, err="out", key=None):
        self.number += 1
        self.send(op="start", id=self.number, args=args, cwd=cwd, temp=temp, env=env or {}, err=err, key=key,
                  **{"in": feed})
        return self.wait_for("re", self.number)

    def start(self, args, **fields):
        answer, fds = self.request(args, **fields)
        self.test.assertEqual(answer["op"], "started", answer)
        run = Run(answer, fds, fields.get("feed", False))
        self.runs.append(run)
        self.test.addCleanup(kill_pid, run.pid)
        return run

    def code(self, run):
        message = self.wait_for("id", run.id)[0]
        self.test.assertEqual(message["op"], "exit")
        return message["code"]

    def output(self, args, **fields):
        run = self.start(args, **fields)
        out = run.stdout.readall()
        return self.code(run), out

    def family(self, key):
        folder = temporary(self.test)
        run = self.start([sys.executable, "-c", FAMILY, str(folder)], env={"BOT_KEY": key}, key=key)
        return run, noted(self.test, folder)

    def descriptors(self):
        return len(os.listdir(f"/proc/{self.child.pid}/fd"))


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.peer = Peer(self)

    def test_hello(self):
        self.assertEqual(self.peer.hello, {"op": "hello", "version": 2})

    def test_descriptors_for_every_form_of_in_and_err(self):
        before = self.peer.descriptors()
        for feed in (False, True):
            for err, count in (("out", 1), ("null", 1), ("pipe", 2)):
                with self.subTest(feed=feed, err=err):
                    run = self.peer.start(["sh", "-c", "cat; echo E >&2"], feed=feed, err=err)
                    self.assertEqual(run.count, count + feed)
                    self.assertEqual(os.getpgid(run.pid) if alive(run.pid) else run.pid, run.pid)
                    if feed:
                        run.stdin.write(b"in\n")
                        run.stdin.close()
                    want = (b"in\n" if feed else b"") + (b"E\n" if err == "out" else b"")
                    self.assertEqual(run.stdout.readall(), want)
                    if run.stderr:
                        self.assertEqual(run.stderr.readall(), b"E\n")
                    self.assertEqual(self.peer.code(run), 0)
        self.assertEqual(self.peer.descriptors(), before)

    def test_exit_code_and_signal(self):
        self.assertEqual(self.peer.output(["sh", "-c", "exit 3"]), (3, b""))
        self.assertEqual(self.peer.output(["sh", "-c", "kill -9 $$"]), (-signal.SIGKILL, b""))

    def test_failed(self):
        before = self.peer.descriptors()
        for args, fields, name in ((["/nope/program"], {}, "/nope/program"), (["true"], {"cwd": "/nope"}, "/nope")):
            answer, fds = self.peer.request(args, temp=False, feed=True, err="pipe", **fields)
            self.assertEqual((answer["op"], answer["errno"], answer["file"], fds),
                             ("failed", errno.ENOENT, name, []))
            self.assertEqual(answer["text"], os.strerror(errno.ENOENT))
        answer = self.peer.request(["a\0b"], temp=True)[0]
        self.assertEqual((answer["op"], answer["errno"], answer["file"]), ("failed", None, None))
        self.assertIn("null byte", answer["text"])
        end = time.time() + 5    # the answer goes out before box.py closes its ends
        while self.peer.descriptors() != before and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(self.peer.descriptors(), before)

    def test_environment_is_box_py_plus_additions(self):
        peer = Peer(self, {"BOX_BASE": "base"})
        self.assertEqual(peer.output(["sh", "-c", 'echo "$BOX_BASE $ADDED"'], env={"ADDED": "new"}),
                         (0, b"base new\n"))

    def test_temporary_folder_is_made_and_removed(self):
        run = self.peer.start(["sh", "-c", "pwd; ls -A; touch file; read x"], temp=True, feed=True)
        folder = Path(run.line().decode().strip())
        self.assertTrue(folder.name.startswith("claudebot-"))
        self.assertTrue(folder.is_dir())
        run.stdin.write(b"\n")
        self.assertEqual(self.peer.code(run), 0)
        self.assertFalse(folder.exists())
        self.assertEqual(run.stdout.readall(), b"")    # it was empty

    def test_used_of_a_busy_child(self):
        busy = "import time\nwhile True: pass"
        run = self.peer.start(["sh", "-c", f'"$0" -c "$1" & wait', sys.executable, busy], key="busy",
                              env={"BOT_KEY": "busy"})
        end = time.time() + 15
        used = 0
        while used < 0.1 and time.time() < end:
            time.sleep(0.1)
            used = self.peer.ask("used", ids=[run.id, 999999])["used"].get(str(run.id), 0)
        self.assertGreaterEqual(used, 0.1)
        self.peer.ask("end", id=run.id, grace=1, family=True)

    def test_end_with_family(self):
        run, pids = self.peer.family("k1")
        self.peer.number += 1
        number = self.peer.number
        self.peer.send(op="end", re=number, id=run.id, grace=1, family=True)
        first = self.peer.read()[0]
        self.assertEqual((first["op"], first["id"]), ("exit", run.id))    # "exit" before "done"
        self.assertEqual(self.peer.wait_for("re", number)[0]["op"], "done")
        self.assertTrue(gone(run.pid, *pids.values()), {n: alive(p) for n, p in pids.items()})

    def test_end_without_family(self):
        run, pids = self.peer.family("k2")
        self.assertEqual(self.peer.ask("end", id=run.id, grace=1, family=False)["op"], "done")
        self.assertTrue(gone(run.pid))
        self.assertTrue(alive(pids["a"]))

    def test_end_after_the_exit_reaches_the_family(self):
        run = self.peer.start(["sh", "-c", "setsid sleep 60 >/dev/null 2>&1 & echo $!"], env={"BOT_KEY": "k3"},
                              key="k3")
        pid = int(run.line())
        self.addCleanup(kill_pid, pid)
        self.assertEqual(self.peer.code(run), 0)
        self.assertTrue(alive(pid))
        self.assertEqual(self.peer.ask("end", id=run.id, grace=1, family=True)["op"], "done")
        self.assertTrue(gone(pid))

    def test_signal(self):
        run = self.peer.start(["sleep", "60"])
        self.peer.send(op="signal", id=run.id, sig=int(signal.SIGUSR1))
        self.assertEqual(self.peer.code(run), -signal.SIGUSR1)

    def test_sweep_ends_a_foreign_family(self):
        proc, pids = family_here(self, "left")
        born = box.processes()[proc.pid][1]
        self.assertEqual(self.peer.ask("sweep", left=[[proc.pid, born, "left"]])["op"], "done")
        self.assertTrue(gone(proc.pid, *pids.values()), {n: alive(p) for n, p in pids.items()})

    def test_sweep_by_key_without_a_pid(self):
        proc, pids = family_here(self, "nopid")
        self.assertEqual(self.peer.ask("sweep", left=[[None, None, "nopid"]])["op"], "done")
        self.assertTrue(gone(proc.pid, *pids.values()), {n: alive(p) for n, p in pids.items()})

    def test_sweep_leaves_a_reused_pid_alone(self):
        child = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        born = box.processes()[child.pid][1]
        self.assertEqual(self.peer.ask("sweep", left=[[child.pid, born - 1, None]])["op"], "done")
        self.assertIsNone(child.poll())

    def test_broken_requests_are_answered_and_it_still_works(self):
        self.peer.send(op="unknown", re=1000, more="x")
        for data in (b"{", b"[1]", b"{}", b'"text"', b"\xff"):
            self.peer.link.send(data)
        self.assertEqual(self.peer.ask("end", id=999999)["op"], "done")
        self.assertEqual(self.peer.ask("used", ids=5)["used"], {})
        self.assertEqual(self.peer.ask("sweep", left=[[1]])["op"], "done")
        self.peer.number += 1
        self.peer.send(op="start", id=self.peer.number, args=["true"])
        self.assertEqual(self.peer.wait_for("re", self.peer.number)[0]["op"], "failed")
        run = self.peer.start(["sleep", "60"])
        self.assertEqual(self.peer.ask("end", id=run.id)["op"], "done")    # no grace: still answered
        self.peer.send(op="signal", id=run.id, sig=9999)
        self.peer.send(op="signal", id=run.id, sig=int(signal.SIGKILL))
        self.assertEqual(self.peer.code(run), -signal.SIGKILL)
        self.assertEqual(self.peer.output(["echo", "still"]), (0, b"still\n"))


def memory(data):
    fd = os.memfd_create("test", os.MFD_CLOEXEC)
    at = 0
    while at < len(data):
        at += os.write(fd, data[at:])
    return fd


def sha(data):
    return hashlib.sha256(data).hexdigest()


def old_scan(folder, skipped, limit):
    """scan() of the bot 0.32.0."""
    names, folders = [], [(folder, True)]
    seen = 0
    for here, top in folders:
        with os.scandir(here) as entries:
            for entry in entries:
                seen += 1
                if seen > limit:
                    return names
                if entry.is_dir(follow_symlinks=False):
                    if top and not entry.name.startswith(".") and entry.name not in skipped:
                        folders.append((entry.path, False))
                elif entry.is_file(follow_symlinks=False):
                    names.append(entry.name)
    return names


def old_digest(found):
    """content_digest() of the bot 0.32.0."""
    try:
        if found.is_symlink():
            return hashlib.sha1(os.readlink(found).encode("utf-8", "replace")).hexdigest()
        if not found.is_file():
            return "gone" if not found.exists() else "other"
        return hashlib.sha1(found.read_bytes()).hexdigest()
    except (OSError, ValueError):
        return "unreadable"


class FileCase(unittest.TestCase):
    """A project folder (root) and a folder outside of it that nothing may reach."""

    def setUp(self):
        self.peer = Peer(self)
        base = temporary(self)
        self.root, self.outside = base / "project", base / "outside"
        self.root.mkdir()
        self.outside.mkdir()
        (self.outside / "secret").write_bytes(b"secret")

    def ask(self, op, body=None, **fields):
        fields.setdefault("root", str(self.root))
        return self.peer.file(op, body, **fields)

    def look(self, *wanted, digest=False, **fields):
        """[(entry, content), ...]"""
        paths = [[w, 0, 1 << 20] if isinstance(w, str) else list(w) for w in wanted]
        answer, data = self.ask("look", paths=paths, digest=digest, **fields)
        self.assertEqual(answer["op"], "done", answer)
        out, at = [], 0
        for entry in answer["found"]:
            out.append((entry, (data or b"")[at:at + entry["length"]]))
            at += entry["length"]
        self.assertEqual(at, len(data or b""))
        self.assertEqual(data is None, at == 0)
        return out

    def one(self, path, **fields):
        return self.look(path, **fields)[0]

    def write(self, path, data, expect="", **fields):
        answer = self.ask("write", data, path=path, expect=expect, **fields)[0]
        self.assertEqual(answer["op"], "done", answer)
        return answer["state"]

    def refused(self, op, code, body=None, **fields):
        answer, data = self.ask(op, body, **fields)
        self.assertEqual((answer["op"], answer["errno"], data), ("failed", code, None), answer)
        self.assertIsInstance(answer["text"], str)

    def names(self, **fields):
        answer = self.ask("list", **fields)[0]
        self.assertEqual(answer["op"], "done", answer)
        return [tuple(row) for row in answer["names"]]

    def untouched(self):
        self.assertEqual([p.name for p in self.outside.iterdir()], ["secret"])
        self.assertEqual((self.outside / "secret").read_bytes(), b"secret")

    def settled(self, count):
        end = time.time() + 5    # the answer goes out before box.py closes its ends
        while self.peer.descriptors() != count and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(self.peer.descriptors(), count)


class LookTests(FileCase):
    def test_contents_of_all_sizes(self):
        for size in (0, 1, 5 * 1024 * 1024):
            data = os.urandom(size)
            (self.root / "f").write_bytes(data)
            entry, got = self.look(["f", 0, 8 * 1024 * 1024])[0]
            self.assertEqual((entry["kind"], entry["size"], entry["length"], entry["errno"]), ("file", size, size, 0))
            self.assertEqual(got, data)
            self.assertEqual(entry["mtime"], (self.root / "f").stat().st_mtime_ns)
            self.assertEqual(entry["mode"], (self.root / "f").stat().st_mode & 0o7777)

    def test_start_and_limit(self):
        (self.root / "f").write_bytes(b"0123456789")
        for start, limit, at, want in ((0, 4, 0, b"0123"), (7, 9, 7, b"789"), (10, 5, 10, b""), (-3, 9, 7, b"789"),
                                       (-30, 2, 0, b"01"), (30, 2, 0, b"01"), (0, 0, 0, b"")):
            with self.subTest(start=start, limit=limit):
                entry, got = self.look(["f", start, limit])[0]
                self.assertEqual((entry["at"], entry["size"], got), (at, 10, want))

    def test_kinds_many_paths_and_order(self):
        (self.root / "d").mkdir()
        for n in range(98):
            (self.root / f"d/{n}").write_bytes(str(n).encode())
        os.mkfifo(self.root / "pipe")
        got = self.look("d", "pipe", *[f"d/{n}" for n in range(98)])
        self.assertEqual([e["kind"] for e, _ in got[:2]], ["dir", "other"])
        self.assertEqual([data for _, data in got[2:]], [str(n).encode() for n in range(98)])
        got = self.look("", "no", "no/deeper", "d/0/under")
        self.assertEqual([e["kind"] for e, _ in got], ["dir", "", "", "blocked"])
        self.assertEqual(self.one("f", root=str(self.root / "missing"))[0]["kind"], "")

    def test_links_are_not_followed(self):
        os.symlink(self.outside / "secret", self.root / "file")
        os.symlink(self.outside, self.root / "folder")
        got = self.look("file", "folder", "folder/secret")
        self.assertEqual([(e["kind"], data) for e, data in got], [("link", b""), ("link", b""), ("blocked", b"")])

    def test_a_project_folder_that_is_a_link(self):
        (self.root / "f").write_bytes(b"x")
        os.symlink(self.root, self.outside.parent / "also")
        self.assertEqual(self.one("f", root=str(self.outside.parent / "also"))[1], b"x")

    def test_paths_that_are_refused(self):
        for path in ("..", "a/../b", "/etc/passwd", "a//b", "a/", ".", "a\0b", 5):
            with self.subTest(path=path):
                self.refused("look", errno.EINVAL, paths=[[path, 0, 10]])
                self.refused("remove", errno.EINVAL, path=path)
                self.refused("make", errno.EINVAL, path=path)
                self.refused("write", errno.EINVAL, b"x", path=path, expect="")
                self.refused("list", errno.EINVAL, path=path)
        self.refused("look", errno.EINVAL, paths=[["a", 0, 0]], root="relative")
        self.refused("look", errno.EINVAL, paths=[["a", 0, 0]] * 101)
        self.refused("look", errno.EINVAL, paths=[["a", 0, 0]] * 21, digest=True)
        self.refused("look", errno.EINVAL, paths=[["a", 0, -1]])
        for path in ("", ".."):
            self.refused("remove", errno.EINVAL, path=path)
        self.untouched()
        self.assertTrue(self.root.is_dir())

    def test_the_state_folder_is_no_root(self):
        state = self.peer.state
        (state / "inside").mkdir()
        os.symlink(state, self.root / "way")
        os.symlink(state, self.outside.parent / "also")
        for root in (state, state / "inside", state.parent, Path("/"), self.outside.parent / "also"):
            with self.subTest(root=root):
                self.refused("look", errno.EACCES, paths=[["box.sock", 0, 10]], root=str(root))
                self.refused("list", errno.EACCES, root=str(root))
                self.refused("write", errno.EACCES, b"x", root=str(root), path="new", expect="")
                self.refused("remove", errno.EACCES, root=str(root), path="inside")
                self.refused("make", errno.EACCES, root=str(root), path="new")
        self.refused("list", errno.EACCES, root=str(state / "made"), make=True)
        self.assertFalse((state / "made").exists() or (state / "new").exists())
        self.assertTrue((state / "inside").is_dir())
        self.assertEqual(self.one("way/inside")[0]["kind"], "blocked")

    def test_too_much_in_one_request(self):
        with open(self.root / "f", "wb") as f:
            f.truncate(40 * 1024 * 1024)
        self.refused("look", errno.EFBIG, paths=[["f", 0, box.FILE_MAX]] * 2)

    def test_digests_are_those_of_before(self):
        (self.root / "f").write_bytes(b"content")
        (self.root / "d").mkdir()
        os.symlink("nowhere", self.root / "l")
        os.symlink(self.outside, self.root / "way")
        os.mkfifo(self.root / "pipe")
        paths = ["f", "d", "l", "pipe", "no", "no/x", "f/x"]
        got = self.look(*paths, digest=True)
        self.assertEqual([e["digest"] for e, _ in got], [old_digest(self.root / p) for p in paths])
        self.assertEqual(self.one("way/secret", digest=True)[0]["digest"], "other")    # never followed
        with open(self.root / "huge", "wb") as f:
            f.truncate(box.BIG + 1)
        self.assertEqual(self.one("huge", digest=True)[0]["digest"],
                         f"big:{box.BIG + 1}:{(self.root / 'huge').stat().st_mtime_ns}")

    def test_a_start_is_not_delayed_by_digests(self):
        for n in range(4):
            with open(self.root / f"{n}", "wb") as f:
                f.truncate(200 * 1024 * 1024)
        numbers = [self.peer.post("look", root=str(self.root), paths=[[f"{n}", 0, 0]], digest=True)
                   for n in range(4)]
        began = time.monotonic()
        run = self.peer.start(["true"])
        self.assertLess(time.monotonic() - began, 0.2)
        self.assertLess(len([m for m, _ in self.peer.early if m.get("re") in numbers]), 4)
        self.assertEqual(self.peer.code(run), 0)
        for number in numbers:
            self.assertEqual(self.peer.answer(number)[0]["op"], "done")

    def test_no_descriptor_is_left(self):
        (self.root / "f").write_bytes(b"x")
        os.symlink("f", self.root / "l")
        before = self.peer.descriptors()
        root = str(self.root)
        for n in range(50):
            numbers = [
                self.peer.post("look", root=root, paths=[["f", 0, 9], ["l", 0, 9], ["f/x", 0, 9]]),
                self.peer.post("list", root=root, deep=True),
                self.peer.post("write", b"y", root=root, path=f"new/{n}", expect="", lock="l.lock"),
                self.peer.post("write", b"y", root=root, path="l", expect=""),
                self.peer.post("remove", b"spare", root=root, path=f"new/{n}"),
                self.peer.post("look", b"spare", root=root, paths=5),
            ]
            for number in numbers:
                self.assertIn(self.peer.answer(number)[0]["op"], ("done", "failed"))
        self.settled(before)

    def test_broken_requests_are_answered(self):
        before = self.peer.descriptors()
        for op in box.FILE_OPS:
            self.assertEqual(self.peer.file(op)[0]["op"], "failed")
        fds = [memory(b"x") for _ in range(6)]    # more than a packet may bring
        try:
            self.peer.send(fds, op="write", re=5000, root=str(self.root), path="new", expect="")
            self.peer.send(fds[:1], op="unknown", re=5001)
            self.peer.link.send(b"{")
            socket.send_fds(self.peer.link, [b"[1]"], fds[:1])
        finally:
            for fd in fds:
                os.close(fd)
        self.assertEqual(self.peer.answer(5000)[0]["op"], "failed")
        self.assertFalse((self.root / "new").exists())
        self.assertEqual(self.peer.output(["echo", "still"]), (0, b"still\n"))
        self.settled(before)


class ListTests(FileCase):
    def test_kinds_and_levels(self):
        (self.root / "d/sub").mkdir(parents=True)
        (self.root / "d/g").write_bytes(b"")
        (self.root / ".hidden").mkdir()
        (self.root / ".hidden/no").write_bytes(b"")
        (self.root / "build").mkdir()
        (self.root / "build/no").write_bytes(b"")
        os.symlink(self.outside, self.root / "folder")
        os.symlink(self.outside / "secret", self.root / "file")
        os.mkfifo(self.root / "pipe")
        top = {("d", "dir", 0), (".hidden", "dir", 0), ("build", "dir", 0), ("folder", "linked", 0),
               ("file", "link", 0), ("pipe", "other", 0)}
        self.assertEqual(set(self.names()), top)
        self.assertEqual(set(self.names(deep=True, skip=["build"])), top | {("sub", "dir", 1), ("g", "file", 1)})
        self.assertEqual(set(self.names(path="d")), {("sub", "dir", 0), ("g", "file", 0)})
        self.refused("list", errno.ENOTDIR, path="folder")
        self.refused("list", errno.ENOENT, path="no")
        self.refused("list", errno.ENOENT, root=str(self.root / "no"))

    def test_deep_is_the_scan_of_before(self):
        for n in range(20):
            (self.root / f"d{n}").mkdir()
            for i in range(29):
                (self.root / f"d{n}/f{n}-{i}").write_bytes(b"")
        (self.root / "venv").mkdir()
        (self.root / "venv/no").write_bytes(b"")
        for limit in (10, 21, 100, 500, 2000):
            with self.subTest(limit=limit):
                got = self.names(deep=True, skip=["venv"], limit=limit)
                self.assertEqual([name for name, kind, _ in got if kind == "file"],
                                 old_scan(self.root, ("venv",), limit))

    def test_limit_of_bytes(self):
        for n in range(700):
            (self.root / (f"{n:04}" + "x" * 200)).write_bytes(b"")
        got = self.names(limit=2000)
        self.assertTrue(0 < len(got) < 700)
        self.assertLessEqual(len(json.dumps(got)), box.NAMES + 2)

    def test_make_the_root(self):
        self.assertEqual(self.names(root=str(self.root / "a/b"), make=True), [])
        self.assertTrue((self.root / "a/b").is_dir())


class WriteTests(FileCase):
    def left(self):
        return [p for p in self.root.rglob("*") if p.name.endswith(".tmp")]

    def test_new_and_replaced(self):
        data = os.urandom(5 * 1024 * 1024)
        self.assertEqual(self.write("a/b/f", data), "ok")
        self.assertEqual((self.root / "a/b/f").read_bytes(), data)
        (self.root / "a/b/f").chmod(0o751)
        self.assertEqual(self.write("a/b/f", b"", sha(data), mode=0o600), "ok")
        self.assertEqual((self.root / "a/b/f").read_bytes(), b"")
        self.assertEqual((self.root / "a/b/f").stat().st_mode & 0o7777, 0o751)
        self.assertEqual(self.write("g", b"x", mode=0o640), "ok")
        self.assertEqual((self.root / "g").stat().st_mode & 0o7777, 0o640)
        self.assertEqual(self.left(), [])

    def test_umask(self):
        before = os.umask(0o027)
        try:
            self.peer = Peer(self)
        finally:
            os.umask(before)
        self.assertEqual(self.write("f", b"x"), "ok")
        self.assertEqual((self.root / "f").stat().st_mode & 0o7777, 0o640)

    def test_changed(self):
        self.assertEqual(self.write("f", b"new", sha(b"old")), "changed")    # not there
        (self.root / "f").write_bytes(b"other")
        self.assertEqual(self.write("f", b"new"), "changed")    # must not exist
        self.assertEqual(self.write("f", b"new", sha(b"old")), "changed")
        self.assertEqual((self.root / "f").read_bytes(), b"other")
        self.assertEqual(self.left(), [])

    def test_what_is_no_file_is_refused(self):
        os.symlink(self.outside / "secret", self.root / "file")
        os.symlink(self.outside, self.root / "uploads")
        os.mkfifo(self.root / "pipe")
        (self.root / "d").mkdir()
        for path, code in (("file", errno.ELOOP), ("uploads/new", errno.ENOTDIR), ("uploads/sub/new", errno.ENOTDIR),
                           ("pipe", errno.EINVAL), ("d", errno.EINVAL)):
            with self.subTest(path=path):
                self.refused("write", code, b"x", path=path, expect="")
        self.refused("write", errno.ELOOP, b"x", path="new", expect="", lock="file")
        self.refused("write", errno.EINVAL, b"x", path="new", expect="", lock="pipe")
        self.refused("write", errno.EINVAL, b"x", path="new", expect="", lock="../lock")
        self.refused("write", errno.EINVAL, path="new", expect="")    # no descriptor
        self.refused("write", errno.ENOENT, b"x", root=str(self.root / "no"), path="new", expect="")
        self.assertFalse((self.root / "new").exists())
        self.untouched()
        self.assertEqual(self.left(), [])

    def test_lock_held_by_someone_else(self):
        with open(self.root / "l.lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            began = time.monotonic()
            self.assertEqual(self.write("f", b"x", lock="l.lock"), "locked")
            self.assertGreaterEqual(time.monotonic() - began, 4.9)
            with mock.patch.object(box, "LOCK_WAIT", 0.1), mock.patch.object(box, "closed_area", "/nowhere"):
                source = memory(b"x")
                self.addCleanup(os.close, source)
                self.assertEqual(box.write(str(self.root), "f", source, "", None, "l.lock"), "locked")
        self.assertFalse((self.root / "f").exists())
        self.assertEqual(self.write("f", b"x", lock="l.lock"), "ok")
        self.assertTrue((self.root / "l.lock").exists())    # never removed

    def test_a_file_system_without_links(self):
        source = memory(b"x")
        self.addCleanup(os.close, source)
        refuse = OSError(errno.EPERM, "no links")
        with mock.patch.object(box, "closed_area", "/nowhere"), mock.patch.object(os, "link", side_effect=refuse):
            self.assertEqual(box.write(str(self.root), "f", source, "", None, None), "ok")
        self.assertEqual((self.root / "f").read_bytes(), b"x")
        self.assertEqual(self.left(), [])

    def test_make(self):
        self.assertEqual(self.ask("make", path="new")[0]["op"], "done")
        self.assertTrue((self.root / "new").is_dir())
        self.refused("make", errno.EEXIST, path="new")
        self.refused("make", errno.ENOENT, path="no/new")
        os.symlink(self.outside, self.root / "way")
        self.refused("make", errno.ENOTDIR, path="way/new")
        self.untouched()

    def test_remove(self):
        (self.root / "d/sub").mkdir(parents=True)
        (self.root / "d/sub/f").write_bytes(b"x")
        os.symlink(self.outside, self.root / "d/way")
        os.symlink(self.outside, self.root / "way")
        self.refused("remove", errno.ENOTDIR, path="way/secret")
        for path in ("way", "d/sub/f", "d", "d", "no/such"):
            self.assertEqual(self.ask("remove", path=path)[0]["op"], "done")
        self.assertEqual(list(self.root.iterdir()), [])
        self.untouched()

    def test_bot_gone_while_writing(self):
        """Everything asked for is finished, no temporary file stays."""
        body = os.urandom(3 << 20)
        for n in range(6):
            self.peer.post("write", body, root=str(self.root), path=f"big{n}", expect="")
        self.peer.link.close()
        self.assertEqual(self.peer.child.wait(20), 0)
        self.assertEqual(sorted(os.listdir(self.root)), [f"big{n}" for n in range(6)])
        self.assertTrue(all((self.root / f"big{n}").stat().st_size == len(body) for n in range(6)))


class PutTests(FileCase):
    def test_put(self):
        number = self.peer.number = self.peer.number + 1
        fd = memory(b"sound")
        try:
            self.peer.send([fd], op="start", id=number, args=["cat", "voice.oga"], temp=True, put="voice.oga",
                           env={}, err="null", key=None, **{"in": False})
        finally:
            os.close(fd)
        answer, fds = self.peer.wait_for("re", number)
        self.assertEqual(answer["op"], "started", answer)
        run = Run(answer, fds, False)
        self.peer.runs.append(run)
        self.assertEqual(run.stdout.readall(), b"sound")
        self.assertEqual(self.peer.code(run), 0)

    def test_put_that_is_refused(self):
        before = self.peer.descriptors()
        for fields, body in (({"put": "f"}, b"x"), ({"put": "f", "temp": True}, None),
                             ({"put": "../f", "temp": True}, b"x"), ({"put": "a/b", "temp": True}, b"x"),
                             ({"put": "", "temp": True}, b"x")):
            with self.subTest(fields=fields, body=body):
                self.peer.post("start", body, id=0, args=["true"], env={}, err="null", **fields)
                answer, fds = self.peer.wait_for("re", 0)
                self.assertEqual((answer["op"], fds), ("failed", []), answer)
        self.settled(before)


class EndTests(unittest.TestCase):
    """When the bot is gone, box.py ends all runs and then itself."""

    def check(self, how):
        peer = Peer(self)
        run, pids = peer.family("e1")
        plain = peer.start(["sh", "-c", "trap '' TERM; echo ready; exec sleep 60"])
        self.assertEqual(plain.line(), b"ready\n")
        temp = peer.start(["sh", "-c", "pwd; exec sleep 60"], temp=True)
        folder = Path(temp.line().decode().strip())
        began = time.monotonic()
        how(peer)
        self.assertEqual(peer.child.wait(15), 0)
        self.assertLess(time.monotonic() - began, 12)
        self.assertTrue(gone(run.pid, plain.pid, temp.pid, *pids.values(), seconds=2),
                        {n: alive(p) for n, p in pids.items()})
        self.assertFalse(folder.exists())
        self.assertEqual(peer.child.stderr.read(), b"")

    def test_end_of_the_connection(self):
        self.check(lambda peer: peer.link.shutdown(socket.SHUT_RDWR))

    def test_sigterm(self):
        self.check(lambda peer: peer.child.send_signal(signal.SIGTERM))


INNER = """import importlib.util, sys
spec = importlib.util.spec_from_file_location("box", sys.argv[1])
box = importlib.util.module_from_spec(spec)
spec.loader.exec_module(box)
box.DIAL, box.LATER, box.LATER_FIRST, box.LATER_EVERY = 0.1, sys.argv[3], 0.05, 0.1
sys.exit(box.main(sys.argv[2]))
"""


class ContainerTests(unittest.TestCase):
    """box.py with CLAUDEBOT_CONTAINER=1."""

    def setUp(self):
        self.folder = temporary(self)
        self.path = str(self.folder / "box.sock")
        self.calls = self.folder / "calls"
        self.later = self.folder / "git-later"

    def script(self, code=0):
        self.later.write_text(f"#!/bin/sh\necho \"$@\" >> '{self.calls}'\necho noise\nexit {code}\n")
        self.later.chmod(0o755)

    def start(self, inside=True):
        env = dict(os.environ, CLAUDEBOT_CONTAINER="1" if inside else "")
        child = subprocess.Popen([sys.executable, "-I", "-c", INNER, str(BOX_FILE), self.path, str(self.later)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        return child

    def door(self):
        door = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(door.close)
        door.bind(self.path)
        door.listen(1)
        door.settimeout(20)
        return door

    def wait_calls(self, count):
        for _ in range(1000):
            if self.calls.exists() and len(self.calls.read_text().splitlines()) >= count:
                return self.calls.read_text().splitlines()
            time.sleep(0.02)
        self.fail("git-later was not called")

    def test_dials_without_end_and_connects(self):
        child = self.start()
        time.sleep(1.2)    # long after DIAL
        self.assertIsNone(child.poll())
        link = self.door().accept()[0]
        with link:
            link.settimeout(20)
            self.assertEqual(json.loads(link.recv(1000)), {"op": "hello", "version": 2})
        self.assertEqual(child.wait(15), 0)

    def test_sigterm_while_dialling(self):
        self.script()
        child = self.start()
        self.wait_calls(1)    # the handler is set before this thread starts
        child.send_signal(signal.SIGTERM)
        self.assertEqual(child.wait(10), 0)

    def test_git_later_again_and_again_even_if_it_fails(self):
        self.script(1)
        child = self.start()
        self.assertEqual(self.wait_calls(3)[:3], ["run"] * 3)
        child.send_signal(signal.SIGTERM)
        out, err = child.communicate(timeout=10)
        self.assertEqual((child.returncode, out, err), (0, b"", b""))

    def test_git_later_that_cannot_start_is_only_logged(self):
        self.later.write_text("#!/nowhere\n")
        self.later.chmod(0o755)
        child = self.start()
        self.assertEqual(child.stderr.readline(), b"box: git-later: FileNotFoundError\n")
        self.assertEqual(child.stderr.readline(), b"box: git-later: FileNotFoundError\n")
        self.assertIsNone(child.poll())

    def test_without_the_variable(self):
        self.script()
        child = self.start(inside=False)
        self.assertEqual(child.wait(10), 1)
        door = self.door()
        child = self.start(inside=False)
        with door.accept()[0]:
            time.sleep(0.5)
            self.assertFalse(self.calls.exists())
        self.assertEqual(child.wait(15), 0)


class CommandTests(unittest.TestCase):
    def test_no_listener_gives_up(self):
        path = str(temporary(self) / "box.sock")
        with mock.patch.object(box, "DIAL", 0.1):
            self.assertEqual(box.main(path), 1)

    def test_wrong_arguments(self):
        for args in ([], ["a", "b"]):
            done = subprocess.run([sys.executable, "-I", str(BOX_FILE), *args], capture_output=True, timeout=20)
            self.assertEqual((done.returncode, done.stderr), (2, b"usage: box.py SOCKET\n"))

    def test_has_the_container_line(self):
        """claudebot-container starts only programs with it."""
        script = (ROOT / "system" / "claudebot-container").read_text()
        pattern = re.search(r're\.search\(r"([^"]*CONTAINER[^"]*)", [^\n]*re\.M\)', script)[1]
        self.assertIsNotNone(re.search(pattern, BOX_FILE.read_text(), re.M))


if __name__ == "__main__":
    unittest.main()
