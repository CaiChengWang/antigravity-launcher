import AppKit
import Foundation

struct Subscription: Decodable { let id: String; let label: String; let nodes: [String] }
struct LiveSession: Decodable { let id: String; let pid: Int32; let profile: String; var node: String; let nodes: [String] }
struct Catalog: Decodable { let profiles: [Subscription]; let selected: String?; let choice: String?; let success: [String: String]; let autoVerify: Bool; let live: LiveSession? }
struct Update: Decodable { let kind: String; let message: String; let tried: [String]?; let node: String?; let live: LiveSession? }

final class Controller: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 574, height: 450),
                          styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
    let profiles = NSPopUpButton()
    let nodes = NSPopUpButton()
    static let autoTitle = "自动尝试节点并启动"
    let start = NSButton(title: Controller.autoTitle, target: nil, action: nil)
    let direct = NSButton(title: "直接启动 / 首次登录", target: nil, action: nil)
    let cancel = NSButton(title: "取消", target: nil, action: nil)
    let login = NSButton(title: "登录官方 CLI…", target: nil, action: nil)
    let currentLabel = NSTextField(labelWithString: "")
    let switchButton = NSButton(title: "切换节点", target: nil, action: nil)
    let migrate = NSButton(title: "Git 换机安装…", target: nil, action: nil)
    let refresh = NSButton(title: "刷新订阅", target: nil, action: nil)
    let status = NSTextField(wrappingLabelWithString: "")
    let output = NSTextView()
    var catalog: Catalog?
    var process: Process?
    var timer: Timer?
    var live: LiveSession?
    var switchProcess: Process?
    var externalExitObserver: NSObjectProtocol?
    var attached = false
    var closing = false
    var finalEvent = false
    var wantsAutoStart = true
    var triedNodes: [String] = [] {
        didSet { start.title = triedNodes.isEmpty ? Self.autoTitle : "继续尝试剩余节点" }
    }
    let migration = Migration()

    func applicationDidFinishLaunching(_ notification: Notification) {
        window.title = "Antigravity 网络启动器"
        window.delegate = self
        let view = window.contentView!
        func add(_ v: NSView, _ x: Int, _ y: Int, _ w: Int, _ h: Int) {
            v.frame = NSRect(x: x, y: y, width: w, height: h); view.addSubview(v)
        }
        add(NSTextField(labelWithString: "订阅"), 24, 394, 40, 22)
        add(profiles, 70, 393, 478, 27)
        add(NSTextField(labelWithString: "节点"), 24, 356, 40, 22)
        add(nodes, 70, 355, 478, 27)
        status.font = .systemFont(ofSize: 13, weight: .medium)
        add(status, 26, 300, 522, 40)
        let scroll = NSScrollView(); scroll.hasVerticalScroller = true; scroll.borderType = .bezelBorder
        output.isEditable = false; output.isSelectable = true
        output.font = .monospacedSystemFont(ofSize: 12, weight: .regular)
        output.textContainerInset = NSSize(width: 7, height: 7)
        output.autoresizingMask = [.width]; scroll.documentView = output
        add(scroll, 24, 114, 526, 180)
        add(login, 23, 68, 127, 32); add(refresh, 152, 68, 88, 32); add(cancel, 478, 68, 74, 32)
        add(direct, 212, 24, 162, 32); add(start, 376, 24, 176, 32)
        add(currentLabel, 26, 69, 520, 24); currentLabel.isHidden = true
        add(switchButton, 376, 24, 176, 32)
        switchButton.isHidden = true
        switchButton.action = #selector(switchNode)
        switchButton.toolTip = "先测新节点到 Google 的连通性，通过后切换。旧节点上的回复可能中断。"
        add(migrate, 23, 24, 125, 32); migrate.action = #selector(openMigration)
        for button in [login, refresh, cancel, direct, start, switchButton, migrate] { button.bezelStyle = .rounded; button.target = self }
        start.toolTip = "先试所选节点，再试上次验证成功及订阅中的候选。网络或地区失败时自动切换。"
        start.action = #selector(begin); start.keyEquivalent = "\r"
        direct.action = #selector(beginDirect); direct.toolTip = "用所选节点打开桌面客户端。可在客户端登录；此按钮不会发送模型测试。"
        direct.isEnabled = false
        cancel.action = #selector(cancelWork); login.action = #selector(openLogin)
        refresh.action = #selector(refreshList)
        profiles.target = self; profiles.action = #selector(profileChanged)
        nodes.target = self; nodes.action = #selector(selectionChanged)
        for menu in [profiles, nodes] {
            NotificationCenter.default.addObserver(self, selector: #selector(menuOpening),
                name: NSPopUpButton.willPopUpNotification, object: menu)
        }
        window.center(); show()
        if CommandLine.arguments.contains("--setup") {
            wantsAutoStart = false
            DispatchQueue.main.async { self.openMigration() }
        } else {
            loadCatalog()
        }
    }

    @objc func openMigration() {
        timer?.invalidate(); timer = nil; wantsAutoStart = false
        migration.present(from: window) { [weak self] in
            guard let self = self, self.process == nil, !self.attached else { return }
            self.loadCatalog(autoStart: false)
        }
    }
    func show() { NSApp.activate(ignoringOtherApps: true); window.makeKeyAndOrderFront(nil) }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        show()
        if process == nil && !attached && catalog != nil { refreshList() }
        return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func note(_ text: String) {
        output.textStorage?.append(NSAttributedString(string: text + "\n",
            attributes: [.font: NSFont.monospacedSystemFont(ofSize: 12, weight: .regular), .foregroundColor: NSColor.labelColor]))
        output.scrollToEndOfDocument(nil)
    }
    func newProcess(_ args: [String]) -> Process {
        let p = Process(); p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = [Bundle.main.resourceURL!.appendingPathComponent("run-backend").path] + args
        var env = ProcessInfo.processInfo.environment; env["PYTHONUNBUFFERED"] = "1"; env["PYTHONDONTWRITEBYTECODE"] = "1"
        p.environment = env; p.standardError = FileHandle.nullDevice; return p
    }
    @objc func refreshList() { selectionChanged(); loadCatalog(autoStart: false) }
    func loadCatalog(autoStart: Bool = true) {
        let p = newProcess(["list"]); let pipe = Pipe(); p.standardOutput = pipe
        do { try p.run() } catch { fail("无法运行随启动器安装的检测程序。"); return }
        DispatchQueue.global().async {
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            let missingPython = p.terminationStatus == 69
            let value = try? JSONDecoder().decode(Catalog.self, from: data)
            DispatchQueue.main.async {
                guard let v = value, !v.profiles.isEmpty else {
                    self.fail(missingPython ? "需要 Python 3.9 或更新版本。请点「Git 换机安装…」查看安装入口。" : "请点「Git 换机安装…」检查本机依赖，并在 Clash Verge 中导入订阅。")
                    return
                }
                self.catalog = v; self.profiles.removeAllItems()
                for row in v.profiles {
                    let repeated = v.profiles.filter { $0.label == row.label }.count > 1
                    let title = row.label + (repeated ? " · " + String(row.id.suffix(4)) : "") + "（\(row.nodes.count) 个节点）"
                    self.profiles.addItem(withTitle: title); self.profiles.lastItem?.representedObject = row.id
                }
                if let session = v.live {
                    self.enterLive(session)
                    return
                }
                if let ix = v.profiles.firstIndex(where: { $0.id == v.selected }) { self.profiles.selectItem(at: ix) }
                self.populateNodes(useSaved: true)
                self.direct.isEnabled = self.process == nil
                let selected = self.profiles.selectedItem?.representedObject as? String ?? ""
                let countdown = autoStart && self.wantsAutoStart && v.autoVerify && v.success[selected] != nil
                self.status.stringValue = countdown ? "5 秒后自动验证。要先登录或跳过检测，请点「直接启动 / 首次登录」。" : "可自动试节点，找到可用节点后启动。首次登录也可选「直接启动 / 首次登录」。"
                self.note("自动选节点每轮最多试 8 个，最多做 3 次 CLI 验证，模型测试会使用少量额度。")
                if countdown { self.timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in self?.begin() } }
            }
        }
    }
    func populateNodes(useSaved: Bool) {
        guard let row = catalog?.profiles.first(where: { $0.id == profiles.selectedItem?.representedObject as? String }) else { return }
        nodes.removeAllItems()
        let last = catalog?.success[row.id]
        nodes.addItem(withTitle: last.map { "自动（上次成功：\($0)）" } ?? "自动（优先使用订阅推荐的 Google 节点）")
        nodes.lastItem?.representedObject = ""
        for n in row.nodes { nodes.addItem(withTitle: n); nodes.lastItem?.representedObject = n }
        if useSaved, let choice = catalog?.choice, let index = row.nodes.firstIndex(of: choice) { nodes.selectItem(at: index + 1) }
    }
    @objc func menuOpening() {
        timer?.invalidate(); timer = nil
        if live == nil { status.stringValue = "请选择订阅或节点。" }
    }
    @objc func selectionChanged() {
        if let session = live {
            status.stringValue = "当前使用 " + session.node + "。切换可能中断正在生成的回复。"
            controls(false)
            return
        }
        triedNodes = []
        timer?.invalidate(); timer = nil
        status.stringValue = "请选择启动方式。"
    }
    @objc func profileChanged() { selectionChanged(); populateNodes(useSaved: false) }
    func controls(_ enabled: Bool) {
        let inSession = live != nil
        currentLabel.isHidden = !inSession
        if let node = live?.node { currentLabel.stringValue = "当前节点　" + node }
        switchButton.isHidden = !inSession
        start.isHidden = inSession; direct.isHidden = inSession
        login.isHidden = inSession; refresh.isHidden = inSession; cancel.isHidden = inSession
        let selected = nodes.selectedItem?.representedObject as? String
        switchButton.isEnabled = inSession && switchProcess == nil && selected != live?.node && live?.nodes.contains(where: { $0 != live?.node }) == true
        profiles.isEnabled = enabled; nodes.isEnabled = enabled || (inSession && switchProcess == nil)
        start.isEnabled = enabled && catalog != nil
        direct.isEnabled = start.isEnabled
        login.isEnabled = enabled; refresh.isEnabled = enabled; cancel.isEnabled = !attached
    }
    func enterLive(_ session: LiveSession) {
        live = session; attached = true
        timer?.invalidate(); timer = nil
        if let index = catalog?.profiles.firstIndex(where: { $0.id == session.profile }) {
            profiles.selectItem(at: index)
        }
        nodes.removeAllItems()
        nodes.addItem(withTitle: "自动尝试其他节点"); nodes.lastItem?.representedObject = ""
        for n in session.nodes {
            nodes.addItem(withTitle: n); nodes.lastItem?.representedObject = n
        }
        nodes.selectItem(at: 0)
        let message = "当前使用 " + session.node + "。切换可能中断正在生成的回复。"
        status.stringValue = message; note(message); controls(false)
        if process == nil && externalExitObserver == nil {
            let nc = NSWorkspace.shared.notificationCenter
            externalExitObserver = nc.addObserver(forName: NSWorkspace.didTerminateApplicationNotification, object: nil, queue: .main) { [weak self] n in
                guard let self = self, let app = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication,
                      app.processIdentifier == self.live?.pid else { return }
                self.attached = false; self.live = nil; NSApp.terminate(nil)
            }
        }
    }
    @objc func switchNode() {
        guard let session = live, switchProcess == nil, let target = nodes.selectedItem?.representedObject as? String else { return }
        let p = newProcess(["switch", session.id, session.node, target])
        let pipe = Pipe(); p.standardOutput = pipe; switchProcess = p; controls(false)
        status.stringValue = "正在测试候选节点，当前仍使用 " + session.node + "。"
        do { try p.run() } catch { switchProcess = nil; controls(false); status.stringValue = "无法运行切换程序。"; note(status.stringValue); return }
        readUpdates(p, pipe) { [weak self] result in
            guard let self = self, self.live?.id == session.id else { return }
            self.switchProcess = nil
            if !result {
                self.status.stringValue = "切换程序已退出，请重新查看当前节点。"
                self.note(self.status.stringValue)
            }
            self.controls(false)
        } receive: { [weak self] u in
            guard let self = self, self.live?.id == session.id else { return }
            if let node = u.node { self.live?.node = node; self.nodes.selectItem(at: 0) }
            self.status.stringValue = u.message; self.note(u.message)
        }
    }
    func fail(_ message: String) { status.stringValue = message; note(message); controls(true) }
    @objc func begin() { launch(verify: true) }
    @objc func beginDirect() { launch(verify: false) }
    func launch(verify: Bool) {
        timer?.invalidate(); timer = nil
        guard process == nil, let profile = profiles.selectedItem?.representedObject as? String else { return }
        let node = nodes.selectedItem?.representedObject as? String ?? ""
        output.string = ""; attached = false; finalEvent = false; controls(false)
        status.stringValue = verify ? "正在验证代理…" : "正在通过所选节点启动…"
        let prior = (try? JSONEncoder().encode(triedNodes)).flatMap { String(data: $0, encoding: .utf8) } ?? "[]"
        let args = verify ? ["start", profile, node, prior] : ["direct", profile, node]
        let p = newProcess(args); let pipe = Pipe(); p.standardOutput = pipe; process = p
        do { try p.run() } catch { process = nil; fail("检测进程未能启动。"); return }
        readUpdates(p, pipe) { [weak self] _ in
            guard let self = self else { return }
            self.process = nil; self.attached = false; self.live = nil; self.controls(true)
            if self.closing { NSApp.terminate(nil); return }
            if !self.finalEvent { self.fail("检测已中止，专用代理已释放。") }
        } receive: { [weak self] u in self?.accept(u) }
    }
    func readUpdates(_ p: Process, _ pipe: Pipe, finished: @escaping (Bool) -> Void, receive: @escaping (Update) -> Void) {
        DispatchQueue.global().async {
            var buffer = Data()
            var lastKind = ""
            while true {
                let data = pipe.fileHandleForReading.availableData
                if data.isEmpty { break }; buffer.append(data)
                while let newline = buffer.firstIndex(of: 10) {
                    let row = buffer.prefix(upTo: newline)
                    let value = try? JSONDecoder().decode(Update.self, from: row)
                    buffer.removeSubrange(...newline)
                    if let u = value {
                        lastKind = u.kind; DispatchQueue.main.async { receive(u) }
                    }
                }
            }
            p.waitUntilExit()
            let final = ["switched", "liveStatus", "error", "done", "retry"].contains(lastKind)
            DispatchQueue.main.async { finished(final) }
        }
    }
    func accept(_ u: Update) {
        status.stringValue = u.message; note(u.message)
        switch u.kind {
        case "attached": if let session = u.live { enterLive(session) }
        case "ready": attached = true; controls(false)
        case "done": finalEvent = true; closing = true
        case "retry": triedNodes = u.tried ?? []; finalEvent = true
        case "error": triedNodes = []; finalEvent = true
        default: break
        }
    }
    @objc func cancelWork() {
        if attached { return }
        wantsAutoStart = false
        timer?.invalidate(); timer = nil
        if let p = process, p.isRunning { p.terminate() }
        else { status.stringValue = "已取消自动启动。"; cancel.isEnabled = false }
    }
    @objc func openLogin() {
        selectionChanged()
        guard let uid = profiles.selectedItem?.representedObject as? String else { return }
        let node = nodes.selectedItem?.representedObject as? String ?? ""
        let p = newProcess(["login-selection", uid, node])
        do {
            try p.run(); p.waitUntilExit()
            guard p.terminationStatus == 0 else { throw CocoaError(.fileWriteUnknown) }
            let script = Bundle.main.resourceURL!.appendingPathComponent("CLI 登录.command")
            let task = Process(); task.executableURL = URL(fileURLWithPath: "/usr/bin/open")
            task.arguments = ["-a", "Terminal", script.path]; try task.run()
            status.stringValue = "请在官方 CLI 完成登录并退出，然后点击「自动尝试节点并启动」。"
        } catch { fail("未能打开官方 CLI 登录终端。") }
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if attached { sender.orderOut(nil); return false }
        if process != nil { closing = true; cancelWork(); return false }
        NSApp.terminate(nil); return false
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if attached && (process != nil || switchProcess != nil) {
            window.orderOut(nil); return .terminateCancel
        }
        timer?.invalidate()
        if let p = process, p.isRunning { closing = true; p.terminate(); return .terminateCancel }
        return .terminateNow
    }
}

// The Git installer shares the same app identity and signature checks as the launcher.
if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--install-from-git" {
    do {
        let target = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
        let installed = try Migration(home: target).install()
        print("启动器已安装在 " + installed.path)
        exit(0)
    } catch {
        FileHandle.standardError.write(Data(("安装失败：" + error.localizedDescription + "\n").utf8))
        exit(1)
    }
}
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let bar = NSMenu(), root = NSMenuItem(), menu = NSMenu()
menu.addItem(withTitle: "退出启动器", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
root.submenu = menu; bar.addItem(root); app.mainMenu = bar
let controller = Controller()
app.delegate = controller
app.run()
