#!/usr/bin/env python3
"""Starts and ends programs for the bot. Usage: box.py SOCKET

A program of its own, never imported by bot.py. It dials the Unix socket (SOCK_SEQPACKET) that the bot serves and
takes one JSON object for each packet. stdin, stdout and stderr of a program are real pipes: they are made here and
the bot's ends go over the socket. Whatever goes wrong, every start, end, used and sweep is answered. Arguments and
environment are never logged.

It also reads and writes files for the bot, below a root folder and without following a link there. Contents travel
as sealed memory files, several requests run at the same time. Paths are never logged.

Sections: processes, families, leftovers, files, box, command line.
Only the standard library.
"""
import collections
import errno
import fcntl
import hashlib
import json
import os
import queue
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

# claudebot-container starts only programs with this line
CONTAINER = 1
VERSION = 2
MESSAGE = 256 * 1024
DIAL = 60.0       # so long the bot may take to listen
KEPT = 1000       # ended programs stay known, Stop must still reach their families
GRACE = 5.0       # for each program when the bot is gone
WORKERS = 4       # file requests at once; a slow disk never delays a start or a stop
FILE_OPS = ("look", "list", "write", "make", "remove")
FILE_MAX = 64 * 1024 * 1024    # all contents of one request
BIG = 256 * 1024 * 1024        # above this a digest is made of size and time, else one file blocks for minutes
PIECE = 1024 * 1024
NAMES = 128 * 1024             # so much JSON a list may take
LOCK_WAIT = 5.0
UMASK = 0o22                   # main() reads the real one
INSIDE = False                 # in Claude's container; main() reads it
LATER = "/etc/git-policy/git-later"
LATER_FIRST = 60.0             # so long after the start its first run
LATER_EVERY = 300.0
LATER_LIMIT = 600.0
SEALS = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL
closed_area = "/"              # the bot's state folder, set by main(); until then every root is refused


def log(what, error):
    """Only the type of an error: its text may hold arguments."""
    print("box:", what, type(error).__name__, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- processes

def processes():
    """{pid: (parent, start, CPU seconds, state)} of everything that runs, from one pass over /proc."""
    out, tick = {}, os.sysconf("SC_CLK_TCK")
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", "rb") as f:
                    raw = f.read()
                x = raw[raw.rindex(b")") + 2:].split()    # the name before may contain anything
                # with the children that have ended: a build is many short processes
                out[int(name)] = int(x[1]), int(x[19]), sum(map(int, x[11:15])) / tick, x[0].decode()
            except (OSError, ValueError, IndexError):    # it has just ended
                continue
    return out


def below(table, pid):
    """The pids of all descendants of a process, without itself."""
    children = {}
    for child, entry in table.items():
        children.setdefault(entry[0], []).append(child)
    out, seen, todo = [], {pid}, collections.deque([pid])
    while todo:
        for child in children.get(todo.popleft(), []):
            if child not in seen:
                seen.add(child)
                out.append(child)
                todo.append(child)
    return out


# ---------------------------------------------------------------- families

def offspring(proc, table, tree):
    """{pid: start} of what a run started: with tree its descendants, always all that carry its key."""
    found = set(below(table, proc.pid)) if tree else set()
    if proc.key:    # orphans and sessions of their own still have it in their environment
        entry = f"BOT_KEY={proc.key}".encode()
        for pid in table:
            try:
                with open(f"/proc/{pid}/environ", "rb") as f:
                    if entry in f.read().split(b"\0"):
                        found.add(pid)
            except OSError:
                continue
    return {pid: table[pid][1] for pid in found
            if pid in table and pid not in (os.getpid(), proc.pid) and table[pid][3] not in ("Z", "X")}


def end_family(proc, seen):
    """End what is left of a stopped run; the start time tells a reused pid from the noted process."""
    for sig, wait in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 0)):
        table = processes()
        seen.update(offspring(proc, table, False))    # by key only: the pid of the dead Claude may be reused

        def left():
            return [pid for pid, start in seen.items()
                    if pid in table and table[pid][1] == start and table[pid][3] not in ("Z", "X")]
        if not left():
            return
        for pid in left():
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        end = time.monotonic() + wait
        while time.monotonic() < end and left():
            time.sleep(0.1)
            table = processes()


def signal_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def terminate(proc, grace=8, family=False):
    """End the whole process group, including children that outlive Claude; with family also its commands."""
    # Before the signal: orphans lose their parent. A reaped pid may be someone else's, then only the key counts.
    seen = offspring(proc, processes(), proc.returncode is None) if family else {}
    signal_group(proc.pid, signal.SIGTERM)
    try:
        proc.wait(grace)
    except subprocess.TimeoutExpired:
        pass
    signal_group(proc.pid, signal.SIGKILL)
    proc.wait()
    if family:
        end_family(proc, seen)


# ---------------------------------------------------------------- leftovers

class Left:
    """A program of a box that died: not our child, known by pid and start time. The pid may be unknown."""

    def __init__(self, pid, start, key):
        self.pid, self.start, self.key = pid, start, key

    @property
    def returncode(self):
        entry = self.pid and processes().get(self.pid)
        return None if entry and entry[1] == self.start and entry[3] not in ("Z", "X") else 0

    def wait(self, timeout=2.0):
        end = time.monotonic() + timeout
        while self.returncode is None:
            if time.monotonic() > end:
                raise subprocess.TimeoutExpired("", timeout)
            time.sleep(0.05)


def sweep(left):
    """End what the box before has left: [[pid or None, start, key or None], ...]."""
    def one(proc):
        try:
            if proc.returncode is None:
                terminate(proc, 2, bool(proc.key))
            elif proc.key:
                end_family(proc, {})
        except Exception as e:
            log("sweep failed:", e)

    threads = [threading.Thread(target=one, args=(Left(*entry),), daemon=True) for entry in left]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(8)


# ---------------------------------------------------------------- files

def parts_of(path):
    """The names of a path below a root; "" is the root itself."""
    if not isinstance(path, str):
        raise ValueError("not a path")
    parts = path.split("/") if path else []
    if any(part in ("", ".", "..") or "\0" in part for part in parts):
        raise ValueError("not a path below the root")
    return parts


def below_root(path):
    """(folders, name) of something below the root, never the root itself."""
    parts = parts_of(path)
    if not parts:
        raise ValueError("the root itself")
    return parts[:-1], parts[-1]


def one_name(name):
    if len(parts_of(name)) != 1:
        raise ValueError("not a single name")
    return name


def check_root(real):
    """No root may be, hold or lie in the state folder of the bot."""
    if os.path.commonpath((real, closed_area)) in (real, closed_area):
        raise PermissionError(errno.EACCES, "not a project folder")


def root_of(root):
    if not isinstance(root, str) or not os.path.isabs(root):
        raise ValueError("not a root")
    return root


def enter(root, parts, make=False):
    """A descriptor of the folder root/parts. The root may be a link, nothing below it. A NotADirectoryError
    says with .link whether a link was in the way."""
    fd = os.open(root_of(root), os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        check_root(os.readlink(f"/proc/self/fd/{fd}"))
        for part in parts:
            if make:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                deeper = os.open(part, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            except NotADirectoryError as e:
                e.link = stat.S_ISLNK(os.lstat(part, dir_fd=fd).st_mode)
                raise
            os.close(fd)
            fd = deeper
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_file(name, folder):
    """For reading; only a regular file, a fifo must not hang."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
    except BaseException:
        os.close(fd)
        raise
    return fd


def copy(source, target, at=0, length=FILE_MAX):
    """Up to length bytes from at; returns how many there were."""
    done = 0
    while done < length:
        piece = memoryview(os.pread(source, min(PIECE, length - done), at + done))
        if not piece:
            break
        done += len(piece)
        while piece:
            piece = piece[os.write(target, piece):]
    return done


def body_of(fds):
    """The one descriptor that came with a request: a regular file that is not too large."""
    if len(fds) != 1:
        raise ValueError("one descriptor is needed")
    info = os.fstat(fds[0])
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("not a regular file")
    if info.st_size > FILE_MAX:
        raise OSError(errno.EFBIG, os.strerror(errno.EFBIG))
    return fds[0]


def file_digest(fd, kind):
    digest = hashlib.new(kind)
    at = 0
    while True:
        piece = os.pread(fd, PIECE, at)
        if not piece:
            return digest.hexdigest()
        digest.update(piece)
        at += len(piece)


def content_digest(name, folder, info):
    """What is there now, as the bot has always noted it."""
    try:
        if stat.S_ISLNK(info.st_mode):
            return hashlib.sha1(os.readlink(name, dir_fd=folder).encode("utf-8", "replace")).hexdigest()
        if not stat.S_ISREG(info.st_mode):
            return "other"
        if info.st_size > BIG:
            return f"big:{info.st_size}:{info.st_mtime_ns}"
        fd = open_file(name, folder)
        try:
            return file_digest(fd, "sha1")
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return "unreadable"


def look(root, path, start, limit, body, digest=False):
    """The entry of one path. With limit the content of a file is added to body."""
    entry = dict(kind="", size=0, mtime=0, mode=0, at=0, length=0, errno=0, digest="")
    parts = parts_of(path)
    name = parts[-1] if parts else "."
    if type(start) is not int or type(limit) is not int or limit < 0:
        raise ValueError("start and limit are whole numbers")
    try:
        folder = enter(root, parts[:-1])
    except FileNotFoundError:
        entry.update(digest="gone" if digest else "")
        return entry
    except OSError as e:
        if e.errno not in (errno.ENOTDIR, errno.ELOOP):
            raise
        # a file in the way: the path is not there; a link in the way is not followed
        way = "other" if getattr(e, "link", False) else "gone"
        entry.update(kind="blocked", digest=way if digest else "")
        return entry
    try:
        try:
            info = os.lstat(name, dir_fd=folder)
        except FileNotFoundError:
            entry.update(digest="gone" if digest else "")
            return entry
        kinds = ((stat.S_ISREG, "file"), (stat.S_ISDIR, "dir"), (stat.S_ISLNK, "link"))
        entry["kind"] = next((kind for test, kind in kinds if test(info.st_mode)), "other")
        if digest:
            entry["digest"] = content_digest(name, folder, info)
        elif limit and entry["kind"] == "file":
            try:
                fd = open_file(name, folder)
                try:
                    info = os.fstat(fd)
                    size = info.st_size
                    at = start if 0 <= start <= size else max(0, size + start) if start < 0 else 0
                    length = min(limit, size - at)
                    before = os.lseek(body, 0, os.SEEK_CUR)
                    if before + length > FILE_MAX:
                        raise OverflowError
                    try:
                        entry.update(at=at, length=copy(fd, body, at, length))
                    except OSError:
                        os.ftruncate(body, before)    # no half content: the lengths must add up
                        os.lseek(body, before, os.SEEK_SET)
                        raise
                finally:
                    os.close(fd)
            except OSError as e:
                entry["errno"] = e.errno or errno.EIO
            except OverflowError:
                raise OSError(errno.EFBIG, os.strerror(errno.EFBIG)) from None
        entry.update(size=info.st_size, mtime=max(0, info.st_mtime_ns), mode=stat.S_IMODE(info.st_mode))
        return entry
    finally:
        os.close(folder)


def kind_of(item):
    """The kind of an entry of os.scandir."""
    if item.is_symlink():
        try:
            return "linked" if item.is_dir() else "link"
        except OSError:
            return "link"
    if item.is_dir(follow_symlinks=False):
        return "dir"
    return "file" if item.is_file(follow_symlinks=False) else "other"


def listing(root, path, make, deep, skip, limit):
    """[[name, kind, level], ...] of a folder, with deep also of its folders (level 1) except hidden ones and
    skip. The order and what limit counts are those of the bot's scan()."""
    parts = parts_of(path)
    if type(limit) is not int or limit < 0 or not isinstance(skip, list):
        raise ValueError("limit or skip")
    if make:
        check_root(os.path.realpath(root_of(root)))    # before anything is made
        os.makedirs(root, exist_ok=True)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    base = enter(root, parts)
    try:
        top = os.open(".", flags, dir_fd=base)
    finally:
        os.close(base)
    try:
        names, folders, seen, size = [], [None], 0, 0
        for folder in folders:    # grows while it is read: the top level first
            level = 0 if folder is None else 1
            fd = top
            try:
                if level:
                    fd = os.open(folder, flags | os.O_NOFOLLOW, dir_fd=top)
                with os.scandir(fd) as items:
                    for item in items:
                        seen += 1
                        if seen > limit:
                            return names
                        kind = kind_of(item)
                        row = [item.name, kind, level]
                        size += len(json.dumps(row)) + 2
                        if size > NAMES:
                            return names
                        names.append(row)
                        if deep and not level and kind == "dir" and not item.name.startswith(".") \
                                and item.name not in skip:
                            folders.append(item.name)
            except OSError:
                if not level:
                    raise
            finally:
                if fd != top:
                    os.close(fd)
        return names
    finally:
        os.close(top)


def present(name, folder):
    """sha256 of the file, "" if there is none; OSError if it is no regular file."""
    try:
        fd = open_file(name, folder)
    except FileNotFoundError:
        return ""
    try:
        return file_digest(fd, "sha256")
    finally:
        os.close(fd)


def take_lock(name, folder):
    """A descriptor that holds the lock, or None when someone else keeps it."""
    fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, 0o600,
                 dir_fd=folder)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        end = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() > end:
                    os.close(fd)
                    return None
                time.sleep(0.02)
    except BaseException:
        os.close(fd)
        raise


def write(root, path, body, expect, mode, lock):
    """Replace a file durably if it still is what expect says ("" = not there): "ok", "changed" or "locked"."""
    parts, name = below_root(path)
    if not isinstance(expect, str) or not (mode is None or type(mode) is int and 0 <= mode <= 0o777):
        raise ValueError("expect or mode")
    if lock is not None:
        one_name(lock)
    folder = enter(root, parts, True)    # missing folders below the root are made
    held, tmp = None, None
    try:
        if lock is not None:
            held = take_lock(lock, folder)
            if held is None:
                return "locked"
        if present(name, folder) != expect:
            return "changed"
        new = "." + name.lstrip(".")[:100] + "." + secrets.token_hex(6) + ".tmp"
        try:    # a file without a name: a box.py that is killed now leaves nothing behind
            fd = os.open(".", os.O_RDWR | os.O_TMPFILE | os.O_CLOEXEC, 0o600, dir_fd=folder)
        except OSError as e:
            if e.errno not in (errno.EOPNOTSUPP, errno.EISDIR, errno.EINVAL):
                raise
            fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                         dir_fd=folder)
            tmp = new
        try:
            copy(body, fd)
            if expect:
                try:
                    mode = stat.S_IMODE(os.lstat(name, dir_fd=folder).st_mode)
                except FileNotFoundError:
                    return "changed"
            elif mode is None:
                mode = 0o666 & ~UMASK
            os.fchmod(fd, mode)
            os.fsync(fd)
            if present(name, folder) != expect:
                return "changed"
            if not tmp:    # the complete file gets its name; only a replacement needs one in between
                first = new if expect else name
                try:
                    os.link(f"/proc/self/fd/{fd}", first, dst_dir_fd=folder)
                    tmp = new if expect else None
                except FileExistsError:
                    return "changed"
                except OSError as e:
                    if e.errno not in (errno.EPERM, errno.EOPNOTSUPP):
                        raise
                    named = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                                    dir_fd=folder)    # a file system without links
                    tmp = new
                    try:
                        copy(fd, named)
                        os.fchmod(named, mode)
                        os.fsync(named)
                    finally:
                        os.close(named)
        finally:
            os.close(fd)
        if expect:
            os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
            tmp = None
        elif tmp:    # a link never replaces what has appeared meanwhile
            try:
                os.link(tmp, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
            except FileExistsError:
                return "changed"
            except OSError as e:
                if e.errno not in (errno.EPERM, errno.EOPNOTSUPP):
                    raise
                try:    # a file system without links
                    os.lstat(name, dir_fd=folder)
                    return "changed"
                except FileNotFoundError:
                    os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
                    tmp = None
            if tmp:
                os.unlink(tmp, dir_fd=folder)
                tmp = None
        own = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=folder)    # O_PATH cannot fsync
        try:
            os.fsync(own)
        finally:
            os.close(own)
        return "ok"
    finally:
        if tmp:
            try:
                os.unlink(tmp, dir_fd=folder)
            except OSError as e:
                log("temporary file stays:", e)
        if held is not None:
            os.close(held)
        os.close(folder)


def remove(root, path):
    """A file, a link itself or a whole folder; missing is fine."""
    parts, name = below_root(path)
    try:
        folder = enter(root, parts)
    except FileNotFoundError:
        return
    try:
        if stat.S_ISDIR(os.lstat(name, dir_fd=folder).st_mode):
            shutil.rmtree(name, dir_fd=folder)
        else:
            os.unlink(name, dir_fd=folder)
    except FileNotFoundError:
        pass
    finally:
        os.close(folder)


def make_folder(root, path):
    """One new folder, which must not exist."""
    parts, name = below_root(path)
    folder = enter(root, parts)
    try:
        os.mkdir(name, dir_fd=folder)
    finally:
        os.close(folder)


def sealed(fd):
    """Nothing can change what was written into this memory file."""
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, SEALS)


def memory():
    return os.memfd_create("box", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)


# ---------------------------------------------------------------- box

class Box:
    """The programs of one connection to the bot."""

    def __init__(self, link):
        self.link = link
        self.guard = threading.Lock()    # the tables only
        self.live = {}
        self.old = collections.OrderedDict()
        self.ending = []                 # threads of "end"
        self.jobs = queue.Queue()        # file requests with their descriptors
        self.workers = 0

    def send(self, fds=(), **message):
        try:
            socket.send_fds(self.link, [json.dumps(message).encode()], list(fds))
        except OSError:    # the bot is gone; serve() sees it too
            pass

    def start(self, m, fds=()):
        mine, theirs, folder, proc = [], [], None, None
        try:
            try:
                put = m.get("put")
                if put is not None:    # a file for the program, in its temporary folder
                    if not m.get("temp"):
                        raise ValueError("put needs temp")
                    one_name(put)
                    body = body_of(fds)
                if m.get("temp"):
                    folder = tempfile.mkdtemp(prefix="claudebot-")
                if put is not None:
                    target = os.open(os.path.join(folder, put), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    try:
                        copy(body, target)
                    finally:
                        os.close(target)
                stdin = subprocess.DEVNULL
                if m.get("in"):
                    stdin, write = os.pipe()
                    mine.append(stdin)
                    theirs.append(write)
                read, stdout = os.pipe()
                theirs.append(read)
                mine.append(stdout)
                stderr = {"out": subprocess.STDOUT, "null": subprocess.DEVNULL}.get(m["err"])
                if stderr is None:
                    read, stderr = os.pipe()
                    theirs.append(read)
                    mine.append(stderr)
                proc = subprocess.Popen(m["args"], cwd=folder or m.get("cwd"), env={**os.environ, **m["env"]},
                                        stdin=stdin, stdout=stdout, stderr=stderr, start_new_session=True)
                proc.key, proc.reaper = m.get("key"), None
                ident = m["id"]
                try:    # still there even if it has ended: nobody has waited for it yet
                    with open(f"/proc/{proc.pid}/stat", "rb") as f:
                        raw = f.read()
                    born = int(raw[raw.rindex(b")") + 2:].split()[19])
                except (OSError, ValueError, IndexError):
                    born = 0
                with self.guard:
                    self.live[ident] = proc
            except Exception as e:    # always an answer, else the bot takes the box for hung
                if proc:
                    signal_group(proc.pid, signal.SIGKILL)
                    proc.wait()
                if folder:
                    shutil.rmtree(folder, True)
                known = isinstance(e, OSError) and e.errno
                self.send(op="failed", re=m.get("id"), errno=e.errno if known else None,
                          text=e.strerror if known else str(e), file=e.filename if known else None)
                return
            self.send(theirs, op="started", re=ident, pid=proc.pid, start=born)
            reaper = threading.Thread(target=self.reap, args=(ident, proc, folder), daemon=True)
            try:
                reaper.start()
                proc.reaper = reaper
            except RuntimeError as e:    # no thread: nobody would see it end
                log("no thread:", e)
                signal_group(proc.pid, signal.SIGKILL)
                self.reap(ident, proc, folder)
        finally:
            for fd in mine + theirs:
                os.close(fd)

    def reap(self, ident, proc, folder):
        code = proc.wait()
        with self.guard:
            self.live.pop(ident, None)
            self.old[ident] = proc
            while len(self.old) > KEPT:
                self.old.popitem(last=False)
        if folder:
            shutil.rmtree(folder, True)
        self.send(op="exit", id=ident, code=code)

    def find(self, ident):
        with self.guard:
            return self.live.get(ident) or self.old.get(ident)

    def end(self, m):
        try:
            proc = self.find(m["id"])
            if proc:
                terminate(proc, m["grace"], m["family"])
                if proc.reaper:
                    proc.reaper.join(5)    # "exit" goes out before "done"
        except Exception as e:
            log("end failed:", e)
        finally:
            self.send(op="done", re=m.get("re"))

    def used(self, m):
        used = {}
        try:
            table = processes()
            for ident in m["ids"]:
                proc = self.find(ident)
                if proc:
                    used[str(ident)] = sum(table[pid][2] for pid in below(table, proc.pid))
        finally:
            self.send(op="done", re=m.get("re"), used=used)

    def file(self, m, fds):
        """One file request: always one answer, every descriptor closed."""
        out = []
        try:
            try:
                answer = self.answer(m, fds, out)
            except Exception as e:    # only the type is logged, and only of what nobody expects
                if isinstance(e, OSError) and e.errno:
                    code, text = e.errno, e.strerror
                else:
                    bad = isinstance(e, (ValueError, TypeError, KeyError))
                    code, text = errno.EINVAL if bad else errno.EIO, "bad request" if bad else type(e).__name__
                    if not bad:
                        log("file request failed:", e)
                self.send(op="failed", re=m.get("re"), errno=code, text=text)
                return
            self.send(answer[1], op="done", re=m.get("re"), **answer[0])
        finally:
            for fd in fds + out:
                os.close(fd)

    def answer(self, m, fds, out):
        """(fields, descriptors to send); what is made for the answer goes into out."""
        op = m["op"]
        if op == "look":
            paths, digest = m["paths"], m.get("digest", False)
            if not isinstance(paths, list) or len(paths) > (20 if digest else 100):
                raise ValueError("too many paths")
            out.append(memory())
            found = [look(m["root"], path, start, limit, out[0], digest) for path, start, limit in paths]
            sealed(out[0])
            return {"found": found}, out if any(entry["length"] for entry in found) else []
        if op == "list":
            return {"names": listing(m["root"], m.get("path", ""), m.get("make", False), m.get("deep", False),
                                     m.get("skip", []), m.get("limit", 2000))}, []
        if op == "write":
            state = write(m["root"], m["path"], body_of(fds), m["expect"], m.get("mode"), m.get("lock"))
            return {"state": state}, []
        (make_folder if op == "make" else remove)(m["root"], m["path"])
        return {}, []

    def work(self):
        while True:
            job = self.jobs.get()
            try:
                self.file(*job)
            finally:
                self.jobs.task_done()

    def handle(self, m, fds):
        """One request. A file request takes its descriptors over, all others are closed here."""
        try:
            self.dispatch(m, fds)
        finally:
            for fd in fds:
                os.close(fd)

    def dispatch(self, m, fds):
        op = m["op"]
        if op in FILE_OPS:
            taken = fds[:]
            fds.clear()
            if self.workers:
                self.jobs.put((m, taken))
            else:    # no thread: late, but answered
                self.file(m, taken)
        elif op == "start":
            self.start(m, fds)
        elif op == "signal":
            proc = self.find(m["id"])
            if proc:
                signal_group(proc.pid, m["sig"])
        elif op == "end":
            thread = threading.Thread(target=self.end, args=(m,), daemon=True)
            try:
                thread.start()
            except RuntimeError:    # no thread: late, but answered
                self.end(m)
                return
            self.ending = [t for t in self.ending if t.is_alive()] + [thread]
        elif op == "used":
            self.used(m)
        elif op == "sweep":
            try:
                sweep(m["left"])
            finally:
                self.send(op="done", re=m.get("re"))

    def serve(self):
        """Work until the bot is gone, then end everything."""
        for _ in range(WORKERS):
            try:
                threading.Thread(target=self.work, daemon=True).start()
                self.workers += 1
            except RuntimeError as e:
                log("no thread:", e)
        self.send(op="hello", version=VERSION)
        reset = False
        while True:
            try:
                data, extra, flags, _ = self.link.recvmsg(MESSAGE + 1, socket.CMSG_SPACE(4), socket.MSG_CMSG_CLOEXEC)
            except ConnectionResetError:    # the bot closed with answers unread; its requests are still there
                if reset:
                    break
                reset = True
                continue
            except OSError:
                break
            fds = []
            for level, kind, raw in extra:
                if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                    fds.extend(memoryview(raw[:len(raw) // 4 * 4]).cast("i"))
            if flags & socket.MSG_CTRUNC:    # more descriptors than anyone sends: none counts
                for fd in fds:
                    os.close(fd)
                fds = []
            if not data:
                for fd in fds:
                    os.close(fd)
                break
            try:
                m = json.loads(data)
            except Exception as e:
                log("request failed:", e)
                for fd in fds:
                    os.close(fd)
                continue
            if reset and not (isinstance(m, dict) and m.get("op") in FILE_OPS):    # nothing new is started
                for fd in fds:
                    os.close(fd)
                continue
            try:
                self.handle(m, fds)
            except Exception as e:
                log("request failed:", e)
        self.close()

    def close(self):
        with self.guard:
            live = list(self.live.values())

        def one(proc):
            try:
                terminate(proc, GRACE, bool(proc.key))
                if proc.reaper:
                    proc.reaper.join(2)    # it removes the temporary folder
            except Exception as e:
                log("end failed:", e)

        threads = [threading.Thread(target=one, args=(proc,), daemon=True) for proc in live]
        for thread in threads:
            thread.start()
        for thread in threads + self.ending:
            thread.join(GRACE + 5)
        end = time.monotonic() + GRACE
        while self.jobs.unfinished_tasks and time.monotonic() < end:    # a write leaves nothing half done
            time.sleep(0.02)


# ---------------------------------------------------------------- command line

def deferred():
    """In the container no timer of the system makes the commits that wait for the evening."""
    wait = LATER_FIRST
    while True:
        time.sleep(wait)
        wait = LATER_EVERY
        try:
            if os.access(LATER, os.X_OK):
                subprocess.run([LATER, "run"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=LATER_LIMIT)
        except Exception as e:
            log("git-later:", e)


def main(path):
    global UMASK, INSIDE, closed_area
    UMASK = os.umask(0o22)    # before any thread
    os.umask(UMASK)
    closed_area = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    INSIDE = os.environ.get("CLAUDEBOT_CONTAINER") == "1"
    ended = []
    if INSIDE:    # the bot may be away for long: wait for it, until the container is stopped
        signal.signal(signal.SIGTERM, lambda *_: ended.append(True))
        try:
            threading.Thread(target=deferred, daemon=True).start()
        except RuntimeError as e:
            log("no thread:", e)
    end = time.monotonic() + DIAL
    while not ended:
        link = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        link.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 2 * MESSAGE)
        try:
            link.connect(path)
            break
        except OSError:
            link.close()
            if not INSIDE and time.monotonic() > end:
                return 1
            time.sleep(0.5)
    else:
        return 0

    def stop(*_):
        try:
            link.shutdown(socket.SHUT_RD)    # serve() reads the end and tidies up
        except OSError:
            pass

    # Python runs a handler between two steps of the main thread: a signal that arrives just before it waits
    # in recvmsg would be seen only with the next request. The wakeup pipe is written at once.
    woken, wake = os.pipe()
    os.set_blocking(wake, False)
    signal.set_wakeup_fd(wake)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if ended:    # stopped between the connection and the new handler
        return 0

    def watch():
        while os.read(woken, 1)[0] not in (signal.SIGTERM, signal.SIGINT):
            pass
        stop()

    try:
        threading.Thread(target=watch, daemon=True).start()
    except RuntimeError as e:    # the handlers alone
        log("no thread:", e)
    Box(link).serve()
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 2:
        code = main(sys.argv[1])
    else:
        print("usage: box.py SOCKET", file=sys.stderr)
        code = 2
    sys.stderr.flush()
    os._exit(code)    # threads may still run
