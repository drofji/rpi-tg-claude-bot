"""A computer for system/claudebot-docker, without root and without Docker: a folder is the
file system, Docker, systemd and the users are small models. Files are real and tar, find
and tee really run (without setpriv). An unknown command fails the test."""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True


def load(name):
    path = os.path.join(ROOT, "system", name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


cd = load("claudebot-docker")

HA = "ghcr.io/home-assistant/home-assistant:stable"
HA_ID = "a1" * 32
HA_IMAGE = "sha256:" + "b2" * 32
GB = 1 << 30
OWN_UNITS = ("claudebot-firewall.service", "claudebot-kb.service", "claudebot-claude.service", cd.RECOVER_UNIT)


class PowerCut(BaseException):
    """The computer is off; nothing runs after it."""


def mounts_of(host):
    found = []
    for bind in host.get("Binds") or []:
        source, target, *mode = bind.split(":")
        found.append({"Type": "bind", "Source": source, "Destination": target, "RW": mode != ["ro"],
                      "Propagation": "rprivate"})
    return found


def network_of(host):
    mode = host.get("NetworkMode")
    ports = {name: [{"HostIp": "", "HostPort": b["HostPort"]} for b in bindings]
             for name, bindings in (host.get("PortBindings") or {}).items()}
    return {"Networks": {"bridge" if mode == "default" else mode: {}}, "Ports": ports}


def host_ha():
    return {"Binds": ["/srv/ha:/config", "/etc/localtime:/etc/localtime:ro"], "NetworkMode": "host",
            "Privileged": True, "Devices": [{"PathOnHost": "/dev/ttyUSB0", "PathInContainer": "/dev/ttyUSB0"}],
            "RestartPolicy": {"Name": "unless-stopped"}, "UsernsMode": "", "Runtime": "runc",
            "IpcMode": "private", "AutoRemove": False, "Memory": 0}


def bridge_ha():
    return {"Binds": ["/srv/ha:/config"], "NetworkMode": "bridge",
            "PortBindings": {"8123/tcp": [{"HostIp": "", "HostPort": "8123"}]},
            "RestartPolicy": {"Name": "always"}, "Dns": [], "CapAdd": ["NET_ADMIN"]}


def foreign(host=None, **config):
    host = host or host_ha()
    return {"Id": HA_ID, "Name": "/homeassistant", "Image": HA_IMAGE, "RestartCount": 0,
            "Config": dict({"Hostname": HA_ID[:12], "Image": HA, "Env": ["TZ=Europe/Berlin", "SECRET=hidden"],
                            "Labels": {"io.hass.type": "core"}}, **config),
            "HostConfig": host, "Mounts": mounts_of(host), "NetworkSettings": network_of(host)}


class World:
    def __init__(self, folder, container=None, mapped=False, running=True):
        self.root = folder
        self.now = 1_800_000_000
        self.uid, self.gid = os.getuid(), os.getgid()
        self.machines = []
        self.calls = []
        self.unknown, self.removed_old = [], False
        self.fail = self.cut_before = self.cut_after = None
        self.count = 0
        self.hit = False
        self.entered_at_hit = False
        self.bot_ok = self.selftest_ok = self.ready = True
        self.ha_ok = self.old_ok = True     # the moved container runs; the old one comes back
        self.live_ok = True
        self.on_live = None     # called once, when the bot first runs with the containers
        self.free_space = 500 * GB
        self.bot_activates = "ok"
        self.units = {"docker.service": [True, True], "claudebot.service": [True, True],
                      "git-later.timer": [True, True], "git-later.service": [False, False]}
        self.loaded_dropin = False
        self.bot_mode = "host"
        self.table = False
        self.daemon_up = True
        self.mapped = mapped
        self.roots = {False: {"containers": {}, "images": {}, "networks": set()},
                      True: {"containers": {}, "images": {}, "networks": set()}}
        if container:
            here = self.roots[mapped]
            here["images"][container["Config"]["Image"]] = HA_IMAGE
            here["containers"][container["Id"]] = dict(container, running=running, manual=not running)
        self.build_files(mapped)

    # ----- the files

    def path(self, name):
        return os.path.join(self.root, name.lstrip("/"))

    def put(self, name, text, mode=0o644):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(self.path(name), mode)

    def text(self, name):
        try:
            with open(self.path(name), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def build_files(self, mapped):
        self.put("/etc/passwd", "root:x:0:0:root:/root:/bin/sh\n"
                 "claudebot:x:%d:%d::/home/claudebot:/bin/bash\n" % (self.uid, self.gid))
        for kind in ("uid", "gid"):
            extra = "dockremap:296608:65536\n" if mapped else ""
            self.put("/etc/sub" + kind, "root:100000:65536\nclaudebot:165536:65536\ntermbot:231072:65536\n" + extra)
        if mapped:
            self.put("/etc/passwd", self.text("/etc/passwd") + "dockremap:x:990:990::/nonexistent:/bin/false\n")
            self.put("/etc/docker/daemon.json", '{"userns-remap": "default"}\n')
        else:
            self.put("/etc/docker/daemon.json", '{"log-driver": "journald"}\n')
        home = cd.HOME
        self.put(home + "/projects/demo/run.sh", "#!/bin/sh\necho hi\n", 0o755)
        self.put(home + "/projects/demo/notes.txt", "notes\n")
        os.symlink("notes.txt", self.path(home + "/projects/demo/link"))
        self.put(home + "/.claude/projects/x.jsonl", '{"a": 1}\n', 0o600)
        self.put(home + "/.claude.json", "{}\n", 0o600)
        self.put(home + "/.ssh/id_ed25519", "not a key\n", 0o600)
        self.put(home + "/.secrets", "stays\n", 0o600)
        self.put(home + "/Downloads/big.bin", "stays too\n")
        self.put(cd.BOT_STATE + "/kb/know.db", "database\n", 0o600)
        self.put(cd.BOT_STATE + "/kb/know.db-wal", "wal\n", 0o600)
        self.put(cd.BOT_STATE + "/kb/backups/know.db.1", "backup\n", 0o600)
        self.put(cd.BOT_STATE + "/kb/run.sock", "a socket\n")
        self.put(cd.BOT_STATE + "/kb/know.lock", "")
        self.put(cd.CURRENT + "/kb.py", "CONTAINER = 1\n")
        self.put(cd.UPDATE_STATUS, json.dumps({"state": "idle"}, indent=1))
        self.put(cd.UNITS + "/claudebot.service", "[Service]\n")
        self.put("/proc/self/mountinfo", "1 0 8:1 / / rw - ext4 /dev/root rw\n")
        for tool in cd.TOOLS:
            self.put("/usr/bin/" + tool, "", 0o755)
        # fixed time stamps: two worlds must give the same picture
        for where in (home, cd.BOT_STATE):
            for folder, dirs, files in os.walk(self.path(where)):
                for entry in dirs + files:
                    os.utime(os.path.join(folder, entry), ns=(1_700_000_000_123_456_789,) * 2,
                             follow_symlinks=False)

    def clone(self):
        """A copy of the parts of the repository that the switch reads."""
        where = self.path("/root/claude")
        for name in ("system", "docker"):
            shutil.copytree(os.path.join(ROOT, name), os.path.join(where, name), dirs_exist_ok=True)
        self.put("/root/claude/system/claudebot-selftest", "#!/usr/bin/python3 -I\n", 0o755)
        self.put("/root/claude/bot/bot.py", 'RUN = os.environ.get("CLAUDEBOT_RUN")\n')
        for name in ("kb.py", "box.py"):
            self.put("/root/claude/bot/" + name, "CONTAINER = 1\n")
        return where

    # ----- failures

    def effect(self, action):
        self.count += 1
        number = self.count
        if number in (self.fail, self.cut_before):
            self.hit = True
            self.entered_at_hit = os.path.lexists(self.path(cd.DROPIN))
            if number == self.fail:
                raise cd.Refused("injected")
            raise PowerCut
        result = action()
        if number == self.cut_after:
            self.hit = True
            self.entered_at_hit = os.path.lexists(self.path(cd.DROPIN))
            raise PowerCut
        return result

    def arm(self, fail=None, before=None, after=None):
        self.count, self.hit = 0, False
        self.fail, self.cut_before, self.cut_after = fail, before, after

    def switch(self, source=None):
        self.release()      # a new switch is a new process: the locks of the one before are free
        machine = FakeMachine(self)
        self.machines.append(machine)
        return cd.Switch(machine, source)

    def release(self):
        for machine in self.machines:
            for path in list(machine.locks):
                machine.unlock(path)
        self.machines = []

    def reboot(self):
        """The power goes off and comes back: only what is enabled runs again."""
        self.release()
        for state in self.units.values():
            state[0] = False
        self.table, self.bot_mode = False, None
        for root in self.roots.values():
            for c in root["containers"].values():
                c["running"] = False
        self.loaded_dropin = os.path.lexists(self.path(cd.DROPIN))
        if self.enabled("claudebot-firewall.service"):
            self.start_unit("claudebot-firewall.service")
        self.units["docker.service"][0] = True
        self.start_daemon()
        for name in ("claudebot.service", "git-later.timer"):
            if self.units[name][1]:
                self.start_unit(name)

    # ----- systemd

    def unit(self, name):
        if name not in self.units and os.path.exists(self.path(cd.UNITS + "/" + name)):
            self.units[name] = [False, False]
        return self.units.get(name)

    def enabled(self, name):
        return bool(self.units.get(name, [False, False])[1])

    def start_unit(self, name):
        unit = self.unit(name)
        if unit is None:
            return 5
        unit[0] = True
        if name == "claudebot.service":
            self.bot_mode = "containers" if self.loaded_dropin else "host"
            if self.loaded_dropin:
                if self.on_live:
                    work, self.on_live = self.on_live, None
                    work(self)
                for other in ("claudebot-kb.service", "claudebot-claude.service"):
                    self.start_unit(other)
        elif name == "claudebot-firewall.service":
            self.table = True
        elif name in ("claudebot-kb.service", "claudebot-claude.service"):
            own = name[:-len(".service")]
            if not os.path.exists(self.path("/usr/local/bin/claudebot-container")) or not self.mapped:
                unit[0] = False
                return 1
            root = self.roots[self.mapped]
            root["networks"].update(["claudebot-claude"])
            root["containers"][own] = {"Id": own, "Name": "/" + own, "Image": "sha256:own", "Config": {},
                                       "HostConfig": {}, "running": True, "manual": False}
        return 0

    def stop_unit(self, name):
        unit = self.unit(name)
        if unit is None:
            return 5
        unit[0] = False
        if name == "claudebot.service":
            self.bot_mode = None
            for other in ("claudebot-kb.service", "claudebot-claude.service"):
                if self.unit(other) and self.units[other][0]:
                    self.stop_unit(other)
        elif name in ("claudebot-kb.service", "claudebot-claude.service"):
            own = self.roots[self.mapped]["containers"].get(name[:-len(".service")])
            if own:
                own["running"] = False
        return 0

    def systemctl(self, args):
        word, names = args[0], list(args[1:])
        if word == "daemon-reload":
            self.loaded_dropin = os.path.lexists(self.path(cd.DROPIN))
            for name in OWN_UNITS:
                if name in self.units and not os.path.exists(self.path(cd.UNITS + "/" + name)):
                    del self.units[name]
            return 0, ""
        if word == "reset-failed":
            return 0, ""
        if word == "show":
            name, prop = names[0], names[2]
            active = bool(self.units.get(name, [False])[0])
            if prop == "LoadState":
                return 0, ("loaded" if self.unit(name) is not None else "not-found") + "\n"
            if prop == "ActiveState":
                return 0, ("active" if active else "inactive") + "\n"
            assert prop == "StatusText", prop
            return 0, ("polling" if active and self.bot_ok else "starting" if active else "") + "\n"
        if word == "is-active":
            active = bool(self.units.get(names[0], [False])[0])
            return (0, "active\n") if active else (3, "inactive\n")
        if word == "is-enabled":
            return (0, "enabled\n") if self.enabled(names[0]) else (1, "disabled\n")
        code = 0
        for name in names:
            if word == "start":
                code = self.start_unit(name) or code
            elif word == "stop":
                code = self.stop_unit(name) or code
            elif word == "restart":
                assert name == "docker.service", name
                code = self.restart_daemon()
            elif word in ("enable", "disable"):
                if self.unit(name) is None:
                    code = 1
                else:
                    self.units[name][1] = word == "enable"
            else:
                raise AssertionError("systemctl " + word)
        return code, ""

    # ----- Docker

    def wants_mapping(self):
        text = self.text(cd.DAEMON)
        return bool(text) and "userns-remap" in json.loads(text)

    def start_daemon(self):
        self.daemon_up, self.mapped = True, self.wants_mapping()
        for c in self.roots[self.mapped]["containers"].values():
            policy = (c.get("HostConfig") or {}).get("RestartPolicy", {}).get("Name")
            c["running"] = policy == "always" or policy == "unless-stopped" and not c["manual"]
        if not self.ha_ok:
            for root in self.roots.values():
                for c in root["containers"].values():
                    if c["Id"] != HA_ID:
                        c["running"] = False

    def restart_daemon(self):
        for root in self.roots.values():
            for c in root["containers"].values():
                c["running"] = False
        self.start_daemon()
        return 0

    def find_container(self, what):
        containers = self.roots[self.mapped]["containers"]
        for key, c in containers.items():
            if what in (key, c["Name"].lstrip("/")):
                return key, c
        return None, None

    def docker(self, args, data):
        if not self.daemon_up:
            return 1, ""
        here = self.roots[self.mapped]
        images, containers = here["images"], here["containers"]
        word = args[0]

        def image_of(ref):
            return images.get(ref) or (ref if ref in images.values() else None)

        if word == "info":
            options = ["name=seccomp,profile=builtin"] + (["name=userns"] if self.mapped else [])
            return 0, json.dumps({"ServerVersion": "26.1.5", "SecurityOptions": options})
        if word == "ps":
            label = args[args.index("--filter") + 1][len("label="):] if "--filter" in args else None
            lines = []
            for key, c in containers.items():
                if label:
                    name, _, value = label.partition("=")
                    found = (c["Config"].get("Labels") or {}).get(name)
                    if found is None or value and found != value:
                        continue
                lines.append(key if label else "%s %s" % (key, c["Name"].lstrip("/")))
            return 0, "".join(line + "\n" for line in lines)
        if args[:2] == ("image", "inspect"):
            found = image_of(args[-1])
            if not found:
                return 1, ""
            if "--format" in args:
                return 0, found + "\n"
            return 0, json.dumps([{"Id": found, "Size": GB}])
        if args[:2] == ("container", "inspect"):
            _, c = self.find_container(args[2])
            if not c:
                return 1, ""
            shown = {k: v for k, v in c.items() if k not in ("running", "manual")}
            return 0, json.dumps([dict(shown, State={"Running": c["running"]})])
        if args[:2] == ("image", "rm"):
            for ref in args[2:]:
                images.pop(ref, None)
            return 0, ""
        if args[:2] == ("network", "rm"):
            here["networks"].discard(args[2])
            return 0, ""
        if word == "build":
            images[args[2]] = "sha256:" + hashlib.sha256(data).hexdigest()
            return 0, ""
        if word == "save":
            found = {ref: i for ref, i in images.items() if args[3] in (ref, i)}
            assert found, "save of a missing image " + args[3]
            with open(args[2], "w", encoding="utf-8") as f:
                json.dump(found, f)
            return 0, ""
        if word == "load":
            with open(args[2], encoding="utf-8") as f:
                images.update(json.load(f))
            return 0, ""
        if word == "tag":
            images[args[2]] = args[1]
            return 0, ""
        if word == "diff":
            return 0, "C /tmp\nA /tmp/x\n"
        if word in ("stop", "start", "rm"):
            code = 0
            for what in [a for a in args[1:] if not a.startswith("--") and not a.isdigit()]:
                key, c = self.find_container(what)
                if not c:
                    code = 1
                    continue
                if word == "rm":
                    if key == HA_ID:
                        self.removed_old = True
                        raise AssertionError("the old container is removed")
                    del containers[key]
                else:
                    c["running"] = word == "start" and (self.old_ok if key == HA_ID else self.ha_ok)
                    c["manual"] = word == "stop"
            return code, ""
        raise AssertionError("unknown docker command: " + " ".join(args))

    def create(self, name, body):
        assert self.daemon_up and self.mapped, "created without user mapping"
        here = self.roots[True]
        if self.find_container(name)[1]:
            raise cd.Refused("the name is taken")
        image = here["images"].get(body["Image"]) or (body["Image"] if body["Image"] in here["images"].values()
                                                      else None)
        assert image, "no image " + body["Image"]
        new_id = hashlib.sha256((name + str(len(self.calls))).encode()).hexdigest()
        config = {k: v for k, v in body.items() if k != "HostConfig"}
        config.setdefault("Hostname", new_id[:12])
        host = body["HostConfig"]
        here["containers"][new_id] = {"Id": new_id, "Name": "/" + name, "Image": image, "RestartCount": 0,
                                      "Config": config, "HostConfig": host, "Mounts": mounts_of(host),
                                      "NetworkSettings": network_of(host), "running": False, "manual": False}
        return new_id

    # ----- everything that counts

    def tree(self, name):
        top = self.path(name)
        if not os.path.lexists(top):
            return None
        found = {}
        for folder, dirs, files in os.walk(top):
            for entry in dirs + files:
                full = os.path.join(folder, entry)
                info = os.lstat(full)
                where = os.path.relpath(full, top)
                mode = stat.S_IMODE(info.st_mode)
                if stat.S_ISLNK(info.st_mode):
                    found[where] = ("link", os.readlink(full), info.st_mtime_ns)
                elif stat.S_ISDIR(info.st_mode):
                    found[where] = ("folder", mode)
                else:
                    with open(full, "rb") as f:
                        data = f.read()
                    # OLD-COPY.txt is written anew by a run, every other time stamp is kept
                    found[where] = ("file", mode, data, 0 if entry == "OLD-COPY.txt" else info.st_mtime_ns)
        return found

    def picture(self):
        running = {}
        for mapped, root in self.roots.items():
            running[mapped] = sorted(
                (c["Name"], c["Image"], (c.get("HostConfig") or {}).get("UsernsMode") or "", mapped == self.mapped)
                for c in root["containers"].values() if c["running"])
        old = self.roots[False]["containers"].get(HA_ID)
        names = ("docker.service", "claudebot.service", "git-later.timer", *OWN_UNITS)
        return {
            "units": {n: tuple(self.units.get(n, [False, False])) for n in names},
            "bot": self.bot_mode, "dropin": self.text(cd.DROPIN), "daemon": self.text(cd.DAEMON),
            "docker": (self.daemon_up, self.mapped), "running": running, "old": bool(old),
            "home": self.tree(cd.HOME), "new_home": self.tree(cd.NEW_HOME), "new_kb": self.tree(cd.NEW_KB),
            "staging": [os.path.lexists(self.path(p)) for p in (cd.NEW_HOME + ".new", cd.NEW_KB + ".new",
                                                                cd.IMAGES_DIR, *cd.USER_TREES)],
            "database": self.tree(cd.BOT_STATE + "/kb"), "files": [self.text(p) for p in cd.OWN if p != cd.DAEMON],
            "update": json.loads(self.text(cd.UPDATE_STATUS))["state"], "table": self.table,
        }


class FakeMachine(cd.Machine):
    def __init__(self, world):
        super().__init__(world.root, clock=lambda: world.now, sleep=self.pass_time)
        self.world = world

    def pass_time(self, seconds):
        self.world.now += seconds

    def chown(self, full, uid, gid):
        pass

    def free(self, path):
        return self.world.free_space

    def sync(self):
        pass

    def write(self, *args, **kwargs):
        return self.world.effect(lambda: cd.Machine.write(self, *args, **kwargs))

    def mkdir(self, *args, **kwargs):
        return self.world.effect(lambda: cd.Machine.mkdir(self, *args, **kwargs))

    def rename(self, old, new):
        return self.world.effect(lambda: cd.Machine.rename(self, old, new))

    def remove(self, path):
        return self.world.effect(lambda: cd.Machine.remove(self, path))

    def pipe(self, reader, writer, timeout=60):
        assert reader[0] == writer[0] == "setpriv", (reader, writer)
        assert reader[4] == writer[4] == "tar", (reader, writer)
        return self.world.effect(lambda: cd.Machine.pipe(self, reader[4:], writer[4:], timeout))

    def docker(self, *args, data=None, timeout=120, ok=(0,)):
        def run():
            self.world.calls.append(("docker", *args))
            code, text = self.world.docker(args, data)
            if ok is not None and code not in ok:
                raise cd.Refused("docker failed")
            return code, text
        return self.world.effect(run)

    def create(self, name, body):
        return self.world.effect(lambda: self.world.create(name, body))

    def call(self, *args, data=None, timeout=120, ok=(0,), env=None):
        def run():
            self.world.calls.append(args)
            code, text = self.run_command(list(args), data)
            if ok is not None and code not in ok:
                raise cd.Refused("%s failed" % os.path.basename(args[0]))
            return code, text
        return self.world.effect(run)

    def run_command(self, args, data):
        world = self.world
        program, rest = args[0], args[1:]
        if program == "systemctl":
            return world.systemctl(rest)
        if program == cd.UPDATE and rest == ["activate"]:
            world.start_unit("claudebot.service")
            return 0, "result: %s\n" % world.bot_activates
        if program == "useradd":
            world.put("/etc/passwd", world.text("/etc/passwd") +
                      "%s:x:%d:%d::/nonexistent:/usr/sbin/nologin\n" % (rest[-1], world.uid, world.gid))
            return 0, ""
        if program == "usermod":
            first, last = map(int, rest[1].split("-"))
            name = "/etc/sub" + ("uid" if rest[0] == "--add-subuids" else "gid")
            world.put(name, world.text(name) + "%s:%d:%d\n" % (rest[2], first, last - first + 1))
            return 0, ""
        if program == "systemd-tmpfiles":
            assert os.path.isfile(rest[1]), rest
            return 0, ""
        if program == cd.FIREWALL:
            assert os.path.exists(world.path(cd.FIREWALL)), "the firewall program is not there"
            if rest == ["check"]:
                return (0 if world.table else 1), ""
            assert rest == ["remove"], rest
            world.table = False
            return 0, ""
        if program == cd.SELFTEST and rest in (["apart"], ["live"]):
            if rest == ["apart"]:
                assert world.bot_mode is None, "the self test plays the bot while the bot runs"
            elif not world.live_ok:
                return 1, ""
            return (0 if world.selftest_ok else 1), ""
        if program == "python3" and rest[-1:] == ["ready"]:
            return (0, "Ready for containers: yes\n") if world.ready else (2, "stop  memory control is off\n")
        if program == "systemd-run":
            assert rest[-2] == "run" and rest[-1] in ("docker", "nodocker"), rest
            getattr(world.switch(), rest[-1])()
            return 0, ""
        if program == "setpriv":
            inner = args[4:]
            if inner[0] in ("find", "tee", "rm", "rmdir", "mkdir", "mv", "chmod"):
                done = subprocess.run(inner, input=data or b"", capture_output=True, timeout=60)
                return done.returncode, done.stdout.decode()
            if inner[0] == "python3" and inner[3] == "--check":
                return (0 if os.path.isfile(os.path.join(inner[-1], "know.db")) else 1), ""
        world.unknown.append(args)
        raise AssertionError("unknown command: %r" % args)

    def answers(self, port):
        containers = self.world.roots[self.world.mapped]["containers"].values()
        return any(c["running"] and "NetworkSettings" in c for c in containers) and port == 8123

    def ports(self, container):
        return [8123, 40000]
