"""Windows offline tests of approval failures, streaming envelope and path validation."""

import ast
import ctypes
import io
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock, patch

base = Path(__file__).resolve().parent
srv = runpy.run_path(str(base / "server.py"))
ast.parse((base / "worker.py").read_text(encoding="utf-8"), feature_version=(3, 4))
first = "gpu-proxy"
project = "proxy-demo"


def deny(func, *args):
    try:
        func(*args)
    except (ValueError, FileExistsError, PermissionError, FileNotFoundError, RuntimeError):
        return
    raise AssertionError("Not denied: " + str(args))


for bad in (
    "../old",
    "Z:\\test",
    "a/b",
    "NUL",
    "con.txt",
    "aux.py",
    "foo:bar",
    ".env",
    "..",
    "x.",
    "COM1",
    r"\\network\test",
):
    deny(srv["exchange_file"], bad)

mock_user32 = Mock()
mock_user32.MessageBoxTimeoutW.return_value = 7
g = srv["call"].__globals__
with patch.object(ctypes.windll, "user32", mock_user32), patch.dict(g, record=Mock()), patch(
    "subprocess.run"
) as run:
    deny(srv["start_training"], first, project, "train.py", "base", [0])
    deny(srv["run_python"], first, project, "foo.py", "base")
    deny(srv["write_file"], first, project, "abc.txt", "text")
    deny(srv["download_file"], first, project, "abc.txt", "local-test.txt")
    deny(srv["write_file"], first, project, "abc.txt", "x", "not-a-sha")
    assert mock_user32.MessageBoxTimeoutW.call_count == 4
    run.assert_not_called()
    print("PASS 12 unsafe names, cancelled operations and invalid hash never invoked SSH")

with patch.object(os, "O_NOFOLLOW", 0, create=True), patch.object(
    os, "O_DIRECTORY", 0, create=True
), patch.object(os, "O_NONBLOCK", 0, create=True):
    mod = runpy.run_path(str(base / "worker.py"))
for bad in (
    "../x",
    "dir/../../file",
    "/tmp/secret",
    ".ssh/id_rsa",
    ".git/config",
    "d/.env.prod",
    "folder//name",
    ".ssh-gpu-mcp/log",
    "project/test.key",
):
    deny(mod["parts"], bad)
assert mod["parts"]("src/研究.py") == ["src", "研究.py"]
assert mod["tail"](io.BytesIO(b"a" * 80000 + b"\nlast\n"), 1) == {"text": "last", "truncated": True}
q = {"size": 3, "sha256": mod["sha"](b"abc"), "expected_sha256": "new"}
with patch.dict(mod["put"].__globals__, current_at=lambda *a: ("existing", 0o600)):
    deny(mod["put"], q, 0, "abc.txt", io.BytesIO(b"abc"))
    deny(mod["put"], q, 0, "abc.txt", io.BytesIO(b"bad"))
    deny(mod["put"], q, 0, "abc.txt", io.BytesIO(b"a"))
q = {"min_free_mib": 4096, "max_utilization": 15}
with patch.dict(
    mod["gpu_info"].__globals__,
    run=lambda *a: dict(
        exit_code=0,
        truncated=False,
        text="0, GPU-abc, TEST, 12000, 8000, 0\n1, GPU-def, TEST, 12000, 10000, 96\n2, GPU-ghi, TEST, 12000, 128, 0\n3, GPU-xxx, TEST, 12000, 10000, [N/A]\n",
    ),
):
    assert [r["eligible"] for r in mod["gpu_info"](q)] == [True, False, False, False]
print("PASS relative paths, logs, stale/corrupt writes and GPU thresholds")
with patch.object(ctypes.windll, "user32", mock_user32), patch.dict(g, record=Mock()), patch(
    "subprocess.run"
) as run:
    preview = dict(
        root=dict(pid=98765, entry="fixture.py", env="fixture"),
        scope="tree",
        member_count=1,
        states={"sleeping": 1},
        members=[98765],
        snapshot="a" * 64,
    )
    real = g["call"]

    def preview_only(op, *args, **kwargs):
        if op == "inspect_process":
            return preview
        return real(op, *args, **kwargs)

    with patch.dict(g, call=preview_only):
        for tool in ("pause_job", "resume_job", "terminate_job"):
            deny(srv[tool], first, project, "b" * 64, 98765)
            deny(srv[tool], first, project, "a" * 64, 98765)
    with patch.dict(
        g,
        codex_status=lambda s: dict(
            installed=True, login="authenticated", transport="temporary", windows_proxy_available=True
        ),
    ), patch.dict(g["TASKS"], launch_task=Mock()) as impl:
        deny(srv["start_codex"], first, project, "test")
        deny(srv["start_codex_task"], first, project, "test")
        impl["launch_task"].assert_not_called()
    run.assert_not_called()
    assert mock_user32.MessageBoxTimeoutW.call_count == 9
print("PASS declined controls, stale preview, no Codex launch or forwarding on decline")
agent = srv["TASKS"]["AGENT"]


def mock_cli(mode):
    return [sys.executable, "-I", "-c", "import time;time.sleep(30)"]


events = []
with patch.dict(agent["execute_codex"].__globals__, cli_args=mock_cli):
    agent["execute_codex"](
        dict(mode="read-only", prompt="fixture", minutes=1), events.append, lambda: bool(events)
    )
assert events[-1]["state"] == "cancelled"
print("PASS isolated local cancellation")
