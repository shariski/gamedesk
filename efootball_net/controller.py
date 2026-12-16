"""Raw XInput controller inspection for the local controller test."""
import ctypes
import json
import os
from pathlib import Path
import statistics
import subprocess
import threading
import time

LIBUSB_PATH = '/opt/homebrew/lib/libusb-1.0.dylib'
XINPUT_CLASS = (0xFF, 0x5D, 0x01)
REPORT_LENGTH = 20
IDLE_GAP_MS = 200.0
PRODUCT_NAMES = {(0x3537, 0x103D): 'GameSir Tarantula 8K',
                 (0x045E, 0x028E): 'Xbox 360 Controller for Windows'}


def product_name(vendor_id, product_id):
    return PRODUCT_NAMES.get((vendor_id, product_id), f'XInput controller {vendor_id:04x}:{product_id:04x}')


def polling_interval_us(speed, binterval):
    binterval = min(16, max(1, int(binterval)))
    if speed in ('high', 'super'):
        return 125 << (binterval - 1)
    return 1000 * binterval


def decode_report(payload):
    if len(payload) != REPORT_LENGTH or payload[0] != 0x00 or payload[1] != 0x14:
        return None
    navigation, buttons = payload[2], payload[3]
    axes = {}
    for name, offset in (('left_x', 6), ('left_y', 8), ('right_x', 10), ('right_y', 12)):
        value = int.from_bytes(payload[offset:offset + 2], 'little', signed=True)
        axes[name] = round(max(-1.0, min(1.0, value / 32767)), 3)
    return {'buttons': {'start': bool(navigation & 0x10), 'back': bool(navigation & 0x20),
                        'left_stick': bool(navigation & 0x40), 'right_stick': bool(navigation & 0x80),
                        'left_shoulder': bool(buttons & 0x01), 'right_shoulder': bool(buttons & 0x02),
                        'guide': bool(buttons & 0x04), 'a': bool(buttons & 0x10),
                        'b': bool(buttons & 0x20), 'x': bool(buttons & 0x40), 'y': bool(buttons & 0x80)},
            'dpad': {'up': bool(navigation & 0x01), 'down': bool(navigation & 0x02),
                     'left': bool(navigation & 0x04), 'right': bool(navigation & 0x08)},
            'triggers': {'left': payload[4], 'right': payload[5]},
            'axes': axes}


def summarize(timestamps, now=None):
    """Rolling report statistics. Gaps above IDLE_GAP_MS are idle, not stalls."""
    stamps = [float(value) for value in timestamps]
    now = time.monotonic() if now is None else now
    intervals = []
    for previous, current in zip(stamps, stamps[1:]):
        gap = (current - previous) * 1000
        if 0 <= gap <= IDLE_GAP_MS:
            intervals.append(gap)
    recent = sum(1 for stamp in stamps if 0 <= now - stamp <= 1.0)
    jitter = 0.0
    if len(intervals) > 1:
        jitter = statistics.fmean(abs(current - previous)
                                  for previous, current in zip(intervals, intervals[1:]))
    ordered = sorted(intervals)
    return {'reports': len(stamps),
            'rate_hz': round(float(recent), 3),
            'interval_median_ms': round(statistics.median(ordered), 3) if ordered else None,
            'interval_p95_ms': round(ordered[max(0, -(-len(ordered) * 95 // 100) - 1)], 3) if ordered else None,
            'interval_max_ms': round(ordered[-1], 3) if ordered else None,
            'jitter_ms': round(jitter, 3),
            'last_report_age_ms': round((now - stamps[-1]) * 1000, 3) if stamps else None}
