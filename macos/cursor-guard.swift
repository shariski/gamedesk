// Workaround for Deskflow #10225: the Dock can reveal the server's cursor even
// while clicks are routed to the client. Transparent panels supply a blank cursor.
// No keyboard hooks, mouse warps, input redirection, or clipboard access.
import AppKit
import Darwin

private let notification = Notification.Name("local.gamedesk.cursor-owner")
private let configDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/gamedesk")
private let statusURL = configDir.appendingPathComponent("cursor-guard-state.json")
private let eventsURL = configDir.appendingPathComponent("cursor-guard-events.jsonl")

// AppKit normally changes only the calling application's cursor. This helper is
// intentionally never foreground, so opt this connection into background cursor
// control. The property affects our connection only; it does not change focus.
private final class BackgroundCursor {
    typealias Connection = @convention(c) () -> Int32
    typealias SetProperty = @convention(c) (Int32, Int32, CFString, CFTypeRef) -> Int32
    typealias CopyProperty = @convention(c) (Int32, Int32, CFString, UnsafeMutablePointer<Unmanaged<CFTypeRef>?>) -> Int32
    private let connection: Int32
    private let setter: SetProperty
    private let getter: CopyProperty
    private let key = "SetsCursorInBackground" as CFString
    private(set) var lastError: Int32 = 0

    init?() {
        guard let library = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_LAZY),
              let main = dlsym(library, "CGSMainConnectionID"),
              let set = dlsym(library, "CGSSetConnectionProperty"),
              let copy = dlsym(library, "CGSCopyConnectionProperty") else { return nil }
        connection = unsafeBitCast(main, to: Connection.self)()
        setter = unsafeBitCast(set, to: SetProperty.self)
        getter = unsafeBitCast(copy, to: CopyProperty.self)
    }
    var enabled: Bool {
        var result: Unmanaged<CFTypeRef>?
        guard getter(connection, connection, key, &result) == 0 else { return false }
        return (result?.takeRetainedValue() as? NSNumber)?.boolValue ?? false
    }
    @discardableResult func setEnabled(_ enabled: Bool) -> Bool {
        lastError = setter(connection, connection, key, enabled ? kCFBooleanTrue : kCFBooleanFalse)
        return lastError == 0 && self.enabled == enabled
    }
}

private func blank(_ cursor: NSCursor?) -> Bool? {
    guard let data = cursor?.image.tiffRepresentation,
          let image = NSBitmapImageRep(data: data), image.pixelsWide > 0, image.pixelsHigh > 0 else { return nil }
    guard image.hasAlpha else { return false }
    for y in 0..<image.pixelsHigh {
        for x in 0..<image.pixelsWide {
            if (image.colorAt(x: x, y: y)?.alphaComponent ?? 1) > 0 { return false }
        }
    }
    return true
}

@_silgen_name("proc_pidinfo")
private func processInfo(_ pid: Int32, _ flavor: Int32, _ argument: UInt64,
                         _ buffer: UnsafeMutableRawPointer, _ length: Int32) -> Int32

private func startedAt(_ pid: Int32) -> Double {
    // PROC_PIDTBSDINFO's proc_bsdinfo contains start timeval at offsets 120/128.
    let bytes = UnsafeMutableRawPointer.allocate(byteCount: 136, alignment: 8)
    defer { bytes.deallocate() }
    guard processInfo(pid, 3, 0, bytes, 136) == 136 else { return 0 }
    return Double(bytes.load(fromByteOffset: 120, as: UInt64.self))
        + Double(bytes.load(fromByteOffset: 128, as: UInt64.self)) / 1_000_000
}

private func live(_ pid: Int32) -> Bool { pid > 0 && kill(pid, 0) == 0 }

private func deskflowPID() -> Int32 {
    let task = Process()
    let output = Pipe()
    task.executableURL = URL(fileURLWithPath: "/usr/bin/pgrep")
    task.arguments = ["-U", String(getuid()), "-x", "deskflow-core"]
    task.standardOutput = output
    task.standardError = FileHandle.nullDevice
    do { try task.run() } catch { return 0 }
    let data = output.fileHandleForReading.readDataToEndOfFile()
    task.waitUntilExit()
    return String(data: data, encoding: .utf8)?.split(separator: "\n").compactMap { Int32($0) }.first ?? 0
}

private struct Ownership {
    var remote = false
    var core: Int32 = 0
    var lastSequence = 0.0
    mutating func update(remote requested: Bool, core pid: Int32, sequence: Double,
                         alive: (Int32) -> Bool = live) -> Bool {
        guard sequence >= lastSequence else { return false }
        lastSequence = sequence
        remote = requested && alive(pid)
        core = remote ? pid : 0
        return true
    }
    mutating func recover(alive: (Int32) -> Bool = live) -> Bool {
        guard remote && !alive(core) else { return false }
        remote = false; core = 0
        return true
    }
}

private final class BlankView: NSView {
    static let cursor: NSCursor = {
        // Use actual transparent pixel data, not an image without representations.
        let pixels = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 16, pixelsHigh: 16,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 64, bitsPerPixel: 32)!
        memset(pixels.bitmapData!, 0, pixels.bytesPerRow * pixels.pixelsHigh)
        let image = NSImage(size: NSSize(width: 16, height: 16))
        image.addRepresentation(pixels)
        return NSCursor(image: image, hotSpot: .zero)
    }()
    override func resetCursorRects() {
        super.resetCursorRects()
        addCursorRect(bounds, cursor: Self.cursor)
    }
    override func updateTrackingAreas() {
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: bounds,
            options: [.activeAlways, .mouseMoved, .mouseEnteredAndExited, .cursorUpdate, .inVisibleRect],
            owner: self, userInfo: nil))
        super.updateTrackingAreas()
    }
    override func cursorUpdate(with event: NSEvent) { Self.cursor.set() }
    override func mouseEntered(with event: NSEvent) { Self.cursor.set() }
    override func mouseMoved(with event: NSEvent) { Self.cursor.set() }
}

private final class Shield: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

private final class CursorGuard: NSObject, NSApplicationDelegate {
    private var ownership = Ownership()
    private var panels: [Shield] = []
    private var observer: NSObjectProtocol?
    private var screenObserver: NSObjectProtocol?
    private var timer: Timer?
    private var spaceObserver: NSObjectProtocol?
    private var activationObserver: NSObjectProtocol?
    private var backgroundCursor: BackgroundCursor?
    private var lastSystemBlank: Bool?
    private var reassertions = 0
    private var ticks = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        backgroundCursor = BackgroundCursor()
        observer = DistributedNotificationCenter.default().addObserver(
            forName: Swift.type(of: self).ownerNotification, object: nil, queue: .main
        ) { [weak self] event in
            guard let self, let values = event.userInfo,
                  let remote = values["remote"] as? Bool,
                  let core = values["core"] as? NSNumber,
                  let sequence = values["sequence"] as? Double else { return }
            if self.ownership.update(remote: remote, core: core.int32Value, sequence: sequence) {
                self.render(reason: remote ? "client" : "mac")
            }
        }
        screenObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
        ) { [weak self] _ in if self?.ownership.remote == true { self?.render(reason: "screens_changed") } }
        spaceObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.activeSpaceDidChangeNotification, object: nil, queue: .main
        ) { [weak self] _ in if self?.ownership.remote == true { self?.render(reason: "space_changed") } }
        activationObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] _ in
            if self?.ownership.remote == true { BlankView.cursor.set(); self?.verify(reason: "foreground_changed") }
        }
        timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            guard let self else { return }
            if self.ownership.recover() { self.render(reason: "core_exited") }
            if self.ownership.remote { BlankView.cursor.set() }
            self.ticks += 1
            if self.ownership.remote && self.ticks % 4 == 0 { self.verify(reason: "sample") }
        }
        save()
        record("started")
    }
    static var ownerNotification: Notification.Name { notification }

    private func render(reason: String) {
        panels.forEach { $0.orderOut(nil) }
        panels.removeAll()
        if ownership.remote {
            let configured = backgroundCursor?.setEnabled(true) == true
            if !configured { record("background_cursor_failed") }
            for screen in NSScreen.screens {
                let panel = Shield(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel],
                                   backing: .buffered, defer: false)
                panel.isReleasedWhenClosed = false
                panel.isOpaque = false
                panel.backgroundColor = .clear
                panel.hasShadow = false
                panel.hidesOnDeactivate = false
                panel.ignoresMouseEvents = false
                panel.level = .screenSaver
                panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
                panel.contentView = BlankView(frame: NSRect(origin: .zero, size: screen.frame.size))
                panel.orderFrontRegardless()
                panels.append(panel)
            }
            BlankView.cursor.set()
        } else {
            // Restore the system image before relinquishing background control.
            NSCursor.arrow.set()
            backgroundCursor?.setEnabled(false)
            lastSystemBlank = nil
        }
        save()
        record(reason)
        if ownership.remote {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in
                if self?.ownership.remote == true { self?.verify(reason: "after_render") }
            }
        }
    }
    private func verify(reason: String) {
        let actual = blank(NSCursor.currentSystem)
        if actual == false { BlankView.cursor.set(); reassertions += 1 }
        if actual != lastSystemBlank || (actual == false && reason != "sample") {
            lastSystemBlank = actual
            save()
            record(actual == false ? "system_cursor_override_" + reason : "system_cursor_verified_" + reason)
        } else if actual == false {
            save()
        }
    }
    private func save() {
        let value: [String: Any] = ["pid": getpid(), "remote": ownership.remote,
                                  "core_pid": ownership.core, "shields": panels.count,
                                  "last_event": ownership.lastSequence, "version": 2,
                                  "background_cursor": backgroundCursor?.enabled ?? false,
                                  "background_error": backgroundCursor?.lastError ?? -1,
                                  "system_cursor_blank": lastSystemBlank.map { $0 as Any } ?? NSNull(),
                                  "cursor_reassertions": reassertions]
        if let data = try? JSONSerialization.data(withJSONObject: value) {
            try? data.write(to: statusURL, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: statusURL.path)
        }
    }
    private func record(_ event: String) {
        let value: [String: Any] = ["time": Date().timeIntervalSince1970, "event": event,
            "remote": ownership.remote, "core_pid": ownership.core, "shields": panels.count,
            "background_cursor": backgroundCursor?.enabled ?? false,
            "system_cursor_blank": lastSystemBlank.map { $0 as Any } ?? NSNull(),
            "foreground_app": NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "unknown"]
        guard var data = try? JSONSerialization.data(withJSONObject: value) else { return }
        data.append(10)
        if let size = try? eventsURL.resourceValues(forKeys: [.fileSizeKey]).fileSize, size > 512_000 {
            let previous = eventsURL.appendingPathExtension("1")
            try? FileManager.default.removeItem(at: previous)
            try? FileManager.default.moveItem(at: eventsURL, to: previous)
        }
        if !FileManager.default.fileExists(atPath: eventsURL.path) {
            FileManager.default.createFile(atPath: eventsURL.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        if let stream = try? FileHandle(forWritingTo: eventsURL) {
            defer { try? stream.close() }
            _ = try? stream.seekToEnd()
            try? stream.write(contentsOf: data)
        }
    }
    func applicationWillTerminate(_ notification: Notification) {
        ownership.remote = false
        render(reason: "stopped")
    }
}

let mode = CommandLine.arguments.dropFirst().first ?? "run"
switch mode {
case "client", "mac":
    let core = mode == "client" ? deskflowPID() : 0
    let sequence = startedAt(getpid())
    guard sequence > 0 else { fputs("Cannot read event process start time\n", stderr); exit(1) }
    DistributedNotificationCenter.default().postNotificationName(notification, object: nil,
        userInfo: ["remote": mode == "client", "core": core, "sequence": sequence], deliverImmediately: true)
case "--self-test":
    var state = Ownership()
    precondition(state.update(remote: true, core: 10, sequence: 2, alive: { $0 == 10 }))
    precondition(state.remote)
    precondition(!state.update(remote: false, core: 0, sequence: 1))
    precondition(state.remote, "Older delayed enter event must not override a newer exit")
    precondition(state.update(remote: false, core: 0, sequence: 3) && !state.remote)
    precondition(!state.update(remote: true, core: 10, sequence: 2, alive: { _ in true }))
    precondition(!state.remote, "Delayed exit must not cover a Mac that was entered later")
    precondition(state.update(remote: true, core: 0, sequence: 4) && !state.remote)
    precondition(state.update(remote: true, core: 10, sequence: 5, alive: { _ in true }))
    precondition(state.recover(alive: { _ in false }) && !state.remote)
    precondition(startedAt(getpid()) > 0)
    _ = NSApplication.shared.setActivationPolicy(.prohibited)
    precondition(blank(BlankView.cursor) == true, "Blank cursor must contain transparent pixels")
    precondition(blank(NSCursor.arrow) == false, "A normal system cursor must not pass the blank-image check")
    guard let background = BackgroundCursor(), background.setEnabled(true), background.enabled,
          background.setEnabled(false), !background.enabled else {
        fputs("Background cursor control is unavailable; installation must not continue\n", stderr)
        exit(1)
    }
    print("PASS: transition ordering, recovery, timestamps, transparent pixels, and WindowServer background-property readback")
case "run":
    try FileManager.default.createDirectory(at: configDir, withIntermediateDirectories: true)
    let lockPath = configDir.appendingPathComponent("cursor-guard.lock").path
    let lock = open(lockPath, O_CREAT | O_RDWR, 0o600)
    guard lock >= 0 && flock(lock, LOCK_EX | LOCK_NB) == 0 else { exit(0) }
    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    let guardApp = CursorGuard()
    app.delegate = guardApp
    withExtendedLifetime(guardApp) { app.run() }
default:
    fputs("Use run, client, mac, or --self-test\n", stderr)
    exit(1)
}
