"""Stand-in for the admin socket of the knowledge service (bot/kb.py)."""
import json
import os
import socket
import threading
from pathlib import Path


class FakeKb:
    """mode: ok, hang, garbage, refuse (never works) or busy (try again).
    Fill records, areas_, saved_ids, saved_records and block_answer with what the service is to answer;
    refuse_body refuses events with that text in their body."""

    def __init__(self, path, mode="ok"):
        self.path, self.mode = str(path), mode
        self.calls, self.runs, self.audit, self.refs, self.tasks = [], [], [], {}, {}
        self.records, self.areas_, self.saved_ids, self.saved_records = [], [], [], []
        self.replaced = []
        self.block_answer, self.refuse_body, self.doubts = {"records": [], "findings": []}, None, {}
        self.lock = threading.Lock()
        self.closed = threading.Event()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(connection,), daemon=True).start()

    def handle(self, connection):
        with connection:
            try:
                data = b""
                while b"\n" not in data:
                    part = connection.recv(65536)
                    if not part:
                        return
                    data += part
                request = json.loads(data)
                with self.lock:
                    # What #21's code of the bot says about itself and its runs is kept apart.
                    (self.runs if request["op"] in ("ping", "register", "end") else self.calls).append(request)
                if self.mode == "hang":
                    self.closed.wait(30)
                elif self.mode == "garbage":
                    connection.sendall(b"not json\n")
                elif self.mode in ("refuse", "busy"):
                    found = {"ok": False, "error": self.mode, "retry": self.mode == "busy"}
                    connection.sendall(json.dumps(found).encode() + b"\n")
                else:
                    with self.lock:
                        found = self.answer(dict(request))
                    connection.sendall(json.dumps(found).encode() + b"\n")
            except (OSError, ValueError):
                pass

    def once(self, ref, entry):
        """One audit entry for each ref."""
        if ref not in self.refs:
            self.refs[ref] = len(self.audit) + 1
            self.audit.append({"id": self.refs[ref], "created": entry.pop("at", 0), "open": False, **entry})
        return self.refs[ref]

    def answer(self, request):
        op = request.pop("op")
        ref, project = request.pop("ref", None), request.get("project")
        offset, limit = request.get("offset", 0), min(request.get("limit", 6), 20)
        if op in ("register", "end"):
            return {"ok": True}
        if op in ("event", "resolve") and request.get("author", "bot") not in ("bot", "checker"):
            return {"ok": False, "error": "author", "retry": False}
        if op == "event":
            if self.refuse_body and self.refuse_body in request.get("body", ""):
                return {"ok": False, "error": "refused text", "retry": False}
            kind = request.get("kind", "event")
            return {"ok": True, "id": self.once(ref, {**request, "ref": ref, "open": kind == "finding"})}
        if op == "resolve":
            found = [e for e in self.audit if e["open"] and e["project"] == project
                     and e.get("task") == request.get("task") and e["ref"].startswith("bot:")]
            for entry in found:
                entry["open"] = False
            self.once(ref, {**request, "kind": "resolve", "ref": ref})
            return {"ok": True, "ids": [e["id"] for e in found]}
        if op == "task":
            self.tasks[(project, request["num"])] = request
            return {"ok": True}
        if op == "block":
            return {"ok": True, **self.block_answer}
        if op == "saved":
            return {"ok": True, "ids": self.saved_ids, "records": self.saved_records, "replaced": self.replaced}
        if op == "areas":
            return {"ok": True, "areas": self.areas_[offset:offset + limit], "total": len(self.areas_),
                    "findings": sum(e["open"] for e in self.audit), "doubts": len(self.doubts)}
        if op == "records":
            found = [r for r in self.records
                     if all(request.get(k) in (None, r.get(k)) for k in ("area", "task"))
                     and request.get("q", "").lower() in f"{r.get('title')} {r.get('short')}".lower()]
            return {"ok": True, "total": len(found), "records": found[offset:offset + limit]}
        if op == "record":
            found = next((r for r in self.records if r["id"] == request["id"]), None)
            return {"ok": True, "record": found} if found else {"ok": False, "error": "unknown", "retry": False}
        if op == "audit":
            found = [e for e in reversed(self.audit) if e["project"] == project
                     and request.get("task") in (None, e.get("task")) and (e["open"] or not request.get("open"))]
            return {"ok": True, "total": len(found), "entries": found[offset:offset + limit]}
        if op == "doubt":
            record = next((r for r in self.records if r["id"] == request["id"]), None)
            if not record:
                return {"ok": False, "error": "unknown", "retry": False}
            record["doubt"] = True
            return {"ok": True, "id": self.doubts.setdefault(request["id"], len(self.doubts) + 1)}
        if op == "ping":
            return {"ok": True, "version": "fake", "format": 1, "records": len(self.records)}
        return {"ok": False, "error": "unknown call", "retry": False}

    def of(self, op):
        with self.lock:
            return [c for c in self.calls if c["op"] == op]

    def titles(self):
        with self.lock:
            return [e["title"] for e in self.audit]

    def close(self):
        self.closed.set()
        try:
            self.server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.server.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass
