import AppKit
import Foundation

struct Subscription: Decodable { let id: String; let label: String; let nodes: [String] }
struct LiveSession: Decodable { let id: String; let pid: Int32; let profile: String; var node: String; let nodes: [String] }
struct Catalog: Decodable { let profiles: [Subscription]; let selected: String?; let choice: String?; let success: [String: String]; let autoVerify: Bool; let live: LiveSession? }
struct Update: Decodable { let kind: String; let message: String; let tried: [String]?; let node: String?; let live: LiveSession? }

final class Controller: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 608, height: 340),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
    let profiles = NSPopUpButton()
    let nodes = NSPopUpButton()
    static let autoTitle = "自动尝试节点并启动"
    let start = NSButton(title: Controller.autoTitle, target: nil, action: nil)
    let direct = NSButton(title: "直接启动 / 首次登录", target: nil, action: nil)
    let cancel = NSButton(title: "取消", target: nil, action: nil)
    let login = NSButton(title: "登录官方 CLI…", target: nil, action: nil)
    let currentLabel = NSTextField(labelWithString: "")
    let switchButton = NSButton(title: "切换节点", target: nil, action: nil)
    let autoSwitch = NSButton(checkboxWithTitle: "故障时自动切换", target: nil, action: nil)
    let autoSetting = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/Antigravity Launcher/auto-switch.json")
    var watcher: Process?
    var autoBusy = false
    let settings = NSButton(title: "环境设置…", target: nil, action: nil)
    let refresh = NSButton(title: "刷新订阅", target: nil, action: nil)
    let status = NSTextField(wrappingLabelWithString: "")
    let output = NSTextView()
    let phase = NSTextField(labelWithString: "待启动")
    let details = NSButton(title: "显示诊断记录", target: nil, action: nil)
    let logScroll = NSScrollView()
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
    let setup = Setup()

    func applicationDidFinishLaunching(_ notification: Notification) {
        window.title = "Antigravity 网络启动器"
        window.delegate = self
        window.contentMinSize = NSSize(width: 552, height: 290)
        window.setContentSize(NSSize(width: 608, height: 298))
        let view = window.contentView!
        let title = NSTextField(labelWithString: "代理连接")
        title.font = .systemFont(ofSize: 24, weight: .semibold)
        let icon = NSImageView(image: NSImage(systemSymbolName: "network", accessibilityDescription: nil)!)
        icon.contentTintColor = .systemTeal
        icon.symbolConfiguration = NSImage.SymbolConfiguration(pointSize: 25, weight: .medium)
        phase.font = .systemFont(ofSize: 13, weight: .medium); phase.textColor = .secondaryLabelColor
        func line(_ items: [NSView], gap: CGFloat = 8) -> NSStackView {
            let row = NSStackView(views: items); row.orientation = .horizontal; row.spacing = gap
            row.alignment = .centerY; return row
        }
        func spacer() -> NSView {
            let v = NSView(); v.setContentHuggingPriority(.defaultLow, for: .horizontal); return v
        }
        let heading = line([icon, title, spacer(), phase], gap: 12)
        for b in [login, refresh, cancel, direct, start, switchButton, settings, details] {
            b.bezelStyle = .rounded; b.target = self
            b.setContentHuggingPriority(.required, for: .horizontal)
        }
        start.bezelColor = .controlAccentColor; switchButton.bezelColor = .controlAccentColor
        switchButton.isHidden = true; currentLabel.isHidden = true; cancel.isHidden = true
        start.isEnabled = false; direct.isEnabled = false
        switchButton.action = #selector(switchNode)
        switchButton.toolTip = "用官方 CLI 验证候选节点后切换，会使用少量模型额度。切换可能中断生成中的回复。"
        settings.action = #selector(openSettings); details.action = #selector(toggleDetails)
        refresh.title = "刷新"; refresh.toolTip = "重新读取 Clash Verge 已导入的订阅"
        let labels = ["订阅", "节点"].map { NSTextField(labelWithString: $0) }
        for l in labels { l.font = .systemFont(ofSize: 13, weight: .medium); l.textColor = .secondaryLabelColor; l.widthAnchor.constraint(equalToConstant: 42).isActive = true }
        for picker in [profiles, nodes] {
            picker.setContentHuggingPriority(.defaultLow, for: .horizontal)
            picker.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        }
        let first = line([labels[0], profiles, refresh]); let second = line([labels[1], nodes])
        let form = NSStackView(views: [first, second]); form.orientation = .vertical; form.alignment = .leading; form.spacing = 10
        form.edgeInsets = NSEdgeInsets(top: 12, left: 14, bottom: 12, right: 14)
        let box = NSBox()
        box.boxType = .custom; box.borderWidth = 1; box.cornerRadius = 9
        box.fillColor = .controlBackgroundColor; box.borderColor = .separatorColor
        box.contentViewMargins = .zero; box.contentView = form
        for row in [first, second] { row.widthAnchor.constraint(equalTo: form.widthAnchor, constant: -28).isActive = true }
        status.font = .systemFont(ofSize: 13); status.textColor = .secondaryLabelColor
        status.setContentCompressionResistancePriority(.required, for: .vertical)
        currentLabel.font = .systemFont(ofSize: 13, weight: .semibold)
        let actions = line([currentLabel, spacer(), cancel, direct, start, switchButton])
        autoSwitch.state = autoEnabled ? .on : .off
        autoSwitch.target = self; autoSwitch.action = #selector(toggleAuto)
        autoSwitch.controlSize = .small
        autoSwitch.toolTip = "连续失败时验证备用节点，会消耗少量模型额度。"
        let utilities = line([details, autoSwitch, spacer(), login, settings])
        for b in [details, login, settings] { b.controlSize = .small }
        let divider = NSBox(); divider.boxType = .separator
        logScroll.hasVerticalScroller = true; logScroll.borderType = .bezelBorder
        output.isEditable = false; output.isSelectable = true
        output.font = .monospacedSystemFont(ofSize: 12, weight: .regular)
        output.textContainerInset = NSSize(width: 8, height: 7)
        output.autoresizingMask = [.width]; logScroll.documentView = output
        logScroll.isHidden = true
        let rows: [NSView] = [heading, box, status, actions, divider, utilities, logScroll]
        let page = NSStackView(views: rows); page.orientation = .vertical; page.alignment = .leading; page.spacing = 11
        view.addSubview(page); page.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            page.topAnchor.constraint(equalTo: view.topAnchor, constant: 20),
            page.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 24),
            page.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -24),
            page.bottomAnchor.constraint(lessThanOrEqualTo: view.bottomAnchor, constant: -12),
            box.heightAnchor.constraint(equalToConstant: 90)
        ])
        for row in rows { row.widthAnchor.constraint(equalTo: page.widthAnchor).isActive = true }
        let logHeight = logScroll.heightAnchor.constraint(equalToConstant: 144)
        logHeight.priority = .defaultHigh; logHeight.isActive = true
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
            DispatchQueue.main.async { self.openSettings() }
        } else {
            loadCatalog()
        }
    }

    var autoEnabled: Bool {
        guard FileManager.default.fileExists(atPath: autoSetting.path) else { return true }
        guard let data = try? Data(contentsOf: autoSetting) else { return false }
        return (try? JSONDecoder().decode(Bool.self, from: data)) == true
    }
    @objc func toggleAuto() {
        do {
            try FileManager.default.createDirectory(at: autoSetting.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONEncoder().encode(autoSwitch.state == .on).write(to: autoSetting, options: .atomic)
            if live != nil && !autoBusy { phase.stringValue = "会话运行中" }
            status.stringValue = autoSwitch.state == .on ? "自动检测已开启，验证备用节点会使用少量模型额度。" : "自动切换已关闭。"
        } catch {
            autoSwitch.state = autoEnabled ? .on : .off
            status.stringValue = "无法保存自动切换设置。"
        }
        note(status.stringValue)
    }
    func startWatcher(_ session: LiveSession) {
        guard watcher == nil else { return }
        let p = newProcess(["watch", session.id]); let pipe = Pipe(); p.standardOutput = pipe
        do { try p.run() } catch { note("无法启动自动检测，请重新打开启动器。"); return }
        watcher = p
        readUpdates(p, pipe) { [weak self] _ in
            guard let self = self, self.watcher === p else { return }
            self.watcher = nil; self.autoBusy = false
            self.controls(self.live == nil && self.process == nil)
            if p.terminationStatus != 0 && self.live?.id == session.id {
                self.note("自动检测已结束，可重新打开启动器。")
            }
        } receive: { [weak self] u in
            guard let self = self, self.live?.id == session.id else { return }
            if u.kind == "autoStart" { self.autoBusy = true; self.phase.stringValue = "验证备用节点" }
            if u.kind == "autoEnd" { self.autoBusy = false; self.phase.stringValue = "会话运行中" }
            if u.kind == "monitorPaused" { self.phase.stringValue = "自动切换已暂停" }
            if let node = u.node { self.live?.node = node; self.nodes.selectItem(at: 0) }
            if !u.message.isEmpty { self.note(u.message); self.status.stringValue = u.message }
            self.controls(false)
        }
    }
    @objc func toggleDetails() {
        let opening = logScroll.isHidden
        logScroll.isHidden = !opening
        details.title = opening ? "收起诊断记录" : "显示诊断记录"
        let delta: CGFloat = opening ? 156 : -156
        var f = window.frame; f.origin.y -= delta; f.size.height += delta
        window.contentMinSize.height = opening ? 446 : 290
        window.setFrame(f, display: true, animate: false)
    }
    @objc func openSettings() {
        timer?.invalidate(); timer = nil; wantsAutoStart = false
        setup.present(from: window) { [weak self] in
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
                    self.fail(missingPython ? "需要 Python 3.9 或更新版本。请点「环境设置…」查看安装入口。" : "请点「环境设置…」检查本机依赖，并在 Clash Verge 中导入订阅。")
                    return
                }
                self.catalog = v; self.phase.stringValue = "待启动"; self.phase.textColor = .secondaryLabelColor; self.profiles.removeAllItems()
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
                self.controls(self.process == nil)
                let selected = self.profiles.selectedItem?.representedObject as? String ?? ""
                let countdown = autoStart && self.wantsAutoStart && v.autoVerify && v.success[selected] != nil
                self.status.stringValue = countdown ? "5 秒后自动验证，将使用少量模型额度。首次登录可点「直接启动 / 首次登录」。" : "自动验证会使用少量模型额度。首次使用可直接启动，在 Antigravity 中登录。"
                self.note("自动选节点每轮最多试 8 个，最多做 3 次 CLI 验证，模型测试会使用少量额度。")
                if countdown { self.cancel.isHidden = false; self.timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in self?.begin() } }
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
            status.stringValue = "当前使用 " + session.node + "。切换前会验证模型并使用少量额度。"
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
        login.isHidden = inSession; refresh.isHidden = inSession; cancel.isHidden = inSession || enabled && timer == nil
        let selected = nodes.selectedItem?.representedObject as? String
        switchButton.isEnabled = inSession && !autoBusy && switchProcess == nil && selected != live?.node && live?.nodes.contains(where: { $0 != live?.node }) == true
        profiles.isEnabled = enabled; nodes.isEnabled = enabled || (inSession && switchProcess == nil)
        start.isEnabled = enabled && catalog != nil
        direct.isEnabled = start.isEnabled
        login.isEnabled = enabled; refresh.isEnabled = enabled; cancel.isEnabled = !attached
    }
    func enterLive(_ session: LiveSession) {
        phase.stringValue = "会话运行中"; phase.textColor = .systemTeal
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
        let message = "当前使用 " + session.node + "。切换前会验证模型并使用少量额度。"
        status.stringValue = message; note(message); controls(false)
        startWatcher(session)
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
    func fail(_ message: String) { phase.stringValue = "需处理"; phase.textColor = .systemOrange; status.stringValue = message; note(message); controls(true) }
    @objc func begin() { launch(verify: true) }
    @objc func beginDirect() { launch(verify: false) }
    func launch(verify: Bool) {
        timer?.invalidate(); timer = nil
        guard process == nil, let profile = profiles.selectedItem?.representedObject as? String else { return }
        let node = nodes.selectedItem?.representedObject as? String ?? ""
        phase.stringValue = verify ? "正在验证" : "正在启动"; phase.textColor = .controlAccentColor
        output.string = ""; attached = false; finalEvent = false; controls(false)
        status.stringValue = verify ? "正在验证代理…" : "正在通过所选节点启动…"
        let prior = (try? JSONEncoder().encode(triedNodes)).flatMap { String(data: $0, encoding: .utf8) } ?? "[]"
        let args = verify ? ["start", profile, node, prior] : ["direct", profile, node]
        let p = newProcess(args); let pipe = Pipe(); p.standardOutput = pipe; process = p
        do { try p.run() } catch { process = nil; fail("检测进程未能启动。"); return }
        readUpdates(p, pipe) { [weak self] _ in
            guard let self = self else { return }
            if self.watcher?.isRunning == true { self.watcher?.terminate() }
            self.watcher = nil; self.autoBusy = false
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
        case "retry": phase.stringValue = "可继续尝试"; triedNodes = u.tried ?? []; finalEvent = true
        case "error": phase.stringValue = "需处理"; phase.textColor = .systemOrange; triedNodes = []; finalEvent = true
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
        if watcher?.isRunning == true { watcher?.terminate() }
        return .terminateNow
    }
}

// The Git installer shares the same app identity and signature checks as the launcher.
if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--install-from-git" {
    do {
        let target = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
        let installed = try Setup(home: target).install()
        print("启动器已安装在 " + (installed.path as NSString).abbreviatingWithTildeInPath)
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
