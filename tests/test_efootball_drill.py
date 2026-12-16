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
        self.assertEqual([player['label'] for player in scene['players']], list(drill.LAYOUT_LABELS))
        self.assertIn(scene['target'], [player['label'] for player in scene['players']])

    def test_current_player_moves_between_reps(self):
        scenes = [drill.make_scene(random.Random(seed)) for seed in range(6)]
        positions = {(scene['current']['x'], scene['current']['y']) for scene in scenes}
        self.assertEqual(len(positions), 6)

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
