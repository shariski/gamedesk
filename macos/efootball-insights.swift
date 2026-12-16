import AppKit
import SwiftUI
import Charts
import UniformTypeIdentifiers

struct MatchExperience: Codable, Equatable {
    var rating: String
    var onset: String?
    var notes: String
    var updated_at: Double?
    static let unrated = MatchExperience(rating: "Unrated", onset: nil, notes: "", updated_at: nil)
}
struct ResearchQuality: Codable {
    var window_start: Double
    var window_end: Double
    var trim_seconds: Double
    var snapshots: Int
    var icmp_samples: Int
    var icmp_replies: Int
    var timeline_coverage_percent: Double?
    var packet_coverage_percent: Double?
    var capture_running_percent: Double?
    var largest_snapshot_gap_s: Double?
    var capture_counters: [String: Int?]
    var device_observations: Int
    var interfaces: [String]
    var gateways: [String]
    var observed_interfaces: [String]
    var game_loss_status: String
    var frame_timing_status: String
    var capture_drop_status: String
}
struct MatchResearch: Codable {
    var metrics: [String: Double?]
    var quality: ResearchQuality
    var experience: MatchExperience
    func value(_ key: String) -> Double? { metrics[key] ?? nil }
}
struct RouteHop: Decodable, Identifiable {
    var ttl: Int
    var ip: String?
    var rtt_ms: Double?
    var id: Int { ttl }
}
struct RouteNetwork: Decodable {
    var interface: String?
    var gateway: String?
}
struct RouteSnapshot: Decodable, Identifiable {
    var id: String
    var at: Double
    var requested_at: Double?
    var target: String
    var status: String
    var method: String?
    var reason: String?
    var network: RouteNetwork?
    var path_fingerprint: String?
    var hops: [RouteHop]
    var text: String?
    var note: String?
}
struct InsightsMatch: Codable, Identifiable {
    var id: String
    var session_id: String
    var match_id: String
    var start: Double
    var end: Double
    var duration_seconds: Double
    var mode: String
    var mode_source: String
    var host: String?
    var port: Int?
    var provider: String
    var city: String?
    var region: String?
    var app_version: String?
    var wifi_label: String?
    var source: String?
    var probe_source: String?
    var connection_transport: String?
    var metrics: [String: Double?]
    var quality: ResearchQuality
    var experience: MatchExperience
    var route_count: Int
    var route_fingerprint: String?
    var route_status: String?
    var eligible: Bool
    var exclusion_reason: String?
    func value(_ key: String) -> Double? { (metrics[key] ?? nil).flatMap { $0.isFinite ? $0 : nil } }
}
struct InsightsReport: Codable {
    struct Problem: Codable { var session: String; var message: String }
    var version: Int
    var generated_at: Double
    var matches: [InsightsMatch]
    var errors: [Problem]
    var measurement_note: String
}
enum ResearchMetric: String, CaseIterable, Identifiable {
    case rtt = "rtt_median_ms", rttTail = "rtt_p95_ms", variation = "rtt_variation_p95_ms"
    case gap = "gap_max_ms", gapTail = "gap_p95_ms", gapWindows = "gap_over_40_percent"
    case incoming = "incoming_pps", outgoing = "outgoing_pps"
    case trafficIn = "incoming_kbps", trafficOut = "outgoing_kbps"
    case cpu = "process_cpu_percent", memory = "process_memory_mb"
    case displayFPS = "display_fps", gpu = "gpu_device_percent", batteryTemperature = "battery_temperature_c"
    case auxiliaryTraffic = "auxiliary_port443_active_percent"
    var id: String { rawValue }
    var title: String {
        switch self {
        case .rtt: return "Median RTT"
        case .rttTail: return "p95 RTT"
        case .variation: return "p95 RTT variation"
        case .gap: return "Typical maximum arrival gap"
        case .gapTail: return "Typical p95 arrival gap"
        case .gapWindows: return "Windows with arrival gap >40 ms"
        case .incoming: return "Incoming packet rate"
        case .outgoing: return "Outgoing packet rate"
        case .trafficIn: return "Incoming process traffic"
        case .trafficOut: return "Outgoing process traffic"
        case .cpu: return "Process CPU"
        case .memory: return "Process memory"
        case .displayFPS: return "Display FPS"
        case .gpu: return "Device GPU utilization"
        case .batteryTemperature: return "Battery temperature"
        case .auxiliaryTraffic: return "Additional port 443 activity"
        }
    }
    var unit: String {
        switch self {
        case .incoming, .outgoing: return "packets/s"
        case .trafficIn, .trafficOut: return "KB/s"
        case .gapWindows, .cpu, .gpu, .auxiliaryTraffic: return "%"
        case .memory: return "MB"
        case .displayFPS: return "fps"
        case .batteryTemperature: return "°C"
        default: return "ms"
        }
    }
    var note: String {
        switch self {
        case .rtt, .rttTail, .variation: return "ICMP measurements only. Unavailable replies never become zero latency. RTT variation uses adjacent successful replies and is not one-way game jitter."
        case .gap, .gapTail, .gapWindows: return "Arrival-gap values summarize overlapping windows. Window coverage is not packet loss, one-way latency, or controller response time."
        case .incoming, .outgoing: return "Per-match median of rolling packet rates for the recorded match endpoint."
        case .trafficIn, .trafficOut: return "Traffic covers the entire game process, including non-match connections."
        case .cpu, .memory: return "Process counters provide device context; they do not measure FPS or frame time. Older recordings may have no observations."
        case .displayFPS: return "Whole-display Core Animation FPS, not validated game simulation FPS, per-frame timing, or input latency. Static screens can report zero."
        case .gpu: return "Whole-device GPU utilization; other apps and system rendering can contribute."
        case .batteryTemperature: return "Battery sensor temperature, not CPU temperature or proof of thermal throttling."
        case .auxiliaryTraffic: return "Time represented by snapshots with at least one packet/s on game-attributed non-match port 443 connections. This is not bandwidth use or packet loss."
        }
    }
}
struct InsightGroup: Identifiable {
    var name: String
    var matches: [InsightsMatch]
    var values: [Double]
    var id: String { name }
    var median: Double? { historyPercentile(values, 0.5) }
    var p95: Double? { historyPercentile(values, 0.95) }
}

@MainActor
final class InsightsModel: ObservableObject {
    @Published var report: InsightsReport?
    @Published var loading = false
    @Published var error: String?
    @Published var metric = ResearchMetric.gap
    @Published var provider = "all"
    @Published var mode = "Division"
    @Published var rating = "all"
    @Published var onset = "all"
    @Published var endpoint = "all"
    @Published var hour = "all"
    @Published var groupBy = "provider"
    @Published var wifi = "all"
    @Published var includeShort = false
    @Published var requireCoverage = false
    @Published var useDates = false
    @Published var from = Calendar.current.date(byAdding: .day, value: -7, to: Date())!
    @Published var through = Date()
    @Published var inspectedDate: Date?
    let directory: URL
    private var request: Process?
    private var generation = UUID()
    init(directory: URL) { self.directory = directory }

    var filtered: [InsightsMatch] {
        let calendar = Calendar.current
        let lower = calendar.startOfDay(for: from)
        let upper = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: through))!
        return (report?.matches ?? []).filter { row in
            let date = Date(timeIntervalSince1970: row.start)
            return (includeShort || row.eligible) && (provider == "all" || row.provider == provider)
                && (mode == "all" || row.mode == mode) && (rating == "all" || row.experience.rating == rating)
                && (onset == "all" || (onset == "unspecified" ? row.experience.onset == nil : row.experience.onset == onset))
                && (endpoint == "all" || row.host == endpoint)
                && (wifi == "all" || row.wifi_label == wifi)
                && (hour == "all" || calendar.component(.hour, from: date) == Int(hour))
                && (!useDates || (date >= lower && date < upper))
                && (!requireCoverage || (row.quality.packet_coverage_percent ?? -1) >= 90)
        }
    }
    var available: [InsightsMatch] { filtered.filter { $0.value(metric.rawValue) != nil } }
    func groupName(_ row: InsightsMatch) -> String {
        switch groupBy {
        case "wifi": return row.wifi_label ?? "Unlabeled Wi-Fi"
        case "endpoint": return row.host ?? "Unknown endpoint"
        case "hour": return String(format: "%02d:00", Calendar.current.component(.hour, from: Date(timeIntervalSince1970: row.start)))
        case "day":
            let date = Calendar.current.dateComponents([.year, .month, .day], from: Date(timeIntervalSince1970: row.start))
            return String(format: "%04d-%02d-%02d", date.year!, date.month!, date.day!)
        case "experience": return row.experience.rating
        case "route": return row.route_fingerprint.map { "\(row.route_status == "complete" ? "Complete" : "Partial") · \($0)" } ?? "Route unavailable"
        default: return networkProviderName(row.provider)
        }
    }
    var groups: [InsightGroup] {
        Dictionary(grouping: filtered, by: groupName).map { name, matches in
            InsightGroup(name: name, matches: matches, values: matches.compactMap { $0.value(metric.rawValue) })
        }.sorted { $0.name < $1.name }
    }
    var providers: [String] { Array(Set((report?.matches ?? []).map(\.provider))).sorted() }
    var modes: [String] { Array(Set((report?.matches ?? []).map(\.mode))).sorted() }
    var endpoints: [String] { Array(Set((report?.matches ?? []).compactMap(\.host))).sorted() }
    var wifiNetworks: [String] { Array(Set((report?.matches ?? []).compactMap(\.wifi_label))).sorted() }

    func reload() {
        guard let resources = Bundle.main.resourceURL,
              let python = Bundle.main.object(forInfoDictionaryKey: "EFootballNetPython") as? String else { return }
        if let request, request.isRunning { request.terminate() }
        let token = UUID(); generation = token
        let task = Process(); task.executableURL = URL(fileURLWithPath: python)
        task.arguments = ["-B", "-m", "efootball_net.monitor", "insights", "--directory", directory.path]
        task.currentDirectoryURL = resources
        task.environment = ProcessInfo.processInfo.environment.merging(["PYTHONPATH": resources.path, "PYTHONDONTWRITEBYTECODE": "1"]) { _, new in new }
        let output = Pipe(), errors = Pipe()
        task.standardOutput = output; task.standardError = errors
        loading = true; error = nil; request = task
        do {
            try task.run()
            DispatchQueue.global(qos: .userInitiated).async {
                let data = output.fileHandleForReading.readDataToEndOfFile()
                let stderr = errors.fileHandleForReading.readDataToEndOfFile()
                task.waitUntilExit()
                let result: Result<InsightsReport, Error> = Result {
                    guard task.terminationStatus == 0 else { throw NSError(domain: "Insights", code: 1,
                        userInfo: [NSLocalizedDescriptionKey: String(data: stderr, encoding: .utf8) ?? "Could not load insights."]) }
                    return try JSONDecoder().decode(InsightsReport.self, from: data)
                }
                Task { @MainActor in
                    guard self.generation == token else { return }
                    self.loading = false
                    switch result {
                    case .success(let report): self.report = report
                    case .failure(let error): self.error = error.localizedDescription
                    }
                }
            }
        } catch { loading = false; self.error = error.localizedDescription }
    }

    func exportCSV() {
        let panel = NSSavePanel(); panel.allowedContentTypes = [.commaSeparatedText]
        panel.nameFieldStringValue = "match-insights.csv"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        let keys = ResearchMetric.allCases.map(\.rawValue)
        func escaped(_ value: String) -> String { "\"" + value.replacingOccurrences(of: "\"", with: "\"\"") + "\"" }
        var lines = [(["match_id", "started_at", "provider", "endpoint", "mode", "experience", "onset", "packet_coverage_percent", "wifi_label", "capture_source", "probe_source"] + keys).map(escaped).joined(separator: ",")]
        for row in filtered {
            let values = [row.id, ISO8601DateFormatter().string(from: Date(timeIntervalSince1970: row.start)),
                          row.provider, row.host ?? "", row.mode, row.experience.rating, row.experience.onset ?? "",
                          row.quality.packet_coverage_percent.map(String.init(describing:)) ?? "",
                          row.wifi_label ?? "", row.source ?? "Mac game process", row.probe_source ?? "Mac default route"]
                + keys.map { row.value($0).map(String.init(describing:)) ?? "" }
            lines.append(values.map(escaped).joined(separator: ","))
        }
        do {
            try (lines.joined(separator: "\n") + "\n").write(to: url, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch { self.error = error.localizedDescription }
    }
}

struct InsightsExplorer: View {
    @ObservedObject var monitor: MonitorModel
    @StateObject private var model: InsightsModel
    init(monitor: MonitorModel, initialReport: InsightsReport? = nil) {
        self.monitor = monitor
        let model = InsightsModel(directory: monitor.directory)
        if monitor.isMobile { model.groupBy = "wifi"; model.metric = .gapTail }
        model.report = initialReport
        _model = StateObject(wrappedValue: model)
    }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HStack {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Match insights").font(.system(size: 28, weight: .semibold, design: .rounded))
                        Text("Look for recurring patterns across recordings and your reported experience.").foregroundStyle(.secondary)
                    }
                    Spacer()
                    if model.loading { ProgressView().controlSize(.small) }
                    Button("Refresh") { model.reload() }.disabled(model.loading)
                    Button("Export filtered CSV") { model.exportCSV() }.disabled(model.filtered.isEmpty)
                }
                filters
                if let error = model.error { Text(error).foregroundStyle(.orange).textSelection(.enabled) }
                if let report = model.report {
                    Text("\(report.matches.count) completed recordings loaded · intervals under two minutes are excluded unless enabled.")
                        .font(.caption).foregroundStyle(.secondary)
                    HStack(spacing: 24) {
                        count("Matched recordings", model.filtered.count)
                        count("With this measurement", model.available.count)
                        count("Experience rated", model.filtered.filter { $0.experience.rating != "Unrated" }.count)
                        count("With saved routes", model.filtered.filter { $0.route_count > 0 }.count)
                    }
                    Text("Each point is one recording. Statistics trim the first and last 45 seconds when long enough. Counts show available measurements; unavailable values are not zeros.")
                        .font(.caption).foregroundStyle(.secondary)
                    if !report.errors.isEmpty {
                        DisclosureGroup("\(report.errors.count) recordings could not be read") {
                            ForEach(report.errors, id: \.session) { Text("\($0.session): \($0.message)").font(.caption).foregroundStyle(.orange) }
                        }
                    }
                    distribution
                    timeline
                    matchList
                } else if !model.loading {
                    ContentUnavailableView("No insights yet", systemImage: "chart.xyaxis.line", description: Text("Completed connection recordings appear here after playing."))
                }
                Text("These are observational associations. Provider, endpoint, time, route, device conditions, and opponents can vary together; this view does not establish a cause or rank providers.")
                    .font(.caption).foregroundStyle(.secondary)
            }.padding(24).frame(maxWidth: 1350)
        }.background(Color(red: 0.045, green: 0.06, blue: 0.085)).preferredColorScheme(.dark)
            .environment(\.locale, Locale(identifier: "en_US"))
            .onAppear { model.reload() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in if monitor.activeTab == "insights" { model.reload() } }
            .onReceive(NotificationCenter.default.publisher(for: Notification.Name("EFootballNetResearchChanged"))) { _ in if monitor.activeTab == "insights" { model.reload() } }
            .onChange(of: monitor.matches.map { "\($0.id):\($0.activity.end ?? 0)" }) { if monitor.activeTab == "insights" { model.reload() } }
    }
    private func count(_ title: String, _ value: Int) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(String(value)).font(.title2.monospacedDigit()).foregroundStyle(.cyan)
            Text(title).font(.caption).foregroundStyle(.secondary)
        }
    }
    private var filters: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Picker("Metric", selection: $model.metric) { ForEach(ResearchMetric.allCases) { Text($0.title).tag($0) } }
                Picker("Group by", selection: $model.groupBy) {
                    if monitor.isMobile { Text("Connection").tag("wifi") }
                    Text("Provider").tag("provider"); Text("Endpoint").tag("endpoint")
                    Text("Hour of day").tag("hour"); Text("Day").tag("day")
                    Text("Experience").tag("experience"); Text("Observed route").tag("route")
                }.frame(maxWidth: 270)
            }
            HStack {
                if monitor.isMobile {
                    Picker("Connection", selection: $model.wifi) {
                        Text("All connections").tag("all")
                        ForEach(model.wifiNetworks, id: \.self) { Text($0).tag($0) }
                    }
                }
                Picker("Provider", selection: $model.provider) {
                    Text("All providers").tag("all")
                    ForEach(model.providers, id: \.self) { Text(networkProviderName($0)).tag($0) }
                }
                Picker("Mode", selection: $model.mode) {
                    Text("All modes").tag("all"); ForEach(model.modes, id: \.self) { Text($0).tag($0) }
                }
                Picker("Experience", selection: $model.rating) {
                    Text("All experiences").tag("all")
                    ForEach(["Unrated", "Smooth", "Slight delay", "Heavy"], id: \.self) { Text($0).tag($0) }
                }
                Picker("Onset", selection: $model.onset) {
                    Text("Any onset").tag("all"); Text("Unspecified").tag("unspecified")
                    ForEach(["From start", "Later", "Intermittent"], id: \.self) { Text($0).tag($0) }
                }
            }
            HStack {
                Picker("Endpoint", selection: $model.endpoint) {
                    Text("All endpoints").tag("all"); ForEach(model.endpoints, id: \.self) { Text($0).tag($0) }
                }
                Picker("Hour", selection: $model.hour) {
                    Text("All hours").tag("all")
                    ForEach(0..<24) { Text(String(format: "%02d:00–%02d:00", $0, $0 + 1)).tag(String($0)) }
                }
                Toggle("Packet coverage ≥90%", isOn: $model.requireCoverage).toggleStyle(.checkbox)
                Toggle("Include short intervals", isOn: $model.includeShort).toggleStyle(.checkbox)
            }.font(.caption)
            HStack {
                Toggle("Date range", isOn: $model.useDates).toggleStyle(.checkbox)
                if model.useDates {
                    DatePicker("From", selection: $model.from, displayedComponents: .date)
                    DatePicker("Through", selection: $model.through, displayedComponents: .date)
                }
                Spacer()
            }.font(.caption)
        }.padding(16).background(.white.opacity(0.03), in: RoundedRectangle(cornerRadius: 12))
    }
    private var distribution: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("\(model.metric.title) by \(model.groupBy == "route" ? "observed route" : model.groupBy == "wifi" ? "connection" : model.groupBy)").font(.headline)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 210))], alignment: .leading, spacing: 10) {
                ForEach(model.groups) { group in
                    VStack(alignment: .leading, spacing: 6) {
                        Text(group.name).font(.callout.weight(.semibold)).textSelection(.enabled)
                        Text(group.median.map { "\(ms($0)) \(model.metric.unit)" } ?? "Unavailable").font(.title3.monospacedDigit()).foregroundStyle(.cyan)
                        Text("Median across recordings · p95 \(ms(group.p95)) \(model.metric.unit)").font(.caption).foregroundStyle(.secondary)
                        Text("\(group.values.count)/\(group.matches.count) with measurements").font(.caption)
                    }.padding(12).frame(maxWidth: .infinity, alignment: .leading).background(.white.opacity(0.03), in: RoundedRectangle(cornerRadius: 10))
                }
            }
            if !model.available.isEmpty {
                Chart(model.available) { row in
                    PointMark(x: .value("Group", model.groupName(row)), y: .value(model.metric.unit, row.value(model.metric.rawValue)!))
                        .foregroundStyle(by: .value("Provider", networkProviderName(row.provider))).symbolSize(45).opacity(0.7)
                }.frame(height: 210).chartYAxisLabel(model.metric.unit)
                    .chartForegroundStyleScale(domain: model.providers.map(networkProviderName), range: providerColors)
            } else {
                Text("No available measurements for these filters. Change the metric or filters.").foregroundStyle(.secondary)
            }
            Text(model.metric.note).font(.caption).foregroundStyle(.secondary)
            if model.groupBy == "route" { Text("Grouping uses the latest snapshot with responding hops. Partial traces and load balancing can change what is visible; signatures do not establish the exact game path.").font(.caption).foregroundStyle(.secondary) }
        }
    }
    private var timeline: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Across time").font(.headline)
            Chart(model.available) { row in
                PointMark(x: .value("Match start", Date(timeIntervalSince1970: row.start)), y: .value(model.metric.unit, row.value(model.metric.rawValue)!))
                    .foregroundStyle(by: .value("Provider", networkProviderName(row.provider))).symbolSize(row.experience.rating == "Heavy" ? 90 : 40)
            }.frame(height: 190).chartYAxisLabel(model.metric.unit).chartXSelection(value: $model.inspectedDate)
                .chartForegroundStyleScale(domain: model.providers.map(networkProviderName), range: providerColors)
            if let date = model.inspectedDate, let row = model.available.min(by: { abs($0.start - date.timeIntervalSince1970) < abs($1.start - date.timeIntervalSince1970) }) {
                Text("\(insightDate(row.start)) · \(networkProviderName(row.provider)) · \(row.experience.rating) · \(ms(row.value(model.metric.rawValue))) \(model.metric.unit)")
                    .font(.caption.monospaced()).foregroundStyle(.secondary)
            }
        }
    }
    private var matchList: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Matching recordings").font(.headline)
            ForEach(model.filtered.sorted { $0.start > $1.start }) { row in
                HStack(spacing: 16) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("\(row.mode) · \(networkLocationLabel(city: row.city, provider: row.provider))").font(.callout.weight(.medium))
                        Text("\(insightDate(row.start)) · \(row.host ?? "Unknown endpoint") · \(row.experience.rating)").font(.caption).foregroundStyle(.secondary)
                        if let wifi = row.wifi_label { Label(wifi, systemImage: row.connection_transport == "usb" ? "cable.connector" : "wifi").font(.caption).foregroundStyle(.secondary) }
                    }
                    Spacer()
                    Text(row.value(model.metric.rawValue).map { "\(ms($0)) \(model.metric.unit)" } ?? "Unavailable").font(.callout.monospacedDigit())
                    Button("Review") { monitor.requestedMatchID = row.id; monitor.activeTab = "history" }
                }.padding(12).background(.white.opacity(0.025), in: RoundedRectangle(cornerRadius: 9))
            }
        }
    }
    private var providerColors: [Color] {
        model.providers.map { $0 == "Amazon Web Services" ? .orange : $0 == "Google Cloud" ? .cyan : .gray }
    }
    private func insightDate(_ timestamp: Double) -> String {
        Date(timeIntervalSince1970: timestamp).formatted(.dateTime.month(.abbreviated).day().hour().minute().locale(Locale(identifier: "en_US")))
    }
}

@MainActor
final class ExperienceDraft: ObservableObject {
    @Published var rating: String
    @Published var onset: String
    @Published var notes: String
    private var saved: MatchExperience
    init(_ experience: MatchExperience) {
        saved = experience; rating = experience.rating; onset = experience.onset ?? ""; notes = experience.notes
    }
    var dirty: Bool { rating != saved.rating || (rating == "Unrated" ? "" : onset) != (saved.onset ?? "") || notes != saved.notes }
    func reset(_ experience: MatchExperience) {
        saved = experience; rating = experience.rating; onset = experience.onset ?? ""; notes = experience.notes
    }
}

extension HistoryModel {
    func saveExperience(rating: String, onset: String, notes: String) {
        guard let report, let match = report.match,
              let resources = Bundle.main.resourceURL,
              let python = Bundle.main.object(forInfoDictionaryKey: "EFootballNetPython") as? String else { return }
        let reference = report.reference
        let task = Process(); task.executableURL = URL(fileURLWithPath: python)
        task.arguments = ["-B", "-m", "efootball_net.monitor", "experience", "--directory", directory.path,
                          "--session", report.session.id, "--match", match.id, "--rating", rating, "--notes=\(notes)"]
            + (onset.isEmpty || rating == "Unrated" ? [] : ["--onset", onset])
        task.currentDirectoryURL = resources
        task.environment = ProcessInfo.processInfo.environment.merging(["PYTHONPATH": resources.path, "PYTHONDONTWRITEBYTECODE": "1"]) { _, new in new }
        let errors = Pipe(); task.standardError = errors
        savingExperience = true
        task.terminationHandler = { completed in
            let data = errors.fileHandleForReading.readDataToEndOfFile()
            Task { @MainActor in
                self.savingExperience = false
                if completed.terminationStatus == 0 {
                    if self.selectedID == reference { self.choose(reference, refresh: true) }
                    NotificationCenter.default.post(name: Notification.Name("EFootballNetResearchChanged"), object: nil)
                } else { self.error = String(data: data, encoding: .utf8) ?? "Could not save experience." }
            }
        }
        do { try task.run() } catch { savingExperience = false; self.error = error.localizedDescription }
    }
}

struct MatchResearchSection: View {
    @ObservedObject var history: HistoryModel
    let report: HistoryReport
    @StateObject private var draft: ExperienceDraft
    init(history: HistoryModel, report: HistoryReport) {
        self.history = history; self.report = report
        _draft = StateObject(wrappedValue: ExperienceDraft(report.research?.experience ?? .unrated))
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 10) {
                Text("How did this match feel?").font(.headline)
                Text(report.active ? "Experience can be saved after this connection ends." : "Optional feedback after playing. Your assessment stays separate from measured statistics.")
                    .font(.caption).foregroundStyle(.secondary)
                HStack {
                    Picker("Experience", selection: $draft.rating) {
                        ForEach(["Unrated", "Smooth", "Slight delay", "Heavy"], id: \.self) { Text($0).tag($0) }
                    }.pickerStyle(.segmented).frame(maxWidth: 430)
                    Picker("When", selection: $draft.onset) {
                        Text("Not specified").tag("")
                        ForEach(["From start", "Later", "Intermittent"], id: \.self) { Text($0).tag($0) }
                    }.disabled(draft.rating == "Unrated")
                }.disabled(report.active || history.savingExperience)
                TextField("Optional notes (up to 1,000 characters)", text: $draft.notes, axis: .vertical)
                    .lineLimit(1...3).textFieldStyle(.roundedBorder).disabled(report.active || history.savingExperience)
                    .onChange(of: draft.notes) { if draft.notes.count > 1000 { draft.notes = String(draft.notes.prefix(1000)) } }
                HStack {
                    Button(history.savingExperience ? "Saving…" : "Save experience") {
                        history.saveExperience(rating: draft.rating, onset: draft.onset, notes: draft.notes)
                    }.buttonStyle(.borderedProminent).disabled(report.active || history.savingExperience || !draft.dirty)
                    if !draft.dirty { Text(report.research?.experience.rating == "Unrated" ? "Not rated" : "Saved · user reported").font(.caption).foregroundStyle(.secondary) }
                }
            }
            DisclosureGroup {
                VStack(alignment: .leading, spacing: 16) {
                    if let research = report.research { coverage(research) }
                    Divider()
                    routes
                }.padding(.top, 12)
            } label: {
                HStack {
                    Text("Measurement coverage & routes").font(.callout.weight(.medium))
                    Spacer()
                    Text("Packets \(ms(report.research?.quality.packet_coverage_percent))% · \((report.routes ?? []).count) route snapshots")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }.padding(18).background(.white.opacity(0.028), in: RoundedRectangle(cornerRadius: 14))
            .onChange(of: report.research?.experience.updated_at) { draft.reset(report.research?.experience ?? .unrated) }
    }

    private func coverage(_ research: MatchResearch) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Measurement coverage").font(.headline)
                Spacer()
                Text("\(Int(research.quality.trim_seconds)) s trimmed from each end").font(.caption).foregroundStyle(.secondary)
            }
            HStack(spacing: 20) {
                coverageValue("Timeline", research.quality.timeline_coverage_percent)
                coverageValue("Packet measurements", research.quality.packet_coverage_percent)
                coverageValue("Capture running", research.quality.capture_running_percent)
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(research.quality.icmp_replies)/\(research.quality.icmp_samples)").font(.title3.monospacedDigit())
                    Text("ICMP replies").font(.caption).foregroundStyle(.secondary)
                }
            }
            Text("Coverage estimates use retained snapshots and do not fill gaps longer than three seconds. Coverage is not a packet-loss rate.")
                .font(.caption).foregroundStyle(.secondary)
            DisclosureGroup("Capture and device context") {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Default interfaces: \(research.quality.interfaces.joined(separator: ", ")) · gateways: \(research.quality.gateways.joined(separator: ", "))")
                    Text("Observed packet interfaces: \(research.quality.observed_interfaces.isEmpty ? "Unavailable" : research.quality.observed_interfaces.joined(separator: ", "))")
                    Text("Largest gap between snapshots: \(ms(research.quality.largest_snapshot_gap_s)) s")
                    let counters = research.quality.capture_counters
                    Text("Process header counter changes: seen \(counter(counters, "headers_seen")), parsed \(counter(counters, "headers_parsed")), truncated \(counter(counters, "headers_truncated"))")
                    Text("Process CPU \(ms(research.value("process_cpu_percent")))% · memory \(ms(research.value("process_memory_mb"))) MB · \(research.quality.device_observations) device observations")
                    if research.value("display_fps") != nil || research.value("battery_temperature_c") != nil {
                        Text("Display FPS \(ms(research.value("display_fps"))) · device GPU \(ms(research.value("gpu_device_percent")))% · battery \(ms(research.value("battery_temperature_c"))) °C")
                    }
                    if let auxiliary = research.value("auxiliary_port443_active_percent") {
                        Text("Additional port 443 traffic active in \(ms(auxiliary))% of observed time. Its purpose and effect on responsiveness are not established.")
                    }
                    Text("Frame timing: \(research.quality.frame_timing_status)")
                    Text("Game packet loss: \(research.quality.game_loss_status)")
                    Text("Capture drops: \(research.quality.capture_drop_status)")
                    Text("Older recordings keep unavailable fields. Device counters do not measure FPS or controller response time.")
                }.font(.caption).foregroundStyle(.secondary).textSelection(.enabled).padding(.top, 6)
            }
        }
    }
    private func coverageValue(_ title: String, _ value: Double?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(value.map { "\(ms($0))%" } ?? "Unavailable").font(.title3.monospacedDigit()).foregroundStyle(.cyan)
            Text(title).font(.caption).foregroundStyle(.secondary)
        }
    }
    private func counter(_ values: [String: Int?], _ key: String) -> String {
        (values[key] ?? nil).map(String.init) ?? "Unavailable"
    }
    private var routes: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Saved route snapshots").font(.headline)
            Text("Automatic traces use at most four snapshots per match, at least five minutes apart unless the local network changes. Probe hops may differ from the game flow; silent hops are not game packet loss.")
                .font(.caption).foregroundStyle(.secondary)
            if (report.routes ?? []).isEmpty {
                Text(report.active ? "Waiting for a saved route snapshot." : "No route snapshots were saved for this recording. Automatic route history begins with new recordings.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            ForEach(report.routes ?? []) { route in
                DisclosureGroup {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("\(route.target) · \(route.method ?? "Route probe")").font(.caption.monospaced())
                        Text("Interface \(route.network?.interface ?? "Unavailable") · gateway \(route.network?.gateway ?? "Unavailable")").font(.caption)
                        if let fingerprint = route.path_fingerprint { Text("Observed hop signature: \(fingerprint)").font(.caption.monospaced()) }
                        ForEach(route.hops) { hop in
                            HStack {
                                Text(String(hop.ttl)).frame(width: 24, alignment: .trailing)
                                Text(hop.ip ?? "No reply").frame(maxWidth: .infinity, alignment: .leading)
                                Text(hop.rtt_ms.map { "\(ms($0)) ms" } ?? "—")
                            }.font(.caption.monospaced())
                        }
                        if let note = route.note { Text(note).font(.caption).foregroundStyle(.secondary) }
                        if let text = route.text, !text.isEmpty {
                            DisclosureGroup("Raw trace output") { Text(text).font(.caption.monospaced()).textSelection(.enabled) }
                        }
                    }.padding(.top, 8).textSelection(.enabled)
                } label: {
                    HStack {
                        Text(Date(timeIntervalSince1970: route.at), format: .dateTime.hour().minute().second())
                        Text(route.status.replacingOccurrences(of: "_", with: " ").capitalized)
                            .foregroundStyle(route.status == "complete" ? .mint : .orange)
                        Spacer()
                        Text(route.reason ?? "Route snapshot").foregroundStyle(.secondary)
                    }.font(.caption)
                }
            }
        }
    }
}
