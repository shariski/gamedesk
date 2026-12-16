"""Measured right-stick cursor switch drill.

The drill asks the player to flick the right stick toward a highlighted
teammate. Geometry is generated here so the prompt and the scoring always
agree, and every coordinate is relative to the player currently under the
cursor (the player-oriented Manual Cursor Change rule).
"""
import math
import random
import statistics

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
