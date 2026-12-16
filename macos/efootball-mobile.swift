import AppKit
import SwiftUI

struct MobileBaselines: View {
    var baselines: [NetworkBaseline]
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Mac network baselines").font(.headline)
            Text("Each probe is bound to its named Mac interface. The Mac Wi-Fi may use a different access point than the iPhone.")
                .font(.caption).foregroundStyle(.secondary)
            Grid(alignment: .leading, horizontalSpacing: 22, verticalSpacing: 7) {
                GridRow {
                    Text("Mac path"); Text("Destination"); Text("Median"); Text("p95"); Text("Unanswered")
                }.font(.caption.bold()).foregroundStyle(.secondary)
                ForEach(baselines) { row in
                    GridRow {
                        Text("\(row.name) · \(row.interface)")
                        Text(row.scope == "gateway" ? "Gateway · \(row.target)" : "Internet · \(row.target)")
                        Text("\(ms(row.stats.median_ms)) ms")
                        Text("\(ms(row.stats.p95_ms)) ms")
                        Text("\(ms(row.stats.unanswered_percent))%")
                    }.font(.caption.monospaced())
                }
            }
            if baselines.isEmpty {
                Text("Baselines start with the recording. They measure ICMP responses, not game packet loss.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }
}

struct MobileWorkspace: View {
    @ObservedObject var model: MonitorModel
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("iPhone over USB", systemImage: "iphone").font(.title2.bold())
                Spacer()
                Picker("Game connection", selection: $model.mobileTransport) {
                    Text("Wi-Fi").tag("wifi")
                    Text("USB internet from Mac").tag("usb")
                }.labelsHidden().frame(width: 190).disabled(model.engineRunning)
                    .onChange(of: model.mobileTransport) {
                        model.mobileNetworkLabel = model.mobileTransport == "usb" ? "USB via Mac Ethernet" : ""
                    }
                TextField("Connection label", text: $model.mobileNetworkLabel)
                    .textFieldStyle(.roundedBorder).frame(width: 220).disabled(model.engineRunning)
                    .help("Enter a name for this connection. Stop and start a new recording after changing networks.")
                Button("Start recording") { model.activeTab = "live"; model.start() }
                    .disabled(model.engineRunning || model.mobileNetworkLabel.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Button("Stop") { model.stop() }.disabled(!model.engineRunning)
            }
            Text(model.mobileTransport == "usb" ?
                 "USB internet from Mac: enable Content Caching → Internet Connection, connect the iPhone, then disable iPhone Wi-Fi, cellular data and Personal Hotspot. The Mac must use Ethernet." :
                 "Connect and unlock the iPhone, tap Trust, then open eFootball. USB carries the capture; the game keeps using Wi-Fi. Stop and start a new recording when changing networks.")
                .font(.callout).foregroundStyle(.secondary)
            Label("Packet rates and arrival gaps come from the iPhone. Every RTT, unanswered probe, and traceroute shown here comes from the Mac, including in History and Insights.", systemImage: "info.circle")
                .font(.caption).foregroundStyle(.cyan).fixedSize(horizontal: false, vertical: true)
            PhonePerformance(device: model.isFresh ? model.state?.phone_device : nil,
                             auxiliary: model.isFresh ? model.state?.auxiliary_port443_pps : nil)
            MobileBaselines(baselines: model.state?.baselines ?? [])
            Picker("iPhone view", selection: $model.activeTab) {
                Text("Live capture").tag("live")
                Text("iPhone history").tag("history")
                Text("iPhone insights").tag("insights")
            }.pickerStyle(.segmented).frame(maxWidth: 460)
            content
        }.padding(18).padding(.top, 38).frame(minWidth: 1050, minHeight: 850)
            .background(Color(red: 0.045, green: 0.06, blue: 0.085)).preferredColorScheme(.dark)
    }

    @ViewBuilder private var content: some View {
        switch model.activeTab {
        case "history": HistoryExplorer(monitor: model)
        case "insights": InsightsExplorer(monitor: model)
        default: Dashboard(model: model)
        }
    }
}

struct PhonePerformance: View {
    var device: PhoneDevice?
    var auxiliary: Double?
    private func fresh(_ at: Double?, age: Double) -> Bool {
        guard let at else { return false }
        return Date().timeIntervalSince1970 - at < age
    }
    private func reading(_ name: String, _ value: Double?, _ unit: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(name).font(.system(size: 10)).foregroundStyle(.secondary)
            Text("\(ms(value)) \(unit)").font(.callout.monospacedDigit()).foregroundStyle(.cyan)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text("iPhone performance").font(.headline)
                Spacer()
                if device?.developer_mode == false {
                    Text("Developer Mode is off · CPU / graphics unavailable").font(.caption).foregroundStyle(.orange)
                }
            }
            HStack(spacing: 18) {
                reading("Display FPS", fresh(device?.graphics_at, age: 6) ? device?.display_fps : nil, "fps")
                reading("Game process CPU", fresh(device?.process_at, age: 6) ? device?.cpu_percent : nil, "%")
                    .help("100% is one CPU core. Multicore use can exceed 100%.")
                reading("Device GPU", fresh(device?.graphics_at, age: 6) ? device?.gpu_device_percent : nil, "%")
                reading("Battery temperature", fresh(device?.health_at, age: 15) ? device?.battery_temperature_c : nil, "°C")
                reading("Additional port 443 traffic", auxiliary, "packets/s")
            }
            Text("FPS: whole-display Core Animation · GPU: whole device · temperature: battery sensor · additional traffic: game-attributed connections outside the match. No per-frame input latency is measured.")
                .font(.system(size: 10)).foregroundStyle(.secondary)
        }.padding(12).background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }
}
