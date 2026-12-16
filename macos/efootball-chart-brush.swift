import AppKit
import SwiftUI
import Charts

// Native mouse tracking keeps click-drag-release and Escape deterministic;
// it does not monitor keyboard or mouse events outside this chart.
@MainActor
final class ChartBrushMouseView: NSView {
    var onStart: (CGFloat) -> Void = { _ in }
    var onMove: (CGFloat) -> Void = { _ in }
    var onEnd: (CGFloat, Bool) -> Void = { _, _ in }
    var onHover: (CGFloat?) -> Void = { _ in }
    var onReset: () -> Void = {}
    var onCancel: () -> Void = {}
    private var startX: CGFloat?
    private var tracking: NSTrackingArea?
    override var acceptsFirstResponder: Bool { true }
    override var isOpaque: Bool { false }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let tracking { removeTrackingArea(tracking) }
        let area = NSTrackingArea(rect: .zero, options: [.mouseMoved, .mouseEnteredAndExited,
                                   .activeInKeyWindow, .inVisibleRect], owner: self)
        tracking = area
        addTrackingArea(area)
    }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .crosshair) }
    private func x(_ event: NSEvent) -> CGFloat {
        min(bounds.width, max(0, convert(event.locationInWindow, from: nil).x))
    }
    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)
        if event.clickCount == 2 {
            startX = nil
            onCancel()
            onReset()
            return
        }
        let position = x(event)
        startX = position
        onStart(position)
    }
    override func mouseDragged(with event: NSEvent) {
        guard startX != nil else { return }
        onMove(x(event))
    }
    override func mouseUp(with event: NSEvent) {
        guard let start = startX else { return }
        let end = x(event)
        startX = nil
        onEnd(end, abs(end - start) >= 6)
    }
    override func mouseMoved(with event: NSEvent) { if startX == nil { onHover(x(event)) } }
    override func mouseExited(with event: NSEvent) { if startX == nil { onHover(nil) } }
    override func keyDown(with event: NSEvent) {
        if event.keyCode == 53 {
            startX = nil
            onCancel()
        } else { super.keyDown(with: event) }
    }
}

struct ChartMouseSurface: NSViewRepresentable {
    var onStart: (CGFloat) -> Void
    var onMove: (CGFloat) -> Void
    var onEnd: (CGFloat, Bool) -> Void
    var onHover: (CGFloat?) -> Void
    var onReset: () -> Void
    var onCancel: () -> Void
    func makeNSView(context: Context) -> ChartBrushMouseView {
        let view = ChartBrushMouseView()
        configure(view)
        return view
    }
    func updateNSView(_ view: ChartBrushMouseView, context: Context) { configure(view) }
    private func configure(_ view: ChartBrushMouseView) {
        view.onStart = onStart; view.onMove = onMove; view.onEnd = onEnd
        view.onHover = onHover; view.onReset = onReset; view.onCancel = onCancel
    }
}

struct HistoryBrushOverlay: View {
    @ObservedObject var history: HistoryModel
    let proxy: ChartProxy
    let frame: CGRect
    var tracksHover = true
    // Comparison charts plot elapsed minutes; the selection model stores
    // absolute timestamps shared with the main history chart.
    var elapsedOrigin: Double? = nil

    private func time(_ x: CGFloat) -> Double? {
        if let origin = elapsedOrigin {
            let minutes: Double? = proxy.value(atX: min(frame.width, max(0, x)))
            return minutes.map { origin + $0 * 60 }
        }
        let date: Date? = proxy.value(atX: min(frame.width, max(0, x)))
        return date?.timeIntervalSince1970
    }
    private func position(_ time: Double) -> CGFloat {
        if let origin = elapsedOrigin {
            return min(frame.width, max(0, proxy.position(forX: (time - origin) / 60) ?? 0))
        }
        return min(frame.width, max(0, proxy.position(forX: Date(timeIntervalSince1970: time)) ?? 0))
    }
    var body: some View {
        ZStack(alignment: .topLeading) {
            ChartMouseSurface(onStart: { x in
                if let at = time(x) { history.beginSelection(at: at) }
            }, onMove: { x in
                if let at = time(x) { history.updateSelection(at: at) }
            }, onEnd: { x, moved in
                if let at = time(x) { history.updateSelection(at: at) }
                if !moved { history.cancelSelection() }
                history.finishSelection()
            }, onHover: { x in
                guard tracksHover else { return }
                history.hoverDate = x.flatMap(time).map { Date(timeIntervalSince1970: $0) }
            }, onReset: { history.selectInterval("full") }, onCancel: { history.cancelSelection() })
            if let start = history.selectionStart, let end = history.selectionEnd {
                let left = min(position(start), position(end))
                let right = max(position(start), position(end))
                Rectangle().fill(.cyan.opacity(0.18))
                    .overlay(Rectangle().stroke(.cyan.opacity(0.8), lineWidth: 1))
                    .frame(width: max(1, right - left), height: frame.height)
                    .offset(x: left).allowsHitTesting(false)
            }
        }.frame(width: frame.width, height: frame.height)
            .position(x: frame.midX, y: frame.midY)
    }
}
