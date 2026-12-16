from concurrent.futures import Future
import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import recording
from efootball_net.history import ActivityDetector
from efootball_net.monitor import Monitor, main
from efootball_net.video_recording import VideoRecorder, configure, read_json, save_json


class InlineExecutor:
    def __init__(self, **_):
        pass

    def submit(self, function, *args):
        future = Future()
        try:
            future.set_result(function(*args))
        except Exception as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_):
        pass


class NetworkVideoTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.executor_patch = patch('efootball_net.video_recording.ThreadPoolExecutor', InlineExecutor)
        self.executor_patch.start()
        self.recorder = VideoRecorder(self.root)
        self.recorder.capture_state = self.root / 'capture.json'
        self.recorder.suppressed_state = self.root / 'suppressed.json'
        self.operations = []
        self.resumes = []
        self.recorder.run = self.run_recorder
        self.detector = ActivityDetector()

    def tearDown(self):
        self.recorder.close()
        self.executor_patch.stop()
        self.temporary.cleanup()

    def run_recorder(self, operation, identifier, resume_of=None):
        self.operations.append((operation, identifier))
        if resume_of:
            self.resumes.append(resume_of)
        current = read_json(self.recorder.capture_state)
        if operation == 'start' and current.get('phase') not in ('recording', 'starting', 'stopping'):
            current = {'id': identifier, 'phase': 'recording', 'capture_started': True,
                       'resume_of': resume_of}
        elif operation == 'stop' and current.get('id') == identifier:
            current['phase'] = 'queued'
        save_json(self.recorder.capture_state, current)
        return current

    def tick(self):
        self.recorder.tick('session', self.detector.current, force=True)

    def traffic(self, at, endpoint='one'):
        self.detector.update(at, [{'candidate': True, 'id': endpoint,
                                  'remote_ip': '34.1.2.3', 'remote_port': 5735}])
        self.tick()
        self.tick()

    def test_disabled_monitor_never_starts_a_video(self):
        self.traffic(100)
        self.assertEqual(self.operations, [])

    def test_quiet_grace_then_new_match_at_same_endpoint(self):
        configure(self.root, True)
        self.traffic(100)
        first = self.recorder.owned
        for at in (101, 110, 115):
            self.detector.update(at, [])
            self.tick()
        self.assertEqual(self.operations, [('start', first)])
        self.detector.update(116, [])
        self.tick()
        self.tick()
        self.assertEqual(self.operations[-1], ('stop', first))
        self.traffic(120)
        self.assertEqual([operation for operation, _ in self.operations], ['start', 'stop', 'start'])
        self.assertNotEqual(self.recorder.owned, first)

    def test_endpoint_change_closes_previous_video_before_starting_next(self):
        configure(self.root, True)
        self.traffic(100)
        first = self.recorder.owned
        self.traffic(101, 'two')
        self.tick()
        self.assertEqual(self.operations[:2], [('start', first), ('stop', first)])
        self.assertEqual(self.operations[2][0], 'start')
        self.assertNotEqual(self.operations[2][1], first)

    def test_manual_stop_is_not_restarted_until_next_match(self):
        configure(self.root, True)
        self.traffic(100)
        save_json(self.recorder.capture_state, {'id': self.recorder.owned, 'phase': 'queued'})
        for _ in range(5):
            self.tick()
        self.assertEqual(len(self.operations), 1)
        self.assertEqual(self.recorder.phase, 'stopped')

    def fail_capture(self, reason='capture_error'):
        save_json(self.recorder.capture_state, {'id': self.recorder.owned, 'phase': 'queued',
            'capture_started': True, 'stop_reason': reason, 'capture_error': 'Stream stopped'})

    def test_unexpected_stream_failure_resumes_in_new_file_after_backoff(self):
        configure(self.root, True)
        self.traffic(100)
        first = self.recorder.owned
        self.fail_capture()
        with patch('efootball_net.video_recording.time.monotonic', return_value=500):
            self.tick()
            self.assertEqual(self.recorder.phase, 'recovering')
            self.tick()
            self.assertEqual(len(self.operations), 1)
        with patch('efootball_net.video_recording.time.monotonic', return_value=504):
            self.tick()
            self.tick()
        self.assertEqual(self.resumes, [first])
        self.assertNotEqual(self.recorder.owned, first)
        self.assertEqual(self.recorder.phase, 'recording')

    def test_storage_and_deliberate_stops_do_not_restart_same_match(self):
        configure(self.root, True)
        for index, reason in enumerate(['low_storage', 'stop_requested', 'duration_limit',
                                        'user_stopped', 'system_stopped', 'window_closed', 'permission_denied']):
            self.traffic(100 + index, str(index))
            starts = sum(op == 'start' for op, _ in self.operations)
            self.fail_capture(reason)
            with patch('efootball_net.video_recording.time.monotonic', return_value=500):
                self.tick()
            with patch('efootball_net.video_recording.time.monotonic', return_value=600):
                self.tick()
                self.tick()
            self.assertEqual(sum(op == 'start' for op, _ in self.operations), starts, reason)
            self.assertIsNone(self.recorder.recovery, reason)

    def test_manual_stop_wins_even_if_stream_also_reports_error(self):
        configure(self.root, True)
        self.traffic(100)
        save_json(self.recorder.suppressed_state, {'recording_id': self.recorder.owned})
        self.fail_capture()
        self.tick()
        self.tick()
        self.assertIsNone(self.recorder.recovery)
        self.assertEqual(len(self.operations), 1)

    def test_recovery_is_bounded_to_three_attempts_per_match(self):
        configure(self.root, True)
        self.traffic(100)
        for index in range(4):
            self.fail_capture()
            with patch('efootball_net.video_recording.time.monotonic', return_value=500 + 10 * index):
                self.tick()
            with patch('efootball_net.video_recording.time.monotonic', return_value=504 + 10 * index):
                self.tick()
                self.tick()
        self.assertEqual(len(self.resumes), 3)
        self.assertEqual(self.recorder.recovery_attempts, 3)
        self.assertIsNone(self.recorder.owned)
        self.assertEqual(self.recorder.phase, 'error')

    def test_disabling_during_recovery_cancels_continuation(self):
        configure(self.root, True)
        self.traffic(100)
        self.fail_capture()
        with patch('efootball_net.video_recording.time.monotonic', return_value=500):
            self.tick()
        configure(self.root, False)
        with patch('efootball_net.video_recording.time.monotonic', return_value=510):
            self.tick()
        self.assertIsNone(self.recorder.recovery)
        self.assertEqual(len(self.operations), 1)

    def test_existing_manual_recording_is_never_owned_or_stopped(self):
        configure(self.root, True)
        manual = {'id': 'a' * 32, 'phase': 'recording'}
        save_json(self.recorder.capture_state, manual)
        self.traffic(100)
        self.assertIsNone(self.recorder.owned)
        self.assertEqual(self.recorder.phase, 'external')
        configure(self.root, False)
        self.tick()
        self.recorder.close()
        self.assertEqual([operation for operation, _ in self.operations], ['start'])
        self.assertEqual(read_json(self.recorder.capture_state), manual)

    def test_disable_and_close_each_finish_owned_recording(self):
        configure(self.root, True)
        self.traffic(100)
        first = self.recorder.owned
        configure(self.root, False)
        self.tick()
        self.tick()
        self.assertEqual(self.operations[-1], ('stop', first))
        configure(self.root, True)
        self.tick()
        self.tick()
        second = self.recorder.owned
        self.recorder.close()
        self.assertEqual(self.operations[-1], ('stop', second))
        self.assertIsNone(read_json(self.recorder.state_path)['recording_id'])
        # A normal shutdown's null ID must also be readable at next launch.
        fresh = VideoRecorder(self.root)
        fresh.close()

    def test_monitor_restart_cleans_up_only_saved_owned_id(self):
        configure(self.root, True)
        self.traffic(100)
        previous = self.recorder.owned
        restarted = VideoRecorder(self.root)
        restarted.capture_state = self.recorder.capture_state
        restarted.run = self.run_recorder
        try:
            restarted.tick(None, None, force=True)
            restarted.tick(None, None, force=True)
            self.assertEqual(self.operations[-1], ('stop', previous))
            self.assertIsNone(restarted.owned)
        finally:
            restarted.close()

    def test_failed_start_surfaces_error_without_repeated_attempts(self):
        configure(self.root, True)
        actual_run = self.recorder.run
        def fail(operation, identifier):
            if operation == 'start':
                self.operations.append((operation, identifier))
                raise RuntimeError('Screen recording permission denied')
            return actual_run(operation, identifier)
        self.recorder.run = fail
        self.traffic(100)
        for _ in range(5):
            self.tick()
        self.assertEqual([op for op, _ in self.operations], ['start', 'stop'])
        self.assertIn('permission denied', self.recorder.snapshot()['error'])

    def test_bridge_invokes_fixed_cli_without_shell_and_checks_errors(self):
        self.recorder.command = self.root / 'gamedesk'
        self.recorder.command.touch()
        with patch('efootball_net.video_recording.subprocess.run', return_value=Mock(
                returncode=0, stdout='{"id":"abc","phase":"recording"}', stderr='')) as run:
            state = VideoRecorder.run(self.recorder, 'start', 'b' * 32)
        self.assertEqual(state['phase'], 'recording')
        self.assertEqual(run.call_args.args[0], [str(self.recorder.command), 'record', '_network', 'start', 'b' * 32])
        self.assertNotIn('shell', run.call_args.kwargs)
        with patch('efootball_net.video_recording.subprocess.run', return_value=Mock(
                returncode=1, stdout='', stderr='Storage is full')):
            with self.assertRaisesRegex(RuntimeError, 'Storage is full'):
                VideoRecorder.run(self.recorder, 'start', 'b' * 32)

    def test_bridge_forwards_the_net_session_only_when_starting(self):
        self.recorder.command = self.root / 'gamedesk'
        self.recorder.command.touch()
        self.recorder.session = '20261211-202128-fe86e5'
        with patch('efootball_net.video_recording.subprocess.run', return_value=Mock(
                returncode=0, stdout='{"id":"abc","phase":"recording"}', stderr='')) as run:
            VideoRecorder.run(self.recorder, 'start', 'b' * 32)
            self.assertEqual(run.call_args.args[0], [str(self.recorder.command), 'record', '_network',
                                                     'start', 'b' * 32, '--session',
                                                     '20261211-202128-fe86e5'])
            self.assertEqual(self.recorder.snapshot()['session'], '20261211-202128-fe86e5')
            run.reset_mock()
            VideoRecorder.run(self.recorder, 'stop', 'b' * 32)
            self.assertNotIn('--session', run.call_args.args[0])

    def test_cli_enable_persists_setting_without_starting_capture(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(['recording', '--enable', '--directory', str(self.root)]), 0)
        self.assertEqual(json.loads(output.getvalue()), {'enabled': True})
        self.assertEqual(self.operations, [])

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': None, 'addresses': ['192.168.1.16']})
    def test_monitor_forwards_detected_activity_and_closes_bridge_on_quit(self, _):
        monitor = Monitor(self.root / 'monitor')
        bridge = Mock()
        monitor.video_recorder = bridge
        with patch.object(monitor, 'discover'), patch.object(monitor, 'update_sockets'), \
                patch.object(monitor, 'update_capture'), patch.object(monitor, 'update_probes'), \
                patch.object(monitor, 'update_research'), patch.object(monitor, 'snapshot', return_value={
                    'probe': None, 'gateway_probe': None, 'capture': {}}), \
                patch.object(monitor, 'log'):
            try:
                monitor.new_session({'pid': 123, 'name': 'game'})
                monitor.game = {'pid': 123, 'name': 'game'}
                flow = {'candidate': True, 'id': 'udp', 'protocol': 'UDP',
                        'remote_ip': '34.1.2.3', 'remote_port': 5735}
                with patch.object(monitor.tracker, 'view', return_value=[flow]), \
                        patch('efootball_net.monitor.group_connections', side_effect=lambda flows: flows):
                    monitor.tick()
                bridge.tick.assert_called_once_with(monitor.session['id'], monitor.activity_detector.current)
                self.assertIsNotNone(monitor.activity_detector.current)
                monitor.end_session()
                monitor.game = None
                monitor.tick()
                bridge.tick.assert_called_with(None, None)
            finally:
                monitor.close()
            bridge.close.assert_called_once()


class AsyncShutdownTests(unittest.TestCase):
    def test_stop_during_pending_start_remains_nonblocking_and_quit_serializes_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            configure(root, True)
            recorder = VideoRecorder(root)
            entered, release = threading.Event(), threading.Event()
            operations = []
            def run(operation, identifier):
                operations.append(operation)
                if operation == 'start':
                    entered.set()
                    if not release.wait(3):
                        raise RuntimeError('Test did not release startup')
                return {'id': identifier, 'phase': 'recording' if operation == 'start' else 'queued'}
            recorder.run = run
            try:
                recorder.tick('session', {'id': 'match'}, force=True)
                self.assertTrue(entered.wait(1))
                configure(root, False)
                recorder.tick(None, None, force=True)
                self.assertFalse(recorder.future.done())
                release.set()
                recorder.close()
                self.assertEqual(operations, ['start', 'stop'])
            finally:
                release.set()
                recorder.close()


class RecordingOwnershipTests(unittest.TestCase):
    def test_conditional_stop_cannot_signal_another_recording(self):
        state = {'id': 'a' * 32, 'phase': 'recording', 'pid': 123}
        with patch.object(recording, 'live_state', return_value=state), \
                patch.object(recording.os, 'kill') as kill, patch.object(recording, 'save_json') as save:
            self.assertEqual(recording.stop_recording(expected_id='b' * 32, manual=False), state)
        kill.assert_not_called()
        save.assert_not_called()

    def test_owned_stop_signals_worker_without_suppressing_next_match(self):
        state = {'id': 'a' * 32, 'phase': 'recording', 'pid': 123}
        with patch.object(recording, 'live_state', return_value=state), \
                patch.object(recording.os, 'kill') as kill, patch.object(recording, 'save_json') as save:
            recording.stop_recording(wait=False, expected_id=state['id'], manual=False)
        kill.assert_called_once_with(123, recording.signal.SIGUSR1)
        save.assert_not_called()

    def test_network_command_forwards_the_net_session(self):
        identifier, net_session = 'a' * 32, '20261211-202128-fe86e5'
        with patch.object(recording, 'config', return_value={'backend': 'local'}), \
                patch.object(recording, 'start_recording', return_value={'id': identifier, 'phase': 'recording'}) as start, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(recording.main(['_network', 'start', identifier, '--session', net_session]), 0)
        start.assert_called_once_with(automatic=True, session_id=identifier, net_session=net_session)

    def test_network_command_uses_local_backend_and_passes_reserved_id(self):
        identifier = 'a' * 32
        with patch.object(recording, 'config', return_value={'backend': 'local'}), \
                patch.object(recording, 'start_recording', return_value={'id': identifier, 'phase': 'recording'}) as start, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(recording.main(['_network', 'start', identifier]), 0)
        start.assert_called_once_with(automatic=True, session_id=identifier)
        self.assertEqual(json.loads(output.getvalue())['id'], identifier)
        with patch.object(recording, 'config', return_value={'backend': 'sunshine'}), \
                patch.object(recording, 'start_recording') as start, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(recording.main(['_network', 'start', identifier]), 1)
        start.assert_not_called()

    def test_new_session_id_must_be_valid_before_any_side_effect(self):
        with patch.object(recording, 'config') as config:
            with self.assertRaises(ValueError):
                recording.start_recording(session_id='bad/id')
            with self.assertRaises(ValueError):
                recording.start_recording(session_id='a' * 32, net_session='bad/session')
        config.assert_not_called()

    def test_capture_permission_error_is_not_reported_as_game_closed(self):
        with patch.object(recording, 'config', return_value={'backend': 'local'}), \
                patch.object(recording, 'live_state', return_value={}), \
                patch('local_backend.probe', return_value={'error': 'Mac screen capture permission required'}):
            with self.assertRaisesRegex(RuntimeError, 'screen capture permission required'):
                recording.start_recording()


if __name__ == '__main__':
    unittest.main()
