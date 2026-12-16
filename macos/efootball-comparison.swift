import SwiftUI
import Charts

enum HistoryMetric: String, CaseIterable, Identifiable {
    case latency, traffic, packets, gaps
    var id: String { rawValue }
    var title: String {
        switch self {
        case .latency: return "Latency"
        case .traffic: return "Traffic"
        case .packets: return "Packet rate"
        case .gaps: return "Arrival gaps"
        }
    }
    var unit: String { self == .traffic ? "KB/s" : self == .packets ? "packets/s" : "ms" }
    var fields: [String] {
        switch self {
        case .latency: return ["ICMP RTT"]
        case .traffic, .packets: return ["Incoming", "Outgoing"]
        case .gaps: return ["Incoming gap · rolling p95", "Incoming gap · rolling maximum"]
        }
    }
    var axisTitle: String {
        switch self {
        case .latency: return "ICMP RTT (ms)"
        case .traffic: return "Process traffic (KB/s)"
        case .packets: return "Measured connection (packets/s)"
        case .gaps: return "Incoming arrival gaps (ms)"
        }
    }
    var note: String {
        switch self {
        case .latency: return "ICMP RTT is separate from game packet loss and input delay. A destination that does not reply has unavailable RTT."
        case .traffic: return "Traffic covers the entire game process, including connections outside the match."
        case .packets: return "Packet rates follow each recording's measured connection and use a rolling five-second window. Missing measurements are not zero."
        case .gaps: return "Each point summarizes recent incoming packet gaps. Rolling windows overlap; arrival gaps are neither RTT nor packet-loss rates."
        }
    }
    var emptyMessage: String {
        switch self {
        case .latency: return "No successful RTT measurements in this window."
        case .traffic: return "No traffic measurements in this window."
        case .packets: return "No packet-rate measurements in this window."
        case .gaps: return "No arrival-gap measurements in this window."
        }
    }
    func value(_ sample: HistorySample, field: String) -> Double? {
        let value: Double?
        switch self {
        case .latency: value = nil
        case .traffic: value = (field == "Incoming" ? sample.incoming_bps : sample.outgoing_bps) / 1000
        case .packets: value = field == "Incoming" ? sample.incoming_pps : sample.outgoing_pps
        case .gaps: value = field == fields[0] ? sample.gap_p95_ms : sample.gap_max_ms
        }
        return value.flatMap { $0.isFinite && $0 >= 0 ? $0 : nil }
    }
}

// Both recordings use exactly the same elapsed-time interval. A shorter
// recording limits the interval; disjoint selections have no comparison.
func alignedComparisonWindow(_ primary: HistoryReport, _ other: HistoryReport,
                             selection: HistoryWindow) -> HistoryWindow? {
    let start = max(0, selection.start)
    let end = min(selection.end, primary.duration_seconds, other.duration_seconds)
    guard start.isFinite, end.isFinite, end > start else { return nil }
    return HistoryWindow(start: start, end: end)
}

struct ComparisonTrace {
    var points: [PlotPoint]
    var probes: [HistoryPoint]
    var values: [Double] { points.compactMap(\.value) }
    var median: Double? { historyPercentile(values, 0.5) }
    var p05: Double? { historyPercentile(values, 0.05) }
    var p95: Double? { historyPercentile(values, 0.95) }
    var minimum: Double? { values.min() }
    var maximum: Double? { values.max() }
    var probeStats: HistoricalStats { historicalStats(probes) }
    var plot: [PlotPoint] { reducePlot(points, limit: 600) }
}

func comparisonTrace(_ report: HistoryReport, window: HistoryWindow, metric: HistoryMetric,
                     field: String, target: String, name: String) -> ComparisonTrace {
    let lower = report.start + window.start, upper = report.start + window.end
    var points: [PlotPoint] = []
    var probes: [HistoryPoint] = []
    if metric == .latency {
        probes = report.points.filter {
            $0.at >= lower && $0.at <= upper && (target == "gateway" ? $0.kind == "gateway" :
                $0.kind == "destination" && (target == "all" || $0.host == target))
        }.sorted { $0.at < $1.at }
        var last: [String: Double] = [:], segments: [String: Int] = [:]
        var hostIDs: [String: Int] = [:]
        for probe in probes {
            if hostIDs[probe.host] == nil { hostIDs[probe.host] = hostIDs.count }
            if probe.ms == nil || (last[probe.host].map { probe.at - $0 > 6 } ?? false) {
                segments[probe.host, default: 0] += 1
            }
            points.append(PlotPoint(at: probe.at - report.start, value: probe.ms, series: name,
                                    segment: hostIDs[probe.host]! * 1_000_000 + segments[probe.host, default: 0]))
            last[probe.host] = probe.at
        }
    } else {
        var previous: Double?, segment = 0
        for sample in report.samples.sorted(by: { $0.at < $1.at }) where sample.at >= lower && sample.at <= upper {
            let matches = metric == .traffic || target == "all" || target == "gateway" || sample.selected_host == target
            let value = matches ? metric.value(sample, field: field) : nil
            if value == nil || (previous.map { sample.at - $0 > 5 } ?? false) { segment += 1 }
            points.append(PlotPoint(at: sample.at - report.start, value: value, series: name, segment: segment))
            previous = sample.at
        }
    }
    return ComparisonTrace(points: points, probes: probes)
}

struct MatchComparisonPanel: View {
    let history: HistoryModel
    let primary: HistoryReport
    let other: HistoryReport
    let window: HistoryWindow
    let metric: HistoryMetric
    let target: String
    private let primaryColor = Color(red: 0.28, green: 0.65, blue: 1)
    private let otherColor = Color(red: 1, green: 0.61, blue: 0.24)

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Elapsed \(elapsed(window.start)) – \(elapsed(window.end)) · same range in both recordings")
                .font(.caption.monospaced()).foregroundStyle(.secondary)
            ForEach(metric.fields, id: \.self) { field in
                let current = comparisonTrace(primary, window: window, metric: metric, field: field, target: target, name: "This recording")
                // A destination IP in one match is not a filter for another match.
                let compared = comparisonTrace(other, window: window, metric: metric, field: field,
                                               target: target == "gateway" ? "gateway" : "all", name: "Comparison")
                VStack(alignment: .leading, spacing: 10) {
                    Text(field).font(.callout.weight(.semibold))
                    HStack(alignment: .top, spacing: 12) {
                        summaryCard("This recording", report: primary, trace: current, color: primaryColor)
                        summaryCard("Comparison", report: other, trace: compared, color: otherColor)
                    }
                    ComparisonSeriesChart(history: history, primary: current, other: compared,
                                          window: window, metric: metric, origin: primary.start)
                }
            }
            Text("Blue solid: this recording · Orange dashed: comparison (visual style only).")
                .font(.caption).foregroundStyle(.secondary)
            Text(metric.note).font(.caption).foregroundStyle(.secondary)
            if metric == .latency {
                Text("Only successful replies have plotted RTT values. Unanswered probes are counted above.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if metric == .latency && (primary.match == nil || other.match == nil) {
                Text("Session comparisons use the selected destination in this recording and all recorded destinations in the comparison; LAN gateway selection applies to both.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func summaryCard(_ title: String, report: HistoryReport, trace: ComparisonTrace, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.caption.weight(.semibold)).foregroundStyle(color)
            if metric == .latency && target == "gateway" {
                Text("LAN gateway").font(.caption).foregroundStyle(.secondary)
            } else if let host = report.match?.host,
                      let location = report.endpoints.first(where: { $0.host == host })?.location {
                Text(location.label).font(.caption).foregroundStyle(.secondary)
            } else {
                Text(metric == .traffic ? "Whole game process" : "Session measurements")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Text(trace.median.map { "\(ms($0)) \(metric.unit)" } ?? (metric == .latency ? "RTT unavailable" : "Unavailable"))
                .font(.title3.monospacedDigit())
            Text(metric == .gaps ? "Median of rolling-window values" : metric == .latency ? "Median RTT" : "Median rate")
                .font(.caption).foregroundStyle(.secondary)
            if metric == .latency {
                let stats = trace.probeStats
                Text("p95 \(ms(stats.p95)) ms · peak \(ms(stats.maximum)) ms").font(.caption.monospaced())
                Text("\(stats.replies)/\(stats.samples) replies · \(ms(stats.unanswered))% unanswered")
                    .font(.caption.monospaced()).foregroundStyle(.secondary)
            } else {
                Text("p05 \(ms(trace.p05)) · p95 \(ms(trace.p95)) \(metric.unit)").font(.caption.monospaced())
                Text("min \(ms(trace.minimum)) · peak \(ms(trace.maximum)) \(metric.unit)").font(.caption.monospaced())
                Text("\(trace.values.count)/\(trace.points.count) measured snapshots").font(.caption).foregroundStyle(.secondary)
            }
        }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(color.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
    }
}

private struct ComparisonSeriesChart: View {
    @ObservedObject var history: HistoryModel
    let primary: ComparisonTrace
    let other: ComparisonTrace
    let window: HistoryWindow
    let metric: HistoryMetric
    let origin: Double

    private var inspectionMinutes: Double? {
        guard let time = history.hoverDate?.timeIntervalSince1970 else { return nil }
        let seconds = time - origin
        return seconds >= window.start && seconds <= window.end ? seconds / 60 : nil
    }

    var body: some View {
        let points = primary.plot + other.plot
        let maximum = max(1, max(primary.maximum ?? 0, other.maximum ?? 0) * 1.1)
        VStack(alignment: .leading, spacing: 6) {
            Chart {
                ForEach(points) { point in
                    if let value = point.value {
                        LineMark(x: .value("Elapsed minutes", point.at / 60), y: .value(metric.unit, value),
                                 series: .value("Segment", "\(point.series)|\(point.segment)"))
                            .foregroundStyle(by: .value("Recording", point.series))
                            .lineStyle(StrokeStyle(lineWidth: 1.7, dash: point.series == "Comparison" ? [6, 4] : []))
                        PointMark(x: .value("Elapsed minutes", point.at / 60), y: .value(metric.unit, value))
                            .foregroundStyle(by: .value("Recording", point.series)).symbolSize(4)
                    }
                }
                if let minutes = inspectionMinutes { RuleMark(x: .value("Inspect", minutes)).foregroundStyle(.white.opacity(0.4)) }
            }
            .chartXScale(domain: window.start / 60...window.end / 60)
            .chartYScale(domain: 0...maximum)
            .chartForegroundStyleScale(domain: ["This recording", "Comparison"],
                                      range: [Color(red: 0.28, green: 0.65, blue: 1), Color(red: 1, green: 0.61, blue: 0.24)])
            .chartXAxisLabel("Elapsed connection time (minutes)").chartYAxisLabel(metric.unit)
            .chartOverlay { proxy in
                GeometryReader { geometry in
                    if let anchor = proxy.plotFrame {
                        HistoryBrushOverlay(history: history, proxy: proxy, frame: geometry[anchor], elapsedOrigin: origin)
                    }
                }
            }.frame(height: 180)
            .overlay {
                if primary.values.isEmpty && other.values.isEmpty {
                    Text(metric.emptyMessage).font(.caption).foregroundStyle(.secondary)
                }
            }
            Text(inspectionText).font(.system(size: 10).monospaced()).foregroundStyle(.secondary)
                .frame(minHeight: 14, alignment: .leading)
        }
    }

    private var inspectionText: String {
        if let start = history.selectionStart, let end = history.selectionEnd {
            return "Elapsed \(elapsed(min(start, end) - origin)) – \(elapsed(max(start, end) - origin)) · Release to zoom"
        }
        guard let inspection = inspectionMinutes else { return "Drag across the graph to zoom · Double-click to reset · Esc to cancel" }
        let seconds = inspection * 60
        return "\(elapsed(seconds)) · " + [primary, other].map { trace in
            guard let point = trace.points.min(by: { abs($0.at - seconds) < abs($1.at - seconds) }),
                  abs(point.at - seconds) <= 6 else { return "No nearby measurement" }
            return "\(point.series): " + (point.value.map { "\(ms($0)) \(metric.unit)" } ??
                (metric == .latency ? "Unanswered" : "Unavailable"))
        }.joined(separator: " · ")
    }
}
