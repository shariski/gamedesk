"""Audit the tentatively smooth latest Wi-Fi match against prior observations."""
import csv
from datetime import datetime
import json
import os

from evaluate import evaluate, OUTPUT, plot, ROOT, SESSIONS, timestamp
from compare_usb import excursions, USB_SESSION

LATEST_SESSION = '20261116-163759-3d8980'


def main():
    os.umask(0o077)
    summary = json.loads((ROOT / 'sessions' / LATEST_SESSION / 'summary.json').read_text())
    assert summary['ended_at'] and summary['connection_transport'] == 'wifi'
    assert summary['capture_source']['interface'] == 'en0'
    evaluated = [evaluate(identifier) for identifier in SESSIONS]
    evaluated.append(evaluate(USB_SESSION, expected_version='0.6.0', user_report={
        'result': None, 'perception': 'Less delay than Wi-Fi, not as responsive as usual nighttime play.',
        'source': 'User report after the USB test; no timed lag markers.'}))
    evaluated.append(evaluate(LATEST_SESSION, expected_version='0.6.0', user_report={
        'result': None, 'perception': 'Seems free of delay (tentative).',
        'source': 'User said: sepertinya aku gak delay. No match result or timed input measurements supplied.'}))
    results, reports = zip(*evaluated)
    for result, report in evaluated:
        result['rolling_max_excursions'] = [excursions(report, threshold) for threshold in (50, 80, 100)]
        result['groups_over_50ms_per_10_minutes'] = (result['rolling_max_excursions'][0]['group_count']
                                                    * 600 / result['analysis_duration_seconds'])
        upper = report['end'] - 45
        tail = [row['gap_max_ms'] for row in report['samples']
                if upper - 300 <= row['at'] <= upper and row.get('gap_max_ms') is not None]
        result['last_five_analysis_minutes'] = {
            'start_wib': timestamp(upper - 300), 'end_wib': timestamp(upper),
            'largest_retained_gap_ms': max(tail),
            'note': 'Descriptive final-five-minute subwindow; does not replace the whole-window analysis.'}
    assert results[0]['wifi_label'] == results[3]['wifi_label'] == 'TP-Link_7461_5G'
    assert results[3]['endpoint'] == '43.218.15.254'
    assert results[0]['endpoint'] != results[3]['endpoint']
    audit = {'generated_at_wib': timestamp(datetime.now().timestamp()), 'matches': results,
             'interpretation': {
                 'finding': 'Whole-window typical and peak packet spacing is nearly the same between the two TP-Link matches. The last five analyzed minutes of the latest match have a lower maximum gap (about 47ms versus 76ms earlier).',
                 'changes': 'Same user-supplied SSID and observed Wi-Fi capture interface; different server destination IP, time and opponent.',
                 'not_established': 'Input delay, phone RTT, game loss, or a causal explanation based on the new server, time, Wi-Fi or skill.',
                 'consequence': 'The latest tail is quieter, compatible with a smoother experience. Whole-match gap summaries alone cannot reliably classify the reported input delay.',
                 'limits': ['One tentative positive reference, not a validated input-latency measurement.',
                            'Connection boundaries are inferred; 45 seconds excluded consistently at each edge.',
                            'Rolling-window excursion counts are not packet-loss counts or continuous-stall durations.',
                            'The compared connection windows differ in duration; normalized group rates are included.',
                            'Both AWS IPs ignore Mac ICMP, so no destination RTT comparison is available.',
                            'The latest session had capture outages outside the match, but capture was active throughout the analyzed match window.']}}
    (OUTPUT / 'comparison-latest.json').write_text(json.dumps(audit, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
    (OUTPUT / f'{LATEST_SESSION}-match.json').write_text(json.dumps(reports[-1], ensure_ascii=False, allow_nan=False) + '\n')
    with (OUTPUT / 'comparison-latest.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['connection_label', 'endpoint', 'start_wib', 'typical_rolling_p95_gap_ms',
                         'median_rolling_max_gap_ms', 'largest_retained_gap_ms',
                         'groups_over_50ms', 'groups_over_50ms_per_10_minutes',
                         'incoming_pps', 'last_five_analysis_minutes_peak_gap_ms', 'reported_experience'])
        for result in results:
            writer.writerow([result['wifi_label'], result['endpoint'], result['connection_start_wib'],
                             result['phone_incoming_rolling_p95_gap_ms']['median'],
                             result['phone_incoming_rolling_max_gap_ms']['median'],
                             result['phone_incoming_rolling_max_gap_ms']['maximum'],
                             result['rolling_max_excursions'][0]['group_count'],
                             result['groups_over_50ms_per_10_minutes'],
                             result['phone_packet_rate_from_counter_deltas']['incoming_pps'],
                             result['last_five_analysis_minutes']['largest_retained_gap_ms'],
                             result['user_report']['perception']])
    earlier, latest = dict(results[0]), dict(results[3])
    earlier['wifi_label'] = 'TP-Link earlier (delay reported)'
    latest['wifi_label'] = 'TP-Link latest (seems responsive)'
    plot([earlier, latest], [reports[0], reports[3]], filename='comparison-latest.png')
    print(json.dumps({'connections': [r['wifi_label'] for r in results],
                      'typical_rolling_p95_ms': [r['phone_incoming_rolling_p95_gap_ms']['median'] for r in results],
                      'largest_gap_ms': [r['phone_incoming_rolling_max_gap_ms']['maximum'] for r in results],
                      'excursion_groups_over_50ms': [r['rolling_max_excursions'][0]['group_count'] for r in results],
                      'groups_per_10_minutes': [r['groups_over_50ms_per_10_minutes'] for r in results]}))


if __name__ == '__main__':
    main()
