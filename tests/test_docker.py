"""system/claudebot-docker on a fake computer (fake_machine.py): the switch into containers
and the way back, every effect once refused, a power cut around every effect, and the
refusals. Work done in the containers must be in the home of whatever mode results."""
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_machine  # noqa: E402
from fake_machine import HA, HA_ID, PowerCut, World, bridge_ha, cd, foreign  # noqa: E402

sys.dont_write_bytecode = True


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="cbd-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.worlds = 0
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def world(self, container="usual", **more):
        self.worlds += 1
        shutil.rmtree(os.path.join(self.folder, str(self.worlds - 1)), True)
        where = os.path.join(self.folder, str(self.worlds))
        os.mkdir(where)
        world = World(where, foreign() if container == "usual" else container, **more)
        self.addCleanup(world.release)
        # what the foreground part leaves before the run: staged files and the recover unit
        world.switch(world.clone()).stage()
        world.arm()
        return world

    def journal(self, world):
        text = world.text(cd.JOURNAL)
        return json.loads(text) if text else None

    def clean(self, world):
        self.assertEqual(world.unknown, [])
        self.assertFalse(world.removed_old)

    def finished(self, **more):
        world = self.world(**more)
        self.assertEqual(world.switch().docker(), "done", world.text(cd.LOG))
        self.clean(world)
        return world


STAMP = (1_750_000_000_000_000_000,) * 2


def put(world, name, text):
    world.put(name, text, 0o600)
    os.utime(world.path(name), ns=STAMP)


def work(world):
    """What happens after "live": Claude changes, adds and deletes, and the host changes too."""
    home = cd.NEW_HOME + "/"
    put(world, home + "projects/demo/notes.txt", "changed in the container\n")
    put(world, home + "projects/demo/new.txt", "added in the container\n")
    os.unlink(world.path(home + "projects/demo/run.sh"))
    shutil.rmtree(world.path(home + ".ssh"))
    put(world, cd.NEW_KB + "/know.db", "database with new records\n")
    put(world, cd.HOME + "/projects/host.txt", "written on the host\n")
    put(world, cd.HOME + "/.claude.json", "host\n")


def norm(picture):
    """Without the run's own names: before-nodocker-RUN, and what is never copied."""
    home = {re.sub(r"^before-nodocker-[0-9-]+", "before", k): v for k, v in picture["home"].items()}
    database = {k: v for k, v in picture["database"].items() if not k.endswith((".sock", ".lock"))}
    return dict(picture, home=home, database=database)


class WayCase(Case):
    def worked(self, **more):
        """Containers on, with work done in them."""
        world = self.world(**more)
        world.on_live = work
        self.assertEqual(world.switch().docker(), "done", world.text(cd.LOG))
        world.arm()
        return world

    def came_home(self, world):
        """The containers' state is on the host, what lay there is kept."""
        picture = norm(world.picture())
        home = picture["home"]
        self.assertEqual(home["projects/demo/notes.txt"][2], b"changed in the container\n")
        self.assertEqual(home["projects/demo/new.txt"][2], b"added in the container\n")
        self.assertNotIn("projects/demo/run.sh", home)
        self.assertNotIn(".ssh", home)
        self.assertNotIn("projects/host.txt", home)
        self.assertEqual(home[".claude.json"][2], b"{}\n")
        self.assertEqual(home["before/projects/host.txt"][2], b"written on the host\n")
        self.assertEqual(home["before/.claude.json"][2], b"host\n")
        self.assertEqual(home["before/projects/demo/run.sh"][1], 0o755)
        self.assertIn("before/.ssh/id_ed25519", home)
        self.assertIn(".secrets", home)
        self.assertEqual(picture["database"]["know.db"][2], b"database with new records\n")
        self.assertNotIn("OLD-COPY.txt", home)
        self.assertIsNone(picture["new_home"])
        self.assertIsNone(picture["dropin"])
        self.assertEqual(picture["bot"], "host")
        self.assertEqual(picture["update"], "idle")
        self.assertEqual(picture["staging"], [False] * 5)
        self.assertIsNone(world.text(cd.INSTALLED))
        return picture

    def kept(self, world, path):
        """A folder renamed to .before-RUN."""
        folder, name = os.path.split(world.path(path))
        return [n for n in os.listdir(folder) if n.startswith(name + ".before-")]


class NodockerTests(WayCase):
    def test_by_hand_brings_everything_back(self):
        start = self.world().picture()
        world = self.worked()
        put(world, cd.NEW_HOME + "/.cache/tool", "x")
        os.chmod(world.path(cd.NEW_HOME + "/.cache/tool"), 0o4755)
        self.assertEqual(world.switch(world.path("/root/claude")).start("nodocker"), "done", world.text(cd.LOG))
        self.clean(world)
        self.assertTrue([c for c in world.calls if c[0] == "systemd-run" and c[-1] == "nodocker"])
        picture = self.came_home(world)
        self.assertEqual(picture["home"][".cache/tool"][1], 0o755, "setuid is removed")
        for key in ("units", "daemon", "docker", "files", "table", "old"):
            self.assertEqual(picture[key], start[key], key)
        self.assertEqual([c[:2] for c in picture["running"][False]], [("/homeassistant", fake_machine.HA_IMAGE)])
        self.assertEqual(picture["running"][True], [])
        self.assertEqual(len(self.kept(world, cd.NEW_HOME)), 1)
        self.assertEqual(len(self.kept(world, cd.NEW_KB)), 1)
        self.assertTrue(self.kept(world, cd.BOT_STATE + "/kb"))
        journal = self.journal(world)
        self.assertEqual((journal["kind"], journal["step"], journal["result"]), ("nodocker", "N8", "done"))
        # and once more there and back
        world.switch(world.path("/root/claude")).stage()
        self.assertEqual(world.switch().docker(), "done", world.text(cd.LOG))
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.clean(world)

    def test_refused_when_off_or_open(self):
        world = self.world()
        with self.assertRaisesRegex(cd.Refused, "^nothing to go back: containers are off$"):
            world.switch().start("nodocker")
        with self.assertRaisesRegex(cd.Refused, "containers are off"):
            world.switch().nodocker()
        world.put(cd.JOURNAL, json.dumps({"kind": "nodocker", "step": "N4", "data": {}, "result": "stuck"}))
        with self.assertRaisesRegex(cd.Refused, "not finished"):
            world.switch().start("nodocker")
        self.assertFalse([c for c in world.calls if c[0] == "systemd-run"])

    def test_copies_that_are_not_ours_are_not_touched(self):
        world = self.worked()
        put(world, cd.BACK_HOME + "/mine", "mine")
        before = world.picture()
        self.assertEqual(world.switch().nodocker(), "undone")
        self.assertIn("exists already", self.journal(world)["error"])
        self.assertEqual(world.picture(), before)

    def test_too_little_space(self):
        world = self.worked()
        world.free_space = 1000
        before = world.picture()
        self.assertEqual(world.switch().nodocker(), "undone")
        self.assertEqual(world.picture(), before)

    def test_incomplete_database_leaves_the_containers(self):
        world = self.worked()
        before = world.picture()
        real = cd.Switch.count

        def count(switch, user, group, paths, skip=()):
            found = real(switch, user, group, paths, skip)
            return (found, 1) if user == "claudebot" else found

        put(world, cd.NEW_HOME + "/.cache/locked/file", "x")
        os.chmod(world.path(cd.NEW_HOME + "/.cache/locked"), 0o500)
        before = world.picture()
        with mock.patch.object(cd.Switch, "count", count):
            self.assertEqual(world.switch().nodocker(), "undone", world.text(cd.LOG))
        self.assertEqual(world.picture(), before)
        os.chmod(world.path(cd.NEW_HOME + "/.cache/locked"), 0o700)

    def test_other_errors_end_in_a_result(self):
        for step, result in (("way_copy", "undone"), ("swap", "stuck")):
            world = self.worked()
            with mock.patch.object(cd.Switch, step, side_effect=KeyError("x")):
                self.assertEqual(world.switch().nodocker(), result, step)
            self.assertEqual(self.journal(world)["result"], result)
        self.assertEqual(world.switch().recover(), "done", world.text(cd.LOG))
        self.came_home(world)

    def test_changed_other_container_leaves_docker(self):
        def second(world):
            world.roots[True]["containers"]["d" * 64] = dict(foreign(), Id="d" * 64, Name="/other",
                                                             running=True, manual=False)

        def made_anew(world):
            containers = world.roots[True]["containers"]
            old = next(k for k, c in containers.items() if c["Name"] == "/homeassistant")
            containers["e" * 64] = dict(containers.pop(old), Id="e" * 64)

        for change in (second, made_anew):
            world = self.worked()
            change(world)
            daemon = world.text(cd.DAEMON)
            del world.calls[:]
            self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
            self.assertEqual(world.text(cd.DAEMON), daemon)
            self.assertTrue(world.mapped)
            self.assertFalse([c for c in world.calls if "restart" in c])
            self.assertIn("keeps its user mapping", world.text(cd.LOG))
            self.assertTrue([c for c in world.picture()["running"][True] if c[0] == "/homeassistant"])
            self.came_home(world)

    def test_removed_other_container_is_not_started(self):
        world = self.worked()
        containers = world.roots[True]["containers"]
        del containers[next(k for k, c in containers.items() if c["Name"] == "/homeassistant")]
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.assertFalse(world.mapped)
        self.assertEqual(world.picture()["running"][False], [])

    def test_old_container_that_does_not_come_back(self):
        world = self.worked()
        world.old_ok = False
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.clean(world)
        self.assertTrue(world.mapped)
        self.assertEqual(json.loads(world.text(cd.DAEMON))["userns-remap"], "default")
        self.assertEqual([c[0] for c in world.picture()["running"][True]], ["/homeassistant"])
        self.came_home(world)

    def test_mapping_that_was_there_before_stays(self):
        world = self.worked(mapped=True)
        del world.calls[:]
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.assertTrue(world.mapped)
        self.assertFalse([c for c in world.calls if "restart" in c])
        self.came_home(world)

    def test_without_other_container_and_daemon_file(self):
        world = self.world(container=None)
        os.unlink(world.path(cd.DAEMON))
        world.on_live = work
        self.assertEqual(world.switch().docker(), "done", world.text(cd.LOG))
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.assertIsNone(world.text(cd.DAEMON))
        self.came_home(world)

    def test_failed_live_step_goes_back(self):
        world = self.world()
        world.on_live, world.live_ok = work, False
        start = world.picture()
        self.assertEqual(world.switch().docker(), "undone", world.text(cd.LOG))
        self.clean(world)
        picture = self.came_home(world)
        self.assertEqual(picture["daemon"], start["daemon"])
        self.assertEqual(picture["units"], start["units"])
        self.assertNotIn("step D8", world.text(cd.LOG))
        journal = self.journal(world)
        self.assertEqual((journal["kind"], journal["result"]), ("nodocker", "undone"))
        self.assertIn("claudebot-selftest", journal["error"])

    def test_way_back_that_is_undone_leaves_the_containers_and_can_be_typed(self):
        world = self.world()
        world.on_live, world.live_ok = work, False
        with mock.patch.object(cd.Switch, "way_copy", side_effect=cd.Refused("no copy")):
            self.assertEqual(world.switch().docker(), "on", world.text(cd.LOG))
        self.assertEqual(world.picture()["bot"], "containers")
        self.assertFalse(world.enabled(cd.RECOVER_UNIT))
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.came_home(world)

    def test_bot_that_does_not_poll_in_the_containers(self):
        world = self.world()
        real = world.start_unit

        def start(name):
            code = real(name)
            world.bot_ok = world.bot_mode != "containers"
            return code

        world.start_unit, world.on_live = start, work
        self.assertEqual(world.switch().docker(), "undone", world.text(cd.LOG))
        self.came_home(world)

    def test_bot_that_does_not_poll_after_the_way_back(self):
        world = self.worked()
        world.bot_ok = False
        self.assertEqual(world.switch().nodocker(), "stuck")
        self.assertIn("journalctl -u claudebot", self.journal(world)["error"])
        self.assertTrue(world.enabled(cd.RECOVER_UNIT))
        self.assertIsNone(world.picture()["dropin"])
        self.assertEqual(world.picture()["update"], "idle")
        world.bot_ok = True
        self.assertEqual(world.switch().recover(), "done", world.text(cd.LOG))
        self.came_home(world)

    def test_docker_typed_again_activates(self):
        world = self.worked()
        del world.calls[:]
        self.assertEqual(world.switch(world.path("/root/claude")).start(), "done")
        words = [c[0] + " " + c[-1] for c in world.calls]
        self.assertLess(words.index(cd.UPDATE + " activate"), words.index(cd.SELFTEST + " live"))
        world.bot_activates = "rolled_back"
        with self.assertRaisesRegex(cd.Refused, "did not start"):
            world.switch(world.path("/root/claude")).start()


class SwitchTests(Case):
    def test_whole_switch(self):
        world = self.finished()
        picture = world.picture()
        self.assertEqual(picture["bot"], "containers")
        self.assertEqual(picture["docker"], (True, True))
        self.assertIn("CLAUDEBOT_CLAUDE_UID=297609", picture["dropin"])
        self.assertEqual(json.loads(picture["daemon"]), {"log-driver": "journald", "userns-remap": "default"})
        running = [c for c in picture["running"][True]]
        self.assertEqual(sorted(c[0] for c in running), ["/claudebot-claude", "/claudebot-kb", "/homeassistant"])
        self.assertEqual(picture["running"][False], [])
        self.assertTrue(picture["old"])
        new = picture["new_home"]
        self.assertEqual(new["projects/demo/notes.txt"], picture["home"]["projects/demo/notes.txt"])
        self.assertEqual(new["projects/demo/link"][:2], ("link", "notes.txt"))
        self.assertNotIn(".secrets", new)
        self.assertNotIn("Downloads", new)
        self.assertEqual(sorted(picture["new_kb"]), ["backups", "backups/know.db.1", "know.db", "know.db-wal"])
        self.assertIn("OLD-COPY.txt", picture["home"])
        self.assertEqual(picture["units"]["git-later.timer"], (False, False))
        self.assertEqual(picture["units"][cd.RECOVER_UNIT], (False, False))
        self.assertEqual(picture["units"]["claudebot-firewall.service"], (True, True))
        self.assertEqual(picture["staging"], [False] * 5)
        journal = self.journal(world)
        self.assertEqual((journal["step"], journal["result"]), ("D8", "done"))
        installed = json.loads(world.text(cd.INSTALLED))
        self.assertEqual((installed["base"], installed["foreign"]), (296608, HA_ID))
        log = world.text(cd.LOG)
        self.assertIn(".secrets", log)
        self.assertNotIn("hidden", log)
        self.assertNotIn("hidden", world.text(cd.JOURNAL))
        self.assertIn("SECRET=hidden", world.text(cd.FOREIGN))
        self.assertEqual(os.stat(world.path(cd.FOREIGN)).st_mode & 0o777, 0o600)

    def test_bridge_network_ports_and_environment(self):
        world = self.finished(container=foreign(bridge_ha()))
        new = [c for c in world.roots[True]["containers"].values() if c["Name"] == "/homeassistant"][0]
        self.assertEqual(new["HostConfig"], dict(bridge_ha(), UsernsMode="host"))
        self.assertEqual(new["Config"]["Env"][1], "SECRET=hidden")
        self.assertEqual(new["Config"]["Labels"]["io.hass.type"], "core")
        self.assertIn(cd.MOVED, new["Config"]["Labels"])
        self.assertTrue(new["running"])

    def test_image_without_a_plain_name(self):
        container = foreign(Image="ghcr.io/home-assistant/home-assistant@sha256:" + "c" * 64)
        world = self.finished(container=container)
        new = [c for c in world.roots[True]["containers"].values() if c["Name"] == "/homeassistant"][0]
        self.assertEqual(new["Config"]["Image"], fake_machine.HA_IMAGE)

    def test_stopped_container_is_created_but_not_started(self):
        world = self.finished(running=False)
        new = [c for c in world.roots[True]["containers"].values() if c["Name"] == "/homeassistant"][0]
        self.assertFalse(new["running"])

    def test_no_other_container(self):
        self.finished(container=None)

    def test_docker_already_mapped(self):
        world = self.finished(mapped=True)
        self.assertFalse([c for c in world.calls if "save" in c or "restart" in c or HA_ID in c and "stop" in c])

    def test_mapped_already_leaves_other_containers_alone(self):
        world = self.world(container=foreign(dict(fake_machine.host_ha(), UsernsMode="host"), Image="nginx:latest"),
                           mapped=True)
        here = world.roots[True]["containers"]
        here["d" * 64] = dict(foreign(), Id="d" * 64, Name="/other", running=True, manual=False)
        others = json.dumps(here, sort_keys=True)
        self.assertFalse(world.switch(world.path("/root/claude")).preflight())
        self.assertEqual(world.switch().docker(), "done", world.text(cd.LOG))
        self.assertIsNone(self.journal(world)["data"]["foreign"])
        self.assertIsNone(json.loads(world.text(cd.INSTALLED))["foreign"])
        daemon = world.text(cd.DAEMON)
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.clean(world)
        self.assertEqual(world.text(cd.DAEMON), daemon)
        self.assertTrue(world.mapped)
        self.assertFalse([c for c in world.calls if "restart" in c and "docker.service" in c])
        self.assertEqual(json.dumps({k: here[k] for k in (HA_ID, "d" * 64)}, sort_keys=True), others)

    def test_no_dockremap_yet_takes_the_next_free_range(self):
        world = self.finished(container=None)
        self.assertIn("dockremap:296608:65536", world.text("/etc/subuid"))
        self.assertIn("dockremap:296608:65536", world.text("/etc/subgid"))

    def back(self, world):
        start = world.picture()
        self.assertEqual(world.switch().docker(), "undone", world.text(cd.LOG))
        self.assertEqual(world.picture(), start)
        self.clean(world)
        return self.journal(world)["error"]

    def test_unhealthy_new_container_is_undone(self):
        world = self.world()
        world.ha_ok = False
        self.assertIn("does not run as before", self.back(world))

    def test_failing_self_test_is_undone(self):
        world = self.world()
        world.selftest_ok = False
        self.back(world)

    def test_release_that_does_not_start_is_undone(self):
        world = self.world()
        world.bot_activates = "rolled_back"
        self.back(world)

    def test_program_left_in_a_project_stops_the_run(self):
        world = self.world()
        world.put("/proc/77/status", "Name:\tx\nUid:\t%d\t1\t1\t1\n" % world.uid)
        os.symlink(world.path(cd.HOME + "/projects/demo"), world.path("/proc/77/cwd"))
        self.assertIn("still works in projects", self.back(world))

    def test_failing_undo_keeps_journal_and_recover_unit(self):
        world = self.world()
        start = world.picture()
        world.selftest_ok = False
        real = world.start_daemon

        def broken():
            real()
            world.daemon_up = world.mapped or not world.selftest_ok_again

        world.selftest_ok_again = False
        real_restart = world.restart_daemon

        def restart():
            real_restart()
            if not world.wants_mapping() and not world.selftest_ok_again:
                world.daemon_up = False
            return 0

        world.restart_daemon = restart
        self.assertEqual(world.switch().docker(), "stuck")
        self.assertTrue(world.enabled(cd.RECOVER_UNIT))
        self.assertTrue(world.units["claudebot.service"][0], "the other steps are still undone")
        self.assertIn("undo of D4", self.journal(world)["error"])
        world.selftest_ok_again = True
        world.daemon_up = True
        self.assertEqual(world.switch().recover(), "undone")
        self.assertEqual(world.picture(), start)

    def test_second_run_after_an_undone_one(self):
        world = self.world()
        world.selftest_ok = False
        self.assertEqual(world.switch().docker(), "undone")
        world.selftest_ok = True
        self.assertEqual(world.switch().docker(), "done", world.text(cd.LOG))

    def test_open_journal_and_mode_already_on(self):
        world = self.finished()
        with self.assertRaisesRegex(cd.Refused, "on already"):
            world.switch().docker()
        other = self.world()
        other.arm(before=30)
        with self.assertRaises(PowerCut):
            other.switch().docker()
        other.reboot()
        other.arm()
        with self.assertRaisesRegex(cd.Refused, "not finished"):
            other.switch().docker()

    def test_recover_without_a_journal(self):
        self.assertEqual(self.world().switch().recover(), "done")

class Loops(WayCase):
    """Every effect of a run from self.first on: refused once, a power cut before and
    after it, and a second one inside the recovery. A subclass says what runs."""

    first = 0

    def setUp(self):
        super().setUp()
        self.start = self.world().picture()
        self.goal = self.worked().picture()
        world = self.worked()
        self.assertEqual(world.switch().nodocker(), "done", world.text(cd.LOG))
        self.back = norm(world.picture())
        self.assertNotEqual(self.start, self.goal)

    def make(self):
        world = self.world()
        world.on_live = work
        return world

    def go(self, world):
        return world.switch().docker()

    def same(self, world, expected, note):
        picture = world.picture()
        if "before" in str(sorted(expected["home"])):
            picture = norm(picture)
        for key in expected:
            self.assertEqual(picture[key], expected[key], "%s: %s\n%s" % (note, key, world.text(cd.LOG)))

    def either(self, world, note):
        journal = self.journal(world)
        if journal:
            self.assertIn(journal["result"], ("done", "undone", "on"), note + "\n" + world.text(cd.LOG))
        self.assertFalse(world.enabled(cd.RECOVER_UNIT), note)
        self.clean(world)
        if world.picture()["dropin"]:
            self.same(world, self.goal, note)
        elif world.on_live and (not journal or journal["kind"] == "docker"):
            self.same(world, self.start, note)         # the bot never ran in the containers
        elif world.on_live:
            # ... and yet the way back ran: the unused copy is the home, the old one is kept
            found, expected = norm(world.picture()), norm(self.start)
            self.assertEqual({k: v for k, v in found["home"].items() if k.split("/")[0] != "before"},
                             expected["home"], note)
            for key in ("units", "bot", "dropin", "daemon", "docker", "old", "database", "update", "staging"):
                self.assertEqual(found[key], expected[key], "%s: %s" % (note, key))
        elif journal["data"].get("gave_up"):
            self.assertTrue(world.mapped, note)
            self.assertEqual([c[0] for c in world.picture()["running"][True]], ["/homeassistant"], note)
            self.came_home(world)
        else:
            self.same(world, self.back, note)

    def every_effect_refused(self):
        runs = stuck = 0
        number = self.first
        while True:
            number += 1
            world = self.make()
            world.arm(fail=number)
            result = self.go(world)
            if not world.hit:
                break
            runs += 1
            note = "effect %d refused" % number
            self.check_refused(world, result, note)
            if result == "stuck":
                stuck += 1
                world.arm()
                self.assertIn(world.switch().recover(), ("done", "undone", "on"), note + world.text(cd.LOG))
            self.either(world, note)
        print("\n%s refused: %d runs, %d of them stuck" % (type(self).__name__, runs, stuck), file=sys.stderr)
        return runs

    def check_refused(self, world, result, note):
        self.assertIn(result, ("done", "undone", "on", "stuck"), note)

    def boot_and_recover(self, world):
        """As on the Pi: the unit runs only when it is enabled."""
        world.reboot()
        world.arm()
        if world.enabled(cd.RECOVER_UNIT):
            self.assertIn(world.switch().recover(), ("done", "undone", "on"), world.text(cd.LOG))
        elif self.journal(world) and self.journal(world)["result"] is None:
            # cut before the recover unit was enabled: nothing may have changed yet
            self.same(world, self.untouched(), "before recover is enabled")
            world.switch().recover()

    def untouched(self):
        return self.start

    def cut(self, **where):
        world = self.make()
        world.arm(**where)
        try:
            self.go(world)
        except PowerCut:
            pass
        return world

    def power_cut_around_every_effect(self):
        runs = 0
        for side in ("before", "after"):
            number = self.first
            while True:
                number += 1
                world = self.cut(**{side: number})
                if not world.hit:
                    break
                runs += 1
                self.boot_and_recover(world)
                self.either(world, "power cut %s effect %d" % (side, number))
        print("\n%s power cut: %d runs" % (type(self).__name__, runs), file=sys.stderr)
        return runs

    def second_power_cut(self, sides):
        runs = 0
        for side in sides:
            number = self.first
            while True:
                number += 1
                if not self.cut(**{side: number}).hit:
                    break
                again = 0
                while True:
                    again += 1
                    world = self.cut(**{side: number})
                    world.reboot()
                    if not world.enabled(cd.RECOVER_UNIT):
                        break
                    world.arm(**{side: again})
                    try:
                        world.switch().recover()
                    except PowerCut:
                        pass
                    if not world.hit:
                        break
                    runs += 1
                    self.boot_and_recover(world)
                    self.either(world, "cut %s %d, then %s %d" % (side, number, side, again))
                    again += 4
        print("\n%s second power cut: %d runs" % (type(self).__name__, runs), file=sys.stderr)
        return runs


class FailureLoops(Loops):
    """The whole switch."""

    def test_every_effect_refused(self):
        self.assertGreater(self.every_effect_refused(), 60)

    def test_power_cut_around_every_effect(self):
        self.assertGreater(self.power_cut_around_every_effect(), 120)


class SecondCutLoops(Loops):
    def test_second_power_cut_before(self):
        self.assertGreater(self.second_power_cut(["before"]), 150)


class SecondCutLoopsAfter(Loops):
    def test_second_power_cut_after(self):
        self.assertGreater(self.second_power_cut(["after"]), 150)


class WayBackLoops(Loops):
    """The live step fails by itself, and the way back is disturbed."""

    def setUp(self):
        super().setUp()
        world = self.make()
        world.arm()
        real = cd.Journal.step
        found = []

        def step(journal, name):
            if name == "D7":
                found.append(world.count)
            real(journal, name)

        with mock.patch.object(cd.Journal, "step", step):
            self.assertEqual(self.go(world), "undone", world.text(cd.LOG))
        self.first = found[0]
        self.either(world, "undisturbed")

    def make(self):
        world = super().make()
        world.live_ok = False
        return world

    def test_every_effect_refused(self):
        self.assertGreater(self.every_effect_refused(), 40)

    def test_power_cut_around_every_effect(self):
        self.assertGreater(self.power_cut_around_every_effect(), 80)


class WayBackSecondCutLoops(WayBackLoops):
    test_every_effect_refused = test_power_cut_around_every_effect = None

    def test_second_power_cut(self):
        self.assertGreater(self.second_power_cut(["before", "after"]), 200)


class NodockerLoops(Loops):
    """"nodocker" by hand, with work done in the containers."""

    def make(self):
        return self.worked()

    def go(self, world):
        return world.switch().nodocker()

    def untouched(self):
        return self.goal

    def check_refused(self, world, result, note):
        super().check_refused(world, result, note)
        journal = self.journal(world)
        if journal["kind"] == "docker" or journal["step"] in cd.BEFORE_N3:
            # before N3 every failure leaves the containers running
            self.assertEqual(result, "undone", note + world.text(cd.LOG))
            self.same(world, self.goal, note)

    def test_every_effect_refused(self):
        self.assertGreater(self.every_effect_refused(), 50)

    def test_power_cut_around_every_effect(self):
        self.assertGreater(self.power_cut_around_every_effect(), 100)


class NodockerSecondCutLoops(NodockerLoops):
    test_every_effect_refused = test_power_cut_around_every_effect = None

    def test_second_power_cut_before(self):
        self.assertGreater(self.second_power_cut(["before"]), 100)


class NodockerSecondCutLoopsAfter(NodockerLoops):
    test_every_effect_refused = test_power_cut_around_every_effect = None

    def test_second_power_cut_after(self):
        self.assertGreater(self.second_power_cut(["after"]), 100)


class ForeignTests(unittest.TestCase):
    def test_usual_containers_are_accepted(self):
        self.assertIsNone(cd.foreign_problem(foreign()))
        self.assertIsNone(cd.foreign_problem(foreign(bridge_ha())))

    def test_each_refusal(self):
        def host(**more):
            return foreign(dict(fake_machine.host_ha(), **more))

        volume = foreign()
        volume["Mounts"] = [{"Type": "volume"}]
        network = foreign()
        network["NetworkSettings"]["Networks"] = {"mine": {}}
        joined = host(NetworkMode="container:x")
        joined["NetworkSettings"]["Networks"] = {}
        for container, text in (
                (foreign(Image="nginx:latest"), "not Home Assistant"),
                (volume, "mount"), (network, "network of its own"),
                (host(AutoRemove=True), "removed when"), (host(Runtime="kata"), "runtime"),
                (host(VolumesFrom=["x"]), "VolumesFrom"), (host(Links=["x"]), "Links"),
                (host(VolumeDriver="x"), "VolumeDriver"), (host(Cgroup="x"), "Cgroup"),
                (host(StorageOpt={"size": "1G"}), "StorageOpt"), (host(UsernsMode="host"), "UsernsMode"),
                (host(IpcMode="container:x"), "IpcMode"), (host(PidMode="container:x"), "PidMode"),
                (joined, "NetworkMode"), (host(NewThing="v"), "unknown setting NewThing")):
            self.assertIn(text, cd.foreign_problem(container) or "", text)
        for empty in (None, "", 0, False, [], {}):
            self.assertIsNone(cd.foreign_problem(host(NewThing=empty)))

    def test_difference_is_seen(self):
        old = foreign()
        for change in ({"HostConfig": dict(old["HostConfig"], Privileged=False)},
                       {"Config": dict(old["Config"], Env=[])}, {"Mounts": []}, {"Image": "other"}):
            self.assertIsNotNone(cd.difference(old, dict(old, **change)), change)
        body = cd.create_body(old, "run")
        self.assertNotIn("Hostname", body)
        self.assertEqual(body["Image"], HA)
        self.assertEqual(body["HostConfig"]["UsernsMode"], "host")


class PreflightTests(Case):
    def preflight(self, change=None, **more):
        world = self.world(**more)
        if change:
            change(world)
        before = world.picture()
        switch = world.switch(world.path("/root/claude"))
        try:
            return switch.preflight()
        finally:
            self.assertEqual(world.picture(), before, "preflight only reads")

    def test_ready(self):
        self.assertFalse(self.preflight())

    def refused(self, text, change=None, **more):
        with self.assertRaisesRegex(cd.Refused, text):
            self.preflight(change, **more)

    def test_refusals(self):
        def second(world):
            world.roots[False]["containers"]["d" * 64] = dict(foreign(), Id="d" * 64, Name="/other", running=True,
                                                              manual=False)

        self.refused("not ready", lambda w: setattr(w, "ready", False))
        self.refused("more than one", second)
        self.refused("cannot be moved", container=foreign(Image="nginx:latest"))
        self.refused("not running", lambda w: w.stop_unit("claudebot.service"))
        self.refused("box.py", lambda w: w.put("/root/claude/bot/box.py", "x = 1\n"))
        self.refused("free space", lambda w: setattr(w, "free_space", 5 * cd.GB))
        self.refused("exists already", lambda w: w.put(cd.NEW_HOME + "/x", "y"))
        self.refused("tar is missing", lambda w: os.unlink(w.path("/usr/bin/tar")))
        self.refused("mounted", lambda w: w.put("/proc/self/mountinfo",
                                                "2 1 8:1 / %s/projects/d rw - ext4 x rw\n" % cd.HOME))
        self.refused("not finished", lambda w: w.put(cd.JOURNAL, json.dumps({"result": None, "data": {}})))

    def test_files_of_another_user(self):
        def change(world):
            world.put("/etc/passwd", "claudebot:x:4:4::/home/claudebot:/bin/bash\n")

        self.refused("not owned by claudebot", change)


class CommandTests(Case):
    def test_docker_from_the_clone(self):
        world = self.world()
        self.assertEqual(world.switch(world.path("/root/claude")).start(), "done", world.text(cd.LOG))
        self.assertTrue([c for c in world.calls if c[0] == "systemd-run"])
        self.assertEqual(world.text("/usr/local/sbin/claudebot-docker"),
                         world.text("/root/claude/system/claudebot-docker"))
        # typed again: only new files and the self test
        del world.calls[:]
        self.assertEqual(world.switch(world.path("/root/claude")).start(), "done")
        self.assertFalse([c for c in world.calls if c[0] == "systemd-run" or "restart" in c])

    def test_refresh(self):
        world = self.finished()
        world.put("/root/claude/system/claudebot-firewall", "new\n")
        world.put(cd.DROPIN, "old\n")
        del world.roots[True]["images"]["claudebot-work:1"]
        world.switch(world.path("/root/claude")).refresh()
        self.assertEqual(world.text(cd.FIREWALL), "new\n")
        self.assertIn("CLAUDEBOT_RUN", world.text(cd.DROPIN))
        self.assertIn("claudebot-work:1", world.roots[True]["images"])
        self.assertEqual(world.unknown, [])
        with self.assertRaisesRegex(cd.Refused, "off"):
            self.world().switch().refresh()

    def test_idle(self):
        world = self.world()
        for journal, code in ((None, 0), ({"result": "done"}, 0), ({"result": "undone"}, 0),
                              ({"result": None}, 1), ({"result": "stuck"}, 1)):
            if journal:
                world.put(cd.JOURNAL, json.dumps(journal))
            before, calls = world.picture(), len(world.calls)
            self.assertEqual(cd.main(["idle"], world.switch().m), code, journal)
            self.assertEqual((world.picture(), len(world.calls)), (before, calls))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(cd.main(["x"]), 2)
        self.assertNotIn("idle", errors.getvalue())

    def test_only_listed_paths_are_removed(self):
        world = self.world()
        machine = world.switch().m
        for path in (cd.HOME, "/var/lib/claudebot", cd.FOREIGN, cd.FOLDER):
            with self.assertRaises(cd.Refused):
                machine.remove(path)

    def test_main(self):
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(cd.main([]), 2)
            self.assertEqual(cd.main(["run"]), 2)
            with mock.patch.object(os, "geteuid", return_value=1000):
                self.assertEqual(cd.main(["recover"]), 1)
            world = self.world()
            with mock.patch("signal.signal"), mock.patch("os.umask"):
                self.assertEqual(cd.main(["nodocker"], world.switch().m), 1)
                self.assertEqual(cd.main(["run", "nodocker"], world.switch().m), 1)
                self.assertEqual(cd.main(["selftest"], world.switch().m), 1)
        self.assertIn("nothing to go back: containers are off", errors.getvalue())

    def test_the_real_machine(self):
        machine = cd.Machine(self.folder)
        self.assertEqual(machine.call("echo", "a")[1], "a\n")
        with self.assertRaisesRegex(cd.Refused, r"^false failed \(code 1\)$"):
            machine.call("/bin/false", "secret")
        machine.pipe(["echo", "x"], ["cat"])
        with self.assertRaises(cd.Refused):
            machine.pipe(["false"], ["cat"])
        with mock.patch.object(os, "chown"):
            machine.write("/a/b", b"1", 0o600)
        self.assertEqual(machine.read("/a/b"), b"1")
        self.assertIsNone(machine.read("/a/none"))
        machine.lock("/lock")
        with self.assertRaisesRegex(cd.Refused, "busy"):
            cd.Machine(self.folder).lock("/lock")
        machine.unlock("/lock")

    def test_recover_unit(self):
        with open(os.path.join(fake_machine.ROOT, "system", cd.RECOVER_UNIT), encoding="utf-8") as f:
            unit = f.read()
        self.assertIn("ConditionPathExists=" + cd.JOURNAL, unit)
        self.assertIn(cd.PROGRAMS[0][1] + " recover", unit)


del Loops       # only its subclasses run

if __name__ == "__main__":
    unittest.main()
