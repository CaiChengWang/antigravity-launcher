"""Install the Git checkout for this Windows user. No admin privileges required."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def install(open_window):
    if os.name != "nt" or sys.version_info < (3, 9):
        raise SystemExit("Requires Windows 10/11 and Python 3.9+.")
    try:
        import tkinter
    except ImportError:
        raise SystemExit("Install the Python Tcl/Tk component and run install.cmd again.")
    src = Path(__file__).resolve().parents[1]
    base = Path(os.environ["LOCALAPPDATA"]) / "Programs/Antigravity Network Launcher"
    base.mkdir(parents=True, exist_ok=True)
    runtime = base / ("python-" + sys.implementation.cache_tag)
    python = runtime / "Scripts/python.exe"
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(runtime)], check=True)
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--quiet",
            "-r",
            str(src / "windows/requirements.txt"),
        ],
        check=True,
    )
    files = [Path("windows") / n for n in ("app.py", "session.py", "win_system.py")]
    files += [Path("Resources/launcher.py"), Path("Resources/failover.py"), Path("Resources/yaml/LICENSE")]
    files += sorted(p.relative_to(src) for p in (src / "Resources/yaml").glob("*.py"))
    digest = hashlib.sha256()
    for f in files:
        digest.update(f.as_posix().encode() + b"\0" + hashlib.sha256((src / f).read_bytes()).digest())
    version = base / ("app-" + digest.hexdigest()[:16])
    if not version.exists():
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "app"
            for f in files:
                (stage / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / f, stage / f)
            try:
                stage.rename(version)
            except FileExistsError:
                if not version.is_dir():
                    raise
    exe = python.with_name("pythonw.exe")
    entry = version / "windows/app.py"
    env = dict(os.environ, AGY_INSTALL_PYTHON=str(exe), AGY_INSTALL_ENTRY=str(entry))
    # Use the Desktop known folder so redirected desktops also receive the shortcut.
    script = """
$ErrorActionPreference='Stop'
$desktop=[Environment]::GetFolderPath('DesktopDirectory')
$link=Join-Path $desktop 'Antigravity Network Launcher.lnk'
$shell=New-Object -ComObject WScript.Shell
if ((Test-Path -LiteralPath $link) -and $shell.CreateShortcut($link).Description -ne 'Antigravity Network Launcher') { throw 'Desktop shortcut name is already in use.' }
$s=$shell.CreateShortcut($link)
$s.Description='Antigravity Network Launcher'
$s.TargetPath=$env:AGY_INSTALL_PYTHON
$s.Arguments='"'+$env:AGY_INSTALL_ENTRY+'"'
$s.WorkingDirectory=Split-Path $env:AGY_INSTALL_ENTRY
$s.Save()
"""
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], check=True, env=env
    )
    if open_window:
        subprocess.Popen([str(exe), str(entry)], cwd=version)
    print("Installed. Open Antigravity Network Launcher from the desktop.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--no-open", action="store_true")
    install(not p.parse_args().no_open)
