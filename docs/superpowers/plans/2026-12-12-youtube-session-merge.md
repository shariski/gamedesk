# YouTube Session Merge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Merge each eFootball Net session's match recordings into one Unlisted YouTube video with per-match chapters, so the channel's daily upload count limit stops blocking the backlog.

**Architecture:** A new pure-logic module `recording_merge.py` groups eligible queue manifests by `net_session` (legacy files by local date), splits groups to fit free disk, builds the file with `ffmpeg -f concat -c copy` plus a re-encode fallback, writes an ordinary upload manifest, and deletes member files only after the merged video is verified. `recording.py` wires CLI, scheduling and deletion; `efootball_net` forwards the session id; the Swift Live monitor gets a button.

**Tech Stack:** Python 3 stdlib, `unittest`, `ffmpeg`/`ffprobe` at `/opt/homebrew/bin` (8.1.1 here), SwiftUI (existing app), YouTube Data API v3 via the existing `youtube_upload.py`.

**Spec:** `docs/superpowers/specs/2026-12-12-youtube-session-merge-design.md`

## Global Constraints

- **No git repository.** Never run `git add`/`git commit`. Each task ends with a checkpoint step: run its tests, run the neighbouring suites, and leave a one-line note in the work log.
- Python stdlib only; no new dependencies. Match the existing style in `recording.py` (plain dicts, module-level helpers, `unittest`).
- New `recording.py`/CLI messages are **Indonesian**, like their neighbours. New Swift UI text, README and doc text are **English** (repo convention).
- Uploads stay `privacyStatus: 'unlisted'`; `verify_video()` remains the only state that authorizes deletion.
- Originals are never deleted before the merged video is verified; every deletion goes through `youtube_upload.delete_verified_recording()` (path inside the resolved recordings directory, size and SHA-256 match).
- Exact values: `NOTE_GRACE_SECONDS = 900`, `IDLE_SECONDS = 3600`, `MAX_MERGE_SECONDS = 39600` (11 h), `MAX_MERGE_BYTES = 200_000_000_000`, `FREE_SPACE_FACTOR = 2.2`, `MIN_FREE_BYTES = 6 * 1024**3`, soft cap default `merge_max_hours = 4`.
- Config keys live in `~/.config/gamedesk/recording.json`: `merge_enabled` (absent means **off**; Task 8 turns it on explicitly after the first merged video is verified — the default flips to on in a later release), `merge_max_hours` (default `4`).
- Session history root: `~/Library/Application Support/eFootball Net/sessions/<id>/summary.json`.
- Run tests with `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v` (no `tests/__init__.py`).

## Review Focus

These are the failure modes most likely to bite in real use; each gets a test in the named task.

1. **Disk fills during a merge** (Task 3/5): ffmpeg exits non-zero with a partial temp file — originals and manifests must survive, nothing verifies, retry later.
2. **Session id present but never closed** (Task 1/5): monitor killed or game left open for hours — the 60-minute idle cutoff must still release the batch instead of holding it forever.
3. **Member file changed or removed after merge, before upload** (Task 7): verification must keep the file, skip only that member, and never delete anything.
4. **Note text that looks like a chapter** (Task 2): a note containing `12:34` or newlines must not corrupt YouTube chapter parsing.
5. **Session spanning midnight / different timezone offsets** (Task 2): titles and chapter clock times must use the session's own local start, formatted in WIB.

---

### Task 1: Grouping core

**Files:**
- Create: `recording_merge.py`
- Test: `tests/test_recording_merge.py`

**Interfaces:**
- Produces: `SESSION_ROOT`, `MEMBER_PHASES`, `NOTE_GRACE_SECONDS`, `IDLE_SECONDS`, `MAX_MERGE_SECONDS`, `MAX_MERGE_BYTES`, `FREE_SPACE_FACTOR`, `MIN_FREE_BYTES`
- Produces: `session_started_at(session_id: str, root: Path = SESSION_ROOT) -> float | None`
- Produces: `session_ended_at(session_id: str, root: Path = SESSION_ROOT) -> float | None`
- Produces: `eligible(job: dict) -> bool`
- Produces: `group_key(job: dict) -> str` (`"session:<id>"` or `"day:YYYY-MM-DD"`)
- Produces: `group_jobs(jobs: list[dict], root: Path = SESSION_ROOT) -> list[dict]` with keys `key`, `members` (sorted by `created`), `started_at`, `ended_at`
- Produces: `due(group: dict, now: float) -> bool`
- Produces: `label(group: dict) -> str` — `"Sesi 11 Des 2026 20:21"` from `started_at` in Asia/Jakarta, `"09 Des 2026"` for legacy date groups

- [ ] **Step 1: Write the failing tests**

```python
class GroupingTests(unittest.TestCase):
    def test_eligible_skips_uploaded_pending_merged_and_held(self):
        ok = {'phase': 'waiting_upload_limit', 'created': '2026-12-11T21:00:00+07:00'}
        for job in [dict(ok, phase='uploaded'), dict(ok, phase='pending_merge'),
                    dict(ok, phase='merged'), dict(ok, phase='skipped_invalid'),
                    dict(ok, video_id='abc'), dict(ok, merged_into='x')]:
            self.assertFalse(recording_merge.eligible(job), job)
        self.assertTrue(recording_merge.eligible(ok))

    def test_group_key_prefers_session_and_falls_back_to_date(self):
        self.assertEqual(recording_merge.group_key({'net_session': '20261211-202128-fe86e5'}),
                         'session:20261211-202128-fe86e5')
        self.assertEqual(recording_merge.group_key({'created': '2026-12-11T23:40:00+07:00'}),
                         'day:2026-12-11')

    def test_due_ended_session_waits_for_note_grace(self):
        group = {'ended_at': 1000.0, 'members': [{'created': '2026-12-11T21:00:00+07:00'}]}
        self.assertFalse(recording_merge.due(group, now=1200.0))
        self.assertTrue(recording_merge.due(group, now=1000.0 + 901))

    def test_due_open_session_releases_after_idle_hour(self):
        group = {'ended_at': None, 'members': [{'created': '2026-12-11T21:00:00+07:00'}]}
        finished = datetime.fromisoformat(group['members'][0]['created']).timestamp()
        self.assertFalse(recording_merge.due(group, now=finished + 3599))
        self.assertTrue(recording_merge.due(group, now=finished + 3601))

    def test_group_jobs_reads_session_summary_and_orders_members(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        folder = Path(root) / '20261211-202128-fe86e5'
        folder.mkdir()
        (folder / 'summary.json').write_text(json.dumps(
            {'started_at': 1000.0, 'ended_at': 2000.0, 'activities': []}))
        jobs = [{'net_session': '20261211-202128-fe86e5', 'phase': 'queued',
                 'created': '2026-12-11T21:30:00+07:00'},
                {'net_session': '20261211-202128-fe86e5', 'phase': 'queued',
                 'created': '2026-12-11T20:00:00+07:00'}]
        [group] = recording_merge.group_jobs(jobs, root=Path(root))
        self.assertEqual([job['created'] for job in group['members']],
                         ['2026-12-11T20:00:00+07:00', '2026-12-11T21:30:00+07:00'])
        self.assertEqual((group['started_at'], group['ended_at']), (1000.0, 2000.0))
        self.assertEqual(recording_merge.label({'key': 'session:x', 'started_at': 1797007200.0,
                                                'members': []}), 'Sesi 11 Des 2026 23:40')
        legacy = {'key': 'day:2026-12-09', 'members': [{'created': '2026-12-09T23:50:00+07:00'}]}
        self.assertEqual(recording_merge.label(legacy), '09 Des 2026')
```

- [ ] **Step 2: Run and watch it fail**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'recording_merge'`.

- [ ] **Step 3: Implement `recording_merge.py`**

Reads session summaries with `json`/`Path`, tolerant of missing files (`None`). `eligible` requires `phase in MEMBER_PHASES`, no `video_id`, no `merged_into`, no `hold_upload`. `group_jobs` filters with `eligible`, buckets by `group_key`, sorts members by `fromisoformat(created).timestamp()` (fall back to `-inf`), and for session keys fills `started_at`/`ended_at` from the summary. `due` = newest member finished at least `NOTE_GRACE_SECONDS` ago **and** (`ended_at` is set, or newest member is older than `IDLE_SECONDS`). `label` formats with `datetime.fromtimestamp(started_at, tz=ZoneInfo('Asia/Jakarta'))` as `%d %b %Y %H:%M` (month abbreviations are the English ones used by the existing titles), or `%d %b %Y` from the newest member for `day:` keys.

- [ ] **Step 4: Run and watch it pass**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Checkpoint**

Run the same command plus `python3 -m unittest discover -s tests -p 'test_recording.py'`. Note the result in the work log. No commit.

---

### Task 2: Chapters, titles and disk-aware parts

**Files:**
- Modify: `recording_merge.py`
- Test: `tests/test_recording_merge.py`

**Interfaces:**
- Produces: `split_parts(members: list[dict], *, free_bytes: int, max_seconds_soft: float) -> list[list[dict]]` (raises `ValueError` when a single member exceeds `MAX_MERGE_SECONDS`/`MAX_MERGE_BYTES`, or when the budget cannot hold even one member)
- Produces: `chapter_lines(members: list[dict]) -> list[str]`
- Produces: `description(label: str, members: list[dict]) -> str`
- Produces: `title(label: str, count: int, part: int, parts: int) -> str`
- Consumes: Task 1 constants

- [ ] **Step 1: Write the failing tests**

```python
class ChapterTests(unittest.TestCase):
    def test_offsets_are_cumulative_and_reach_over_an_hour(self):
        members = [{'duration': 1097.0, 'note': 'vs Budi 2-1'},
                   {'duration': 1013.0, 'note': 'vs Andi 1-3'}]
        self.assertEqual(recording_merge.chapter_lines(members),
                         ['00:00 vs Budi 2-1', '18:17 vs Andi 1-3'])

    def test_missing_note_falls_back_to_clock_time(self):
        members = [{'duration': 60.0, 'created': '2026-12-11T21:08:00+07:00'}]
        self.assertEqual(recording_merge.chapter_lines(members), ['00:54 Match 1 · 21:08'])

    def test_note_with_timestamp_or_newline_cannot_break_chapters(self):
        members = [{'duration': 60.0, 'note': '12:34\n00:00 vs X 1-0'}]
        self.assertEqual(recording_merge.chapter_lines(members), ['00:54 12:34 00:00 vs X 1-0'])

    def test_description_omits_chapter_block_below_three_members(self):
        members = [{'duration': 60.0, 'note': 'vs A 1-0'}, {'duration': 60.0, 'note': 'vs B 0-2'}]
        text = recording_merge.description('Sesi 11 Des 2026 20:21', members)
        self.assertIn('vs A 1-0', text)
        self.assertNotIn('\n00:00', text)

    def test_parts_respect_free_space_and_the_soft_cap(self):
        members = [{'duration': 3600.0, 'size': 4_500_000_000} for _ in range(4)]
        parts = recording_merge.split_parts(members, free_bytes=13 * 1024**3, max_seconds_soft=7200)
        self.assertEqual([len(part) for part in parts], [2, 2])
        with self.assertRaises(ValueError):
            recording_merge.split_parts(members, free_bytes=2 * 1024**3, max_seconds_soft=7200)

    def test_title_marks_parts_only_when_split(self):
        self.assertEqual(recording_merge.title('Sesi 11 Des 2026 20:21', 11, 1, 1),
                         'eFootball — Sesi 11 Des 2026 20:21 · 11 match')
        self.assertEqual(recording_merge.title('Sesi 11 Des 2026 20:21', 6, 2, 2),
                         'eFootball — Sesi 11 Des 2026 20:21 (2/2) · 6 match')
```

- [ ] **Step 2: Run and watch it fail**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: FAIL — `AttributeError: module 'recording_merge' has no attribute 'chapter_lines'`.

- [ ] **Step 3: Implement the helpers**

`split_parts` walks members in order, adding while `sum(seconds) <= max_seconds_soft` **and** `sum(size) * FREE_SPACE_FACTOR <= free_bytes`, respecting `MAX_MERGE_SECONDS`/`MAX_MERGE_BYTES` as hard rejects. `chapter_lines` formats `MM:SS` (or `H:MM:SS` past an hour) with `int(duration)` truncated, sanitizes notes with `' '.join(note.split())`, and numbers fallbacks `Match {n} · {created:%H:%M}`. `description` is the fixed header `Rekaman eFootball untuk evaluasi permainan pribadi. GameDesk.` + `label` + chapters (only when `len(members) >= 3`), otherwise plain per-match lines.

- [ ] **Step 4: Run and watch it pass**

Expected: PASS (11 tests in the file).

- [ ] **Step 5: Checkpoint**

Run the file's tests plus `test_gamedesk.py`. Note the result.

---

### Task 3: Build the merged file

**Files:**
- Modify: `recording_merge.py`
- Modify: `youtube_upload.py` (`Client.upload`, description source)
- Test: `tests/test_recording_merge.py`

**Interfaces:**
- Produces: `concat_list_text(paths: list[Path]) -> str`
- Produces: `concat_command(list_file: Path, output: Path) -> list[str]`
- Produces: `fallback_command(list_file: Path, output: Path) -> list[str]`
- Produces: `verify_merged(path: Path, expected_seconds: float, inspect) -> bool`
- Produces: `build(job: dict, *, queue: Path, sessions_root: Path = SESSION_ROOT, runner=subprocess.run, inspect=None, free_bytes: int | None = None) -> dict`
- `build` returns the written merge manifest (phase `queued`), with `kind: "merge"`, `file`, `size`, `sha256`, `duration`, `title`, `description`, `members`, `session`/`day`, `part`, `privacy: "unlisted"`, `auto_upload: True`, `delete_after_upload: True`, `created`.

- [ ] **Step 1: Write the failing tests**

```python
class BuildTests(unittest.TestCase):
    # Fixture: temp root; two member manifests in self.queue with `file`, `size`,
    # `sha256` and 1097.0/1013.0 second durations; self.merge is the merge manifest
    # (members list, session, part 1, output under self.root); self.runner writes
    # the output bytes; self.inspect returns two streams and the summed duration.
    def test_concat_list_escapes_quotes(self):
        self.assertEqual(recording_merge.concat_list_text([Path("/a/it's.mp4")]),
                         "file '/a/it'\\''s.mp4'\n")

    def test_concat_copy_command_and_fallback_differ_only_in_codec_flags(self):
        copy = recording_merge.concat_command(Path('/tmp/list'), Path('/tmp/out.part'))
        fallback = recording_merge.fallback_command(Path('/tmp/list'), Path('/tmp/out.part'))
        self.assertIn('-c', copy)
        self.assertEqual(copy[copy.index('-c') + 1], 'copy')
        self.assertIn('h264_videotoolbox', fallback)
        self.assertIn('-fps_mode', fallback)

    def test_verify_uses_half_second_or_point_two_percent_tolerance(self):
        metadata = {'streams': [{'codec_type': 'video', 'codec_name': 'h264'},
                                {'codec_type': 'audio', 'codec_name': 'aac'}],
                    'format': {'duration': '100.4'}}
        self.assertTrue(recording_merge.verify_merged(Path('/x'), 100.0, lambda path: metadata))
        metadata['format']['duration'] = '101.0'
        self.assertFalse(recording_merge.verify_merged(Path('/x'), 100.0, lambda path: metadata))

    def test_build_marks_members_and_writes_manifest(self):
        # members, fake runner (writes output bytes), fake inspect
        job = recording_merge.build(merge, queue=self.queue, runner=self.runner,
                                    inspect=self.inspect, free_bytes=50 * 1024**3)
        self.assertEqual(job['kind'], 'merge')
        self.assertEqual(job['phase'], 'queued')
        self.assertEqual(job['duration'], 2094.0)
        self.assertIn('00:00 vs Budi 2-1', job['description'])
        for member in self.members:
            self.assertEqual(json.loads(member.read_text())['phase'], 'merged')
            self.assertEqual(json.loads(member.read_text())['merged_into'], merge['id'])

    def test_disk_failure_keeps_members_untouched_and_removes_temp(self):
        self.runner.side_effect = subprocess.CalledProcessError(1, ['ffmpeg'])
        with self.assertRaises(subprocess.CalledProcessError):
            recording_merge.build(merge, queue=self.queue, runner=self.runner,
                                  inspect=self.inspect, free_bytes=50 * 1024**3)
        for member in self.members:
            self.assertEqual(json.loads(member.read_text())['phase'], 'queued')
        self.assertEqual(list(self.root.glob('*.part')), [])
```

Add one test asserting `Client.upload` sends `manifest['description']`: patch `Client.request` to capture the resumable POST body and assert the description equals the manifest's, and that a manifest without `description` still gets the existing default.

- [ ] **Step 2: Run and watch it fail**

Run: `python3 -m unittest discover -s tests -p 'test_recording_merge.py' -v`
Expected: FAIL — `AttributeError: module 'recording_merge' has no attribute 'concat_list_text'`.

- [ ] **Step 3: Implement**

`concat_command` = `[FFMPEG, '-hide_banner', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', str(list_file), '-c', 'copy', '-movflags', '+faststart', '-n', str(output)]` with `FFMPEG = '/opt/homebrew/bin/ffmpeg'`. `fallback_command` replaces the copy segment with `-c:v h264_videotoolbox -b:v 8M -pix_fmt yuv420p -fps_mode cfr -r 60 -c:a aac -b:a 160k`. `build` writes the concat list to a temp dir, normalizes members with `normalize_pending` first (lazy `import sunshine_backend`), runs ffmpeg into `<final>.<uuid>.part`, verifies, retries once with the fallback, `fsync`s, hashes, renames atomically, writes the manifest, then marks members `merged`/`merged_into`. It raises `ValueError` on guard violations and lets `subprocess.CalledProcessError` propagate after removing the temp file.

- [ ] **Step 4: Run and watch it pass**

Expected: PASS (16 tests in the file).

- [ ] **Step 5: Checkpoint**

Run the file's tests plus `python3 -m unittest discover -s tests -p 'test_session_upload.py'` (description change). Note the result.

---

### Task 4: Notes and keeping members out of the uploader

**Files:**
- Modify: `recording.py` (`main` parser and dispatch, `pending_session_upload`, `ready_uploads`)
- Test: `tests/test_recording_merge.py`

**Interfaces:**
- Produces: `recording.note_recording(session_id: str, note: str) -> dict` and CLI `gamedesk record note <id|--last> "<text>"`
- Changes: `pending_session_upload(job)` returns `False` for `phase in ('pending_merge', 'merged')`
- Changes: `ready_uploads(...)` skips the same phases and orders `kind == 'merge'` jobs by their `session_started_at` ascending ahead of other jobs

- [ ] **Step 1: Write the failing tests**

```python
class NoteTests(UploadFixture):
    def test_note_is_saved_trimmed_and_limited(self):
        recording.main(['note', self.session, '  vs Budi 2-1  '])
        self.assertEqual(json.loads(self.path.read_text())['note'], 'vs Budi 2-1')
        with self.assertRaises(ValueError):
            recording.main(['note', self.session, 'a' * 61])
        with self.assertRaises(ValueError):
            recording.main(['note', self.session, 'vs A\n00:00'])

    def test_note_refused_after_member_is_merged(self):
        self.write({'id': self.session, 'phase': 'merged', 'merged_into': 'b' * 32})
        with self.assertRaises(RuntimeError):
            recording.main(['note', self.session, 'vs A 1-0'])

    def test_members_are_not_pending_uploads_and_not_scheduled(self):
        for phase in ('pending_merge', 'merged'):
            self.write({'id': self.session, 'phase': phase})
            self.assertFalse(recording.pending_session_upload(recording.read_json(self.path)))
        queued = self.queue / ('b' * 32 + '.json')
        recording.save_json(queued, {'id': 'b' * 32, 'phase': 'queued', 'created': '2026-12-11T21:00:00+07:00'})
        merge = self.queue / ('c' * 32 + '.json')
        recording.save_json(merge, {'id': 'c' * 32, 'kind': 'merge', 'phase': 'queued',
                                    'session_started_at': 1000.0, 'created': '2026-12-10T21:00:00+07:00'})
        with patch.object(recording, 'config', return_value={}):
            paths, _ = recording.ready_uploads()
        self.assertEqual([path.name for path in paths], ['c' * 32 + '.json', 'b' * 32 + '.json'])
```

- [ ] **Step 2: Run and watch it fail**

Expected: FAIL — `KeyError`/`ValueError` from the missing `note` subcommand.

- [ ] **Step 3: Implement**

Add `note` to the `record` subparsers: positional `session_id` (optional) and `--last`; accept the text as the remaining argument. `note_recording` validates 1–60 characters, no newlines, refuses `phase == 'merged'`, writes via `save_json`. `--last` picks the newest manifest with a `recording_id` state match (`read_json(STATE)`), falling back to the newest `queued`/`pending_merge` manifest. Update `pending_session_upload` and `ready_uploads` as specified; use `session_started_at` in the sort key.

- [ ] **Step 4: Run and watch it pass**

Expected: PASS (19 tests in the file).

- [ ] **Step 5: Checkpoint**

Run the file's tests plus `test_recording.py` and `test_session_upload.py`.

---

### Task 5: Scheduler and `record merge`

**Files:**
- Modify: `recording_merge.py`, `recording.py` (`queue_service`, CLI, `_merge` worker)
- Test: `tests/test_recording_merge.py`

**Interfaces:**
- Produces: `recording_merge.plan(jobs: list[dict], *, now: float, free_bytes: int, max_seconds_soft: float, root=SESSION_ROOT) -> list[dict]`
  — one merge manifest dict per part, phase `merging`, id `uuid4().hex`, unique `file` name `efootball-merge-YYYYMMDD-N.mp4`, `parts` count, `part` index
- Produces: `recording.start_merge(merge_id: str) -> int | None` (child `_merge <id>` under `merge-worker.lock`)
- Produces: `recording.merge_due(now=None) -> list[str]` — creates and starts due merges, returns started ids
- Produces: CLI `gamedesk record merge [--session ID | --day YYYY-MM-DD | --all-pending]`
- Consumes: Tasks 1–4

- [ ] **Step 1: Write the failing tests**

```python
class ScheduleTests(UploadFixture):
    def test_oldest_due_session_wins_and_idle_session_is_released(self):
        # three sessions: ended today, ended yesterday, still open and idle 2 h
        started = recording.merge_due(now=time.time())
        self.assertEqual(len(started), 1)
        self.assertEqual(recording.read_json(self.queue / (started[0] + '.json'))['session'], 'oldest')

    def test_single_member_group_is_promoted_instead_of_merged(self):
        recording.merge_due(now=time.time())
        self.assertEqual(recording.read_json(self.queue / ('a' * 32 + '.json'))['phase'], 'queued')
        self.assertFalse(list(self.queue.glob('*merge*')))

    def test_no_merge_while_capture_active(self):
        with patch.object(recording, 'live_state', return_value={'phase': 'recording'}):
            self.assertEqual(recording.merge_due(now=time.time()), [])

    def test_unmergeable_member_is_dropped_but_the_rest_still_merges(self):
        # one member's file is missing from disk
        recording.merge_due(now=time.time())
        self.assertEqual(recording.read_json(self.queue / ('a' * 32 + '.json'))['phase'], 'queued')
        job = recording.read_json(next(self.queue.glob('*merge*.json')))
        self.assertEqual([member['id'] for member in job['members']], ['b' * 32, 'c' * 32])
```

- [ ] **Step 2: Run and watch it fail**

Expected: FAIL — `AttributeError: module 'recording' has no attribute 'merge_due'`.

- [ ] **Step 3: Implement**

`plan` groups `jobs`, keeps due groups (`recording_merge.due`), drops non-mergeable members, promotes single-member groups (caller sets `phase='queued'`), splits with `split_parts`, and labels parts. `start_merge` acquires `merge-worker.lock` non-blocking, refuses while `live_state()['phase'] in ACTIVE_PHASES`, and spawns `[PYTHON, recording.py, '_merge', merge_id]` logging to `LOGS` like `start_session_upload`. `merge_due` reads `QUEUE`, calls `plan` with `shutil.disk_usage(recordings_directory(cfg)).free`, writes manifests, starts at most one merge, and returns ids. `_merge` worker calls `recording_merge.build(...)`, writes the result, then `start_session_upload(merge_id)`. Add CLI dispatch and a hidden `merge` subparser; `queue_service` calls `merge_due()` before its upload batch.

- [ ] **Step 4: Run and watch it pass**

Expected: PASS (23 tests in the file).

- [ ] **Step 5: Checkpoint**

Run the file's tests plus `test_efootball_research.py` (queue service is touched by similar fixtures).

---

### Task 6: Record the owning session

**Files:**
- Modify: `recording.py` (`_record`, `_network`, `start_recording`), `local_backend.py` (state + manifest + auto-upload call), `efootball_net/video_recording.py`
- Test: `tests/test_recording_merge.py`, `tests/test_network_recording.py`

**Interfaces:**
- `start_recording(..., net_session=None)` validates `^\d{8}-\d{6}-[0-9a-f]{6}$`, passes `--net-session` to `_record`
- `local_backend.record_worker(..., net_session=None)` writes `state['net_session']` and `job['net_session']`
- New manifest phase: `pending_merge` when `config().get('merge_enabled') is True`; still `queued` otherwise, and `start_session_upload` is skipped only for `pending_merge`
- `efootball_net.video_recording.VideoRecorder` stores `self.session` from `tick(session_id, ...)` and `run('start', ...)` appends `--session <self.session>` when it is set; `snapshot()` adds `session`

- [ ] **Step 1: Write the failing tests**

```python
class SessionWiringTests(unittest.TestCase):
    # Fixture: temp recording dir with one real mp4 (ffmpeg-generated 1 s test
    # source is not needed; patch recording.inspect_video), config with
    # merge_enabled True/False, then run local_backend.record_worker with a fake
    # capture child and a valid 32-hex id.
    def test_local_manifest_is_pending_merge_and_names_its_session(self):
        self.assertEqual(job['phase'], 'pending_merge')
        self.assertEqual(job['net_session'], '20261211-202128-fe86e5')

    def test_merge_disabled_keeps_immediate_upload_path(self):
        self.assertEqual(job['phase'], 'queued')

    def test_video_recorder_forwards_session_id(self):
        recorder.session = '20261211-202128-fe86e5'
        with patch.object(video_recording.subprocess, 'run') as run:
            recorder.run('start', 'a' * 32)
        self.assertIn('--session', run.call_args.args[0])
        self.assertIn('20261211-202128-fe86e5', run.call_args.args[0])
```

Also add to `tests/test_network_recording.py` a case proving `record _network start <id> --session <valid>` persists `net_session` in `recording-state.json`, and that a malformed session id is rejected before any capture starts.

- [ ] **Step 2: Run and watch it fail**

Expected: FAIL — manifests have no `net_session`.

- [ ] **Step 3: Implement**

Thread the value path: `VideoRecorder.run` → `record _network start <id> --session <id>` → `start_recording(..., net_session=id)` → `_record --net-session` → `record_worker` → `local_backend.record_worker` → `state['net_session']` → `sunshine_backend.raw_job` copy. Set the phase as specified and gate the `start_session_upload(session)` call.

- [ ] **Step 4: Run and watch it pass**

Expected: PASS in both files.

- [ ] **Step 5: Checkpoint**

Run `test_recording_merge.py`, `test_network_recording.py`, `test_local_backend.py`.

---

### Task 7: Deletion after verification, and the degrade path

**Files:**
- Modify: `recording.py` (`upload_one`), `recording_merge.py`
- Test: `tests/test_recording_merge.py`

**Interfaces:**
- Produces: `recording_merge.delete_members(job: dict, *, queue: Path, directory: Path, checkpoint=no_checkpoint) -> dict` returning `{'deleted': [...], 'kept': [...]}` and updating each member manifest (`local_deleted`, `raw_local_deleted`, `error`)
- Changes: `upload_one` after `verify_video` success and for `kind == 'merge'` calls `delete_members` before/after deleting the merged file
- Changes: merge failure handling increments `attempts` on the merge manifest; at `attempts >= 3` the merge manifest becomes `phase: 'merge_failed'` and members return to `queued`

- [ ] **Step 1: Write the failing tests**

```python
class DeletionTests(UploadFixture):
    def test_verified_merge_deletes_members_and_raw_captures(self):
        result = recording_merge.delete_members(merge_job, queue=self.queue, directory=self.root)
        self.assertEqual(sorted(result['deleted']), sorted([self.file.name, self.raw.name]))
        for member in self.members:
            self.assertTrue(json.loads(member.read_text())['local_deleted'])

    def test_changed_member_is_kept_and_reported(self):
        self.file.write_bytes(b'changed')
        result = recording_merge.delete_members(merge_job, queue=self.queue, directory=self.root)
        self.assertTrue(self.file.exists())
        self.assertIn(self.file.name, result['kept'])

    def test_third_failure_returns_members_to_queued(self):
        job = recording_merge.fail(self.merge_id, queue=self.queue, error='boom')
        self.assertEqual(job['attempts'], 1)
        # repeat twice; third time members are released
        for member in self.members:
            self.assertEqual(json.loads(member.read_text())['phase'], 'queued')
```

- [ ] **Step 2: Run and watch it fail**

Expected: FAIL — `AttributeError: recording_merge has no attribute 'delete_members'`.

- [ ] **Step 3: Implement**

`delete_members` reads each member manifest from `queue`, calls `delete_verified_recording` with the member's own `file`/`size`/`sha256` and again for `raw_file`/`raw_size`/`raw_sha256`, catches per-member `YouTubeError`/`OSError`, and records the outcome. `fail(merge_id, queue, error)` increments `attempts`, clears members to `queued` with `merged_into` removed, and removes the merge manifest from the queue directory when the merge never produced a verified file. Wire `upload_one`: when `job.get('kind') == 'merge'` and verification succeeded, delete the merged file then `delete_members`.

- [ ] **Step 4: Run and watch it pass**

Expected: PASS (26 tests in the file).

- [ ] **Step 5: Checkpoint**

Run the file's tests plus `test_session_upload.py` and `test_local_backend.py`.

---

### Task 8: Swift button, docs, and the operational rollout

**Files:**
- Modify: `macos/efootball-net.swift` (Live monitor, Monitor menu)
- Modify: `README.md`
- Test: `macos/` compile check, `tests/test_recording_merge.py` unchanged

**Interfaces:**
- Button **Close session & upload** calls `~/.local/bin/gamedesk record merge --session <state.session.id>`; falls back to `--all-pending` when `session` is nil
- Text field + **Save result** calls `gamedesk record note <video_recording.recording_id> "<text>"` when a recording id exists, and shows the CLI error otherwise

- [ ] **Step 1: Add the Swift controls**

Reuse the `runUploadControl` pattern: a `runMerge(_ arguments: [String]) throws` static that spawns the gamedesk binary, returns stdout, and surfaces stderr. Add the button next to the recording toggle, disabled while `!model.isFresh || state?.video_recording?.phase == "recording"`. Show `mergeMessage`/`mergeError` under it. Add the same button to the Monitor menu.

- [ ] **Step 2: Verify it compiles**

Run: `xcrun swiftc -parse macos/efootball-net.swift`
Expected: no output, exit 0. Then build the app with the repo's existing installer command from `macos/` (same command used for the last release) and confirm it links.

- [ ] **Step 3: Document it**

README section (English): session batching, the 60-minute idle rule, the button, `gamedesk record note`, `gamedesk record merge --session/--day/--all-pending`, part sizing by free disk, and that originals are deleted only after the merged video is verified.

- [ ] **Step 4: Roll out, in this order**

1. Keep `merge_enabled` absent and run the test suite; install the build.
2. Dry run: `gamedesk record merge --day <oldest date>` on a day with 2–3 recordings while uploads are held; inspect with `ffprobe` (duration = sum ±0.5 s) and play a chapter boundary.
3. Release the hold for that one merge and confirm the YouTube description carries chapters and privacy is Unlisted.
4. Backlog: `gamedesk record merge --all-pending`, one part at a time, letting each upload verify before the next (disk is the constraint).
5. Only after one merged video is verified: set `"merge_enabled": true` in `~/.config/gamedesk/recording.json` so new sessions batch by default.

- [ ] **Step 5: Checkpoint**

Run the full suite: `python3 -m unittest discover -s tests -p 'test_*.py'`; record counts and any pre-existing failures. Note the backlog progress (videos uploaded, parts remaining).
