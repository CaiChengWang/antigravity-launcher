#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"
output="build"
name="Antigravity 网络启动器.app"
mkdir -p "$output"
stage="$(mktemp -d "$output/.assemble.XXXXXXXX")"
trap 'rm -rf "$stage"' EXIT
app="$stage/$name"
resources="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$resources/Source" "$resources/yaml"
/usr/bin/install -m 644 Info.plist "$app/Contents/Info.plist"
/usr/bin/install -m 644 Resources/Source/*.swift "$resources/Source/"
/usr/bin/install -m 644 Resources/yaml/*.py Resources/yaml/LICENSE "$resources/yaml/"
/usr/bin/install -m 644 Resources/launcher.py Resources/failover.py Resources/icon.icns "$resources/"
/usr/bin/install -m 755 Resources/run-backend "Resources/CLI 登录.command" "$resources/"

arch="$(/usr/bin/uname -m)"
/usr/bin/xcrun swiftc -O -target "${arch}-apple-macosx13.0" -module-cache-path "$output/SwiftCache" \
    Resources/Source/*.swift -framework AppKit -o "$app/Contents/MacOS/Launcher"
/usr/bin/codesign --force --sign - "$app"
/usr/bin/codesign --verify --strict --deep --all-architectures "$app"
if [[ -e "$output/$name" ]]; then mv "$output/$name" "$stage/previous.app"; fi
if ! mv "$app" "$output/$name"; then
    if [[ -e "$stage/previous.app" ]]; then mv "$stage/previous.app" "$output/$name"; fi
    exit 1
fi
printf '%s\n' "$output/$name"
