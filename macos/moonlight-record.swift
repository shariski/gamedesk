// Record a Mac game window and its audio. Legacy Moonlight mode is preserved.
import Foundation
import ScreenCaptureKit
import AVFoundation
import CoreGraphics
import CoreVideo
import AppKit

func captureFrameInterval(fps: Int, displayRefreshRates: [Double], followsDisplay: Bool) -> CMTime {
    // A second 1/fps throttle can interact with presentation jitter. On displays
    // already at or below our target, accept their updates at native cadence.
    // Never uncap an unknown, faster, or mixed-refresh source.
    if followsDisplay && !displayRefreshRates.isEmpty && displayRefreshRates.allSatisfy({
        $0.isFinite && $0 > 0 && $0 <= Double(fps) + 0.01
    }) {
        return .zero
    }
    return CMTime(value: 1, timescale: CMTimeScale(fps))
}

func captureErrorDescription(_ error: Error) -> String {
    let native = error as NSError
    let message = captureStopReason(error) == "low_storage"
        ? "macOS stopped recording because of insufficient storage"
        : native.localizedDescription
    var description = "\(message) [\(native.domain): \(native.code)]"
    if let underlying = native.userInfo[NSUnderlyingErrorKey] as? NSError {
        description += " · \(underlying.localizedDescription) [\(underlying.domain): \(underlying.code)]"
    }
    return description
}

func captureStopReason(_ error: Error) -> String {
    let native = error as NSError
    guard native.domain == "com.apple.ScreenCaptureKit.SCStreamErrorDomain" else { return "capture_error" }
    switch native.code {
    case -3822: return "low_storage"
    case -3817: return "user_stopped"
    case -3801, -3803: return "permission_denied"
    case -3821: return "system_stopped"
    default: return "capture_error"
    }
}

@available(macOS 15.0, *)
final class RecordingDelegate: NSObject, SCRecordingOutputDelegate, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let countFrames: Bool
    private let lock = NSLock()
    private var started = false
    private var startedAt: Double?
    private var finished = false
    private var failure: NSError?
    private var videoFrames = 0
    init(countFrames: Bool) {
        self.countFrames = countFrames
        super.init()
    }
    func stream(_ stream: SCStream, didOutputSampleBuffer buffer: CMSampleBuffer, of type: SCStreamOutputType) {
        if countFrames && type == .screen && buffer.isValid && CMSampleBufferGetImageBuffer(buffer) != nil {
            lock.withLock { videoFrames += 1 }
        }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        lock.withLock { failure = error as NSError }
    }
    func frameCount() -> Int { lock.withLock { videoFrames } }
    func recordingStartedAt() -> Double? { lock.withLock { startedAt } }
    func recordingOutputDidStartRecording(_ output: SCRecordingOutput) {
        lock.withLock {
            started = true
            startedAt = Date().timeIntervalSince1970
        }
    }
    func recordingOutputDidFinishRecording(_ output: SCRecordingOutput) {
        lock.withLock { finished = true }
    }
    func recordingOutput(_ output: SCRecordingOutput, didFailWithError error: Error) {
        lock.withLock { failure = error as NSError }
    }
    func status() -> (Bool, Bool, NSError?) { lock.withLock { (started, finished, failure) } }
}

struct ParsedArguments {
    let positional: [String]
    let flags: [String: String]
}

func parseArguments(_ args: [String]) -> ParsedArguments {
    var positional: [String] = []
    var flags: [String: String] = [:]
    var index = 0
    while index < args.count {
        let value = args[index]
        if value.hasPrefix("--") {
            if index + 1 < args.count && !args[index + 1].hasPrefix("--") {
                flags[value] = args[index + 1]
                index += 2
            } else {
                flags[value] = "true"
                index += 1
            }
        } else {
            positional.append(value)
            index += 1
        }
    }
    return ParsedArguments(positional: positional, flags: flags)
}

func selector(from flags: [String: String]) -> WindowSelector? {
    let bundle = flags["--window-bundle"]
    let owner = flags["--window-owner"]
    let title = flags["--window-title"]
    if bundle == nil && owner == nil && title == nil { return nil }
    return WindowSelector(bundle: bundle, owner: owner, title: title)
}

func windowExists(_ id: CGWindowID) -> Bool {
    guard let windows = CGWindowListCopyWindowInfo([.optionIncludingWindow], id) as? [[String: Any]] else {
        return false
    }
    return windows.contains { ($0[kCGWindowNumber as String] as? Int) == Int(id) }
}

#if !CAPTURE_PACING_TESTS
@main
#endif
struct GameDeskRecorder {
    static func emit(_ object: [String: Any]) {
        var value = object
        value["capture_pid"] = getpid()
        if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]),
           let line = String(data: data, encoding: .utf8) {
            print(line)
            fflush(stdout)
        }
    }
    static func fail(_ message: String) -> NSError {
        NSError(domain: "GameDesk.Recorder", code: 1,
                userInfo: [NSLocalizedDescriptionKey: message])
    }

    @MainActor static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        Task { @MainActor in
            await run()
            app.terminate(nil)
        }
        app.run()
    }

    @MainActor static func run() async {
        do {
            guard #available(macOS 15.0, *) else { throw fail("macOS 15 or later required") }
            let args = Array(CommandLine.arguments.dropFirst())
            if args == ["--request-permission"] {
                NSApplication.shared.setActivationPolicy(.accessory)
                NSRunningApplication.current.activate()
                emit(["granted": CGRequestScreenCaptureAccess()]); return
            }
            if args == ["--front-pid"] {
                emit(["pid": NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0]); return
            }
            if args.count == 2, args[0] == "--restore-focus", let pid = Int32(args[1]) {
                var restored = false
                if NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.moonlight-stream.Moonlight",
                   let previous = NSRunningApplication(processIdentifier: pid), !previous.isTerminated {
                    restored = previous.activate()
                }
                emit(["restored": restored]); return
            }
            let modes = ["--list-all", "--probe", "--observe", "--record"]
            guard let mode = args.first(where: { modes.contains($0) }) else {
                throw fail("Use --list-all, --probe, --observe, or --record")
            }
            var remaining = args
            remaining.remove(at: remaining.firstIndex(of: mode)!)
            let parsed = parseArguments(remaining)
            guard CGPreflightScreenCaptureAccess() else { throw fail("Mac screen capture permission required") }
            if mode == "--list-all" {
                try await MoonlightObserver.listAll(); return
            }
            if mode == "--probe" {
                guard let windowSelector = selector(from: parsed.flags) else {
                    throw fail("--probe requires --window-bundle, --window-owner, or --window-title")
                }
                let seconds = Int(parsed.flags["--seconds"] ?? "3") ?? 3
                try await MoonlightObserver.probe(selector: windowSelector, seconds: seconds); return
            }
            if mode == "--observe" {
                guard let raw = parsed.positional.first, let gamePID = Int(raw) else {
                    throw fail("--observe requires a game PID")
                }
                try await MoonlightObserver.observe(gamePID: gamePID, selector: selector(from: parsed.flags)); return
            }
            guard mode == "--record" else { throw fail("Unknown capture mode") }
            try await record(parsed)
        } catch {
            let native = error as NSError
            emit(["phase": "error", "error": captureErrorDescription(error),
                  "error_domain": native.domain, "error_code": native.code,
                  "reason": captureStopReason(error)])
            exit(1)
        }
    }

    @MainActor static func record(_ parsed: ParsedArguments) async throws {
        guard parsed.positional.count >= 2, let seconds = Int(parsed.positional[1]),
              (1...2700).contains(seconds) else {
            throw fail("Use --record OUTPUT.mp4 SECONDS [STOP_FILE]")
        }
        let output = parsed.positional[0]
        let stopFile = parsed.positional.count > 2 ? parsed.positional[2] : nil
        let parentPID = ProcessInfo.processInfo.environment["GAMEDESK_PARENT_PID"].flatMap(Int32.init)
        let bridgeStop = ProcessInfo.processInfo.environment["GAMEDESK_STOP_FILE"]
        let url = URL(fileURLWithPath: output).standardizedFileURL
        guard url.pathExtension == "mp4", !FileManager.default.fileExists(atPath: url.path) else {
            throw fail("Output must be a new MP4 file")
        }
        guard let fps = Int(parsed.flags["--fps"] ?? "60"), (1...60).contains(fps) else {
            throw fail("--fps must be an integer from 1 to 60")
        }
        let diagnostics = parsed.flags["--diagnostics"] == "true"
        let pacing = parsed.flags["--pacing"] ?? "capped"
        guard ["display", "capped"].contains(pacing) else {
            throw fail("--pacing must be display or capped")
        }
        guard let queueDepth = Int(parsed.flags["--queue-depth"] ?? "3"), (3...8).contains(queueDepth) else {
            throw fail("--queue-depth must be an integer from 3 to 8")
        }
        let pixelFormat = parsed.flags["--pixel-format"] ?? "BGRA"
        guard ["BGRA", "420v"].contains(pixelFormat) else {
            throw fail("--pixel-format must be BGRA or 420v")
        }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
        let window: SCWindow
        let filter: SCContentFilter
        let sourceRect: CGRect?
        let outputWidth: Int
        let outputHeight: Int
        if let windowSelector = selector(from: parsed.flags) {
            guard let selected = selectWindow(content, selector: windowSelector) else {
                throw fail("Game window unavailable")
            }
            window = selected
            outputWidth = Int(parsed.flags["--width"] ?? "1920") ?? 1920
            outputHeight = Int(parsed.flags["--height"] ?? "1080") ?? 1080
            let title = contentTitleHeight(window)
            guard title <= 64 else { throw fail("Unexpected game window aspect ratio") }
            let display = content.displays.max(by: {
                $0.frame.intersection(window.frame).width * $0.frame.intersection(window.frame).height <
                $1.frame.intersection(window.frame).width * $1.frame.intersection(window.frame).height
            })
            if let display, title > 0 || display.frame.contains(window.frame) {
                // Keep a stable display source so we can explicitly stop the stream when the window closes.
                filter = SCContentFilter(display: display, including: [window])
                filter.includeMenuBar = false
                sourceRect = CGRect(x: window.frame.minX - display.frame.minX,
                                    y: window.frame.minY - display.frame.minY,
                                    width: window.frame.width, height: window.frame.height - title)
            } else {
                filter = SCContentFilter(desktopIndependentWindow: window)
                sourceRect = nil
            }
        } else {
            guard let selected = content.windows.first(where: {
                $0.owningApplication?.bundleIdentifier == "com.moonlight-stream.Moonlight" && $0.title == "GameDesk Lenovo Trial"
            }), let display = content.displays.max(by: {
                $0.frame.intersection(selected.frame).width * $0.frame.intersection(selected.frame).height <
                $1.frame.intersection(selected.frame).width * $1.frame.intersection(selected.frame).height
            }) else {
                throw fail("No GameDesk Lenovo Trial streaming window found")
            }
            window = selected
            outputWidth = 1280
            outputHeight = 720
            let title = contentTitleHeight(window)
            guard title <= 64 else { throw fail("Unexpected Moonlight window aspect ratio") }
            filter = SCContentFilter(display: display, including: [window])
            sourceRect = CGRect(x: window.frame.minX - display.frame.minX,
                                y: window.frame.minY - display.frame.minY + title,
                                width: window.frame.width, height: window.frame.height - title)
        }
        let config = SCStreamConfiguration()
        config.width = outputWidth
        config.height = outputHeight
        let refreshRates = content.displays.filter {
            !$0.frame.intersection(window.frame).isEmpty
        }.map { display -> Double in
            let rate = CGDisplayCopyDisplayMode(display.displayID)?.refreshRate ?? 0
            return rate.isFinite ? rate : 0
        }
        config.minimumFrameInterval = captureFrameInterval(fps: fps, displayRefreshRates: refreshRates,
                                                           followsDisplay: pacing == "display")
        // The helper flags allow isolated capture diagnostics without changing
        // game settings or the user's recording profile.
        config.queueDepth = queueDepth
        config.pixelFormat = pixelFormat == "420v" ? kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange : kCVPixelFormatType_32BGRA
        if pixelFormat == "420v" { config.colorMatrix = kCVImageBufferYCbCrMatrix_ITU_R_709_2 }
        config.scalesToFit = true
        config.preservesAspectRatio = true
        config.ignoreShadowsSingleWindow = true
        config.showsCursor = false
        config.capturesAudio = true
        config.captureMicrophone = false
        config.excludesCurrentProcessAudio = true
        config.sampleRate = 48000
        config.channelCount = 2
        if let sourceRect { config.sourceRect = sourceRect }
        let delegate = RecordingDelegate(countFrames: diagnostics)
        let stream = SCStream(filter: filter, configuration: config, delegate: delegate)
        let outputConfig = SCRecordingOutputConfiguration()
        outputConfig.outputURL = url
        outputConfig.videoCodecType = .h264
        outputConfig.outputFileType = .mp4
        // Keep the screen consumer minimal; detailed per-frame accounting is
        // optional. --screen-output is only used for capture diagnostics.
        if parsed.flags["--screen-output"] != "false" {
            try stream.addStreamOutput(delegate, type: .screen,
                                       sampleHandlerQueue: DispatchQueue(label: "GameDesk.Capture"))
        }
        let recordingOutput = SCRecordingOutput(configuration: outputConfig, delegate: delegate)
        try stream.addRecordingOutput(recordingOutput)
        do {
            try await stream.startCapture()
            for _ in 0..<150 {
                let status = delegate.status()
                if let error = status.2 { throw error }
                if status.0 { break }
                try await Task.sleep(nanoseconds: 100_000_000)
            }
            guard delegate.status().0 else { throw fail("Recording did not start within 15 seconds") }
            emit(["phase": "recording", "window_id": window.windowID,
                  "output": url.path, "seconds": seconds, "width": outputWidth, "height": outputHeight,
                  "target_fps": fps, "microphone": false, "queue_depth": config.queueDepth,
                  "started_at": delegate.recordingStartedAt() ?? 0,
                  "pacing": config.minimumFrameInterval == .zero ? "display" : "capped",
                  "capture_interval_seconds": config.minimumFrameInterval.seconds,
                  "display_refresh_rates": refreshRates,
                  "pixel_format": pixelFormat, "frame_diagnostics": diagnostics])
            let deadline = Date().addingTimeInterval(Double(seconds))
            var reason = "duration_limit"
            var lastWindowCheck = Date()
            while Date() < deadline {
                let status = delegate.status()
                if let error = status.2 { throw error }
                if let path = stopFile, FileManager.default.fileExists(atPath: path) { reason = "stop_requested"; break }
                if let path = bridgeStop, FileManager.default.fileExists(atPath: path) { reason = "bridge_stopped"; break }
                if let pid = parentPID, kill(pid, 0) != 0 && errno == ESRCH { reason = "parent_exited"; break }
                if Date().timeIntervalSince(lastWindowCheck) >= 1 {
                    lastWindowCheck = Date()
                    if !windowExists(window.windowID) { reason = "window_closed"; break }
                }
                try await Task.sleep(nanoseconds: 100_000_000)
            }
            try await stream.stopCapture()
            for _ in 0..<150 {
                let status = delegate.status()
                if let error = status.2 { throw error }
                if status.1 { break }
                try await Task.sleep(nanoseconds: 100_000_000)
            }
            guard delegate.status().1 else { throw fail("Recording finalization timed out; file retained") }
            emit(["phase": "finished", "output": url.path,
                  "duration": recordingOutput.recordedDuration.seconds,
                  "screen_callbacks": delegate.frameCount(), "reason": reason,
                  "bytes": (try? FileManager.default.attributesOfItem(atPath: url.path)[.size]) ?? 0])
        } catch {
            try? await stream.stopCapture()
            throw error
        }
    }
}
