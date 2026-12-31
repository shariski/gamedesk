import SwiftUI

struct ControllerLiveState: Decodable {
    var buttons: [String: Bool]
    var dpad: [String: Bool]
    var triggers: [String: Int]
    var axes: [String: Double]
}

struct ControllerLiveStats: Decodable {
    var reports: Int?
    var rate_hz: Double?
    var interval_median_ms: Double?
    var interval_p95_ms: Double?
    var interval_max_ms: Double?
    var jitter_ms: Double?
    var last_report_age_ms: Double?
    var total_reports: Int?
    var elapsed_seconds: Double?
    var stalls_over_5ms: Int?
    var stalls_over_20ms: Int?
    var idle_gaps: Int?
}

enum ControllerChangeValue: Decodable {
    case flag(Bool)
    case number(Double)
    case text(String)

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let value = try? container.decode(Bool.self) {
            self = .flag(value)
            return
        }
        if let value = try? container.decode(Double.self) {
            self = .number(value)
            return
        }
        self = .text((try? container.decode(String.self)) ?? "—")
    }

    var text: String {
        switch self {
        case .flag(let value): return value ? "pressed" : "released"
        case .number(let value):
            return value == value.rounded() ? String(Int(value)) : String(format: "%.2f", value)
        case .text(let value): return value
        }
    }
}

struct ControllerChange: Decodable, Identifiable {
    var at: Double
    var control: String
    var value: ControllerChangeValue

    var id: String { "\(at)\(control)" }
}

struct ControllerLive: Decodable {
    var running: Bool
    var updated_at: Double?
    var error: String?
    var device: ControllerDeviceInfo?
    var state: ControllerLiveState?
    var changes: [ControllerChange]?
    var stats: ControllerLiveStats?
}

@MainActor
final class ControllerLiveReader: ObservableObject {
    @Published private(set) var live: ControllerLive?
    private let directory: URL
    private var timer: Timer?
    private var tick = 0

    init(directory: URL) {
        self.directory = directory
    }

    func start() {
        guard timer == nil else { return }
        tick = 0
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30.0, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.poll() }
        }
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    private func poll() {
        tick += 1
        let running = live?.running == true
        let idle = tick % 10 == 0
        guard running || idle else { return }
        let url = directory.appendingPathComponent("controller-live.json")
        guard let data = try? Data(contentsOf: url),
              let decoded = try? JSONDecoder().decode(ControllerLive.self, from: data) else {
            if idle { live = nil }
            return
        }
        live = decoded
    }
}

func controllerClock(_ stamp: Double) -> String {
    Date(timeIntervalSince1970: stamp).formatted(date: .omitted, time: .standard)
}

func controllerMilliseconds(_ value: Double?, decimals: Int = 1) -> String {
    guard let value else { return "—" }
    return String(format: "%.\(decimals)f ms", value)
}

struct ControllerWorkspace: View {
    @ObservedObject var model: MonitorModel
    @StateObject private var reader: ControllerLiveReader

    init(model: MonitorModel) {
        _model = ObservedObject(wrappedValue: model)
        _reader = StateObject(wrappedValue: ControllerLiveReader(directory: model.directory))
    }

    private var info: ControllerInfo? { model.state?.controller }
    private var live: ControllerLive? { reader.live }
    private var state: ControllerLiveState? { live?.state }
    private var stats: ControllerLiveStats? { live?.stats }
    private var running: Bool { live?.running ?? info?.test?.running ?? false }
    private var buttons: [String: Bool] { state?.buttons ?? [:] }
    private var dpad: [String: Bool] { state?.dpad ?? [:] }
    private var triggers: [String: Int] { state?.triggers ?? [:] }
    private var axes: [String: Double] { state?.axes ?? [:] }
    private var errorText: String? { live?.error ?? info?.test?.error ?? info?.error }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                header
                connection
                HStack(alignment: .top, spacing: 14) {
                    pad
                    timing
                }
            }
            .padding(16)
        }
        .background(Color(red: 0.045, green: 0.06, blue: 0.085))
        .onAppear { reader.start() }
        .onDisappear { reader.stop() }
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            Label("Controller", systemImage: "gamecontroller").font(.title2.bold())
            Text("Raw XInput path over USB, measured before Wine and the game.")
                .font(.caption).foregroundStyle(.secondary)
            Spacer()
            if running {
                Button("Stop test") { model.send("controller_test", fields: ["enabled": false]) }
                    .keyboardShortcut(.cancelAction)
            } else {
                Button("Start test") { model.send("controller_test", fields: ["enabled": true]) }
                    .keyboardShortcut(.defaultAction)
                    .disabled(info?.device == nil || info?.blocked == true)
            }
            if let started = live?.updated_at, running {
                Text("updated \(controllerClock(started))").font(.caption2.monospaced()).foregroundStyle(.secondary)
            }
        }
    }

    private var connection: some View {
        VStack(alignment: .leading, spacing: 9) {
            Text("Connection").font(.headline)
            if let device = info?.device {
                row("Product", "\(device.product) · \(device.vendor_id):\(device.product_id)")
                row("USB link", "\(device.speed_label) · \(device.interval_us) µs polling · \(Int(device.max_rate_hz)) Hz max")
                row("Interface", "\(device.interface_number) · \(device.endpoint) IN · \(device.packet_size)-byte packets")
                row("Interface owner", info?.owner ?? (running ? "this app — test running" : "free — the test can claim it"))
                row("libusb", info?.available == true ? "available" : "unavailable")
                row("Clip button", model.clipButtonStatus)
            } else {
                Text(info?.error ?? "Reading the USB descriptors…")
                    .font(.callout).foregroundStyle(info?.error == nil ? Color.secondary : Color.orange)
            }
            if let message = info?.message {
                Label(message, systemImage: "exclamationmark.triangle.fill")
                    .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            if let errorText {
                Label(errorText, systemImage: "xmark.octagon.fill")
                    .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            Text("The test claims the XInput interface, so it cannot run while eFootball or another app is using the controller. Descriptor and link details stay visible in that state. Nothing is captured from the screen and no permission is required.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(14).frame(maxWidth: .infinity, alignment: .leading)
        .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }

    private func row(_ label: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(label).font(.caption).foregroundStyle(.secondary).frame(width: 110, alignment: .leading)
            Text(value).font(.caption.monospaced()).textSelection(.enabled)
            Spacer(minLength: 0)
        }
    }

    private var pad: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Input").font(.headline)
                Spacer()
                Label(running ? "live" : "stopped", systemImage: running ? "dot.radiowaves.left.and.right" : "pause.circle")
                    .font(.caption).foregroundStyle(running ? Color.cyan : Color.secondary)
            }
            HStack(alignment: .center, spacing: 18) {
                dpadCluster
                Spacer(minLength: 0)
                HStack(spacing: 12) {
                    stick(horizontal: "left_x", vertical: "left_y")
                    stick(horizontal: "right_x", vertical: "right_y")
                }
                Spacer(minLength: 0)
                faceCluster
            }
            .opacity(running ? 1 : 0.5)
            HStack(alignment: .center, spacing: 16) {
                triggerBar("left", label: "LT")
                VStack(spacing: 6) {
                    HStack(spacing: 6) {
                        pill("LB", buttons["left_shoulder"] ?? false)
                        pill("RB", buttons["right_shoulder"] ?? false)
                    }
                    HStack(spacing: 6) {
                        pill("Back", buttons["back"] ?? false)
                        pill("Guide", buttons["guide"] ?? false)
                        pill("Start", buttons["start"] ?? false)
                    }
                    HStack(spacing: 6) {
                        pill("L3", buttons["left_stick"] ?? false)
                        pill("R3", buttons["right_stick"] ?? false)
                    }
                }
                Spacer(minLength: 0)
                triggerBar("right", label: "RT")
            }
            .opacity(running ? 1 : 0.5)
        }
        .padding(14).frame(maxWidth: .infinity, alignment: .leading)
        .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }

    private func faceButton(_ name: String) -> some View {
        let pressed = buttons[name.lowercased()] ?? false
        return Text(name)
            .font(.caption.bold())
            .frame(width: 28, height: 28)
            .background(Circle().fill(pressed ? Color.cyan : Color.white.opacity(0.08)))
            .foregroundStyle(pressed ? Color.black : Color.white.opacity(0.75))
    }

    private var faceCluster: some View {
        VStack(spacing: 3) {
            faceButton("Y")
            HStack(spacing: 3) {
                faceButton("X")
                faceButton("B")
            }
            faceButton("A")
        }
    }

    private func arrow(_ name: String, _ systemImage: String) -> some View {
        let pressed = dpad[name] ?? false
        return Image(systemName: systemImage)
            .font(.system(size: 11, weight: .bold))
            .frame(width: 24, height: 24)
            .background(RoundedRectangle(cornerRadius: 5).fill(pressed ? Color.cyan : Color.white.opacity(0.08)))
            .foregroundStyle(pressed ? Color.black : Color.white.opacity(0.7))
    }

    private var dpadCluster: some View {
        VStack(spacing: 2) {
            arrow("up", "arrowtriangle.up.fill")
            HStack(spacing: 2) {
                arrow("left", "arrowtriangle.left.fill")
                Color.clear.frame(width: 24, height: 24)
                arrow("right", "arrowtriangle.right.fill")
            }
            arrow("down", "arrowtriangle.down.fill")
        }
    }

    private func stick(horizontal: String, vertical: String) -> some View {
        let x = max(-1, min(1, axes[horizontal] ?? 0))
        let y = max(-1, min(1, axes[vertical] ?? 0))
        return ZStack {
            Circle().fill(Color.white.opacity(0.05))
            Circle().stroke(Color.white.opacity(0.14), lineWidth: 1)
            Circle().fill(Color.cyan.opacity(0.9)).frame(width: 14, height: 14)
                .offset(x: x * 23, y: -y * 23)
        }
        .frame(width: 64, height: 64)
    }

    private func triggerBar(_ key: String, label: String) -> some View {
        let value = max(0, min(255, triggers[key] ?? 0))
        return VStack(spacing: 4) {
            Text(label).font(.caption2.bold()).foregroundStyle(.secondary)
            ZStack(alignment: .bottom) {
                RoundedRectangle(cornerRadius: 3).fill(Color.white.opacity(0.08)).frame(width: 10, height: 52)
                RoundedRectangle(cornerRadius: 3).fill(Color.cyan)
                    .frame(width: 10, height: 52 * CGFloat(value) / 255)
            }
            Text("\(value)").font(.caption2.monospaced()).foregroundStyle(.secondary)
        }
    }

    private func pill(_ label: String, _ pressed: Bool) -> some View {
        Text(label)
            .font(.caption2.bold())
            .padding(.horizontal, 7).padding(.vertical, 3)
            .background(Capsule().fill(pressed ? Color.cyan : Color.white.opacity(0.08)))
            .foregroundStyle(pressed ? Color.black : Color.white.opacity(0.7))
    }

    private var timing: some View {
        VStack(alignment: .leading, spacing: 9) {
            Text("Timing").font(.headline)
            row("Reports last second", stats?.rate_hz.map { String(format: "%.0f", $0) } ?? "—")
            row("Interval median", controllerMilliseconds(stats?.interval_median_ms, decimals: 3))
            row("Interval p95", controllerMilliseconds(stats?.interval_p95_ms, decimals: 3))
            row("Interval max", controllerMilliseconds(stats?.interval_max_ms, decimals: 3))
            row("Jitter", controllerMilliseconds(stats?.jitter_ms, decimals: 3))
            row("Stalls > 5 ms", stats?.stalls_over_5ms.map(String.init) ?? "—")
            row("Stalls > 20 ms", stats?.stalls_over_20ms.map(String.init) ?? "—")
            row("Idle gaps", stats?.idle_gaps.map(String.init) ?? "—")
            row("Total reports", stats?.total_reports.map(String.init) ?? "—")
            row("Elapsed", stats?.elapsed_seconds.map { String(format: "%.1f s", $0) } ?? "—")
            row("Last report", controllerMilliseconds(stats?.last_report_age_ms))
            Divider().padding(.vertical, 2)
            Text("Recent changes").font(.caption.bold()).foregroundStyle(.secondary)
            if let changes = live?.changes, !changes.isEmpty {
                ForEach(Array(changes.suffix(5).reversed())) { change in
                    HStack(spacing: 8) {
                        Text(controllerClock(change.at)).font(.caption2.monospaced()).foregroundStyle(.secondary)
                        Text(change.control).font(.caption)
                        Text(change.value.text).font(.caption).foregroundStyle(.secondary)
                        Spacer(minLength: 0)
                    }
                }
            } else {
                Text("Press a button or move a stick to see changes.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Text("This pad reports on change, so the interval figures describe input events; 8000 Hz is the USB polling capability from the descriptor.")
                .font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(14).frame(width: 340, alignment: .leading)
        .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }
}
