"""Offline launcher + MCP integration checks. Never open a real window, SSH session or actual thread."""

import ctypes
import os
import runpy
from pathlib import Path
from unittest.mock import Mock, patch

base = Path(__file__).resolve().parent
srv = runpy.run_path(str(base / "server.py"))
g = srv["start_codex"].__globals__
bridge = srv["THREAD_BRIDGE"]
tid = "019defab-abcd-0000-0000-0123456789ab"
host = "gpu-lab"
project = "vision-demo"
folder = "/srv/research/vision-demo"
prompt = "read this dummy text & echo secret; do not pass to a shell"
title = "Sample ; echo"
receipt = dict(thread_id=tid, initial_turn="accepted", listed=True, turn_id="fixture", interactive=True)


def denied(func, *a, **kwargs):
    try:
        func(*a, **kwargs)
    except (ValueError, RuntimeError, PermissionError):
        return
    raise AssertionError("expected refusal")


class Fake:
    def __init__(self):
        self.calls = []
        self.sandbox = "workspaceWrite"
        self.path = folder
        self.drop = False

    def ask(self, method, params):
        self.calls.append(method)
        thread = dict(
            id=tid,
            cwd=self.path,
            ephemeral=False,
            source="vscode",
            status=dict(type="idle"),
            canAcceptDirectInput=True,
            name=title,
        )
        if method == "thread/start":
            assert params["ephemeral"] is False and params["cwd"] == folder
            assert params["approvalsReviewer"] == "user" and params["approvalPolicy"] == "on-request"
            return dict(
                thread=thread,
                sandbox=dict(type=self.sandbox, networkAccess=False),
                approvalPolicy="on-request",
            )
        if method == "thread/name/set":
            assert params == dict(threadId=tid, name=title)
            return {}
        if method == "turn/start":
            assert params["threadId"] == tid and params["input"][0]["text"] == prompt
            if self.drop:
                raise RuntimeError("uncertain")
            return dict(turn=dict(id="turn-1", status="inProgress"))
        if method == "thread/list":
            return dict(data=[thread])
        if method == "thread/read":
            return dict(thread=thread)
        raise AssertionError(method)


fake = Fake()
q = dict(op="start_codex", title=title, prompt=prompt, mode="workspace-write")
act = bridge["thread_action"]
result = act(fake, folder, q)
assert result["thread_id"] == tid and result["listed"] and result["turn_id"] == "turn-1"
assert fake.calls == ["thread/start", "thread/name/set", "turn/start", "thread/list", "thread/read"]
fake = Fake()
fake.sandbox = "dangerFullAccess"
denied(act, fake, folder, q)
fake.sandbox = "workspaceWrite"
denied(act, fake, folder, dict(q, mode="read-only"))
fake.path = "/tmp"
denied(act, fake, folder, q)
denied(act, fake, None, q)
assert "turn/start" not in fake.calls
fake = Fake()
fake.drop = True
out = act(fake, folder, q)
assert (
    out["thread_id"] == tid
    and out["initial_turn"] == "unconfirmed"
    and fake.calls.count("turn/start") == 1
)
print(
    "PASS new thread identity and permission checks, single first turn, uncertain result returned without retry"
)
gui = Mock()
gui.MessageBoxTimeoutW.return_value = 7
wt = Mock()
wt.is_file.return_value = True
with patch.dict(g, call=Mock(return_value=receipt), record=Mock(), WINDOWS_TERMINAL=wt), patch.dict(
    bridge, existing_thread=Mock(return_value=receipt)
), patch("subprocess.Popen") as popen, patch.object(os, "startfile") as desktop, patch.object(
    ctypes.windll, "user32", gui
), patch.dict(srv["TASKS"], launch_task=Mock()) as batch:
    denied(srv["start_codex"], host, project, prompt)
    denied(srv["start_codex"], "local", "scratch", prompt)
    denied(srv["start_codex"], "local", "", prompt)
    denied(srv["start_codex"], host, "../bad", prompt)
    denied(srv["start_codex"], host, project, prompt, display="shell")
    denied(srv["start_codex"], host, project, prompt, mode="all")
    denied(srv["start_codex"], host, project, prompt, title="bad\nname")
    denied(srv["show_new_thread"], host, project, dict(receipt, thread_id=tid + "; exit"), "auto")
    g["call"].assert_not_called()
    bridge["existing_thread"].assert_not_called()
    desktop.assert_not_called()
    popen.assert_not_called()
    gui.MessageBoxTimeoutW.return_value = 6
    a = srv["start_codex"]("local", "scratch", prompt)
    assert a["ui"]["view"] == "desktop" and a["thread_id"] == tid and "task_id" not in a
    desktop.assert_called_once_with("codex://threads/" + tid)
    b = srv["start_codex"](host, project, prompt, display="none")
    assert tid in b["ui"]["resume_command"] and b["ui"]["state"] == "not_requested"
    popen.assert_not_called()
    popen.return_value.wait.return_value = 0
    c = srv["start_codex"](host, project, prompt, title=title)
    assert c["ui"]["state"] == "open_requested" and c["ui"]["launcher"] == "Windows Terminal"
    argv = popen.call_args.args[0]
    assert argv[1:4] == ["--window", "new", "new-tab"] and g["SSH"] in argv and "-tt" in argv
    assert "ClearAllForwardings=yes" in argv and "StrictHostKeyChecking=yes" in argv
    assert argv[-2] == host and argv[-1].endswith("resume --remote unix:// " + tid)
    assert folder in argv[-1] and prompt not in str(argv) and title not in str(argv)
    assert not popen.call_args.kwargs.get("shell")
    assert g["call"].call_count == 2
    popen.side_effect = OSError("no launcher")
    partial = srv["start_codex"](host, project, prompt)
    assert partial["ui"]["state"] == "open_failed" and partial["thread_id"] == tid
    assert g["call"].call_count == 3
    g["call"].return_value = out
    assert srv["start_codex"](host, project, prompt)["ui"]["state"] == "awaiting_verification"
    assert popen.call_count == 2
    batch["launch_task"].assert_not_called()
print(
    "PASS denied startup, allowlist, desktop deep link, SSH Windows Terminal, fallback, no batch launch"
)
