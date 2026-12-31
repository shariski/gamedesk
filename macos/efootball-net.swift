import AppKit
import SwiftUI
import Charts

struct ProbePoint: Decodable, Identifiable {
    var at: Double
    var ms: Double?
    var id: Double { at }
}
struct Probe: Decodable {
    var samples: Int
    var replies: Int
    var latest_ms: Double?
    var median_ms: Double?
    var p95_ms: Double?
    var max_ms: Double?
    var rtt_variation_ms: Double?
    var unanswered_percent: Double?
    var series: [ProbePoint]
}
struct Location: Decodable {
    var provider: String
    var region: String?
    var city: String?
    var confidence: String
}
struct Flow: Decodable, Identifiable {
    var id: String
    var protocolName: String
    var local: String?
    var local_ip: String?
    var local_port: Int?
    var remote_ip: String
    var remote_port: Int
    var location: Location
    var source: String
    var incoming_pps: Double?
    var outgoing_pps: Double?
    var incoming_gap_p95_ms: Double?
    var incoming_gap_max_ms: Double?
    var kernel_tcp_rtt_ms: Double?
    var interface: String?
    var candidate: Bool
    var candidate_reason: String
    var role: String?
    var connection_count: Int?
    var localLabel: String {
        if let local { return local }
        if let local_ip, let local_port { return "\(local_ip):\(local_port)" }
        return "—"
    }
    enum CodingKeys: String, CodingKey {
        case id, local, local_ip, local_port, remote_ip, remote_port, location, source
        case incoming_pps, outgoing_pps, incoming_gap_p95_ms, incoming_gap_max_ms
        case kernel_tcp_rtt_ms, interface, candidate, candidate_reason, role, connection_count
        case protocolName = "protocol"
    }
}
struct Game: Decodable { var pid: Int; var name: String }
struct NetworkInfo: Decodable { var interface: String?; var gateway: String?; var addresses: [String] }
struct CaptureInfo: Decodable { var status: String; var error: String? }
struct Traffic: Decodable { var incoming_bps: Double; var outgoing_bps: Double }
struct Marker: Decodable, Identifiable {
    var at: Double
    var label: String
    var target: String?
    var id: Double { at }
}
struct Session: Decodable, Identifiable {
    var id: String
    var started_at: Double
    var ended_at: Double?
    var label: String
    var markers: [Marker]
    var probes: [String: Probe]?
    var activities: [ActivityInterval]?
    var source: String?
    var wifi_label: String?
    var connection_transport: String?
}
struct NetworkBaseline: Decodable, Identifiable {
    var id: String
    var interface: String
    var name: String
    var address: String
    var target: String
    var scope: String
    var stats: Probe
}
struct Route: Decodable { var target: String; var text: String; var note: String }
struct PhoneDevice: Decodable {
    var at: Double
    var process_at: Double?
    var graphics_at: Double?
    var health_at: Double?
    var cpu_percent: Double?
    var rss_bytes: Double?
    var display_fps: Double?
    var gpu_device_percent: Double?
    var battery_temperature_c: Double?
    var battery_percent: Double?
    var battery_charging: Bool?
    var wifi_channel: Double?
    var wifi_width_mhz: Double?
    var developer_mode: Bool?
}
struct VideoRecording: Decodable {
    var enabled: Bool
    var phase: String
    var recording_id: String?
    var error: String?

    var label: String {
        switch phase {
        case "starting": return "Starting video recording…"
        case "recording": return "Recording match video"
        case "stopping": return "Finishing video recording…"
        case "recovering": return "Resuming interrupted video…"
        case "external": return "Manual recording active"
        case "stopped": return "Recording stopped for this match"
        case "error": return "Video recording needs attention"
        default: return enabled ? "Waiting for match UDP" : "Automatic video recording off"
        }
    }

    var isActive: Bool {
        ["starting", "recording", "stopping", "recovering"].contains(phase)
    }
}
struct UploadControlStatus: Decodable, Sendable {
    var held: Bool
    var scheduled: Int?
    var deferred: Int?
}
struct ControllerDeviceInfo: Decodable {
    var product: String
    var vendor_id: String
    var product_id: String
    var speed: String
    var speed_label: String
    var interface_number: Int
    var endpoint: String
    var packet_size: Int
    var interval_us: Int
    var max_rate_hz: Double
}
struct ControllerTestState: Decodable {
    var running: Bool
    var error: String?
    var started_at: Double?
}
struct ControllerDrillStatus: Decodable {
    var running: Bool
    var phase: String
    var error: String?
    var rep: Int?
    var reps: Int?
}
struct ControllerInfo: Decodable {
    var available: Bool
    var error: String?
    var blocked: Bool
    var owner: String?
    var message: String?
    var device: ControllerDeviceInfo?
    var test: ControllerTestState?
    var drill: ControllerDrillStatus?
}
struct Status: Decodable {
    var updated_at: Double
    var running: Bool
    var game: Game?
    var session: Session?
    var network: NetworkInfo
    var baselines: [NetworkBaseline]?
    var phone_device: PhoneDevice?
    var auxiliary_port443_pps: Double?
    var traffic: Traffic
    var capture: CaptureInfo
    var flows: [Flow]
    var selected_host: String?
    var selected_flow: Flow?
    var probe: Probe?
    var gateway_probe: Probe?
    var route: Route?
    var tracing: Bool
    var error: String?
    var cloud_ranges_updated: String?
    var research_revision: Int?
    var video_recording: VideoRecording?
    var controller: ControllerInfo?
}

func ms(_ value: Double?) -> String {
    guard let value else { return "—" }
    return String(format: "%.1f", value)
}
func bytes(_ value: Double) -> String {
    if value >= 1_000_000 { return String(format: "%.2f MB/s", value / 1_000_000) }
    if value >= 1000 { return String(format: "%.1f KB/s", value / 1000) }
    return String(format: "%.0f B/s", value)
}
func clockTime(_ timestamp: Double) -> String {
    Date(timeIntervalSince1970: timestamp).formatted(date: .omitted, time: .standard)
}
func networkProviderName(_ provider: String?) -> String {
    let name = provider?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    switch name {
    case "Amazon Web Services": return "AWS"
    case "Google Cloud": return "Google Cloud (GCP)"
    case "", "Unclassified network": return "Unknown provider"
    default: return name
    }
}
func networkLocationLabel(city: String?, provider: String?) -> String {
    let region = city?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    return "\(region.isEmpty ? "Unknown region" : region) · \(networkProviderName(provider))"
}

@MainActor
final class MonitorModel: ObservableObject {
    @Published var state: Status?
    @Published var error: String?
    @Published var history: [Session] = []
    @Published var matches: [MatchRecord] = []
    @Published var historySelection: Session?
    @Published var appActive = true
    @Published var activeTab = "history"
    @Published var requestedMatchID: String?
    @Published var mobileNetworkLabel = ""
    @Published var mobileTransport = "wifi"
    @Published private(set) var uploadsHeld = false
    @Published private(set) var changingUploads = false
    @Published private(set) var uploadMessage: String?
    @Published private(set) var uploadError: String?
    @Published var matchNote = ""
    @Published private(set) var mergeMessage: String?
    @Published private(set) var mergeError: String?
    @Published private(set) var merging = false
    @Published private(set) var savingNote = false
    @Published private(set) var clipButtonStatus = "Clip button: starting…"
    private var clipButtonListener: ClipButtonListener?
    private var clipCooldown = ClipButtonCooldown(seconds: 3)
    private let clipFeedback = ClipFeedbackController()
    let directory: URL
    let isMobile: Bool
    private let uploadControlFile = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent(".config/gamedesk/upload-control.json")
    private var process: Process?
    private var input: Pipe?
    private var timer: Timer?
    private var lastRead: Date?
    private var historySignature = ""

    init(isMobile: Bool = false) {
        self.isMobile = isMobile
        let root = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/eFootball Net", isDirectory: true)
        directory = isMobile ? root.appendingPathComponent("mobile", isDirectory: true) : root
        if isMobile {
            activeTab = "live"
            appActive = false
            mobileNetworkLabel = UserDefaults.standard.string(forKey: "iPhoneNetworkLabel") ?? ""
            let transport = UserDefaults.standard.string(forKey: "iPhoneConnectionTransport") ?? "wifi"
            mobileTransport = ["wifi", "usb"].contains(transport) ? transport : "wifi"
            loadHistory()
        } else {
            refreshUploadControl()
        }
    }

    var engineRunning: Bool { process?.isRunning == true }

    func start() {
        guard process?.isRunning != true else { return }
        if ProcessInfo.processInfo.arguments.contains("--history-only") {
            timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                Task { @MainActor in self?.refresh() }
            }
            refresh()
            return
        }
        guard let resources = Bundle.main.resourceURL,
              let python = Bundle.main.object(forInfoDictionaryKey: "EFootballNetPython") as? String else {
            error = "Installation is incomplete. Please run the installer again."
            return
        }
        let task = Process()
        task.executableURL = URL(fileURLWithPath: python)
        if isMobile {
            let label = mobileNetworkLabel.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !label.isEmpty, label.count <= 100 else {
                error = "Enter a connection label before starting a recording."
                return
            }
            UserDefaults.standard.set(label, forKey: "iPhoneNetworkLabel")
            UserDefaults.standard.set(mobileTransport, forKey: "iPhoneConnectionTransport")
            task.arguments = ["-B", "-m", "efootball_net.mobile", "--app", "--directory", directory.path,
                              "--network-label", label, "--transport", mobileTransport]
        } else {
            task.arguments = ["-B", "-m", "efootball_net.monitor", "watch", "--app", "--directory", directory.path]
        }
        task.currentDirectoryURL = resources
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONPATH"] = resources.path
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        task.environment = environment
        let stdin = Pipe()
        task.standardInput = stdin
        task.standardOutput = Pipe()
        let stderrPipe = Pipe()
        task.standardError = stderrPipe
        task.terminationHandler = { [weak self] completed in
            let data = stderrPipe.fileHandleForReading.readDataToEndOfFile()
            let message = String(data: data, encoding: .utf8) ?? ""
            Task { @MainActor in
                guard let self else { return }
                self.clipButtonListener?.stop()
                self.clipButtonListener = nil
                self.clipFeedback.stop()
                self.clipButtonStatus = "Clip button unavailable — monitor stopped"
                if self.appActive && completed.terminationStatus != 0 {
                    self.error = message.isEmpty ? "The monitor stopped. Close and reopen the app." : message
                }
            }
        }
        do {
            try task.run()
            process = task
            input = stdin
            appActive = true
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
        refresh()
        if !isMobile {
            clipButtonListener?.stop()
            clipButtonListener = nil
            let listener = ClipButtonListener(
                onPress: { [weak self] in
                    self?.handleClipButtonPress()
                },
                onStatus: { [weak self] availability in
                    self?.clipButtonStatus = Self.clipButtonStatusText(availability)
                    self?.updateClipFeedback()
                })
            clipButtonListener = listener
            listener.start()
            updateClipFeedback()
        }
    }

    private static func clipButtonStatusText(_ availability: ClipButtonAvailability) -> String {
        switch availability {
        case .starting: return "Clip button: starting…"
        case .ready: return "Clip button ready (T1 · Ctrl+Shift+F12)"
        case .unavailable(let message): return "Clip button unavailable — \(message)"
        }
    }

    private func handleClipButtonPress() {
        guard !isMobile else { return }
        guard isFresh, state?.session != nil else {
            clipFeedback.noSession()
            return
        }
        guard clipCooldown.accept(at: Date()) else {
            clipFeedback.cooldown()
            return
        }
        send("mark", fields: ["label": "Clip", "source": "controller"])
        clipFeedback.marked()
    }

    private func updateClipFeedback() {
        guard !isMobile else { return }
        clipFeedback.update(sessionActive: isFresh && state?.session != nil,
                            status: clipButtonListener?.status ?? .starting)
    }

    func refresh() {
        if !isMobile { refreshUploadControl() }
        do {
            let data = try Data(contentsOf: directory.appendingPathComponent("status.json"))
            let status = try JSONDecoder().decode(Status.self, from: data)
            let previousResearch = state?.research_revision
            state = status
            if let previousResearch, previousResearch != status.research_revision {
                NotificationCenter.default.post(name: Notification.Name("EFootballNetResearchChanged"), object: nil)
            }
            lastRead = Date()
            let signature = (status.session?.id ?? "closed") + (status.session?.activities ?? []).map {
                "\($0.id):\($0.end.map(String.init(describing:)) ?? "active")"
            }.joined(separator: "|")
            if signature != historySignature {
                historySignature = signature
                loadHistory()
            }
            updateClipFeedback()
        } catch {
            if lastRead != nil { self.error = "Cannot read monitor status: \(error.localizedDescription)" }
        }
    }

    var isFresh: Bool {
        guard let state else { return false }
        return state.running && Date().timeIntervalSince1970 - state.updated_at < 10
    }

    func send(_ action: String, fields: [String: Any] = [:]) {
        guard let process, process.isRunning, let input else { return }
        var object = fields
        object["action"] = action
        guard var data = try? JSONSerialization.data(withJSONObject: object) else { return }
        data.append(10)
        do { try input.fileHandleForWriting.write(contentsOf: data) }
        catch { self.error = "Could not send command: \(error.localizedDescription)" }
    }

    private func refreshUploadControl() {
        let held = (try? Data(contentsOf: uploadControlFile))
            .flatMap { try? JSONDecoder().decode(UploadControlStatus.self, from: $0) }?.held ?? false
        if uploadsHeld != held {
            uploadsHeld = held
            uploadMessage = nil
        }
    }

    func setUploadHold(_ held: Bool) {
        guard !changingUploads else { return }
        changingUploads = true
        uploadMessage = nil
        uploadError = nil
        Task {
            defer { changingUploads = false }
            do {
                let result = try await Task.detached(priority: .userInitiated) {
                    try Self.runUploadControl(held ? "hold" : "resume")
                }.value
                uploadsHeld = result.held
                if let scheduled = result.scheduled, let deferred = result.deferred {
                    if scheduled == 0 && deferred == 0 {
                        uploadMessage = "No automatic uploads pending."
                    } else if deferred == 0 {
                        uploadMessage = "Scheduled: \(scheduled)"
                    } else {
                        uploadMessage = "Scheduled: \(scheduled) · Waiting for retry: \(deferred)"
                    }
                }
            } catch {
                refreshUploadControl()
                uploadError = error.localizedDescription
            }
        }
    }

    func mergeSession() {
        guard !merging else { return }
        merging = true
        mergeMessage = nil
        mergeError = nil
        let session = state?.session?.id
        if session != nil {
            send("close_session")
        }
        Task {
            defer { merging = false }
            do {
                let arguments = session.map { ["record", "merge", "--session", $0] }
                    ?? ["record", "merge", "--all-pending"]
                _ = try await Task.detached(priority: .userInitiated) {
                    try Self.runRecordCommand(arguments)
                }.value
                mergeMessage = session == nil ? "Merging every finished session."
                    : "Session closed. Starting a new session and merging the previous matches."
            } catch {
                mergeError = error.localizedDescription
            }
        }
    }

    func saveMatchNote() {
        let note = matchNote.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !note.isEmpty, let recording = state?.video_recording?.recording_id, !savingNote else { return }
        savingNote = true
        mergeMessage = nil
        mergeError = nil
        Task {
            defer { savingNote = false }
            do {
                _ = try await Task.detached(priority: .userInitiated) {
                    try Self.runRecordCommand(["record", "note", recording, note])
                }.value
                matchNote = ""
                mergeMessage = "Match result saved for the chapter list."
            } catch {
                mergeError = error.localizedDescription
            }
        }
    }

    nonisolated private static func runRecordCommand(_ arguments: [String]) throws -> String {
        let command = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/gamedesk")
        guard FileManager.default.isExecutableFile(atPath: command.path) else {
            throw CocoaError(.fileNoSuchFile, userInfo: [
                NSLocalizedDescriptionKey: "The local GameDesk recorder is not installed."
            ])
        }
        let process = Process()
        let output = Pipe()
        process.executableURL = command
        process.arguments = arguments
        process.standardOutput = output
        process.standardError = output
        try process.run()
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        let text = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        if process.terminationStatus != 0 {
            throw CocoaError(.fileWriteUnknown, userInfo: [
                NSLocalizedDescriptionKey: text.isEmpty ? "The recording command failed." : text
            ])
        }
        return text
    }

    nonisolated private static func runUploadControl(_ operation: String) throws -> UploadControlStatus {
        let command = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/gamedesk")
        guard FileManager.default.isExecutableFile(atPath: command.path) else {
            throw CocoaError(.fileNoSuchFile, userInfo: [
                NSLocalizedDescriptionKey: "The local GameDesk recorder is not installed."
            ])
        }
        let process = Process()
        let output = Pipe()
        process.executableURL = command
        process.arguments = ["record", "upload-control", operation]
        process.standardOutput = output
        process.standardError = output
        try process.run()
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        if process.terminationStatus != 0 {
            let detail = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            throw CocoaError(.fileWriteUnknown, userInfo: [
                NSLocalizedDescriptionKey: detail.isEmpty ? "Could not update YouTube upload settings." : detail
            ])
        }
        return try JSONDecoder().decode(UploadControlStatus.self, from: data)
    }

    @discardableResult func stop() -> Process? {
        appActive = false
        clipButtonListener?.stop()
        clipButtonListener = nil
        clipFeedback.stop()
        timer?.invalidate()
        timer = nil
        send("stop")
        try? input?.fileHandleForWriting.close()
        input = nil
        guard let process, process.isRunning else { return nil }
        // The desktop engine finishes its owned recording before exiting.
        if isMobile {
            DispatchQueue.global().asyncAfter(deadline: .now() + 4) {
                if process.isRunning { process.terminate() }
            }
            DispatchQueue.global().async { [weak self] in
                process.waitUntilExit()
                Task { @MainActor in self?.refresh(); self?.loadHistory() }
            }
        }
        return process
    }

    func openFolder() {
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        NSWorkspace.shared.open(directory)
    }

    func loadHistory() {
        let root = directory.appendingPathComponent("sessions")
        let folders = (try? FileManager.default.contentsOfDirectory(at: root,
                        includingPropertiesForKeys: nil)) ?? []
        history = folders.compactMap { folder -> Session? in
            guard let data = try? Data(contentsOf: folder.appendingPathComponent("summary.json")) else { return nil }
            return try? JSONDecoder().decode(Session.self, from: data)
        }.sorted { $0.started_at > $1.started_at }
        matches = history.flatMap { session -> [MatchRecord] in
            let path = root.appendingPathComponent("\(session.id)/match_annotations.json")
            let annotations = (try? Data(contentsOf: path)).flatMap {
                try? JSONDecoder().decode([String: MatchAnnotation].self, from: $0)
            } ?? [:]
            return (session.activities ?? []).map { activity in
                let label = resolvedMatchMode(activity, annotation: annotations[activity.id])
                return MatchRecord(sessionID: session.id, activity: activity, mode: label.mode, modeSource: label.source,
                                   experience: annotations[activity.id]?.experience, networkLabel: session.wifi_label,
                                   transport: session.connection_transport)
            }
        }.sorted { $0.activity.start > $1.activity.start }
    }

    func export() {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "efootball-net-\(Int(Date().timeIntervalSince1970)).json"
        panel.allowedContentTypes = [.json]
        guard panel.runModal() == .OK, let destination = panel.url else { return }
        do {
            let data = try Data(contentsOf: directory.appendingPathComponent("status.json"))
            let object = try JSONSerialization.jsonObject(with: data)
            let formatted = try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys])
            try formatted.write(to: destination, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destination.path)
        } catch { self.error = "Export failed: \(error.localizedDescription)" }
    }
}

struct Metric: View {
    var title: String
    var value: String
    var unit: String = "ms"
    var footnote: String
    var accent = Color.cyan
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                Text(value).font(.system(size: 29, weight: .semibold, design: .rounded)).monospacedDigit()
                Text(unit).font(.caption).foregroundStyle(.secondary)
            }.foregroundStyle(accent)
            Text(footnote).font(.system(size: 10)).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(14)
            .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }
}

struct LatencyChart: View {
    var probe: Probe?
    var markers: [Marker]
    var body: some View {
        if let probe, !probe.series.isEmpty {
            let maximum = max(20, (probe.max_ms ?? 20) * 1.15)
            Chart {
                ForEach(probe.series) { point in
                    if let value = point.ms {
                        let segment = probe.series.prefix { $0.at < point.at }.filter { $0.ms == nil }.count
                        LineMark(x: .value("Time", Date(timeIntervalSince1970: point.at)),
                                 y: .value("RTT (ms)", value), series: .value("Segment", segment))
                            .foregroundStyle(Color.cyan).lineStyle(StrokeStyle(lineWidth: 2))
                        PointMark(x: .value("Time", Date(timeIntervalSince1970: point.at)),
                                  y: .value("RTT (ms)", value))
                            .foregroundStyle(Color.cyan).symbolSize(8)
                    } else {
                        PointMark(x: .value("Time", Date(timeIntervalSince1970: point.at)),
                                  y: .value("Unanswered", maximum * 0.95))
                            .foregroundStyle(Color.orange).symbol(.cross).symbolSize(35)
                    }
                }
                ForEach(markers.filter { $0.at >= (probe.series.first?.at ?? 0) }) { marker in
                    RuleMark(x: .value("Marker", Date(timeIntervalSince1970: marker.at)))
                        .foregroundStyle(.purple.opacity(0.7))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
            }.chartYScale(domain: 0...maximum)
                .chartXAxis { AxisMarks(values: .automatic(desiredCount: 5)) }
                .chartYAxis { AxisMarks(position: .leading) }
                .frame(height: 155)
                .accessibilityLabel("ICMP probe RTT chart for the selected IP")
        } else {
            VStack(spacing: 10) {
                Image(systemName: "waveform.path").font(.system(size: 30)).foregroundStyle(.cyan.opacity(0.55))
                Text("The chart starts when a destination is selected.").foregroundStyle(.secondary)
                Text("Active bidirectional UDP is a candidate. You can also select a connection manually.")
                    .font(.caption).foregroundStyle(.tertiary)
            }.frame(maxWidth: .infinity).frame(height: 155)
        }
    }
}

struct Dashboard: View {
    @ObservedObject var model: MonitorModel
    private var state: Status? { model.state }
    private var gameActive: Bool { model.isFresh && state?.game != nil }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HStack(alignment: .center) {
                    Image(systemName: "network").font(.system(size: 27)).foregroundStyle(.cyan)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("eFootball Net").font(.title2.bold())
                        Text("Understand your match connection.").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Circle().fill(gameActive ? Color.mint : Color.orange).frame(width: 8, height: 8)
                    Text(model.isMobile ? (state?.capture.status == "running" ? "iPhone capture active" : (model.isFresh ? "Connecting iPhone" : "iPhone monitor stopped")) :
                         (gameActive ? "Game detected" : (model.isFresh ? "Waiting for game" : "Monitor offline")))
                        .font(.callout)
                    Button { model.activeTab = "history" } label: { Label("History", systemImage: "clock") }
                    Button { model.export() } label: { Image(systemName: "square.and.arrow.up") }
                        .help("Export the current status and recent chart as JSON").disabled(state == nil)
                }

                if let error = model.error ?? state?.error {
                    Label(error, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.orange)
                        .textSelection(.enabled)
                }

                if !model.isMobile {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Toggle("Automatically record match video", isOn: Binding(
                                get: { state?.video_recording?.enabled ?? false },
                                set: { model.send("auto_record", fields: ["enabled": $0]) }
                            )).toggleStyle(.switch).disabled(!model.isFresh)
                            Spacer()
                            Label(state?.video_recording?.label ?? "Automatic video recording off",
                                  systemImage: state?.video_recording?.phase == "recording" ? "record.circle.fill" : "video")
                                .foregroundStyle(state?.video_recording?.phase == "recording" ? Color.red : Color.secondary)
                        }
                        Text("Starts with detected match UDP. Stops after 15 seconds of quiet traffic or when monitoring ends.")
                            .font(.caption).foregroundStyle(.secondary)
                        if state?.video_recording?.enabled == true && state?.capture.status != "running" {
                            Text("Enable packet details to detect match UDP. macOS may request administrator permission.")
                                .font(.caption).foregroundStyle(.orange)
                        }
                        if let error = state?.video_recording?.error {
                            Text(error).font(.caption).foregroundStyle(.orange).textSelection(.enabled)
                        }
                        HStack {
                            Toggle("Hold YouTube uploads", isOn: Binding(
                                get: { model.uploadsHeld },
                                set: { model.setUploadHold($0) }
                            )).toggleStyle(.switch)
                            Spacer()
                            Button { model.setUploadHold(false) } label: {
                                Label("Sync & Resume", systemImage: "arrow.clockwise")
                            }
                        }
                        .disabled(model.changingUploads)
                        if let message = model.uploadError ?? model.uploadMessage {
                            Text(message).font(.caption).foregroundStyle(model.uploadError == nil ? .secondary : Color.orange)
                                .textSelection(.enabled)
                        } else if model.uploadsHeld {
                            Text("Recordings stay on this Mac. Active transfers pause after the current request.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        HStack {
                            Button { model.mergeSession() } label: {
                                Label("Close session & upload", systemImage: "rectangle.stack.badge.plus")
                            }
                            .disabled(!model.isFresh || state?.video_recording?.isActive == true || model.merging)
                            .help("Merge every match from the current eFootball Net session into one Unlisted video.")
                            Spacer()
                        }
                        HStack {
                            TextField("Result, e.g. vs Budi 2-1", text: $model.matchNote)
                                .textFieldStyle(.roundedBorder)
                                .disabled(state?.video_recording?.recording_id == nil || model.savingNote)
                            Button("Save result") { model.saveMatchNote() }
                                .disabled(model.matchNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                          || state?.video_recording?.recording_id == nil || model.savingNote)
                        }
                        if let message = model.mergeError ?? model.mergeMessage {
                            Text(message).font(.caption).foregroundStyle(model.mergeError == nil ? .secondary : Color.orange)
                                .textSelection(.enabled)
                        }
                    }
                }

                HStack(alignment: .top) {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(state?.selected_flow?.candidate == true ? "MATCH CONNECTION CANDIDATE" : "SELECTED CONNECTION")
                            .font(.system(size: 10, weight: .semibold)).tracking(1.4).foregroundStyle(.secondary)
                        Text(state?.selected_flow?.location.city ?? (state?.selected_host == nil ?
                             (gameActive ? "Waiting for match traffic" : "Waiting for game") : "Region unavailable"))
                            .font(.system(size: 28, weight: .semibold, design: .rounded))
                        if let location = state?.selected_flow?.location {
                            Text(networkProviderName(location.provider))
                                .font(.callout.weight(.medium)).foregroundStyle(.cyan)
                        }
                        Text(state?.selected_host.map { "\($0):\(state?.selected_flow?.remote_port ?? 0)" }
                             ?? (gameActive ? "Menu and background connections appear below." : "Start your game to begin monitoring."))
                            .font(.callout.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                        if let flow = state?.selected_flow {
                            Text("\(flow.protocolName) · \(flow.source)")
                                .font(.caption).foregroundStyle(.secondary)
                            Text("\(flow.localLabel) → \(flow.remote_ip):\(String(flow.remote_port))")
                                .font(.caption.monospaced()).textSelection(.enabled)
                        }
                    }
                    Spacer()
                    VStack(alignment: .trailing, spacing: 8) {
                        Text("\(state?.selected_flow?.interface ?? state?.network.interface ?? "—")  ·  \(state?.selected_flow?.interface == nil ? "default interface" : "observed interface")").font(.caption)
                        Text("↓ \(bytes(state?.traffic.incoming_bps ?? 0))   ↑ \(bytes(state?.traffic.outgoing_bps ?? 0))")
                            .font(.caption.monospaced()).foregroundStyle(.secondary)
                        Text(model.isMobile ? (model.mobileTransport == "usb" ? "iPhone eFootball USB network traffic" : "iPhone eFootball Wi-Fi traffic · USB capture") : "Traffic for the entire game process").font(.system(size: 10)).foregroundStyle(.tertiary)
                        Button(state?.capture.status == "running" ? "Disable packet details" :
                               (state?.capture.status == "starting" ? "Connecting…" : (model.isMobile ? "Retry iPhone capture" : "Enable packet details…"))) {
                            model.send(state?.capture.status == "running" ? "capture_off" : "capture")
                        }.disabled(!gameActive || state?.capture.status == "starting")
                        .help(model.isMobile ? "Capture the selected network from the paired iPhone over USB." : "macOS may request an administrator password to observe packet headers for the game process.")
                    }
                }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
                    .background(LinearGradient(colors: [.cyan.opacity(0.12), .blue.opacity(0.06)],
                                                startPoint: .topLeading, endPoint: .bottomTrailing),
                                in: RoundedRectangle(cornerRadius: 16))

                HStack(spacing: 10) {
                    Metric(title: model.isMobile ? "Mac probe RTT" : "Median RTT", value: ms(state?.probe?.median_ms), footnote: model.isMobile ? "Mac default route · not iPhone RTT" : "ICMP probe · up to 120 samples")
                    Metric(title: "p95 RTT", value: ms(state?.probe?.p95_ms), footnote: "95th percentile of probe replies")
                    Metric(title: "RTT variation", value: ms(state?.probe?.rtt_variation_ms), footnote: "Median change between adjacent replies")
                    Metric(title: "Unanswered probes", value: ms(state?.probe?.unanswered_percent), unit: "%",
                           footnote: "Not the game packet loss rate", accent: .orange)
                }

                VStack(alignment: .leading, spacing: 13) {
                    HStack {
                        Text(model.isMobile ? "Mac probe to destination" : "Destination latency").font(.headline)
                        Text("ICMP · approximately the last 4 minutes").font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Text("\(model.isMobile ? "Mac → gateway" : "LAN gateway")  \(ms(state?.gateway_probe?.latest_ms)) ms")
                            .font(.caption.monospaced()).foregroundStyle(.secondary)
                    }
                    LatencyChart(probe: state?.probe, markers: state?.session?.markers ?? [])
                    HStack {
                        Text("Orange ×: unanswered probe   ·   purple line: marker")
                            .font(.system(size: 10)).foregroundStyle(.secondary)
                        Spacer()
                        Button("Kickoff") { model.send("mark", fields: ["label": "Kickoff"]) }.disabled(!gameActive)
                        Button("Felt lag") { model.send("mark", fields: ["label": "Felt lag"]) }
                            .tint(.purple).disabled(!gameActive)
                        Button("Finish") { model.send("mark", fields: ["label": "Finish"]) }.disabled(!gameActive)
                    }
                }.padding(18).background(.white.opacity(0.025), in: RoundedRectangle(cornerRadius: 14))

                if let flow = state?.selected_flow, let gap = flow.incoming_gap_p95_ms {
                    HStack {
                        Label("Incoming packet gap p95 \(ms(gap)) ms", systemImage: "arrow.down")
                        Spacer()
                        Text("↓ \(ms(flow.incoming_pps))/s   ↑ \(ms(flow.outgoing_pps))/s")
                        Spacer()
                        Text("Game packet loss: unavailable")
                    }.font(.caption.monospaced()).foregroundStyle(.secondary)
                }

                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text(model.isMobile ? "iPhone game connections" : "Process connections").font(.headline)
                        Text("\(state?.flows.count ?? 0)").foregroundStyle(.secondary)
                        Spacer()
                        Button("Auto select") { model.send("select", fields: ["host": NSNull()]) }
                        Button(state?.tracing == true ? "Tracing…" : "Trace route") { model.send("trace") }
                            .disabled(state?.selected_host == nil || state?.tracing == true)
                    }
                    if let flows = state?.flows, !flows.isEmpty {
                        ForEach(Array(flows.prefix(10))) { flow in
                            Button {
                                model.send("select", fields: ["host": flow.remote_ip])
                            } label: {
                                HStack(spacing: 12) {
                                    Image(systemName: flow.candidate ? "sportscourt" : "point.3.connected.trianglepath.dotted")
                                        .foregroundStyle(flow.candidate ? .mint : .secondary).frame(width: 20)
                                    Text(flow.protocolName).font(.caption.monospaced()).frame(width: 35)
                                    Text("\(flow.remote_ip):\(String(flow.remote_port))").font(.caption.monospaced())
                                    Text(flow.role ?? "Connection").font(.system(size: 10))
                                        .foregroundStyle(.secondary)
                                    if let count = flow.connection_count, count > 1 {
                                        Text("×\(count)").font(.system(size: 10)).foregroundStyle(.tertiary)
                                    }
                                    Spacer()
                                    Text(networkLocationLabel(city: flow.location.city, provider: flow.location.provider))
                                        .font(.caption)
                                    if state?.selected_host == flow.remote_ip { Image(systemName: "checkmark.circle.fill").foregroundStyle(.cyan) }
                                }.padding(10).contentShape(Rectangle())
                                    .background(.white.opacity(0.025), in: RoundedRectangle(cornerRadius: 8))
                            }.buttonStyle(.plain).help(flow.candidate_reason)
                        }
                    } else {
                        Text(model.isMobile ? "Open eFootball on the connected iPhone. Game connections on the selected network appear here as it sends traffic." : gameActive ? "No destination is visible yet. Packet details help identify UDP destination IPs." :
                             "Connections appear here when the game sends traffic.")
                            .font(.callout).foregroundStyle(.secondary).padding(.vertical, 8)
                    }
                }

                if let route = state?.route {
                    DisclosureGroup("Route to \(route.target)") {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(route.text).font(.caption.monospaced()).textSelection(.enabled)
                            Text(route.note).font(.caption).foregroundStyle(.secondary)
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8)
                    }
                }

                VStack(alignment: .leading, spacing: 5) {
                    if let error = state?.capture.error, state?.capture.status != "running" {
                        Text(error).foregroundStyle(.orange)
                    }
                    Text("RTT and unanswered probes measure ICMP to the destination IP. Servers may limit ICMP while game traffic works normally.")
                    Text("Regions come from provider IP ranges. A match candidate does not establish the game mode, machine location, or cause of delay.")
                    HStack {
                        Text(model.isMobile ? "Local network metadata · no route changes" : "Optional local match video · no route changes")
                        Spacer()
                        Button("Data folder") { model.openFolder() }.buttonStyle(.link)
                    }
                }.font(.system(size: 10)).foregroundStyle(.secondary)
            }.padding(26)
        }.frame(minWidth: 940, minHeight: model.isMobile ? 220 : 700)
            .background(Color(red: 0.045, green: 0.06, blue: 0.085))
            .preferredColorScheme(.dark)
            .environment(\.locale, Locale(identifier: "en_US"))
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    var model: MonitorModel?
    var mobileModel: MonitorModel?
    private var waitingForEngines = false
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if waitingForEngines { return .terminateLater }
        let engines = [model?.stop(), mobileModel?.stop()].compactMap { $0 }
        guard !engines.isEmpty else { return .terminateNow }
        waitingForEngines = true
        DispatchQueue.global(qos: .utility).async {
            for engine in engines { engine.waitUntilExit() }
            Task { @MainActor in sender.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }
}

#if !EFOOTBALL_HISTORY_TESTS
@main
struct EFootballNetApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var model = MonitorModel()
    @StateObject private var mobileModel = MonitorModel(isMobile: true)
    var body: some Scene {
        WindowGroup {
            TabView(selection: $model.activeTab) {
                HistoryExplorer(monitor: model)
                    .tabItem { Label("History", systemImage: "clock.arrow.circlepath") }.tag("history")
                InsightsExplorer(monitor: model)
                    .tabItem { Label("Insights", systemImage: "chart.xyaxis.line") }.tag("insights")
                Dashboard(model: model)
                    .tabItem { Label("Live monitor", systemImage: "waveform.path.ecg") }.tag("live")
                MobileWorkspace(model: mobileModel)
                    .tabItem { Label("iPhone", systemImage: "iphone") }.tag("mobile")
                ControllerWorkspace(model: model)
                    .tabItem { Label("Controller", systemImage: "gamecontroller") }.tag("controller")
                DrillWorkspace(model: model)
                    .tabItem { Label("Training", systemImage: "scope") }.tag("training")
            }.onAppear {
                delegate.model = model
                delegate.mobileModel = mobileModel
                model.start()
                if ProcessInfo.processInfo.arguments.contains("--mobile") { model.activeTab = "mobile" }
                if ProcessInfo.processInfo.arguments.contains("--resume-mobile-recording") {
                    model.activeTab = "mobile"
                    mobileModel.start()
                }
            }
        }.defaultSize(width: 1200, height: 900)
            .commands {
                CommandGroup(replacing: .newItem) { }
                CommandMenu("Monitor") {
                    Toggle("Automatically record match video", isOn: Binding(
                        get: { model.state?.video_recording?.enabled ?? false },
                        set: { model.send("auto_record", fields: ["enabled": $0]) }
                    )).disabled(!model.isFresh)
                    Toggle("Hold YouTube uploads", isOn: Binding(
                        get: { model.uploadsHeld },
                        set: { model.setUploadHold($0) }
                    )).disabled(model.changingUploads)
                    Button("Sync & Resume YouTube uploads") { model.setUploadHold(false) }
                        .disabled(model.changingUploads)
                    Button("Close session & upload matches") { model.mergeSession() }
                        .disabled(!model.isFresh || model.state?.video_recording?.isActive == true || model.merging)
                    Button("Mark lag") {
                        (model.activeTab == "mobile" ? mobileModel : model).send("mark", fields: ["label": "Felt lag"])
                    }
                        .keyboardShortcut("l", modifiers: [.command, .shift])
                    Button("Open folder data") { model.openFolder() }
                }
            }
    }
}
#endif
