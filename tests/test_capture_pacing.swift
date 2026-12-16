import Foundation
import CoreMedia

@main
struct CapturePacingTests {
    static func main() {
        let native60 = captureFrameInterval(fps: 60, displayRefreshRates: [60], followsDisplay: true)
        precondition(native60 == .zero, "60 Hz may follow the display without exceeding the target")
        precondition(captureFrameInterval(fps: 60, displayRefreshRates: [59.94], followsDisplay: true) == .zero)
        for rates in [[], [0], [Double.nan], [Double.infinity], [120], [144], [60, 120], [60, 0]] {
            let interval = captureFrameInterval(fps: 60, displayRefreshRates: rates, followsDisplay: true)
            precondition(interval == CMTime(value: 1, timescale: 60), "Unknown/faster displays must remain capped: \(rates)")
        }
        precondition(captureFrameInterval(fps: 30, displayRefreshRates: [60], followsDisplay: true) == CMTime(value: 1, timescale: 30))
        precondition(captureFrameInterval(fps: 60, displayRefreshRates: [60], followsDisplay: false) == CMTime(value: 1, timescale: 60))
        print("Capture pacing: native cadence and high-refresh/unknown-display guards passed")
    }
}
