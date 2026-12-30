"""The firewall of the containers: texts and a fake nft, and a real load in a private namespace."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "system", "claudebot-firewall")
sys.dont_write_bytecode = True


def load():
    loader = importlib.machinery.SourceFileLoader("firewall", PATH)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("firewall", loader))
    loader.exec_module(module)
    return module


fw = load()
BOTH = '{ "cb-bot", "cb-claude" }'


class Nft:
    def __init__(self):
        self.table, self.calls, self.fail = None, [], None

    def __call__(self, *args, text=None):
        self.calls.append((args, text))
        if self.fail in args:
            raise fw.Refused("nft: no")
        if args == ("-f", "-"):
            self.table = None if text.endswith("delete table inet claudebot\n") else fw.rules()
            return ""
        if self.table is None:
            raise fw.Refused("nft: no such table")
        return self.table


class TextTest(unittest.TestCase):
    def test_rules(self):
        text = fw.rules()
        for part in ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
                     "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/3"):
            self.assertIn(part, fw.CLOSED)
            self.assertIn(part, text)
        self.assertEqual(len(fw.CLOSED), 10)
        for line in ("iifname %s jump refuse", "iifname %s jump outgoing", "oifname %s jump incoming",
                     "oifname %s jump refuse"):
            self.assertIn(line % BOTH, text)
        self.assertEqual([line.strip() for line in text.splitlines() if re.search(r"accept$", line)],
                         ["ct state established,related accept"])
        for hook in ("input", "forward"):
            self.assertIn("type filter hook %s priority filter - 10; policy accept;" % hook, text)
        self.assertEqual(text.count("meta nfproto != ipv4 drop"), 2)

    def test_script(self):
        self.assertTrue(fw.script().startswith("table inet claudebot {}\ndelete table inet claudebot\n"))
        self.assertTrue(fw.script().endswith(fw.rules()))

    def test_problems(self):
        saved = "# %s\nrules\n" % fw.digest()
        self.assertEqual(fw.problems("rules\n", saved), [])
        self.assertIn("missing", fw.problems(None, saved)[0])
        self.assertIn("saved", fw.problems("rules\n", None)[0])
        self.assertIn("changed", fw.problems("other\n", saved)[0])
        self.assertIn("version", fw.problems("rules\n", "# 0\nrules\n")[0])


class FirewallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = os.path.join(tmp.name, "state")
        self.nft = Nft()
        self.firewall = fw.Firewall(self.nft, self.state)

    def test_apply_check_remove_twice(self):
        results = []
        for _ in range(2):
            self.firewall.apply()
            with open(self.state) as f:
                results.append(f.read())
            self.assertEqual(os.stat(self.state).st_mode & 0o777, 0o600)
            self.assertEqual(self.firewall.check(), [])
        self.assertEqual(results[0], results[1])
        for _ in range(2):
            self.firewall.remove()
            self.assertFalse(os.path.exists(self.state))
            self.assertIn("missing", self.firewall.check()[0])

    def test_failed_apply_keeps_no_state(self):
        for step in ("-f", "list"):
            self.nft.fail = None
            self.firewall.apply()
            self.nft.fail = step
            with self.assertRaises(fw.Refused):
                self.firewall.apply()
            self.assertFalse(os.path.exists(self.state), step)

    def test_commands(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for words in ([], ["flush"], ["apply", "x"]):
                self.assertEqual(fw.main(words, self.firewall), 2, words)
            self.assertEqual(self.nft.calls, [])
            self.assertEqual(fw.main(["check"], self.firewall), 1)
            self.assertEqual(fw.main(["apply"], self.firewall), 0)
            self.assertEqual(fw.main(["check"], self.firewall), 0)
            self.assertEqual(fw.main(["print"], self.firewall), 0)
        self.assertEqual(out.getvalue(), fw.rules())


def namespaces():
    try:
        return subprocess.run(["unshare", "-rn", fw.NFT, "list", "ruleset"],
                              capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ----- inside a private user and network namespace, which stands for the Pi

# Addresses are joined, so that the repository holds no private ones.
NET = "192.168" + ".77"
CELL = "10.213" + ".71"
PUBLIC = "203.0.113.5"
PORT = 8000

SERVE = """import socket, sys
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", %d))
s.listen(16)
print("ready", flush=True)
while True:
    s.accept()[0].close()
""" % PORT

TRY = """import socket, sys
try:
    socket.create_connection((sys.argv[1], %d), timeout=2).close()
    print("open")
except OSError:
    print("closed")
""" % PORT


def inside():
    children = []

    def ip(*args):
        subprocess.run(["ip", *args], check=True, timeout=10)

    def enter(pid):
        return ["nsenter", "-t", str(pid), "-n"]

    def serve(prefix):
        server = subprocess.Popen([*prefix, sys.executable, "-I", "-c", SERVE],
                                  stdout=subprocess.PIPE, text=True)
        children.append(server)
        assert server.stdout.readline() == "ready\n"

    def namespace():
        child = subprocess.Popen(["unshare", "-n", "sleep", "60"])
        children.append(child)
        mine = os.readlink("/proc/self/ns/net")
        for _ in range(100):
            if os.readlink("/proc/%d/ns/net" % child.pid) != mine:
                return child.pid
            time.sleep(0.05)
        raise RuntimeError("no namespace")

    def reach(pid, address):
        prefix = enter(pid) if pid else []
        return subprocess.run([*prefix, sys.executable, "-I", "-c", TRY, address], check=True,
                              capture_output=True, text=True, timeout=20).stdout.strip()

    try:
        cell, world = namespace(), namespace()
        ip("link", "set", "lo", "up")
        for name, pid, here, there in (("cb-bot", cell, CELL + ".1/28", CELL + ".2/28"),
                                       ("lan0", world, NET + ".1/24", NET + ".2/24")):
            ip("link", "add", name, "type", "veth", "peer", "name", "e0", "netns", str(pid))
            ip("addr", "add", here, "dev", name)
            ip("link", "set", name, "up")
            for args in (("addr", "add", there, "dev", "e0"), ("link", "set", "e0", "up"),
                         ("link", "set", "lo", "up"),
                         ("route", "add", "default", "via", here.split("/")[0])):
                subprocess.run([*enter(pid), "ip", *args], check=True, timeout=10)
        subprocess.run([*enter(world), "ip", "addr", "add", PUBLIC + "/32", "dev", "lo"], check=True, timeout=10)
        ip("route", "add", PUBLIC + "/32", "via", NET + ".2")
        with open("/proc/sys/net/ipv4/ip_forward", "w") as f:
            f.write("1")
        serve([])
        serve(enter(cell))
        serve(enter(world))
        ways = {"home": (cell, NET + ".2"), "gateway": (cell, CELL + ".1"), "pi": (cell, NET + ".1"),
                "public": (cell, PUBLIC), "in": (world, CELL + ".2")}
        found = {"before": {k: reach(*v) for k, v in ways.items()}}
        with tempfile.TemporaryDirectory() as tmp:
            firewall = fw.Firewall(state=os.path.join(tmp, "state"))
            firewall.apply()
            found["listing"] = firewall.listing()
            firewall.apply()
            found["again"] = firewall.listing()
            found["problems"] = firewall.check()
        found["after"] = {k: reach(*v) for k, v in ways.items()}
        print(json.dumps(found))
    finally:
        for child in children:
            child.kill()
            child.wait()


@unittest.skipUnless(namespaces(), "no private namespace with nft")
class NamespaceTest(unittest.TestCase):
    def test_real_load(self):
        done = subprocess.run(["unshare", "-rn", sys.executable, "-B", os.path.abspath(__file__), "--inside"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        found = json.loads(done.stdout)
        squeeze = lambda text: "".join(text.split())
        self.assertEqual(squeeze(found["listing"]), squeeze(fw.rules()))
        self.assertEqual(found["again"], found["listing"])
        self.assertEqual(found["problems"], [])
        self.assertEqual(set(found["before"].values()), {"open"}, found["before"])
        self.assertEqual(found["after"], {"home": "closed", "gateway": "closed", "pi": "closed",
                                          "public": "open", "in": "closed"})


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        inside()
    else:
        unittest.main()
