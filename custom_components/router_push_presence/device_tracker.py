"""Connection trackers: home/not_home come from Wi-Fi registrations, zones from entity settings."""
from homeassistant.components.device_tracker import BaseScannerEntity, SourceType
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import DOMAIN, tracker_unique_id
from .core import is_private_mac, split_key

CONNECTED = {'home': True, 'not_home': False}


async def async_setup_entry(hass, entry, async_add_entities):
    c = entry.runtime_data

    def add(devices):
        trackers = [Tracker(c, key, cfg) for key, cfg in devices.items()]
        c.trackers.update((tracker.key, tracker) for tracker in trackers)
        async_add_entities(trackers)
    # Kept so that a device added in Configure gets its tracker without a reload.
    c.add_trackers = add
    add(c.devices)


class Tracker(CoordinatorEntity, BaseScannerEntity):
    """BaseScannerEntity, not ScannerEntity: HA 2026.10 forbids device info on the latter."""
    _attr_source_type = SourceType.ROUTER
    _attr_has_entity_name = True
    _attr_translation_key = 'presence'

    def __init__(self, c, key, cfg):
        super().__init__(c)
        self.key = key  # The MAC, or MAC@source[#n] for a further tracker of the same MAC (core.new_key).
        self.mac = split_key(key)[0]
        self.sources = cfg['sources']
        self.last_wifi = {}
        self._attr_unique_id = tracker_unique_id(c.entry.entry_id, key)
        # No MAC connection: HA 2026.10 does not merge devices across entries, and a MAC device
        # would make core enable other integrations' disabled scanner trackers for this client.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, key)},
            name=cfg['name'], manufacturer='Router Push Presence', model='Network device')

    def restart(self, sources):
        """Sources or SSIDs edited in place: start as a new tracker, without the old sources' Wi-Fi fields."""
        self.sources = sources
        self.last_wifi = {}

    @property
    def available(self):
        return self.coordinator.data.get(self.key, 'unavailable') != 'unavailable'

    @property
    def is_connected(self):
        """None is unknown: absence is not yet confirmed for the away delay."""
        return CONNECTED.get(self.coordinator.data.get(self.key))

    @property
    def extra_state_attributes(self):
        d = self.coordinator.engine.inventory.get(self.mac, {})
        # The row keeps the last registration on any router. Another tracker of the same MAC
        # may cover a different place, so this tracker remembers its own last Wi-Fi fields: a
        # person picks, among connected trackers, the one updated last.
        if d.get('source') in self.sources:
            self.last_wifi = d
        wifi = self.last_wifi
        optional = {'ip': d.get('ip'), 'host_name': d.get('hostname'), 'label': d.get('label'),
                    'ssid': wifi.get('ssid'), 'interface': wifi.get('interface'), 'source': wifi.get('source'),
                    'bridge': wifi.get('bridge'), 'vlan': wifi.get('vlan')}
        # An attribute without a value is left out rather than shown as None.
        return {'mac': self.mac, 'private_mac': is_private_mac(self.mac),
                **{k: v for k, v in optional.items() if v is not None}}
