"""Compare the completed cable match with the two prior Wi-Fi recordings."""
import csv
from datetime import datetime
import json
import os

from evaluate import evaluate, OUTPUT, plot, ROOT, SESSIONS, timestamp

USB_SESSION = '20261116-155359-8b57be'


def excursions(report, threshold):
    """Groups of overlapping rolling-max windows, not counts of lost packets."""
    samples = [row for row in report['samples']
               if report['start'] + 45 <= row['at'] <= report['end'] - 45]
    groups, group = [], None
    for row in samples:
        value = row.get('gap_max_ms')
        if value is not None and value > threshold:
            if group is None:
                group = {'first_window_wib': timestamp(row['at']), 'last_window_wib': timestamp(row['at']),
                         'peak_gap_ms': value}
            else:
                group['last_window_wib'] = timestamp(row['at'])
                group['peak_gap_ms'] = max(group['peak_gap_ms'], value)
        elif group:
            groups.append(group)
            group = None
    if group:
        groups.append(group)
    return {'threshold_ms': threshold, 'group_count': len(groups), 'groups': groups,
            'note': 'One brief packet gap can remain in many overlapping windows; these groups are not continuous stalls or an exhaustive count of individual gaps.'}


def main():
    os.umask(0o077)
    completed = json.loads((ROOT / 'sessions' / USB_SESSION / 'summary.json').read_text())
    assert completed['ended_at'], 'Finalize the USB recording before producing the audit.'
    assert completed['connection_transport'] == 'usb'
    evaluated = [evaluate(identifier) for identifier in SESSIONS]
    evaluated.append(evaluate(USB_SESSION, expected_version='0.6.0', user_report={
        'result': None,
        'perception': 'Less delay than the two Wi-Fi matches, still less responsive than usual nighttime play.',
        'source': 'User report after this USB match; no timed lag markers and match result not stated.'}))
    results, reports = zip(*evaluated)
    for result, report in evaluated:
        result['rolling_max_excursions'] = [excursions(report, threshold) for threshold in (50, 80, 100)]
    assert results[0]['endpoint'] == results[2]['endpoint'] == '15.232.126.215'
    assert results[0]['port'] == results[2]['port'] == 5735
    audit = {'generated_at_wib': timestamp(datetime.now().timestamp()), 'matches': results,
             'comparison': {
                 'same_destination_pair': [results[0]['session'], results[2]['session']],
                 'same_destination_note': 'Same destination IPv4 and UDP port; this does not establish the same physical backend, opponent, or server load.',
                 'supported': 'USB has fewer groups of elevated rolling packet-gap maxima. Typical rolling p95 packet spacing changes very little. The user independently reports partial improvement.',
                 'not_established': 'Exact input-delay reduction, phone RTT, game packet loss, a causal Wi-Fi/provider ranking, or why nighttime play feels better.',
                 'limitations': ['One match for each connection; different times and opponents.',
                                 'First/last 45 seconds excluded consistently; rolling maxima retain earlier gaps.',
                                 'USB internet adds Mac forwarding and removes the Wi-Fi access-point path, changing several local components together.',
                                 'No known-smooth nighttime phone recording, tap timestamps, frame timings, or game ACK interpretation.',
                                 'AWS does not reply to Mac ICMP; unanswered probes are not game packet loss.',
                                 'A stable packet stream can still have constant end-to-end latency.']}}
    (OUTPUT / 'comparison-usb.json').write_text(json.dumps(audit, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
    (OUTPUT / f'{USB_SESSION}-match.json').write_text(json.dumps(reports[2], ensure_ascii=False, allow_nan=False) + '\n')
    with (OUTPUT / 'comparison-usb.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['connection_label', 'endpoint', 'start_wib', 'typical_rolling_p95_gap_ms',
                         'median_rolling_max_gap_ms', 'p95_of_rolling_max_gap_ms', 'largest_retained_gap_ms',
                         'rolling_window_excursion_groups_over_50ms', 'average_incoming_pps', 'user_report'])
        for result in results:
            writer.writerow([result['wifi_label'], result['endpoint'], result['connection_start_wib'],
                             result['phone_incoming_rolling_p95_gap_ms']['median'],
                             result['phone_incoming_rolling_max_gap_ms']['median'],
                             result['phone_incoming_rolling_max_gap_ms']['p95'],
                             result['phone_incoming_rolling_max_gap_ms']['maximum'],
                             result['rolling_max_excursions'][0]['group_count'],
                             result['phone_packet_rate_from_counter_deltas']['incoming_pps'],
                             result['user_report']['perception']])
    plot(results, reports, filename='comparison-usb.png')
    print(json.dumps({'connections': [result['wifi_label'] for result in results],
                      'typical_rolling_p95_gaps_ms': [result['phone_incoming_rolling_p95_gap_ms']['median'] for result in results],
                      'median_rolling_max_gaps_ms': [result['phone_incoming_rolling_max_gap_ms']['median'] for result in results],
                      'max_gaps_ms': [result['phone_incoming_rolling_max_gap_ms']['maximum'] for result in results],
                      'excursion_groups_over_50ms': [result['rolling_max_excursions'][0]['group_count'] for result in results],
                      'incoming_pps': [result['phone_packet_rate_from_counter_deltas']['incoming_pps'] for result in results]}))


if __name__ == '__main__':
    main()
