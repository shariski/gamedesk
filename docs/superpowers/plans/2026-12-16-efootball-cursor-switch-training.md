# Cursor Switch Training Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a measured right-stick cursor-switch drill (20 reps, reaction time + direction error + combined score) as a Training tab in eFootball Net.

**Architecture:** A new stdlib-only `efootball_net/drill.py` holds pure geometry/scoring helpers, a `DrillEngine` state machine driven by `observe(axes, stamp)` / `tick(now)`, and a `ControllerDrill` reader wrapper that claims the XInput interface, publishes `controller-drill.json`, and mirrors `ControllerTester`'s lifecycle. The monitor exposes a `controller_drill` command and a `drill` status block, mutually exclusive with the input test. A new SwiftUI file `macos/efootball-drill.swift` renders the pitch from the live file.

**Tech Stack:** Python 3.10+ standard library (`ctypes`, `threading`, `statistics`, `math`, `random`), libusb-1.0 via Homebrew, SwiftUI, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-16-efootball-cursor-switch-training-design.md`

## Global Constraints

- Python dependencies stay standard library only. libusb is loaded at runtime by `/opt/homebrew/lib/libusb-1.0.dylib`; a missing library degrades to an error state, never raises into the monitor.
- No screen capture, no global input hooks, no game memory or Wine prefix access, no injected input. The drill only reads the controller.
- All user-facing strings are English.
- Tests run with `python3 -m unittest discover -s tests -p 'test_efootball*.py' -v`; the new test file must be `tests/test_efootball_drill.py`.
- Drill constants: 20 reps, deadzone `0.5`, release `0.2`, neutral hold `0.15 s`, first prompt after `0.6 s`, between-rep delay `0.4–0.8 s`, per-rep timeout `5.0 s`, peak sample window `0.05 s`, read timeout `50 ms`, live publish `30 Hz`.
- Geometry: current player at `(0,0)`, `x` right, `y` up; ten sectors at `18, 54, 90, 126, 162, 198, 234, 270, 306, 342` degrees, jitter `±8°`, distance `170–390`; labels `2`–`11`.
- Scoring: `accuracy = max(0, 1 - error/45)`, `speed = clamp((800 - reaction_ms)/600, 0, 1)`, `score = round(100 × (0.6×accuracy + 0.4×speed))`; clean when `error ≤ 22.5`; timeout scores 0 with null reaction/error.
- Do not bump `__version__`, `CFBundleShortVersionString`, or `CFBundleVersion`.
- This repository is a git repo on `main`; each task ends with a commit.

## Review Focus

- **Stick already deflected at start or between reps**: expects no prompt until the stick is neutral, never a phantom rep. Tested in Task 2.
- **Very fast flick that crosses and returns between reports**: expects the crossing report to still score, not a timeout. Tested in Task 2.
- **Controller unplugged mid-rep**: expects one error line, `running: false`, interface released, monitor still alive. Tested in Task 3.
- **App quit mid-drill**: expects `controller-drill.json` to end with `running: false` and the interface released when the monitor closes. Tested in Task 3 (stop) and Task 4 (close).
- **eFootball owning the interface**: expects the Training tab to keep the device details, name the owner, and disable Start. Tested in Task 5 (Start disabled) plus Task 4 (status fields).

---

### Task 1: Geometry, angle math, scoring, and summary

**Files:**
- Create: `efootball_net/drill.py`
- Test: `tests/test_efootball_drill.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `LAYOUT_LABELS = ('2', '3', '4', '5', '6', '7', '8', '9', '10', '11')`
  - `PITCH_WIDTH = 100.0`, `PITCH_HEIGHT = 68.0`
  - `FORMATION = (('2', 20, 22), ('3', 38, 17), ('4', 62, 17), ('5', 80, 22), ('6', 32, 38), ('7', 50, 32), ('8', 68, 38), ('9', 22, 54), ('10', 50, 60), ('11', 78, 54))`
  - `make_scene(rng, previous=None) -> dict` with keys `current` (`{'x','y'}`), `players` (10 × `{'label','x','y'}`), `target` (`str`); all coordinates rounded to 1 decimal
  - `bearing(x, y) -> float` in `[0, 360)`
  - `flick_error(target_xy, flick_xy) -> float` in `[0, 180]`, 1 decimal
  - `magnitude(xy) -> float`, 3 decimals
  - `rep_score(reaction_ms, error_deg) -> int`
  - `is_clean(error_deg) -> bool`
  - `summarize(results) -> dict` with `score`, `best`, `median_reaction_ms`, `mean_error_deg`, `clean`, `completed`

- [ ] **Step 1: Write the failing tests**

```python
"""Cursor switch drill geometry, scoring, engine, and live file behaviour."""
import math
import random
import unittest

from efootball_net import drill


class SceneTests(unittest.TestCase):
    def test_current_player_is_off_centre_in_the_own_half(self):
        scene = drill.make_scene(random.Random(5))
        self.assertGreaterEqual(scene['current']['x'], 20)
        self.assertLessEqual(scene['current']['x'], 80)
        self.assertGreaterEqual(scene['current']['y'], 8)
        self.assertLessEqual(scene['current']['y'], 42)
        self.assertNotEqual((scene['current']['x'], scene['current']['y']), (50.0, 34.0))
        self.assertEqual([player['label'] for player in scene['players']], list(drill.LAYOUT_LABELS))
        self.assertIn(scene['target'], [player['label'] for player in scene['players']])

    def test_teammates_stay_on_the_pitch(self):
        for seed in range(8):
            for player in drill.make_scene(random.Random(seed))['players']:
                self.assertTrue(4 <= player['x'] <= 96)
                self.assertTrue(4 <= player['y'] <= 64)

    def test_target_is_usually_a_distant_teammate(self):
        for seed in range(12):
            scene = drill.make_scene(random.Random(seed))
            current = scene['current']
            target = next(player for player in scene['players'] if player['label'] == scene['target'])
            distance = math.hypot(target['x'] - current['x'], target['y'] - current['y'])
            farthest = max(math.hypot(player['x'] - current['x'], player['y'] - current['y'])
                           for player in scene['players'])
            if farthest >= 18:
                self.assertGreaterEqual(distance, 18)

    def test_target_prefers_a_clear_direction(self):
        for seed in range(12):
            scene = drill.make_scene(random.Random(seed))
            current = scene['current']

            def bearing_to(player):
                return drill.bearing(player['x'] - current['x'], player['y'] - current['y'])

            def separation(player):
                angle = bearing_to(player)
                return min(abs((angle - bearing_to(other) + 180) % 360 - 180)
                           for other in scene['players'] if other is not player)

            distant = [player for player in scene['players']
                       if math.hypot(player['x'] - current['x'], player['y'] - current['y']) >= 18]
            clear = [player for player in distant if separation(player) >= 11.9]
            target = next(player for player in scene['players'] if player['label'] == scene['target'])
            if clear:
                self.assertIn(target, clear)

    def test_scene_avoids_the_previous_target(self):
        self.assertNotEqual(drill.make_scene(random.Random(2), previous='2')['target'], '2')

    def test_scene_is_reproducible_for_a_seed(self):
        self.assertEqual(drill.make_scene(random.Random(11)), drill.make_scene(random.Random(11)))

    def test_bearing_speaks_degrees_counter_clockwise_from_right(self):
        self.assertAlmostEqual(drill.bearing(1, 0), 0.0)
        self.assertAlmostEqual(drill.bearing(0, 1), 90.0)
        self.assertAlmostEqual(drill.bearing(-1, 0), 180.0)
        self.assertAlmostEqual(drill.bearing(0, -1), 270.0)


class FlickTests(unittest.TestCase):
    def test_error_for_cardinal_and_diagonal_flicks(self):
        self.assertEqual(drill.flick_error((0, 1), (0, 1)), 0.0)
        self.assertAlmostEqual(drill.flick_error((0, 1), (1, 1)), 45.0)
        self.assertAlmostEqual(drill.flick_error((0, 1), (1, 0)), 90.0)
        self.assertAlmostEqual(drill.flick_error((0, 1), (0, -1)), 180.0)
        self.assertAlmostEqual(drill.flick_error((1, 0), (-1, 1)), 135.0)

    def test_magnitude_of_a_half_vector(self):
        self.assertAlmostEqual(drill.magnitude((0.3, 0.4)), 0.5)


class ScoreTests(unittest.TestCase):
    def test_score_boundaries(self):
        self.assertEqual(drill.rep_score(200, 0), 100)
        self.assertEqual(drill.rep_score(800, 0), 60)
        self.assertEqual(drill.rep_score(300, 45), 33)
        self.assertEqual(drill.rep_score(1000, 90), 0)
        self.assertEqual(drill.rep_score(None, None), 0)

    def test_clean_boundary(self):
        self.assertTrue(drill.is_clean(22.5))
        self.assertFalse(drill.is_clean(22.6))


class SummaryTests(unittest.TestCase):
    def test_summary_ignores_timeouts_in_timing_but_not_in_score(self):
        results = [
            {'reaction_ms': 300.0, 'error_deg': 10.0, 'score': 80, 'outcome': 'clean'},
            {'reaction_ms': 400.0, 'error_deg': 20.0, 'score': 60, 'outcome': 'clean'},
            {'reaction_ms': None, 'error_deg': None, 'score': 0, 'outcome': 'timeout'},
            {'reaction_ms': 500.0, 'error_deg': 30.0, 'score': 40, 'outcome': 'miss'},
        ]
        summary = drill.summarize(results)
        self.assertEqual(summary['completed'], 4)
        self.assertEqual(summary['clean'], 2)
        self.assertEqual(summary['score'], 45)
        self.assertEqual(summary['best'], 80)
        self.assertEqual(summary['median_reaction_ms'], 400.0)
        self.assertEqual(summary['mean_error_deg'], 20.0)

    def test_empty_summary(self):
        summary = drill.summarize([])
        self.assertEqual(summary['completed'], 0)
        self.assertEqual(summary['clean'], 0)
        self.assertEqual(summary['score'], 0)
        self.assertEqual(summary['best'], 0)
        self.assertIsNone(summary['median_reaction_ms'])
        self.assertIsNone(summary['mean_error_deg'])
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m unittest tests.test_efootball_drill -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'efootball_net.drill'`.

- [ ] **Step 3: Implement the helpers in `efootball_net/drill.py`**

- `make_scene(rng, previous=None)`:
  1. Teammates: for each `(label, x, y)` in `FORMATION`, `x + rng.uniform(-3, 3)` and `y + rng.uniform(-2.5, 2.5)`, clamped to `4–96` / `4–64`, rounded to 1 decimal.
  2. Current player: `x = rng.uniform(20, 80)`, `y = rng.uniform(8, 42)`, rounded; retry up to 40 times while any teammate is within 14 units, then keep the last candidate.
  3. Candidates: every teammate except `previous` whose distance from the current player is `≥ 18`. When that set is empty, every teammate except `previous`.
  4. For each candidate, compute its minimum bearing separation (folded to `0–180`) to every other teammate, using the rounded coordinates.
  5. Target: `rng.choice` among candidates whose separation is `≥ 12`; when none qualifies, `rng.choice` among all candidates.
  5. Return `{'current': current, 'players': players, 'target': target}`.
- `bearing`: `degrees(atan2(y, x)) % 360`.
- `flick_error(target_xy, flick_xy)`: difference of the two bearings, folded into `[0, 180]`, `round(..., 1)`.
- `magnitude`: `round(hypot(x, y), 3)`.
- `rep_score`: `None` → `0`; else `round(100 * (0.6 * accuracy + 0.4 * speed))` with the Global Constraints formulas.
- `is_clean`: `error is not None and error <= 22.5`.
- `summarize`: `clean = sum(outcome == 'clean')`, `best = max(scores, default=0)`, `score = round(mean(scores))`, median/mean over results whose `reaction_ms` is not `None` rounded to 1 decimal, `completed = len(results)`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_drill -v`
Expected: PASS (13 tests).

- [ ] **Step 5: Commit**

```bash
git add efootball_net/drill.py tests/test_efootball_drill.py
git commit -m "Measure cursor switch geometry, flick error, and drill scoring"
```

---

### Task 2: `DrillEngine` state machine

**Files:**
- Modify: `efootball_net/drill.py`
- Test: `tests/test_efootball_drill.py`

**Interfaces:**
- Consumes: `make_layout`, `choose_target`, `flick_error`, `magnitude`, `rep_score`, `is_clean`, `summarize`.
- Produces:
  - `class DrillEngine(rng=None, reps=20)` with `reset(now: float) -> None`, `observe(axes: tuple[float, float], stamp: float) -> bool`, `tick(now: float) -> bool`, `state() -> dict`.
  - `state()` keys: `phase` ∈ `waiting|prompt|sampling|result|complete`, `rep` (1-based, 0 before the first), `reps`, `current` (`{'x','y'}` of the active player), `players` (list of `{label,x,y,target}` or empty), `target`, `result`, `axes` (`{'x','y'}` rounded to 3), `summary`.
  - `result` is `None` or `{'reaction_ms', 'error_deg', 'score', 'outcome'}` with `outcome` ∈ `clean|miss|timeout`.

- [ ] **Step 1: Write the failing tests**

```python
class FixedRandom:
    """Uniform returns the midpoint; choice returns the first candidate."""

    def uniform(self, low, high):
        return (low + high) / 2

    def choice(self, items):
        return items[0]


class EngineTests(unittest.TestCase):
    def make(self):
        engine = drill.DrillEngine(rng=FixedRandom())
        engine.reset(1000.0)
        return engine

    def target_vector(self, engine):
        state = engine.state()
        current = state['current']
        player = next(player for player in state['players'] if player['label'] == state['target'])
        dx, dy = player['x'] - current['x'], player['y'] - current['y']
        length = math.hypot(dx, dy)
        return dx / length, dy / length

    def test_first_prompt_waits_for_the_delay(self):
        engine = self.make()
        engine.tick(1000.59)
        self.assertEqual(engine.state()['phase'], 'waiting')
        engine.tick(1000.61)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['rep'], 1)
        self.assertEqual(len(state['players']), 10)
        self.assertIsNotNone(state['target'])

    def test_crossing_scores_after_the_peak_window(self):
        engine = self.make()
        engine.tick(1000.61)
        vector = self.target_vector(engine)
        engine.observe(vector, 1000.91)
        self.assertEqual(engine.state()['phase'], 'sampling')
        engine.tick(1000.96)
        result = engine.state()['result']
        self.assertEqual(result['outcome'], 'clean')
        self.assertAlmostEqual(result['reaction_ms'], 300.0, places=1)
        self.assertEqual(result['error_deg'], 0.0)
        self.assertEqual(result['score'], 93)

    def test_peak_vector_beats_the_crossing_report(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.observe((0.5, 0.0), 1000.91)      # partial, wrong direction
        engine.observe((0.0, 1.0), 1000.92)      # actual peak toward the target
        engine.tick(1000.96)
        result = engine.state()['result']
        self.assertEqual(result['error_deg'], 0.0)
        self.assertEqual(result['outcome'], 'clean')

    def test_neutral_release_schedules_the_next_rep(self):
        engine = self.make()
        engine.tick(1000.61)
        vector = self.target_vector(engine)
        engine.observe(vector, 1000.91)
        engine.tick(1000.96)
        engine.observe((0.0, 0.0), 1001.0)
        engine.tick(1001.2)
        self.assertEqual(engine.state()['phase'], 'waiting')
        engine.tick(1001.79)
        self.assertEqual(engine.state()['phase'], 'waiting')
        engine.tick(1001.81)
        self.assertEqual(engine.state()['rep'], 2)

    def test_held_stick_blocks_the_next_prompt(self):
        engine = self.make()
        engine.tick(1000.61)
        vector = self.target_vector(engine)
        engine.observe(vector, 1000.91)
        engine.tick(1000.96)
        engine.observe(vector, 1001.0)           # never released
        for now in (1001.2, 1001.8, 1002.4, 1003.0):
            engine.tick(now)
        self.assertEqual(engine.state()['phase'], 'result')

    def test_timeout_records_a_zero_rep(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.tick(1005.62)
        result = engine.state()['result']
        self.assertEqual(result['outcome'], 'timeout')
        self.assertIsNone(result['reaction_ms'])
        self.assertIsNone(result['error_deg'])
        self.assertEqual(result['score'], 0)

    def test_twentieth_rep_completes_the_session(self):
        engine = self.make()
        now = 1000.61
        engine.tick(now)
        for rep in range(1, 21):
            vector = self.target_vector(engine)
            engine.observe(vector, now + 0.3)
            engine.tick(now + 0.36)
            now += 0.36
            if rep == 20:
                break
            engine.observe((0.0, 0.0), now)
            engine.tick(now + 0.2)
            now += 0.2
            engine.tick(now + 0.61)
            now += 0.61
        state = engine.state()
        self.assertEqual(state['phase'], 'complete')
        self.assertEqual(state['summary']['completed'], 20)
        self.assertEqual(state['summary']['score'], 93)

    def test_deflected_stick_before_the_first_prompt_delays_it(self):
        engine = self.make()
        engine.observe((0.0, 1.0), 1000.1)
        engine.tick(1000.61)
        self.assertEqual(engine.state()['phase'], 'waiting')
        engine.observe((0.0, 0.0), 1000.7)
        engine.tick(1000.71)
        self.assertEqual(engine.state()['phase'], 'prompt')

    def test_fast_flick_that_returns_immediately_still_scores(self):
        engine = self.make()
        engine.tick(1000.61)
        vector = self.target_vector(engine)
        engine.observe(vector, 1000.85)
        engine.observe((0.0, 0.0), 1000.86)
        engine.tick(1000.91)
        result = engine.state()['result']
        self.assertEqual(result['outcome'], 'clean')
        self.assertEqual(result['error_deg'], 0.0)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_efootball_drill.EngineTests -v`
Expected: FAIL with `AttributeError: module 'efootball_net.drill' has no attribute 'DrillEngine'`.

- [ ] **Step 3: Implement `DrillEngine` in `efootball_net/drill.py`**

- Constants: `DEADZONE = 0.5`, `RELEASE = 0.2`, `NEUTRAL_SECONDS = 0.15`, `FIRST_DELAY = 0.6`, `PROMPT_DELAY = (0.4, 0.8)`, `REP_TIMEOUT = 5.0`, `SAMPLE_SECONDS = 0.05`, `DRILL_REPS = 20`.
- `reset(now)`: clear results, `rep = 0`, `phase = 'waiting'`, `players = []`, `target = None`, `result = None`, `axes = {'x': 0.0, 'y': 0.0}`, `neutral_since = now`, `next_prompt_at = now + FIRST_DELAY`, `crossing = None`, `peak = None`.
- `observe(axes, stamp)`: store rounded axes. In `prompt`, when `magnitude >= DEADZONE`: record `crossing = (stamp, axes, magnitude)`, `peak = crossing`, `reaction = stamp - prompt_at`, `phase = 'sampling'`, `sampling_until = stamp + SAMPLE_SECONDS`. In `sampling`, replace `peak` when the new magnitude is larger. In `waiting`/`result`, set `neutral_since = stamp` when `magnitude < RELEASE`, else `neutral_since = None`. Return `False` (prompt/result publishing is driven by `tick` and the wrapper).
- `tick(now)`: finalize `sampling` when `now >= sampling_until`; record a timeout when in `prompt` for `REP_TIMEOUT`; in `result`, when `neutral_since` is set and held `NEUTRAL_SECONDS` and no next prompt is scheduled, set `next_prompt_at = now + rng.uniform(*PROMPT_DELAY)` and `phase = 'waiting'`; in `waiting`, when `now >= next_prompt_at` and `neutral_since` is not None, `begin_rep(now)`. Return `True` when the visible state changed.
- `begin_rep(now)`: `rep += 1`, `scene = make_scene(self.rng, self.previous_target)`, store `current`, mark `target` on the matching player, `previous_target = scene['target']`, `prompt_at = now`, `phase = 'prompt'`, clear `result`/`crossing`/`peak`/`neutral_since`/`next_prompt_at`.
- `finish_rep(now)`: error from the peak vector to the target vector, `outcome = 'clean' if is_clean(error) else 'miss'`, append the result with `reaction_ms = round(reaction * 1000, 1)`. Then set `neutral_since = now` when the current stored axes magnitude is below `RELEASE`, else `None`; `phase = 'complete'` when `rep == reps`, else `'result'`.
- `timeout_rep(now)`: append `{'reaction_ms': None, 'error_deg': None, 'score': 0, 'outcome': 'timeout'}` with the same neutral/complete handling.
- `state()`: return the documented dict (including `current`), `summary = summarize(self.results)`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_drill.EngineTests -v`
Expected: PASS (9 tests).

- [ ] **Step 5: Commit**

```bash
git add efootball_net/drill.py tests/test_efootball_drill.py
git commit -m "Run the cursor switch rep state machine from raw stick reports"
```

---

### Task 3: `ControllerDrill` reader loop and live file

**Files:**
- Modify: `efootball_net/drill.py`
- Test: `tests/test_efootball_drill.py`

**Interfaces:**
- Consumes: `DrillEngine`, `controller.Library`, `controller.decode_report`, `controller.busy_message`, `controller.save_live`, `controller.ControllerUnavailable`, `controller.ControllerBusy`.
- Produces: `class ControllerDrill(directory, library=None, rng=None, reps=20)` with `start()`, `stop()`, `set_enabled(bool)`, `snapshot() -> dict`, `close()`. The live file is `Path(directory) / 'controller-drill.json'` with the keys documented in the spec, including `pitch` (`{'width','height'}`) and `current` (`{'x','y'}`).

- [ ] **Step 1: Write the failing tests**

```python
import json
from pathlib import Path
import tempfile
import threading
import time

from efootball_net import controller


def fake_device():
    return {'vendor_id': 0x3537, 'product_id': 0x103D, 'speed': 'high',
            'interface_number': 0, 'interface_class': 0xFF,
            'interface_subclass': 0x5D, 'interface_protocol': 0x01,
            'endpoint': 0x82, 'packet_size': 32, 'binterval': 1, 'endpoints': [0x82]}


class FakeLibrary:
    def __init__(self, devices=None, handle=None, error=None):
        self.found = list(devices if devices is not None else [fake_device()])
        self.handle = handle or FakeHandle()
        self.error = error

    def available(self):
        return True

    def devices(self):
        if self.error:
            raise self.error
        return self.found

    def speed(self, device):
        return device['speed']

    def open(self, device, interface_number):
        return self.handle


class FakeHandle:
    def __init__(self, error=None):
        self.error = error
        self.closed = False

    def read(self, timeout_ms):
        time.sleep(0.005)
        if self.error:
            raise self.error
        return None

    def close(self):
        self.closed = True


class DrillTesterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.live = self.directory / 'controller-drill.json'

    def tearDown(self):
        self.temporary.cleanup()

    def wait_for(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_start_publishes_a_waiting_session_and_stop_clears_running(self):
        handle = FakeHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        self.assertEqual(tester.snapshot()['phase'], 'idle')
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live.exists()))
        self.assertTrue(self.wait_for(lambda: json.loads(self.live.read_text())['phase'] == 'waiting'))
        data = json.loads(self.live.read_text())
        self.assertTrue(data['running'])
        self.assertEqual(data['geometry'], 'player')
        self.assertEqual(data['reps'], 20)
        tester.stop()
        data = json.loads(self.live.read_text())
        self.assertFalse(data['running'])
        self.assertEqual(data['phase'], 'stopped')
        self.assertTrue(handle.closed)

    def test_busy_interface_publishes_the_owner_message(self):
        class Busy(FakeLibrary):
            def open(self, device, interface_number):
                raise controller.ControllerBusy(controller.busy_message('winedevice'))

        tester = drill.ControllerDrill(self.directory, Busy())
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live.exists()))
        self.assertTrue(self.wait_for(lambda: json.loads(self.live.read_text())['phase'] == 'error'))
        data = json.loads(self.live.read_text())
        self.assertFalse(data['running'])
        self.assertIn('winedevice', data['error'])

    def test_disconnect_publishes_one_error_and_releases_the_handle(self):
        handle = FakeHandle(controller.ControllerUnavailable('The controller was disconnected.'))
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: json.loads(self.live.read_text())['phase'] == 'error'))
        self.assertFalse(tester.snapshot()['running'])
        self.assertIn('disconnected', tester.snapshot()['error'])
        self.assertTrue(handle.closed)

    def test_repeated_start_does_not_create_a_second_reader(self):
        tester = drill.ControllerDrill(self.directory, FakeLibrary())
        self.addCleanup(tester.close)
        tester.start()
        tester.start()
        self.assertEqual(sum(1 for thread in threading.enumerate()
                             if thread.name.startswith('controller-drill')), 1)

    def test_missing_controller_degrades_to_an_error(self):
        tester = drill.ControllerDrill(self.directory, FakeLibrary(devices=[]))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: json.loads(self.live.read_text())['phase'] == 'error'))
        self.assertIn('No XInput controller', tester.snapshot()['error'])
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_efootball_drill.DrillTesterTests -v`
Expected: FAIL with `AttributeError: module 'efootball_net.drill' has no attribute 'ControllerDrill'`.

- [ ] **Step 3: Implement `ControllerDrill`**

- Constants: `DRILL_READ_TIMEOUT_MS = 50`, `PUBLISH_INTERVAL = 1 / 30`.
- `__init__`: store directory/library/rng/reps; `live_path = directory / 'controller-drill.json'`; `thread = None`, `stop_event = threading.Event()`, `active = False`, `error = None`, `started_at = None`, `phase_override = None`, `engine = DrillEngine(...)`, `last_publish = 0.0`, `published = {'running': False, 'phase': 'idle', ...}` with the spec's empty values.
- `start()`: return when a thread is alive; clear stop event/error/override; new `DrillEngine` with the configured rng and reps; `started_at = time.time()`; spawn `threading.Thread(target=self.run, name='controller-drill', daemon=True)`.
- `run()`: build `Library()` when none injected; `devices()`; raise `ControllerUnavailable('No XInput controller is attached. Connect the controller by USB.')` when empty; `device = devices[0]`; `handle = library.open(...)`; `active = True`; `engine.reset(self.clock())`; publish force; loop while not stop: `payload = handle.read(DRILL_READ_TIMEOUT_MS)`, `stamp = clock()`; on payload decode and feed `engine.observe((state['axes']['right_x'], state['axes']['right_y']), stamp)`; always `engine.tick(stamp)`; on `phase == 'complete'` publish force and break; otherwise publish force when the engine changed its visible state, else publish when `stamp - last_publish >= PUBLISH_INTERVAL`. Catch `ControllerBusy` → error message, `ControllerUnavailable` → its text, other exceptions → prefixed sentence. `finally`: close the handle, `active = False`, publish force.
- `finish(message)`: `error = message`, `phase_override = 'error'`, `active = False`, publish force.
- `stop()`: return when `started_at is None`; `active = False`, set the event, join 1 s unless current thread, `thread = None`; when the engine phase is not `complete`, `phase_override = 'stopped'`; publish force.
- `publish(force=False)`: throttle by `clock()`; merge `{'running': active, 'phase': phase_override or state['phase'], 'error', 'started_at', 'updated_at': time.time(), 'geometry': 'player', 'pitch': {'width': PITCH_WIDTH, 'height': PITCH_HEIGHT}}` with the engine state (`reps`, `rep`, `current`, `players`, `target`, `result`, `axes`, `summary`); write with `controller.save_live`.
- `snapshot()`: return a copy of `published`. `set_enabled` / `close` mirror `ControllerTester`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_drill.DrillTesterTests -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add efootball_net/drill.py tests/test_efootball_drill.py
git commit -m "Publish the cursor switch drill from the XInput reader thread"
```

---

### Task 4: Monitor command and status

**Files:**
- Modify: `efootball_net/monitor.py` (imports line 19, `__init__` lines 71-74, `handle_commands` lines 203-232, `snapshot` line 422, `close` lines 471-477)
- Test: `tests/test_efootball_drill.py`

**Interfaces:**
- Consumes: `drill.ControllerDrill`.
- Produces: `status.json` key `controller.drill`; app command `{'action': 'controller_drill', 'enabled': bool}`; mutual exclusion with `controller_test`.

- [ ] **Step 1: Write the failing tests**

```python
from efootball_net import monitor as monitor_module
from unittest.mock import MagicMock


class MonitorDrillTests(unittest.TestCase):
    def make_monitor(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        monitor = monitor_module.Monitor(temporary.name)
        self.addCleanup(monitor.close)
        return monitor

    def test_snapshot_carries_the_drill_block(self):
        monitor = self.make_monitor()
        monitor.controller = MagicMock(spec=controller.ControllerTester)
        monitor.controller.snapshot.return_value = {'running': False}
        monitor.drill = MagicMock(spec=drill.ControllerDrill)
        monitor.drill.snapshot.return_value = {'running': False, 'phase': 'idle'}
        state = monitor.snapshot()
        self.assertEqual(state['controller']['drill']['phase'], 'idle')

    def test_enabling_the_drill_stops_the_input_test_first(self):
        monitor = self.make_monitor()
        monitor.controller = MagicMock(spec=controller.ControllerTester)
        monitor.controller.snapshot.return_value = {}
        monitor.drill = MagicMock(spec=drill.ControllerDrill)
        monitor.drill.snapshot.return_value = {}
        monitor.commands.put({'action': 'controller_drill', 'enabled': True})
        monitor.handle_commands()
        monitor.controller.stop.assert_called_once_with()
        monitor.drill.set_enabled.assert_called_once_with(True)

    def test_enabling_the_input_test_stops_the_drill_first(self):
        monitor = self.make_monitor()
        monitor.controller = MagicMock(spec=controller.ControllerTester)
        monitor.controller.snapshot.return_value = {}
        monitor.drill = MagicMock(spec=drill.ControllerDrill)
        monitor.drill.snapshot.return_value = {}
        monitor.commands.put({'action': 'controller_test', 'enabled': True})
        monitor.handle_commands()
        monitor.drill.stop.assert_called_once_with()
        monitor.controller.set_enabled.assert_called_once_with(True)

    def test_close_stops_the_drill(self):
        monitor = self.make_monitor()
        monitor.controller = MagicMock(spec=controller.ControllerTester)
        monitor.controller.snapshot.return_value = {}
        monitor.drill = MagicMock(spec=drill.ControllerDrill)
        monitor.drill.snapshot.return_value = {}
        monitor.close()
        monitor.drill.close.assert_called_once_with()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_efootball_drill.MonitorDrillTests -v`
Expected: FAIL with `AttributeError: 'Monitor' object has no attribute 'drill'`.

- [ ] **Step 3: Implement**

- `from . import drill as drill_module` next to the controller import.
- In `__init__`: `self.drill = drill_module.ControllerDrill(self.directory)`.
- `handle_commands`:

```python
elif action == 'controller_test' and isinstance(command.get('enabled'), bool):
    if command['enabled']:
        self.drill.stop()
    self.controller.set_enabled(command['enabled'])
elif action == 'controller_drill' and isinstance(command.get('enabled'), bool):
    if command['enabled']:
        self.controller.stop()
    self.drill.set_enabled(command['enabled'])
```

- `snapshot()`: `'controller': {**self.controller_status, 'test': self.controller.snapshot(), 'drill': self.drill.snapshot()}`.
- `close()`: `self.drill.close()` immediately after `self.controller.close()`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m unittest tests.test_efootball_drill.MonitorDrillTests -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add efootball_net/monitor.py tests/test_efootball_drill.py
git commit -m "Expose the cursor switch drill through the monitor"
```

---

### Task 5: Training tab in the app

**Files:**
- Create: `macos/efootball-drill.swift`
- Modify: `macos/efootball-net.swift` (Controller status types and `TabView` around lines 854-866)
- Modify: `macos/install-efootball-net.py` (swiftc file list lines 39-46)

**Interfaces:**
- Consumes: `Status.controller.drill` (`running`, `phase`, `error`, `rep`, `reps`), `controller-drill.json` from `model.directory`, `model.send("controller_drill", fields: ["enabled": Bool])`.
- Produces: the `Training` tab.

- [ ] **Step 1: Decode the status block**

In `macos/efootball-net.swift`, near the other controller types, add:

```swift
struct ControllerDrillStatus: Decodable {
    var running: Bool
    var phase: String
    var error: String?
    var rep: Int?
    var reps: Int?
}
```

and add `var drill: ControllerDrillStatus?` to `ControllerInfo`.

- [ ] **Step 2: Create `macos/efootball-drill.swift`**

Define:

```swift
struct DrillPlayer: Decodable, Identifiable { var label: String; var x: Double; var y: Double; var target: Bool; var id: String { label } }
struct DrillResult: Decodable { var reaction_ms: Double?; var error_deg: Double?; var score: Int?; var outcome: String? }
struct DrillSummary: Decodable { var score: Int?; var median_reaction_ms: Double?; var mean_error_deg: Double?; var clean: Int?; var completed: Int?; var best: Int? }
struct DrillAxes: Decodable { var x: Double; var y: Double }
struct ControllerDrillLive: Decodable {
    var running: Bool; var phase: String; var error: String?; var rep: Int?; var reps: Int?
    var players: [DrillPlayer]?; var target: String?; var result: DrillResult?
    var axes: DrillAxes?; var summary: DrillSummary?
}
```

`DrillReader`: `@MainActor final class`, `@Published private(set) var live`, polls `controller-drill.json` every `1/60` s while the tab is visible, decodes and stores; `start()`/`stop()` manage the timer.

`DrillWorkspace(model:)`: custom init creating the `StateObject` reader from `model.directory`; body is a `ScrollView` with:

- header: `Label("Cursor switch training", systemImage: "scope")`, Start/Stop button (`model.send("controller_drill", fields: ["enabled": true/false])`), disabled when `model.state?.controller?.device == nil || blocked == true` unless the drill is running;
- status line: device product and "Player-oriented" label, or the owner message when blocked, or `error` in orange;
- pitch card: 520×360 `ZStack` with uniform scale `0.42`, centred on `(260, 180)`, drawing the ten players (dim dot + label, target as cyan ring + label), the current player as a white dot at the centre, and the live stick as a cyan line from the centre to `(260 + axes.x * 140, 180 - axes.y * 140)` with a dot at the tip;
- prompt banner: `phase == "prompt"` → "Switch to <target>"; `phase == "sampling"` → "reading the flick…"; `phase == "result"` → "\(reaction) ms · \(error)° · \(score) \(outcome)" coloured green/orange/grey by `outcome`; `phase == "complete"` → session summary;
- stats row: `rep/reps`, median reaction, mean error, clean count, session score, and the partial summary;
- after `complete`, an `Again` button re-sending `enabled: true`;
- a caption: "Training reads the raw XInput interface. Close eFootball and any app using the controller before starting.";
- `.onAppear { reader.start() }`, `.onDisappear { reader.stop() }`, dark page background `Color(red: 0.045, green: 0.06, blue: 0.085)`.

- [ ] **Step 3: Register the tab and compile the file**

- In the `TabView`, after the Controller tab: `DrillWorkspace(model: model).tabItem { Label("Training", systemImage: "scope") }.tag("training")`.
- Add `str(ROOT / 'macos/efootball-drill.swift'),` to the `swiftc` list in `macos/install-efootball-net.py`.

- [ ] **Step 4: Verify the app builds**

Run: `python3 macos/install-efootball-net.py --stage "$TMPDIR/efootball-net-stage/Drill Test.app"`
Expected: prints the staged path, no compiler diagnostics.

- [ ] **Step 5: Verify the status block reaches the app**

Run this Python check (it starts a monitor with `--app`, sends the drill command on stdin, then reads the files):

```python
import json, pathlib, subprocess, sys, tempfile, time
directory = tempfile.mkdtemp()
process = subprocess.Popen([sys.executable, '-B', '-m', 'efootball_net.monitor', 'watch', '--app',
                            '--directory', directory],
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, text=True)
try:
    time.sleep(2)
    process.stdin.write(json.dumps({'action': 'controller_drill', 'enabled': True}) + '\n')
    process.stdin.flush()
    time.sleep(2)
    state = json.loads(pathlib.Path(directory, 'status.json').read_text())
    live = json.loads(pathlib.Path(directory, 'controller-drill.json').read_text())
    print(state['controller']['drill']['phase'], live['phase'], live['running'])
finally:
    process.terminate()
    process.wait(timeout=5)
```

Expected: both phases agree (`waiting` with a free controller), `live['running']` is `true`, and the live file has `geometry`, `reps`, `players`, `axes`, and `summary` keys.

- [ ] **Step 6: Commit**

```bash
git add macos/efootball-drill.swift macos/efootball-net.swift macos/install-efootball-net.py
git commit -m "Add the cursor switch training tab"
```

---

### Task 6: Documentation, suite, and hardware verification

**Files:**
- Modify: `efootball_net/README.md` (new section before `## Desktop overview`)

- [ ] **Step 1: Document the training**

Add a `## Cursor switch training` section covering: the Training tab, 20-rep session, player-oriented geometry (and that the user's Command Settings must be Player-oriented), reaction/error scoring with the 60/40 weighting, the peak window, neutral requirement, that it reads the raw XInput interface through libusb so eFootball must be closed, that it is not an overlay and does not read game state, display lag ≤ ~17 ms, and that nothing is saved to history or exported.

- [ ] **Step 2: Run the full suite**

Run: `python3 -m unittest discover -s tests -p 'test_efootball*.py' -v`
Expected: every test passes, including the new `tests/test_efootball_drill.py`.

- [ ] **Step 3: Build the installable app**

Run: `python3 macos/install-efootball-net.py --stage "$TMPDIR/efootball-net-stage/drill-final.app"`
Expected: builds and signs without diagnostics.

- [ ] **Step 4: Hardware verification checklist (manual, controller free)**

1. Push the right stick up during a short probe and confirm the live `axes.y` is positive; if it is not, negate the y axis once in `decode_report` and re-run the drill tests.
2. Open Training, Start drill: the first target appears after ~0.6 s; flick toward it and confirm a reaction near the flicks you made and an error that grows when you deliberately aim off.
3. Hold the stick after a rep: no next prompt until it returns to centre.
4. Stop mid-session: `controller-drill.json` ends with `running: false`, phase `stopped`.
5. Start eFootball, reopen Training: Start disabled, the owner is named, device details stay visible.
6. Unplug during a rep: one error line, `running: false`, the monitor keeps updating the other tabs.

- [ ] **Step 5: Commit**

```bash
git add efootball_net/README.md
git commit -m "Document the cursor switch training"
```
