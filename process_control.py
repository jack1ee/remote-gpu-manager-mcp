"""Linux process inspection. Appended to the single-use worker before execution."""

import collections
import csv
import json
import os
import re
import signal
import time

# The SSH transport concatenates these modules into one stdlib-only program.
try:
    from typing import TYPE_CHECKING
except ImportError:  # Older system Python installations
    TYPE_CHECKING = False

if TYPE_CHECKING:
    from worker import PRIVATE, descend, need, number, open_file, run, sha

CONTROL = {"pause_job": signal.SIGSTOP, "resume_job": signal.SIGCONT, "terminate_job": signal.SIGTERM}
NAMES = {
    "T": "paused",
    "t": "traced",
    "D": "uninterruptible",
    "S": "sleeping",
    "R": "running",
    "I": "idle",
    "Z": "zombie",
    "X": "dead",
}


def read_proc(pid, key):
    with open("/proc/{}/{}".format(pid, key), "rb") as f:
        return f.read(16384)


def proc_stat(pid):
    statline = read_proc(pid, "stat").rsplit(b") ", 1)[1].split()
    return (statline[0].decode("ascii"), int(statline[1]), int(statline[2]), int(statline[19]))


def proc_row(pid, base):
    if pid <= 1 or pid in (os.getpid(), os.getppid()):
        return None
    path = "/proc/{}".format(pid)
    try:
        if os.stat(path).st_uid != os.getuid():
            return None
        state, parent, pgid, start = proc_stat(pid)
        if state in ("X", "Z"):
            return None
        cwd = os.readlink(path + "/cwd")
        if not (cwd == base or cwd.startswith(base + "/")):
            return None
        exe = os.readlink(path + "/exe")
        cmd = read_proc(pid, "cmdline").split(b"\0")
        binary = os.path.basename(exe)
        title = binary
        is_python = bool(re.fullmatch(r"python(?:[23](?:\.\d+)?)?m?", binary))
        controllable = False
        if is_python:
            for i, arg in enumerate(cmd[1:12], 1):
                if arg == b"-m" and i + 1 < len(cmd):
                    title = "-m " + cmd[i + 1].decode("utf8", "replace")[:100]
                    controllable = True
                    break
                if arg in (b"-c", b"-", b"-i"):
                    break
                if not arg.startswith(b"-"):
                    name = os.path.basename(arg.decode("utf8", "replace"))
                    controllable = name.endswith(".py") or name in (
                        "torchrun",
                        "accelerate",
                        "deepspeed",
                    )
                    if controllable:
                        title = name[:105]
                    break
        # No raw arguments in tool output or audit log. Explicitly exclude CLI supervisors,
        # interactive interpreters, distributed shells and IDE management processes.
        if re.search(
            r"(?i)jupyter|ipykernel|debugpy|language.server|vscode|codex|mcp.server|pylance", title
        ):
            controllable = False
        if start != proc_stat(pid)[3]:
            return None
        label = re.sub(r"[^A-Za-z0-9_.:+ /-]", "?", title)
        return dict(
            pid=pid,
            ppid=parent,
            pgid=pgid,
            start_ticks=start,
            state=NAMES.get(state, state),
            name=binary[:55],
            entry=label,
            controllable=controllable,
            identity=sha(exe.encode("utf8") + b"\0" + b"\0".join(cmd) + b"\0" + cwd.encode("utf8")),
            env=os.path.basename(os.path.dirname(os.path.dirname(exe)))[:64],
        )
    except (OSError, ValueError, IndexError, UnicodeError):
        return None


def project_processes(base):
    rows = {}
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            row = proc_row(int(pid), base)
            if row:
                rows[row["pid"]] = row
    return rows


def public_row(row):
    return {k: v for k, v in row.items() if k != "identity"}


def gpu_processes():
    result = {}
    try:
        data = run(
            [
                "/usr/bin/nvidia-smi",
                "--query-compute-apps=pid,gpu_uuid,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            5,
        )
        if data["exit_code"]:
            return None
        devices = run(
            ["/usr/bin/nvidia-smi", "--query-gpu=uuid,index", "--format=csv,noheader,nounits"], 5
        )
        indexes = {k.strip(): number(v.strip()) for k, v in csv.reader(devices["text"].splitlines())}
        for fields in csv.reader(data["text"].splitlines()):
            if len(fields) == 3:
                pid, uid, used = [v.strip() for v in fields]
                if pid.isdigit():
                    result.setdefault(int(pid), []).append(
                        {"gpu": indexes.get(uid), "mib": number(used)}
                    )
        return result
    except (OSError, ValueError):
        return None


def visible_processes(q, base):
    table = project_processes(base)
    gpu = gpu_processes()
    rows = []
    for pid in sorted(table):
        row = table[pid]
        if not (
            row["controllable"]
            or row["name"].startswith(("python", "codex", "torchrun"))
            or pid in (gpu or {})
        ):
            continue
        view = public_row(row)
        view["gpu"] = (gpu or {}).get(pid, [])
        view["top_level"] = not table.get(row["ppid"], {}).get("controllable", False)
        rows.append(view)
    rows.sort(key=lambda r: (not r["top_level"], not bool(r["gpu"]), r["pid"]))
    skip = q.get("offset", 0)
    need(0 <= skip <= 1000000, "Invalid offset")
    return {
        "project": q["project"],
        "processes": rows[skip : skip + 120],
        "total": len(rows),
        "gpu_query_ok": gpu is not None,
        "next_offset": skip + 120 if skip + 120 < len(rows) else None,
    }


def managed_pid(root, job_id):
    need(re.fullmatch(r"\d{14}-[a-f0-9]{12}", job_id), "Invalid job ID")
    with open_file(descend(root, [PRIVATE]), job_id + ".jsonl") as f:
        meta = {}
        for line in f.read(16384).splitlines():
            meta.update(json.loads(line.decode("ascii")))
    need(
        meta.get("state") == "running" and meta.get("start_ticks"),
        "Job not running or legacy job. Inspect its actual project PID instead.",
    )
    return int(meta["pid"]), int(meta["start_ticks"])


def snapshot(q, root, base):
    pid, job_id = q.get("pid", 0), q.get("job_id", "")
    need(
        type(pid) is int and pid >= 0 and bool(pid) != bool(job_id),
        "Pass exactly one positive PID or job_id",
    )
    expected = None
    if job_id:
        pid, expected = managed_pid(root, job_id)
    need(1 < pid <= 4194304, "Invalid PID")
    table = project_processes(base)
    need(pid in table, "Process absent, outside this project, or not owned by this SSH UID")
    target = table[pid]
    need(target["controllable"], "Only project Python script/module training processes are eligible")
    need(expected is None or expected == target["start_ticks"], "Stale job PID")
    scope = q.get("scope", "tree")
    need(scope in ("tree", "single"), "Unknown scope")
    members = [pid]
    if scope == "tree":
        children = collections.defaultdict(list)
        for r in table.values():
            if r["controllable"]:
                children[r["ppid"]].append(r["pid"])
        for current in members:
            members.extend(sorted(children[current]))
            need(len(members) <= 512, "Project tree too large. Select a narrower root.")
    rows = [table[m] for m in members]
    with open("/proc/sys/kernel/random/boot_id") as f:
        boot = f.read().strip()
    identity = [
        boot,
        base,
        scope,
        job_id,
        [(r["pid"], r["start_ticks"], r["identity"], r["ppid"]) for r in rows],
    ]
    proof = sha(json.dumps(identity, sort_keys=True).encode("ascii"))
    return rows, proof


def inspect_target(q, root, base):
    rows, proof = snapshot(q, root, base)
    gpu = gpu_processes()
    return {
        "project": q["project"],
        "root": public_row(rows[0]),
        "scope": q["scope"],
        "member_count": len(rows),
        "states": dict(collections.Counter(r["state"] for r in rows)),
        "members": [r["pid"] for r in rows],
        "snapshot": proof,
        "gpu_query_ok": gpu is not None,
        "gpu_processes": [
            {"pid": r["pid"], "gpu": gpu[r["pid"]]} for r in rows if r["pid"] in (gpu or {})
        ],
        "limit": "Only matching script/module descendants in this project. No GPU memory is released by pausing.",
    }


def dispatch_signal(row, base, sig):
    pid = row["pid"]
    # Recent kernels can pin the PID. On the older hosts re-read birth time, UID,
    # cwd, executable and command immediately before each individual positive PID.
    fd = None
    if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
        fd = os.pidfd_open(pid)
    try:
        check = proc_row(pid, base)
        need(
            check
            and (check["start_ticks"], check["identity"]) == (row["start_ticks"], row["identity"]),
            "Process changed before signal",
        )
        if fd is not None:
            signal.pidfd_send_signal(fd, sig)
        else:
            os.kill(pid, sig)
    finally:
        if fd is not None:
            os.close(fd)


def control_target(q, root, base):
    rows, proof = snapshot(q, root, base)
    need(proof == q["snapshot"], "PID, command or descendants changed. Inspect again.")
    op = q["op"]
    sig = CONTROL[op]
    if q.get("force"):
        need(op == "terminate_job", "Invalid force option")
        sig = signal.SIGKILL
    need(all(r["state"] != "traced" for r in rows), "Refusing to change a debugger stop")
    sent, errors = [], []
    for row in reversed(rows) if op == "resume_job" else rows:
        if (op == "pause_job" and row["state"] == "paused") or (
            op == "resume_job" and row["state"] != "paused"
        ):
            continue
        try:
            dispatch_signal(row, base, sig)
            sent.append(row["pid"])
            if sig == signal.SIGTERM and row["state"] == "paused":
                try:
                    dispatch_signal(row, base, signal.SIGCONT)
                except (ProcessLookupError, ValueError):
                    pass
        except (OSError, ValueError) as exc:
            errors.append({"pid": row["pid"], "error": str(exc)[:130]})
    until = time.monotonic() + (5 if op == "terminate_job" else 2)
    while True:
        after = {}
        for r in rows:
            try:
                s, _, _, ticks = proc_stat(r["pid"])
                state = "exited" if ticks != r["start_ticks"] or s in ("Z", "X") else NAMES.get(s, s)
            except (FileNotFoundError, ProcessLookupError):
                state = "exited"
            except (OSError, IndexError, ValueError):
                state = "unknown"
            after[str(r["pid"])] = state

        def expected(state):
            if op == "terminate_job":
                return state == "exited"
            if op == "pause_job":
                return state == "paused"
            return state not in ("paused", "traced", "exited", "unknown")

        pending = [int(pid) for pid, state in after.items() if not expected(state)]
        if not pending or time.monotonic() >= until:
            break
        time.sleep(0.12)
    added = []
    if op != "terminate_job" and not pending:
        try:
            updated, proof2 = snapshot(q, root, base)
            added = [r["pid"] for r in updated if str(r["pid"]) not in after]
            if proof2 != proof:
                errors.append({"error": "Tree changed during verification. Re-inspect."})
        except (OSError, ValueError):
            errors.append({"error": "Could not verify final tree."})
    return {
        "action": op,
        "pid": rows[0]["pid"],
        "signal": int(sig),
        "signaled": sent,
        "verified": not pending and not errors,
        "states": after,
        "new_descendants": added,
        "not_verified": pending,
        "errors": errors,
        "scope": "Only the approved process snapshot",
    }
