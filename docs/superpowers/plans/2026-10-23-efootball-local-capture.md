# Local eFootball Recording on Mac — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record eFootball matches running on the Mac via Bridgeplay, detect the intro/Full Time, and upload the result to YouTube Unlisted.

**Architecture:** The new `local` backend uses ScreenCaptureKit for the game window observer and recorder. The existing detection pipeline, normalization, upload queue, and YouTube verification are reused. The `sunshine` backend remains as a historical fallback.

**Tech Stack:** Python 3.14, macOS 27, ScreenCaptureKit, AVFoundation, Swift 6.4, FFmpeg/ffprobe, `unittest`.

## Global Constraints

- Repo `/Users/shariski/Work/gamedesk` is not yet a git repo. Each task ends with tests + checkpoint, not a commit.
- Do not modify `match_patterns.json` in this iteration.
- Game window: bundle `com.notproton.launcher.1665460`, owner `eFootball™`, process `eFootball.exe`; select the largest-area window, not the 500×500 overlay.
- Recording: 1920×1080 @60 H.264 + 48 kHz stereo audio, without microphone.
- Export: 1920×1080 @60 H.264 High 12 Mbps + AAC.
- `recording_suspended_reason` is only cleared by `record local approve` after the pilot upload is verified.
- All tests are run from `/Users/shariski/Work/gamedesk` with `python3 -m unittest discover -s tests -v`.

---

### Task 1: Generalize the Swift capture app + probe

**Files:**
- Modify: `macos/moonlight-record.swift`
- Modify: `macos/moonlight-observe.swift`
- Test: live build + `--list-all` / `--probe`

**Interfaces:**
- Produces CLI modes: `--list-all`, `--probe --window-bundle ID --window-owner NAME`, `--record OUT SECONDS [STOP] --window-bundle ID --window-owner NAME --width W --height H`, `--observe PID --window-bundle ID --window-owner NAME`.
- Legacy: `--record` without a selector still picks Moonlight `GameDesk Lenovo Trial`; `--observe PID` without a selector remains Moonlight mode.

- [ ] **Step 1: Add window selector**

Add the following struct in `moonlight-observe.swift`:

```swift
struct WindowSelector {
    let bundle: String?
    let owner: String?
    let title: String?
    let minWidth: CGFloat
    let minHeight: CGFloat
}
```

The function `selectWindow(_ content: SCShareableContent, selector: WindowSelector) -> SCWindow?`
selects a candidate in the order: matching bundle, matching owner/title, width >= minWidth,
height >= minHeight, then largest area. Candidates with area < 640×360 are rejected.

- [ ] **Step 2: Add `--list-all`**

`--list-all` outputs one line of JSON:

```json
{"windows":[{"id":3419,"owner":"eFootball™","bundle":"com.notproton.launcher.1665460","title":"eFootball™","pid":82731,"width":1920,"height":1080}],"displays":[...]}
```

- [ ] **Step 3: Add 3-second `--probe`**

`--probe` uses the window selector, captures 320×180 @2 fps + audio for 3 seconds,
then outputs:

```json
{"phase":"probe","window_id":3419,"frames":7,"audio_buffers":150,"audio_bytes":1152000,"mean":86,"error":null}
```

- [ ] **Step 4: Generalize the recorder**

`--record` parses the selector/width/height flags. For a non-legacy selector use
`SCContentFilter(desktopIndependentWindow:)`; for legacy, keep
`SCContentFilter(display:including:)` + 16:9 `sourceRect`. Recording stops when the stop
file appears, the parent dies, or the window ID disappears from `CGWindowListCopyWindowInfo(.optionAll)`.

- [ ] **Step 5: Build + probe live**

Run:

```sh
swiftc -swift-version 5 -target arm64-apple-macos15.0 -parse-as-library -O \
  macos/moonlight-record.swift macos/moonlight-observe.swift \
  -o /tmp/GameDeskCaptureProbe \
  -framework ScreenCaptureKit -framework AVFoundation -framework AppKit \
  -framework CoreGraphics -framework CoreMedia -framework CoreVideo
/tmp/GameDeskCaptureProbe --list-all
/tmp/GameDeskCaptureProbe --probe --window-bundle com.notproton.launcher.1665460 --window-owner 'eFootball™'
```

Expected: a 1920×1080 window is found, `frames > 0`, `audio_bytes > 0`, `mean` is not 0/255.

---

### Task 2: Extract capture app + job helpers

**Files:**
- Create: `capture_app.py`
- Modify: `sunshine_backend.py`
- Modify: `recording.py`
- Modify: `tests/test_sunshine_backend.py`

**Interfaces:**
- `capture_app.capture_command(args) -> list[str]`
- `capture_app.capture_bridge(args) -> int`
- `capture_app.build_capture_app() -> None`
- `capture_app.capture_build_receipt() -> dict`
- `recording.digest(path) -> str`
- `recording.raw_job(state) -> dict`
- `recording.normalize_job(job, persist=lambda value: None) -> None`

- [ ] **Step 1: Move generic functions**

Move `capture_command`, `capture_bridge`, `capture_build_receipt`,
`build_capture_app`, `digest` from `sunshine_backend.py` to `capture_app.py`.
`sunshine_backend.py` imports and uses the new module; old behavior does not change.

- [ ] **Step 2: Move job helpers**

Move `raw_job`, `normalize_job`, `digest` to `recording.py`.
`recording.upload_one` calls `recording.normalize_job`, not
`sunshine_backend.normalize_job`.

- [ ] **Step 3: Update tests**

Replace the `sunshine.normalize_job` patch in the encode failure test with
`recording.normalize_job`; replace the `sunshine.CAPTURE_APP`/`CAPTURE_BIN` patches with
`capture_app.*`.

- [ ] **Step 4: Run tests**

Run: `python3 -m unittest tests.test_sunshine_backend -v`
Expected: all pass.

---

### Task 3: `local_backend.py` — discovery, probe, doctor

**Files:**
- Create: `local_backend.py`
- Modify: `recording.py`
- Test: `tests/test_local_backend.py`

**Interfaces:**
- `local_backend.game_pid() -> int | None`
- `local_backend.probe() -> dict` with keys `game_running`, `game_pid`, `window`
- `local_backend.doctor() -> dict` with keys `ok`, `checked_at`, `permission`, `window`, `frames`, `audio_bytes`, `mean`, `error`
- `local_backend.doctor_fresh(max_age=600) -> bool`
- `local_backend.ensure_capture_app() -> None`
- `local_backend.observer_command(game_pid: int) -> list[str]`
- `local_backend.record_worker(session, test=False, seconds=0, automatic=False, resume_of=None)`
- `local_backend.recover_recordings()`
- `local_backend.main(argv)`

- [ ] **Step 1: Write discovery/probe tests**

```python
def test_probe_ignores_launcher_overlay_and_picks_game_window(self):
    output = {'windows': [
        {'id': 3418, 'owner': 'eFootball™', 'bundle': 'com.notproton.launcher.1665460',
         'title': '', 'pid': 82731, 'width': 500, 'height': 500},
        {'id': 3419, 'owner': 'eFootball™', 'bundle': 'com.notproton.launcher.1665460',
         'title': 'eFootball™', 'pid': 82731, 'width': 1920, 'height': 1080}]}
    with patch.object(local_backend, 'game_pid', return_value=82731), \
         patch.object(local_backend, 'capture_bridge', side_effect=self._bridge(output)):
        result = local_backend.probe()
    self.assertTrue(result['game_running'])
    self.assertEqual(result['window']['id'], 3419)
```

- [ ] **Step 2: Implement `game_pid()` and `probe()`**

`game_pid()` uses `/bin/ps -axo pid=,args=` and only accepts processes whose first argument
ends with `eFootball.exe` (not `steam.exe`). `probe()` calls
`capture_app.capture_bridge(['--list-all'])` through a helper that collects JSON lines.
Cache the result for 2 seconds.

- [ ] **Step 3: Write doctor tests**

Mock `capture_bridge` with event `{"phase":"probe","frames":7,"audio_bytes":1152000,
"mean":86,"window_id":3419}`. Assert `ok is True` and the report is written to
`recording.DIRECTORY/'local-doctor.json'`.

- [ ] **Step 4: Implement `doctor()` and `main()`**

`doctor()` calls `capture_app.build_capture_app()` then `--probe` with the selector
from config. `main(['status'|'doctor'|'approve'])` prints JSON. `approve` is implemented
in Task 6. `ensure_capture_app()` becomes the build entry point used by the doctor, watcher,
and worker.

- [ ] **Step 5: Run tests**

Run: `python3 -m unittest tests.test_local_backend -v`
Expected: pass.

---

### Task 4: Local observer + match watcher

**Files:**
- Modify: `match_recording.py`
- Test: `tests/test_match_recording.py`

**Interfaces:**
- `match_recording.worker()` uses `local_backend.observer_command()` when
  `backend=local`, and `local_backend.probe()` for resume/foreground info.
- Observer frame remains `{timestamp_ms, game_pid, gray}`.

- [ ] **Step 1: Write local watcher tests**

Add a test that uses `config={'backend':'local','match_auto':True}`,
`local_backend.probe` returning `{'game_running':True,'game_pid':42,'window':{...}}`,
`local_backend.observer_command` returning `['observer']`, and two frames
(`opponent_intro`, `post_match`). Assert `start_recording` and `stop_recording` are called.

- [ ] **Step 2: Implement routing**

In `worker()`:

```python
if cfg.get('backend') == 'local':
    import local_backend
    info = local_backend.probe()
    if not info.get('game_running') or not info.get('window'):
        raise RuntimeError('Jendela eFootball tidak ditemukan.')
    state['observation_source'] = 'mac_local'
    command = local_backend.observer_command(info['game_pid'])
    game_info = {'game_ready': True, 'game_foreground': True, 'game_pid': info['game_pid']}
elif cfg.get('backend') == 'sunshine':
    import sunshine_backend
    command = sunshine_backend.observer_command()
    state['observation_source'] = 'mac_moonlight'
    game_info = {}
else:
    command = ssh_command(session)
    state['observation_source'] = 'windows_screenshots'
    game_info = {}
```

`game_info` is used for resume; when `backend=local` do not call `broker_state`.
When the pilot finishes, do not call `sunshine_backend.stop_viewer()`.

- [ ] **Step 3: Run tests**

Run: `python3 -m unittest tests.test_match_recording -v`
Expected: all pass, including the old Sunshine tests.

---

### Task 5: Local recorder, recovery, and pilot hold

**Files:**
- Modify: `local_backend.py`
- Modify: `recording.py`
- Test: `tests/test_local_backend.py`

**Interfaces:**
- The resulting job has `backend='local'`, `hold_upload` when `pilot_hold_upload`.
- `recording.upload_one` rejects a `hold_upload` job without deleting the file.

- [ ] **Step 1: Write record_worker tests**

Mock `capture_bridge`/`subprocess.Popen` to emit a `recording` event then
`finished`; mock `recording.inspect_video` to return duration and `nb_frames`.
Assert state becomes `queued`, a queue job is created, and `hold_upload` is true when config
`pilot_hold_upload=True`.

- [ ] **Step 2: Implement `record_worker()`**

Follow the pattern of `sunshine_backend.record_worker()` without a viewer:

```python
raw = directory/(stem+'.capture.mp4')
final = directory/(stem+'.mp4')
limit = seconds or min(2700, int(cfg.get('max_match_minutes',45))*60)
env = dict(os.environ, GAMEDESK_PARENT_PID=str(os.getpid()))
child = subprocess.Popen(capture_app.capture_command([
    '--record', str(raw), str(limit), str(stop_file),
    '--window-bundle', bundle, '--window-owner', owner,
    '--width', str(cfg.get('capture_width',1920)),
    '--height', str(cfg.get('capture_height',1080))]),
    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, env=env)
```

Save state to `recording.STATE` and `recording.DIRECTORY/'local-sessions/<session>.json'`.
After `finished`, inspect the video, `job = recording.raw_job(state)`, add
`hold_upload=True` if config `pilot_hold_upload`, save to `recording.QUEUE`.
Include a disk check every 5 seconds like the Sunshine backend: if free space
is less than `max(1 GB, elapsed*2 MB + 512 MB)`, set `stop_reason='low_storage'` and
stop capture without deleting the file.

- [ ] **Step 3: Implement recovery**

`recover_recordings()` reads `local-sessions/*.json`, checks the worker and
capture processes, closes the child with the stop file, then puts valid files into the queue.
Call it from `recording.queue_service` every 30 seconds for the local backend.

- [ ] **Step 4: Write hold tests**

`recording.upload_one` with a `hold_upload=True` job must return without calling
`Client.upload` and without deleting the file. `recording.release_pilot_holds()` removes the
flag and changes the phase to `queued`.

- [ ] **Step 5: Run tests**

Run: `python3 -m unittest tests.test_local_backend -v`
Expected: pass.

---

### Task 6: Service, CLI, and pilot gate

**Files:**
- Modify: `recording.py`
- Modify: `match_recording.py`
- Modify: `local_backend.py`
- Test: `tests/test_local_backend.py`, `tests/test_match_recording.py`

**Interfaces:**
- `gamedesk record local status|doctor|approve`
- `gamedesk record match enable --pilot`
- `gamedesk record upload` releases the hold before upload.
- `record local approve` only succeeds if there is a pilot job that is `youtube_verified` and
  `pilot_completed_at` is filled.

- [ ] **Step 1: Write local configuration**

Write `~/.config/gamedesk/recording.json` with the following keys (keep the existing
YouTube values):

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

Do not delete the existing `channel_handle`, `expected_channel_id`, `recordings_directory`,
`upload_backend`, `delete_after_upload`, and `recording_suspended_reason`.

- [ ] **Step 2: Backend dispatch**

In `recording.record_worker`:

```python
if cfg.get('backend') == 'local':
    import local_backend
    return local_backend.record_worker(session_id, test, seconds, automatic, resume_of)
if cfg.get('backend') == 'sunshine':
    import sunshine_backend
    return sunshine_backend.record_worker(session_id, test, seconds, automatic, resume_of)
```

In `recording.probe()` dispatch to `local_backend.probe()`.

- [ ] **Step 3: Local service loop**

When `match_auto` and backend local: `info = local_backend.probe()`;
`ready = info['game_running'] and info['window'] and (cfg.get('pilot_one_match') or not
cfg.get('recording_suspended_reason'))`. Do not call `ensure_viewer`. Call
`local_backend.recover_recordings()` every 30 seconds. Skip `hold_upload` jobs in the upload list.

- [ ] **Step 4: Pilot gate**

`match_recording.main(['enable','--pilot'])`:

```python
if cfg.get('recording_suspended_reason') and not (
        args.pilot and cfg.get('backend') == 'local' and local_backend.doctor_fresh()):
    print('Pemicu belum diaktifkan: ' + cfg['recording_suspended_reason'], file=sys.stderr)
    return 1
```

`local_backend.doctor_fresh()` reads `local-doctor.json` and requires `ok` and
`checked_at` < 600 seconds.

- [ ] **Step 5: CLI**

`recording.main` handles `local` before argparse, calling `local_backend.main`.
`record upload` calls `release_pilot_holds()` then `queue_service(once=True)`.
`record play` opens `steam://run/1665460` on the Mac and deletes `recording-suppressed.json`
without SSH or moving monitor input.

- [ ] **Step 6: Approve**

`approve` checks queue jobs with `pilot`/`youtube_verified`; if none, error.
If present, delete `recording_suspended_reason`, set `match_auto=True`,
`pilot_one_match=False`, `pilot_hold_upload=False`, write config.

- [ ] **Step 7: Write gate + service tests**

- Pilot enable without doctor -> return 1, config unchanged.
- Pilot enable with a fresh doctor -> config changes.
- Local service with game running + pilot ignores the suspension and calls
  `match_recording.start_watcher`.
- `upload_one` skips held job.
- `approve` without verified pilot -> error.

- [ ] **Step 8: Run all tests**

Run: `python3 -m unittest discover -s tests -v`
Expected: all pass.

---

### Task 7: Live doctor + 30-second recording

**Files:** none (runtime checkpoint)

- [ ] **Step 1: Build capture app**

Run: `python3 -c 'import local_backend; local_backend.ensure_capture_app()'`
Expected: `GameDesk Capture.app` is built and `codesign --verify` passes.

- [ ] **Step 2: Doctor**

Run: `./gamedesk record local doctor`
Expected: `ok: true`, 1920×1080 window, `frames > 0`, `audio_bytes > 0`.

- [ ] **Step 3: Record 30 seconds**

With the game open, run:

```sh
./gamedesk record start --test --seconds 30
./gamedesk record status
ffprobe -v error -show_streams -show_format ~/Movies/GameDesk/test-*.mp4
```

Expected: H.264 1920×1080 60 fps, AAC audio, duration ±30 seconds, file is playable.
If Screen Recording permission is requested again, approve it in System Settings and then repeat doctor.

---

### Task 8: Pilot match, upload, approve, README

**Files:**
- Modify: `README.md`
- Runtime: config + queue

- [ ] **Step 1: Enable pilot**

With a fresh doctor:

```sh
./gamedesk record match enable --pilot
./gamedesk record match status
```

Expected: watcher `watching`, `pilot_one_match: true`, `pilot_hold_upload: true`.

- [ ] **Step 2: Play one match**

Play until Full Time. After it stops, check:

```sh
./gamedesk record status
./gamedesk record open
```

Expected: file exists, match duration, audio present, job `pilot_hold`/`hold_upload: true`, no
automatic upload.

- [ ] **Step 3: Upload and verify**

```sh
./gamedesk record upload
./gamedesk record status
```

Expected: Unlisted upload to `@sirfalski`, `youtube_verified: true`, local file deleted
after verification.

- [ ] **Step 4: Approve**

```sh
./gamedesk record local approve
./gamedesk record match status
```

Expected: `suspended_reason` is gone, `match_auto: true`.

- [ ] **Step 5: Update README**

Replace the "Status: capture and stream suspended" section with the local Mac flow status:
`local` backend, ScreenCaptureKit, doctor/pilot/approve commands, and a note that
Lenovo/Sunshine is a historical fallback. Do not write performance claims before the pilot
has been passed.

- [ ] **Step 6: Final verification**

Run: `python3 -m unittest discover -s tests -v`
Expected: all pass.
