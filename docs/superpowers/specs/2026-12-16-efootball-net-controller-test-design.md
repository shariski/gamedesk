# eFootball Net controller/input test — design

Date: 2026-12-16
Status: proposed

## Intent

Add a controller test feature to eFootball Net so the user can press buttons and
move sticks, immediately see the controller state change on screen, and see
whether there is delay or stalling from the controller/USB input path rather
than the network. Also show controller USB details (mode, link speed, polling
interval/max rate) even while eFootball/Wine owns the XInput interface.

The test measures the system/raw USB input path, not the game's render latency.
No ScreenCaptureKit permission or screen capture will be added.

## Non-goals

- Screen capture or pixel-based visual latency measurement.
- Reading or modifying eFootball's process memory, Wine prefix, or anti-cheat.
- Running the raw USB input test while another process exclusively owns the
  controller interface (e.g. eFootball's winedevice). The UI explains this and
  still shows descriptor/link information.
- Saving controller test results to match history or exporting data.

## Data sources and behavior

### Controller status (always available while controller is attached)

New Python module `efootball_net/controller.py` using stdlib `ctypes` against
`libusb-1.0` (installed at `/opt/homebrew/lib/libusb-1.0.dylib`):
- Enumerate USB devices; select a device with an XInput interface
  (class `0xFF`, subclass `0x5D`, protocol `0x01`).
- Read descriptor info: VID/PID, product label (known mapping e.g. GameSir
  `3537:103d` = GameSir Tarantula 8K; generic fallback), USB link speed,
  interface number, interrupt IN endpoint address/packet size, `bInterval`.
- Compute polling interval: High/Super speed `125 us × 2^(bInterval-1)`; Full
  speed `bInterval ms`; max rate = `1e6 / interval_us`.
- Detect current interface owner from `ioreg` (`UsbExclusiveOwner` for the
  matching XInput interface), if available. Show owner name (e.g. `winedevice`)
  and whether the live test is expected to be blocked.
- Monitor `status.json` includes a cached `controller` object updated about
  once per second (no error spam when libusb is unavailable).

### Live input test

`ControllerTester` in the monitor context:
- Started/stopped by app command (`controller_test` enabled true/false) or CLI
  `efootball-net controller --seconds N`.
- Claims the XInput interface and reads the interrupt IN endpoint via libusb,
  parsing standard 20-byte Xbox 360 XInput reports: D-pad bits, A/B/X/Y/LB/RB/
  Back/Start/Guide/L3/R3, LT/RT byte triggers, left/right stick int16 axes.
- Writes `controller-live.json` atomically at about 30 Hz while running:
  - device info, state (buttons/dpad/triggers/axes), recent changed-control
    events with timestamps, error if busy/unavailable.
  - stats: total reports, rolling reports/s over last second, rolling interval
    median/p95/max/jitter, stalls >5 ms and >20 ms (gaps >200 ms treated as
    idle/resume, not stall), last report age, elapsed time.
- Maps libusb claim/open errors to a clear English message; `BUSY` says the
  controller is in use (e.g. by eFootball/Wine) and to close eFootball before
  testing raw input.
- Stops/releases the interface on stop command or monitor close. If the device
  disconnects, publish the error and stop cleanly.

### CLI

`efootball-net controller` prints current controller descriptor summary JSON.
`efootball-net controller --seconds 10` runs a bounded foreground test and
prints the final live snapshot JSON (also updates `controller-live.json`).

## SwiftUI app

New file `macos/efootball-controller.swift`, added to the installer compile
list and as a **Controller** tab (icon `gamecontroller`, tag `controller`):
- Connection card: product, VID:PID, USB mode/link speed, endpoint interval and
  max polling rate, interface owner/availability, libusb availability.
- **Start live input test / Stop test** buttons; disabled guidance when the
  controller is in use; error text from monitor/test.
- On-screen gamepad visual: A/B/X/Y, LB/RB, Back/Start/Guide, L3/R3, D-pad,
  LT/RT bars, left/right stick position. Highlighted state updates at ~30 Hz
  from `controller-live.json` while the tab is active.
- Stats readout: reports/s, median/p95/max interval, jitter, stalls >5 ms/>20 ms,
  total reports, elapsed, last input change, recent change list.
- Timer only polls the live file while test is running/tab exists; no global
  input hooks or permissions.

## Tests

- Python unit tests: XInput report decoding; interval/rate/stall/idle stats;
  descriptor parsing for High Speed 8 kHz and Full Speed 1 kHz; libusb BUSY
  message; tester lifecycle with fake libusb (start, live file, stop, error);
  monitor snapshot/commands include controller; CLI status/test output.
- Compile Swift app (installer build) to verify new Swift file builds with the
  existing targets.
- Live hardware check (controller free, no game): status shows GameSir
  Tarantula 8K, High Speed, 125 µs, 8000 Hz; pressing controls shows live state
  and report stats (document if controller stays idle until input).
- Update `efootball_net/README.md` (English) with the new test feature and its
  limitation while eFootball owns the XInput interface.
