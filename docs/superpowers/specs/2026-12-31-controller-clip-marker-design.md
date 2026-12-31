# Controller button clip markers — design

## Intent

Pressing one spare button on the GameSir Tarantula 8K during a match marks the
moment without touching the keyboard, pausing the game, or adding load to the
live capture. After the match, GameDesk cuts a short clip around each marker
from the existing full-match recording so the user can find the moment without
scrubbing through a long video.

## Why

The full match is already recorded automatically (`local_backend.record_worker`
writes an MP4 and an upload-queue job carrying `net_session`). eFootball Net
already supports timestamped session markers (`mark` command, shown on the
history timeline), but only from app buttons / a focused-app shortcut. The user
wants a controller-only, PlayStation-style trigger for private review of
mistakes, with the 60-second lookback needed to see the build-up that caused the
problem.

## Verified hardware facts (2026-12-31, this Mac, controller connected)

- Controller: GameSir Tarantula 8K, USB `3537:103d`, PC/XBOX mode. Interfaces:
  interface 0 XInput (`ff/5d/01`, used by the game through Bridgeplay/Wine) and
  interface 1 HID (`03/00/00`, owned by macOS `AppleUserUSBHostHIDDevice`).
- The HID vendor report `0x12` never streamed input in this mode (tested with
  A/L4/R4/C1/T1); the XInput report only carries standard controls.
- Deadband (`~/deadband`, `/Applications/Deadband.app`) on this Mac supports
  Tarantula 8K keyboard targets and 2-key combos. T1 (slot `0x04a8`) was remapped
  to `Ctrl+Shift+F12`; T1 no longer emits Back on XInput.
- While Deadband is running it claims the HID interface; T1's keyboard report
  does not reach macOS until Deadband is quit (Cmd+Q). With Deadband closed,
  the controller emits HID report ID `0x03` (keyboard), 13 bytes, pressed state
  `03 03 00 45 ...` (`0x03` = LCtrl+LShift modifiers, usage `0x45` = F12), then
  an all-zero release report. The read is non-exclusive (`IOHIDDeviceOpen` with
  `kIOHIDOptionsTypeNone`) and works alongside the macOS HID event driver.
- A read-only `CGEventTap` also observed keycode 111 with Ctrl+Shift flags, once
  per press (with an occasional duplicate keyDown before keyUp); not chosen for
  the implementation because direct HID is scoped to this controller and needs
  no global keyboard hook.
- Follow-up approved by the user: feedback via sound + non-activating overlay,
  and a 3-second accepted-marker cooldown so an accidental double press produces
  one marker.
- Verified with eFootball running (menu, 2026-12-31): Wine holds only USB
  interface 0 (`UsbExclusiveOwner = winedevice`); interface 1 stays owned by
  `AppleUserUSBHostHIDDevice`, the IOHIDManager opens with
  `kIOHIDOptionsTypeNone`, and two T1 presses produced two clean
  `03 03 00 45` reports plus releases alongside the running game.

## Goals

- One controller press during a match appends a marker to the active eFootball
  Net session with wall-clock `at = time.time()` and a distinct label (`Clip`).
- No gameplay interruption and no live-stream overhead: the trigger only opens
  a read-only HID manager and appends a marker; it never claims the controller,
  blocks input, shows an overlay, or touches the recording pipeline.
- After the match, for each `Clip` marker in the recording's `net_session`,
  GameDesk exports an MP4 clip from the finalized full-match recording:
  - default window: **60 seconds before** the marker to **10 seconds after**;
  - clamped to `[recording_start, recording_end]`;
  - configurable in `~/.config/gamedesk/recording.json` with
    `clip_before_seconds` (default 60) and `clip_after_seconds` (default 10).
- Clip files are written on the recordings volume under
  `<recordings_directory>/Clips/`, e.g.
  `/Volumes/External/GameDesk/Clips/<net_session>-<YYYYMMDD-HHMMSS>-<markerIndex>.mp4`,
  with the default 60 s lookback retained even if the source video is later
  deleted after upload.
- Exported clips are local-only (never uploaded to YouTube), and a macOS
  notification reports how many clips were saved. Markers remain visible on the
  existing history timeline.
- T1 `Ctrl+Shift+F12` input is debounced: one marker per press/release
  transition, ignoring key repeats and duplicate reports until release.
- **Feedback and rapid presses:** an accepted marker plays a short subtle sound
  and flashes a small non-activating overlay badge (`✓ Clip marked`); a press
  within a **3-second cooldown** is ignored with a different lower sound and
  amber `Already marked` badge; a press with no active session/unsent marker
  shows `No active session` with its own sound and sends nothing. While a
  monitoring session is active, the overlay also shows the base indicator
  `● Clip ready` or `● Clip off — close Deadband`, hidden when no session is
  active. The overlay is a borderless non-activating `NSPanel` at the top-right
  of the screen with mouse events ignored/hidden from activation, so it never
  steals game focus.

## Non-goals / anti-goals

- No always-on rolling video buffer and no immediate mid-match clip (user chose
  post-match export).
- No overlay/HUD/audio cue on the controller press.
- No Windows/Sunshine capture, remote backend, or manual recordings without a
  `net_session` (markers cannot be matched to those files).
- No global keyboard-event tap, input remapping, or new controller driver.
- No automatic upload, YouTube publish, or clip editing/trim UI.
- No change to match recording quality, encoding, upload, merge, or deletion
  rules.
- No requirement to support controllers other than this Tarantula 8K mapping
  in this iteration; matching is by hardware identity and exact keyboard report.

## Approaches considered

1. **Marker on press + post-match clip cut from the existing full recording
   (chosen).** Zero extra work during gameplay; the full match is already the
   source of truth; lookback is adjustable after the fact while the source
   exists. Costs a small post-match ffmpeg job.
2. **Always-on rolling 15–60 s replay buffer / segmented recorder.** Produces
   an instant clip on press, but duplicates encoding/disk work, adds a second
   pipeline to keep reliable, and can drop frames during play. Rejected because
   the user only needs clips after the match.
3. **Button detection alternatives**:
   - Reading the HID vendor `0x12` report or XInput interface concurrently —
     proved unavailable/conflicting on this Mac (vendor report silent; XInput
     claimed by game).
   - Global read-only keyboard event tap for `Ctrl+Shift+F12` — works but is
     global, needs Input Monitoring permission, and sees all keyboards. Rejected
     as primary; direct controller HID is narrower.
   - Deadband remap to keyboard **plus direct HID keyboard-report read in the
     eFootball Net Swift app** (chosen): no new helper binary/daemon, no TCC
     keyboard hook; the app already owns the monitor bridge and can send the
     existing `mark` command.

## Design

### 1. Trigger and marker creation

- Add a small Swift `ClipButtonListener` (new file in `macos/`, added to the
  `macos/install-efootball-net.py` compile list and the app target) using
  `IOHIDManager`:
  - matches VendorID `0x3537`, ProductID `0x103D`;
  - opens the HID device with `kIOHIDOptionsTypeNone` (never seize);
  - registers an input-report callback; on report ID `0x03` checks for F12
    usage (`0x45`) with LCtrl+Shift modifiers (`mods & 0x03 == 0x03`) and no
    other modifier bits;
  - fires once on the transition from combo-not-held to combo-held; resets on
    the all-zero/released report (also handles reports without a key);
  - no firing for key-repeat reports while held.
- On fire, the app sends the existing monitor command
  `{"action": "mark", "label": "Clip", "source": "controller"}` (same path as
  the Kickoff/Felt lag/Finish buttons). The monitor already timestamp-appends,
  persists `summary.json`, and logs `marker` events; it should accept and keep
  a `source` field (`controller` or omitted/`app`). The marker remains
  compatible with history readers, which only require `at` and `label`.
- If the HID open fails (for example Deadband is running and holding the
  interface, or controller absent), the app does not crash or prompt; it logs
  once and exposes a small status text/diagnostic (e.g. in the existing
  Controller/Live section: "Clip button unavailable — close Deadband").
  Re-open attempts happen on device add/remove notifications and on a short
  retry timer (about every 5 seconds while unavailable, stopped once opened)
  plus app activation, because quitting Deadband produces no USB notification.
  Retries are cheap and never poll the game.
- Button setup is documented in `efootball_net/README.md` and `README.md`:
  Deadband → Buttons → T1 → Keyboard → Ctrl + Shift + F12; Deadband must be
  quit during play (it claims the HID interface).

### 2. Post-match clip export

- Add `efootball_net`/GameDesk-private module `clip_export.py` (stdlib-only,
  invokes `/opt/homebrew/bin/ffmpeg` and `ffprobe` like `recording.py`):
  - Expose one idempotent `export_clips_for_job(job_path)` entry point and call
    it from both finalization paths: `local_backend.record_worker` after the
    video is finalized and validated, and `local_backend.recover_recordings`
    before the recovered job is queued. It only acts when `net_session` is set
    and a matching session summary exists with `Clip` markers. Existing output
    files are skipped, so calling it twice is harmless.
  - Time zero of the video: have the Swift capture delegate record the
    wall-clock epoch when `recordingOutputDidStartRecording` fires and include
    it in the `phase: "recording"` event (`started_at`). `local_backend` stores
    it as `state['recording_started_at']` and `raw_job` copies it to the job.
    Clip math uses that epoch, not the earlier pre-probe `state['started']`.
    For older/recovered recordings without the field, fall back to the job
    `created` epoch and log that the alignment is approximate.
  - Reads the session summary at
    `~/Library/Application Support/eFootball Net/sessions/<net_session>/summary.json`
    (never writes it). A marker belongs to this recording when its `at` falls
    inside `[recording_started_at, recording_started_at + duration]`; `duration`
    comes from the video metadata. Markers outside are skipped.
  - For each qualifying `Clip` marker (stable index in session marker order):
    `start = max(0, (marker.at - recording_start) - clip_before_seconds)`;
    `end = min(duration, (marker.at - recording_start) + clip_after_seconds)`;
    skip if `end <= start`.
  - Cut with ffmpeg accurate seek and re-encode for frame-accurate bounds
    (`-ss` before `-i` plus `-to`/duration; H.264/AAC, moderate CRF, fast
    preset; audio AAC 160k or copy-compatible remux), writing a temp file on
    the recordings volume and atomically renaming on success. Clips never
    modify the source recording.
  - Output directory `<recordings_directory>/Clips/` created with user-only
    permissions; filename includes `net_session`, marker local time, and
    marker index to stay unique. Existing files are never overwritten; a
    duplicate marker timestamp gets a numeric suffix.
  - Export runs synchronously while the recording lock is still held and
    *before* the job JSON is saved/visible to the upload or merge queues (and
    likewise in the recovery path before a recovered job becomes visible). This
    ordering is the no-race guarantee: merge/upload deletion of the source can
    only happen after the clips already exist; a crash mid-export leaves the
    active state on disk so recovery re-runs the idempotent export before the
    job is queued. A clip failure is logged and recorded on the job
    (`clip_export`) but does not fail the recording or block uploads/merge.
    Missing ffmpeg or missing markers produce no error.
  - Send one macOS notification (`recording.notify`) on success: number of
    clips and folder, not per clip.
- Keep clip parameters in `recording.config()` defaults (no UI); document how
  to change them in `README.md`. Invalid/negative values fall back to defaults
  or are rejected at config read without breaking recording.

### 3. History / discoverability

- No new playback browser in this iteration. Existing History timeline shows
  the `Clip` markers (already rendered from `summary.json`). Clips live in the
  predictable `Clips/` folder alongside recordings and are named by session and
  time; the success notification names the folder. (A later UI can add "Reveal
  clip" using the same deterministic naming/index.)

## Constraints

- Deadband and eFootball Net cannot both hold the controller HID interface:
  the documented workflow closes Deadband while playing. The listener must
  fail soft if the interface is busy. eFootball itself was verified to leave
  interface 1 HID readable while it holds interface 0.
- The game runs under Wine/Crossplay via Bridgeplay; the listener must not
  touch interface 0 or claim the controller.
- Recordings live on `/Volumes/External/GameDesk`; `recordings_directory()`
  validation stays in force; clips must use the same validated recordings root
  and never fall back to internal disk.
- Swift app must keep compiling with the existing `swiftc` installer command;
  no new third-party dependency. Python tests use unittest and stdlib only.
- Marker wall-clock times and recording ISO timestamps must be compared using
  timezone-aware epochs, not naive local time arithmetic.

## Verification

- Swift: parse/compile through `macos/install-efootball-net.py`; unit-test
  report decoding/debounce with fake `[UInt8]` reports (press, held repeat,
  release, wrong modifiers, other keys) if a Swift test seam is practical.
- Python tests for `clip_export`:
  - marker inside recording → correct ffmpeg arguments/window clamping with
    fake runner;
  - marker before/after recording, non-`Clip` markers, missing session,
    non-local or no `net_session` → skipped;
  - duplicate timestamps/unique names, temp rename/atomic failure, config
    defaults and invalid config values;
  - `local_backend.record_worker` invokes export only after finalization and
    before queueing, keeps recording successful when export fails;
  - `recover_recordings` shares the same idempotent export call; a second call
    creates no duplicate clips;
  - recording-start alignment uses `recording_started_at` when present and
    falls back to `created` for older jobs;
  - monitor `mark` accepts/stores `source` while preserving existing markers
    and 500-marker cap.
- Existing `tests/test_recording.py`, `tests/test_session_upload.py`,
  `tests/test_efootball_net.py`, `tests/test_network_recording.py` pass.
- Live check on this Mac (controller connected, Deadband quit): press T1 during
  a test recording/session, verify one `Clip` marker appears and the exported
  clip has the expected 60 s pre-roll / 10 s post-roll and audio/video.

## Open items for the builder

- Choose exact ffmpeg encoder settings for fast, accurate clips after measuring
  one 70 s cut; keep the source untouched.
- Confirm whether the native app should surface the listener's unavailable
  status only in the Controller tab or also in the header status; keep text
  English and non-blocking.
- Pick the final Swift test seam if extracting pure report-decoding helpers is
  simpler than testing through the HID callback.
