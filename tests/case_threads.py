"""Offline contract tests. No process, model, real thread, GUI, or SSH is needed."""

import ast
import ctypes
import runpy
from pathlib import Path
from unittest.mock import Mock, patch

base = Path(__file__).resolve().parent
srv = runpy.run_path(str(base / "server.py"))
mod = srv["THREAD_BRIDGE"]
ast.parse((base / "thread_bridge.py").read_text(encoding="utf-8"), feature_version=(3, 4))
tid = "12345678-aaaa-7777-abcd-0123456789ab"
folder = "/srv/research/vision-demo"
send = dict(op="send_codex_message", thread_id=tid, delivery="live", message="fixture")
goal = dict(op="set_codex_goal", thread_id=tid, objective="fixture", token_budget=40000)


def reject(fn, *args):
    try:
        fn(*args)
    except (ValueError, PermissionError, RuntimeError):
        return
    raise AssertionError("Expected rejection")


class Fake:
    def __init__(self):
        self.calls = []
        self.entry = dict(
            id=tid,
            cwd=folder,
            status=dict(type="idle"),
            source="cli",
            name="Thread title",
            preview="hidden prompt",
            updatedAt=123,
        )
        self.goal = None

    def ask(self, method, params):
        self.calls.append(method)
        if method == "thread/list":
            return dict(data=[self.entry])
        assert params.get("threadId") == tid
        if method == "thread/read":
            assert not params["includeTurns"]
            return dict(thread=self.entry)
        if method == "thread/queue/list":
            return dict(data=[])
        if method == "thread/queue/add":
            assert params["input"][0]["text"] == "[Antigravity / ssh-gpu]\nfixture"
            return dict(
                queuedSubmission=dict(id="queue-1", clientUserMessageId=params["clientUserMessageId"])
            )
        if method == "thread/resume":
            self.entry["status"]["type"] = "idle"
            return dict(thread=self.entry)
        if method == "thread/goal/get":
            return dict(goal=self.goal)
        if method == "thread/goal/set":
            self.goal = params
            return dict(goal=params)
        if method == "thread/turns/list":
            return dict(
                data=[
                    dict(
                        id="turn-1",
                        status="completed",
                        items=[
                            dict(type="userMessage", text="private input"),
                            dict(type="agentMessage", text="reply"),
                            dict(type="commandExecution", text="private trace"),
                        ],
                    )
                ]
            )
        raise AssertionError(method)


f = Fake()
action = mod["thread_action"]
for q in (
    dict(send, thread_id="1234"),
    dict(send, thread_id="a" * 32),
    dict(send, delivery="force"),
    dict(send, message="/goal hello"),
    dict(goal, token_budget=0),
    dict(goal, objective=""),
):
    reject(action, f, folder, q)
assert not f.calls
reject(action, f, "/tmp/other", send)
assert "thread/queue/add" not in f.calls
assert "hidden prompt" not in str(action(f, folder, dict(op="list_codex_threads", limit=10, offset=0)))
assert "private" not in str(action(f, folder, dict(op="codex_thread_status", thread_id=tid)))
reply = action(f, folder, dict(op="codex_thread_reply", thread_id=tid))
assert reply["text"] == "reply" and "private" not in str(reply)
assert action(f, folder, send)["delivery"] == "accepted_by_live_daemon"
f.entry["status"]["type"] = "notLoaded"
reject(action, f, folder, send)
reject(action, f, folder, goal)
assert action(f, folder, dict(send, delivery="queue"))["delivery"] == "queued_for_resume"
assert "thread/resume" not in f.calls
assert action(f, folder, dict(send, delivery="resume"))["resumed"]
assert action(f, folder, goal)["goal_status"] == "active"
reject(action, f, folder, goal)
assert f.calls.count("thread/goal/set") == 1 and "turn/start" not in f.calls
print(
    "PASS scoped identity, minimal metadata, reply filter, queue/live/resume, existing goal protection"
)
query = dict(op="codex_thread_status", thread_id=tid)
old = action(f, folder, query)["goal"]
assert "objective" not in old
assert action(f, folder, dict(query, include_goal_objective=True))["goal"]["objective"] == "fixture"
edit = dict(
    goal,
    mode="append",
    objective="only log progress",
    token_budget=None,
    expected_goal_snapshot=old["snapshot"],
)
for invalid in (
    dict(edit, mode="create"),
    dict(edit, mode="auto"),
    dict(edit, expected_goal_snapshot=""),
    dict(edit, expected_goal_snapshot="f" * 64),
    dict(edit, objective="a" * 4000),
):
    reject(action, f, folder, invalid)
assert f.calls.count("thread/goal/set") == 1
f.goal.update(tokensUsed=107, timeUsedSeconds=47, updatedAt=98765)
changed = action(f, folder, edit)
assert changed["verified"] and not changed["created"] and changed["goal_status"] == "active"
assert f.goal["objective"] == "fixture\n\nonly log progress" and f.goal["tokenBudget"] == 40000
reject(action, f, folder, edit)
assert f.calls.count("thread/goal/set") == 2
f.goal.update(status="paused", tokenBudget=None)
replace = dict(
    edit,
    mode="replace",
    objective="new",
    expected_goal_snapshot=action(f, folder, query)["goal"]["snapshot"],
)
for field, value in (
    ("objective", "other"),
    ("status", "active"),
    ("createdAt", 12),
    ("tokenBudget", 5000),
):
    saved = f.goal.copy()
    f.goal[field] = value
    reject(action, f, folder, replace)
    f.goal = saved
assert f.calls.count("thread/goal/set") == 2
result = action(f, folder, replace)
assert result["verified"] and result["goal_status"] == "paused" and result["token_budget"] is None
assert f.goal["objective"] == "new" and "thread/goal/clear" not in f.calls
f.goal = None
reject(action, f, folder, replace)
assert f.calls.count("thread/goal/set") == 3
print(
    "PASS goal metadata, explicit read, appended terms, replace, stable counters, stale revisions, budget and status"
)
gui = Mock()
gui.MessageBoxTimeoutW.return_value = 7
g = srv["thread_request"].__globals__
with patch.object(ctypes.windll, "user32", gui), patch.dict(g, record=Mock(), call=Mock()), patch.dict(
    mod, existing_thread=Mock()
):
    reject(srv["send_codex_message"], "gpu-lab", tid, "test", "vision-demo")
    reject(srv["set_codex_goal"], "local", tid, "test", 10000, "scratch")
    reject(srv["set_codex_goal"], "local", tid, "test", None, "scratch", "append", old["snapshot"])
    reject(
        srv["set_codex_goal"], "gpu-lab", tid, "test", None, "vision-demo", "replace", old["snapshot"]
    )
    reject(srv["codex_thread_status"], "gpu-lab", tid, "vision-demo", True)
    reject(srv["codex_thread_reply"], "local", tid, "scratch")
    reject(srv["list_codex_threads"], "local")
    reject(srv["send_codex_message"], "unknown", tid, "test", "proxy-demo")
    reject(srv["send_codex_message"], "gpu-lab", tid, "test", "proxy-demo")
    assert gui.MessageBoxTimeoutW.call_count == 7
    g["call"].assert_not_called()
    mod["existing_thread"].assert_not_called()
print("PASS no external calls after decline, no cross-server or cross-project requests")
