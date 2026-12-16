import SwiftUI

struct DrillPlayer: Decodable, Identifiable {
    var label: String
    var x: Double
    var y: Double
    var target: Bool

    var id: String { label }
}

struct DrillResult: Decodable {
    var reaction_ms: Double?
    var error_deg: Double?
    var score: Int?
    var outcome: String?
}

struct DrillSummary: Decodable {
    var score: Int?
    var median_reaction_ms: Double?
    var mean_error_deg: Double?
    var clean: Int?
    var completed: Int?
    var best: Int?
}

struct DrillAxes: Decodable {
    var x: Double
    var y: Double
}

struct DrillPitchSize: Decodable {
    var width: Double
    var height: Double
}

struct ControllerDrillLive: Decodable {
    var running: Bool
    var phase: String
    var error: String?
    var rep: Int?
    var reps: Int?
    var pitch: DrillPitchSize?
    var current: DrillAxes?
    var players: [DrillPlayer]
    var target: String?
    var result: DrillResult?
    var axes: DrillAxes?
    var summary: DrillSummary?
}

@MainActor
final class DrillReader: ObservableObject {
    @Published private(set) var live: ControllerDrillLive?
    private let directory: URL
    private var timer: Timer?

    init(directory: URL) {
        self.directory = directory
    }

    func start() {
        guard timer == nil else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 60.0, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.poll() }
        }
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    private func poll() {
        let url = directory.appendingPathComponent("controller-drill.json")
        guard let data = try? Data(contentsOf: url),
              let decoded = try? JSONDecoder().decode(ControllerDrillLive.self, from: data) else {
            live = nil
            return
        }
        live = decoded
    }
}

func drillMillis(_ value: Double?) -> String {
    guard let value else { return "—" }
    return String(format: "%.0f ms", value)
}

func drillDegrees(_ value: Double?) -> String {
    guard let value else { return "—" }
    return String(format: "%.1f°", value)
}

func drillOutcomeColor(_ outcome: String?) -> Color {
    switch outcome {
    case "clean": return .green
    case "miss": return .orange
    default: return .secondary
    }
}

struct DrillPitch: View {
    var live: ControllerDrillLive?

    private let pitchWidth = 100.0
    private let pitchHeight = 68.0

    var body: some View {
        Canvas { context, size in
            let inset = 14.0
            let scale = min((size.width - inset * 2) / pitchWidth,
                            (size.height - inset * 2) / pitchHeight)
            let drawnWidth = pitchWidth * scale
            let drawnHeight = pitchHeight * scale
            let origin = CGPoint(x: (size.width - drawnWidth) / 2, y: (size.height - drawnHeight) / 2)

            func point(_ x: Double, _ y: Double) -> CGPoint {
                CGPoint(x: origin.x + x * scale, y: origin.y + (pitchHeight - y) * scale)
            }
            func unit(_ value: Double) -> CGFloat { CGFloat(value * scale) }

            let field = CGRect(origin: origin, size: CGSize(width: drawnWidth, height: drawnHeight))
            context.fill(Path(roundedRect: field, cornerRadius: 6),
                         with: .color(Color(red: 0.05, green: 0.17, blue: 0.11)))

            let line = Color.white.opacity(0.22)
            context.stroke(Path(roundedRect: field, cornerRadius: 6), with: .color(line), lineWidth: 1)
            var halfway = Path()
            halfway.move(to: point(0, 34))
            halfway.addLine(to: point(100, 34))
            context.stroke(halfway, with: .color(line), lineWidth: 1)
            context.stroke(Path(ellipseIn: CGRect(x: point(50, 34).x - unit(9.15), y: point(50, 34).y - unit(9.15),
                                                  width: unit(9.15) * 2, height: unit(9.15) * 2)),
                           with: .color(line), lineWidth: 1)
            for (low, high) in [(0.0, 16.0), (52.0, 68.0)] {
                let corner = point(28, high)
                var box = Path()
                box.addRect(CGRect(x: corner.x, y: corner.y,
                                   width: unit(44), height: unit(high - low)))
                context.stroke(box, with: .color(line), lineWidth: 1)
            }

            guard let live else {
                context.draw(Text("Start the drill to see the pitch")
                                .font(.system(size: 13)).foregroundStyle(.secondary),
                             at: CGPoint(x: size.width / 2, y: size.height / 2))
                return
            }

            for player in live.players where !player.target {
                let centre = point(player.x, player.y)
                context.fill(Path(ellipseIn: CGRect(x: centre.x - 4, y: centre.y - 4, width: 8, height: 8)),
                             with: .color(Color.white.opacity(0.35)))
                context.draw(Text(player.label).font(.system(size: 9, weight: .semibold))
                                .foregroundStyle(Color.white.opacity(0.55)),
                             at: CGPoint(x: centre.x, y: centre.y - 12))
            }
            for player in live.players where player.target {
                let centre = point(player.x, player.y)
                context.stroke(Path(ellipseIn: CGRect(x: centre.x - 11, y: centre.y - 11, width: 22, height: 22)),
                               with: .color(.cyan), lineWidth: 2)
                context.fill(Path(ellipseIn: CGRect(x: centre.x - 4, y: centre.y - 4, width: 8, height: 8)),
                             with: .color(.cyan))
                context.draw(Text(player.label).font(.system(size: 11, weight: .bold))
                                .foregroundStyle(Color.cyan),
                             at: CGPoint(x: centre.x, y: centre.y - 19))
            }

            if let current = live.current {
                let centre = point(current.x, current.y)
                context.fill(Path(ellipseIn: CGRect(x: centre.x - 5, y: centre.y - 5, width: 10, height: 10)),
                             with: .color(.white))
                context.draw(Text("you").font(.system(size: 9, weight: .semibold))
                                .foregroundStyle(Color.white.opacity(0.8)),
                             at: CGPoint(x: centre.x, y: centre.y + 14))

                if let axes = live.axes {
                    let tip = CGPoint(x: centre.x + CGFloat(axes.x) * 46,
                                      y: centre.y - CGFloat(axes.y) * 46)
                    var stick = Path()
                    stick.move(to: centre)
                    stick.addLine(to: tip)
                    context.stroke(stick, with: .color(.cyan.opacity(0.9)), lineWidth: 2)
                    context.fill(Path(ellipseIn: CGRect(x: tip.x - 3, y: tip.y - 3, width: 6, height: 6)),
                                 with: .color(.cyan))
                }
            }
        }
        .frame(height: 380)
        .background(.white.opacity(0.02), in: RoundedRectangle(cornerRadius: 12))
    }
}

struct DrillWorkspace: View {
    @ObservedObject var model: MonitorModel
    @StateObject private var reader: DrillReader

    init(model: MonitorModel) {
        _model = ObservedObject(wrappedValue: model)
        _reader = StateObject(wrappedValue: DrillReader(directory: model.directory))
    }

    private var info: ControllerInfo? { model.state?.controller }
    private var live: ControllerDrillLive? { reader.live }
    private var running: Bool { live?.running ?? info?.drill?.running ?? false }
    private var phase: String { live?.phase ?? info?.drill?.phase ?? "idle" }
    private var errorText: String? { live?.error ?? info?.drill?.error ?? info?.error }
    private var completed: Bool { phase == "complete" }
    private var stickHeld: Bool {
        guard let axes = live?.axes else { return false }
        return (axes.x * axes.x + axes.y * axes.y).squareRoot() >= 0.2
    }
    private var startDisabled: Bool {
        info?.device == nil || info?.blocked == true
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                header
                statusLine
                DrillPitch(live: live)
                prompt
                stats
                Text("Training reads the raw XInput interface, so close eFootball and any app using the controller before starting. It does not read the game, capture the screen, or save anything to match history.")
                    .font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            .padding(16)
        }
        .background(Color(red: 0.045, green: 0.06, blue: 0.085))
        .onAppear { reader.start() }
        .onDisappear { reader.stop() }
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            Label("Cursor switch training", systemImage: "scope").font(.title2.bold())
            Text("Flick the right stick toward the ring, measured from the highlighted player.")
                .font(.caption).foregroundStyle(.secondary)
            Spacer()
            if running {
                Button("Stop drill") {
                    model.send("controller_drill", fields: ["enabled": false])
                }
                .keyboardShortcut(.cancelAction)
            } else {
                Button(completed ? "Again" : "Start drill") {
                    model.send("controller_drill", fields: ["enabled": true])
                }
                .keyboardShortcut(.defaultAction)
                .disabled(startDisabled)
            }
        }
    }

    private var statusLine: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                if let device = info?.device {
                    Text(device.product).font(.caption).foregroundStyle(.secondary)
                    Text("Player-oriented direction").font(.caption).foregroundStyle(.secondary)
                } else {
                    Text(info?.error ?? "Reading the USB descriptors…").font(.caption)
                        .foregroundStyle(info?.error == nil ? Color.secondary : Color.orange)
                }
                Spacer(minLength: 0)
                if running {
                    Text("\(live?.rep ?? 0)/\(live?.reps ?? 20)").font(.caption.monospaced()).foregroundStyle(.secondary)
                }
            }
            if let message = info?.message, !running {
                Label(message, systemImage: "exclamationmark.triangle.fill")
                    .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            if let errorText {
                Label(errorText, systemImage: "xmark.octagon.fill")
                    .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder
    private var prompt: some View {
        if completed || phase == "complete" {
            VStack(alignment: .leading, spacing: 6) {
                Text("Session complete").font(.headline)
                Text("Score \(live?.summary?.score.map(String.init) ?? "—") · best rep \(live?.summary?.best.map(String.init) ?? "—") · clean \(live?.summary?.clean ?? 0)/\(live?.summary?.completed ?? 0)")
                    .font(.callout).foregroundStyle(.secondary)
            }
        } else if phase == "prompt", let target = live?.target {
            Text("Switch to \(target)").font(.title.bold())
        } else if phase == "sampling" {
            Text("Reading the flick…").font(.title3).foregroundStyle(.secondary)
        } else if let result = live?.result {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 10) {
                    Text("\(drillMillis(result.reaction_ms)) · \(drillDegrees(result.error_deg)) · \(result.score.map(String.init) ?? "—")")
                        .font(.title3.monospaced())
                    Text(result.outcome ?? "")
                        .font(.callout.bold())
                        .foregroundStyle(drillOutcomeColor(result.outcome))
                }
                if phase == "waiting" {
                    Text(stickHeld ? "Return the stick to centre for the next rep…" : "Next rep coming…")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        } else if phase == "waiting" {
            Text(stickHeld ? "Return the stick to centre for the next rep…" : "Next rep coming…")
                .font(.callout).foregroundStyle(.secondary)
        } else if running {
            Text("Get ready…").font(.callout).foregroundStyle(.secondary)
        } else {
            Text("Start a session: 20 reps, one highlighted teammate each, scored on reaction time and direction.")
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    private var stats: some View {
        let summary = live?.summary
        return HStack(alignment: .top, spacing: 14) {
            card("Session") {
                row("Reps done", "\(summary?.completed ?? 0)")
                row("Clean (≤22.5°)", "\(summary?.clean ?? 0)")
                row("Session score", summary?.score.map(String.init) ?? "—")
                row("Best rep", summary?.best.map(String.init) ?? "—")
            }
            card("Timing") {
                row("Median reaction", drillMillis(summary?.median_reaction_ms))
                row("Mean error", drillDegrees(summary?.mean_error_deg))
                row("Last reaction", drillMillis(live?.result?.reaction_ms))
                row("Last error", drillDegrees(live?.result?.error_deg))
            }
            Spacer(minLength: 0)
        }
    }

    private func card<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.headline)
            content()
        }
        .padding(14).frame(width: 260, alignment: .leading)
        .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }

    private func row(_ label: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            Spacer(minLength: 0)
            Text(value).font(.caption.monospaced())
        }
    }
}
