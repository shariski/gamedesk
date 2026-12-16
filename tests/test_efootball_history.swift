#if EFOOTBALL_HISTORY_TESTS
import Foundation
import AppKit

@main
struct HistoryModelChecks {
    @MainActor static func main() throws {
        if CommandLine.arguments.count > 2 {
            let contractData = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[2]))
            let contract = try JSONSerialization.jsonObject(with: contractData) as! [String: Any]
            let defaults = contract["activity_defaults"] as! [String: Any]
            for item in contract["cases"] as! [[String: Any]] {
                let object = defaults.merging(item["activity"] as! [String: Any]) { _, new in new }
                let activity = try JSONDecoder().decode(ActivityInterval.self, from: JSONSerialization.data(withJSONObject: object))
                let annotation = try (item["annotation"] as? [String: Any]).map {
                    try JSONDecoder().decode(MatchAnnotation.self, from: JSONSerialization.data(withJSONObject: $0))
                }
                let result = resolvedMatchMode(activity, annotation: annotation)
                precondition(result.mode == item["mode"] as! String && result.source == item["source"] as! String,
                             "Mode contract failed: \(item["name"]!)")
            }
        }
        let data = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        let report = try JSONDecoder().decode(HistoryReport.self, from: data)
        let raw = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        let expected = raw["gateway_stats"] as! [String: Any]
        let model = HistoryModel(directory: FileManager.default.temporaryDirectory)
        model.report = report
        model.target = "gateway"
        model.selectInterval("full")
        precondition(model.stats.samples == expected["samples"] as! Int)
        if let median = expected["median_ms"] as? Double {
            precondition(abs(model.stats.median! - median) < 0.000001)
        }
        if let p95 = expected["p95_ms"] as? Double {
            precondition(abs(model.stats.p95! - p95) < 0.000001)
        }
        let half = max(1, report.duration_seconds / 2)
        model.setRange(start: 0, end: half)
        let expectedWindow = report.points.filter { $0.kind == "gateway" && $0.at <= report.start + half }
        precondition(model.stats.samples == expectedWindow.count)
        precondition(model.plot.allSatisfy { $0.at >= model.lower && $0.at <= model.upper })
        let points = (0..<10000).map { i in
            PlotPoint(at: Double(i), value: i == 777 ? nil : (i == 532 ? 9999 : 5), series: "test", segment: 0)
        }
        let reduced = reducePlot(points)
        precondition(reduced.count < 1500)
        precondition(reduced.contains { $0.value == 9999 })
        precondition(reduced.contains { $0.value == nil })
        precondition(historicalStats([]).median == nil)
        checkComparison(using: report)
        model.selectInterval("full")
        let before = HistoryWindow(start: model.rangeStart, end: model.rangeEnd)
        model.beginSelection(at: report.start + 20)
        model.updateSelection(at: report.start + 60)
        precondition(model.rangeEnd == before.end) // no zoom until mouse release
        model.finishSelection()
        precondition(abs(model.rangeStart - 20) < 0.001 && abs(model.rangeEnd - 60) < 0.001)
        model.undoZoom()
        precondition(model.rangeEnd == before.end && model.rangeStart == before.start)
        model.beginSelection(at: report.start + 60)
        model.updateSelection(at: report.start + 20)
        model.finishSelection()
        precondition(abs(model.rangeStart - 20) < 0.001 && abs(model.rangeEnd - 60) < 0.001)
        model.undoZoom()
        model.beginSelection(at: report.start + 20)
        model.updateSelection(at: report.start + 80)
        model.cancelSelection(); model.finishSelection()
        precondition(model.rangeEnd == before.end)
        if let match = report.match {
            precondition(HistoryModel.reportArguments(report.reference) == ["--session", report.session.id, "--match", match.id])
            model.target = "all"; model.selectInterval("full")
            let destination = raw["destination_stats"] as! [String: Any]
            precondition(model.stats.samples == destination["samples"] as! Int)
            let catalog = MonitorModel()
            catalog.loadHistory()
            precondition(catalog.matches.contains { $0.id == report.reference })
        }
        model.metric = "traffic"; model.recalculate()
        if let incoming = model.seriesNames.firstIndex(of: "Incoming"),
           let outgoing = model.seriesNames.firstIndex(of: "Outgoing") {
            let a = NSColor(model.seriesColors[incoming]).usingColorSpace(.deviceRGB)!
            let b = NSColor(model.seriesColors[outgoing]).usingColorSpace(.deviceRGB)!
            precondition(a.blueComponent > a.redComponent + 0.3)
            precondition(b.redComponent > b.blueComponent + 0.3)
        }
        let mouse = ChartBrushMouseView(frame: NSRect(x: 0, y: 0, width: 200, height: 100))
        var calls: [String] = []
        mouse.onStart = { _ in calls.append("start") }
        mouse.onMove = { _ in calls.append("move") }
        mouse.onEnd = { _, dragged in calls.append(dragged ? "commit" : "click") }
        mouse.onReset = { calls.append("reset") }
        func event(_ type: NSEvent.EventType, _ x: Double, count: Int = 1) -> NSEvent {
            NSEvent.mouseEvent(with: type, location: NSPoint(x: x, y: 20), modifierFlags: [],
                               timestamp: 0, windowNumber: 0, context: nil, eventNumber: 1,
                               clickCount: count, pressure: 1)!
        }
        mouse.mouseDown(with: event(.leftMouseDown, 20))
        mouse.mouseDragged(with: event(.leftMouseDragged, 100))
        mouse.mouseUp(with: event(.leftMouseUp, 100))
        precondition(calls == ["start", "move", "commit"])
        calls = []
        mouse.mouseDown(with: event(.leftMouseDown, 20))
        mouse.mouseUp(with: event(.leftMouseUp, 22))
        precondition(calls == ["start", "click"])
        calls = []
        mouse.mouseDown(with: event(.leftMouseDown, 20, count: 2))
        precondition(calls == ["reset"])
        calls = []
        mouse.onCancel = { calls.append("cancel") }
        mouse.mouseDown(with: event(.leftMouseDown, 20))
        mouse.mouseDragged(with: event(.leftMouseDragged, 100))
        mouse.keyDown(with: NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [],
                           timestamp: 0, windowNumber: 0, context: nil, characters: "\u{1b}",
                           charactersIgnoringModifiers: "\u{1b}", isARepeat: false, keyCode: 53)!)
        mouse.mouseUp(with: event(.leftMouseUp, 100))
        precondition(calls == ["start", "move", "cancel"])
        print("Native checks passed: historical scope, match isolation, statistics, four comparison metrics, equal elapsed windows, missing values, line breaks, downsampling, drag-release, reverse selection, cancel, undo, click threshold, and double-click reset.")
    }

    @MainActor static func checkComparison(using template: HistoryReport) {
        var first = template, second = template
        first.start = 1000; first.end = 1100; first.duration_seconds = 100
        second.start = 2000; second.end = 2080; second.duration_seconds = 80
        let host = "203.0.113.1"
        func sample(_ at: Double, _ incoming: Double, _ packets: Double?, _ gap: Double?, _ maxGap: Double?, target: String = "203.0.113.1") -> HistorySample {
            HistorySample(at: at, incoming_bps: incoming, outgoing_bps: incoming * 2,
                          selected_host: target, incoming_pps: packets, outgoing_pps: packets,
                          gap_p95_ms: gap, gap_max_ms: maxGap)
        }
        first.samples = [sample(1010, 999000, 999, 999, 999),
                         sample(1025, 2000, 50, 20, 40),
                         sample(1027, 10000, 999, 999, 999, target: "203.0.113.99"),
                         sample(1030, 4000, nil, nil, nil),
                         sample(1031, 6000, 0, 21, 50),
                         sample(1079, 8000, 54, 19, 30),
                         sample(1085, 999000, 999, 999, 999)]
        second.samples = [sample(2025, 3000, 53, 19, 21), sample(2090, 999000, 999, 999, 999)]
        first.points = [HistoryPoint(at: 1010, host: host, ms: 999, kind: "destination"),
                        HistoryPoint(at: 1025, host: host, ms: 5, kind: "destination"),
                        HistoryPoint(at: 1030, host: host, ms: nil, kind: "destination"),
                        HistoryPoint(at: 1031, host: host, ms: 7, kind: "destination"),
                        HistoryPoint(at: 1032, host: "203.0.113.99", ms: 999, kind: "destination"),
                        HistoryPoint(at: 1026, host: "192.168.1.1", ms: 1, kind: "gateway")]
        second.points = [HistoryPoint(at: 2025, host: "203.0.113.2", ms: nil, kind: "destination"),
                         HistoryPoint(at: 2030, host: "203.0.113.2", ms: nil, kind: "destination"),
                         HistoryPoint(at: 2026, host: "192.168.1.1", ms: 2, kind: "gateway")]
        let window = alignedComparisonWindow(first, second, selection: HistoryWindow(start: 20, end: 90))!
        precondition(window == HistoryWindow(start: 20, end: 80))
        precondition(alignedComparisonWindow(first, second, selection: HistoryWindow(start: 85, end: 95)) == nil)
        func trace(_ report: HistoryReport, _ metric: HistoryMetric, _ field: String, target: String = "203.0.113.1") -> ComparisonTrace {
            comparisonTrace(report, window: window, metric: metric, field: field, target: target, name: "Test")
        }
        let traffic = trace(first, .traffic, "Incoming")
        precondition(traffic.values == [2, 10, 4, 6, 8] && traffic.median == 6)
        precondition(trace(first, .traffic, "Outgoing").median == 12)
        precondition(trace(second, .traffic, "Incoming").values == [3])
        precondition(traffic.points.first?.at == 25 && trace(second, .traffic, "Incoming").points.first?.at == 25)
        let packets = trace(first, .packets, "Incoming")
        precondition(packets.values == [50, 0, 54] && packets.median == 50 && packets.p05 == 5)
        precondition(packets.points[0].segment != packets.points[3].segment) // missing samples break the line
        precondition(packets.points[3].segment != packets.points[4].segment) // unobserved time breaks the line
        precondition(trace(first, .gaps, HistoryMetric.gaps.fields[0]).median == 20)
        precondition(trace(first, .gaps, HistoryMetric.gaps.fields[1]).median == 40)
        let latency = trace(first, .latency, "ICMP RTT")
        precondition(latency.median == 6 && latency.probeStats.samples == 3 && latency.probeStats.replies == 2)
        precondition(latency.points.first?.segment != latency.points.last?.segment)
        let unanswered = trace(second, .latency, "ICMP RTT", target: "all")
        precondition(unanswered.values.isEmpty && unanswered.median == nil && unanswered.probeStats.unanswered == 100)
        precondition(trace(second, .packets, "Incoming", target: "all").median == 53)
        precondition(trace(first, .latency, "ICMP RTT", target: "gateway").median == 1)
        precondition(trace(second, .latency, "ICMP RTT", target: "gateway").median == 2)
        second.samples = []
        precondition(trace(second, .packets, "Incoming").median == nil)
        let history = HistoryModel(directory: FileManager.default.temporaryDirectory)
        history.report = first; history.comparison = second
        history.selectInterval("full")
        history.beginSelection(at: first.start + 60)
        history.updateSelection(at: first.start + 20)
        precondition(history.rangeStart == 0 && history.rangeEnd == 100)
        history.finishSelection()
        precondition(history.rangeStart == 20 && history.rangeEnd == 60)
        precondition(alignedComparisonWindow(first, second, selection: HistoryWindow(start: history.rangeStart, end: history.rangeEnd)) == HistoryWindow(start: 20, end: 60))
        history.beginSelection(at: first.start + 25)
        history.updateSelection(at: first.start + 40)
        history.cancelSelection(); history.finishSelection()
        precondition(history.rangeStart == 20 && history.rangeEnd == 60)
        history.undoZoom()
        precondition(alignedComparisonWindow(first, second, selection: HistoryWindow(start: history.rangeStart, end: history.rangeEnd)) == HistoryWindow(start: 0, end: 80))
        history.setRange(start: 20, end: 60, remember: true)
        history.selectInterval("full")
        precondition(history.rangeStart == 0 && history.rangeEnd == 100 && history.zoomStack.isEmpty)
    }
}
#endif
