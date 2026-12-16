"""Session-only macOS display disconnection; no DDC or BetterDisplay Pro needed."""
import ctypes as C
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid


class UUIDBytes(C.Structure):
    _fields_ = [('data', C.c_ubyte * 16)]


class MacDisplaySignal:
    """Use a fresh main-thread CoreGraphics connection for every native operation.

    The HTTP broker can live for days without a Cocoa run loop. Keeping its
    process-local display cache caused false inactive readings and error 1001.
    """
    def __init__(self, display_uuid, state_path):
        self.uuid = str(uuid.UUID(display_uuid)).upper()
        self.state_path = Path(state_path)

    def _worker(self, operation, enabled=None):
        command = [sys.executable, str(Path(__file__).resolve()), '--worker', operation,
                   self.uuid, str(self.state_path)]
        if enabled is not None:
            command.append('1' if enabled else '0')
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError('Pemeriksaan/perubahan display Mac melewati batas waktu.') from error
        try:
            value = json.loads(result.stdout)
        except (ValueError, TypeError) as error:
            raise RuntimeError(result.stderr.strip() or 'Respons pemeriksaan display Mac tidak valid.') from error
        if result.returncode or value.get('error'):
            raise RuntimeError(value.get('error') or result.stderr.strip() or 'Operasi display Mac gagal.')
        if operation == 'query' and type(value.get('active')) is not bool:
            raise RuntimeError('Status aktif display Mac tidak valid.')
        return value

    def set_enabled(self, enabled):
        for attempt in range(2):
            state = self._worker('query')
            if state['active'] == enabled:
                return
            if not enabled and state.get('main'):
                raise RuntimeError('Arzopa menjadi layar utama Mac; pilih Xiaomi sebagai layar utama dahulu.')
            result = self._worker('apply', enabled)
            # Error 1001 can accompany an already-applied change. Only actual
            # state from a different process can establish whether it succeeded.
            for check in range(12):
                if self._worker('query')['active'] == enabled:
                    return
                if check < 11:
                    time.sleep(0.15)
            code = result.get('code', 0)
            if code != 1001 or attempt == 1:
                if code:
                    raise RuntimeError(f'Penerapan sinyal display Mac gagal: {code}.')
                raise RuntimeError('macOS belum menerapkan perubahan sinyal Arzopa.')
            time.sleep(0.3)


class _NativeDisplaySignal:
    def __init__(self, display_uuid, state_path):
        self.uuid = str(uuid.UUID(display_uuid)).upper()
        self.state_path = Path(state_path)
        self.cg = C.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
        self.sky = C.CDLL('/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight')
        self.cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        signatures = {
            'CGGetOnlineDisplayList': ([C.c_uint32, C.POINTER(C.c_uint32), C.POINTER(C.c_uint32)], C.c_int),
            'CGDisplayIsMain': ([C.c_uint32], C.c_bool),
            'CGDisplayIsActive': ([C.c_uint32], C.c_bool),
            'CGDisplayVendorNumber': ([C.c_uint32], C.c_uint32),
            'CGDisplayModelNumber': ([C.c_uint32], C.c_uint32),
            'CGBeginDisplayConfiguration': ([C.POINTER(C.c_void_p)], C.c_int),
            'CGSConfigureDisplayEnabled': ([C.c_void_p, C.c_uint32, C.c_bool], C.c_int),
            'CGCompleteDisplayConfiguration': ([C.c_void_p, C.c_uint32], C.c_int),
            'CGCancelDisplayConfiguration': ([C.c_void_p], C.c_int),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.cg, name)
            function.argtypes, function.restype = arguments, result
        self.sky.CGDisplayCreateUUIDFromDisplayID.argtypes = [C.c_uint32]
        self.sky.CGDisplayCreateUUIDFromDisplayID.restype = C.c_void_p
        self.cf.CFUUIDGetUUIDBytes.argtypes = [C.c_void_p]
        self.cf.CFUUIDGetUUIDBytes.restype = UUIDBytes
        self.cf.CFRelease.argtypes = [C.c_void_p]

    def _identity(self, display_id):
        reference = self.sky.CGDisplayCreateUUIDFromDisplayID(display_id)
        if not reference:
            return None
        try:
            return str(uuid.UUID(bytes=bytes(self.cf.CFUUIDGetUUIDBytes(reference).data))).upper()
        finally:
            self.cf.CFRelease(reference)

    def _display_id(self):
        displays = (C.c_uint32 * 64)()
        count = C.c_uint32()
        if self.cg.CGGetOnlineDisplayList(64, displays, C.byref(count)):
            raise RuntimeError('Daftar display Mac tidak dapat dibaca.')
        for display_id in displays[:count.value]:
            if self._identity(display_id) == self.uuid:
                self.state_path.parent.mkdir(parents=True, exist_ok=True)
                state = {'uuid': self.uuid, 'display_id': display_id,
                         'vendor': self.cg.CGDisplayVendorNumber(display_id),
                         'model': self.cg.CGDisplayModelNumber(display_id)}
                temporary = self.state_path.with_suffix('.tmp')
                temporary.write_text(json.dumps(state))
                temporary.chmod(0o600)
                temporary.replace(self.state_path)
                return display_id
        # Disabled displays also lose their queryable UUID/vendor/model on macOS.
        # Reuse the saved ID only while it is absent from the online list. A live
        # screen with a different UUID must never inherit another display's cache.
        try:
            state = json.loads(self.state_path.read_text())
            display_id = state['display_id']
            if (state['uuid'] == self.uuid and display_id not in displays[:count.value]
                    and self._identity(display_id) in (None, self.uuid)):
                return display_id
        except (OSError, ValueError, KeyError, TypeError):
            pass
        raise RuntimeError('Display sinyal tidak ditemukan. Sambungkan Arzopa ke Mac dahulu.')

    def query(self):
        display_id = self._display_id()
        return {'uuid': self.uuid, 'display_id': display_id,
                'active': bool(self.cg.CGDisplayIsActive(display_id)),
                'main': bool(self.cg.CGDisplayIsMain(display_id))}

    def apply_once(self, enabled):
        display_id = self._display_id()
        if not enabled and self.cg.CGDisplayIsMain(display_id):
            raise RuntimeError('Arzopa menjadi layar utama Mac; pilih Xiaomi sebagai layar utama dahulu.')
        if self.cg.CGDisplayIsActive(display_id) == enabled:
            return {'code': 0, 'display_id': display_id}
        return {'code': self._apply(display_id, enabled), 'display_id': display_id}

    def _apply(self, display_id, enabled):
        config = C.c_void_p()
        error = self.cg.CGBeginDisplayConfiguration(C.byref(config))
        if error:
            raise RuntimeError(f'Konfigurasi display Mac gagal: {error}.')
        error = self.cg.CGSConfigureDisplayEnabled(config, display_id, enabled)
        if error:
            self.cg.CGCancelDisplayConfiguration(config)
            raise RuntimeError(f'Perubahan sinyal display Mac gagal: {error}.')
        # ForSession: logging out or rebooting restores the default connection.
        error = self.cg.CGCompleteDisplayConfiguration(config, 1)
        return error


def _main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', choices=('query', 'apply'), required=True)
    parser.add_argument('uuid')
    parser.add_argument('state_path')
    parser.add_argument('enabled', choices=('0', '1'), nargs='?')
    args = parser.parse_args()
    try:
        native = _NativeDisplaySignal(args.uuid, args.state_path)
        if args.worker == 'query':
            value = native.query()
        else:
            if args.enabled is None:
                raise ValueError('Nilai enabled harus disediakan.')
            value = native.apply_once(args.enabled == '1')
        print(json.dumps(value))
        return 0
    except (RuntimeError, OSError, ValueError) as error:
        print(json.dumps({'error': str(error)}))
        return 1


if __name__ == '__main__':
    sys.exit(_main())
