"""Scroll long Codex requests in a separate foreground dialog. Fail closed on errors."""

import json
import sys
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText


def review(data):
    win = tk.Tk()
    win.title("Remote GPU Manager MCP · 确认 Codex 任务")
    win.attributes("-topmost", True)
    win.geometry(
        "{}x{}".format(min(820, win.winfo_screenwidth() - 80), min(650, win.winfo_screenheight() - 100))
    )
    win.configure(bg="#f7f9fc")
    win.minsize(520, 420)
    allowed = False

    def decide(yes=False):
        nonlocal allowed
        allowed = yes
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", decide)
    win.bind("<Escape>", lambda e: decide())
    win.bind("<Return>", lambda e: decide())
    body = ttk.Frame(win, padding=18)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="确认 Codex 操作", font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    ttk.Label(body, text=data["target"], font=("Microsoft YaHei UI", 10), wraplength=700).pack(
        anchor="w", pady=6
    )
    ttk.Label(body, text=data["warning"], wraplength=690, foreground="#8c3b11").pack(
        anchor="w", pady=(0, 10)
    )
    bottom = ttk.Frame(body)
    bottom.pack(side="bottom", fill="x", pady=(12, 0))
    countdown = ttk.Label(bottom)
    countdown.pack(side="left")
    reject = ttk.Button(bottom, text="拒绝", command=decide, default="active")
    reject.pack(side="right")
    ttk.Button(bottom, text="批准这一次", command=lambda: decide(True)).pack(side="right", padx=12)
    msg = ScrolledText(
        body, wrap="word", font=("Microsoft YaHei UI", 10), padx=12, pady=12, relief="solid", bd=1
    )
    msg.insert("1.0", data["prompt"])
    msg.configure(state="disabled")
    msg.pack(fill="both", expand=True)

    def tick(n):
        if n <= 0:
            return decide()
        countdown.configure(text="{} 秒后自动拒绝".format(n))
        win.after(1000, tick, n - 1)

    tick(90)
    win.after(200, reject.focus_force)
    win.mainloop()
    return allowed


if __name__ == "__main__":
    sys.exit(0 if review(json.load(sys.stdin)) else 2)
