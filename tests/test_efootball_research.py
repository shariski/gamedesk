from concurrent.futures import Future
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock

from efootball_net.history import load_match_report, load_report, set_match_experience, set_match_mode
from efootball_net.monitor import Monitor
from efootball_net.research import build_insights, metric_summary
from efootball_net.system import parse_route, process_health, trace_route


class ResearchMetricTests(unittest.TestCase):
    def report(self):
        samples = []
        for at, rate, gap in [(0, 50, 50), (1, None, None), (2, 0, 20), (8, 60, 60), (9, None, None)]:
            samples.append({'at': at, 'incoming_pps': rate, 'outgoing_pps': rate,
                            'gap_max_ms': gap, 'gap_p95_ms': gap,
                            'incoming_bps': 1000, 'outgoing_bps': 2000,
                            'capture_status': 'off' if at == 2 else 'running'})
        return {'start': 0, 'end': 10, 'duration_seconds': 10, 'session': {}, 'samples': samples,
                'points': [{'at': at, 'host': host, 'kind': 'destination', 'ms': value}
                           for at, host, value in [(0, 'a', 10), (1, 'a', 20), (2, 'a', None),
                                                   (3, 'a', 100), (4, 'b', 1000), (5, 'a', 102)]]}

    def test_missing_and_zero_measurements_and_unobserved_time_are_distinct(self):
        metrics, quality = metric_summary(self.report(), trim_seconds=0)
        self.assertEqual(metrics['incoming_pps'], 50)
        self.assertEqual(metrics['incoming_kbps'], 1)
        self.assertEqual(quality['timeline_coverage_percent'], 70)
        self.assertEqual(quality['packet_coverage_percent'], 50)
        self.assertEqual(quality['capture_running_percent'], 40)
        self.assertAlmostEqual(metrics['gap_over_40_percent'], 40)
        self.assertEqual(metrics['rtt_variation_median_ms'], 6)
        self.assertIsNone(metrics['game_loss_percent'])
        self.assertIsNone(metrics['fps'])
        self.assertIsNone(metrics['frame_time_ms'])

    def test_unanswered_destination_still_has_passive_metrics(self):
        report = self.report()
        for point in report['points']:
            point['ms'] = None
        metrics, _ = metric_summary(report)
        self.assertIsNone(metrics['rtt_median_ms'])
        self.assertEqual(metrics['icmp_unanswered_percent'], 100)
        self.assertEqual(metrics['incoming_pps'], 50)

    def test_legacy_missing_capture_status_is_unavailable(self):
        report = self.report()
        for sample in report['samples']:
            sample.pop('capture_status')
        _, quality = metric_summary(report)
        self.assertIsNone(quality['capture_running_percent'])

    def test_device_observations_are_not_counted_again_when_held(self):
        report = self.report()
        for sample in report['samples']:
            sample['device'] = {'at': 1, 'cpu_percent': 20, 'rss_bytes': 1000000}
        report['samples'][-1]['device'] = {'at': 8, 'cpu_percent': 40, 'rss_bytes': 3000000}
        metrics, quality = metric_summary(report)
        self.assertEqual(quality['device_observations'], 2)
        self.assertEqual(metrics['process_cpu_percent'], 30)
        self.assertEqual(metrics['process_memory_mb'], 2)

    def test_counter_reset_does_not_invent_negative_or_entire_session_counts(self):
        report = self.report()
        for sample, seen in zip(report['samples'], [100, 120, 5, 10, 15]):
            sample['capture_health'] = {'headers_seen': seen, 'headers_parsed': seen, 'headers_truncated': 0}
        _, quality = metric_summary(report)
        self.assertEqual(quality['capture_counters']['headers_seen'], 30)
        self.assertIn('Unavailable', quality['capture_drop_status'])

    def test_setup_trim_removes_setup_outliers_without_trimming_short_recordings(self):
        report = self.report()
        report.update(end=200, duration_seconds=200)
        report['samples'] = [dict(report['samples'][0], at=1, incoming_pps=999),
                             dict(report['samples'][0], at=50, incoming_pps=53),
                             dict(report['samples'][0], at=180, incoming_pps=999)]
        metrics, quality = metric_summary(report)
        self.assertEqual(metrics['incoming_pps'], 53)
        self.assertEqual(quality['trim_seconds'], 45)


class ResearchArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sid = 'research-session'
        self.folder = self.root / 'sessions' / self.sid
        self.folder.mkdir(parents=True)
        self.activity = {'id': 'match-one', 'flow_id': 'game', 'host': '34.50.64.1', 'port': 5735,
                         'start': 0, 'end': 200, 'confidence': 'Estimated', 'trigger': 'UDP',
                         'location': {'provider': 'Google Cloud', 'city': 'Jakarta'}}
        summary = {'id': self.sid, 'started_at': 0, 'ended_at': 200, 'network': {'interface': 'en0'},
                   'markers': [], 'activities': [self.activity]}
        (self.folder / 'summary.json').write_text(json.dumps(summary))
        self.write('activity.jsonl', [{'kind': 'activity_ended', 'at': 200, 'activity': self.activity}])
        self.write('measurements.jsonl', [{'kind': 'icmp', 'at': 60, 'target': self.activity['host'], 'ms': None}])
        self.write('timeline.jsonl', [{'kind': 'sample', 'at': 60, 'selected_host': None, 'capture_status': 'running',
                                     'flows': [{'id': 'game', 'remote_ip': self.activity['host'], 'remote_port': 5735,
                                                'protocol': 'UDP', 'incoming_pps': 53, 'outgoing_pps': 53,
                                                'incoming_gap_max_ms': 20, 'interface': 'en0'}]}])

    def write(self, name, rows):
        (self.folder / name).write_text(''.join(json.dumps(row) + '\n' for row in rows))

    def tearDown(self):
        self.temporary.cleanup()

    def test_experience_preserves_mode_other_matches_and_incident_feedback(self):
        (self.folder / 'match_annotations.json').write_text(json.dumps({
            'match-one': {'incident_feedback': {'spike': {'noticed': True}}}, 'other': {'mode': 'Friend Match'}}))
        original = (self.folder / 'timeline.jsonl').read_bytes()
        set_match_mode(self.root, self.sid, 'match-one', 'Division')
        set_match_experience(self.root, self.sid, 'match-one', 'Heavy', 'From start', 'Heavy, even with low RTT')
        data = json.loads((self.folder / 'match_annotations.json').read_text())
        self.assertEqual(data['match-one']['mode'], 'Division')
        self.assertTrue(data['match-one']['incident_feedback']['spike']['noticed'])
        self.assertEqual(data['other']['mode'], 'Friend Match')
        self.assertEqual((self.folder / 'timeline.jsonl').read_bytes(), original)
        report = load_match_report(self.root, self.sid, 'match-one')
        self.assertEqual(report['research']['experience']['rating'], 'Heavy')
        self.assertEqual(report['samples'][0]['packet_interface'], 'en0')
        self.assertEqual((self.folder / 'match_annotations.json').stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            set_match_experience(self.root, self.sid, 'match-one', 'Excellent')
        with self.assertRaises(ValueError):
            set_match_experience(self.root, self.sid, 'match-one', 'Heavy', notes='x' * 1001)

    def test_insights_cache_invalidates_on_rating_and_route_changes(self):
        first = build_insights(self.root)
        self.assertEqual(len(first['matches']), 1)
        self.assertIsNone(first['matches'][0]['metrics']['rtt_median_ms'])
        self.assertEqual(first['matches'][0]['metrics']['incoming_pps'], 53)
        set_match_experience(self.root, self.sid, 'match-one', 'Smooth')
        second = build_insights(self.root)
        self.assertEqual(second['matches'][0]['experience']['rating'], 'Smooth')
        self.write('routes.jsonl', [{'kind': 'route_snapshot', 'id': 'r', 'at': 70, 'match_id': 'match-one',
                                   'target': self.activity['host'], 'status': 'partial', 'path_fingerprint': 'abc', 'hops': []}])
        third = build_insights(self.root)
        self.assertEqual(third['matches'][0]['route_count'], 1)
        self.assertEqual(third['matches'][0]['route_fingerprint'], 'abc')
        self.assertEqual(third['errors'], [])

    def test_reused_session_report_is_not_mutated(self):
        source = load_report(self.root, self.sid, include_flows=True)
        before = copy.deepcopy(source)
        load_match_report(self.root, self.sid, 'match-one', _source_report=source)
        self.assertEqual(source, before)


class RouteTests(unittest.TestCase):
    def test_route_parser_preserves_silent_hops_without_calling_them_loss(self):
        route = parse_route('34.50.64.1', 'traceroute to 34.50.64.1\n 1 192.168.1.1 0.0 ms\n 2 *\n 3 34.50.64.1 5.2 ms')
        self.assertEqual(route['status'], 'complete')
        self.assertEqual(route['hops'][0]['rtt_ms'], 0)
        self.assertIsNone(route['hops'][1]['ip'])
        self.assertIsNotNone(route['path_fingerprint'])
        self.assertEqual(parse_route('2001:db8::2', ' 1 2001:db8::1 1.2 ms')['status'], 'partial')
        self.assertIsNone(parse_route('34.50.64.1', ' 1 *\n 2 *')['path_fingerprint'])

    @patch('efootball_net.system.subprocess.Popen')
    def test_route_can_be_cancelled_without_waiting_for_full_timeout(self, popen):
        process = popen.return_value
        process.communicate.side_effect = [subprocess.TimeoutExpired('traceroute', .5), (b' 1 192.168.1.1 1 ms', b'')]
        process.returncode = -15
        cancel = threading.Event(); cancel.set()
        result = trace_route('34.50.64.1', cancel)
        process.terminate.assert_called_once()
        self.assertEqual(result['status'], 'cancelled')

    @patch('efootball_net.system.run')
    def test_device_metrics_are_process_counters_and_never_fps(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, '12.5 2048\n', '')
        result = process_health(123)
        self.assertEqual(result['rss_bytes'], 2097152)
        self.assertEqual(result['cpu_percent'], 12.5)
        self.assertIsNone(result['fps'])
        self.assertEqual(run.call_args[0][0][:3], ['/bin/ps', '-p', '123'])

    @patch('efootball_net.system.local_network', return_value={'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': []})
    def test_automatic_route_limits_and_late_result_stays_with_original_match(self, _):
        with tempfile.TemporaryDirectory() as folder:
            monitor = Monitor(folder)
            try:
                monitor.new_session({'pid': 123, 'name': 'game'})
                old_folder, old_session = monitor.history, monitor.session['id']
                flow = {'id': 'game', 'candidate': True, 'remote_ip': '34.50.64.1', 'remote_port': 5735,
                        'incoming_pps': 53, 'outgoing_pps': 53, 'first_seen': 100}
                monitor.flows = [flow]
                monitor.activity_event(monitor.activity_detector.update(100, [flow])[0])
                match_id = monitor.activity_detector.current['id']
                pending = Future()
                with patch.object(monitor.executor, 'submit', return_value=pending) as submit:
                    monitor.update_research(100)
                    monitor.update_research(101)
                    self.assertEqual(submit.call_count, 1)
                    self.assertEqual(monitor.route_context['match_id'], match_id)
                    monitor.new_session({'pid': 124, 'name': 'new-game'})
                    pending.set_result(parse_route('34.50.64.1', ' 1 34.50.64.1 5 ms'))
                    monitor.finish_route()
                record = json.loads((old_folder / 'routes.jsonl').read_text())
                self.assertEqual(record['session_id'], old_session)
                self.assertEqual(record['match_id'], match_id)
                self.assertFalse((monitor.history / 'routes.jsonl').exists())
                monitor.flows = [flow]
                monitor.activity_event(monitor.activity_detector.update(1000, [flow])[0])
                def done(*args):
                    future = Future(); future.set_result(parse_route('34.50.64.1', ' 1 *'))
                    return future
                with patch.object(monitor.executor, 'submit', side_effect=done) as submit:
                    for at in [1000, 1001, 1300, 1600, 1900, 2200]:
                        monitor.update_research(at); monitor.finish_route()
                    self.assertEqual(submit.call_count, 4)
            finally:
                monitor.close()


if __name__ == '__main__':
    unittest.main()
