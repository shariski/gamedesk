# YouTube session merge — design

2026-12-12 · status: implemented 2026-12-12 — code and tests done; operational rollout pending

## Intent

The channel hits YouTube's daily upload count limit long before the backlog
clears. Today (12 Dec 2026) there are **77 finished recordings** in
`waiting_upload_limit`, spanning 15 local dates, and 164 already uploaded. Every
match is its own video, so a normal playing day burns the whole daily allowance
by itself.

YouTube's daily channel limit counts **videos**, not minutes: the number is
unpublished, varies with channel history, applies across web/mobile/API, and
resets after roughly 24 hours. The per-video caps are separate: 15 minutes for
an unverified channel, otherwise 12 hours / 256 GB. This channel already uploads
18-minute files, so 12 hours is the real ceiling. The Data API's
`videos.insert` bucket (100/day per Cloud project since June 2026) is not the
constraint.

So: merge the matches of one **eFootball Net session** into one video, with
per-match chapter markers and a short manual note per match (opponent, score).
That turns a 10-match evening into one upload instead of ten, without touching
the limit itself.

The session already exists: `efootball_net/monitor.py` opens one in
`new_session()` when the game is detected and closes it in `end_session()` when
the game exits or monitoring stops, and it already collects one `activity` per
match. On this machine there are 106 sessions, 60 with matches: median **4
matches** per session, median **99 minutes** long, longest **613 minutes**, none
over 12 hours. Session grouping therefore uploads within roughly an hour of
finishing play, not the next day.

## Goals

- One upload per eFootball Net session, chapters per match
  (`00:00 vs Budi 2-1`).
- Match identity entered manually, in seconds, right after the match ends.
- Originals are kept until the merged video passes local verification, then
  deleted immediately; the merged file stays until verified on YouTube.
  (Superseded by `2026-12-16-merge-delete-originals-pipeline-design.md`.)
- The 77-recording backlog is converted in one pass, grouped by date (those
  old files have no session id).
- Existing limit handling, resumable uploads, verification and deletion safety
  keep working unchanged.

## Non-goals

- OCR of the results screen, opponent names, or scores.
- Merging across different sessions (except the deliberate backlog pass).
- Raising the channel limit, extra channels/accounts, or changing privacy
  (stays `unlisted`).
- Playlists, thumbnails, or public publishing.


## Anti-goals (these would make it a failure even if it runs)

- Losing a match: a member disappears from the queue without its bytes existing
  in a verified merged video or still on disk.
- A merged video longer than 12 hours or bigger than 256 GB.
- Chapter timestamps that drift from the real match starts.
- Deleting any local file whose size/SHA-256 no longer matches its manifest.
- Making uploads wait on a merge that failed, or retrying forever silently.

## Capacity (measured 12 Dec 2026)

`/Volumes/External` is 466 GiB with **13 GiB free**; `/Volumes/External/GameDesk`
holds 85 GiB, and the 77 pending files are 90.2 GB of it. The merged output
must still fit next to the originals while it is being built, inside the same
volume (deletion path rules and `recordings_directory()` both require that).
After a verified merge originals are deleted immediately, so only the merged
file remains until upload verification.

Consequence: merge builds can pipeline with uploads/processing up to
`merge_inflight_limit` (default 3) as described in
`2026-12-16-merge-delete-originals-pipeline-design.md`. Part size is
**derived from free space**, not from the calendar:

- Pre-flight: require `free ≥ 2.2 × estimated output` (the 2.2 covers the
  re-encode fallback temp), minimum 6 GiB.
- Estimated output ≈ summed member bitrate × duration; at the current
  ~10 Mbps/720p, 13 GiB free allows ~1 h parts (~4.5 GB each with headroom).
- So today the 84 GiB backlog becomes roughly 19 parts of ~1 h rather than
  ~15 date videos, and part counts shrink automatically once space is freed.
- A session or date group that does not fit the free-space budget splits into
  parts; each part is its own merge job and upload.

Nothing in this design needs more space than that; if the volume is ever too
full for even one part, merges stop with a storage error and the per-member
uploads still work.

## Constraints found in the repo

- `recording.py` owns the queue: one manifest per recording in
  `~/.config/gamedesk/uploads/<32-hex>.json`, phases `queued` → `uploading` →
  `processing` → `uploaded`, plus `waiting_upload_limit`, `retry`,
  `waiting_auth`, `waiting_channel_verification`, `skipped_invalid`.
- Uploads are one finite child process per job (`start_session_upload` →
  `recording.py _upload <id>`), serialized by `upload-worker.lock`, with
  `youtube-upload-limit.json` defers and `verify_video()` as the only state that
  authorizes deletion.
- Deletion is `delete_verified_recording()`: path must sit directly inside the
  resolved recordings directory, size and SHA-256 must match, then unlink.
- `recordings_directory()` verifies the external volume (mount point + UUID)
  and never falls back to internal storage.
- Recordings are produced by ScreenCaptureKit: 1280×720 H.264 ~10 Mbps,
  AAC 160 kbps, and **frame rate varies between files (57–58 fps)**.
- `ffmpeg`/`ffprobe` live at `/opt/homebrew/bin` (ffmpeg 8.1.1 here).
- `inspect_video()` / `validated_upload_duration()` already give duration and
  stream sanity checks.
- Native UI is `macos/efootball-net.swift` (Live monitor shows
  `video_recording` status). The repo is not a git repository, so this document
  is not committed anywhere.

## Approaches

Grouping (chosen in conversation):

1. **Per eFootball Net session** — the app already opens a session when the game
   appears and closes it when the game exits; median 4 matches / 99 minutes on
   this machine. Uploads shortly after play ends, titles stay meaningful, and
   matches are never mixed across unrelated days. **Chosen**, with a 60-minute
   idle cutoff and a manual **Tutup sesi & upload** button for a game left open.
2. **Per local day** — every recording from one Asia/Jakarta date becomes one
   video once that date is over. Still used for the 77-file backlog, whose
   manifests have no session id. Predictable, but uploads wait until tomorrow.
3. **Per duration threshold** — accumulate to N hours regardless of session or
   date. Splits sessions arbitrarily. Rejected.

Merge mechanics:

1. **Concat demuxer with `-c copy`, verify, re-encode only on mismatch** — fast,
   no second generation of quality. Risk is the 57/58 fps mix. **Chosen.**
2. **Always re-encode with VideoToolbox to CFR 60** — cleanest timeline,
   far slower for multi-hour files, loses a generation. Rejected.

Metadata:

1. **Manual note per match** (CLI now, optional native prompt later). Accurate,
   cheap, no fragile vision work. **Chosen.**
2. **OCR of the results screen** — zero input, but unicode opponent names,
   scoreboard geometry, and localization make it a project of its own. Rejected
   for now.
3. **Timestamps only** — fallback label when a match has no note.

## Design

### Data model

Member manifest (existing shape) gains only:

```json
{"note": "vs Budi 2-1", "net_session": "20261211-202128-fe86e5",
 "merged_into": "<merge id>", "phase": "pending_merge"}
```

Member phases: `pending_merge` (member of an unfinished session, must not upload
alone) → `merged` (baked into a merge job). Both are terminal for the per-job
uploader: `pending_session_upload()` and `ready_uploads()` must treat them as
not-pending. `hold_upload` is **not** used — `release_pilot_holds()` clears it
on every ordinary `gamedesk record upload`, which would silently release members.
Members keep their own `file`, `size`, `sha256` untouched.

`net_session` is the only new producer-side field. `monitor.tick()` already
passes the session id to `video_recording.tick()`, so the recorder needs to
forward it (`gamedesk record _network start <recording-id> --session <id>`) and
persist it in both the queue manifest and the local-session state.

Merge manifest (ordinary queue file, same directory, so every existing upload,
limit and verification path applies):

```json
{"id": "<32 hex>", "kind": "merge", "session": "20261211-202128-fe86e5",
 "part": 1, "file": ".../efootball-merge-20261211-1.mp4", "size": 0,
 "sha256": "...", "duration": 0,
 "title": "eFootball — Sesi 11 Des 2026 20:21 · 11 match",
 "description": "...", "members": [{"id": "...", "note": "vs Budi 2-1",
 "start": 0.0, "duration": 1097.0, "file": "...", "size": 0, "sha256": "..."}],
 "privacy": "unlisted", "delete_after_upload": true, "auto_upload": true,
 "phase": "queued", "created": "..."}
```

Legacy backlog merges carry `"day": "2026-12-09"` instead of `session` and are
titled `eFootball — 09 Des 2026 · 27 match`.

Phases: `merging` (worker running) → `queued` → existing upload phases.
Merge output lives next to the recordings
(`efootball-merge-YYYYMMDD-N.mp4`), so `recordings_directory()` volume checks and
deletion path rules apply.

Members are prepared before merging: if a member still has
`normalize_pending`, `sunshine_backend.normalize_job()` runs first (today the
uploader does that), and the merge only ever reads `file` — never `raw_file`.
Raw captures (`raw_file`/`raw_size`/`raw_sha256`) are deleted per member after
the merged video is verified, because members no longer pass through
`upload_one()`'s `delete_local_files()`.

### Grouping rules

- Candidate members: `phase` in `queued` / `retry` / `waiting_upload_limit`,
  no `video_id`, not `skipped_invalid`, not already `merged_into` or
  `pending_merge`.
- Group key, in priority order:
  1. `net_session` (the eFootball Net session id stored on the manifest) —
     everything from one session groups together.
  2. Legacy recordings without `net_session` (the 77-file backlog) fall back to
     `created` converted to an Asia/Jakarta calendar date.
- Order inside the group: `created` ascending. Single-member groups are left as
  normal uploads (merging one file buys nothing).
- A session group is **due** when any of these is true:
  - the session's `summary.json` in
    `~/Library/Application Support/eFootball Net/sessions/<id>/summary.json`
    has `ended_at` (game exited or monitoring stopped);
  - **60 minutes** passed with no new member in that session while it is still
    open (game left idle) — the idle cutoff;
  - `gamedesk record merge --session <id>` was run (the Live monitor's
    **Tutup sesi & upload** button calls exactly this), which closes the batch
    without stopping monitoring or the game.
- Idle-closed sessions keep aggregating: if the game continues and a new match
  lands in a session whose batch was already merged, that match starts a new
  batch (`part 2`) for the same session id, so nothing is ever orphaned.
- Soft cap `merge_max_hours` (default 4 h) so a huge session does not become one
  unprocessable video; a group over the cap splits into sequential parts,
  `Sesi 09 Des 2026 20:41 (1/2)`. The free-space budget (see Capacity) can split
  further; the effective part size is `min(soft cap, free-space budget)`.
- Hard guard: reject any group whose summed duration exceeds 11 h or whose
  summed size exceeds 200 GB.
- A group is not due while its newest member finished less than 15 minutes ago,
  so a note typed right after the match still lands (see Note capture).
- Merge jobs are ordered **oldest session end first**, ahead of newer single
  uploads, so the backlog drains before each new session (today's
  `ready_uploads()` sorts newest first; merge jobs get their own ordering key).

### Note capture

`gamedesk record note <32-hex> "vs Budi 2-1"` and `gamedesk record note --last
"vs Budi 2-1"` write `note` into the member manifest. Notes are single-line,
trimmed, max 60 characters, rejected (not silently stripped) if they contain
newlines. A note is refused once its member is `merged` (the chapter text is
already baked into the uploaded description); the command says so and suggests
the next match. Matches without a note fall back to `Match N · HH:MM` in
chapters, so the 77 backlog files (no notes) still get usable chapters.

### Merge flow

A new finite worker `recording.py _merge <merge_id>` (own `merge-worker.lock`,
started like `_upload`) does:

1. Re-read members, verify every file exists inside the recordings directory
   (normalizing first when `normalize_pending`), matches manifest size, and that
   summed duration and size are within guards and the free-space budget.
2. Write a concat list file in a temp dir, run
   `ffmpeg -hide_banner -loglevel error -f concat -safe 0 -i list -c copy
   -movflags +faststart -n <temp>` where `<temp>` is a unique name
   (`...mp4.<uuid>.part`), never an existing path.
3. Verify output with `inspect_video()`: one H.264 video stream, audio present,
   duration within `max(0.5 s, 0.2 %)` of the summed member durations. On
   mismatch, re-run with the fallback re-encode
   (`-c:v h264_videotoolbox -b:v 8M -pix_fmt yuv420p -fps_mode cfr -r 60
   -c:a aac -b:a 160k`) into a fresh temp file and verify again. A second
   failure aborts the merge.
4. `fsync`, compute SHA-256, rename temp → final, write the merge manifest, then
   mark members `merged` (all manifest writes atomic via existing `save_json`).
5. Build the description: fixed header (`Rekaman eFootball untuk evaluasi
   permainan pribadi. GameDesk.`) then chapters from **actual member durations**,
   cumulative offsets, first line `00:00`. Chapters are omitted when the group
   has fewer than 3 members (YouTube requires 3+ chapters of 10 s+); matches are
   then listed as plain lines.

Merging never overlaps live capture: the worker exits early (and is retried by
the queue service) while `live_state()['phase']` is an active recording phase,
because capture and merging share the same external volume.

Uploads then proceed through the normal path, so daily-limit deferral, resumable
sessions, `verify_video()` and `delete_local_files()` behave as they already do.

### Deletion

Immediately after the merge build writes and locally verifies the merged video
(including the packet scan), delete each member file through the existing
`delete_verified_recording()` with the member's own size and SHA-256, marking
`local_deleted` per member, and delete the member's raw capture the same way.
A member whose file changed is kept and reported; it never blocks the others.
After YouTube verifies the merged video, delete the merged file and call the
member cleanup again idempotently. Merge or local verification failure keeps
all originals (no deletion, no member reset); merged video processing failure
keeps the merged file.

### Failure handling

- Merge error/abort → merge manifest removed, members revert to `queued`,
  originals untouched, retry with backoff, visible in status/log. Repeated
  failure (3 attempts) **degrades to per-member uploads**: members return to
  `queued`, the group is not retried, so nothing is lost and nothing is stuck.
- Members that cannot merge (file gone, hash/size mismatch, > 11 h or > 200 GB)
  are dropped from that group and their own upload path continues; the rest of
  the group still merges. This keeps "a member never disappears" true.
- Missing/unmounted external volume → existing storage error, nothing written.
- Interrupted merge (crash/power) → the uniquely named temp file is discarded on
  the next start; only a complete, verified file is ever renamed into place.
- Limit still applies: a merge upload counts as one video; when the channel
  limit is already hit, the merge job lands in `waiting_upload_limit` like any
  other and is retried after the limit window.

### Code placement

- New `recording_merge.py`: pure helpers — `group_candidates()`,
  `chapter_lines()`, `description()`, `concat_arguments()`,
  `fallback_arguments()`, `verify_merged()` — plus the worker entry point.
- `recording.py`: CLI wiring (`note`, `merge --session/--day/--all-pending`),
  queue integration (skip `merged` members, launch due merges before upload
  sync), reuse of `inspect_video`, `recordings_directory`, `save_json`,
  `delete_verified_recording`.
- `efootball_net/video_recording.py` + `efootball_net/monitor.py`: forward the
  session id into the recorder, and expose a `merge_session` command so the app
  can request a batch close through the existing stdin command channel.
- `macos/efootball-net.swift`: **Tutup sesi & upload** button in the Live monitor
  (and the Monitor menu) that runs `gamedesk record merge --session <id>`, plus
  an optional one-line note field when a match stops. If the session id is not in
  the current status payload, the button falls back to `--all-pending`.
- `README.md`: one section on session merging, notes, and the backlog command.

### Backlog conversion (one-off)

`gamedesk record merge --all-pending` groups the existing 77 files into 15 local
dates (~10 merges of 2+ matches, 5 single-match days left as normal uploads),
since those manifests predate `net_session`. Upload stays held while the first
merged video is inspected in YouTube Studio (chapters render, duration, A/V
sync); then the hold is released.

### Queue integration

- When merging is enabled, `local_backend.py` writes new recordings as
  `pending_merge` instead of `queued` and does not call `start_session_upload()`
  after the match; the session is uploaded as a batch instead.
- At session close (or idle cutoff), a group with a single member is promoted to
  `queued` and uploads on its own, exactly as today.
- `ready_uploads()`, `pending_session_upload()` and the `_upload` worker skip
  `pending_merge` and `merged` members; only merge jobs and promoted singles
  reach the uploader.
- The queue service runs one due merge at a time before starting uploads, under
  `merge-worker.lock`, and never while capture is active. It reads session
  `ended_at` from the eFootball Net `summary.json`, so a closed session is
  noticed even if the app was quit.
- `gamedesk record merge --session <id>` is the manual close (button and CLI);
  `--day` and `--all-pending` cover legacy groups.
- `gamedesk record upload` keeps its meaning (upload everything that is ready);
  it no longer releases members, because member selection no longer uses
  `hold_upload`.

### Testing (`tests/test_recording_merge.py` + existing suites)

- Grouping: session buckets, legacy date buckets, ended-session detection, idle
  60-minute cutoff, manual close, ordering, skip rules (pending_merge, merged,
  video_id, skipped_invalid), single-member promotion, soft-cap and free-space
  splitting, 11 h / 200 GB guard, note grace window.
- Chapters: cumulative offsets, `00:00` first, note sanitizing, `<3` member
  fallback, long-session split numbering.
- Merge args: concat list contents, `-c copy`, unique temp names, fallback
  trigger on duration mismatch, temp→final atomic rename.
- Manifest: merge job shape, member marking, members never uploaded separately,
  `release_pilot_holds()` cannot release members.
- Normalization: `normalize_pending` members are normalized before merge; raw
  capture deleted per member only after verification.
- Deletion: merged-verified gating, per-member SHA mismatch keeps the file,
  missing member file does not block, merge file deleted exactly once.
- Degrade path: three merge failures return members to `queued`; unmergeable
  members are dropped without blocking the group.
- Real-file check: merge two existing 720p recordings, `ffprobe` duration vs sum,
  spot-play, then a backlog dry run sized to available space.

No live-match validation is needed for merging; capture behaviour is unchanged.

## What is left to the builder

- Exact chapter wording and the title format's final punctuation/limit handling.
- Names/limits of the new config keys (`merge_max_hours`, free-space margin) and
  where they live in `config.json`.
- Log line wording, notification text, and whether the native note prompt ships
  in the same release or the next.
- Whether to keep originals after a verified merge for N days instead of
  deleting immediately (today's behaviour deletes; default stays delete).

## Builder-check resolutions

These came out of an independent read of the design against the live machine;
they are settled here so the plan does not reopen them.

- **Disk capacity** (was: no room for a one-pass backlog). Serial pipeline with
  free-space-derived part sizing; ~1 h parts today. See Capacity.
- **What stops a fresh match uploading alone** (was: `hold_upload` is cleared by
  every `record upload`). Dedicated `pending_merge` / `merged` phases, skipped by
  the uploader; no `hold_upload`.
- **Terminal outcome for unmergeable groups** (was: infinite retry). Three
  failures degrade the group to per-member uploads; unmergeable members are
  dropped from the group and keep their own upload path.
- **Which bytes are merged and who deletes raw captures** (was: `file` may not
  exist yet, raw files orphaned). Normalize first, merge `file` only, delete
  per-member raw captures after verification.
- **Ordering of limited upload slots** (was: newest first starves the backlog).
  Merge jobs sort oldest session end first.
- **Merging during a live session** (was: unstated). Never merge while capture is
  active; retry from the queue service.
- **Note vs merge timing** (was: note could arrive after the chapter is baked).
  A group is not due until 15 minutes after its newest member finished; notes are
  refused once merged.
- **Grouping unit** (raised by the user after the first draft). Sessions already
  exist in eFootball Net and end with the game, so a session — not a calendar
  day — is the batch. Idle cutoff 60 minutes and an explicit
  **Tutup sesi & upload** button cover a game left open. Legacy files without
  `net_session` fall back to the date rule.

## Open decision record

- Merging is **on by default** for new recordings; a match is no longer uploaded
  on its own seconds after it ends. It goes up when its session closes, its
  session idles for 60 minutes, or the button/CLI forces the batch. A
  single-match session still uploads alone at that point.

## Implementation note (2026-12-14)

The 77-file legacy backlog is not grouped by calendar day. `merge_due` packs
legacy recordings (no `net_session`) oldest-first into blocks of at most
`merge_max_hours` (4 h) and at most `free_bytes / 2.2`, so short days share one
upload and get a chapter list. Session groups keep their own boundary and are
never packed with legacy days. `--day` and `--session` still merge exactly the
requested key. Recordings shorter than 10 seconds are not merged; they are
promoted to the normal uploader, which marks them `skipped_invalid`.
