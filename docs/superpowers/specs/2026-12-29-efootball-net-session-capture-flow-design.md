# eFootball Net seamless session and packet-details flow — design

## Intent

Make the desktop eFootball Net flow seamless: once packet details are enabled,
closing and uploading a session splits it into a new session without touching
the packet capture or asking for the macOS administrator password again. When
the game process exits and later starts again while the app is still open, a new
capture is needed for the new PID; the app automatically opens the administrator
permission prompt once for that new game process.

## Why

Today `Monitor.end_session()` calls `capture.stop()`, and `close_session` calls
`new_session()` which calls `end_session()`. The capture process is killed while
the game PID stays alive, and the new session resets `capture_attempted`. The
replacement non-admin capture fails, leaving the user to click **Enable packet
details…** and enter the administrator password again for every session split.

The numeric PID/effective-PID PKTAP filter is deliberate and stays. Live probes
on 2026-12-29 confirmed that PKTAP process metadata for the game is `wine`
(`proc wine:5048`, `eproc wine:5048` for DNS); filters using `proc =
'eFootball.exe'` or `eproc = 'eFootball.exe'` captured zero packets. Filtering
`proc = 'wine'` captured game traffic but is broader than the game process and
does not cover `mDNSResponder` traffic whose effective process is Wine. Keeping
`pid=<pid> or epid=<pid>` keeps capture scoped to the game process.

## Goals

- Closing a session while the game is running ends the old session, starts a
  new session, and leaves the running capture process untouched.
- Enabling packet details once in an app run persists across session splits.
- On first game detection and on every new game PID while the app runs, the app
  automatically tries capture: user-level capture first, then (if macOS denies
  BPF access) one administrator permission prompt for that game PID.
- Cancelling the prompt does not loop; the button remains available to retry.
- Explicitly disabling packet details suppresses auto-prompt for that game PID.
- Game exit or PID change stops the old capture before any new game capture.
- Closing the app stops capture.
- Mobile capture behavior is not regressed.

## Non-goals / anti-goals

- No persistent privileged helper, stored password, or BPF permission changes.
- No capture filter by process name (`wine`); keep PID/effective-PID scope.
- No separation of packet capture from macOS permission prompt on game restart.
- No explicit Start/Stop session redesign; sessions continue to auto-start with
  the game, and **Close session & upload** remains the split control.
- No capture of payloads, savefiles, or other processes.

## Approaches considered

1. **A — Keep PID scope; decouple capture from sessions; auto-prompt on new game
   PID (chosen).** Smallest change that makes in-game session splits seamless
   and makes game restarts require only entering the password, not finding and
   clicking the button first.
2. **B — Explicit Start/Stop session controls.** More control, but changes the
   existing auto-detect workflow and adds a click each game session. Not chosen.
3. **Process-name filter (`proc`/`eproc`).** Would survive game restarts with no
   password, but live capture proved the name is generic `wine`, broadening
   capture beyond the game and conflicting with the original scope decision.
   Rejected.

## Design

- Capture lifecycle belongs to the game process, not the session.
- `end_session()` closes session files and clears session state only. It never
  stops capture. `close()` stops capture explicitly (including for mobile),
  and desktop discovery stops capture whenever the game disappears or its PID
  changes.
- `new_session()` on a session split resets session/tracker/diagnostics state
  but preserves capture status, process, and permission/attempt state.
- Capture state tracks the game PID it was requested for and whether the user
  explicitly disabled it for that PID. A new game PID clears that state and
  starts the automatic enable flow: try direct capture; if permission fails,
  trigger exactly one admin capture prompt for that PID. A cancelled prompt
  leaves capture unavailable without retrying; clicking **Enable packet
  details…** retries manually.
- Header diagnostics counters remain per-session, while the capture process
  and its permission state persist across session splits.
- The existing **Enable packet details… / Disable packet details** button stays
  as the manual retry/override control. The UI can report the automatic
  permission request through the existing capture status (`starting`).
- `--resume-packet-details` remains compatible (or becomes redundant) and must
  not cause a second prompt for a game PID already being handled.
- Session-upload behavior (`close_session`, `record merge`, watcher) is
  unchanged.

## Constraints

- The game runs under Wine/CrossOver; PKTAP sees process name `wine`.
- macOS administrator permission is per launched `tcpdump` process; no password
  is stored.
- `tcpdump` remains the only elevated executable and continues to drop back to
  the user with `-Z`; output stays text headers through the private FIFO.
- Mobile monitor uses the same `Monitor` base; its capture must still stop when
  the mobile monitor closes.

## Verification

- Unit tests with fake capture/game discovery:
  - `close_session` while game active ends the old session and starts a new one
    without calling `capture.stop()` and without resetting capture permission
    state.
  - Game exit or PID change stops the old capture.
  - New game PID triggers automatic capture with admin only after user-level
    permission fails; a cancelled prompt does not loop; explicit disable
    suppresses auto-prompt for that PID.
  - `close()` stops capture.
  - Mobile monitor close still stops mobile capture.
- Existing `test_efootball_net.py`, `test_efootball_mobile.py`, and session
  upload tests pass.
- Live validation with eFootball running: enable packet details once; press
  **Close session & upload** mid-game and verify capture remains `running` and
  the new session receives headers without another password prompt; quit and
  relaunch the game while the app stays open and verify one automatic password
  prompt appears for the new PID.

## Open items for the builder

- Choose exact internal capture state fields/names and whether to keep
  `capture_attempted` or replace it with per-PID request state.
- Ensure direct-capture failure detection hands off to the admin prompt without
  presenting a misleading permanent error state while the prompt is open.
