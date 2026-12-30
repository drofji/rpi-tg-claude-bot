"""A small stand-in for the Telegram Bot API, on a free local port."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def nesting(text):
    """Why Telegram refuses the tags of this HTML: a quote in a quote, or anything in code."""
    open_ = []
    for closing, name in re.findall(r"<(/?)(blockquote|pre|code|b|i|a|u|s)\b[^>]*>", text):
        if closing:
            if not open_ or open_.pop() != name:
                return "Bad Request: can't parse entities: unmatched tag"
            continue
        if name == "blockquote" and name in open_:
            return "Bad Request: can't parse entities: nested blockquote"
        if "code" in open_ or "pre" in open_ and not (name == "code" and open_[-1] == "pre"):
            return "Bad Request: can't parse entities: a tag inside code"
        open_.append(name)
    return "Bad Request: can't parse entities: unclosed tag" if open_ else None


def styles(markup):
    """The colour of each inline button, None without one, in reading order."""
    return [b.get("style") for row in markup.get("inline_keyboard", []) for b in row]


class FakeTelegram:
    def __init__(self):
        self.calls = []        # (method, params) of every successful call
        self.history = []      # like calls without getUpdates, never cleared by a test
        self.updates = []
        self.faults = {}       # method -> list of "429", "502", "drop", "400"
        self.files = {}        # file_id -> bytes
        self.delays = {}       # file_id or method -> seconds before the answer
        self.cond = threading.Condition()
        self.next_update = 1
        self.next_message = 100
        self.chat = {}         # message id -> what the user sees: from, text, buttons, keyboard
        self.no_style = False  # True: refuse button colours, as an old Bot API would
        self.refused = []      # (method, description) of refused calls
        self.unedited = []     # (len(history), message id) of every text edit that failed
        self.taps = []         # (len(history), callback data): when the user tapped
        self.reject = None     # refuse new messages whose text contains this
        self.reject_edit = None    # refuse edits whose new text contains this
        self.keyboard = None   # (message id, button texts) the client shows below the chat
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, code, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                file_id = self.path.rsplit("/", 1)[-1]
                time.sleep(fake.delays.get(file_id, 0))
                self.reply(200, fake.files.get(file_id, b""), "application/octet-stream")

            def do_POST(self):
                method = self.path.rsplit("/", 1)[-1]
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.headers["Content-Type"].startswith("application/json"):
                    params = json.loads(raw)
                else:
                    params = {"body": raw.decode("utf-8", "replace")}
                with fake.cond:
                    queue = fake.faults.get(method)
                    fault = queue.pop(0) if queue else None
                if fault == "drop":
                    self.close_connection = True
                    return
                if fault == "429":
                    return self.reply(429, {"ok": False, "description": "Too Many Requests",
                                            "parameters": {"retry_after": 0.05}})
                if fault == "502":
                    return self.reply(502, b"<html>Bad Gateway</html>", "text/html")
                if fault and method == "editMessageText":
                    with fake.cond:
                        fake.unedited.append((len(fake.history), params.get("message_id")))
                if fault == "400":
                    return self.reply(400, {"ok": False, "description": "Bad Request"})
                refused = fake.refusal(method, params)
                if refused:
                    with fake.cond:
                        fake.refused.append((method, refused))
                        if method == "editMessageText":
                            fake.unedited.append((len(fake.history), params.get("message_id")))
                    return self.reply(400, {"ok": False, "description": refused})
                result = fake.result(method, params)
                time.sleep(fake.delays.get(method, 0))    # the call hangs
                self.reply(200, {"ok": True, "result": result})

        class Server(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass    # a bot that is stopped drops its connections

        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def refusal(self, method, params):
        """Why the real Telegram would refuse to change a message, or None."""
        markup = params.get("reply_markup", {})
        if self.no_style and (any(styles(markup)) or any(b.get("style") for row in markup.get("keyboard", [])
                                                         for b in row if isinstance(b, dict))):
            return "Bad Request: BUTTON_STYLE_INVALID"
        if params.get("parse_mode") == "HTML" and nesting(params.get("text", "")):
            return nesting(params["text"])
        if method == "sendMessage" and self.reject and self.reject in params.get("text", ""):
            return "Bad Request: refused"
        if method == "editMessageText" and self.reject_edit and self.reject_edit in params.get("text", ""):
            return "Bad Request: refused"
        with self.cond:
            message = self.chat.get(params.get("message_id"))
            if method in ("editMessageText", "editMessageReplyMarkup", "deleteMessage") and message:
                if message["deleted"]:
                    return "Bad Request: message not found"
                if message["keyboard"] and method != "deleteMessage":
                    return "Bad Request: message can't be edited"

    def track(self, method, params):
        markup = params.get("reply_markup", {})
        if method in ("sendMessage", "sendDocument"):
            self.chat[self.next_message] = {
                "from": "bot", "text": params.get("text", "(file)"), "deleted": False,
                "buttons": markup.get("inline_keyboard", []), "keyboard": "keyboard" in markup,
                "silent": bool(params.get("disable_notification"))
                or 'name="disable_notification"\r\n\r\ntrue' in params.get("body", ""),
                "styles": styles(markup)}
            if "keyboard" in markup:    # like a client: the newest one is shown
                self.keyboard = (self.next_message, [[b["text"] for b in row] for row in markup["keyboard"]])
            return
        message = self.chat.get(params.get("message_id"))
        if not message:
            return
        if method == "deleteMessage":
            message["deleted"] = True
            if self.keyboard and self.keyboard[0] == params["message_id"]:
                self.keyboard = None    # it goes with its message
        elif method.startswith("editMessage"):
            message["text"] = params.get("text", message["text"])
            message["buttons"] = markup.get("inline_keyboard", [])
            message["styles"] = styles(markup)

    def user_message(self, text):
        with self.cond:
            self.next_message += 1
            self.chat[self.next_message] = {"from": "user", "text": text, "deleted": False,
                                            "buttons": [], "keyboard": False}
            return self.next_message

    def visible(self, sender=None):
        """What is in the chat now, oldest first: (message id, message)."""
        with self.cond:
            return [(i, dict(m)) for i, m in sorted(self.chat.items())
                    if not m["deleted"] and sender in (None, m["from"])]

    def result(self, method, params):
        with self.cond:
            if method == "getUpdates":
                end = time.time() + min(params.get("timeout", 0), 0.1)
                while True:
                    found = [u for u in self.updates if u["update_id"] >= params.get("offset", 0)]
                    if found or time.time() >= end:
                        break
                    self.cond.wait(end - time.time())
                self.calls.append((method, params))
                return found
            if method in ("sendMessage", "sendDocument"):
                self.next_message += 1
                params["message_id_sent"] = self.next_message
            self.calls.append((method, params))
            self.history.append((method, params))
            self.track(method, params)
            self.cond.notify_all()
            if method == "getFile":
                return {"file_path": f"files/{params['file_id']}"}
            return {"message_id": self.next_message}

    def push(self, **update):
        with self.cond:
            update["update_id"] = self.next_update
            self.next_update += 1
            self.updates.append(update)
            if "callback_query" in update:
                self.taps.append((len(self.history), update["callback_query"]["data"]))
            self.cond.notify_all()

    def texts(self, *methods):
        methods = methods or ("sendMessage", "editMessageText")
        with self.cond:
            return [p["text"] for m, p in self.calls if m in methods]

    def of(self, method):
        with self.cond:
            return [p for m, p in self.calls if m == method]
