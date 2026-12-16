"""Compare the user's fully responsive midnight reference with prior captures.

The live monitor stays running. This audit pins the completed activity ID and
time window; the ongoing source session may acquire later activity.
"""
import csv
from datetime import datetime
import json
import os

from evaluate import evaluate, OUTPUT, plot, SESSIONS, timestamp
from compare_usb import USB_SESSION, excursions
from compare_latest import LATEST_SESSION

NIGHT_SESSION = '20261117-005531-6e43d3'
NIGHT_MATCH = '75d19b0becdba410'


def main():
    os.umask(0o077)
    evaluated = [evaluate(identifier) for identifier in SESSIONS]
    evaluated.append(evaluate(USB_SESSION, expected_version='0.6.0', user_report={
        'result': None, 'perception': 'Less delay than daytime Wi-Fi; not as responsive as usual nighttime play.',
        'source': 'User report after USB test.'}))
    evaluated.append(evaluate(LATEST_SESSION, expected_version='0.6.0', user_report={
        'result': None, 'perception': 'Seems free of delay (tentative).',
        'source': 'User report after the afternoon TP-Link match.'}))
    evaluated.append(evaluate(NIGHT_SESSION, expected_version='0.6.0', match_id=NIGHT_MATCH, user_report={
        'result': None, 'perception': 'Completely smooth, no perceived delay during midnight play.',
        'source': 'User report in chat; no direct input-latency measurement or match result supplied.'}))
    results, reports = zip(*evaluated)
    night = results[-1]
    assert night['endpoint'] == '34.101.147.10'
    assert reports[-1]['session']['connection_transport'] == 'wifi'
    assert reports[-1]['research']['quality']['observed_interfaces'] == ['en0']
    assert not reports[-1]['active']
    for result, report in evaluated:
        result['rolling_max_excursions'] = [excursions(report, threshold) for threshold in (50, 80, 100)]
        result['groups_over_50ms_per_10_minutes'] = (result['rolling_max_excursions'][0]['group_count']
                                                    * 600 / result['analysis_duration_seconds'])
    audit = {'generated_at_wib': timestamp(datetime.now().timestamp()), 'matches': results,
             'source_state': 'The midnight session remains open for continued monitoring; the completed activity and analysis window are pinned. Whole-session source hashes can change as new observations are appended.',
             'interpretation': {
                 'responsive_reference': NIGHT_SESSION + '::' + NIGHT_MATCH,
                 'finding': 'The user-reported fully responsive midnight match has larger retained packet gaps than several delayed/partially delayed earlier matches. Packet-gap features alone are insufficient to diagnose input delay.',
                 'mac_wifi_observation': 'Mac interface-bound Wi-Fi ICMP has fewer unanswered probes and smaller maxima than the first daytime TP-Link test, but the Mac SSID is not verified and this is not phone RTT.',
                 'mac_destination_observation': 'Midnight GCP median Mac RTT is about5ms, similar to the daytime GCP match that felt delayed; destination IP and phone access point changed.',
                 'not_established': ['Exact input latency, phone RTT, validated game packet loss, phone frame timing, or server processing latency.',
                                     'A causal time-of-day, provider, server-IP, router or opponent explanation.'],
                 'limits': ['One nighttime reference with user feedback; capture timing is not a tap-to-screen measurement.',
                            'Different opponents, times and destination IPs; the nighttime GCP destination differs from daytime GCP.',
                            'Rolling maxima retain a short gap in multiple overlapping windows.',
                            'The original first/last45seconds exclusion is applied consistently.',
                            'Mac Wi-Fi baseline must not be assigned to the iPhone access point.',
                            'Activity boundaries are network estimates. The nighttime activity starts near monitor startup; capture does not verify exact kickoff.']}}
    (OUTPUT / 'comparison-midnight.json').write_text(json.dumps(audit, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
    (OUTPUT / f'{NIGHT_SESSION}-match.json').write_text(json.dumps(reports[-1], ensure_ascii=False, allow_nan=False) + '\n')
    with (OUTPUT / 'comparison-midnight.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['connection_label', 'start_wib', 'destination_ip', 'reported_experience',
                         'typical_rolling_p95_gap_ms', 'median_rolling_max_gap_ms', 'largest_retained_gap_ms',
                         'incoming_average_pps', 'mac_destination_icmp_median_ms', 'phone_rtt_ms', 'input_latency_ms'])
        for result in results:
            writer.writerow([result['wifi_label'], result['connection_start_wib'], result['endpoint'],
                             result['user_report']['perception'], result['phone_incoming_rolling_p95_gap_ms']['median'],
                             result['phone_incoming_rolling_max_gap_ms']['median'],
                             result['phone_incoming_rolling_max_gap_ms']['maximum'],
                             result['phone_packet_rate_from_counter_deltas']['incoming_pps'],
                             result['mac_default_route_destination_icmp_ms']['median'], '', ''])
    day, midnight = dict(results[0]), dict(night)
    day['wifi_label'] = 'TP-Link daytime (delay reported)'
    midnight['wifi_label'] = 'TP-Link midnight (reported fully smooth)'
    plot([day, midnight], [reports[0], reports[-1]], filename='comparison-midnight.png',
         title='TP-Link daytime and midnight — 16–17 November 2026')
    print(json.dumps({'connections': [result['wifi_label'] for result in results],
                      'starts': [result['connection_start_wib'] for result in results],
                      'typical_rolling_p95_ms': [result['phone_incoming_rolling_p95_gap_ms']['median'] for result in results],
                      'largest_gap_ms': [result['phone_incoming_rolling_max_gap_ms']['maximum'] for result in results],
                      'median_mac_destination_rtt_ms': [result['mac_default_route_destination_icmp_ms']['median'] for result in results],
                      'night_reference': audit['interpretation']['responsive_reference']}))


if __name__ == '__main__':
    main()
