"""Windows desktop entry point. All widgets run on the Tk thread."""

import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
import webbrowser

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Resources"))
import launcher as core
from session import Session, paths


TITLE = "Antigravity 网络启动器"
BG, PANEL, INK, SOFT, ACCENT, EDGE = "#f2f5f6", "#ffffff", "#1a2d35", "#455e68", "#086b70", "#c4d3d6"


class Window:
    def __init__(self, root):
        self.root = root
        root.title(TITLE)
        root.configure(bg=BG)
        root.minsize(560, 300)
        root.columnconfigure(0, weight=1)
        self.events = queue.Queue()
        core.event_listener = self.events.put
        self.profiles = {}
        self.uids = []
        self.session = None
        self.node = None
        self.switching = False
        self.auto_busy = False
        self.skipped = []
        self.status = tk.StringVar(value="正在读取 Clash Verge 订阅…")
        self.phase = tk.StringVar(value="待启动")
        self.style = ttk.Style(root)
        self.style.configure("TButton", padding=(9, 4))
        self.style.configure("TCombobox", padding=(4, 3))
        body = tk.Frame(root, bg=BG, padx=24, pady=18)
        body.grid(sticky="nsew")
        body.columnconfigure(0, weight=1)
        header = tk.Frame(body, bg=BG)
        header.grid(sticky="ew", pady=(0, 12))
        tk.Label(header, text="代理连接", bg=BG, fg=INK, font=("Microsoft YaHei UI", 19, "bold")).pack(
            side="left"
        )
        tk.Label(
            header, textvariable=self.phase, bg=BG, fg=ACCENT, font=("Microsoft YaHei UI", 10, "bold")
        ).pack(side="right")
        form = tk.Frame(body, bg=PANEL, padx=14, pady=9, highlightbackground=EDGE, highlightthickness=1)
        form.grid(sticky="ew")
        form.columnconfigure(1, weight=1)
        self.profiles_box = ttk.Combobox(form, state="readonly", width=35)
        self.nodes_box = ttk.Combobox(form, state="readonly", width=35)
        for i, (label, widget) in enumerate([("订阅", self.profiles_box), ("节点", self.nodes_box)]):
            tk.Label(form, text=label, bg=PANEL, fg=SOFT, font=("Microsoft YaHei UI", 10)).grid(
                row=i, column=0, padx=(0, 12), sticky="w"
            )
            widget.grid(row=i, column=1, columnspan=1 if i == 0 else 2, pady=4, sticky="ew")
        self.refresh_btn = ttk.Button(form, text="刷新", command=self.refresh, width=6)
        self.refresh_btn.grid(row=0, column=2, padx=(6, 0))
        self.profiles_box.bind("<<ComboboxSelected>>", lambda _: self.populate())
        self.nodes_box.bind("<<ComboboxSelected>>", lambda _: self.selection_changed())
        status = tk.Label(
            body,
            textvariable=self.status,
            wraplength=510,
            anchor="w",
            justify="left",
            bg=BG,
            fg=SOFT,
            font=("Microsoft YaHei UI", 10),
        )
        status.grid(sticky="ew", pady=(10, 5))
        body.bind("<Configure>", lambda event: status.configure(wraplength=max(260, event.width - 52)))
        actions = tk.Frame(body, bg=BG)
        actions.grid(sticky="ew", pady=(5, 12))
        self.primary = tk.Button(
            actions,
            text="自动尝试节点并启动",
            command=self.primary_action,
            font=("Microsoft YaHei UI", 10, "bold"),
            relief="flat",
            bd=0,
            bg=ACCENT,
            fg="white",
            activebackground="#09565a",
            activeforeground="white",
            padx=16,
            pady=7,
            cursor="hand2",
        )
        self.primary.pack(side="right")
        self.direct = ttk.Button(actions, text="直接启动 / 首次登录", command=lambda: self.launch("direct"))
        self.direct.pack(side="right", padx=8)
        self.cancel = ttk.Button(actions, text="取消", command=self.cancel_work)
        ttk.Separator(body).grid(sticky="ew")
        tools = tk.Frame(body, bg=BG)
        tools.grid(sticky="ew", pady=(9, 0))
        self.details = ttk.Button(tools, text="显示诊断记录", command=self.toggle_log)
        self.details.pack(side="left")
        self.auto_enabled = tk.BooleanVar(value=core.monitor_setting()[0])
        ttk.Checkbutton(
            tools, text="故障时自动切换", variable=self.auto_enabled, command=self.toggle_auto
        ).pack(side="left", padx=6)
        self.setup_btn = ttk.Button(tools, text="环境设置…", command=self.setup)
        self.setup_btn.pack(side="right")
        self.login_btn = ttk.Button(tools, text="登录官方 CLI…", command=lambda: self.launch("login"))
        self.login_btn.pack(side="right", padx=6)
        self.log = tk.Text(
            body,
            height=8,
            width=64,
            wrap="word",
            state="disabled",
            bg=PANEL,
            fg=INK,
            relief="solid",
            bd=1,
            font=("Consolas", 10),
            padx=8,
            pady=6,
        )
        self.log.grid(sticky="ew", pady=(10, 0))
        self.log.grid_remove()
        self.showing_log = False
        self.setup_window = None
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()
        root.after(80, self.drain)

    def say(self, msg):
        self.status.set(msg)
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def toggle_log(self):
        self.showing_log = not self.showing_log
        if self.showing_log:
            self.log.grid()
        else:
            self.log.grid_remove()
        self.details.configure(text="收起诊断记录" if self.showing_log else "显示诊断记录")

    def refresh(self):
        if self.session:
            return
        self.profiles = {}
        try:
            active, self.profiles = core.read_profiles(paths()["profiles"])
            self.uids = [uid for uid, row in self.profiles.items() if row["nodes"]]
            if not self.uids:
                raise ValueError()
            prefs = core.preferences()
            self.profiles_box["values"] = [self.profiles[u]["label"] for u in self.uids]
            initial = prefs.get("profile") or active
            self.profiles_box.current(self.uids.index(initial) if initial in self.uids else 0)
            self.populate(prefs.get("choice", "") if initial in self.uids else "")
            self.say("首次使用可直接启动。自动验证会发送少量模型请求。")
            self.phase.set("待启动")
        except (OSError, ValueError, KeyError, TypeError, core.yaml.YAMLError):
            self.uids = []
            self.profiles_box.set("")
            self.nodes_box.set("")
            self.profiles_box["values"] = ()
            self.nodes_box["values"] = ()
            self.phase.set("需配置")
            self.say("请在 Clash Verge 导入订阅，或在「环境设置」指定订阅目录。")
        self.controls()

    def populate(self, choice=""):
        uid = self.uids[self.profiles_box.current()]
        nodes = self.profiles[uid]["preferred"]
        self.nodes_box["values"] = ["自动选择"] + nodes
        self.nodes_box.current(nodes.index(choice) + 1 if choice in nodes else 0)
        self.selection_changed()

    def selection_changed(self):
        self.skipped = []
        if self.node:
            self.status.set(f"当前节点　{self.node}。切换前会验证模型并使用少量额度。")
        self.controls()

    def controls(self):
        busy = self.session is not None
        self.profiles_box.configure(state="disabled" if busy or not self.uids else "readonly")
        can_pick = bool(self.uids) and (not busy or self.node and not self.switching and not self.auto_busy)
        self.nodes_box.configure(state="readonly" if can_pick else "disabled")
        self.refresh_btn.configure(state="disabled" if busy else "normal")
        self.primary.configure(
            text="切换节点" if self.node else "继续尝试剩余节点" if self.skipped else "自动尝试节点并启动",
            state="normal" if can_pick else "disabled",
        )
        self.setup_btn.configure(state="disabled" if busy and not self.node else "normal")
        for w in (self.direct, self.login_btn):
            w.configure(state="disabled" if busy or not self.uids else "normal")
        if self.node:
            self.direct.pack_forget()
            self.login_btn.pack_forget()
        else:
            if not self.direct.winfo_manager():
                self.direct.pack(side="right", padx=8)
            if not self.login_btn.winfo_manager():
                self.login_btn.pack(side="right", padx=6)
        if busy and not self.node:
            self.cancel.pack(side="left")
        else:
            self.cancel.pack_forget()

    def primary_action(self):
        if self.node:
            if self.switching:
                return
            self.switching = True
            self.controls()
            target = self.nodes_box.get() if self.nodes_box.current() > 0 else ""
            self.worker(self.session.switch, (self.node, target), "switch-finished")
        else:
            self.launch("verify")

    def launch(self, mode):
        if self.session or not self.uids:
            return
        uid = self.uids[self.profiles_box.current()]
        choice = self.nodes_box.get() if self.nodes_box.current() > 0 else ""
        self.session = Session()
        self.phase.set("正在验证" if mode == "verify" else "正在启动")
        self.say("正在为 Antigravity 启动专用代理。其他应用沿用原有网络设置。")
        self.controls()
        self.worker(
            self.session.run, (uid, self.profiles[uid], choice, mode, tuple(self.skipped)), "finished"
        )

    def worker(self, fn, args, final):
        def run():
            try:
                fn(*args)
            except core.MoreNodes as e:
                core.event("retry", str(e), tried=e.tried)
            except (core.Stop, core.TryNext) as e:
                core.event("error", str(e))
            except Exception as e:
                core.event("error", f"操作失败（{type(e).__name__}）。请检查环境设置。")
            finally:
                core.event(final, "")

        threading.Thread(target=run, daemon=True).start()

    def toggle_auto(self):
        try:
            core.secure_json(core.STATE / "auto-switch.json", self.auto_enabled.get())
            if self.node and not self.auto_busy:
                self.phase.set("会话运行中")
            self.say(
                "自动检测已开启，验证备用节点会使用少量模型额度。"
                if self.auto_enabled.get()
                else "自动切换已关闭。"
            )
        except OSError:
            self.auto_enabled.set(core.monitor_setting()[0])
            self.say("无法保存自动切换设置。")

    def cancel_work(self):
        if self.session and not self.node:
            self.session.cancel()
            self.status.set("正在取消…")

    def drain(self):
        while True:
            try:
                e = self.events.get_nowait()
            except queue.Empty:
                break
            k = e["kind"]
            if e["message"]:
                self.say(e["message"])
            if k == "attached":
                self.node = e["node"]
                self.phase.set("会话运行中")
                mode = "已开启" if self.auto_enabled.get() else "已关闭"
                self.say(f"当前使用 {self.node}。自动切换{mode}，验证备用节点会使用少量额度。")
                self.skipped = []
                self.nodes_box["values"] = ["自动尝试其他节点"] + self.profiles[
                    self.uids[self.profiles_box.current()]
                ]["preferred"]
                self.nodes_box.current(0)
            elif k in ("liveStatus", "switched"):
                self.node = e["node"]
                self.nodes_box.current(0)
            elif k in ("autoStart", "autoEnd"):
                self.auto_busy = k == "autoStart"
                self.phase.set("验证备用节点" if self.auto_busy else "会话运行中")
            elif k == "monitorPaused":
                self.phase.set("自动切换已暂停")
            elif k == "retry":
                self.skipped = e["tried"]
                self.phase.set("可继续尝试")
            elif k == "error":
                if not self.node:
                    self.phase.set("需处理")
                    self.skipped = []
            elif k == "done":
                self.phase.set("待启动")
            elif k == "switch-finished":
                self.switching = False
            elif k == "finished":
                was_live = self.node is not None
                self.session = None
                self.node = None
                self.auto_busy = False
                if was_live:
                    self.populate()
            self.controls()
        self.root.after(80, self.drain)

    def setup(self):
        if self.setup_window and self.setup_window.winfo_exists():
            self.setup_window.lift()
            return
        win = self.setup_window = tk.Toplevel(self.root)
        win.title("环境设置")
        win.transient(self.root)
        win.columnconfigure(1, weight=1)
        win.configure(padx=16, pady=12)
        detected = paths()
        settings = [
            ("app", "Antigravity", "https://antigravity.google/download"),
            ("core", "Mihomo 核心", "https://github.com/clash-verge-rev/clash-verge-rev/releases/latest"),
            ("profiles", "Clash Verge 订阅目录", None),
            ("cli", "官方 agy.exe（可选）", "https://antigravity.google/docs/cli/getting-started"),
        ]

        def choose(key):
            if self.session:
                return
            path = (
                filedialog.askdirectory(parent=win)
                if key == "profiles"
                else filedialog.askopenfilename(parent=win, filetypes=[("程序", "*.exe")])
            )
            if not path:
                return
            prefs = core.preferences()
            prefs.setdefault("paths", {})[key] = path
            core.secure_json(core.PREFS, prefs)
            win.destroy()
            self.refresh()
            self.setup()

        for i, (key, title, url) in enumerate(settings):
            ttk.Label(win, text=title).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=5)
            ok = (
                detected[key] and (detected[key] / "profiles.yaml").is_file()
                if key == "profiles"
                else detected[key]
            )
            ttk.Label(win, text="已找到" if ok else "未找到").grid(row=i, column=1, sticky="w")
            ttk.Button(
                win,
                text="选择…",
                command=lambda k=key: choose(k),
                state="disabled" if self.session else "normal",
            ).grid(row=i, column=2, padx=4)
            if url:
                ttk.Button(win, text="官方页面", command=lambda u=url: webbrowser.open(u)).grid(
                    row=i, column=3
                )
        ttk.Button(win, text="完成", command=win.destroy).grid(row=4, column=3, pady=(10, 0))

    def close(self):
        if self.session:
            if self.node:
                self.root.iconify()
            else:
                self.cancel_work()
        else:
            self.root.destroy()


def main():
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if getattr(sys, "frozen", False):
        # External programs must resolve their own DLLs, independent of the frozen launcher.
        kernel.SetDllDirectoryW.argtypes = [wintypes.LPCWSTR]
        if not kernel.SetDllDirectoryW(None):
            raise ctypes.WinError(ctypes.get_last_error())
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel.CreateMutexW(None, False, r"Local\AntigravityNetworkLauncher")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        user = ctypes.windll.user32
        user.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user.FindWindowW.restype = wintypes.HWND
        user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user.SetForegroundWindow.argtypes = [wintypes.HWND]
        wnd = user.FindWindowW(None, TITLE)
        if wnd:
            user.ShowWindow(wnd, 9)
            user.SetForegroundWindow(wnd)
        return
    try:
        core.STATE.mkdir(parents=True, exist_ok=True)
        ctypes.windll.user32.SetProcessDPIAware()
        root = tk.Tk()
        Window(root)
        root.mainloop()
    finally:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)


if __name__ == "__main__":
    main()
