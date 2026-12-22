"""Register ssh-gpu-review in Antigravity's user hooks without replacing other hooks."""

import json
import os
import runpy
import sys
import tempfile
import time
from pathlib import Path

base = Path(__file__).resolve().parent
if Path(sys.executable) != base / ".venv/Scripts/python.exe" or not sys.flags.isolated:
    raise RuntimeError("Use this installation's isolated virtual environment")
review = runpy.run_path(str(base / "antigravity_review.py"))
target = review["HOOKS"]
key = review["HOOK_NAME"]
if (
    not target.parent.is_dir()
    or target.is_symlink()
    or target.parent.is_junction()
    or target.parent.is_symlink()
):
    raise RuntimeError("Check Antigravity settings location")
mcp = json.loads((target.parent / "mcp_config.json").read_text(encoding="utf-8-sig"))
entry = mcp["mcpServers"]["ssh-gpu"]
if Path(entry["command"]) != Path(sys.executable) or entry["args"] != [
    "-I",
    "-B",
    "-X",
    "utf8",
    str(base / "server.py"),
]:
    raise RuntimeError("Different ssh-gpu launch configuration")
if review["installed"]():
    print("Already registered", key)
    sys.exit(0)
previous = target.read_bytes() if target.exists() else None
data = json.loads(previous.decode("utf-8-sig")) if previous else {}
if not isinstance(data, dict) or key in data:
    raise RuntimeError("Invalid hook configuration or customized ssh-gpu hook, preserving it")
data[key] = review["definition"]()
output = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
if previous is None:
    with target.open("xb") as f:
        f.write(output)
else:
    backup = target.with_name("hooks.json.pre-ssh-gpu-" + time.strftime("%Y%m%d-%H%M%S") + ".bak")
    with backup.open("xb") as f:
        f.write(previous)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as tmp:
        tmp.write(output)
    try:
        if target.read_bytes() != previous:
            raise RuntimeError("hooks.json changed, preserving it")
        os.replace(tmp.name, target)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
if not review["installed"]():
    raise RuntimeError("Hook not registered")
print("Registered", key, target)
