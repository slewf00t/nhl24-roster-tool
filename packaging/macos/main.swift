// NHL 24 Roster Editor for macOS: a native window around the local editor.
//
// The editor itself is unchanged: tool/gui/server.py, run by the Python inside this app, serving http://127.0.0.1:8765.
// This file starts it, shows its page in a WKWebView, and gives the page what a browser would: file dialogs, downloads,
// confirm() boxes and links. The server holds a pipe from this process and exits when it closes, so it never outlives the app.
import Cocoa
import WebKit

let port = 8765
let editorURL = URL(string: "http://127.0.0.1:\(port)/")!
let projectURL = URL(string: "https://github.com/hilals/nhl24-roster-tool")!
let appName = "NHL 24 Roster Editor"
// CI only: load the page, write its picture and a JSON report into this folder, then quit.
let selfTestDir = ProcessInfo.processInfo.environment["NHL24_SELFTEST"]

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private var window: NSWindow!
    private var web: WKWebView!
    private let server = Process()
    private let lifeline = Pipe()
    private var ready = false
    private var quitting = false
    private var downloads: [ObjectIdentifier: URL] = [:]

    private let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    private let logFile = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Logs/\(appName).log")

    // MARK: start and stop

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        buildWindow()
        do { try startServer() } catch { return fail("The editor could not start: \(error.localizedDescription)") }
        waitForServer(until: Date().addingTimeInterval(60))
    }

    private func startServer() throws {
        let res = Bundle.main.resourceURL!
        server.executableURL = res.appendingPathComponent("python/bin/python3")
        server.arguments = [res.appendingPathComponent("launch.py").path, "--no-browser", "--exit-with-parent"]
        var env = ProcessInfo.processInfo.environment
        env["XDG_DATA_HOME"] = support.path             // launch.py keeps the app's working copy and settings here
        env["PYTHONDONTWRITEBYTECODE"] = "1"            // a .pyc written into the bundle would break its signature
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        env["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"      // macOS' own certificate list
        for k in ["PYTHONHOME", "PYTHONPATH"] { env.removeValue(forKey: k) }
        server.environment = env
        server.standardInput = lifeline
        try FileManager.default.createDirectory(at: logFile.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: logFile.path, contents: nil)
        let log = try FileHandle(forWritingTo: logFile)
        server.standardOutput = log
        server.standardError = log
        server.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.serverEnded() } }
        try server.run()
    }

    private func waitForServer(until deadline: Date) {
        guard server.isRunning else { return }           // serverEnded() reports it
        get("api/meta", timeout: 5) { [weak self] json in
            guard let self = self, self.server.isRunning else { return }
            if json != nil {
                self.ready = true
                self.web.load(URLRequest(url: editorURL))
            } else if Date() > deadline {
                self.fail("The editor did not answer in time.")
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { self.waitForServer(until: deadline) }
            }
        }
    }

    private func serverEnded() {
        if quitting { return }
        let log = (try? String(contentsOf: logFile, encoding: .utf8)) ?? ""
        if log.contains("already in use") {
            fail("Another copy of the roster editor is already running (port \(port) is in use). Quit it, then open this app again.")
        } else {
            fail(ready ? "The editor stopped unexpectedly. Edits that were not saved are lost; your roster files are as you last saved them."
                       : "The editor could not start.")
        }
    }

    private func fail(_ text: String) {
        if quitting { return }
        quitting = true
        if selfTestDir != nil { FileHandle.standardError.write(Data((text + "\n").utf8)); exit(1) }
        let a = NSAlert()
        a.alertStyle = .critical
        a.messageText = text
        a.informativeText = "Details are in \(logFile.path)"
        a.addButton(withTitle: "Quit")
        a.addButton(withTitle: "Show Log")
        if a.runModal() == .alertSecondButtonReturn { NSWorkspace.shared.activateFileViewerSelecting([logFile]) }
        stopServer()
        exit(1)
    }

    private func stopServer() { try? lifeline.fileHandleForWriting.close() }

    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        guard ready, server.isRunning else { quitting = true; return .terminateNow }
        get("api/status", timeout: 3) { [weak self] json in
            guard let self = self else { return }
            var text: String?
            if let j = json {
                if (j["edited"] as? Int ?? 0) > 0 || (j["pending"] as? Int ?? 0) > 0 { text = "The open roster has changes you have not saved." }
            } else { text = "The editor is still busy." }
            var quit = true
            if let t = text {
                let a = NSAlert()
                a.messageText = t
                a.informativeText = "If you quit now, unsaved changes are lost."
                a.addButton(withTitle: "Cancel")
                a.addButton(withTitle: "Quit Anyway")
                quit = a.runModal() == .alertSecondButtonReturn
            }
            self.quitting = quit
            app.reply(toApplicationShouldTerminate: quit)
        }
        return .terminateLater
    }

    func applicationWillTerminate(_ note: Notification) { stopServer() }

    func windowShouldClose(_ sender: NSWindow) -> Bool { NSApp.terminate(nil); return false }

    private func get(_ path: String, timeout: TimeInterval, _ done: @escaping ([String: Any]?) -> Void) {
        var req = URLRequest(url: editorURL.appendingPathComponent(path))
        req.timeoutInterval = timeout
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            var json: [String: Any]?
            if (resp as? HTTPURLResponse)?.statusCode == 200, let d = data { json = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] }
            // .common modes: this must also run while AppKit waits for the reply to applicationShouldTerminate
            RunLoop.main.perform(inModes: [.common, .modalPanel]) { done(json) }
            CFRunLoopWakeUp(CFRunLoopGetMain())
        }.resume()
    }

    // MARK: window and menus

    private func buildWindow() {
        web = WKWebView(frame: .zero, configuration: WKWebViewConfiguration())
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1360, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = appName
        window.minSize = NSSize(width: 800, height: 500)
        window.contentView = web
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("main")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func buildMenu() {
        let main = NSMenu()
        func menu(_ title: String, _ items: [NSMenuItem]) -> NSMenu {
            let m = NSMenu(title: title)
            items.forEach(m.addItem)
            let top = NSMenuItem()
            top.submenu = m
            main.addItem(top)
            return m
        }
        func item(_ title: String, _ sel: Selector, _ key: String = "", _ mods: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: sel, keyEquivalent: key)
            i.keyEquivalentModifierMask = mods
            return i
        }
        _ = menu(appName, [
            item("About \(appName)", #selector(about)), .separator(),
            item("Hide \(appName)", #selector(NSApplication.hide(_:)), "h"),
            item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option]),
            item("Show All", #selector(NSApplication.unhideAllApplications(_:))), .separator(),
            item("Quit \(appName)", #selector(NSApplication.terminate(_:)), "q")])
        _ = menu("Edit", [
            item("Undo", Selector(("undo:")), "z"), item("Redo", Selector(("redo:")), "z", [.command, .shift]), .separator(),
            item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a")])
        _ = menu("View", [
            item("Reload Page", #selector(reloadPage), "r"), .separator(),
            item("Actual Size", #selector(zoomReset), "0"), item("Zoom In", #selector(zoomIn), "+"), item("Zoom Out", #selector(zoomOut), "-"), .separator(),
            item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control])])
        NSApp.windowsMenu = menu("Window", [
            item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"), item("Zoom", #selector(NSWindow.performZoom(_:)))])
        NSApp.helpMenu = menu("Help", [
            item("Project Page on GitHub", #selector(openProject)), item("Show Settings Folder", #selector(showSettings)), item("Show Log", #selector(showLog))])
        NSApp.mainMenu = main
    }

    @objc private func about() {
        let credits = NSAttributedString(string: "Roster editor by hilals\ngithub.com/hilals/nhl24-roster-tool\n\nAn independent fan project, not affiliated with EA, the NHL or the NHLPA.",
                                         attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.labelColor])
        NSApp.orderFrontStandardAboutPanel(options: [.credits: credits])
    }
    @objc private func reloadPage() { if ready { web.load(URLRequest(url: editorURL)) } }
    @objc private func zoomIn() { web.pageZoom = min(3, web.pageZoom * 1.1) }
    @objc private func zoomOut() { web.pageZoom = max(0.5, web.pageZoom / 1.1) }
    @objc private func zoomReset() { web.pageZoom = 1 }
    @objc private func openProject() { NSWorkspace.shared.open(projectURL) }
    @objc private func showSettings() { NSWorkspace.shared.open(support.appendingPathComponent("nhl24-roster-editor/app")) }
    @objc private func showLog() { NSWorkspace.shared.activateFileViewerSelecting([logFile]) }

    // MARK: links and downloads

    private func isEditor(_ url: URL) -> Bool { url.scheme == "http" && url.host == "127.0.0.1" && url.port == port }

    func webView(_ w: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if action.shouldPerformDownload { return decisionHandler(.download) }
        if isEditor(url) || url.scheme == "blob" || url.scheme == "about" { return decisionHandler(.allow) }
        if ["http", "https"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }      // web links open in the default browser
        decisionHandler(.cancel)
    }

    func webView(_ w: WKWebView, decidePolicyFor r: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (r.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        decisionHandler(disposition.hasPrefix("attachment") || !r.canShowMIMEType ? .download : .allow)
    }

    func webView(_ w: WKWebView, navigationAction: WKNavigationAction, didBecome d: WKDownload) { d.delegate = self }
    func webView(_ w: WKWebView, navigationResponse: WKNavigationResponse, didBecome d: WKDownload) { d.delegate = self }

    func download(_ d: WKDownload, decideDestinationUsing r: URLResponse, suggestedFilename name: String, completionHandler: @escaping (URL?) -> Void) {
        if let dir = selfTestDir {
            let url = URL(fileURLWithPath: dir).appendingPathComponent(name)
            downloads[ObjectIdentifier(d)] = url
            return completionHandler(url)
        }
        let p = NSSavePanel()
        p.nameFieldStringValue = name
        p.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        p.beginSheetModal(for: window) { [weak self] answer in
            guard answer == .OK, let url = p.url else { return completionHandler(nil) }
            try? FileManager.default.removeItem(at: url)       // the panel already asked about replacing; WebKit refuses an existing file
            self?.downloads[ObjectIdentifier(d)] = url
            completionHandler(url)
        }
    }

    func downloadDidFinish(_ d: WKDownload) {
        guard let url = downloads.removeValue(forKey: ObjectIdentifier(d)) else { return }
        if selfTestDir == nil { NSWorkspace.shared.activateFileViewerSelecting([url]) }
    }

    func download(_ d: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloads.removeValue(forKey: ObjectIdentifier(d))
        if (error as NSError).code == NSURLErrorCancelled { return }
        let a = NSAlert()
        a.messageText = "The file could not be saved."
        a.informativeText = error.localizedDescription
        a.beginSheetModal(for: window)
    }

    // MARK: what a browser gives a page

    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = m
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let parts = m.components(separatedBy: "\n\n")
        let a = NSAlert()
        a.messageText = parts[0]
        a.informativeText = parts.dropFirst().joined(separator: "\n\n")
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ w: WKWebView, runOpenPanelWith o: WKOpenPanelParameters, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let p = NSOpenPanel()
        p.allowsMultipleSelection = o.allowsMultipleSelection
        p.canChooseDirectories = o.allowsDirectories
        p.beginSheetModal(for: window) { completionHandler($0 == .OK ? p.urls : nil) }
    }

    func webViewWebContentProcessDidTerminate(_ w: WKWebView) { reloadPage() }      // edits live in the server, so a reload keeps them

    // MARK: self-test

    func webView(_ w: WKWebView, didFinish nav: WKNavigation!) {
        guard let dir = selfTestDir else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
            let js = """
            const v=await fetch('/api/meta').then(r=>r.json());
            const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['blob ok'],{type:'text/plain'}));a.download='blob.txt';document.body.appendChild(a);a.click();a.remove();
            await new Promise(r=>setTimeout(r,1500));
            const b=document.createElement('a');b.href='/api/diagnostics';b.click();
            await new Promise(r=>setTimeout(r,2500));
            return JSON.stringify({title:document.title,version:v.version,setup:!!document.querySelector('#setupTitle')&&document.querySelector('#setupTitle').textContent});
            """
            w.callAsyncJavaScript(js, arguments: [:], in: nil, in: .page) { result in
                guard case .success(let v) = result, let s = v as? String else { return self.fail("self-test script failed: \(result)") }
                try? s.write(toFile: dir + "/report.json", atomically: true, encoding: .utf8)
                w.takeSnapshot(with: nil) { img, _ in
                    if let t = img?.tiffRepresentation, let png = NSBitmapImageRep(data: t)?.representation(using: .png, properties: [:]) {
                        try? png.write(to: URL(fileURLWithPath: dir + "/window.png"))
                    }
                    NSApp.terminate(nil)
                }
            }
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
