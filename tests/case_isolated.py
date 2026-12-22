"""Linux integration tests only on a fresh private fixture. No existing project or PID."""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

# The SSH transport concatenates these modules into one stdlib-only program.
try:
    from typing import TYPE_CHECKING
except ImportError:  # Older system Python installations
    TYPE_CHECKING = False

if TYPE_CHECKING:
    from process_control import control_target, inspect_target, proc_stat, snapshot
    from worker import SAFE_DIR


def test_process_fixture():
    base = tempfile.mkdtemp(prefix="sshgpu-test-")
    root = os.open(base, SAFE_DIR)
    seen = set()
    proc = None
    original = os.kill

    def guarded(pid, sig):
        assert pid in seen and pid > 1
        return original(pid, sig)

    os.kill = guarded
    try:
        with open(base + "/test.py", "w") as f:
            f.write(
                "import sys,os,time,subprocess\n"
                "if len(sys.argv)==1:\n"
                " child=subprocess.Popen([sys.executable,'-IBS','test.py','child'])\n"
                " with open('child.pid','w') as f:f.write(str(child.pid))\n"
                "time.sleep(40)\n"
            )
        proc = subprocess.Popen(
            [sys.executable, "-IBS", "test.py"],
            cwd=base,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        seen.add(proc.pid)
        until = time.time() + 5
        while time.time() < until and not os.path.exists(base + "/child.pid"):
            time.sleep(0.05)
        time.sleep(0.2)
        with open(base + "/child.pid") as f:
            child = int(f.read())
        assert proc_stat(child)[1] == proc.pid
        seen.add(child)
        q = dict(pid=proc.pid, scope="tree", project="fixture")
        preview = inspect_target(q, root, base)
        assert set(preview["members"]) == seen
        print("PASS preview parent + child only")
        for invalid in [
            dict(q, pid=1),
            dict(q, pid=-1),
            dict(q, pid=os.getpid()),
            dict(q, scope="any"),
        ]:
            try:
                snapshot(invalid, root, base)
            except ValueError:
                pass
            else:
                raise AssertionError("Rejected target accepted")
        try:
            control_target(dict(q, op="pause_job", snapshot="0" * 64), root, base)
        except ValueError:
            pass
        else:
            raise AssertionError("stale proof accepted")
        print("PASS invalid target and stale fingerprint")
        for op in ("pause_job", "resume_job", "pause_job", "terminate_job"):
            rows, stamp = snapshot(q, root, base)
            assert set(row["pid"] for row in rows) == seen
            result = control_target(dict(q, op=op, snapshot=stamp), root, base)
            assert result["verified"] and set(result["signaled"]) == seen, result
            print("PASS", op, list(result["states"].values()))
        assert proc.wait(timeout=3) == -signal.SIGTERM
        try:
            snapshot(q, root, base)
        except ValueError:
            pass
        else:
            raise AssertionError("dead process still targeted")
        print("PASS exited process no longer targetable")
    finally:
        if proc and proc.poll() is None:
            for pid in seen:
                try:
                    if os.readlink("/proc/%s/cwd" % pid) == base:
                        guarded(pid, signal.SIGKILL)
                except OSError:
                    pass
            proc.wait(timeout=3)
        os.kill = original
        os.close(root)
        if base.startswith(tempfile.gettempdir() + "/sshgpu-test-") and os.path.realpath(base) == base:
            shutil.rmtree(base)


test_process_fixture()
