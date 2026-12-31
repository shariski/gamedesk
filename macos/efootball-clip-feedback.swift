import AppKit
import SwiftUI

struct ClipBadgeView: View {
    let text: String
    let color: Color

    var body: some View {
        Text(text)
            .font(.system(size: 13, weight: .semibold, design: .rounded))
            .foregroundStyle(.white)
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(Capsule().fill(color.opacity(0.9)))
            .overlay(Capsule().stroke(Color.white.opacity(0.22), lineWidth: 0.5))
            .fixedSize()
    }
}

@MainActor
final class ClipFeedbackController {
    private var panel: NSPanel?
    private var hostingView: NSHostingView<ClipBadgeView>?
    private var revertTimer: Timer?
    private var transientToken = UUID()
    private var transient = false
    private var sessionActive = false
    private var availability: ClipButtonAvailability = .starting
    private var sounds: [String: NSSound] = [:]

    func update(sessionActive: Bool, status: ClipButtonAvailability) {
        let wasActive = self.sessionActive
        let previousStatus = availability
        self.sessionActive = sessionActive
        availability = status
        if !sessionActive {
            if !transient {
                panel?.orderOut(nil)
            }
            return
        }
        if !wasActive || previousStatus != status {
            if case .ready = status {
                showTemporary("● Clip ready", color: Color(red: 0.08, green: 0.62, blue: 0.42),
                              duration: 2.0)
            } else if case .unavailable(let message) = status {
                showTemporary("● Clip off — \(message)", color: Color(red: 0.85, green: 0.5, blue: 0.1),
                              duration: 2.5)
            }
        }
    }

    func marked() {
        flash("✓ Clip marked", color: Color(red: 0.08, green: 0.62, blue: 0.42), duration: 1.5,
              sound: "clip_marked", fallback: "Tink", volume: 0.68)
    }

    func cooldown() {
        flash("Already marked", color: Color(red: 0.85, green: 0.5, blue: 0.1), duration: 1.3,
              sound: "clip_cooldown", fallback: "Pop", volume: 0.5)
    }

    func noSession() {
        flash("No active session", color: Color(white: 0.32), duration: 1.5,
              sound: "clip_no_session", fallback: "Bottle", volume: 0.55)
    }

    func stop() {
        revertTimer?.invalidate()
        revertTimer = nil
        transient = false
        sessionActive = false
        panel?.orderOut(nil)
        panel?.close()
        panel = nil
        hostingView = nil
    }

    private func flash(_ text: String, color: Color, duration: TimeInterval,
                       sound: String, fallback: String, volume: Float) {
        transient = true
        let token = UUID()
        transientToken = token
        show(text: text, color: color)
        play(sound, fallback: fallback, volume: volume)
        scheduleHide(token: token, duration: duration)
    }

    private func showTemporary(_ text: String, color: Color, duration: TimeInterval) {
        transient = true
        let token = UUID()
        transientToken = token
        show(text: text, color: color)
        scheduleHide(token: token, duration: duration)
    }

    private func scheduleHide(token: UUID, duration: TimeInterval) {
        revertTimer?.invalidate()
        revertTimer = Timer.scheduledTimer(withTimeInterval: duration, repeats: false) { [weak self] _ in
            Task { @MainActor in
                guard let self, self.transientToken == token else { return }
                self.transient = false
                self.panel?.orderOut(nil)
            }
        }
    }

    private func play(_ resource: String, fallback: String, volume: Float) {
        let sound: NSSound?
        if let cached = sounds[resource] {
            sound = cached
        } else if let url = Bundle.main.url(forResource: resource, withExtension: "wav",
                                             subdirectory: "clip-sounds"),
                  let loaded = NSSound(contentsOf: url, byReference: true) {
            sounds[resource] = loaded
            sound = loaded
        } else {
            sound = NSSound(named: NSSound.Name(fallback))
        }
        guard let sound else { return }
        sound.stop()
        sound.currentTime = 0
        sound.volume = volume
        sound.play()
    }

    private func show(text: String, color: Color) {
        let panel = ensurePanel()
        let view = ClipBadgeView(text: text, color: color)
        let host: NSHostingView<ClipBadgeView>
        if let existing = hostingView {
            existing.rootView = view
            host = existing
        } else {
            let created = NSHostingView(rootView: view)
            hostingView = created
            panel.contentView = created
            host = created
        }
        host.layoutSubtreeIfNeeded()
        let size = host.fittingSize
        host.frame = NSRect(origin: .zero, size: size)
        let screen = NSScreen.main ?? NSScreen.screens.first
        let visible = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let origin = NSPoint(x: visible.maxX - size.width - 24,
                             y: visible.maxY - size.height - 24)
        panel.setFrame(NSRect(origin: origin, size: size), display: true)
        panel.orderFrontRegardless()
    }

    private func ensurePanel() -> NSPanel {
        if let panel { return panel }
        let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 1, height: 1),
                            styleMask: [.borderless, .nonactivatingPanel],
                            backing: .buffered, defer: false)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.isFloatingPanel = true
        panel.level = .popUpMenu
        panel.animationBehavior = .none
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        panel.isReleasedWhenClosed = false
        self.panel = panel
        return panel
    }
}
