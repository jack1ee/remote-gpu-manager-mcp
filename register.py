"""Add one stdio service to Antigravity's user configuration, retaining unrelated keys."""

import datetime
import json
import os
import sys
import tempfile
from pathlib import Path

base = Path(__file__).resolve().parent
target = Path.home() / ".gemini/config/mcp_config.json"
if (
    not target.parent.is_dir()
    or target.is_symlink()
    or target.parent.is_junction()
    or target.parent.is_symlink()
):
    raise RuntimeError("Antigravity config not found or redirected")
if (
    not (base / "server.py").is_file()
    or Path(sys.executable).resolve().parent != base / ".venv/Scripts"
):
    raise RuntimeError("Use this installation's virtual environment")
original = target.read_bytes() if target.exists() else b""
data = json.loads(original.decode("utf-8-sig")) if original.strip() else {}
servers = data.setdefault("mcpServers", {})
entry = dict(
    command=sys.executable, args=["-I", "-B", "-X", "utf8", str(base / "server.py")], timeoutSeconds=300
)
if "ssh-gpu" in servers:
    if servers["ssh-gpu"] != entry:
        raise RuntimeError("Another ssh-gpu entry already exists")
    print("Already registered")
    sys.exit(0)
servers["ssh-gpu"] = entry
if target.exists():
    backup = target.with_name(
        "mcp_config.json.pre-ssh-gpu-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + ".bak"
    )
    with backup.open("xb") as f:
        f.write(original)
    print("Backup", backup)
with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as f:
    f.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
try:
    if target.is_symlink() or (target.exists() and target.read_bytes() != original):
        raise RuntimeError("Antigravity configuration changed concurrently")
    os.replace(f.name, target)
finally:
    if os.path.exists(f.name):
        os.unlink(f.name)
assert json.loads(target.read_text(encoding="utf-8")) == data
print("Registered", target, "server names", list(servers))
