import AppKit
import SwiftUI

@main struct InsightsChecks {
    @MainActor static func main() throws {
        let data = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        let report = try JSONDecoder().decode(InsightsReport.self, from: data)
        precondition(!report.matches.isEmpty)
        let model = InsightsModel(directory: FileManager.default.temporaryDirectory)
        model.report = report
        model.metric = .rtt
        precondition(model.available.count == model.filtered.filter { $0.value("rtt_median_ms") != nil }.count)
        precondition(model.groups.reduce(0) { $0 + $1.matches.count } == model.filtered.count)
        for row in report.matches {
            precondition(row.value("game_loss_percent") == nil && row.value("fps") == nil && row.value("frame_time_ms") == nil)
        }
        var first = report.matches[0], second = report.matches[0], short = report.matches[0]
        first.id = "one"; first.provider = "Google Cloud"; first.mode = "Division"; first.eligible = true
        first.wifi_label = "Room Wi-Fi"; first.source = "iphone_usb"; first.probe_source = "Mac default route"
        first.host = "203.0.113.1"; first.experience = MatchExperience(rating: "Heavy", onset: "From start", notes: "Test", updated_at: nil)
        first.metrics = ["rtt_median_ms": 5, "gap_max_ms": 40]; first.quality.packet_coverage_percent = 100
        first.start = Calendar.current.date(from: DateComponents(year: 2026, month: 11, day: 9, hour: 15))!.timeIntervalSince1970
        second = first; second.id = "two"; second.provider = "Amazon Web Services"; second.host = "203.0.113.2"
        second.wifi_label = "Main Wi-Fi"
        second.metrics = ["rtt_median_ms": nil, "gap_max_ms": 20]; second.quality.packet_coverage_percent = 80
        second.experience = .unrated; second.start = first.start + 3600
        short = first; short.id = "short"; short.eligible = false; short.metrics = ["rtt_median_ms": 0, "gap_max_ms": 0]
        var fixture = report; fixture.matches = [first, second, short]; model.report = fixture
        first.metrics["display_fps"] = 60; first.metrics["battery_temperature_c"] = 36.5
        var telemetryFixture = fixture; telemetryFixture.matches = [first, second]
        model.report = telemetryFixture; model.metric = .displayFPS
        precondition(model.available.count == 1 && model.available[0].id == "one")
        precondition(ResearchMetric.displayFPS.unit == "fps" && ResearchMetric.batteryTemperature.unit == "°C")
        model.report = fixture; model.metric = .rtt
        model.groupBy = "wifi"
        precondition(model.groups.count == 2)
        model.wifi = "Room Wi-Fi"; precondition(model.filtered.map(\.id) == ["one"])
        model.wifi = "all"; model.groupBy = "provider"
        let mobile = MonitorModel(isMobile: true)
        precondition(mobile.directory.lastPathComponent == "mobile" && !mobile.engineRunning && !mobile.appActive)
        model.metric = .rtt
        precondition(model.filtered.count == 2 && model.available.count == 1)
        let missingGroup = model.groups.first { $0.name == "AWS" }!
        precondition(missingGroup.values.isEmpty && missingGroup.median == nil)
        model.metric = .gap; precondition(model.available.count == 2)
        model.provider = "Amazon Web Services"; precondition(model.filtered.map(\.id) == ["two"])
        model.provider = "all"; model.rating = "Heavy"; precondition(model.filtered.map(\.id) == ["one"])
        model.rating = "all"; model.requireCoverage = true; precondition(model.filtered.map(\.id) == ["one"])
        model.requireCoverage = false; model.onset = "From start"; precondition(model.filtered.map(\.id) == ["one"])
        model.onset = "unspecified"; precondition(model.filtered.map(\.id) == ["two"])
        model.onset = "all"
        model.requireCoverage = false; model.endpoint = "203.0.113.2"; precondition(model.filtered.map(\.id) == ["two"])
        model.endpoint = "all"; model.hour = "15"; precondition(model.filtered.map(\.id) == ["one"])
        model.hour = "all"; model.includeShort = true; model.metric = .rtt
        precondition(model.available.count == 2 && model.available.contains { $0.value("rtt_median_ms") == 0 })
        model.includeShort = false; model.groupBy = "day"
        precondition(model.groups.count == 1 && model.groups[0].name == "2026-11-09")
        model.useDates = true
        model.from = Date(timeIntervalSince1970: first.start); model.through = model.from
        precondition(model.filtered.count == 2)
        model.from = Calendar.current.date(byAdding: .day, value: 1, to: model.from)!
        precondition(model.filtered.isEmpty)
        let draft = ExperienceDraft(.unrated)
        precondition(!draft.dirty)
        draft.rating = "Heavy"; draft.onset = "From start"; precondition(draft.dirty)
        draft.reset(first.experience); precondition(!draft.dirty && draft.notes == "Test")
        print("Insights native checks passed: real archive decoding, unavailable metrics, group counts, filters, local dates/hours, coverage, short intervals, genuine zero, and independent experience drafts.")
    }
}
