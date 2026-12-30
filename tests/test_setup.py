"""The setup script and the words of install.sh, run without root on temporary folders."""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True


def load(name, file):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(ROOT, "system", file))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


setup = load("setup_script", "claudebot-setup")
WORD = setup.WORD
LINE = "console=tty1 root=PARTUUID=abc rootwait"


def mounted(_):
    return True


class WordTest(unittest.TestCase):
    def test_added(self):
        self.assertEqual(setup.add_word(LINE + "\n"), LINE + " " + WORD + "\n")

    def test_already_there(self):
        text = LINE + " " + WORD + "\n"
        self.assertEqual(setup.add_word(text), text)

    def test_disable_before_and_after(self):
        before = "cgroup_disable=memory " + LINE
        self.assertEqual(setup.add_word(before), before + " " + WORD)
        self.assertTrue(setup.enabled((before + " " + WORD).split()))
        after = LINE + " " + WORD + " cgroup_disable=memory"
        self.assertEqual(setup.add_word(after), after + " " + WORD)

    def test_comma_list(self):
        self.assertTrue(setup.enabled(["cgroup_enable=cpuset,memory"]))
        self.assertFalse(setup.enabled([WORD, "cgroup_disable=pids,memory"]))
        self.assertFalse(setup.enabled(["cgroup_enable=cpuset"]))

    def test_no_final_newline(self):
        self.assertEqual(setup.add_word(LINE), LINE + " " + WORD)

    def test_removed(self):
        self.assertEqual(setup.remove_word(LINE + " " + WORD + "\n"), LINE + "\n")
        self.assertEqual(setup.remove_word("%s a %s b" % (WORD, WORD)), "%s a b" % WORD)
        self.assertEqual(setup.remove_word(LINE), LINE)

    def test_valid(self):
        setup.valid(LINE + "\n")
        for text in (LINE + "\nmore\n", LINE + "\n\n", LINE + "\r\n", "", "console=tty1\n",
                     LINE + " -- single", LINE + " x" * 1000, LINE + " \u00b5"):
            with self.assertRaises(setup.Refused, msg=repr(text)):
                setup.valid(text)

    def test_config_blocks(self):
        for text in ("cmdline=other.txt", "[pi5]\n  os_prefix=new/", "cmdline = x"):
            self.assertTrue(setup.config_blocks(text), text)
        self.assertFalse(setup.config_blocks("# cmdline=other.txt\ndtparam=audio=on\n"))


class ChangeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.write("cmdline.txt", LINE + "\n")
        patch = mock.patch.object(setup.os, "sync")
        patch.start()
        self.addCleanup(patch.stop)

    def path(self, name):
        return os.path.join(self.folder, name)

    def write(self, name, text):
        with open(self.path(name), "wb") as f:
            f.write(text.encode("latin-1"))

    def read(self, name="cmdline.txt"):
        return setup.read(self.path(name))

    def add(self):
        return setup.change(self.folder, setup.add_word, mounted)

    def memory(self, undo=False):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            setup.memory(undo, self.folder, lambda args: None, mounted)
        return out.getvalue()

    def refused(self, text=None, is_mount=mounted):
        before = sorted(os.listdir(self.folder))
        with self.assertRaises(setup.Refused) as caught:
            setup.change(self.folder, setup.add_word, is_mount)
        self.assertEqual(sorted(os.listdir(self.folder)), before)
        if text:
            self.assertIn(text, str(caught.exception))

    def test_backup_once(self):
        self.assertTrue(self.add())
        self.assertEqual(self.read(), LINE + " " + WORD + "\n")
        self.assertEqual(self.read(setup.BACKUP), LINE + "\n")
        self.write("cmdline.txt", LINE + " quiet\n")
        self.assertTrue(self.add())
        self.assertEqual(self.read(setup.BACKUP), LINE + "\n")

    def test_second_run_changes_nothing(self):
        output = self.memory()
        for text in ("Added", "sudo reboot", "memory undo", setup.BACKUP):
            self.assertIn(text, output)
        stamp = os.stat(self.path("cmdline.txt")).st_ino
        self.assertIn("Nothing to do", self.memory())
        self.assertEqual(os.stat(self.path("cmdline.txt")).st_ino, stamp)

    def test_undo_keeps_later_changes(self):
        self.memory()
        self.write("cmdline.txt", self.read().replace("rootwait", "rootwait quiet"))
        self.assertIn("Removed", self.memory(undo=True))
        self.assertEqual(self.read(), LINE + " quiet\n")
        self.assertEqual(self.read(setup.BACKUP), LINE + "\n")

    def test_undo_without_backup(self):
        self.write("cmdline.txt", LINE + " " + WORD + "\n")
        self.assertIn("Nothing to undo", self.memory(undo=True))
        self.assertEqual(self.read(), LINE + " " + WORD + "\n")

    def test_leftover_new(self):
        self.write("cmdline.txt.new", "half")
        self.assertTrue(self.add())
        self.assertFalse(os.path.exists(self.path("cmdline.txt.new")))

    def test_failing_replace_keeps_the_old_file(self):
        with mock.patch.object(setup.os, "replace", side_effect=OSError("no")):
            with self.assertRaises(OSError):
                self.add()
        self.assertEqual(self.read(), LINE + "\n")
        self.assertFalse(os.path.exists(self.path("cmdline.txt.new")))

    def test_not_a_mount_point(self):
        self.refused("mounted", is_mount=lambda _: False)

    def test_refusals(self):
        for text in (LINE + "\ntwo\n", LINE + "\r\n", "quiet\n", LINE + " --\n", LINE + " \xfc\n",
                     LINE + " " + "x" * (setup.LIMIT - len(LINE) - 2) + "\n"):
            self.write("cmdline.txt", text)
            self.refused()
            self.assertEqual(self.read(), text)

    def test_config_with_cmdline(self):
        self.write("config.txt", "cmdline=other.txt\n")
        self.refused("config.txt")

    def test_link_and_missing(self):
        os.rename(self.path("cmdline.txt"), self.path("real"))
        self.refused("regular")
        os.symlink("real", self.path("cmdline.txt"))
        self.refused("regular")

    def test_read_only(self):
        flags = mock.Mock(f_flag=os.ST_RDONLY)
        with mock.patch.object(setup.os, "statvfs", return_value=flags):
            self.refused("read-only")


def good():
    return {"machine": "aarch64", "cgroup2": True, "controllers": ["cpu", "memory"], "userns": 1000,
            "tools": {name: True for name in setup.TOOLS},
            "docker": {"ServerVersion": "26.1.5", "SecurityOptions": ["name=seccomp,profile=builtin"],
                       "DockerRootDir": "/var/lib/docker"},
            "containers": [], "images": ["claudebot-base:1"], "volumes": [],
            "networks": ["bridge", "host", "none"], "subnets": [], "daemon": None, "defaults": "",
            "users": {"root": 0, "claudebot": 1001, "termbot": 1002}, "group": [],
            "subuid": "claudebot:100000:65536\n", "subgid": "claudebot:100000:65536\n",
            "free": {"/var/lib": 100 * setup.GB, "/var/lib/docker": 100 * setup.GB},
            "cmdline": LINE, "booted": LINE, "ram": 8046, "limits": ["x.service"],
            "routes": [("default", "eth0"), ("192.168" + ".1.0/24", "eth0")], "links": ["lo", "eth0"],
            "firewalls": []}


class ReportTest(unittest.TestCase):
    def lines(self, level, **changes):
        return [t for found, t in setup.report(dict(good(), **changes)) if found == level]

    def has(self, level, text, **changes):
        lines = self.lines(level, **changes)
        self.assertTrue(any(text in line for line in lines), (level, text, lines))

    def docker(self, **changes):
        return dict(good()["docker"], **changes)

    def test_good(self):
        self.assertEqual(self.lines("stop"), [])
        self.assertIn("yet", setup.report(good())[0][1])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(setup.check(good()), 0)
            self.assertEqual(setup.check(dict(good(), userns=0)), 2)
        self.assertIn("Ready for containers: yes", out.getvalue())
        self.assertIn("Ready for containers: no, 1 point to solve", out.getvalue())

    def test_system(self):
        self.has("stop", "processor", machine="armv7l")
        self.has("stop", "cgroup v2", cgroup2=False)
        self.has("stop", "user namespaces", userns=0)

    def test_tools(self):
        for name, package in setup.TOOLS.items():
            self.has("stop", "package " + package, tools=dict(good()["tools"], **{name: False}))

    def test_docker(self):
        self.has("stop", "does not answer", docker=None)
        self.has("stop", "too old", docker=self.docker(ServerVersion="25.0.1"))
        self.has("stop", "seccomp", docker=self.docker(SecurityOptions=[]))
        self.has("stop", "seccomp", docker=self.docker(SecurityOptions=["name=seccomp,profile=unconfined"]))
        self.has("stop", "rootless", docker=self.docker(
            SecurityOptions=["name=seccomp,profile=builtin", "name=rootless"]))

    def test_foreign(self):
        names = ["a%d" % n for n in range(7)]
        for kind in ("containers", "images", "volumes"):
            self.has("stop", "would hide these %s: a0, a1, a2, a3, a4 and 2 more" % kind, **{kind: names})
            self.has("stop", "cannot list", **{kind: None})
            mapped = self.docker(SecurityOptions=["name=seccomp,profile=builtin", "name=userns"])
            self.has("note", "would hide", docker=mapped, **{kind: names})
            self.assertEqual(self.lines("stop", docker=mapped, **{kind: names}), [])
        self.has("note", "networks: other", networks=["bridge", "claudebot-bot", "other"])

    def test_daemon(self):
        self.has("ok", "no daemon.json")
        self.has("stop", "JSON", daemon="{")
        self.has("note", "sets: log-driver", daemon='{"log-driver": "x"}')
        self.has("stop", "iptables", daemon='{"iptables": false}')
        self.has("stop", "tcp", daemon='{"hosts": ["tcp://0.0.0.0:2375"]}')
        self.has("stop", "userns-remap", daemon='{"userns-remap": "somebody"}')
        self.assertEqual(self.lines("stop", daemon='{"userns-remap": "default"}'), [])
        self.has("note", "DOCKER_OPTS", defaults='DOCKER_OPTS="-x"\n')

    def test_group(self):
        self.has("stop", "equals root", group=["claudebot"])
        self.has("note", "somebody", group=["somebody"])

    def test_space(self):
        self.has("stop", "9 GB free", free={"/var/lib": 9 * setup.GB})
        self.has("note", "19 GB free", free={"/var/lib": 19 * setup.GB})
        self.has("stop", "free space", free={"/var/lib": None})

    def test_memory(self):
        off = {"controllers": ["cpu"]}
        self.has("note", "type install.sh memory", **off)
        self.has("note", "reboot", cmdline=LINE + " " + WORD, **off)
        self.has("stop", "ignores", booted=LINE + " " + WORD, **off)
        self.has("note", "x.service", **off)
        self.assertFalse(any("x.service" in t for t in self.lines("note")))
        self.has("note", "7500", ram=4000)

    def test_networks(self):
        subnet = setup.SUBNETS[0]
        self.has("stop", "cb-bot is already used by wg0", routes=[(subnet, "wg0")])
        self.has("stop", "Docker network other", networks=["other"], subnets=[("other", subnet)])
        own = {"networks": ["claudebot-bot"], "subnets": [("claudebot-bot", subnet)],
               "routes": [(subnet, "cb-bot")], "links": ["cb-bot"]}
        self.assertEqual(self.lines("stop", **own), [])
        self.has("stop", "without its Docker network", links=["cb-claude"])
        self.has("stop", "routes", routes=None)
        self.has("note", "ufw", firewalls=["ufw"])

    def test_users(self):
        self.has("stop", "claudebot is missing", users={"root": 0})
        self.has("note", "termbot", users={"claudebot": 1001})
        self.has("ok", "claudebot-kb is created later")
        self.has("ok", "dockremap is created later")
        for kind in ("subuid", "subgid"):
            self.has("stop", "overlap", **{kind: "a:100000:65536\nb:120000:65536\n"})
            self.has("stop", "holds users: claudebot", **{kind: "a:1000:2\n"})

    def test_no_address_in_the_output(self):
        address = "192.168" + ".1"
        lines = setup.report(dict(good(), routes=[(setup.SUBNETS[0], "eth0"), (address + ".0/24", "eth0")]))
        text = "\n".join(t for _, t in lines)
        self.assertNotRegex(text, r"\d+\.\d+\.\d+\.\d+")


class CollectTest(unittest.TestCase):
    def test_empty_system(self):
        with tempfile.TemporaryDirectory() as root:
            facts = setup.collect(run=lambda args: None, root=root)
        self.assertIsNone(facts["docker"])
        self.assertIsNone(facts["routes"])
        self.assertTrue(setup.report(facts))


class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.log = os.path.join(self.tmp, "log")
        stubs = os.path.join(self.tmp, "stubs")
        os.mkdir(stubs)
        note = 'echo "${0##*/} $*" >> "%s"\n' % self.log
        for name, body in (
                ("id", "echo 0\n"), ("find", ""), ("python3", ""),
                ("git", 'case "$*" in\n*remote.origin.url*) echo https://github.com/drofji/rpi-tg-claude-bot ;;\n'
                        '*rev-parse*) echo 0 ;;\nesac\n')):
            path = os.path.join(stubs, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n" + note + body)
            os.chmod(path, 0o755)
        os.symlink(shutil.which("dirname"), os.path.join(stubs, "dirname"))
        with open(os.path.join(ROOT, "install.sh")) as f:
            text = f.read()
        self.assertEqual(text.count("\nPATH="), 1)
        self.script = os.path.join(self.tmp, "install.sh")
        with open(self.script, "w") as f:
            f.write("".join("PATH=%s\n" % stubs if line.startswith("PATH=") else line
                            for line in text.splitlines(True)))

    def run_script(self, *words, script=None):
        done = subprocess.run(["/bin/sh", script or self.script, *words], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=30)
        try:
            with open(self.log) as f:
                calls = f.read().splitlines()
            os.unlink(self.log)
        except FileNotFoundError:
            calls = []
        return done, calls

    def test_unknown_word(self):
        for words in (["docker"], ["memory", "redo"], ["check", "x"], ["memory", "undo", "x"], [""]):
            done, calls = self.run_script(*words)
            self.assertEqual((done.returncode, calls), (1, []), words)
            self.assertIn("use:", done.stderr)

    def test_words_reach_setup(self):
        setup_path = os.path.join(os.path.realpath(self.tmp), "system", "claudebot-setup")
        for words in (["check"], ["memory"], ["memory", "undo"]):
            done, calls = self.run_script(*words)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual([c for c in calls if c.startswith("python3")],
                             ["python3 " + " ".join(["-IB", setup_path, *words])])

    def test_no_word_goes_on(self):
        done, calls = self.run_script()
        self.assertIn("setpriv is missing", done.stderr)
        self.assertFalse([c for c in calls if c.startswith("python3")])

    @unittest.skipIf(os.getuid() == 0, "as root it would install")
    def test_without_root(self):
        done, _ = self.run_script("check", script=os.path.join(ROOT, "install.sh"))
        self.assertIn("run it like this", done.stderr)


if __name__ == "__main__":
    unittest.main()
