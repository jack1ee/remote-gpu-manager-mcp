"""End-to-end stdio checks, no remote writes. Add --live for the configured SSH hosts."""

import argparse
import asyncio
import json
import runpy
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BASE = Path(__file__).resolve().parent
ENTRY = dict(
    command=sys.executable, args=["-I", "-B", "-X", "utf8", str(BASE / "server.py")], timeoutSeconds=300
)
NAMES = set(
    "list_servers gpu_status list_files read_file write_file upload_file download_file run_python start_training list_jobs read_logs git_status".split()
)
NAMES.update(
    "list_processes inspect_process pause_job resume_job terminate_job codex_status start_codex list_codex_tasks codex_result cancel_codex".split()
)
NAMES.update(
    "list_codex_threads codex_thread_status codex_thread_reply send_codex_message set_codex_goal start_codex_task".split()
)


async def verify(options):
    if options.registered or options.hook:
        path = Path.home() / ".gemini/config/mcp_config.json"
        actual = json.loads(path.read_text(encoding="utf-8-sig"))["mcpServers"]["ssh-gpu"]
        assert actual == ENTRY, "Launch configuration differs from installed service"
        review = runpy.run_path(str(BASE / "antigravity_review.py"))
        if options.hook:
            assert review["installed"](), "The optional review hook is missing or customized"
        assert review["READ"] | review["CHANGE"] == NAMES
        print("PASS MCP registration", "and optional review hook" if options.hook else "", flush=True)
    params = StdioServerParameters(command=ENTRY["command"], args=ENTRY["args"])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as s:
            init = await s.initialize()
            found = (await s.list_tools()).tools
            assert {t.name for t in found} == NAMES
            assert len([t for t in found if t.annotations.readOnlyHint]) == 15
            print("MCP", init.protocolVersion, init.serverInfo.name, len(found), "tools", flush=True)

            async def use(name, fail=False, **args):
                r = await s.call_tool(name, args)
                if r.isError != fail:
                    raise RuntimeError(name + ": " + r.content[0].text[:400])
                if fail:
                    return r.content[0].text[:250]
                return r.structuredContent or json.loads(r.content[0].text)

            info = await use("list_servers")
            assert info["version"] == "2.4"
            assert info["approval_mode"] == "windows", (
                "Non-Antigravity client cannot delegate approvals"
            )
            servers = info["servers"]
            print(
                f"Configured: {len(servers)} SSH aliases, {len(info['local_codex_projects'])} local projects",
                flush=True,
            )
            assert "Unknown server" in await use("gpu_status", True, server="invalid/alias")
            if servers:
                first = next(iter(servers))
                assert "Project not allowed" in await use(
                    "list_files", True, server=first, project=".."
                )
                assert "project" in await use("list_codex_threads", True, server=first, project="..")
            assert "Invalid GPU" in await use(
                "start_training",
                True,
                server="invalid/alias",
                project="test",
                gpus=[],
                conda_env="base",
                script="train.py",
            )
            assert "same target" in await use(
                "pause_job", True, server="invalid/alias", project="test", pid=-1, snapshot="X"
            )
            assert "display" in await use(
                "start_codex", True, server="local", project="test", prompt="test", display="bad"
            )
            assert "timeout" in await use(
                "start_codex_task", True, server="local", project="test", prompt="test", minutes=0
            )
            assert "Invalid" in await use("codex_result", True, task_id="../abc")
            assert "UUID" in await use(
                "send_codex_message", True, server="local", thread_id="1234", message="test"
            )
            assert "token_budget" in await use(
                "set_codex_goal",
                True,
                server="local",
                thread_id="a0000000-0000-0000-0000-000000000000",
                objective="test",
                token_budget=0,
            )
            assert "expected_goal_snapshot" in await use(
                "set_codex_goal",
                True,
                server="local",
                thread_id="a0000000-0000-0000-0000-000000000000",
                objective="test",
                mode="replace",
            )
            print("PASS invalid process target, Codex mode and task ID", flush=True)
            if not options.live:
                return
            if not servers:
                raise SystemExit("Add at least one SSH alias to servers.json before --live.")
            errors = []
            for server, spec in servers.items():
                try:
                    status = await use("list_files", server=server)
                    missing = set(spec["projects"]) - set(status["available_projects"])
                    print(
                        server,
                        "projects:",
                        len(status["available_projects"]),
                        "Conda:",
                        len(status["conda_envs"]),
                    )
                    if missing:
                        raise RuntimeError(
                            f"{len(missing)} configured project(s) missing or inaccessible"
                        )
                    gpus = (await use("gpu_status", server=server))["gpus"]
                    print(server, "GPUs:", len(gpus))
                    if not gpus:
                        raise RuntimeError("No NVIDIA GPUs returned")
                except Exception as exc:
                    errors.append(server)
                    print("FAIL", server, str(exc)[:400], flush=True)
            if errors:
                raise SystemExit(f"Live checks failed on {len(errors)} host(s)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registered", action="store_true", help="Check Antigravity registration")
    parser.add_argument("--hook", action="store_true", help="Also check the optional review hook")
    parser.add_argument(
        "--live", action="store_true", help="Read project, Conda and GPU metadata over SSH"
    )
    if not __debug__:
        raise SystemExit("Do not run checks with -O")
    asyncio.run(verify(parser.parse_args()))
