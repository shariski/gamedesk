import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from efootball_net.history import (ActivityDetector, export_csv, find_incidents,
                                  load_match_report, load_report, resolve_match_mode, session_folder, set_match_mode, summarize)
from efootball_net.monitor import Monitor


def flow(identifier='UDP|34.50.64.1|5500', host='34.50.64.1'):
    return {'id': identifier, 'candidate': True, 'remote_ip': host, 'remote_port': 5500,
            'first_seen': 1, 'protocol': 'UDP', 'incoming_pps': 50, 'outgoing_pps': 50,
            'location': {'city': 'Jakarta', 'provider': 'Google Cloud'}, 'role': 'Match candidate'}


class ActivityLifecycleTests(unittest.TestCase):
    def test_mode_contract_covers_peer_server_legacy_and_manual_paths(self):
        contract = json.loads(Path(__file__).with_name('match-mode-cases.json').read_text())
        for case in contract['cases']:
            with self.subTest(case=case['name']):
                activity = dict(contract['activity_defaults'], **case['activity'])
                self.assertEqual(resolve_match_mode(activity, case.get('annotation')), (case['mode'], case['source']))

    def test_peer_evidence_can_upgrade_an_existing_interval_without_splitting(self):
        detector = ActivityDetector()
        identifier = detector.update(100, [flow()])[0]['activity']['id']
        candidate = dict(flow(), connection_type='likely_p2p', connection_evidence=['shared STUN socket'])
        event = detector.update(105, [candidate])[0]
        self.assertEqual(event['kind'], 'activity_updated')
        self.assertEqual(event['activity']['id'], identifier)
        self.assertEqual(event['activity']['connection_type'], 'likely_p2p')

    def test_reconstructed_intervals_have_stable_identifiers(self):
        first = ActivityDetector().update(100, [flow()])[0]['activity']['id']
        second = ActivityDetector().update(100, [flow()])[0]['activity']['id']
        self.assertEqual(first, second)

    def test_short_pause_does_not_split_activity(self):
        detector = ActivityDetector()
        first = detector.update(100, [flow()])[0]
        self.assertEqual(first['activity']['start'], 95)  # ignore stale lobby first_seen
        self.assertEqual(detector.update(105, []), [])
        self.assertEqual(detector.update(110, [flow()]), [])
        self.assertEqual(detector.current['id'], first['activity']['id'])

    def test_quiet_endpoint_reuse_gets_a_new_local_interval_identifier(self):
        detector = ActivityDetector()
        first = detector.update(100, [flow()])[0]['activity']['id']
        ended = detector.update(116, [])[0]
        self.assertEqual(ended['activity']['end'], 100)
        self.assertEqual(ended['activity']['end_reason'], 'Traffic became quiet')
        second = detector.update(120, [flow()])[0]['activity']['id']
        self.assertNotEqual(first, second)

    def test_endpoint_change_records_reason_and_does_not_claim_kickoff(self):
        detector = ActivityDetector()
        detector.update(100, [flow()])
        events = detector.update(105, [flow('other', '34.60.1.1')])
        self.assertEqual([e['kind'] for e in events], ['activity_ended', 'activity_started'])
        self.assertEqual(events[0]['activity']['end_reason'], 'Endpoint changed')
        self.assertEqual(events[1]['activity']['confidence'], 'Estimated')
        self.assertIn('not verified', events[1]['activity']['note'])

    def test_no_candidate_means_no_activity_and_shutdown_is_explicit(self):
        detector = ActivityDetector()
        self.assertEqual(detector.update(100, []), [])
        self.assertIsNone(detector.finish(101))
        detector.update(110, [flow()])
        self.assertEqual(detector.finish(120)['activity']['end_reason'], 'Monitoring stopped')


class HistoricalReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.identifier = '20261109-120000-test'
        self.folder = self.root / 'sessions' / self.identifier
        self.folder.mkdir(parents=True)
        self.summary = {'id': self.identifier, 'started_at': 1000, 'ended_at': 1600,
                        'label': 'Session', 'markers': [], 'network': {'gateway': '192.168.1.1'}}
        self.save_summary()

    def tearDown(self):
        self.temporary.cleanup()

    def save_summary(self):
        (self.folder / 'summary.json').write_text(json.dumps(self.summary))

    def write(self, name, events):
        (self.folder / name).write_text(''.join(json.dumps(e) + '\n' for e in events))

    def test_legacy_rotation_is_read_chronologically_and_duplicates_are_removed(self):
        point = {'at': 1001, 'kind': 'icmp', 'target': '34.50.64.1', 'ms': 10}
        self.write('events.previous.jsonl', [point])
        self.write('events.jsonl', [point, {'at': 1003, 'kind': 'icmp', 'target': '192.168.1.1', 'ms': 1}])
        report = load_report(self.root, self.identifier)
        self.assertEqual(len(report['points']), 2)
        self.assertEqual(report['destination_stats']['samples'], 1)
        self.assertEqual(report['gateway_stats']['median_ms'], 1)
        self.assertTrue(report['coverage']['notes'])

    def test_durable_full_session_survives_diagnostic_rotation_and_is_not_live_window(self):
        events = [{'at': 1000 + i, 'kind': 'icmp', 'target': '34.50.64.1', 'ms': 10 if i < 200 else 20}
                  for i in range(600)]
        self.write('measurements.jsonl', events)
        self.write('events.jsonl', events[-5:])
        report = load_report(self.root, self.identifier)
        self.assertEqual(report['destination_stats']['samples'], 600)
        self.assertEqual(report['points'][0]['at'], 1000)
        self.assertEqual(report['duration_seconds'], 600)
        self.assertFalse(report['coverage']['notes'])

    def test_timeout_is_retained_but_malformed_and_incomplete_lines_are_skipped(self):
        self.write('measurements.jsonl', [{'at': 1002, 'kind': 'icmp', 'target': '34.50.64.1', 'ms': None}])
        with (self.folder / 'measurements.jsonl').open('a') as stream:
            stream.write('broken\n{"at":1003')
        report = load_report(self.root, self.identifier)
        self.assertIsNone(report['points'][0]['ms'])
        self.assertEqual(report['destination_stats']['unanswered_percent'], 100)
        self.assertIsNone(report['destination_stats']['median_ms'])
        self.assertEqual(report['coverage']['invalid_lines'], 1)
        self.assertEqual(report['coverage']['incomplete_lines'], 1)

    def test_manual_markers_and_automatic_intervals_are_separate(self):
        self.summary['markers'] = [{'at': 1001, 'label': 'Kickoff', 'target': '34.50.64.1'},
                                   {'at': 1030, 'label': 'Felt lag', 'target': '34.50.64.1'},
                                   {'at': 1060, 'label': 'Finish', 'target': '34.50.64.1'}]
        self.save_summary()
        self.write('events.jsonl', [{'at': 1005, 'kind': 'sample', 'flows': [flow()], 'traffic': {}},
                                   {'at': 1010, 'kind': 'sample', 'flows': [flow()], 'traffic': {}},
                                   {'at': 1030, 'kind': 'sample', 'flows': [], 'traffic': {}}])
        report = load_report(self.root, self.identifier)
        self.assertEqual(len(report['marked_ranges']), 1)
        self.assertEqual(report['marked_ranges'][0]['confidence'], 'User marked')
        self.assertEqual(len(report['activities']), 1)
        self.assertEqual(report['activities'][0]['confidence'], 'Estimated')

    def test_csv_exports_only_selected_window_with_unanswered_probe_blank(self):
        self.write('events.jsonl', [{'at': 1001, 'kind': 'icmp', 'target': '34.50.64.1', 'ms': 10},
                                   {'at': 1002, 'kind': 'icmp', 'target': '34.50.64.1', 'ms': None}])
        report = load_report(self.root, self.identifier)
        lines = export_csv(report, start=1002, end=1003).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].endswith(',,False'))

    def test_individual_match_excludes_other_matches_and_menu_probes(self):
        first = {'id': 'first', 'start': 1020, 'end': 1100, 'host': '34.50.64.1',
                 'confidence': 'Estimated', 'trigger': 'UDP', 'end_reason': 'Traffic became quiet'}
        second = dict(first, id='second', start=1200, end=1300, host='34.60.1.1')
        self.write('measurements.jsonl', [
            {'at': 1005, 'kind': 'icmp', 'target': '34.50.64.1', 'ms': 999},
            {'at': 1030, 'kind': 'icmp', 'target': '34.50.64.1', 'ms': 5},
            {'at': 1031, 'kind': 'icmp', 'target': '34.60.1.1', 'ms': 888},
            {'at': 1032, 'kind': 'icmp', 'target': '192.168.1.1', 'ms': 1},
            {'at': 1220, 'kind': 'icmp', 'target': '34.60.1.1', 'ms': 10}])
        self.write('activity.jsonl', [
            {'kind': 'activity_ended', 'at': 1100, 'activity': first},
            {'kind': 'activity_ended', 'at': 1300, 'activity': second}])
        (self.folder / 'match_annotations.json').write_text(json.dumps({'first': {
            'mode': 'Division', 'confirmed_by_user': True}}))
        report = load_match_report(self.root, self.identifier, 'first')
        self.assertEqual(report['scope'], 'match')
        self.assertEqual(report['duration_seconds'], 80)
        self.assertEqual(report['destination_stats']['median_ms'], 5)
        self.assertEqual(report['destination_stats']['samples'], 1)
        self.assertEqual(report['gateway_stats']['median_ms'], 1)
        self.assertEqual(report['match']['mode'], 'Division')
        self.assertTrue(report['match']['confirmed_by_user'])
        self.assertEqual(len(report['activities']), 1)
        self.assertFalse(report['active'])
        with self.assertRaises(ValueError):
            load_match_report(self.root, self.identifier, 'missing')

    def test_match_packet_metrics_follow_endpoint_without_a_selected_ping_target(self):
        activity = {'id': 'first', 'flow_id': 'game-flow', 'start': 1020, 'end': 1100,
                    'host': '34.50.64.1', 'port': 5735, 'confidence': 'Estimated', 'trigger': 'UDP'}
        game = dict(flow(), id='game-flow', remote_port=5735,
                    incoming_gap_p95_ms=20, incoming_gap_max_ms=40)
        wrong_port = dict(game, id='other-port', remote_port=443, incoming_pps=999,
                          incoming_gap_p95_ms=999, incoming_gap_max_ms=999)
        other = dict(game, id='other-host', remote_ip='34.60.1.1', incoming_pps=888)
        self.write('measurements.jsonl', [])
        self.write('activity.jsonl', [{'kind': 'activity_ended', 'at': 1100, 'activity': activity}])
        self.write('timeline.jsonl', [
            {'kind': 'sample', 'at': 1021, 'selected_host': None,
             'traffic': {'incoming_bps': 2000, 'outgoing_bps': 3000}, 'flows': [wrong_port, game]},
            {'kind': 'sample', 'at': 1022, 'selected_host': other['remote_ip'],
             'traffic': {'incoming_bps': 4000}, 'flows': [other, game]},
            {'kind': 'sample', 'at': 1023, 'selected_host': game['remote_ip'],
             'traffic': {'incoming_bps': 6000}, 'flows': [wrong_port]}])
        session = load_report(self.root, self.identifier)
        self.assertIsNone(session['samples'][0]['incoming_pps'])
        report = load_match_report(self.root, self.identifier, 'first')
        self.assertEqual([s['incoming_pps'] for s in report['samples']], [50, 50, None])
        self.assertEqual([s['gap_max_ms'] for s in report['samples']], [40, 40, None])
        self.assertEqual([s['incoming_bps'] for s in report['samples']], [2000, 4000, 6000])
        self.assertTrue(all(s['selected_host'] == game['remote_ip'] for s in report['samples']))
        self.assertTrue(all('flows' not in s for s in report['samples']))
        self.assertEqual(report['destination_stats']['samples'], 0)

    def test_incidents_group_related_spikes_and_keep_gateway_separate(self):
        points = [{'at': 1000 + i * 2, 'host': '34.50.64.1', 'ms': 5, 'kind': 'destination'} for i in range(50)]
        points[20]['ms'], points[21]['ms'], points[22]['ms'] = 480, 230, None
        gateway = [{'at': 1040, 'host': '192.168.1.1', 'ms': 1, 'kind': 'gateway'}]
        samples = [{'at': 1041, 'incoming_pps': 20, 'gap_p95_ms': 70}]
        incidents = find_incidents(points, samples, gateway)
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]['peak_ms'], 480)
        self.assertEqual(incidents[0]['high_replies'], 2)
        self.assertEqual(incidents[0]['unanswered'], 1)
        self.assertEqual(incidents[0]['gateway_peak_ms'], 1)
        self.assertEqual(incidents[0]['incoming_pps_min'], 20)
        self.assertIn('not established', incidents[0]['note'])

    def test_match_attachments_are_isolated_from_other_matches(self):
        activity = {'id': 'first', 'start': 1020, 'end': 1100, 'host': '34.50.64.1',
                    'confidence': 'Estimated', 'trigger': 'UDP'}
        self.write('measurements.jsonl', [])
        self.write('activity.jsonl', [{'kind': 'activity_ended', 'at': 1100, 'activity': activity}])
        first = self.folder / 'attachments/first';second = self.folder / 'attachments/second'
        first.mkdir(parents=True);second.mkdir(parents=True)
        (first / 'own.png').write_bytes(b'fixture');(second / 'other.png').write_bytes(b'fixture')
        report = load_match_report(self.root, self.identifier, 'first')
        self.assertEqual([a['name'] for a in report['attachments']], ['own.png'])

    def test_mode_is_explicit_and_corrections_preserve_other_match_feedback(self):
        activity = {'id': 'first', 'start': 1020, 'end': 1100, 'host': '34.50.64.1',
                    'confidence': 'Estimated', 'trigger': 'UDP'}
        self.write('measurements.jsonl', [])
        self.write('activity.jsonl', [{'kind': 'activity_ended', 'at': 1100, 'activity': activity}])
        report = load_match_report(self.root, self.identifier, 'first')
        self.assertEqual(report['match']['mode'], 'Unlabeled match')
        self.assertEqual(report['match']['mode_source'], 'unknown')
        path = self.folder / 'match_annotations.json'
        path.write_text(json.dumps({'first': {'incident_feedback': {'incident': {'noticed': True}}},
                                    'another': {'mode': 'Division'}}))
        set_match_mode(self.root, self.identifier, 'first', 'Friend Match')
        annotation = json.loads(path.read_text())
        self.assertEqual(annotation['first']['mode'], 'Friend Match')
        self.assertTrue(annotation['first']['incident_feedback']['incident']['noticed'])
        self.assertEqual(annotation['another']['mode'], 'Division')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        report = load_match_report(self.root, self.identifier, 'first')
        self.assertEqual(report['match']['mode_source'], 'user')
        set_match_mode(self.root, self.identifier, 'first', 'Unlabeled match')
        report = load_match_report(self.root, self.identifier, 'first')
        self.assertEqual(report['match']['mode_source'], 'unknown')
        self.assertEqual(report['match']['mode'], 'Unlabeled match')
        with self.assertRaises(ValueError):
            set_match_mode(self.root, self.identifier, 'first', 'P2P guessed from IP')

    def test_likely_peer_uses_combined_mode_and_explicit_labels_override_it(self):
        activity = {'id': 'first', 'start': 1020, 'end': 1100, 'host': '2404:c0::1234',
                    'confidence': 'Estimated', 'trigger': 'UDP', 'connection_type': 'likely_p2p'}
        self.write('measurements.jsonl', [])
        self.write('activity.jsonl', [{'kind': 'activity_ended', 'at': 1100, 'activity': activity}])
        report = load_match_report(self.root, self.identifier, 'first')
        self.assertEqual(report['match']['mode'], 'Friend / Quick Match')
        self.assertEqual(report['match']['mode_source'], 'inferred')
        self.assertFalse(report['match']['confirmed_by_user'])
        set_match_mode(self.root, self.identifier, 'first', 'Division')
        self.assertEqual(load_match_report(self.root, self.identifier, 'first')['match']['mode'], 'Division')
        set_match_mode(self.root, self.identifier, 'first', 'Unlabeled match')
        self.assertEqual(load_match_report(self.root, self.identifier, 'first')['match']['mode'], 'Friend / Quick Match')

    def test_invalid_identifiers_and_symlink_escape_are_rejected(self):
        with self.assertRaises(ValueError):
            session_folder(self.root, '../../elsewhere')
        with tempfile.TemporaryDirectory() as outside:
            (self.root / 'sessions' / 'outside').symlink_to(outside)
            with self.assertRaises(ValueError):
                session_folder(self.root, 'outside')

    def test_unclosed_session_reports_interruption_without_inventing_finish_time(self):
        self.summary['ended_at'] = None
        self.save_summary()
        self.write('events.jsonl', [{'at': 1010, 'kind': 'icmp', 'target': '192.168.1.1', 'ms': 1}])
        report = load_report(self.root, self.identifier)
        self.assertFalse(report['active'])
        self.assertEqual(report['end'], 1010)
        self.assertIn('without a closing', ' '.join(report['coverage']['notes']))

    def test_variation_never_pairs_different_hosts_or_crosses_a_timeout(self):
        stats = summarize([{'at': 1, 'host': 'a', 'ms': 10}, {'at': 2, 'host': 'b', 'ms': 100},
                           {'at': 3, 'host': 'a', 'ms': None}, {'at': 4, 'host': 'a', 'ms': 90}])
        self.assertIsNone(stats['rtt_variation_ms'])
        self.assertEqual(stats['unanswered_percent'], 25)

    @patch('efootball_net.system.local_network', return_value={
        'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
    def test_monitor_writes_durable_measurements_and_activity_history(self, _):
        monitor = Monitor(self.root)
        try:
            monitor.new_session({'pid': 123, 'name': 'game'})
            identifier = monitor.session['id']
            monitor.log('icmp', target='34.50.64.1', ms=12, scope='destination')
            monitor.log('sample', traffic={'incoming_bps': 100, 'outgoing_bps': 80}, flows=[flow()], selected_host='34.50.64.1')
            event = monitor.activity_detector.update(100, [flow()])[0]
            monitor.activity_event(event)
        finally:
            monitor.close()
        folder = self.root / 'sessions' / identifier
        self.assertTrue((folder / 'measurements.jsonl').exists())
        self.assertTrue((folder / 'timeline.jsonl').exists())
        report = load_report(self.root, identifier)
        self.assertEqual(report['destination_stats']['median_ms'], 12)
        self.assertEqual(len(report['activities']), 1)
        self.assertIsNotNone(report['activities'][0]['end'])


if __name__ == '__main__':
    unittest.main()
