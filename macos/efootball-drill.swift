import SwiftUI

struct DrillPlayer: Decodable, Identifiable {
    var label: String
    var x: Double
    var y: Double
    var target: Bool

    var id: String { label }
}

struct DrillPoint: Decodable {
    var label: String
    var x: Double
    var y: Double
}

struct DrillHop: Decodable {
    var index: Int?
    var from: String?
    var to: String?
    var reaction_ms: Double?
    var error_deg: Double?
    var outcome: String?
}

struct DrillResult: Decodable {
    var outcome: String?
    var score: Int?
    var hops: Int?
    var par: Int?
    var duration_ms: Double?
    var reaction_ms: Double?
    var error_deg: Double?
    var max_error_deg: Double?
}

struct DrillSummary: Decodable {
    var score: Int?
    var best: Int?
    var completed: Int?
    var clean: Int?
    var median_reaction_ms: Double?
    var mean_error_deg: Double?
    var mean_hops: Double?
    var perfect_routes: Int?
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
    var start: DrillPoint?
    var current: DrillPoint?
    var path: [DrillPoint]?
    var players: [DrillPlayer]?
    var target: String?
    var hops: Int?
    var par: Int?
    var hop: DrillHop?
    var result: DrillResult?
    var axes: DrillAxes?
    var summary: DrillSummary?
}

@MainActor
final class DrillReader: ObservableObject {
    @Published private(set) var live: ControllerDrillLive?
    private let directory: URL
    private var timer: Timer?
    private var lastData: Data?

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
        let data = try? Data(contentsOf: url)
        if data == lastData { return }
        lastData = data
        guard let data,
              let decoded = try? JSONDecoder().decode(ControllerDrillLive.self, from: data) else {
            live = nil
            return
        }
        live = decoded
    }
}

func drillInt(_ value: Int?) -> String {
    value.map(String.init) ?? "—"
}

func drillMillis(_ value: Double?) -> String {
    guard let value else { return "—" }
    return String(format: "%.0f ms", value)
}

func drillSeconds(_ value: Double?) -> String {
    guard let value else { return "—" }
    return String(format: "%.2f s", value / 1000)
}

func drillDegrees(_ value: Double?) -> String {
    guard let value else { return "—" }
    let rounded = value.rounded()
    if abs(rounded - value) < 0.05 {
        return String(format: "%.0f°", rounded)
    }
    return String(format: "%.1f°", value)
}

func drillOneDecimal(_ value: Double?) -> String {
    guard let value else { return "—" }
    return String(format: "%.1f", value)
}

func drillOutcomeColor(_ outcome: String?) -> Color {
    switch outcome {
    case "clean": return .green
    case "rough": return .orange
    case "timeout": return .red
    default: return .secondary
    }
}

func drillHopColor(_ outcome: String?) -> Color {
    outcome == "switch" ? .cyan : .secondary
}

let drillTargetColor = Color(red: 1.0, green: 0.35, blue: 0.85)
let drillCurrentColor = Color(red: 1.0, green: 0.86, blue: 0.2)

func drillHopText(_ hop: DrillHop) -> String {
    let prefix = hop.index.map { "\($0) " } ?? ""
    if let to = hop.to {
        return "\(prefix)→ \(to) · \(drillMillis(hop.reaction_ms)) · \(drillDegrees(hop.error_deg))"
    }
    return "\(prefix)→ — · \(drillMillis(hop.reaction_ms))"
}

func drillResultLine(_ result: DrillResult, livePar: Int?) -> String {
    let hops = result.hops ?? 0
    let par = result.par ?? livePar ?? 0
    return "\(drillSeconds(result.duration_ms)) · \(hops)/\(par) hops · score \(drillInt(result.score))"
}

func drillOutcomeText(_ result: DrillResult, livePar: Int?) -> String {
    let outcome = result.outcome ?? ""
    guard outcome == "rough" else { return outcome }
    let par = result.par ?? livePar ?? 0
    if let hops = result.hops, par > 0, hops > par {
        return "rough · \(hops)/\(par) hops"
    }
    if let maxError = result.max_error_deg, maxError > 22.5 {
        return "rough · max flick error \(drillDegrees(maxError))"
    }
    return "rough · wasted flick"
}

struct DrillPitch: View {
    var live: ControllerDrillLive?

    var body: some View {
        Canvas { context, size in
            let pitchWidth = live?.pitch?.width ?? 100.0
            let pitchHeight = live?.pitch?.height ?? 68.0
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

            let players = live.players ?? []
            if players.isEmpty && live.current == nil {
                context.draw(Text("Start the drill to see the pitch")
                                .font(.system(size: 13)).foregroundStyle(.secondary),
                             at: CGPoint(x: size.width / 2, y: size.height / 2))
                return
            }

            if let path = live.path, path.count > 1 {
                var trail = Path()
                for (index, pointValue) in path.enumerated() {
                    let centre = point(pointValue.x, pointValue.y)
                    if index == 0 {
                        trail.move(to: centre)
                    } else {
                        trail.addLine(to: centre)
                    }
                }
                context.stroke(trail, with: .color(Color.white.opacity(0.18)), lineWidth: 1.5)
            }

            if let start = live.start {
                let centre = point(start.x, start.y)
                context.stroke(Path(ellipseIn: CGRect(x: centre.x - 7, y: centre.y - 7,
                                                      width: 14, height: 14)),
                               with: .color(Color.white.opacity(0.4)), lineWidth: 1)
            }

            for player in players where !player.target {
                let centre = point(player.x, player.y)
                context.fill(Path(ellipseIn: CGRect(x: centre.x - 4, y: centre.y - 4, width: 8, height: 8)),
                             with: .color(Color.white.opacity(0.35)))
                context.draw(Text(player.label).font(.system(size: 9, weight: .semibold))
                                .foregroundStyle(Color.white.opacity(0.55)),
                             at: CGPoint(x: centre.x, y: centre.y - 12))
            }
            for player in players where player.target {
                let centre = point(player.x, player.y)
                context.stroke(Path(ellipseIn: CGRect(x: centre.x - 11, y: centre.y - 11, width: 22, height: 22)),
                               with: .color(drillTargetColor), lineWidth: 3)
                context.fill(Path(ellipseIn: CGRect(x: centre.x - 4, y: centre.y - 4, width: 8, height: 8)),
                             with: .color(drillTargetColor))
                context.draw(Text(player.label).font(.system(size: 11, weight: .bold))
                                .foregroundStyle(drillTargetColor),
                             at: CGPoint(x: centre.x, y: centre.y - 19))
            }

            if let current = live.current {
                let centre = point(current.x, current.y)
                context.fill(Path(ellipseIn: CGRect(x: centre.x - 6, y: centre.y - 6, width: 12, height: 12)),
                             with: .color(drillCurrentColor))
                context.draw(Text("you").font(.system(size: 10, weight: .bold))
                                .foregroundStyle(drillCurrentColor),
                             at: CGPoint(x: centre.x, y: centre.y + 15))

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
    private var monitorFailed: Bool { model.error != nil && !model.engineRunning }
    private var running: Bool { !monitorFailed && (live?.running ?? info?.drill?.running ?? false) }
    private var phase: String { monitorFailed ? "error" : (live?.phase ?? info?.drill?.phase ?? "idle") }
    private var errorText: String? {
        if monitorFailed { return model.error }
        return live?.error ?? info?.drill?.error ?? info?.error
    }
    private var completed: Bool { phase == "complete" }
    private var stickHeld: Bool {
        guard let axes = live?.axes else { return false }
        return (axes.x * axes.x + axes.y * axes.y).squareRoot() >= 0.2
    }
    private var startDisabled: Bool {
        monitorFailed || info?.device == nil || info?.blocked == true
    }
    private var parSuffix: String {
        guard let par = live?.par else { return "" }
        return " · par \(par) hops"
    }
    private var resultHint: String {
        let last = (live?.rep ?? 0) >= (live?.reps ?? 20)
        if stickHeld {
            return last ? "Return the stick to centre, then press X (Cross/A) to finish…"
                        : "Return the stick to centre, then press X (Cross/A) for next rep…"
        }
        return last ? "Review the result — press X (Cross/A) to finish"
                    : "Review the result — press X (Cross/A) for next rep"
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                header
                statusLine
                DrillPitch(live: live)
                prompt
                stats
                Text("Training reads the raw XInput interface through libusb, so eFootball must be closed before starting. The 50° flick cone, 40-unit range and angle-plus-distance weighting are a model of the game's cursor selection, not the game itself. Press X (Cross / A) on the controller to start and to advance. Nothing is saved to match history or exported.")
                    .font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            .padding(16)
        }
        .background(Color(red: 0.045, green: 0.06, blue: 0.085))
        .onAppear {
            if model.activeTab == "training" {
                reader.start()
                armOnAppear()
            }
        }
        .onChange(of: model.activeTab) {
            if model.activeTab == "training" {
                reader.start()
                armOnAppear()
            } else {
                reader.stop()
                model.send("controller_drill", fields: ["enabled": false])
            }
        }
        .onChange(of: model.state?.controller?.blocked) { armIfAvailable() }
        .onChange(of: model.state?.controller?.device?.product_id) { armIfAvailable() }
        .onDisappear {
            reader.stop()
            model.send("controller_drill", fields: ["enabled": false])
        }
    }

    private func armOnAppear() {
        guard model.activeTab == "training" else { return }
        guard let info = model.state?.controller, info.device != nil, info.blocked != true else { return }
        model.send("controller_drill", fields: ["enabled": true])
    }

    private func armIfAvailable() {
        guard model.activeTab == "training" else { return }
        guard let info = model.state?.controller, info.device != nil, info.blocked != true else { return }
        let currentPhase = live?.phase ?? info.drill?.phase ?? "idle"
        if currentPhase == "stopped" { return }
        model.send("controller_drill", fields: ["enabled": true])
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            Label("Cursor switch training", systemImage: "scope").font(.title2.bold())
            Text("Flick the right stick; the cursor hops to the best-aligned teammate in the flick's cone and 40-unit range. Reach the magenta ring.")
                .font(.caption).foregroundStyle(.secondary)
            Spacer()
            if running {
                Button("Stop drill") {
                    model.send("controller_drill", fields: ["enabled": false])
                }
                .keyboardShortcut(.cancelAction)
            } else if phase == "ready" || phase == "complete" {
                Label("Listening for X", systemImage: "gamecontroller")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Button("Start drill") {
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
                    Text("Player-oriented").font(.caption).foregroundStyle(.secondary)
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
        if phase == "complete" {
            VStack(alignment: .leading, spacing: 6) {
                Text("Session complete").font(.headline)
                Text("Score \(drillInt(live?.summary?.score)) · best rep \(drillInt(live?.summary?.best)) · clean \(live?.summary?.clean ?? 0)/\(live?.summary?.completed ?? 0) · mean hops \(drillOneDecimal(live?.summary?.mean_hops)) · perfect routes \(live?.summary?.perfect_routes ?? 0)")
                    .font(.callout).foregroundStyle(.secondary)
                Text("Press X (Cross / A) on the controller to start again")
                    .font(.caption).foregroundStyle(.secondary)
            }
        } else if phase == "ready" {
            VStack(alignment: .leading, spacing: 6) {
                Text("Press X (Cross / A) on the controller to start").font(.title.bold())
                Text("\(live?.reps ?? 20) reps · review each result, then press X (Cross / A) for the next rep.")
                    .font(.callout).foregroundStyle(.secondary)
            }
        } else if phase == "prompt", let target = live?.target {
            VStack(alignment: .leading, spacing: 6) {
                Text("Switch to \(target)\(parSuffix)").font(.title.bold())
                if let hops = live?.hops, let par = live?.par, hops > 0 {
                    Text("hop \(hops)/\(par)").font(.caption.monospaced()).foregroundStyle(.secondary)
                }
                if let hop = live?.hop {
                    Text(drillHopText(hop)).font(.title3.monospaced())
                        .foregroundStyle(drillHopColor(hop.outcome))
                }
                if stickHeld {
                    Text("Return the stick to centre for the next flick…")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        } else if phase == "sampling" {
            Text("Reading the flick…").font(.title3).foregroundStyle(.secondary)
        } else if phase == "result", let result = live?.result {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 10) {
                    Text(drillResultLine(result, livePar: live?.par))
                        .font(.title3.monospaced())
                    Text(drillOutcomeText(result, livePar: live?.par))
                        .font(.callout.bold())
                        .foregroundStyle(drillOutcomeColor(result.outcome))
                }
                if let reaction = result.reaction_ms, let error = result.error_deg {
                    Text("mean \(drillMillis(reaction)) · \(drillDegrees(error))")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Text(resultHint)
                    .font(.caption).foregroundStyle(.secondary)
            }
        } else if phase == "waiting" {
            if running {
                Text(stickHeld ? "Return the stick to centre for the first rep…" : "Get ready…")
                    .font(.callout).foregroundStyle(.secondary)
            } else {
                Text("Press X (Cross / A) on the controller to start a session: 20 reps, flick the right stick to reach the highlighted teammate; the cursor hops to the best-aligned teammate in the flick's cone and 40-unit range. Review each result, then press X (Cross / A) for the next rep.")
                    .font(.callout).foregroundStyle(.secondary)
            }
        } else if phase == "stopped" {
            Text("Session stopped. Press Start drill to listen for X again.").font(.callout).foregroundStyle(.secondary)
        } else if phase == "error" {
            Text("The drill stopped. Resolve the error above, then start again.")
                .font(.callout).foregroundStyle(.secondary)
        } else if running {
            Text("Get ready…").font(.callout).foregroundStyle(.secondary)
        } else {
            Text("Start a session: 20 reps, flick the right stick to reach the highlighted teammate; the cursor hops to the best-aligned teammate in the flick's cone and 40-unit range.")
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    private var stats: some View {
        let summary = live?.summary
        return HStack(alignment: .top, spacing: 14) {
            card("Session") {
                row("Reps done", "\(summary?.completed ?? 0)")
                row("Clean (≤22.5°)", "\(summary?.clean ?? 0)")
                row("Session score", drillInt(summary?.score))
                row("Best rep", drillInt(summary?.best))
                row("Mean hops", drillOneDecimal(summary?.mean_hops))
                row("Perfect routes", "\(summary?.perfect_routes ?? 0)")
            }
            card("Timing") {
                row("Rep", "\(live?.rep ?? 0)/\(live?.reps ?? 20)")
                row("Median reaction", drillMillis(summary?.median_reaction_ms))
                row("Mean error", drillDegrees(summary?.mean_error_deg))
                row("Last rep reaction", drillMillis(live?.result?.reaction_ms))
                row("Last rep error", drillDegrees(live?.result?.error_deg))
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
