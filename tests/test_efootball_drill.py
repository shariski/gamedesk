"""Cursor switch drill geometry, scoring, engine, and live file behaviour."""
import json
import math
import random
from pathlib import Path
import tempfile
import threading
import time
import unittest
import unittest.mock
from unittest.mock import MagicMock

from efootball_net import controller, drill
from efootball_net import monitor as monitor_module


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
        x, y = self.target_vector(engine)
        cos, sin = math.cos(math.radians(40)), math.sin(math.radians(40))
        wrong = (0.6 * (x * cos - y * sin), 0.6 * (x * sin + y * cos))
        engine.observe(wrong, 1000.91)   # partial, off by 40 degrees
        engine.observe((x, y), 1000.92)  # actual peak toward the target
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

    def test_crossing_after_the_deadline_scores_a_timeout(self):
        engine = self.make()
        engine.tick(1000.61)
        engine.observe(self.target_vector(engine), 1005.62)
        result = engine.state()['result']
        self.assertEqual(result['outcome'], 'timeout')
        self.assertEqual(result['score'], 0)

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

    def test_start_publishes_a_waiting_session_and_stop_clears_running(self):
        handle = FakeHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        self.assertEqual(tester.snapshot()['phase'], 'idle')
        tester.start()
        self.assertTrue(self.wait_for(self.live.exists))
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'waiting'))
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
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'error'))
        data = json.loads(self.live.read_text())
        self.assertFalse(data['running'])
        self.assertIn('winedevice', data['error'])

    def test_disconnect_publishes_one_error_and_releases_the_handle(self):
        handle = FakeHandle(controller.ControllerUnavailable('The controller was disconnected.'))
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'error'))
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
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'error'))
        self.assertIn('No XInput controller', tester.snapshot()['error'])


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


def stick_report(right_x, right_y):
    payload = bytearray(20)
    payload[0], payload[1] = 0x00, 0x14
    payload[10:12] = int(right_x * 32767).to_bytes(2, 'little', signed=True)
    payload[12:14] = int(right_y * 32767).to_bytes(2, 'little', signed=True)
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

    def test_reports_are_decoded_into_the_right_stick_vector(self):
        handle = ScriptedHandle()
        tester = drill.ControllerDrill(self.directory, FakeLibrary(handle=handle), rng=random.Random(4))
        self.addCleanup(tester.close)
        tester.start()
        self.assertTrue(self.wait_for(lambda: self.live_state().get('phase') == 'prompt'))
        state = self.live_state()
        current = state['current']
        target = next(player for player in state['players'] if player['label'] == state['target'])
        expected = drill.flick_error((target['x'] - current['x'], target['y'] - current['y']), (0, 1))
        handle.payload = stick_report(0, 1)
        self.assertTrue(self.wait_for(lambda: self.live_state().get('result') is not None))
        state = self.live_state()
        self.assertEqual(state['axes'], {'x': 0.0, 'y': 1.0})
        self.assertAlmostEqual(state['result']['error_deg'], expected, delta=0.2)
        self.assertLess(state['result']['reaction_ms'], 5000)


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

        with unittest.mock.patch.object(controller, 'save_live', slow_save):
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(state['max'], 1)
