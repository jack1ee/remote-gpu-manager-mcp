"""Limited Codex app-server client. Shared by Windows and the SSH worker (stdlib only)."""

import base64
import hashlib
import json
import os
import queue
import re
import struct
import subprocess
import threading
import time
import uuid


def thread_cli():
    if os.name == "nt":
        choices = [
            os.path.expanduser(r"~\.codex\packages\app-server-daemon\current\bin\codex.exe"),
            os.path.join(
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
            ),
        ]
    else:
        choices = [
            os.path.expanduser("~/.local/bin/codex"),
            os.path.expanduser("~/.codex/packages/app-server-daemon/current/bin/codex"),
        ]
    for path in choices:
        if os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise RuntimeError("No supported Codex installation")


class ThreadRPC:
    """Use the installed proxy as a raw WebSocket tunnel to the existing local daemon only."""

    def __init__(self):
        self.pending = queue.Queue(8)
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.seq = 0

    def __enter__(self):
        env = os.environ.copy()
        for k in (
            "CODEX_HOME",
            "CODEX_THREAD_ID",
            "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
            "CODEX_SHELL",
            "CODEX_CI",
        ):
            env.pop(k, None)
        self.proc = subprocess.Popen(
            [thread_cli(), "app-server", "proxy"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=os.path.expanduser("~"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.end = time.monotonic() + 16
        self.key = base64.b64encode(os.urandom(16))
        try:
            self.proc.stdin.write(
                b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
                + self.key
                + b"\r\n\r\n"
            )
            self.proc.stdin.flush()
            self.reader = threading.Thread(target=self._pump, daemon=True)
            self.reader.start()
            self._next(5)
            self.ask(
                "initialize",
                dict(
                    clientInfo=dict(name="remote_gpu_manager_mcp", title="Remote GPU Manager MCP", version="2.4.0"),
                    capabilities=dict(experimentalApi=True),
                ),
            )
            self._json(dict(method="initialized", params={}))
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *unused):
        self.closed.set()
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        if hasattr(self, "reader"):
            self.reader.join(1)
        self.proc.stdout.close()

    def _read(self, n):
        data = self.proc.stdout.read(n)
        if len(data) != n:
            raise EOFError()
        return data

    def _send(self, code, payload):
        size = len(payload)
        if size > 65535:
            raise ValueError("Codex request too large")
        data = bytes([128 + code]) + (
            bytes([128 + size]) if size < 126 else b"\xfe" + struct.pack("!H", size)
        )
        mask = os.urandom(4)
        with self.lock:
            self.proc.stdin.write(data + mask + bytes(v ^ mask[i % 4] for i, v in enumerate(payload)))
            self.proc.stdin.flush()

    def _put(self, item):
        while not self.closed.is_set():
            try:
                self.pending.put(item, timeout=0.2)
                return
            except queue.Full:
                pass

    def _pump(self):
        try:
            h = bytearray()
            while not h.endswith(b"\r\n\r\n") and len(h) < 8192:
                h.extend(self._read(1))
            expected = base64.b64encode(
                hashlib.sha1(self.key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()
            )
            if not h.startswith(b"HTTP/1.1 101 ") or not any(
                x.lower().startswith(b"sec-websocket-accept:")
                and x.split(b":", 1)[1].strip() == expected
                for x in bytes(h).split(b"\r\n")
            ):
                raise ValueError()
            self._put(True)
            buf = bytearray()
            while not self.closed.is_set():
                head, n = self._read(2)
                code = head & 15
                if head & 112 or n > 127 or code not in (0, 1, 8, 9, 10):
                    break
                if n == 126:
                    n = struct.unpack("!H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", self._read(8))[0]
                if n + len(buf) > 8388608 or code == 8:
                    break
                fragment = self._read(n)
                if code == 9:
                    self._send(10, fragment)
                elif code in (0, 1):
                    buf.extend(fragment)
                    if head & 128:
                        msg = json.loads(buf.decode("utf-8"))
                        if isinstance(msg, dict) and "id" in msg and "method" not in msg:
                            self._put(msg)
                        buf.clear()
        except (OSError, EOFError, ValueError, TypeError):
            pass
        finally:
            self._put(None)

    def _next(self, timeout=9):
        try:
            item = self.pending.get(timeout=max(0.01, min(timeout, self.end - time.monotonic())))
        except queue.Empty:
            raise RuntimeError("Codex service timed out. Check state before retrying.")
        if item is None:
            raise RuntimeError(
                "Codex daemon unavailable or disconnected. Open the existing session on this host. Do not auto-retry."
            )
        return item

    def _json(self, obj):
        self._send(1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def ask(self, method, params):
        self.seq += 1
        self._json(dict(method=method, params=params, id=self.seq))
        while True:
            reply = self._next()
            if reply.get("id") != self.seq:
                continue
            if "error" in reply:
                code = reply["error"].get("code")
                raise RuntimeError(
                    "Codex %s rejected (code %s). Check CLI compatibility and thread state."
                    % (method, code)
                )
            return reply["result"]


THREAD_OPS = {
    "start_codex",
    "list_codex_threads",
    "codex_thread_status",
    "codex_thread_reply",
    "send_codex_message",
    "set_codex_goal",
}
THREAD_MUTATE = {"send_codex_message", "set_codex_goal"}
THREAD_UUID = r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"


def thread_validate(q):
    op = q["op"]
    if op not in THREAD_OPS:
        raise ValueError("Unsupported Codex thread operation")
    if op == "start_codex":
        text = q["prompt"]
        title = q.get("title", "")
        if q["mode"] not in ("read-only", "workspace-write"):
            raise ValueError("Use read-only or workspace-write")
        if (
            not text.strip()
            or len(text) > 12000
            or any(ord(c) < 32 and c not in "\r\n\t" for c in text)
        ):
            raise ValueError("Use a non-empty initial prompt up to 12000 characters")
        if len(title) > 100 or any(ord(c) < 32 or ord(c) == 127 for c in title):
            raise ValueError("Use a single-line thread title up to 100 characters")
        return
    if op == "list_codex_threads":
        if not 1 <= q["limit"] <= 30 or not 0 <= q["offset"] <= 180:
            raise ValueError("Use limit 1..30 and offset 0..180")
        return
    if not re.fullmatch(THREAD_UUID, q["thread_id"]):
        raise ValueError(
            "Use exact Codex thread UUID from list_codex_threads, never a PID or MCP task ID"
        )
    if op in THREAD_MUTATE:
        text = q["message" if op == "send_codex_message" else "objective"]
        limit = 4000 if op == "set_codex_goal" else 8000
        if (
            not text.strip()
            or len(text) > limit
            or any(ord(c) < 32 and c not in "\r\n\t" for c in text)
        ):
            raise ValueError("Invalid Codex message or goal")
        if text.lstrip().startswith("/goal"):
            raise ValueError("Use set_codex_goal for a persistent goal, not slash-command text")
        if op == "set_codex_goal":
            mode = q.get("mode", "create")
            snap = q.get("expected_goal_snapshot", "")
            budget = q.get("token_budget")
            if mode not in ("create", "replace", "append"):
                raise ValueError("Use goal mode create, replace or append")
            if mode == "create" and snap:
                raise ValueError("Do not provide a snapshot for create")
            if mode != "create" and not re.fullmatch("[0-9a-f]{64}", snap):
                raise ValueError("Use goal.snapshot from codex_thread_status as expected_goal_snapshot")
            if (budget is None and mode == "create") or (
                budget is not None and (type(budget) is not int or not 1000 <= budget <= 500000)
            ):
                raise ValueError(
                    "Use token_budget 1000..500000. Only edits can inherit the existing budget."
                )
        if op == "send_codex_message" and q["delivery"] not in ("queue", "live", "resume"):
            raise ValueError("Use queue, live or resume")


def thread_matches(t, folder):
    if t.get("ephemeral") or t.get("parentThreadId") or t.get("attachedToThreadId"):
        return False
    if t.get("source") not in ("cli", "vscode", "appServer") or not t.get("cwd"):
        return False
    if folder is None:
        return os.name == "nt"

    def normalized(path):
        return os.path.normcase(os.path.normpath(path))

    return normalized(t["cwd"]) == normalized(folder)


def thread_status_type(t):
    return (t.get("status") or {}).get("type", "unknown")


def thread_list(rpc, folder, q):
    params = dict(
        limit=40,
        archived=False,
        sortKey="updated_at",
        sortDirection="desc",
        sourceKinds=["cli", "vscode", "appServer"],
    )
    if folder:
        params["cwd"] = folder
    if os.name != "nt":
        params["currentAccountOnly"] = True
    want = q["offset"] + q["limit"]
    rows = []
    for unused in range(7):
        response = rpc.ask("thread/list", params)
        for t in response["data"]:
            if not thread_matches(t, folder):
                continue
            status = thread_status_type(t)
            rows.append(
                dict(
                    thread_id=t["id"],
                    title=(t.get("name") or "")[:120],
                    folder=os.path.basename(t["cwd"]),
                    source=t.get("source"),
                    daemon_status=status,
                    updated_at=t.get("updatedAt"),
                )
            )
        if len(rows) > want or not response.get("nextCursor"):
            break
        params["cursor"] = response["nextCursor"]
    return dict(
        threads=rows[q["offset"] : want],
        more=len(rows) > want or bool(response.get("nextCursor")),
        note="Only saved interactive threads. notLoaded is daemon-local and may still be open in another client.",
    )


def thread_selected(rpc, thread_id, folder):
    args = dict(
        includedThreadIds=[thread_id],
        archived=False,
        limit=2,
        sourceKinds=["cli", "vscode", "appServer"],
    )
    if folder:
        args["cwd"] = folder
    if os.name != "nt":
        args["currentAccountOnly"] = True
    selected = rpc.ask("thread/list", args)["data"]
    if not any(t.get("id") == thread_id and thread_matches(t, folder) for t in selected):
        raise ValueError(
            "Thread not found for this project, archived, unsupported, or not visible to this account"
        )
    t = rpc.ask("thread/read", dict(threadId=thread_id, includeTurns=False))["thread"]
    if t["id"] != thread_id or not thread_matches(t, folder):
        raise ValueError("Thread identity or project changed")
    return t


def thread_turns(rpc, tid, with_text):
    return rpc.ask(
        "thread/turns/list",
        dict(
            threadId=tid,
            limit=3 if with_text else 1,
            sortDirection="desc",
            itemsView="full" if with_text else "notLoaded",
            deferImages=True,
        ),
    )["data"]


def goal_snapshot(tid, goal):
    # Usage counters and updatedAt can change continuously while the goal runs.
    if goal.get("threadId") != tid or not isinstance(goal.get("objective"), str):
        raise ValueError("Codex returned an incomplete or mismatched goal")
    stable = [tid, goal.get("createdAt"), goal["status"], goal.get("tokenBudget"), goal["objective"]]
    return hashlib.sha256(
        json.dumps(stable, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()


def apply_goal(rpc, q, result):
    tid = q["thread_id"]
    mode = q.get("mode", "create")
    objective = q["objective"].strip()
    budget = q.get("token_budget")
    current = rpc.ask("thread/goal/get", dict(threadId=tid))["goal"]
    if mode == "create":
        if current is not None:
            raise ValueError(
                "Goal exists. For an approved edit, read codex_thread_status then use replace or append with expected_goal_snapshot."
            )
        status = "active"
    else:
        if current is None or goal_snapshot(tid, current) != q["expected_goal_snapshot"]:
            raise ValueError(
                "Goal changed or removed. Nothing written. Check codex_thread_status and obtain new approval."
            )
        if mode == "append":
            objective = current["objective"].rstrip() + "\n\n" + objective
        if len(objective) > 4000:
            raise ValueError("Combined goal exceeds 4000 characters. Nothing written.")
        if budget is None:
            budget = current.get("tokenBudget")
        if objective == current["objective"] and budget == current.get("tokenBudget"):
            raise ValueError("No goal change requested")
        # Editing a stopped or completed goal must not implicitly restart it.
        status = "active" if current["status"] == "active" else "paused"
    params = dict(threadId=tid, objective=objective, status=status, origin="user")
    if budget is not None:
        params["tokenBudget"] = budget
    # One in-place request, never clear the old goal or submit a chat turn.
    try:
        written = rpc.ask("thread/goal/set", params)["goal"]
        verified = rpc.ask("thread/goal/get", dict(threadId=tid))["goal"]
        for item in (written, verified):
            if (
                not item
                or item.get("threadId") != tid
                or item.get("objective") != objective
                or item.get("tokenBudget") != budget
                or item.get("status") != status
            ):
                raise ValueError("Goal verification mismatch")
    except (OSError, RuntimeError, KeyError, ValueError, TypeError):
        raise RuntimeError(
            "Goal write not verified. Inspect codex_thread_status before any retry. Do not resend automatically."
        )
    result.update(
        goal_status=status,
        token_budget=budget,
        created=mode == "create",
        mode=mode,
        verified=True,
        goal_snapshot=goal_snapshot(tid, verified),
    )
    return result


def new_conversation(rpc, folder, q):
    """Create in the shared service, then persist by submitting exactly one first turn."""
    if not folder or not os.path.isabs(folder):
        raise ValueError("An explicitly registered project is required")
    mode = q["mode"]
    params = dict(
        cwd=folder,
        ephemeral=False,
        sandbox=mode,
        approvalPolicy="on-request",
        approvalsReviewer="user",
        config={"sandbox_workspace_write.network_access": False},
    )
    started = rpc.ask("thread/start", params)
    t = started["thread"]
    tid = t.get("id", "")
    if (
        not re.fullmatch(THREAD_UUID, tid)
        or not thread_matches(t, folder)
        or t.get("ephemeral") is not False
        or t.get("canAcceptDirectInput") is False
    ):
        raise RuntimeError(
            "New Codex thread identity or project not verified. Initial prompt not sent."
        )
    sandbox = started.get("sandbox") or {}
    actual = {"readOnly": "read-only", "workspaceWrite": "workspace-write"}.get(sandbox.get("type"))
    if (
        not actual
        or (mode == "read-only" and actual != "read-only")
        or sandbox.get("networkAccess")
        or started.get("approvalPolicy") not in ("on-request", "untrusted")
    ):
        raise RuntimeError("Codex returned unexpected permissions. Initial prompt not sent.")
    title = q.get("title", "").strip() or (
        "Antigravity · " + os.path.basename(folder)[:60] + " · " + tid[-8:]
    )
    result = dict(
        thread_id=tid,
        interactive=True,
        mode=actual,
        requested_mode=mode,
        listed=False,
        initial_turn="unconfirmed",
        title=title,
    )
    if mode != actual:
        result["permission_notice"] = "This daemon restricted the project to read-only."
    try:
        rpc.ask("thread/name/set", dict(threadId=tid, name=title))
    except RuntimeError:
        result["title"] = None
    # A timeout after turn/start can still mean success. Never replay a prompt.
    try:
        turn = rpc.ask(
            "turn/start",
            dict(
                threadId=tid,
                clientUserMessageId=str(uuid.uuid4()),
                input=[dict(type="text", text=q["prompt"], text_elements=[])],
            ),
        )["turn"]
        if not turn.get("id"):
            raise ValueError("Missing turn ID")
        result.update(initial_turn="accepted", turn_id=turn["id"], turn_status=turn.get("status"))
    except (OSError, RuntimeError, KeyError, ValueError, TypeError):
        result["warning"] = (
            "Initial turn not confirmed. Inspect this UUID and the project list before any retry."
        )
        return result
    # The index can lag the acknowledged turn. Verify with the exact same filters as follow-ups.
    for delay in (0, 0.15, 0.4, 0.8):
        if delay:
            time.sleep(delay)
        try:
            current = thread_selected(rpc, tid, folder)
            result.update(
                listed=True,
                daemon_status=thread_status_type(current),
                title=current.get("name") or result.get("title"),
            )
            break
        except ValueError:
            continue
        except (OSError, RuntimeError, KeyError, TypeError):
            break
    if not result["listed"]:
        result["warning"] = (
            "First turn accepted. Listing not confirmed. Check this UUID before retrying."
        )
    return result


def thread_action(rpc, folder, q):
    thread_validate(q)
    op = q["op"]
    if op == "start_codex":
        return new_conversation(rpc, folder, q)
    if op == "list_codex_threads":
        return thread_list(rpc, folder, q)
    tid = q["thread_id"]
    ref = dict(threadId=tid)
    t = thread_selected(rpc, tid, folder)
    status = thread_status_type(t)
    live = status in ("active", "idle")
    result = dict(thread_id=tid, daemon_status=status, loaded_here=live)
    if not live:
        result["note"] = (
            "Not loaded by this daemon. A desktop or IDE may own the conversation separately."
        )
    if op == "codex_thread_status":
        result["active_flags"] = (t.get("status") or {}).get("activeFlags", [])
        try:
            queued = rpc.ask("thread/queue/list", dict(threadId=tid, limit=30))
            result["queued_ids"] = [x["id"] for x in queued["data"]]
            result["more_queued"] = bool(queued.get("nextCursor"))
        except RuntimeError:
            result["queue_unavailable"] = True
        try:
            goal = rpc.ask("thread/goal/get", ref).get("goal")
            result["goal"] = (
                {k: goal.get(k) for k in ("status", "tokenBudget", "tokensUsed", "timeUsedSeconds")}
                if goal
                else None
            )
            if goal:
                result["goal"]["snapshot"] = goal_snapshot(tid, goal)
                if q.get("include_goal_objective") is True:
                    result["goal"]["objective"] = goal["objective"]
        except RuntimeError:
            result["goal_unavailable"] = True
        try:
            last = thread_turns(rpc, tid, False)
            result["last_stored_turn"] = (
                {k: last[0].get(k) for k in ("id", "status", "completedAt")} if last else None
            )
        except RuntimeError:
            result["turn_status_unavailable"] = True
        return result
    if op == "codex_thread_reply":
        for turn in thread_turns(rpc, tid, True):
            for item in reversed(turn.get("items") or []):
                if item.get("type") == "agentMessage" and item.get("text"):
                    body = item["text"]
                    result.update(
                        turn_id=turn["id"],
                        turn_status=turn["status"],
                        phase=item.get("phase"),
                        text=body[:8000],
                        truncated=len(body) > 8000,
                    )
                    return result
        result["text"] = None
        return result
    if t.get("canAcceptDirectInput") is False or status not in ("idle", "active", "notLoaded"):
        raise ValueError("This thread cannot currently accept direct input")
    if op == "set_codex_goal":
        if not live:
            raise ValueError("Open this thread on the shared daemon first. No goal set.")
        return apply_goal(rpc, q, result)
    if not live and q["delivery"] == "live":
        raise ValueError("Not loaded by this daemon. Nothing queued. Use queue to leave a message.")
    if not live and q["delivery"] == "resume":
        # Never issue a competing turn/start. Let the server enforce thread writer ownership.
        existing = rpc.ask("thread/queue/list", dict(threadId=tid, limit=1))
        if existing.get("data") or rpc.ask("thread/goal/get", ref).get("goal"):
            raise ValueError("A queue or goal already exists. Resume it in the original client first.")
        t = rpc.ask("thread/resume", dict(threadId=tid, excludeTurns=True))["thread"]
        if (
            t["id"] != tid
            or not thread_matches(t, folder)
            or thread_status_type(t) not in ("idle", "active")
        ):
            raise ValueError("Could not verify resumed thread. No message sent.")
        result.update(daemon_status=thread_status_type(t), loaded_here=True, resumed=True)
        result.pop("note", None)
    client_id = str(uuid.uuid4())
    submission = rpc.ask(
        "thread/queue/add",
        dict(
            threadId=tid,
            clientUserMessageId=client_id,
            input=[
                dict(type="text", text="[Antigravity / ssh-gpu]\n" + q["message"], text_elements=[])
            ],
        ),
    )["queuedSubmission"]
    if submission.get("clientUserMessageId") != client_id or not submission.get("id"):
        raise RuntimeError("Unknown queue outcome. Inspect queue before retrying.")
    result.update(
        queued_id=submission["id"],
        accepted=True,
        delivery="accepted_by_live_daemon" if result["loaded_here"] else "queued_for_resume",
        execution_confirmed=False,
        next="Check codex_thread_status. Never auto-resend.",
    )
    return result


def existing_thread(folder, q):
    thread_validate(q)
    with ThreadRPC() as rpc:
        return thread_action(rpc, folder, q)
