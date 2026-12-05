import AppKit
import Foundation
import Darwin

private struct MigrationError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

struct Migration {
    let app: URL
    let home: URL
    private let files = FileManager.default
    private let name = "Antigravity 网络启动器.app"

    init(app: URL = Bundle.main.bundleURL, home: URL = FileManager.default.homeDirectoryForCurrentUser) {
        self.app = app.resolvingSymlinksInPath()
        self.home = home
    }
    private var personalApp: URL { home.appendingPathComponent("Applications").appendingPathComponent(name) }
    private var systemApp: URL { URL(fileURLWithPath: "/Applications").appendingPathComponent(name) }
    var isPortable: Bool { ![personalApp, systemApp].contains { $0.resolvingSymlinksInPath().path == app.path } }
    private func run(_ path: String, _ args: [String]) -> Bool {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path); p.arguments = args
        p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
        do { try p.run(); p.waitUntilExit(); return p.terminationStatus == 0 } catch { return false }
    }
    private func verify(_ bundle: URL) throws {
        guard Bundle(url: bundle)?.bundleIdentifier == "local.antigravity.network-launcher",
              run("/usr/bin/codesign", ["--verify", "--strict", "--deep", "--all-architectures", bundle.path]) else {
            throw MigrationError("启动器签名校验失败。请检查应用是否完整，并从 Git 仓库重新运行安装。")
        }
    }
    private func availableApp(_ name: String, id: String) -> URL? {
        let paths = [URL(fileURLWithPath: "/Applications"), home.appendingPathComponent("Applications")]
        return paths.map { $0.appendingPathComponent(name) }.first { Bundle(url: $0)?.bundleIdentifier == id }
    }
    @discardableResult
    func install() throws -> URL {
        try verify(app)
        let dest = isPortable ? personalApp : app
        let desktop = home.appendingPathComponent("Desktop")
        let shortcut = desktop.appendingPathComponent(name)
        // A dangling shortcut still occupies its name.
        let link = try? files.destinationOfSymbolicLink(atPath: shortcut.path)
        if files.fileExists(atPath: shortcut.path) || link != nil {
            guard link != nil && shortcut.resolvingSymlinksInPath().path == dest.resolvingSymlinksInPath().path else {
                throw MigrationError("桌面已有同名项目。请先将它移开，再创建启动器快捷方式。")
            }
        }
        if dest.path != app.path {
            let parent = dest.deletingLastPathComponent()
            try files.createDirectory(at: parent, withIntermediateDirectories: true)
            let hasExisting = files.fileExists(atPath: dest.path)
            if hasExisting { try verify(dest) }
            let identical = hasExisting &&
                ["Contents/MacOS/Launcher", "Contents/_CodeSignature/CodeResources", "Contents/Info.plist"].allSatisfy {
                    files.contentsEqual(atPath: app.appendingPathComponent($0).path, andPath: dest.appendingPathComponent($0).path)
                }
            if !identical {
                let temp = parent.appendingPathComponent(".agy-install-" + UUID().uuidString)
                try files.createDirectory(at: temp, withIntermediateDirectories: false)
                defer { try? files.removeItem(at: temp) }
                let stage = temp.appendingPathComponent(name)
                try files.copyItem(at: app, to: stage)
                try verify(stage)
                if hasExisting {
                    guard (try? files.destinationOfSymbolicLink(atPath: dest.path)) == nil else {
                        throw MigrationError("安装位置是符号链接，请检查实际应用位置。")
                    }
                    let backups = home.appendingPathComponent("Library/Application Support/Antigravity Launcher/Backups")
                    try files.createDirectory(at: backups, withIntermediateDirectories: true)
                    let backup = backups.appendingPathComponent("启动器-" + UUID().uuidString + ".zip")
                    guard run("/usr/bin/ditto", ["-c", "-k", "--keepParent", dest.path, backup.path]),
                          run("/usr/bin/unzip", ["-tq", backup.path]) else {
                        throw MigrationError("旧版备份未完成，请检查可用空间后重试。")
                    }
                    guard renamex_np(stage.path, dest.path, UInt32(RENAME_SWAP)) == 0 else {
                        throw MigrationError("无法替换已安装的启动器，请检查个人应用程序目录权限。")
                    }
                    print("旧版备份在 " + backup.path)
                } else {
                    try files.moveItem(at: stage, to: dest)
                }
            }
        }
        if link == nil {
            try files.createDirectory(at: desktop, withIntermediateDirectories: true)
            try files.createSymbolicLink(at: shortcut, withDestinationURL: dest)
        }
        return dest
    }

    func present(from window: NSWindow, finished: @escaping () -> Void) {
        guard window.attachedSheet == nil else { return }
        let alert = NSAlert()
        alert.messageText = "Git 换机安装"
        alert.informativeText = "点击「复制安装命令」，在新 Mac 的终端中粘贴运行，即可克隆仓库并安装。以下是这台 Mac 的依赖状态。"
        let stack = NSStackView()
        stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 5
        func row(_ title: String, _ ok: Bool, _ action: String, _ url: URL?) {
            let line = NSStackView(); line.orientation = .horizontal; line.spacing = 8
            line.addArrangedSubview(NSTextField(labelWithString: (ok ? "✓ " : "○ ") + title))
            if let url = url, !ok {
                let button = SetupLink(title: action, target: nil, action: nil)
                button.bezelStyle = .rounded; button.url = url
                button.target = button; button.action = #selector(SetupLink.openLink)
                line.addArrangedSubview(button)
            }
            stack.addArrangedSubview(line)
        }
        let google = availableApp("Antigravity.app", id: "com.google.antigravity")
        let clash = availableApp("Clash Verge.app", id: "io.github.clash-verge-rev.clash-verge-rev")
        let core = clash?.appendingPathComponent("Contents/MacOS/verge-mihomo")
        row("Antigravity", google != nil, "官方下载", URL(string: "https://antigravity.google/download"))
        row("Clash Verge 和 Mihomo", core.map { files.isExecutableFile(atPath: $0.path) } == true,
            "官方下载", URL(string: "https://github.com/clash-verge-rev/clash-verge-rev/releases/latest"))
        let runner = app.appendingPathComponent("Contents/Resources/run-backend").path
        let python = run("/bin/sh", [runner, "--check"])
        row("Python 3.9 或更新版本", python, "官方下载", URL(string: "https://www.python.org/downloads/macos/"))
        let hasNodes = python && run("/bin/sh", [runner, "has-nodes"])
        row("Clash Verge 已导入节点", hasNodes, "打开 Clash Verge", clash)
        row("官方 CLI（模型验证时使用）", files.isExecutableFile(atPath: home.appendingPathComponent(".local/bin/agy").path),
            "安装说明", URL(string: "https://antigravity.google/docs/cli/getting-started"))
        stack.frame.size = NSSize(width: max(360, stack.fittingSize.width), height: stack.fittingSize.height)
        alert.accessoryView = stack
        alert.addButton(withTitle: "完成")
        alert.addButton(withTitle: "复制安装命令")
        alert.addButton(withTitle: "重新检查")
        alert.beginSheetModal(for: window) { response in
            switch response {
            case .alertSecondButtonReturn:
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString("git clone https://github.com/CaiChengWang/antigravity-launcher.git && cd antigravity-launcher && ./install.sh", forType: .string)
                finished()
            case .alertThirdButtonReturn:
                DispatchQueue.main.async { self.present(from: window, finished: finished) }
            default: finished()
            }
        }
    }
}
private final class SetupLink: NSButton {
    var url: URL?
    @objc func openLink() { if let url = url { NSWorkspace.shared.open(url) } }
}
