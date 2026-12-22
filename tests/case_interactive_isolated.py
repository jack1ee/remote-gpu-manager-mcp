"""Exercise thread creation and follow-ups against an isolated Codex server and loopback stub."""

import json
import os
import queue
import runpy
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


bridge = globals().get("offline_module") or runpy.run_path(
    str(Path(__file__).resolve().parent / "thread_bridge.py")
)
exe = bridge["thread_cli"]()


class Fixture:
    def ask(self, m, args):
        return ask(m, args)


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if not self.path.endswith("/responses"):
            self.send_error(404)
            return
        ident = "resp_" + uuid.uuid4().hex
        msg = dict(
            type="message",
            id="msg_" + uuid.uuid4().hex,
            role="assistant",
            phase="final_answer",
            content=[dict(type="output_text", text="fixture response")],
        )
        events = [
            dict(type="response.created", response=dict(id=ident)),
            dict(type="response.output_item.added", output_index=0, item=dict(msg, content=[])),
            dict(type="response.output_item.done", output_index=0, item=msg),
            dict(type="response.completed", response=dict(id=ident, status="completed", output=[msg])),
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(
                ("event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n").encode()
            )
        self.wfile.flush()


with tempfile.TemporaryDirectory(prefix="thread-check-") as td:
    home = Path(td)
    http = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    with open(str(home / "config.toml"), "w", encoding="utf-8") as config:
        config.write(
            'model_provider="fixture"\nmodel="offline"\n[model_providers.fixture]\nname="mock"\nbase_url="http://127.0.0.1:%d/v1"\nwire_api="responses"\n'
            % http.server_port
        )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX", "OPENAI", "AZURE"))}
    env.update(
        CODEX_HOME=str(home),
        HOME=str(home),
        USERPROFILE=str(home),
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
    )
    env.update(NO_PROXY="localhost,127.0.0.1", ALL_PROXY="http://127.0.0.1:1")

    def start():
        global p, items
        p = subprocess.Popen(
            [str(exe), "app-server"],
            cwd=td,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        items = queue.Queue()

        def reader(proc, q):
            for line in proc.stdout:
                q.put(json.loads(line.decode("utf-8")))
            q.put(None)

        threading.Thread(target=reader, args=(p, items), daemon=True).start()
        init = ask(
            "initialize",
            dict(
                clientInfo=dict(name="remote_gpu_manager_mcp", title="Offline test", version="2.4.0"),
                capabilities=dict(experimentalApi=True),
            ),
        )
        if Path(init.get("codexHome", "")).resolve() != home.resolve():
            raise RuntimeError("Isolated CODEX_HOME is required")
        ask("initialized", {}, True)

    def stop():
        p.stdin.close()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()

    def ask(method, params, notification=False):
        msg = dict(method=method, params=params)
        if not notification:
            msg.update(id=42)
        p.stdin.write(json.dumps(msg).encode() + b"\n")
        p.stdin.flush()
        if notification:
            return
        while True:
            event = items.get(timeout=9)
            if event is None:
                raise RuntimeError("exited")
            if event.get("id") == 42:
                if event.get("error"):
                    raise ValueError((method, str(event["error"])[:250]))
                return event["result"]

    try:
        start()

        def action(op, **params):
            return bridge["thread_action"](Fixture(), td, dict(op=op, **params))

        def completed(tid, previous=None):
            for _ in range(60):
                status = action("codex_thread_status", thread_id=tid)["last_stored_turn"]
                if status and status["id"] != previous and status["status"] == "completed":
                    return status["id"]
                time.sleep(0.1)
            raise AssertionError("Stub turn was not completed: " + str(status))

        initial = action("start_codex", prompt="isolated message", title="交互测试", mode="read-only")
        assert (
            initial["listed"]
            and initial["initial_turn"] == "accepted"
            and initial["mode"] == "read-only"
        ), initial
        tid = initial["thread_id"]
        assert action("list_codex_threads", limit=10, offset=0)["threads"][0]["thread_id"] == tid
        assert completed(tid) == initial["turn_id"]
        assert action("codex_thread_reply", thread_id=tid)["text"] == "fixture response"
        print(
            "PASS real Codex thread/start, turn/start, list, status and assistant reply with a loopback stub"
        )
        sent = action("send_codex_message", thread_id=tid, delivery="live", message="second message")
        assert sent["accepted"] and sent["thread_id"] == tid
        second = completed(tid, initial["turn_id"])
        stop()
        start()
        row = action("list_codex_threads", limit=10, offset=0)["threads"][0]
        assert row["thread_id"] == tid and row["title"] == "交互测试"
        assert action("codex_thread_reply", thread_id=tid)["turn_id"] == second
        print("PASS second turn in same thread, saved title and both turns survived server restart")
    finally:
        if p.poll() is None:
            stop()
        http.shutdown()
        http.server_close()
