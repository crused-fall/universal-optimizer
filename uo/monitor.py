"""Live frame pacing panel, using only the project runtime and the installed NVIDIA driver."""
from __future__ import annotations

import math
import queue
import sys
import threading
import time

from uo.live import Frames, WINDOW

BG, CARD, LINE = "#0c1017", "#151c27", "#293342"
TEXT, MUTE, GREEN, BLUE, GOLD = "#f2f6fc", "#9caec3", "#63efbe", "#76b7ff", "#ffbe76"


def register(sub):
    p = sub.add_parser("monitor", help="open the Windows live FPS and frame-time panel")
    p.add_argument("target", nargs="?", help="optional PID or executable name to preselect")
    p.set_defaults(func=run)


def run(args):
    if sys.platform != "win32":
        raise SystemExit("uo monitor requires Windows")
    import tkinter as tk
    root = tk.Tk()
    Panel(root, args.target)
    root.mainloop()


class PanelEvents(queue.Queue):
    """Apply backpressure instead of discarding fragments of a CSV stream."""

    def __init__(self):
        super().__init__(maxsize=128)

    def put(self, event, block=True, timeout=None):
        super().put((*event, time.monotonic()), block, timeout)


class Panel:
    def __init__(self, root, target=None):
        import tkinter as tk
        from tkinter import ttk
        from uo import monitor_win as backend

        self.backend = backend
        self.root = root
        root.title("UO   /   实时性能监控")
        root.configure(bg=BG)
        root.geometry("820x504")
        root.minsize(760, 476)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.events = PanelEvents()
        self.last_load = None
        self.stop, self.done = threading.Event(), threading.Event()
        self.cpu = self.gpu = None
        self.model = ""
        self.active = self.stopping = False
        self.frames = Frames(0)
        self.started = None
        self.status = "选择正在运行的游戏或输入进程 ID"
        self.frozen = ([], None, None)
        self.error = None
        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.uac = tk.BooleanVar(value=False)
        self.pin = tk.BooleanVar(value=False)
        font = ("Microsoft YaHei UI", -13)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=TEXT,
                        arrowcolor=MUTE, bordercolor=LINE, padding=6, insertcolor=TEXT)
        style.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("disabled", MUTE)],
                  bordercolor=[("focus", GREEN)])
        root.option_add("*TCombobox*Listbox.background", CARD)
        root.option_add("*TCombobox*Listbox.foreground", TEXT)
        root.option_add("*TCombobox*Listbox.selectBackground", "#25544c")
        root.option_add("*TCombobox*Listbox.font", font)
        self.target = ttk.Combobox(root, font=font, postcommand=self.processes, height=12)
        self.target.place(x=24, y=60, relwidth=1, width=-435, height=36)
        if target:
            self.target.set(str(target))
        self.target.bind("<Return>", lambda _: self.start() if not self.active else None)
        self.duration = ttk.Combobox(root, values=["25 秒", "1 分钟", "5 分钟", "15 分钟", "30 分钟", "60 分钟"],
                                     font=font, state="readonly")
        self.duration.current(3)
        self.duration.place(relx=1, x=-399, y=60, width=111, height=36)
        for label, var, x, y, action in [
                ("单次 UAC", self.uac, -281, 64, None),
                ("始终置顶", self.pin, -116, 13, lambda: root.attributes("-topmost", self.pin.get()))]:
            box = tk.Checkbutton(root, text=label, font=font, variable=var, command=action, bg=BG, fg=MUTE,
                                 selectcolor=CARD, activeforeground=TEXT, activebackground=BG,
                                 cursor="hand2", highlightthickness=0, bd=0)
            box.place(relx=1, x=x, y=y, height=28)
            if var is self.uac:
                self.auth = box
        self.action = tk.Button(root, text="开始采集", command=self.toggle, font=(*font, "bold"),
                                bg=GREEN, fg=BG, relief="flat", activebackground=TEXT, cursor="hand2", bd=0)
        self.action.place(relx=1, x=-151, y=60, width=127, height=36)
        self.target.focus_set()
        threading.Thread(target=backend.utilization, args=(self.done, self.events), daemon=True).start()
        self.tick()

    def processes(self):
        import psutil
        entries = []
        for p in psutil.process_iter(["name", "memory_info", "username"]):
            if p.info["name"] and p.info["memory_info"] and p.info["username"]:
                entries.append((p.info["memory_info"].rss, f"{p.info['name']}  ·  {p.pid}"))
        self.target.configure(values=[name for _, name in sorted(entries, reverse=True)])

    def toggle(self):
        if not self.active:
            self.start()
        elif self.started and not self.stopping:
            self.error = None
            self.stopping = True
            self.action.configure(state="disabled")
            self.stop.set()

    def start(self):
        import psutil
        from uo.bench import find_process
        query = self.target.get().rsplit("  ·  ", 1)[-1].strip()
        if self.active:
            return
        if not query:
            self.target.event_generate("<Down>")
            return
        self.error = None
        try:
            proc = find_process(query)
            self.target.set(f"{proc.name()}  ·  {proc.pid}")
        except (psutil.Error, SystemExit, ValueError, OverflowError):
            self.status = "找不到该进程，请重新选择"
            return
        self.frames = Frames(proc.pid)
        self.active, self.stopping = True, False
        self.frozen = ([], None, None)
        self.stop.clear()
        self.started = None
        self.status = "正在启动 PresentMon"
        for widget in (self.target, self.duration, self.auth, self.action):
            widget.configure(state="disabled")
        self.seconds = [25, 60, 300, 900, 1800, 3600][self.duration.current()]
        elevate = self.uac.get()
        self.uac.set(False)
        threading.Thread(target=self.backend.stream,
                         args=(proc.pid, self.seconds, elevate, self.stop, self.events), daemon=True).start()

    def close(self):
        from tkinter import messagebox
        if self.active and not messagebox.askokcancel(
                "关闭面板", "单独关闭面板后，采集器会在计时结束或游戏退出时自动停止。现在关闭？", parent=self.root):
            return
        self.done.set()
        self.root.destroy()

    def tick(self):
        now = time.monotonic()
        # Keep UI callbacks responsive even when the pipe is continuously active.
        for _ in range(64):
            if time.monotonic() - now > .012:
                break
            try:
                kind, payload, received = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "load":
                self.last_load = received
                self.cpu, self.gpu, self.model = payload
            elif kind == "started":
                self.started = payload
                self.action.configure(text="结束采集", bg=GOLD, state="normal")
            elif kind == "stop_failed":
                self.error = payload
                self.stopping = False
                self.action.configure(state="normal")
            elif kind == "data":
                try:
                    self.frames.feed(payload, received)
                except ValueError:
                    self.error = "无法解析 PresentMon 数据，请检查版本"
            elif kind == "error":
                self.error = payload
            elif kind == "done":
                self.active = False
                self.status = self.error or (f"采集完成  ·  {self.frames.count:,} 帧  ·  已保留最后一段曲线"
                                             if self.frames.count else "未采集到画面，请确认游戏正在渲染")
                self.action.configure(text="开始采集", bg=GREEN, state="normal")
                self.target.configure(state="normal")
                self.auth.configure(state="normal")
                self.duration.configure(state="readonly")
                if self.frames.count:
                    self.frozen = self.frames.snapshot(now)
        if self.active:
            self.frozen = self.frames.snapshot(now)
            if self.started:
                self.status = self.error or ("正在结束采集" if self.stopping else
                                             "正在采集" if self.frozen[1] else "等待画面提交")
        if self.last_load is None or now - self.last_load > 2.0:
            self.cpu = self.gpu = None
        backlog = self.events.qsize()
        if backlog and self.active and not self.error:
            self.status = f"采集数据处理中，待处理 {backlog} 条"
        self.draw(now)
        self.root.after(15 if backlog else 200, self.tick)

    def draw(self, now):
        c = self.canvas
        w, h = max(760, c.winfo_width()), max(476, c.winfo_height())
        c.delete("all")

        def text(x, y, s, size=13, color=MUTE, bold=False, right=False, numeric=False):
            family = "Segoe UI" if numeric else "Microsoft YaHei UI"
            c.create_text(x, y, text=s, anchor="e" if right else "w", fill=color,
                          font=(family, -size, "bold" if bold else "normal"))

        def card(x, y, end, bottom):
            c.create_rectangle(x, y, end, bottom, fill=CARD, outline=LINE)

        points, fps, low = self.frozen
        c.create_line(24, 28, 32, 28, 37, 17, 44, 37, 50, 24, 55, 28, 63, 28, fill=GREEN, width=3)
        text(76, 27, "实时性能监控", 18, TEXT, True)
        text(203, 28, "UO   /   PRESENTMON", 12, MUTE, True, numeric=True)
        width = (w-48-30)/4
        for i, (label, value, color, foot) in enumerate([
                ("当前 FPS", fps, GREEN, "最近 1 秒"),
                ("1% Low", low, BLUE, "最近 15 秒  ·  FPS"),
                ("GPU 占用率", self.gpu, GOLD, "NVIDIA  ·  GPU 0"),
                ("CPU 占用率", self.cpu, "#bcabff", "整机  ·  全部核心")]):
            x = 24+i*(width+10)
            card(x, 114, x+width, 222)
            text(x+15, 136, label, 13, TEXT, True)
            val = "—" if value is None else (f"{value:.1f}" if i < 2 else f"{value:.0f}%")
            text(x+14, 167, val, 32, color, True, numeric=True)
            text(x+15, 201, foot, 12)
            if i >= 2 and value is not None:
                c.create_rectangle(x, 219, x+width*value/100, 222, fill=color, outline="")
        card(24, 235, w-24, h-48)
        text(40, 260, "帧时间", 15, TEXT, True)
        text(102, 261, "ms    /    已冻结，系统负载实时更新" if points and not self.active else "ms    /    最近 15 秒", 12)
        if fps:
            text(w-41, 260, f"最近一帧   {points[-1][1]:.2f} ms", 14, GREEN, True, True)
        left, right, top, bottom = 80, w-44, 289, h-82
        peak = max((v for _, v in points), default=0)
        scale = max(25, math.ceil(peak / 10)*10)
        for i in range(5):
            y = bottom-(bottom-top)*i/4
            text(left-10, y, f"{scale*i/4:g}", 12, MUTE, right=True, numeric=True)
            c.create_line(left, y, right, y, fill=LINE)
        for i in range(6):
            x = left+(right-left)*i/5
            text(x-8, bottom+17, f"{(i-5)*3}s", 12, numeric=True)
        if len(points) > 1:
            coords = [(left+(right-left)*(1+t/WINDOW), bottom-(bottom-top)*v/scale) for t, v in points]
            c.create_polygon([(left,bottom), (coords[0][0],bottom), *coords, (coords[-1][0],bottom)],
                             fill="#173334", outline="")
            c.create_line(coords, fill=GREEN, width=1.6)
            x, y = coords[-1]
            c.create_oval(x-3, y-3, x+3, y+3, fill=GREEN, outline="")
        else:
            text(w/2-82, (top+bottom)/2, "等待 PresentMon 帧数据", 14)
        color = GREEN if self.active and fps else GOLD if self.error else MUTE
        c.create_oval(25, h-27, 33, h-19, fill=color, outline="")
        status = self.status
        if self.active and self.started:
            remain = max(0, math.ceil(self.seconds-now+self.started))
            status += f"   ·   {remain//60:02}:{remain%60:02}   ·   {self.frames.count:,} 帧"
        text(43, h-23, status[:36], 12, color)
        text(w-24, h-23, self.model or "未读取到 NVIDIA GPU", 12, MUTE, right=True)
