"""Codex CLI adapter shared by the local supervisor and the SSH worker (Python 3.4+)."""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time


def codex_exe():
    if os.name == "nt":
        return os.path.join(
            os.environ.get("APPDATA", os.path.expanduser("~/AppData/Roaming")),
            "npm",
            "node_modules",
            "@openai",
            "codex",
            "node_modules",
            "@openai",
            "codex-win32-x64",
            "vendor",
            "x86_64-pc-windows-msvc",
            "bin",
            "codex.exe",
        )
    return os.path.expanduser("~/.local/bin/codex")


def loopback_ready(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def codex_probe(remote_proxy_port=0):
    exe = codex_exe()
    data = {
        "installed": os.path.isfile(exe) and os.access(exe, os.X_OK),
        "login": "unknown",
        "version": None,
    }
    if os.name != "nt":
        data["existing_forward"] = bool(remote_proxy_port and loopback_ready(remote_proxy_port))
    if not data["installed"]:
        return data
    for args in (["--version"], ["login", "status"]):
        p = subprocess.Popen(
            [exe] + args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            output = p.communicate(timeout=6)[0].decode("utf8", "replace")
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            continue
        if len(args) == 1:
            v = re.search(r"codex-cli ([\d.]+)", output)
            data["version"] = v.group(1) if v else None
        else:
            if p.returncode == 0 and "logged in" in output.lower():
                data["login"] = "authenticated"
            elif "not logged in" in output.lower():
                data["login"] = "not_authenticated"
    return data


def cli_args(mode):
    if mode not in ("read-only", "workspace-write"):
        raise ValueError("Unsupported permission mode")
    return [
        codex_exe(),
        "exec",
        "--ignore-user-config",
        "--ephemeral",
        "--skip-git-repo-check",
        "--sandbox",
        mode,
        "-c",
        "sandbox_workspace_write.network_access=false",
        "--color",
        "never",
        "--json",
        "-",
    ]


def error_kind(line):
    # Error bodies may include requests, URLs, credentials or snippets. Keep only the kind.
    s = line.lower()
    for key, pattern in [
        ("login_required", "401|unauthorized|please log in|not logged in|invalid_grant"),
        ("rate_limit", "429|rate limit|usage limit|quota"),
        ("permission_denied", "403|forbidden|access denied"),
        ("sandbox", "sandbox|landlock|bwrap|seccomp"),
        ("network", "connection|network|reconnect|dns|timed out|timeout|failed to send"),
    ]:
        if re.search(pattern, s):
            return key
    return "cli_error"


def consume_events(pipe, latest):
    while True:
        line = pipe.readline(1024 * 1024)
        if not line:
            break
        if not line.endswith(b"\n"):
            while line and not line.endswith(b"\n"):
                line = pipe.readline(1024 * 1024)
            continue
        try:
            event = json.loads(line.decode("utf8", "replace"))
            kind = event.get("type", "")
            item = event.get("item") or {}
            if kind in ("item.started", "item.completed"):
                what = item.get("type")
                if what in (
                    "command_execution",
                    "file_change",
                    "agent_message",
                    "mcp_tool_call",
                    "web_search",
                ):
                    latest["last_activity"] = what
                if kind == "item.completed" and what == "agent_message":
                    msg = str(item.get("text", ""))
                    latest["answer"] = msg[:50000]
                    latest["truncated"] = len(msg) > 50000
            if kind == "turn.completed":
                latest["completed"] = True
            if kind in ("turn.failed", "error"):
                latest["issue"] = error_kind(str(event))
        except (ValueError, TypeError, AttributeError):
            pass


def execute_codex(q, emit, cancel):
    env = os.environ.copy()
    for var in ("CODEX_THREAD_ID", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE", "CODEX_SHELL", "CODEX_CI"):
        env.pop(var, None)
    if os.name != "nt":
        port = q.get("proxy_port", 0)
        if port:
            if port != q["spec"].get("remote_proxy_port") and not (
                q.get("temporary") and 49152 <= port <= 65534
            ):
                raise ValueError("Unknown proxy")
            if not loopback_ready(port):
                emit({"state": "failed", "issue": "forward_unavailable"})
                return
            url = "http://127.0.0.1:" + str(port)
            env.update(
                HTTPS_PROXY=url,
                HTTP_PROXY=url,
                https_proxy=url,
                http_proxy=url,
                no_proxy="localhost,127.0.0.1",
                NO_PROXY="localhost,127.0.0.1",
            )
    p = subprocess.Popen(
        cli_args(q["mode"]),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=(os.name != "nt"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    latest = {}
    reader = threading.Thread(target=consume_events, args=(p.stdout, latest))
    reader.daemon = True
    reader.start()
    started = time.monotonic()
    status = None
    try:
        try:
            p.stdin.write(q["prompt"].encode("utf8"))
            p.stdin.close()
        except BrokenPipeError:
            pass
        next_update = 0
        while p.poll() is None:
            elapsed = time.monotonic() - started
            if cancel():
                status = "cancelled"
                break
            if elapsed >= q["minutes"] * 60:
                status = "timed_out"
                break
            if elapsed >= next_update:
                emit(
                    {
                        "state": "running",
                        "elapsed_sec": int(elapsed),
                        "pid": p.pid,
                        "last_activity": latest.get("last_activity", "starting"),
                        "issue": latest.get("issue"),
                    }
                )
                next_update = elapsed + 3
            time.sleep(0.25)
    finally:
        if p.poll() is None:
            if os.name == "nt":
                p.terminate()
            else:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            try:
                p.wait(timeout=4)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    p.kill()
                else:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                p.wait()
        reader.join(3)
    ok = p.returncode == 0 and latest.get("completed", False)
    emit(
        {
            "state": status or ("finished" if ok else "failed"),
            "exit_code": p.returncode,
            "elapsed_sec": int(time.monotonic() - started),
            "answer": latest.get("answer", "") if ok else "",
            "truncated": latest.get("truncated", False),
            "issue": None if ok or status else latest.get("issue", "cli_error"),
        }
    )


def remote_codex(q):
    import select

    if os.name == "nt":
        raise ValueError("Linux worker required")

    def send(obj):
        sys.stdout.buffer.write((json.dumps(obj) + "\n").encode("ascii"))
        sys.stdout.buffer.flush()

    def cancelled():
        # This SSH channel is owned by the supervisor. A cancellation line or EOF closes the task.
        return bool(select.select([0], [], [], 0)[0])

    execute_codex(q, send, cancelled)
