"""Config entry diagnostics: why each tracked device is in its current state."""
import time

from homeassistant.helpers.storage import Store

from . import storage_key
from .core import STORE_VERSION, is_private_mac, split_key
from .redact import REDACTED, Redactor, unique as _unique



class _Names:
    """One shown name per source and per tracker key, shared by every part of one download."""

    def __init__(self, r, sources):
        self.r = r
        self.sources, self.keys, self.taken_sources, self.taken_keys = {}, {}, set(), set()
        for source in sources:
            self.source(source)  # Configured sources first: which one gets ~2 does not depend on traffic.

    def source(self, source):
        if source not in self.sources:
            self.sources[source] = _unique(self.r.text(source), self.taken_sources)
        return self.sources[source]

    def key(self, key):
        """The MAC's pseudonym and the source's shown name; a numbered key keeps its own #n."""
        if key not in self.keys:
            mac, source = split_key(key)
            source, mark, n = (source or '').partition('#')
            # Scrubbed too: core.new_key writes only digits there, but a hand-edited key can hold anything.
            shown = self.r.mac(mac) + (f'@{self.source(source)}{self.r.text(mark + n)}' if source else '')
            # Distinct sources and MACs already give distinct keys; only a malformed key can still coincide.
            self.keys[key] = _unique(shown, self.taken_keys)
        return self.keys[key]


def _interfaces(redactor, interfaces):
    """Interface ids become pseudonyms (the same under a station's `interface`); names are hidden."""
    return redactor.walk(list(interfaces.values()))


async def async_get_config_entry_diagnostics(hass, entry):
    r = Redactor()
    coordinator = getattr(entry, 'runtime_data', None)
    if coordinator is None:
        # Not loaded (unloaded, failed or disabled): only the configuration is exported, but
        # SSIDs are learned from the saved catalog too, since source names may contain them.
        saved = await Store(hass, STORE_VERSION, storage_key(entry.entry_id)).async_load() or {}
        r.learn_from(saved.get('catalog', {}), saved.get('inventory', {}), dict(entry.data), dict(entry.options))
        return {'entry': _entry(r, entry, _Names(r, entry.data.get('sources', []))), 'loaded': False}
    engine = coordinator.engine
    now = time.monotonic()
    devices = coordinator.devices  # As applied: the states and timers below belong to these, not to the saved options.
    # Learn every SSID before walking anything, so free text is scrubbed wherever it appears.
    r.learn_from([sample['interfaces'] for sample in engine.observations.values()],
                 [sample['stations'] for sample in engine.observations.values()],
                 engine.catalog, engine.inventory, dict(entry.data), dict(entry.options))
    # One name per source, shared by observations, rejections, catalog, devices and the entry.
    names = _Names(r, entry.data.get('sources', []))
    inventory = {}
    for mac, row in engine.inventory.items():
        shown = inventory[r.mac(mac)] = r.walk(row)
        if shown.get('interface'):
            shown['interface'] = REDACTED  # The displayed interface name, which can be owner text.
        for field, value in row.items():
            if (field == 'source' or field.endswith('_source')) and isinstance(value, str):
                shown[field] = names.source(value)
    return {
        'entry': _entry(r, entry, names),
        'loaded': True,
        'devices': {
            names.key(key): {
                'state': (coordinator.data or {}).get(key),
                'private_mac': is_private_mac(split_key(key)[0]),
                'absent_for_seconds': round(now - engine.absent[key], 1) if key in engine.absent else None,
            }
            for key in devices
        },
        'observations': {
            names.source(source): {
                'age_seconds': round(now - sample['time'], 1),
                'interval': sample['interval'],
                'fresh': engine.fresh(source, now),
                'publisher': REDACTED if sample['publisher'] else None,
                'complete': sample['complete'],
                'interfaces': _interfaces(r, sample['interfaces']),
                'stations': r.walk(sample['stations']),
            }
            for source, sample in engine.observations.items()
        },
        # Reasons are fixed texts of the engine, never snapshot bytes.
        'rejections': {
            names.source(source): {'reason': record['reason'], 'count': record['count'],
                                   'age_seconds': round(time.time() - record['time'], 1)}
            for source, record in coordinator.rejections.items()
        },
        'catalog': {names.source(source): _interfaces(r, aps) for source, aps in engine.catalog.items()},
        # Inventory covers clients reported as hosts or stations in the last 30 days, not only tracked devices.
        'inventory': inventory,
        'inventory_age_days': {
            r.mac(mac): round((time.time() - seen) / 86400, 1) for mac, seen in engine.seen.items()
        },
    }


def _entry(r, entry, names):
    # entry.data['webhooks'] holds the secret webhook ids; Redactor.walk hides them by that key.
    data, options = r.walk(dict(entry.data)), r.walk(dict(entry.options))
    # Walking scrubs each source name and tracker key on its own, so two that scrub alike would
    # merge into one dict key: these take the download's shared names instead.
    if 'sources' in entry.data:
        data['sources'] = [names.source(source) for source in entry.data['sources']]
    if 'webhooks' in entry.data:
        data['webhooks'] = {names.source(source): REDACTED for source in entry.data['webhooks']}
    if 'devices' in entry.options:
        options['devices'] = {}
        for key, cfg in entry.options['devices'].items():
            shown = options['devices'][names.key(key)] = r.walk(cfg)
            if 'sources' in cfg:
                shown['sources'] = [names.source(source) for source in cfg['sources']]
    return {'version': entry.version, 'data': data, 'options': options}
