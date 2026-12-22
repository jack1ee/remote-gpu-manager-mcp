"""Short-lived, stdlib-only Linux helper. Keep compatible with system Python 3.4+."""

import csv
import hashlib
import json
import os
import re
import select
import signal
import stat
import subprocess
import sys
import time
import uuid

# The SSH transport concatenates these modules into one stdlib-only program.
try:
    from typing import TYPE_CHECKING
except ImportError:  # Older system Python installations
    TYPE_CHECKING = False

if TYPE_CHECKING:
    from codex_agent import codex_probe, remote_codex
    from process_control import (
        CONTROL,
        control_target,
        inspect_target,
        proc_row,
        proc_stat,
        visible_processes,
    )
    from thread_bridge import existing_thread

MAX = 64 * 1024 * 1024
CAP = 65536
SAFE_DIR = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
SAFE_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
PRIVATE = ".ssh-gpu-mcp"
DENIED = {
    ".git",
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".config",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".docker",
    ".gemini",
    ".codex",
    ".agents",
    PRIVATE,
    "id_rsa",
    "id_ed25519",
    "authorized_keys",
    "credentials.json",
}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def allowed(name):
    name = name.lower()
    return (
        name not in DENIED
        and not name.startswith(".env")
        and not name.endswith((".pem", ".p12", ".key", ".pfx"))
        and not any(ord(x) < 32 for x in name)
    )


def parts(path):
    names = path.split("/")
    need(
        len(names) <= 40
        and len(path) <= 1024
        and "\\" not in path
        and all(n not in ("", ".", "..") and allowed(n) for n in names),
        "Invalid or private path",
    )
    return names


def descend(root, names):
    fd = os.dup(root)
    try:
        for name in names:
            child = os.open(name, SAFE_DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_file(folder, name):
    fd = os.open(name, SAFE_FILE, dir_fd=folder)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        os.close(fd)
        raise ValueError("Expected an ordinary file without other links")
    return os.fdopen(fd, "rb")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def info(data):
    return {"size": len(data), "sha256": sha(data)}


def current_at(folder, name):
    try:
        with open_file(folder, name) as f:
            st = os.fstat(f.fileno())
            data = f.read(MAX + 1)
            need(len(data) <= MAX, "Target exceeds transfer limit")
            return sha(data), stat.S_IMODE(st.st_mode) & 0o777
    except FileNotFoundError:
        return "new", 0o600


def put(q, folder, name, stream):
    size = q["size"]
    need(0 <= size <= MAX, "Too large")
    data = stream.read(size)
    need(len(data) == size and sha(data) == q["sha256"], "Incomplete upload")
    expected = q["expected_sha256"]
    digest, mode = current_at(folder, name)
    need(digest == expected, "File changed or already exists. Read again before replacing.")
    tmp = ".sshgpu-" + uuid.uuid4().hex
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        if expected == "new":
            os.link(tmp, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        else:
            need(current_at(folder, name)[0] == expected, "File changed before commit")
            os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        return info(data)
    finally:
        try:
            os.unlink(tmp, dir_fd=folder)
        except FileNotFoundError:
            pass


def tail(f, lines):
    need(1 <= lines <= 500, "lines must be 1..500")
    size = f.seek(0, 2)
    f.seek(max(0, size - CAP))
    rows = f.read(CAP).decode("utf-8", "replace").splitlines()
    return {"text": "\n".join(rows[-lines:]), "truncated": size > CAP or len(rows) > lines}


def file_op(q, root, stream):
    op = q["op"]
    if op == "read_logs" and q["job_id"]:
        need(
            not q["path"] and re.fullmatch("[0-9]{14}-[a-f0-9]{12}", q["job_id"]),
            "Specify one valid job_id or path",
        )
        folder = descend(root, [PRIVATE])
        name = q["job_id"] + ".log"
    else:
        path = parts(q["path"])
        name = path.pop()
        folder = descend(root, path)
    if op in ("write_file", "upload_file"):
        return put(q, folder, name, stream)
    with open_file(folder, name) as f:
        if op == "read_logs":
            return tail(f, q["lines"])
        data = f.read(MAX + 1)
        need(len(data) <= MAX, "File exceeds 64 MiB")
        out = info(data)
        if op == "download_file":
            return out, data
        begin, count = q["start_line"] - 1, q["lines"]
        need(0 <= begin and 1 <= count <= 500, "Invalid line range")
        if len(data) > 2 * 1024 * 1024 or b"\0" in data:
            out["metadata_only"] = True
            return out
        rows = data.splitlines(True)
        page = b"".join(rows[begin : begin + count])
        out.update(
            text=page[:CAP].decode("utf-8", "replace"),
            total_lines=len(rows),
            truncated=len(page) > CAP or begin + count < len(rows),
        )
        return out


def run(cmd, timeout, env=None):
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    deadline = time.monotonic() + timeout
    text = b""
    total = 0
    timed_out = False
    try:
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0 or not select.select([proc.stdout], [], [], remain)[0]:
                timed_out = True
                break
            data = os.read(proc.stdout.fileno(), 16384)
            if not data:
                try:
                    proc.wait(timeout=max(0.01, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    timed_out = True
                break
            total += len(data)
            text = (text + data)[-CAP:]
    finally:
        if timed_out or proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.wait()
        proc.stdout.close()
    return {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "truncated": total > CAP,
        "text": text.decode("utf-8", "replace"),
    }


def number(value):
    return int(value) if value.isdigit() else None


def gpu_info(q):
    need(
        0 <= q["min_free_mib"] <= 1048576 and 0 <= q["max_utilization"] <= 100, "Invalid GPU thresholds"
    )
    state = run(
        [
            "/usr/bin/nvidia-smi",
            "--query-gpu=index,uuid,name,memory.total,memory.free,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        10,
    )
    need(
        state["exit_code"] == 0 and not state["truncated"], "nvidia-smi failed: " + state["text"][:300]
    )
    rows = []
    for row in csv.reader(state["text"].splitlines(), skipinitialspace=True):
        if not row:
            continue
        idx, uid, name, total, free, util = [x.strip() for x in row]
        free, util = number(free), number(util)
        rows.append(
            dict(
                index=int(idx),
                uuid=uid,
                name=name,
                total_mib=number(total),
                free_mib=free,
                utilization=util,
                eligible=free is not None
                and util is not None
                and free >= q["min_free_mib"]
                and util <= q["max_utilization"],
            )
        )
    need(rows, "No GPU detected")
    return rows


def environments(spec):
    result = {}
    for home in spec["conda"]:
        if not os.path.isfile(home + "/bin/conda"):
            continue
        result.setdefault("base", home)
        parent = home + "/envs"
        if os.path.isdir(parent):
            for name in sorted(os.listdir(parent)):
                p = os.path.join(parent, name)
                if re.fullmatch(r"[\w][\w.+-]*", name) and os.access(p + "/bin/python", os.X_OK):
                    result.setdefault(name, p)
    return result


def open_project(spec, project):
    need(project in spec["projects"], "Unknown project")
    base = spec["root"]
    need(os.path.realpath(base) == base, "Use a canonical project root")
    return descend(os.open(base, SAFE_DIR), [project])


def existing(spec):
    found = []
    for p in spec["projects"]:
        try:
            os.close(open_project(spec, p))
            found.append(p)
        except OSError:
            continue
    return found


def directory(q, root):
    fd = root if q["path"] == "." else descend(root, parts(q["path"]))
    start, limit = q["offset"], q["limit"]
    need(start >= 0 and 1 <= limit <= 200, "Invalid page range")
    names = sorted(n for n in os.listdir(fd) if allowed(n))
    entries = []
    for n in names[start : start + limit]:
        try:
            st = os.stat(n, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        kind = (
            "dir"
            if stat.S_ISDIR(st.st_mode)
            else "file"
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 1
            else "blocked"
        )
        entries.append({"name": n, "kind": kind, "bytes": st.st_size})
    return {"entries": entries, "total": len(names)}


def prepare(q, root):
    prefix = environments(q["spec"]).get(q["conda_env"])
    need(prefix, "Unknown Conda environment. Use list_files without a project.")
    env = os.environ.copy()
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "CONDA_PREFIX"):
        env.pop(k, None)
    env.update(
        CONDA_PREFIX=prefix,
        CONDA_DEFAULT_ENV=q["conda_env"],
        PYTHONNOUSERSITE="1",
        PATH=prefix + "/bin:" + env.get("PATH", "/usr/bin:/bin"),
    )
    command = [prefix + "/bin/python", "-u"]
    script = q["script"]
    if script.startswith("module:"):
        module = script[7:]
        need(re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", module), "Invalid Python module")
        modpath = module.split(".")
        found = False
        for source in ([], ["src"]):
            for sub in ([modpath[-1] + ".py"], [modpath[-1], "__main__.py"]):
                try:
                    fd = descend(root, source + modpath[:-1] + sub[:-1])
                    open_file(fd, sub[-1]).close()
                    found = True
                    if source:
                        env["PYTHONPATH"] = os.path.join(os.getcwd(), "src")
                    break
                except (FileNotFoundError, NotADirectoryError):
                    continue
            if found:
                break
        need(found, "No project-local module entry point")
        command += ["-m", module]
    else:
        names = parts(script)
        need(script.endswith(".py"), "Use a project Python file or module:pkg")
        open_file(descend(root, names[:-1]), names[-1]).close()
        command.append("./" + script)
    selected = q["gpus"]
    need(len(set(selected)) == len(selected), "Duplicate GPU index")
    if selected:
        eligible = {x["index"]: x["uuid"] for x in gpu_info(q) if x["eligible"]}
        need(all(i in eligible for i in selected), "GPU unavailable, busy or below minimum free memory")
        env["CUDA_VISIBLE_DEVICES"] = ",".join(eligible[i] for i in selected)
    else:
        env["CUDA_VISIBLE_DEVICES"] = ""
    return command + q["args"], env


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def start(q, root, cmd, env):
    need(q["gpus"], "Explicit GPU indices required")
    try:
        os.mkdir(PRIVATE, 0o700, dir_fd=root)
    except FileExistsError:
        pass
    jobs = descend(root, [PRIVATE])
    job_id = time.strftime("%Y%m%d%H%M%S", time.gmtime()) + "-" + uuid.uuid4().hex[:12]

    def new(suffix):
        return os.open(job_id + suffix, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600, dir_fd=jobs)

    log = new(".log")
    meta = new(".jsonl")

    def event(**fields):
        fields["utc"] = now()
        os.write(meta, (json.dumps(fields) + "\n").encode("ascii"))
        os.fsync(meta)

    event(
        job_id=job_id,
        state="starting",
        script=q["script"],
        conda_env=q["conda_env"],
        gpus=q["gpus"],
        gpu_uuids=env["CUDA_VISIBLE_DEVICES"],
        args=q["args"],
    )
    pid = os.fork()
    if pid:
        return {
            "job_id": job_id,
            "supervisor_pid": pid,
            "state": "submitted",
            "next": "Check list_jobs and read_logs for actual startup.",
        }
    try:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        os.setsid()
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
        os.dup2(log, 1)
        os.dup2(log, 2)
        proc = subprocess.Popen(cmd, env=env, close_fds=True, start_new_session=True)
        event(state="running", pid=proc.pid, start_ticks=proc_stat(proc.pid)[3])
        code = proc.wait()
        event(state="finished" if code == 0 else "failed", exit_code=code)
    except BaseException as exc:
        event(state="failed", error=str(exc)[:400])
    finally:
        os._exit(0)


def list_jobs(q):
    spec, project = q["spec"], q["project"]
    records = []
    for name in [project] if project else existing(spec):
        root = open_project(spec, name)
        try:
            folder = descend(root, [PRIVATE])
        except FileNotFoundError:
            continue
        names = sorted(
            (x for x in os.listdir(folder) if re.fullmatch(r"[0-9]{14}-[a-f0-9]{12}\.jsonl", x)),
            reverse=True,
        )
        for filename in names[:30]:
            row = {"project": name, "job_id": filename[:-6]}
            try:
                with open_file(folder, filename) as f:
                    for line in f.read(16384).splitlines():
                        event = json.loads(line.decode("ascii"))
                        for k in (
                            "state",
                            "script",
                            "conda_env",
                            "gpus",
                            "pid",
                            "start_ticks",
                            "exit_code",
                            "utc",
                            "error",
                        ):
                            if k in event:
                                row[k] = event[k]
                if row.get("state") == "running":
                    live = proc_row(int(row["pid"]), os.path.join(spec["root"], name))
                    if not live or (
                        row.get("start_ticks") and live["start_ticks"] != row["start_ticks"]
                    ):
                        row["state"] = "lost"
                    elif live["state"] == "paused":
                        row["state"] = "paused"
            except (ValueError, KeyError, TypeError, OSError):
                row["state"] = "unreadable"
            records.append(row)
    state = run(["/bin/ps", "-u", str(os.getuid()), "-o", "pid=,etime=,comm="], 5)
    pids = []
    for line in state["text"].splitlines():
        cols = line.split(None, 2)
        if (
            len(cols) == 3
            and cols[0] != str(os.getpid())
            and re.match("python|torchrun|accelerate|deepspeed|train", cols[2])
        ):
            pids.append({"pid": int(cols[0]), "elapsed": cols[1], "name": cols[2]})
    return {
        "managed_jobs": records,
        "account_processes": pids[:100],
        "process_list_ok": state["exit_code"] == 0,
    }


def main(q, stream):
    op, spec, project = q["op"], q["spec"], q["project"]
    os.umask(0o077)
    if op == "gpu_status":
        return {"gpus": gpu_info(q)}
    if op == "codex_status":
        return codex_probe(spec.get("remote_proxy_port", 0))
    if op == "list_files" and not project:
        return {"available_projects": existing(spec), "conda_envs": sorted(environments(spec))}
    if op == "list_jobs":
        return list_jobs(q)
    root = open_project(spec, project)
    if op == "list_files":
        return directory(q, root)
    if op in ("read_file", "upload_file", "write_file", "download_file", "read_logs"):
        return file_op(q, root, stream)
    os.fchdir(root)
    if op == "codex_exec":
        remote_codex(q)
        return {}
    if op in (
        "start_codex",
        "list_codex_threads",
        "codex_thread_status",
        "codex_thread_reply",
        "send_codex_message",
        "set_codex_goal",
    ):
        return existing_thread(os.getcwd(), q)
    if op == "list_processes":
        return visible_processes(q, os.getcwd())
    if op == "inspect_process":
        return inspect_target(q, root, os.getcwd())
    if op in CONTROL:
        return control_target(q, root, os.getcwd())
    if op == "git_status":
        try:
            repo = descend(root, [".git"])
        except FileNotFoundError:
            return {"is_git": False, "reason": "No .git directory in project root"}
        except NotADirectoryError:
            return {"is_git": False, "reason": "Linked or external Git directories are not supported"}
        try:
            open_file(repo, "HEAD").close()
            for part in ("refs", "objects"):
                os.close(descend(repo, [part]))
        except OSError:
            return {"is_git": False, "reason": "Missing or inaccessible .git/HEAD, refs or objects"}
        env = {
            "PATH": "/usr/bin:/bin",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "HOME": "/nonexistent",
            "LC_ALL": "C.UTF-8",
        }
        result = run(
            [
                "/usr/bin/git",
                "--git-dir=.git",
                "--work-tree=.",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.quotePath=false",
                "status",
                "--short",
                "--branch",
                "--ignore-submodules=all",
            ],
            12,
            env,
        )
        result["is_git"] = result["exit_code"] == 0
        return result
    if op in ("start_training", "run_python"):
        cmd, env = prepare(q, root)
        if op == "start_training":
            return start(q, root, cmd, env)
        need(1 <= q["timeout_sec"] <= 120, "Invalid timeout")
        return run(cmd, q["timeout_sec"], env)
    raise ValueError("Unknown operation")


if __name__ == "__main__":
    try:
        source = sys.stdin.buffer
        response = main(json.loads(source.readline().decode("ascii")), source)
        data = b""
        if isinstance(response, tuple):
            response, data = response
    except Exception as error:
        response, data = {"error": type(error).__name__ + ": " + str(error)[:700]}, b""
    sys.stdout.buffer.write((json.dumps(response) + "\n").encode("ascii"))
    if data:
        sys.stdout.buffer.write(data)
