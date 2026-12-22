"""Run the Windows checks against a disposable copy. Never import live configuration."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--codex", action="store_true", help="Also test a real Codex binary with a loopback stub"
    )
    options = parser.parse_args()
    if os.name != "nt" or not __debug__:
        raise SystemExit("Use Python 3.12 on Windows without -O")
    with tempfile.TemporaryDirectory(prefix="remote gpu manager mcp ") as temp:
        folder = Path(temp)
        for name in (
            "server",
            "worker",
            "process_control",
            "thread_bridge",
            "codex_agent",
            "codex_tasks",
            "antigravity_host",
            "antigravity_review",
            "settings",
            "init_config",
            "review_prompt",
            "check",
        ):
            shutil.copyfile(ROOT / (name + ".py"), folder / (name + ".py"))
        for name in ("servers.example.json", "local_projects.example.json"):
            shutil.copyfile(ROOT / name, folder / name)

        def run(name, *args):
            subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", str(folder / name), *args],
                cwd=folder,
                check=True,
                timeout=100,
            )

        run("init_config.py")
        config = folder / "servers.json"
        assert json.loads(config.read_text()) == {}
        run("check.py")
        hosts = json.loads((folder / "servers.example.json").read_text())
        hosts["gpu-proxy"] = {
            "root": "/srv/lab",
            "projects": ["proxy-demo"],
            "temporary_proxy": {"expected_host": "compute.example.org", "local_port": 8080},
        }
        config.write_text(json.dumps(hosts), encoding="utf-8")
        run("init_config.py")
        assert json.loads(config.read_text()) == hosts
        run("check.py")
        cases = ["settings", "guards", "threads", "review", "interactive"]
        if options.codex:
            cases.append("interactive_isolated")
        for case in cases:
            name = f"case_{case}.py"
            shutil.copyfile(HERE / name, folder / name)
            run(name)
        print("PASS Windows suite")


if __name__ == "__main__":
    main()
