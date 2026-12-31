# Controller Clip Markers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a spare GameSir Tarantula 8K button (`T1`, remapped to `Ctrl+Shift+F12`) add a `Clip` marker to the active eFootball Net session, then export 60 s-before / 10 s-after MP4 clips from the finalized local GameDesk match recording without affecting recording, upload, or merge.

**Architecture:** The native eFootball Net app reads the controller's HID keyboard report (`0x03`, `Ctrl+Shift+F12`) with IOHIDManager and sends the existing `mark` command to the monitor. eFootball Net stores `source` on markers. After a local match recording finalizes (normal or recovery path), `clip_export.py` reads that session's `Clip` markers and cuts clips with ffmpeg into `<recordings_directory>/Clips/`; clips are never queued for upload or merge and the source video is untouched.

**Tech Stack:** Python 3 stdlib + unittest, macOS SwiftUI/IOKit HID, existing `/opt/homebrew/bin/ffmpeg`/`ffprobe`, existing `recording.py`/`local_backend.py`/`efootball_net` modules.

**Spec:** `docs/superpowers/specs/2026-12-31-controller-clip-marker-design.md`

## Global Constraints

- Python changes use stdlib only and follow existing `unittest` style; no new pip dependencies.
- Controller is GameSir Tarantula 8K (`0x3537:0x103d`); combo is F12 usage `0x45` with LCtrl+LShift (`mods == 0x03`); HID report includes report ID as byte 0.
- Listener opens with `kIOHIDOptionsTypeNone` only, never seizes/claims the controller; must fail soft and retry every ~5 s while unavailable (Deadband holds the HID interface until quit). eFootball/Wine leaves interface 1 readable (verified 2026-12-31).
- Clips default to 60 s before and 10 s after marker, configurable via `clip_before_seconds` / `clip_after_seconds` in `recording.json`; clamp to `[0, duration]`; non-finite/negative config falls back to defaults.
- Recording time zero is the helper's `recording_started_at` epoch captured when `recordingOutputDidStartRecording` fires; fallback is job `created` for older/recovered recordings.
- Clips live under `<recordings_directory>/Clips/` with user-only permissions, never in `recording.QUEUE`, never uploaded, never included in `recording_merge`, and `delete_local_files`/merge deletion must not touch `Clips/`.
- Clip export is best-effort: a clip failure is recorded on the job (`clip_export`) but never fails recording, queueing, upload, or merge.
- All UI/copy/documentation strings in English; Markdown docs updated in `README.md` and `efootball_net/README.md`.

## Review Focus

- **Deadband running / HID busy:** listener must show unavailable, keep app usable, and recover within ~5 s after Deadband quits without restarting eFootball Net; no marker fires while busy.
- **Held/repeated reports:** a held T1 or duplicate keyDown report must create one marker per press, release resets state.
- **Markers at recording edges / outside recording:** window clamps to video bounds; markers before/after the recording are skipped; short recordings still work.
- **Export failure or missing pieces:** missing ffmpeg, missing session summary, missing markers, or ffmpeg error must leave the recording queued/uploading normally and never delete/modify the source.
- **Clip isolation/idempotence:** clip files never appear in upload/merge jobs or deletion paths; repeated export (normal + recovery) creates no duplicates and never overwrites existing files.

---

### Task 1: Monitor stores marker source

**Files:**
- Modify: `efootball_net/monitor.py` (`mark` command branch around line 251)
- Test: `tests/test_efootball_net.py`

**Interfaces:**
- Consumes: existing `commands.put({'action': 'mark', ...})`.
- Produces: marker dict `{'at': float, 'label': str, 'target': str|None, 'source': str}` where `source` is `str(command.get('source', 'app'))[:32]`.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_efootball_net.py` a test near the existing marker test:
```python
@patch('efootball_net.system.local_network', return_value={
    'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
def test_mark_stores_source_and_keeps_existing_fields(self, _):
    with tempfile.TemporaryDirectory() as folder:
        monitor = Monitor(folder)
        monitor.new_session({'pid': 123, 'name': 'eFootball.exe'})
        monitor.game = {'pid': 123, 'name': 'eFootball.exe'}
        monitor.commands.put({'action': 'mark', 'label': 'Clip', 'source': 'controller'})
        monitor.commands.put({'action': 'mark', 'label': 'Felt lag'})
        monitor.handle_commands()
        markers = monitor.session['markers']
        self.assertEqual([m['label'] for m in markers], ['Clip', 'Felt lag'])
        self.assertEqual(markers[0]['source'], 'controller')
        self.assertEqual(markers[1]['source'], 'app')
        self.assertIn('target', markers[0])
        self.assertIsInstance(markers[0]['at'], float)
        monitor.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_efootball_net.SystemBoundaryTests.test_mark_stores_source_and_keeps_existing_fields -v`
Expected: FAIL with `KeyError: 'source'`.

- [ ] **Step 3: Implement marker source**

In `efootball_net/monitor.py`, change marker construction in the `mark` branch to:
```python
marker = {'at': time.time(), 'label': str(command.get('label', 'Felt lag'))[:100],
          'target': self.selection_host,
          'source': str(command.get('source', 'app'))[:32]}
```
Keep the 500-marker cap and existing `save_json`/`self.log` calls unchanged.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m unittest tests.test_efootball_net.SystemBoundaryTests.test_mark_stores_source_and_keeps_existing_fields -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add efootball_net/monitor.py tests/test_efootball_net.py
git commit -m "Store marker source in eFootball Net sessions"
```

---

### Task 2: Accurate recording start epoch and job propagation

**Files:**
- Modify: `macos/moonlight-record.swift` (`RecordingDelegate`, `phase: "recording"` emit)
- Modify: `local_backend.py` (recording event handler, recovery state)
- Modify: `sunshine_backend.py` (`raw_job`)
- Test: `tests/test_clip_export.py` (created here for timestamp helper tests) and/or `tests/test_recording.py`; use `tests/test_clip_export.py`

**Interfaces:**
- Produces: `recording_started_at` (float epoch seconds, optional) in local state JSON and upload job JSON via `sunshine_backend.raw_job`.
- Swift event: `phase: "recording"` includes `"started_at": <epoch double>` recorded when `recordingOutputDidStartRecording` ran.

- [ ] **Step 1: Write the failing test**

Create `tests/test_clip_export.py` with:
```python
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from sunshine_backend import raw_job

class JobRecordingStartTests(unittest.TestCase):
    def test_raw_job_copies_recording_started_at(self):
        with tempfile.TemporaryDirectory() as folder:
            raw = Path(folder) / 'r.mp4'
            raw.write_bytes(b'x')
            state = {'id': 'a' * 32, 'final_file': str(Path(folder) / 'f.mp4'),
                     'raw_file': str(raw), 'duration': 10.0,
                     'started': '2026-12-31T10:00:00+07:00',
                     'recording_started_at': 1798765205.25}
            with patch('sunshine_backend.digest', return_value='x'):
                job = raw_job(state)
            self.assertEqual(job['recording_started_at'], 1798765205.25)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_clip_export.JobRecordingStartTests.test_raw_job_copies_recording_started_at -v`
Expected: FAIL because `raw_job` lacks `recording_started_at`.

- [ ] **Step 3: Implement timestamp capture and propagation**

In `macos/moonlight-record.swift` `RecordingDelegate`, store `private(set) var startedAt: Double?` set to `Date().timeIntervalSince1970` inside `recordingOutputDidStartRecording` under the existing lock, expose it via a thread-safe getter, and include `"started_at": delegate.startedAt ?? 0` in the `phase: "recording"` event.

In `local_backend.py`, when handling `event.get('phase') == 'recording'` and `state['phase'] == 'starting'`, if `isinstance(event.get('started_at'), (int, float))` and `event['started_at'] > 0`, persist `state['recording_started_at'] = float(event['started_at'])` in the same update/persist block.

In `sunshine_backend.py` `raw_job(state)`, add `if state.get('recording_started_at') is not None: job['recording_started_at'] = state['recording_started_at']` (and ensure `job` is returned with the field). Do not alter `created`.

- [ ] **Step 4: Add local_backend event test and run tests**

Add a test in `tests/test_clip_export.py` that runs the local event handling with a fake capture process/events, or directly tests a helper extracted from `local_backend.py`; keep it deterministic: extract `apply_recording_event(state, event) -> None` for the `phase == 'recording'` update if that keeps tests simple, and assert it sets `phase`, pacing/report-rate fields, `capture_started`, and `recording_started_at`.

Run: `python3 -m unittest tests.test_clip_export -v`
Expected: PASS.
Run: `python3 -m unittest tests.test_recording -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add macos/moonlight-record.swift local_backend.py sunshine_backend.py tests/test_clip_export.py
git commit -m "Record actual capture start time on recording jobs"
```

---

### Task 3: Clip export module and ffmpeg cutting

**Files:**
- Create: `clip_export.py`
- Test: `tests/test_clip_export.py`

**Interfaces:**
- `clip_settings(cfg: dict | None = None) -> tuple[float, float]`: returns `(before, after)` defaults `(60.0, 10.0)`; accepts finite `clip_before_seconds >= 0`, `clip_after_seconds >= 0`, else defaults.
- `marker_window(marker_at: float, recording_start: float, duration: float, before: float, after: float) -> tuple[float, float] | None`: returns `(start, end)` seconds in video coordinates clamped to `[0, duration]`; returns `None` when marker outside `[recording_start, recording_start + duration]` or `end <= start` or invalid inputs.
- `clip_output_path(clips_dir: Path, net_session: str, marker_at: float, index: int, local_tz=None) -> Path`: `<net_session>-<YYYYMMDD-HHMMSS local>-<index>.mp4` using timezone-aware local time; index is the 0-based index of the `Clip` marker in session order; never includes path separators from label.
- `export_clips_for_job(job: dict, *, cfg: dict | None = None, session_root: Path | None = None, runner=subprocess.run, notify=recording.notify) -> dict`: reads `job['net_session']`, session `summary.json` under `<eFootball Net>/sessions/<net_session>/summary.json`, source `job.get('raw_file') or job.get('file')`, duration from job; exports each `Clip` marker inside the recording window; returns `{'status': 'skipped'|'done'|'partial'|'error', 'clips': [{'marker_at': float, 'index': int, 'path': str, 'start': float, 'end': float}], 'errors': [str, ...]}`. Never raises for missing session/markers/ffmpeg errors; catches per-clip errors into `errors` and status `partial`/`error`.
- `ffmpeg_clip_command(source: Path, output: Path, start: float, duration: float) -> list[str]`: `/opt/homebrew/bin/ffmpeg -hide_banner -loglevel error -ss <start> -i <source> -t <duration> -map 0:v:0 -map 0:a:0? -c:v libx264 -preset veryfast -crf 18 -c:a aac -b:a 160k -movflags +faststart -n <temp output path>` (caller passes `.tmp.mp4` path; final rename after success).
- Uses `recording.recordings_directory(cfg or recording.config())` for `clips_dir = root / 'Clips'`, created mode `0o700`; writes clips to a temp `*.tmp.mp4`, renames atomically only on runner success; skips existing destination; sends `notify(f"{n} clips saved to {clips_dir}")` once if `clips` non-empty.

- [ ] **Step 1: Write failing unit tests**

In `tests/test_clip_export.py` add tests with a fake `runner` recording `(cmd, timeout)` and creating the output file, and temp session folders:
```python
class ClipMathTests(unittest.TestCase):
    def test_defaults_and_invalid_config(self):
        self.assertEqual(clip_settings({}), (60.0, 10.0))
        self.assertEqual(clip_settings({'clip_before_seconds': 45, 'clip_after_seconds': 5}), (45.0, 5.0))
        self.assertEqual(clip_settings({'clip_before_seconds': -1, 'clip_after_seconds': 'x'}), (60.0, 10.0))

    def test_window_clamps_to_recording_bounds(self):
        self.assertEqual(marker_window(1000, 970, 100, 60, 10), (30.0, 40.0))
        self.assertEqual(marker_window(1000, 900, 100, 60, 10), (40.0, 100.0))
        self.assertIsNone(marker_window(850, 900, 100, 60, 10))
        self.assertIsNone(marker_window(1001, 900, 100, 60, 10))

    def test_output_names_are_unique_and_safe(self):
        p = clip_output_path(Path('/tmp/clips'), '20261231-120000-abcdef', 1798765200.0, 0)
        self.assertEqual(p.name, '20261231-120000-abcdef-20261231-120000-0.mp4')  # local timezone Asia/Jakarta in test
        self.assertNotEqual(p, clip_output_path(Path('/tmp/clips'), '20261231-120000-abcdef', 1798765200.0, 1))
```
Add export tests:
- session summary with markers `Clip`, `Felt lag`, and `Clip` outside recording; fake runner; assert only eligible Clip markers exported, start/end values, output path exists, source untouched, notification called once;
- missing session / missing markers returns `skipped`; runner failure returns `error`/`partial` with `errors` and no final file left; existing destination skipped (no overwrite); `recording_started_at` missing falls back to naive/aware-safe `created` epoch;
- assert output command includes `-ss`, `-t`, `libx264`, and no source modification.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests.test_clip_export.ClipMathTests -v`
Expected: FAIL with `ImportError`/missing functions.

- [ ] **Step 3: Implement `clip_export.py`**

Implement the functions above with stdlib `json`, `math`, `datetime`, `os`, `subprocess`, `tempfile`, `pathlib`, `uuid`, `time`. Use `recording.read_json`/`recording.save_json` or local read helpers; do not write session summary. Compare marker epoch and recording start as floats; parse ISO fallback `datetime.fromisoformat(job['created']).timestamp()`. Validate source exists and `duration > 0`; otherwise return skipped/error. Run each ffmpeg with timeout `max(60, duration / 5 + 30)`; clean up temp file on failure. Never write to `recording.QUEUE`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests.test_clip_export -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add clip_export.py tests/test_clip_export.py
git commit -m "Add post-match clip export module"
```

---

### Task 4: Wire clips into local recording finalization and recovery

**Files:**
- Modify: `local_backend.py` (`record_worker` job build before `save_json(recording.QUEUE / ...)`, `recover_recordings`)
- Test: `tests/test_clip_export.py` (or `tests/test_session_upload.py`)

**Interfaces:**
- Calls `clip_export.export_clips_for_job(job, cfg=cfg)` and stores result as `job['clip_export'] = result` before `save_json(job_path, job)`.
- Does not alter `job['file']`, `raw_file`, `size`, `sha256`, `duration`, `net_session`, upload/merge phase logic.

- [ ] **Step 1: Write failing tests**

In `tests/test_clip_export.py` add tests with patches:
- `local_backend.record_worker` normal path fake capture events/finalize; patch `clip_export.export_clips_for_job` returning `{'status': 'done', 'clips': [...]}`; assert called once with job containing `recording_started_at`, saved job has `clip_export`, merge/upload starts only after save; when export raises, recording still queues and `clip_export` records error.
- `local_backend.recover_recordings` with orphaned valid state: assert export called and saved recovered job has `clip_export`; second run does not duplicate/overwrite (export function returns skipped/idempotent).
- **Deletion ordering / no race:** inside the fake `export_clips_for_job`, assert the upload job file does not yet exist in `recording.QUEUE` and `recording.start_merge_watcher`/`start_session_upload` have not been called; after export returns, assert those happen. For recover path, assert export completes before the recovered job JSON exists/merge watcher starts. Simulate a crash/exception mid-export (export raises or process stops before save) and verify a subsequent `recover_recordings()` re-runs export and creates the clips before queueing; simulate an uploaded/merged job deletion and assert pre-existing clip files survive.
Use existing test patterns in `tests/test_session_upload.py` for fake capture helper and temp dirs if needed; keep tests hermetic with `tempfile.TemporaryDirectory` and patched constants `recording.DIRECTORY`, `recording.SESSIONS`, `recording.QUEUE` or monkeypatch module attributes.

- [ ] **Step 2: Run tests to verify failure**

Run: `python3 -m unittest tests.test_clip_export -v`
Expected: FAIL because export not called / no `clip_export` key.

- [ ] **Step 3: Wire both paths**

In `local_backend.record_worker`, after building `job` and applying existing updates (before `save_json(recording.QUEUE / (session + '.json'), job)`), call:
```python
try:
    job['clip_export'] = clip_export.export_clips_for_job(job, cfg=cfg)
except Exception as error:
    job['clip_export'] = {'status': 'error', 'clips': [], 'errors': [str(error)]}
```
Import `clip_export` lazily inside the function consistent with existing local imports. Keep this before `start_merge_watcher` and `start_session_upload`.

In `recover_recordings`, after constructing recovered `job` and before `save_json(job_path, job)`, do the same `try/except` assignment to `job['clip_export']`. If test/recovered test, skip export (`state.get('test')` path).

- [ ] **Step 4: Run tests to verify pass**

Run: `python3 -m unittest tests.test_clip_export -v`
Expected: PASS.
Run: `python3 -m unittest tests.test_session_upload tests.test_recording -v`
Expected: PASS (adjust only if existing tests assert exact job key sets; update those expected fixtures to include `clip_export`).

- [ ] **Step 5: Commit**

```bash
git add local_backend.py tests/test_clip_export.py tests/test_session_upload.py
git commit -m "Export clips after local recordings finalize and recover"
```

---

### Task 5: Native T1 listener in eFootball Net

**Files:**
- Create: `macos/efootball-clip-button.swift`
- Modify: `macos/efootball-net.swift` (`MonitorModel` status/listener lifecycle)
- Modify: `macos/efootball-controller.swift` (show clip button status in Controller tab)
- Modify: `macos/install-efootball-net.py` (compile new Swift file)
- Test: `tests/test_efootball_clip_button.swift`

**Interfaces:**
- Pure helpers in `macos/efootball-clip-button.swift`:
  - `func isClipComboReport(_ bytes: [UInt8]) -> Bool`: true only when report starts with `0x03`, modifier byte `bytes[1] == 0x03`, and F12 usage `0x45` occurs in key bytes `bytes[3...]`.
  - `struct ClipButtonState { mutating func consume(_ bytes: [UInt8]) -> Bool }`: returns true only on transition to combo pressed; resets on release/non-combo; ignores repeats while held.
- `enum ClipButtonAvailability { case starting, ready, unavailable(String) }`
- `struct ClipButtonRetry { private(set) var nextAttempt: Date?; mutating func failed(at: Date); mutating func succeeded(); func due(at: Date) -> Bool }`: 5-second retry policy (default-due when no scheduled attempt); used by the listener timer.
- `@MainActor final class ClipButtonListener: ObservableObject` with `@Published private(set) var status: ClipButtonAvailability`, `init(onPress: @escaping () -> Void)`, `func start()`, `func stop()`, `func retryNow()`. Matches VID `0x3537`, PID `0x103d`; opens with `kIOHIDOptionsTypeNone`; registers input report callback with persistent buffer; schedules on main run loop; uses `ClipButtonState` and `ClipButtonRetry`; retries open every 5 s while unavailable and on `NSApplication.didBecomeActiveNotification`; calls `onPress` on main actor when consumed true.
- `MonitorModel`: `@Published private(set) var clipButtonStatus = "Clip button: starting…"`; creates/starts `ClipButtonListener` in `start()` only when `!isMobile`, updates status text (`"Clip button ready (T1 · Ctrl+Shift+F12)"`, or `"Clip button unavailable — close Deadband if it is running"` / error), sends `send("mark", fields: ["label": "Clip", "source": "controller"])` on press; stops listener in `stop()`.

- [ ] **Step 1: Write failing Swift test**

Create `tests/test_efootball_clip_button.swift` gated with `#if EFOOTBALL_CLIP_BUTTON_TESTS`:
```swift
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
```

- [ ] **Step 2: Compile/run test to verify failure**

Run: `swiftc -D EFOOTBALL_CLIP_BUTTON_TESTS macos/efootball-clip-button.swift tests/test_efootball_clip_button.swift -o /tmp/clip-button-test && /tmp/clip-button-test`
Expected: fails to compile until file/helpers exist.

- [ ] **Step 3: Implement listener and model integration**

Add `macos/efootball-clip-button.swift` with pure helpers (available to test target) and the IOKit listener. In `MonitorModel.start()` after process start, initialize listener with `[weak self]` callback sending `mark` with label `Clip` and source `controller`; set status on main actor from `ClipButtonAvailability`; on `stop()` stop listener. Avoid starting it for the mobile model. Add `row("Clip button", model.clipButtonStatus)` in `ControllerWorkspace.connection` so status is visible. Add the new file to the `swiftc` inputs in `macos/install-efootball-net.py`.

Ensure the listener never seizes the interface, ignores reports from other devices, handles controller unplug by returning to retry, and never sends a marker if `send` fails (app error path unchanged).

- [ ] **Step 4: Run Swift test and compile app**

Run: `swiftc -D EFOOTBALL_CLIP_BUTTON_TESTS macos/efootball-clip-button.swift tests/test_efootball_clip_button.swift -o /tmp/clip-button-test && /tmp/clip-button-test`
Expected: `clip button checks passed`.
Run: `xcrun swiftc -parse macos/efootball-net.swift macos/efootball-controller.swift macos/efootball-clip-button.swift` (or full installer build to a temp `--stage` destination) and verify compile succeeds; do not overwrite installed app until final live validation.

- [ ] **Step 5: Commit**

```bash
git add macos/efootball-clip-button.swift macos/efootball-net.swift macos/efootball-controller.swift macos/install-efootball-net.py tests/test_efootball_clip_button.swift
git commit -m "Read T1 clip combo from controller HID in eFootball Net"
```

---

### Task 6: Docs, isolation checks, and end-to-end verification

**Files:**
- Modify: `README.md`, `efootball_net/README.md`
- Test: `tests/test_clip_export.py` (isolation cases), full relevant suites

**Interfaces:**
- Documents Deadband setup (`T1` → Keyboard → `Ctrl+Shift+F12`; quit Deadband while playing), clip location `<recordings_directory>/Clips/`, config keys `clip_before_seconds` / `clip_after_seconds`, local-only/no upload/no merge behavior, and recovery.

- [ ] **Step 1: Add isolation tests and documentation**

In `tests/test_clip_export.py`, add tests:
- Clip output path is under `<recordings_directory>/Clips/`; `recording_merge` grouping/merge member list from jobs never includes clip paths (use a fake clip file in Clips with matching net_session and assert merge queue membership unchanged; or assert clip export never writes `recording.QUEUE` paths and `recording_merge.group_key` only sees jobs);
- `delete_local_files`/`delete_members` logic never deletes files under `Clips/` (simulate uploaded job deletion and assert a clip file survives);
- README snippets are added describing the above and the 60 s/10 s defaults; no code tests for prose beyond existing doc checks if present.

- [ ] **Step 2: Run isolation tests**

Run: `python3 -m unittest tests.test_clip_export -v`
Expected: PASS.

- [ ] **Step 3: Run full relevant test suites**

Run:
```sh
python3 -m unittest tests.test_clip_export tests.test_recording tests.test_session_upload tests.test_recording_merge tests.test_network_recording tests.test_local_backend tests.test_efootball_net tests.test_efootball_history -v
```
Expected: PASS. Also run Swift clip test from Task 5 and `python3 -m py_compile clip_export.py local_backend.py recording.py`.

- [ ] **Step 4: Live validation (after installing updated app with user coordination)**

Install app via `python3 macos/install-efootball-net.py --open` while eFootball Net is closed; ensure Deadband is quit; with eFootball open, press T1 during a local recording: verify one `Clip` marker in session summary, clip file(s) appear only in `Clips/`, full recording remains untouched and still uploads/merges normally; if no recording exists, marker is still stored with no clips. Record exact observed commands/outputs in final report. Commit docs and isolation tests.

- [ ] **Step 5: Commit**

```bash
git add README.md efootball_net/README.md tests/test_clip_export.py
git commit -m "Document controller clips and verify recording isolation"
```
