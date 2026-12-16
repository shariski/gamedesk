"""Match research metrics. Missing measurements never become zero or game loss."""
import hashlib
import json
import math
from pathlib import Path
import time
import tempfile

from .core import percentile
from . import __version__

RATINGS = ('Unrated', 'Smooth', 'Slight delay', 'Heavy')
ONSETS = ('From start', 'Later', 'Intermittent')


def valid(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def median(values):
    return percentile([v for v in values if valid(v)], 50)


def snapshot_weights(samples, start, end):
    """Hold each snapshot for at most 3s; never fill unobserved long gaps."""
    rows = sorted(samples, key=lambda s: s['at'])
    for index, row in enumerate(rows):
        following = rows[index + 1]['at'] if index + 1 < len(rows) else row['at'] + 1
        weight = max(0, min(end, following, row['at'] + 3) - max(start, row['at']))
        if weight > 0:
            yield row, weight


def metric_summary(report, trim_seconds=45):
    duration = report['duration_seconds']
    trim = trim_seconds if duration > trim_seconds * 2 + 1 else 0
    start, end = report['start'] + trim, report['end'] - trim
    points = [p for p in report['points'] if start <= p['at'] <= end]
    destinations = [p for p in points if p['kind'] == 'destination']
    gateway = [p for p in points if p['kind'] == 'gateway']
    samples = [s for s in report['samples'] if start <= s['at'] <= end]
    rtt = [p['ms'] for p in destinations if valid(p.get('ms'))]
    changes, previous = [], {}
    for point in destinations:
        prior = previous.get(point['host'])
        if prior and valid(prior.get('ms')) and valid(point.get('ms')) and point['at'] - prior['at'] <= 6:
            changes.append(abs(point['ms'] - prior['ms']))
        previous[point['host']] = point
    values = lambda field: [s[field] for s in samples if valid(s.get(field))]
    metrics = {
        'rtt_median_ms': median(rtt), 'rtt_p95_ms': percentile(rtt, 95), 'rtt_peak_ms': max(rtt, default=None),
        'rtt_variation_median_ms': median(changes), 'rtt_variation_p95_ms': percentile(changes, 95),
        'icmp_unanswered_percent': 100 * (len(destinations) - len(rtt)) / len(destinations) if destinations else None,
        'gateway_median_ms': median([p['ms'] for p in gateway if valid(p.get('ms'))]),
        'incoming_pps': median(values('incoming_pps')), 'outgoing_pps': median(values('outgoing_pps')),
        'gap_p95_ms': median(values('gap_p95_ms')), 'gap_max_ms': median(values('gap_max_ms')),
        'gap_peak_ms': max(values('gap_max_ms'), default=None),
        'incoming_kbps': median(values('incoming_bps')), 'outgoing_kbps': median(values('outgoing_bps')),
    }
    for key in ('incoming_kbps', 'outgoing_kbps'):
        if metrics[key] is not None:
            metrics[key] /= 1000
    weights = list(snapshot_weights(report['samples'], start, end))
    span = max(0, end - start)
    represented = sum(w for _, w in weights)
    capture_known = sum(w for s, w in weights if s.get('capture_status') is not None)
    packet_seconds = sum(w for s, w in weights if valid(s.get('incoming_pps')))
    gap_seconds = sum(w for s, w in weights if valid(s.get('gap_max_ms')))
    metrics['gap_over_40_percent'] = (100 * sum(w for s, w in weights if valid(s.get('gap_max_ms'))
                                               and s['gap_max_ms'] > 40) / gap_seconds if gap_seconds else None)
    # Process samples carry their original measurement time. Count a device
    # observation once, rather than treating held values as new observations.
    devices = {s['device']['at']: s['device'] for s in samples
               if isinstance(s.get('device'), dict) and valid(s['device'].get('at'))
               and start <= s['device']['at'] <= end}
    def observations(field, timestamp_field):
        return {d.get(timestamp_field, d['at']): d[field] for d in devices.values()
                if valid(d.get(field)) and valid(d.get(timestamp_field, d['at']))
                and start <= d.get(timestamp_field, d['at']) <= end}
    metrics['process_cpu_percent'] = median(list(observations('cpu_percent', 'process_at').values()))
    metrics['process_memory_mb'] = median([v / 1_000_000 for v in observations('rss_bytes', 'process_at').values()])
    display = list(observations('display_fps', 'graphics_at').values())
    temperatures = list(observations('battery_temperature_c', 'health_at').values())
    metrics['display_fps'] = median(display)
    metrics['display_fps_min'] = min(display, default=None)
    metrics['gpu_device_percent'] = median(list(observations('gpu_device_percent', 'graphics_at').values()))
    metrics['battery_temperature_c'] = median(temperatures)
    metrics['battery_temperature_max_c'] = max(temperatures, default=None)
    auxiliary = [(sample, weight) for sample, weight in weights if valid(sample.get('auxiliary_port443_pps'))]
    auxiliary_span = sum(weight for _, weight in auxiliary)
    metrics['auxiliary_port443_active_percent'] = (100 * sum(weight for sample, weight in auxiliary
                                                           if sample['auxiliary_port443_pps'] >= 1) / auxiliary_span
                                                 if auxiliary_span else None)
    metrics['game_loss_percent'] = None
    metrics['fps'] = metrics['frame_time_ms'] = None
    counters = [s['capture_health'] for s in samples if isinstance(s.get('capture_health'), dict)]
    deltas = {}
    for key in ('headers_seen', 'headers_parsed', 'headers_truncated'):
        observations = [c[key] for c in counters if valid(c.get(key))]
        deltas[key] = sum(max(0, b - a) for a, b in zip(observations, observations[1:])) if len(observations) > 1 else None
    network = report['session'].get('network') or {}
    contexts = {(s.get('network') or {}).get('interface') or network.get('interface') for s in samples}
    gateways = {(s.get('network') or {}).get('gateway') or network.get('gateway') for s in samples}
    observed = {s.get('packet_interface') for s in samples}
    quality = {
        'window_start': start, 'window_end': end, 'trim_seconds': trim,
        'snapshots': len(samples), 'icmp_samples': len(destinations), 'icmp_replies': len(rtt),
        'timeline_coverage_percent': min(100, represented / span * 100) if span else None,
        'packet_coverage_percent': min(100, packet_seconds / span * 100) if span else None,
        'capture_running_percent': min(100, sum(w for s, w in weights if s.get('capture_status') == 'running') / span * 100) if span and capture_known else None,
        'largest_snapshot_gap_s': max((b['at'] - a['at'] for a, b in zip(samples, samples[1:])), default=None),
        'capture_counters': deltas, 'device_observations': len(devices),
        'phone_display_observations': len(display), 'phone_battery_observations': len(temperatures),
        'interfaces': sorted(c for c in contexts if c), 'gateways': sorted(c for c in gateways if c),
        'observed_interfaces': sorted(c for c in observed if c),
        'game_loss_status': 'Unavailable: game protocol sequence/acknowledgement semantics have not been validated.',
        'frame_timing_status': 'Unavailable: no validated per-frame measurement source is attached.',
        'capture_drop_status': 'Unavailable: kernel capture drops are not measured per match.',
    }
    return metrics, quality


def match_diagnostics(report, annotation=None, trim_seconds=45):
    annotation = annotation or {}
    metrics, quality = metric_summary(report, trim_seconds)
    experience = annotation.get('experience') or {}
    return {'metrics': metrics, 'quality': quality,
            'experience': {'rating': experience.get('rating') if experience.get('rating') in RATINGS else 'Unrated',
                           'onset': experience.get('onset'), 'notes': experience.get('notes', ''),
                           'updated_at': experience.get('updated_at')}}


def build_insights(directory):
    """Read each session once and reuse completed-session metric caches."""
    from .history import load_match_report, load_report, session_folder
    root = Path(directory)
    rows, errors = [], []
    for summary_path in sorted((root / 'sessions').glob('*/summary.json')):
        identifier = summary_path.parent.name
        try:
            folder = session_folder(root, identifier)
            sources = ['summary.json', 'measurements.jsonl', 'timeline.jsonl', 'activity.jsonl',
                       'capture-notes.json',
                       'match_annotations.json', 'routes.jsonl', 'events.previous.jsonl', 'events.jsonl']
            signature = []
            for name in sources:
                path = folder / name
                if path.exists():
                    stat = path.stat()
                    signature.append((name, stat.st_mtime_ns, stat.st_size))
            key = hashlib.sha256(json.dumps([__version__, 'research-v2', signature]).encode()).hexdigest()
            cache_path = folder / 'insights-cache.json'
            try:
                cached = json.loads(cache_path.read_text())
                if cached.get('signature') == key:
                    rows.extend(cached['rows'])
                    continue
            except (OSError, ValueError, TypeError):
                pass
            session = load_report(root, identifier, include_flows=True)
            session_rows = []
            for activity in session['activities']:
                if activity.get('end') is None:
                    continue
                report = load_match_report(root, identifier, activity['id'], _source_report=session)
                diagnostics = report['research']
                match = report['match']
                location = match.get('location') or {}
                routes = report.get('routes') or []
                measured_routes = [r for r in routes if r.get('status') in ('complete', 'partial', 'timed_out')
                                   and r.get('path_fingerprint')]
                latest = measured_routes[-1] if measured_routes else {}
                row = {'id': f"{identifier}::{activity['id']}", 'session_id': identifier, 'match_id': activity['id'],
                       'start': report['start'], 'end': report['end'], 'duration_seconds': report['duration_seconds'],
                       'mode': match['mode'], 'mode_source': match.get('mode_source', 'unknown'),
                       'host': match.get('host'), 'port': match.get('port'),
                       'provider': location.get('provider') or 'Unclassified network',
                       'city': location.get('city'), 'region': location.get('region'),
                       'app_version': session['session'].get('app_version'),
                       'wifi_label': session['session'].get('wifi_label'),
                       'source': session['session'].get('source'),
                       'probe_source': session['session'].get('probe_source'),
                       'connection_transport': session['session'].get('connection_transport'),
                       **diagnostics, 'route_count': len(routes),
                       'route_fingerprint': latest.get('path_fingerprint'), 'route_status': latest.get('status'),
                       'eligible': report['duration_seconds'] >= 120,
                       'exclusion_reason': None if report['duration_seconds'] >= 120 else 'Connection window shorter than two minutes'}
                session_rows.append(row)
            rows.extend(session_rows)
            if session['session'].get('ended_at'):
                # Cache only derived metrics; source logs and annotations stay intact.
                temporary = None
                try:
                    with tempfile.NamedTemporaryFile(mode='w', dir=folder, prefix='.insights-', delete=False) as stream:
                        temporary = Path(stream.name)
                        json.dump({'signature': key, 'rows': session_rows}, stream, ensure_ascii=False, allow_nan=False)
                    temporary.replace(cache_path)
                finally:
                    if temporary:
                        temporary.unlink(missing_ok=True)
        except (OSError, ValueError, TypeError, KeyError) as error:
            errors.append({'session': identifier, 'message': str(error)[:300]})
    return {'version': 1, 'generated_at': time.time(), 'matches': sorted(rows, key=lambda r: r['start']),
            'errors': errors, 'measurement_note': 'Observational comparisons do not establish provider or route causality.'}
