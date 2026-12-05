#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"
case "${1:-}" in
    ""|--no-open) ;;
    *) printf '用法：./install.sh [--no-open]\n' >&2; exit 2 ;;
esac
if [[ "$(uname -s)" != Darwin ]]; then
    printf '此启动器需要 macOS 13 或更新版本。\n' >&2
    exit 1
fi
version="$(/usr/bin/sw_vers -productVersion)"
if (( ${version%%.*} < 13 )); then
    printf '当前 macOS %s，需要 macOS 13 或更新版本。\n' "$version" >&2
    exit 1
fi
if ! /usr/bin/xcode-select -p >/dev/null 2>&1 || ! /usr/bin/xcrun --find swiftc >/dev/null 2>&1; then
    printf '请先运行 xcode-select --install，安装完成后重新执行 ./install.sh。\n' >&2
    exit 1
fi

./build.sh
app="Antigravity 网络启动器.app"
"./build/$app/Contents/MacOS/Launcher" --install-from-git "$HOME"
if [[ "${1:-}" != "--no-open" ]]; then
    /usr/bin/open "$HOME/Applications/$app" --args --setup
fi
