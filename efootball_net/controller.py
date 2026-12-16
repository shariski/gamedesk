"""Raw XInput controller inspection for the local controller test."""
import collections
import ctypes
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import threading
import time

LIBUSB_PATH = '/opt/homebrew/lib/libusb-1.0.dylib'
XINPUT_CLASS = (0xFF, 0x5D, 0x01)
REPORT_LENGTH = 20
IDLE_GAP_MS = 200.0
OWNER_TTL = 5.0
PRODUCT_NAMES = {(0x3537, 0x103D): 'GameSir Tarantula 8K',
                 (0x045E, 0x028E): 'Xbox 360 Controller for Windows'}
SPEEDS = {1: 'low', 2: 'full', 3: 'high', 4: 'super'}
SPEED_LABELS = {'low': 'Low Speed', 'full': 'Full Speed', 'high': 'High Speed', 'super': 'Super Speed'}
ERRORS = {-3: 'LIBUSB_ERROR_ACCESS', -4: 'LIBUSB_ERROR_NO_DEVICE', -6: 'LIBUSB_ERROR_BUSY',
          -7: 'LIBUSB_ERROR_TIMEOUT', -12: 'LIBUSB_ERROR_NOT_SUPPORTED'}
MISSING_MESSAGE = (f'libusb-1.0 was not found at {LIBUSB_PATH}. Install it with '
                   '"brew install libusb" to test the controller.')
_OWNER_CACHE = {}
_describe_library = None
_describe_lock = threading.Lock()
_PROPERTY = re.compile(r'"([^"]+)"\s*=\s*(?:"([^"]*)"|([^"\n]+))')


class ControllerUnavailable(Exception):
    """The controller cannot be opened or was disconnected."""


class ControllerBusy(Exception):
    """Another process owns the controller interface."""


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


def code_name(code):
    return ERRORS.get(code, f'libusb error {code}')


class _Endpoint(ctypes.Structure):
    _fields_ = [('bLength', ctypes.c_uint8), ('bDescriptorType', ctypes.c_uint8),
                ('bEndpointAddress', ctypes.c_uint8), ('bmAttributes', ctypes.c_uint8),
                ('wMaxPacketSize', ctypes.c_uint16), ('bInterval', ctypes.c_uint8),
                ('bRefresh', ctypes.c_uint8), ('bSynchAddress', ctypes.c_uint8),
                ('extra', ctypes.c_void_p), ('extra_length', ctypes.c_int)]


class _InterfaceSetting(ctypes.Structure):
    _fields_ = [('bLength', ctypes.c_uint8), ('bDescriptorType', ctypes.c_uint8),
                ('bInterfaceNumber', ctypes.c_uint8), ('bAlternateSetting', ctypes.c_uint8),
                ('bNumEndpoints', ctypes.c_uint8), ('bInterfaceClass', ctypes.c_uint8),
                ('bInterfaceSubClass', ctypes.c_uint8), ('bInterfaceProtocol', ctypes.c_uint8),
                ('iInterface', ctypes.c_uint8), ('endpoint', ctypes.POINTER(_Endpoint)),
                ('extra', ctypes.c_void_p), ('extra_length', ctypes.c_int)]


class _Interface(ctypes.Structure):
    _fields_ = [('altsetting', ctypes.POINTER(_InterfaceSetting)), ('num_altsetting', ctypes.c_int)]


class _Configuration(ctypes.Structure):
    _fields_ = [('bLength', ctypes.c_uint8), ('bDescriptorType', ctypes.c_uint8),
                ('wTotalLength', ctypes.c_uint16), ('bNumInterfaces', ctypes.c_uint8),
                ('bConfigurationValue', ctypes.c_uint8), ('iConfiguration', ctypes.c_uint8),
                ('bmAttributes', ctypes.c_uint8), ('MaxPower', ctypes.c_uint8),
                ('interface', ctypes.POINTER(_Interface)), ('extra', ctypes.c_void_p),
                ('extra_length', ctypes.c_int)]


class _DeviceDescriptor(ctypes.Structure):
    _fields_ = [('bLength', ctypes.c_uint8), ('bDescriptorType', ctypes.c_uint8),
                ('bcdUSB', ctypes.c_uint16), ('bDeviceClass', ctypes.c_uint8),
                ('bDeviceSubClass', ctypes.c_uint8), ('bDeviceProtocol', ctypes.c_uint8),
                ('bMaxPacketSize0', ctypes.c_uint8), ('idVendor', ctypes.c_uint16),
                ('idProduct', ctypes.c_uint16), ('bcdDevice', ctypes.c_uint16),
                ('iManufacturer', ctypes.c_uint8), ('iProduct', ctypes.c_uint8),
                ('iSerialNumber', ctypes.c_uint8), ('bNumConfigurations', ctypes.c_uint8)]


class Handle:
    """One claimed XInput interface; reads its interrupt IN endpoint."""

    def __init__(self, library, handle, interface_number, endpoint, packet_size):
        self.library = library
        self.handle = handle
        self.interface_number = interface_number
        self.endpoint = endpoint
        self.packet_size = max(64, int(packet_size or 64))
        self.closed = False

    def read(self, timeout_ms):
        if self.closed:
            raise ControllerUnavailable('The controller test was stopped.')
        buffer = ctypes.create_string_buffer(self.packet_size)
        transferred = ctypes.c_int()
        code = self.library.lib.libusb_interrupt_transfer(
            self.handle, self.endpoint, buffer, self.packet_size, ctypes.byref(transferred), timeout_ms)
        if code == -7:
            return None
        if code < 0:
            if code == -4:
                raise ControllerUnavailable('The controller was disconnected.')
            raise ControllerUnavailable(f'The controller stopped responding ({code_name(code)}).')
        if transferred.value <= 0:
            return None
        return buffer.raw[:transferred.value]

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.library.lib.libusb_release_interface(self.handle, self.interface_number)
        except (AttributeError, OSError):
            pass
        try:
            self.library.lib.libusb_close(self.handle)
        except (AttributeError, OSError):
            pass


class Library:
    """Thin ctypes wrapper over libusb; every call returns plain Python data."""

    def __init__(self, path=LIBUSB_PATH):
        self.path = path
        self.lib = None
        self.context = None
        self.error = None
        try:
            self.lib = ctypes.CDLL(path)
        except OSError:
            self.error = MISSING_MESSAGE
            return
        self.declare()
        context = ctypes.c_void_p()
        if self.lib.libusb_init(ctypes.byref(context)) != 0:
            self.lib = None
            self.error = 'libusb could not start on this Mac. Reconnect the controller and try again.'

    def declare(self):
        pointer = ctypes.POINTER(ctypes.c_void_p)
        self.lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        self.lib.libusb_get_device_list.argtypes = [ctypes.c_void_p, ctypes.POINTER(pointer)]
        self.lib.libusb_get_device_list.restype = ctypes.c_ssize_t
        self.lib.libusb_free_device_list.argtypes = [pointer, ctypes.c_int]
        self.lib.libusb_get_device_descriptor.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DeviceDescriptor)]
        self.lib.libusb_get_active_config_descriptor.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_Configuration))]
        self.lib.libusb_free_config_descriptor.argtypes = [ctypes.POINTER(_Configuration)]
        self.lib.libusb_get_device_speed.argtypes = [ctypes.c_void_p]
        self.lib.libusb_get_device_speed.restype = ctypes.c_int
        self.lib.libusb_open.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        self.lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.libusb_interrupt_transfer.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_char_p,
                                                       ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_uint]
        self.lib.libusb_close.argtypes = [ctypes.c_void_p]

    def available(self):
        return self.lib is not None

    def each(self):
        """Yield (device pointer, descriptor dict) while the device list is alive."""
        listing = ctypes.POINTER(ctypes.c_void_p)()
        count = self.lib.libusb_get_device_list(self.context, ctypes.byref(listing))
        if count < 0:
            raise ControllerUnavailable(f'libusb could not list USB devices ({code_name(count)}).')
        try:
            for index in range(count):
                device = listing[index]
                descriptor = _DeviceDescriptor()
                self.lib.libusb_get_device_descriptor(device, ctypes.byref(descriptor))
                configuration = ctypes.POINTER(_Configuration)()
                if self.lib.libusb_get_active_config_descriptor(device, ctypes.byref(configuration)) < 0:
                    continue
                try:
                    entry = self.xinput_interface(configuration.contents)
                finally:
                    self.lib.libusb_free_config_descriptor(configuration)
                if entry is None:
                    continue
                entry['vendor_id'] = descriptor.idVendor
                entry['product_id'] = descriptor.idProduct
                entry['speed'] = SPEEDS.get(self.lib.libusb_get_device_speed(device), 'unknown')
                yield device, entry
        finally:
            self.lib.libusb_free_device_list(listing, 1)

    @staticmethod
    def xinput_interface(configuration):
        for index in range(configuration.bNumInterfaces):
            for alternate in range(configuration.interface[index].num_altsetting):
                setting = configuration.interface[index].altsetting[alternate]
                if (setting.bInterfaceClass, setting.bInterfaceSubClass,
                        setting.bInterfaceProtocol) != XINPUT_CLASS:
                    continue
                for position in range(setting.bNumEndpoints):
                    endpoint = setting.endpoint[position]
                    if endpoint.bmAttributes & 0x03 == 0x03 and endpoint.bEndpointAddress & 0x80:
                        return {'interface_number': setting.bInterfaceNumber,
                                'interface_class': setting.bInterfaceClass,
                                'interface_subclass': setting.bInterfaceSubClass,
                                'interface_protocol': setting.bInterfaceProtocol,
                                'endpoint': endpoint.bEndpointAddress,
                                'packet_size': endpoint.wMaxPacketSize,
                                'binterval': endpoint.bInterval}
        return None

    def devices(self):
        if not self.available():
            raise ControllerUnavailable(self.error or MISSING_MESSAGE)
        return [entry for _, entry in self.each()]

    def speed(self, device):
        return device.get('speed') or 'unknown'

    def open(self, device, interface_number):
        if not self.available():
            raise ControllerUnavailable(self.error or MISSING_MESSAGE)
        for pointer, entry in self.each():
            if (entry['vendor_id'], entry['product_id']) != (device['vendor_id'], device['product_id']):
                continue
            handle = ctypes.c_void_p()
            code = self.lib.libusb_open(pointer, ctypes.byref(handle))
            if code < 0:
                raise ControllerUnavailable(f'The controller could not be opened ({code_name(code)}).')
            code = self.lib.libusb_claim_interface(handle, entry['interface_number'])
            if code < 0:
                self.lib.libusb_close(handle)
                if code in (-6, -3):
                    raise ControllerBusy(busy_message(interface_owner(
                        entry['vendor_id'], entry['product_id'], entry['interface_number'])))
                raise ControllerUnavailable(f'The controller interface could not be claimed ({code_name(code)}).')
            return Handle(self, handle, entry['interface_number'], entry['endpoint'], entry['packet_size'])
        raise ControllerUnavailable('The XInput controller is no longer attached.')


def properties(block):
    values = {}
    for name, quoted, bare in _PROPERTY.findall(block):
        values[name] = quoted if quoted else bare.strip()
    return values


def interface_owner(vendor_id, product_id, interface_number, ioreg_text=None):
    """Name of the driver or process holding the interface, from ioreg."""
    if ioreg_text is None:
        try:
            result = subprocess.run(['/usr/sbin/ioreg', '-r', '-c', 'IOUSBHostInterface', '-w0', '-l'],
                                    capture_output=True, text=True, timeout=4)
            ioreg_text = result.stdout
        except (OSError, subprocess.SubprocessError):
            return None
    for block in ioreg_text.split('+-o ')[1:]:
        values = properties(block)
        try:
            if (int(values.get('idVendor', -1)), int(values.get('idProduct', -1)),
                    int(values.get('bInterfaceNumber', -1))) != (vendor_id, product_id, interface_number):
                continue
        except ValueError:
            continue
        owner = values.get('UsbExclusiveOwner')
        return owner.strip() if owner else None
    return None


def self_owned(owner, pid=None):
    """True when libusb's owner string names this very process."""
    if not owner:
        return False
    pid = os.getpid() if pid is None else pid
    match = re.match(r'\s*pid\s+(\d+)\b', owner)
    return bool(match and int(match.group(1)) == pid)


def busy_message(owner):
    if owner:
        return (f'The controller is in use by {owner}. Close eFootball and any other app that uses '
                'the controller, then start the test again.')
    return ('The controller is in use by another app. Close eFootball and any other app that uses '
            'the controller, then start the test again.')


def cached_owner(vendor_id, product_id, interface_number):
    key = (vendor_id, product_id, interface_number)
    entry = _OWNER_CACHE.get(key)
    if entry and time.monotonic() - entry[0] < OWNER_TTL:
        return entry[1]
    owner = interface_owner(vendor_id, product_id, interface_number)
    _OWNER_CACHE[key] = (time.monotonic(), owner)
    return owner


def device_view(device, library=None):
    """Public description of one attached XInput device."""
    speed = device.get('speed') or (library.speed(device) if library else 'unknown')
    interval = polling_interval_us(speed, device['binterval'])
    return {'product': product_name(device['vendor_id'], device['product_id']),
            'vendor_id': f"{device['vendor_id']:04x}",
            'product_id': f"{device['product_id']:04x}",
            'speed': speed,
            'speed_label': SPEED_LABELS.get(speed, 'Unknown speed'),
            'interface_number': device['interface_number'],
            'endpoint': f"0x{device['endpoint']:02x}",
            'packet_size': device['packet_size'],
            'interval_us': interval,
            'max_rate_hz': round(1000000 / interval, 3)}


def describe(library=None, owner_reader=None):
    """Descriptor, link speed, polling interval, and current interface owner."""
    global _describe_library
    if library is None:
        with _describe_lock:
            if _describe_library is None:
                _describe_library = Library()
            library = _describe_library
    owner_reader = owner_reader or cached_owner
    result = {'available': False, 'error': None, 'blocked': False, 'owner': None,
              'message': None, 'device': None}
    try:
        if not library.available():
            result['error'] = getattr(library, 'error', None) or MISSING_MESSAGE
            return result
        devices = library.devices()
        if not devices:
            result['available'] = True
            result['error'] = 'No XInput controller is attached. Connect the controller by USB.'
            return result
        device = devices[0]
        owner = owner_reader(device['vendor_id'], device['product_id'], device['interface_number'])
        if self_owned(owner):
            owner = None    # the live test in this process claims the interface
        result.update({'available': True, 'owner': owner, 'blocked': owner is not None,
                       'message': busy_message(owner) if owner else None,
                       'device': device_view(device, library)})
    except (ControllerUnavailable, ControllerBusy) as error:
        result['error'] = str(error)
    except Exception as error:
        result['error'] = f'The controller could not be inspected: {error}'
    return result


def save_live(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


BUTTON_LABELS = {'start': 'Start', 'back': 'Back', 'left_stick': 'L3', 'right_stick': 'R3',
                 'left_shoulder': 'LB', 'right_shoulder': 'RB', 'guide': 'Guide',
                 'a': 'A', 'b': 'B', 'x': 'X', 'y': 'Y'}
DPAD_LABELS = {'up': 'D-pad up', 'down': 'D-pad down', 'left': 'D-pad left', 'right': 'D-pad right'}
AXIS_LABELS = {'left_x': 'Left stick X', 'left_y': 'Left stick Y',
               'right_x': 'Right stick X', 'right_y': 'Right stick Y'}
MAX_CHANGES = 40


class ControllerTester:
    """Reads the claimed XInput interface in a thread and publishes the live state."""

    def __init__(self, directory, library=None, clock=time.monotonic):
        self.directory = Path(directory)
        self.live_path = self.directory / 'controller-live.json'
        self.library = library
        self.clock = clock
        self.thread = None
        self.stop_event = threading.Event()
        self.started_at = None
        self.active = False
        self.error = None
        self.device = None
        self.state = None
        self.changes = []
        self.stamps = collections.deque(maxlen=4096)
        self.stalls = {'over_5ms': 0, 'over_20ms': 0, 'idle_gaps': 0}
        self.total = 0
        self.last_report = None
        self.last_write = 0.0
        self.published = {'running': False, 'error': None, 'started_at': None,
                          'stats': {}, 'state': None, 'changes': [], 'device': None,
                          'updated_at': None}

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.error = None
        self.active = False
        self.device = None
        self.state = None
        self.changes = []
        self.stamps.clear()
        self.stalls = {'over_5ms': 0, 'over_20ms': 0, 'idle_gaps': 0}
        self.total = 0
        self.last_report = None
        self.last_write = 0.0
        self.started_at = time.time()
        self.thread = threading.Thread(target=self.run, name='controller-reader', daemon=True)
        self.thread.start()

    def run(self):
        library = self.library or Library()
        self.library = library
        handle = None
        try:
            devices = library.devices()
            if not devices:
                self.finish('No XInput controller is attached. Connect the controller by USB.')
                return
            device = devices[0]
            self.device = device_view(device, library)
            handle = library.open(device, device['interface_number'])
            self.active = True
            self.publish(force=True)
            while not self.stop_event.is_set():
                payload = handle.read(250)
                stamp = self.clock()
                if payload is None:
                    self.publish()
                    continue
                state = decode_report(payload)
                if state is None:
                    continue
                self.observe(state, stamp)
                self.publish()
        except ControllerBusy as error:
            message = str(error)
            self.finish(message if 'in use' in message else busy_message(None))
        except ControllerUnavailable as error:
            self.finish(str(error))
        except Exception as error:
            self.finish(f'The controller test stopped: {error}')
        finally:
            if handle is not None:
                handle.close()
            self.active = False
            self.publish(force=True)

    def observe(self, state, stamp):
        self.total += 1
        if self.last_report is not None:
            gap = (stamp - self.last_report) * 1000
            if gap > IDLE_GAP_MS:
                self.stalls['idle_gaps'] += 1
            elif gap > 20:
                self.stalls['over_20ms'] += 1
                self.stalls['over_5ms'] += 1
            elif gap > 5:
                self.stalls['over_5ms'] += 1
        self.last_report = stamp
        self.stamps.append(stamp)
        self.record_changes(state, stamp)
        self.state = state

    def record_changes(self, state, stamp):
        # The first report is compared with a released controller, so a button
        # already held when the test starts still appears in the change list.
        previous = self.state or {
            'buttons': dict.fromkeys(BUTTON_LABELS, False),
            'dpad': dict.fromkeys(DPAD_LABELS, False),
            'triggers': {'left': 0, 'right': 0},
            'axes': dict.fromkeys(AXIS_LABELS, 0.0)}
        for group, labels in (('buttons', BUTTON_LABELS), ('dpad', DPAD_LABELS)):
            for key, label in labels.items():
                if bool(state[group][key]) != bool(previous[group][key]):
                    self.add_change(stamp, label, bool(state[group][key]))
        for key, label in (('left', 'LT'), ('right', 'RT')):
            if state['triggers'][key] != previous['triggers'][key]:
                self.add_change(stamp, label, state['triggers'][key])
        for key, label in AXIS_LABELS.items():
            if abs(state['axes'][key] - previous['axes'][key]) >= 0.1:
                self.add_change(stamp, label, state['axes'][key])

    def add_change(self, stamp, control, value):
        self.changes.append({'at': round(stamp, 3), 'control': control, 'value': value})
        if len(self.changes) > MAX_CHANGES:
            del self.changes[:-MAX_CHANGES]

    def publish(self, force=False):
        now = self.clock()
        if not force and now - self.last_write < 1 / 30:
            return
        self.last_write = now
        stats = summarize(self.stamps, now)
        stats.update({'total_reports': self.total,
                      'elapsed_seconds': round(time.time() - self.started_at, 3) if self.started_at else 0.0,
                      'stalls_over_5ms': self.stalls['over_5ms'],
                      'stalls_over_20ms': self.stalls['over_20ms'],
                      'idle_gaps': self.stalls['idle_gaps']})
        self.published = {'running': self.active, 'error': self.error, 'started_at': self.started_at,
                          'updated_at': time.time(), 'device': self.device, 'state': self.state,
                          'changes': self.changes[-20:], 'stats': stats}
        try:
            save_live(self.live_path, self.published)
        except OSError as error:
            self.error = self.error or f'The controller test could not write its live file: {error}'

    def finish(self, message):
        self.error = message
        self.active = False
        self.publish(force=True)

    def stop(self):
        self.active = False
        self.stop_event.set()
        thread = self.thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self.thread = None
        self.published['running'] = False
        self.publish(force=True)

    def set_enabled(self, enabled):
        if enabled:
            self.start()
        else:
            self.stop()

    def snapshot(self):
        return dict(self.published)

    def close(self):
        self.stop()
