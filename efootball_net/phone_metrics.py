"""Normalize attributed phone telemetry without inventing missing measurements."""
from datetime import datetime
import math
import time


def number(value, minimum=0, maximum=None):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return None
    if value < minimum or maximum is not None and value > maximum:
        return None
    return value


def graphics_record(raw, at=None):
    if not isinstance(raw, dict):
        return None
    fps = number(raw.get('CoreAnimationFramesPerSecond'), maximum=240)
    gpu = number(raw.get('Device Utilization %'), maximum=100)
    if fps is None and gpu is None:
        return None
    return {'kind': 'graphics', 'at': time.time() if at is None else at,
            'display_fps': fps, 'gpu_device_percent': gpu,
            'gpu_renderer_percent': number(raw.get('Renderer Utilization %'), maximum=100),
            'gpu_tiler_percent': number(raw.get('Tiler Utilization %'), maximum=100),
            'source': 'iPhone DVT; Core Animation whole-display FPS and device GPU utilization',
            'timing': 'Mac receipt time of approximately one-second device samples'}


def process_record(raw, executable, at=None):
    if not isinstance(raw, dict) or raw.get('name') != executable:
        return None
    stamp = time.time() if at is None else at
    if raw.get('timestamp'):
        try:
            date = datetime.fromisoformat(raw['timestamp'])
            if date.tzinfo is None:
                return None
            stamp = date.timestamp()
        except (ValueError, TypeError):
            return None
    pid = number(raw.get('pid'), minimum=1)
    if pid is None or int(pid) != pid:
        return None
    return {'kind': 'process', 'at': stamp, 'process_name': executable, 'pid': int(pid),
            'cpu_percent': number(raw.get('cpuUsage')),
            'rss_bytes': number(raw.get('memResidentSize')),
            'memory_footprint_bytes': number(raw.get('physFootprint')),
            'source': 'iPhone DVT sysmon, filtered to installed game executable',
            'cpu_scale': '100 percent equals one CPU core; multicore use may exceed 100 percent'}


def health_record(wifi, battery, developer_mode, at=None):
    wifi = wifi or {}
    return {'kind': 'health', 'at': time.time() if at is None else at,
            'battery_temperature_c': number(getattr(battery, 'temperature', None), minimum=-20, maximum=100),
            'battery_percent': number(getattr(battery, 'level', None), maximum=100),
            'battery_charging': getattr(battery, 'is_charging', None),
            'external_power': getattr(battery, 'external_connected', None),
            'wifi_channel': number(wifi.get('IO80211Channel'), minimum=1),
            'wifi_width_mhz': number(wifi.get('IO80211ChannelBandwidth'), minimum=1),
            'wifi_association_completed': wifi.get('IO80211RSNDone'),
            'developer_mode': developer_mode,
            'source': 'iPhone DiagnosticsService; battery temperature is not CPU temperature'}


def merge_device(previous, record):
    if record.get('kind') not in ('health', 'graphics', 'process'):
        return previous
    at = number(record.get('at'))
    if at is None:
        return previous
    result = dict(previous or {})
    kind = record['kind']
    prior = result.get(kind + '_at', -1)
    if at < prior:
        return previous
    result.update({key: value for key, value in record.items() if key not in ('kind', 'at', 'source', 'timing')})
    result[kind + '_at'] = at
    result[kind + '_source'] = record.get('source')
    result['at'] = max(at, result.get('at', 0))
    return result


def fresh_device(device, now=None):
    if not device:
        return None
    now = time.time() if now is None else now
    result = dict(device)
    groups = {
        'process': (6, ('cpu_percent', 'rss_bytes', 'memory_footprint_bytes', 'pid')),
        'graphics': (6, ('display_fps', 'gpu_device_percent', 'gpu_renderer_percent', 'gpu_tiler_percent')),
        'health': (15, ('battery_temperature_c', 'battery_percent', 'battery_charging', 'wifi_channel', 'wifi_width_mhz')),
    }
    for group, (age, keys) in groups.items():
        if now - device.get(group + '_at', 0) > age:
            for key in keys:
                result[key] = None
    return result
