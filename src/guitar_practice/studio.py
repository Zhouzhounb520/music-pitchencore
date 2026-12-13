"""Local desktop front end for the same commands used by the CLI."""

import math
import os
import queue
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path


def render_arguments(values):
    """Check the interactive choices before starting a potentially long job."""
    text = {key: value.strip() for key, value in values.items()}
    if not text["score"] or not Path(text["score"]).is_file():
        raise ValueError("请选择已校准的 JSON 词谱。")
    if not (text["media"] or (text["vocal"] and text["guitar"])):
        raise ValueError("请选择原弹唱视频/录音，或分别选择人声与吉他两条音轨。")
    if text["guitar"] and not text["vocal"]:
        raise ValueError(
            "单独导入吉他轨时也请选择配套人声轨。只有混录时只选原弹唱即可。"
        )
    for key, label in (("media", "弹唱"), ("vocal", "人声"), ("guitar", "吉他")):
        if text[key] and not Path(text[key]).is_file():
            raise ValueError(f"{label}文件不存在：{text[key]}")
    if not text["out"]:
        raise ValueError("请填写一个新的成品目录，或选择空目录。")
    out = Path(text["out"]).resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError(
            "此输出位置已有文件。请在“成品目录”末尾加一个新文件夹名，或选择空目录。旧成品可以用“打开已有练习页”查看。"
        )
    try:
        strength = float(text["strength"])
        transpose = float(text["transpose"])
    except ValueError as exc:
        raise ValueError("修音强度和移调量需要填写数字。") from exc
    if not 0 <= strength <= 1 or not math.isfinite(transpose):
        raise ValueError("修音强度应在 0 到 1 之间，移调量应为有限数字。")
    args = [
        "render",
        "--score",
        text["score"],
        "--out",
        str(out),
        "--strength",
        str(strength),
        "--transpose",
        str(transpose),
    ]
    for key in ("media", "vocal", "guitar"):
        if text[key]:
            args.extend(["--" + key, text[key]])
    return args


class Studio:
    def __init__(self, root):
        import tkinter as tk
        from tkinter import ttk

        self.root = root
        self.events = queue.Queue()
        self.work = None
        self.services = {}
        self.close_after_work = False
        self.pending_scores = {}
        self.vars = {
            key: tk.StringVar(root)
            for key in (
                "media",
                "score",
                "vocal",
                "guitar",
                "out",
                "strength",
                "transpose",
            )
        }
        self.vars["strength"].set("0.93")
        self.vars["transpose"].set("0")
        self.status = tk.StringVar(root, "请选择自己的素材，或先生成原创示例。")
        root.title("天籁修音 · music-pitchencore")
        root.minsize(710, 470)
        frame = ttk.Frame(root, padding=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        ttk.Label(
            frame, text="天籁修音 · 修音与对照练习", font=("TkDefaultFont", 17, "bold")
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))
        rows = (
            ("media", "弹唱视频 / 录音"),
            ("score", "已校准 JSON 词谱"),
            ("vocal", "人声轨（可选）"),
            ("guitar", "吉他轨（可选）"),
            ("out", "成品目录"),
        )
        for row, (key, name) in enumerate(rows, 1):
            ttk.Label(frame, text=name).grid(row=row, column=0, sticky="w", padx=(0, 9))
            ttk.Entry(frame, textvariable=self.vars[key], width=59).grid(
                row=row, column=1, sticky="ew", pady=3
            )
            ttk.Button(frame, text="选择…", command=lambda k=key: self.choose(k)).grid(
                row=row, column=2, padx=(8, 0)
            )
        tune = ttk.Frame(frame)
        tune.grid(row=6, column=0, columnspan=3, sticky="w", pady=(11, 8))
        for key, label in (
            ("strength", "修音强度（0–1）"),
            ("transpose", "整体移调（半音）"),
        ):
            ttk.Label(tune, text=label).pack(side="left")
            ttk.Entry(tune, textvariable=self.vars[key], width=7).pack(
                side="left", padx=(6, 17)
            )
        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=3, sticky="w", pady=(4, 8))
        self.demo_button = ttk.Button(
            buttons, text="生成原创示例素材", command=self.demo
        )
        self.import_button = ttk.Button(
            buttons, text="导入乐谱…", command=self.import_sheet
        )
        self.render_button = ttk.Button(
            buttons, text="生成修音与练习", command=self.render
        )
        for b in (
            self.demo_button,
            self.import_button,
            ttk.Button(buttons, text="试听 / 校准词谱", command=self.edit),
            self.render_button,
            ttk.Button(buttons, text="打开已有练习页", command=self.open_result),
        ):
            b.pack(side="left", padx=(0, 7))
        ttk.Separator(frame).grid(row=8, column=0, columnspan=3, sticky="ew", pady=7)
        ttk.Label(frame, textvariable=self.status, wraplength=670).grid(
            row=9, column=0, columnspan=3, sticky="w"
        )
        self.log = tk.Text(frame, height=5, width=75, wrap="word", state="disabled")
        self.log.grid(row=10, column=0, columnspan=3, sticky="nsew", pady=(7, 0))
        frame.rowconfigure(10, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(120, self.poll)

    def choose(self, key):
        from tkinter import filedialog

        if key == "out":
            chosen = filedialog.askdirectory(
                parent=self.root, title="选择空目录或输入新的成品目录", mustexist=False
            )
        else:
            filters = (
                [("JSON 词谱", "*.json")]
                if key == "score"
                else [
                    ("音视频", "*.mp4 *.mov *.m4v *.mkv *.wav *.flac *.m4a *.mp3 *.ogg")
                ]
            )
            chosen = filedialog.askopenfilename(
                parent=self.root, filetypes=filters + [("全部文件", "*")]
            )
        if chosen:
            self.vars[key].set(chosen)
            if key == "media" and not self.vars["out"].get().strip():
                source = Path(chosen)
                self.vars["out"].set(str(source.with_name(source.stem + "-练习")))

    def notice(self, text):
        self.status.set(text)
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def run(self, args, *, service=None, success=None):
        from tkinter import messagebox

        if service in self.services:
            process, url = self.services[service]
            if process.poll() is None:
                if url:
                    self.open_browser(url)
                return
        if service is None and self.work is not None:
            return
        env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1")
        python = Path(sys.executable)
        if os.name == "nt" and python.name.lower() == "pythonw.exe":
            console_python = python.with_name("python.exe")
            if console_python.is_file():
                python = console_python
        cmd = [str(python), "-m", "guitar_practice", *args]
        try:
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            messagebox.showerror("启动失败", str(exc), parent=self.root)
            return
        if service is None:
            self.work = process
            for btn in (self.demo_button, self.import_button, self.render_button):
                btn.state(["disabled"])
        else:
            self.services[service] = (process, None)

        def read():
            with process.stdout as pipe:
                for line in pipe:
                    self.events.put(("line", service, line.rstrip()))
            self.events.put(("exit", service, (process.wait(), success)))

        threading.Thread(target=read, daemon=True).start()
        self.notice(
            {
                "demo": "正在建立原创示例…",
                "render": "正在本机生成，请保持窗口打开。",
                "import-numbered": "正在导入带字简谱…",
                "import-score": "正在导入 MusicXML 旋律谱…",
                "edit": "正在打开本地词谱校准页…",
                "serve": "正在打开本地练习页…",
            }[args[0]]
        )

    def open_browser(self, url):
        def open_link():
            try:
                if webbrowser.open(url):
                    return
            except OSError:
                pass
            self.events.put(("browser", None, "请在浏览器中打开 " + url))

        threading.Thread(target=open_link, daemon=True).start()

    def demo(self):
        from tkinter import filedialog

        chosen = filedialog.askdirectory(
            parent=self.root, title="示例素材将放在此目录的一个新子文件夹中"
        )
        if not chosen:
            return
        base = Path(chosen) / "原创示例"
        dest = base
        index = 1
        while dest.exists():
            index += 1
            dest = base.with_name(f"{base.name}-{index}")

        def filled():
            for key, name in (
                ("media", "performance.wav"),
                ("score", "score.json"),
                ("vocal", "vocal.wav"),
                ("guitar", "guitar.wav"),
            ):
                self.vars[key].set(str(dest / name))
            self.vars["out"].set(str(dest / "成品"))
            self.notice("示例素材已填入。点击“生成修音与练习”即可运行。")

        self.run(["demo", "--out", str(dest)], success=filled)

    def import_sheet(self):
        from tkinter import filedialog, messagebox, simpledialog

        selected = filedialog.askopenfilename(
            parent=self.root,
            title="选择带词旋律谱或手录简谱",
            filetypes=[
                ("乐谱", "*.musicxml *.mxl *.xml *.tsv"),
                ("MusicXML", "*.musicxml *.mxl *.xml"),
                ("简谱 TSV", "*.tsv"),
            ],
        )
        if not selected:
            return
        src = Path(selected).resolve()
        if src.suffix.lower() == ".tsv":
            tonic = simpledialog.askfloat(
                "简谱定调",
                "本次演奏中，简谱“1”的实际频率是多少 Hz？\n例如 G3 约为 196 Hz。",
                parent=self.root,
                initialvalue=196.0,
                minvalue=20.0,
                maxvalue=3000.0,
            )
            if tonic is None:
                return
            args = ["import-numbered", str(src), "--tonic-hz", str(tonic)]
        else:
            part = simpledialog.askstring(
                "旋律声部",
                "单声部文件直接点确定。多声部可填人声编号（如 P2）。\n留空时，如有多个声部，日志会列出候选编号。",
                parent=self.root,
            )
            if part is None:
                return
            args = ["import-score", str(src)]
            if part.strip():
                args.extend(["--part", part.strip()])
        dest = filedialog.asksaveasfilename(
            parent=self.root,
            title="另存导入的 JSON 词谱",
            initialdir=str(src.parent),
            initialfile=src.stem + ".json",
            defaultextension=".json",
            filetypes=[("JSON 词谱", "*.json")],
        )
        if not dest:
            return
        out = Path(dest).resolve()
        if out == src or out.suffix.lower() != ".json":
            messagebox.showinfo(
                "选择输出文件", "请另存为 .json 文件。", parent=self.root
            )
            return

        def loaded():
            self.vars["score"].set(str(out))
            self.notice(
                "词谱已填入。配上同一段弹唱后，可点击“试听 / 校准词谱”核对时标。"
            )

        self.run([*args, "--out", str(out)], success=loaded)

    def render(self):
        from tkinter import messagebox

        try:
            cmd = render_arguments({k: v.get() for k, v in self.vars.items()})
        except (ValueError, OSError) as exc:
            messagebox.showinfo("检查输入", str(exc), parent=self.root)
            return
        out = Path(cmd[cmd.index("--out") + 1])

        def done():
            self.notice("成品已生成。正用本机浏览器打开逐字练习页。")
            self.serve(out)

        self.run(cmd, success=done)

    def edit(self):
        from tkinter import filedialog, messagebox

        src = Path(self.vars["score"].get().strip())
        media = Path(
            self.vars["media"].get().strip() or self.vars["vocal"].get().strip()
        )
        if not src.is_file() or not media.is_file():
            messagebox.showinfo(
                "选择素材", "请先选择词谱和试听音视频。", parent=self.root
            )
            return
        dest = filedialog.asksaveasfilename(
            parent=self.root,
            title="选择校准词谱另存位置",
            initialdir=str(src.parent),
            initialfile=src.stem + "-校准.json",
            defaultextension=".json",
            filetypes=[("JSON 词谱", "*.json")],
        )
        if not dest:
            return
        dest = Path(dest).resolve()
        if dest == media.resolve():
            messagebox.showinfo("选择词谱输出", "请选择 .json 文件。", parent=self.root)
            return
        self.pending_scores[dest] = (
            src.resolve(),
            dest.stat().st_mtime_ns if dest.exists() else None,
        )
        key = ("edit", str(src.resolve()), str(media.resolve()), str(dest))
        self.run(
            [
                "edit",
                "--media",
                str(media),
                "--score",
                str(src),
                "--out",
                str(dest),
                "--no-open",
            ],
            service=key,
        )

    def serve(self, directory):
        self.run(["serve", str(directory)], service=("serve", str(directory.resolve())))

    def open_result(self):
        from tkinter import filedialog, messagebox

        directory = Path(self.vars["out"].get().strip())
        if not (directory / "practice.html").is_file():
            chosen = filedialog.askdirectory(
                parent=self.root, title="选择包含 practice.html 的成品目录"
            )
            if not chosen:
                return
            directory = Path(chosen)
        if not (directory / "practice.html").is_file():
            messagebox.showinfo(
                "未找到练习页", "请选择生成完成的成品目录。", parent=self.root
            )
            return
        self.serve(directory)

    def poll(self):
        while not self.events.empty():
            kind, key, value = self.events.get_nowait()
            if kind == "browser":
                self.notice(value)
                continue
            if kind == "line":
                if key is not None and value.startswith("http://127.0.0.1:"):
                    self.services[key] = (self.services[key][0], value)
                    self.open_browser(value)
                if key is None or value.startswith(("http://", "运行失败")):
                    self.notice(value)
                continue
            code, success = value
            if key is None:
                self.work = None
                for btn in (self.demo_button, self.import_button, self.render_button):
                    btn.state(["!disabled"])
                if self.close_after_work:
                    self.close()
                    return
            else:
                self.services.pop(key, None)
            if code:
                self.notice(f"运行结束，退出码 {code}。请查看上方日志。")
            elif success:
                success()
        for dest, (source, stamp) in list(self.pending_scores.items()):
            try:
                changed = dest.is_file() and dest.stat().st_mtime_ns != stamp
            except OSError:
                continue
            if changed:
                del self.pending_scores[dest]
                if Path(self.vars["score"].get()).resolve() == source:
                    self.vars["score"].set(str(dest))
                    self.notice(f"将使用已保存的校准谱：{dest.name}")
        self.root.after(120, self.poll)

    def close(self):
        from tkinter import messagebox

        if self.work is not None:
            if messagebox.askyesno(
                "任务仍在运行", "生成任务完成后自动关闭窗口？", parent=self.root
            ):
                self.close_after_work = True
                self.notice("任务完成后会自动关闭窗口。")
            return
        for proc, _ in self.services.values():
            if proc.poll() is None:
                proc.terminate()
        self.root.destroy()


def launch():
    try:
        import tkinter as tk
    except ImportError as exc:
        raise RuntimeError(
            "图形界面需要 Python 的 Tk 组件（Linux 可安装 python3-tk），也可以直接使用 render 命令。"
        ) from exc
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise RuntimeError(f"无法打开本地桌面，命令行环境可使用 render。{exc}") from exc
    Studio(root)
    root.mainloop()
