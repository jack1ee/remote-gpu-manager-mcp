"""Local Linux integration test. Only launches and signals its own temporary fixture."""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def main():
    if not sys.platform.startswith("linux"):
        raise SystemExit("Run in a disposable Linux environment with /proc mounted")
    files = ["process_control.py", "codex_agent.py", "thread_bridge.py", "worker.py"]
    source = b"\n".join((ROOT / name).read_bytes() for name in files)
    prefix, marker, _ = source.rpartition(b'if __name__ == "__main__":')
    if not marker:
        raise RuntimeError("Worker entry point not found")
    code = prefix + b"\n" + (HERE / "case_isolated.py").read_bytes()
    subprocess.run([sys.executable, "-IBS", "-"], input=code, check=True, timeout=60)


if __name__ == "__main__":
    main()
