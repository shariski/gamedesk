# Merge: delete originals after successful merge + in-flight pipeline limit 3

Date: 2026-12-16
Status: implemented 2026-12-16 (supersedes the deletion/parallelism parts of
`2026-12-12-youtube-session-merge-design.md`)

## Intent

Raw recordings of all matches from one eFootball Net session are merged into
one video. Currently the original member files are kept until the merged video
is verified on YouTube, so during upload and YouTube processing there are two
full copies on the external drive. In addition, `MERGE_IN_FLIGHT_LIMIT = 2` and
`merge_watch` treating upload/processing jobs as "busy" hold back the next
session even when disk capacity is still sufficient.

Goals of the change:

1. Delete original merge member files as soon as the merged video passes local
   verification and its manifest is saved; there is no need to wait for the
   YouTube upload.
2. Allow the next merge to run while the previous video is still being
   uploaded/processed by YouTube, with a default in-flight limit of 3.
3. Preserve data safety: a failed merge never deletes original files, and the
   merged file is kept until it is verified on YouTube.

## Non-goals

- Parallel network uploads; uploads to YouTube remain serialized by
  `upload-worker.lock`.
- Changing the daily upload limit, chapters, privacy, or video format.
- Deleting the merged file before YouTube verification.
- Deleting member files that changed or no longer match size or SHA-256.

## Approaches

1. **Chosen — delete originals after local merge verification + in-flight
   pipeline limit 3.** Peak storage during a build remains ~2x (originals +
   temporary output), but once the build finishes the originals are freed
   immediately. The next merge may build while an upload/processing is in
   progress; network uploads remain one at a time.
2. Delete originals after merge + parallel uploads 2+. Faster in throughput if
   the network/YouTube supports it, but bandwidth is shared and locking/retry
   becomes more complex.
3. Delete originals after merge only, without changing the pipeline. Smallest
   risk, but the backlog remains held at in-flight/maximum 2.

Option 1 was chosen because it gives the largest storage savings without
dividing upload bandwidth and still keeps the merged file until YouTube
verification.

## Design

### Deletion after verified merge

- `recording_merge.build()` still verifies the output before the atomic rename.
  Verification is strengthened with a packet/container scan
  `ffmpeg -v error -i <merge> -map 0 -c copy -f null -` after the `ffprobe`
  stream/duration check. A merge that fails verification never touches the
  original files.
- After `build()` succeeds (merge manifest saved, all members marked `merged` +
  `merged_into`), `merge_worker` calls `recording_merge.delete_members(...)`
  before starting the uploader.
- `delete_members` still checks the path inside the recordings directory, size,
  and SHA-256 of each member; changed members are kept and their errors
  recorded. A distinct `raw_file` is deleted as well; when it is the same file
  it is counted once.
- After YouTube verification succeeds, `upload_one` still deletes the merged
  file and then calls `delete_members` once more idempotently to clean up any
  leftovers if the previous process was interrupted.
- Crash after a successful merge but before deletion: originals still exist;
  cleanup runs during upload verification or the next invocation. A merge
  failure before success deletes nothing.

### Pipeline parallelism

- `merge_inflight_limit` can be set in `recording.json`; default **3**, clamped
  to 1..8.
- In-flight merge jobs are those that have passed or are undergoing the build
  and are waiting on YouTube: `queued`, `uploading`, `waiting_auth`,
  `waiting_upload_limit`, `retry`, `processing`,
  `waiting_channel_verification`.
- `merge_due` waits only for jobs currently in `merging` (build/backoff). When
  an in-flight slot is available, it may create and run the next merge build
  even while another video is uploading/processing.
- `merge_watch` considers another merge busy only when a `merging` job exists;
  the in-flight limit is enforced by `merge_due`. All merge builds remain
  serialized by `merge-worker.lock`.
- YouTube uploads remain serialized by `upload-worker.lock`. Waiting for the
  upload lock does not consume the upload/verification timeout (the deadline is
  computed after the lock is acquired), so a queued uploader does not exit
  before it gets to upload.
- `merge_status` reports the blocked reason according to the new rules.

### Safety / invariants

- A member is never deleted unless the merged file exists and passed
  verification.
- No file is deleted when its size/SHA-256 does not match the manifest.
- Failed merge / failed verification / full disk → originals stay intact; a
  failed merge job degrades to per-member uploads as before.
- The merged file stays until `youtube_verified`, then is deleted according to
  `delete_after_upload`.

## Tests

- A successful merge deletes member files + raw captures; member manifests mark
  `local_deleted` / `raw_local_deleted`; the merged file remains.
- Failed merge / failed verification scan does not delete originals.
- After upload verification, the merged file is deleted and `delete_members` is
  idempotent.
- Changed members are kept and reported.
- `merge_inflight_limit` defaults to 3 and respects config; `merge_due`/
  `merge_watch` may start a build while another job is `uploading`/`processing`,
  but remain blocked when the limit is reached or a build is `merging`.
- A second uploader waits for the upload lock without timing out before it
  acquires the lock.
- Update the previous merge design document so it does not conflict.
