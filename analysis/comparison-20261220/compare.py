#!/usr/bin/env python3
"""Read-only comparison of 19-20 Dec 2026 eFootball Net matches.

Compares last night / early morning matches against the afternoon matches.
Raw session logs are never modified. Arrival-gap metrics are rolling-window
snapshots, not packet loss, one-way latency, or input delay.
"""
from pathlib import Path
import collections
import datetime as dt
import hashlib
import json
import statistics
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from efootball_net.core import percentile
from efootball_net.history import load_report

OUT = Path(__file__).resolve().parent
ROOT = Path.home() / 'Library/Application Support/eFootball Net'
TZ = ZoneInfo('Asia/Jakarta')
SESSIONS = ('20261219-202439-5c8852', '20261220-013008-c08801', '20261220-143453-7c74f9')


def clock(ts):
    return dt.datetime.fromtimestamp(ts, TZ).isoformat()


def quant(values, qs=(0, 50, 95, 100)):
    values = [v for v in values if v is not None]
    return {str(q): percentile(values, q) if values else None for q in qs}


def window_stats(samples, lo, hi):
    """Stats over [lo, hi], matching the central 45s-trimmed approach."""
    selected = [s for s in samples if lo <= s['at'] <= hi]
    weights = []
    for i, s in enumerate(samples):
        finish = min(samples[i + 1]['at'] if i + 1 < len(samples) else s['at'] + 1, s['at'] + 3)
        w = max(0, min(hi, finish) - max(lo, s['at']))
        if w > 0:
            weights.append((s, w))
    total = sum(w for _, w in weights)
    return selected, weights, total


def probe_stats(points, lo, hi, host=None):
    pts = [p for p in points if p['kind'] == 'destination' and p['host'] == host and lo <= p['at'] <= hi]
    values = [p['ms'] for p in pts if p.get('ms') is not None]
    return {'attempts': len(pts), 'replies': len(values), **quant(values)}


def gateway_stats(points, lo, hi):
    pts = [p for p in points if p['kind'] == 'gateway' and lo <= p['at'] <= hi]
    values = [p['ms'] for p in pts if p.get('ms') is not None]
    return {'attempts': len(pts), 'replies': len(values), **quant(values)}


def session_match(session, report, activity, samples, points):
    lo = activity['start']
    hi = activity.get('end') or report['end']
    duration = hi - lo
    if duration < 300 or activity.get('end') is None:
        return None
    central_lo, central_hi = lo + 45, hi - 45
    rows = []
    for s in samples:
        if not central_lo <= s['at'] <= central_hi:
            continue
        matches = [f for f in s.get('flows', [])
                   if f.get('protocol', 'UDP') == 'UDP'
                   and f.get('remote_ip') == activity['host']
                   and f.get('remote_port') == activity['port']]
        flow = next((f for f in matches if f.get('id') == activity.get('flow_id')),
                    matches[0] if matches else None)
        if flow:
            rows.append({'at': s['at'], **flow, 'capture_status': s.get('capture_status'),
                         'device': s.get('device'),
                         'auxiliary_port443_pps': s.get('auxiliary_port443_pps')})
    _, weights, _ = window_stats(samples, central_lo, central_hi)
    p95 = [r.get('incoming_gap_p95_ms') for r in rows if r.get('incoming_gap_p95_ms') is not None]
    peak = [r.get('incoming_gap_max_ms') for r in rows if r.get('incoming_gap_max_ms') is not None]
    rx = [r.get('incoming_pps') for r in rows if r.get('incoming_pps') is not None]
    tx = [r.get('outgoing_pps') for r in rows if r.get('outgoing_pps') is not None]
    # Map weights to actual flow rows by timestamp for a consistent denominator.
    flow_by_at = {r['at']: r for r in rows}
    exceed = {}
    for threshold in (30, 40, 50, 75, 100):
        valid = [(flow_by_at[s['at']]['incoming_gap_max_ms'], w) for s, w in weights
                 if s['at'] in flow_by_at and flow_by_at[s['at']].get('incoming_gap_max_ms') is not None]
        denom = sum(w for _, w in valid)
        exceed[str(threshold)] = 100 * sum(w for v, w in valid if v > threshold) / denom if denom else None
    cpu = [r['device']['cpu_percent'] for r in rows
           if r.get('device') and r['device'].get('cpu_percent') is not None]
    rss = [r['device']['rss_bytes'] for r in rows
           if r.get('device') and r['device'].get('rss_bytes') is not None]
    loc = activity.get('location') or {}
    start = dt.datetime.fromtimestamp(lo, TZ)
    if start.date() == dt.date(2026, 12, 19):
        period = 'last_evening'
    elif start.hour < 6:
        period = 'early_morning'
    else:
        period = 'afternoon'
    return {
        'session': session, 'id': activity['id'], 'period': period,
        'start': lo, 'end': hi, 'start_local': clock(lo), 'end_local': clock(hi),
        'duration_seconds': duration, 'host': activity['host'], 'port': activity['port'],
        'connection_type': activity.get('connection_type'),
        'provider': loc.get('provider'), 'region': loc.get('region'),
        'app_version': report['session'].get('app_version'),
        'network_interface': (report['session'].get('network') or {}).get('interface'),
        'gateway': (report['session'].get('network') or {}).get('gateway'),
        'central': {
            'seconds': central_hi - central_lo,
            'snapshots': len(rows),
            'capture_states': dict(collections.Counter(r['capture_status'] for r in rows)),
            'max_sample_spacing_s': max((b['at'] - a['at'] for a, b in zip(rows, rows[1:])), default=None),
            'gap_p95_ms': quant(p95),
            'gap_max_ms': quant(peak),
            'gap_window_exceedance_percent': exceed,
            'incoming_pps': {**quant(rx), 'mean': statistics.mean(rx) if rx else None},
            'outgoing_pps': {**quant(tx), 'mean': statistics.mean(tx) if tx else None},
            'cpu_percent': {'median': statistics.median(cpu) if cpu else None,
                            'max': max(cpu) if cpu else None},
            'rss_mb': {'median': statistics.median(rss) / 1e6 if rss else None,
                       'max': max(rss) / 1e6 if rss else None},
        },
        'destination_probe': probe_stats(points, central_lo, central_hi, activity['host']),
        'gateway_probe': gateway_stats(points, central_lo, central_hi),
    }


def route_summaries(session, folder):
    path = folder / 'routes.jsonl'
    if not path.exists():
        return []
    grouped = collections.Counter()
    for line in path.open():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        hops = tuple((h.get('ttl'), h.get('ip')) for h in r.get('hops', []))
        grouped[(r.get('target'), r.get('status'), r.get('reached_destination'),
                 r.get('path_fingerprint'), hops)] += 1
    return [{'session': session, 'target': t, 'status': status, 'reached': reached,
             'fingerprint': fp, 'count': count,
             'hops': [{'ttl': ttl, 'ip': ip} for ttl, ip in hops]}
            for (t, status, reached, fp, hops), count in grouped.items()]


def group_summary(matches):
    if not matches:
        return {'n': 0}
    out = {'n': len(matches),
           'connection_types': dict(collections.Counter(m['connection_type'] for m in matches)),
           'providers': dict(collections.Counter(m['provider'] for m in matches)),
           'start_first': matches[0]['start_local'], 'start_last': matches[-1]['start_local'],
           'median_of_rolling_p95_ms': quant([m['central']['gap_p95_ms']['50'] for m in matches]),
           'median_of_rolling_max_ms': quant([m['central']['gap_max_ms']['50'] for m in matches]),
           'peak_rolling_max_ms': quant([m['central']['gap_max_ms']['100'] for m in matches]),
           'mean_exceedance_percent': {},
           'destination_replies': sum(m['destination_probe']['replies'] for m in matches),
           'destination_attempts': sum(m['destination_probe']['attempts'] for m in matches),
           'gateway_median_ms': quant([m['gateway_probe']['50'] for m in matches])}
    for t in ('30', '40', '50', '75', '100'):
        vals = [m['central']['gap_window_exceedance_percent'][t] for m in matches
                if m['central']['gap_window_exceedance_percent'][t] is not None]
        out['mean_exceedance_percent'][t] = statistics.mean(vals) if vals else None
    return out


def main():
    matches = []
    sources = []
    routes = []
    for session in SESSIONS:
        folder = ROOT / 'sessions' / session
        hashes = {}
        for name in ('summary.json', 'timeline.jsonl', 'measurements.jsonl',
                     'activity.jsonl', 'events.jsonl', 'routes.jsonl'):
            p = folder / name
            if p.exists():
                hashes[name] = {'bytes': p.stat().st_size,
                                'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
        report = load_report(ROOT, session, include_flows=True)
        sources.append({'session': session, 'files': hashes, 'coverage': report.get('coverage')})
        routes.extend(route_summaries(session, folder))
        for activity in report['activities']:
            match = session_match(session, report, activity, report['samples'], report['points'])
            if match:
                matches.append(match)
    matches.sort(key=lambda m: m['start'])
    groups = {}
    for period in ('last_evening', 'early_morning', 'afternoon'):
        groups[period] = group_summary([m for m in matches if m['period'] == period])
    groups['early_morning_p2p'] = group_summary(
        [m for m in matches if m['period'] == 'early_morning' and m['connection_type'] == 'likely_p2p'])
    groups['early_morning_cloud'] = group_summary(
        [m for m in matches if m['period'] == 'early_morning' and m['connection_type'] != 'likely_p2p'])
    result = {
        'created_at': clock(dt.datetime.now(TZ).timestamp()),
        'method': [
            'Read-only analysis of complete detected game connections >= 300 s.',
            'Primary stats trim 45 s from each match edge; rolling-window exceedance is time-weighted.',
            'Arrival-gap p95/max are overlapping rolling-window snapshots, not raw packet loss, RTT, or input delay.',
            'ICMP destination probes originate on the Mac; unanswered P2P IPv6 probes are unavailable RTT, not loss.',
            'Device CPU/RSS are the game process counters from the monitor timeline, not frame pacing.',
        ],
        'groups': groups, 'matches': matches, 'routes': routes, 'sources': sources,
    }
    (OUT / 'results.json').write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    print(f"{'period':13} {'local time':21} {'dur':>5} {'endpoint':47} {'type':18} {'provider':20} "
          f"{'p95med':>6} {'maxmed':>6} {'p95max':>6} {'peak':>6} {'>50%':>5} {'RX':>5} {'ICMP':>6} {'GW':>5}")
    for m in matches:
        c = m['central']
        ep = f"{m['host']}:{m['port']}"
        if len(ep) > 46:
            ep = ep[:43] + '...'
        ping = m['destination_probe']
        ping_s = f"{ping['50']:.2f}" if ping['50'] is not None else f"0/{ping['attempts']}"
        gw = m['gateway_probe']['50']
        print(f"{m['period']:13} {m['start_local'][11:19]}-{m['end_local'][11:19]} {m['duration_seconds']:5.0f} "
              f"{ep:47} {m['connection_type']:18} {str(m['provider'] or ''):20} "
              f"{c['gap_p95_ms']['50']:6.2f} {c['gap_max_ms']['50']:6.2f} {c['gap_max_ms']['95']:6.2f} "
              f"{c['gap_max_ms']['100']:6.1f} {c['gap_window_exceedance_percent']['50']:5.1f} "
              f"{c['incoming_pps']['50']:5.1f} {ping_s:>6} {gw:5.2f}")
    print('\nGroups:')
    for name, g in groups.items():
        if not g.get('n'):
            continue
        print(f"  {name}: n={g['n']} types={g['connection_types']} providers={g['providers']} "
              f"peak_ms={g['peak_rolling_max_ms']} >50%mean={g['mean_exceedance_percent']['50']:.2f} "
              f"dest={g['destination_replies']}/{g['destination_attempts']} gw={g['gateway_median_ms']}")


if __name__ == '__main__':
    main()
