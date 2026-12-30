"""Windows desktop front end. The worker runs in a separate, hidden process."""

import sys, os, json, subprocess, threading, queue, ctypes, traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

HOME = Path(__file__).resolve().parents[1]
ROOT = HOME
PREF = HOME / ".local" / "settings.json"
BG = "#f1f5f7"
INK = "#152f42"
MUTE = "#506979"
ACCENT = "#086859"
FONT = "Microsoft YaHei UI"


class Window:
    def __init__(self, win):
        self.win = win
        self.proc = None
        self.report = None
        self.queue = queue.Queue()
        win.title("听读制书  ·  AudiobookSync")
        win.configure(bg=BG)
        self.scale = win.winfo_fpixels("1i") / 96
        win.minsize(int(755 * self.scale), int(645 * self.scale))
        win.option_add("*Font", (FONT, 10))
        style = ttk.Style(win)
        style.theme_use("clam")
        style.configure(
            "TEntry", padding=5, fieldbackground="white", bordercolor="#cfdae1"
        )
        style.configure("TCombobox", padding=4, arrowsize=14)
        style.configure(
            "TButton",
            padding=(10, 6),
            background="#e1ebef",
            foreground=INK,
            borderwidth=0,
            font=(FONT, 10),
        )
        style.map("TButton", background=[("active", "#d1e1eb")])
        style.configure(
            "Run.TButton",
            background=ACCENT,
            foreground="white",
            font=(FONT, 10, "bold"),
        )
        style.map(
            "Run.TButton", background=[("disabled", "#7a9998"), ("active", "#04574b")]
        )
        style.configure(
            "TProgressbar",
            background="#159480",
            troughcolor="#dde7ed",
            borderwidth=0,
            thickness=5,
        )
        top = tk.Frame(win, bg=INK)
        top.pack(fill="x")
        tk.Label(
            top, text="听读制书", font=(FONT, 18, "bold"), fg="white", bg=INK
        ).pack(side="left", padx=22, pady=13)
        tk.Label(
            top, text="中文有声书    /    EPUB 3", font=(FONT, 10), fg="#c8ddd9", bg=INK
        ).pack(side="left")
        tk.Button(
            top,
            text="使用说明",
            command=lambda: subprocess.Popen(["notepad.exe", str(HOME / "README.md")]),
            fg="white",
            bg=INK,
            activebackground=ACCENT,
            activeforeground="white",
            relief="flat",
            cursor="hand2",
        ).pack(side="right", padx=20)
        panel = tk.Frame(win, bg=BG)
        panel.pack(fill="both", expand=True, padx=22, pady=12)
        self.data = {
            k: tk.StringVar(value=v)
            for k, v in dict(
                book="",
                audio="",
                out=str(ROOT / "output"),
                first="",
                last="",
                mode="自动 · 优先 GPU",
                output_mode="标准内嵌音频",
                workers="3",
                head="",
                tail="",
                cuts="",
            ).items()
        }
        self.keep = tk.BooleanVar()
        self.validate = tk.BooleanVar()
        if PREF.is_file():
            try:
                cfg = json.loads(PREF.read_text("utf8"))
                for k, var in self.data.items():
                    var.set(cfg.get(k, var.get()))
                self.keep.set(cfg.get("keep", False))
                self.validate.set(cfg.get("validate", False))
            except (ValueError, OSError):
                pass

        def line():
            bar = tk.Frame(panel, bg=BG)
            bar.pack(fill="x", pady=4)
            return bar

        def label(bar, text, width=9):
            tk.Label(bar, text=text, bg=BG, fg=INK, width=width, anchor="w").pack(
                side="left"
            )

        def field(bar, key, w=7):
            ttk.Entry(bar, textvariable=self.data[key], width=w).pack(side="left")

        for k, title in [
            ("book", "原版 EPUB"),
            ("audio", "音频文件夹"),
            ("out", "输出文件夹"),
        ]:
            bar = line()
            label(bar, title)
            ttk.Entry(bar, textvariable=self.data[k]).pack(
                side="left", fill="x", expand=True
            )
            ttk.Button(bar, text="选择…", command=lambda key=k: self.pick(key)).pack(
                side="left", padx=(8, 0)
            )
        bar = line()
        label(bar, "输出模式")
        ttk.Combobox(
            bar, textvariable=self.data["output_mode"], state="readonly",
            width=17, values=["标准内嵌音频", "轻量外置音频"],
        ).pack(side="left")
        label(bar, "   外置版需用 Readest Sync Lab，执行内置校验。", 45)
        bar = line()
        label(bar, "集数范围")
        field(bar, "first")
        label(bar, "  至", 4)
        field(bar, "last")
        label(bar, "    留空处理全部。增量制作请包含旧集数。", 40)
        bar = line()
        label(bar, "识别设备")
        ttk.Combobox(
            bar,
            textvariable=self.data["mode"],
            values=["自动 · 优先 GPU", "仅 CPU", "仅 GPU"],
            width=16,
            state="readonly",
        ).pack(side="left")
        label(bar, "   并发", 7)
        ttk.Combobox(
            bar,
            textvariable=self.data["workers"],
            width=3,
            values=["1", "2", "3", "4"],
            state="readonly",
        ).pack(side="left")
        for name, var in [("保留报数", self.keep), ("运行 EPUBCheck", self.validate)]:
            tk.Checkbutton(
                bar, text=name, bg=BG, fg=INK, activebackground=BG, variable=var
            ).pack(side="left", padx=8)
        bar = line()
        label(bar, "片头秒数")
        field(bar, "head")
        label(bar, "   片尾秒数", 11)
        field(bar, "tail")
        label(bar, "   无样本时留空不裁剪", 20)
        ttk.Button(bar, text="单集切点 CSV", command=lambda: self.pick("cuts")).pack(
            side="right"
        )
        bar = line()
        label(bar, "切点文件")
        ttk.Entry(bar, textvariable=self.data["cuts"]).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(bar, text="清空", command=lambda: self.data["cuts"].set("")).pack(
            side="right", padx=(8, 0)
        )
        bar = line()
        self.actions = []
        for text, op in [
            ("扫描文件", "scan"),
            ("试做前 2 集", "test"),
            ("生成听读书", "build"),
        ]:
            btn = ttk.Button(
                bar,
                text=text,
                style="Run.TButton" if op == "build" else "TButton",
                command=lambda mode=op: self.start(mode),
            )
            btn.pack(side="left", padx=(0, 8))
            self.actions.append(btn)
        self.stop = ttk.Button(bar, text="停止", state="disabled", command=self.cancel)
        self.stop.pack(side="right")
        self.progress = ttk.Progressbar(panel, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=6)
        bottom = tk.Frame(panel, bg=BG)
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        self.status = tk.StringVar(value="准备就绪")
        tk.Label(bottom, textvariable=self.status, fg=ACCENT, bg=BG, anchor="w").pack(
            side="left"
        )
        ttk.Button(bottom, text="打开输出", command=self.open_out).pack(side="right")
        self.reportbtn = ttk.Button(
            bottom,
            text="匹配报告",
            command=lambda: os.startfile(self.report),
            state="disabled",
        )
        self.reportbtn.pack(side="right", padx=8)
        self.log = tk.Text(
            panel,
            wrap="word",
            height=7,
            width=60,
            font=(FONT, 9),
            padx=12,
            pady=8,
            bg="white",
            borderwidth=0,
            fg=INK,
        )
        self.log.pack(fill="both", expand=True)
        self.write(
            "先选未配音的 EPUB 和同一演播版本的音频目录。推荐先试做两集。\n支持 0001 标题.mp3、书名 第1集 标题.m4a。自动按正文匹配，原文件保持不变。"
        )
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.after(120, self.pull)

    def write(self, s):
        self.log.config(state="normal")
        self.log.insert("end", s + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def pick(self, k):
        if k == "book":
            p = filedialog.askopenfilename(
                title="选择未配音的 EPUB",
                initialdir=ROOT / "books",
                filetypes=[("EPUB", "*.epub")],
            )
        elif k == "cuts":
            p = filedialog.askopenfilename(filetypes=[("切点文件", "*.csv")])
        else:
            p = filedialog.askdirectory(
                title="选择文件夹",
                initialdir=ROOT / ("audio" if k == "audio" else "output"),
            )
        if p:
            if k in ("book", "audio") and self.data[k].get() != str(Path(p)):
                for name in ("first", "last", "head", "tail", "cuts"):
                    self.data[name].set("")
            self.data[k].set(str(Path(p)))

    def open_out(self):
        p = Path(self.data["out"].get())
        if p.is_dir():
            os.startfile(p)
        else:
            messagebox.showinfo("提示", "输出文件夹尚未创建")

    def start(self, mode):
        if self.proc:
            return
        cfg = {k: v.get().strip().strip('"') for k, v in self.data.items()}
        if (
            not Path(cfg["book"]).is_file()
            or not cfg["audio"]
            or not Path(cfg["audio"]).is_dir()
            or not cfg["out"]
        ):
            return messagebox.showwarning(
                "路径不完整", "请选择 EPUB、音频目录和输出文件夹"
            )
        cfg.update(keep=self.keep.get(), validate=self.validate.get())
        PREF.parent.mkdir(exist_ok=True)
        PREF.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf8")
        engine = {"仅 CPU": "cpu", "仅 GPU": "gpu"}.get(cfg["mode"], "auto")
        cmd = [
            str(Path(sys.executable).with_name("python.exe")),
            "-E",
            "-s",
            "-B",
            "-X",
            "utf8",
            "-u",
            str(HOME / "app/make.py"),
            cfg["book"],
            cfg["audio"],
            "--out",
            cfg["out"],
            "--mode",
            engine,
            "--workers",
            cfg["workers"],
        ]
        for key, flag in [
            ("first", "start"),
            ("last", "end"),
            ("head", "head"),
            ("tail", "tail"),
            ("cuts", "cuts"),
        ]:
            if cfg[key]:
                cmd.extend(["--" + flag, cfg[key]])
        if mode == "scan":
            cmd.append("--scan")
        if mode == "test":
            cmd.extend(["--limit", "2"])
        if self.keep.get():
            cmd.append("--keep-number")
        if cfg["output_mode"] == "轻量外置音频":
            cmd.extend(["--output-mode", "external"])
            if self.validate.get():
                self.write("外置扩展使用专用内置校验，跳过 EPUBCheck。")
        elif self.validate.get():
            cmd.append("--check")
        self.proc = subprocess.Popen(
            cmd + ["--desktop"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.status.set("正在处理…")
        self.progress["value"] = 0
        self.write(
            "—— " + {"test": "试做", "scan": "扫描", "build": "制作"}[mode] + " ——"
        )
        for btn in self.actions + [self.reportbtn]:
            btn.config(state="disabled")
        self.stop.config(state="normal")

        def listen(proc):
            for line in proc.stdout:
                self.queue.put(line.rstrip())
            self.queue.put(proc.wait())

        threading.Thread(target=listen, args=(self.proc,), daemon=True).start()

    def pull(self):
        import re

        while not self.queue.empty():
            msg = self.queue.get()
            if isinstance(msg, int):
                for btn in self.actions:
                    btn.config(state="normal")
                self.stop.config(state="disabled")
                self.status.set("已完成" if msg == 0 else "已停止，请查看记录")
                if not msg:
                    self.progress["value"] = 100
                self.proc = None
            else:
                self.write(msg)
                m = re.match(r"\[(\d+)/(\d+)\]", msg)
                if m:
                    self.progress["value"] = 80 * int(m[1]) / int(m[2])
                if msg.startswith("合并章节"):
                    self.progress["value"] = 85
                if msg.startswith("正在写入"):
                    self.progress["value"] = 90
                if msg.startswith("报告 "):
                    self.report = msg[3:]
                    self.reportbtn.config(state="normal")
        self.win.after(120, self.pull)

    def cancel(self):
        if self.proc and messagebox.askyesno(
            "停止制作", "已保存的转写可复用。要停止当前任务吗？"
        ):
            try:
                self.proc.stdin.write("x")
                self.proc.stdin.flush()
                self.stop.config(state="disabled")
                self.status.set("正在停止，请等当前步骤结束…")
            except OSError:
                pass

    def close(self):
        if self.proc:
            self.cancel()
        if self.proc is None or self.proc.poll() is not None:
            self.win.destroy()


if __name__ == "__main__":
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        root = tk.Tk()
        app = Window(root)
        if "--self-test" in __import__("sys").argv:
            root.withdraw()
            root.update_idletasks()
            import make, speech
            for name in speech.HASHES:
                speech.model(name)
            root.destroy()
        else:
            root.mainloop()
    except Exception:
        (HOME / ".local" / "启动错误.log").write_text(traceback.format_exc(), encoding="utf8")
        if "--self-test" in __import__("sys").argv:
            raise
        ctypes.windll.user32.MessageBoxW(
            0, "请查看程序目录中的启动错误.log", "听读制书", 16
        )
