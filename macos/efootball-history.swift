import AppKit
import SwiftUI
import Charts
import UniformTypeIdentifiers

struct HistoryPoint: Decodable {
    var at: Double
    var host: String
    var ms: Double?
    var kind: String
}
struct HistorySample: Decodable {
    var at: Double
    var incoming_bps: Double
    var outgoing_bps: Double
    var selected_host: String?
    var incoming_pps: Double?
    var outgoing_pps: Double?
    var gap_p95_ms: Double?
    var gap_max_ms: Double?
}
struct HistoryEndpoint: Decodable, Identifiable {
    var host: String
    var location: HistoryLocation
    var role: String
    var id: String { host }
    var label: String { "\(location.label) · \(host)" }
}
struct HistoryLocation: Decodable {
    var city: String?
    var provider: String?
    var region: String?
    var label: String { networkLocationLabel(city: city, provider: provider) }
}
struct ActivityInterval: Decodable, Identifiable {
    var id: String
    var start: Double
    var end: Double?
    var host: String?
    var location: HistoryLocation?
    var confidence: String
    var trigger: String
    var end_reason: String?
    var label: String?
    var connection_type: String?
    var port: Int?
}
struct MatchAnnotation: Decodable {
    var mode: String?
    var confirmed_by_user: Bool?
    var experience: MatchExperience?
}
func resolvedMatchMode(_ activity: ActivityInterval, annotation: MatchAnnotation?) -> (mode: String, source: String) {
    if let mode = annotation?.mode { return (mode, "user") }
    if activity.connection_type == "likely_p2p" { return ("Friend / Quick Match", "inferred") }
    let cloudGame = activity.port == 5735 && ["Google Cloud", "Amazon Web Services"].contains(activity.location?.provider ?? "")
    if activity.connection_type == "likely_client_server" || cloudGame { return ("Division", "inferred") }
    return ("Unlabeled match", "unknown")
}
struct MatchRecord: Identifiable {
    var sessionID: String
    var activity: ActivityInterval
    var mode: String
    var modeSource: String
    var experience: MatchExperience?
    var networkLabel: String? = nil
    var transport: String? = nil
    var id: String { "\(sessionID)::\(activity.id)" }
    var locationLabel: String { networkLocationLabel(city: activity.location?.city, provider: activity.location?.provider) }
    var label: String { [mode, networkLabel, locationLabel, clockTime(activity.start)].compactMap { $0 }.joined(separator: " · ") }
}
struct MatchContext: Decodable {
    var id: String
    var mode: String
    var mode_source: String?
    var host: String?
    var port: Int?
    var confidence: String
    var confirmed_by_user: Bool
    var end_reason: String?
}
struct MatchIncident: Decodable, Identifiable {
    var id: String
    var start: Double
    var end: Double
    var label: String
    var peak_ms: Double?
    var high_replies: Int
    var unanswered: Int
    var incoming_gap_p95_peak_ms: Double?
    var incoming_pps_min: Double?
    var gateway_peak_ms: Double?
    var noticed_by_user: Bool?
}
struct HistoryCoverage: Decodable {
    var notes: [String]
    var invalid_lines: Int
    var incomplete_lines: Int
}
struct HistoryAttachment: Decodable, Identifiable {
    var name: String
    var path: String
    var id: String { path }
}
struct HistoryReport: Decodable {
    var scope: String?
    var match: MatchContext?
    var session: Session
    var active: Bool
    var start: Double
    var end: Double
    var duration_seconds: Double
    var points: [HistoryPoint]
    var samples: [HistorySample]
    var markers: [Marker]
    var endpoints: [HistoryEndpoint]
    var activities: [ActivityInterval]
    var marked_ranges: [ActivityInterval]
    var coverage: HistoryCoverage
    var attachments: [HistoryAttachment]
    var incidents: [MatchIncident]?
    var research: MatchResearch?
    var routes: [RouteSnapshot]?
    var reference: String { match.map { "\(session.id)::\($0.id)" } ?? session.id }
}
struct HistoricalStats {
    var samples = 0
    var replies = 0
    var median: Double?
    var p95: Double?
    var maximum: Double?
    var variation: Double?
    var unanswered: Double? { samples == 0 ? nil : 100 * Double(samples - replies) / Double(samples) }
}
struct PlotPoint: Identifiable {
    var at: Double
    var value: Double?
    var series: String
    var segment: Int
    var id: String { "\(series)|\(at)|\(segment)" }
}
struct HistoryWindow: Equatable {
    var start: Double
    var end: Double
}

func historyPercentile(_ values: [Double], _ fraction: Double) -> Double? {
    guard !values.isEmpty else { return nil }
    let sorted = values.sorted()
    let index = Double(sorted.count - 1) * fraction
    let low = Int(index.rounded(.down)), high = Int(index.rounded(.up))
    return sorted[low] + (sorted[high] - sorted[low]) * (index - Double(low))
}
func historicalStats(_ points: [HistoryPoint]) -> HistoricalStats {
    let values = points.compactMap(\.ms)
    var previous: [String: HistoryPoint] = [:]
    var changes: [Double] = []
    for point in points {
        if let prior = previous[point.host], let a = prior.ms, let b = point.ms, point.at - prior.at <= 6 {
            changes.append(abs(b - a))
        }
        previous[point.host] = point
    }
    return HistoricalStats(samples: points.count, replies: values.count,
                           median: historyPercentile(values, 0.5), p95: historyPercentile(values, 0.95),
                           maximum: values.max(), variation: historyPercentile(changes, 0.5))
}
func elapsed(_ value: Double) -> String {
    let seconds = max(0, Int(value))
    return seconds >= 3600 ? String(format: "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
                          : String(format: "%02d:%02d", seconds / 60, seconds % 60)
}

// Preserve bucket minima, maxima and unanswered probes, rather than averaging
// away the spikes the user is trying to investigate. Statistics use all points.
func reducePlot(_ input: [PlotPoint], limit: Int = 1000) -> [PlotPoint] {
    guard input.count > limit else { return input }
    let width = max(1, Int(ceil(Double(input.count) / Double(max(1, limit / 4)))))
    var result: [PlotPoint] = []
    for start in stride(from: 0, to: input.count, by: width) {
        let slice = Array(input[start..<min(input.count, start + width)])
        var chosen: [String: PlotPoint] = [:]
        for point in [slice.first, slice.last,
                      slice.filter { $0.value != nil }.min { $0.value! < $1.value! },
                      slice.filter { $0.value != nil }.max { $0.value! < $1.value! },
                      slice.first { $0.value == nil }].compactMap({ $0 }) { chosen[point.id] = point }
        result.append(contentsOf: chosen.values.sorted { $0.at < $1.at })
    }
    return result
}

@MainActor
final class HistoryModel: ObservableObject {
    @Published var report: HistoryReport?
    @Published var comparison: HistoryReport?
    @Published var loading = false
    @Published var savingExperience = false
    @Published var error: String?
    @Published var selectedID: String?
    @Published var comparisonID = ""
    @Published var browseMode = "matches"
    @Published var target = "all"
    @Published var metric = "latency"
    @Published var rangeStart = 0.0
    @Published var rangeEnd = 1.0
    @Published var selectedInterval = "full"
    @Published var showGateway = true
    @Published var hoverDate: Date?
    @Published var stats = HistoricalStats()
    @Published var gatewayStats = HistoricalStats()
    @Published var plot: [PlotPoint] = []
    @Published var visibleMarkers: [Marker] = []
    @Published var selectionStart: Double?
    @Published var selectionEnd: Double?
    @Published var zoomStack: [HistoryWindow] = []
    @Published var overview: [PlotPoint] = []
    private var overviewKey = ""
    private var cancelledDrag = false
    private var request: Process?
    private var comparisonRequest: Process?
    private var generation = UUID()
    private var comparisonGeneration = UUID()
    private var loadingID: String?
    let directory: URL

    init(directory: URL) { self.directory = directory }

    func choose(_ identifier: String, refresh: Bool = false) {
        if !refresh && (selectedID == identifier || loadingID == identifier) { return }
        selectedID = identifier
        loadingID = identifier
        if comparisonID == identifier { comparisonID = ""; comparison = nil }
        loading = true
        error = nil
        if let request, request.isRunning { request.terminate() }
        let token = UUID()
        generation = token
        let savedRange = (rangeStart, rangeEnd)
        let keepRange = refresh && report?.reference == identifier
        request = load(identifier) { [weak self] result in
            guard let self, self.generation == token else { return }
            self.loading = false
            self.loadingID = nil
            switch result {
            case .success(let report):
                self.report = report
                if !keepRange {
                    self.target = "all"; self.selectedInterval = "full"; self.rangeStart = 0
                    self.zoomStack = []; self.cancelSelection()
                }
                self.rangeEnd = keepRange && self.selectedInterval != "full" ? min(savedRange.1, report.duration_seconds) : max(1, report.duration_seconds)
                self.rangeStart = keepRange ? min(savedRange.0, max(0, self.rangeEnd - 1)) : 0
                self.recalculate()
            case .failure(let failure): self.error = failure.localizedDescription
            }
        }
    }

    func compare(_ identifier: String) {
        comparisonID = identifier
        if let comparisonRequest, comparisonRequest.isRunning { comparisonRequest.terminate() }
        let token = UUID()
        comparisonGeneration = token
        comparison = nil
        guard !identifier.isEmpty, identifier != selectedID else { return }
        comparisonRequest = load(identifier) { [weak self] result in
            guard let self, self.comparisonGeneration == token else { return }
            switch result {
            case .success(let report): self.comparison = report
            case .failure(let failure): self.error = failure.localizedDescription
            }
        }
    }

    private func load(_ identifier: String, completion: @escaping (Result<HistoryReport, Error>) -> Void) -> Process? {
        guard let resources = Bundle.main.resourceURL,
              let python = Bundle.main.object(forInfoDictionaryKey: "EFootballNetPython") as? String else { return nil }
        let task = Process()
        task.executableURL = URL(fileURLWithPath: python)
        task.arguments = ["-B", "-m", "efootball_net.monitor", "report"] + Self.reportArguments(identifier)
            + ["--directory", directory.path]
        task.currentDirectoryURL = resources
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONPATH"] = resources.path
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        task.environment = environment
        let output = Pipe(), errors = Pipe()
        task.standardOutput = output
        task.standardError = errors
        do {
            try task.run()
            DispatchQueue.global(qos: .userInitiated).async {
                // Drain stdout before waiting: reports can exceed pipe capacity.
                let data = output.fileHandleForReading.readDataToEndOfFile()
                let errorData = errors.fileHandleForReading.readDataToEndOfFile()
                task.waitUntilExit()
                let result: Result<HistoryReport, Error>
                if task.terminationStatus == 0 {
                    result = Result { try JSONDecoder().decode(HistoryReport.self, from: data) }
                } else {
                    let message = String(data: errorData, encoding: .utf8) ?? "Unable to open session."
                    result = .failure(NSError(domain: "History", code: Int(task.terminationStatus),
                                               userInfo: [NSLocalizedDescriptionKey: message]))
                }
                Task { @MainActor in completion(result) }
            }
        } catch { completion(.failure(error)) }
        return task
    }

    static func reportArguments(_ reference: String) -> [String] {
        let parts = reference.components(separatedBy: "::")
        return ["--session", parts[0]] + (parts.count == 2 ? ["--match", parts[1]] : [])
    }

    var lower: Double { (report?.start ?? 0) + rangeStart }
    var upper: Double { (report?.start ?? 0) + rangeEnd }
    var filteredPoints: [HistoryPoint] {
        (report?.points ?? []).filter { point in
            point.at >= lower && point.at <= upper && (target == "gateway" ? point.kind == "gateway" :
                point.kind == "destination" && (target == "all" || point.host == target))
        }
    }
    var filteredSamples: [HistorySample] {
        (report?.samples ?? []).filter { $0.at >= lower && $0.at <= upper &&
            (metric == "traffic" || target == "all" || target == "gateway" || $0.selected_host == target) }
    }
    var selectedMetric: HistoryMetric { HistoryMetric(rawValue: metric) ?? .latency }

    func setRange(start: Double, end: Double, remember: Bool = false) {
        let duration = max(1, report?.duration_seconds ?? 1)
        if remember {
            let previous = HistoryWindow(start: rangeStart, end: rangeEnd)
            if zoomStack.last != previous { zoomStack.append(previous) }
            if zoomStack.count > 30 { zoomStack.removeFirst() }
        }
        rangeStart = min(max(0, start), duration - 1)
        rangeEnd = min(duration, max(rangeStart + 1, end))
        selectedInterval = "custom"
        recalculate()
    }
    func selectInterval(_ identifier: String) {
        guard let report else { return }
        if identifier == "full" {
            zoomStack = []
            rangeStart = 0; rangeEnd = max(1, report.duration_seconds)
        } else if let interval = (report.activities + report.marked_ranges).first(where: { $0.id == identifier }) {
            rangeStart = max(0, interval.start - report.start)
            rangeEnd = max(rangeStart + 1, (interval.end ?? report.end) - report.start)
        }
        selectedInterval = identifier
        recalculate()
    }

    func beginSelection(at: Double) {
        cancelledDrag = false
        selectionStart = min(report?.end ?? upper, max(report?.start ?? lower, at))
        selectionEnd = selectionStart
    }
    func updateSelection(at: Double) {
        guard selectionStart != nil, !cancelledDrag else { return }
        selectionEnd = min(report?.end ?? upper, max(report?.start ?? lower, at))
    }
    func finishSelection() {
        defer { selectionStart = nil; selectionEnd = nil }
        guard !cancelledDrag, let start = selectionStart, let end = selectionEnd,
              abs(end - start) >= 1, let report else { return }
        setRange(start: min(start, end) - report.start, end: max(start, end) - report.start, remember: true)
    }
    func cancelSelection() {
        cancelledDrag = true
        selectionStart = nil
        selectionEnd = nil
    }
    func undoZoom() {
        guard let previous = zoomStack.popLast() else { return }
        setRange(start: previous.start, end: previous.end)
    }
    func pan(by fraction: Double) {
        guard let report else { return }
        let span = rangeEnd - rangeStart
        guard span < report.duration_seconds else { return }
        let start = max(0, min(report.duration_seconds - span, rangeStart + span * fraction))
        setRange(start: start, end: start + span, remember: true)
    }
    var selectionText: String? {
        guard let start = selectionStart, let end = selectionEnd else { return nil }
        return "\(clockTime(min(start, end))) – \(clockTime(max(start, end))) · \(elapsed(abs(end - start))) selected · Release to zoom"
    }

    func recalculate() {
        guard let report else { return }
        let key = "\(report.reference)|\(report.end)|\(report.points.count)"
        if key != overviewKey {
            overviewKey = key
            let destinations = report.points.filter { $0.kind == "destination" }
            let points = destinations.isEmpty ? report.points.filter { $0.kind == "gateway" } : destinations
            var previous: [String: Double] = [:]
            var segments: [String: Int] = [:]
            overview = reducePlot(points.map { point in
                if point.ms == nil || (previous[point.host] != nil && point.at - previous[point.host]! > 6) {
                    segments[point.host, default: 0] += 1
                }
                previous[point.host] = point.at
                return PlotPoint(at: point.at, value: point.ms, series: point.host, segment: segments[point.host, default: 0])
            }, limit: 500)
        }
        stats = historicalStats(filteredPoints)
        gatewayStats = historicalStats(report.points.filter { $0.kind == "gateway" && $0.at >= lower && $0.at <= upper })
        visibleMarkers = report.markers.filter { $0.at >= lower && $0.at <= upper }
        var series: [PlotPoint] = []
        if metric == "latency" {
            var byHost = Dictionary(grouping: filteredPoints, by: \.host)
            if showGateway && target != "gateway" {
                let gateway = report.points.filter { $0.kind == "gateway" && $0.at >= lower && $0.at <= upper }
                for (host, points) in Dictionary(grouping: gateway, by: \.host) { byHost[host] = points }
            }
            for (host, points) in byHost {
                var segment = 0
                var last: Double?
                let endpoint = report.endpoints.first { $0.host == host }
                let name = points.first?.kind == "gateway" ? "LAN gateway" : (endpoint?.label ?? host)
                var pointsToPlot: [PlotPoint] = []
                for point in points {
                    if point.ms == nil || (last != nil && point.at - last! > 6) { segment += 1 }
                    pointsToPlot.append(PlotPoint(at: point.at, value: point.ms, series: name, segment: segment))
                    last = point.at
                }
                series.append(contentsOf: reducePlot(pointsToPlot))
            }
        } else {
            let samples = filteredSamples
            for name in selectedMetric.fields {
                var segment = 0
                var last: Double?
                var pointsToPlot: [PlotPoint] = []
                for sample in samples {
                    let value = selectedMetric.value(sample, field: name)
                    if value == nil || (last.map { sample.at - $0 > 5 } ?? false) { segment += 1 }
                    pointsToPlot.append(PlotPoint(at: sample.at, value: value, series: name, segment: segment))
                    last = sample.at
                }
                series.append(contentsOf: reducePlot(pointsToPlot))
            }
        }
        plot = series.sorted { $0.at < $1.at }
    }

    var hoverText: String? {
        guard let hoverDate else { return nil }
        let time = hoverDate.timeIntervalSince1970
        guard let point = plot.min(by: { abs($0.at - time) < abs($1.at - time) }), abs(point.at - time) < 6 else { return nil }
        let unit = selectedMetric.unit
        let nearby = plot.filter { abs($0.at - point.at) <= (metric == "latency" ? 1 : 0.05) }
        let grouped = Dictionary(grouping: nearby, by: \.series)
        let values = grouped.keys.sorted().compactMap { series -> String? in
            guard let item = grouped[series]?.min(by: { abs($0.at - time) < abs($1.at - time) }) else { return nil }
            return "\(series): \(item.value.map { String(format: "%.2f %@", $0, unit) } ?? (metric == "latency" ? "Unanswered" : "Unavailable"))"
        }
        return "\(clockTime(point.at)) · " + values.joined(separator: " · ")
    }

    var seriesNames: [String] { Array(Set(plot.map(\.series))).sorted() }
    var seriesColors: [Color] {
        let palette: [Color] = [.cyan, .mint, .blue, .pink, .yellow]
        return seriesNames.enumerated().map { index, name in
            if name == "Incoming" { return Color(red: 0.28, green: 0.65, blue: 1) }
            if name == "Outgoing" { return Color(red: 1, green: 0.61, blue: 0.24) }
            if name == HistoryMetric.gaps.fields[0] { return Color(red: 0.28, green: 0.65, blue: 1) }
            if name == HistoryMetric.gaps.fields[1] { return Color(red: 1, green: 0.61, blue: 0.24) }
            return name == "LAN gateway" ? Color.gray : palette[index % palette.count]
        }
    }

    func exportCSV() {
        guard let report else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.commaSeparatedText]
        panel.nameFieldStringValue = "\(report.reference.replacingOccurrences(of: "::", with: "-"))-window.csv"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        let formatter = ISO8601DateFormatter()
        var lines = ["timestamp_utc,elapsed_seconds,scope,destination_ip,icmp_rtt_ms,answered"]
        for point in filteredPoints {
            lines.append("\(formatter.string(from: Date(timeIntervalSince1970: point.at))),\(point.at - report.start),\(point.kind),\(point.host),\(point.ms.map(String.init(describing:)) ?? ""),\(point.ms != nil)")
        }
        do {
            try (lines.joined(separator: "\n") + "\n").write(to: url, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch { self.error = error.localizedDescription }
    }

    func setMode(_ mode: String) {
        guard let report, report.match != nil, let resources = Bundle.main.resourceURL,
              let python = Bundle.main.object(forInfoDictionaryKey: "EFootballNetPython") as? String else { return }
        let task = Process()
        task.executableURL = URL(fileURLWithPath: python)
        task.arguments = ["-B", "-m", "efootball_net.monitor", "label"] + Self.reportArguments(report.reference)
            + ["--directory", directory.path, "--mode", mode]
        task.currentDirectoryURL = resources
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONPATH"] = resources.path
        task.environment = environment
        let errors = Pipe()
        task.standardError = errors
        task.terminationHandler = { completed in
            let data = errors.fileHandleForReading.readDataToEndOfFile()
            Task { @MainActor in
                if completed.terminationStatus == 0 {
                    NotificationCenter.default.post(name: Notification.Name("EFootballNetModeChanged"), object: nil)
                } else {
                    self.error = String(data: data, encoding: .utf8) ?? "Could not update match label."
                }
            }
        }
        do { try task.run() } catch { self.error = error.localizedDescription }
    }

    func exportReport() {
        guard let report else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.json]
        panel.nameFieldStringValue = "\(report.reference.replacingOccurrences(of: "::", with: "-"))-history.json"
        guard panel.runModal() == .OK, let url = panel.url,
              let resources = Bundle.main.resourceURL,
              let python = Bundle.main.object(forInfoDictionaryKey: "EFootballNetPython") as? String else { return }
        let task = Process()
        task.executableURL = URL(fileURLWithPath: python)
        task.arguments = ["-B", "-m", "efootball_net.monitor", "report"] + Self.reportArguments(report.reference)
            + ["--directory", directory.path, "--output", url.path]
        task.currentDirectoryURL = resources
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONPATH"] = resources.path
        task.environment = environment
        let errors = Pipe()
        task.standardError = errors
        task.terminationHandler = { completed in
            guard completed.terminationStatus != 0 else { return }
            let message = String(data: errors.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "Export failed."
            Task { @MainActor in self.error = message }
        }
        do { try task.run() } catch { self.error = error.localizedDescription }
    }

    func attachReport() {
        guard let report else { return }
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.png, .jpeg, .heic]
        panel.allowsMultipleSelection = false
        panel.message = "Attach an in-game network report for visual comparison."
        guard panel.runModal() == .OK, let source = panel.url else { return }
        let suffix = report.match.map { "/\($0.id)" } ?? ""
        let folder = directory.appendingPathComponent("sessions/\(report.session.id)/attachments\(suffix)")
        let destination = folder.appendingPathComponent("\(UUID().uuidString).\(source.pathExtension.lowercased())")
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                     attributes: [.posixPermissions: 0o700])
            try FileManager.default.copyItem(at: source, to: destination)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destination.path)
            choose(report.reference, refresh: true)
        } catch { self.error = error.localizedDescription }
    }
}

struct HistoryExplorer: View {
    @ObservedObject var monitor: MonitorModel
    @StateObject private var history: HistoryModel
    init(monitor: MonitorModel) {
        self.monitor = monitor
        _history = StateObject(wrappedValue: HistoryModel(directory: monitor.directory))
    }
    var body: some View {
        HSplitView {
            sidebar.frame(minWidth: 240, idealWidth: 275, maxWidth: 330)
            ScrollView {
                if let report = history.report {
                    HistoryDetail(history: history, report: report, sessions: monitor.history, matches: monitor.matches)
                        .padding(24)
                } else if history.loading {
                    ProgressView("Opening history…").frame(maxWidth: .infinity).padding(80)
                } else {
                    ContentUnavailableView(history.browseMode == "matches" ? "No matches recorded yet" : "Your monitoring sessions",
                        systemImage: "chart.xyaxis.line", description:
                        Text(history.browseMode == "matches" ?
                             "Play an online match normally. Its detected connection will appear here automatically. Menu traffic stays in Sessions." :
                             "Select a session to inspect the complete monitoring timeline."))
                        .padding(60)
                }
                if let error = history.error {
                    Text(error).foregroundStyle(.orange).padding(20).textSelection(.enabled)
                }
            }.frame(minWidth: 770)
        }.background(Color(red: 0.045, green: 0.06, blue: 0.085))
            .preferredColorScheme(.dark)
            .environment(\.locale, Locale(identifier: "en_US"))
            .onAppear { refresh() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in refresh() }
            .onReceive(NotificationCenter.default.publisher(for: Notification.Name("EFootballNetModeChanged"))) { _ in refresh() }
            .onReceive(NotificationCenter.default.publisher(for: Notification.Name("EFootballNetResearchChanged"))) { _ in refresh() }
            .onReceive(monitor.$requestedMatchID) { identifier in
                if let identifier {
                    history.browseMode = "matches"
                    history.choose(identifier)
                    monitor.requestedMatchID = nil
                }
            }
            .onReceive(monitor.$matches) { matches in
                guard history.browseMode == "matches" else { return }
                if history.selectedID == nil, let match = matches.first { history.choose(match.id) }
                else if let selected = matches.first(where: { $0.id == history.selectedID }),
                        selected.activity.end != nil, history.report?.active == true {
                    history.choose(selected.id, refresh: true)
                }
            }
    }
    private func refresh() {
        monitor.loadHistory()
        if let id = history.selectedID { history.choose(id, refresh: true) }
        else { chooseFirst() }
    }
    private func chooseFirst() {
        if history.browseMode == "matches" {
            if let id = monitor.matches.first?.id { history.choose(id) }
        } else if let id = monitor.history.first?.id { history.choose(id) }
    }
    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("History", systemImage: "clock.arrow.circlepath").font(.title2.bold())
                Spacer()
                Button { refresh() } label: { Image(systemName: "arrow.clockwise") }.help("Refresh recorded matches")
            }.padding(.horizontal, 18).padding(.top, 20)
            Picker("History", selection: $history.browseMode) {
                Text("Matches").tag("matches")
                Text("Sessions").tag("sessions")
            }.pickerStyle(.segmented).padding(.horizontal, 14)
                .onChange(of: history.browseMode) {
                    history.selectedID = nil
                    history.report = nil
                    history.compare("")
                    chooseFirst()
                }
            HStack(spacing: 6) {
                Circle().fill(monitor.isFresh ? Color.mint : Color.orange).frame(width: 6, height: 6)
                Text(monitor.isFresh ? "Monitoring in background" : "Monitor offline")
                    .font(.caption).foregroundStyle(.secondary)
            }.padding(.horizontal, 18)
            ScrollView {
                LazyVStack(spacing: 8) {
                    if history.browseMode == "matches" {
                        ForEach(monitor.matches) { match in matchCard(match) }
                    } else {
                        ForEach(monitor.history) { session in sessionCard(session) }
                    }
                }.padding(.horizontal, 12)
            }
            VStack(alignment: .leading, spacing: 8) {
                Text("Play first. Review each match.").font(.callout.weight(.medium))
                Text("Matches are identified automatically from connection activity. Full monitoring sessions remain available separately.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Open history folder") { monitor.openFolder() }.buttonStyle(.link)
            }.padding(18)
        }.frame(maxHeight: .infinity).background(.black.opacity(0.12))
    }
    private func matchCard(_ match: MatchRecord) -> some View {
        Button { history.choose(match.id) } label: {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Image(systemName: "sportscourt").foregroundStyle(.mint)
                    Text(match.mode).font(.headline)
                    if match.modeSource == "inferred" { Text("Inferred").font(.caption2).foregroundStyle(.secondary) }
                    Spacer()
                    Text(match.activity.end == nil ? "Live" : "Recorded")
                        .font(.caption2).foregroundStyle(match.activity.end == nil ? .mint : .secondary)
                }
                Text(match.locationLabel).font(.callout.weight(.medium)).foregroundStyle(.cyan)
                    .fixedSize(horizontal: false, vertical: true)
                if let network = match.networkLabel { Label(network, systemImage: match.transport == "usb" ? "cable.connector" : "wifi").font(.caption).foregroundStyle(.secondary) }
                if let experience = match.experience, experience.rating != "Unrated" {
                    Text("\(experience.rating)\(experience.onset.map { " · \($0)" } ?? "") · user reported")
                        .font(.caption).foregroundStyle(experience.rating == "Heavy" ? .orange : .mint)
                }
                Text(Date(timeIntervalSince1970: match.activity.start), format: .dateTime.month(.abbreviated).day().hour().minute().second())
                    .font(.caption.monospaced()).foregroundStyle(.secondary)
                Text(elapsed((match.activity.end ?? Date().timeIntervalSince1970) - match.activity.start))
                    .font(.callout.monospacedDigit())
            }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
                .background(history.selectedID == match.id ? Color.cyan.opacity(0.13) : Color.white.opacity(0.035),
                            in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(history.selectedID == match.id ? .cyan.opacity(0.5) : .clear))
        }.buttonStyle(.plain)
    }
    private func sessionCard(_ session: Session) -> some View {
        Button { history.choose(session.id) } label: {
            VStack(alignment: .leading, spacing: 8) {
                Text("Monitoring session").font(.headline)
                Text(Date(timeIntervalSince1970: session.started_at), format: .dateTime.month(.abbreviated).day().hour().minute())
                    .font(.caption.monospaced()).foregroundStyle(.secondary)
                Text(session.ended_at.map { elapsed($0 - session.started_at) } ?? "Open session")
                    .font(.caption).foregroundStyle(.secondary)
            }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
                .background(history.selectedID == session.id ? Color.cyan.opacity(0.13) : Color.white.opacity(0.035),
                            in: RoundedRectangle(cornerRadius: 12))
        }.buttonStyle(.plain)
    }
}

struct HistoryDetail: View {
    @ObservedObject var history: HistoryModel
    let report: HistoryReport
    let sessions: [Session]
    let matches: [MatchRecord]
    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            title
            if report.match != nil { MatchResearchSection(history: history, report: report).id(report.reference) }
            summary
            chart
            if !(report.incidents ?? []).isEmpty { incidents }
            if report.match == nil && (!report.activities.isEmpty || !report.marked_ranges.isEmpty) { intervals }
            comparison
            networkReports
            DisclosureGroup("Detection notes & measurement sources") {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Statistics use every probe in the selected window. The chart preserves peaks while reducing points for display. Unanswered probes are shown as crosses, never zero latency.")
                    Text("Activity intervals identify sustained network connections. They do not verify exact kickoff, full time, or a Konami match identifier.")
                    Text("ICMP RTT is separate from game packet loss and input-to-display delay. Traffic covers the entire game process.")
                    if let match = report.match {
                        Text(match.mode_source == "inferred" ?
                             (match.mode == "Division" ? "Division is the inferred default for a recognized match-server connection. Events and co-op can use the same topology; manual labels override this default." :
                              "Friend / Quick Match is inferred from likely P2P connection characteristics. It is not a verified in-game mode.") :
                             match.confirmed_by_user ? "Game mode was supplied by you and overrides automatic labels." :
                             "Game mode has not been labeled. An unclassified IP alone does not identify a peer connection.")
                    }
                    ForEach(report.coverage.notes, id: \.self) { Text($0).foregroundStyle(.orange) }
                    if report.coverage.invalid_lines > 0 { Text("\(report.coverage.invalid_lines) malformed log lines were skipped.").foregroundStyle(.orange) }
                }.font(.caption).foregroundStyle(.secondary).padding(.top, 8)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
    private var title: some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 6) {
                Text(report.match == nil ? "Session review" : "Match review")
                    .font(.system(size: 28, weight: .semibold, design: .rounded))
                if let match = report.match {
                    let location = report.endpoints.first { $0.host == match.host }?.location
                    Text("\(match.mode) · \(networkLocationLabel(city: location?.city, provider: location?.provider))")
                        .font(.headline).foregroundStyle(.cyan)
                    if match.mode_source == "inferred" {
                        Text(match.mode == "Division" ? "Inferred from match-server connection" : "Inferred from likely P2P")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if let host = match.host {
                        Text("\(host):\(String(match.port ?? 0))").font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                    }
                }
                Text(Date(timeIntervalSince1970: report.start), format: .dateTime.weekday(.abbreviated).month(.abbreviated).day().hour().minute())
                    .font(.callout).foregroundStyle(.secondary)
                Text("\(elapsed(report.duration_seconds)) connection window · \(report.markers.count) markers\(report.active ? " · Recording" : "")")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if history.loading { ProgressView().controlSize(.small) }
            if report.match != nil {
                Menu {
                    Button("Division") { history.setMode("Division") }
                    Button("Friend Match") { history.setMode("Friend Match") }
                    Button("Friend / Quick Match") { history.setMode("Friend / Quick Match") }
                    Divider()
                    Button("Use automatic label") { history.setMode("Unlabeled match") }
                } label: { Label("Mode", systemImage: "tag") }
                    .help("Automatic labels: likely P2P → Friend / Quick Match; recognized match server → Division. Manual labels override them.")
            }
            Button { history.choose(report.reference, refresh: true) } label: { Image(systemName: "arrow.clockwise") }
            Menu {
                Button("Export selected window as CSV") { history.exportCSV() }
                Button(report.match == nil ? "Export full session as JSON" : "Export match as JSON") { history.exportReport() }
            } label: { Label("Export", systemImage: "square.and.arrow.up") }
        }
    }
    private var summary: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("SELECTED WINDOW").font(.system(size: 10, weight: .semibold)).tracking(1.2).foregroundStyle(.secondary)
                Text("\(elapsed(history.rangeStart)) – \(elapsed(history.rangeEnd))")
                    .font(.caption.monospaced()).foregroundStyle(.cyan)
                Spacer()
                Text("\(history.stats.replies)/\(history.stats.samples) probe replies").font(.caption).foregroundStyle(.secondary)
            }
            HStack(spacing: 9) {
                Metric(title: history.target == "gateway" ? "LAN median RTT" : "Destination median RTT",
                       value: ms(history.stats.median), footnote: "All probes in this window")
                Metric(title: "p95 RTT", value: ms(history.stats.p95), footnote: "95th percentile of replies")
                Metric(title: "Peak RTT", value: ms(history.stats.maximum), footnote: "Highest observed probe reply")
                Metric(title: "Unanswered probes", value: ms(history.stats.unanswered), unit: "%",
                       footnote: "ICMP probes; not game loss", accent: .orange)
            }
            HStack {
                Text("RTT variation \(ms(history.stats.variation)) ms")
                Spacer()
                Text("LAN gateway median \(ms(history.gatewayStats.median)) ms · p95 \(ms(history.gatewayStats.p95)) ms")
            }.font(.caption.monospaced()).foregroundStyle(.secondary)
            if history.stats.samples == 0 && history.target != "gateway" {
                Text("No destination probes in this window. LAN measurements remain visible; menu-only sessions may have no match connection.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }
    private var chart: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Picker("Metric", selection: $history.metric) {
                    ForEach(HistoryMetric.allCases) { Text($0.title).tag($0.rawValue) }
                }.pickerStyle(.segmented).frame(maxWidth: 420)
                    .onChange(of: history.metric) { history.recalculate() }
                Spacer()
                Picker("Destination", selection: $history.target) {
                    Text("All destinations").tag("all")
                    Text("LAN gateway only").tag("gateway")
                    ForEach(report.endpoints) { endpoint in Text(endpoint.label).tag(endpoint.host) }
                }.labelsHidden().frame(maxWidth: 270).onChange(of: history.target) { history.recalculate() }
            }
            HStack {
                Text(history.selectedMetric.axisTitle)
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                if history.metric == "latency" && history.target != "gateway" {
                    Toggle("LAN baseline", isOn: $history.showGateway).toggleStyle(.checkbox)
                        .font(.caption).onChange(of: history.showGateway) { history.recalculate() }
                }
            }
            timelineChart
            if history.metric == "gaps" {
                Text(history.selectedMetric.note).font(.caption).foregroundStyle(.secondary)
            }
            Text(history.selectionText ?? history.hoverText ?? "Drag across the graph to zoom · Double-click to reset · Esc to cancel")
                .font(.system(size: 10).monospaced()).foregroundStyle(.secondary).frame(height: 16, alignment: .leading)
            HStack {
                Text("\(elapsed(history.rangeStart)) – \(elapsed(history.rangeEnd))").font(.caption.monospaced())
                Spacer()
                Button { history.pan(by: -0.5) } label: { Image(systemName: "chevron.left") }
                    .help("Move the window earlier").disabled(history.rangeStart <= 0)
                Button { history.pan(by: 0.5) } label: { Image(systemName: "chevron.right") }
                    .help("Move the window later").disabled(history.rangeEnd >= report.duration_seconds)
                Button("Back") { history.undoZoom() }.disabled(history.zoomStack.isEmpty)
                Button("Reset zoom") { history.selectInterval("full") }
            }
            overviewChart
        }.padding(18).background(.white.opacity(0.028), in: RoundedRectangle(cornerRadius: 14))
    }
    private var timelineChart: some View {
        let maxValue = max(1, (history.plot.compactMap(\.value).max() ?? 1) * 1.1)
        let unansweredHeight = maxValue * 0.96
        return Chart {
            ForEach(history.plot) { point in
                if let value = point.value {
                    LineMark(x: .value("Time", Date(timeIntervalSince1970: point.at)), y: .value("Value", value),
                             series: .value("Segment", "\(point.series)|\(point.segment)"))
                        .foregroundStyle(by: .value("Series", point.series))
                        .lineStyle(StrokeStyle(lineWidth: 1.8, dash: point.series == "Outgoing" || point.series == HistoryMetric.gaps.fields[1] ? [6, 4] : []))
                    PointMark(x: .value("Time", Date(timeIntervalSince1970: point.at)), y: .value("Value", value))
                        .foregroundStyle(by: .value("Series", point.series)).symbolSize(5)
                } else if history.metric == "latency" {
                    PointMark(x: .value("Time", Date(timeIntervalSince1970: point.at)), y: .value("Unanswered", unansweredHeight))
                        .foregroundStyle(.orange).symbol(.cross).symbolSize(30)
                }
            }
            ForEach(history.visibleMarkers) { marker in
                RuleMark(x: .value("Marker", Date(timeIntervalSince1970: marker.at)))
                    .foregroundStyle(.purple.opacity(0.7)).lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
            }
            if let date = history.hoverDate {
                RuleMark(x: .value("Inspect", date)).foregroundStyle(.white.opacity(0.35))
            }
        }.chartXScale(domain: Date(timeIntervalSince1970: history.lower)...Date(timeIntervalSince1970: history.upper))
            .chartYScale(domain: 0...maxValue)
            .chartXAxis { AxisMarks(values: .automatic(desiredCount: 6)) }
            .chartYAxis { AxisMarks(position: .leading) }
            .chartForegroundStyleScale(domain: history.seriesNames, range: history.seriesColors)
            .chartOverlay { proxy in
                GeometryReader { geometry in
                    if let anchor = proxy.plotFrame {
                        HistoryBrushOverlay(history: history, proxy: proxy, frame: geometry[anchor])
                    }
                }
            }
            .frame(height: 255)
            .overlay {
                if !history.plot.contains(where: { $0.value != nil }) {
                    Text(history.selectedMetric.emptyMessage)
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
    }
    private var overviewChart: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("Latency overview · drag to select any range").font(.system(size: 10)).foregroundStyle(.secondary)
            Chart {
                RectangleMark(xStart: .value("Window start", Date(timeIntervalSince1970: history.lower)),
                              xEnd: .value("Window end", Date(timeIntervalSince1970: history.upper)))
                    .foregroundStyle(.cyan.opacity(0.12))
                ForEach(history.overview) { point in
                    if let value = point.value {
                        LineMark(x: .value("Time", Date(timeIntervalSince1970: point.at)), y: .value("RTT", value),
                                 series: .value("Segment", "\(point.series)|\(point.segment)"))
                            .foregroundStyle(.cyan.opacity(0.7)).lineStyle(StrokeStyle(lineWidth: 1))
                    }
                }
            }.chartXScale(domain: Date(timeIntervalSince1970: report.start)...Date(timeIntervalSince1970: max(report.start + 1, report.end)))
                .chartYAxis(.hidden).chartXAxis(.hidden).chartLegend(.hidden)
                .chartOverlay { proxy in
                    GeometryReader { geometry in
                        if let anchor = proxy.plotFrame {
                            HistoryBrushOverlay(history: history, proxy: proxy, frame: geometry[anchor], tracksHover: false)
                        }
                    }
                }.frame(height: 55)
        }
    }
    private var intervals: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Activity intervals").font(.headline)
            Text("Select an interval to zoom. Network-derived boundaries are estimates; no manual markers are required.")
                .font(.caption).foregroundStyle(.secondary)
            ForEach(Array((report.marked_ranges + report.activities).enumerated()), id: \.element.id) { index, interval in
                Button { history.selectInterval(interval.id) } label: {
                    HStack {
                        Image(systemName: interval.confidence == "User marked" ? "flag" : "waveform.path")
                            .foregroundStyle(.mint)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(interval.label ?? "Connection activity \(index + 1)").font(.callout.weight(.medium))
                            Text("\(interval.location?.label ?? interval.host ?? "Selected connection") · \(interval.confidence)")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text("\(elapsed(interval.start - report.start)) – \(elapsed((interval.end ?? report.end) - report.start))")
                            .font(.caption.monospaced())
                        Text(interval.end_reason ?? "Ongoing").font(.caption).foregroundStyle(.secondary)
                    }.padding(12).background(history.selectedInterval == interval.id ? Color.mint.opacity(0.1) : .white.opacity(0.025),
                                            in: RoundedRectangle(cornerRadius: 9))
                }.buttonStyle(.plain).help(interval.trigger)
            }
        }
    }
    private var incidents: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Network events").font(.headline)
            ForEach(report.incidents ?? []) { incident in
                Button {
                    history.metric = "latency"
                    history.setRange(start: max(0, incident.start - report.start - 5),
                                     end: min(report.duration_seconds, incident.end - report.start + 10), remember: true)
                } label: {
                    HStack(alignment: .top, spacing: 12) {
                        Image(systemName: "waveform.path.ecg").foregroundStyle(.orange)
                        VStack(alignment: .leading, spacing: 5) {
                            Text("\(incident.label) · \(clockTime(incident.start))").font(.callout.weight(.medium))
                            Text("Peak \(ms(incident.peak_ms)) ms · \(incident.unanswered) unanswered probe\(incident.unanswered == 1 ? "" : "s")")
                                .font(.caption.monospaced()).foregroundStyle(.secondary)
                            Text("LAN peak \(ms(incident.gateway_peak_ms)) ms · incoming rate low \(ms(incident.incoming_pps_min)) packets/s")
                                .font(.caption.monospaced()).foregroundStyle(.secondary)
                            if incident.noticed_by_user == true {
                                Label("You reported feeling this delay in-game", systemImage: "checkmark.bubble")
                                    .font(.caption).foregroundStyle(.purple)
                            }
                        }
                        Spacer()
                        Text("Inspect").font(.caption).foregroundStyle(.cyan)
                    }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
                        .background(.orange.opacity(0.055), in: RoundedRectangle(cornerRadius: 10))
                }.buttonStyle(.plain)
            }
        }
    }
    private var comparison: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(report.match == nil ? "Compare sessions" : "Compare matches").font(.headline)
                Spacer()
                Picker("Compare with", selection: Binding(get: { history.comparisonID }, set: { history.compare($0) })) {
                    Text(report.match == nil ? "Choose a session…" : "Choose a match…").tag("")
                    if report.match != nil {
                        ForEach(matches.filter { $0.id != report.reference }) { match in Text(match.label).tag(match.id) }
                    } else {
                        ForEach(sessions.filter { $0.id != report.session.id }) { session in
                            Text(Date(timeIntervalSince1970: session.started_at).formatted(date: .abbreviated, time: .standard)).tag(session.id)
                        }
                    }
                }.frame(maxWidth: 350)
            }
            Picker("Comparison metric", selection: $history.metric) {
                ForEach(HistoryMetric.allCases) { Text($0.title).tag($0.rawValue) }
            }.pickerStyle(.segmented).frame(maxWidth: 420)
            if let other = history.comparison {
                HStack {
                    Text("Drag across a graph to zoom both recordings").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Back") { history.undoZoom() }.disabled(history.zoomStack.isEmpty)
                    Button("Reset zoom") { history.selectInterval("full") }
                }
                if let window = alignedComparisonWindow(report, other,
                    selection: HistoryWindow(start: history.rangeStart, end: history.rangeEnd)) {
                    MatchComparisonPanel(history: history, primary: report, other: other, window: window,
                                         metric: history.selectedMetric, target: history.target)
                    if window.end < history.rangeEnd {
                        Text("The shorter recording limits the comparison to \(elapsed(window.end)). Both summaries use this shared range.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                } else {
                    Text("The comparison recording ends before this selected range. Select an earlier range or reset zoom.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Text("Graphs align from the start of detected connection activity, not verified kickoff. Different destinations and playing conditions can affect the comparison.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Text(report.match != nil && matches.count < 2 ? "Your next recorded match will be available for comparison here." :
                     "Compare latency, traffic, packet rates, and arrival gaps after playing. All measurements stay on your Mac.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }.padding(18).background(.white.opacity(0.025), in: RoundedRectangle(cornerRadius: 14))
    }
    private var networkReports: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("In-game network reports").font(.headline)
                Spacer()
                Button { history.attachReport() } label: { Label("Attach image", systemImage: "paperclip") }
            }
            if report.attachments.isEmpty {
                Text("Optionally attach the game's post-match network graph and compare it visually with this timeline. No bar-to-millisecond conversion is assumed.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                ForEach(report.attachments) { attachment in
                    if let image = NSImage(contentsOfFile: attachment.path) {
                        Image(nsImage: image).resizable().scaledToFit().frame(maxHeight: 300)
                            .clipShape(RoundedRectangle(cornerRadius: 10))
                            .onTapGesture { NSWorkspace.shared.open(URL(fileURLWithPath: attachment.path)) }
                    }
                }
            }
        }.padding(18).background(.white.opacity(0.025), in: RoundedRectangle(cornerRadius: 14))
    }
}
