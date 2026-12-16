// UI observations and window discovery on the Mac; no Windows screenshots or files.
import AppKit
import Foundation
import ScreenCaptureKit
import CoreGraphics
import CoreMedia
import CoreVideo

struct WindowSelector {
    var bundle: String?
    var owner: String?
    var title: String?
    var minWidth: CGFloat = 640
    var minHeight: CGFloat = 360

    var isEmpty: Bool { bundle == nil && owner == nil && title == nil }
}

func windowMatches(_ window: SCWindow, selector: WindowSelector) -> Bool {
    guard !selector.isEmpty else { return false }
    if let bundle = selector.bundle, window.owningApplication?.bundleIdentifier != bundle { return false }
    if let owner = selector.owner,
       !(window.owningApplication?.applicationName.localizedCaseInsensitiveContains(owner) ?? false) { return false }
    if let title = selector.title,
       !((window.title ?? "").localizedCaseInsensitiveContains(title)) { return false }
    return window.frame.width >= selector.minWidth && window.frame.height >= selector.minHeight
}

func selectWindow(_ content: SCShareableContent, selector: WindowSelector) -> SCWindow? {
    content.windows
        .filter { windowMatches($0, selector: selector) }
        .max { $0.frame.width * $0.frame.height < $1.frame.width * $1.frame.height }
}

func contentTitleHeight(_ window: SCWindow) -> CGFloat {
    max(0, window.frame.height - window.frame.width * 9 / 16)
}

func windowJSON(_ window: SCWindow) -> [String: Any] {
    ["id": window.windowID,
     "owner": window.owningApplication?.applicationName ?? "",
     "bundle": window.owningApplication?.bundleIdentifier ?? "",
     "title": window.title ?? "",
     "pid": window.owningApplication?.processID ?? 0,
     "width": window.frame.width,
     "height": window.frame.height,
     "layer": window.windowLayer]
}

final class FrameOutput: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var latest: Data?
    private var failure: String?
    private var sequence = 0
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        lock.withLock { failure = error.localizedDescription }
    }
    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sample.isValid, let image = CMSampleBufferGetImageBuffer(sample),
              CVPixelBufferGetWidth(image) == 320, CVPixelBufferGetHeight(image) == 180 else { return }
        CVPixelBufferLockBaseAddress(image, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(image) else { return }
        let pixels = base.assumingMemoryBound(to: UInt8.self)
        let stride = CVPixelBufferGetBytesPerRow(image)
        var gray = Data(count: 320 * 180)
        gray.withUnsafeMutableBytes { output in
            let bytes = output.bindMemory(to: UInt8.self)
            for y in 0..<180 { for x in 0..<320 {
                let i = y * stride + x * 4
                bytes[y * 320 + x] = UInt8((299 * Int(pixels[i+2]) + 587 * Int(pixels[i+1]) + 114 * Int(pixels[i]) + 500) / 1000)
            }}
        }
        lock.withLock { latest = gray; sequence += 1 }
    }
    func snapshot() -> (Data?, String?, Int) { lock.withLock { (latest, failure, sequence) } }
}

final class ProbeOutput: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var videoFrames = 0
    private var audioBuffers = 0
    private var audioBytes = 0
    private var latestGray = Data()
    private var failure: String?
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        lock.withLock { failure = error.localizedDescription }
    }
    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard sample.isValid else { return }
        if type == .screen, let image = CMSampleBufferGetImageBuffer(sample) {
            CVPixelBufferLockBaseAddress(image, .readOnly)
            defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
            guard let base = CVPixelBufferGetBaseAddress(image) else { return }
            let width = CVPixelBufferGetWidth(image), height = CVPixelBufferGetHeight(image)
            let stride = CVPixelBufferGetBytesPerRow(image)
            let pixels = base.assumingMemoryBound(to: UInt8.self)
            var gray = Data(count: 320 * 180)
            gray.withUnsafeMutableBytes { output in
                let bytes = output.bindMemory(to: UInt8.self)
                for y in 0..<180 { for x in 0..<320 {
                    let sx = x * width / 320, sy = y * height / 180
                    let i = sy * stride + sx * 4
                    bytes[y * 320 + x] = UInt8((299 * Int(pixels[i+2]) + 587 * Int(pixels[i+1]) + 114 * Int(pixels[i]) + 500) / 1000)
                }}
            }
            lock.withLock { videoFrames += 1; latestGray = gray }
        } else if type == .audio {
            let bytes = CMSampleBufferGetDataBuffer(sample).map(CMBlockBufferGetDataLength) ?? 0
            lock.withLock { audioBuffers += 1; audioBytes += bytes }
        }
    }
    func stats() -> (Int, Int, Int, Data, String?) {
        lock.withLock { (videoFrames, audioBuffers, audioBytes, latestGray, failure) }
    }
}

struct MoonlightObserver {
    static func emit(_ value: [String: Any]) {
        var event = value
        event["capture_pid"] = getpid()
        if let data = try? JSONSerialization.data(withJSONObject: event), let line = String(data: data, encoding: .utf8) {
            print(line); fflush(stdout)
        }
    }

    @MainActor static func observe(gamePID: Int, selector: WindowSelector?) async throws {
        guard gamePID > 0 else {
            throw NSError(domain: "GameDesk", code: 1, userInfo: [NSLocalizedDescriptionKey: "Windows game PID required"])
        }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
        let window: SCWindow
        let filter: SCContentFilter
        let sourceRect: CGRect?
        if let selector {
            guard let selected = selectWindow(content, selector: selector) else {
                throw NSError(domain: "GameDesk", code: 2, userInfo: [NSLocalizedDescriptionKey: "Game window unavailable"])
            }
            window = selected
            let title = contentTitleHeight(window)
            guard title <= 64 else {
                throw NSError(domain: "GameDesk", code: 3, userInfo: [NSLocalizedDescriptionKey: "Unexpected game window aspect ratio"])
            }
            let display = content.displays.max(by: {
                $0.frame.intersection(window.frame).width * $0.frame.intersection(window.frame).height <
                $1.frame.intersection(window.frame).width * $1.frame.intersection(window.frame).height
            })
            if title > 0, let display {
                filter = SCContentFilter(display: display, including: [window])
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
                throw NSError(domain: "GameDesk", code: 2, userInfo: [NSLocalizedDescriptionKey: "Moonlight stream window unavailable"])
            }
            window = selected
            let title = contentTitleHeight(window)
            guard title <= 64 else {
                throw NSError(domain: "GameDesk", code: 3, userInfo: [NSLocalizedDescriptionKey: "Unexpected stream aspect ratio"])
            }
            filter = SCContentFilter(display: display, including: [window])
            sourceRect = CGRect(x: window.frame.minX - display.frame.minX,
                                y: window.frame.minY - display.frame.minY + title,
                                width: window.frame.width, height: window.frame.height - title)
        }
        let config = SCStreamConfiguration()
        config.width = 320; config.height = 180; config.queueDepth = 3
        config.minimumFrameInterval = CMTime(value: 1, timescale: 2)
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.colorSpaceName = CGColorSpace.sRGB
        config.showsCursor = false; config.capturesAudio = false
        if let sourceRect { config.sourceRect = sourceRect }
        let output = FrameOutput()
        let stream = SCStream(filter: filter, configuration: config, delegate: output)
        try stream.addStreamOutput(output, type: .screen, sampleHandlerQueue: DispatchQueue(label: "GameDesk.UIFrames"))
        try await stream.startCapture()
        let stopFile = ProcessInfo.processInfo.environment["GAMEDESK_STOP_FILE"]
        let parentPID = ProcessInfo.processInfo.environment["GAMEDESK_PARENT_PID"].flatMap(Int32.init)
        while true {
            if let path = stopFile, FileManager.default.fileExists(atPath: path) { break }
            if let pid = parentPID, kill(pid, 0) != 0 && errno == ESRCH { break }
            let (gray, failure, sequence) = output.snapshot()
            if let error = failure { throw NSError(domain: "GameDesk", code: 4, userInfo: [NSLocalizedDescriptionKey: error]) }
            emit(["timestamp_ms": Int64(Date().timeIntervalSince1970 * 1000), "game_pid": gamePID,
                  "window_id": window.windowID, "capture_seq": sequence,
                  "gray": gray?.base64EncodedString() as Any? ?? NSNull()])
            try await Task.sleep(nanoseconds: 500_000_000)
        }
        try await stream.stopCapture()
    }

    @MainActor static func listAll() async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
        let windows = content.windows
            .filter { $0.windowLayer == 0 && $0.frame.width >= 200 && $0.frame.height >= 100 }
            .sorted { $0.frame.width * $0.frame.height > $1.frame.width * $1.frame.height }
            .map(windowJSON)
        let displays = content.displays.map { display -> [String: Any] in
            ["id": display.displayID, "width": display.width, "height": display.height,
             "asleep": CGDisplayIsAsleep(display.displayID), "active": CGDisplayIsActive(display.displayID)]
        }
        emit(["phase": "list", "windows": windows, "displays": displays])
    }

    @MainActor static func probe(selector: WindowSelector, seconds: Int = 3) async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
        guard let window = selectWindow(content, selector: selector) else {
            throw NSError(domain: "GameDesk", code: 2, userInfo: [NSLocalizedDescriptionKey: "Game window unavailable"])
        }
        let title = contentTitleHeight(window)
        guard title <= 64 else {
            throw NSError(domain: "GameDesk", code: 3, userInfo: [NSLocalizedDescriptionKey: "Unexpected game window aspect ratio"])
        }
        let display = content.displays.max(by: {
            $0.frame.intersection(window.frame).width * $0.frame.intersection(window.frame).height <
            $1.frame.intersection(window.frame).width * $1.frame.intersection(window.frame).height
        })
        let filter: SCContentFilter
        let sourceRect: CGRect?
        if title > 0, let display {
            filter = SCContentFilter(display: display, including: [window])
            sourceRect = CGRect(x: window.frame.minX - display.frame.minX,
                                y: window.frame.minY - display.frame.minY,
                                width: window.frame.width, height: window.frame.height - title)
        } else {
            filter = SCContentFilter(desktopIndependentWindow: window)
            sourceRect = nil
        }
        let config = SCStreamConfiguration()
        config.width = 320; config.height = 180
        config.minimumFrameInterval = CMTime(value: 1, timescale: 2)
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.showsCursor = false
        config.capturesAudio = true; config.captureMicrophone = false
        config.excludesCurrentProcessAudio = true
        config.sampleRate = 48000; config.channelCount = 2
        config.scalesToFit = true; config.preservesAspectRatio = true
        if let sourceRect { config.sourceRect = sourceRect }
        let output = ProbeOutput()
        let stream = SCStream(filter: filter, configuration: config, delegate: output)
        try stream.addStreamOutput(output, type: .screen, sampleHandlerQueue: DispatchQueue(label: "GameDesk.ProbeVideo"))
        try stream.addStreamOutput(output, type: .audio, sampleHandlerQueue: DispatchQueue(label: "GameDesk.ProbeAudio"))
        try await stream.startCapture()
        try await Task.sleep(nanoseconds: UInt64(max(1, seconds)) * 1_000_000_000)
        try await stream.stopCapture()
        let (frames, audioBuffers, audioBytes, gray, failure) = output.stats()
        let mean = gray.isEmpty ? 0 : gray.reduce(0) { $0 + Int($1) } / gray.count
        var event = windowJSON(window)
        event.merge(["phase": "probe", "frames": frames, "audio_buffers": audioBuffers,
                     "audio_bytes": audioBytes, "mean": mean,
                     "error": failure as Any? ?? NSNull()]) { _, new in new }
        emit(event)
    }
}
