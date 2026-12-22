"""Windows supervisor for both local and SSH-hosted Codex tasks."""

import json
import os
import queue
import re
import runpy
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
POOL = BASE / "codex-tasks"
AGENT = runpy.run_path(str(BASE / "codex_agent.py"))
ACTIVE = ("submitted", "running", "cancelling")


def checked_task(task_id):
    if not re.fullmatch("[a-f0-9]{32}", task_id):
        raise ValueError("Invalid task_id")
    if POOL.is_symlink() or POOL.is_junction():
        raise ValueError("Invalid records directory")
    return POOL / (task_id + ".json")


def save(row):
    target = checked_task(row["task_id"])
    tmp = target.with_suffix("." + secrets.token_hex(8) + ".tmp")
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(dict(row, updated_at=int(time.time())), f, ensure_ascii=False)
    for i in range(10):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if i == 9:
                raise
            time.sleep(0.03)


def get_task(task_id):
    path = checked_task(task_id)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 400000:
        raise ValueError("Unknown or invalid task_id")
    row = json.loads(path.read_text(encoding="utf-8"))
    if row["task_id"] != task_id:
        raise ValueError("Invalid task record")
    if row["state"] in ACTIVE:
        if time.time() - row["updated_at"] > 65:
            row["state"] = "connection_lost"
        elif path.with_suffix(".cancel").exists():
            row["state"] = "cancelling"
    return row


def list_tasks(server, project):
    rows = []
    for path in sorted(POOL.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            row = get_task(path.stem)
        except (ValueError, OSError, KeyError):
            continue
        if (not server or row["server"] == server) and (not project or row["project"] == project):
            rows.append({k: v for k, v in row.items() if k != "answer"})
            if len(rows) == 30:
                break
    return {"tasks": rows}


def cancel_task(task_id):
    row = get_task(task_id)
    if row["state"] not in ACTIVE:
        raise ValueError("Task already inactive")
    checked_task(task_id).with_suffix(".cancel").touch(exist_ok=True)
    return {
        "task_id": task_id,
        "state": "cancelling",
        "next": "Poll codex_result to verify termination",
    }


def launch_task(q):
    task_id = secrets.token_hex(16)
    checked_task(task_id)
    POOL.mkdir(exist_ok=True)
    row = {k: q[k] for k in ("server", "project", "mode", "minutes", "transport")}
    row.update(task_id=task_id, state="submitted", started_at=int(time.time()))
    save(row)
    # Prompt travels via stdin, never a process argument or audit field.
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", "-X", "utf8", str(BASE / "codex_tasks.py"), task_id],
            cwd=str(BASE),
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        proc.stdin.write(json.dumps(q).encode("ascii"))
        proc.stdin.close()
    except Exception:
        row.update(state="failed", issue="supervisor_start")
        save(row)
        raise
    return row


def run_ssh(q, emit, cancelled):
    # The CLI and optional loopback forward share this one SSH connection.
    command = q["command"]
    if q.get("temporary"):
        proxy = q["spec"].get("temporary_proxy")
        if not proxy or command[-2] != q["server"]:
            raise ValueError("Forward unavailable")
        expected = proxy["expected_host"].lower()
        local_port = proxy["local_port"]
        check = subprocess.run(
            [command[0], "-G", q["server"]],
            capture_output=True,
            timeout=6,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=q["ssh_env"],
        )
        raw = check.stdout.decode("utf8", "replace").lower()
        hosts = re.findall(r"(?m)^hostname\s+(\S+)\r?$", raw)
        if (
            check.returncode
            or hosts != [expected]
            or re.search(r"(?m)^(?:localforward|remoteforward|dynamicforward) ", raw)
        ):
            emit({"state": "failed", "issue": "ssh_forward_config_changed"})
            return
        if not AGENT["loopback_ready"](local_port):
            emit({"state": "failed", "issue": "windows_proxy_unavailable"})
            return
        port = 49152 + secrets.randbelow(16383)
        q["proxy_port"] = port
        command = (
            command[:-2]
            + [
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "HostName=" + expected,
                "-R",
                "127.0.0.1:%d:127.0.0.1:%d" % (port, local_port),
            ]
            + command[-2:]
        )
    spec = {
        k: q[k] for k in ("spec", "project", "mode", "minutes", "prompt", "temporary", "proxy_port")
    }
    spec["spec"] = {k: v for k, v in q["spec"].items() if k != "temporary_proxy"}
    spec["op"] = "codex_exec"
    src = b"\n".join(
        (BASE / f).read_bytes() for f in ("process_control.py", "codex_agent.py", "worker.py")
    )
    data = str(len(src)).encode() + b"\n" + src + json.dumps(spec).encode("ascii") + b"\n"
    p = subprocess.Popen(
        command,
        env=q["ssh_env"],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    events = queue.Queue()

    def pump():
        try:
            for line in p.stdout:
                if len(line) < 1024 * 1024:
                    events.put(json.loads(line))
        except (ValueError, OSError):
            pass
        finally:
            events.put(None)

    threading.Thread(target=pump, daemon=True).start()
    try:
        p.stdin.write(data)
        p.stdin.flush()
        deadline = time.monotonic() + q["minutes"] * 60 + 40
        sent = False
        terminal = None
        while time.monotonic() < deadline:
            if cancelled() and not sent:
                p.stdin.close()
                sent = True
                deadline = min(deadline, time.monotonic() + 15)
            try:
                event = events.get(timeout=0.25)
            except queue.Empty:
                continue
            if event is None:
                break
            if "error" in event:
                terminal = {"state": "failed", "issue": "remote_setup: " + str(event["error"])[:200]}
            elif event.get("state") == "running":
                emit(event)
            elif event.get("state") in ("cancelled", "finished", "failed", "timed_out"):
                terminal = event
        try:
            p.wait(timeout=4)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        emit(terminal or {"state": "connection_lost", "issue": "SSH closed without final CLI result"})
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


def supervise(task_id):
    # Place the supervisor and all its own descendants in a private Windows Job Object.
    import win32api
    import win32job

    row = get_task(task_id)

    def emit(event):
        row.update(event)
        save(row)

    def cancelled():
        return checked_task(task_id).with_suffix(".cancel").is_file()

    try:
        job = win32job.CreateJobObject(None, "sshgpu-" + secrets.token_hex(16))
        cls = win32job.JobObjectExtendedLimitInformation
        settings = win32job.QueryInformationJobObject(job, cls)
        settings["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, cls, settings)
        win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
        q = json.load(sys.stdin)
        if cancelled():
            emit({"state": "cancelled"})
        elif q["server"] == "local":
            os.chdir(q["cwd"])
            AGENT["execute_codex"](q, emit, cancelled)
        else:
            q["ssh_env"] = os.environ.copy()
            for k, v in q["defaults"].items():
                q["ssh_env"].setdefault(k, v)
            run_ssh(q, emit, cancelled)
    except BaseException as e:
        import traceback

        where = traceback.extract_tb(e.__traceback__)[-1]
        emit(
            {
                "state": "failed",
                "issue": "{} {} {}:{}".format(
                    type(e).__name__,
                    getattr(e, "winerror", ""),
                    Path(where.filename).name,
                    where.lineno,
                ),
            }
        )


if __name__ == "__main__":
    supervise(sys.argv[1])
