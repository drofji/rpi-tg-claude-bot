"""Stand-in for the term bot's approval socket."""
import json
import socket
import threading
import time


class FakeTermbot:
    """mode: ok, disabled, hang, garbage, huge, error (every op but hello) or drop (after submit).
    state and exit_codes are what "status" answers; error is the code of mode "error"."""

    def __init__(self, path, mode="ok"):
        self.path, self.mode, self.error = str(path), mode, "unavailable"
        self.state, self.exit_codes = "pending", []
        self.calls, self.submitted = [], []
        self.closed = threading.Event()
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
                self.calls.append(request)
                op = request["op"]
                if op == "submit":
                    self.submitted.append(request)
                if self.mode == "hang":
                    self.closed.wait(30)
                elif self.mode == "garbage":
                    connection.sendall(b"not json\n")
                elif self.mode == "huge":
                    connection.sendall(json.dumps({"ok": True, "v": 1, "enabled": True,
                                                   "x": "x" * 70000}).encode() + b"\n")
                elif self.mode == "drop" and op == "submit":
                    return
                else:
                    connection.sendall(json.dumps(self.answer(op)).encode() + b"\n")
            except (OSError, ValueError):
                pass

    def answer(self, op):
        if op == "hello":
            return {"ok": True, "v": 1, "enabled": self.mode != "disabled"}
        if self.mode == "error":
            return {"ok": False, "error": self.error}
        if op == "submit":
            return {"ok": True, "id": f"req-{len(self.submitted)}"}
        if op == "status":
            return {"ok": True, "state": self.state, "exit_codes": self.exit_codes}
        return {"ok": True}

    def of(self, op):
        return [c for c in self.calls if c["op"] == op]

    def close(self):
        self.closed.set()
        self.server.close()
        time.sleep(0)
