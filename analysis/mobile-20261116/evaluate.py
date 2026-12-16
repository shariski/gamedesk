"""Reproduce the two Nov 16 iPhone match comparisons from retained local logs.

Source sessions are read only. Plotting is optional and requires matplotlib.
"""
import argparse
from collections import defaultdict
import csv
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from efootball_net.core import percentile
from efootball_net.history import load_match_report

SESSIONS = ['20261116-145430-7b89f1', '20261116-150956-f222a9']
ROOT = Path.home() / 'Library/Application Support/eFootball Net/mobile'
OUTPUT = Path(__file__).resolve().parent
ZONE = ZoneInfo('Asia/Jakarta')


def timestamp(at):
    return datetime.fromtimestamp(at, ZONE).isoformat()


def rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def summarize(values):
    replies = [value for value in values if value is not None]
    return {'observations': len(values), 'available': len(replies),
            'median': percentile(replies, 50), 'p95': percentile(replies, 95),
            'maximum': max(replies, default=None),
            'unanswered_percent': 100 * (len(values) - len(replies)) / len(values) if values else None}


def evaluate(identifier, *, expected_version='0.5.3', user_report=None, match_id=None):
    folder = ROOT / 'sessions' / identifier
    summary = json.loads((folder / 'summary.json').read_text())
    assert summary['app_version'] == expected_version
    if match_id is None:
        assert len(summary['activities']) == 1
        activity = summary['activities'][0]
    else:
        activity = next(row for row in summary['activities'] if row['id'] == match_id)
    report = load_match_report(ROOT, identifier, activity['id'])
    start, end = report['start'] + 45, report['end'] - 45
    samples = [sample for sample in report['samples'] if start <= sample['at'] <= end]
    assert samples and all(sample['capture_status'] == 'running' for sample in samples)
    counters = []
    for row in rows(folder / 'events.jsonl'):
        if row.get('kind') != 'sample' or not start <= row['at'] <= end:
            continue
        for flow in row.get('flows', []):
            if flow.get('remote_ip') == activity['host'] and flow.get('remote_port') == activity['port']:
                assert flow['local_ip'].startswith('192.168.')
                counters.append((row['at'], flow['packets_in'], flow['packets_out']))
    assert len(counters) > 2
    first, last = counters[0], counters[-1]
    duration = last[0] - first[0]
    baselines = defaultdict(list)
    for row in rows(folder / 'network-baselines.jsonl'):
        if start <= row['at'] <= end:
            baselines[(row['name'], row['interface'], row['target'])].append(row['ms'])
    mac_points = [point['ms'] for point in report['points']
                  if point['kind'] == 'destination' and start <= point['at'] <= end]
    result = {
        'session': identifier, 'match': activity['id'], 'wifi_label': summary['wifi_label'],
        'user_report': user_report if user_report is not None else {'result': 'Loss', 'perception': 'Delayed player switching',
                        'source': 'User reports two losses and delayed switching in both matches; no timestamped lag markers.'},
        'endpoint': activity['host'], 'port': activity['port'],
        'provider_region_estimate': activity['location'],
        'connection_start_wib': timestamp(report['start']), 'connection_end_wib': timestamp(report['end']),
        'connection_duration_seconds': report['duration_seconds'],
        'analysis_start_wib': timestamp(start), 'analysis_end_wib': timestamp(end),
        'analysis_duration_seconds': end - start,
        'phone_incoming_rolling_p95_gap_ms': summarize([sample['gap_p95_ms'] for sample in samples]),
        'phone_incoming_rolling_max_gap_ms': summarize([sample['gap_max_ms'] for sample in samples]),
        'phone_packet_rate_from_counter_deltas': {
            'incoming_pps': (last[1] - first[1]) / duration,
            'outgoing_pps': (last[2] - first[2]) / duration,
            'incoming_packets': last[1] - first[1], 'outgoing_packets': last[2] - first[2],
            'elapsed_seconds': duration,
            'note': 'Cumulative packet-count deltas avoid short-window bias from USB delivery batches.'},
        'mac_default_route_destination_icmp_ms': summarize(mac_points),
        'mac_interface_bound_icmp_ms': [dict(name=name, interface=interface, target=target,
                                             **summarize(values))
                                         for (name, interface, target), values in baselines.items()],
        'coverage': report['research']['quality'], 'lag_markers': report['markers'],
        'phone_rtt_ms': None, 'input_to_player_switch_delay_ms': None,
        'validated_game_packet_loss_percent': None,
        'source_sha256': {name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
                          for name in ['summary.json', 'timeline.jsonl', 'events.jsonl',
                                       'measurements.jsonl', 'network-baselines.jsonl']},
    }
    return result, report


def plot(results, reports, filename='comparison.png', title=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MultipleLocator
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
                         'axes.spines.top': False, 'axes.spines.right': False})
    count = len(results)
    fig, axes = plt.subplots(count, 1, figsize=(12, 3.1 * count + 1.4), sharex=True, sharey=True)
    colors = ['#0878bb', '#d36b12', '#16865c']
    longest = max(report['duration_seconds'] for report in reports) / 60
    for ax, result, report, color in zip(axes, results, reports, colors):
        samples = [sample for sample in report['samples']
                   if report['start'] + 45 <= sample['at'] <= report['end'] - 45]
        xs = [(sample['at'] - report['start']) / 60 for sample in samples]
        ax.plot(xs, [sample['gap_p95_ms'] for sample in samples], color=color, linewidth=2,
                label='Rolling p95 packet gap')
        ax.plot(xs, [sample['gap_max_ms'] for sample in samples], color=color, linewidth=1.3,
                alpha=.65, linestyle='--', label='Rolling maximum packet gap')
        duration = report['duration_seconds'] / 60
        ax.axvspan(0, .75, color='#e4e8ed', alpha=.65)
        ax.axvspan(duration - .75, duration, color='#e4e8ed', alpha=.65)
        if duration < longest:
            ax.axvspan(duration, longest, facecolor='#f3f5f7', hatch='///', edgecolor='#d8dee4')
        provider = 'AWS' if 'Amazon' in result['provider_region_estimate']['provider'] else 'Google Cloud'
        ax.set_title(f"{result['wifi_label']}  |  {provider}, Jakarta region  |  {result['endpoint']}:5735",
                     loc='left', color=color, fontweight='bold', pad=14)
        typical = result['phone_incoming_rolling_p95_gap_ms']['median']
        peak = result['phone_incoming_rolling_max_gap_ms']['maximum']
        ax.text(.99, .93, f'Typical rolling p95: {typical:.1f} ms\nLargest recorded gap: {peak:.1f} ms',
                ha='right', va='top', transform=ax.transAxes, fontsize=10,
                bbox=dict(boxstyle='round,pad=.45', facecolor='white', edgecolor='#d4dce5', alpha=.95))
        ax.set_ylabel('Incoming packet gap (ms)')
        ax.set_ylim(0, 160)
        ax.set_xlim(0, longest)
        ax.yaxis.set_major_locator(MultipleLocator(40))
        ax.xaxis.set_major_locator(MultipleLocator(1))
        ax.grid(axis='both', color='#d9dfe6', linewidth=.6, alpha=.65)
        ax.set_axisbelow(True)
    axes[0].legend(loc='upper left', fontsize=9)
    axes[-1].set_xlabel('Minutes since detected connection started (not verified kickoff)')
    fig.suptitle(title or f'{count} iPhone eFootball recordings — 16 November 2026', x=.085, ha='left',
                 fontsize=16, fontweight='bold')
    fig.text(.085, .92 if count > 2 else .895, 'Original iPhone packet timestamps. Endpoint locations are Jakarta provider-region estimates.',
             color='#4b5968', fontsize=10)
    fig.text(.085, .035, 'Gaps are not RTT, input latency, or a packet-loss percentage. Grey bands exclude the first/last 45 seconds.\n'
             'A rolling maximum retains a brief gap across several snapshots; a raised dashed line does not mean a continuous stall.',
             fontsize=9, color='#4b5968')
    fig.subplots_adjust(left=.085, right=.98, top=.87 if count > 2 else .83,
                        bottom=.11 if count > 2 else .145, hspace=.42)
    fig.savefig(OUTPUT / filename, dpi=170, facecolor='white')
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--plot', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    evaluated = [evaluate(identifier) for identifier in SESSIONS]
    results, reports = zip(*evaluated)
    audit = {'generated_at_wib': timestamp(datetime.now().timestamp()), 'matches': results,
             'interpretation': {
                 'supported': 'Typical rolling upper-tail packet spacing was similar. Falah/GCP had larger brief gaps in these two observations. Mac Ethernet ICMP remained stable.',
                 'not_supported': 'A causal Wi-Fi or provider ranking; iPhone RTT; exact input delay; validated game UDP loss; an attribution of losses to skill or network.',
                 'limits': ['One match per Wi-Fi and different servers: access point and destination changed together.',
                            'No tap timestamps, frame timing, in-game network graphs, or a known-smooth phone reference recording.',
                            'AWS destination did not answer Mac ICMP; that is not 100 percent game packet loss.',
                            'Mac Wi-Fi SSID is unverified and its probes must not be attributed to either phone SSID.',
                            'Rolling p95 statistics are summaries of retained windows, not percentiles of every raw packet.',
                            'Phone USB disconnection occurred after the analyzed match window.']}}
    (OUTPUT / 'comparison.json').write_text(json.dumps(audit, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
    with (OUTPUT / 'comparison.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['wifi_label', 'endpoint', 'connection_start_wib', 'phone_gap_rolling_p95_median_ms',
                         'phone_gap_peak_ms', 'phone_counter_average_incoming_pps', 'mac_destination_icmp_median_ms',
                         'phone_rtt_ms', 'input_delay_ms', 'validated_game_loss_percent'])
        for result in results:
            writer.writerow([result['wifi_label'], result['endpoint'], result['connection_start_wib'],
                             result['phone_incoming_rolling_p95_gap_ms']['median'],
                             result['phone_incoming_rolling_max_gap_ms']['maximum'],
                             result['phone_packet_rate_from_counter_deltas']['incoming_pps'],
                             result['mac_default_route_destination_icmp_ms']['median'], '', '', ''])
    if args.plot:
        plot(results, reports)
    print(json.dumps({'matches': len(results), 'output': str(OUTPUT),
                      'rolling_p95_gap_medians_ms': [r['phone_incoming_rolling_p95_gap_ms']['median'] for r in results],
                      'gap_peaks_ms': [r['phone_incoming_rolling_max_gap_ms']['maximum'] for r in results]}))


if __name__ == '__main__':
    main()
