"""The container wrapper, run without root and without Docker: a fake Docker and a fake
firewall are scripts, the file system is a temporary folder."""
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True


def load(name):
    path = os.path.join(ROOT, "system", name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


cc = load("claudebot-container")

FAKE_DOCKER = r'''#!%s -I
import json, os, select, signal, socket, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ARGS = sys.argv[1:]


def has(name):
    return os.path.exists(os.path.join(HERE, name))


def show(name):
    if not has(name):
        sys.exit(1)
    print(open(os.path.join(HERE, name)).read())
    sys.exit(0)


def note(name, text):
    with open(os.path.join(HERE, name), "a") as f:
        f.write(text + "\n")


note("calls", json.dumps(ARGS))
if ARGS[0] == "info":
    show("info")
if ARGS[:2] == ["image", "inspect"]:
    sys.exit(1 if has("noimage") else 0)
if ARGS[:2] == ["network", "inspect"]:
    show("network")
if ARGS[:2] == ["container", "inspect"]:
    if "--format" in ARGS:
        print("false" if has("notrunning") else "true")
        sys.exit(0)
    show("container")
if ARGS[0] == "stop":
    note("stopped", "x")
if ARGS[0] not in ("run", "start"):
    sys.exit(0)
note("env", json.dumps(dict(os.environ)))
ready = select.select([0], [], [], 0.3)[0]
note("stdin", "eof" if ready and not os.read(0, 1) else "open")
if has("notify"):
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        for data in json.load(open(os.path.join(HERE, "notify"))):
            sock.sendto(data.encode(), os.path.join(HERE, "root/run/claudebot/notify/bot.sock"))
if has("term"):
    os.kill(os.getppid(), signal.SIGTERM)
if has("exit"):
    sys.exit(0)
end = time.monotonic() + 30
while not has("stopped") and time.monotonic() < end:
    time.sleep(0.02)
'''

FAKE_FIREWALL = r'''#!%s -I
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "checks"), "a") as f:
    f.write("x")
count = len(open(os.path.join(HERE, "checks")).read())
plan = os.path.join(HERE, "firewall")
failing = open(plan).read().split() if os.path.exists(plan) else []
sys.exit(1 if str(count) in failing else 0)
'''

VALUE = "value-that-stays-private"
INFO = {"SecurityOptions": ["name=seccomp,profile=builtin", "name=userns"]}
FACTS = {"uid": 990, "gid": 991, "kb_uid": 992, "kb_gid": 993, "claude_uid": 232073, "claude_gid": 232073,
         "zone": "Europe/Berlin", "config": ["ALLOWED_USER", "MAX_PARALLEL"], "present": set(cc.OPTIONAL)}


def bind(source, target=None, readonly=False):
    return ["--mount", "type=bind,src=%s,dst=%s%s" % (source, target or source, ",readonly" if readonly else "")]


def env(*pairs):
    return [word for pair in pairs for word in ("--env", pair)]


def common(name):
    return ["--name", "claudebot-" + name, "--hostname", "claudebot-" + name, "--pull", "never", "--init",
            "--restart", "no", "--log-driver", "none", "--stop-timeout", "20", "--cgroupns", "private",
            "--ipc", "private", "--ulimit", "core=0", "--cap-drop", "ALL"]


def closed(size, user):
    return ["--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=%s,mode=1777" % size,
            "--security-opt", "no-new-privileges", "--userns", "host", "--user", user]


def limits(memory, cpus, pids):
    return ["--memory", memory, "--memory-swap", memory, "--cpus", cpus, "--pids-limit", pids]


def network(name):
    return ["--network", "claudebot-" + name, "--dns", "9.9.9.9", "--dns", "1.1.1.1"]


def ro(*paths):
    return [word for path in paths for word in bind(path, readonly=True)]


EXPECTED = {
    "kb": common("kb") + ["--rm", "--interactive"] + closed("16m", "992:993") + ["--network", "none"]
    + limits("256m", "0.5", "64") + bind("/var/lib/claudebot-kb") + bind("/run/claudebot/admin")
    + bind("/run/claudebot/kb") + ro("/opt/claudebot") + env("HOME=/tmp", "LANG=C.UTF-8", "TZ=Europe/Berlin")
    + ["claudebot-base:1", "/usr/bin/python3", "-I", "/opt/claudebot/current/kb.py", "--serve", "--dir",
       "/var/lib/claudebot-kb", "--admin-dir", "/run/claudebot/admin", "--tools-dir", "/run/claudebot/kb"],
    "bot": common("bot") + ["--rm"] + closed("128m", "990:991") + network("bot") + limits("512m", "1", "256")
    + bind("/var/lib/claudebot") + bind("/run/claudebot/bot")
    + ro("/opt/claudebot", "/var/lib/claudebot-update", "/usr/local/bin/claudebot-update", "/run/claudebot/secret",
         "/run/claudebot/notify", "/run/claudebot/admin", "/run/claudebot/gate", "/etc/git-policy")
    + env("HOME=/home/claudebot", "LANG=C.UTF-8", "PATH=/usr/local/bin:/usr/bin:/bin", "TZ=Europe/Berlin",
          "GIT_TERMINAL_PROMPT=0", "STATE_DIRECTORY=/var/lib/claudebot",
          "CREDENTIALS_DIRECTORY=/run/claudebot/secret", "NOTIFY_SOCKET=/run/claudebot/notify/bot.sock",
          "TERMBOT_SOCKET=/run/claudebot/gate/termbot-approval.sock", "UPDATE_SOCKET_DIR=/run/claudebot/gate",
          "CLAUDEBOT_CONTAINER=1", "ALLOWED_USER", "MAX_PARALLEL")
    + ["claudebot-base:1", "/usr/bin/python3", "-uI", "/opt/claudebot/current/bot.py"],
    "claude": common("claude")
    + [w for c in "CHOWN DAC_OVERRIDE FOWNER FSETID SETUID SETGID SETFCAP SETPCAP KILL AUDIT_WRITE".split()
       for w in ("--cap-add", c)]
    + ["--user", "1001:1001", "--workdir", "/home/claudebot"] + network("claude")
    + limits("5000m", "3.5", "2048") + ["--shm-size", "256m"]
    + bind("/var/lib/claudebot-home", "/home/claudebot")
    + ro("/opt/claudebot", "/run/claudebot/bot", "/run/claudebot/kb", "/etc/claude-code", "/etc/git-policy",
         "/etc/gitconfig", "/usr/local/bin/git")
    + env("HOME=/home/claudebot", "LANG=C.UTF-8", "TZ=Europe/Berlin",
          "PATH=/usr/local/bin:/home/claudebot/.local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin",
          "CLAUDEBOT_CONTAINER=1")
    + ["claudebot-work:1", "/usr/bin/python3", "-uI", "/opt/claudebot/current/box.py",
       "/run/claudebot/bot/box.sock"],
}


def split(words):
    """The arguments without the digest label, and the digest."""
    at = words.index("--label")
    return words[:at] + words[at + 2:], words[at + 1]


def mounts(words):
    found = {}
    for word in words:
        if word.startswith("type="):
            parts = word.split(",")
            found[parts[1][4:]] = (parts[2][4:], "readonly" in parts)
    return found


def option(words, name):
    return [words[i + 1] for i, word in enumerate(words) if word == name]


class ArgumentTest(unittest.TestCase):
    def test_exact_arguments(self):
        for name, expected in EXPECTED.items():
            words, label = split(cc.arguments(name, FACTS))
            self.assertEqual(words, expected, name)
            self.assertRegex(label, r"^claudebot\.args=[0-9a-f]{64}$")

    def test_digest_follows_the_arguments(self):
        first = split(cc.arguments("claude", FACTS))[1]
        self.assertEqual(split(cc.arguments("claude", FACTS))[1], first)
        other = dict(FACTS, zone="Etc/UTC")
        self.assertNotEqual(split(cc.arguments("claude", other))[1], first)

    def test_optional_paths_may_be_absent(self):
        facts = dict(FACTS, present=set())
        for name in cc.NAMES:
            self.assertFalse(set(mounts(cc.arguments(name, facts))) & set(cc.OPTIONAL))

    def test_nothing_that_opens_the_container(self):
        for name in cc.NAMES:
            words = cc.arguments(name, FACTS)
            text = " ".join(words)
            for bad in ("--privileged", "docker.sock", "--publish", "--device", "--pid ", "--pid=",
                        "--network host", "seccomp=", "apparmor=", "--volume"):
                self.assertNotIn(bad, text, name)
            self.assertNotIn("-p", words)
            self.assertNotIn("-v", words)
            self.assertEqual(option(words, "--restart"), ["no"])
            self.assertEqual(option(words, "--cap-drop"), ["ALL"])
            self.assertEqual(bool(option(words, "--cap-add")), name == "claude")
            self.assertEqual(option(words, "--pull"), ["never"])
            for limit in ("--memory", "--cpus", "--pids-limit"):
                self.assertEqual(len(option(words, limit)), 1, limit)
            self.assertEqual(option(words, "--memory"), option(words, "--memory-swap"))
        self.assertEqual(option(cc.arguments("kb", FACTS), "--network"), ["none"])

    def test_mounts(self):
        allowed = {"/var/lib/claudebot", "/var/lib/claudebot-kb", "/var/lib/claudebot-home", "/var/lib/claudebot-update",
                   "/usr/local/bin/claudebot-update", "/opt/claudebot", "/run/claudebot/bot", "/run/claudebot/kb",
                   "/run/claudebot/admin", "/run/claudebot/secret", "/run/claudebot/notify",
                   "/run/claudebot/gate", *cc.OPTIONAL}
        writable = {"kb": {"/var/lib/claudebot-kb", "/run/claudebot/admin", "/run/claudebot/kb"},
                    "bot": {"/var/lib/claudebot", "/run/claudebot/bot"}, "claude": {"/var/lib/claudebot-home"}}
        for name in cc.NAMES:
            found = mounts(cc.arguments(name, FACTS))
            self.assertLessEqual(set(found), allowed)
            self.assertEqual({s for s, (_, r) in found.items() if not r}, writable[name])
            for source, (target, _) in found.items():
                self.assertEqual(target, "/home/claudebot" if source.endswith("-home") else source)
        claude = set(mounts(cc.arguments("claude", FACTS)))
        self.assertFalse(claude & {"/run/claudebot/secret", "/run/claudebot/notify", "/run/claudebot/admin",
                                   "/var/lib/claudebot"})

    def test_no_config_value_in_any_argument(self):
        values = cc.config_env("ALLOWED_USER=%s\nMAX_PARALLEL=%s\n" % (VALUE, VALUE))
        facts = dict(FACTS, config=sorted(values))
        for name in cc.NAMES:
            self.assertNotIn(VALUE, " ".join(cc.arguments(name, facts)))


class PureTest(unittest.TestCase):
    def test_config_env(self):
        text = ('# comment\n\n; other\nA=1\nB="two words"\n C = \'x\' \nD="open\nE=""x""\nnot a line\n'
                "export F=1\n-G=1\n")
        self.assertEqual(cc.config_env(text), {"A": "1", "B": "two words", "C": "x", "D": '"open', "E": '"x"'})

    def test_reserved_names(self):
        names = [*cc.RESERVED, "DOCKER_HOST", "LD_PRELOAD", "PYTHONPATH"]
        self.assertEqual(cc.config_env("".join("%s=1\n" % n for n in names) + "OK=1\n"), {"OK": "1"})

    def test_remap_base(self):
        self.assertEqual(cc.remap_base("a:100000:65536\ndockremap:231072:65536\ndockremap:400000:65536\n"), 231072)
        for text in ("", "a:100000:65536\n", "dockremap:231072:1000\n", "dockremap:x:65536\n",
                     "dockremap:0:65536\n", "dockremap:231072:10\ndockremap:400000:65536\n"):
            with self.assertRaises(cc.Refused):
                cc.remap_base(text)

    def test_zone(self):
        self.assertEqual(cc.zone("/usr/share/zoneinfo/Europe/Berlin"), "Europe/Berlin")
        self.assertEqual(cc.zone("../usr/share/zoneinfo/Etc/GMT+1"), "Etc/GMT+1")
        for link in (None, "", "/etc/other", "zoneinfo/", "zoneinfo/../x", "zoneinfo/a b", "zoneinfo/" + "a" * 65):
            self.assertIsNone(cc.zone(link))

    def test_relay(self):
        self.assertEqual(cc.relay(b"READY=1"), b"READY=1")
        good = b"READY=1\nSTATUS=polling busy=12"
        self.assertEqual(cc.relay(good), good)
        self.assertEqual(cc.relay(b"STATUS=starting"), b"STATUS=starting")
        self.assertEqual(cc.relay(b"MAINPID=1\nREADY=1\nSTATUS=owned\nSTOPPING=1"), b"READY=1")
        for data in (b"", b"MAINPID=1", b"STATUS=polling busy=1000", b"READY=1 ", b"STATUS=polling\r",
                     b"READY=1\n" + b"x" * 4096):
            self.assertIsNone(cc.relay(data))

    def inspected(self, name):
        bridge, subnet = cc.NETWORKS[name]
        return {"Driver": "bridge", "IPAM": {"Config": [{"Subnet": subnet}]}, "EnableIPv6": False,
                "Internal": False, "Options": {cc.BRIDGE_NAME: bridge}}

    def test_network(self):
        self.assertEqual(cc.network_arguments("claude"), [
            "--driver", "bridge", "--subnet", "10.213.71.16/28",
            "--opt", "com.docker.network.bridge.name=cb-claude",
            "--opt", "com.docker.network.bridge.enable_icc=false", "--label", "claudebot=1", "claudebot-claude"])
        for name in ("bot", "claude"):
            self.assertIsNone(cc.network_problem(self.inspected(name), name))
        changes = ({"Driver": "macvlan"}, {"IPAM": {"Config": [{"Subnet": "192.0.2.0/28"}]}},
                   {"IPAM": {"Config": []}}, {"Options": {cc.BRIDGE_NAME: "br0"}}, {"Options": None},
                   {"EnableIPv6": True}, {"Internal": True})
        for change in changes:
            self.assertIsNotNone(cc.network_problem(dict(self.inspected("bot"), **change), "bot"), change)
        self.assertIsNotNone(cc.network_problem(None, "bot"))

    def test_command_line(self):
        for argv in ([], ["args"], ["args", "x"], ["start", "bot"], ["run", "bot", "x"]):
            with mock.patch("sys.stderr"):
                self.assertEqual(cc.main(argv), 2)
        with mock.patch("sys.stderr"), mock.patch.object(cc.os, "geteuid", lambda: 1000):
            self.assertEqual(cc.main(["run", "kb"]), 1)


class RunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.root = os.path.join(self.tmp, "root")
        self.chowns, self.owners, self.sent, self.now = [], {}, [], 0.0
        for name, text in (("docker", FAKE_DOCKER), ("firewall", FAKE_FIREWALL)):
            self.fake(name, text % sys.executable)
            os.chmod(os.path.join(self.tmp, name), 0o755)
        self.fake("info", json.dumps(INFO))
        self.put("etc/passwd", "claudebot:x:990:991::/home/claudebot:/bin/bash\n"
                               "claudebot-kb:x:992:993::/nonexistent:/bin/false\n")
        self.put("etc/subuid", "dockremap:231072:65536\n")
        self.put("etc/subgid", "dockremap:231072:65536\n")
        self.put("etc/claudebot/config.env", "ALLOWED_USER='%s'\nLD_PRELOAD=x\n" % VALUE)
        self.put("etc/claudebot/token", "the-token\n")
        self.put("sys/fs/cgroup/cgroup.controllers", "cpu memory pids\n")
        os.symlink("/usr/share/zoneinfo/Europe/Berlin", os.path.join(self.root, "etc/localtime"))
        for name in ("bot.py", "box.py", "kb.py"):
            self.put("opt/claudebot/current/" + name, "import os\nCONTAINER = 1\n")
        os.mkdir(os.path.join(self.root, "run"))
        for folder, uid in (("claudebot", 990), ("claudebot-kb", 992), ("claudebot-home", 232073)):
            path = os.path.join(self.root, "var/lib", folder)
            os.makedirs(path)
            self.owners[os.lstat(path).st_ino] = uid
        patcher = mock.patch.object(cc, "owner_of", lambda info: self.owners.get(info.st_ino, -1))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("sys.stderr")
        self.stderr = patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, path, text):
        path = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def fake(self, name, text=""):
        with open(os.path.join(self.tmp, name), "w") as f:
            f.write(text)

    def lines(self, name):
        try:
            with open(os.path.join(self.tmp, name)) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def calls(self, *start):
        found = [json.loads(line) for line in self.lines("calls")]
        return [c for c in found if c[:len(start)] == list(start)]

    def started(self):
        return self.calls("run") + self.calls("start")

    def sleep(self, seconds):
        self.now += seconds
        time.sleep(0.02)

    def run_it(self, name, **options):
        options.setdefault("notify", self.sent.append)
        chown = lambda path, uid, gid: self.chowns.append((os.path.relpath(path, self.root), uid, gid))
        return cc.Container(name, docker=(os.path.join(self.tmp, "docker"),),
                            firewall=(os.path.join(self.tmp, "firewall"),), root=self.root, chown=chown,
                            clock=lambda: self.now, sleep=self.sleep, **options).run()

    def refused(self, name, reason):
        with self.assertRaisesRegex(cc.Refused, reason):
            self.run_it(name)
        self.assertEqual(self.started(), [])
        self.assertEqual(self.calls("network", "create"), [])

    def mode(self, path):
        return stat.S_IMODE(os.lstat(os.path.join(self.root, path)).st_mode)

    # ----- refusals

    def test_users_missing(self):
        self.put("etc/passwd", "claudebot:x:990:991::/h:/bin/sh\n")
        self.refused("kb", "users")

    def test_no_dockremap_range(self):
        for name in ("subuid", "subgid"):
            self.put("etc/" + name, "other:231072:65536\n")
            self.refused("kb", "dockremap")
            self.put("etc/" + name, "dockremap:231072:65536\n")

    def test_unknown_time_zone(self):
        os.unlink(os.path.join(self.root, "etc/localtime"))
        self.refused("kb", "time zone")

    def test_docker_not_answering(self):
        os.unlink(os.path.join(self.tmp, "info"))
        self.refused("kb", "does not answer")
        self.fake("info", "not json")
        self.refused("kb", "does not answer")

    def test_docker_security(self):
        for options in ([INFO["SecurityOptions"][0]], ["name=userns"],
                        ["name=userns", "name=seccomp,profile=unconfined"]):
            self.fake("info", json.dumps({"SecurityOptions": options}))
            self.refused("kb", "seccomp")

    def test_image_missing(self):
        self.fake("noimage")
        self.refused("claude", "claudebot-work:1")

    def test_program_without_the_line(self):
        for text in ("CONTAINER = 0\n", "# CONTAINER = 1\n", "    CONTAINER = 1\n"):
            self.put("opt/claudebot/current/box.py", text)
            self.refused("claude", "cannot run in a container")
        os.unlink(os.path.join(self.root, "opt/claudebot/current/box.py"))
        self.refused("claude", "cannot run in a container")

    def test_todays_programs_are_refused(self):
        for name, program in (("bot", "bot.py"), ("kb", "kb.py")):
            shutil.copy(os.path.join(ROOT, "bot", program),
                        os.path.join(self.root, "opt/claudebot/current", program))
            self.refused(name, "cannot run in a container")

    def test_firewall(self):
        self.fake("firewall", "#!/bin/sh\nexit 1\n")
        for name in ("bot", "claude"):
            self.refused(name, "firewall")

    def test_data_folders(self):
        path = os.path.join(self.root, "var/lib/claudebot-kb")
        self.owners[os.lstat(path).st_ino] = 990
        self.refused("kb", "wrong owner")
        os.rmdir(path)
        self.refused("kb", "missing")
        os.symlink(self.tmp, path)
        self.refused("kb", "not a folder")

    def test_token_missing(self):
        os.unlink(os.path.join(self.root, "etc/claudebot/token"))
        self.refused("bot", "token")

    def test_memory_control_missing_only_warns(self):
        self.put("sys/fs/cgroup/cgroup.controllers", "cpu pids\n")
        self.fake("exit")
        self.assertEqual(self.run_it("kb"), 1)
        self.assertEqual(len(self.started()), 1)
        self.assertIn("memory", "".join(str(c.args[0]) for c in self.stderr.write.call_args_list))

    # ----- the start

    def test_folders_and_modes(self):
        self.fake("exit")
        self.run_it("kb")
        claude = 232073
        expected = {"run/claudebot": (0, 0, 0o711), "run/claudebot/secret": (0, 991, 0o750),
                    "run/claudebot/notify": (0, 991, 0o750), "run/claudebot/gate": (0, 0, 0o755),
                    "run/claudebot/bot": (990, claude, 0o2750), "run/claudebot/admin": (992, 991, 0o2750),
                    "run/claudebot/kb": (992, claude, 0o2750)}
        self.assertEqual({p: (u, g, self.mode(p)) for p, u, g in self.chowns}, expected)
        os.chmod(os.path.join(self.root, "run/claudebot/kb"), 0o777)
        self.run_it("kb")
        self.assertEqual(self.mode("run/claudebot/kb"), 0o2750)

    def test_token_and_config(self):
        self.fake("exit")
        self.run_it("bot")
        with open(os.path.join(self.root, "run/claudebot/secret/token")) as f:
            self.assertEqual(f.read(), "the-token\n")
        self.assertEqual(self.mode("run/claudebot/secret/token"), 0o440)
        self.assertIn(("run/claudebot/secret/token.new", 0, 991), self.chowns)
        self.assertIn(("run/claudebot/notify/bot.sock", 990, 991), self.chowns)
        self.assertEqual(self.mode("run/claudebot/notify/bot.sock"), 0o600)
        environment = json.loads(self.lines("env")[0])
        self.assertEqual(environment["ALLOWED_USER"], VALUE)
        self.assertNotIn("LD_PRELOAD", environment)
        self.assertEqual(environment["HOME"], "/nonexistent")
        self.assertNotIn(VALUE, "".join(self.lines("calls")))
        self.assertEqual(self.lines("stdin"), ["eof"])
        self.assertEqual(self.calls("rm", "--force", "claudebot-bot")[0][-1], "claudebot-bot")
        self.assertEqual(self.calls("network", "create")[0][2:], cc.network_arguments("bot"))

    def test_notify_reaches_systemd(self):
        address = os.path.join(self.tmp, "systemd")
        self.fake("notify", json.dumps(["MAINPID=1", "STATUS=polling busy=0", "READY=1"]))
        self.fake("exit")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as systemd:
            systemd.bind(address)
            systemd.settimeout(5)
            with mock.patch.dict(os.environ, NOTIFY_SOCKET=address):
                self.assertEqual(self.run_it("bot", notify=cc.notify_systemd), 1)
            self.assertEqual([systemd.recv(100), systemd.recv(100)], [b"STATUS=polling busy=0", b"READY=1"])
            systemd.setblocking(False)
            with self.assertRaises(BlockingIOError):
                systemd.recv(100)

    def test_kb_gets_an_open_stdin(self):
        self.fake("term")
        self.assertEqual(self.run_it("kb"), 0)
        self.assertEqual(self.lines("stdin"), ["open"])
        self.assertNotIn("ALLOWED_USER", json.loads(self.lines("env")[0]))
        self.assertEqual(self.lines("checks"), [])
        self.assertEqual(self.calls("network"), [])

    def test_ready_once_running(self):
        def sleep(seconds):
            if self.sent:
                os.kill(os.getpid(), signal.SIGTERM)
            self.sleep(seconds)

        self.assertEqual(cc.Container(
            "claude", docker=(os.path.join(self.tmp, "docker"),), firewall=(os.path.join(self.tmp, "firewall"),),
            root=self.root, chown=lambda *_: None, notify=self.sent.append, sleep=sleep).run(), 0)
        self.assertEqual(self.sent, [b"READY=1"])

    def test_never_running_gives_up(self):
        self.fake("notrunning")
        patcher = mock.patch.object(cc, "START_LIMIT", 5)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(self.run_it("kb"), 1)
        self.assertEqual(self.sent, [])
        self.assertTrue(self.calls("stop", "-t", "20", "claudebot-kb"))

    def test_sigterm_stops(self):
        for name in ("bot", "claude"):
            self.fake("term")
            before = signal.getsignal(signal.SIGTERM)
            self.assertEqual(self.run_it(name), 0)
            self.assertIn(["stop", "-t", "20", "claudebot-" + name], self.calls("stop"))
            self.assertIs(signal.getsignal(signal.SIGTERM), before)
            os.unlink(os.path.join(self.tmp, "stopped"))

    def test_ended_child(self):
        self.fake("exit")
        for name in cc.NAMES:
            self.assertEqual(self.run_it(name), 1, name)

    def test_two_failed_checks_stop_it(self):
        with mock.patch.object(cc.Container, "firewall_ok", side_effect=[True, False, False]) as check:
            self.assertEqual(self.run_it("claude"), 1)
        self.assertEqual(check.call_count, 3)
        self.assertGreaterEqual(self.now, 120)
        self.assertTrue(self.calls("stop", "-t", "20", "claudebot-claude"))

    def test_one_failed_check_is_forgiven(self):
        answers = iter([True, False, True, False, False])
        with mock.patch.object(cc.Container, "firewall_ok", lambda self: next(answers)):
            self.assertEqual(self.run_it("claude"), 1)
        self.assertGreaterEqual(self.now, 240)

    def test_claude_kept_or_made_new(self):
        self.fake("exit")
        self.run_it("claude")
        words = self.calls("run")[0][1:]
        self.assertNotIn("--rm", words)
        label = split(words)[1].partition("=")[2]
        self.fake("container", json.dumps([{"Config": {"Labels": {"claudebot.args": label}}}]))
        os.unlink(os.path.join(self.tmp, "calls"))
        self.run_it("claude")
        self.assertEqual(self.started(), [["start", "--attach", "claudebot-claude"]])
        self.assertEqual(self.calls("rm"), [])
        self.fake("container", json.dumps([{"Config": {"Labels": {"claudebot.args": "old"}}}]))
        os.unlink(os.path.join(self.tmp, "calls"))
        self.run_it("claude")
        self.assertEqual(self.calls("rm"), [["rm", "--force", "claudebot-claude"]])
        self.assertEqual(self.calls("run")[0][1:], words)

    def test_existing_network(self):
        self.fake("exit")
        self.fake("network", json.dumps([{"Driver": "host"}]))
        self.refused("bot", "wrong driver")
        self.fake("network", json.dumps([{
            "Driver": "bridge", "IPAM": {"Config": [{"Subnet": "10.213.71.0/28"}]}, "EnableIPv6": False,
            "Internal": False, "Options": {cc.BRIDGE_NAME: "cb-bot"}}]))
        self.run_it("bot")
        self.assertEqual(self.calls("network", "create"), [])
        self.assertEqual(len(self.started()), 1)

    def test_stop_command(self):
        for name in cc.NAMES:
            cc.Container(name, docker=(os.path.join(self.tmp, "docker"),), root=self.root).stop()
        self.assertEqual(self.calls("rm"), [["rm", "--force", "claudebot-bot"], ["rm", "--force", "claudebot-kb"]])
        self.assertEqual(len(self.calls("stop")), 3)


class FilesTest(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="ascii") as f:
            return f.read()

    def test_dockerfiles(self):
        bases = []
        for name in ("base", "work"):
            text = self.read("docker", name, "Dockerfile")
            found = [line.split() for line in text.splitlines() if line.startswith("FROM")]
            self.assertEqual(len(found), 1)
            self.assertRegex(found[0][1], r"^debian:trixie-slim@sha256:[0-9a-f]{64}$")
            bases.append(found[0][1])
            for word in ("ENTRYPOINT", "CMD", "ADD", "COPY", "EXPOSE", "VOLUME"):
                self.assertIsNone(re.search(r"^\s*%s\b" % word, text, re.M), word)
            self.assertNotIn("# syntax=", text)
            self.assertIsNone(re.search(r"(curl|wget)[^\n]*\|\s*(ba)?sh\b", text))
            self.assertIn("LABEL claudebot.image=1", text)
        self.assertEqual(bases[0], bases[1])
        work = self.read("docker", "work", "Dockerfile")
        self.assertIn("useradd --uid %d --gid %d " % (cc.CLAUDE_UID, cc.CLAUDE_GID), work)
        self.assertIn("USER %d:%d\n" % (cc.CLAUDE_UID, cc.CLAUDE_GID), work)
        self.assertIn("visudo -cf", work)

    def test_units(self):
        for unit, name in (("claudebot-kb", "kb"), ("claudebot-claude", "claude"),
                           ("claudebot-container-bot", "bot")):
            text = self.read("system", unit + ".service")
            self.assertIn("ExecStart=/usr/local/bin/claudebot-container run %s\n" % name, text)
            self.assertIn("ExecStopPost=/usr/local/bin/claudebot-container stop %s\n" % name, text)
            self.assertEqual("Requires=claudebot-firewall.service\n" in text, name != "kb")
            self.assertEqual("PartOf=claudebot.service\n" in text, name != "bot")
            self.assertNotIn("Requires=docker", text)

    def test_constants_are_equal_everywhere(self):
        setup, firewall = load("claudebot-setup"), load("claudebot-firewall")
        bridges = tuple(bridge for bridge, _ in cc.NETWORKS.values())
        subnets = tuple(subnet for _, subnet in cc.NETWORKS.values())
        self.assertEqual(firewall.BRIDGES, bridges)
        self.assertEqual(setup.BRIDGES, bridges)
        self.assertEqual(setup.SUBNETS, subnets)


if __name__ == "__main__":
    unittest.main()
