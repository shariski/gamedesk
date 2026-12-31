#if EFOOTBALL_CLIP_BUTTON_TESTS
import Foundation

@main
struct ClipButtonChecks {
    static func main() {
        let press: [UInt8] = [0x03, 0x03, 0x00, 0x45, 0, 0, 0, 0, 0, 0, 0, 0, 0]
        var rel = [UInt8](repeating: 0, count: 13); rel[0] = 0x03
        precondition(isClipComboReport(press))
        precondition(!isClipComboReport(rel))
        var state = ClipButtonState()
        precondition(state.consume(press))
        precondition(!state.consume(press))
        precondition(!state.consume(press))
        precondition(!state.consume(rel))
        precondition(state.consume(press))
        var wrongMods = press; wrongMods[1] = 0x01
        precondition(!isClipComboReport(wrongMods))
        var extraMod = press; extraMod[1] = 0x07
        precondition(!isClipComboReport(extraMod))
        var noF12 = press; noF12[3] = 0x44
        precondition(!isClipComboReport(noF12))
        let t0 = Date(timeIntervalSince1970: 1000)
        var retry = ClipButtonRetry()
        precondition(retry.due(at: t0))
        retry.failed(at: t0)
        precondition(!retry.due(at: t0.addingTimeInterval(4.9)))
        precondition(retry.due(at: t0.addingTimeInterval(5.0)))
        retry.succeeded()
        precondition(retry.due(at: t0))
        print("clip button checks passed")
    }
}
#endif
