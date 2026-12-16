"""Cursor switch drill geometry, chained engine, live file, and monitor behaviour."""
import json
import math
from pathlib import Path
import random
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from efootball_net import controller, drill
from efootball_net import monitor as monitor_module


class SelectionTests(unittest.TestCase):
    def test_nearest_in_cone_beats_a_farther_on_axis_player(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 10.0, 'y': 0.0},
                   {'label': '3', 'x': 20.0, 'y': 0.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 0)), '2')

    def test_cone_beats_a_closer_player_outside_the_cone(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 10.0, 'y': 0.0},
                   {'label': '3', 'x': 0.0, 'y': 3.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 0)), '2')

    def test_empty_cone_falls_back_to_the_nearest_within_the_radius(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 0.0, 'y': 20.0},
                   {'label': '3', 'x': 0.0, 'y': -25.0},
                   {'label': '4', 'x': 0.0, 'y': 35.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 0)), '2')

    def test_empty_cone_and_radius_returns_none(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 0.0, 'y': 31.0},
                   {'label': '3', 'x': 0.0, 'y': -40.0}]
        self.assertIsNone(drill.resolve_selection(players, 'start', (1, 0)))

    def test_farther_better_aligned_player_beats_a_nearer_off_axis_player(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 5.0, 'y': 0.0},
                   {'label': '9', 'x': 12.0, 'y': 12.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 1)), '9')

    def test_far_player_outside_the_range_is_not_selected_even_in_the_cone(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '9', 'x': 45.0, 'y': 0.0}]
        self.assertIsNone(drill.resolve_selection(players, 'start', (1, 0)))

    def test_player_at_36_units_is_still_selectable(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '9', 'x': 36.0, 'y': 0.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 0)), '9')

    def test_far_better_aligned_player_outside_range_loses_to_a_nearer_player_in_range(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 12.0, 'y': 6.0},
                   {'label': '9', 'x': 35.0, 'y': 35.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 1)), '2')

    def test_near_player_beats_a_far_nearly_collinear_player(self):
        players = [{'label': 'start', 'x': 20.2, 'y': 8.0},
                   {'label': '3', 'x': 35.1, 'y': 19.2},
                   {'label': '7', 'x': 52.1, 'y': 31.6}]
        angle = math.radians(32.4)
        direction = (math.cos(angle), math.sin(angle))
        self.assertEqual(drill.resolve_selection(players, 'start', direction), '3')

    def test_intervening_player_on_the_same_bearing_still_blocks(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 5.0, 'y': 0.0},
                   {'label': '9', 'x': 15.0, 'y': 0.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 0)), '2')

    def test_ties_are_broken_by_label_order(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '3', 'x': 10.0, 'y': 0.0},
                   {'label': '2', 'x': 0.0, 'y': 10.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (1, 1)), '2')
        reversed_players = [players[0], players[2], players[1]]
        self.assertEqual(drill.resolve_selection(reversed_players, 'start', (1, 1)), '2')

    def test_cursor_player_is_not_selected(self):
        self.assertIsNone(drill.resolve_selection(
            [{'label': 'start', 'x': 0.0, 'y': 0.0}], 'start', (1, 0)))


class RouteTests(unittest.TestCase):
    def test_clear_scene_has_par_one(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 10.0, 'y': 0.0},
                   {'label': '3', 'x': -30.0, 'y': 0.0}]
        self.assertEqual(drill.reachable_hops(players, 'start', '2'), 1)

    def test_blocker_forces_a_two_hop_route(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 5.0, 'y': 0.0},
                   {'label': '3', 'x': 15.0, 'y': 0.0}]
        self.assertEqual(drill.resolve_selection(players, 'start', (15.0, 0.0)), '2')
        self.assertEqual(drill.reachable_hops(players, 'start', '3'), 2)

    def test_each_blocker_adds_one_hop(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 5.0, 'y': 0.0},
                   {'label': '3', 'x': 10.0, 'y': 0.0},
                   {'label': '9', 'x': 15.0, 'y': 0.0}]
        self.assertEqual(drill.reachable_hops(players, 'start', '9'), 3)

    def test_unreachable_or_unknown_target_is_none(self):
        players = [{'label': 'start', 'x': 0.0, 'y': 0.0},
                   {'label': '2', 'x': 10.0, 'y': 0.0}]
        self.assertIsNone(drill.reachable_hops(players, 'start', '9'))
        self.assertIsNone(drill.reachable_hops([], 'start', '9'))
        self.assertEqual(drill.reachable_hops(players, 'start', 'start'), 0)


class SceneTests(unittest.TestCase):
    def test_recent_targets_are_avoided_and_sessions_vary(self):
        for seed in (3, 7, 11):
            rng = random.Random(seed)
            recent = []
            targets = []
            for _ in range(20):
                scene = drill.make_scene(rng, recent=recent)
                target = scene['target']
                if recent:
                    self.assertNotIn(target, recent)
                targets.append(target)
                recent.append(target)
                if len(recent) > 5:
                    recent.pop(0)
            self.assertGreaterEqual(len(set(targets)), 8)

    def test_scene_is_reproducible_for_a_seed(self):
        self.assertEqual(drill.make_scene(random.Random(11)),
                         drill.make_scene(random.Random(11)))

    def test_teammates_are_ten_unique_labels_on_the_pitch(self):
        for seed in range(8):
            scene = drill.make_scene(random.Random(seed))
            labels = [player['label'] for player in scene['players']]
            self.assertEqual(labels, list(drill.LAYOUT_LABELS))
            self.assertEqual(len(set(labels)), 10)
            self.assertIn(scene['target'], labels)
            self.assertGreaterEqual(scene['par'], 1)
            self.assertLessEqual(scene['par'], drill.MAX_PAR)
            for player in scene['players']:
                self.assertTrue(4 <= player['x'] <= 96)
                self.assertTrue(4 <= player['y'] <= 64)

    def test_start_is_in_the_own_half_and_away_from_teammates(self):
        for seed in range(12):
            scene = drill.make_scene(random.Random(seed))
            start = scene['start']
            self.assertEqual(start['label'], 'start')
            self.assertGreaterEqual(start['x'], 20)
            self.assertLessEqual(start['x'], 80)
            self.assertGreaterEqual(start['y'], 8)
            self.assertLessEqual(start['y'], 42)
            for player in scene['players']:
                distance = math.hypot(player['x'] - start['x'], player['y'] - start['y'])
                self.assertGreaterEqual(round(distance, 3), 14.0)

    def test_scene_finds_a_start_when_the_formation_crowds_the_own_half(self):
        for seed in (1741, 1822):
            scene = drill.make_scene(random.Random(seed))
            start = scene['start']
            self.assertIsNotNone(start)
            self.assertIn(scene['target'], [player['label'] for player in scene['players']])
            for player in scene['players']:
                distance = math.hypot(player['x'] - start['x'], player['y'] - start['y'])
                self.assertGreaterEqual(round(distance, 3), 14.0)

    def test_scene_avoids_the_previous_target(self):
        for seed in range(6):
            scene = drill.make_scene(random.Random(seed), previous='2')
            self.assertNotEqual(scene['target'], '2')

    def test_target_prefers_a_route_of_at_least_two_hops(self):
        for seed in range(20):
            scene = drill.make_scene(random.Random(seed))
            all_players = [scene['start']] + scene['players']
            hops = {player['label']: drill.reachable_hops(all_players, 'start', player['label'])
                    for player in scene['players']}
            reachable = [value for value in hops.values()
                         if value is not None and value <= drill.MAX_PAR]
            self.assertEqual(scene['par'], hops[scene['target']])
            self.assertIn(scene['par'], reachable)
            if any(value >= 2 for value in reachable):
                self.assertGreaterEqual(scene['par'], 2)


class FlickMathTests(unittest.TestCase):
    def test_bearing_speaks_degrees_counter_clockwise_from_right(self):
        self.assertAlmostEqual(drill.bearing(1, 0), 0.0)
        self.assertAlmostEqual(drill.bearing(0, 1), 90.0)
        self.assertAlmostEqual(drill.bearing(-1, 0), 180.0)
        self.assertAlmostEqual(drill.bearing(0, -1), 270.0)

    def test_error_for_cardinal_and_diagonal_flicks(self):
        self.assertEqual(drill.flick_error((0, 1), (0, 1)), 0.0)
        self.assertAlmostEqual(drill.flick_error((0, 1), (1, 1)), 45.0)
        self.assertAlmostEqual(drill.flick_error((0, 1), (1, 0)), 90.0)
        self.assertAlmostEqual(drill.flick_error((0, 1), (0, -1)), 180.0)
        self.assertAlmostEqual(drill.flick_error((1, 0), (-1, 1)), 135.0)

    def test_magnitude_of_a_half_vector(self):
        self.assertAlmostEqual(drill.magnitude((0.3, 0.4)), 0.5)


class ScoreTests(unittest.TestCase):
    def test_flick_accuracy_penalises_error_and_misses(self):
        self.assertAlmostEqual(drill.flick_accuracy(0), 1.0)
        self.assertAlmostEqual(drill.flick_accuracy(6), 1 - 6 / 45, places=6)
        self.assertAlmostEqual(drill.flick_accuracy(45), 0.0)
        self.assertAlmostEqual(drill.flick_accuracy(90), 0.0)
        self.assertAlmostEqual(drill.flick_accuracy(None), 0.0)

    def test_flick_speed_boundaries(self):
        self.assertAlmostEqual(drill.flick_speed(200), 1.0)
        self.assertAlmostEqual(drill.flick_speed(500), 0.5)
        self.assertAlmostEqual(drill.flick_speed(800), 0.0)
        self.assertAlmostEqual(drill.flick_speed(100), 1.0)
        self.assertAlmostEqual(drill.flick_speed(1000), 0.0)

    def test_rep_score_matches_the_design_example(self):
        flicks = [{'reaction_ms': 300, 'error_deg': 6},
                  {'reaction_ms': 260, 'error_deg': 10}]
        self.assertEqual(drill.rep_score(flicks, 2), 89)
        third = flicks + [{'reaction_ms': 300, 'error_deg': 6}]
        self.assertEqual(drill.rep_score(third, 2), 79)
        self.assertEqual(drill.rep_score([], 2), 0)

    def test_wasted_flick_scores_zero_accuracy_but_keeps_speed(self):
        flicks = [{'reaction_ms': 300, 'error_deg': None},
                  {'reaction_ms': 300, 'error_deg': 0}]
        self.assertEqual(drill.rep_score(flicks, 1), 60)

    def test_rep_outcome_requires_par_and_every_flick_within_clean_angle(self):
        clean = [{'reaction_ms': 300, 'error_deg': 6},
                 {'reaction_ms': 300, 'error_deg': 10}]
        self.assertEqual(drill.rep_outcome(clean, 2, 2), 'clean')
        self.assertEqual(drill.rep_outcome(
            [{'reaction_ms': 300, 'error_deg': 15}], 1, 2), 'clean')
        self.assertEqual(drill.rep_outcome(clean, 3, 2), 'rough')
        self.assertEqual(drill.rep_outcome(
            [{'reaction_ms': 300, 'error_deg': 30}], 1, 1), 'rough')
        self.assertEqual(drill.rep_outcome(
            [{'reaction_ms': 300, 'error_deg': None}], 0, 1), 'rough')
        self.assertEqual(drill.rep_outcome(clean, 2, 2, timed_out=True), 'timeout')


class SummaryTests(unittest.TestCase):
    def test_summary_aggregates_flicks_reps_and_routes(self):
        results = [
            {'outcome': 'clean', 'score': 89, 'hops': 2, 'par': 2,
             'duration_ms': 1000.0, 'reaction_ms': 280.0, 'error_deg': 8.0},
            {'outcome': 'rough', 'score': 60, 'hops': 3, 'par': 2,
             'duration_ms': 1200.0, 'reaction_ms': 400.0, 'error_deg': 20.0},
            {'outcome': 'timeout', 'score': 0, 'hops': 2, 'par': 2,
             'duration_ms': 5000.0, 'reaction_ms': None, 'error_deg': None},
        ]
        flicks = [
            {'reaction_ms': 300.0, 'error_deg': 6.0},
            {'reaction_ms': 260.0, 'error_deg': 10.0},
            {'reaction_ms': 400.0, 'error_deg': 20.0},
        ]
        summary = drill.summarize(results, flicks)
        self.assertEqual(summary['completed'], 3)
        self.assertEqual(summary['clean'], 1)
        self.assertEqual(summary['score'], 50)
        self.assertEqual(summary['best'], 89)
        self.assertEqual(summary['median_reaction_ms'], 300.0)
        self.assertEqual(summary['mean_error_deg'], 12.0)
        self.assertEqual(summary['mean_hops'], 2.3)
        self.assertEqual(summary['perfect_routes'], 1)

    def test_under_par_route_counts_as_perfect(self):
        results = [
            {'outcome': 'clean', 'score': 96, 'hops': 1, 'par': 2,
             'duration_ms': 1000.0, 'reaction_ms': 300.0, 'error_deg': 5.0},
            {'outcome': 'rough', 'score': 50, 'hops': 2, 'par': 1,
             'duration_ms': 1000.0, 'reaction_ms': 300.0, 'error_deg': 30.0},
        ]
        summary = drill.summarize(results, [])
        self.assertEqual(summary['perfect_routes'], 1)
        self.assertEqual(summary['mean_hops'], 1.5)

    def test_empty_summary(self):
        summary = drill.summarize([])
        self.assertEqual(summary['completed'], 0)
        self.assertEqual(summary['clean'], 0)
        self.assertEqual(summary['score'], 0)
        self.assertEqual(summary['best'], 0)
        self.assertEqual(summary['perfect_routes'], 0)
        self.assertIsNone(summary['median_reaction_ms'])
        self.assertIsNone(summary['mean_error_deg'])
        self.assertIsNone(summary['mean_hops'])


class FixedRandom:
    """Uniform returns the midpoint; choice returns the first candidate."""

    def uniform(self, low, high):
        return (low + high) / 2

    def choice(self, items):
        return items[0]


def scene(start, players, target, par):
    return {'start': {'label': 'start', 'x': start[0], 'y': start[1]},
            'players': [{'label': label, 'x': x, 'y': y} for label, x, y in players],
            'target': target, 'par': par}


DIRECT_SCENE = scene((10.0, 10.0), [('9', 35.0, 10.0)], '9', 1)
FAR_SCENE = scene((10.0, 10.0), [('9', 60.0, 10.0)], '9', 1)
DETOUR_SCENE = scene((10.0, 10.0), [('2', 10.0, 30.0), ('9', 30.0, 10.0)], '9', 1)
TWO_HOP_SCENE = scene((10.0, 10.0), [('2', 20.0, 10.0), ('9', 30.0, 10.0)], '9', 2)
PEAK_SCENE = scene((10.0, 10.0), [('9', 20.0, 20.0)], '9', 1)
CYCLE_SCENE = scene((10.0, 10.0), [('2', 20.0, 10.0), ('9', 50.0, 10.0)], '9', 2)
ALIGN_SCENE = scene((10.0, 10.0), [('2', 15.0, 14.0), ('9', 25.0, 10.0)], '9', 1)


class EngineTests(unittest.TestCase):
    def make(self, scene_value=DIRECT_SCENE):
        engine = drill.DrillEngine(rng=FixedRandom())
        engine.reset(1000.0)
        patcher = patch.object(drill, 'make_scene', return_value=scene_value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return engine

    def flick(self, engine, vector, crossing_stamp, resolve_after=0.05):
        engine.observe(vector, crossing_stamp)
        engine.observe((0.0, 0.0), crossing_stamp + 0.001)
        engine.tick(crossing_stamp + resolve_after)

    def test_waiting_state_is_empty_before_the_first_rep(self):
        engine = self.make()
        engine.tick(1000.2)
        state = engine.state()
        self.assertEqual(state['phase'], 'waiting')
        self.assertIsNone(state['start'])
        self.assertIsNone(state['current'])
        self.assertIsNone(state['hop'])
        self.assertIsNone(state['target'])
        self.assertIsNone(state['result'])
        self.assertEqual(state['players'], [])
        self.assertEqual(state['path'], [])
        self.assertEqual(state['summary']['completed'], 0)

    def test_first_prompt_waits_for_the_delay(self):
        engine = self.make()
        engine.tick(1000.59)
        self.assertEqual(engine.state()['phase'], 'waiting')
        engine.tick(1000.61)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['rep'], 1)
        self.assertEqual(state['current']['label'], 'start')
        self.assertEqual(state['target'], '9')
        self.assertEqual(state['par'], 1)
        self.assertEqual(state['hops'], 0)
        self.assertIsNotNone(state['start'])
        self.assertEqual([player['label'] for player in state['players']], ['9'])
        self.assertTrue(state['players'][0]['target'])

    def test_two_hop_rep_moves_cursor_records_both_hops_and_completes_at_par(self):
        engine = self.make(TWO_HOP_SCENE)
        engine.tick(1000.61)
        self.assertEqual(engine.state()['par'], 2)
        self.flick(engine, (1.0, 0.0), 1000.91)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['hops'], 1)
        self.assertEqual(state['current']['label'], '2')
        self.assertEqual([point['label'] for point in state['path']], ['start', '2'])
        self.assertEqual(state['hop'], {'index': 1, 'from': 'start', 'to': '2',
                                        'reaction_ms': 300.0, 'error_deg': 0.0,
                                        'outcome': 'switch'})
        self.assertIsNone(state['result'])
        self.flick(engine, (1.0, 0.0), 1001.26)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['hops'], 2)
        self.assertEqual(state['current']['label'], '9')
        self.assertEqual([point['label'] for point in state['path']], ['start', '2', '9'])
        self.assertEqual(state['hop'], {'index': 2, 'from': '2', 'to': '9',
                                        'reaction_ms': 300.0, 'error_deg': 0.0,
                                        'outcome': 'switch'})
        self.assertEqual(state['result'], {'outcome': 'clean', 'score': 95, 'hops': 2,
                                           'par': 2, 'duration_ms': 700.0,
                                           'reaction_ms': 300.0, 'error_deg': 0.0,
                                           'max_error_deg': 0.0})
        self.assertEqual(state['summary']['completed'], 1)
        self.assertEqual(state['summary']['clean'], 1)
        self.assertEqual(state['summary']['score'], 95)
        self.assertEqual(state['summary']['mean_hops'], 2.0)
        self.assertEqual(state['summary']['perfect_routes'], 1)
        self.assertEqual(state['summary']['median_reaction_ms'], 300.0)

    def test_result_reports_max_flick_error_when_only_one_flick_is_inaccurate(self):
        engine = self.make(TWO_HOP_SCENE)
        engine.tick(1000.61)
        first = math.radians(15)
        self.flick(engine, (math.cos(first), math.sin(first)), 1000.91)
        self.assertEqual(engine.state()['hop']['error_deg'], 15.0)
        second = math.radians(-30)
        self.flick(engine, (math.cos(second), math.sin(second)), 1001.26)
        state = engine.state()
        self.assertEqual(state['result']['outcome'], 'rough')
        self.assertEqual(state['result']['hops'], 2)
        self.assertEqual(state['result']['par'], 2)
        self.assertEqual(state['result']['error_deg'], 22.5)
        self.assertEqual(state['result']['max_error_deg'], 30.0)

    def test_peak_vector_beats_the_crossing_report(self):
        engine = self.make(PEAK_SCENE)
        engine.tick(1000.61)
        engine.observe((0.6, 0.0), 1000.91)
        self.assertEqual(engine.state()['phase'], 'sampling')
        engine.observe((0.7, 0.7), 1000.92)
        engine.tick(1000.96)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['result']['error_deg'], 0.0)
        self.assertEqual(state['result']['outcome'], 'clean')
        self.assertEqual(state['result']['reaction_ms'], 300.0)

    def test_wasted_flick_increments_hops_and_keeps_the_cursor(self):
        engine = self.make(FAR_SCENE)
        engine.tick(1000.61)
        self.flick(engine, (-1.0, 0.0), 1000.91)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['hops'], 1)
        self.assertEqual(state['current']['label'], 'start')
        self.assertEqual([point['label'] for point in state['path']], ['start'])
        self.assertEqual(state['hop'], {'index': 1, 'from': 'start', 'to': None,
                                        'reaction_ms': 300.0, 'error_deg': None,
                                        'outcome': 'none'})
        self.assertIsNone(state['result'])
        self.assertEqual(state['summary']['perfect_routes'], 0)

    def test_extra_hop_lowers_the_route_and_score_against_a_direct_rep(self):
        direct = self.make(DIRECT_SCENE)
        direct.tick(1000.61)
        self.flick(direct, (1.0, 0.0), 1000.91)
        direct_state = direct.state()
        patcher = patch.object(drill, 'make_scene', return_value=DETOUR_SCENE)
        patcher.start()
        self.addCleanup(patcher.stop)
        detour = drill.DrillEngine(rng=FixedRandom())
        detour.reset(1000.0)
        detour.tick(1000.61)
        self.flick(detour, (0.0, 1.0), 1000.91)
        self.flick(detour, (1.0, -1.0), 1001.26)
        detour_state = detour.state()
        self.assertEqual(direct_state['result']['hops'], 1)
        self.assertEqual(detour_state['result']['hops'], 2)
        self.assertLess(detour_state['result']['score'], direct_state['result']['score'])
        self.assertEqual(direct_state['result']['outcome'], 'clean')
        self.assertEqual(detour_state['result']['outcome'], 'rough')

    def test_per_flick_timeout_ends_the_rep_as_timeout(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.tick(1005.62)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['result']['outcome'], 'timeout')
        self.assertEqual(state['result']['score'], 0)
        self.assertEqual(state['result']['hops'], 0)
        self.assertIsNone(state['result']['reaction_ms'])
        self.assertIsNone(state['result']['error_deg'])
        self.assertEqual(state['result']['duration_ms'], 5010.0)

    def test_crossing_after_the_deadline_scores_a_timeout(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.observe((1.0, 0.0), 1005.62)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['result']['outcome'], 'timeout')
        self.assertEqual(state['result']['score'], 0)

    def test_fifteen_second_rep_cap_ends_the_rep_as_timeout(self):
        engine = self.make(CYCLE_SCENE)
        engine.tick(1000.61)
        vector = (1.0, 0.0)
        landing = 1000.61
        for _ in range(3):
            crossing = landing + 4.0
            self.flick(engine, vector, crossing)
            landing = crossing + 0.05
            vector = (-1.0, 0.0) if engine.state()['current']['label'] == '2' else (1.0, 0.0)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['hops'], 3)
        engine.tick(1015.62)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['result']['outcome'], 'timeout')
        self.assertEqual(state['result']['score'], 0)
        self.assertEqual(state['result']['hops'], 3)

    def test_eight_hop_cap_ends_the_rep_as_timeout(self):
        engine = self.make(CYCLE_SCENE)
        engine.tick(1000.61)
        landing = 1000.61
        for hop in range(1, 9):
            vector = (1.0, 0.0) if engine.state()['current']['label'] == 'start' else (-1.0, 0.0)
            crossing = landing + 0.3
            self.flick(engine, vector, crossing)
            landing = crossing + 0.05
            state = engine.state()
            if hop < 8:
                self.assertEqual(state['phase'], 'prompt')
                self.assertEqual(state['hops'], hop)
            else:
                self.assertEqual(state['phase'], 'result')
                self.assertEqual(state['result']['outcome'], 'timeout')
                self.assertEqual(state['result']['score'], 0)
                self.assertEqual(state['result']['hops'], 8)

    def test_better_aligned_far_teammate_beats_a_nearer_offset_teammate(self):
        self.assertEqual(drill.reachable_hops(
            [ALIGN_SCENE['start']] + ALIGN_SCENE['players'], 'start', '9'), 1)
        engine = self.make(ALIGN_SCENE)
        engine.tick(1000.61)
        self.flick(engine, (1.0, 0.0), 1000.91)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['hops'], 1)
        self.assertEqual(state['current']['label'], '9')
        self.assertEqual(state['result']['outcome'], 'clean')
        self.assertEqual(state['result']['error_deg'], 0.0)

    def test_target_reached_on_the_eighth_hop_finishes_the_rep(self):
        engine = self.make(CYCLE_SCENE)
        engine.tick(1000.61)
        landing = 1000.61
        for hop in range(1, 9):
            current = engine.state()['current']['label']
            if hop == 8:
                self.assertEqual(current, '2')
                vector = (1.0, 0.0)
            else:
                vector = (1.0, 0.0) if current == 'start' else (-1.0, 0.0)
            crossing = landing + 0.3
            self.flick(engine, vector, crossing)
            landing = crossing + 0.05
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['hops'], 8)
        self.assertEqual(state['current']['label'], '9')
        self.assertEqual(state['result']['outcome'], 'rough')
        self.assertNotEqual(state['result']['score'], 0)

    def press_x(self, engine, stamp):
        engine.observe((0.0, 0.0), stamp, False)
        engine.observe((0.0, 0.0), stamp + 0.001, True)
        engine.tick(stamp + 0.001)

    def test_twentieth_rep_completes_the_session(self):
        engine = self.make(DIRECT_SCENE)
        engine.tick(1000.61)
        now = 1000.61
        for rep in range(1, 21):
            state = engine.state()
            self.assertEqual(state['phase'], 'prompt')
            self.assertEqual(state['rep'], rep)
            crossing = now + 0.3
            self.flick(engine, (1.0, 0.0), crossing)
            resolved = crossing + 0.05
            state = engine.state()
            self.assertEqual(state['phase'], 'result')
            self.assertEqual(state['result']['hops'], 1)
            if rep == 20:
                self.assertEqual(engine.state()['phase'], 'result')
                self.press_x(engine, resolved + 0.2)
                break
            self.press_x(engine, resolved + 0.2)
            state = engine.state()
            self.assertEqual(state['phase'], 'prompt')
            self.assertEqual(state['rep'], rep + 1)
            now = resolved + 0.201
        state = engine.state()
        self.assertEqual(state['phase'], 'complete')
        self.assertEqual(state['summary']['completed'], 20)
        self.assertEqual(state['summary']['clean'], 20)
        self.assertEqual(state['summary']['score'], 95)
        self.assertEqual(state['summary']['mean_hops'], 1.0)
        self.assertEqual(state['summary']['perfect_routes'], 20)

    def test_result_stays_until_x_is_pressed(self):
        engine = self.make()
        engine.tick(1000.61)
        self.flick(engine, (1.0, 0.0), 1000.91)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        engine.observe((0.0, 0.0), 1001.0)
        for now in (1001.2, 1002.0, 1010.0):
            engine.tick(now)
            self.assertEqual(engine.state()['phase'], 'result')
            self.assertEqual(engine.state()['rep'], 1)
        self.press_x(engine, 1010.1)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['rep'], 2)

    def test_x_press_advances_to_the_next_rep(self):
        engine = self.make()
        engine.tick(1000.61)
        self.flick(engine, (1.0, 0.0), 1000.91)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((0.0, 0.0), 1001.0)
        engine.tick(1002.0)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((0.0, 0.0), 1002.1, False)
        engine.observe((0.0, 0.0), 1002.1, True)
        engine.tick(1002.1)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['rep'], 2)

    def test_pressing_x_while_stick_deflected_waits_for_neutral_before_next_rep(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.observe((1.0, 0.0), 1000.91)
        engine.tick(1000.96)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((1.0, 0.0), 1001.0, False)
        engine.observe((1.0, 0.0), 1001.01, True)
        engine.tick(1001.01)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((1.0, 0.0), 1001.1, False)
        engine.tick(1001.2)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((0.0, 0.0), 1001.3, False)
        engine.tick(1001.31)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.tick(1001.46)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['rep'], 2)

    def test_holding_x_from_before_the_result_does_not_advance(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.observe((1.0, 0.0), 1000.91, True)
        engine.tick(1000.96)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((0.0, 0.0), 1001.0, True)
        for now in (1001.2, 1002.0):
            engine.tick(now)
            self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((0.0, 0.0), 1002.1, False)
        engine.tick(1002.2)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((0.0, 0.0), 1002.3, True)
        engine.tick(1002.3)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['rep'], 2)

    def test_held_stick_blocks_the_next_prompt(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.observe((1.0, 0.0), 1000.91)
        engine.tick(1000.96)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((1.0, 0.0), 1001.0)
        engine.observe((1.0, 0.0), 1001.01, True)
        for now in (1001.2, 1001.8, 1002.4, 1003.0):
            engine.tick(now)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.observe((0.0, 0.0), 1003.1)
        engine.tick(1003.2)
        self.assertEqual(engine.state()['phase'], 'result')
        engine.tick(1003.26)
        self.assertEqual(engine.state()['phase'], 'prompt')

    def test_deflected_stick_between_hops_blocks_the_next_flick_until_neutral(self):
        engine = self.make(TWO_HOP_SCENE)
        engine.tick(1000.61)
        engine.observe((1.0, 0.0), 1000.91)
        engine.tick(1000.96)
        state = engine.state()
        self.assertEqual(state['phase'], 'prompt')
        self.assertEqual(state['hops'], 1)
        engine.observe((1.0, 0.0), 1001.1)
        self.assertEqual(engine.state()['phase'], 'prompt')
        self.assertEqual(engine.state()['hops'], 1)
        engine.tick(1001.2)
        self.assertEqual(engine.state()['phase'], 'prompt')
        engine.observe((0.0, 0.0), 1001.25)
        engine.observe((1.0, 0.0), 1001.3)
        self.assertEqual(engine.state()['phase'], 'sampling')
        engine.tick(1001.36)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['hops'], 2)
        self.assertEqual(state['result']['outcome'], 'clean')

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
        engine.observe((1.0, 0.0), 1000.85)
        engine.observe((0.0, 0.0), 1000.86)
        engine.tick(1000.90)
        state = engine.state()
        self.assertEqual(state['phase'], 'result')
        self.assertEqual(state['result']['outcome'], 'clean')
        self.assertEqual(state['result']['error_deg'], 0.0)
        self.assertEqual(state['result']['reaction_ms'], 240.0)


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
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.live = self.directory / 'controller-drill.json'

    def wait_for(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def live_state(self):
        try:
            return json.loads(self.live.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def test_constructing_clears_a_stale_running_live_file(self):
        self.live.write_text(json.dumps({'running': True, 'phase': 'sampling',
                                         'rep': 19, 'reps': 20}))
        tester = drill.ControllerDrill(self.directory, FakeLibrary())
        self.addCleanup(tester.close)
        data = self.live_state()
        self.assertFalse(data['running'])
        self.assertEqual(data['phase'], 'idle')
        self.assertEqual(data['rep'], 0)
        self.assertEqual(data['players'], [])
        self.assertEqual(data['summary']['completed'], 0)

    def test_start_arms_ready_and_x_press_starts_waiting_session_and_stop_clears_running(self):
        handle = ScriptedHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        self.assertEqual(tester.snapshot()['phase'], 'idle')
        tester.start()
        self.assertTrue(self.wait_for(self.live.exists))
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'ready'))
        data = self.live_state()
        self.assertFalse(data['running'])
        self.assertEqual(data['geometry'], 'player')
        self.assertEqual(data['reps'], 20)
        self.assertEqual(data['pitch'], {'width': 100.0, 'height': 68.0})
        self.assertIsNone(data['start'])
        self.assertIsNone(data['current'])
        self.assertEqual(data['path'], [])
        self.assertEqual(data['players'], [])
        self.assertIsNone(data['target'])
        self.assertIsNone(data['hop'])
        self.assertIsNone(data['result'])
        self.assertEqual(data['hops'], 0)
        self.assertIn('axes', data)
        self.assertIn('summary', data)
        handle.payload = x_report()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'waiting'
                                      and self.live_state().get('running') is True))
        tester.stop()
        data = self.live_state()
        self.assertFalse(data['running'])
        self.assertEqual(data['phase'], 'stopped')
        self.assertTrue(handle.closed)

    def test_start_waits_for_xbox_a_and_ignores_xbox_x(self):
        handle = ScriptedHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'ready'))
        handle.payload = xbox_x_report()
        time.sleep(0.1)
        self.assertEqual(self.live_state().get('phase'), 'ready')
        handle.payload = x_report()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'waiting'
                                      and self.live_state().get('running') is True))

    def test_busy_interface_publishes_the_owner_message(self):
        class Busy(FakeLibrary):
            def open(self, device, interface_number):
                raise controller.ControllerBusy(controller.busy_message('winedevice'))

        tester = drill.ControllerDrill(self.directory, Busy())
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live.exists()))
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'error'))
        data = self.live_state()
        self.assertFalse(data['running'])
        self.assertIn('winedevice', data['error'])
        self.assertFalse(tester.snapshot()['running'])

    def test_disconnect_publishes_one_error_and_releases_the_handle(self):
        handle = FakeHandle(controller.ControllerUnavailable('The controller was disconnected.'))
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'error'))
        self.assertFalse(tester.snapshot()['running'])
        self.assertEqual(tester.snapshot()['error'], 'The controller was disconnected.')
        self.assertTrue(handle.closed)

    def test_missing_controller_degrades_to_an_error(self):
        tester = drill.ControllerDrill(self.directory, FakeLibrary(devices=[]))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'error'))
        self.assertIn('No XInput controller', tester.snapshot()['error'])
        self.assertFalse(tester.snapshot()['running'])

    def test_repeated_start_does_not_create_a_second_reader(self):
        tester = drill.ControllerDrill(self.directory, FakeLibrary())
        self.addCleanup(tester.close)
        tester.start()
        tester.start()
        self.assertEqual(sum(1 for thread in threading.enumerate()
                             if thread.name.startswith('controller-drill')), 1)

    def test_stop_mid_prompt_publishes_stopped_and_releases_the_handle(self):
        handle = ScriptedHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'ready'))
        handle.payload = x_report()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'prompt'))
        tester.stop()
        data = self.live_state()
        self.assertFalse(data['running'])
        self.assertEqual(data['phase'], 'stopped')
        self.assertTrue(handle.closed)

    def test_single_rep_session_waits_for_x_then_completes_and_keeps_listening(self):
        handle = ScriptedHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle),
                                       rng=FixedRandom(), reps=1)
        self.addCleanup(tester.close)
        with patch.object(drill, 'make_scene', return_value=DIRECT_SCENE):
            tester.start()
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'ready'))
            handle.payload = x_report()
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'prompt'))
            state = self.live_state()
            current = state['current']
            target = next(player for player in state['players']
                          if player['label'] == state['target'])
            dx, dy = target['x'] - current['x'], target['y'] - current['y']
            length = math.hypot(dx, dy)
            handle.payload = stick_report(dx / length, dy / length)
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'result'))
            state = self.live_state()
            self.assertTrue(state['running'])
            self.assertEqual(state['result']['outcome'], 'clean')
            handle.payload = x_report()
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'complete'))
        data = self.live_state()
        self.assertFalse(data['running'])
        self.assertEqual(data['result']['outcome'], 'clean')
        self.assertEqual(data['summary']['completed'], 1)
        self.assertFalse(handle.closed)
        tester.close()
        self.assertTrue(handle.closed)

    def test_x_press_after_complete_starts_a_new_session(self):
        handle = ScriptedHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle),
                                       rng=FixedRandom(), reps=1)
        self.addCleanup(tester.close)
        with patch.object(drill, 'make_scene', return_value=DIRECT_SCENE):
            tester.start()
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'ready'))
            handle.payload = x_report()
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'prompt'))
            state = self.live_state()
            current = state['current']
            target = next(player for player in state['players']
                          if player['label'] == state['target'])
            dx, dy = target['x'] - current['x'], target['y'] - current['y']
            length = math.hypot(dx, dy)
            handle.payload = stick_report(dx / length, dy / length)
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'result'))
            handle.payload = x_report()
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'complete'))
            handle.payload = x_report(False)
            time.sleep(0.05)
            handle.payload = x_report(True)
            self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'waiting'
                                          and self.live_state().get('running') is True))
            self.assertEqual(self.live_state()['summary']['completed'], 0)
        tester.stop()
        self.assertTrue(handle.closed)


def stick_report(right_x, right_y):
    payload = bytearray(20)
    payload[0], payload[1] = 0x00, 0x14
    payload[10:12] = int(right_x * 32767).to_bytes(2, 'little', signed=True)
    payload[12:14] = int(right_y * 32767).to_bytes(2, 'little', signed=True)
    return bytes(payload)


def x_report(pressed=True):
    payload = bytearray(20)
    payload[0], payload[1] = 0x00, 0x14
    if pressed:
        payload[3] = 0x10
    return bytes(payload)


def xbox_x_report():
    payload = bytearray(20)
    payload[0], payload[1] = 0x00, 0x14
    payload[3] = 0x40
    return bytes(payload)


class ScriptedHandle(FakeHandle):
    def __init__(self):
        super().__init__()
        self.payload = None

    def read(self, timeout_ms):
        time.sleep(0.005)
        payload, self.payload = self.payload, None
        return payload


class DrillWiringTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.live = self.directory / 'controller-drill.json'

    def live_state(self):
        try:
            return json.loads(self.live.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def wait_for(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_scripted_report_is_decoded_and_scored_against_the_published_geometry(self):
        handle = ScriptedHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle),
                                       rng=random.Random(4))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'ready'))
        handle.payload = x_report()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'prompt'))
        state = self.live_state()
        current = state['current']
        target = next(player for player in state['players'] if player['label'] == state['target'])
        dx, dy = target['x'] - current['x'], target['y'] - current['y']
        length = math.hypot(dx, dy)
        direction = (dx / length, dy / length)
        selection_players = [state['start']] + state['players']
        expected_label = drill.resolve_selection(selection_players, current['label'], direction)
        selected = next(player for player in state['players']
                        if player['label'] == expected_label)
        expected_error = drill.flick_error((selected['x'] - current['x'],
                                            selected['y'] - current['y']), direction)
        handle.payload = stick_report(direction[0], direction[1])
        self.assertTrue(self.wait_for(lambda: self.live_state().get('hop') is not None))
        state = self.live_state()
        self.assertAlmostEqual(state['axes']['x'], round(direction[0], 3), places=3)
        self.assertAlmostEqual(state['axes']['y'], round(direction[1], 3), places=3)
        hop = state['hop']
        self.assertEqual(hop['index'], 1)
        self.assertEqual(hop['from'], 'start')
        self.assertEqual(hop['to'], expected_label)
        self.assertEqual(hop['outcome'], 'switch')
        self.assertAlmostEqual(hop['error_deg'], expected_error, delta=0.3)
        self.assertLess(hop['reaction_ms'], 5000)
        self.assertEqual(state['path'][-1]['label'], expected_label)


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


class PublishLockTests(unittest.TestCase):
    def test_publish_is_serialised_across_threads(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        tester = drill.ControllerDrill(temporary.name, FakeLibrary())
        self.addCleanup(tester.close)
        real_save = controller.save_live
        state = {'active': 0, 'max': 0}
        guard = threading.Lock()

        def slow_save(path, data):
            with guard:
                state['active'] += 1
                state['max'] = max(state['max'], state['active'])
            time.sleep(0.001)
            with guard:
                state['active'] -= 1
            real_save(path, data)

        def worker():
            for _ in range(20):
                tester.publish(force=True)

        with patch.object(controller, 'save_live', slow_save):
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(state['max'], 1)
