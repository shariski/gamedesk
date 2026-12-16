# Merge Delete Originals + Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Delete member recordings as soon as their merged video passes local verification, and allow merge builds to pipeline with uploads/YouTube processing up to a configurable in-flight limit (default 3).

**Architecture:** Strengthen local merge verification with a packet scan, have `merge_worker` call the existing SHA-checked `delete_members` immediately after a successful build, and separate merge-build blocking from post-build in-flight slots in `recording.py`. YouTube uploads remain serialized by `upload-worker.lock`.

**Tech Stack:** Python stdlib (`unittest`, `subprocess`, `fcntl`, `threading`), ffmpeg/ffprobe, existing GameDesk queue manifests.

**Spec:** `docs/superpowers/specs/2026-12-16-merge-delete-originals-pipeline-design.md`

## Global Constraints

- `merge_inflight_limit` config default `3`, clamped to `1..8`.
- Originals are deleted only after merged output exists, passes local verification, and merge/member manifests are persisted.
- Member deletion must keep checking path inside recordings directory, exact size, and SHA-256; changed files are kept and reported.
- Merged file is deleted only after YouTube verification as before.
- Merge failure, verification failure, or low disk must never delete originals.
- Upload network transfer stays serialized by `upload-worker.lock`; waiting for that lock must not consume the upload timeout.

## Review Focus

- Crash after successful merge but before `delete_members`: originals remain; later upload verification cleanup must still delete them.
- Member file modified after merge but before cleanup: cleanup must keep that file and record an error, without blocking others.
- Packet scan failure after a valid-looking ffprobe result: merge must fail (or use fallback) and keep originals.
- Multiple watchers/sessions due while 2 jobs are processing: merge must start one new build at limit 3, but stop at limit and when a build is already `merging`.
- Waiting uploader behind a long upload: must not exit silently due to `max_wait` expiring while waiting for the upload lock.

---

### Task 1: Strengthen local merge verification

**Files:**
- Modify: `recording_merge.py` (`verify_merged`, `build`, add `scan_command`, `scan_merged`)
- Test: `tests/test_recording_merge.py` (`BuildTests`)

**Interfaces:**
- Consumes: existing `FFMPEG`, `verify_merged(path, expected_seconds, inspect)`, `BuildTests.DummyRunner`.
- Produces: `scan_command(path: Path) -> list[str]`; `scan_merged(path: Path, runner=subprocess.run) -> bool`; `verify_merged(path, expected_seconds, inspect, scan=None) -> bool`; `build(..., scan=None)` uses `scan_merged` when `scan is None`.

- [ ] **Step 1: Write failing tests**

In `BuildTests`, add a `self.scan = lambda path: True` helper and pass `scan=self.scan` to existing `build(...)` calls. Add:
```python
def test_scan_command_checks_all_packets_without_reencode(self):
    cmd = recording_merge.scan_command(Path('/tmp/merged.mp4'))
    self.assertEqual(cmd[0], recording_merge.FFMPEG)
    self.assertIn('copy', cmd)
    self.assertEqual(cmd[-2:], ['null', '-'])
    self.assertIn('/tmp/merged.mp4', cmd)

def test_build_rejects_failed_packet_scan_and_keeps_originals(self):
    with self.assertRaises(ValueError):
        recording_merge.build(self.merge, queue=self.queue, runner=self.runner,
                              inspect=self.inspect, scan=lambda path: False,
                              free_bytes=50 * 1024**3)
    for member in self.members:
        data = json.loads(member.read_text())
        self.assertEqual(data['phase'], 'queued')
        self.assertTrue(Path(data['file']).exists())
```
- [ ] **Step 2: Run failing tests**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: FAIL with missing `scan_command`/unexpected `scan` argument.

- [ ] **Step 3: Implement verification**

Add `scan_command(path)` returning `[FFMPEG, '-hide_banner', '-loglevel', 'error', '-i', str(path), '-map', '0', '-c', 'copy', '-f', 'null', '-']`.
Add `scan_merged(path, runner=subprocess.run)` that runs that command with `capture_output=True` and returns `returncode == 0` (False on OSError).
Extend `verify_merged(path, expected_seconds, inspect, scan=None)`: after existing stream/duration checks, if `scan is not None and not scan(path): return False`.
In `build(..., scan=None)`, default `scan = scan or scan_merged` and pass it into both `verify_merged` calls. Keep fallback re-encode behavior unchanged.

- [ ] **Step 4: Run tests**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add recording_merge.py tests/test_recording_merge.py  # repo may have no git; skip if unavailable
git commit -m "feat: verify merged recordings with packet scan"
```

### Task 2: Delete originals after successful merge

**Files:**
- Modify: `recording.py` (`merge_worker`)
- Test: `tests/test_recording_merge.py` (`DeletionTests` / new `MergeWorkerTests`)

**Interfaces:**
- Consumes: `recording_merge.build(manifest, queue, runner, free_bytes, scan)`, `recording_merge.delete_members(job, queue, directory, checkpoint)`, `recording.start_session_upload(id)`.
- Produces: `merge_worker` calls `delete_members` right after `build` succeeds and before `start_session_upload`.

- [ ] **Step 1: Write failing tests**

Add tests:
```python
def test_merge_worker_deletes_originals_after_successful_build(self):
    # build fake writes merged file, saves merge manifest phase queued, marks member merged
    # merge_worker(merge_id) == 0
    # member file and raw file are gone; merged file exists; start_session_upload called with merge_id

def test_merge_worker_keeps_originals_when_build_fails(self):
    # build raises ValueError; merge_worker returns 1
    # member file and raw file still exist; start_session_upload not called
```
Use temporary directories and `patch.object(recording, 'QUEUE', ...)`, `config`, `recordings_directory`, and `recording_merge.build`.

- [ ] **Step 2: Run failing tests**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: new merge_worker tests FAIL because originals remain after success.

- [ ] **Step 3: Implement**

In `merge_worker`, capture `manifest = recording_merge.build(...)`, then call
`recording_merge.delete_members(manifest, queue=QUEUE, directory=recordings_directory(cfg))`
(guard deletion errors so upload still starts: catch `(OSError, RuntimeError, ValueError, YouTubeError)` and print a warning), then `start_session_upload(merge_id)`.
Keep the existing upload-verification `delete_members` call in `upload_one` idempotent.
Add regression test that upload verification still works when originals were already deleted and member manifests already have `local_deleted: true`.

- [ ] **Step 4: Run tests**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v` and `... -p 'test_session_upload.py'`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add recording.py tests/test_recording_merge.py
git commit -m "feat: free merge originals once merged video is verified"
```

### Task 3: Pipeline merge builds with configurable in-flight limit 3

**Files:**
- Modify: `recording.py` (`MERGE_BUSY_PHASES`/`MERGE_IN_FLIGHT_PHASES` constants, add `merge_inflight_limit(cfg)`, `merge_due`, `merge_watch`, `merge_status`)
- Test: `tests/test_recording_merge.py` (`ScheduleTests`, `MergeWatchTests`, `StatusTests`)

**Interfaces:**
- Consumes: config key `merge_inflight_limit` (default 3), existing merge job phases.
- Produces: `merge_inflight_limit(cfg=None) -> int`; `MERGE_BUILD_PHASES = ('merging',)`; `MERGE_IN_FLIGHT_PHASES = ('queued', 'uploading', 'waiting_auth', 'waiting_upload_limit', 'retry', 'processing', 'waiting_channel_verification')`.

- [ ] **Step 1: Write failing tests**

Add tests:
```python
def test_merge_due_pipelines_next_build_while_previous_upload_or_processing_runs(self):
    # due session + existing merge job phase uploading and another processing
    # merge_due(now) starts a new merge (2 < default limit 3)

def test_merge_due_stops_at_inflight_limit_and_respects_config(self):
    # existing processing/uploading jobs count >= limit -> []
    # with {'merge_inflight_limit': 1} and one processing job -> []

def test_merge_due_waits_for_active_or_backoff_merging_job(self):
    # merging job with future retry_at blocks planning another merge

def test_watcher_is_not_blocked_by_uploading_or_processing_job(self):
    # due session group + existing uploading merge job -> merge_due still called

def test_status_reports_blocked_only_for_build_or_full_inflight_slots(self):
    # uploading + processing (2 of 3) -> blocked is None
    # merging job -> blocked 'video lain sedang digabung'
    # 3 in-flight -> blocked 'slot in-flight penuh'
```
Update existing StatusTests expected blocked text/behavior.

- [ ] **Step 2: Run failing tests**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: new/newly adjusted tests FAIL against current serial behavior.

- [ ] **Step 3: Implement pipeline**

Define `MERGE_IN_FLIGHT_LIMIT = 3`, `MERGE_IN_FLIGHT_MAX = 8`,
`merge_inflight_limit(cfg=None)` reading `merge_inflight_limit` (default 3, int-cast,
clamp 1..8; invalid fallback 3).
`merge_due`: still start/resume any due `merging` job first; block only if any
merge job is `merging` (including backoff); otherwise count jobs in
`MERGE_IN_FLIGHT_PHASES` against `merge_inflight_limit(cfg)` and plan if below.
`merge_watch`: busy only when some merge job phase is `merging`.
`merge_status`: blocked when capture active, a merge job is `merging`, or
in-flight count >= limit (messages: `video lain sedang digabung`, `slot in-flight penuh`).
Preserve `recording_merge.plan` one-start-break behavior.

- [ ] **Step 4: Run tests**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add recording.py tests/test_recording_merge.py
git commit -m "feat: pipeline merge builds with in-flight limit 3"
```

### Task 4: Don't expire uploader while waiting for upload lock

**Files:**
- Modify: `recording.py` (`upload_path`)
- Test: `tests/test_recording_merge.py` (`UploadLockTests`)

**Interfaces:**
- Consumes: `upload-worker.lock`, `upload_path(path, max_wait=3600, run=None)`.
- Produces: lock-wait time extends the deadline so queued uploaders survive a long upload.

- [ ] **Step 1: Write failing test**

In `UploadLockTests`, add a test that holds `upload-worker.lock` for longer than
`upload_path(max_wait=0.6)`, releases it, and expects patched `upload_one` to run.
Use an event + job updated to `uploaded` in the stub to finish cleanly.

- [ ] **Step 2: Run failing test**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: worker exits before `upload_one` is called.

- [ ] **Step 3: Implement**

In the `except BlockingIOError` branch of `upload_path`, measure the wait and
add it to `deadline` (or wait without consuming timeout), then retry. Keep existing
processing poll behavior that releases the lock.

- [ ] **Step 4: Run tests**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add recording.py tests/test_recording_merge.py
git commit -m "fix: keep queued uploaders alive while waiting for upload lock"
```

### Task 5: Update docs and run full relevant suite

**Files:**
- Modify: `docs/superpowers/specs/2026-12-12-youtube-session-merge-design.md` (superseded safety/capacity/flow notes)
- Modify: `docs/superpowers/specs/2026-12-16-merge-delete-originals-pipeline-design.md` (status: implemented if desired)

- [ ] **Step 1: Update old spec**

Replace goals/capacity/flow/deletion statements that say originals are never
deleted before YouTube verification and that the pipeline is strictly serial with
a pointer to the new 2026-12-16 design (`delete originals after verified merge`,
`merge_inflight_limit` default 3, pipeline allowed).

- [ ] **Step 2: Run full relevant tests**

Run:
```bash
python3 -m unittest discover -s tests -p 'test_recording_merge.py'
python3 -m unittest discover -s tests -p 'test_session_upload.py'
python3 -m unittest discover -s tests -p 'test_recording.py'
python3 -m unittest discover -s tests -p 'test_sunshine_backend.py'
```
Expected: all pass.

- [ ] **Step 3: Commit**

```bash
git add docs/superpowers/specs/2026-12-12-youtube-session-merge-design.md docs/superpowers/specs/2026-12-16-merge-delete-originals-pipeline-design.md
git commit -m "docs: update merge design for local deletion and pipeline"
```
