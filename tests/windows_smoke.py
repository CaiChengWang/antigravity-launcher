"""Runs on Windows with loopback-only fixtures and a pinned real Mihomo executable."""

import contextlib
from datetime import datetime, timezone
import http.client
import http.server
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "Resources"), str(root / "windows")]
import launcher as core
import app as gui
from session import Session, paths
import win_system as win


def until(check, seconds=12):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("Observation timed out")


@contextlib.contextmanager
def web(name):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            data = name.encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_CONNECT(self):
            # Terminate this synthetic tunnel locally; never forward it to its requested host.
            self.send_response_only(200, "Connection Established")
            self.end_headers()
            self.close_connection = False

        def handle(self):
            with contextlib.suppress(ConnectionResetError, BrokenPipeError):
                super().handle()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        t.join()


def get(c, url):
    c.request("GET", url)
    r = c.getresponse()
    data = r.read()
    assert r.status == 200, r.status
    return data


class WindowsTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        temp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.folder = Path(temp)
        for key, value in [
            ("HOME", self.folder),
            ("STATE", self.folder),
            ("PREFS", self.folder / "prefs.json"),
            ("VERGE", self.folder / "verge"),
        ]:
            self.stack.enter_context(patch.object(core, key, value))
        self.stack.enter_context(patch.object(core, "event_listener", lambda e: None))

    def test_gui_empty_and_disclosure(self):
        root = gui.tk.Tk()
        try:
            ui = gui.Window(root)
            root.update()
            self.assertEqual(ui.phase.get(), "需配置")
            self.assertFalse(ui.log.winfo_ismapped())
            ui.details.invoke()
            root.update()
            self.assertTrue(ui.log.winfo_ismapped())
            ui.setup_btn.invoke()
            root.update()
            self.assertTrue(ui.setup_window.winfo_exists())
            self.assertEqual(str(ui.primary["state"]), "disabled")
        finally:
            root.destroy()

    def test_paths_discovery(self):
        self.assertEqual(win._reg_dir('"D:\\Clash Verge"', is_dir=True), Path(r"D:\Clash Verge"))
        self.assertEqual(win._reg_dir(r"C:\Apps\Antigravity\Antigravity.exe,0"), Path(r"C:\Apps\Antigravity"))
        self.assertEqual(
            win._reg_dir(r'"D:\Clash Verge\uninstall.exe" /S'), Path(r"D:\Clash Verge")
        )
        self.assertIsNone(win._reg_dir("MsiExec.exe /X{1234}"))
        self.assertIsNone(win._reg_dir(r"\\offline\share\Clash Verge", is_dir=True))

        empty_local = self.folder / "local"
        empty_pf = self.folder / "pf"
        custom_app = self.folder / "custom-app"
        custom_verge = self.folder / "custom-verge"
        portable_verge = self.folder / "portable-verge"
        custom_cli_dir = self.folder / "custom-cli"
        for d in (empty_local, empty_pf, custom_app, custom_verge, portable_verge, custom_cli_dir):
            d.mkdir(parents=True)
        app_exe = custom_app / "Antigravity.exe"
        app_exe.write_bytes(b"")
        verge_core = custom_verge / "verge-mihomo.exe"
        verge_core.write_bytes(b"")
        portable_core = portable_verge / "verge-mihomo-alpha.exe"
        portable_core.write_bytes(b"")
        official_cli = empty_local / "agy" / "bin" / "agy.exe"
        official_cli.parent.mkdir(parents=True)
        official_cli.write_bytes(b"")
        reg_path_cli = custom_cli_dir / "agy.exe"
        reg_path_cli.write_bytes(b"")

        env = {"LOCALAPPDATA": str(empty_local), "ProgramFiles": str(empty_pf), "ProgramFiles(x86)": ""}
        with (
            patch.dict(os.environ, env, clear=False),
            patch("session.shutil.which", return_value=None),
            patch.object(
                win,
                "installed_dirs",
                side_effect=lambda kws: [custom_app] if "antigravity" in kws else [custom_verge],
            ),
            patch.object(win, "running_dirs", return_value=[]),
            patch.object(win, "env_path_dirs", return_value=[]),
        ):
            found = paths()
            self.assertEqual(found["app"], app_exe)
            self.assertEqual(found["core"], verge_core)
            self.assertEqual(found["cli"], official_cli)

        official_cli.unlink()
        with (
            patch.dict(os.environ, env, clear=False),
            patch("session.shutil.which", return_value=None),
            patch.object(win, "installed_dirs", return_value=[]),
            patch.object(
                win,
                "running_dirs",
                side_effect=lambda names: [portable_verge] if "clash-verge.exe" in names else [],
            ),
            patch.object(win, "env_path_dirs", return_value=[custom_cli_dir]),
        ):
            found = paths()
            self.assertIsNone(found["app"])
            self.assertEqual(found["core"], portable_core)
            self.assertEqual(found["cli"], reg_path_cli)

        chosen_core = self.folder / "picked-mihomo.exe"
        chosen_core.write_bytes(b"")
        core.secure_json(core.PREFS, {"paths": {"core": str(chosen_core)}})
        with (
            patch.dict(os.environ, env, clear=False),
            patch("session.shutil.which", return_value=None),
            patch.object(win, "installed_dirs", return_value=[custom_verge]),
            patch.object(win, "running_dirs", return_value=[]),
            patch.object(win, "env_path_dirs", return_value=[]),
        ):
            self.assertEqual(paths()["core"], chosen_core)

    def test_cli_timeout_and_auth_classes(self):
        code, out, err = win.cli_output([sys.executable, "-c", "print('ok')"], os.environ, self.folder, 5)
        self.assertEqual((code, out, err), (0, "ok", ""))
        with self.assertRaises(subprocess.TimeoutExpired):
            win.cli_output([sys.executable, "-c", "import time;time.sleep(60)"], os.environ, self.folder, 0.4)
        self.assertIsInstance(core.classify("UNAUTHENTICATED"), core.LoginRequired)
        self.assertIsInstance(core.classify("User location is not supported"), core.TryNext)
        self.assertNotIsInstance(core.classify("quota exceeded"), core.TryNext)

    def test_desktop_and_live_routing(self):
        exe = self.folder / "Antigravity.exe"
        record = self.folder / "desktop.json"
        stop = self.folder / "exit"
        cs = self.folder / "desktop.cs"
        cs.write_text("""using System;
using System.IO;
using System.Threading;
class Fixture {
    static void Main(string[] args) {
        File.WriteAllLines(Environment.GetEnvironmentVariable("AGY_FIXTURE_RECORD"),
                           new string[] {Environment.GetEnvironmentVariable("HTTPS_PROXY"), String.Join(" ", args),
                                         System.Diagnostics.Process.GetCurrentProcess().Id.ToString()});
        for(int i=0;i<900 && !File.Exists(Environment.GetEnvironmentVariable("AGY_FIXTURE_EXIT"));i++) Thread.Sleep(100);
    }
}""")
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/out:" + str(exe), str(cs)], check=True)
        self.stack.enter_context(
            patch.dict(os.environ, AGY_FIXTURE_RECORD=str(record), AGY_FIXTURE_EXIT=str(stop))
        )
        p1 = self.stack.enter_context(web("A"))
        p2 = self.stack.enter_context(web("B"))
        direct = self.stack.enter_context(web("direct"))
        profdir = core.VERGE / "profiles"
        profdir.mkdir(parents=True)
        profile = profdir / "local.yaml"
        profile.write_text(
            json.dumps(
                {
                    "proxies": [
                        {"name": n, "type": "http", "server": "127.0.0.1", "port": p}
                        for n, p in [("A", p1), ("B", p2)]
                    ]
                }
            )
        )
        (core.VERGE / "profiles.yaml").write_text(
            json.dumps(
                {
                    "current": "test",
                    "items": [{"uid": "test", "name": "test", "type": "local", "file": profile.name}],
                }
            )
        )
        core.secure_json(
            core.PREFS,
            {"paths": {"app": str(exe), "core": os.environ["AGY_TEST_CORE"], "cli": sys.executable}},
        )
        uid, profiles = core.read_profiles()
        sess = Session()
        events = queue.Queue()
        core.event_listener = events.put
        errors = []

        def worker():
            try:
                sess.run(uid, profiles[uid], "A", "direct")
            except Exception as err:
                errors.append(err)

        armed = threading.Event()
        tick = core.AutoSwitch.tick

        def observe_tick(monitor, *args):
            tick(monitor, *args)
            armed.set()

        self.stack.enter_context(patch.object(core.AutoSwitch, "tick", observe_tick))
        t = threading.Thread(target=worker)
        t.start()

        def attached():
            if errors:
                raise errors[0]
            while not events.empty():
                if events.get_nowait()["kind"] == "attached":
                    return True
            return False

        try:
            until(lambda: record.is_file() and record.stat().st_size)
            url, args, pid_text = record.read_text().splitlines()
            pid = int(pid_text)
            try:
                until(attached, 14)
            except (AssertionError, core.Stop) as err:
                fixture = win.psutil.Process(pid)
                observed = fixture.exe()
                self.fail(
                    f"{err}; fixture={exe!s}, image={observed}, name={fixture.name()}, "
                    f"samefile={os.path.samefile(exe, observed)}"
                )
            self.assertIn(pid, [proc.pid for proc in win.desktop_processes(exe)])
            port = int(url.split(":")[-1])
            self.assertIn("--proxy-server=" + url, args)
            self.assertIn("10.0.0.0/8", args)
            info = sess.live
            runtime = info["folder"]
            with self.assertRaisesRegex(core.Stop, "已运行"):
                Session().run(uid, profiles[uid], "A", "direct")
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
            local = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
            local.set_tunnel("127.0.0.1", direct)
            self.addCleanup(c.close)
            self.addCleanup(local.close)
            self.assertEqual(get(c, "http://www.google.com/probe"), b"A")
            self.assertEqual(get(local, "/probe"), b"direct")
            local_src = local.sock.getsockname()[1]
            api = core.api

            def test_network(probe_port):
                self.assertNotEqual(probe_port, port)
                self.assertEqual(api(runtime, "/proxies/" + core.GROUP)["now"], "A")
                with contextlib.closing(
                    http.client.HTTPConnection("127.0.0.1", probe_port, timeout=4)
                ) as test:
                    self.assertEqual(get(test, "http://www.google.com/probe"), b"B")
                return "Test"

            def test_cli(command, env, cwd, timeout):
                self.assertEqual(api(runtime, "/proxies/" + core.GROUP)["now"], "A")
                if command[1] == "models":
                    return 0, "[]", ""
                probe_port = int(env["HTTPS_PROXY"].rsplit(":", 1)[1])
                with contextlib.closing(
                    http.client.HTTPConnection("127.0.0.1", probe_port, timeout=4)
                ) as test:
                    test.set_tunnel("cloudcode-pa.googleapis.com", 443)
                    self.assertEqual(get(test, "/probe"), b"B")
                    time.sleep(0.8)
                return 0, json.dumps({"status": "success", "response": "AGY_OK"}), ""

            with patch.object(core, "network_check", test_network):
                with patch.object(core, "cli_output", return_value=(1, "", "quota exceeded")):
                    with self.assertRaisesRegex(core.Stop, "额度"):
                        sess.switch("A", "B")
                self.assertEqual(api(runtime, "/proxies/" + core.GROUP)["now"], "A")
                with patch.object(core, "cli_output", test_cli):
                    self.assertTrue(armed.wait(8))
                    transcript = (
                        self.folder
                        / ".gemini/antigravity/brain/test/.system_generated/logs/transcript_full.jsonl"
                    )
                    transcript.parent.mkdir(parents=True)
                    with transcript.open("w", encoding="utf-8") as f:
                        for step in (1, 2):
                            f.write(
                                json.dumps(
                                    dict(
                                        type="ERROR_MESSAGE",
                                        source="SYSTEM",
                                        step_index=step,
                                        created_at=datetime.now(timezone.utc).isoformat(),
                                        error="API error: streamGenerateContent: EOF",
                                    )
                                )
                                + "\n"
                            )
                    until(lambda: info["node"] == "B", 20)
                kinds = []
                while not events.empty():
                    kinds.append(events.get_nowait()["kind"])
                self.assertIn("autoStart", kinds)
                self.assertIn("switched", kinds)
            self.assertEqual(api(runtime, "/proxies/" + core.GROUP)["now"], "B")
            with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=4)) as fresh:
                self.assertEqual(get(fresh, "http://www.google.com/probe"), b"B")
            self.assertEqual(get(local, "/probe"), b"direct")
            self.assertEqual(local.sock.getsockname()[1], local_src)
            self.assertEqual(win.desktop_processes(exe)[0].pid, pid)
            self.assertNotIn("success", core.preferences())
        finally:
            stop.touch()
            t.join(20)
        self.assertFalse(t.is_alive())
        if errors:
            raise errors[0]
        self.assertFalse(runtime.exists())
        with self.assertRaises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
