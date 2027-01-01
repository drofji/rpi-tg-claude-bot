#!/usr/bin/env python3
"""Stand-in for the claude CLI. Words in the prompt select the behaviour."""
import json
import os
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

# The real bot.py as a tool; the tests hand over its compiled code, as compiling takes most of a start.
# As Claude does it: the tool of the bot that runs the chat (a test may run a copy).
BOT = os.environ.get("BOT_TOOL") or str(Path(__file__).resolve().parent.parent / "bot" / "bot.py")
RUN_CODE = """import marshal, sys
code, sys.argv = sys.argv[1], sys.argv[2:]
with open(code, "rb") as f:
    exec(marshal.load(f), {"__name__": "__main__", "__file__": sys.argv[0], "__builtins__": __builtins__})
"""
BOT_TOOL = [sys.executable, "-I", BOT]
if os.environ.get("FAKE_BOT_CODE"):
    BOT_TOOL = [sys.executable, "-I", "-c", RUN_CODE, os.environ["FAKE_BOT_CODE"], BOT]

args = sys.argv[1:]
if args[:2] == ["-p", "/usage"]:
    folder = Path(os.environ["FAKE_CLAUDE_LOG"]).parent
    with open(folder / "usage.log", "a") as log:
        log.write(json.dumps({"args": args, "cwd": os.getcwd(), "files": os.listdir(".")}) + "\n")
    try:
        print((folder / "usage.out").read_text())
    except OSError:
        print(json.dumps({"type": "result", "result":
                          "Current session: 26% used \u00b7 29m of 5h \u00b7 resets Dec 25, 7:40am (Europe/Berlin)\n"
                          "Current week (all models): 8% used \u00b7 day 4 of 7 \u00b7 resets Dec 28, 12pm (Europe/Berlin)"}))
    sys.exit(0)
# The router: route.json maps a part of the message to its targets; {"error": [models]} fails these
# models, {"slow": true} waits for the file "routed".
if "--json-schema" in args:
    folder = Path(os.environ["FAKE_CLAUDE_LOG"]).parent
    model, asked = args[args.index("--model") + 1], json.loads(sys.stdin.read())
    if "message" not in asked:    # the self-review: review.json is its answer
        answer = json.loads((folder / "review.json").read_text())
        print(json.dumps({"type": "result", "total_cost_usd": 0.001, "structured_output": answer}))
        sys.exit(0)
    with open(folder / "route.log", "a") as log:
        log.write(json.dumps({"args": args, "model": model, "input": asked, "env": sorted(os.environ),
                              "cwd": os.getcwd(), "pid": os.getpid()}) + "\n")
    rules = json.loads((folder / "route.json").read_text())
    if model in rules.get("error", []):
        sys.exit(1)
    if rules.get("slow"):
        while not (folder / "routed").exists():
            time.sleep(0.02)
    text = " ".join(asked["message"].values())
    targets = next((v for k, v in rules.items() if k not in ("error", "slow") and k in text), None)
    print(json.dumps({"type": "result", "total_cost_usd": 0.001, "structured_output": {"targets": targets}}))
    sys.exit(0)
PENDING = bytearray()    # of file descriptor 0: no thread and no buffer of Python's, select() must see all
BLOCKS = ("prompt-style", "git-rules", "work-rules", "roadmap-rules", "roadmap-task", "memory-rules",
          "knowledge-rules", "task-knowledge", "project-rules", "termbot-rules", "quoted-message", "session-context",
          "task-feedback", "long-rules", "user-interrupted")
replaying = "--replay-user-messages" in args


def next_line(timeout=None):
    """The next line of stdin; "" at its end; None if nothing came within timeout."""
    while b"\n" not in PENDING:
        if timeout is not None and not select.select([0], [], [], timeout)[0]:
            return None
        found = os.read(0, 65536)
        if not found:
            return ""
        PENDING.extend(found)
    line, _, rest = bytes(PENDING).partition(b"\n")
    PENDING[:] = rest
    return line.decode()


def told(text):
    """The words of a message: the added blocks select nothing."""
    for block in BLOCKS:
        text = text.split(f"\n\n<{block}")[0]
    return text


prompt = json.loads(next_line())["message"]["content"]
words = told(prompt)
# answers.txt: a JSON list, one answer for each run in turn. Its words also count like those of the prompt.
queued_answers, answer = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("answers.txt"), None
if queued_answers.exists() and not words.startswith(("Check task", "Report the verdict", "The user tapped: commit")):
    left = json.loads(queued_answers.read_text())
    if left:
        answer = left.pop(0)
        queued_answers.write_text(json.dumps(left))
        words = f"{words}\n{answer}"
sid = args[args.index("--resume" if "--resume" in args else "--session-id") + 1]
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "prompt": prompt, "env": sorted(os.environ),
                          "roadmap": [os.environ.get("ROADMAP_DIR"), os.environ.get("ROADMAP_APPROVALS")],
                          **({"kb": [os.environ.get("KB_SOCKET"), os.environ["KB_KEY"]]} if "KB_KEY" in os.environ else {})}) + "\n")


def emit(**event):
    print(json.dumps(event), flush=True)


folder = Path.home() / ".claude" / "projects" / "fake"
folder.mkdir(parents=True, exist_ok=True)
if "limitearly" in words.split():    # refused before anything is written down
    emit(type="rate_limit_event", rate_limit_info={"status": "rejected", "resetsAt": time.time() + 3600})
    sys.exit(1)
# "unread": the first such run hangs before anything is written down.
once_unread = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("unread-once")
if "unread" in words.split() and not once_unread.exists():
    once_unread.touch()
    while True:
        time.sleep(0.05)


def record(**entry):
    with open(folder / f"{sid}.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")


def replay(content, ident=None):
    emit(type="user", isReplay=True, **({"uuid": ident} if ident else {}),
         message={"role": "user", "content": content})


passed = []    # user lines that came while the fake waited for something else


def user_line(line):
    """The message of a user line, noted in passed.log, else None."""
    found = json.loads(line)
    if found.get("type") != "user":
        return None
    with open(Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("passed.log"), "a") as log:
        log.write(json.dumps(found) + "\n")
    return found


def serve(found):
    """A message read after a result: a turn of its own."""
    content, ident = found["message"]["content"], found.get("uuid")
    record(type="user", uuid=ident, message={"content": content})
    replay(content, ident)
    emit(type="system", subtype="init")
    emit(type="result", is_error=False, result=f"answer to {told(content)}")


def serve_until(name=None):
    """Answer what is passed on until the file is there, or else until stdin ends."""
    while True:
        while passed:
            serve(passed.pop(0))
        if name and Path(os.environ["FAKE_CLAUDE_LOG"]).with_name(name).exists():
            return
        line = next_line(0.02 if name else None)
        if line == "":
            if not name:
                return
            time.sleep(0.02)
        found = user_line(line) if line else None
        if found and "deaf" not in words.split():
            passed.append(found)


record(type="user", message={"content": prompt})
if replaying:
    replay(prompt)



def use(ident, name, parent=None, **given):
    emit(type="assistant", parent_tool_use_id=parent,
         message={"content": [{"type": "tool_use", "id": ident, "name": name, "input": given}]})


def done(ident, text="ok", error=False, parent=None):
    emit(type="user", parent_tool_use_id=parent, message={"content": [
        {"type": "tool_result", "tool_use_id": ident, "content": text, "is_error": error}]})


def request(tool, given, ident="r1", **extra):
    emit(type="control_request", request_id=ident,
         request={"subtype": "can_use_tool", "tool_name": tool, "input": given, **extra})


def reply():
    """The next answer the bot writes to stdin, also noted in replies.log."""
    while True:
        line = next_line()
        found = user_line(line)
        if not found:
            break
        passed.append(found)
    response = json.loads(line)["response"]
    with open(Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("replies.log"), "a") as log:
        log.write(json.dumps(response) + "\n")
    return response


def ask(tool, extra=None, **given):
    use("a1", tool, **given)
    request(tool, given, **(extra or {}))
    response = reply()
    done("a1", error=(response.get("response") or {}).get("behavior") != "allow")


def wait_for(name):
    release = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name(name)
    while not release.exists():
        time.sleep(0.02)


def tasks(*items):
    emit(type="system", subtype="background_tasks_changed",
         tasks=[{"task_id": i, "task_type": "local_bash", "description": d} for i, d in items])


def question(text, *labels, many=False, header=""):
    return {"question": text, "header": header, "multiSelect": many,
            "options": [{"label": x, "description": f"about {x}"} for x in labels]}


def suggestion(*contents):
    return {"permission_suggestions": [{"type": "addRules", "behavior": "allow", "destination": "localSettings",
                                        "rules": [{"toolName": "Bash", "ruleContent": c} for c in contents]}]}


def limits(five, seven=0.08):
    now = int(time.time())
    windows = {"five_hour": {"utilization": five, "resetsAt": now + 3 * 3600 + 630, "status": "allowed"},
               "seven_day": {"utilization": seven, "resetsAt": now + 3 * 86400 + 8 * 3600 + 600,
                             "status": "allowed"}}
    emit(type="rate_limit_event", rate_limit_info={"status": "allowed", "rateLimitType": "five_hour",
                                                   "resetsAt": now + 3 * 3600 + 630, "unifiedWindows": windows})


# init.json: tools and MCP servers of the init event; "earlycompact": compacted before the first answer.
start = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("init.json")
if start.exists():
    emit(type="system", subtype="init", **json.loads(start.read_text()))
if "earlycompact" in words:
    emit(type="system", subtype="compact_boundary", compact_metadata={"pre_tokens": 5})
# Refused before the first answer, with or without the time of the reset.
if {"limitnow", "limitopen"} & set(words.split()):
    info = {"status": "rejected"}
    if "limitnow" in words.split():
        info["resetsAt"] = time.time() + 3600
    emit(type="rate_limit_event", rate_limit_info=info)
    sys.exit(1)
use("t0", "Bash", command="ls")
# "termsubmit" hands the request in termbot.json to the real tool, "termsubmit2" twice.
if {"termsubmit", "termsubmit2"} & set(words.split()):
    box = Path(os.environ["FAKE_CLAUDE_LOG"]).parent
    for _ in range(2 if "termsubmit2" in words.split() else 1):
        given = (box / "termbot.json").read_text()
        ran = subprocess.run([*BOT_TOOL, "--termbot", "submit"], input=given, text=True,
                             capture_output=True)
        with open(box / "termbot.log", "a") as log:
            log.write(json.dumps([ran.returncode, ran.stdout.strip(), os.environ.get("BOT_KEY")]) + "\n")
# "offerprojects" hands each list in offer.json (one per line) to the real tool.
if "offerprojects" in words.split():
    box = Path(os.environ["FAKE_CLAUDE_LOG"]).parent
    for given in (box / "offer.json").read_text().splitlines():
        ran = subprocess.run([*BOT_TOOL, "--projects", "offer"], input=given, text=True,
                             capture_output=True)
        with open(box / "offer.log", "a") as log:
            log.write(json.dumps([ran.returncode, ran.stdout.strip(), os.environ.get("BOT_KEY")]) + "\n")
for word in words.split():
    # taskadd:TITLE adds a task through the real tool, in the order of the words with roadmapplan.
    if word.startswith("taskadd:"):
        subprocess.run([*BOT_TOOL, "--roadmap", "add"], text=True, capture_output=True,
                       input=json.dumps({"title": word.split(":", 1)[1], "distinct": True}))
    # roadmapplan:ID and roadmapdone:ID call the real tool, as Claude would.
    if word.startswith(("roadmapplan:", "roadmapdone:")):
        kind, ident = word.split(":")
        command = [*BOT_TOOL, "--roadmap"]
        if kind == "roadmapplan":
            subprocess.run(command + ["plan", ident], text=True, capture_output=True,
                           input=json.dumps({"goal": "Goal", "acceptance": ["works"], "steps": ["do it"]}))
        else:
            subprocess.run(command + ["done", ident, "--result", "done"], check=True, capture_output=True)
# taskdone:ID, taskstart:ID, tasknow (tasknow.json), suggest (suggest.json, one per line) and verdict:ID:ok|bad|see call
# the real tool; verdicts.txt overrides the kind of the next verdicts. All results go to task.log.
def tool(command, given=None):
    ran = subprocess.run([*BOT_TOOL, "--roadmap", *command], input=given, text=True,
                         capture_output=True)
    with open(Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("task.log"), "a") as log:
        log.write(json.dumps([command[0], ran.returncode, (ran.stdout + ran.stderr).strip(), sid,
                              os.environ.get("BOT_KEY")]) + "\n")


box = Path(os.environ["FAKE_CLAUDE_LOG"]).parent
for word in words.split():
    if word == "tasknow":
        tool(["add"], (box / "tasknow.json").read_text())
    elif word == "suggest":
        for given in (box / "suggest.json").read_text().splitlines():
            tool(["suggest"], given)
    elif word.startswith("notestep:"):
        _, ident, step = word.split(":")
        tool(["note", ident, "--step", step], "step done")
    elif word.startswith("taskdone:"):
        tool(["done", word.split(":")[1], "--result", "shipped"])
    elif word.startswith("taskstart:"):
        tool(["start", word.split(":")[1]])
    elif word.startswith("verdict:"):
        _, ident, kind = word.split(":")
        queued = box / "verdicts.txt"
        if queued.exists() and "--permission-mode" in args:
            found = queued.read_text().split()
            if found:
                kind = found[0]
                queued.write_text(" ".join(found[1:]))
        if kind != "none":
            ok = {"ok": True, "bad": False, "see": None}[kind]
            given = {"points": [{"n": 1, "ok": ok, "why": f"because {kind}"}]}
            if (box / "conflicts.json").exists():
                given["conflicts"] = json.loads((box / "conflicts.json").read_text())
            tool(["verdict", ident], json.dumps(given))
# The file "flow": the work run changes app.txt and the run the commit tap starts commits it.
if (box / "flow").exists():
    if words.startswith("The user tapped: commit"):
        # "flow" holding "listed": only the files the request names.
        named = [x for line in words.split("Commit only these files:")[-1].splitlines() if ": " in line
                 for x in line.split(": ", 1)[1].split(", ")]
        subprocess.run(["git", "add", *(named if (box / "flow").read_text() == "listed" else ["-A"])], check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "work"], check=True)
    elif args[args.index("--permission-mode") + 1] != "default" and not words.startswith("Check task"):
        Path("app.txt").write_text("two\n")
# "writefile:NAME" changes a file of the project; "needperm" and "needask" ask for something.
for word in words.split():
    if word.startswith("writefile:"):
        Path(word.split(":")[1]).write_text("made by claude\n")
if "needperm" in words.split():
    ask("Bash", command="rm -rf build", description="Remove the build folder")
if "needask" in words.split():
    ask("AskUserQuestion", questions=[question("Which colour?", "Red", "Blue")])
if "kbsave" in words.split():    # it saves something with the knowledge tools
    use("k1", "mcp__know__save", title="x")
    record = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("kbsave.json")
    if record.exists():    # really: through the MCP server of the run, as the CLI starts it
        server = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["know"]
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "save", "arguments": json.loads(record.read_text())}}
        ran = subprocess.run([server["command"], *server["args"]], input=json.dumps(call) + "\n", text=True,
                             capture_output=True, timeout=20,
                             env={k: os.path.expandvars(v) for k, v in server["env"].items()})
        record.with_name("kb.log").write_text(ran.stdout)
    done("k1")
if "gatecheck" in words.split() and words.startswith("Check task"):
    wait_for("release")
if "tools" in words:
    done("t0")
    use("t1", "TodoWrite", todos=[{"content": "Look around", "status": "completed"},
                                  {"content": "Fix the bug", "status": "in_progress"}])
    use("t2", "Bash", command="curl -H 'Authorization: Bearer abc123' https://me:hunter2@host.invalid password=pw1")
    done("t2", error=True)
    use("t3", "Edit", file_path="/x/a.py")
    done("t3")
    use("t4", "Agent", description="Search the code")
    use("s1", "Bash", parent="t4", command="grep sub-step")
    done("s1", parent="t4")
    emit(type="assistant", message={"content": [{"type": "text", "text": "Interim thought."}]})
    limits(0.25)
    # no unifiedWindows: known values stay
    emit(type="rate_limit_event", rate_limit_info={"status": "allowed", "rateLimitType": "five_hour"})
if "manysteps" in words.split():
    for n in range(300):
        use(f"m{n}", "Bash", command=f"step number {n} " + "y" * 60)
        done(f"m{n}")
if "usage80" in words:
    limits(0.85)
if "usage96" in words:
    limits(0.96)
if "usage98" in words:
    limits(0.98)
if "usage99" in words:
    limits(0.99)
if "week99" in words:
    limits(0.2, 0.99)
if "full99" in words:
    limits(0.99, 0.99)
if "week96" in words:
    limits(0.2, 0.96)
if "overage" in words.split():    # paid credits, no unifiedWindows
    emit(type="rate_limit_event", rate_limit_info={"status": "allowed", "rateLimitType": "five_hour",
                                                   "isUsingOverage": True, "resetsAt": time.time() + 3 * 3600})
# Signs of life. "mute": nothing comes until the file "speak"; with "mutealways" beside the log every run does.
beside = Path(os.environ["FAKE_CLAUDE_LOG"]).parent
# "mutecommit" beside the log: the runs of a commit tap are mute; "mutecheck": those of a checking chat.
mute_run = (beside / "mutecommit").exists() and words.startswith("The user tapped") \
    or (beside / "mutecheck").exists() and "Check task #" in (folder / f"{sid}.jsonl").read_text()
if "mute" in words.split() or (beside / "mutealways").exists() or mute_run:
    done("t0")
    wait_for("speak")
# "muteopen" and "busychild": a command in a session of its own, idle or busy; its pid goes to child.pid.
if {"muteopen", "busychild"} & set(words.split()):
    busy = "busychild" in words.split()
    command = [sys.executable, "-c", "import time\nend = time.time() + 60\nwhile time.time() < end: pass"] \
        if busy else ["sleep", "60"]
    child = subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    (beside / "child.tmp").write_text(str(child.pid))
    (beside / "child.tmp").rename(beside / "child.pid")
    wait_for("speak")
    if busy:
        child.kill()
        child.wait()
        done("t0")
# "partial": pieces of a message; "beats": only what says nothing; "retrying": the API is retried once.
if {"partial", "beats"} & set(words.split()):
    done("t0")
    while not (beside / "speak").exists():
        if "partial" in words.split():
            emit(type="stream_event", event={"type": "content_block_delta"})
        else:
            emit(type="keep_alive")
            emit(type="tool_progress", tool_use_id="t9", tool_name="Bash", parent_tool_use_id="t0",
                 elapsed_time_seconds=30)
        time.sleep(0.05)
if "retrying" in words.split():
    emit(type="system", subtype="api_retry", attempt=1)
    wait_for("speak")
if "chatty" in words.split():    # a long run: the request is far from the end of the transcript
    with open(folder / f"{sid}.jsonl", "a") as f:
        for n in range(10):
            f.write(json.dumps({"type": "assistant", "message": {"content": f"step {n}"}}) + "\n")
# "announce": says before its work how long it takes; announce.txt gives the line.
if "announce" in words.split():
    said = beside / "announce.txt"
    line = said.read_text() if said.exists() else "[[long: 40 | Look; Build; Test]]"
    emit(type="assistant", message={"content": [{"type": "text", "text": line}]})
if "slow" in words:
    if (beside / "stubborn").exists():    # the bot cannot end it at once
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    release = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("release")
    while not release.exists():
        time.sleep(0.02)
# What was passed on meanwhile is read here, unless a word says not before the answer.
read_too = ""
if replaying and "slow" in words and not {"lateread", "deaf"} & set(words.split()):
    while True:
        line = next_line(0.05)
        if not line:
            break
        passed.append(user_line(line))
    for found in passed:
        content, ident = found["message"]["content"], found.get("uuid")
        record(type="attachment", attachment={"type": "queued_command", "prompt": content, "source_uuid": ident})
        if "silentread" not in words.split():
            replay(content, ident)
            read_too += f" + {told(content)}"
    passed.clear()
    if "silentread" in words.split():
        wait_for("speak")
if "limit" in words:
    emit(type="rate_limit_event", rate_limit_info={"status": "rejected", "resetsAt": time.time() + 3600})
    sys.exit(1)
if "noresult" in words:
    print("something broke")
    sys.exit(3)
if "fail" in words:
    emit(type="result", is_error=True, result="it failed")
    sys.exit(1)
if "askperm" in words:
    ask("Bash", suggestion("mkdir abc *", "touch x"), command="mkdir abc && touch x", description="Make a folder")
if "askrule" in words:
    ask("Bash", {**suggestion("rm *"), "decision_reason_type": "rule"}, command="rm -rf build")
if "asklong" in words:
    ask("Bash", command="echo " + "x" * 5000)
if "askone" in words:
    ask("AskUserQuestion", questions=[question("Which colour?", "Red", "Blue")])
if "askmany" in words:
    ask("AskUserQuestion", questions=[question("First?", "A", "B", header="One"),
                                      question("Second?", "C", "D", "E", many=True),
                                      question("Third?", "F", "G")])
if "checkperm" in words.split() and words.startswith("Check task"):
    ask("Bash", command="make test", description="Run the tests")
if "askplan" in words:
    ask("ExitPlanMode", plan="# The plan\nDo the thing.")
# "series" sends every [tool, input, extra] of series.json at once, as r1, r2, ...
if "series" in words.split():
    asked = json.loads(Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("series.json").read_text())
    for n, (tool_name, given, extra) in enumerate(asked, 1):
        request(tool_name, given, f"r{n}", **extra)
    for _ in asked:
        reply()
if "asktwice" in words:
    request("Bash", {"command": "first one"}, "r1")
    request("Bash", {"command": "second one"}, "r2", agent_id="agent")
    reply()
    reply()
if "oddrequest" in words:
    emit(type="control_request", request_id="odd", request={"subtype": "something_new"})
    reply()
if "cancelled" in words:
    request("Bash", {"command": "never mind"})
    wait_for("cancel")
    emit(type="control_cancel_request", request_id="r1")
# "quota": the usage limit ends the first such run, after what was asked.
once = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("quota")
if "quota" in words and not once.exists():
    once.touch()
    emit(type="rate_limit_event", rate_limit_info={"status": "rejected", "resetsAt": time.time() + 3600})
    sys.exit(1)
# "lateask": asks while background work runs, after the answer, and ends without another one.
if "lateask" in words:
    tasks(("1", "dev server"))
    emit(type="result", is_error=False, result="started")
    wait_for("release")
    ask("Bash", command="make late", description="Run it late")
    tasks()
    emit(type="result", is_error=False, result="", num_turns=0)
    serve_until()
    sys.exit(0)
if "linger" in words:
    wait_for("release")
if "background" in words:
    tasks(("1", "dev server"))
    emit(type="result", is_error=False, result="started")
    serve_until("task-done")
    tasks()
    emit(type="system", subtype="init")
    emit(type="result", is_error=False, result="background finished")
    emit(type="result", is_error=False, result="", num_turns=0)
    serve_until()
    sys.exit(0)
if "endless" in words:
    tasks(("1", "sleep forever"))
    emit(type="result", is_error=False, result="started")
    for _ in range(600):
        emit(type="keep_alive")
        time.sleep(0.05)
    sys.exit(0)
if words.startswith("/compact") or "autocompact" in words:
    emit(type="system", subtype="compact_boundary", compact_metadata={"pre_tokens": 5})
# "scripted …" answers with the text a test put into answer.txt; with "errored" as an error result.
script = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("answer.txt")
if "mutelate" in words.split():    # silent just before the answer
    done("t0")
    wait_for("speak")
total = script.with_name("total.txt")    # the running total of the chat, if a test sets one
emit(type="result", is_error="errored" in words.split(),
     result=answer if answer is not None
     else script.read_text() if words.startswith("scripted") else f"answer to {words}{read_too}",
     **({"num_turns": 2, "total_cost_usd": 0.25, "usage": {"input_tokens": 3, "output_tokens": 7}}
        if "cost" in words.split() else {}),
     **({"total_cost_usd": float(total.read_text())} if total.exists() else {}),
     **({"permission_denials": [{"tool_name": "Bash"}]} if "denials" in words.split() else {}))
if "hang" in words:
    # a background process that keeps stdout open
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
sys.stdout.flush()
if "deaf" in words.split():
    passed.clear()
serve_until()    # like the real one: exits when stdin is closed
