"""Windows process ownership and the authenticated, loopback-only Mihomo controller."""

import contextlib
import ctypes
import http.client
import json
import os
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

import psutil

thread_state = threading.local()


def dns_suffixes():
    suffixes = set()
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
        ) as key:
            for name in ("SearchList", "Domain", "DhcpDomain"):
                with contextlib.suppress(OSError):
                    suffixes.update(winreg.QueryValueEx(key, name)[0].strip().lower().split(","))
    except OSError:
        pass
    return {s.strip() for s in suffixes if s.strip()}


def api(folder, path, payload, method, timeout):
    cfg = json.loads((folder / "config.yaml").read_text(encoding="utf-8"))
    address, port = cfg["external-controller"].rsplit(":", 1)
    if address != "127.0.0.1":
        raise OSError("专用控制接口地址异常")
    conn = http.client.HTTPConnection(address, int(port), timeout=timeout)
    headers = {"Authorization": "Bearer " + cfg["secret"]}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method or ("PUT" if payload is not None else "GET"), path, body, headers)
        res = conn.getresponse()
        if not 200 <= res.status < 300:
            raise OSError("专用控制接口返回 HTTP %d" % res.status)
        data = res.read()
        return json.loads(data) if data else {}
    except http.client.HTTPException as e:
        raise OSError("专用控制接口未就绪") from e
    finally:
        conn.close()


# Children in this job are reaped by Windows even if the launcher itself crashes.
class _Limits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_ws", ctypes.c_size_t),
        ("max_ws", ctypes.c_size_t),
        ("active", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("basic", _Limits), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


@contextlib.contextmanager
def owned_process(args, **kwargs):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    proc = None
    try:
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        proc = subprocess.Popen(args, **kwargs)
        if not kernel.AssignProcessToJobObject(job, int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        yield proc
    finally:
        kernel.CloseHandle(job)
        if proc is not None:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.kill()
            proc.wait()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()


def cli_output(cmd, env, cwd, timeout):
    import re

    with owned_process(
        cmd,
        env=env,
        cwd=cwd,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        deadline = time.monotonic() + timeout
        while True:
            check = getattr(thread_state, "check_cancel", None)
            if check:
                check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(cmd, timeout)
            try:
                out, err = proc.communicate(timeout=min(0.4, remaining))
                break
            except subprocess.TimeoutExpired:
                continue

        def clean(data):
            return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", data.decode("utf-8", "replace")).strip()

        return proc.returncode, clean(out), clean(err)


def desktop_processes(exe):
    # A process may report the long path while the installation uses an 8.3 alias.
    found = []
    for proc in psutil.process_iter(["name", "exe"], ad_value=None):
        image = proc.info["exe"]
        if image and (proc.info["name"] or "").casefold() == exe.name.casefold():
            with contextlib.suppress(OSError):
                if os.path.samefile(image, exe):
                    found.append(proc)
    return found


def backend_uses(folder, port, node, exe, core):
    sources = set()
    install_dir = exe.parent.resolve()
    for p in psutil.process_iter(["name", "exe"], ad_value=None):
        if not (p.info["name"] or "").lower().startswith("language_server") or not p.info["exe"]:
            continue
        with contextlib.suppress(psutil.Error, OSError):
            if not Path(p.info["exe"]).resolve().is_relative_to(install_dir):
                continue
            sources.update(
                c.laddr.port
                for c in p.net_connections(kind="tcp")
                if c.raddr
                and c.raddr.ip == "127.0.0.1"
                and c.raddr.port == port
                and c.status == "ESTABLISHED"
            )
    if not sources:
        return False
    return any(
        int(c.get("metadata", {}).get("sourcePort") or 0) in sources
        and c.get("metadata", {}).get("host") in core.API_HOSTS
        and node in c.get("chains", [])
        for c in core.api(folder, "/connections").get("connections") or []
    )
