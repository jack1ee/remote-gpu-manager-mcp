"""Create local-only files, never overwrite them, then validate their contents."""

import os
import runpy
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def initialize():
    if os.name != "nt" or sys.version_info < (3, 12):
        raise SystemExit("The host requires Windows and Python 3.12 or newer.")
    for name in ("exchange", "codex-tasks", "local-workspace"):
        path = BASE / name
        if path.is_symlink() or path.is_junction():
            raise SystemExit("Refusing a linked directory: " + name)
        path.mkdir(exist_ok=True)
    for name in ("servers", "local_projects"):
        target = BASE / (name + ".json")
        data = b"{}\n" if name == "servers" else (BASE / "local_projects.example.json").read_bytes()
        try:
            with target.open("xb") as f:
                f.write(data)
            print("Created", target.name)
        except FileExistsError:
            print("Kept", target.name)
    settings = runpy.run_path(str(BASE / "settings.py"))
    hosts = settings["load_servers"](BASE)
    projects = settings["load_projects"](BASE)
    print(f"Valid configuration: {len(hosts)} SSH aliases, {len(projects)} local projects.")
    if not hosts:
        print("No remote access enabled. Edit servers.json using servers.example.json as a guide.")


if __name__ == "__main__":
    initialize()
