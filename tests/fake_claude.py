#!/usr/bin/env python3
"""Stand-in for the claude CLI. Words in the prompt select the behaviour."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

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
prompt = sys.stdin.read()
words = prompt.split("\n\n<prompt-style")[0]    # the style text selects nothing
sid = args[args.index("--resume" if "--resume" in args else "--session-id") + 1]
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "prompt": prompt, "env": sorted(os.environ)}) + "\n")


def emit(**event):
    print(json.dumps(event), flush=True)


folder = Path.home() / ".claude" / "projects" / "fake"
folder.mkdir(parents=True, exist_ok=True)
with open(folder / f"{sid}.jsonl", "a") as f:
    f.write(json.dumps({"type": "user", "message": {"content": prompt}}) + "\n")



def use(ident, name, parent=None, **given):
    emit(type="assistant", parent_tool_use_id=parent,
         message={"content": [{"type": "tool_use", "id": ident, "name": name, "input": given}]})


def done(ident, text="ok", error=False, parent=None):
    emit(type="user", parent_tool_use_id=parent, message={"content": [
        {"type": "tool_result", "tool_use_id": ident, "content": text, "is_error": error}]})


def limits(five, seven=0.08):
    now = int(time.time())
    windows = {"five_hour": {"utilization": five, "resetsAt": now + 3 * 3600 + 630, "status": "allowed"},
               "seven_day": {"utilization": seven, "resetsAt": now + 3 * 86400 + 8 * 3600 + 600,
                             "status": "allowed"}}
    emit(type="rate_limit_event", rate_limit_info={"status": "allowed", "rateLimitType": "five_hour",
                                                   "resetsAt": now + 3 * 3600 + 630, "unifiedWindows": windows})


use("t0", "Bash", command="ls")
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
if "usage80" in words:
    limits(0.85)
if "usage96" in words:
    limits(0.96)
if "slow" in words:
    release = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("release")
    while not release.exists():
        time.sleep(0.02)
if "limit" in words:
    emit(type="rate_limit_event", rate_limit_info={"status": "rejected", "resetsAt": time.time() + 3600})
    sys.exit(1)
if "noresult" in words:
    print("something broke")
    sys.exit(3)
if "fail" in words:
    emit(type="result", is_error=True, result="it failed")
    sys.exit(1)
emit(type="result", is_error=False, result=f"answer to {words}")
if "hang" in words:
    # a background process that keeps stdout open
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
