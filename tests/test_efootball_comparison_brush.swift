import AppKit
import SwiftUI

struct BrushTestView: View {
    @ObservedObject var history: HistoryModel
    let first: HistoryReport
    let second: HistoryReport
    var body: some View {
        if let window = alignedComparisonWindow(first, second, selection: HistoryWindow(start: history.rangeStart, end: history.rangeEnd)) {
            MatchComparisonPanel(history: history, primary: first, other: second, window: window,
                                 metric: .packets, target: "all")
                .padding(20).frame(width: 760).environment(\.colorScheme, .dark)
        }
    }
}

@main struct BrushIntegration {
    @MainActor static func main() throws {
        NSApplication.shared.setActivationPolicy(.prohibited)
        guard CommandLine.arguments.count == 3 else { fatalError("Provide primary and comparison report JSON paths") }
        let first = try JSONDecoder().decode(HistoryReport.self, from: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1])))
        let second = try JSONDecoder().decode(HistoryReport.self, from: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[2])))
        let history = HistoryModel(directory: FileManager.default.temporaryDirectory)
        history.report = first; history.comparison = second
        let duration = min(first.duration_seconds, second.duration_seconds)
        precondition(duration > 8)
        let initialStart = duration * 0.1, initialEnd = duration * 0.9
        let expectedStart = initialStart + (initialEnd - initialStart) * 0.25
        let expectedEnd = initialStart + (initialEnd - initialStart) * 0.75
        history.setRange(start: initialStart, end: initialEnd)
        let host = NSHostingView(rootView: BrushTestView(history: history, first: first, second: second))
        let window = NSWindow(contentRect: NSRect(x: -10000, y: -10000, width: 760, height: 1000),
                              styleMask: .borderless, backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        window.orderBack(nil)
        func flush() {
            host.layoutSubtreeIfNeeded()
            window.displayIfNeeded()
            RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.15))
        }
        func surfaces(_ view: NSView) -> [ChartBrushMouseView] {
            (view as? ChartBrushMouseView).map { [$0] } ?? view.subviews.flatMap(surfaces)
        }
        func event(_ type: NSEvent.EventType, view: NSView, fraction: Double, clicks: Int = 1) -> NSEvent {
            let p = view.convert(NSPoint(x: view.bounds.width * fraction, y: view.bounds.height / 2), to: nil)
            return NSEvent.mouseEvent(with: type, location: p, modifierFlags: [], timestamp: 0,
                                     windowNumber: window.windowNumber, context: nil, eventNumber: 1,
                                     clickCount: clicks, pressure: 1)!
        }
        flush()
        var charts = surfaces(host)
        precondition(charts.count == 2, "Expected native mouse surfaces in both comparison charts; found \(charts.count)")
        let firstChart = charts[0]
        firstChart.mouseDown(with: event(.leftMouseDown, view: firstChart, fraction: 0.25))
        firstChart.mouseDragged(with: event(.leftMouseDragged, view: firstChart, fraction: 0.75))
        precondition(history.rangeStart == initialStart && history.rangeEnd == initialEnd, "Drag must stay provisional")
        precondition(abs(history.selectionStart! - (first.start + expectedStart)) < 0.05, "Elapsed axis must map to the primary recording's timestamp")
        firstChart.mouseUp(with: event(.leftMouseUp, view: firstChart, fraction: 0.75))
        precondition(abs(history.rangeStart - expectedStart) < 0.05 && abs(history.rangeEnd - expectedEnd) < 0.05)
        flush()
        charts = surfaces(host)
        charts[0].mouseDown(with: event(.leftMouseDown, view: charts[0], fraction: 0.5, clicks: 2))
        precondition(history.rangeStart == 0 && history.rangeEnd == first.duration_seconds)
        flush()
        charts = surfaces(host)
        let end = min(first.duration_seconds, second.duration_seconds)
        charts[1].mouseDown(with: event(.leftMouseDown, view: charts[1], fraction: 0.75))
        charts[1].mouseDragged(with: event(.leftMouseDragged, view: charts[1], fraction: 0.25))
        charts[1].mouseUp(with: event(.leftMouseUp, view: charts[1], fraction: 0.25))
        precondition(abs(history.rangeStart - end * 0.25) < 0.05 && abs(history.rangeEnd - end * 0.75) < 0.05,
                     "Reverse drag on the second chart must zoom the same shared window")
        flush()
        charts = surfaces(host)
        let before = HistoryWindow(start: history.rangeStart, end: history.rangeEnd)
        charts[0].mouseDown(with: event(.leftMouseDown, view: charts[0], fraction: 0.25))
        charts[0].mouseDragged(with: event(.leftMouseDragged, view: charts[0], fraction: 0.75))
        charts[0].keyDown(with: NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [], timestamp: 0,
                                               windowNumber: window.windowNumber, context: nil, characters: "\u{1b}",
                                               charactersIgnoringModifiers: "\u{1b}", isARepeat: false, keyCode: 53)!)
        charts[0].mouseUp(with: event(.leftMouseUp, view: charts[0], fraction: 0.75))
        precondition(history.rangeStart == before.start && history.rangeEnd == before.end && history.selectionStart == nil)
        history.undoZoom()
        precondition(history.rangeStart == 0 && history.rangeEnd == first.duration_seconds)
        window.close()
        print("Rendered comparison brush integration passed: both native chart surfaces, correct elapsed-axis mapping, release-only zoom, double-click reset, reverse drag on second chart, Escape cancel, and shared Back history.")
    }
}
