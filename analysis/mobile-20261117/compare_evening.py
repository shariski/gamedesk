"""Compare the evening steady-heavy Division match with the smooth USB reference."""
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

ROOT = Path.home() / 'Library/Application Support/eFootball Net/mobile'
OUTPUT = Path(__file__).resolve().parent
CASES = [('20261117-020539-c0c2cf', 'fc8dad79ee81ac8f'),
         ('20261117-212535-089991', '46ce2f64bab6a2b9')]


def evaluate(identifier, match_id):
    folder = ROOT / 'sessions' / identifier
    report = load_match_report(ROOT, identifier, match_id)
    quality = report['research']['quality']
    lower, upper = quality['window_start'], quality['window_end']
    assert quality['capture_running_percent'] == 100
    assert quality['observed_interfaces'] == ['en2']
    records = [json.loads(line) for line in (folder / 'phone-telemetry.jsonl').read_text().splitlines()]
    records = [row for row in records if lower <= row.get('at', -1) <= upper]
    statistics = {}
    for kind, key in [('graphics', 'display_fps'), ('graphics', 'gpu_device_percent'),
                      ('process', 'cpu_percent'), ('health', 'battery_temperature_c')]:
        values = [row[key] for row in records if row['kind'] == kind and row.get(key) is not None]
        statistics[key] = {'samples': len(values), 'median': percentile(values, 50),
                           'p05': percentile(values, 5), 'p95': percentile(values, 95),
                           'minimum': min(values, default=None), 'maximum': max(values, default=None)}
    result = {
        'session': identifier, 'match': match_id, 'connection': report['session']['wifi_label'],
        'start_wib': datetime.fromtimestamp(report['start'], ZoneInfo('Asia/Jakarta')).isoformat(),
        'end_wib': datetime.fromtimestamp(report['end'], ZoneInfo('Asia/Jakarta')).isoformat(),
        'destination_ip': report['match']['host'], 'destination_port': report['match']['port'],
        'classification': report['match']['mode'], 'mode_source': report['match']['mode_source'],
        'research': report['research'], 'source_statistics': statistics,
        'quality_notes': report['coverage']['notes'],
        'source_sha256': {name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
                          for name in ['summary.json', 'timeline.jsonl', 'phone-telemetry.jsonl']},
    }
    return result, report, records


def make_plot(baseline, report, records):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size': 9, 'axes.spines.top': False})
    fig, axes = plt.subplots(4, 1, figsize=(12, 10), sharex=True)
    def points(kind, key):
        selected = [row for row in records if row['kind'] == kind and row.get(key) is not None]
        return [(row['at'] - report['start']) / 60 for row in selected], [row[key] for row in selected]
    x, y = points('graphics', 'display_fps')
    axes[0].plot(x, y, color='#176fa8', linewidth=1.2, label='Whole-display Core Animation FPS')
    axes[0].axhline(baseline['research']['metrics']['display_fps'], color='#555', linestyle=':', label='Smooth reference median')
    axes[0].set_ylim(45, 65); axes[0].set_ylabel('Display FPS'); axes[0].legend(loc='lower left', fontsize=8)
    for kind, key, label, color in [('process', 'cpu_percent', 'Game CPU (% of one core)', '#176fa8'),
                                    ('graphics', 'gpu_device_percent', 'Whole-device GPU (%)', '#d47a12')]:
        x, y = points(kind, key); axes[1].plot(x, y, color=color, linewidth=1, label=label)
    axes[1].set_ylim(0, 130); axes[1].set_ylabel('CPU / GPU (%)'); axes[1].legend(loc='upper left', fontsize=8)
    x, y = points('health', 'battery_temperature_c')
    axes[2].plot(x, y, color='#1b8758', linewidth=1.5, label='Battery sensor')
    axes[2].axhline(baseline['research']['metrics']['battery_temperature_c'], color='#555', linestyle=':', label='Smooth reference median')
    axes[2].set_ylim(36, 39); axes[2].set_ylabel('Battery (°C)'); axes[2].legend(loc='upper left', fontsize=8)
    quality = report['research']['quality']
    samples = [row for row in report['samples'] if quality['window_start'] <= row['at'] <= quality['window_end']]
    x = [(row['at'] - report['start']) / 60 for row in samples]
    axes[3].plot(x, [row['gap_p95_ms'] for row in samples], color='#176fa8', label='Rolling p95 incoming gap')
    axes[3].plot(x, [row['gap_max_ms'] for row in samples], color='#176fa8', alpha=.6, linestyle='--', label='Rolling maximum incoming gap')
    axes[3].set_ylim(0, 90); axes[3].set_ylabel('Packet gap (ms)'); axes[3].legend(loc='upper left', fontsize=8)
    minutes = report['duration_seconds'] / 60
    for ax in axes:
        ax.set_xlim(0, minutes)
        ax.axvspan(0, .75, color='#dce3ec', alpha=.6)
        ax.axvspan(minutes - .75, minutes, color='#dce3ec', alpha=.6)
        ax.grid(color='#dce3ec', linewidth=.6)
    axes[-1].set_xlabel('Minutes since detected connection started (not verified kickoff)')
    fig.suptitle('21:26–21:35 WIB — Division, user reports stable but heavy from start', x=.08, ha='left', fontsize=14, fontweight='bold')
    fig.text(.08, .925, 'USB internet · 99.83.239.198:10002 · AWS Global Accelerator frontend; backend region/RTT unknown', fontsize=10)
    fig.text(.08, .025, 'FPS is whole-display, GPU is whole-device, temperature is battery only. These do not measure touch-to-response latency.\n'
             'Packet gaps are not RTT. Grey edges exclude 45 seconds. The smooth reference was a partial USB capture at 02:05–02:14.', fontsize=9)
    fig.subplots_adjust(left=.08, right=.98, top=.89, bottom=.1, hspace=.22)
    fig.savefig(OUTPUT / 'evening-heavy-performance.png', dpi=170, facecolor='white')
    plt.close(fig)


def main():
    os.umask(0o077)
    evaluated = [evaluate(*case) for case in CASES]
    baseline, evening = evaluated[0][0], evaluated[1][0]
    assert evening['destination_ip'] == '99.83.239.198' and evening['destination_port'] == 10002
    assert evening['classification'] == 'Division' and evening['mode_source'] == 'user'
    audit = {
        'generated_at_wib': datetime.now(ZoneInfo('Asia/Jakarta')).isoformat(),
        'cases': [baseline, evening],
        'aws_service_verification': {
            'url': 'https://ip-ranges.amazonaws.com/ip-ranges.json',
            'observed_create_date': '2026-11-17-11-47-05', 'matched_prefix': '99.83.128.0/17',
            'service': 'GLOBALACCELERATOR', 'region': 'GLOBAL'},
        'aws_icmp_reference': 'https://docs.aws.amazon.com/global-accelerator/latest/dg/introduction-how-it-works.html',
        'interpretation': {
            'reported_experience': 'Division, stable but heavy response from the beginning.',
            'performance': 'No clear sustained display-FPS deterioration or broad increase in game CPU or battery temperature compared with the user-reported smooth reference.',
            'gpu_tail': 'Device GPU has higher upper-tail utilization around21:31, after the reported heaviness already began. No established explanation for whole-match input delay.',
            'network_change': 'Destination changed from regional AWS IP43.218.15.254:5735 to AWS Global Accelerator frontend99.83.239.198:10002.',
            'rtt_limit': 'AWS responds to accelerator ICMP echo at the edge, not the backend. The about4.65ms Mac ping does not establish phone-to-game-backend RTT or backend location.',
            'candidate_hypothesis': 'Backend/application path and processing latency deserve investigation; the route change is a clue, not proof that Global Accelerator causes delay.',
            'not_established': ['Actual backend location or country, phone/game RTT, touch latency, game input buffering, validated UDP loss or CPU thermal throttling.',
                                'Same-IP/backend/opponent/time controlled comparison; only one steady-heavy evening reference.'],
            'baseline_limit': 'The earlier smooth USB capture starts partway through its match after correcting capture source. Both analyses consistently trim45seconds from detected activity edges.'},
    }
    (OUTPUT / 'evening-heavy-comparison.json').write_text(json.dumps(audit, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
    (OUTPUT / '20261117-212535-089991-match.json').write_text(json.dumps(evaluated[1][1], ensure_ascii=False, allow_nan=False) + '\n')
    make_plot(baseline, evaluated[1][1], evaluated[1][2])
    print(json.dumps({'smooth_metrics': baseline['research']['metrics'], 'evening_metrics': evening['research']['metrics'],
                      'output': str(OUTPUT)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
