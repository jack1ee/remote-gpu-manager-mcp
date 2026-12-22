"""Antigravity App PreToolUse policy for this ssh-gpu installation only.

A preflight record is not permission to execute. Only a subsequent tools/call
delivered by the verified desktop launcher can consume the matching record.
"""

import contextlib
import hashlib
import json
import re
import runpy
import sqlite3
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parent
HOOKS = Path.home() / ".gemini/config/hooks.json"
HOOK_NAME = "ssh-gpu-review"
DATABASE = BASE / "review.sqlite3"
TTL = 180
SETTINGS = runpy.run_path(str(BASE / "settings.py"))
THREAD_READ = frozenset({"list_codex_threads", "codex_thread_status", "codex_thread_reply"})
THREAD_WRITE = frozenset({"send_codex_message", "set_codex_goal"})
THREADS = THREAD_READ | THREAD_WRITE
READ = (
    frozenset(
        "list_servers gpu_status list_files read_file list_jobs read_logs git_status "
        "list_processes inspect_process codex_status list_codex_tasks codex_result".split()
    )
    | THREAD_READ
)
CHANGE = (
    frozenset(
        "write_file upload_file download_file run_python start_training pause_job "
        "resume_job terminate_job start_codex start_codex_task cancel_codex".split()
    )
    | THREAD_WRITE
)
PLAIN = {".txt", ".md", ".rst", ".log"}
SPECIAL = {
    "agents.md",
    "agent.md",
    "claude.md",
    "gemini.md",
    "skill.md",
    "instructions.md",
    "copilot-instructions.md",
    "requirements.txt",
    "constraints.txt",
    "cmakelists.txt",
    "manifest.txt",
    "pip.txt",
}
PRIVATE = {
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
    ".ssh-gpu-mcp",
    "id_rsa",
    "id_ed25519",
    "authorized_keys",
    "credentials.json",
}


def definition():
    cmd = subprocess.list2cmdline(
        [
            str(BASE / ".venv/Scripts/python.exe"),
            "-I",
            "-B",
            "-X",
            "utf8",
            str(BASE / "antigravity_review.py"),
        ]
    )
    return {
        "enabled": True,
        "PreToolUse": [
            {
                "matcher": "^(call_mcp_tool|mcp_ssh-gpu_.*)$",
                "hooks": [{"type": "command", "command": cmd, "timeout": 10}],
            }
        ],
    }


def installed():
    try:
        return json.loads(HOOKS.read_text(encoding="utf-8-sig")).get(HOOK_NAME) == definition()
    except (ValueError, OSError, AttributeError):
        return False


def extract(event):
    if event.get("hookEventName", "PreToolUse") != "PreToolUse":
        return None
    # Global hooks.json is shared with the IDE and CLI. Only target desktop conversations.
    brain = Path.home() / ".gemini/antigravity/brain"
    if not any(
        isinstance(event.get(k), str) and Path(event[k]).is_relative_to(brain)
        for k in ("transcriptPath", "artifactDirectoryPath")
    ):
        return None
    call = event["toolCall"]
    name, args = call["name"], call.get("args", {})
    if name == "call_mcp_tool":
        if not isinstance(args, dict) or args.get("ServerName") != "ssh-gpu":
            return None
        if set(args) - {"ServerName", "ToolName", "Arguments", "toolSummary"}:
            return None
        name, args = args["ToolName"], args.get("Arguments", {})
        if isinstance(args, str):
            args = json.loads(args)
    elif name.startswith("mcp_ssh-gpu_"):
        name = name[len("mcp_ssh-gpu_") :]
    else:
        return None
    if not isinstance(args, dict) or name not in READ | CHANGE:
        raise ValueError("Unknown ssh-gpu tool or malformed parameters")
    return name, args


def safe_path(path):
    if not isinstance(path, str) or len(path) > 1024 or "\\" in path:
        return False
    parts = path.lower().split("/")
    return len(parts) <= 40 and all(
        p not in PRIVATE | {"", ".", ".."}
        and not p.startswith(".env")
        and not p.endswith((".pem", ".p12", ".key", ".pfx"))
        and not any(ord(c) < 32 or unicodedata.category(c) in ("Cf", "Zl", "Zp") for c in p)
        for p in parts
    )


def new_download(name):
    if not isinstance(name, str) or not re.fullmatch(r"[\w][\w .+-]{0,159}", name):
        return False
    folder = BASE / "exchange"
    target = folder / name
    return (
        not name.endswith((" ", "."))
        and not Path(name).is_reserved()
        and folder.is_dir()
        and not folder.is_symlink()
        and not folder.is_junction()
        and not target.is_symlink()
        and not target.is_junction()
        and target.resolve().parent == folder
        and not target.exists()
    )


def plain_create(a):
    path, body = a["path"], a["content"]
    file = Path(path)
    return (
        a.get("expected_sha256", "new") == "new"
        and set(a) <= {"server", "project", "path", "content", "expected_sha256"}
        and file.suffix.lower() in PLAIN
        and file.name.lower() not in SPECIAL
        and not file.name.lower().startswith(("requirements", "constraints"))
        and all(re.fullmatch(r"[\w][\w .+-]*", p) for p in path.split("/"))
        and isinstance(body, str)
        and len(body.encode("utf-8")) <= 512 * 1024
        and not body.startswith("#!")
        and not any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\r\n\t" for c in body)
    )


def goal_warning(args):
    mode = args.get("mode", "create")
    if mode == "create":
        return "创建持续目标，可能自动执行并消耗额度。请核对会话、目标和预算。"
    action = "在原目标末尾追加要求" if mode == "append" else "完整替换原目标"
    budget = (
        "沿用原预算（含未设上限）"
        if args.get("token_budget") is None
        else "新预算为 %s tokens" % args["token_budget"]
    )
    return (
        "仅本次确认%s？%s。更改正文将重置目标用量统计。活跃目标继续运行，其他状态设为暂停。"
        "请核对服务器、项目、会话 UUID 和变更内容。" % (action, budget)
    )


def policy(op, args):
    if op not in READ | CHANGE:
        raise ValueError("Unknown ssh-gpu tool")
    servers = SETTINGS["load_servers"](BASE)
    s, project = args.get("server", ""), args.get("project", "")
    no_target = {"list_servers", "codex_result", "cancel_codex"}
    if op in {"codex_result", "cancel_codex"} and not re.fullmatch("[0-9a-f]{32}", args["task_id"]):
        return "deny", "无效的 Codex 任务编号。"
    if op not in no_target:
        if s == "local" and op in (
            {"codex_status", "start_codex", "start_codex_task", "list_codex_tasks"} | THREADS
        ):
            projects = SETTINGS["load_projects"](BASE)
        elif s in servers:
            projects = servers[s]["projects"]
        elif (op == "gpu_status" and args.get("server", "all") == "all") or (
            op == "list_codex_tasks" and not s
        ):
            projects = None
        else:
            return "deny", "服务器不在 ssh-gpu 白名单内。"
        optional = {"gpu_status", "list_files", "list_jobs", "codex_status", "list_codex_tasks"}
        if s == "local":
            optional.update(THREADS)
        if (project and projects is not None and project not in projects) or (
            not project and op not in optional
        ):
            return "deny", "项目未登记。"
    if op in {"write_file", "upload_file", "download_file", "list_files", "read_file", "read_logs"}:
        path = args.get("path", "")
        if not (
            (op == "list_files" and args.get("path", ".") == ".")
            or (op == "read_logs" and path == "" and args.get("job_id"))
            or safe_path(path)
        ):
            return "deny", "需要项目内的安全相对路径。"
    if op in THREADS:
        if op != "list_codex_threads" and not re.fullmatch(
            r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", args.get("thread_id", "")
        ):
            return "deny", "请使用完整的 Codex 会话 UUID。"
        if op == "send_codex_message":
            return (
                "force_ask",
                "向已有 Codex 对话发送下一条指令，可能立即执行并沿用原权限。resume 还会尝试恢复会话。请核对主机、会话 ID 和消息。",
            )
        if op == "set_codex_goal":
            mode = args.get("mode", "create")
            snapshot = args.get("expected_goal_snapshot", "")
            if mode not in ("create", "replace", "append") or (mode == "create" and snapshot):
                return "deny", "请明确选择创建、追加或替换目标。"
            if mode != "create" and not re.fullmatch("[0-9a-f]{64}", snapshot):
                return "deny", "请先从 codex_thread_status 获取当前 goal.snapshot。"
            return "force_ask", goal_warning(args)
        if op == "codex_thread_status" and args.get("include_goal_objective", False) is not False:
            return "force_ask", "允许将该会话的目标正文返回给反重力？可能包含项目资料。"
        if op == "codex_thread_reply":
            return "force_ask", "允许将该对话最近一条助手消息返回给反重力？可能包含项目内容。"
        if s == "local" and not project:
            return "force_ask", "读取未限定项目的本机 Codex 会话元数据，可能包括其他本机项目的标题。"
    if op in READ:
        return "auto_approve", "ssh-gpu 白名单内的只读查询。"
    if op == "download_file":
        if not new_download(args["local_name"]):
            return "deny", "下载仅允许在 exchange 中新建文件，请换用未占用的普通文件名。"
        if set(args) == {"server", "project", "path", "local_name"}:
            return "auto_approve", "下载到本机 exchange 新文件，服务端再次检查且禁止覆盖。"
    if op == "write_file" and plain_create(args):
        return "auto_approve", "仅新建普通文本，目标已存在时服务端拒绝写入。"
    if op == "start_codex":
        if args.get("display", "auto") not in ("auto", "terminal", "none") or "minutes" in args:
            return "deny", "交互线程请使用 display 参数，限时后台任务请使用 start_codex_task。"
        if args.get("mode", "read-only") not in ("read-only", "workspace-write"):
            return "deny", "不支持该权限模式。"
        reason = "将在指定项目创建持久交互线程并发送第一条消息。"
        if args.get("display", "auto") != "none":
            reason += "本次还会打开 Codex 桌面或交互终端。"
        if servers.get(s, {}).get("temporary_proxy"):
            return "force_ask", reason + "使用服务器上已有的 Codex 服务，不自动转发代理。"
        return "allow", reason
    if op == "start_codex_task" and servers.get(s, {}).get("temporary_proxy"):
        return (
            "force_ask",
            "在该主机启动 Codex 可能临时转发本机代理，同机其他用户可能使用。仅本次任务有效，请明确确认。",
        )
    if op == "terminate_job":
        return "force_ask", "终止训练可能损失进度。请确认目标、进程范围以及是否强制终止。"
    return "allow", "交由反重力常规权限审查。"


def fingerprint(op, args):
    data = json.dumps(
        [op, args], ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(data.encode("ascii")).hexdigest()


@contextlib.contextmanager
def db():
    if DATABASE.is_symlink() or DATABASE.is_junction():
        raise OSError("Invalid review store")
    with contextlib.closing(sqlite3.connect(DATABASE, timeout=2)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS reviews (ts REAL, tool TEXT, decision TEXT, digest TEXT, used INTEGER)"
        )
        yield conn


def note(op, args, decision):
    # Store no path, content, prompt, conversation ID or arguments.
    now = time.time()
    key = fingerprint(op, args) if op in (CHANGE | THREAD_READ) and decision != "deny" else None
    with db() as c:
        c.execute("DELETE FROM reviews WHERE ts < ?", (now - 30 * 86400,))
        c.execute("UPDATE reviews SET digest=NULL WHERE digest IS NOT NULL AND ts < ?", (now - TTL,))
        c.execute("INSERT INTO reviews VALUES(?,?,?,?,0)", (now, op, decision, key))


def consume(op, args):
    if op not in (CHANGE | THREAD_READ) or not installed() or not DATABASE.is_file():
        return None
    try:
        now = time.time()
        key = fingerprint(op, args)
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT rowid,decision FROM reviews WHERE tool=? AND digest=? AND used=0 "
                "AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1",
                (op, key, now - TTL, now),
            ).fetchone()
            if not row or row[1] not in {"auto_approve", "allow", "force_ask"}:
                return None
            expected, _ = policy(op, args)
            if row[1] != expected:
                return None
            c.execute("UPDATE reviews SET used=1,digest=NULL WHERE rowid=?", (row[0],))
            return expected
    except Exception:
        return None


def review(event):
    try:
        parsed = extract(event)
        if parsed is None:
            return {}
        op, args = parsed
        decision, reason = policy(op, args)
        note(op, args, decision)
        return {"decision": decision, "reason": reason}
    except Exception:
        return {"decision": "deny", "reason": "ssh-gpu 无法核实审查参数或记录本次请求，已阻止调用。"}


if __name__ == "__main__":
    try:
        response = review(json.load(sys.stdin))
    except Exception:
        response = {"decision": "deny", "reason": "Invalid hook input"}
    print(json.dumps(response, ensure_ascii=True))
