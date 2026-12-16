"""Read-only desktop match comparison around the 19 Nov maintenance.

Run with Python 3; --plot additionally requires matplotlib.
Raw recordings and annotations are never modified.
"""
from pathlib import Path
import collections
import csv
import datetime as dt
import hashlib
import json
import statistics
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from efootball_net.history import load_report
from efootball_net.core import percentile

OUT = Path(__file__).resolve().parent
ROOT = Path.home() / 'Library/Application Support/eFootball Net'
TZ = ZoneInfo('Asia/Jakarta')
CUTOFF = dt.datetime(2026, 11, 19, 17, tzinfo=TZ).timestamp()
FIELDS = ('incoming_pps', 'outgoing_pps', 'gap_p95_ms', 'gap_max_ms')


def quant(values):
    values = [v for v in values if v is not None]
    return {str(q): percentile(values, q) for q in (0, 50, 95, 100)}


def stats(rows, lo, hi):
    selected = [r for r in rows if lo <= r['at'] <= hi]
    result = {'seconds': hi - lo, 'snapshots': len(selected)}
    result['capture_states'] = dict(collections.Counter(r['capture_status'] for r in selected))
    result['capture_errors'] = dict(collections.Counter(r['capture_error'] for r in selected if r['capture_error']))
    result['max_sample_spacing_s'] = max((b['at'] - a['at'] for a, b in zip(selected, selected[1:])), default=None)
    for field in FIELDS:
        valid = [r[field] for r in selected if r[field] is not None]
        result[field] = {**quant(valid), 'mean': statistics.mean(valid) if valid else None, 'n': len(valid)}
    weights = []
    # Time coverage of retained, overlapping rolling windows; never packet loss.
    for i, row in enumerate(rows):
        finish = min(rows[i+1]['at'] if i+1 < len(rows) else row['at']+1, row['at']+3)
        w = max(0, min(hi, finish) - max(lo, row['at']))
        if w and row['gap_max_ms'] is not None:
            weights.append((row, w))
    total = sum(w for _, w in weights)
    result['gap_represented_s'] = total
    result['gap_coverage_percent'] = total / (hi-lo) * 100 if hi > lo else None
    result['gap_window_exceedance_s'] = {str(t): sum(w for r, w in weights if r['gap_max_ms'] > t) for t in (50, 100, 150, 250, 500)}
    result['gap_window_exceedance_percent'] = {t: s / total * 100 if total else None for t, s in result['gap_window_exceedance_s'].items()}
    return result


def grouped(matches):
    n = len(matches)
    if not n:
        return {'n': 0}
    out = {'n': n, 'hosts': dict(collections.Counter(m['host'] for m in matches)),
           'providers': dict(collections.Counter(m['provider'] for m in matches)),
           'first': matches[0]['start_local'], 'last': matches[-1]['start_local']}
    for window in ('central', 'full'):
        ms = [m[window] for m in matches]
        valid_peaks = [s['gap_max_ms']['100'] for s in ms if s['gap_max_ms']['100'] is not None]
        out[window] = {
            'matches_with_gap_max_data': len(valid_peaks),
            'matches_with_peak_over50_ms': sum(v > 50 for v in valid_peaks),
            'matches_with_peak_over100_ms': sum(v > 100 for v in valid_peaks),
            'per_match_median_gap_p95_ms': quant([s['gap_p95_ms']['50'] for s in ms]),
            'per_match_median_gap_max_ms': quant([s['gap_max_ms']['50'] for s in ms]),
            'per_match_peak_gap_ms': quant([s['gap_max_ms']['100'] for s in ms]),
            'per_match_mean_rx_pps': quant([s['incoming_pps']['mean'] for s in ms]),
            'per_match_mean_tx_pps': quant([s['outgoing_pps']['mean'] for s in ms]),
            'represented_s': sum(s['gap_represented_s'] for s in ms),
            'gap_window_exceedance_percent': {},
        }
        for t in ('50', '100', '150', '250', '500'):
            denom = out[window]['represented_s']
            out[window]['gap_window_exceedance_percent'][t] = sum(s['gap_window_exceedance_s'][t] for s in ms) / denom * 100 if denom else None
    out['destination_probe_success'] = sum(m['destination']['success'] for m in matches)
    out['destination_probe_attempts'] = sum(m['destination']['attempts'] for m in matches)
    out['gateway_median_ms'] = quant([m['gateway']['50'] for m in matches])
    out['destination_median_ms_responding_endpoints_only'] = quant([m['destination']['50'] for m in matches])
    return out


def probes(points):
    vals = [p['ms'] for p in points if p['ms'] is not None]
    return {**quant(vals), 'attempts': len(points), 'success': len(vals)}


def main():
    matches, excluded, sources = [], [], []
    for folder in sorted((ROOT / 'sessions').iterdir()):
        if not folder.is_dir() or not (folder / 'summary.json').exists():
            continue
        # Snapshot file identity around reading; running sessions can append.
        hashes = {}
        for name in ('summary.json', 'timeline.jsonl', 'measurements.jsonl', 'activity.jsonl', 'match_annotations.json'):
            p = folder / name
            if p.exists():
                hashes[name] = {'bytes': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
        report = load_report(ROOT, folder.name, include_flows=True)
        sources.append({'session': folder.name, 'files': hashes, 'coverage': report['coverage']})
        annotations = json.loads((folder / 'match_annotations.json').read_text()) if (folder / 'match_annotations.json').exists() else {}
        for a in report['activities']:
            lo, hi = max(report['start'], a['start']), min(report['end'], a.get('end') or report['end'])
            loc = a.get('location') or {}
            cloud = a.get('port') == 5735 and loc.get('provider') in ('Google Cloud', 'Amazon Web Services')
            accelerator = 'GLOBALACCELERATOR' in loc.get('services', []) and a.get('port') in (10000, 10001, 10002)
            if hi-lo < 300 or not (cloud or accelerator) or a.get('end') is None:
                excluded.append({'session': folder.name, 'id': a['id'], 'seconds': hi-lo,
                                 'host': a.get('host'), 'reason': 'under 300 seconds' if hi-lo < 300 else 'different connection type or unfinished'})
                continue
            rows = []
            for s in report['samples']:
                if not lo <= s['at'] <= hi:
                    continue
                fs = [f for f in s.get('flows', []) if f.get('protocol', 'UDP') == 'UDP' and f.get('remote_ip') == a['host'] and f.get('remote_port') == a['port']]
                f = next((f for f in fs if f.get('id') == a.get('flow_id')), fs[0] if fs else {})
                rows.append({'at': s['at'], 'incoming_pps': f.get('incoming_pps'), 'outgoing_pps': f.get('outgoing_pps'),
                             'gap_p95_ms': f.get('incoming_gap_p95_ms'), 'gap_max_ms': f.get('incoming_gap_max_ms'),
                             'capture_status': s.get('capture_status'), 'capture_error': (s.get('capture_health') or {}).get('error')})
            central_lo, central_hi = lo+45, hi-45
            points = [p for p in report['points'] if central_lo <= p['at'] <= central_hi]
            matches.append({'session': folder.name, 'id': a['id'], 'start': lo, 'end': hi,
                'start_local': dt.datetime.fromtimestamp(lo,TZ).isoformat(), 'seconds': hi-lo,
                'host': a['host'], 'port': a['port'], 'provider': loc.get('provider'), 'region': loc.get('region'),
                'app_version': report['session'].get('app_version'),
                'accelerator': accelerator, 'annotation': annotations.get(a['id'], {}),
                'phase': 'after' if lo >= CUTOFF else 'before',
                'network': report['session'].get('network'), 'end_reason': a.get('end_reason'),
                'central': stats(rows, central_lo, central_hi), 'full': stats(rows, lo, hi),
                'destination': probes([p for p in points if p['kind'] == 'destination' and p['host'] == a['host']]),
                'gateway': probes([p for p in points if p['kind'] == 'gateway'])})
    matches.sort(key=lambda m: m['start'])
    before = [m for m in matches if m['phase']=='before']
    after = [m for m in matches if m['phase']=='after']
    recent_before = [m for m in before if m['start'] >= dt.datetime(2026,11,16,tzinfo=TZ).timestamp()]
    groups = {'all_before': grouped(before), 'recent_before_16_to_18': grouped(recent_before),
              'last_10_before': grouped(before[-10:]), 'all_after': grouped(after),
              'latest_4': grouped(after[-4:])}
    for provider in ('Google Cloud', 'Amazon Web Services'):
        for phase, ms in [('before', recent_before), ('after', after)]:
            groups[provider+'_'+phase] = grouped([m for m in ms if m['provider']==provider and not m['accelerator']])
    same_hosts = {}
    for host in sorted({m['host'] for m in after}):
        same_hosts[host] = {'before': grouped([m for m in before if m['host']==host]),
                            'after': grouped([m for m in after if m['host']==host])}
    result = {'created_at': dt.datetime.now(TZ).isoformat(), 'cutoff_local': dt.datetime.fromtimestamp(CUTOFF,TZ).isoformat(),
              'maintenance_source': 'https://www.konami.com/efootball/en-us/topic/news/6141',
              'method': ['Desktop only. Complete detected cloud game connections >=300 s; short/P2P intervals excluded.',
                         'Compare full windows and central windows with 45 seconds removed from each edge; no spike exclusions.',
                         'Gaps are overlapping rolling-window snapshots, not raw packet distributions, loss, RTT or input delay.',
                         'Group quantiles summarize matches equally; exceedance percentages are pooled time coverage of rolling windows.',
                         'ICMP originates on Mac. AWS Global Accelerator ICMP is edge RTT; unavailable replies are not zero latency.',
                         'No per-match user smoothness ratings inferred. Observational pre/post design does not establish maintenance causality.'],
              'groups': groups, 'same_hosts': same_hosts, 'matches': matches, 'excluded': excluded, 'sources': sources}
    (OUT/'comparison.json').write_text(json.dumps(result, indent=2, allow_nan=False))
    columns = ['start_local','session','id','host','port','phase','seconds','gap_p95_median_ms','gap_max_median_ms','peak_gap_ms','gap_windows_over100_percent','mean_rx_pps','mean_tx_pps','coverage_percent','destination_rtt_median_ms','destination_replies','destination_attempts','gateway_rtt_median_ms']
    with (OUT/'matches.csv').open('w') as fp:
        w=csv.DictWriter(fp,fieldnames=columns);w.writeheader()
        for m in matches:
            s=m['central']
            w.writerow({**{k:m[k] for k in columns if k in m}, 'gap_p95_median_ms':s['gap_p95_ms']['50'],
                        'gap_max_median_ms':s['gap_max_ms']['50'], 'peak_gap_ms':s['gap_max_ms']['100'],
                        'gap_windows_over100_percent':s['gap_window_exceedance_percent']['100'],
                        'mean_rx_pps':s['incoming_pps']['mean'], 'mean_tx_pps':s['outgoing_pps']['mean'],
                        'coverage_percent':s['gap_coverage_percent'], 'destination_rtt_median_ms':m['destination']['50'],
                        'destination_replies':m['destination']['success'], 'destination_attempts':m['destination']['attempts'],
                        'gateway_rtt_median_ms':m['gateway']['50']})
    print(json.dumps(groups, indent=2))


if __name__=='__main__':
    main()
