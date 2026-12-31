# eFootball Net

A standalone macOS utility for observing game connections and recording a local
network baseline. Network monitoring works independently of the GameDesk service.
Optional match video recording uses the installed local GameDesk recorder.
All interface text and exported labels are in English.

The app opens in **History → Matches** so you can review each match after playing.
Monitoring continues while that view is open or the app is in the background.
**Live monitor** is available as a secondary tab.
Menu-only recordings stay under **Sessions**, outside the match list.

## Automatic match video

In **Live monitor**, enable **Automatically record match video**, also available
in the **Monitor** menu. Keep eFootball Net open while playing on the Mac and
enable **packet details** so the app can identify sustained bidirectional match
UDP. macOS may request administrator permission for packet observation.

The app starts the existing local video recorder when a match connection is
detected, after the detector's initial traffic window (at least five seconds).
It stops after more than 15 seconds without qualifying match traffic, when the
endpoint changes, when the game closes, when the setting is disabled, or when
the monitor closes. A brief traffic pause keeps the same video. These are
connection boundaries; exact kickoff, the final whistle and result screens are
not identified. A changed endpoint creates a separate video.

The setting persists across app launches and is off by default. It applies only
to desktop gameplay; the iPhone workspace does not trigger desktop video.
The installed `~/.local/bin/gamedesk` must have a configured **local** capture
backend and Screen & System Audio Recording permission. The existing video
profile, storage limits, maximum duration and upload settings still apply.
With automatic upload enabled, each completed match uses the existing upload
queue. The old recording LaunchAgent and screen-based match watcher are not
required.

An existing manual recording is left under manual control. Stopping an automatic
video manually prevents another start for that same detected match. Failed
starts appear in Live monitor and are tried again at the next match, avoiding a
repeated startup loop. If an established capture stream fails unexpectedly while
the same match remains active, the app waits three seconds and records a new
continuation file, up to three recovery attempts per match. Continuations link
to the preceding recording ID; the time during failure/restart cannot be recovered.
Manual stop, insufficient storage, permission errors, game/window closure and
duration limits do not trigger continuation. Native capture errors retain their
domain, numeric code and stop reason, including when a partial video remains valid
and is queued for upload. Startup and file closing run outside the packet monitor's
sampling loop. Saved recording IDs allow cleanup after a monitor restart without
stopping an unrelated recording.

```sh
efootball-net recording --enable
efootball-net recording --disable
efootball-net recording
```

The CLI changes the persisted setting; a running monitor picks it up within
about one second. Settings and the last owned recording ID live in
`video-recording.json` and `video-recording-state.json` in the app data folder.
The monitor's `status.json` includes `video_recording` with its current phase and
any recorder error.

## YouTube upload controls

Use **Hold YouTube uploads** in **Live monitor** or the **Monitor** menu to pause
the GameDesk queue. Hold persists across app restarts. Matches can still record
and close files locally. An active transfer stops after its current YouTube
request, and the uploader exits without starting another request.

Turn Hold off or select **Sync & Resume** to process eligible recordings marked
for automatic upload, newest first. The uploader continues an existing YouTube
session when available and honors the current retry and channel upload limits.
Pilot holds and local-only recordings stay local. Uploads still use Unlisted
privacy and require successful YouTube verification before local cleanup.

The same controls are available through `gamedesk record upload-control hold`
and `gamedesk record upload-control resume`.

## iPhone over USB

The **iPhone** tab records the installed eFootball app's selected network through
the iPhone's built-in packet capture service. In **Wi-Fi** mode the game continues
using Wi-Fi. USB carries mirrored capture metadata; this does not create a
VPN, route the game through the Mac, decrypt game traffic, or install an app on
the phone. The optional bridge uses
[pymobiledevice3](https://doronz88.github.io/pymobiledevice3/latest/guides/packet-capture/)
to reach the same iOS capture facility used by Apple's Remote Virtual Interface.

Install its isolated Python environment once:

```sh
python3 macos/install-efootball-ios.py
```

Connect the iPhone with a data cable, unlock it, and accept **Trust** if prompted.
In the **iPhone** tab, choose **Wi-Fi**, enter the exact Wi-Fi name shown on the iPhone and choose
**Start recording**. Open eFootball and play normally. The bridge identifies the
installed game's executable and keeps packets owned by that process or its
effective process, on the iPhone's Wi-Fi interface `en0`. Cellular, VPN, other
interfaces, and unrelated app packets are excluded. Only numeric transport
headers, lengths and timestamps are retained; no binary packet payload file is
saved. The app does not require a jailbreak, Developer Mode, or administrator
permission for this USB bridge. Trust and pairing are managed by iOS/macOS.

**Stop** before changing Wi-Fi. Set the new name and start another recording.
The label is supplied by you; the Mac cannot infer the iPhone's current SSID.
Record several matches on each network, preferably alternating networks under
similar conditions. Use **Felt lag** and the existing experience ratings to record
your perception separately from measurements. A comparison with different match
endpoints, opponents or times is observational, not a controlled causal result.

**iPhone history** retains the existing match detection, four metric charts,
zoom, comparison, annotations and export. Entries and comparison choices show
the supplied Wi-Fi name. **iPhone insights** defaults to packet gaps grouped by
**Connection**, and supports a connection filter. Phone data lives under
`~/Library/Application Support/eFootball Net/mobile/`, using the same session
format as the desktop monitor. Console and iPhone recordings have separate
catalogs. Raw Mac baseline results are retained in each phone session's
`network-baselines.jsonl`.

Measurement sources remain distinct:

- **Packet rates and arrival gaps** use iPhone capture timestamps, preserving
  packet timing across USB delivery batches. They describe the observation point
  in the iPhone network stack, rather than radio airtime or controller-to-screen
  delay. Packet coalescing and capture limitations still apply. Packets without
  a device timestamp, or over five seconds from Mac delivery time, are excluded
  rather than assigned a fabricated time; an error explains clock/USB issues.
- **Every RTT, unanswered probe, and traceroute** in the phone workspace,
  historical reports, Insights and exports originates on the **Mac**. It is not
  iPhone RTT. The selected destination and default gateway use the Mac default
  route. The additional **Mac network baselines** explicitly bind probes to each
  active Mac interface and its source IPv4 address, including Wi-Fi even while
  Ethernet is preferred. The Wi-Fi SSID used by the Mac may differ from the phone.
- **Unanswered ICMP and packet gaps are not game UDP loss.** Encrypted game traffic
  alone does not establish game acknowledgements, server processing time, frame
  rate, or input delay. Good measurements cannot decide whether a result was a
  skill issue, and poor measurements do not explain every lost match.

The CLI can also record a bounded test:

```sh
efootball-net mobile --network-label 'Room Wi-Fi (5 GHz)' --seconds 600
```

### Phone performance and additional connections

The iPhone workspace also records the following when the paired device exposes
them. No new settings are enabled automatically:

- **Game process CPU and resident memory:** iPhone DVT sysmon filtered to the
  installed eFootball executable. CPU uses percent of one core; multicore use
  can exceed 100%. Resident memory and physical footprint are saved separately.
- **Display FPS:** whole-display Core Animation FPS, sampled about once a second.
  This is not validated game simulation FPS or individual frame time. A static
  or locked screen can legitimately report zero. The initial incomplete
  graphics sample is discarded.
- **Device GPU:** utilization for the whole iPhone, rather than exclusively the
  game. Renderer/tiler percentages are retained when available.
- **Battery temperature, charge and Wi-Fi channel/width:** DiagnosticsService
  readings approximately every five seconds. Battery temperature does not
  establish CPU temperature or thermal throttling. Redacted SSID/BSSID and
  unavailable RSSI/retry data are not reconstructed.
- **Additional port 443 traffic:** incoming plus outgoing packet rate for
  game-attributed connections outside the selected match endpoint. History and
  Insights summarize time represented by snapshots with at least one packet per
  second. This percentage is not bandwidth usage, packet loss, or proof that
  these connections caused input delay. Their encrypted purpose is not decoded.

CPU and graphics streams require Developer Mode and supported developer services.
The app does not enable Developer Mode or restart the phone. The bridge uses
unprivileged userspace developer connections over USB; game traffic keeps its
selected network path. Diagnostics can remain available without Developer Mode.
Unavailable or stale sources display missing values, with separate freshness
limits for process/graphics and health readings. Phone readings never fall back
to the Mac's CPU/GPU or temperature.

Each phone session retains individual source records in `phone-telemetry.jsonl`
and synchronized device snapshots in `timeline.jsonl`. Developer performance
timestamps describe approximately one-second samples, with graphics timed at
Mac receipt; network gaps still use original iPhone packet timestamps. These
sources do not directly measure touch-to-screen latency. Closing a recording
stops the packet collector, telemetry bridge and its developer child processes.

Match review includes available performance summaries. **iPhone insights** adds
Display FPS, Device GPU utilization, Battery temperature and Additional port 443
activity. Older recordings remain missing for newly introduced sensors; the
port-443 activity metric can be derived from their retained flow snapshots.
No historical phone temperature, CPU or FPS is invented. Existing source logs
and user-reported experience remain separate from derived observations.

Disconnecting USB surfaces a capture error and eventually closes an inactive
match window. Reconnect and unlock the iPhone, then use **Retry iPhone capture**
or stop and start a new recording. Closing the app stops both monitors.

### USB internet from Mac

For a wired comparison, use Apple's
[tethered internet connection](https://support.apple.com/en-ca/guide/deployment/-dep38ff24bed/web):
connect the Mac by Ethernet, then enable **System Settings → General → Sharing →
Content Caching → Internet Connection**. Turn on Content Caching and connect the
trusted iPhone with a data cable. Disable Personal Hotspot, Wi-Fi and cellular
data on the iPhone, and verify a new Safari page loads through the cable.

Select **USB internet from Mac** in the app and label the recording, for example
**USB via Mac Ethernet**. This mode verifies Apple's tethering service is active,
has one paired/bridged/checked-in device and a wired upstream. It derives the
single active sharing bridge's IPv4 subnet and keeps game packets whose local
address belongs to that subnet. The iPhone interface number is discovered from
those packets rather than assumed to be `en0` or a fixed USB interface. Wi-Fi,
unrelated app traffic and other subnets are excluded. This USB mode currently
captures the shared IPv4 path; Wi-Fi mode still supports IPv4 and IPv6.

```sh
efootball-net mobile --transport usb --network-label 'USB via Mac Ethernet'
```

The game route is modem → Mac Ethernet → USB → iPhone. RTT cards still probe from
the Mac and do not include the Mac-to-iPhone leg or game processing. The app does
not automatically turn system internet sharing on or off. To end the network
experiment, stop the recording and disable Internet Connection/Content Caching
in Sharing settings, then restore the desired iPhone connectivity.

An enabled Wi-Fi radio does not establish which network the game actually uses.
For example, USB internet sharing can carry the match while Wi-Fi remains on.
The collector checks attributed game UDP on every interface and warns when
port-5735 match traffic uses a different path than the selected recording source.
Unselected packets do not silently enter the selected source's match statistics.
Choose the matching **Game connection** after stopping the recording; this only
changes observation and does not change the iPhone's game connection. A session
that begins mid-match after such a correction is a partial recording.

Signed app updates wait for both desktop and iPhone match traffic to be quiet.
If iPhone recording was active, the app resumes it with the saved connection
selection after updating. Source corrections can be documented separately in a
session's `capture-notes.json`; reports show those notes without rewriting raw
packet-timing or phone-performance logs.

## Controller test

The **Controller** tab shows the attached XInput controller's USB details from its
descriptors: product, `VID:PID`, link speed, interface number, interrupt IN endpoint,
packet size, polling interval, and the maximum rate implied by that interval. On a
GameSir Tarantula 8K in XInput mode this is interface 0 (class `0xFF`, subclass `0x5D`,
protocol `0x01`), endpoint `0x82`, 32-byte packets, High Speed, `bInterval` 1 → 125 µs
→ 8000 Hz. This uses libusb-1.0 through the Python standard library; install it with
`brew install libusb`. When the library or the controller is missing the tab says so
and the rest of the monitor keeps running.

**Start test** claims that interface through libusb and decodes each 20-byte report
(`0x00 0x14 ...`) into buttons, D-pad, triggers, and stick axes, publishing
`controller-live.json` in the monitor directory at up to 30 Hz. The tab draws the pad
state, rolling interval statistics (median, p95, max, jitter), stalls over 5 ms and
20 ms, idle gaps, total reports, and the recent input changes. The test measures the
raw USB input path before Wine and the game; it does not measure render latency.

The XInput interface can only be claimed by one owner. While the test itself holds
it, the tab shows the interface as claimed by this app; no warning is shown. While
eFootball, Wine, or another app holds it, the test cannot start: the tab keeps showing the descriptor and
link details, names the current interface owner (for example `winedevice`), and tells
you to close eFootball and any other app that uses the controller before starting the
test again. The test never seizes an interface from the game.

This controller reports only when its input state changes, so interval statistics
describe input events, not a continuous stream; the 8000 Hz figure is the USB polling
capability from the descriptor. Nothing is captured from the screen, no permission is
required, no game memory or Wine prefix is read, and nothing from this test is saved
to match history or exported.

## Cursor switch training

The **Training** tab measures manual cursor change as a chained gesture. A full
mini pitch shows ten teammates, the player currently under the cursor (yellow `you`
dot), and one magenta target ring. A target teammate is announced; each right-stick flick moves
the cursor according to the drill's selection model, and the rep ends only when the
cursor reaches the target. It assumes **Manual Cursor Change Type = Player-oriented**,
so the direction is measured from the player currently under the cursor.

The selection model is explicit: inside a `50°` cone and a `40`-unit selection range,
the teammate with the best angle-plus-distance score (`separation + 0.5 × distance`)
wins; a near player beats a far player on the same lane, while a slightly farther but
clearly better-aimed player can still win, and a collinear player still blocks. Players
farther than `40` units are never selected directly. When the cone is empty, the nearest teammate within the `30`
pitch-unit fallback radius wins; otherwise the cursor does not move and the flick is
recorded as a wasted hop. Holding the stick longer has no extra effect and never skips
an intervening player. The
pitch is `100 x 68` units with a jittered 4-3-3, and each rep's start player is placed
in the team's own half at least `14` units from every teammate. The target is
reachable within `3` hops, prefers a route of at least `2` hops when one exists among
fresh candidates, and excludes the last five targets (`TARGET_COOLDOWN = 5`) whenever
another candidate exists, so the same target cannot repeat within five reps; if the
recent targets cover every multi-hop candidate a fresh one-hop target is used instead.
Par is the shortest possible hop count over
the model's edges and is shown with the prompt. The cone and radius are a model of
the behaviour the user described, not Konami's exact algorithm; they can be tuned
from a session.

A session is 20 reps. The first prompt appears 0.6 s after the session is started.
After each rep the result stays on screen until you press **X** on the controller
(PlayStation Cross / Xbox A), so you can review it; there is no automatic between-rep
timer. Pressing X starts the next
rep once the stick is neutral, and pressing X after rep 20 completes the session.
Opening the Training tab arms the listener automatically when the controller is free:
press X to start a session, and press X again on the complete screen to start another.
Leaving the tab (or Stop) releases the XInput interface. Per flick the app records:

- **Reaction time**: from the published prompt (or the previous cursor landing) to
  the first report where the stick crosses the deadzone (magnitude 0.5).
- **Direction error**: the angle between the strongest sample in the 50 ms sampling
  window and the vector from the old cursor to the teammate the model actually
  selected. A flick that selects nobody has no error and scores zero accuracy.

Per rep it records hops taken against par, total time, and a score:
`40% accuracy + 30% speed + 30% route efficiency`. Accuracy per flick is
`max(0, 1 - error / 45°)`; speed is full at 200 ms, zero at 800 ms; route efficiency
is `par / max(hops, par)`, so a wasted flick or a detour lowers it. A rep is **clean**
when it reaches the target with `hops <= par` and every flick error is at most
`22.5°`, **rough** when it reaches the target otherwise, and **timeout** when no
flick arrives within 5 s of a prompt, the rep passes 15 s, or the target is not
reached within 8 hops; a timeout scores zero. The session summary shows rounded mean score, best
rep, completed and clean reps, median reaction, mean error over all flicks, mean
hops, and perfect routes.

The stick must return below 0.2 between flicks and be neutral for 150 ms before a
pressed X advances to the next rep, so holding it cannot pre-load a flick or a rep.
Pressing or holding X before the result appears does not skip a result; release and
press X again. The listener ignores X until it is released and pressed again. The pitch
draws the visited path faintly, moves the `you` cursor after each hop, and shows the
live right-stick vector from the cursor. The prompt line shows the target, par, hop
count, and the last hop's selected player, reaction, and error colour (cyan for a
switch, grey for no switch); the rep result shows duration, hops against par, score,
outcome, and for `rough` the reason (worst flick error, wasted flick, or extra hop).
After each result the hint says `Review the result — press X for next rep` (or
`to finish` after the last rep); the complete screen says to press X to start again.
The session lives only in the live file and the tab; it is not written to match
history and cannot be exported.

Start each session with the right stick centred. The controller reports only when its
state changes, so a stick held perfectly still while X is pressed produces no report
until you move it; the drill assumes the stick is centred at Start and asks for it to
be centred between flicks and reps.

Training reads the raw XInput interface through libusb, exactly like the input test,
so the two are mutually exclusive: starting one stops the other, and neither can run
while eFootball or another app holds the controller. It is not an overlay, it does
not read game state, memory, or the Wine prefix, and it never injects input. Timing
is measured at report rate in Python; a prompt reaches the screen within about 17 ms
at the tab's 60 Hz reader, and that display delay is included in the measured
reaction. The cone, fallback radius, target cooldown, par and hop limits, timeout,
weights, and rep count live in `efootball_net/drill.py`.

## Desktop overview
**Insights** explores completed recordings across providers, endpoints, local
hours/days, saved route signatures, and user-reported experience. It opens with
the Division filter to keep peer and client-server modes separate.

## Start

Open `~/Applications/eFootball Net.app`, then start the game normally. The app
automatically looks for the current user's `eFootball.exe` process. It does not
launch or modify the game. Closing the app stops monitoring and its collector.

Packet details reveal destinations for unconnected UDP sockets and measure packet
arrival gaps. When a game process is detected, the app automatically attempts to
enable packet details; if macOS denies BPF access, it shows the administrator
password prompt once for that game process. Only the system `tcpdump` executable
opens the capture device with elevation; `-Z` drops it back to your user afterward.
The dashboard and Python engine run as your normal user. No administrator password
is stored, no persistent privileged helper is installed, and BPF device permissions
are not changed.

Cancelling the prompt leaves capture off without looping; **Enable packet details…**
retries manually, and **Disable packet details** suppresses automatic prompting for
that game process. Closing and starting a session while the game is still running
keeps packet details active and does not ask for permission again. Quitting and
reopening the game while the app remains open requires one new permission prompt for
the new game process. Capture permission is scoped to the current process.

Without capture permission, macOS socket counters and connected endpoints remain
available. An unconnected UDP socket may have no remote IP in this mode. The app
shows that limitation instead of guessing a destination.

## Reading the dashboard

- **Process connections:** connections observed for the game process. Login,
  content delivery, server checks, peers, and match traffic can all appear here.
  Identical destinations are grouped across local sockets. Port-based labels
  distinguish DNS and HTTPS services; provider data identifies known CDN ranges.
  These labels are hints, not inspection of decrypted application traffic.
  In the menus, **Waiting for match traffic** is expected. Starting the game does
  not imply that a match server has already been selected. Tailscale's
  `100.100.100.100:53` is labeled **Tailscale DNS** and never auto-selected as a match.
- **Match connection candidate:** UDP with sustained traffic in both directions
  (at least five seconds, at least five packets per second in each direction).
  This is a traffic heuristic, not confirmation of the game mode or server role.
  Click a connection to select it manually, or choose **Auto select**.
- **Median RTT / p95 RTT / RTT variation:** ICMP echo measurements to the selected
  IP, sampled approximately every two seconds. The chart and cards use at most
  120 results, roughly the last four minutes. RTT variation is the median absolute
  change between consecutive successful probes; timeouts break a pair.
- **Unanswered probes:** the percentage of those ICMP probes without a reply.
  This is not the game packet loss rate. A destination may limit or ignore ICMP.
  Unanswered probes appear as orange crosses, never as zero-millisecond replies.
- **LAN gateway:** a separate ICMP baseline to the local default gateway. This
  helps compare the local network with the selected destination; it does not
  locate a fault by itself.
- **Incoming packet gap:** time between observed incoming packets. Gaps do not
  establish UDP loss, retransmissions, one-way latency, or server processing time.
- **Location:** a provider IP-region estimate using Google's and AWS's published ranges.
  History cards, match reviews, connection lists, and destination chart labels show
  the region alongside **AWS** or **Google Cloud (GCP)**. The live connection header
  also shows the provider. Existing matches use their saved provider metadata;
  missing or unclassified providers display **Unknown provider**.
  Unknown providers stay unknown. A Google Cloud address is not proof that the
  destination is a Konami match server, nor proof of a physical machine location.
- **Trace route:** an on-demand, partial view of responding hops. A silent hop is
  not proof of game packet loss. The return path can differ.

**Kickoff**, **Felt lag**, and **Finish** add timestamped markers to the current
session. The app's **Monitor → Mark lag** shortcut is Command+Shift+L while the app
has focus. **Clip** markers come from the GameSir Tarantula 8K controller: remap
**T1** to `Ctrl+Shift+F12` in Deadband, then quit Deadband while playing (it holds
the controller HID interface exclusively) and allow **eFootball Net** in
**System Settings → Privacy & Security → Input Monitoring** if prompted. The
app reads the controller's HID keyboard report directly with no global keyboard
hook; the Controller tab and
a small non-activating top-right badge show whether the clip button is ready
(`● Clip ready`). A successful marker press plays a short sound and flashes
`✓ Clip marked`; a 3-second cooldown suppresses accidental double presses with
an `Already marked` flash and a different sound, while `No active session`
means nothing was sent. After a local match recording finishes,
GameDesk cuts clips (default 60 seconds before and 10 seconds after each marker)
into `<recordings_directory>/Clips/`; clips are local-only and are never uploaded
or merged. Override the window with `clip_before_seconds` and
`clip_after_seconds` in `~/.config/gamedesk/recording.json`.

Each monitoring session contains automatically detected **activity intervals**.
A sustained bidirectional UDP candidate starts an interval; a different endpoint
or 15 seconds without candidate traffic closes it. Shorter pauses keep the same
interval. Reusing an endpoint after a quiet period creates a new local identifier.
The start is estimated from recent traffic, rather than an old socket creation
time. These identifiers belong to this utility, not to Konami's match records.

You do not need to press Kickoff or Finish for automatic collection or intervals.
Those buttons remain optional annotations. Exact kickoff, halftime, full time,
matchmaking acceptance, and game mode are not confirmed by network headers alone.
A connection can include loading and post-match traffic; a prolonged interruption
can split one actual match into several intervals. The full timeline remains
available to review or adjust the selected range afterward.

## History and export

Data stays in `~/Library/Application Support/eFootball Net/`:

```text
status.json                         latest dashboard snapshot and rolling chart
sessions/<timestamp-id>/summary.json session boundaries, markers, final probe window
sessions/<timestamp-id>/events.jsonl timestamped probes, targets, markers, samples
sessions/<timestamp-id>/measurements.jsonl full-session individual probe results
sessions/<timestamp-id>/timeline.jsonl compact traffic and connection timeline
sessions/<timestamp-id>/activity.jsonl automatic interval lifecycle events
sessions/<timestamp-id>/routes.jsonl durable route snapshots linked to match IDs
sessions/<timestamp-id>/insights-cache.json disposable derived metrics cache
sessions/<timestamp-id>/attachments/ locally attached in-game report images
sessions/<timestamp-id>/match_annotations.json optional mode and user feedback
sessions/<timestamp-id>/attachments/<match-id>/ images attached to one match
collector/tcpdump.stderr             collector diagnostics
```

In **History → Matches**, every automatically detected connection interval is a
separate entry with its start time, duration, and estimated server region.
The detailed report is limited to that match's destination and time window;
menu probes and other matches are excluded. These are detected network windows,
which may include setup and post-match traffic. A game mode is only labeled when
known; otherwise entries use **Unlabeled match**. Likely P2P connections receive
the combined **Friend / Quick Match** label with an **Inferred** badge. This rule
requires a sustained two-way UDP match flow sharing its local socket with recent
STUN/TURN-port traffic to a different endpoint, a public destination outside the
known cloud ranges, and a destination port other than the traversal service itself.
An unclassified network alone never triggers it. This is a connection heuristic,
not a verified in-game mode identifier; peer traffic through a cloud relay may
remain unlabeled.

The **Mode** menu lets you supply **Division**, **Friend Match**, or the combined
label, or choose **Use automatic label**. Explicit labels override inference.
Provider and region remain separate from the game-mode label. Existing historical
entries keep their recorded evidence and user labels; a missing old classification
is not silently reconstructed from an unknown region.

Recognized cloud match-server connections use **Division** as the other automatic
default. This requires a recorded client-server classification or a detected match
endpoint on UDP port 5735 at Google Cloud or AWS. It also works for older entries
whose retained provider and port establish that pattern. It does not classify DNS,
STUN/TURN, generic cloud traffic, or an unclassified IP as Division. The label is
marked **Inferred** because Events and co-op can use client-server connections too.
An explicit mode label always wins over either automatic default. Python reports
and the native history catalog are checked against the same mode contract cases.
Full source recordings remain
available under **Sessions** for diagnostics.

Switch between **Latency**, **Traffic**, **Packet rate**, and **Arrival gaps**. Incoming traffic is
blue with a solid line; outgoing is orange with a dashed line. Hovering shows
both values together. Select a destination or the LAN gateway as needed.

To zoom, press the mouse button in the graph, drag horizontally, then release.
The selection is shaded and its timestamps are shown before you release. Reverse
drags work too. A plain click does not zoom. **Esc** cancels a selection,
**Back** restores the previous window, and double-clicking or **Reset zoom**
restores the complete match. The overview strip below the graph always shows
the full connection window and lets you select a different range without losing
context. Arrow controls pan the zoomed window. All metric tabs and summary
statistics share the selected time range; the Y-axis rescales to its values.

**Network events** highlights unusual probe replies or unanswered probes. Clicking
**Inspect** zooms around an event. Coincident gateway readings and incoming packet
rates provide context; they do not identify the cause or establish a game loss
rate. A user-confirmed perceived delay is shown as feedback, separate from measured
values. The first recorded Division match was audited against the retained probes
and packet-timing samples; that audit is stored locally with the source session.

Summary statistics use every probe in the selected range, including unanswered
probes. Chart rendering reduces points
while preserving bucket minima, maxima, and unanswered probes; downsampling does
not change the statistics. Missing replies and long gaps break latency lines.

**Compare matches** follows the shared **Latency / Traffic / Packet rate /
Arrival gaps** selector. Incoming and outgoing rates have separate comparison
charts; arrival gaps show both rolling p95 and rolling maximum values. Each chart
has statistics for both recordings, inspection values, and distinct blue solid
and orange dashed lines. Missing RTT is labeled **RTT unavailable**; unanswered
probes are counted separately and never assigned an RTT value. Passive comparisons remain available
without successful ICMP replies.

Both recordings use the same elapsed-time range selected in the main chart,
limited by the shorter recording. A selection beyond the other recording has
an explicit no-overlap message. Alignment starts at detected connection activity,
not verified kickoff. Statistics use all observations in that shared range;
chart reduction does not change them. Traffic is for the whole game process.
Click-drag-release on any comparison chart zooms the shared range in both
recordings and the main chart. The highlighted selection stays provisional until
release; reverse drags work, Escape cancels, double-click resets, and the local
**Back / Reset zoom** controls use the same history as the main chart.
Blue solid and orange dashed lines identify the recordings; dashes themselves
are a visual style, not evidence of network interruptions.
Match packet rates and arrival gaps are recovered from the recorded match
endpoint, even when the live ping target was unselected or different. Historical
logs are not rewritten. Rolling gap windows overlap and are not packet-loss rates.
This is a descriptive comparison, not proof of a controlled routing improvement;
destinations and playing conditions can differ.
The Sessions view retains a corresponding full-session comparison option.

## Research across recordings

In **Insights**, select a metric and group by provider, endpoint, local hour,
local day, reported experience, or observed route signature. Filters include
mode, provider, endpoint, experience, hour, date range, short intervals, and
packet-measurement coverage. Intervals shorter than two minutes are excluded by
default. The view shows total filtered recordings, available measurements,
experience ratings, and saved route availability. Unavailable values stay missing;
an AWS endpoint without ICMP replies does not receive an RTT of zero.

Each recording contributes one metric value, so a long recording does not get
more weight simply because it has more snapshots. Metric summaries trim the first
and last 45 seconds when the recording is long enough. Group medians and p95
describe these per-recording values. Scatter plots show distributions and time,
not a provider ranking or a causal conclusion. Export saves the filtered metrics
as private CSV; **Review** opens the source match. Completed-session caches are
invalidated by source, annotation, route, or app-version changes. Source logs are
not rewritten. Historical recordings immediately contribute available metrics.

After a connection ends, **How did this match feel?** accepts **Unrated / Smooth /
Slight delay / Heavy**, optional **From start / Later / Intermittent**, and notes.
The app never infers a rating from network statistics. Feedback is optional and
does not prompt or interrupt gameplay. Saving uses an atomic, locked annotation
update that preserves mode labels and incident feedback.

New recordings retain interface/gateway context, observed packet interfaces,
capture status and header counters, and process CPU/memory observations about
every five seconds. Coverage estimates hold snapshots for at most three seconds,
so long missing intervals are not filled. Repeated device values are counted once.
Header counters cover the process and do not measure game packet loss or kernel
capture drops. Older recordings keep unavailable health fields.

Automatic traceroute measures only observed match destinations: once after match
detection, then at most once every five minutes, with earlier local-network-change
snapshots subject to a one-minute global cooldown. At most four automatic traces
run per match, one probe per hop and at most 16 hops. A separate worker keeps
traces from blocking capture or ping. Results retain request/completion times,
source session/match IDs, local network context, responding/silent hops, raw text,
and complete/partial/timed-out/cancelled/error status. Late results remain attached
to the original match, even across game restarts. Shutdown cancels running traces
promptly. Manual traces remain available. Historical automatic routes are never
fabricated. An observed hop signature is not proof of the exact game path; load
balancing and response filtering affect visibility.

**Game UDP loss**, **kernel capture drops**, and **FPS/frametime** remain explicitly
unavailable without validated measurement sources. Process CPU/memory cannot
substitute for frame timing. RTT variation remains an ICMP-derived metric;
incoming gaps include sending cadence as well as network effects. No public-IP,
ASN, account, game-memory, or payload lookup is performed.

The history **Export** menu saves the selected probe window as CSV or the complete
selected match as JSON. **Attach image** copies an image you choose into that
match's attachment folder and displays it beside the recorded history. It does not read the
in-game report automatically or convert bars into milliseconds. The Live monitor
tab still offers a current-snapshot JSON export.

Diagnostic event logs rotate at 16 MiB, retaining one previous file. New compact
measurement and timeline files do not rotate, so the beginning of long sessions
remains available. Older sessions are imported from their retained diagnostic
logs without rewriting them; the UI reports partial or interrupted coverage when
known. History does not expire automatically. Delete session folders you no
longer need. Attached images remain in those folders until removed.

Addresses and ports are included because they are needed for connection analysis.
Treat exported files accordingly. Files are created with private permissions.
The app does not capture video or screenshots automatically. Images are saved only
when you explicitly attach them. No raw packet files, game payload dumps, accounts,
or telemetry are collected. Packet capture prints only protocol headers and
timing; there are no `-A`, `-X`, or `-w` options. The engine does not decrypt packets,
read game memory, inject code, modify game files, block destinations, change routes,
or enable a VPN.

This is a monitor, not a connection booster. Its measurements can inform a later
direct-versus-relay test; they do not establish the cause of input delay.

## CLI

```sh
efootball-net doctor
efootball-net watch                    # until Ctrl+C
efootball-net watch --seconds 60
efootball-net status
efootball-net history
efootball-net report --session SESSION_ID --output session.json
efootball-net report --session SESSION_ID --format csv --output probes.csv
efootball-net report --session SESSION_ID --match MATCH_ID --output match.json
efootball-net label --session SESSION_ID --match MATCH_ID --mode 'Friend Match'
efootball-net experience --session SESSION_ID --match MATCH_ID --rating Heavy --onset 'From start'
efootball-net insights --output insights.json
efootball-net controller               # descriptor, link speed, polling interval
efootball-net controller --seconds 10   # run a bounded live input test
```

The CLI and app use an exclusive lock, so only one monitor writes to the default
data directory. For diagnostics, `watch --pid PID --directory PATH` can observe
another process owned by the current user. CLI monitoring does not automatically
open an administrator prompt. The native app provides the packet-permission button.

## Build and verify

Requires macOS 14 or later, Xcode Command Line Tools, and Python 3.10 or later.
The installed app uses the Python executable that ran the installer; reinstall if
that Python installation is moved or removed. Python dependencies are standard
library only. The app bundle includes its own copy of the engine and region data,
so the GUI does not depend on the workspace remaining at its current path. The
optional CLI symlink does point to this workspace.

```sh
python3 -m unittest discover -s tests -p 'test_efootball*.py' -v
python3 macos/install-efootball-net.py --open
```

To prepare an update without interrupting an active match, the installer can build
a signed app using `--stage PATH`. `macos/apply-efootball-update.py --staged-app PATH`
waits for closed activity intervals and quiet traffic before replacing the app.
It refuses stale monitoring state as evidence of a safe gap, checks the signature,
keeps the previous app as a backup, and requests capture restoration afterward.
Update progress is recorded in `updates/update-status.json` in the data folder.

The installer builds a native SwiftUI/Charts app and applies a local ad-hoc signature.
It installs into the current user's Applications folder and adds
`~/.local/bin/efootball-net`. It does not install a login item. Updating preserves
the previous app as `eFootball Net.previous.app`.

The bundled region snapshots are dated **2026-11-08**. Sources:
[Google Cloud IP ranges](https://www.gstatic.com/ipranges/cloud.json) and
[AWS IP ranges](https://ip-ranges.amazonaws.com/ip-ranges.json).
AWS global CDN ranges are labeled **Global edge network**, not assigned a physical
server city. Addresses outside the snapshots remain **Unclassified network**.
Region identifiers and locations can be checked against
[Google Cloud locations](https://cloud.google.com/about/locations).
No online IP lookup is performed during monitoring.

Validation includes unit tests for IPv4/IPv6 parsing, unknown UDP endpoints, probe
timeouts, classification boundaries, region lookup, process ownership, private
history, and shutdown. A live local UDP echo test exercised macOS socket accounting,
manual destination selection, ICMP measurement, permission fallback, history, and
clean shutdown. Apple's actual offline tcpdump formatter was also checked against
the packet parser, including an extended PKTAP header that reproduces the original
192-byte truncation and validates the corrected 512-byte snapshot. Live privileged
PKTAP was inspected while the game was in its menus; a real online match still
requires validation while playing. Menu, simulated, and local traffic do not prove
match identification or any improvement in gameplay.

Historical validation also covers full-session retention beyond 120 probes,
legacy log rotation, interrupted/partial records, scoped CSV export, stable
activity identifiers, brief pauses, endpoint changes and reuse, and separation
of user-marked match ranges from estimated network intervals. Native Swift checks
decode an actual historical report and verify range statistics and spike-preserving
chart reduction. `tests/test_efootball_history.swift` is compiled with
`-D EFOOTBALL_HISTORY_TESTS` alongside all five app Swift source files. Comparison
checks cover equal elapsed ranges, shorter recordings, missing RTT, all four
metrics, unit conversion, endpoint isolation, genuine zero packet rates, and
line breaks across missing observations. Native
mouse-event tests verify drag/release, small-click rejection, and double-click
reset without sending any global input events.
`tests/test_efootball_comparison_brush.swift` is a separate native test executable
built with the same five app sources and test flag. It accepts primary and
comparison report JSON paths, mounts both comparison charts in an offscreen
window, and sends local mouse events through their actual chart overlays. It
checks elapsed-axis conversion, release-only zoom, reverse selection on the
second chart, Escape cancellation, double-click reset, and shared undo history.
`tests/test_efootball_insights.swift`, built separately with the same sources and
flag, accepts an Insights JSON export and checks decoding, coverage/experience/
date/hour/endpoint filters, unavailable values, and group counts. Python research
tests cover cache invalidation, annotation preservation, late-route association,
automatic trace limits, cancellation, device counters, missing data, and coverage.

Chart interaction references:
[Cloud Monitoring](https://docs.cloud.google.com/monitoring/charts/working-with-charts),
[Grafana](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/visualizations/time-series/),
and [Datadog](https://www.datadoghq.com/blog/full-screen-graphs/).
The utility uses native chart-local mouse handling, with no global input hook
or Accessibility permission requirement for graph interaction.
