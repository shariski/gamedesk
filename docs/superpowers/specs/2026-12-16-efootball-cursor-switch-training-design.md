# Right-stick cursor switch training — design

Date: 2026-12-16 (revised: chained cursor switching; angle-first cone selection)
Status: awaiting approval

## Intent

eFootball's manual cursor change is performed by flicking the right stick toward a
teammate. The cursor moves to the **teammate with the best angle-plus-distance score inside its
direction cone and 40-unit selection range** (`separation + 0.5 × distance`; ties by
nearer distance), so a near player beats a far player on almost the same line while a
slightly farther but clearly better-aimed player can still win; a teammate directly
behind another on the same bearing therefore has to be reached in several flicks. With **Manual Cursor Change
Type = Player-oriented** the direction is measured from the player currently under the
cursor.

This feature turns that gesture into a measured drill. A target teammate is announced;
the player flicks, watches the cursor move to whichever teammate the drill's selection
model picks, and keeps flicking until the cursor reaches the target. Accuracy is the
precision of each flick, speed is the reaction to each prompt, and route efficiency
compares the hops actually taken with the shortest possible route.

The training is a standalone session on the raw XInput interface, the same path the
Controller test already uses. It is not an overlay and cannot run while eFootball
holds the controller.

## Goals

- A **Training** tab with a 20-rep drill: a full mini pitch, ten teammates, one target
  per rep, and a cursor that visibly moves from player to player.
- A selection model that reproduces the behaviour the user described: inside the cone
  and 40-unit selection range the teammate with the best angle-plus-distance score
  (`separation + 0.5 × distance`) wins, so a collinear near player still blocks and a
  close player beats a far player on the same lane; when the cone is empty, the nearest
  teammate within a fallback radius wins; otherwise the cursor does not move. Holding the stick longer has no extra effect and never
  skips an intervening player; players beyond the range are never selected directly.
- Measure per flick, at report rate: reaction time (last cursor landing or prompt →
  deadzone crossing) and direction error (flick angle vs the player who was actually
  selected). Require the stick to return to neutral between flicks.
- Measure per rep: hops taken, shortest possible hops (par), total time, and a score
  combining accuracy, speed, and route efficiency.
- Show the selected player after each flick, the hop count against par, and the session
  summary; make the model visible so the user can judge it against the game.
- Reuse the existing libusb seam, live-file pattern, monitor command, and tab
  structure; degrade gracefully when libusb, the controller, or the interface is
  unavailable.

## Non-goals

- No overlay during eFootball, no global input hooks, no injected input: the drill only
  reads the controller and needs the XInput interface to itself.
- No reading game state, game memory, Wine prefix, or anti-cheat. The drill knows only
  its own scene; it cannot see the real ball, the real formation, or the game's actual
  selection.
- No claim to reproduce Konami's exact algorithm. The cone and radius are an explicit
  model with published constants, shown in the UI so it can be tuned after a session.
- No difficulty levels, sound, leaderboards, accounts, or export. The session lives in
  the live file and the tab, never in match history.
- No version bump (same reasoning as the controller test: `research.py` hashes
  `__version__`, and the installer/`__init__` mismatch is pre-existing).

## Constraints

- Python standard library only; libusb through `ctypes` at
  `/opt/homebrew/lib/libusb-1.0.dylib`.
- XInput interface: class `0xFF`, subclass `0x5D`, protocol `0x01`; 20-byte reports
  (`0x00 0x14 ...`); right stick as signed int16 little-endian at offsets 10 (x) and
  12 (y), divided by 32767.
- The device reports only on state change. A stick movement produces a report
  immediately, so crossing detection has report-level precision; idle time produces no
  reports, which is why the drill loop ticks on a 50 ms read timeout. A stick held
  perfectly still before Start cannot be detected; the drill assumes neutral at Start
  and the tab asks for a centred stick.
- The drill and the passive controller test both claim interface 0, so they are
  mutually exclusive. Starting one stops the other.
- `prompt_at` and each cursor landing time are recorded when the state is published, so
  read-timeout jitter never enters a reaction time. The SwiftUI tab reads the live file
  at 60 Hz, adding at most ~17 ms of display delay, which is included in the measured
  reaction and documented.
- XInput Y is positive when the stick is pushed up; confirmed on the hardware with the
  Controller tab and the Training pitch before this revision.
- The selection model is calibrated to the user's description of the game: best
  angle-plus-distance score inside the cone and selection range
  (`separation + DISTANCE_WEIGHT × distance`, ties by nearest distance), nearest inside
  the fallback radius when the cone is empty. Constants are `CONE_DEG = 50`,
  `MAX_RANGE = 40`, `FALLBACK_RADIUS = 30`, `DISTANCE_WEIGHT = 0.5` pitch units (pitch
  is 100 x 68).

## Approaches considered

1. **Geometry only** — keep scoring a single flick against the target, but always place
   the target behind another teammate. Cheap, but the drill still rewards aiming
   through a blocker as if the cursor jumped there; it does not train the chained
   gesture at all.
2. **Full chain engine** (chosen) — every flick is resolved by the selection model, the
   cursor moves to the selected teammate, the next direction is measured from the new
   cursor position, and the rep ends only when the cursor reaches the target. Each
   flick is scored for precision and reaction, and the route is scored against the
   shortest possible hop count.
3. **Chain without per-flick scoring** — time and hop count only. Simpler, but drops the
   accuracy half of what the drill is for.

## Design

### Selection model

All bearings are measured from the current cursor player, `x` right, `y` up.

`resolve_selection(players, cursor_label, direction_xy) -> label | None`:

1. For every other player compute `distance` and `separation` = folded angle between the
   direction and the bearing to that player (`0–180`).
2. `cone = [p for p in others if separation <= CONE_DEG and distance <= MAX_RANGE]`; if
   non-empty, the selection is the player with the **smallest score**
   `separation + DISTANCE_WEIGHT × distance` (`DISTANCE_WEIGHT = 0.5`). Ties are broken
   by nearest distance, then by label order for determinism, so a nearer teammate on the
   same bearing still blocks a farther one and a near player beats a far player on the
   same lane. Players beyond `MAX_RANGE` are never selected directly.
3. Otherwise `near = [p for p in others if distance <= FALLBACK_RADIUS]`; if non-empty,
   the selection is the **nearest by distance**.
4. Otherwise `None`: the cursor does not move and the flick is recorded as a wasted hop.

The selected player becomes the cursor. The scene itself never moves; only the cursor
marker and the direction origin change. This is the player-oriented rule.

### Shortest route (par)

`reachable_hops(players, start_label, target_label)`:

- For each ordered pair `(P, Q)` there is an edge when aiming exactly at `Q` from `P`
  selects `Q` — i.e. `resolve_selection` with the direction `Q − P` returns `Q`. This
  captures the blocking case: if a nearer teammate sits inside the cone to `Q`, aiming
  at `Q` selects the blocker instead and the edge does not exist.
- Par is the BFS distance from the start player to the target over those edges.

Par is computed once when the rep's scene is built and published with the rep.

### Scene generation

- The pitch is `100 x 68` units. Ten teammates use the jittered 4-3-3 from the previous
  design (x/y jitter ±3 / ±2.5, clamped to `4–96` / `4–64`).
- The **start player** is a loose player in the team's own half (`x 20–80`, `y 8–42`),
  at least 14 units from every teammate, rounded to one decimal. It is labelled `start`
  in the live file and drawn as the initial cursor.
- Candidates are teammates reachable within `MAX_PAR = 3` hops. To keep the chained
  gesture in the drill, the target is chosen among fresh candidates with `par >= 2`
  when any exist; otherwise among the fresh candidates. The last `TARGET_COOLDOWN = 5`
  target labels are excluded from the candidate pool (when no fresh candidate remains,
  fall back to any candidate except the previous target), so a target cannot repeat
  within five reps while other reachable teammates exist.
- The scene is generated in Python and published (`start`, `players`, `target`, `par`);
  Swift never invents positions.

### Rep state machine

`DrillEngine` phases: `waiting`, `prompt`, `sampling`, `result`, `complete`; the
controller wrapper publishes `ready` while armed and listening for X, plus `stopped`
and `error`.

1. **Arm/Start** claims the interface and publishes `phase: "ready"`, `running: false`,
   then listens for a rising edge of the controller's X button (PlayStation Cross / Xbox A). Pressing X starts a
   session: the engine resets, publishes `running: true`, waits `0.6 s` with a neutral
   stick, then begins rep 1. A press that happened before the result (for example X
   still held) is not reused; X must be released and pressed again.
2. **begin_rep**: build the scene, set the cursor to `start`, `hops = 0`,
   `hop_started_at = now`, `prompt_at = now`, publish `prompt` and `par`.
3. **prompt**: on the first report with magnitude `>= 0.5`, record the crossing time
   (`reaction = crossing − hop_started_at`) and enter `sampling` for 50 ms.
4. **sampling**: keep the largest-magnitude report in the window, then resolve the
   selection from that peak vector. Record the hop (`from`, `to`, `reaction_ms`,
   `error_deg` = angle between the peak and the vector to `to`, or `null` when nothing
   was selected) and move the cursor to `to`.
   - `to == target`: finish the rep.
   - `to is None`: the cursor stays; `hops` increments so a wasted flick costs route
     efficiency; continue prompting from the same cursor.
   - otherwise: continue prompting from the new cursor with `hop_started_at = now`.
5. **Limits**: no crossing within 5 s of a prompt, or 15 s since the rep prompt, or
   `hops > MAX_HOPS` (8) ends the rep as `timeout` with score 0.
6. **result**: the rep result is published and stays on screen until the player presses
   X (rising edge) on the controller, so every rep can be reviewed. The stick must be
   neutral (below 0.2 held for 150 ms) before the next prompt begins; pressing X while
   deflected waits for neutral. There is no automatic between-rep delay. After rep 20
   the result also waits for X; pressing X publishes `complete` with `running: false`.
   While the Training tab stays visible the listener remains armed, so pressing X again
   starts a new session.
7. **Stop / leave**: publishes `stopped` (or keeps `complete`), releases the interface.
   Leaving the Training tab disarms the listener; a new Start/arm listens for X again.

Outcomes per rep: `clean` (target reached, `hops == par`, every flick error
`<= 22.5°`), `rough` (target reached otherwise), `timeout` (limits hit).

The state machine advances through `observe(axes, stamp, next_button=False)` and
`tick(now)` only; it never reads a clock. Both return whether the visible state changed.

### Scoring

Per flick:

- `accuracy = max(0, 1 − error_deg / 45)`; a flick that selected nothing scores 0.
- `speed = clamp((800 − reaction_ms) / 600, 0, 1)` (200 ms full, 800 ms zero).

Per rep:

- `accuracy` = mean over flicks; `speed` = mean over flicks.
- `route = par / max(hops, par)` (1.0 when the route was as short as possible; a wasted
  flick or a detour lowers it).
- `score = round(100 × (0.4 × accuracy + 0.3 × speed + 0.3 × route))`; a timeout scores
  0.

Session summary: `score` = rounded mean of rep scores, `best` = highest rep score,
`completed` = reps finished, `clean` = clean reps, `median_reaction_ms` and
`mean_error_deg` over all flicks (timeouts have no flicks and are ignored),
`mean_hops` over finished reps, `perfect_routes` = reps with `hops == par`.

Example: two flicks, 6° at 300 ms and 10° at 260 ms, `hops == par == 2`:
accuracy `(0.867 + 0.778)/2 = 0.822`, speed `(0.833 + 0.9)/2 = 0.867`, route `1.0`, so
`0.4 × 0.822 + 0.3 × 0.867 + 0.3 × 1.0 = 0.889` → score 89. The same rep with a third
flick gives route `2/3`, score 79.

### Live file

`controller-drill.json`, written atomically with mode `0o600` through
`controller.save_live`, serialised by one lock because the reader thread and `stop()`
can both publish:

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
  "start": {"label": "start", "x": 41.2, "y": 23.5},
  "current": {"label": "7", "x": 50.8, "y": 33.1},
  "path": [{"label": "start", "x": 41.2, "y": 23.5},
           {"label": "7", "x": 50.8, "y": 33.1}],
  "players": [{"label": "2", "x": 20.4, "y": 21.8, "target": false},
              {"label": "9", "x": 22.1, "y": 54.3, "target": true}],
  "target": "9",
  "hops": 1,
  "par": 2,
  "hop": {"index": 1, "from": "start", "to": "7", "reaction_ms": 312.0,
          "error_deg": 6.0, "outcome": "switch"},
  "result": null,
  "axes": {"x": 0.31, "y": 0.87},
  "summary": {"score": 78, "best": 95, "completed": 3, "clean": 2,
              "median_reaction_ms": 305.0, "mean_error_deg": 9.4,
              "mean_hops": 2.3, "perfect_routes": 1}
}
```

- `current` is the player under the cursor; before a hop it is the start player.
- `path` is the players visited this rep, in order, for the pitch trail.
- `hop` is the last resolved flick; `outcome` is `switch` or `none`.
- `result` appears when the rep ends: `{outcome, score, hops, par, duration_ms,
  reaction_ms, error_deg, max_error_deg}` where the times/errors are means over the
  rep's flicks and `max_error_deg` is the worst flick error (null when no flick).
- During `waiting`, `start`/`current`/`hop` are `null`, `players` and `path` are empty,
  `target` and `result` are `null`.
- Published immediately on prompt, each hop, and each result, and at 30 Hz in between.

### Status and commands

- `status.json` gains `controller.drill` = `ControllerDrill.snapshot()` with `running`,
  `phase`, `error`, `rep`, `reps`.
- App command `{"action": "controller_drill", "enabled": true|false}`: `true` arms the
  listener (`ready`, claims the interface and waits for X); `false` stops and releases it.
- Enabling the drill stops the input test first; enabling the input test stops the drill
  first, enforced in `Monitor.handle_commands`.
- While the drill holds the interface, `describe()` reports it free because the owner is
  this process; the tab treats `drill.running` as "claimed by this app" and uses
  `blocked`/`owner` only for other apps.

### UI

The **Training** tab keeps its layout: header with Start/Stop, status line, pitch card,
prompt/result line, summary cards. When the tab appears and the controller is free it
automatically sends the arm command; the header shows `Listening for X` while ready or
complete, and pressing X starts the session (or starts again after complete).

- The pitch draws the fixed teammates, the magenta target ring, the start marker, and
  the cursor as a filled yellow dot labelled `you` that moves after each hop. `path` is drawn
  as a faint polyline from the start through the visited players. The live stick vector
  is drawn from the cursor.
- While prompting: `Switch to 9 · par 2 hops` and `hop 1/2` if a hop already happened.
- After a hop: `→ 7 · 312 ms · 6°` with the hop number, coloured cyan for `switch`,
  grey for `none`.
- Rep result: `1.24 s · 2/2 hops · score 89` with `clean`/`rough`/`timeout` colouring;
  when the outcome is `rough`, the label also gives the reason (`max flick error 31°`,
  `wasted flick`, or the hop count when above par). The result stays until X is pressed;
  the hint says `Review the result — press X for next rep` (or `to finish` after rep 20).
- Summary card adds `mean hops` and `perfect routes`.
- When not listening (for example stopped or an error), `Start drill` arms the listener
  and is disabled when no device is attached or another app owns the interface; it also
  works while the input test is running, because the monitor stops that test first.
- A caption states that Training reads the raw XInput interface, that eFootball must be
  closed, and that the cone/radius are a model of the game, not the game itself.

### Errors and edge cases

- libusb missing, controller absent, interface busy: `phase: "error"` with a sentence,
  `running: false`, Start stays disabled.
- Controller unplugged mid-session: one error, session ends, interface released.
- Start/stop spam: a second start while a thread is alive is ignored; stop joins for up
  to 1 s.
- Stick already deflected at start or between flicks: no prompt until neutral.
- A flick that selects nothing: recorded as a wasted hop, cursor unchanged, time lost.
- Very fast flick that crosses and returns between reports: the crossing report still
  provides the peak candidate.
- Negative or non-XInput reports are ignored, as in `decode_report`.

## Testing

- Selection model: a farther better-aligned player inside the cone and range beats a
  nearer off-axis player, but a nearer player beats a far nearly collinear one; a nearer
  collinear player still blocks; a farther player beyond 40 units is not selected
  directly even when best aligned; empty cone falls back to the nearest within the
  radius; empty cone and radius returns `None`; ties are deterministic.
- Route: a scene with a blocker has `par == 2`; a clear scene has `par == 1`; par is the
  BFS distance and is None when unreachable.
- Scene: deterministic per seed, ten unique labels, coordinates on the pitch, start in
  the own half and away from teammates, target differs from the previous rep, target
  prefers `par >= 2` when available.
- Engine, with injected time and fake handles: a two-hop rep moves the cursor, records
  both hops, and completes with `hops == par`; a wasted flick increments hops and does
  not move the cursor; an extra hop lowers the route term; a per-flick timeout, a
  15 s rep cap, and the 8-hop cap each end the rep as `timeout`; completion after 20
  reps; disconnect error; repeated start; stop publishing `running: false`.
- Wiring: a scripted report payload is decoded and scored against the published
  geometry (right stick only).
- Monitor: the drill command toggles the drill, the modes are mutually exclusive, the
  snapshot carries `drill`, close stops it.
- Build: the app stages and installs; the full suite stays green.
- Hardware: the user runs one session and judges the model. Constants are tuned from
  that feedback, not from guesses.

## Open decisions left to the builder

- Tune `CONE_DEG` and `FALLBACK_RADIUS` from the user's session. If the cursor does not
  follow the game, only these constants and `resolve_selection` change.
- Whether to reveal `par` before the rep or only after (design says before, because it
  teaches the route).
- Whether the fallback radius should also be capped by angle (start with none).
- `MAX_PAR = 3`, `MAX_HOPS = 8`, `REP_SECONDS = 15`, the 40/30/30 weights, 20 reps and
  the 50 ms sampling window are starting constants, all in one place.
