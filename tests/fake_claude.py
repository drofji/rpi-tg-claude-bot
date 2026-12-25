#!/usr/bin/env python3
"""Stand-in for the claude CLI. Words in the prompt select the behaviour."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
args = sys.argv[1:]
sid = args[args.index("--resume" if "--resume" in args else "--session-id") + 1]
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "prompt": prompt, "env": sorted(os.environ)}) + "\n")


def emit(**event):
    print(json.dumps(event), flush=True)


folder = Path.home() / ".claude" / "projects" / "fake"
folder.mkdir(parents=True, exist_ok=True)
with open(folder / f"{sid}.jsonl", "a") as f:
    f.write(json.dumps({"type": "user", "message": {"content": prompt}}) + "\n")

emit(type="assistant", message={"content": [{"type": "tool_use", "name": "Bash",
                                             "input": {"command": "ls"}}]})
if "slow" in prompt:
    release = Path(os.environ["FAKE_CLAUDE_LOG"]).with_name("release")
    while not release.exists():
        time.sleep(0.02)
if "limit" in prompt:
    emit(type="rate_limit_event", rate_limit_info={"status": "rejected", "resetsAt": time.time() + 3600})
    sys.exit(1)
if "noresult" in prompt:
    print("something broke")
    sys.exit(3)
if "fail" in prompt:
    emit(type="result", is_error=True, result="it failed")
    sys.exit(1)
emit(type="result", is_error=False, result=f"answer to {prompt}")
if "hang" in prompt:
    # a background process that keeps stdout open
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
