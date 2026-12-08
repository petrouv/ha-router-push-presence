"""Pure state machine for complete Wi-Fi inventories: snapshot protocol version 1 (docs/protocol.md)."""
import json
import re
from itertools import chain, count
MAC = re.compile(r'^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$')
SURROGATE = re.compile('[\ud800-\udfff]')
SEEN_RESOLUTION = 3600  # Seconds; finer last-seen times would force a disk write per snapshot.
MAX_PAYLOAD = 1048576  # Bytes from MQTT or a webhook, characters from tests.
FRESH_MIN = 45  # A source is fresh for max(FRESH_MIN, 3 x its interval) seconds (protocol 3.5).
HOST_FIELDS = ('ip', 'hostname', 'label')
STORE_VERSION = 1  # Format of the stored client list and catalog; numbered apart from the protocol.


class Rejected(Exception):
    """A snapshot that breaks a rule of protocol section 2.6; the message is a fixed reason text."""


def normal_mac(value):
    """Upper-case colon MAC, or None; ASCII only, so 'ﬀ'.upper() == 'FF' cannot sneak in."""
    if not isinstance(value, str) or not value.isascii():
        return None
    mac = value.upper()
    return mac if MAC.fullmatch(mac) else None


def split_key(key):
    """A tracker key is a MAC, or MAC@source (perhaps with #n, see new_key) for another tracker of
    a MAC already tracked.

    One MAC can be tracked once per set of sources, for example once per home, so that each
    tracker can have its own associated zone."""
    mac, _, source = key.partition('@')
    return mac, source or None


def new_key(mac, sources, keys):
    """The key of a new tracker, given the keys in use: the MAC for the first tracker of a MAC,
    else MAC@source for the first of its sorted sources whose key is free, else MAC@source#2, #3
    and so on with the first of them.

    A key is the entity's unique ID and the device's identifier, so it never changes, even when
    the tracker is edited to other sources: MAC@source can belong to a tracker that no longer
    uses that source. Source names cannot contain '#', so a numbered key never looks like one."""
    if not any(split_key(key)[0] == mac for key in keys):
        return mac
    names = sorted(sources)
    candidates = chain((f'{mac}@{source}' for source in names), (f'{mac}@{names[0]}#{n}' for n in count(2)))
    return next(key for key in candidates if key not in keys)


def is_private_mac(mac):
    """Locally administered MACs are usually per-network or rotating private addresses."""
    return bool(int(mac[1], 16) & 2)


def parse_payload(payload):
    """Parse a UTF-8 or UTF-16/32 snapshot (json.detect_encoding, with or without a BOM); invalid bytes become U+FFFD.

    Decoding is strict apart from the replacement: unlike json.loads on bytes, encoded
    surrogates are not let through, and one broken lease comment cannot drop the snapshot.
    """
    if isinstance(payload, (bytes, bytearray)):
        encoding = json.detect_encoding(payload)
        payload = payload.decode('utf-8-sig' if encoding == 'utf-8' else encoding, errors='replace')
    return json.loads(payload, parse_int=_parse_int, parse_constant=_no_constant)


def _no_constant(name):
    """NaN, Infinity and -Infinity are not JSON (RFC 8259): the body is rejected as invalid."""
    raise ValueError(name)


def _parse_int(literal):
    """int(), but a literal over Python's digit limit becomes a float, not a ValueError.

    Unknown fields must be ignored (protocol 2.6), so a huge number in one must not reject the
    snapshot; a known integer field holding it fails its own type check instead."""
    try:
        return int(literal)
    except ValueError:
        return float(literal)


def _text(value):
    """Lone surrogates from JSON escapes cannot be stored by Home Assistant; replace them."""
    return SURROGATE.sub('�', value)


def _shown(value, blank_ok=True):
    """A display field: non-empty text, else None, which counts as left out (protocol 2.6)."""
    if not isinstance(value, str) or not value or (not blank_ok and not value.strip()):
        return None
    return _text(value)


def _objects(data, key):
    """The array under key, every element an object; left out means empty."""
    rows = data.get(key, [])
    if not isinstance(rows, list):
        raise Rejected(f'{key} is not an array')
    if not all(isinstance(row, dict) for row in rows):
        raise Rejected(f'an element of {key} is not an object')
    return rows


def parse_snapshot(data):
    """Validate a decoded snapshot as protocol section 2.6 says; raise Rejected with the reason.

    The result keeps only documented fields of the expected type, so nothing else reaches
    storage, with the defaults of `complete`, `enabled` and `running` filled in."""
    if not isinstance(data, dict):
        raise Rejected('not a JSON object')
    if type(data.get('version')) is not int or data['version'] != 1:
        raise Rejected('version is not 1')
    interval = data.get('interval')
    if type(interval) is not int or not 1 <= interval <= 300:
        raise Rejected('interval is not an integer from 1 to 300')
    if 'complete' in data and type(data['complete']) is not bool:
        raise Rejected('complete is not a boolean')
    if 'interfaces' in data and 'complete' not in data:
        raise Rejected('complete is required with interfaces')
    interfaces = {}
    for row in _objects(data, 'interfaces'):
        for field in ('id', 'ssid'):
            if not isinstance(row.get(field), str) or not row[field]:
                raise Rejected(f'an interface has no {field}')
        ident = _text(row['id'])  # Also a dict key in catalog: must be storable.
        if ident in interfaces:
            raise Rejected('an interface id is repeated')
        ap = {'id': ident, 'ssid': _text(row['ssid'])}
        for flag in ('enabled', 'running'):
            ap[flag] = row.get(flag, True)
            if type(ap[flag]) is not bool:
                raise Rejected(f'an interface has {flag} that is not a boolean')
        for field in ('name', 'bridge'):
            if _shown(row.get(field)) is not None:
                ap[field] = _shown(row[field])
        vlan = str(row['vlan']) if type(row.get('vlan')) is int else _shown(row.get('vlan'))
        if vlan is not None:
            ap['vlan'] = vlan
        interfaces[ident] = ap
    stations = []
    for row in _objects(data, 'stations'):
        mac = normal_mac(row.get('mac'))
        if mac is None:
            raise Rejected('a station has an invalid mac')
        interface = row.get('interface')
        if not isinstance(interface, str) or _text(interface) not in interfaces:
            raise Rejected('a station names an interface not in this snapshot')
        stations.append({'mac': mac, 'interface': _text(interface)})
    hosts = {}
    # Hosts are enrichment: a malformed list or record is dropped, never the snapshot.
    for row in (data['hosts'] if isinstance(data.get('hosts'), list) else ()):
        mac = normal_mac(row.get('mac')) if isinstance(row, dict) else None
        if mac is not None:  # A repeated MAC: the last record is used.
            values = {'ip': _shown(row.get('ip')), 'hostname': _shown(row.get('hostname'), False),
                      'label': _shown(row.get('label'), False)}
            hosts[mac] = {k: v for k, v in values.items() if v is not None}
    return {'interval': interval, 'complete': data.get('complete', True), 'publisher': _shown(data.get('publisher')),
            'interfaces': interfaces, 'stations': stations, 'hosts': hosts}


def device_label(row):
    """The owner's label is the router owner's name; the host name is client-chosen."""
    for value in (row.get('label'), row.get('hostname')):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ''


def _saved(row):
    """A row without its owners, for deciding whether a snapshot changed persistent state."""
    return row and {key: value for key, value in row.items() if not key.endswith('_source')}


class Engine:
    """Observations are source-local; SSIDs are filters, never global identities."""
    def __init__(self):
        self.inventory = {}
        self.absent = {}
        self.states = {}
        self.observations = {}
        self.catalog = {}
        self.seen = {}  # MAC -> wall-clock time of the last report, for inventory retention.
        self.dirty = False  # Persistent state (inventory, catalog, seen) changed since the last save.
        # The receiver's source names; a stored host value from any other source is cleared by a
        # record of any source that leaves the field out. None: every source is known.
        self.sources = None

    def snapshot(self, source, payload, now, retained=False, wall=None):
        """Apply one snapshot; None when it was accepted, else the reason it was rejected.

        A rejected snapshot changes nothing, and the reasons are fixed texts: never body bytes."""
        if retained:
            return 'retained message'
        if len(payload) > MAX_PAYLOAD:
            return 'snapshot over 1 MiB'
        try:
            data = parse_payload(payload)
        except RecursionError:
            return 'JSON nested too deeply'
        except ValueError:
            return 'not valid JSON'
        try:
            snap = parse_snapshot(data)
        except Rejected as err:
            return str(err)
        interfaces, stations, hosts = snap['interfaces'], snap['stations'], snap.pop('hosts')
        self.observations[source] = dict(snap, time=now)
        touched = [*hosts, *(row['mac'] for row in stations)]
        before = {mac: self.inventory.get(mac) for mac in touched}
        catalog = self.catalog.setdefault(source, {})
        # The catalog keeps APs that went missing: their SSIDs stay selectable in filters, and when
        # down APs are counted, they block absence.
        if any(catalog.get(key) != ap for key, ap in interfaces.items()):
            catalog.update(interfaces)
            self.dirty = True
        for mac, host in hosts.items():
            row = self.inventory[mac] = dict(self.inventory.get(mac, {}), mac=mac)
            for field in HOST_FIELDS:
                # A field replaces the stored value whichever source sent it; a field left out
                # clears only what this source sent (protocol 3.4), so a DHCP router and a
                # controller that knows only the owner's label do not erase each other.
                # The last sender owns the value even when it is equal, so a removed name clears.
                # A move between two configured owners alone is not saved (see _saved below):
                # two sources sending the same value would force a disk write per snapshot.
                if field in host:
                    owner = row.get(field + '_source')
                    if owner != source and row.get(field) == host[field] and self._clears(owner, source):
                        self.dirty = True  # An owner that is no longer configured is replaced on disk too.
                    row[field] = host[field]; row[field + '_source'] = source
                elif field in row and self._clears(row.get(field + '_source'), source):
                    del row[field]; row.pop(field + '_source', None)
            row.setdefault('source', source)  # The registering AP wins over the lease router.
        for row in stations:
            # In array order: the last station record of a MAC supplies its Wi-Fi attributes.
            mac = row['mac']; ap = interfaces[row['interface']]
            entry = dict(self.inventory.get(mac, {}), mac=mac, source=source,
                         ssid=ap['ssid'], interface=ap.get('name', ap['id']))
            for field in ('bridge', 'vlan'):
                entry.pop(field, None)
                if field in ap:
                    entry[field] = ap[field]
            self.inventory[mac] = entry
        if any(_saved(self.inventory.get(mac)) != _saved(row) for mac, row in before.items()):
            self.dirty = True
        if wall is not None:
            for mac in touched:
                if wall - self.seen.get(mac, float('-inf')) >= SEEN_RESOLUTION:
                    self.seen[mac] = wall
                    self.dirty = True
        return None

    def _clears(self, owner, source):
        return owner == source or (self.sources is not None and owner not in self.sources)

    def prune_inventory(self, keep, cutoff, now=None):
        """Forget clients not reported since cutoff; tracked MACs are always kept."""
        if now is not None:
            # A clock that ran ahead must not keep rows past retention once it is corrected.
            for mac, seen in self.seen.items():
                if seen > now:
                    self.seen[mac] = now
        stale = [mac for mac in self.inventory if mac not in keep and self.seen.get(mac, cutoff) < cutoff]
        for mac in stale:
            del self.inventory[mac]
            self.seen.pop(mac, None)
        self.dirty |= bool(stale)
        for mac in set(self.seen) - set(self.inventory):
            del self.seen[mac]
        return stale

    def fresh(self, source, now):
        """A source gives information only while its last accepted snapshot is this recent."""
        sample = self.observations.get(source)
        return sample is not None and now - sample['time'] <= max(FRESH_MIN, 3 * sample['interval'])

    def can_refresh_catalog(self, source, now):
        return self.fresh(source, now) and self.observations[source]['complete']

    def refresh_catalog(self, source, now, devices):
        """Accept a source's current complete topology without changing filters.

        devices tells which trackers use this source."""
        if not self.can_refresh_catalog(source, now):
            raise ValueError("A fresh complete source snapshot is required")
        self.catalog[source] = dict(self.observations[source]['interfaces'])
        self.dirty = True
        # Require a full absence interval after accepting a topology change, but only from the
        # trackers this source feeds: trackers on other sources keep their timers.
        for key, cfg in devices.items():
            if source in cfg['sources']:
                self.absent.pop(key, None)

    def ssid_choices(self, sources):
        return sorted({ap['ssid'] for source in sources for ap in self.catalog.get(source, {}).values()})

    def evaluate(self, devices, now, count_down=False):
        """By default an AP that is down or missing from the snapshot takes no part in judging
        absence. With count_down, such an AP blocks absence: its clients may still be there, so a
        tracker stays unavailable until the AP is back or the catalog is refreshed. A disabled AP
        never blocks absence, but it does not count as running either: with every matching AP
        disabled the tracker is unavailable. A station reported on a matching AP is presence
        whatever that AP's enabled and running flags say (protocol 3.2, Presence)."""
        result = {}
        for key, cfg in devices.items():
            mac = split_key(key)[0]
            selected_sources = cfg['sources']
            wanted = set(cfg['ssids'])  # Empty means any SSID on these sources.
            positive = False; complete = bool(selected_sources)
            any_running = False; slowest = 0
            for source in selected_sources:
                sample = self.observations.get(source)
                if sample is not None and sample['interfaces']:
                    # A client roaming between sources can be missing from both for up to two
                    # intervals; a source without interfaces cannot hide one (protocol 8, rule 6).
                    slowest = max(slowest, sample['interval'])
                if not self.fresh(source, now):
                    complete = False; continue
                interfaces = sample['interfaces']
                complete &= sample['complete']
                # Matching ignores the flags on purpose: they are expectations that can be stale or
                # misread, and dropping a station on a flagged AP would give a false not_home.
                matching = {ap_id: ap for ap_id, ap in interfaces.items() if not wanted or ap['ssid'] in wanted}
                any_running |= any(ap['enabled'] and (ap['running'] or count_down) for ap in matching.values())
                if count_down:
                    if any(ap['enabled'] and not ap['running'] for ap in matching.values()):
                        complete = False
                    for ap_id, ap in self.catalog.get(source, {}).items():
                        if ap['enabled'] and (not wanted or ap['ssid'] in wanted) and ap_id not in interfaces:
                            complete = False
                for row in sample['stations']:
                    if row['mac'] == mac and row['interface'] in matching:
                        positive = True
            complete &= any_running
            delay = max(cfg.get('away_delay', 600), 2 * slowest)
            if positive:
                state = 'home'; self.absent.pop(key, None)
            elif not complete:
                state = 'unavailable'; self.absent.pop(key, None)
            elif (self.states.get(key) == 'not_home' and key in self.absent
                  or now - self.absent.setdefault(key, now) >= delay):
                # Once reached, not_home holds until the delay restarts, even if the delay grows.
                state = 'not_home'
            else:
                state = 'home' if self.states.get(key) == 'home' else 'unknown'
            self.states[key] = state; result[key] = state
        return result
