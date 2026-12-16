# eFootball Net Controller Test Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Controller tab to eFootball Net that shows controller USB details always and offers a raw XInput input test when the controller interface is free.

**Architecture:** A new stdlib-only module `efootball_net/controller.py` wraps libusb through `ctypes` behind a small Python-level `Library`/`Handle` seam so all logic above it is testable with fakes. `ControllerTester` runs a reader thread inside the monitor process, publishes `controller-live.json` at up to 30 Hz, and is toggled by an app command. `status.json` gains a cached `controller` object (~2 s). A new SwiftUI file `macos/efootball-controller.swift` renders the tab from `status.json` plus `controller-live.json`.

**Tech Stack:** Python 3.10+ standard library only (`ctypes`, `threading`, `statistics`, `subprocess`), libusb-1.0 via Homebrew, SwiftUI/AppKit, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-16-efootball-net-controller-test-design.md`

## Global Constraints

- Python dependencies stay standard library only. libusb is loaded at runtime by path `/opt/homebrew/lib/libusb-1.0.dylib`; a missing library must degrade to `available: false` with an English message, never raise into the monitor.
- No ScreenCaptureKit, no screen capture, no new TCC permission, no global input hooks, no kernel extension, no admin rights.
- Do not read or modify eFootball's process memory, Wine prefix, or anti-cheat. The test never seizes an interface from eFootball; when another process owns it the UI says so.
- All user-facing strings are English.
- Tests are run with `python3 -m unittest discover -s tests -p 'test_efootball*.py' -v`, so the new test file must be named `tests/test_efootball_controller.py`.
- This workspace is **not a git repository**. Do not run `git` commands; each task ends with its test run instead of a commit.
- XInput interface selection is class `0xFF`, subclass `0x5D`, protocol `0x01`. Report length is 20 bytes, message type `0x00`, payload length `0x14`.

**Verified hardware facts (GameSir Tarantula 8K in XInput mode, `3537:103d`, measured on this machine on 2026-12-16):**

- Speed: High Speed (480 Mbps).
- Interface 0: class `0xFF`, subclass `0x5D`, protocol `0x01`; interrupt IN endpoint `0x82`, `wMaxPacketSize` 32, `bInterval` 1 → 125 µs → 8000 Hz; interrupt OUT endpoint `0x02`, `bInterval` 8.
- Interface 1: HID class 3; report IDs 2/3/9/`0x10`/`0x12` are consumer/keyboard/mouse/vendor. macOS binds `AppleUserUSBHostHIDDevice` to it. **It carries no gamepad data** — there is no IOHIDManager or GameController path to the gamepad, so interface 0 is the only source.

## Review Focus

- **libusb missing or moved** (Intel Mac, Homebrew removed, non-default prefix): a reasonable person expects the Controller tab to open, explain what is missing, and leave the rest of the monitor working. Test in Task 3.
- **Interface held by Wine/eFootball** (`LIBUSB_ERROR_BUSY`): expects a clear sentence naming the game and telling them to close it, with Start disabled. Test in Task 4.
- **Controller unplugged mid-test**: expects the test to stop cleanly, publish one error, and the UI to stop claiming `running: true`. Test in Task 4.
- **Odd or short USB payloads** (19-byte HID reports, vendor reports, truncated reads): expects them to be ignored rather than decoded into phantom button presses. Test in Task 1.
- **Full-speed device** (`bInterval` in 1 ms units, e.g. a generic pad at 1 kHz): expects 1000 Hz, not 8000 Hz, in the connection card. Test in Task 1.
- **Start/stop spam or quitting during a test**: expects no second reader thread and no stale live file. Test in Task 4.

---

### Task 1: Report decoding and descriptor arithmetic

**Files:**
- Create: `efootball_net/controller.py`
- Test: `tests/test_efootball_controller.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `product_name(vendor_id: int, product_id: int) -> str`
  - `polling_interval_us(speed: str, binterval: int) -> int` — `speed` is `'low' | 'full' | 'high' | 'super'`; returns microseconds.
  - `decode_report(payload: bytes) -> dict | None`

- [ ] **Step 1: Write the failing tests**

```python
"""Controller descriptor, report decoding, and live test behaviour."""
import unittest

from efootball_net import controller


class ReportTests(unittest.TestCase):
    def test_high_speed_interval_one_is_eight_kilohertz(self):
        self.assertEqual(controller.polling_interval_us('high', 1), 125)
        self.assertEqual(controller.polling_interval_us('high', 4), 1000)
        self.assertEqual(controller.polling_interval_us('super', 3), 500)

    def test_full_speed_interval_is_in_milliseconds(self):
        self.assertEqual(controller.polling_interval_us('full', 1), 1000)
        self.assertEqual(controller.polling_interval_us('full', 8), 8000)

    def test_report_decodes_buttons_triggers_and_sticks(self):
        payload = bytes([0x00, 0x14, 0x11, 0x12, 200, 0,
                         0xFC, 0xFF, 0x00, 0x00, 0xFF, 0x7F, 0x00, 0x80,
                         0, 0, 0, 0, 0, 0])
        state = controller.decode_report(payload)
        self.assertIsNotNone(state)
        self.assertTrue(state['buttons']['a'])
        self.assertFalse(state['buttons']['b'])
        self.assertTrue(state['buttons']['start'])
        self.assertFalse(state['buttons']['back'])
        self.assertTrue(state['dpad']['up'])
        self.assertFalse(state['dpad']['down'])
        self.assertEqual(state['triggers'], {'left': 200, 'right': 0})
        self.assertAlmostEqual(state['axes']['left_x'], -4 / 32767, places=4)
        self.assertEqual(state['axes']['right_x'], 1.0)
        self.assertEqual(state['axes']['right_y'], -1.0)

    def test_short_and_foreign_payloads_are_ignored(self):
        self.assertIsNone(controller.decode_report(b'\x00' * 19))
        self.assertIsNone(controller.decode_report(b'\x00' * 21))
        foreign = bytes([0x01, 0x14]) + bytes(18)
        self.assertIsNone(controller.decode_report(foreign))

    def test_known_product_name_and_generic_fallback(self):
        self.assertEqual(controller.product_name(0x3537, 0x103D), 'GameSir Tarantula 8K')
        self.assertEqual(controller.product_name(0x045E, 0x028E), 'Xbox 360 Controller for Windows')
        self.assertEqual(controller.product_name(0x1234, 0x5678), 'XInput controller 1234:5678')
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m unittest tests.test_efootball_controller.ReportTests -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'efootball_net.controller'`.

- [ ] **Step 3: Implement in `efootball_net/controller.py`**

- `PRODUCT_NAMES = {(0x3537, 0x103D): 'GameSir Tarantula 8K', (0x045E, 0x028E): 'Xbox 360 Controller for Windows'}`; fallback `f'XInput controller {vid:04x}:{pid:04x}'`.
- `polling_interval_us`: `low` → `1000 * binterval`; `full` → `1000 * binterval`; `high`/`super` → `125 << (binterval - 1)` (clamp `binterval` to `max(1, binterval)`, and to `16` to bound the shift).
- `decode_report`: return `None` unless `len(payload) == 20 and payload[0] == 0x00 and payload[1] == 0x14`. Then:
  - `dpad` from `payload[2]` bits `0x01` up, `0x02` down, `0x04` left, `0x08` right.
  - `buttons` from `payload[2]` bits `0x10` start, `0x20` back, `0x40` left_stick, `0x80` right_stick, and `payload[3]` bits `0x01` left_shoulder, `0x02` right_shoulder, `0x04` guide, `0x10` a, `0x20` b, `0x40` x, `0x80` y.
  - `triggers`: `{'left': payload[4], 'right': payload[5]}`.
  - `axes`: little-endian signed int16 at offsets 6, 8, 10, 12 as `left_x`, `left_y`, `right_x`, `right_y`, each divided by 32767 and clamped to `[-1.0, 1.0]`, rounded to 3 decimals. Values are reported exactly as the device sends them; the Swift view flips `y` when it draws the stick.
  - Use `int.from_bytes(payload[o:o + 2], 'little', signed=True)`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_controller.ReportTests -v`
Expected: PASS (5 tests).

---

### Task 2: Rolling statistics

**Files:**
- Modify: `efootball_net/controller.py`
- Test: `tests/test_efootball_controller.py`

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces: `summarize(timestamps, now=None) -> dict` with keys `reports`, `rate_hz`, `interval_median_ms`, `interval_p95_ms`, `interval_max_ms`, `jitter_ms`, `last_report_age_ms`. `timestamps` is a sequence of monotonic seconds; idle gaps are excluded from interval figures.

- [ ] **Step 1: Write the failing test**

```python
class StatisticsTests(unittest.TestCase):
    def test_rolling_window_ignores_idle_gaps(self):
        start = 100.0
        stamps = [start + index * 0.000125 for index in range(200)]
        stamps.append(stamps[-1] + 0.500)          # idle / resume
        stamps += [stamps[-1] + index * 0.000125 for index in range(1, 100)]
        stats = controller.summarize(stamps, now=stamps[-1] + 0.001)
        self.assertEqual(stats['reports'], 300)
        self.assertAlmostEqual(stats['interval_median_ms'], 0.125, places=3)
        self.assertLess(stats['interval_max_ms'], 1.0)
        self.assertAlmostEqual(stats['last_report_age_ms'], 1.0, places=3)
        self.assertGreater(stats['rate_hz'], 1000)

    def test_empty_and_single_sample_windows(self):
        empty = controller.summarize([], now=5.0)
        self.assertEqual(empty['reports'], 0)
        self.assertIsNone(empty['interval_median_ms'])
        single = controller.summarize([5.0], now=5.5)
        self.assertIsNone(single['interval_median_ms'])
        self.assertAlmostEqual(single['last_report_age_ms'], 500.0, places=3)

    def test_jitter_is_successive_difference(self):
        stamps = [0.0, 0.001, 0.001, 0.003]        # intervals 1, 0, 2 ms
        stats = controller.summarize(stamps, now=0.003)
        self.assertAlmostEqual(stats['jitter_ms'], 1.5, places=3)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python3 -m unittest tests.test_efootball_controller.StatisticsTests -v`
Expected: FAIL with `AttributeError: module 'efootball_net.controller' has no attribute 'summarize'`.

- [ ] **Step 3: Implement `summarize`**

Constant `IDLE_GAP_MS = 200.0`. Compute intervals in ms from consecutive timestamps, drop those `> IDLE_GAP_MS`, and from the rest compute `median`, `p95` (nearest-rank on the sorted list), `max`, and `jitter_ms` = mean of absolute successive differences. `rate_hz` = number of timestamps inside the last 1.0 s before `now`, divided by that span (`0.0` when fewer than two). Round every float to 3 decimals; `None` when there are no intervals.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_controller.StatisticsTests -v`
Expected: PASS (3 tests).

---

### Task 3: libusb seam, enumeration, and interface owner

**Files:**
- Modify: `efootball_net/controller.py`
- Test: `tests/test_efootball_controller.py`

**Interfaces:**
- Consumes: `product_name`, `polling_interval_us`.
- Produces:
  - `ControllerUnavailable(Exception)`, `ControllerBusy(Exception)`
  - `class Library` with `available() -> bool`, `devices() -> list[dict]`, `open(device, interface_number) -> Handle`, `speed(device) -> str`
  - `class Handle` with `read(timeout_ms: int) -> bytes | None`, `close() -> None`
  - `describe(library=None) -> dict`
  - `interface_owner(vendor_id, product_id, interface_number, ioreg_text=None) -> str | None`
  - `busy_message(owner: str | None) -> str`

`describe()` returns:

```python
{'available': bool, 'error': str | None, 'blocked': bool, 'owner': str | None,
 'message': str | None,
 'device': {'product', 'vendor_id', 'product_id', 'speed', 'interface_number',
            'endpoint', 'packet_size', 'interval_us', 'max_rate_hz'} | None}
```

- [ ] **Step 1: Write the failing tests**

```python
IoregSample = '''
  +-o IOUSBHostInterface@0  <class IOUSBHostInterface, id 0x1000bb4f5, registered, matched>
    | {
    |   "idVendor" = 13623
    |   "idProduct" = 4157
    |   "bInterfaceClass" = 255
    |   "bInterfaceNumber" = 0
    |   "UsbExclusiveOwner" = "winedevice"
    | }
  +-o IOUSBHostInterface@1  <class IOUSBHostInterface, id 0x1000bb4f6, registered, matched>
    | {
    |   "idVendor" = 13623
    |   "idProduct" = 4157
    |   "bInterfaceNumber" = 1
    |   "UsbExclusiveOwner" = "AppleUserUSBHostHIDDevice"
    | }
'''


def fake_device(vid=0x3537, pid=0x103D, speed='high', binterval=1, endpoints=None):
    return {'vendor_id': vid, 'product_id': pid, 'speed': speed,
            'interface_number': 0, 'interface_class': 0xFF,
            'interface_subclass': 0x5D, 'interface_protocol': 0x01,
            'endpoint': 0x82, 'packet_size': 32, 'binterval': binterval,
            'endpoints': endpoints or [0x82]}


class FakeLibrary:
    def __init__(self, devices=None, error=None):
        self.found = list(devices or [])
        self.error = error

    def available(self):
        return True

    def devices(self):
        if self.error:
            raise self.error
        return self.found

    def speed(self, device):
        return device['speed']

    def open(self, device, interface_number):
        return FakeHandle()


class FakeHandle:
    def __init__(self):
        self.closed = False

    def read(self, timeout_ms):
        return None

    def close(self):
        self.closed = True


class DescriptorTests(unittest.TestCase):
    def test_describe_reports_high_speed_eight_kilohertz(self):
        info = controller.describe(FakeLibrary([fake_device()]))
        self.assertTrue(info['available'])
        self.assertEqual(info['device']['product'], 'GameSir Tarantula 8K')
        self.assertEqual(info['device']['interval_us'], 125)
        self.assertEqual(info['device']['max_rate_hz'], 8000.0)
        self.assertEqual(info['device']['vendor_id'], '3537')
        self.assertFalse(info['blocked'])

    def test_describe_reports_full_speed_device(self):
        info = controller.describe(FakeLibrary([fake_device(speed='full', binterval=1)]))
        self.assertEqual(info['device']['max_rate_hz'], 1000.0)

    def test_problem_and_absent_library_never_raise(self):
        broken = controller.describe(FakeLibrary(error=controller.ControllerUnavailable('x')))
        self.assertFalse(broken['available'])
        self.assertIsNone(broken['device'])
        self.assertTrue(broken['error'])

        class Missing(FakeLibrary):
            def available(self):
                return False

        missing = controller.describe(Missing())
        self.assertFalse(missing['available'])
        self.assertIn('libusb', missing['error'])

    def test_thousands_separator_is_not_a_device_number(self):
        info = controller.describe(FakeLibrary([fake_device(vid=0x045E, pid=0x028E)]))
        self.assertEqual(info['device']['product'], 'Xbox 360 Controller for Windows')
        self.assertEqual(info['device']['vendor_id'], '045e')
        self.assertEqual(info['device']['product_id'], '028e')

    def test_owner_is_read_only_for_the_xinput_interface(self):
        self.assertEqual(controller.interface_owner(0x3537, 0x103D, 0, IoregSample), 'winedevice')
        self.assertIsNone(controller.interface_owner(0x3537, 0x103D, 2, IoregSample))

    def test_busy_message_names_the_owner(self):
        self.assertIn('winedevice', controller.busy_message('winedevice'))
        self.assertIn('in use', controller.busy_message('winedevice'))
        self.assertIn('in use', controller.busy_message(None))
```

Note for the implementer: interface numbers and vendor/product appear in `ioreg` in **decimal** (`13623` = `0x3537`, `4157` = `0x103D`), so compare those numerically.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_efootball_controller.DescriptorTests -v`
Expected: FAIL with `AttributeError: module 'efootball_net.controller' has no attribute 'describe'`.

- [ ] **Step 3: Implement**

- `Library`: lazily `ctypes.CDLL(LIBUSB_PATH)`; `available()` returns `False` when the load fails. `devices()` enumerates with `libusb_get_device_list` and returns plain dicts (vendor_id, product_id, speed, XInput interface match, endpoint address, `packet_size`, `binterval`); declare `argtypes`/`restype` for every call, mirror the descriptor structures from a working probe (device, config, interface, interface descriptor, endpoint). Interface selection: first interface whose class/subclass/protocol is `(0xFF, 0x5D, 0x01)` with an interrupt IN endpoint. `open()` calls `libusb_open`, `libusb_claim_interface`, then `libusb_interrupt_transfer` with a 250 ms timeout; map `LIBUSB_ERROR_BUSY` (`-6`) and `LIBUSB_ERROR_ACCESS` (`-3`) to `ControllerBusy`, `LIBUSB_ERROR_NO_DEVICE` (`-4`) to `ControllerUnavailable`, everything else to `ControllerUnavailable` with the libusb name. `close()` releases and closes, ignoring errors.
- `describe(library=None)`: build `Library()` when `None`; return the documented dict; catch every exception and return `available: False` with an English `error` (specific sentence naming `libusb-1.0` when the library is missing). Owner comes from `interface_owner(...)`, which runs `/usr/sbin/ioreg -r -c IOUSBHostInterface -w0 -l` via `subprocess.run` with a 4 s timeout (skip when `ioreg_text` is passed) and parses per-block properties; `blocked` is `owner is not None`. Remember the last owner per `(vendor_id, product_id, interface_number)` for 5 seconds in a module-level dict so a once-per-second status refresh costs one `ioreg` call per five seconds.
- `busy_message(owner)`: `'The controller is in use by {owner}. Close eFootball and any other app that uses the controller, then start the test again.'` or, without an owner, `'The controller is in use by another app. Close eFootball and any other app that uses the controller, then start the test again.'`

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_controller -v`
Expected: PASS (15 tests).

- [ ] **Step 5: Sanity-check the real seam on this machine (controller free, no game running)**

Run: `python3 -c "from efootball_net import controller; import json; print(json.dumps(controller.describe(), indent=2))"`
Expected: `available: true`, product `GameSir Tarantula 8K`, `interval_us: 125`, `max_rate_hz: 8000.0`, `blocked: false`.

---

### Task 4: `ControllerTester` lifecycle and live file

**Files:**
- Modify: `efootball_net/controller.py`
- Test: `tests/test_efootball_controller.py`

**Interfaces:**
- Consumes: `Library`, `Handle`, `decode_report`, `summarize`, `busy_message`.
- Produces: `class ControllerTester(directory, library=None)` with `set_enabled(enabled: bool) -> None`, `start() -> None`, `stop() -> None`, `snapshot() -> dict`, `close() -> None`. `snapshot()` returns `{'running', 'error', 'started_at', 'stats', 'state', 'changes', 'device', 'updated_at'}`; `stats` is `summarize(...)` plus `total_reports` (cumulative) and `elapsed_seconds` (since start). The live file is `Path(directory) / 'controller-live.json'`.

- [ ] **Step 1: Write the failing tests**

```python
class ScriptedHandle:
    """Returns queued payloads, then None (timeout) forever."""

    def __init__(self, payloads=(), error=None):
        self.payloads = list(payloads)
        self.error = error
        self.closed = False
        self.reads = 0

    def read(self, timeout_ms):
        self.reads += 1
        if self.error:
            raise self.error
        if self.payloads:
            return self.payloads.pop(0)
        return None

    def close(self):
        self.closed = True


class ScriptedLibrary(FakeLibrary):
    def __init__(self, handle, devices=None):
        super().__init__(devices if devices is not None else [fake_device()])
        self.handle = handle

    def open(self, device, interface_number):
        return self.handle


def press_a_report():
    return bytes([0x00, 0x14, 0x10, 0x10, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])


class TesterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.live = self.directory / 'controller-live.json'

    def tearDown(self):
        self.temporary.cleanup()

    def wait_for(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_start_publishes_live_state_and_stop_clears_running(self):
        handle = ScriptedHandle([press_a_report()])
        tester = controller.ControllerTester(self.directory, ScriptedLibrary(handle))
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live.exists()))
        self.assertTrue(self.wait_for(lambda: (json.loads(self.live.read_text())['stats']['reports'] >= 1)))
        data = json.loads(self.live.read_text())
        self.assertTrue(data['running'])
        self.assertTrue(data['state']['buttons']['a'])
        self.assertTrue(any(change['control'] == 'A' for change in data['changes']))
        tester.stop()
        self.assertFalse(json.loads(self.live.read_text())['running'])
        self.assertTrue(handle.closed)
        self.assertFalse(tester.snapshot()['running'])
        tester.close()

    def test_busy_interface_publishes_message_and_never_runs(self):
        class Busy(FakeLibrary):
            def open(self, device, interface_number):
                raise controller.ControllerBusy('busy')

        tester = controller.ControllerTester(self.directory, Busy([fake_device()]))
        tester.start()
        data = json.loads(self.live.read_text())
        self.assertFalse(data['running'])
        self.assertIn('in use', tester.snapshot()['error'])
        tester.close()

    def test_disconnect_stops_and_publishes_one_error(self):
        handle = ScriptedHandle([press_a_report()],
                                controller.ControllerUnavailable('The controller was disconnected.'))
        tester = controller.ControllerTester(self.directory, ScriptedLibrary(handle))
        tester.start()
        self.assertTrue(self.wait_for(lambda: not tester.snapshot()['running']))
        self.assertIn('disconnected', tester.snapshot()['error'])
        data = json.loads(self.live.read_text())
        self.assertFalse(data['running'])
        self.assertTrue(handle.closed)
        tester.close()

    def test_repeated_start_does_not_create_a_second_reader(self):
        handle = ScriptedHandle([])
        tester = controller.ControllerTester(self.directory, ScriptedLibrary(handle))
        tester.start()
        tester.start()
        self.assertEqual(sum(1 for thread in threading.enumerate()
                             if thread.name.startswith('controller')), 1)
        tester.close()
```

Add `import json`, `import tempfile`, `import threading`, `import time`, `from pathlib import Path` to the test module header.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_efootball_controller.TesterTests -v`
Expected: FAIL with `AttributeError: module 'efootball_net.controller' has no attribute 'ControllerTester'`.

- [ ] **Step 3: Implement `ControllerTester`**

- `start()`: ignore when a thread is alive; reset counters, `started_at = time.time()`, spawn `threading.Thread(target=self._run, name='controller-reader', daemon=True)`.
- `_run()`: open the link; on `ControllerBusy` publish `busy_message(info['owner'])` and return; on `ControllerUnavailable` publish its text and return; then loop `while not self._stop.is_set()`: `payload = handle.read(250)`; on payload decode and append `time.monotonic()` to a `collections.deque(maxlen=4096)`, update `state`, append a change record when a button/dpad value changed or an axis moved by ≥ 0.1 or a trigger changed, and bump the cumulative stall counters for the gap since the previous report (`> 5`, `> 20`, skipping gaps `> 200 ms`); on `ControllerUnavailable` publish the error and break. Publish the live file at most every 1/30 s and once more on exit with `running: False`. Always `handle.close()` in `finally`.
- `stop()`: set the event, join the thread with a 1 s timeout, clear `running`.
- `snapshot()`: last published dict, `{'running': False, 'error': None, 'stats': {}}` before the first start.
- `set_enabled(True)` → `start()`, `set_enabled(False)` → `stop()`. `close()` → `stop()`.
- The live file is written with the same atomic pattern as `monitor.save_json` (temporary file, `chmod 0o600`, `replace`).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_controller.TesterTests -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Run the real test against the physical controller**

Run: `python3 -c "import tempfile, time; from efootball_net import controller; directory = tempfile.mkdtemp(); t = controller.ControllerTester(directory); t.start(); time.sleep(3); print(t.snapshot()['stats']); t.close()"`
Expected: no `error`; `reports` stays 0 until the sticks or buttons are moved, then rises. Note in the run log whether the controller stays idle until input (the spec asks to document this).

---

### Task 5: Monitor integration

**Files:**
- Modify: `efootball_net/monitor.py` (imports at line 17-23, `__init__` at 37-90, `handle_commands` at 198-229, `snapshot` at 383-405, `tick` at 407-452, `close` at 454-463)
- Test: `tests/test_efootball_controller.py`

**Interfaces:**
- Consumes: `controller.describe()`, `controller.ControllerTester`.
- Produces: `status.json` key `controller` = `{**describe(), 'test': tester.snapshot()}`; app command `{'action': 'controller_test', 'enabled': bool}`.

- [ ] **Step 1: Write the failing tests**

```python
class MonitorControllerTests(unittest.TestCase):
    def make_monitor(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        monitor = monitor_module.Monitor(temporary.name)
        self.addCleanup(monitor.close)
        return monitor

    def test_snapshot_carries_the_cached_controller_block(self):
        monitor = self.make_monitor()
        with patch('efootball_net.controller.describe',
                   return_value={'available': True, 'error': None, 'blocked': False,
                                 'owner': None, 'message': None,
                                 'device': {'product': 'GameSir Tarantula 8K'}}):
            monitor.update_controller(1000.0)
            state = monitor.snapshot()
        self.assertTrue(state['controller']['available'])
        self.assertEqual(state['controller']['device']['product'], 'GameSir Tarantula 8K')
        self.assertIn('test', state['controller'])

    def test_controller_status_is_cached_between_ticks(self):
        monitor = self.make_monitor()
        with patch('efootball_net.controller.describe',
                   return_value={'available': True, 'device': None, 'error': None}) as describe:
            monitor.update_controller(1000.0)
            monitor.update_controller(1000.5)
            self.assertEqual(describe.call_count, 1)
            monitor.update_controller(1003.0)
            self.assertEqual(describe.call_count, 2)

    def test_command_starts_and_stops_the_test(self):
        monitor = self.make_monitor()
        monitor.controller = MagicMock()
        monitor.commands.put({'action': 'controller_test', 'enabled': True})
        monitor.handle_commands()
        monitor.controller.set_enabled.assert_called_once_with(True)
        monitor.commands.put({'action': 'controller_test', 'enabled': 'yes'})
        monitor.handle_commands()
        self.assertEqual(monitor.controller.set_enabled.call_count, 1)
```

Add `from efootball_net import monitor as monitor_module` to the imports.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_efootball_controller.MonitorControllerTests -v`
Expected: FAIL with `AttributeError: 'Monitor' object has no attribute 'update_controller'`.

- [ ] **Step 3: Implement**

- `from . import controller as controller_module` alongside the existing imports.
- In `__init__`: `self.controller = controller_module.ControllerTester(self.directory)`, `self.controller_status = {'available': False, 'error': None, 'blocked': False, 'owner': None, 'message': None, 'device': None}`, `self.last_controller_check = 0`.
- `update_controller(self, now)`: return when `now - self.last_controller_check < 1`; otherwise store `self.last_controller_check = now` and `self.controller_status = controller_module.describe()` inside `try/except Exception` (store an error dict on failure so the monitor keeps running).
- `handle_commands`: `elif action == 'controller_test' and isinstance(command.get('enabled'), bool): self.controller.set_enabled(command['enabled'])`.
- `tick()`: call `self.update_controller(now)` right after `self.discover(now)`.
- `snapshot()`: add `'controller': {**self.controller_status, 'test': self.controller.snapshot()}`.
- `close()`: `self.controller.close()` before `self.executor.shutdown`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_controller.MonitorControllerTests -v`
Expected: PASS (3 tests).

---

### Task 6: CLI `controller` command

**Files:**
- Modify: `efootball_net/monitor.py:477-608`
- Test: `tests/test_efootball_controller.py`

**Interfaces:**
- Consumes: `controller.describe`, `controller.ControllerTester`.
- Produces: `efootball-net controller [--seconds N]` printing JSON; with `--seconds` it runs a bounded test and prints the final live snapshot.

- [ ] **Step 1: Write the failing test**

```python
class CommandLineTests(unittest.TestCase):
    def test_controller_command_prints_descriptor_json(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        info = {'available': True, 'error': None, 'blocked': False, 'owner': None,
                'message': None, 'device': {'product': 'GameSir Tarantula 8K'}}
        output = io.StringIO()
        with patch('efootball_net.controller.describe', return_value=info), \
             contextlib.redirect_stdout(output):
            code = monitor_module.main(['controller', '--directory', temporary.name])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['device']['product'], 'GameSir Tarantula 8K')

    def test_bounded_controller_test_prints_final_snapshot(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        output = io.StringIO()
        with patch('efootball_net.controller.ControllerTester') as tester, \
             contextlib.redirect_stdout(output):
            tester.return_value.snapshot.return_value = {'running': False, 'stats': {'reports': 12}}
            code = monitor_module.main(['controller', '--directory', temporary.name, '--seconds', '0.1'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['stats']['reports'], 12)
        tester.return_value.start.assert_called_once()
        tester.return_value.close.assert_called_once()
```

Add `import contextlib` to the test module imports.

- [ ] **Step 2: Run it to verify it fails**

Run: `python3 -m unittest tests.test_efootball_controller.CommandLineTests -v`
Expected: FAIL, `argparse` rejects `controller` as an invalid choice.

- [ ] **Step 3: Implement**

- Add `'controller'` to the `command` choices; keep `--seconds` as is.
- Before the monitor lock block, handle `if args.command == 'controller':` — when `args.seconds` is `0` print `controller_module.describe()` and return `0`; otherwise construct `ControllerTester(args.directory)`, `start()`, sleep in 0.1 s slices until the deadline, then `snapshot()`, print it, and `close()` in a `finally`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_controller.CommandLineTests -v`
Expected: PASS (2 tests).

- [ ] **Step 5: Check the real CLI on this machine**

Run: `./efootball-net controller`
Expected: JSON with `"product": "GameSir Tarantula 8K"`, `"max_rate_hz": 8000.0`, `"blocked": false`.

---

### Task 7: Controller tab in the app

**Files:**
- Create: `macos/efootball-controller.swift`
- Modify: `macos/efootball-net.swift` (Status struct at 131-153, TabView at 854-862)
- Modify: `macos/install-efootball-net.py:39-46`

**Interfaces:**
- Consumes: `Status.controller` from `status.json`; `controller-live.json` from `model.directory`; `model.send("controller_test", fields: ["enabled": Bool])`.
- Produces: the `Controller` tab.

- [ ] **Step 1: Decode the new status block**

In `macos/efootball-net.swift`, above `struct Status`, add:

```swift
struct ControllerDeviceInfo: Decodable {
    var product: String
    var vendor_id: String
    var product_id: String
    var speed: String
    var interface_number: Int
    var endpoint: String
    var packet_size: Int
    var interval_us: Int
    var max_rate_hz: Double
}
struct ControllerTestState: Decodable { var running: Bool; var error: String?; var started_at: Double? }
struct ControllerInfo: Decodable {
    var available: Bool
    var error: String?
    var blocked: Bool
    var owner: String?
    var message: String?
    var device: ControllerDeviceInfo?
    var test: ControllerTestState?
}
```

and add `var controller: ControllerInfo?` to `Status`.

- [ ] **Step 2: Create `macos/efootball-controller.swift`**

Define `ControllerLive` (decodes `running`, `updated_at`, `error`, `state`, `changes`, `stats`), a `@MainActor final class ControllerLiveReader: ObservableObject` with `@Published var live: ControllerLive?` and `start()`/`stop()` using `Timer.scheduledTimer(withTimeInterval: 1.0 / 30.0)` that reads `controller-live.json` only while the file's `running` is true, and `struct ControllerWorkspace: View` with:

- connection card: product, `VID:PID`, USB mode (`speed` → `High Speed` / `Full Speed` / `Super Speed`), `interval_us` → `125 µs` and `max_rate_hz` → `8000 Hz`, endpoint and packet size, interface owner, libusb availability;
- Start/Stop buttons wired to `model.send("controller_test", fields: ["enabled": ...])`, disabled while `device == nil` or `blocked`, with `owner` guidance text and `error` text in orange;
- gamepad visual: A/B/X/Y circles, LB/RB, Back/Start/Guide, L3/R3, four D-pad arrows, LT/RT bars from `triggers`, left/right stick dots positioned from `axes` (clamped to a unit circle); every element reads `reader.live?.state`;
- stats row: reports/s, median/p95/max interval, jitter, stalls > 5 ms and > 20 ms, total reports, elapsed, last input change, and the last five changes with `clockTime`.

Use the existing visual conventions: `.padding(14)`, `.background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))`, `.font(.caption.monospaced())` for numbers, `Color(red: 0.045, green: 0.06, blue: 0.085)` page background. Start/stop the reader with `.onAppear` / `.onDisappear`.

- [ ] **Step 3: Register the tab**

In the `TabView`, after the `iPhone` tab:

```swift
ControllerWorkspace(model: model)
    .tabItem { Label("Controller", systemImage: "gamecontroller") }.tag("controller")
```

In `macos/install-efootball-net.py`, add `str(ROOT / 'macos/efootball-controller.swift'),` to the `swiftc` file list.

- [ ] **Step 4: Verify the app builds**

Run: `python3 macos/install-efootball-net.py --stage "$TMPDIR/efootball-net-stage/Controller Test.app"`
Expected: prints the staged path, no compiler diagnostics.

- [ ] **Step 5: Verify the tab renders with the monitor running**

Run: `./efootball-net watch --seconds 30 --directory "$TMPDIR/controller-status" &` then `./efootball-net status --directory "$TMPDIR/controller-status" | grep -A4 controller`
Expected: the `controller` block contains `"available": true`, the device product, and `"test"`.

---

### Task 8: Documentation and release checks

**Files:**
- Modify: `efootball_net/README.md` (new section before `## Desktop overview`, CLI list at 493-513)
- Modify: `macos/install-efootball-net.py:51` (version)
- Modify: `efootball_net/__init__.py:3` (`__version__`)

- [ ] **Step 1: Document the feature**

Add a `## Controller test` section that states: what the tab shows; that the live test reads the raw XInput interface through libusb, so it measures the USB input path and not the game's render latency; that the test cannot run while eFootball or any other app owns the controller interface, with the close-the-game instruction; that descriptor, link speed, and polling interval remain visible in that state; and that nothing is captured from the screen and no permission is required. Add `efootball-net controller` and `efootball-net controller --seconds 10` to the CLI block.

- [x] **Step 2: Bump the version** — *skipped*: the spec does not ask for it, and `research.py` keys its cache on `__version__`, so a bump would discard the research cache for no behavioural benefit. Layout strings and intervals stay identical; the feature is additive JSON keys.

- [ ] **Step 3: Run the full suite**

Run: `python3 -m unittest discover -s tests -p 'test_efootball*.py' -v`
Expected: every test passes, including the new `tests/test_efootball_controller.py`.

- [ ] **Step 4: Build the installable app**

Run: `python3 macos/install-efootball-net.py --stage "$TMPDIR/efootball-net-stage/final.app"`
Expected: builds and signs without diagnostics.

- [ ] **Step 5: Hardware verification checklist (manual, controller free)**

1. `./efootball-net controller` shows GameSir Tarantula 8K, High Speed, 125 µs, 8000 Hz.
2. Open the app, Controller tab: connection card matches; Start reads reports/s near 8000 only while input is generated; pressing A highlights A and adds a change entry.
3. Stop the test: pressing buttons no longer changes the on-screen pad, `controller-live.json` shows `running: false`.
4. Start eFootball, reopen the tab: the card still shows the device, `owner` names the Wine process, Start is disabled with the close-the-game message.
5. Unplug during a test: one error line, pad dims, no repeated errors, and the monitor keeps updating the Live monitor tab.
