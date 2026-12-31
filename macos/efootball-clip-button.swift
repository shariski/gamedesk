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

struct ClipButtonCooldown {
    let seconds: TimeInterval
    private var lastAccepted: Date?

    init(seconds: TimeInterval = 3.0) {
        self.seconds = max(0, seconds)
    }

    mutating func accept(at date: Date) -> Bool {
        if let lastAccepted, date.timeIntervalSince(lastAccepted) < seconds {
            return false
        }
        lastAccepted = date
        return true
    }

    mutating func reset() {
        lastAccepted = nil
    }
}

struct ClipButtonOpenState {
    private(set) var managerOpen = false
    private(set) var deviceOpen = false
    private var retry = ClipButtonRetry()

    mutating func managerResult(_ success: Bool, at date: Date) {
        managerOpen = success
        if success {
            retry.succeeded()
        } else {
            retry.failed(at: date)
        }
    }

    mutating func deviceResult(_ success: Bool, at date: Date) {
        deviceOpen = success
        if success {
            retry.succeeded()
        } else {
            retry.failed(at: date)
        }
    }

    mutating func deviceRemoved() {
        deviceOpen = false
        retry = ClipButtonRetry()
    }

    mutating func reset() {
        managerOpen = false
        deviceOpen = false
        retry = ClipButtonRetry()
    }

    mutating func forceRetry() {
        retry = ClipButtonRetry()
    }

    func due(at date: Date) -> Bool {
        retry.due(at: date)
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
    private var openState = ClipButtonOpenState()
    private var reportState = ClipButtonState()
    private var timer: Timer?
    private var activeObserver: NSObjectProtocol?

    init(onPress: @escaping @MainActor () -> Void,
         onStatus: @escaping @MainActor (ClipButtonAvailability) -> Void = { _ in }) {
        self.onPress = onPress
        self.onStatus = onStatus
        buffer = .allocate(capacity: bufferSize)
        buffer.initialize(repeating: 0, count: bufferSize)
    }

    deinit {
        buffer.deallocate()
    }

    func start() {
        if manager != nil {
            stop()
        }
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
        IOHIDManagerScheduleWithRunLoop(manager, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.timerTick() }
        }
        activeObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.retryNow() }
        }
        openManagerIfNeeded()
    }

    func stop() {
        timer?.invalidate()
        timer = nil
        if let activeObserver {
            NotificationCenter.default.removeObserver(activeObserver)
            self.activeObserver = nil
        }
        if let device {
            if openState.deviceOpen {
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
        openState.reset()
        reportState = ClipButtonState()
    }

    func retryNow() {
        guard let manager else { return }
        if !openState.managerOpen || !openState.deviceOpen {
            openState.forceRetry()
        }
        if !openState.managerOpen {
            let result = IOHIDManagerOpen(manager, IOOptionBits(kIOHIDOptionsTypeNone))
            openState.managerResult(result == kIOReturnSuccess, at: Date())
            if result != kIOReturnSuccess {
                setStatus(.unavailable("close Deadband if it is running"))
                return
            }
        }
        if device != nil {
            attemptOpen()
        } else {
            setStatus(.unavailable("controller not connected"))
        }
    }

    fileprivate func deviceMatched(_ matched: IOHIDDevice) {
        guard !openState.deviceOpen else { return }
        device = matched
        reportState = ClipButtonState()
        IOHIDDeviceRegisterInputReportCallback(matched, buffer, bufferSize, clipReportCallback,
                                               Unmanaged.passUnretained(self).toOpaque())
        IOHIDDeviceScheduleWithRunLoop(matched, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        if openState.managerOpen {
            attemptOpen()
        } else if manager != nil {
            setStatus(.unavailable("close Deadband if it is running"))
        }
    }

    fileprivate func deviceRemoved(_ removed: IOHIDDevice) {
        if let current = device {
            if openState.deviceOpen {
                IOHIDDeviceClose(current, IOOptionBits(kIOHIDOptionsTypeNone))
            }
            IOHIDDeviceUnscheduleFromRunLoop(current, CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue)
        }
        device = nil
        openState.deviceRemoved()
        reportState = ClipButtonState()
        setStatus(.unavailable("controller not connected"))
    }

    fileprivate func receiveReport(reportID: UInt32, bytes: [UInt8]) {
        guard reportID == clipButtonReportID, openState.deviceOpen else { return }
        if reportState.consume(bytes) {
            onPress()
        }
    }

    private func openManagerIfNeeded() {
        guard let manager, !openState.managerOpen else { return }
        let result = IOHIDManagerOpen(manager, IOOptionBits(kIOHIDOptionsTypeNone))
        openState.managerResult(result == kIOReturnSuccess, at: Date())
        if result == kIOReturnSuccess {
            if device != nil {
                attemptOpen()
            } else {
                setStatus(.starting)
            }
        } else {
            setStatus(.unavailable("close Deadband if it is running"))
        }
    }

    private func timerTick() {
        let now = Date()
        if !openState.managerOpen {
            if openState.due(at: now) {
                openManagerIfNeeded()
            }
            return
        }
        guard !openState.deviceOpen else { return }
        guard device != nil else {
            setStatus(.unavailable("controller not connected"))
            return
        }
        if openState.due(at: now) {
            attemptOpen()
        }
    }

    private func attemptOpen() {
        guard openState.managerOpen, !openState.deviceOpen else { return }
        guard let device else {
            setStatus(.unavailable("controller not connected"))
            return
        }
        let result = IOHIDDeviceOpen(device, IOOptionBits(kIOHIDOptionsTypeNone))
        openState.deviceResult(result == kIOReturnSuccess, at: Date())
        if result == kIOReturnSuccess {
            reportState = ClipButtonState()
            setStatus(.ready)
        } else {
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
