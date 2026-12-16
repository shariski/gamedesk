# GameDesk: Local eFootball Recording on Mac

Date: 2026-10-23
Status: approved for implementation

## Context

eFootball is now played on the Mac through Bridgeplay (Steam + Wine/CX + GPTK). The old pipeline
used the Lenovo as the game machine, Sunshine for capture, Moonlight for decode,
and then ScreenCaptureKit to record the Moonlight window. That pipeline failed because the Lenovo
was not powerful enough to play the game while capturing/streaming.

A probe on 2026-10-23 proved the local path is viable:

- The game window is detected as `eFootball™`, bundle `com.notproton.launcher.1665460`,
  PID of the Wine process `eFootball.exe`, fullscreen 1920×1080.
- ScreenCaptureKit captures that window: 7 frames in 3 seconds at 320×180,
  not black.
- Audio flows: 150 buffers / 1.15 MB in 3 seconds.
- The splash frame is classified as `other` by the old classifier, as expected.
- The Mac screen was locked during the probe; window capture kept running. Menu interaction
  has not yet been tested and is part of the pilot.

## Goals

1. Run the entire eFootball recording flow on the Mac: match detection, window +
   audio capture, 1080p60 normalization, YouTube Unlisted upload.
2. Remove dependence on Lenovo, SSH, Sunshine, Moonlight, and the Windows agent broker
   for the recording flow.
3. Preserve old behavior: record per match from the second club screen until Full Time,
   also stop when returning to the menu, 45-minute limit.
4. Maintain game FPS: capture must not degrade the playing experience like the
   Lenovo pipeline.
5. Provide a one-match pilot that holds the upload until the result is reviewed.

## Non-goals

- Changing the controller, Bridgeplay, or Steam configuration.
- Replacing the existing channel/YouTube OAuth.
- Removing the Sunshine backend; it remains but is not used.
- External capture card or full-screen capture.

## Architecture

The new `local` backend runs on the Mac and uses ScreenCaptureKit. The `sunshine`
backend remains available as a historical fallback, but the active configuration uses `local`.

New/changed components:

- `capture_app.py` (new): ownership of `GameDesk Capture.app`, build receipt, Swift
  compilation, launch via LaunchServices, command bridge/FIFO, as well as `--list` and
  `--probe` modes (3 seconds of frames + audio). These generic functions are moved from
  `sunshine_backend.py` so `local` has no dependency on `sunshine`.
- `local_backend.py` (new): process/window discovery, `probe()`, `doctor()`,
  `observer_command()`, `record_worker()`, `recover_recordings()`.
- `recording.py`: dispatch `backend=local`, shared job helpers (`raw_job`,
  `normalize_job`, digest) moved here, local service readiness, `record play`
  opens Steam on the Mac, `local` subcommand.
- `match_recording.py`: observation source `mac_local`, foreground from window
  visibility, pilot only disables the watcher.
- `macos/moonlight-record.swift` and `macos/moonlight-observe.swift`: generalized
  into a game window recorder/observer. File names are kept to minimize path
  changes; the build receipt remains computed from file contents. Legacy modes
  (`--observe <game_pid>` and `--record` without a selector) still choose the Moonlight window
  `GameDesk Lenovo Trial` so the `sunshine` backend still works. The local backend uses
  explicit selectors (`--window-bundle ...`), `--list`, and `--probe`.
- `match_patterns.json`: unchanged in this iteration. Template validation becomes the
  pilot gate.

`GameDesk Capture.app` still uses the bundle identifier `local.gamedesk.capture` and
is launched via LaunchServices so the Screen Recording TCC permission belongs to the app, not
Python. A rebuild due to changed sources may request permission approval once more; this
is detected by `doctor`.

## Data flow

1. LaunchAgent `local.gamedesk.recording` runs `recording.py _service`.
2. The service reads `recording.json` with `backend=local`.
3. When `match_auto` is active, the service checks for the presence of the `eFootball.exe` process and
   the game window. If present, the service starts `match_recording.start_watcher()`. The service
   allows the pilot even while `recording_suspended_reason` is still present, as long as
   `pilot_one_match=true` and the doctor is fresh.
4. The watcher runs the ScreenCaptureKit observer on the game window, 320×180 @2 fps,
   grayscale, without audio.
5. `Classifier` uses the old templates. `opponent_intro` starts recording.
6. The recording worker runs the ScreenCaptureKit recorder on the same window,
   1920×1080 @60, H.264, 48 kHz stereo audio, without microphone.
7. `post_match` stops recording after 6 seconds. `home_menu`/`league_menu` for
   1 second also stops it. Backup limit 45 minutes.
8. The final MP4 file is checked, normalized to 1920×1080 @60 H.264 High 12 Mbps + AAC,
   then queued for Unlisted upload.
9. The upload is verified for channel and privacy before the local file is deleted.

Window selection:

- Main candidate: bundle `com.notproton.launcher.1665460` with owner/title containing
  `eFootball`, largest area, and 16:9 content ratio.
- The 500×500 launcher overlay is ignored.
- Windowed and fullscreen are supported. Title bar/letterbox are cropped to 16:9 content;
  if the ratio cannot be determined, recording is rejected with a clear message.
- `desktopIndependentWindow` is used so capture covers only the game window, not the desktop.

## Pilot mode and safety gate

The old `recording_suspended_reason` is retained until the pilot passes.

- `gamedesk record local doctor` runs a 3-second probe: process, window, permissions,
  frames, and audio. The result is written to
  `~/.config/gamedesk/local-doctor.json` with a timestamp.
- `gamedesk record match enable --pilot` is allowed even when
  `recording_suspended_reason` is present, as long as `backend=local` and the doctor succeeded within the last 10 minutes.
  The pilot records one match and then stops automatically.
- The resulting pilot job is marked `hold_upload=true`. The service does not upload it.
- After reviewing the file, `gamedesk record upload` clears the hold and runs the upload
  once; YouTube verification still applies.
- After the upload is verified, `gamedesk record local approve` clears
  `recording_suspended_reason` and enables regular `match_auto`. `approve` refuses
  if there is no pilot job that is `youtube_verified` and whose `pilot_completed_at` is filled.
- If templates do not match during the pilot, the flow stops. Frames at 320×180 and raw
  screenshots are saved in
  `~/Library/Application Support/GameDesk/calibration-local/<timestamp>` to derive a new
  patch; the pilot is not repeated until the classifier passes on menu/intro/post-match frames
  from the Mac.

## Configuration

`~/.config/gamedesk/recording.json`:

```json
{
  "backend": "local",
  "game_window_bundle": "com.notproton.launcher.1665460",
  "game_window_owner": "eFootball™",
  "capture_width": 1920,
  "capture_height": 1080,
  "capture_fps": 60,
  "export_width": 1920,
  "export_height": 1080,
  "export_fps": 60,
  "export_bitrate": "12000k",
  "recording_mode": "per_match",
  "match_auto": false,
  "pilot_one_match": false,
  "pilot_hold_upload": false
}
```

Old values that are no longer relevant (`ssh_host`, `lan_ip`, `transport_codec`) are left in place
so rollback to `sunshine` remains possible, but they are not read by the `local` backend.
`pilot_one_match` and `pilot_hold_upload` are used by the pilot gate.

## CLI changes

New:

- `gamedesk record local status` — backend, process/window, permissions, last doctor,
  service, and held jobs.
- `gamedesk record local doctor` — 3-second probe and JSON report.
- `gamedesk record local approve` — clear the suspension and enable automatic match.

Unchanged:

- `gamedesk record match enable --pilot`
- `gamedesk record match enable`
- `gamedesk record match disable`
- `gamedesk record start`, `stop`, `status`, `open`, `upload`
- `gamedesk record play` now opens `steam://run/1665460` on the Mac; it no longer
  uses SSH or moves monitor input.

## Error handling and recovery

- Window disappears or the game exits during recording: the recorder closes the MP4, the worker checks
  the file, and a valid file enters the queue. The watcher stops. The service starts the watcher again when the
  game is opened.
- No observer frames for 15 seconds: watcher error, an active recording is stopped and
  salvaged.
- Screen Recording permission is lost: `doctor` and capture commands fail with a message that
  names System Settings; no recording hangs.
- App build fails or the signature changes: the build receipt is not updated, and the service does not
  use an unverified binary.
- Disk is below the threshold: the service stops recording and keeps the file; uploads that have not
  completed are retried.
- Worker process dies unexpectedly: `recover_recordings()` checks the active session, closes the
  capture child, and puts valid files into the queue.
- Upload fails/disconnects: the file is kept, and the resumable session is reused.
- Pilot: upload is held; no file deletion occurs before verification.

## Testing

Unit tests:

- Window selection: rejects the 500×500 overlay, picks 1920×1080, rejects odd ratios.
- `probe()`/`doctor()` with mocked capture app output.
- Local `record_worker`: recording event, stop, finalize, queue, `hold_upload`.
- Local session recovery and unreadable files.
- Pilot gate: enable rejected without doctor, allowed with a fresh doctor, approve
  clears the suspension.
- The 59 old tests still pass, including the Sunshine backend.

Live tests:

1. `doctor` + record 30 seconds in the menu: check H.264, AAC, 1920×1080, 60 fps, audio present.
2. One pilot match: check start from the second club screen, stop at Full Time, no stop
   at halftime, game FPS stays at 60 according to the user, file is playable.
3. Review the file, `record upload`, verify channel `@sirfalski`, Unlisted privacy,
   and YouTube processing.
4. `record local approve`, then one regular match to ensure full automation.
5. Test closing the game during recording and while the watcher is idle; ensure clean recovery/stop.

## Success criteria

- No Lenovo/SSH/Sunshine/Moonlight is needed to record.
- Capture and audio come from the eFootball window on the Mac.
- Match detection starts and stops recording at the right moments.
- The game stays at 60 FPS and feels lag-free to the user.
- Unlisted upload is verified before the local file is deleted.
- The pilot holds the upload until manual review is complete.

## Rollout

1. Implement the backend + unit tests.
2. Doctor and record 30 seconds.
3. One-match pilot with upload held.
4. Review, upload, verify.
5. Approve and enable automatic match.
6. Update the README: remove the section stating that capture is suspended, explain the local Mac
   flow, and mark the Lenovo/Sunshine path as a historical fallback.
