"""Validation of opt-in proxy settings. No SSH or sockets are opened."""

import json
import runpy
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parent
settings = runpy.run_path(str(BASE / "settings.py"))
spec = {"root": "/srv/lab", "projects": ["vision-demo"]}
proxy = {"expected_host": "compute.example.org", "local_port": 8080}


def rejected(folder, obj):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    (folder / "servers.json").write_text(text, encoding="utf-8")
    try:
        settings["load_servers"](folder)
    except ValueError:
        return
    raise AssertionError("Unsafe config accepted")


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    for alias in ["local", "All", "gpu;echo", "-v", "bad host"]:
        rejected(folder, {alias: spec})
    rejected(folder, {"gpu": spec, "GPU": spec})
    rejected(folder, '{"gpu": {}, "gpu": {}}')
    for kwargs in (
        dict(root="/"),
        dict(root="/srv/../temp"),
        dict(root="/home/"),
        dict(root="/srv//lab"),
        dict(projects=["../evil"]),
        dict(projects="all"),
        dict(conda="/usr/bin"),
        dict(projects=["a", "a"]),
        dict(password="invalid"),
        dict(remote_proxy_port=True),
        dict(remote_proxy_port=65536),
        dict(temporary_proxy={"local_port": 8080}),
        dict(temporary_proxy=dict(proxy, expected_host="a b")),
        dict(temporary_proxy=dict(proxy, local_port=-1)),
    ):
        rejected(folder, {"gpu": dict(spec, **kwargs)})
print("PASS reserved aliases, canonical paths, invalid proxies and duplicate keys")

srv = runpy.run_path(str(BASE / "server.py"))
agent = srv["TASKS"]["AGENT"]
module = agent["codex_probe"].__globals__
with patch.dict(
    module, loopback_ready=Mock(), codex_exe=lambda: "missing-fixture-binary"
), patch.object(module["os"], "name", "posix"):
    assert not agent["codex_probe"]()["existing_forward"]
    module["loopback_ready"].assert_not_called()
    agent["codex_probe"](8080)
    module["loopback_ready"].assert_called_once_with(8080)

g = srv["codex_status"].__globals__
with patch.dict(g, call=lambda *a: {"existing_forward": False}), patch.dict(
    agent, loopback_ready=Mock(return_value=True)
):
    assert srv["codex_status"]("gpu-lab")["transport"] == "direct"
    agent["loopback_ready"].assert_not_called()
    assert srv["codex_status"]("gpu-proxy")["transport"] == "temporary"
    agent["loopback_ready"].assert_called_once_with(8080)

tasks = srv["TASKS"]
q = dict(
    command=["ssh", "-T", "gpu-proxy", "worker"],
    server="gpu-proxy",
    temporary=True,
    spec=dict(spec, temporary_proxy=proxy),
    ssh_env={},
)
for output in [
    b"hostname wrong.example.org",
    b"hostname compute.example.org\nremoteforward 4444 127.0.0.1:80",
]:
    events = []
    with patch("subprocess.run", return_value=Mock(returncode=0, stdout=output)), patch(
        "subprocess.Popen"
    ) as spawn:
        tasks["run_ssh"](q, events.append, lambda: False)
        spawn.assert_not_called()
    assert events[-1]["issue"] == "ssh_forward_config_changed"
print("PASS no implicit port probes or forwarding, host mismatch and extra forwards rejected")
