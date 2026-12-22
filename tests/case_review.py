"""Offline tests for desktop permission delegation. No real SSH, agent or GUI calls."""

import asyncio
import ctypes
import json
import os
import runpy
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parent
srv = runpy.run_path(str(BASE / "server.py"))
g = srv["call"].__globals__
r = srv["REVIEW"]
rg = r["review"].__globals__
host = runpy.run_path(str(BASE / "antigravity_host.py"))
s = "gpu-proxy"
target = dict(server=s, project="proxy-demo")
text_args = dict(**target, path="reports/notes.txt", content="普通文本")
down = dict(**target, path="outputs/model.pt", local_name="model.pt")
codex = dict(**target, prompt="Read only.")
home = Path.home()
transcript = str(home / ".gemini/antigravity/brain/fixture/.system_generated/logs/transcript.jsonl")


def event(name, args, server="ssh-gpu"):
    return dict(
        hookEventName="PreToolUse",
        transcriptPath=transcript,
        toolCall=dict(
            name="call_mcp_tool",
            args=dict(ServerName=server, ToolName=name, Arguments=json.dumps(args)),
        ),
    )


def decision(name, args):
    return r["review"](event(name, args))["decision"]


async def run():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "exchange").mkdir()
        (root / "local-workspace").mkdir()
        for f in ("servers.json", "local_projects.json"):
            (root / f).write_bytes((BASE / f).read_bytes())
        with patch.dict(rg, BASE=root, DATABASE=root / "review.sqlite3", HOOKS=root / "hooks.json"):
            await cases(root)


async def cases(root):
    rg["HOOKS"].write_text(json.dumps({r["HOOK_NAME"]: r["definition"]()}), encoding="utf-8")
    assert r["installed"]()
    assert srv["approval_mode"]() == "windows"
    toolset = await srv["app"].list_tools()
    assert r["READ"] == {t.name for t in toolset if t.annotations.readOnlyHint}
    assert r["CHANGE"] == {t.name for t in toolset if not t.annotations.readOnlyHint}
    assert all("approve" not in t.inputSchema["properties"] for t in toolset)
    assert r["review"](event("list_servers", {}, "another-server")) == {}
    assert r["review"](dict(event("list_servers", {}), transcriptPath="other")) == {}
    assert r["review"](dict(event("list_servers", {}), hookEventName="PostToolUse")) == {}
    assert (
        r["review"](
            dict(event("list_servers", {}), toolCall=dict(name="mcp_ssh-gpu_list_servers", args={}))
        )["decision"]
        == "auto_approve"
    )
    for op, args in {
        "list_servers": {},
        "gpu_status": {},
        "list_files": target,
        "read_file": dict(**target, path="main.py"),
        "list_jobs": target,
        "read_logs": dict(**target, path="logs/run.log"),
        "git_status": target,
        "list_processes": target,
        "inspect_process": dict(**target, pid=10),
        "codex_status": dict(server="local"),
        "list_codex_tasks": {},
        "codex_result": dict(task_id="a" * 32),
    }.items():
        assert decision(op, args) == "auto_approve", op
    for op, args in (
        ("gpu_status", {"server": "ssh-other"}),
        ("read_file", dict(**target, path="../escape")),
        ("list_files", dict(target, project="wrong")),
        ("read_file", dict(**target, path=".ssh/key")),
        ("download_file", dict(down, local_name="NUL")),
        ("write_file", dict(text_args, path=".env")),
        ("future_tool", {}),
    ):
        assert decision(op, args) == "deny", op
    assert decision("download_file", down) == "auto_approve"
    (root / "exchange" / down["local_name"]).write_text("existing")
    assert decision("download_file", down) == "deny"
    assert not r["consume"]("download_file", down)
    for name in ("log.txt", "report.md", "读我.rst", "report.log"):
        assert decision("write_file", dict(text_args, path=name)) == "auto_approve"
    for name in (
        "run.py",
        "run.ps1",
        "data.yml",
        "AGENTS.md",
        "requirements.txt",
        ".config.txt",
        "a.txt.py",
    ):
        assert decision("write_file", dict(text_args, path=name)) == "allow"
    assert decision("write_file", dict(text_args, expected_sha256="f" * 64)) == "allow"
    assert decision("start_codex", codex) == "force_ask"
    assert decision("start_codex_task", codex) == "force_ask"
    assert decision("start_codex", dict(codex, minutes=20)) == "deny"
    assert decision("start_codex", dict(codex, display="bad")) == "deny"
    assert decision("start_codex", dict(codex, project="unlisted")) == "deny"
    assert decision("terminate_job", target) == "force_ask"
    assert decision("start_codex", dict(codex, server="local", project="scratch")) == "allow"
    assert decision("cancel_codex", {"task_id": "b" * 32}) == "allow"
    assert decision("upload_file", dict(**target, path="data.bin", local_name="data.bin")) == "allow"
    for name in ("pause_job", "resume_job", "run_python", "start_training"):
        assert decision(name, target) == "allow", name
    tid = "019aaaaa-aaaa-7777-aabc-deadbeef0000"
    assert decision("list_codex_threads", target) == "auto_approve"
    assert decision("list_codex_threads", dict(server="local")) == "force_ask"
    assert decision("list_codex_threads", dict(server=s)) == "deny"
    assert decision("codex_thread_status", dict(**target, thread_id=tid)) == "auto_approve"
    assert decision("codex_thread_reply", dict(**target, thread_id=tid)) == "force_ask"
    assert decision("send_codex_message", dict(**target, thread_id="1234")) == "deny"
    assert decision("send_codex_message", dict(**target, thread_id=tid, message="test")) == "force_ask"
    assert decision("set_codex_goal", dict(**target, thread_id=tid, objective="test")) == "force_ask"
    assert (
        decision("codex_thread_status", dict(**target, thread_id=tid, include_goal_objective=True))
        == "force_ask"
    )
    edit = dict(
        **target, thread_id=tid, objective="fixture", mode="replace", expected_goal_snapshot="e" * 64
    )
    assert decision("set_codex_goal", dict(edit, expected_goal_snapshot="")) == "deny"
    assert decision("set_codex_goal", dict(edit, mode="create")) == "deny"
    assert decision("set_codex_goal", dict(edit, mode="append")) == "force_ask"
    assert decision("set_codex_goal", edit) == "force_ask"
    for field, value in (
        ("objective", "other"),
        ("token_budget", 5012),
        ("expected_goal_snapshot", "1" * 64),
        ("thread_id", "b" + tid[1:]),
    ):
        assert not r["consume"]("set_codex_goal", dict(edit, **{field: value}))
    print(
        "PASS 28-tool classification, desktop-only scope, new file rules, allowlists, sensitive paths"
    )
    assert not r["consume"]("start_codex", dict(codex, prompt="different"))
    assert r["consume"]("start_codex", codex) == "force_ask"
    assert not r["consume"]("start_codex", codex)
    assert decision("write_file", text_args) == "auto_approve"
    with r["db"]() as conn:
        conn.execute("UPDATE reviews SET ts=0")
    assert not r["consume"]("write_file", text_args)
    print("PASS altered, reused and expired preflight records cannot be consumed")
    gui = Mock()
    gui.MessageBoxTimeoutW.return_value = 7
    fake = Mock(return_value=Mock(returncode=0, stdout=b'{"size":4}\n'))

    async def declined(op, args):
        try:
            await srv["app"].call_tool(op, args)
        except Exception as e:
            assert "declined" in str(e), str(e)
            return
        raise AssertionError("expected Windows fallback")

    with patch.object(ctypes.windll, "user32", gui), patch.dict(g, record=Mock()), patch(
        "subprocess.run", fake
    ):
        assert decision("write_file", text_args) == "auto_approve"
        await declined("write_file", text_args)  # non-desktop
        fake.assert_not_called()
        with patch.dict(g, DESKTOP=True):
            assert srv["approval_mode"]() == "antigravity"
            await declined("write_file", dict(text_args, content="changed"))
            fake.assert_not_called()
            await srv["app"].call_tool("write_file", text_args)
            fake.assert_called_once()
            await declined("write_file", text_args)
            fake.assert_called_once()
            with patch.dict(
                g,
                codex_status=lambda s: dict(
                    installed=True,
                    login="authenticated",
                    transport="temporary",
                    windows_proxy_available=True,
                ),
            ), patch.dict(g["TASKS"], launch_task=Mock()) as task:
                await declined("start_codex", codex)
                await declined("start_codex_task", codex)
                task["launch_task"].assert_not_called()
            assert decision("write_file", text_args) == "auto_approve"
            rg["HOOKS"].write_text("{}", encoding="utf-8")
            await declined("write_file", text_args)
            fake.assert_called_once()
            assert gui.MessageBoxTimeoutW.call_count == 6
            assert srv["PREFLIGHT"].get() is None
            rg["HOOKS"].write_text(json.dumps({r["HOOK_NAME"]: r["definition"]()}), encoding="utf-8")
            with patch.dict(g, call=Mock(return_value={"verified": True, "mode": "replace"})):
                assert decision("set_codex_goal", edit) == "force_ask"
                await declined("set_codex_goal", dict(edit, objective="unapproved"))
                g["call"].assert_not_called()
                await srv["app"].call_tool("set_codex_goal", edit)
                g["call"].assert_called_once()
                await declined("set_codex_goal", edit)
                g["call"].assert_called_once()
            assert gui.MessageBoxTimeoutW.call_count == 8
    print("PASS per-edit force_ask, changed text rejected, no confirmation reuse")
    print(
        "PASS mock MCP dispatch, no duplicate prompt, no dispatch for denied fallback or missing proxy review"
    )

    def chain(*items):
        with patch.dict(
            host["desktop_launcher"].__globals__,
            PYTHON=Path(os.sys.executable),
            process_info=Mock(side_effect=items),
        ):
            return host["desktop_launcher"]()

    fixture = [
        (Path("python"), 111, 40),
        (Path(os.sys.executable), 112, 30),
        (host["LANGUAGE_SERVER"], 113, 20),
        (host["APP"] / "Antigravity.exe", 114, 10),
    ]
    assert chain(*fixture)
    assert not chain(*fixture[:2], (Path("C:/other/language_server.exe"), 113, 20))
    assert not chain(*fixture[:2], (host["LANGUAGE_SERVER"], 113, 35))
    assert not chain(*fixture[:3], (Path("other.exe"), 114, 10))
    print("PASS parent path and PID reuse checks")


if __name__ == "__main__":
    asyncio.run(run())
