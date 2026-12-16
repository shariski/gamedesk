"""Measured right-stick cursor switch drill with chained cursor hops.

A target teammate is announced; every right-stick flick selects the
teammate with the best angle-plus-distance score inside its cone and
selection range (or the nearest within the fallback radius when the cone
is empty), moving the cursor. The rep ends only when
the cursor reaches the target. Geometry is generated here and published so
the selection model, the shortest route (par), and the scoring always agree.
"""
import collections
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
CONE_DEG = 50.0
MAX_RANGE = 40.0
FALLBACK_RADIUS = 30.0
DISTANCE_WEIGHT = 0.5
MAX_PAR = 3
TARGET_COOLDOWN = 5
MAX_HOPS = 8
REP_SECONDS = 15.0
PROMPT_SECONDS = 5.0
CLEAN_ERROR = 22.5
FAST_MS = 200.0
SLOW_MS = 800.0
FULL_PENALTY_DEG = 45.0
ACCURACY_WEIGHT = 0.4
SPEED_WEIGHT = 0.3
ROUTE_WEIGHT = 0.3


def bearing(x, y):
    return math.degrees(math.atan2(y, x)) % 360


def _fold(difference):
    return abs((difference + 180) % 360 - 180)


def flick_error(target_xy, flick_xy):
    return round(_fold(bearing(*flick_xy) - bearing(*target_xy)), 1)


def magnitude(xy):
    return round(math.hypot(xy[0], xy[1]), 3)


def flick_accuracy(error_deg):
    if error_deg is None:
        return 0.0
    return max(0.0, 1.0 - error_deg / FULL_PENALTY_DEG)


def flick_speed(reaction_ms):
    if reaction_ms is None:
        return 0.0
    return min(1.0, max(0.0, (SLOW_MS - reaction_ms) / (SLOW_MS - FAST_MS)))


def rep_score(flicks, par):
    flicks = list(flicks)
    if not flicks:
        return 0
    accuracy = statistics.fmean(flick_accuracy(flick.get('error_deg')) for flick in flicks)
    speed = statistics.fmean(flick_speed(flick.get('reaction_ms')) for flick in flicks)
    route = par / max(len(flicks), par) if par else 0.0
    return round(100 * (ACCURACY_WEIGHT * accuracy + SPEED_WEIGHT * speed
                        + ROUTE_WEIGHT * route))


def rep_outcome(flicks, hops, par, timed_out=False):
    if timed_out:
        return 'timeout'
    flicks = list(flicks)
    clean = (par is not None and 0 < hops <= par and bool(flicks)
             and all(flick.get('error_deg') is not None
                     and flick['error_deg'] <= CLEAN_ERROR for flick in flicks))
    return 'clean' if clean else 'rough'


def summarize(results, flicks=None):
    results = list(results)
    if flicks is None:
        flicks = [result for result in results if result.get('reaction_ms') is not None]
    scores = [int(result.get('score', 0)) for result in results]
    reactions = [flick['reaction_ms'] for flick in flicks if flick.get('reaction_ms') is not None]
    errors = [flick['error_deg'] for flick in flicks if flick.get('error_deg') is not None]
    hops = [result['hops'] for result in results if result.get('hops') is not None]
    return {
        'score': round(statistics.fmean(scores)) if scores else 0,
        'best': max(scores, default=0),
        'completed': len(results),
        'clean': sum(1 for result in results if result.get('outcome') == 'clean'),
        'median_reaction_ms': round(statistics.median(reactions), 1) if reactions else None,
        'mean_error_deg': round(statistics.fmean(errors), 1) if errors else None,
        'mean_hops': round(statistics.fmean(hops), 1) if hops else None,
        'perfect_routes': sum(1 for result in results
                              if result.get('outcome') != 'timeout'
                              and result.get('hops') is not None
                              and result.get('par') is not None
                              and 0 < result['hops'] <= result['par']),
    }


def resolve_selection(players, cursor_label, direction_xy):
    cursor = next((player for player in players if player['label'] == cursor_label), None)
    if cursor is None:
        return None
    direction = bearing(direction_xy[0], direction_xy[1])
    scored = []
    for player in players:
        if player['label'] == cursor_label:
            continue
        dx = player['x'] - cursor['x']
        dy = player['y'] - cursor['y']
        scored.append((player['label'], math.hypot(dx, dy),
                       _fold(direction - bearing(dx, dy))))
    cone = [item for item in scored
            if item[2] <= CONE_DEG and item[1] <= MAX_RANGE]
    if cone:
        return min(cone, key=lambda item: (item[2] + DISTANCE_WEIGHT * item[1],
                                           item[1], item[0]))[0]
    near = [item for item in scored if item[1] <= FALLBACK_RADIUS]
    if near:
        return min(near, key=lambda item: (item[1], item[0]))[0]
    return None


def reachable_hops(players, start_label, target_label):
    by_label = {player['label']: player for player in players}
    if start_label not in by_label or target_label not in by_label:
        return None
    if start_label == target_label:
        return 0
    distances = {start_label: 0}
    queue = collections.deque([start_label])
    while queue:
        label = queue.popleft()
        origin = by_label[label]
        for other in players:
            other_label = other['label']
            if other_label in distances:
                continue
            dx = other['x'] - origin['x']
            dy = other['y'] - origin['y']
            if resolve_selection(players, label, (dx, dy)) == other_label:
                distances[other_label] = distances[label] + 1
                if other_label == target_label:
                    return distances[other_label]
                queue.append(other_label)
    return None


def make_scene(rng, previous=None, recent=None):
    low_x, high_x, low_y, high_y = OWN_HALF
    while True:
        players = []
        for label, x, y in FORMATION:
            left = min(PITCH_WIDTH - 4, max(4.0, x + rng.uniform(-JITTER_X, JITTER_X)))
            top = min(PITCH_HEIGHT - 4, max(4.0, y + rng.uniform(-JITTER_Y, JITTER_Y)))
            players.append({'label': label, 'x': round(left, 1), 'y': round(top, 1)})

        start = None
        for _ in range(200):
            candidate = {'label': 'start', 'x': round(rng.uniform(low_x, high_x), 1),
                         'y': round(rng.uniform(low_y, high_y), 1)}
            if all(math.hypot(player['x'] - candidate['x'], player['y'] - candidate['y'])
                   >= TEAMMATE_GAP for player in players):
                start = candidate
                break
        if start is None:
            for step_x in range(int(low_x * 2), int(high_x * 2) + 1):
                for step_y in range(int(low_y * 2), int(high_y * 2) + 1):
                    candidate = {'label': 'start', 'x': step_x / 2, 'y': step_y / 2}
                    if all(math.hypot(player['x'] - candidate['x'], player['y'] - candidate['y'])
                           >= TEAMMATE_GAP for player in players):
                        start = candidate
                        break
                if start is not None:
                    break
        if start is None:
            continue

        all_players = [start] + players
        candidates = []
        for player in players:
            hops = reachable_hops(all_players, 'start', player['label'])
            if hops is not None and hops <= MAX_PAR:
                candidates.append((player['label'], hops))
        if candidates:
            break

    excluded = set(recent or ())
    if previous is not None:
        excluded.add(previous)
    fresh = [item for item in candidates if item[0] not in excluded]
    if not fresh:
        fresh = [item for item in candidates if item[0] != previous] or candidates
    deeper = [item for item in fresh if item[1] >= 2]
    target, par = rng.choice(deeper or fresh)
    return {'start': start, 'players': players, 'target': target, 'par': par}

DEADZONE = 0.5
RELEASE = 0.2
NEUTRAL_SECONDS = 0.15
FIRST_DELAY = 0.6
SAMPLE_SECONDS = 0.05
DRILL_REPS = 20


class DrillEngine:
    """Chained cursor-switch rep state machine driven by reports and ticks.

    The engine never reads a clock: callers pass the timestamp of every
    report to `observe` and the current time to `tick`, which keeps the
    timing deterministic and testable without sleeping.
    """

    def __init__(self, rng=None, reps=DRILL_REPS):
        self.rng = rng if rng is not None else random.Random()
        self.reps = reps
        self.reset(0.0)

    def reset(self, now):
        self.phase = 'waiting'
        self.rep = 0
        self.results = []
        self.flicks = []
        self.rep_flicks = []
        self.start = None
        self.current = None
        self.path = []
        self.players = []
        self.target = None
        self.hops = 0
        self.par = None
        self.hop = None
        self.result = None
        self.axes = {'x': 0.0, 'y': 0.0}
        self.previous_target = None
        self.target_history = collections.deque(maxlen=TARGET_COOLDOWN)
        self.rep_started_at = None
        self.hop_started_at = None
        self.crossing = None
        self.peak = None
        self.sampling_until = None
        self.armed = False
        self.neutral_since = now
        self.next_prompt_at = now + FIRST_DELAY
        self.previous_x = False
        self.advance_requested = False

    def _signature(self):
        return (self.phase, self.rep, self.hops, self.target,
                self.current['label'] if self.current else None,
                self.par,
                tuple(point['label'] for point in self.path),
                (self.hop or {}).get('index'),
                (self.result or {}).get('score'),
                (self.result or {}).get('outcome'))

    def _selection_players(self):
        return [self.start] + self.players

    def _position(self, label):
        if self.start is not None and self.start['label'] == label:
            return self.start
        return next(player for player in self.players if player['label'] == label)

    def _past_deadline(self, stamp):
        return (stamp - self.hop_started_at >= PROMPT_SECONDS
                or stamp - self.rep_started_at >= REP_SECONDS)

    def observe(self, axes, stamp, next_button=False):
        before = self._signature()
        phase_at_start = self.phase
        pressed = bool(next_button) and not self.previous_x
        self.previous_x = bool(next_button)
        if self.phase == 'sampling' and stamp >= self.sampling_until:
            self._resolve_hop(stamp)
        self.axes = {'x': round(axes[0], 3), 'y': round(axes[1], 3)}
        strength = math.hypot(axes[0], axes[1])
        if self.phase == 'prompt':
            if strength < RELEASE:
                self.armed = True
            elif strength >= DEADZONE and self.armed:
                if self._past_deadline(stamp):
                    self._timeout_rep(stamp)
                else:
                    self.crossing = (stamp, (axes[0], axes[1]), strength)
                    self.peak = self.crossing
                    self.sampling_until = stamp + SAMPLE_SECONDS
                    self.phase = 'sampling'
        elif self.phase == 'sampling':
            if strength > self.peak[2]:
                self.peak = (stamp, (axes[0], axes[1]), strength)
        elif self.phase == 'waiting':
            if strength < RELEASE:
                if self.neutral_since is None:
                    self.neutral_since = stamp
            else:
                self.neutral_since = None
        elif self.phase == 'result':
            if strength < RELEASE:
                if self.neutral_since is None:
                    self.neutral_since = stamp
            else:
                self.neutral_since = None
            if pressed and phase_at_start == 'result':
                if self.rep >= self.reps:
                    self.phase = 'complete'
                else:
                    self.advance_requested = True
        return self._signature() != before

    def tick(self, now):
        before = self._signature()
        if self.phase == 'prompt':
            if self._past_deadline(now):
                self._timeout_rep(now)
        elif self.phase == 'sampling':
            if now >= self.sampling_until:
                self._resolve_hop(now)
        elif self.phase == 'result':
            if (self.advance_requested and self.neutral_since is not None
                    and now - self.neutral_since >= NEUTRAL_SECONDS):
                self.advance_requested = False
                self._begin_rep(now)
        elif self.phase == 'waiting':
            if (self.next_prompt_at is not None and now >= self.next_prompt_at
                    and self.neutral_since is not None):
                self._begin_rep(now)
        return self._signature() != before

    def _begin_rep(self, now):
        self.rep += 1
        scene = make_scene(self.rng, self.previous_target, self.target_history)
        self.start = dict(scene['start'])
        self.players = [{**player, 'target': player['label'] == scene['target']}
                        for player in scene['players']]
        self.target = scene['target']
        self.par = scene['par']
        self.previous_target = scene['target']
        self.target_history.append(scene['target'])
        self.current = dict(self.start)
        self.path = [dict(self.start)]
        self.hops = 0
        self.hop = None
        self.rep_flicks = []
        self.result = None
        self.crossing = None
        self.peak = None
        self.sampling_until = None
        self.armed = True
        self.neutral_since = None
        self.next_prompt_at = None
        self.advance_requested = False
        self.rep_started_at = now
        self.hop_started_at = now
        self.phase = 'prompt'

    def _resolve_hop(self, now):
        origin = dict(self.current)
        from_label = origin['label']
        peak_stamp, peak_axes, _ = self.peak
        crossing_stamp = self.crossing[0]
        del peak_stamp
        selected = resolve_selection(self._selection_players(), from_label, peak_axes)
        self.hops += 1
        index = self.hops
        if selected is None:
            to_label = None
            error_deg = None
            outcome = 'none'
        else:
            position = self._position(selected)
            to_label = selected
            error_deg = flick_error((position['x'] - origin['x'],
                                     position['y'] - origin['y']), peak_axes)
            outcome = 'switch'
            self.current = {'label': position['label'],
                            'x': position['x'], 'y': position['y']}
            self.path.append(dict(self.current))
        reaction_ms = round((crossing_stamp - self.hop_started_at) * 1000, 1)
        hop = {'index': index, 'from': from_label, 'to': to_label,
               'reaction_ms': reaction_ms, 'error_deg': error_deg, 'outcome': outcome}
        self.hop = hop
        self.flicks.append(dict(hop))
        self.rep_flicks.append(dict(hop))
        self.crossing = None
        self.peak = None
        self.sampling_until = None
        if selected == self.target:
            self._finish_rep(now)
        elif self.hops >= MAX_HOPS:
            self._timeout_rep(now)
        else:
            self.phase = 'prompt'
            self.hop_started_at = now
            self.armed = math.hypot(self.axes['x'], self.axes['y']) < RELEASE

    def _finish_rep(self, now):
        flicks = list(self.rep_flicks)
        reactions = [flick['reaction_ms'] for flick in flicks
                     if flick.get('reaction_ms') is not None]
        errors = [flick['error_deg'] for flick in flicks
                  if flick.get('error_deg') is not None]
        self._record_result({
            'outcome': rep_outcome(flicks, self.hops, self.par),
            'score': rep_score(flicks, self.par),
            'hops': self.hops,
            'par': self.par,
            'duration_ms': round((now - self.rep_started_at) * 1000, 1),
            'reaction_ms': round(statistics.fmean(reactions), 1) if reactions else None,
            'error_deg': round(statistics.fmean(errors), 1) if errors else None,
            'max_error_deg': round(max(errors), 1) if errors else None,
        }, now)

    def _timeout_rep(self, now):
        flicks = list(self.rep_flicks)
        reactions = [flick['reaction_ms'] for flick in flicks
                     if flick.get('reaction_ms') is not None]
        errors = [flick['error_deg'] for flick in flicks
                  if flick.get('error_deg') is not None]
        self._record_result({
            'outcome': 'timeout',
            'score': 0,
            'hops': self.hops,
            'par': self.par,
            'duration_ms': round((now - self.rep_started_at) * 1000, 1),
            'reaction_ms': round(statistics.fmean(reactions), 1) if reactions else None,
            'error_deg': round(statistics.fmean(errors), 1) if errors else None,
            'max_error_deg': round(max(errors), 1) if errors else None,
        }, now)

    def _record_result(self, result, now):
        self.result = result
        self.results.append(result)
        self.neutral_since = (now if math.hypot(self.axes['x'], self.axes['y']) < RELEASE
                              else None)
        self.advance_requested = False
        self.phase = 'result'

    def state(self):
        return {'phase': self.phase, 'rep': self.rep, 'reps': self.reps,
                'start': dict(self.start) if self.start else None,
                'current': dict(self.current) if self.current else None,
                'path': [dict(point) for point in self.path],
                'players': [dict(player) for player in self.players],
                'target': self.target,
                'hops': self.hops,
                'par': self.par,
                'hop': dict(self.hop) if self.hop else None,
                'result': dict(self.result) if self.result else None,
                'axes': dict(self.axes),
                'summary': summarize(self.results, self.flicks)}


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
        self.session = False
        self.engine = DrillEngine(rng=self.rng, reps=self.reps)
        self.last_publish = 0.0
        self.lock = threading.Lock()
        self.published = {**self.engine.state(),
                          'running': False, 'phase': 'idle', 'error': None,
                          'started_at': None, 'updated_at': None, 'geometry': 'player',
                          'pitch': {'width': PITCH_WIDTH, 'height': PITCH_HEIGHT}}
        self._write_live()

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.error = None
        self.phase_override = 'ready'
        self.engine = DrillEngine(rng=self.rng, reps=self.reps)
        self.started_at = time.time()
        self.last_publish = 0.0
        self.active = False
        self.session = False
        self.thread = threading.Thread(target=self.run, name='controller-drill', daemon=True)
        self.thread.start()

    def _begin_session(self, now):
        self.engine = DrillEngine(rng=self.rng, reps=self.reps)
        self.engine.reset(now)
        self.active = True
        self.session = True
        self.phase_override = None
        self.started_at = time.time()
        self.last_publish = 0.0

    def run(self):
        library = self.library or controller.Library()
        self.library = library
        handle = None
        previous_x = False
        try:
            devices = library.devices()
            if not devices:
                raise controller.ControllerUnavailable(
                    'No XInput controller is attached. Connect the controller by USB.')
            device = devices[0]
            handle = library.open(device, device['interface_number'])
            if self.stop_event.is_set():
                return
            self.engine = DrillEngine(rng=self.rng, reps=self.reps)
            self.engine.reset(self.clock())
            self.active = False
            self.session = False
            self.phase_override = 'ready'
            self.publish(force=True)
            while not self.stop_event.is_set():
                payload = handle.read(DRILL_READ_TIMEOUT_MS)
                stamp = self.clock()
                state = controller.decode_report(payload) if payload is not None else None
                axes = state['axes'] if state is not None else None
                x_down = bool(state['buttons']['a']) if state is not None else False
                if not self.session:
                    if state is not None:
                        self.engine.axes = {'x': round(axes['right_x'], 3),
                                            'y': round(axes['right_y'], 3)}
                        if x_down and not previous_x:
                            self._begin_session(stamp)
                            self.engine.observe((axes['right_x'], axes['right_y']), stamp, False)
                            previous_x = True
                            self.publish(force=True)
                            continue
                        previous_x = x_down
                        self.publish(force=False)
                    continue
                changed = False
                if state is not None:
                    changed = self.engine.observe((axes['right_x'], axes['right_y']),
                                                  stamp, x_down)
                changed = self.engine.tick(stamp) or changed
                if self.engine.phase == 'complete':
                    self.session = False
                    self.active = False
                    previous_x = x_down
                    self.publish(force=True)
                    continue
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
            self.session = False
            self.publish(force=True)

    def finish(self, message):
        self.error = message
        self.phase_override = 'error'
        self.active = False
        self.session = False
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

    def _write_live(self):
        try:
            controller.save_live(self.live_path, self.published)
        except OSError as error:
            self.error = self.error or f'The drill could not write its live file: {error}'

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
            self._write_live()

    def snapshot(self):
        return dict(self.published)

    def close(self):
        self.stop()
