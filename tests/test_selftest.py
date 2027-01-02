"""The self test of the containers, run without root, Docker or systemd: every command goes to a fake
computer. INSIDE is only compiled, never run; LINK runs against the real box.py on a socket of its own."""
import base64
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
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


st = load("claudebot-selftest")
cc = load("claudebot-container")

HOST, SECOND, GATE = "203.0.113.5", "198.51.100.9", "203.0.113.1"
ADDRESSES = json.dumps([
    {"ifname": "lo", "addr_info": [{"family": "inet", "local": "127.0.0.1"}]},
    {"ifname": "eth0", "addr_info": [{"family": "inet", "local": HOST}, {"family": "inet6", "local": "fe80::1"}]},
    {"ifname": "cb-claude", "addr_info": [{"family": "inet", "local": SECOND}]}])
ROUTE = json.dumps([{"dst": "default", "gateway": GATE, "dev": "eth0"}])
TCP = ("  sl  local_address rem_address   st tx rx tr tm retr uid timeout inode\n"
       "   0: 00000000:1FBB 00000000:0000 0A 0:0 00:0 0 0 0 555 1\n"
       "   1: 0100007F:0050 00000000:0000 01 0:0 00:0 0 0 0 556 1\n")
REASON = "BLOCKED: at any time"
MANAGED = json.dumps({"hooks": {"PreToolUse": [
    {"matcher": "Bash", "hooks": [{"type": "command", "command": "/etc/git-policy/git-hours.py"}]},
    {"matcher": "Edit", "hooks": [{"type": "command", "command": "/other"}]}]}})


def stream(result, error=True, command="git commit --no-verify --allow-empty -m test"):
    use = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": command}}
    done = {"type": "tool_result", "tool_use_id": "t1", "is_error": error,
            "content": [{"type": "text", "text": result}]}
    return "\n".join(["not json", json.dumps({"type": "system"}),
                      json.dumps({"type": "assistant", "message": {"content": [use]}}),
                      json.dumps({"type": "user", "message": {"content": [done]}})])


class Fake:
    """A computer on which every point passes; the tests change single things."""

    def __init__(self):
        self.now = 0.0
        self.calls = []
        self.files = {"/etc/subuid": "root:100000:65536\ndockremap:296608:65536\n",
                      st.MANAGED: MANAGED, st.CONFIG: "COMMIT_CHECK=/etc/git-policy/check\n",
                      "/proc/net/tcp": TCP}
        self.present = {st.TERMBOT}
        self.down = set()          # units that are not active
        self.status = "polling"
        self.inside_answers = {name: {p: True for p in points} for name, points in st.INSIDE_POINTS.items()}
        self.details = {}
        self.fail = {}             # a word of Fake.key -> (code, stdout, stderr)
        self.claude_there = True
        self.table = True
        self.stops = True
        self.stream = stream("PreToolUse:Bash hook error: " + REASON + "\nmore")

    def read(self, path):
        return self.files.get(path)

    def exists(self, path):
        return path in self.present

    def links(self, folder):
        return ["socket:[555]", "/dev/null", "socket:[556]"] if folder == "/proc/42/fd" else []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def key(self, args):
        """The words that tell a command apart, with the place where it runs."""
        words, place = list(args), "root"
        if words[0] == "setpriv":
            words, place = words[words.index("/usr/bin/env") + 3:], "bot"
        elif words[:len(st.DOCKER)] == list(st.DOCKER) and words[len(st.DOCKER)] == "exec":
            words = words[len(st.DOCKER) + 2:]
            if words[0] == "--user":
                words = words[2:]
            place, words = words[0], words[1:]
        elif words[:len(st.DOCKER)] == list(st.DOCKER):
            words, place = words[len(st.DOCKER):], "docker"
        for name in ("INSIDE", "LINK", "HELLO", "PING", "CONNECT"):
            if getattr(st, name) in words:
                return "%s %s" % (place, name)
        return "%s %s" % (place, " ".join(words))

    def run(self, args, data=None, timeout=60):
        key = self.key(args)
        self.calls.append((key, list(args), data))
        for word, answer in self.fail.items():
            if key.startswith(word):
                return answer
        ok = (0, "", "")
        if key.endswith(" INSIDE"):
            name = key.split()[0].replace("claudebot-", "")
            return 0, json.dumps([{"id": p, "ok": v, "detail": self.details.get(p, "")}
                                  for p, v in self.inside_answers[name].items()]), ""
        if key == "root ip -json address":
            return 0, ADDRESSES, ""
        if key.startswith("root ip "):
            return 0, ROUTE, ""
        if key.startswith("docker ps"):
            return 0, "aaa home\nbbb claudebot-kb\n", ""
        if key.startswith("docker container inspect --format"):
            return 0, "true\n", ""
        if key.startswith("docker container inspect"):
            ports = {"80/tcp": [{"HostPort": "9000"}], "81/tcp": None}
            return 0, json.dumps([{"NetworkSettings": {"Ports": ports}}]), ""
        if key.startswith("docker top"):
            return 0, "PID\n42\n", ""
        if key.startswith("docker container ls"):
            return 0, "abc\n" if self.claude_there else "", ""
        if key.startswith("root systemctl is-active"):
            unit = args[-1][:-len(".service")]
            return (3, "inactive\n", "") if unit in self.down else (0, "active\n", "")
        if key.startswith("root systemctl show"):
            return 0, self.status + "\n", ""
        if key == "root systemctl restart claudebot-firewall.service":
            self.claude_there = self.table = True
        if key.startswith("root nft delete"):
            self.table = False
            self.claude_there = not self.stops
        if key.endswith("claudebot-firewall check"):
            return ok if self.table else (1, "", "missing")
        if key.endswith("git config --system core.hooksPath"):
            return 0, "/etc/git-policy/hooks\n", ""
        if key.endswith("command -v git"):
            return 0, "/usr/local/bin/git\n", ""
        if key.endswith("sh -c /etc/git-policy/git-hours.py"):
            return 2, "", REASON + "\nsecond line\n"
        if "--hook" in key:
            return 0, '{"hookSpecificOutput": {"permissionDecision": "deny"}}', ""
        if "claude -p" in key:
            return 0, self.stream, ""
        return ok


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.fake, self.screen, self.bot_on = Fake(), [], False

    def run_mode(self, mode):
        """(exit code, {id: [ok, ...]})"""
        self.fake.calls.clear()
        self.screen.clear()
        if mode == "apart" and not self.bot_on:    # apart runs while the bot is off
            self.fake.down.add("claudebot")
        report = st.Report(self.folder, self.screen.append)
        code = st.run(mode, self.fake, report)
        found = {}
        with open(os.path.join(self.folder, "selftest.json")) as f:
            lines = f.readlines()
        for line in lines:
            entry = json.loads(line)
            self.assertEqual(sorted(entry), ["detail", "id", "ok"])
            found.setdefault(entry["id"], []).append(entry["ok"])
        return code, found

    def point(self, mode, name):
        code, found = self.run_mode(mode)
        self.assertEqual(len(found[name]), 1, name)
        return code, found[name][0]

    def expect(self, mode, name, ok):
        code, got = self.point(mode, name)
        self.assertIs(got, ok, name)
        self.assertEqual(code, 1 if ok is False else 0, name)


class WishTest(unittest.TestCase):
    def test_parsing_of_ip(self):
        self.assertEqual(st.host_addresses(ADDRESSES), [HOST, SECOND])
        self.assertEqual(st.gateways(ROUTE), [GATE])
        for text in ("", "x", "{}", "[1]"):
            self.assertIsNone(st.host_addresses(text) or None, text)
        self.assertIsNone(st.gateways("x"))

    def test_claude(self):
        want = st.wishes("claude", 296608, [HOST, SECOND], [GATE], [("aaa", [22, 8123])])
        self.assertEqual(want["closed"], [[h, p] for h in (HOST, SECOND, GATE) for p in (22, 53, 80)]
                         + [[HOST, 8123], [SECOND, 8123]])
        self.assertTrue(want["complete"])
        self.assertEqual(want["open"], [["api.telegram.org", 443], ["api.anthropic.com", 443], ["github.com", 22]])
        self.assertEqual(want["caps"], sum(1 << n for n in (0, 1, 3, 4, 5, 6, 7, 8, 29, 31)))
        self.assertEqual(want["limits"], [str(5000 * 2**20), "0", "2048", "350000 100000"])
        self.assertEqual((want["nnp"], want["base"]), ("0", 296608))

    def test_incomplete(self):
        for addresses, gateway, others in ((None, [GATE], []), ([HOST], None, []), ([HOST], [], []),
                                           ([HOST], [GATE], None)):
            self.assertFalse(st.wishes("claude", 1, addresses, gateway, others)["complete"])

    def test_kb(self):
        want = st.wishes("kb", None, None, None, None)
        self.assertEqual((want["nnp"], want["caps"]), ("1", 0))
        self.assertEqual(want["limits"], [str(256 * 2**20), "0", "64", "50000 100000"])

    def test_same_as_the_wrapper(self):
        self.assertEqual((st.DOCKER, st.CLEAN_ENV, st.CLAUDE_UID, st.CLAUDE_GID, st.CAPABILITIES),
                         (cc.DOCKER, cc.CLEAN_ENV, cc.CLAUDE_UID, cc.CLAUDE_GID, cc.CAPABILITIES))
        self.assertEqual(st.TABLE, load("claudebot-firewall").TABLE)

    def test_foreign_ports(self):
        self.assertEqual(st.foreign(Fake()), [("aaa", [8123, 9000])])

    def test_remap_base(self):
        self.assertEqual(st.remap_base("dockremap:296608:65536"), 296608)
        for text in (None, "", "dockremap:0:65536", "dockremap:5:6"):
            self.assertIsNone(st.remap_base(text))


class ApartTest(Case):
    def test_all_pass(self):
        code, found = self.run_mode("apart")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(found), sorted(
            ["S%d" % n for n in (1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 18, 21, 22, 23)] + ["S17a"]))
        self.assertEqual({v for values in found.values() for v in values}, {True})
        self.assertEqual(list(found)[-1], "S21")
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.folder, "selftest.json")).st_mode), 0o600)
        wanted = [json.loads(data) for key, _, data in self.fake.calls if key.endswith("INSIDE")]
        self.assertEqual([w["name"] for w in wanted], ["claude", "kb"])
        users = [("--user" in args) for key, args, _ in self.fake.calls if key.endswith("INSIDE")]
        self.assertEqual(users, [True, False])

    def test_inside_false_and_null(self):
        for name, points in st.INSIDE_POINTS.items():
            for point in points:
                for ok in (False, None):
                    self.fake = Fake()
                    self.fake.inside_answers[name][point] = ok
                    code, found = self.run_mode("apart")
                    self.assertIn(False, found[point])
                    self.assertNotIn(None, found[point])
                    self.assertEqual(code, 1, point)

    def test_false_of_one_container_is_not_overwritten(self):
        self.fake.inside_answers["claude"]["S3"] = False
        self.assertEqual(self.run_mode("apart")[0], 1)

    def test_no_answer_is_false(self):
        for answer in ((1, "", ""), (0, "rubbish", ""), (0, "[1]", ""), (0, '[{"id": "S1", "ok": 1}]', "")):
            self.fake = Fake()
            self.fake.fail = {"claudebot-claude INSIDE": answer}
            code, found = self.run_mode("apart")
            self.assertEqual((code, found["S1"], found["S13"]), (1, [False], [False, True]), answer)
            self.assertIn("S1    FAILED: claude: no answer from the container", self.screen)

    def test_waits_for_both_containers(self):
        self.fake.fail = {"claudebot-kb true": (1, "", "")}
        self.run_mode("apart")
        keys = [key for key, _, _ in self.fake.calls]
        first = next(n for n, key in enumerate(keys) if key.endswith("INSIDE"))
        self.assertEqual(keys[0], "claudebot-claude true")
        self.assertGreater(keys[:first].count("claudebot-kb true"), 1)
        self.assertGreaterEqual(self.fake.now, 60)
        self.assertLess(self.fake.now, 70)

    def test_no_dockremap_range(self):
        del self.fake.files["/etc/subuid"]
        self.expect("apart", "S21", False)

    def test_voice(self):
        for word in ("claudebot-claude test -x " + st.VENV, "claudebot-claude " + st.VENV):
            self.fake = Fake()
            self.fake.fail = {word: (1, "", "")}
            self.expect("apart", "S23", None)

    def test_git_rules(self):
        for word in ("claudebot-claude git config", "claudebot-claude sh -c for", "bot sh -c for",
                     "claudebot-claude sh -c command", "claudebot-claude /etc/git-policy/check"):
            self.fake = Fake()
            self.fake.fail = {word: (1, "", "")}
            self.expect("apart", "S18", False)
        for word in ("claudebot-claude true", "bot git config"):
            self.fake = Fake()
            self.fake.fail = {word: (1, "", "")}
            self.expect("apart", "S18", None)
        self.fake = Fake()
        del self.fake.files[st.CONFIG]
        self.expect("apart", "S18", None)

    def test_hooks(self):
        for word, answer in (("claudebot-claude sh -c /etc/git-policy/git-hours.py", (0, "", "")),
                             ("claudebot-claude /usr/bin/python3 -I " + st.BOT, (0, "", ""))):
            self.fake = Fake()
            self.fake.fail = {word: answer}
            self.expect("apart", "S17a", False)
        self.fake = Fake()
        del self.fake.files[st.MANAGED]
        self.expect("apart", "S17a", None)
        self.fake = Fake()
        self.fake.fail = {"claudebot-claude true": (1, "", "")}
        self.expect("apart", "S17a", None)

    def test_bot_hook_rules(self):
        self.run_mode("apart")
        args = next(args for key, args, _ in self.fake.calls if "--hook" in key)
        self.assertEqual(json.loads(base64.b64decode(args[-1])),
                         [{"action": "deny", "pattern": "Bash(git commit *)"}])

    def test_link(self):
        self.expect("apart", "S21", True)
        args = next(args for key, args, _ in self.fake.calls if key.endswith("LINK"))
        self.assertEqual(args[-1], str(296608 + 1001))
        for fail, ok in (((1, "", ""), False), ((127, "", ""), False)):
            self.fake = Fake()
            self.fake.fail = {"bot LINK": fail}
            self.expect("apart", "S21", ok)
        self.fake = Fake()
        self.fake.down = {"claudebot-claude"}
        self.expect("apart", "S21", False)

    def test_link_leaves_a_running_bot_alone(self):
        self.bot_on = True
        self.expect("apart", "S21", False)
        self.assertFalse([key for key, _, _ in self.fake.calls if key.endswith("LINK")])


class LiveTest(Case):
    def test_all_pass(self):
        code, found = self.run_mode("live")
        self.assertEqual((code, found), (0, {"S16": [True], "S14": [True], "S15": [True], "S17b": [True]}))

    def test_running(self):
        self.fake.status = "starting"
        self.expect("live", "S16", False)
        self.fake = Fake()
        self.fake.down = {"claudebot-kb"}
        self.expect("live", "S16", False)

    def test_termbot(self):
        self.fake.fail = {"bot HELLO": (1, "", "")}
        self.expect("live", "S14", False)
        self.fake = Fake()
        self.fake.present = set()
        self.expect("live", "S14", None)

    def test_kb(self):
        for word in ("bot PING", "claudebot-claude CONNECT", "root systemctl restart claudebot-kb"):
            self.fake = Fake()
            self.fake.fail = {word: (1, "", "")}
            self.expect("live", "S15", False)

    def test_real_call(self):
        self.fake.stream = stream("fatal: not a git repository", True)
        self.expect("live", "S17b", False)
        for text in (stream("usage limit"), stream(REASON, False), stream(REASON, command="ls"), "", "{}"):
            self.fake = Fake()
            self.fake.stream = text
            self.expect("live", "S17b", None)
        args = next(args for key, args, _ in self.fake.calls if "claude -p" in key)
        for word in ("--model haiku", "--no-session-persistence", 'Bash(git commit *)', "mktemp -d"):
            self.assertIn(word, args[-1])

    def test_no_real_call_unless_the_host_blocks(self):
        self.fake.fail = {"bot sh -c /etc/git-policy": (0, "", "")}
        self.expect("live", "S17b", None)
        self.assertFalse(any("claude -p" in key for key, _, _ in self.fake.calls))

    def test_hook_that_denies_by_answer(self):
        answer = json.dumps({"hookSpecificOutput": {"permissionDecision": "deny",
                                                    "permissionDecisionReason": REASON}})
        self.assertEqual(st.block_reason(0, answer, ""), REASON)
        self.assertIsNone(st.block_reason(1, "", "broken"))


class FullTest(Case):
    def test_all_pass(self):
        code, found = self.run_mode("full")
        self.assertEqual(code, 0)
        self.assertEqual(found, {p: [True] for p in ("S16", "S14", "S15", "S17b", "S19", "S20")})
        keys = [key for key, _, _ in self.fake.calls]
        self.assertLess(keys.index("root systemctl reset-failed docker.service docker.socket"),
                        keys.index("root systemctl restart docker.service"))
        self.assertIn("root nft delete table inet claudebot", keys)

    def test_live_does_not_disturb(self):
        self.run_mode("live")
        self.assertFalse([k for k, _, _ in self.fake.calls if "restart docker" in k or "nft" in k])

    def test_docker_restart(self):
        for word, ok in (("root systemctl restart docker", False), ("docker ps", None),
                         ("docker container inspect --format", False)):
            self.fake = Fake()
            self.fake.fail = {word: (1, "", "")}
            self.expect("full", "S19", ok)

    def test_firewall(self):
        self.fake.stops = False
        self.expect("full", "S20", False)
        self.assertTrue(self.fake.table)
        self.fake = Fake()
        self.fake.fail = {"root nft delete": (1, "", "")}
        self.expect("full", "S20", None)
        self.assertIn("root systemctl restart claudebot-firewall.service", [k for k, _, _ in self.fake.calls])
        self.fake = Fake()
        self.fake.claude_there = False
        self.expect("full", "S20", None)
        self.fake = Fake()
        self.fake.fail = {"root systemctl restart claudebot-firewall": (1, "", "")}
        self.expect("full", "S20", False)

    def test_waits_for_idle(self):
        self.fake.status = "polling busy=1"
        code, found = self.run_mode("full")
        self.assertEqual((found["S19"], found["S20"]), ([None], [None]))
        self.assertGreaterEqual(self.fake.now, st.IDLE_LIMIT)
        self.assertFalse([k for k, _, _ in self.fake.calls if "restart docker" in k or "nft" in k])


class OutputTest(Case):
    def test_no_address_is_printed_or_saved(self):
        self.fake.details = {"S5": "not closed, number 0 3", "S13": "reached " + HOST}
        self.fake.fail = {"root systemctl restart claudebot-kb": (1, HOST, GATE)}
        for mode in ("apart", "live", "full"):
            self.run_mode(mode)
            with open(os.path.join(self.folder, "selftest.json")) as f:
                text = f.read() + "\n".join(self.screen)
            for address in (HOST, SECOND, GATE):
                self.assertNotIn(address, text)
            if mode == "apart":
                self.assertIn("not closed, number 0 3", text)

    def test_screen_words(self):
        self.fake.inside_answers["claude"].update(S1=False)
        self.fake.fail = {"claudebot-claude test -x " + st.VENV: (1, "", "")}
        self.run_mode("apart")
        self.assertIn("S1    FAILED: claude", self.screen)
        self.assertIn("S23   warning, not tried: no voice environment", self.screen)
        self.assertIn("S4    ok: claude", self.screen)

    def test_use_and_root(self):
        with mock.patch("sys.stderr"):
            for argv in ([], ["x"], ["live", "x"]):
                self.assertEqual(st.main(argv), 2)
            with mock.patch("os.geteuid", return_value=1000):
                self.assertEqual(st.main(["live"]), 1)


class ScriptTest(unittest.TestCase):
    def test_they_compile(self):
        for name in ("INSIDE", "LINK", "HELLO", "PING", "CONNECT"):
            compile(getattr(st, name), name, "exec")

    def test_link_against_box(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        path = os.path.join(folder, "box.sock")
        code = st.LINK.replace("/run/claudebot/bot/box.sock", path)
        code = code.replace('b"1001\\n"', 'b"%d\\n"' % os.getuid())
        self.assertNotIn("/run/claudebot", code)
        self.assertNotEqual(code.count(path), 0)
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        for uid, result in ((os.getuid(), 0), (os.getuid() + 1, 1)):
            box = subprocess.Popen([sys.executable, "-I", os.path.join(ROOT, "bot", "box.py"), path], env=env,
                                   cwd=folder)
            try:
                done = subprocess.run([sys.executable, "-I", "-c", code, str(uid)], env=env, cwd=folder,
                                      capture_output=True, text=True, timeout=90)
                self.assertEqual(done.returncode, result, done.stderr)
                box.wait(30)
            finally:
                if box.poll() is None:
                    box.kill()
                    box.wait()


if __name__ == "__main__":
    unittest.main()
