"""Pure parsing and measurement logic. Never infer UDP loss from arrival gaps."""
from collections import deque
import csv
from dataclasses import dataclass, field
import ipaddress
import json
import math
from pathlib import Path
import re


REGIONS = {
    'asia-southeast1': 'Singapore', 'asia-southeast2': 'Jakarta',
    'asia-southeast3': 'Bangkok', 'asia-east1': 'Taiwan',
    'asia-east2': 'Hong Kong', 'asia-northeast1': 'Tokyo',
    'asia-northeast2': 'Osaka', 'asia-northeast3': 'Seoul',
    'asia-south1': 'Mumbai', 'asia-south2': 'Delhi',
    'australia-southeast1': 'Sydney', 'australia-southeast2': 'Melbourne',
    'europe-west1': 'Belgium', 'europe-west2': 'London',
    'europe-west3': 'Frankfurt', 'europe-west4': 'Netherlands',
    'europe-west6': 'Zurich', 'europe-west8': 'Milan',
    'europe-west9': 'Paris', 'europe-southwest1': 'Madrid',
    'africa-south1': 'Johannesburg', 'us-central1': 'Iowa',
    'us-east1': 'South Carolina', 'us-east4': 'Virginia',
    'us-west1': 'Oregon', 'us-west2': 'Los Angeles',
    'southamerica-east1': 'São Paulo', 'southamerica-west1': 'Santiago',
    'me-central1': 'Doha', 'me-central2': 'Dammam',
}

AWS_REGIONS = {
    'ap-southeast-1': 'Singapore', 'ap-southeast-2': 'Sydney',
    'ap-southeast-3': 'Jakarta', 'ap-southeast-4': 'Melbourne',
    'ap-southeast-5': 'Malaysia', 'ap-southeast-7': 'Thailand',
    'ap-northeast-1': 'Tokyo', 'ap-northeast-2': 'Seoul', 'ap-northeast-3': 'Osaka',
    'ap-east-1': 'Hong Kong', 'ap-east-2': 'Taiwan',
    'ap-south-1': 'Mumbai', 'ap-south-2': 'Hyderabad',
    'us-east-1': 'Virginia', 'us-east-2': 'Ohio',
    'us-west-1': 'Northern California', 'us-west-2': 'Oregon',
    'eu-west-1': 'Ireland', 'eu-west-2': 'London', 'eu-west-3': 'Paris',
    'eu-central-1': 'Frankfurt', 'eu-central-2': 'Zurich',
    'eu-north-1': 'Stockholm', 'eu-south-1': 'Milan', 'eu-south-2': 'Spain',
    'af-south-1': 'Cape Town', 'sa-east-1': 'São Paulo',
    'me-south-1': 'Bahrain', 'me-central-1': 'UAE', 'il-central-1': 'Tel Aviv',
    'ca-central-1': 'Canada Central', 'ca-west-1': 'Calgary',
}


def connection_role(protocol, host, port, location=None, candidate=False):
    """Port/provider hints, not claims about decrypted application traffic."""
    if port == 53:
        return 'DNS'
    if protocol == 'UDP' and port == 123:
        return 'Time sync'
    if candidate:
        return 'Match candidate'
    if location and 'CLOUDFRONT' in location.get('services', []):
        return 'CDN / content'
    if protocol == 'TCP' and port == 443:
        return 'HTTPS / service'
    if protocol == 'TCP' and port == 80:
        return 'HTTP / service'
    return f'{protocol} connection'


def group_connections(flows):
    """Group identical remote endpoints; do not display one row per DNS socket."""
    grouped = {}
    for original in flows:
        key = (original['protocol'], original['remote_ip'], original['remote_port'])
        local = original.get('local') or f"{original.get('local_ip', '')}:{original.get('local_port', '')}"
        if key not in grouped:
            grouped[key] = dict(original, id=f'{key[0]}|{key[1]}|{key[2]}',
                                connection_count=1, local_endpoints=[local])
            continue
        row = grouped[key]
        row['connection_count'] += 1
        if local not in row['local_endpoints']:
            row['local_endpoints'].append(local)
        for field in ('incoming_pps', 'outgoing_pps', 'packets_in', 'packets_out', 'bytes_in', 'bytes_out'):
            if original.get(field) is not None:
                row[field] = (row.get(field) or 0) + original[field]
        for field in ('last_seen', 'incoming_gap_max_ms'):
            if original.get(field) is not None:
                row[field] = max(row.get(field) or 0, original[field])
        row['candidate'] = row['candidate'] or original['candidate']
        if original.get('connection_type') == 'likely_p2p':
            row['connection_type'] = 'likely_p2p'
            row['connection_evidence'] = original.get('connection_evidence', [])
        if row['candidate']:
            row['role'] = 'Match candidate'
    for row in grouped.values():
        if row['connection_count'] > 1:
            row['local'] = f"{row['connection_count']} local sockets"
    return sorted(grouped.values(), key=lambda row: (
        row['candidate'], row['protocol'] == 'UDP' and row.get('role') not in ('DNS', 'Time sync'),
        (row.get('incoming_pps') or 0) + (row.get('outgoing_pps') or 0)), reverse=True)


def percentile(values, percent):
    ordered = sorted(values)
    if not ordered:
        return None
    index = (len(ordered) - 1) * percent / 100
    low, high = math.floor(index), math.ceil(index)
    return ordered[low] + (ordered[high] - ordered[low]) * (index - low)


def endpoint(text):
    """Accept nettop's IPv4 :port and IPv6 .port forms, without DNS lookups."""
    text = text.strip()
    if text.startswith('['):
        match = re.fullmatch(r'\[([^]]+)\][.:](\d+)', text)
        if match:
            host, port = match.groups()
        else:
            return None
    elif ':' in text and text.count(':') == 1:
        host, port = text.rsplit(':', 1)
    elif '.' in text:
        host, port = text.rsplit('.', 1)
    else:
        return None
    try:
        address = ipaddress.ip_address(host.split('%')[0])
        number = int(port)
        if 0 < number <= 65535:
            return str(address), number
    except ValueError:
        pass
    return None


def remote_allowed(host):
    address = ipaddress.ip_address(host)
    return not (address.is_unspecified or address.is_loopback or address.is_multicast
                or address.is_link_local)


def parse_nettop(text):
    """Parse one CSV snapshot, preserving unconnected UDP socket counters."""
    columns = None
    flows = []
    totals = {'bytes_in': 0, 'bytes_out': 0}
    for row in csv.reader(text.splitlines()):
        if not row:
            continue
        if not row[0] and 'bytes_in' in row:
            columns = {name: i for i, name in enumerate(row) if name}
            # -L may include multiple snapshots. Return the most recent only.
            flows = []
            totals = {'bytes_in': 0, 'bytes_out': 0}
            continue
        if columns is None:
            continue
        def value(key):
            index = columns.get(key, len(row))
            return row[index].strip() if index < len(row) else ''
        def count(key):
            try:
                return int(value(key))
            except ValueError:
                return 0
        name = row[0].strip()
        match = re.fullmatch(r'(tcp[46]|udp[46])\s+(.+)<->(.+)', name)
        if not match:
            if re.search(r'\.\d+$', name):
                totals = {key: count(key) for key in totals}
            continue
        proto, local, remote = match.groups()
        rtt = re.fullmatch(r'([\d.]+)\s*ms', value('rtt_avg'))
        flows.append({'protocol': proto[:3].upper(), 'local': local,
                      'remote': remote, 'endpoint': endpoint(remote),
                      'bytes_in': count('bytes_in'), 'bytes_out': count('bytes_out'),
                      'kernel_tcp_rtt_ms': float(rtt[1]) if rtt else None})
    return totals, flows


@dataclass(frozen=True)
class Packet:
    timestamp: float
    source: tuple
    destination: tuple
    protocol: str
    length: int
    direction: str | None = None
    interface: str | None = None


def parse_packet(line):
    """Read tcpdump -nn -tt -q, including optional Apple PKTAP metadata.

    No payload flags (-A/-X) are used by the collector. Only addresses, timing,
    protocol and reported length enter this parser.
    """
    match = re.match(r'^(\d+\.\d+)\s+(.+)$', line.strip())
    if not match:
        return None
    timestamp, rest = match.groups()
    packet = re.search(r'\bIP6?\s+(\S+) > (\S+):\s+(.*)', rest)
    if not packet:
        return None
    source, destination, detail = packet.groups()
    source, destination = endpoint(source), endpoint(destination)
    if not source or not destination:
        return None
    if re.match(r'UDP\b', detail, re.I):
        protocol = 'UDP'
    elif re.match(r'tcp\b|Flags\s+\[', detail, re.I):
        protocol = 'TCP'
    else:
        return None
    length_match = re.search(r'(?:length|UDP,?\s*length|tcp)\s+(\d+)', detail, re.I)
    length = int(length_match[1]) if length_match else 0
    metadata = rest[:packet.start()]
    direction = re.search(r'\b(in|out)\b', metadata)
    interface = re.search(r'\b(en\d+|utun\d+|lo\d+)\b', metadata)
    return Packet(float(timestamp), source, destination, protocol, length,
                  direction[1] if direction else None,
                  interface[1] if interface else None)


class CloudRanges:
    def __init__(self, path=None, aws_path=None):
        self.entries = []
        self.updated = None
        self.aws_updated = None
        self.cache = {}
        custom_path = path is not None
        path = path or Path(__file__).parent / 'data/cloud.json'
        try:
            data = json.loads(Path(path).read_text())
            self.updated = data.get('creationTime')
            for entry in data.get('prefixes', []):
                prefix = entry.get('ipv4Prefix') or entry.get('ipv6Prefix')
                if prefix:
                    self.entries.append((ipaddress.ip_network(prefix), entry.get('scope', 'global'),
                                         'Google Cloud', []))
        except (OSError, ValueError, TypeError):
            self.entries = []
        # A supplied path is a self-contained fixture unless AWS is explicit.
        aws_path = aws_path or (None if custom_path else Path(__file__).parent / 'data/aws.json')
        if aws_path:
            try:
                data = json.loads(Path(aws_path).read_text())
                self.aws_updated = data.get('createDate')
                for entry in data.get('prefixes', []):
                    self.entries.append((ipaddress.ip_network(entry['prefix']), entry['region'],
                                         'Amazon Web Services', entry.get('services', [])))
            except (OSError, ValueError, TypeError, KeyError):
                pass
        self.entries.sort(key=lambda item: item[0].prefixlen, reverse=True)

    def lookup(self, host):
        if host in self.cache:
            return self.cache[host]
        address = ipaddress.ip_address(host)
        if host == '100.100.100.100':
            return {'provider': 'Tailscale DNS', 'region': None, 'city': None,
                    'confidence': 'Tailscale local DNS resolver; not a match server', 'updated': None}
        if address.is_private or address.is_loopback or address.is_link_local:
            return {'provider': 'Local / private', 'region': None, 'city': None,
                    'confidence': 'private address', 'updated': self.updated}
        for network, region, provider, services in self.entries:
            if address.version == network.version and address in network:
                cities = AWS_REGIONS if provider == 'Amazon Web Services' else REGIONS
                global_region = region.lower() == 'global'
                result = {'provider': provider, 'region': region,
                        'city': 'Global edge network' if global_region else cities.get(region, region),
                        'services': services,
                        'confidence': 'provider IP region; does not establish a Konami machine',
                        'updated': self.aws_updated if provider == 'Amazon Web Services' else self.updated}
                break
        else:
            result = {'provider': 'Unclassified network', 'region': None, 'city': None,
                'confidence': 'unknown; may include peers',
                'updated': self.updated}
        if len(self.cache) >= 4096:
            self.cache.clear()
        self.cache[host] = result
        return result


@dataclass
class ProbeStats:
    """Bounded ICMP result window. None denotes an unanswered probe."""
    samples: deque = field(default_factory=lambda: deque(maxlen=120))

    def add(self, timestamp, milliseconds):
        self.samples.append((timestamp, milliseconds))

    def view(self):
        received = [value for _, value in self.samples if value is not None]
        changes = [abs(b - a) for (_, a), (_, b) in zip(self.samples, list(self.samples)[1:])
                   if a is not None and b is not None]
        return {'source': 'ICMP echo to destination IP', 'samples': len(self.samples),
                'replies': len(received), 'latest_ms': self.samples[-1][1] if self.samples else None,
                'median_ms': percentile(received, 50), 'p95_ms': percentile(received, 95),
                'max_ms': max(received) if received else None,
                'rtt_variation_ms': percentile(changes, 50),
                'unanswered_percent': (100 * (len(self.samples) - len(received)) / len(self.samples)
                                       if self.samples else None),
                'series': [{'at': t, 'ms': value} for t, value in self.samples]}


class FlowTracker:
    """Track measured flows; bidirectional UDP is only a match candidate."""
    def __init__(self, local_addresses, cloud=None):
        self.local_addresses = set(local_addresses)
        self.cloud = cloud or CloudRanges()
        self.source = 'packet headers / PKTAP'
        self.flows = {}

    def observe(self, packet):
        if packet.source[0] in self.local_addresses:
            local, remote, direction = packet.source, packet.destination, 'out'
        elif packet.destination[0] in self.local_addresses:
            local, remote, direction = packet.destination, packet.source, 'in'
        else:
            return
        if not remote_allowed(remote[0]):
            return
        key = (packet.protocol, local, remote)
        if key not in self.flows:
            if len(self.flows) >= 1024:
                oldest = min(self.flows, key=lambda existing: self.flows[existing]['last'])
                del self.flows[oldest]
            self.flows[key] = {'first': packet.timestamp, 'last': packet.timestamp,
                               'in': 0, 'out': 0, 'events': deque(maxlen=2000),
                               'gaps': deque(maxlen=500), 'last_in': None,
                               'location': self.cloud.lookup(remote[0]),
                               'interface': packet.interface}
        flow = self.flows[key]
        # PKTAP can observe a tunneled packet at more than one interface.
        # Count only the first interface selected for each conversation.
        if flow['interface'] and packet.interface and flow['interface'] != packet.interface:
            return
        if not flow['interface']:
            flow['interface'] = packet.interface
        flow['last'] = max(flow['last'], packet.timestamp)
        flow[direction] += 1
        flow['events'].append((packet.timestamp, direction, packet.length))
        if direction == 'in':
            if flow['last_in'] is not None and packet.timestamp > flow['last_in']:
                flow['gaps'].append((packet.timestamp, (packet.timestamp - flow['last_in']) * 1000))
            flow['last_in'] = packet.timestamp

    def view(self, now):
        result = []
        stale = [key for key, flow in self.flows.items() if now - flow['last'] > 60]
        for key in stale:
            del self.flows[key]
        stun_sockets = {local for (protocol, local, remote), flow in self.flows.items()
                        if protocol == 'UDP' and remote[1] in (3478, 5349)
                        and now - flow['last'] <= 60}
        for (protocol, local, remote), flow in self.flows.items():
            recent = [event for event in flow['events'] if now - event[0] <= 5]
            window = max(1, min(5, now - flow['first']))
            incoming = sum(1 for _, direction, _ in recent if direction == 'in') / window
            outgoing = sum(1 for _, direction, _ in recent if direction == 'out') / window
            gaps = [gap for at, gap in flow['gaps'] if now - at <= 30]
            duration = now - flow['first']
            candidate = (protocol == 'UDP' and remote[1] not in (53, 123)
                         and duration >= 5 and incoming >= 5 and outgoing >= 5
                         and now - flow['last'] <= 2)
            # A provider lookup miss alone is never enough. Requiring a shared
            # NAT-traversal socket supplies positive peer-connection evidence.
            # This remains a heuristic: it is not an in-game mode identifier.
            likely_peer = (candidate and local in stun_sockets and remote[1] not in (3478, 5349)
                           and ipaddress.ip_address(remote[0]).is_global
                           and flow['location'].get('provider') == 'Unclassified network')
            likely_server = (candidate and remote[1] == 5735
                             and flow['location'].get('provider') in ('Google Cloud', 'Amazon Web Services'))
            result.append({'id': f'{protocol}|{local[0]}|{local[1]}|{remote[0]}|{remote[1]}',
                           'protocol': protocol, 'local_ip': local[0], 'local_port': local[1],
                           'remote_ip': remote[0], 'remote_port': remote[1],
                           'location': flow['location'], 'source': self.source,
                           'first_seen': flow['first'], 'last_seen': flow['last'],
                           'incoming_pps': incoming, 'outgoing_pps': outgoing,
                           'packets_in': flow['in'], 'packets_out': flow['out'],
                           'incoming_gap_p95_ms': percentile(gaps, 95),
                           'incoming_gap_max_ms': max(gaps) if gaps else None,
                           'game_loss_percent': None, 'candidate': candidate,
                           'connection_type': 'likely_p2p' if likely_peer else 'likely_client_server' if likely_server else 'unknown',
                           'connection_evidence': ['Sustained two-way UDP shares its local socket with STUN/TURN traffic',
                                                   'Destination is outside the known cloud ranges'] if likely_peer else
                                                   ['Sustained two-way UDP on game port 5735 at a recognized cloud provider'] if likely_server else [],
                           'role': connection_role(protocol, remote[0], remote[1], flow['location'], candidate),
                           'candidate_reason': 'Active bidirectional UDP; match type unconfirmed'
                           if candidate else 'Process traffic; not identified as a match',
                           'interface': flow['interface']})
        return sorted(result, key=lambda f: (f['candidate'], f['incoming_pps'] + f['outgoing_pps']),
                      reverse=True)[:64]
