# GameDesk for Windows

This preview monitors eFootball network traffic and displays a live UDP arrival-gap overlay. Its control window opens when you launch the app. Closing the window keeps GameDesk in the notification area.

## Run the preview

1. Install the x64 .NET 10 Desktop Runtime if Windows requests it.
2. Open `GameDesk.exe` and select **Start network monitor**. Windows requests administrator permission for the ETW collector. The desktop app runs under the desktop user.
3. Play in windowed or borderless mode. Select **Show in-game overlay** or press **Ctrl+Alt+F9**. Press **Ctrl+Alt+F10** to log a felt-lag marker during a detected session.

The overlay displays the provider and region for the selected match candidate when its IP matches the eFootball Net prefix table. A global range is shown as **Global edge**. Treat the label as a provider and region estimate.

Select **Detailed overlay** or use the shortcut shown beside it, usually **Ctrl+Alt+F11**, to see the last 15 seconds of UDP gaps, match RTT, and gateway RTT together. All three graphs use the same elapsed time. Each graph scales its values independently. RTT probes run about every two seconds. Crosses mark missing probe values.

The overlay sits flush against the top-right corner of the monitor showing eFootball. It uses a single horizontal strip with a short provider label, the estimated server region, and **UDP**, **RTT**, and **GW** readings in milliseconds. The region gets priority when space is tight. Orange marks a detected UDP spike, a probe timeout, or an RTT rise above the recent baseline. The RTT alert needs three earlier replies. Compact mode shows the readouts and detailed mode adds three side-by-side charts.

Launch `GameDesk.exe` again or double-click the notification area icon to reopen the control window. Run `GameDesk.exe --demo` to preview the overlay with sample data.

The overlay picks an active bidirectional UDP flow from the eFootball process. It compares observed gaps with the flow's recent typical cadence. A UDP gap can come from the sending cadence or the network. RTT and gateway values come from separate ICMP probes. A dash means a value is unavailable. Windows delivers trace events in batches, so a confirmed spike can reach the overlay after the next packet already arrived.

**Open session logs** opens `%LOCALAPPDATA%\GameDesk\sessions`. Logs include endpoint addresses, UDP gap samples, probe results, and felt-lag markers. They stay on the machine. The session clock aligns network samples and markers.

## Review a session

Open **Session review** from the GameDesk panel or notification-area menu. Pick a session to see incoming UDP gap peaks, match and gateway RTT, and the times marked **Felt lag**. The session summary shows the typical UDP gap, peak, and match RTT p95. Click the timeline or use **Jump to** to inspect a marker, UDP spike, or the largest observed gap. The detail row shows the five seconds on either side. **Around selection** zooms both charts together. Time is elapsed since the session log began.

RTT uses successful ICMP replies. Missing replies leave gaps in the chart. UDP points show the largest observed arrival gap per collection bucket. A gap spike can reflect either the sending cadence or conditions along the path.

Choose a second recording under **Compare with** to compare UDP gap peaks, match RTT, and gateway RTT on three synchronized charts. The primary session is solid blue and the second session is dashed orange. **Shared elapsed time** starts at each recording's beginning and ends when the shorter recording ends. The p95 values and incident summaries use the same time interval for both sessions. Different endpoints and playing conditions can affect the comparison.

## Build and verify

To refresh the bundled provider table after updating the macOS app's IP snapshots, run `python3 tools/prepare-windows-providers.py` from the repository root.

```powershell
dotnet publish .\GameDesk.Windows.csproj -c Release -r win-x64 --self-contained false
```

Run the network self-test from an elevated terminal. Run the overlay self-test from the signed-in desktop to verify hotkey registration.

```powershell
$app = '.\bin\Release\net10.0-windows\win-x64\publish\GameDesk.exe'
Start-Process $app -Wait -ArgumentList '--self-test ipv4.json ipv4'
Start-Process $app -Wait -ArgumentList '--self-test ipv6.json ipv6'
Start-Process $app -Wait -ArgumentList '--self-test-collector collector.json'
Start-Process $app -Wait -ArgumentList '--self-test-overlay overlay.json overlay.png'
Start-Process $app -Wait -ArgumentList '--self-test-panel panel.json panel.png'
$logs = Join-Path $env:LOCALAPPDATA 'GameDesk\sessions'
Start-Process $app -Wait -ArgumentList ('--self-test-review "{0}" review.json review.png' -f $logs)
```

For gameplay performance measurements, keep the game scene and settings fixed. Compare game alone, collector active with overlay hidden, then collector and overlay active. Use [PresentMon's console app](https://github.com/GameTechDev/PresentMon/releases) to capture `eFootball.exe` frame times and presentation modes. Compare p95 and p99 frame time across repeated runs.

