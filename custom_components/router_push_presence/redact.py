"""Consistent pseudonyms for diagnostics: identities are hidden, relationships are kept."""
import re

REDACTED = '**REDACTED**'
# Loose on purpose: over-redacting a kept name is harmless, leaking a MAC is not.
# Separated runs of six or more groups (a DHCP client id is a type byte plus the MAC)
# and bare hex runs of twelve or more characters, whatever their neighbours are.
MAC_PATTERN = r'(?:[0-9A-Fa-f]{2}[:-]){5,}[0-9A-Fa-f]{2}|[0-9A-Fa-f]{12,}'
IPV4_PATTERN = r'(?:\d{1,3}\.){3}\d{1,3}'
MAC_ANY = re.compile(MAC_PATTERN)
IPV4_ANY = re.compile(IPV4_PATTERN)
SSID_KEYS = {'ssid', 'ssids'}
# Owner- or client-chosen labels and free texts of publishers: always hidden.
LABELS = {'name', 'comment', 'host_name', 'hostname', 'label', 'publisher'}
# An interface id, also named by a station's 'interface': a pseudonym keeps which client is where.
INTERFACE_KEYS = {'id', 'interface'}
# Shorter SSIDs are not searched for in free text, where they would mangle unrelated names.
# Under 'ssid' keys they are still replaced.
MIN_SSID = 3



def unique(key, taken):
    """Scrubbed values can coincide; suffix them with ~2, ~3 and so on instead of dropping an entry.

    Not #n: that ends a numbered tracker key (core.new_key). Source names hold neither."""
    candidate, n = key, 1
    while candidate in taken:
        n += 1
        candidate = f'{key}~{n}'
    taken.add(candidate)
    return candidate

class Redactor:
    def __init__(self):
        self.macs = {}
        self.ssids = {}
        self.ips = {}
        self.interfaces = {}
        self._pattern = None

    def learn_ssids(self, ssids):
        """Register SSIDs up front so kept names (e.g. 'cfg-Home') can be scrubbed too."""
        for value in sorted({x for x in ssids if isinstance(x, str) and x}):
            self.ssid(value)

    def learn_from(self, *structures):
        """Register every string found under an 'ssid'/'ssids' key, at any depth."""
        found = []

        def collect(data, under_ssid=False):
            if isinstance(data, str):
                if under_ssid:
                    found.append(data)
            elif isinstance(data, dict):
                for key, value in data.items():
                    if under_ssid:
                        collect(key, True)
                    collect(value, under_ssid or key in SSID_KEYS)
            elif isinstance(data, (list, tuple, set)):
                for item in data:
                    collect(item, under_ssid)
            elif under_ssid and data is not None and not isinstance(data, bool):
                found.append(str(data))
        for data in structures:
            collect(data)
        self.learn_ssids(found)

    def mac(self, value):
        raw = re.sub(r'[^0-9A-Fa-f]', '', value).upper()
        if len(raw) != 12:
            groups = re.split(r'[:-]', value)
            if len(groups) == 7 and groups[0] == '01':
                # DHCP client id: Ethernet type byte plus the MAC, which keeps its pseudonym.
                return '**:' + self.mac(':'.join(groups[1:]))
            return REDACTED  # Ambiguous hex run: which six groups are the MAC is unknown.
        key = ':'.join(raw[i:i + 2] for i in range(0, 12, 2))
        if key not in self.macs:
            n = len(self.macs) + 1
            # Fakes are locally administered; diagnostics reports the original private-MAC flag separately.
            self.macs[key] = '02:' + ':'.join(f'{(n >> s) & 0xFF:02X}' for s in (32, 24, 16, 8, 0))
        return self.macs[key]

    def ssid(self, value):
        if isinstance(value, (list, tuple, set)):
            return [self.ssid(item) for item in value]
        if isinstance(value, dict):
            return {self.ssid(k): self.ssid(v) for k, v in value.items()}
        if value is not None and not isinstance(value, (str, bool)):
            value = str(value)
        if not isinstance(value, str):
            return value
        if not value:
            return value
        if value not in self.ssids:
            self.ssids[value] = f'ssid_{len(self.ssids) + 1}'
            self._pattern = None
        return self.ssids[value]

    def ip(self, value):
        if not isinstance(value, str):
            return self.walk(value)
        return self.ips.setdefault(value, f'ip_{len(self.ips) + 1}') if value else value

    def interface(self, value):
        if not isinstance(value, str):
            return self.walk(value)
        return self.interfaces.setdefault(value, f'interface_{len(self.interfaces) + 1}') if value else value

    def _compiled(self):
        if self._pattern is None:
            names = sorted((s for s in self.ssids if len(s) >= MIN_SSID), key=len, reverse=True)
            # A lookahead finds overlapping SSIDs at every position, not only the leftmost one.
            # Case-insensitive: sources and topics usually repeat an SSID in lower case.
            self._pattern = (re.compile('(?=(' + '|'.join(map(re.escape, names)) + '))', re.I)
                             if names else None)
            self._folded = {}
            for name in names:
                self._folded.setdefault(name.casefold(), self.ssids[name])
        return self._pattern

    def text(self, value):
        """Overlapping MAC, IP and SSID matches merge into one span, so none splits another."""
        # MACs and IPs are found independently, so a MAC-like run cannot swallow half an IP.
        spans = [(m.start(), m.end(), self.mac(m.group())) for m in MAC_ANY.finditer(value)]
        spans += [(m.start(), m.end(), self.ip(m.group())) for m in IPV4_ANY.finditer(value)]
        pattern = self._compiled()
        if pattern:
            spans += [(m.start(), m.start() + len(m.group(1)),
                       self.ssids.get(m.group(1)) or self._folded.get(m.group(1).casefold(), REDACTED))
                      for m in pattern.finditer(value)]
        if not spans:
            return value
        merged = []
        # Longest first at each position; a match inside an earlier span adds nothing.
        for start, end, fake in sorted(spans, key=lambda span: (span[0], -span[1])):
            if merged and start < merged[-1][1]:
                last = merged[-1]
                if end > last[1]:
                    fakes = last[2] if fake in last[2] else last[2] + [fake]
                    merged[-1] = (last[0], end, fakes)
            else:
                merged.append((start, end, [fake]))
        out, pos = [], 0
        for start, end, fakes in merged:
            out += [value[pos:start], '+'.join(fakes)]
            pos = end
        return ''.join(out) + value[pos:]

    def walk(self, data):
        if isinstance(data, str):
            return self.text(data)
        if isinstance(data, (list, tuple, set)):
            return [self.walk(item) for item in data]
        if not isinstance(data, dict):
            return data
        result, taken = {}, set()
        for key, value in data.items():
            # Two keys can redact to the same text (two serials, two MACs of one pseudonym): keep both.
            new_key = unique(self.text(key), taken) if isinstance(key, str) else key
            if key in LABELS:
                result[new_key] = REDACTED if value not in ('', None) else value
            elif key == 'webhooks' and isinstance(value, dict):
                # Webhook ids are the secret that authorises a source, so they are always hidden;
                # source names are kept, with MACs, IPs and SSIDs scrubbed.
                result[new_key] = {self.text(name): REDACTED for name in value}
            elif key in SSID_KEYS:
                result[new_key] = self.ssid(value)
            elif key == 'ip':
                result[new_key] = self.ip(value)
            elif key in INTERFACE_KEYS:
                result[new_key] = self.interface(value)
            else:
                result[new_key] = self.walk(value)
        return result
