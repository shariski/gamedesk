# Right-stick cursor switch training — design

Date: 2026-12-16
Status: awaiting approval

## Intent

eFootball's manual cursor change is performed by flicking the right stick toward
the teammate you want to control. With **Manual Cursor Change Type = Player-oriented**
(the setting this user uses), the direction is measured from the player currently
under the cursor. This feature adds a training mode inside eFootball Net that turns
that gesture into a measured drill: a teammate is highlighted, the player flicks the
right stick toward it, and the app records reaction time and direction error and
combines both into a score.

The training is a standalone session on the raw XInput interface, the same path the
Controller test already uses. It is not an overlay and cannot run while eFootball
holds the controller.

## Goals

- A **Training** tab with a 20-rep drill: current player at the centre of a mini
  pitch, ten teammates around, one target highlighted per rep.
- Measure, per rep: reaction time (prompt → right stick crossing the deadzone) and
  direction error (angle between the flick and the target), both computed in Python
  from raw reports, not from UI frames.
- Require the stick to return to neutral before the next prompt, so a held stick
  cannot pre-load the next rep.
- Score each rep from accuracy and speed, show per-rep feedback, and summarise the
  session (median reaction, mean error, clean hits, session score, best rep).
- Reuse the existing libusb seam, error handling, and live-file pattern; degrade
  gracefully when libusb or the controller is missing or the interface is busy.

## Non-goals

- No overlay during eFootball, no global input hooks, no injecting input: the drill
  only reads the controller, and it needs the XInput interface to itself.
- No reading game state, game memory, Wine prefix, or anti-cheat. The app does not
  know where the real ball is or which teammate the game actually selected.
- No simulated Konami selection cone. The drill scores the direction you flicked
  against the highlighted target; it does not claim to reproduce the game's pick.
- No difficulty levels, sound, leaderboards, accounts, or export. The session lives
  in the live file and the tab; it is not written to match history.
- No version bump (same reasoning as the controller test: `research.py` hashes
  `__version__` into its cache key, and the installer/`__init__` version mismatch is
  pre-existing and out of scope).

## Constraints

- Python standard library only; libusb through `ctypes` at
  `/opt/homebrew/lib/libusb-1.0.dylib`.
- XInput interface: class `0xFF`, subclass `0x5D`, protocol `0x01`; 20-byte reports
  (`0x00 0x14 ...`); right stick as signed int16 little-endian at offsets 10 (x) and
  12 (y), divided by 32767.
- The device reports on state change, not continuously. A stick movement produces a
  report immediately, so crossing detection has report-level precision; idle time
  produces no reports, which is why the drill loop ticks on read timeouts. The drill
  uses a 50 ms read timeout (instead of the test's 250 ms) so scheduling, the 30 Hz
  live publish, and the 50 ms peak sampling window are not quantised to 250 ms.
  Because there is no initial snapshot, a stick held perfectly still before Start is
  indistinguishable from a centred one; the engine assumes neutral at Start and the
  README tells the player to centre the stick first.
- The drill and the passive controller test both claim interface 0, so they are
  mutually exclusive. Starting one stops the other.
- `prompt_at` is recorded when the prompt is published, so read-timeout scheduling
  jitter never enters the reaction time. The prompt is rendered by the SwiftUI app
  after it reads the live file; at a 60 Hz reader that adds at most ~17 ms of display
  delay to the measured reaction. Documented, not corrected.
- XInput Y is assumed positive when the stick is pushed up. This is verified on the
  hardware during implementation; if the sign is inverted, `decode_report` is fixed
  once for both the test and the drill, and the README records it.

## Approaches considered

1. **All drill logic in SwiftUI**, reading the existing 30 Hz `controller-live.json`.
   Smallest change, but timing quantises to UI frames (~33 ms), flick detection
   depends on how often the view polls, and none of it is unit-testable in Python.
2. **Python drill engine, Swift renderer** (chosen). A `ControllerDrill` owns the
   interface, the rep state machine, prompt timing, crossing detection, scoring, and
   the live file. Swift only draws the pitch, the target, the current stick, and the
   numbers. Timing is measured at report rate, and the state machine is testable
   with fake handles and an injected clock.
3. **Python engine plus a simulated eFootball selection cone.** Closest to the real
   mechanic in theory, but Konami's actual selection algorithm is not public, so the
   simulation would teach a made-up rule. Rejected; direction error to the prompted
   target is honest about what is measured.

## Design

### Module layout

- `efootball_net/drill.py` (new): pure geometry and scoring helpers, the
  `ControllerDrill` state machine and reader loop, live-file publishing. Imports the
  libusb seam and report decoding from `efootball_net/controller.py`.
- `efootball_net/monitor.py`: owns one `ControllerDrill`, exposes `controller_drill`
  commands and a `drill` block in `status.json`, enforces mutual exclusion with the
  input test, closes the drill on shutdown.
- `macos/efootball-drill.swift` (new): `DrillWorkspace` tab, live-file reader, pitch
  rendering. `macos/efootball-net.swift` gains the drill status types and the tab;
  `macos/install-efootball-net.py` compiles the new file.
- `tests/test_efootball_drill.py` (new): geometry, scoring, session summary, and the
  state machine with fake handles.

### Geometry (player-oriented)

The drill shows a full landscape pitch, `100 × 68` units, `y` growing up, and the
user's team attacking toward `y = 68`. Ten teammates sit on a jittered 4-3-3:

| Slot | x   | y  |
|------|-----|----|
| LB   | 20  | 22 |
| LCB  | 38  | 17 |
| RCB  | 62  | 17 |
| RB   | 80  | 22 |
| LCM  | 32  | 38 |
| DM   | 50  | 32 |
| RCM  | 68  | 38 |
| LW   | 22  | 54 |
| ST   | 50  | 60 |
| RW   | 78  | 54 |

- Jitter: `±3` on x and `±2.5` on y, clamped to `4–96` / `4–64`.
- Labels: jersey numbers `2`–`11`, one per slot.
- **Current player**: a random spot in the team's own half (`x 20–80`, `y 8–42`),
  rejected when it lands within 14 units of a teammate (up to 40 tries, then the last
  candidate is kept). The player is therefore usually off-centre, the way it looks in
  game, not pinned to the middle of the pitch.
- **Target**: chosen at random among teammates at least 18 units away from the
  current player, never the previous rep's label. When at least one candidate is also
  at least 12° clear of every other teammate's bearing, the choice is limited to those
  clear candidates, so the prompt is normally unambiguous; when none is clear (the
  current player is deep and the team is bunched), any candidate is used. Teammates may
  therefore sit close together in direction, as they do in game — the cyan ring and
  jersey number, not proximity, identify the target.

Direction is always measured from the current player to the target, which is exactly
the player-oriented rule. Pupils see the real distance and angle rather than a
centred diagram.

Pitch units map to the screen with one uniform scale so the on-screen direction
matches the stick direction. A 520 × 360 card at scale `5.2` gives `520 × 353.6`
with the pitch vertically centred; all coordinates fit without clipping.

The scene is generated in Python and published (current position, teammates, target);
Swift never invents positions, so the prompt and the scoring always agree.

### Rep state machine

`ControllerDrill` holds `phase` ∈ `waiting`, `prompt`, `sampling`, `result`,
`complete`, `stopped`, `error`.

1. **Start** claims the interface, resets the session (20 reps, empty results),
   publishes `running: true`, and enters `waiting`.
2. **waiting**: when the stick has been neutral (`magnitude < 0.2`) and the scheduled
   delay has passed, choose layout and target, set `prompt_at`, publish `prompt`.
   The first prompt waits 600 ms; between reps the delay is random 400–800 ms, which
   prevents rhythm memorisation.
3. **prompt**: on every report, if `magnitude ≥ 0.5` record the crossing time
   (`reaction_ms = crossing − prompt_at`) and enter `sampling` for 50 ms. No crossing
   within 5000 ms produces `outcome: "timeout"` directly.
4. **sampling**: keep the report with the largest magnitude seen within 50 ms of the
   crossing (the crossing report itself is the starting candidate), then compute the
   direction error from that peak vector. The first report over the deadzone can be
   a partial deflection; the peak is the direction the player actually intended.
   Publish the rep result and enter `result`.
5. **result**: shown until the stick returns to neutral (`magnitude < 0.2`) for at
   least 150 ms; then schedule the next rep. After the twentieth result the drill
   publishes `complete`, releases the interface, and `running` becomes false.
6. **Stop**: `stopped`, publishes, releases. A new start begins a new session.

Outcomes:

- `clean`: a crossing was recorded and `error_deg ≤ 22.5`.
- `miss`: a crossing was recorded and `error_deg > 22.5`.
- `timeout`: no crossing within 5 s; `reaction_ms` and `error_deg` are `null`, score 0.

The state machine advances on two inputs, both callable with synthetic values in
tests: `observe(axes, stamp)` for a decoded report and `tick(now)` for a read timeout.
It never reads the clock itself.

### Scoring

- `accuracy = max(0, 1 − error_deg / 45)` (45° or worse scores nothing).
- `speed = clamp((800 − reaction_ms) / 600, 0, 1)` (200 ms or faster is full marks,
  800 ms or slower scores nothing).
- `score = round(100 × (0.6 × accuracy + 0.4 × speed))`; a timeout scores 0.
- A rep is **clean** when `error_deg ≤ 22.5`, regardless of time.
- Session summary: `score` = rounded mean of rep scores, `best` = highest rep score,
  `median_reaction_ms` over non-timeout reps, `mean_error_deg` over non-timeout reps,
  `clean` count, `completed` count (results so far).

Example: 312 ms and 8° gives `0.6 × (1 − 8/45) + 0.4 × (800 − 312)/600 = 0.6 × 0.822
+ 0.4 × 0.813 = 0.819` → score 82.

The 60/40 weighting is a starting point recorded here as a builder decision; the
constants live in one place so they can be tuned after the user has tried a session.

### Live file

`controller-drill.json` in the monitor directory, written atomically with mode
`0o600` by reusing `controller.save_live`:

```json
{
  "running": true,
  "phase": "prompt",
  "error": null,
  "started_at": 1797412345.1,
  "updated_at": 1797412350.2,
  "geometry": "player",
  "reps": 20,
  "rep": 4,
  "pitch": {"width": 100.0, "height": 68.0},
  "current": {"x": 41.2, "y": 23.5},
  "players": [{"label": "2", "x": 20.4, "y": 21.8, "target": false},
              {"label": "7", "x": 50.8, "y": 33.1, "target": true}],
  "target": "7",
  "result": {"reaction_ms": 312.0, "error_deg": 8.0, "score": 82, "outcome": "clean"},
  "axes": {"x": 0.31, "y": 0.87},
  "summary": {"score": 78, "median_reaction_ms": 305.0, "mean_error_deg": 9.4,
              "clean": 3, "completed": 3, "best": 95}
}
```

- `rep` is the 1-based number of the rep currently shown or last shown; `index` is not
  used. `summary.completed` is the number of results recorded so far, so "rep 4/20"
  with `completed: 3` means rep 4 is in progress and three are done.
- During `waiting`, `current` is `null`, `players` is empty, and `target` and
  `result` are `null`.
- `axes` carries the live right stick so the pitch can draw the stick vector; the file
  is published immediately on prompt and result, and at 30 Hz while a rep is pending.
- `summary` is present from the first rep so the tab can render partial results, and it
  survives `complete`/`stopped` until a new session starts.

### Status and commands

- `status.json` gains `controller.drill` = `ControllerDrill.snapshot()`.
- New app command `{"action": "controller_drill", "enabled": true|false}`.
- Enabling the drill stops the input test first; enabling the input test stops the
  drill first. This is enforced in `Monitor.handle_commands`, so the UI cannot create
  two owners by accident.
- While the drill holds the interface, `describe()` reports the interface as free
  because the owner is this process (`self_owned`). The Training tab therefore treats
  `drill.running` as "claimed by this app", and only uses `blocked`/`owner` for other
  apps. Starting the drill while `blocked` is true is disabled.

### UI

A new **Training** tab (`macos/efootball-drill.swift`) rather than another card in the
Controller tab: the diagnostics tab stays a diagnostics tab, and the drill gets room
for a pitch.

```
┌ Cursor switch training ──────────────────────────── [Start drill] ┐
│ Player-oriented direction — flick toward the ring.                │
│                                                                   │
│   ○ 9           ○ 10           ○ 11            (attacking up)     │
│                                                                   │
│        ○ 8                          ◉ 7 (target)                  │
│                    ⬤ you (41, 24)                                 │
│   ○ 6         ○ 5           ○ 4                                   │
│                                                                   │
│   ○ 2      ○ 3                                     ○ 11          │
│                                                                   │
│ Switch to 7           rep 4/20     312 ms · 8° · 82  clean        │
│ median 305 ms · mean error 9.4° · clean 3/3 · score 78            │
└────────────────────────────────────────────────────────────────────┘
```

- The reader polls `controller-drill.json` at 60 Hz whenever the drill is running or
  was started from this tab, and at 1 Hz otherwise, so the first prompt is not missed.
- Start is disabled when no device is attached or the interface is busy, with the
  same owner message as the Controller tab. `Start drill` also works while the input
  test is running: the monitor stops that test first.
- Target ring in cyan, current player as a filled white dot, other teammates dim,
  stick vector drawn from the centre with a small dot at the tip.
- Result text is green for clean, orange for miss, grey for timeout.
- After rep 20 the card shows the session summary and an `Again` button.
- A one-line note: "Training reads the raw XInput interface. Close eFootball and any
  app using the controller before starting."

### Errors and edge cases

- libusb missing, controller absent, interface busy: publish `phase: "error"` with a
  sentence; `running: false`; the tab shows it and keeps Start disabled.
- Controller unplugged mid-session: one error, session ends, interface released.
- Start/stop spam: a second start while a thread is alive is ignored; stop joins for
  up to 1 s and always writes `running: false`.
- Stick already deflected at start or between reps: no prompt until it is neutral.
- Very fast flick that crosses and returns between reports: the crossing report still
  carries a direction and is used as the peak candidate; the neutral requirement uses
  later reports.
- Negative or non-XInput reports: ignored, as in `decode_report`.

## Testing

- Geometry: deterministic given a seed; ten unique labels; current player inside the
  own-half box and off-centre; target at least 18 units away and ≥ 12° from every
  other teammate's bearing; target differs from the previous label; coordinates stay
  inside the pitch.
- Math: `flick_metrics` returns the expected angle (0°, 45°, 90°, 180°) and magnitude;
  `rep_score` at boundary values (200 ms/0°, 800 ms/0°, 300 ms/45°, timeout).
- Summary: medians and means ignore timeouts; score is the mean of rep scores.
- State machine, driven with synthetic time and fake handles: a full rep (prompt →
  crossing → 50 ms sampling → result → neutral → next prompt), peak-vector selection
  when the crossing report is not the largest, neutral gating, timeout, complete after
  20 reps, disconnect error, repeated start, stop publishing `running: false`.
- Monitor: `controller_drill` command toggles the drill; enabling one mode disables
  the other; snapshot includes `drill`; close stops it.
- Hardware check: confirm the right stick's up direction reads positive in `axes`,
  run one real session, confirm reactions land in the 200–600 ms range and that a
  deliberately off-axis flick scores lower.
- Build: stage and install the app; the existing test suite keeps passing.

## Open decisions left to the builder

- Exact deadzone (0.5) and release (0.2) thresholds, after a hardware session.
- Whether to show a faint ball marker purely as context (no role in geometry).
- Rep count (20), sample window (50 ms), and the 5 s per-rep timeout; all constants,
  easy to change later.
