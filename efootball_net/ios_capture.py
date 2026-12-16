"""USB-only iOS pcapd bridge. Emit transport metadata, never packet payloads.

Run with the isolated ios-support Python. The desktop monitor remains stdlib-only.
"""
import argparse
import asyncio
import ipaddress
import json
import os
import signal
import struct
import subprocess
import sys
import time
import re


def transport_header(data):
    """Decode Ethernet IPv4/IPv6 UDP/TCP headers, rejecting fragmented datagrams."""
    data = bytes(data)
    if len(data) < 14:
        return None
    offset = 14
    ether = int.from_bytes(data[12:14], 'big')
    for _ in range(2):
        if ether not in (0x8100, 0x88a8):
            break
        if len(data) < offset + 4:
            return None
        ether = int.from_bytes(data[offset + 2:offset + 4], 'big')
        offset += 4
    if ether == 0x0800:
        if len(data) < offset + 20 or data[offset] >> 4 != 4:
            return None
        size = (data[offset] & 15) * 4
        total = int.from_bytes(data[offset + 2:offset + 4], 'big')
        if size < 20 or total < size or len(data) < offset + size:
            return None
        if int.from_bytes(data[offset + 6:offset + 8], 'big') & 0x3fff:
            return None
        protocol = data[offset + 9]
        source = str(ipaddress.ip_address(data[offset + 12:offset + 16]))
        destination = str(ipaddress.ip_address(data[offset + 16:offset + 20]))
        end = offset + total
        offset += size
    elif ether == 0x86dd:
        if len(data) < offset + 40 or data[offset] >> 4 != 6:
            return None
        protocol = data[offset + 6]
        source = str(ipaddress.ip_address(data[offset + 8:offset + 24]))
        destination = str(ipaddress.ip_address(data[offset + 24:offset + 40]))
        end = offset + 40 + int.from_bytes(data[offset + 4:offset + 6], 'big')
        offset += 40
        for _ in range(8):
            if protocol == 44:  # Reassembly is deliberately outside this header parser.
                return None
            if protocol not in (0, 43, 60, 51):
                break
            if len(data) < offset + 2:
                return None
            length = (data[offset + 1] + 2) * 4 if protocol == 51 else (data[offset + 1] + 1) * 8
            protocol = data[offset]
            offset += length
            if offset > min(end, len(data)):
                return None
    else:
        return None
    if protocol not in (6, 17) or offset + 8 > min(end, len(data)):
        return None
    src_port, dst_port = struct.unpack_from('!HH', data, offset)
    if not src_port or not dst_port:
        return None
    if protocol == 17:
        length = int.from_bytes(data[offset + 4:offset + 6], 'big')
        if length < 8 or offset + length > end:
            return None
        payload_length = length - 8
    else:
        if offset + 20 > min(end, len(data)):
            return None
        header_length = (data[offset + 12] >> 4) * 4
        if header_length < 20 or offset + header_length > min(end, len(data)):
            return None
        payload_length = end - offset - header_length
    return {'source': [source, src_port], 'destination': [destination, dst_port],
            'protocol': 'UDP' if protocol == 17 else 'TCP', 'length': payload_length}


def parse_tethered_network(status, interfaces):
    """Identify the single active USB sharing IPv4 subnet without guessing enX."""
    primary = status.get('Primary Interface', {})
    devices = [device for device in status.get('Device Roster', [])
               if device.get('Bridged') and device.get('Paired') and device.get('Checked In')]
    if not status.get('Active') or not primary.get('Wired') or len(devices) != 1:
        raise RuntimeError('Enable Content Caching → Internet Connection and connect one trusted iPhone over USB. The Mac must use Ethernet.')
    primary_ip = ipaddress.IPv4Address(primary['IP Address'])
    networks = set()
    for stanza in re.split(r'\n(?=\S)', interfaces):
        if not re.match(r'bridge\d+:', stanza) or 'status: active' not in stanza or 'member:' not in stanza:
            continue
        for address, mask in re.findall(r'\binet\s+(\S+)\s+netmask\s+(0x[0-9a-fA-F]+)', stanza):
            netmask = str(ipaddress.IPv4Address(int(mask, 16)))
            network = ipaddress.IPv4Network(f'{address}/{netmask}', strict=False)
            if network.is_private and not network.is_link_local and primary_ip not in network:
                networks.add(network)
    if len(networks) != 1:
        raise RuntimeError('Could not identify one USB sharing subnet. Check Internet Connection sharing and the iPhone cable.')
    return next(iter(networks))


def tethered_network():
    result = subprocess.run(['/usr/bin/AssetCacheTetheratorUtil', '-j', 'status'],
                            capture_output=True, text=True, timeout=5, check=True)
    record = next((json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')), {})
    interfaces = subprocess.run(['/sbin/ifconfig'], capture_output=True, text=True, timeout=5, check=True)
    return parse_tethered_network(record.get('result', {}), interfaces.stdout)


def packet_record(packet, process, transport='wifi', usb_network=None):
    # The effective process also catches sockets owned by an iOS system daemon.
    if process not in (packet.comm, packet.ecomm):
        return None
    interface = f'{packet.interface_name}{packet.unit}'
    if transport == 'wifi' and interface != 'en0':
        return None
    if transport == 'usb' and not re.fullmatch(r'en\d+', interface):
        return None
    # pcapd's io codes differ from PKTAP direction flags. Verified against
    # paired device packets: phone -> server is 1, server -> phone is 16.
    direction = {1: 'out', 16: 'in'}.get(packet.io)
    if not direction:
        return None
    header = transport_header(packet.data)
    if not header:
        return None
    if transport == 'usb':
        local = header['source'][0] if direction == 'out' else header['destination'][0]
        if usb_network is None or ipaddress.ip_address(local) not in usb_network:
            return None
    captured_at = packet.seconds + packet.microseconds / 1_000_000
    if not packet.seconds:
        return None  # Host USB delivery time cannot substitute for device packet timing.
    return {'kind': 'packet', 'at': captured_at, **header, 'direction': direction,
            'interface': interface, 'process': packet.comm, 'effective_process': packet.ecomm,
            'pid': packet.pid, 'capture_direction_code': packet.io, 'transport': transport,
            'received_at': time.time()}


def source_mismatch(packet, process, selected_transport, usb_network=None):
    """Report actual game UDP on an unselected interface without recording it as Wi-Fi."""
    if process not in (packet.comm, packet.ecomm):
        return None
    direction = {1: 'out', 16: 'in'}.get(packet.io)
    header = transport_header(packet.data)
    if not direction or not header or header['protocol'] != 'UDP':
        return None
    local = header['source'][0] if direction == 'out' else header['destination'][0]
    remote = header['destination'] if direction == 'out' else header['source']
    if remote[1] != 5735:
        return None
    interface = f'{packet.interface_name}{packet.unit}'
    observed = ('wifi' if interface == 'en0' else 'usb' if usb_network is not None
                and re.fullmatch(r'en\d+', interface) and ipaddress.ip_address(local) in usb_network else 'other')
    if observed == selected_transport:
        return None
    names = {'wifi': 'Wi-Fi', 'usb': 'USB internet from Mac', 'other': f'interface {interface}'}
    return {'kind': 'source_mismatch', 'at': time.time(), 'selected_transport': selected_transport,
            'observed_transport': observed, 'observed_interface': interface, 'local_ip': local,
            'remote_ip': remote[0], 'remote_port': remote[1],
            'message': f'Game UDP is using {names[observed]} ({interface}), while this recording selects {names[selected_transport]}. Stop the recording, choose the matching Game connection, then start again. Game traffic is not changed.'}


async def connect(udid=None):
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.usbmux import list_devices
    devices = [device for device in await list_devices() if device.connection_type == 'USB']
    if udid:
        devices = [device for device in devices if device.serial == udid]
    if not devices:
        raise RuntimeError('Connect and unlock the iPhone with a data cable, then tap Trust.')
    if len(devices) != 1:
        raise RuntimeError('Connect one iPhone at a time, or select a device with --udid.')
    return await create_using_usbmux(serial=devices[0].serial, connection_type='USB', pair_timeout=15)


async def game_info(lockdown):
    from pymobiledevice3.services.installation_proxy import InstallationProxyService
    async with InstallationProxyService(lockdown) as proxy:
        apps = await proxy.get_apps(application_type='User')
    matches = [app for identifier, app in apps.items()
               if 'efootball' in str(app.get('CFBundleDisplayName', '')).lower()
               or identifier == 'jp.konami.pesactionmobile']
    if len(matches) != 1 or not matches[0].get('CFBundleExecutable'):
        raise RuntimeError('Could not identify the installed eFootball app on this iPhone.')
    app = matches[0]
    return {'bundle_id': app.get('CFBundleIdentifier'), 'process': app['CFBundleExecutable'],
            'app_name': app.get('CFBundleDisplayName', 'eFootball')}


def emit(record):
    print(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':')), flush=True)


async def run_capture(args):
    from pymobiledevice3.services.pcapd import PcapdService
    async with await connect(args.udid) as lockdown:
        game = await game_info(lockdown)
        if args.transport == 'usb':
            usb_network = tethered_network()
        else:
            try:
                usb_network = tethered_network()
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
                usb_network = None
        info = {'kind': 'ready', 'device_name': lockdown.all_values.get('DeviceName', 'iPhone'),
                'product': lockdown.all_values.get('ProductType'), **game,
                'source': 'iPhone pcapd over USB', 'transport': args.transport,
                'interface': 'USB Ethernet (detected from sharing subnet)' if args.transport == 'usb' else 'en0',
                'usb_subnet': str(usb_network) if usb_network else None,
                'timing': 'iPhone capture timestamps; not USB delivery timestamps',
                'direction_mapping': 'pcapd io 1 = outgoing; io 16 = incoming'}
        if args.command == 'doctor':
            emit(info)
            return
        async with PcapdService(lockdown) as capture:
            emit(info)
            last_mismatch = 0
            # Inspect attributed game UDP on every interface to catch route/source
            # mismatches. Only packets matching the selected source enter history.
            async for packet in capture.watch():
                record = packet_record(packet, game['process'], args.transport, usb_network)
                if record:
                    emit(record)
                elif time.monotonic() - last_mismatch >= 5:
                    mismatch = source_mismatch(packet, game['process'], args.transport, usb_network)
                    if mismatch:
                        emit(mismatch)
                        last_mismatch = time.monotonic()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description='Capture eFootball transport headers from a USB-connected iPhone.')
    parser.add_argument('command', choices=['doctor', 'stream'])
    parser.add_argument('--udid')
    parser.add_argument('--transport', choices=['wifi', 'usb'], default='wifi')
    args = parser.parse_args()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    task = loop.create_task(run_capture(args))
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    try:
        loop.run_until_complete(task)
    except asyncio.CancelledError:
        return 0
    except Exception as error:
        print(f'iPhone capture unavailable: {error}', file=sys.stderr)
        return 1
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
