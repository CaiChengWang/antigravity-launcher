"""Own one Windows desktop session and its private proxy."""

import contextlib
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import launcher as core
import win_system as win


def _first(prefs, key, *sources):
    if prefs.get(key):
        with contextlib.suppress(OSError):
            chosen = Path(prefs[key])
            if chosen.is_file():
                return chosen
    for source in sources:
        for candidate in source():
            if not candidate:
                continue
            with contextlib.suppress(OSError):
                if candidate.is_file():
                    return candidate
    return None


def paths():
    prefs = core.preferences().get("paths", {})
    local = Path(os.environ["LOCALAPPDATA"])
    roots = [
        local / "Programs",
        *(Path(os.environ[k]) for k in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k)),
        local,
    ]
    core_names = ("verge-mihomo.exe", "verge-mihomo-alpha.exe", "mihomo.exe")
    return {
        "app": _first(
            prefs,
            "app",
            lambda: [r / n / "Antigravity.exe" for r in roots for n in ("Antigravity", "Google Antigravity")]
            + [r / "Google" / "Antigravity" / "Antigravity.exe" for r in roots],
            lambda: (d / "Antigravity.exe" for d in win.installed_dirs(("antigravity",))),
            lambda: (d / "Antigravity.exe" for d in win.running_dirs(("Antigravity.exe",))),
        ),
        "core": _first(
            prefs,
            "core",
            lambda: [
                r / n / exe
                for r in roots
                for n in ("Clash Verge", "Clash Verge Rev", "Clash.Verge")
                for exe in core_names
            ],
            lambda: (d / exe for d in win.installed_dirs(("clash verge", "clash.verge")) for exe in core_names),
            lambda: (
                d / exe
                for d in win.running_dirs(core_names + ("clash-verge.exe",))
                for exe in core_names
            ),
            lambda: (Path(found) for exe in core_names if (found := shutil.which(exe))),
        ),
        "cli": _first(
            prefs,
            "cli",
            lambda: ([Path(found)] if (found := shutil.which("agy.exe")) else []),
            lambda: [
                local / "agy" / "bin/agy.exe",
                core.HOME / ".local/bin/agy.exe",
                local / "Antigravity" / "bin/agy.exe",
            ],
            lambda: (d / "agy.exe" for d in win.env_path_dirs()),
        ),
        "profiles": Path(prefs.get("profiles") or core.VERGE),
    }


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def isolated(profile, binary):
    folder = Path(tempfile.mkdtemp(prefix="agy-", dir=core.STATE))
    try:
        port, controller = free_port(), free_port()
        while controller == port:
            controller = free_port()
        core.make_config(
            folder,
            profile,
            port,
            {
                "external-controller": "127.0.0.1:" + str(controller),
                "secret": secrets.token_urlsafe(32),
            },
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")
        }
        env["SAFE_PATHS"] = str(profile.parent)
        with win.owned_process(
            [str(binary), "-d", str(folder), "-f", str(folder / "config.yaml")],
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            for _ in range(55):
                if proc.poll() is not None:
                    raise core.Stop("Mihomo 未能启动。请在环境设置中检查核心和订阅。")
                try:
                    core.api(folder, "/version", timeout=0.5)
                    break
                except OSError:
                    time.sleep(0.12)
            else:
                raise core.Stop("专用代理启动超时，请重试。")
            yield folder, port, proc
    finally:
        # Windows can retain a file handle briefly after the core has exited.
        for attempt in range(21):
            try:
                shutil.rmtree(folder)
                break
            except OSError as exc:
                if exc.winerror not in (5, 32, 33) or attempt == 20:
                    raise
                time.sleep(0.2)


class Session:
    def __init__(self):
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.live = None

    def check_cancel(self):
        if self.cancelled.is_set():
            raise core.Stop("已取消启动。")

    def cancel(self):
        # launch_desktop and cancellation share the boundary where the desktop takes ownership.
        with self.lock:
            if self.live is None:
                self.cancelled.set()

    def run(self, uid, profile, choice, mode, skipped=()):
        tools = paths()
        if not tools["core"] or (mode != "login" and not tools["app"]):
            raise core.Stop("请在环境设置中指定 Antigravity 和 Clash Verge 的 Mihomo 核心。")
        if mode in ("verify", "login") and not tools["cli"]:
            raise core.Stop("需要官方 agy.exe。可在环境设置中指定，或选「直接启动 / 首次登录」。")
        app = tools["app"]
        if mode != "login" and win.desktop_processes(app):
            raise core.Stop("Antigravity 已运行，请保存工作并退出，再从启动器打开。")
        prefs = core.preferences()
        priority = [n for n in (choice, prefs.get("success", {}).get(uid)) if n in profile["nodes"]]
        nodes = list(dict.fromkeys(priority + profile["preferred"]))
        if not nodes or (mode != "verify" and choice and choice not in profile["nodes"]):
            raise core.Stop("所选订阅或节点已变更，请刷新后重试。")
        win.thread_state.check_cancel = self.check_cancel
        try:
            with isolated(profile["path"], tools["core"]) as (folder, port, proc):
                if mode == "verify":
                    node, verified = core.probe_candidates(
                        profile, nodes, priority, folder, port, skipped, tools["cli"], self.check_cancel
                    )
                else:
                    node, verified = nodes[0], False
                    core.select_node(folder, node)
                self.check_cancel()
                env = core.no_proxy_env(port)
                if mode == "login":
                    core.event("progress", "请在官方 CLI 窗口登录，完成后输入 /exit。")
                    with win.owned_process(
                        [str(tools["cli"])], cwd=folder, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE
                    ) as login:
                        while login.poll() is None:
                            self.check_cancel()
                            time.sleep(0.25)
                    core.event("done", "CLI 已退出，专用代理已清理。")
                    return
                with self.lock:
                    self.check_cancel()
                    if win.desktop_processes(app):
                        raise core.Stop("检测期间 Antigravity 已被打开，请保存并退出后重试。")
                    bypass = [
                        "<local>",
                        "localhost",
                        "127.0.0.1",
                        "[::1]",
                        "10.0.0.0/8",
                        "172.16.0.0/12",
                        "192.168.0.0/16",
                        "fc00::/7",
                    ]
                    for domain in core.direct_names():
                        bypass.extend([domain, "*." + domain])
                    desktop = subprocess.Popen(
                        [
                            str(app),
                            "--proxy-server=" + env["HTTP_PROXY"],
                            "--proxy-bypass-list=" + ";".join(bypass),
                        ],
                        cwd=app.parent,
                        env=env,
                    )
                    self.live = dict(
                        folder=folder,
                        node=node,
                        nodes=profile["preferred"],
                        app=app,
                        profile_path=profile["path"],
                        core=tools["core"],
                    )
                for _ in range(60):
                    if win.desktop_processes(app):
                        break
                    time.sleep(0.2)
                else:
                    raise core.Stop("桌面启动失败，专用代理已释放。")
                core.event("attached", f"已通过 {node} 启动。首次使用请在桌面登录。", node=node)
                prefs.update(profile=uid, choice=node if choice else "", auto_verify=False)
                core.secure_json(core.PREFS, prefs)
                monitor = core.AutoSwitch(port)
                while win.desktop_processes(app):
                    if proc.poll() is not None:
                        raise core.Stop("专用代理已退出。请保存工作并退出 Antigravity 后重试。")
                    if verified:
                        with self.lock:
                            if self.live["node"] != node:
                                verified = False
                            else:
                                try:
                                    confirmed = win.backend_uses(folder, port, node, app, core)
                                except OSError:
                                    confirmed = False
                                if confirmed:
                                    verified = False
                                    prefs.setdefault("success", {})[uid] = node
                                    prefs["auto_verify"] = True
                                    core.secure_json(core.PREFS, prefs)
                                    core.event(
                                        "ready", f"模型已回复，桌面后台已通过 {node} 连接。", node=node
                                    )
                    monitor.tick(self.live["node"], lambda prev, guard: self.switch(prev, "", guard))
                    time.sleep(1)
                desktop.poll()
        finally:
            with self.lock:
                self.live = None
            win.thread_state.check_cancel = None
        core.event("done", "Antigravity 已退出，专用代理已清理。")

    def switch(self, previous, target, monitor=None):
        with self.lock:
            live = self.live
            if not live:
                raise core.Stop("桌面会话已结束。")
            try:
                core.switch_node(
                    live["folder"],
                    live,
                    previous,
                    target,
                    lambda: bool(win.desktop_processes(live["app"])),
                    lambda: isolated(live["profile_path"], live["core"]),
                    paths()["cli"],
                    monitor,
                )
            finally:
                # Keep the local observation consistent even if the reply after a successful PUT was lost.
                with contextlib.suppress(OSError, KeyError, ValueError):
                    live["node"] = core.api(live["folder"], "/proxies/" + core.GROUP)["now"]
