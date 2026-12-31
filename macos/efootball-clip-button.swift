import AppKit
import Foundation
import IOKit
import IOKit.hid
import SwiftUI

let clipButtonVendorID = 0x3537
let clipButtonProductID = 0x103D
let clipButtonReportID: UInt32 = 0x03
let clipButtonF12Usage: UInt8 = 0x45

func isClipComboReport(_ bytes: [UInt8]) -> Bool {
    guard bytes.count >= 4,
          bytes[0] == UInt8(clipButtonReportID),
          bytes[1] == 0x03 else { return false }
    return bytes[3...].contains(clipButtonF12Usage)
}

struct ClipButtonState {
    private var held = false

    mutating func consume(_ bytes: [UInt8]) -> Bool {
        let pressed = isClipComboReport(bytes)
        defer { held = pressed }
        return pressed && !held
    }
}

enum ClipButtonAvailability: Equatable {
    case starting
    case ready
    case unavailable(String)
}

struct ClipButtonRetry {
    private(set) var nextAttempt: Date?

    mutating func failed(at date: Date) {
        nextAttempt = date.addingTimeInterval(5)
    }

    mutating func succeeded() {
        nextAttempt = nil
    }

    func due(at date: Date) -> Bool {
        guard let nextAttempt else { return true }
        return date >= nextAttempt
    }
}

private let clipReportCallback: IOHIDReportCallback = { context, _, _, _, reportID, report, length in
    guard let context else { return }
    let listener = Unmanaged<ClipButtonListener>.fromOpaque(context).takeUnretainedValue()
    let bytes = Array(UnsafeBufferPointer(start: report, count: length))
    MainActor.assumeIsolated {
        listener.receiveReport(reportID: reportID, bytes: bytes)
    }
}

private let clipDeviceMatchedCallback: IOHIDDeviceCallback = { context, _, _, device in
    guard let context else { return }
    let listener = Unmanaged<ClipButtonListener>.fromOpaque(context).takeUnretainedValue()
    MainActor.assumeIsolated {
        listener.deviceMatched(device)
    }
}

private let clipDeviceRemovedCallback: IOHIDDeviceCallback = { context, _, _, device in
    guard let context else { return }
    let listener = Unmanaged<ClipButtonListener>.fromOpaque(context).takeUnretainedValue()
    MainActor.assumeIsolated {
        listener.deviceRemoved(device)
    }
}

@MainActor
final class ClipButtonListener: ObservableObject {
    @Published private(set) var status: ClipButtonAvailability = .starting
    private let onPress: @MainActor () -> Void
    private let onStatus: @MainActor (ClipButtonAvailability) -> Void
    private let bufferSize = 512
    private let buffer: UnsafeMutablePointer<UInt8>
    private var manager: IOHIDManager?
    private var device: IOHIDDevice?
    private var opened = false
    private var state = ClipButtonState()
    private var retry = ClipButtonRetry()
    private var timer: Timer?
    private var activeObserver: NSObjectProtocol?

    init(onPress: @escaping @MainActor () -> Void,
         onStatus: @escaping @MainActor (ClipButtonAvailability) -> Void = { _ in }) {
        self.onPress = onPress
        self.onStatus = onStatus
        buffer = .allocate(capacity: bufferSize)
        buffer.initialize(repeating: 0, count: bufferSize)
    }

    func start() {
        guard manager == nil else { return }
        let manager = IOHIDManagerCreate(kCFAllocatorDefault, IOOptionBits(kIOHIDOptionsTypeNone))
        self.manager = manager
        let matching: [[String: Any]] = [[
            kIOHIDVendorIDKey as String: clipButtonVendorID,
            kIOHIDProductIDKey as String: clipButtonProductID,
        ]]
        IOHIDManagerSetDeviceMatchingMultiple(manager, matching as CFArray)
        let context = Unmanaged.passUnretained(self).toOpaque()
        IOHIDManagerRegisterDeviceMatchingCallback(manager, clipDeviceMatchedCallback, context)
        IOHIDManagerRegisterDeviceRemovalCallback(manager, clipDeviceRemovedCallback, context)
        let result = IOHIDManagerOpen(manager, IOOptionBits(kIOHIDOptionsTypeNone))
        IOHIDManagerScheduleWithRunLoop(manager, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        if result != kIOReturnSuccess {
            setStatus(.unavailable("close Deadband if it is running"))
            retry.failed(at: Date())
        } else {
            setStatus(.starting)
        }
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.timerTick() }
        }
        activeObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.retryNow() }
        }
    }

    func stop() {
        timer?.invalidate()
        timer = nil
        if let activeObserver {
            NotificationCenter.default.removeObserver(activeObserver)
            self.activeObserver = nil
        }
        if let device {
            if opened {
                IOHIDDeviceClose(device, IOOptionBits(kIOHIDOptionsTypeNone))
            }
            IOHIDDeviceUnscheduleFromRunLoop(device, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        }
        if let manager {
            IOHIDManagerUnscheduleFromRunLoop(manager, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
            IOHIDManagerClose(manager, IOOptionBits(kIOHIDOptionsTypeNone))
        }
        device = nil
        manager = nil
        opened = false
        state = ClipButtonState()
    }

    func retryNow() {
        guard !opened else { return }
        retry = ClipButtonRetry()
        attemptOpen()
    }

    fileprivate func deviceMatched(_ matched: IOHIDDevice) {
        guard !opened else { return }
        device = matched
        state = ClipButtonState()
        IOHIDDeviceRegisterInputReportCallback(matched, buffer, bufferSize, clipReportCallback,
                                               Unmanaged.passUnretained(self).toOpaque())
        IOHIDDeviceScheduleWithRunLoop(matched, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        attemptOpen()
    }

    fileprivate func deviceRemoved(_ removed: IOHIDDevice) {
        if let current = device {
            IOHIDDeviceUnscheduleFromRunLoop(current, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        }
        device = nil
        opened = false
        state = ClipButtonState()
        retry = ClipButtonRetry()
        setStatus(.unavailable("controller not connected"))
    }

    fileprivate func receiveReport(reportID: UInt32, bytes: [UInt8]) {
        guard reportID == clipButtonReportID else { return }
        if state.consume(bytes) {
            onPress()
        }
    }

    private func timerTick() {
        guard !opened else { return }
        if device == nil {
            attemptOpen()
        } else if retry.due(at: Date()) {
            attemptOpen()
        }
    }

    private func attemptOpen() {
        guard !opened else { return }
        guard let device else {
            setStatus(.unavailable("controller not connected"))
            return
        }
        let result = IOHIDDeviceOpen(device, IOOptionBits(kIOHIDOptionsTypeNone))
        if result == kIOReturnSuccess {
            opened = true
            state = ClipButtonState()
            retry.succeeded()
            setStatus(.ready)
        } else {
            retry.failed(at: Date())
            setStatus(.unavailable("close Deadband if it is running"))
        }
    }

    private func setStatus(_ value: ClipButtonAvailability) {
        if status != value {
            status = value
            onStatus(value)
        }
    }
}
