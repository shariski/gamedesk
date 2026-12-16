#!/usr/bin/env python3
"""Reproducible, read-only comparison of two retained match timelines.

The optional figure uses matplotlib. The app itself keeps its stdlib-only engine.
Rolling-window statistics are never interpreted as packet loss or one-way delay.
"""
import argparse
import collections
import datetime as dt
import json
import math
import os
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from efootball_net.core import percentile
from efootball_net.history import load_match_report, summarize


METRICS = ['incoming_pps', 'outgoing_pps', 'incoming_gap_p95_ms', 'incoming_gap_max_ms',
           'incoming_bps', 'outgoing_bps']


def quantiles(values):
    return {str(q): percentile(values, q) for q in [0, 5, 25, 50, 75, 90, 95, 99, 100]}


def clock(timestamp):
    return dt.datetime.fromtimestamp(timestamp).astimezone().isoformat()


def summarize_rows(rows, segments):
    selected, weights = [], []
    for index, row in enumerate(rows):
        finish = rows[index + 1]['at'] if index + 1 < len(rows) else row['at'] + 1
        finish = min(finish, row['at'] + 3)
        weight = sum(max(0, min(finish, hi) - max(row['at'], lo)) for lo, hi in segments)
        if weight > 0:
            selected.append(row)
            weights.append(weight)
    output = {'snapshots': len(selected), 'represented_seconds': sum(weights), 'metrics': {}, 'window_shares': {}}
    for key in METRICS:
        values = [row[key] for row in selected if row.get(key) is not None]
        output['metrics'][key] = quantiles(values)
    for key, thresholds in [('incoming_gap_max_ms', [30, 40, 50, 75, 100, 150]),
                            ('incoming_gap_p95_ms', [21, 22, 25, 30, 40, 50]),
                            ('incoming_pps', [50, 45, 40, 30])]:
        valid = [(row[key], weight) for row, weight in zip(selected, weights) if row.get(key) is not None]
        denominator = sum(weight for _, weight in valid)
        output['window_shares'][key] = {
            str(threshold): (100 * sum(weight for value, weight in valid
                                      if (value < threshold if key == 'incoming_pps' else value > threshold)) / denominator
                            if denominator else None)
            for threshold in thresholds}
    return output


def build_comparison(directory, session, older, newer):
    folder = directory / 'sessions' / session
    timeline = []
    invalid = 0
    for line in (folder / 'timeline.jsonl').open():
        try:
            timeline.append(json.loads(line))
        except ValueError:
            invalid += 1
    results = []
    for match_id, experience in [(older, 'Heavier from the start'), (newer, 'Lighter')]:
        report = load_match_report(directory, session, match_id)
        lo, hi, host = report['start'], report['end'], report['match']['host']
        rows = []
        capture = collections.Counter()
        selected_counts = collections.Counter()
        for event in timeline:
            if not lo <= event['at'] <= hi:
                continue
            capture[event.get('capture_status', 'unknown')] += 1
            selected_counts[str(event.get('selected_host'))] += 1
            flow = next((f for f in event.get('flows', [])
                         if f.get('remote_ip') == host and f.get('remote_port') == report['match']['port']), None)
            if flow:
                # Scope passive metrics to the actual match even if the live
                # dashboard had a different or no manually selected ping target.
                rows.append({'at': event['at'], **{key: flow.get(key) for key in METRICS[:4]},
                             **{key: (event.get('traffic') or {}).get(key) for key in METRICS[4:]}})
        probes = [p for p in report['points'] if p['kind'] == 'destination']
        gateway = [p for p in report['points'] if p['kind'] == 'gateway']
        central = [(lo + 45, hi - 45)]
        clean = list(central)
        # Remove only a measured high-RTT incident, with generous padding.
        # Unanswered-only endpoints are NOT removed as if their games had failed.
        for incident in report['incidents']:
            if not incident['high_replies']:
                continue
            left, right = incident['start'] - 30, incident['end'] + 45
            clean = [(a, min(b, left)) for a, b in clean if a < left] + [
                     (max(a, right), b) for a, b in clean if b > right]
        values = [p['ms'] for p in probes if p['ms'] is not None]
        minute_bins = []
        for offset in range(0, int(hi - lo), 60):
            subset = [r for r in rows if lo + offset <= r['at'] < lo + offset + 60]
            minute_bins.append({'minute': offset / 60,
                **{key: percentile([r[key] for r in subset if r.get(key) is not None], 50) for key in METRICS[:4]}})
        results.append({'match_id': match_id, 'experience': experience, 'host': host,
            'provider': report['endpoints'][0]['location'].get('provider') if report['endpoints'] else None,
            'start': lo, 'end': hi, 'start_local': clock(lo), 'end_local': clock(hi),
            'duration_seconds': hi - lo, 'probe': summarize(probes), 'gateway': summarize(gateway),
            'probe_quantiles': quantiles(values),
            'probe_mean_ms': statistics.mean(values) if values else None,
            'probe_first_result_after_start_s': probes[0]['at'] - lo if probes else None,
            'probe_spacing_s': quantiles([b['at'] - a['at'] for a, b in zip(probes, probes[1:])]),
            'capture_states': dict(capture), 'selected_target_snapshots': dict(selected_counts),
            'timeline_spacing_max_s': max((b['at'] - a['at'] for a, b in zip(rows, rows[1:])), default=None),
            'passive_samples': len(rows), 'full': summarize_rows(rows, [(lo, hi)]),
            'central': summarize_rows(rows, central), 'spike_excluded': summarize_rows(rows, clean),
            'central_segments': central, 'spike_excluded_segments': clean,
            'minute_bins': minute_bins, 'incidents': report['incidents'],
            'rows': rows, 'probes': probes, 'gateway_probes': gateway})
    return {'session': session, 'matches': results, 'invalid_timeline_lines': invalid,
            'notes': [
                'Arrival-gap p95/max values are rolling-window snapshots, not raw per-packet distributions.',
                'Window coverage is approximate time weighting of correlated snapshots; it is not a packet percentage.',
                'A packet arrival gap is not one-way latency, loss, or input-to-display delay.',
                'The lighter endpoint returned no ICMP echo replies; its RTT cannot be compared.',
                'Passive data is recovered by actual match endpoint independently of live ping target selection.',
                'Process byte rates may include non-match and local traffic; they do not establish WAN saturation.',
                'Exact kickoff/halftime/full-time, FPS, input latency, server load, and historical routes were not recorded.',
                'Two matches at different endpoints, times and opponents do not establish a provider-wide causal effect.']}


def figure(comparison, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    plt.style.use('seaborn-v0_8-whitegrid')
    colors = ['#1677c8', '#e88324']
    labels = ['Heavier · Google Cloud Jakarta', 'Lighter · AWS Jakarta']
    fig, axes = plt.subplots(3, 2, figsize=(15, 12), constrained_layout=True)
    for index, match in enumerate(comparison['matches']):
        color, label, start = colors[index], labels[index], match['start']
        p = [p for p in match['probes'] if p['ms'] is not None]
        if p:
            axes[0, 0].plot([(x['at'] - start) / 60 for x in p], [x['ms'] for x in p], color=color, label=label, linewidth=1)
        else:
            axes[0, 0].text(.04, .83, 'AWS RTT unavailable: 0 / 459 ICMP replies', color=color, transform=axes[0, 0].transAxes)
        gateway = match['gateway_probes']
        axes[0, 1].plot([(x['at'] - start) / 60 for x in gateway], [x['ms'] for x in gateway], color=color, label=label, linewidth=.8, alpha=.8)
        central = [row for row in match['rows'] if start + 45 <= row['at'] <= match['end'] - 45]
        axes[1, 0].plot([(row['at'] - start) / 60 for row in central], [row['incoming_gap_p95_ms'] for row in central], color=color, label=label, linewidth=1)
        axes[1, 1].plot([(row['at'] - start) / 60 for row in central], [row['incoming_pps'] for row in central], color=color, label=label, linewidth=1)
        clean = [row for row in match['rows'] if any(a <= row['at'] <= b for a, b in match['spike_excluded_segments'])]
        values = sorted(row['incoming_gap_max_ms'] for row in clean if row.get('incoming_gap_max_ms') is not None)
        axes[2, 0].plot(values, np.arange(1, len(values) + 1) / len(values) * 100, color=color, label=label, linewidth=2)
        thresholds = [30, 40, 50]
        shares = [match['spike_excluded']['window_shares']['incoming_gap_max_ms'][str(t)] for t in thresholds]
        axes[2, 1].bar(np.arange(3) + (index - .5) * .34, shares, width=.34, color=color, label=label)
    axes[0, 0].set(title='1. ICMP RTT: only the Google endpoint was measurable', ylabel='RTT (ms)')
    axes[0, 0].set_yscale('log');axes[0, 0].set_ylim(1, 500)
    axes[0, 1].set(title='2. LAN gateway was similar in both matches', ylabel='RTT (ms)', ylim=(0, 5))
    axes[1, 0].set(title='3. Incoming arrival-gap tails (rolling p95)', ylabel='Gap (ms)', ylim=(15, 85))
    axes[1, 1].set(title='4. Same usual packet rate; different disruption depth', ylabel='Packets/s, rolling 5 s', ylim=(10, 58))
    axes[2, 0].set(title='5. Typical worst gap remained smaller in the lighter match', xlabel='Rolling-window maximum gap (ms)', ylabel='Cumulative share of snapshots (%)', xlim=(0, 210), ylim=(0, 100))
    axes[2, 1].set(title='6. Persistent irregularity after removing Google spike', xlabel='Window maximum gap above threshold', ylabel='Approx. coverage of retained windows (%)')
    axes[2, 1].set_xticks(range(3), ['>30 ms', '>40 ms', '>50 ms'])
    for axis in axes[:2, :].flat:
        axis.set_xlabel('Elapsed connection time (minutes)')
    for axis in axes.flat:
        axis.legend(fontsize=8, loc='best')
    fig.suptitle('Two Division matches: packet delivery regularity versus average connection quality', fontsize=16, fontweight='bold')
    fig.supxlabel('Arrival-gap and packet-rate panels trim the first/last 45 seconds. Panels 5–6 also exclude the Google spike (30 s before / 45 s after).\nRolling-window snapshots overlap; percentages are not packet-loss rates. AWS RTT is unknown, not zero.', fontsize=9)
    fig.savefig(output / 'division-comparison.png', dpi=170)
    fig.savefig(output / 'division-comparison.pdf')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data-directory', type=Path, default=Path.home() / 'Library/Application Support/eFootball Net')
    parser.add_argument('--session', required=True)
    parser.add_argument('--older', required=True)
    parser.add_argument('--newer', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--plot', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    result = build_comparison(args.data_directory, args.session, args.older, args.newer)
    (args.output / 'comparison-data.json').write_text(json.dumps(result, ensure_ascii=False, allow_nan=False))
    compact = {**result, 'matches': [{k: v for k, v in m.items() if k not in ('rows', 'probes', 'gateway_probes')} for m in result['matches']]}
    (args.output / 'comparison-summary.json').write_text(json.dumps(compact, indent=2, ensure_ascii=False, allow_nan=False))
    if args.plot:
        figure(result, args.output)
    for match in result['matches']:
        print(match['experience'], match['host'], 'snapshots', match['passive_samples'])
        print('Spike-excluded window shares:', match['spike_excluded']['window_shares']['incoming_gap_max_ms'])
    print('Output:', args.output)


if __name__ == '__main__':
    main()
