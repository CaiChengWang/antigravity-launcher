import contextlib
import json
import os
import plistlib
import re
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import yaml
from failover import ModelFailures

WINDOWS = sys.platform == "win32"
if WINDOWS:
    import win_system
else:
    import fcntl


HOME = Path.home()
VERGE = HOME / "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev"
STATE = HOME / "Library/Application Support/Antigravity Launcher"
RES = Path(__file__).resolve().parent
if WINDOWS:
    VERGE = Path(os.environ["APPDATA"]) / "io.github.clash-verge-rev.clash-verge-rev"
    STATE = Path(os.environ["LOCALAPPDATA"]) / "Antigravity Network Launcher" / "state"
PREFS = STATE / "preferences.json"
event_listener = None
APP_ID = "com.google.antigravity"
GROUP = "Antigravity"
AUTO = ""
MAX_NODES = 8
MAX_CLI_PROBES = 3
ROUND_SECONDS = 90
PROMPT = "Output exactly these six ASCII characters: AGY_OK"
MODEL = "gemini-4-hydrogen-medium"
API_HOSTS = {"cloudcode-pa.googleapis.com", "daily-cloudcode-pa.googleapis.com", "aicode.googleapis.com",
             "generativelanguage.googleapis.com", "aicode-pa.googleapis.com", "sandbox-cloudcode-pa.googleapis.com",
             "cloudcode-pa.sandbox.googleapis.com"}
PROXY_DOMAINS = tuple(sorted(API_HOSTS)) + (
    "oauth2.googleapis.com", "www.googleapis.com", "play.googleapis.com", "people.googleapis.com",
    "gstatic.com", "googleusercontent.com", "antigravity.google",
    "antigravity.google.com", "accounts.google.com", "oauth.google.com", "policies.google.com",
    "www.google.com", "clients4.google.com", "gemini.google.com", "ai.google.dev",
    "antigravity-hub-auto-updater-974169037036.us-central1.run.app",
    "antigravity-cli-auto-updater-974169037036.us-central1.run.app",
)


class Stop(Exception):
    """A problem which changing nodes cannot safely resolve."""


class MoreNodes(Stop):
    def __init__(self, tried, remaining):
        super().__init__(f"本轮未找到可用节点。还有 {remaining} 个未试，可点「继续尝试剩余节点」。")
        self.tried = tried


class AccountStop(Stop):
    """The operator must resolve an account or CLI prerequisite."""


class LoginRequired(AccountStop):
    """The official CLI explicitly requested a sign-in."""


class TryNext(Exception):
    """A connection or location problem which can vary by exit."""


def event(kind, message, **fields):
    if event_listener is not None:
        event_listener(dict(kind=kind, message=message, **fields))
        return
    # A closed UI must not tear down a healthy client session.
    with contextlib.suppress(BrokenPipeError):
        print(json.dumps(dict(kind=kind, message=message, **fields), ensure_ascii=False), flush=True)


def secure_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def preferences():
    try:
        return json.loads(PREFS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def read_profiles(directory=None):
    directory = directory or VERGE
    index = yaml.safe_load((directory / "profiles.yaml").read_bytes())
    result = {}
    for item in index["items"]:
        if item.get("type") not in ("local", "remote") or not item.get("file"):
            continue
        path = (directory / "profiles" / item["file"]).resolve()
        if path.parent != (directory / "profiles").resolve() or not path.is_file():
            continue
        raw = yaml.safe_load(path.read_bytes()) or {}
        nodes = [n["name"] for n in (raw.get("proxies") or []) if isinstance(n, dict)
                 and isinstance(n.get("name"), str) and n.get("type") not in ("direct", "reject", "dns")
                 and not n.get("dialer-proxy") and not re.search(r"剩余流量|到期时间|重置|订阅过期", n["name"])]
        groups = {g["name"]: g.get("proxies", []) for g in raw.get("proxy-groups", []) if "name" in g}
        preferred = []
        def expand(name, seen):
            if name in nodes:
                if name not in preferred:
                    preferred.append(name)
            elif name not in seen:
                for child in groups.get(name, []):
                    expand(child, seen | {name})
        # Prefer one exit per regional subgroup before its additional replicas.
        for group in groups.get("Google", []):
            children = groups.get(group) or []
            if children:
                expand(children[0], {group})
        expand("Google", set())
        preferred.extend(n for n in nodes if n not in preferred)
        label = str(item.get("name") or "本地订阅")
        if "://" in label or "@" in label:
            label = "已导入的订阅"
        fallback_groups = [g.get("proxies", []) for g in raw.get("proxy-groups", []) if g.get("type") == "fallback"]
        result[item["uid"]] = dict(path=path, label=label, nodes=nodes, preferred=preferred, fallback_groups=fallback_groups)
    return index.get("current"), result


def installed(name, bundle):
    candidates = [Path("/Applications") / name, HOME / "Applications" / name]
    for path in candidates:
        try:
            info = plistlib.loads((path / "Contents/Info.plist").read_bytes())
            if info["CFBundleIdentifier"] == bundle:
                return path
        except (OSError, KeyError, ValueError):
            pass
    raise Stop("找不到已安装的 " + name)


def run(cmd, **kwargs):
    if WINDOWS:
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    if kwargs.get("text"):
        kwargs.setdefault("errors", "replace")
    return subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, **kwargs)


def desktop_pids(app):
    ps = run(["/bin/ps", "-axo", "pid=,comm="], text=True).stdout
    main = str(app / "Contents/MacOS/Antigravity")
    return [int(m.group(1)) for s in ps.splitlines() if (m := re.fullmatch(r"\s*(\d+)\s+" + re.escape(main), s))]


def direct_names():
    # Keep Antigravity endpoints on the dedicated proxy when filtering DNS suffixes.
    if WINDOWS:
        domains = win_system.dns_suffixes()
    else:
        dns = run(["/usr/sbin/scutil", "--dns"], text=True).stdout
        domains = set(re.findall(r"(?m)^\s*(?:search domain\[\d+\]|domain)\s*:\s*([a-zA-Z0-9.-]+)\s*$", dns))
    return sorted(d for d in domains if "." in d and not d.endswith(".arpa")
                  and not any(h == d or h.endswith("." + d) or d.endswith("." + h) for h in PROXY_DOMAINS))


def no_proxy_env(port):
    env = os.environ.copy()
    for k in list(env):
        if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy") or k in ("SSLKEYLOGFILE",):
            env.pop(k)
    proxy = "http://127.0.0.1:" + str(port)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[k] = env[k.lower()] = proxy
    plain = ["localhost", "127.0.0.1", "::1", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10"]
    env["NO_PROXY"] = env["no_proxy"] = ",".join(plain + direct_names())
    return env


def make_config(folder, profile, port, controller=None):
    rules = ["DOMAIN-SUFFIX," + host + "," + GROUP for host in PROXY_DOMAINS]
    rules.append("MATCH,DIRECT")
    cfg = {
        "mixed-port": port, "bind-address": "127.0.0.1", "allow-lan": False,
        "mode": "rule", "log-level": "warning", "ipv6": True,
        "external-controller-unix": str(folder / "api.sock"), "tun": {"enable": False},
        "dns": {"enable": False}, "profile": {"store-selected": False},
        "proxy-providers": {"imported": {"type": "file", "path": str(profile), "health-check": {"enable": False}}},
        "proxy-groups": [{"name": GROUP, "type": "select", "use": ["imported"]}], "rules": rules,
    }
    if controller:
        del cfg["external-controller-unix"]
        cfg.update(controller)
    secure_json(folder / "config.yaml", cfg)


def core_guard(folder, core, provider_dir):
    """Own the core. A pipe EOF reaps it even if the validation process crashes."""
    env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")}
    env["SAFE_PATHS"] = provider_dir
    proc = subprocess.Popen([core, "-d", str(folder), "-f", str(folder / "config.yaml")],
                            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while proc.poll() is None:
            if select.select([sys.stdin], [], [], 0.4)[0] and not os.read(0, 1):
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        shutil.rmtree(folder, ignore_errors=True)


def api(folder, path, payload=None, *, method=None, timeout=2):
    if WINDOWS:
        return win_system.api(folder, path, payload, method, timeout)
    cmd = ["/usr/bin/curl", "-qfsS", "--noproxy", "*", "--unix-socket", str(folder / "api.sock"),
           "--max-time", str(timeout)]
    if method is not None:
        cmd.extend(["-X", method])
    if payload is not None:
        cmd.extend(["-X", "PUT", "-H", "Content-Type: application/json", "--data-binary", json.dumps(payload)])
    p = run(cmd + ["http://localhost" + path])
    if p.returncode:
        raise OSError("专用代理控制接口未就绪")
    return json.loads(p.stdout) if p.stdout else {}


@contextlib.contextmanager
def isolated(profile):
    capital = installed("Clash Verge.app", "io.github.clash-verge-rev.clash-verge-rev")
    core = capital / "Contents/MacOS/verge-mihomo"
    if not core.is_file():
        raise Stop("未找到 Clash Verge 自带的 Mihomo 核心")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    folder = Path(tempfile.mkdtemp(prefix="agy-net-", dir="/private/tmp"))
    guard = None
    try:
        make_config(folder, profile, port)
        guard = subprocess.Popen([sys.executable, "-B", "-S", __file__, "guard", str(folder), str(core), str(profile.parent)],
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
        for _ in range(65):
            if guard.poll() is not None:
                raise Stop("专用核心无法读取订阅或监听端口，请重新导入可用订阅后重试")
            try:
                api(folder, "/version")
                break
            except OSError:
                time.sleep(0.15)
        else:
            raise Stop("专用核心启动超时")
        yield folder, port
    finally:
        if guard is not None:
            guard.stdin.close()
            guard.wait(timeout=9)
        shutil.rmtree(folder, ignore_errors=True)


def select_node(folder, node):
    path = "/proxies/" + quote(GROUP, safe="")
    group = api(folder, path)
    if node not in group.get("all", []):
        raise TryNext("订阅已更新，此节点已移除")
    # Reused HTTP/2 connections belong to the previous node in this private instance.
    if group.get("now") != node:
        api(folder, path, {"name": node})
        api(folder, "/connections", method="DELETE")
    if api(folder, path).get("now") != node:
        raise Stop("节点切换未生效")


def live_info(folder, pid, uid, nodes):
    group = api(folder, "/proxies/" + quote(GROUP, safe=""))
    available = set(group.get("all", []))
    return dict(id=folder.name, pid=pid, profile=uid, node=group["now"],
                nodes=[name for name in nodes if name in available])


def find_live(profiles):
    """Match the official desktop PID and its explicit loopback proxy to our private controller."""
    app = installed("Antigravity.app", APP_ID)
    for pid in desktop_pids(app):
        command = run(["/bin/ps", "-ww", "-p", str(pid), "-o", "command="], text=True).stdout
        match = re.search(r"(?:^|\s)--proxy-server=http://127\.0\.0\.1:(\d+)(?:\s|$)", command)
        if not match:
            continue
        for folder in Path("/private/tmp").glob("agy-net-*"):
            try:
                st = folder.lstat()
                if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
                    continue
                cfg = json.loads((folder / "config.yaml").read_bytes())
                if (cfg.get("mixed-port") != int(match[1]) or cfg.get("bind-address") != "127.0.0.1"
                        or cfg.get("external-controller-unix") != str(folder / "api.sock")):
                    continue
                provider = cfg["proxy-providers"]["imported"]["path"]
                for uid, row in profiles.items():
                    if provider == str(row["path"]):
                        return folder, live_info(folder, pid, uid, row["preferred"])
            except (OSError, ValueError, KeyError):
                continue
    return None


def switch_live(session_id, previous, choice, monitor=None):
    _, profiles = read_profiles()
    found = find_live(profiles)
    if not found or found[1]["id"] != session_id:
        raise Stop("原会话已退出或专用代理已改变，请重新打开启动器。")
    folder, info = found
    with (folder / "switch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("另一个窗口正在切换节点，请稍后再试。")
        switch_node(folder, info, previous, choice,
                    lambda: info["pid"] in desktop_pids(installed("Antigravity.app", APP_ID)),
                    lambda: isolated(profiles[info["profile"]]["path"]), HOME / ".local/bin/agy", monitor)


def switch_node(folder, info, previous, choice, is_running, open_probe, cli, monitor=None):
    path = "/proxies/" + quote(GROUP, safe="")
    current = api(folder, path)["now"]
    if current != previous:
        event("liveStatus", f"当前节点已变为 {current}，请重新选择。", node=current)
        return
    if choice == current:
        event("liveStatus", f"当前已在使用 {current}。", node=current)
        return
    nodes = info["nodes"]
    if choice and choice not in nodes:
        raise Stop("所选节点已从当前订阅移除。")
    start = nodes.index(current) + 1 if current in nodes else 0
    options = [choice] if choice else [n for n in nodes[start:] + nodes[:start] if n != current]
    if monitor:
        options = monitor.remaining(options)
    options = options[:MAX_NODES]
    if not options:
        raise Stop("当前订阅没有其他候选节点。")
    if not cli or not cli.is_file():
        raise AccountStop(f"验证切换需要官方 Antigravity CLI。请先安装或配置 CLI，继续使用 {current}。")

    def check_session():
        if monitor:
            monitor.check_enabled()
        if not is_running():
            raise Stop("桌面会话已结束。")

    check_session()
    event("progress", f"当前仍使用 {current}。正在独立验证候选节点，每轮最多发送 {MAX_CLI_PROBES} 次模型测试。")
    try:
        with open_probe() as probe:
            probe_folder, port = probe[:2]
            target, _ = probe_nodes(options, probe_folder, port, (), cli, check_session, switching=True,
                                    on_attempt=monitor.tried.add if monitor else None)
    except (Stop, OSError) as exc:
        check_session()
        reason = str(exc) if isinstance(exc, Stop) else "无法连接测试代理。"
        try:
            active = api(folder, path)["now"]
        except OSError:
            raise Stop(f"{reason} 未提交切换，暂时无法读取会话当前节点。") from exc
        if active != current:
            event("liveStatus", f"{reason} 未提交切换，当前节点为 {active}。", node=active)
            return
        error_type = AccountStop if isinstance(exc, AccountStop) else Stop
        raise error_type(f"{reason} 保留当前节点 {current}。") from exc
    if monitor:
        monitor.before_commit()
    check_session()
    active = api(folder, path)["now"]
    if active != current:
        event("liveStatus", f"验证期间会话节点已变为 {active}，请重新选择。", node=active)
        return
    try:
        api(folder, path, {"name": target})
    except OSError:
        pass  # A timed-out PUT can still take effect. Read the authoritative selection.
    try:
        active = api(folder, path)["now"]
    except OSError:
        raise Stop("专用代理暂时没有响应，当前节点尚未确认。请稍后再点「切换节点」。")
    if active != target:
        event("liveStatus", f"切换未生效，当前节点为 {active}。", node=active)
        return
    try:
        def old_ids():
            return {c["id"] for c in api(folder, "/connections").get("connections") or []
                    if GROUP in (c.get("chains") or []) and current in c["chains"] and c.get("id")}
        for cid in old_ids():
            try:
                api(folder, "/connections/" + quote(cid, safe=""), method="DELETE")
            except OSError:
                pass  # A connection may have closed between the snapshot and DELETE.
        remaining = bool(old_ids())
    except (OSError, ValueError):
        remaining = True
    message = f"已切换到 {target}（模型已回复 AGY_OK）。" + ("部分旧连接可能仍在使用，请重试卡住的请求。" if remaining
                                    else "可回到 Antigravity 重试卡住的请求。")
    event("switched", message, node=target)


def monitor_setting():
    # Atomic replacement changes the generation even for a rapid off/on toggle.
    path = STATE / "auto-switch.json"
    try:
        with path.open("rb") as f:
            return json.load(f) is True, os.fstat(f.fileno()).st_mtime_ns
    except FileNotFoundError:
        return True, 0
    except (OSError, ValueError):
        return False, -1


class AutoSwitch:
    def __init__(self, port, root=None, owner_alive=None):
        self.port = port
        self.owner_alive = owner_alive
        self.feed = ModelFailures(root or HOME / ".gemini/antigravity/brain")
        self.context = None
        self.next_poll = self.cooldown = 0
        self.tried = set()

    def remaining(self, options):
        if all(node in self.tried for node in options):
            self.tried.clear()
        return [node for node in options if node not in self.tried]

    def check_enabled(self):
        if self.owner_alive and not self.owner_alive():
            raise Stop("启动器已退出，本次验证已取消。")
        if monitor_setting() != self.context[1]:
            raise Stop("自动切换设置已改变，本次验证已取消。")

    def connected(self):
        for url in ("https://www.google.com/generate_204", "https://www.gstatic.com/generate_204"):
            try:
                if curl(self.port, url)[0] == "204":
                    return True
            except TryNext:
                pass
        return False

    def before_commit(self):
        self.check_enabled()
        blocked, _ = self.feed.poll()
        if blocked:
            raise AccountStop("检测到登录、账号或额度限制。")
        if self.trigger is not None:
            if self.feed.failures.get(self.trigger) is not self.trigger_streak:
                raise Stop("原对话已恢复或已开始新的请求。")
        elif self.connected():
            raise Stop("原节点的网络连接已恢复。")

    def tick(self, node, switch):
        now = time.monotonic()
        if now < self.next_poll:
            return
        self.next_poll = now + 5
        setting = monitor_setting()
        context = (node, setting)
        if self.context != context:
            # A setting change explicitly re-arms monitoring; node changes keep the cooldown.
            if self.context is None or setting != self.context[1]:
                self.cooldown = 0
            self.context = context
            self.paused = False
            self.net_failures = 0
            self.next_net = now + 60
            self.tried.clear()
            self.feed.reset()
        if not setting[0] or self.paused:
            return
        try:
            blocked, self.trigger = self.feed.poll()
            if blocked:
                raise AccountStop("桌面报告登录、账号或额度限制。")
            if now < self.cooldown:
                return
            self.trigger_streak = self.feed.failures.get(self.trigger)
            if self.trigger is None:
                if now < self.next_net:
                    return
                self.next_net = now + 60
                self.net_failures = 0 if self.connected() else self.net_failures + 1
                if self.net_failures < 2:
                    return
            self.check_enabled()
            cause = "同一对话连续两次模型连接失败" if self.trigger else "连续两次网络检测失败"
            event("autoStart", cause + "，正在验证备用节点。")
            try:
                switch(node, self)
            finally:
                self.cooldown = time.monotonic() + 300
                self.feed.reset()
                self.net_failures = 0
                event("autoEnd", "")
        except AccountStop as exc:
            self.paused = True
            event("monitorPaused", f"{exc} 自动切换已暂停，处理后可关闭再开启。")
        except (Stop, OSError, ValueError) as exc:
            event("monitor", str(exc) if isinstance(exc, Stop) else "自动检测暂时无法读取代理状态。")


def watch_live(session_id):
    _, profiles = read_profiles()
    found = find_live(profiles)
    if not found or found[1]["id"] != session_id:
        raise Stop("桌面会话已结束。")
    folder, info = found
    owner = os.getppid()
    def owner_alive():
        return os.getppid() == owner
    monitor = AutoSwitch(json.loads((folder / "config.yaml").read_bytes())["mixed-port"], owner_alive=owner_alive)
    with (folder / "monitor.lock").open("a") as lock:
        # If another window is watching, wait without probing and take over when it exits.
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            event("monitor", "已有启动器窗口在检测此会话。")
            while owner_alive() and folder.exists():
                time.sleep(5)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    continue
            else:
                return
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        event("monitor", "故障检测已开启。" if monitor_setting()[0] else "自动切换已关闭。")
        unavailable = False
        app = installed("Antigravity.app", APP_ID)
        while owner_alive() and folder.exists() and info["pid"] in desktop_pids(app):
            try:
                node = api(folder, "/proxies/" + quote(GROUP, safe=""))["now"]
                if unavailable:
                    event("monitor", "已重新连接专用代理。")
                    unavailable = False
                monitor.tick(node, lambda prev, guard: switch_live(session_id, prev, "", guard))
            except (OSError, ValueError, KeyError):
                if not unavailable:
                    event("monitor", "无法连接专用代理控制接口，正在重试。")
                    unavailable = True
            time.sleep(5)


def curl(port, url, body=False):
    exe = str(Path(os.environ["SystemRoot"]) / "System32/curl.exe") if WINDOWS else "/usr/bin/curl"
    cmd = [exe, "-qLsS", "--noproxy", "", "--proxy", "http://127.0.0.1:" + str(port),
           "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "10", "--max-time", "16",
           "--max-filesize", "2097152", "-w", "\n%{http_code}"]
    if not body:
        cmd.extend(["-o", os.devnull])
    p = run(cmd + [url])
    if p.returncode:
        raise TryNext("网络连接失败或超时（curl %d）" % p.returncode)
    page, _, status = p.stdout.rpartition(b"\n")
    return status.decode(), page


class TermsText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
    def handle_data(self, data):
        data = data.strip()
        if data and len(data) < 300:
            self.text.append(data)


def network_check(port):
    try:
        status, _ = curl(port, "https://www.google.com/generate_204")
    except TryNext:
        status, _ = curl(port, "https://www.gstatic.com/generate_204")
    if status != "204":
        raise TryNext("Google 连通性检测返回 HTTP " + status)
    event("progress", "Google 连通性通过（HTTP 204）")
    try:
        status, page = curl(port, "https://policies.google.com/terms?hl=en", True)
    except TryNext:
        status, page = curl(port, "https://policies.google.com/terms?hl=en", True)
    if status != "200":
        raise TryNext("条款页返回 HTTP " + status)
    parser = TermsText()
    parser.feed(page.decode("utf-8", "replace"))
    text = " ".join(parser.text)
    m = re.search(r"Country version\s*:\s*([A-Za-z][A-Za-z .’'&()-]{1,65}?)(?=\s+(?:What|See|View|Other|Effective|Download|Previous|This|For|Select|You|These)|[|•]|$)", text)
    if not m:
        for i, item in enumerate(parser.text[:-1]):
            if item.strip(": ").lower() == "country version":
                candidate = parser.text[i + 1].strip(": ")
                if re.fullmatch(r"[A-Za-z][A-Za-z .'’&()-]{1,50}", candidate):
                    return candidate
    return m.group(1).strip() if m else "页面未列明"


def classify(text):
    s = text.lower()
    if re.search(r"quota|resource.?exhausted|rate.?limit|http 429|billing|credit balance", s):
        return AccountStop("官方 CLI 报告模型额度、限流或计费限制。已停止更换节点。")
    if re.search(r"account.*(?:ineligible|not eligible|suspend|disable)|not eligible for (?:antigravity|gemini code assist)|validation.required|verify your|age verification", s):
        return AccountStop("Google 要求账号资格或身份验证。已停止更换节点。")
    if re.search(r"user location is not supported|location.not.eligible|detected location|unsupported.location", s):
        return TryNext("模型服务拒绝此出口的地区")
    if re.search(r"\bunauthenticated\b|authentication (?:is )?(?:required|expired)|not (?:authenticated|logged in|signed in)|"
                 r"reauthentication required|(?:please|must) (?:reauthenticate|log ?in|sign in)|(?:login|log[ -]in|sign[ -]in) (?:is )?required|"
                 r"cannot complete interactive login|invalid_grant|(?:expired|missing) (?:login )?credentials|"
                 r"oauth.{0,30}(?:required|expired)|\b(?:http(?:/\d[.\d]*)?\s+401|401 unauthorized)\b|"
                 r'["\x27](?:code|status)["\x27]\s*:\s*["\x27]?401\b', s):
        return LoginRequired("官方 CLI 需要登录。")
    if re.search(r"timed? ?out|deadline exceeded|connection reset|no such host|connection refused|network is unreachable|tls handshake|unexpected eof|service unavailable|http 50[234]", s):
        return TryNext("模型网络连接失败或服务暂不可达")
    return None


def cli_output(cmd, env, cwd, timeout):
    if WINDOWS:
        return win_system.cli_output(cmd, env, cwd, timeout)
    proc = subprocess.Popen(cmd, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    finally:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    def clean(data):
        return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", data.decode(errors="replace")).strip()
    return proc.returncode, clean(stdout), clean(stderr)


@contextlib.contextmanager
def observe_model_route(folder, node):
    """Observe only the candidate proxy while the inference command is running."""
    def transfers():
        rows = api(folder, "/connections", timeout=1).get("connections") or []
        return {c["id"]: c.get("upload", 0) + c.get("download", 0) for c in rows
                if c.get("metadata", {}).get("host") in API_HOSTS and node in (c.get("chains") or [])}

    before = transfers()
    seen, done = threading.Event(), threading.Event()
    def watch():
        while not done.is_set():
            try:
                if any(cid not in before or count > before[cid] for cid, count in transfers().items()):
                    seen.set()
                    return
            except (OSError, ValueError):
                pass
            done.wait(0.15)
    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield seen
    finally:
        done.set()
        watcher.join()


def cli_check(folder, port, exe=None, route_node=None):
    exe = exe or (HOME / ".local/bin/agy")
    if not exe.is_file():
        raise Stop("找不到已安装的官方 CLI（~/.local/bin/agy）")
    cwd = folder / "empty-workspace"
    cwd.mkdir(exist_ok=True)
    env = no_proxy_env(port)
    # Ask the CLI to use the user's own OS keychain. Never load keys into this process.
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH"):
        env.pop(name, None)
    # Listing models can report a missing sign-in without creating a conversation.
    # Only an explicit sign-in request is conclusive. A model list does not verify inference.
    event("progress", "正在通过官方 CLI 查看模型列表，检查是否需要登录。")
    try:
        code, catalog, diagnostic = cli_output([str(exe), "models"], env, cwd, 12)
    except subprocess.TimeoutExpired:
        pass
    else:
        result = classify(catalog + "\n" + diagnostic)
        if isinstance(result, LoginRequired) or (code != 0 and result is not None):
            raise result
    event("progress", "正在请求官方 CLI 回复 AGY_OK，消耗少量模型额度。")
    cmd = [str(exe), "-p", PROMPT, *([] if WINDOWS else ["--model", MODEL]), "--disable-slash-commands",
           "--print-timeout", "45s", "--output-format", "json", "--log-file", str(folder / "probe.log")]
    try:
        with (observe_model_route(folder, route_node) if route_node else contextlib.nullcontext()) as route:
            code, output, diagnostic = cli_output(cmd, env, cwd, 65)
    except subprocess.TimeoutExpired:
        raise TryNext("模型请求在 65 秒内没有完成，登录状态未知。")
    try:
        reply = json.loads(output)
    except ValueError:
        reply = {}
    if code == 0 and isinstance(reply, dict) and str(reply.get("status", "")).lower() == "success":
        if str(reply.get("response", "")).strip() == "AGY_OK":
            if route is not None and not route.is_set():
                raise TryNext("CLI 已回复，但未观察到候选节点上的模型服务连接")
            return
        raise Stop("官方 CLI 的回复与测试要求不符，模型验证未通过。")
    raise classify(output + "\n" + diagnostic) or Stop("官方 CLI 未返回可判定的结果。首次使用可点「直接启动 / 首次登录」。")


def confirm_backend(folder, port, node, app):
    ps = run(["/bin/ps", "-axo", "pid=,comm="], text=True).stdout
    binary = str(app / "Contents/Resources/bin/language_server")
    pids = [m.group(1) for s in ps.splitlines() if (m := re.fullmatch(r"\s*(\d+)\s+" + re.escape(binary), s))]
    if not pids:
        return False
    out = run(["/usr/sbin/lsof", "-nP", "-a", "-p", ",".join(pids), "-iTCP", "-sTCP:ESTABLISHED", "-Fn"], text=True).stdout
    sources = set(re.findall(r"^n127\.0\.0\.1:(\d+)->127\.0\.0\.1:" + str(port) + "$", out, re.M))
    for c in api(folder, "/connections").get("connections") or []:
        m = c.get("metadata", {})
        if (str(m.get("sourcePort")) in sources and m.get("host") in API_HOSTS and node in c.get("chains", [])):
            return True
    return False


def launch_desktop(port, app):
    if desktop_pids(app):
        raise Stop("Antigravity 已在运行。请保存工作并按 ⌘Q 退出后再启动。")
    env = no_proxy_env(port)
    cmd = ["/usr/bin/open", "-a", str(app)]
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        cmd.extend(["--env", k + "=" + env[k]])
    bypass = ["<local>", "localhost", "127.0.0.1", "[::1]", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"]
    for d in direct_names():
        bypass.extend([d, "*." + d])
    cmd.extend(["--args", "--proxy-server=" + env["HTTP_PROXY"], "--proxy-bypass-list=" + ";".join(bypass)])
    if run(cmd).returncode:
        raise Stop("macOS 无法打开 Antigravity")


def probe_candidates(profile, primary, priority, folder, port, skipped=(), cli=None, check_cancel=None):
    declared = next((g for g in profile["fallback_groups"] if primary[0] in g), [])
    neighbor = [n for n in declared if n in profile["nodes"] and n != primary[0]][:1]
    options = list(dict.fromkeys(priority + primary[:1] + neighbor + primary))
    return probe_nodes(options, folder, port, skipped, cli, check_cancel)


def probe_nodes(options, folder, port, skipped, cli, check_cancel, *, switching=False, on_attempt=None):
    tried = set(skipped).intersection(options)
    pending = [n for n in options if n not in tried]
    if not pending:
        raise Stop("当前订阅已没有未试节点。再次点击可从头尝试。")
    batch = pending[:MAX_NODES]
    probes = 0
    deadline = time.monotonic() + ROUND_SECONDS
    for idx, node in enumerate(batch, 1):
        if check_cancel:
            check_cancel()
        if time.monotonic() >= deadline:
            break
        tried.add(node)
        if on_attempt:
            on_attempt(node)
        event("progress", f"尝试节点 {idx}/{len(batch)} · {node}")
        try:
            select_node(folder, node)
            country = network_check(port)
            event("progress", "Google 条款页（未登录）地区：" + country)
            probes += 1
            if check_cancel:
                check_cancel()
            cli_check(folder, port, cli, route_node=node if switching else None)
            event("progress", f"{node}：官方 CLI 已回复 AGY_OK。" +
                  ("已观察到该节点的模型服务连接。" if switching else ""))
            return node, True
        except LoginRequired:
            if switching:
                raise LoginRequired("官方 CLI 需要登录，模型验证未完成。")
            event("progress", "官方 CLI 需要登录，模型验证待完成。正在通过当前节点打开桌面客户端。")
            return node, False
        except TryNext as why:
            event("progress", f"{node} 未通过：{why}")
            if probes >= MAX_CLI_PROBES:
                break
    if switching:
        raise Stop(f"本轮已试 {len(tried)} 个候选节点，均未完成模型验证。可另选节点重试。")
    if len(tried) < len(options):
        raise MoreNodes([n for n in options if n in tried], len(options) - len(tried))
    raise Stop(f"已试完此订阅的 {len(options)} 个候选节点，均未通过。可更换订阅或重新尝试。")


def check_and_start(uid, choice, verify=True, skipped=()):
    app = installed("Antigravity.app", APP_ID)
    if desktop_pids(app):
        raise Stop("Antigravity 已在运行。请保存工作并按 ⌘Q 退出后再启动。")
    _, profiles = read_profiles()
    if uid not in profiles:
        raise Stop("订阅已变更，请重新打开启动器选择订阅")
    profile = profiles[uid]
    prefs = preferences()
    last = prefs.get("success", {}).get(uid, "")
    priority = [n for n in (choice, last) if n in profile["nodes"]]
    primary = list(dict.fromkeys(priority + profile["preferred"]))
    if not verify and choice and choice not in profile["nodes"]:
        raise Stop("所选节点已移除。请刷新订阅后重新选择。")
    if not primary:
        raise Stop("此订阅没有可用的独立节点。可选择 Clash Verge 中已导入、包含节点列表的订阅。")
    owner = os.getppid()
    attached = threading.Event()
    def watch_owner():
        while not attached.wait(0.5):
            if os.getppid() != owner:
                os.kill(os.getpid(), signal.SIGTERM)
                break
    threading.Thread(target=watch_owner, daemon=True).start()
    event("progress", "正在为 Antigravity 启动专用代理。其他应用沿用原有网络设置。")
    with isolated(profile["path"]) as (folder, port):
        cli_verified = False
        if verify:
            node, cli_verified = probe_candidates(profile, primary, priority, folder, port, skipped)
            if not cli_verified:
                prefs.update(profile=uid, choice=node if choice else AUTO, auto_verify=False)
                secure_json(PREFS, prefs)
        else:
            node = primary[0]
            select_node(folder, node)
        if os.getppid() != owner:
            raise Stop("启动窗口已退出，已取消。")
        launch_desktop(port, app)
        attached.set()
        for _ in range(75):
            pids = desktop_pids(app)
            if pids:
                break
            time.sleep(0.2)
        else:
            raise Stop("桌面客户端未启动，专用代理已关闭。")
        live = dict(id=folder.name, pid=pids[0], profile=uid, node=node, nodes=profile["preferred"])
        if cli_verified:
            event("attached", "CLI 模型已验证。桌面若显示登录页，请先登录。正在核对后台代理连接。", live=live)
        elif verify:
            event("attached", f"已通过 {node} 启动桌面。请按提示登录，模型验证待完成。", live=live)
        else:
            event("attached", "已直接启动 · " + node + "。首次使用请按桌面提示登录，本次已跳过模型测试。", live=live)
            prefs.update(profile=uid, choice=choice, auto_verify=False)
            secure_json(PREFS, prefs)
        awaiting_confirmation = cli_verified
        warned = False
        started = time.monotonic()
        while desktop_pids(app):
            if awaiting_confirmation:
                with (folder / "switch.lock").open("a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        time.sleep(0.25)
                        continue
                    try:
                        current = api(folder, "/proxies/" + quote(GROUP, safe=""))["now"]
                        confirmed = current == node and confirm_backend(folder, port, node, app)
                    except (OSError, ValueError, KeyError):
                        current, confirmed = node, False
                    if current != node:
                        awaiting_confirmation = False
                    elif confirmed:
                        awaiting_confirmation = False
                        prefs.update(profile=uid, choice=node if choice else AUTO, auto_verify=True)
                        prefs.setdefault("success", {})[uid] = node
                        secure_json(PREFS, prefs)
                        event("ready", f"CLI 已回复，桌面后台已走 {node}。如桌面提示登录，请登录后再开始对话。", node=node)
            if awaiting_confirmation and not warned and time.monotonic() - started > 25:
                warned = True
                event("progress", "等待桌面后台连接。若桌面显示登录页，请先完成登录，再发一条短消息。")
            time.sleep(1 if awaiting_confirmation else 2)
    event("done", "Antigravity 已退出，专用代理已清理。")


def main():
    os.umask(0o077)
    action = sys.argv[1]
    if action == "guard":
        core_guard(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
        return
    if action == "has-nodes":
        _, profiles = read_profiles()
        sys.exit(0 if any(row["nodes"] for row in profiles.values()) else 1)
    STATE.mkdir(parents=True, exist_ok=True)
    if action == "list":
        active, profiles = read_profiles()
        prefs = preferences()
        rows = [{"id": uid, "label": v["label"], "nodes": v["preferred"]} for uid, v in profiles.items()]
        session = find_live(profiles)
        print(json.dumps(dict(live=session[1] if session else None, profiles=rows, active=active, selected=prefs.get("profile") or active,
                              choice=prefs.get("choice", ""), success=prefs.get("success", {}),
                              autoVerify=bool(prefs.get("auto_verify"))), ensure_ascii=False))
        return
    if action == "watch":
        watch_live(sys.argv[2])
        return
    if action == "switch":
        switch_live(*sys.argv[2:5])
        return
    if action == "login-selection":
        secure_json(STATE / "login-selection.json", {"profile":sys.argv[2], "node":sys.argv[3]})
        return
    if action == "login":
        selected = json.loads((STATE / "login-selection.json").read_text())
        _, profiles = read_profiles()
        profile = profiles.get(selected["profile"])
        if not profile or not profile["preferred"]:
            raise Stop("请重新选择有效订阅")
        choice = selected["node"] or preferences().get("success", {}).get(selected["profile"])
        node = choice if choice in profile["nodes"] else profile["preferred"][0]
        with isolated(profile["path"]) as (folder, port):
            select_node(folder, node)
            print("官方 Antigravity CLI 登录。请在 Google 窗口自行完成，之后输入 /exit 返回启动器。", flush=True)
            cwd = folder / "login"; cwd.mkdir()
            subprocess.call([str(HOME / ".local/bin/agy")], cwd=cwd, env=no_proxy_env(port))
        return
    if action in ("start", "direct"):
        with (STATE / "active.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Stop("另一个启动器正在检测或维护专用代理。")
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            skipped = json.loads(sys.argv[4]) if action == "start" and len(sys.argv) > 4 else []
            check_and_start(sys.argv[2], sys.argv[3], verify=(action == "start"), skipped=skipped)


if __name__ == "__main__":
    try:
        main()
    except MoreNodes as exc:
        event("retry", str(exc), tried=exc.tried)
        sys.exit(1)
    except (Stop, TryNext) as exc:
        event("error", str(exc))
        sys.exit(1)
    except Exception as exc:
        # Parser/network exceptions can contain raw profile values. Never emit their text.
        event("error", "启动器操作失败（" + type(exc).__name__ + "）。请检查订阅文件、代理核心或本机依赖。")
        sys.exit(1)
