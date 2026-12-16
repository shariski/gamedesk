"""Historical reports from durable measurements and older diagnostic logs."""
from collections import defaultdict
import fcntl
import csv
import hashlib
import io
import ipaddress
import json
import math
from pathlib import Path
import re
import time
import tempfile

from .core import percentile


class ActivityDetector:
    """Network activity boundaries, never claims of exact kickoff or full time.

    Candidate flows already require sustained bidirectional UDP. Quiet grace
    avoids splitting short pauses. A new interval can reuse the same endpoint.
    """
    QUIET_SECONDS = 15

    def __init__(self):
        self.current = None
        self.last_active = None

    def update(self, at, flows):
        candidates = [flow for flow in flows if flow.get('candidate')]
        current_flow = next((flow for flow in candidates
                             if self.current and flow['id'] == self.current['flow_id']), None)
        chosen = current_flow or next(iter(candidates), None)
        events = []
        if self.current and (at - self.last_active > self.QUIET_SECONDS or (
                chosen and chosen['id'] != self.current['flow_id'])):
            reason = 'Endpoint changed' if chosen and chosen['id'] != self.current['flow_id'] else 'Traffic became quiet'
            events.append(self.finish(self.last_active, reason))
        if chosen and self.current is None:
            first_seen = chosen.get('first_seen', at)
            start = max(first_seen, at - 5)
            identifier = hashlib.sha256(f"{chosen['id']}|{start:.6f}".encode()).hexdigest()[:16]
            self.current = {'id': identifier, 'flow_id': chosen['id'],
                            'start': start, 'end': None,
                            'host': chosen['remote_ip'], 'port': chosen['remote_port'],
                            'location': chosen.get('location', {}), 'confidence': 'Estimated',
                            'connection_type': chosen.get('connection_type', 'unknown'),
                            'connection_evidence': chosen.get('connection_evidence', []),
                            'trigger': 'Sustained bidirectional UDP',
                            'note': 'Connection activity; exact kickoff and full time are not verified.',
                            'end_reason': None}
            events.append({'kind': 'activity_started', 'at': at, 'activity': dict(self.current)})
        elif chosen and self.current and chosen.get('connection_type') in ('likely_p2p', 'likely_client_server') and self.current.get('connection_type', 'unknown') == 'unknown':
            self.current['connection_type'] = chosen['connection_type']
            self.current['connection_evidence'] = chosen.get('connection_evidence', [])
            events.append({'kind': 'activity_updated', 'at': at, 'activity': dict(self.current)})
        if chosen:
            self.last_active = at
        return [event for event in events if event]

    def finish(self, at, reason='Monitoring stopped'):
        if not self.current:
            return None
        activity = dict(self.current, end=max(at, self.current['start']), end_reason=reason)
        self.current = None
        self.last_active = None
        return {'kind': 'activity_ended', 'at': at, 'activity': activity}


def read_lines(paths, diagnostics):
    for path in paths:
        if not path.exists():
            continue
        with path.open(errors='replace') as stream:
            for line in stream:
                if not line.endswith('\n'):
                    # A writer may be appending concurrently. Ignore its last
                    # incomplete line and pick it up on the next refresh.
                    diagnostics['incomplete_lines'] += 1
                    continue
                try:
                    event = json.loads(line)
                    if isinstance(event, dict):
                        yield event
                except (ValueError, TypeError):
                    diagnostics['invalid_lines'] += 1


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def summarize(points):
    values = [point['ms'] for point in points if point['ms'] is not None]
    changes = []
    previous = {}
    for point in points:
        before = previous.get(point['host'])
        if before and before['ms'] is not None and point['ms'] is not None and point['at'] - before['at'] <= 6:
            changes.append(abs(point['ms'] - before['ms']))
        previous[point['host']] = point
    return {'samples': len(points), 'replies': len(values),
            'median_ms': percentile(values, 50), 'p95_ms': percentile(values, 95),
            'max_ms': max(values) if values else None,
            'rtt_variation_ms': percentile(changes, 50),
            'unanswered_percent': 100 * (len(points) - len(values)) / len(points) if points else None}


def session_folder(directory, identifier):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', identifier):
        raise ValueError('Invalid session identifier.')
    root = Path(directory) / 'sessions'
    path = root / identifier
    if path.resolve().parent != root.resolve():
        raise ValueError('Session path must remain within the history directory.')
    return path


def load_report(directory, identifier, *, include_flows=False):
    folder = session_folder(directory, identifier)
    summary = json.loads((folder / 'summary.json').read_text())
    diagnostics = {'invalid_lines': 0, 'incomplete_lines': 0, 'notes': []}
    diagnostics['notes'].extend(summary.get('quality_notes', []))
    try:
        extra_notes = json.loads((folder / 'capture-notes.json').read_text()).get('notes', [])
        if isinstance(extra_notes, list):
            diagnostics['notes'].extend(note[:1000] for note in extra_notes[:20] if isinstance(note, str))
    except (OSError, ValueError, AttributeError):
        pass
    mobile = summary.get('source') == 'iphone_usb'
    durable = (folder / 'measurements.jsonl').exists()
    if durable:
        sources = [folder / 'measurements.jsonl', folder / 'timeline.jsonl', folder / 'activity.jsonl']
    else:
        sources = [folder / 'events.previous.jsonl', folder / 'events.jsonl']
        diagnostics['notes'].append('Imported from legacy logs. Coverage depends on retained log files.')
    points, samples, activity_events, markers = {}, {}, [], {}
    endpoints = {}
    gateway = (summary.get('network') or {}).get('gateway')
    for marker in summary.get('markers', []):
        if finite(marker.get('at')):
            markers[(marker['at'], marker.get('label', 'Marker'))] = marker
    for event in read_lines(sources, diagnostics):
        at = event.get('at')
        if not finite(at):
            continue
        kind = event.get('kind')
        if kind == 'icmp':
            host = event.get('target')
            try:
                ipaddress.ip_address(host)
            except (ValueError, TypeError):
                continue
            value = event.get('ms')
            if value is not None and (not finite(value) or value < 0):
                continue
            points[(at, host)] = {'at': at, 'host': host, 'ms': value,
                                  'kind': event.get('scope') or ('gateway' if host == gateway else 'destination')}
        elif kind == 'sample':
            traffic = event.get('traffic') or {}
            flows = event.get('flows') or []
            selected = next((f for f in flows if f.get('remote_ip') == event.get('selected_host')), {})
            samples[at] = {'at': at, 'incoming_bps': max(0, traffic.get('incoming_bps', 0)),
                           'outgoing_bps': max(0, traffic.get('outgoing_bps', 0)),
                           'selected_host': event.get('selected_host'),
                           'incoming_pps': selected.get('incoming_pps'),
                           'outgoing_pps': selected.get('outgoing_pps'),
                           'gap_p95_ms': selected.get('incoming_gap_p95_ms'),
                           'gap_max_ms': selected.get('incoming_gap_max_ms'),
                           'capture_status': event.get('capture_status'),
                           'capture_health': event.get('capture_health'),
                           'network': event.get('network'), 'device': event.get('device'), 'flows': flows}
            samples[at]['auxiliary_port443_pps'] = sum((flow.get('incoming_pps') or 0) +
                                                       (flow.get('outgoing_pps') or 0)
                                                       for flow in flows if flow.get('remote_port') == 443)
            for flow in flows:
                host = flow.get('remote_ip')
                if not host:
                    continue
                endpoints[host] = {'host': host, 'location': flow.get('location') or {},
                                   'role': flow.get('role', 'Connection'),
                                   'protocol': flow.get('protocol', 'UDP'),
                                   'port': flow.get('remote_port'), 'last_seen': at}
        elif kind in ('activity_started', 'activity_updated', 'activity_ended'):
            activity_events.append(event)
        elif kind == 'marker':
            label = event.get('label', 'Marker')
            markers[(at, label)] = {'at': at, 'label': label, 'target': event.get('target')}
    points = sorted(points.values(), key=lambda point: (point['at'], point['host']))
    samples = sorted(samples.values(), key=lambda sample: sample['at'])
    if not points and not samples:
        diagnostics['notes'].append('No time-series measurements were retained for this session.')
    start = summary.get('started_at', 0)
    end = summary.get('ended_at') or max([start] + [p['at'] for p in points] + [s['at'] for s in samples])
    retained_start = min([end] + [p['at'] for p in points] + [s['at'] for s in samples])
    if retained_start - start > 10:
        diagnostics['notes'].append('The beginning of this session has no retained measurements.')
    if not summary.get('ended_at'):
        active = False
        try:
            status = json.loads((Path(directory) / 'status.json').read_text())
            active = (status.get('running') and time.time() - status.get('updated_at', 0) < 10
                      and (status.get('session') or {}).get('id') == identifier)
        except (OSError, ValueError):
            pass
        if not active:
            diagnostics['notes'].append('This session stopped without a closing summary.')
    else:
        active = False
    activities = {}
    if activity_events:
        for event in sorted(activity_events, key=lambda item: item['at']):
            activity = event.get('activity') or {}
            if activity.get('id'):
                activities[activity['id']] = activity
    else:
        # Backfill activity estimates for older sessions without rewriting them.
        detector = ActivityDetector()
        for sample in samples:
            for event in detector.update(sample['at'], sample['flows']):
                activities[event['activity']['id']] = event['activity']
        if detector.current:
            if active:
                activities[detector.current['id']] = dict(detector.current)
            else:
                event = detector.finish(end, 'Monitoring stopped')
                activities[event['activity']['id']] = event['activity']
    # Manual markers are optional; preserve them as precise user-marked ranges.
    kickoff = None
    marked_ranges = []
    ordered_markers = sorted(markers.values(), key=lambda marker: marker['at'])
    for marker in ordered_markers:
        if marker['label'].lower() == 'kickoff':
            kickoff = marker
        elif marker['label'].lower() == 'finish' and kickoff:
            marked_ranges.append({'id': f"marked-{kickoff['at']}", 'start': kickoff['at'],
                                  'end': marker['at'], 'host': kickoff.get('target'),
                                  'label': 'Marked match', 'confidence': 'User marked',
                                  'trigger': 'Kickoff / Finish markers', 'end_reason': 'Finish marker'})
            kickoff = None
    if not active:
        for activity in activities.values():
            if activity.get('end') is None:
                activity['end'] = end
                activity['end_reason'] = 'Monitoring interrupted'
    for point in points:
        if point['kind'] != 'gateway' and point['host'] not in endpoints:
            endpoints[point['host']] = {'host': point['host'], 'location': {},
                                        'role': 'Probed destination', 'last_seen': point['at']}
    destinations = [p for p in points if p['kind'] == 'destination']
    gateway_points = [p for p in points if p['kind'] == 'gateway']
    if not include_flows:
        for sample in samples:
            sample.pop('flows', None)
    attachments = []
    for path in sorted((folder / 'attachments').glob('*')):
        if path.is_file() and path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.heic'):
            attachments.append({'name': path.name, 'path': str(path)})
    routes = [r for r in read_lines([folder / 'routes.jsonl'], diagnostics)
              if r.get('kind') == 'route_snapshot']
    return {'version': 1, 'scope': 'session', 'session': summary, 'active': bool(active), 'start': start, 'end': end,
            'duration_seconds': max(0, end - start), 'points': points, 'samples': samples,
            'markers': ordered_markers, 'endpoints': sorted(endpoints.values(), key=lambda e: e['host']),
            'activities': sorted(activities.values(), key=lambda a: a['start']),
            'marked_ranges': marked_ranges, 'coverage': diagnostics, 'attachments': attachments, 'routes': routes,
            'destination_stats': summarize(destinations), 'gateway_stats': summarize(gateway_points),
            'measurement_note': ('iPhone packet timing is captured over USB. All ICMP and routes originate on the Mac. '
                                 if mobile else '') + 'ICMP probe results are separate from game packet loss. Activity boundaries are estimates.'}


def find_incidents(points, samples, gateway_points):
    """Describe probe anomalies and coincident observations without assigning cause."""
    by_host = defaultdict(list)
    for point in points:
        if point['kind'] == 'destination':
            by_host[point['host']].append(point)
    incidents = []
    for host, probes in by_host.items():
        baseline = summarize(probes)
        threshold = max(50, 3 * (baseline['median_ms'] or 0))
        anomalous = [p for p in probes if p['ms'] is None or p['ms'] > threshold]
        groups = []
        for point in anomalous:
            if not groups or point['at'] - groups[-1][-1]['at'] > 10:
                groups.append([])
            groups[-1].append(point)
        for group in groups:
            start, end = group[0]['at'], group[-1]['at']
            region_samples = [s for s in samples if start - 3 <= s['at'] <= end + 5]
            gateway = [p for p in gateway_points if start - 3 <= p['at'] <= end + 5]
            high = [p['ms'] for p in group if p['ms'] is not None]
            gaps = [s['gap_p95_ms'] for s in region_samples if s.get('gap_p95_ms') is not None]
            rates = [s['incoming_pps'] for s in region_samples if s.get('incoming_pps') is not None]
            incidents.append({'id': f'{host}-{start:.6f}', 'start': start, 'end': end,
                              'host': host, 'label': 'Latency spike' if high else 'Unanswered ICMP probes',
                              'peak_ms': max(high) if high else None,
                              'high_replies': len(high), 'unanswered': len(group) - len(high),
                              'threshold_ms': threshold,
                              'incoming_gap_p95_peak_ms': max(gaps) if gaps else None,
                              'incoming_pps_min': min(rates) if rates else None,
                              'gateway_peak_ms': summarize(gateway)['max_ms'],
                              'note': 'Observed probe anomaly. Game packet loss and the cause are not established.'})
    return sorted(incidents, key=lambda incident: incident['start'])


def resolve_match_mode(activity, annotation=None):
    annotation = annotation or {}
    if annotation.get('mode'):
        return annotation['mode'], 'user'
    if activity.get('connection_type') == 'likely_p2p':
        return 'Friend / Quick Match', 'inferred'
    cloud_game_endpoint = (activity.get('port') == 5735 and
                           (activity.get('location') or {}).get('provider') in ('Google Cloud', 'Amazon Web Services'))
    if activity.get('connection_type') == 'likely_client_server' or cloud_game_endpoint:
        return 'Division', 'inferred'
    return 'Unlabeled match', 'unknown'


def load_match_report(directory, identifier, match_id, *, _source_report=None):
    report = dict(_source_report) if _source_report is not None else load_report(directory, identifier, include_flows=True)
    activity = next((a for a in report['activities'] + report['marked_ranges'] if a['id'] == match_id), None)
    if activity is None:
        raise ValueError('The requested match is not present in this session.')
    annotation = {}
    folder = session_folder(directory, identifier)
    try:
        annotation = json.loads((folder / 'match_annotations.json').read_text()).get(match_id, {})
    except (OSError, ValueError, TypeError):
        pass
    start = max(report['start'], activity['start'])
    end = max(start, min(activity.get('end') or report['end'], report['end']))
    host = activity.get('host')
    report['scope'] = 'match'
    mode, source = resolve_match_mode(activity, annotation)
    report['match'] = dict(activity, mode=mode, mode_source=source,
                           confirmed_by_user=annotation.get('confirmed_by_user', False))
    report['active'] = report['active'] and activity.get('end') is None
    report['start'], report['end'] = start, end
    report['duration_seconds'] = end - start
    report['points'] = [p for p in report['points'] if start <= p['at'] <= end
                        and (p['kind'] == 'gateway' or not host or p['host'] == host)]
    report['samples'] = [dict(s) for s in report['samples'] if start <= s['at'] <= end]
    # Match timing follows its actual connection, independently of which IP
    # was selected for live ICMP probing. Keep whole-process byte counters.
    for sample in report['samples']:
        flows = sample.pop('flows', [])
        if not host:
            continue
        matches = [f for f in flows if f.get('remote_ip') == host
                   and (activity.get('port') is None or f.get('remote_port') == activity['port'])
                   and f.get('protocol', 'UDP') == 'UDP']
        flow = next((f for f in matches if f.get('id') == activity.get('flow_id')), None)
        if flow is None and matches:
            flow = max(matches, key=lambda f: (f.get('incoming_pps') or 0) + (f.get('outgoing_pps') or 0))
        for output, source_key in [('incoming_pps', 'incoming_pps'), ('outgoing_pps', 'outgoing_pps'),
                                   ('gap_p95_ms', 'incoming_gap_p95_ms'), ('gap_max_ms', 'incoming_gap_max_ms')]:
            sample[output] = flow.get(source_key) if flow else None
        sample['selected_host'] = host
        sample['packet_interface'] = flow.get('interface') if flow else None
    report['markers'] = [m for m in report['markers'] if start <= m['at'] <= end]
    report['endpoints'] = [e for e in report['endpoints'] if not host or e['host'] == host]
    report['activities'] = [activity] if activity in report['activities'] else []
    report['marked_ranges'] = [activity] if activity in report['marked_ranges'] else []
    destinations = [p for p in report['points'] if p['kind'] == 'destination']
    gateway = [p for p in report['points'] if p['kind'] == 'gateway']
    report['destination_stats'] = summarize(destinations)
    report['gateway_stats'] = summarize(gateway)
    report['routes'] = [r for r in report.get('routes', []) if r.get('match_id') == match_id]
    from .research import match_diagnostics
    report['research'] = match_diagnostics(report, annotation)
    report['incidents'] = find_incidents(destinations, report['samples'], gateway)
    feedback = annotation.get('incident_feedback', {})
    for incident in report['incidents']:
        incident['noticed_by_user'] = feedback.get(incident['id'], {}).get('noticed')
    attachments = folder / 'attachments' / match_id
    # Match IDs are looked up from recorded activities, never arbitrary paths.
    if attachments.resolve().parent != (folder / 'attachments').resolve():
        raise ValueError('Invalid match attachment path.')
    report['attachments'] = [{'name': path.name, 'path': str(path)} for path in sorted(attachments.glob('*'))
                             if path.is_file() and path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.heic')]
    return report


def update_match_annotation(directory, identifier, match_id, change):
    load_match_report(directory, identifier, match_id)
    folder = session_folder(directory, identifier)
    path = folder / 'match_annotations.json'
    lock_path = folder / '.annotations.lock'
    with lock_path.open('a') as lock:
        lock_path.chmod(0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        annotations = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(annotations, dict):
            raise ValueError('Existing match annotations are not a JSON object.')
        entry = annotations.setdefault(match_id, {})
        if not isinstance(entry, dict):
            raise ValueError('Existing match annotation is not an object.')
        change(entry)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', dir=folder, prefix='.annotations-', delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(annotations, stream, ensure_ascii=False, allow_nan=False)
                stream.write('\n')
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def set_match_mode(directory, identifier, match_id, mode, source='User selected mode in the app'):
    if mode not in ('Division', 'Friend Match', 'Friend / Quick Match', 'Unlabeled match'):
        raise ValueError('Choose Division, Friend Match, Friend / Quick Match, or Unlabeled match.')
    def change(entry):
        if mode == 'Unlabeled match':
            entry.pop('mode', None)
            entry['confirmed_by_user'] = False
            entry['confirmation_source'] = 'Mode label cleared by user'
        else:
            entry.update(mode=mode, confirmed_by_user=True, confirmation_source=source)
    update_match_annotation(directory, identifier, match_id, change)


def set_match_experience(directory, identifier, match_id, rating, onset=None, notes=''):
    from .research import RATINGS, ONSETS
    if rating not in RATINGS or onset not in (None, '', *ONSETS):
        raise ValueError('Choose a supported experience rating and onset.')
    if not isinstance(notes, str) or len(notes) > 1000:
        raise ValueError('Notes must contain at most 1000 characters.')
    def change(entry):
        entry['experience'] = {'rating': rating, 'onset': onset or None if rating != 'Unrated' else None,
                               'notes': notes, 'updated_at': time.time(), 'source': 'User reported'}
    update_match_annotation(directory, identifier, match_id, change)


def export_csv(report, start=None, end=None, host=None):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    mobile = report.get('session', {}).get('source') == 'iphone_usb'
    writer.writerow(['timestamp_utc', 'elapsed_seconds', 'scope', 'destination_ip', 'icmp_rtt_ms', 'answered']
                    + (['probe_source', 'wifi_label'] if mobile else []))
    from datetime import datetime, timezone
    for point in report['points']:
        if start is not None and point['at'] < start or end is not None and point['at'] > end:
            continue
        if host and point['host'] != host:
            continue
        writer.writerow([datetime.fromtimestamp(point['at'], timezone.utc).isoformat(),
                         round(point['at'] - report['start'], 3), point['kind'], point['host'],
                         '' if point['ms'] is None else point['ms'], point['ms'] is not None]
                        + ([report['session']['probe_source'], report['session'].get('wifi_label', '')] if mobile else []))
    return output.getvalue()
