"""Measured right-stick cursor switch drill.

The drill asks the player to flick the right stick toward a highlighted
teammate. Geometry is generated here so the prompt and the scoring always
agree, and every coordinate is relative to the player currently under the
cursor (the player-oriented Manual Cursor Change rule).
"""
import math
from pathlib import Path
import random
import statistics
import threading
import time

from . import controller

PITCH_WIDTH = 100.0
PITCH_HEIGHT = 68.0
LAYOUT_LABELS = ('2', '3', '4', '5', '6', '7', '8', '9', '10', '11')
FORMATION = (('2', 20.0, 22.0), ('3', 38.0, 17.0), ('4', 62.0, 17.0), ('5', 80.0, 22.0),
             ('6', 32.0, 38.0), ('7', 50.0, 32.0), ('8', 68.0, 38.0),
             ('9', 22.0, 54.0), ('10', 50.0, 60.0), ('11', 78.0, 54.0))
JITTER_X = 3.0
JITTER_Y = 2.5
OWN_HALF = (20.0, 80.0, 8.0, 42.0)
TEAMMATE_GAP = 14.0
TARGET_DISTANCE = 18.0
TARGET_CLEARANCE = 12.0
CLEAN_ERROR = 22.5
FAST_MS = 200.0
SLOW_MS = 800.0
FULL_PENALTY_DEG = 45.0


def bearing(x, y):
    return math.degrees(math.atan2(y, x)) % 360


def _fold(difference):
    return abs((difference + 180) % 360 - 180)


def flick_error(target_xy, flick_xy):
    return round(_fold(bearing(*flick_xy) - bearing(*target_xy)), 1)


def magnitude(xy):
    return round(math.hypot(xy[0], xy[1]), 3)


def _separation(player, players, current):
    angle = bearing(player['x'] - current['x'], player['y'] - current['y'])
    return min(_fold(angle - bearing(other['x'] - current['x'], other['y'] - current['y']))
               for other in players if other is not player)


def make_scene(rng, previous=None):
    players = []
    for label, x, y in FORMATION:
        left = min(PITCH_WIDTH - 4, max(4.0, x + rng.uniform(-JITTER_X, JITTER_X)))
        top = min(PITCH_HEIGHT - 4, max(4.0, y + rng.uniform(-JITTER_Y, JITTER_Y)))
        players.append({'label': label, 'x': round(left, 1), 'y': round(top, 1)})

    low_x, high_x, low_y, high_y = OWN_HALF
    current = None
    for _ in range(40):
        current = {'x': round(rng.uniform(low_x, high_x), 1),
                   'y': round(rng.uniform(low_y, high_y), 1)}
        if all(math.hypot(player['x'] - current['x'], player['y'] - current['y']) >= TEAMMATE_GAP
               for player in players):
            break

    others = [player for player in players if player['label'] != previous] or list(players)
    distant = [player for player in others
               if math.hypot(player['x'] - current['x'], player['y'] - current['y']) >= TARGET_DISTANCE]
    candidates = distant or others
    clear = [player for player in candidates if _separation(player, players, current) >= TARGET_CLEARANCE]
    target = rng.choice(clear or candidates)
    return {'current': current, 'players': players, 'target': target['label']}


def rep_score(reaction_ms, error_deg):
    if reaction_ms is None or error_deg is None:
        return 0
    accuracy = max(0.0, 1 - error_deg / FULL_PENALTY_DEG)
    speed = min(1.0, max(0.0, (SLOW_MS - reaction_ms) / (SLOW_MS - FAST_MS)))
    return round(100 * (0.6 * accuracy + 0.4 * speed))


def is_clean(error_deg):
    return error_deg is not None and error_deg <= CLEAN_ERROR


def summarize(results):
    scores = [int(result['score']) for result in results]
    timed = [result for result in results if result.get('reaction_ms') is not None]
    return {
        'score': round(statistics.fmean(scores)) if scores else 0,
        'best': max(scores, default=0),
        'median_reaction_ms': round(statistics.median([result['reaction_ms'] for result in timed]), 1)
                              if timed else None,
        'mean_error_deg': round(statistics.fmean([result['error_deg'] for result in timed]), 1)
                          if timed else None,
        'clean': sum(1 for result in results if result.get('outcome') == 'clean'),
        'completed': len(results),
    }


DEADZONE = 0.5
RELEASE = 0.2
NEUTRAL_SECONDS = 0.15
FIRST_DELAY = 0.6
PROMPT_DELAY = (0.4, 0.8)
REP_TIMEOUT = 5.0
SAMPLE_SECONDS = 0.05
DRILL_REPS = 20


class DrillEngine:
    """Rep state machine driven by decoded reports and read timeouts.

    The engine never reads a clock: callers pass the timestamp of every
    report to `observe` and the current time to `tick`, which is what makes
    the timing testable without sleeping.
    """

    def __init__(self, rng=None, reps=DRILL_REPS):
        self.rng = rng if rng is not None else random.Random()
        self.reps = reps
        self.reset(0.0)

    def reset(self, now):
        self.phase = 'waiting'
        self.rep = 0
        self.results = []
        self.current = None
        self.players = []
        self.target = None
        self.result = None
        self.axes = {'x': 0.0, 'y': 0.0}
        self.previous_target = None
        self.prompt_at = None
        self.crossing = None
        self.peak = None
        self.sampling_until = None
        self.neutral_since = now
        self.next_prompt_at = now + FIRST_DELAY

    def observe(self, axes, stamp):
        before = (self.phase, self.rep)
        self.axes = {'x': round(axes[0], 3), 'y': round(axes[1], 3)}
        strength = magnitude(axes)
        if self.phase == 'prompt':
            if stamp - self.prompt_at >= REP_TIMEOUT:
                self.timeout_rep(stamp)
            elif strength >= DEADZONE:
                self.crossing = (stamp, axes, strength)
                self.peak = self.crossing
                self.sampling_until = stamp + SAMPLE_SECONDS
                self.phase = 'sampling'
        elif self.phase == 'sampling':
            if strength > self.peak[2]:
                self.peak = (stamp, axes, strength)
        elif self.phase in ('waiting', 'result'):
            self.neutral_since = stamp if strength < RELEASE else None
        return (self.phase, self.rep) != before

    def tick(self, now):
        before = (self.phase, self.rep)
        if self.phase == 'prompt':
            if now - self.prompt_at >= REP_TIMEOUT:
                self.timeout_rep(now)
        elif self.phase == 'sampling':
            if now >= self.sampling_until:
                self.finish_rep(now)
        elif self.phase == 'result':
            if (self.neutral_since is not None and now - self.neutral_since >= NEUTRAL_SECONDS
                    and self.next_prompt_at is None):
                self.next_prompt_at = now + self.rng.uniform(*PROMPT_DELAY)
                self.phase = 'waiting'
        elif self.phase == 'waiting':
            if (self.next_prompt_at is not None and now >= self.next_prompt_at
                    and self.neutral_since is not None):
                self.begin_rep(now)
        return (self.phase, self.rep) != before

    def begin_rep(self, now):
        self.rep += 1
        scene = make_scene(self.rng, self.previous_target)
        self.current = scene['current']
        self.players = [{**player, 'target': player['label'] == scene['target']}
                        for player in scene['players']]
        self.target = scene['target']
        self.previous_target = scene['target']
        self.prompt_at = now
        self.phase = 'prompt'
        self.result = None
        self.crossing = None
        self.peak = None
        self.sampling_until = None
        self.neutral_since = None
        self.next_prompt_at = None

    def finish_rep(self, now):
        target = next(player for player in self.players if player['label'] == self.target)
        dx = target['x'] - self.current['x']
        dy = target['y'] - self.current['y']
        peak = self.peak[1]
        error = flick_error((dx, dy), (peak[0], peak[1]))
        reaction_ms = round((self.crossing[0] - self.prompt_at) * 1000, 1)
        self.record({'reaction_ms': reaction_ms, 'error_deg': error,
                     'score': rep_score(reaction_ms, error),
                     'outcome': 'clean' if is_clean(error) else 'miss'}, now)

    def timeout_rep(self, now):
        self.record({'reaction_ms': None, 'error_deg': None, 'score': 0,
                     'outcome': 'timeout'}, now)

    def record(self, result, now):
        self.result = result
        self.results.append(result)
        self.neutral_since = now if magnitude((self.axes['x'], self.axes['y'])) < RELEASE else None
        self.phase = 'complete' if self.rep >= self.reps else 'result'

    def state(self):
        return {'phase': self.phase, 'rep': self.rep, 'reps': self.reps,
                'current': dict(self.current) if self.current else None,
                'players': [dict(player) for player in self.players],
                'target': self.target,
                'result': dict(self.result) if self.result else None,
                'axes': dict(self.axes),
                'summary': summarize(self.results)}


DRILL_READ_TIMEOUT_MS = 50
PUBLISH_INTERVAL = 1 / 30


class ControllerDrill:
    """Claims the XInput interface and publishes the drill state."""

    def __init__(self, directory, library=None, rng=None, reps=DRILL_REPS, clock=time.monotonic):
        self.directory = Path(directory)
        self.live_path = self.directory / 'controller-drill.json'
        self.library = library
        self.rng = rng
        self.reps = reps
        self.clock = clock
        self.thread = None
        self.stop_event = threading.Event()
        self.active = False
        self.error = None
        self.started_at = None
        self.phase_override = None
        self.engine = DrillEngine(rng=self.rng, reps=self.reps)
        self.last_publish = 0.0
        self.lock = threading.Lock()
        self.published = {**self.engine.state(),
                          'running': False, 'phase': 'idle', 'error': None,
                          'started_at': None, 'updated_at': None, 'geometry': 'player',
                          'pitch': {'width': PITCH_WIDTH, 'height': PITCH_HEIGHT}}

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.error = None
        self.phase_override = None
        self.engine = DrillEngine(rng=self.rng, reps=self.reps)
        self.started_at = time.time()
        self.last_publish = 0.0
        self.thread = threading.Thread(target=self.run, name='controller-drill', daemon=True)
        self.thread.start()

    def run(self):
        library = self.library or controller.Library()
        self.library = library
        handle = None
        try:
            devices = library.devices()
            if not devices:
                raise controller.ControllerUnavailable(
                    'No XInput controller is attached. Connect the controller by USB.')
            device = devices[0]
            handle = library.open(device, device['interface_number'])
            self.active = True
            self.engine.reset(self.clock())
            self.publish(force=True)
            while not self.stop_event.is_set():
                payload = handle.read(DRILL_READ_TIMEOUT_MS)
                stamp = self.clock()
                changed = False
                if payload is not None:
                    state = controller.decode_report(payload)
                    if state is not None:
                        axes = state['axes']
                        changed = self.engine.observe((axes['right_x'], axes['right_y']), stamp)
                changed = self.engine.tick(stamp) or changed
                if self.engine.phase == 'complete':
                    self.publish(force=True)
                    break
                self.publish(force=changed)
        except controller.ControllerBusy as error:
            self.finish(str(error))
        except controller.ControllerUnavailable as error:
            self.finish(str(error))
        except Exception as error:
            self.finish(f'The drill stopped: {error}')
        finally:
            if handle is not None:
                handle.close()
            self.active = False
            self.publish(force=True)

    def finish(self, message):
        self.error = message
        self.phase_override = 'error'
        self.active = False
        self.publish(force=True)

    def stop(self):
        if self.started_at is None and self.thread is None:
            return
        self.active = False
        self.stop_event.set()
        thread = self.thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self.thread = None
        if self.phase_override != 'error' and self.engine.phase != 'complete':
            self.phase_override = 'stopped'
        self.publish(force=True)

    def set_enabled(self, enabled):
        if enabled:
            self.start()
        else:
            self.stop()

    def publish(self, force=False):
        with self.lock:
            now = self.clock()
            if not force and now - self.last_publish < PUBLISH_INTERVAL:
                return
            self.last_publish = now
            self.published = {**self.engine.state(),
                              'running': self.active,
                              'phase': self.phase_override or self.engine.phase,
                              'error': self.error,
                              'started_at': self.started_at,
                              'updated_at': time.time(),
                              'geometry': 'player',
                              'pitch': {'width': PITCH_WIDTH, 'height': PITCH_HEIGHT}}
            try:
                controller.save_live(self.live_path, self.published)
            except OSError as error:
                self.error = self.error or f'The drill could not write its live file: {error}'

    def snapshot(self):
        return dict(self.published)

    def close(self):
        self.stop()
