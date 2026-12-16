"""Inspect retained application side traffic and optionally probe phone sensors.

This does not change device settings, start developer services, or store payloads.
"""
import argparse
import asyncio
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evaluate import ROOT, OUTPUT, timestamp

CASES = [
    ('20261116-145430-7b89f1', 'a1634c635e8979c3', 'Delay reported'),
    ('20261116-150956-f222a9', 'b48b6b8fbb995b3b', 'Delay reported'),
    ('20261116-155359-8b57be', '8a8b23d680a188c8', 'Less delay, not fully responsive'),
    ('20261116-163759-3d8980', 'f55a9c78565151e6', 'Tentatively responsive'),
    ('20261117-005531-6e43d3', '75d19b0becdba410', 'Completely smooth, no perceived delay'),
]


def investigate():
    observations = []
    for identifier, match_id, experience in CASES:
        folder = ROOT / 'sessions' / identifier
        summary = json.loads((folder / 'summary.json').read_text())
        activity = next(row for row in summary['activities'] if row['id'] == match_id)
        lower, upper = activity['start'] + 45, activity['end'] - 45
        records, counts, endpoints = [], [], Counter()
        with (folder / 'events.jsonl').open() as stream:
            for line in stream:
                if not line.endswith('\n'):
                    continue
                row = json.loads(line)
                if row.get('kind') != 'sample' or not lower <= row['at'] <= upper:
                    continue
                auxiliary_pps = 0
                for flow in row.get('flows', []):
                    if (flow['remote_ip'], flow['remote_port']) == (activity['host'], activity['port']):
                        counts.append((row['at'], flow['packets_in'], flow['packets_out']))
                    elif flow['remote_port'] == 443:
                        rate = (flow.get('incoming_pps') or 0) + (flow.get('outgoing_pps') or 0)
                        auxiliary_pps += rate
                        if rate > 0:
                            endpoints[(flow['protocol'], flow['remote_ip'], flow['remote_port'])] += 1
                records.append((row['at'], auxiliary_pps, row['traffic']['incoming_bps']))
        active_seconds = 0
        for index, (at, rate, _) in enumerate(records):
            following = records[index + 1][0] if index + 1 < len(records) else at + 1
            weight = max(0, min(following, at + 3, upper) - at)
            if rate >= 1:
                active_seconds += weight
        first, last = counts[0], counts[-1]
        duration = last[0] - first[0]
        observations.append({
            'session': identifier, 'match': match_id, 'connection': summary['wifi_label'],
            'start_wib': timestamp(activity['start']), 'reported_experience': experience,
            'app_version': summary['app_version'], 'match_endpoint': activity['host'],
            'analyzed_seconds': upper - lower, 'analyzed_snapshots': len(records),
            'auxiliary_port443_active_window_percent': 100 * active_seconds / (upper - lower),
            'auxiliary_port443_active_window_seconds': active_seconds,
            'auxiliary_port443_peak_reported_pps': max(rate for _, rate, _ in records),
            'auxiliary_endpoints_with_positive_reported_rates': [
                {'protocol': protocol, 'ip': ip, 'port': port, 'positive_snapshots': count}
                for (protocol, ip, port), count in endpoints.most_common()],
            'whole_game_peak_recorded_payload_bytes_per_second': max(value for _, _, value in records),
            'match_rx_packets_per_second': (last[1] - first[1]) / duration,
            'match_tx_packets_per_second': (last[2] - first[2]) / duration,
            'match_rx_minus_tx_packet_count': (last[1] - first[1]) - (last[2] - first[2]),
        })
    audit = {
        'generated_at_wib': timestamp(datetime.now().timestamp()), 'observations': observations,
        'definition': 'Time-weighted retained snapshots whose summed incoming/outgoing rate on game-owned/effective-process non-match port443 connections reaches at least1packet/sec. First/last45seconds excluded. This is not the fraction of bandwidth or lost packets.',
        'finding': 'Auxiliary port443 activity is visible in each of the three delayed/partially responsive observations and absent from the two responsive observation windows.',
        'limits': ['Post-hoc association in five captures; not causal proof.',
                   'Port443 TCP/UDP suggests HTTPS/QUIC but neither encrypted contents nor purpose was decoded.',
                   'Capture only includes the game and attributed effective-process traffic, not every app or household device.',
                   'Short-window rates can be biased by USB batching; presence/absence and packet-count totals are distinguished.',
                   'Peak retained whole-game payload rates are small; this is not evidence that the internet uplink was saturated.',
                   'CPU/frame timing/thermal data were not retained historically, so a main-thread/workload explanation is untested.',
                   'Different times, opponents, endpoints, warm/cold app states and recording start points can confound the association.',
                   'Rx/Tx packet-count differences are not validated game packet loss or acknowledgement latency.'],
        'missing_measurements': ['Phone-side TCP seq/ACK timing (future capture headers), with delayed-ACK/retransmission ambiguity handled.',
                                 'Phone display/frame pacing and process CPU/GPU, subject to developer-service availability.',
                                 'Battery temperature/charging and available Wi-Fi diagnostics, to be verified on the paired phone.',
                                 'AP signal/retry/channel-utilization and household WAN queue data, if exposed by the router.',
                                 'Timestamped perceived-lag events and touch-to-screen response.'],
    }
    (OUTPUT / 'additional-signals.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n')
    return audit


def operational_wifi_values(value, path='', depth=0):
    """Keep operational numeric fields, not credentials, raw registry or IDs."""
    if depth > 8:
        return {}
    result = {}
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f'{path}.{key}' if path else str(key)
            normalized = str(key).lower()
            wanted = any(word in normalized for word in ['rssi', 'noise', 'channel', 'retry', 'signal', 'linkquality'])
            if wanted and isinstance(child, (int, float, bool)):
                result[child_path] = child
            elif isinstance(child, (dict, list)):
                result.update(operational_wifi_values(child, child_path, depth + 1))
    elif isinstance(value, list):
        for index, child in enumerate(value[:32]):
            result.update(operational_wifi_values(child, f'{path}[{index}]', depth + 1))
    return result


async def probe_phone():
    result = {'at_wib': timestamp(datetime.now().timestamp()), 'historical_data': False,
              'device_connected': False, 'wifi_numeric_metrics': {}, 'battery': None,
              'developer_mode': None, 'errors': [], 'fps_cpu_gpu': 'Not queried; developer-service compatibility must be verified separately.'}
    try:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.diagnostics import DiagnosticsService
        from pymobiledevice3.services.mobile_image_mounter import MobileImageMounterService
        from pymobiledevice3.usbmux import list_devices
        devices = [device for device in await list_devices() if device.connection_type == 'USB']
        if len(devices) != 1:
            result['errors'].append('Connect one unlocked, trusted iPhone by USB to verify sensor availability.')
            return result
        async with await create_using_usbmux(serial=devices[0].serial, connection_type='USB', pair_timeout=10) as lockdown:
            result['device_connected'] = True
            async with DiagnosticsService(lockdown) as diagnostics:
                try:
                    async with asyncio.timeout(8):
                        wifi = await diagnostics.get_wifi()
                    result['wifi_numeric_metrics'] = operational_wifi_values(wifi)
                except Exception as error:
                    result['errors'].append(f'Wi-Fi: {type(error).__name__}: {str(error)[:200]}')
                try:
                    async with asyncio.timeout(8):
                        battery = await diagnostics.get_battery_info()
                    if battery:
                        result['battery'] = {key: getattr(battery, key) for key in
                                             ['temperature', 'level', 'is_charging', 'external_connected', 'instant_amperage']}
                        result['battery_note'] = 'BatteryInfo values as normalized by the installed library; battery temperature is not CPU temperature or proof of throttling.'
                except Exception as error:
                    result['errors'].append(f'Battery: {type(error).__name__}: {str(error)[:200]}')
            try:
                async with MobileImageMounterService(lockdown) as mounter:
                    async with asyncio.timeout(8):
                        result['developer_mode'] = await mounter.query_developer_mode_status()
            except Exception as error:
                result['errors'].append(f'Developer status: {type(error).__name__}: {str(error)[:200]}')
    except Exception as error:
        result['errors'].append(f'{type(error).__name__}: {str(error)[:200]}')
    return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('--probe-phone', action='store_true')
    args = parser.parse_args()
    if args.probe_phone:
        result = asyncio.run(probe_phone())
        (OUTPUT / 'iphone-metrics-probe.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(result, ensure_ascii=False))
    else:
        audit = investigate()
        print(json.dumps([{'connection': row['connection'], 'reported_experience': row['reported_experience'],
                           'auxiliary_active_window_percent': row['auxiliary_port443_active_window_percent']}
                          for row in audit['observations']], ensure_ascii=False))


if __name__ == '__main__':
    main()
