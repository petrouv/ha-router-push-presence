"""Integration tests against a real Home Assistant core with mocked MQTT; webhook tests post through the real webhook component."""
import asyncio
import json
import logging
import time
from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er, storage
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.aiohttp import MockRequest
from homeassistant.util.file import WriteError
from pytest_homeassistant.common import MockConfigEntry, async_fire_mqtt_message, async_fire_time_changed

from custom_components.router_push_presence import DOMAIN, async_remove_config_entry_device, async_setup_entry
from homeassistant.helpers.json import json_bytes
from custom_components.router_push_presence.diagnostics import async_get_config_entry_diagnostics

A = 'A8:00:00:00:00:01'
B = 'DA:00:00:00:00:02'
C = '3A:00:00:00:00:03'
TOPIC = 'test/sources/office'


def device(name):
    return {'name': name, 'away_delay': 600, 'sources': ['office'], 'ssids': []}


def payload(present=(), encoding='utf-8'):
    data = {'version': 1, 'interval': 10, 'publisher': 'routeros-wifi 0.1', 'complete': True,
            'interfaces': [{'id': 'ap1', 'name': 'wifi1', 'ssid': 'Дом'}],
            'stations': [{'mac': mac, 'interface': 'ap1'} for mac in present],
            'hosts': [{'mac': A, 'ip': '192.168.88.10', 'hostname': 'android-a', 'label': 'Телефон Ани'},
                      {'mac': C, 'ip': '192.168.88.11', 'hostname': 'pixel'}]}
    return json.dumps(data, ensure_ascii=False).encode(encoding)


async def setup(hass, mqtt_mock, devices=None, sources=('office',), webhooks=None):
    entry = MockConfigEntry(domain=DOMAIN, title='Router Push Presence', unique_id='test',
                            data={'base_topic': 'test', 'sources': list(sources), 'webhooks': webhooks or {}},
                            options={'devices': devices if devices is not None else {A: device('Phone A'), B: device('Phone B')}})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def tracker_id(hass, entry, mac):
    return er.async_get(hass).async_get_entity_id('device_tracker', DOMAIN, entry.entry_id + '_' + mac.replace(':', ''))


async def test_scanner_states_and_attributes(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    entity_id = tracker_id(hass, entry, A)
    assert hass.states.get(entity_id).state == 'unavailable'  # no observation yet
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state.state == 'home'
    assert state.attributes['source_type'] == 'router'
    assert state.attributes['private_mac'] is False
    assert state.attributes['label'] == 'Телефон Ани'
    assert state.attributes['host_name'] == 'android-a'
    assert state.attributes['ip'] == '192.168.88.10'
    assert state.attributes['ssid'] == 'Дом'
    assert state.attributes['interface'] == 'wifi1'
    assert state.attributes['source'] == 'office'
    assert 'bridge' not in state.attributes and 'vlan' not in state.attributes  # the interface has none
    other = hass.states.get(tracker_id(hass, entry, B))
    assert other.state == 'unknown'  # complete negative, away delay not elapsed
    assert other.attributes['private_mac'] is True
    assert other.attributes['mac'] == B
    # Never reported: only mac and private_mac, no attribute with a None value.
    assert not {'ip', 'host_name', 'label', 'ssid', 'interface', 'source', 'bridge', 'vlan'} & set(other.attributes)
    reg = er.async_get(hass).async_get(entity_id)
    assert reg.capabilities and reg.capabilities.get('tracking_type') == 'connection'


async def test_attributes_without_value_are_absent(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    entity_id = tracker_id(hass, entry, A)
    data = json.loads(payload(present=[A]))
    data['interfaces'][0].update(bridge='bridge1', vlan=20)
    data['hosts'][0] = {'mac': A, 'ip': '192.168.88.10'}
    async_fire_mqtt_message(hass, TOPIC, json.dumps(data))
    await hass.async_block_till_done()
    attributes = hass.states.get(entity_id).attributes
    assert attributes['bridge'] == 'bridge1' and attributes['vlan'] == '20'
    assert 'host_name' not in attributes and 'label' not in attributes
    # The interface loses its bridge and VLAN: the attributes go away instead of turning None.
    del data['interfaces'][0]['bridge'], data['interfaces'][0]['vlan']
    async_fire_mqtt_message(hass, TOPIC, json.dumps(data))
    await hass.async_block_till_done()
    attributes = hass.states.get(entity_id).attributes
    assert 'bridge' not in attributes and 'vlan' not in attributes
    assert attributes['ip'] == '192.168.88.10' and attributes['ssid'] == 'Дом'


async def test_invalid_utf8_payload_is_not_dropped(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]).replace('Ани'.encode(), 'Ани'.encode('cp1251')))
    await hass.async_block_till_done()
    state = hass.states.get(tracker_id(hass, entry, A))
    assert state.state == 'home'
    assert state.attributes['label'] == 'Телефон \ufffd\ufffd\ufffd'


async def test_tracker_name_follows_server_language(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    entity_id = tracker_id(hass, entry, A)
    assert entity_id == 'device_tracker.phone_a_presence'
    assert hass.states.get(entity_id).attributes['friendly_name'] == 'Phone A Presence'
    hass.config.language = 'ru'
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # An existing entity keeps its registry entity ID; only the shown name is translated.
    assert tracker_id(hass, entry, A) == entity_id
    assert hass.states.get(entity_id).attributes['friendly_name'] == 'Phone A Присутствие'


async def test_device_without_mac_connection(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    own = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, B), entry.entry_id)
    assert own.name == 'Phone B' and not own.connections
    assert er.async_get(hass).async_get(tracker_id(hass, entry, B)).device_id == own.id


async def test_stale_devices_and_buttons_removed_on_reload(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, sources=('office', 'cap'))
    ents, devs = er.async_get(hass), dr.async_get(hass)
    b_entity = tracker_id(hass, entry, B)
    b_device = devs.async_get_device_by_identifier((DOMAIN, B), entry.entry_id)
    cap_button = ents.async_get_entity_id('button', DOMAIN, f'{entry.entry_id}_refresh_catalog_cap')
    assert b_entity and b_device and cap_button
    hass.config_entries.async_update_entry(entry, data={'base_topic': 'test', 'sources': ['office']},
                                           options={'devices': {A: device('Phone A')}})
    await hass.async_block_till_done()
    assert ents.async_get(b_entity) is None
    assert devs.async_get(b_device.id) is None
    assert ents.async_get(cap_button) is None
    assert tracker_id(hass, entry, A) is not None
    assert ents.async_get_entity_id('button', DOMAIN, f'{entry.entry_id}_refresh_catalog_office') is not None


async def test_other_integration_device_untouched(hass, mqtt_mock):
    other = MockConfigEntry(domain='other_integration')
    other.add_to_hass(hass)
    devs = dr.async_get(hass)
    foreign = devs.async_get_or_create(config_entry_id=other.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, dr.format_mac(B))})
    entry = await setup(hass, mqtt_mock)
    hass.config_entries.async_update_entry(entry, options={'devices': {A: device('Phone A')}})
    await hass.async_block_till_done()
    assert devs.async_get(foreign.id) is not None
    assert devs.async_get_device_by_identifier((DOMAIN, B), entry.entry_id) is None


async def test_delete_device_from_ui_stops_tracking(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    devs = dr.async_get(hass)
    target = devs.async_get_device_by_identifier((DOMAIN, B), entry.entry_id)
    assert await async_remove_config_entry_device(hass, entry, target)
    if devs.async_get(target.id):  # mirrors config/device_registry: the entry may have removed it already
        devs.async_remove_device(target.id)
    await hass.async_block_till_done()
    assert set(entry.options['devices']) == {A}
    assert devs.async_get(target.id) is None
    assert tracker_id(hass, entry, B) is None
    assert hass.states.get(tracker_id(hass, entry, A)) is not None


async def test_delete_unconfigured_device_allowed(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    ghost = dr.DeviceEntry(config_entry_id=entry.entry_id, identifiers={(DOMAIN, '00:00:00:00:00:09')})
    assert await async_remove_config_entry_device(hass, entry, ghost)
    assert set(entry.options['devices']) == {A, B}


async def test_diagnostics_redacted(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, ensure_ascii=False)
    for secret in (A, B, C, 'Phone A', 'Телефон Ани', 'android-a', 'pixel', '192.168.88.10', 'Дом', 'wifi1', 'routeros'):
        assert secret not in text, secret
    observation = diag['observations']['office']
    assert observation['complete'] is True and observation['interval'] == 10 and observation['fresh'] is True
    assert observation['publisher'] == '**REDACTED**'
    assert observation['interfaces'][0]['name'] == '**REDACTED**'
    # One pseudonym for the interface id, in the observation, under the station and in the catalog.
    assert observation['interfaces'][0]['id'] == observation['stations'][0]['interface'] == diag['catalog']['office'][0]['id']
    states = sorted(d['state'] for d in diag['devices'].values())
    assert states == ['home', 'unknown']
    fake_a = observation['stations'][0]['mac']
    assert diag['devices'][fake_a]['state'] == 'home' and fake_a in diag['inventory']
    assert diag['inventory'][fake_a]['interface'] == '**REDACTED**' and diag['rejections'] == {}


async def test_diagnostics_redact_source_names(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, sources=('192.168.88.1',))
    async_fire_mqtt_message(hass, 'test/sources/192.168.88.1', payload(present=[A]))
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert '192.168.88.1' not in json.dumps(diag)
    assert list(diag['observations']) == list(diag['catalog']) == diag['entry']['data']['sources']


async def test_unusual_payload_values_stay_storable(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    data = json.loads(payload(present=[A]))
    data['hosts'][0].update(hostname='x\ud800', extra=[[[[1]]]], big=2 ** 70)
    data['interfaces'][0]['nested'] = {'a': [{'b': 1}]}
    async_fire_mqtt_message(hass, TOPIC, json.dumps(data).encode())
    await hass.async_block_till_done()
    engine = entry.runtime_data.engine
    assert engine.inventory[A]['label'] == 'Телефон Ани'
    json_bytes({'inventory': engine.inventory, 'catalog': engine.catalog})


async def test_diagnostics_keep_sources_with_equal_scrubbed_names(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, sources=('aabbccddee01', 'AA-BB-CC-DD-EE-01'))
    for source in entry.data['sources']:
        async_fire_mqtt_message(hass, 'test/sources/' + source, payload(present=[A]))
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert len(diag['observations']) == 2 and list(diag['observations']) == list(diag['catalog'])
    assert 'aabbccddee01' not in json.dumps(diag)


# Routers named after a serial number: a hex run that is not one MAC is hidden whole, so both
# names scrub to the same text, and so would the keys of trackers on them.
SERIAL_ONE, SERIAL_TWO, HIDDEN = 'sn-1810020001234', 'sn-1810020005678', 'sn-**REDACTED**'


async def test_diagnostics_keep_devices_with_equal_scrubbed_keys(hass, mqtt_mock):
    # A@two was moved to garage after it was made, so a later tracker on two got A@two#2 (core.new_key).
    # That key comes first: it must still show the second serial's name (HIDDEN~2) with its own #2.
    keys = {f'{A}@{SERIAL_TWO}#2': SERIAL_TWO, A: 'office', f'{A}@{SERIAL_ONE}': SERIAL_ONE, f'{A}@{SERIAL_TWO}': 'garage'}
    entry = await setup(hass, mqtt_mock, sources=('office', SERIAL_ONE, SERIAL_TWO, 'garage'),
                        devices={key: dict(device('Phone A'), sources=[source]) for key, source in keys.items()})
    async_fire_mqtt_message(hass, f'test/sources/{SERIAL_TWO}', payload(present=[A]))
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert SERIAL_ONE not in json.dumps(diag) and SERIAL_TWO not in json.dumps(diag)
    fake = diag['observations'][f'{HIDDEN}~2']['stations'][0]['mac']
    # The second serial is HIDDEN~2 wherever it appears; #2 stays the tracker key's own number.
    shown = {f'{fake}@{HIDDEN}~2#2': f'{HIDDEN}~2', fake: 'office', f'{fake}@{HIDDEN}': HIDDEN, f'{fake}@{HIDDEN}~2': 'garage'}
    assert diag['entry']['data']['sources'] == ['office', HIDDEN, f'{HIDDEN}~2', 'garage']
    assert {key: cfg['sources'] for key, cfg in diag['entry']['options']['devices'].items()} == {k: [s] for k, s in shown.items()}
    # Only the tracker on the second serial sees A, so its state shows which key it got.
    assert {key: d['state'] for key, d in diag['devices'].items()} == {
        key: 'home' if source == f'{HIDDEN}~2' else 'unavailable' for key, source in shown.items()}
    assert diag['inventory'][fake]['source'] == f'{HIDDEN}~2'


async def test_diagnostics_keep_webhooks_with_equal_scrubbed_names(hass, mqtt_mock):
    # The first tracker of A (key A) was removed, so both left are keyed by a source.
    entry = await setup(hass, mqtt_mock, sources=(SERIAL_ONE, SERIAL_TWO), webhooks={SERIAL_ONE: 'hook-one', SERIAL_TWO: 'hook-two'},
                        devices={f'{A}@{s}': dict(device('Phone A'), sources=[s]) for s in (SERIAL_ONE, SERIAL_TWO)})
    loaded = (await async_get_config_entry_diagnostics(hass, entry))['entry']
    assert await hass.config_entries.async_unload(entry.entry_id)
    unloaded = (await async_get_config_entry_diagnostics(hass, entry))['entry']
    for part in (loaded, unloaded):
        assert part['data']['sources'] == list(part['data']['webhooks']) == [HIDDEN, f'{HIDDEN}~2']
        assert [cfg['sources'] for cfg in part['options']['devices'].values()] == [[HIDDEN], [f'{HIDDEN}~2']]
        assert [key.partition('@')[2] for key in part['options']['devices']] == [HIDDEN, f'{HIDDEN}~2']
    assert 'hook-one' not in json.dumps([loaded, unloaded])


async def test_diagnostics_keep_devices_with_hand_edited_keys(hass, mqtt_mock):
    # A key edited by hand in lower case is another tracker here, but the same MAC to the redactor.
    entry = await setup(hass, mqtt_mock, devices={A: device('Phone A'), A.lower(): device('Phone a')})
    diag = await async_get_config_entry_diagnostics(hass, entry)
    fake = next(iter(diag['devices']))
    assert list(diag['devices']) == list(diag['entry']['options']['devices']) == [fake, f'{fake}~2']


async def test_diagnostics_scrub_the_number_of_hand_edited_keys(hass, mqtt_mock):
    # core.new_key writes only digits after '#', but a key edited by hand can hold a MAC there.
    entry = await setup(hass, mqtt_mock, devices={A: device('Phone A'), f'{A}@office#{C}': device('Phone a')})
    assert C not in json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    # The unloaded download is the one a user gets when such an entry fails to start.
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert C not in json.dumps(await async_get_config_entry_diagnostics(hass, entry))


async def test_diagnostics_of_unloaded_entry(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    assert await hass.config_entries.async_unload(entry.entry_id)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag['loaded'] is False and set(diag['entry']['options']['devices']) == {'02:00:00:00:00:01', '02:00:00:00:00:02'}
    assert 'Phone A' not in json.dumps(diag)


async def test_reload_flushes_pending_save(hass, mqtt_mock, hass_storage):
    entry = await setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    key = f'{DOMAIN}.{entry.entry_id}'
    assert key not in hass_storage  # Delayed by SAVE_DELAY.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert A in hass_storage[key]['data']['inventory'] and A in hass_storage[key]['data']['seen']
    assert entry.runtime_data.engine.inventory[A]['label'] == 'Телефон Ани'


async def test_message_during_unload_save_cannot_rearm_old_store(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    store = entry.runtime_data.store
    original = store._async_write_data

    async def write_with_late_message(*args):
        # A snapshot arriving while the final save is being written to disk.
        async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
        await hass.async_block_till_done()
        await original(*args)
    store._async_write_data = write_with_late_message
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert store._delay_handle is None and store._data is None  # No delayed write left behind.


async def test_diagnostics_of_unloaded_entry_learn_saved_ssids(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, sources=('Дом-ap',))
    async_fire_mqtt_message(hass, 'test/sources/Дом-ap', payload(present=[A]))
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag['loaded'] is False and 'Дом' not in json.dumps(diag, ensure_ascii=False)


async def test_failed_platform_setup_leaves_no_runtime_data(hass, mqtt_mock):
    entry = MockConfigEntry(domain=DOMAIN, data={'base_topic': 'test', 'sources': ['office']}, options={'devices': {}})
    entry.add_to_hass(hass)
    with patch.object(hass.config_entries, 'async_forward_entry_setups', side_effect=RuntimeError):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR and not hasattr(entry, 'runtime_data')


async def test_saved_while_routers_keep_publishing(hass, mqtt_mock, hass_storage):
    entry = await setup(hass, mqtt_mock)
    key = f'{DOMAIN}.{entry.entry_id}'
    start = dt_util.utcnow()
    for second in range(0, 60, 10):  # A publisher every 10 s, shorter than SAVE_DELAY.
        async_fire_time_changed(hass, start + timedelta(seconds=second))
        async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
        await hass.async_block_till_done()
    assert A in hass_storage[key]['data']['inventory']
    store = entry.runtime_data.store
    assert store._delay_handle is None  # Unchanged snapshots schedule no further writes.


async def test_failed_write_is_retried(hass, mqtt_mock, hass_storage):
    entry = await setup(hass, mqtt_mock)
    coordinator = entry.runtime_data
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    with patch('homeassistant.helpers.storage.Store._async_write_data', side_effect=WriteError('disk full')):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
        await hass.async_block_till_done()
    assert f'{DOMAIN}.{entry.entry_id}' not in hass_storage
    assert coordinator.engine.dirty and coordinator.save_pending  # Rescheduled, not forgotten.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await hass.async_block_till_done()
    assert A in hass_storage[f'{DOMAIN}.{entry.entry_id}']['data']['inventory']


async def test_remove_after_failed_unload_does_not_recreate_storage(hass, mqtt_mock, hass_storage):
    entry = await setup(hass, mqtt_mock)
    key = f'{DOMAIN}.{entry.entry_id}'
    with patch.object(hass.config_entries, 'async_unload_platforms', return_value=False):
        await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_remove_entry_deletes_storage(hass, mqtt_mock, hass_storage):
    entry = await setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    key = f'{DOMAIN}.{entry.entry_id}'
    assert key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_manual_mac_must_be_ascii(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, devices={})
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'add'})
    result = await hass.config_entries.options.async_configure(flow['flow_id'], {'device': 'aa:bb:cc:dd:ee:\ufb00'})
    assert result['errors'] == {'device': 'invalid_mac'}
    result = await hass.config_entries.options.async_configure(flow['flow_id'], {'device': ' aa:bb:cc:dd:ee:ff '})
    assert result['step_id'] == 'device'


async def test_failed_setup_leaves_no_runtime_data(hass, mqtt_mock):
    entry = MockConfigEntry(domain=DOMAIN, data={'base_topic': 'test', 'sources': ['office']}, options={'devices': {}})
    entry.add_to_hass(hass)
    with patch('custom_components.router_push_presence.async_track_time_interval', side_effect=RuntimeError):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert not hasattr(entry, 'runtime_data')
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))  # Subscription was released.
    await hass.async_block_till_done()


async def test_inventory_retention_on_start(hass, mqtt_mock, hass_storage):
    old = time.time() - 31 * 86400
    stale = '02:00:00:00:00:07'
    hass_storage[f'{DOMAIN}.test-entry'] = {'version': 1, 'key': f'{DOMAIN}.test-entry', 'data': {
        'inventory': {A: {'mac': A}, stale: {'mac': stale}}, 'catalog': {}, 'seen': {A: old, stale: old}}}
    entry = MockConfigEntry(domain=DOMAIN, entry_id='test-entry', data={'base_topic': 'test', 'sources': ['office']},
                            options={'devices': {A: device('Phone A')}})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    engine = entry.runtime_data.engine
    assert set(engine.inventory) == {A}  # Tracked devices are kept however old.


async def test_associated_zone_entity_option(hass, mqtt_mock):
    assert await async_setup_component(hass, 'zone', {'zone': [{'name': 'Cabin', 'latitude': 10.0, 'longitude': 10.0}]})
    entry = await setup(hass, mqtt_mock)
    entity_id = tracker_id(hass, entry, A)
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'home'
    er.async_get(hass).async_update_entity_options(entity_id, 'device_tracker', {'associated_zone': 'zone.cabin'})
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'Cabin'


async def test_add_picker_labels(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, devices={})
    async_fire_mqtt_message(hass, TOPIC, payload())
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'add'})
    labels = {o['value']: o['label'] for o in flow['data_schema'].schema['device'].config['options']}
    assert labels[A] == f'Телефон Ани — {A} (192.168.88.10)'
    assert labels[C] == f'pixel — {C} (192.168.88.11) · private MAC'
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'device': A})
    defaults = {k.schema: k.default() for k in flow['data_schema'].schema if callable(getattr(k, 'default', None))}
    assert defaults['name'] == 'Телефон Ани'


PUSH = 'test/sources/push'


def second_home_devices():
    return {A: device('Phone A'),
            f'{A}@push': {'name': 'Phone A Push', 'away_delay': 600, 'sources': ['push'], 'ssids': []}}


async def test_same_mac_tracked_per_source_with_own_zone_and_person(hass, mqtt_mock):
    assert await async_setup_component(hass, 'zone', {'zone': [{'name': 'Second home', 'latitude': 10.0, 'longitude': 10.0}]})
    entry = await setup(hass, mqtt_mock, devices=second_home_devices(), sources=('office', 'push'))
    first, second = tracker_id(hass, entry, A), tracker_id(hass, entry, f'{A}@push')
    assert first and second and first != second
    devs = dr.async_get(hass)
    assert devs.async_get_device_by_identifier((DOMAIN, A), entry.entry_id).name == 'Phone A'
    assert devs.async_get_device_by_identifier((DOMAIN, f'{A}@push'), entry.entry_id).name == 'Phone A Push'
    er.async_get(hass).async_update_entity_options(second, 'device_tracker', {'associated_zone': 'zone.second_home'})
    assert await async_setup_component(hass, 'person', {'person': [{'id': 'p', 'name': 'P', 'device_trackers': [first, second]}]})
    async_fire_mqtt_message(hass, TOPIC, payload())
    async_fire_mqtt_message(hass, PUSH, payload(present=[A]))
    await hass.async_block_till_done()
    assert hass.states.get(first).state == 'unknown'
    assert hass.states.get(second).state == 'Second home'
    assert hass.states.get(second).attributes['mac'] == A
    assert hass.states.get('person.p').state == 'Second home'
    # The phone moves to the first home: each tracker answers for its own place only.
    async_fire_mqtt_message(hass, PUSH, payload())
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    assert hass.states.get(first).state == 'home'
    assert hass.states.get(second).state == 'Second home'  # still within its away delay
    assert hass.states.get(second).attributes['ssid'] == 'Дом'  # its own last Wi-Fi fields are kept
    assert hass.states.get('person.p').state == 'home'  # the tracker that changed last wins


async def test_options_flow_adds_second_tracker_for_tracked_mac(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, devices={A: device('Phone A')}, sources=('office', 'push'))

    async def add(sources):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'add'})
        flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'device': A})
        assert flow['step_id'] == 'device'
        return await hass.config_entries.options.async_configure(
            flow['flow_id'], {'name': 'Phone A Push', 'away_delay': 600, 'sources': sources, 'all_ssids': True, 'ssids': []})

    result = await add(['office'])
    assert result['errors'] == {'sources': 'source_overlap'}
    result = await add(['push'])
    assert result['type'] == 'create_entry'
    await hass.async_block_till_done()
    assert set(entry.options['devices']) == {A, f'{A}@push'}
    assert entry.options['devices'][f'{A}@push']['sources'] == ['push']
    assert tracker_id(hass, entry, f'{A}@push') is not None
    # Every source of the MAC is used now: it cannot be added again.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'add'})
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'device': A})
    assert flow['errors'] == {'device': 'already_tracked'}


async def test_removing_second_tracker_keeps_the_first(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, devices=second_home_devices(), sources=('office', 'push'))
    device_entry = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, f'{A}@push'), entry.entry_id)
    await async_remove_config_entry_device(hass, entry, device_entry)
    await hass.async_block_till_done()
    assert set(entry.options['devices']) == {A}
    assert tracker_id(hass, entry, f'{A}@push') is None
    assert tracker_id(hass, entry, A) is not None


HOOK = 'a1b2c3d4e5f60718293a4b5c6d7e8f90'


async def test_webhook_source_feeds_engine_and_skips_mqtt(hass, mqtt_mock, hass_client_no_auth):
    entry = await setup(hass, mqtt_mock, devices={A: {'name': 'Phone A', 'away_delay': 600, 'sources': ['push'], 'ssids': []}},
                        sources=('office', 'push'), webhooks={'push': HOOK})
    entity_id = tracker_id(hass, entry, A)
    topics = [call.args[0] for call in mqtt_mock.async_subscribe.call_args_list]
    assert 'test/sources/office' in topics and PUSH not in topics  # a webhook source has no MQTT subscription
    client = await hass_client_no_auth()
    response = await client.post(f'/api/webhook/{HOOK}', data=payload(present=[A]))
    assert response.status == 200
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'home'
    assert hass.states.get(entity_id).attributes['source'] == 'push'
    # Nothing listens to MQTT for a webhook source: an incomplete snapshot would make the tracker
    # unavailable if it were taken. (The topics assertion above checks the subscriptions directly.)
    async_fire_mqtt_message(hass, PUSH, payload().replace(b'"complete": true', b'"complete": false'))
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'home'


async def test_webhook_rejects_bad_requests(hass, mqtt_mock, hass_client_no_auth):
    entry = await setup(hass, mqtt_mock, devices={A: {'name': 'Phone A', 'away_delay': 600, 'sources': ['push'], 'ssids': []}},
                        sources=('push',), webhooks={'push': HOOK})
    entity_id = tracker_id(hass, entry, A)
    client = await hass_client_no_auth()
    response = await client.post(f'/api/webhook/{HOOK}', data=b'not json')
    assert response.status == 400 and await response.text() == 'not valid JSON\n'
    response = await client.post(f'/api/webhook/{HOOK}', data=b'{"version": 1}')
    assert response.status == 400 and await response.text() == 'interval is not an integer from 1 to 300\n'
    assert (await client.post(f'/api/webhook/{HOOK}', data=b'x' * (1048576 + 1))).status == 413
    rejections = entry.runtime_data.rejections
    assert rejections['push']['reason'] == 'snapshot over 1 MiB' and rejections['push']['count'] == 3
    assert (await client.get(f'/api/webhook/{HOOK}')).status == 405
    async def oversized():  # chunked, so no length is declared: the limit is counted while reading
        for _ in range(16):
            yield b' ' * 65536
        yield b'{}'
    assert (await client.post(f'/api/webhook/{HOOK}', data=oversized())).status == 413
    assert rejections['push']['reason'] == 'snapshot over 1 MiB' and rejections['push']['count'] == 4
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'unavailable'  # nothing was accepted


async def test_webhook_accepts_chunked_body(hass, mqtt_mock, hass_client_no_auth):
    # OpenWrt's uclient-fetch sends every POST body chunked and without Content-Length.
    entry = await setup(hass, mqtt_mock, devices={A: {'name': 'Phone A', 'away_delay': 600, 'sources': ['push'], 'ssids': []}},
                        sources=('push',), webhooks={'push': HOOK})
    client = await hass_client_no_auth()
    body = payload(present=[A]); padded = body + b' ' * (1048576 - len(body))  # exactly the limit
    async def chunked():
        for start in range(0, len(padded), 1000):
            yield padded[start:start + 1000]
    response = await client.post(f'/api/webhook/{HOOK}', data=chunked())
    assert response.status == 200
    assert 'Content-Length' not in response.request_info.headers
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'home'


async def test_webhook_unregistered_on_unload(hass, mqtt_mock, hass_client_no_auth):
    entry = await setup(hass, mqtt_mock, sources=('office',), webhooks={'office': HOOK})
    client = await hass_client_no_auth()
    assert (await client.post(f'/api/webhook/{HOOK}', data=payload())).status == 200
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    # An unknown id answers 200, so nobody can probe which ids exist.
    assert (await client.post(f'/api/webhook/{HOOK}', data=payload(present=[A]))).status == 200
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (await client.post(f'/api/webhook/{HOOK}', data=payload())).status == 200


async def test_reconfigure_creates_keeps_and_drops_webhook_ids(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, devices={A: device('Phone A')}, sources=('office',))

    async def reconfigure(sources, hooks):
        flow = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            flow['flow_id'], {'base_topic': 'test', 'sources': sources, 'webhook_sources': hooks})
        await hass.async_block_till_done()
        return result

    assert (await reconfigure('office,push', 'push'))['type'] == 'abort'
    first = entry.data['webhooks']['push']
    assert len(first) >= 32 and set(entry.data['webhooks']) == {'push'}
    assert 'webhook_sources' not in entry.data
    assert entry.options['devices'] == {A: device('Phone A')}  # a new source leaves the devices alone
    await reconfigure('office,push', 'push')
    assert entry.data['webhooks']['push'] == first  # an unchanged source keeps its address
    result = await reconfigure('office,push', 'other')
    assert result['errors'] == {'base': 'invalid_config'}  # a webhook source must be a source
    await reconfigure('office,push', '')
    assert entry.data['webhooks'] == {}
    await reconfigure('office,push', 'push')
    # The frontend omits an emptied optional field: that must clear the webhooks, not keep them.
    flow = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(flow['flow_id'], {'base_topic': 'test', 'sources': 'office,push'})
    await hass.async_block_till_done()
    assert entry.data['webhooks'] == {}
    await reconfigure('office,push', 'push')
    assert entry.data['webhooks']['push'] != first  # a dropped address is never reused


async def test_options_flow_shows_webhook_addresses_only_when_present(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, sources=('office',))
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert 'webhooks' not in flow['menu_options']
    entry = await setup_second(hass, mqtt_mock)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert 'webhooks' in flow['menu_options']
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'webhooks'})
    assert flow['step_id'] == 'webhooks'
    assert HOOK in flow['description_placeholders']['addresses'] and 'push' in flow['description_placeholders']['addresses']
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {})
    assert flow['type'] == 'abort' and flow['reason'] == 'webhooks_shown'


async def setup_second(hass, mqtt_mock, hook=HOOK):
    entry = MockConfigEntry(domain=DOMAIN, title='Router Push Presence', unique_id='test2',
                            data={'base_topic': 'test2', 'sources': ['push'], 'webhooks': {'push': hook}}, options={'devices': {}})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_diagnostics_redacts_webhook_ids(hass, mqtt_mock):
    # Not hex: the generic MAC/hex redaction would hide a hex id even without the webhooks branch.
    hook = 'Secret-Hook_id-ZZZ'
    entry = await setup_second(hass, mqtt_mock, hook)
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry), ensure_ascii=False)
    assert hook not in text and 'REDACTED' in text
    assert await hass.config_entries.async_unload(entry.entry_id)
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry), ensure_ascii=False)
    assert hook not in text


async def test_webhook_handler_answers_400_for_a_broken_upload(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, devices={A: device('Phone A')}, sources=('office',), webhooks={'office': HOOK})

    def request(fail):
        class Content:
            sent = False

            async def read(self, size):
                if not self.sent:  # a whole snapshot arrives before the stream fails
                    self.sent = True
                    return payload(present=[A])
                await fail()

        class Request:
            content_length = None
            content = Content()
        return Request()

    async def reset():
        raise ConnectionResetError('truncated body')

    async def stall():
        await asyncio.sleep(3600)

    handler = entry.runtime_data.webhook_handler('office')
    response = await handler(hass, HOOK, request(reset))
    assert response.status == 400 and response.text == 'body could not be read\n'
    assert entry.runtime_data.rejections['office']['reason'] == 'body could not be read'
    with patch('custom_components.router_push_presence.READ_TIMEOUT', 0.05):
        response = await handler(hass, HOOK, request(stall))
    assert response.status == 400 and response.text == 'body not received in time\n'
    assert entry.runtime_data.rejections['office'] == {'reason': 'body not received in time', 'count': 2,
                                                    'time': entry.runtime_data.rejections['office']['time']}
    await hass.async_block_till_done()
    # The bytes read before the failure are never used.
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'unavailable'


async def test_webhook_handler_reads_a_mock_request(hass, mqtt_mock):
    # Home Assistant's WebSocket command webhook/handle passes a MockRequest: no content_length,
    # and its stream has read() but no iter_chunked.
    entry = await setup(hass, mqtt_mock, devices={A: device('Phone A')}, sources=('office',), webhooks={'office': HOOK})
    handler = entry.runtime_data.webhook_handler('office')

    def request(body):
        return MockRequest(content=body, mock_source='webhook/ws', method='POST', remote='127.0.0.1')

    response = await handler(hass, HOOK, request(b'not json'))
    assert response.status == 400 and response.text == 'not valid JSON\n'
    assert (await handler(hass, HOOK, request(b' ' * 1048576 + b'{}'))).status == 413
    assert entry.runtime_data.rejections['office']['reason'] == 'snapshot over 1 MiB'
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'unavailable'
    assert (await handler(hass, HOOK, request(payload(present=[A])))).status == 200
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'home'


async def test_webhook_through_websocket_api(hass, mqtt_mock, hass_ws_client):
    entry = await setup(hass, mqtt_mock, devices={A: {'name': 'Phone A', 'away_delay': 600, 'sources': ['push'], 'ssids': []}},
                        sources=('push',), webhooks={'push': HOOK})
    client = await hass_ws_client(hass)
    await client.send_json({'id': 1, 'type': 'webhook/handle', 'webhook_id': HOOK, 'method': 'POST', 'body': 'not json'})
    result = (await client.receive_json())['result']
    assert result['status'] == 400 and result['body'] == 'not valid JSON\n'
    await client.send_json({'id': 2, 'type': 'webhook/handle', 'webhook_id': HOOK, 'method': 'POST',
                            'body': payload(present=[A]).decode()})
    assert (await client.receive_json())['result']['status'] == 200  # local_only let the local client through
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'home'


async def test_add_picker_markers_follow_server_language(hass, mqtt_mock):
    hass.config.language = 'ru'
    entry = await setup(hass, mqtt_mock, devices={})
    async_fire_mqtt_message(hass, TOPIC, payload())
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'add'})
    labels = {o['value']: o['label'] for o in flow['data_schema'].schema['device'].config['options']}
    assert labels[C].endswith('· приватный MAC')


async def test_reconfigure_errors_keep_what_was_typed(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, sources=('office', 'push'))

    def shown(result):
        keys = {k.schema: k for k in result['data_schema'].schema}
        return (keys['base_topic'].default(), keys['sources'].default(),
                keys['webhook_sources'].description['suggested_value'])

    async def submit(sources, hooks, topic='typed/topic'):
        flow = await entry.start_reconfigure_flow(hass)
        return await hass.config_entries.flow.async_configure(
            flow['flow_id'], {'base_topic': topic, 'sources': sources, 'webhook_sources': hooks})

    result = await submit('office,push', 'other')  # a webhook source must be a source
    assert result['errors'] == {'base': 'invalid_config'}
    assert shown(result) == ('typed/topic', 'office,push', 'other')
    result = await submit('push', '')  # the devices use office only: they would be left without sources
    assert result['errors'] == {'base': 'source_in_use'}
    assert shown(result) == ('typed/topic', 'push', '')
    assert entry.data['sources'] == ['office', 'push'] and entry.data['base_topic'] == 'test'  # nothing written
    assert entry.options['devices'] == {A: device('Phone A'), B: device('Phone B')}


async def test_reconfigure_drops_a_source_from_devices(hass, mqtt_mock):
    devices = {A: dict(device('Phone A'), sources=['office', 'push']), B: device('Phone B')}
    entry = await setup(hass, mqtt_mock, devices=devices, sources=('office', 'push'))
    flow = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(flow['flow_id'], {'base_topic': 'test', 'sources': 'office'})
    await hass.async_block_till_done()
    assert result['reason'] == 'reconfigure_successful'
    assert entry.options['devices'] == {A: device('Phone A'), B: device('Phone B')}  # only the dropped source goes


def payload_with_down_ap():
    data = json.loads(payload())
    data['interfaces'].append({'id': 'ap2', 'name': 'wifi2', 'ssid': 'Дом', 'running': False})
    return json.dumps(data, ensure_ascii=False).encode()


async def test_down_ap_ignored_unless_counted(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, devices={A: device('Phone A')})
    entity_id = tracker_id(hass, entry, A)
    async_fire_mqtt_message(hass, TOPIC, payload_with_down_ap())
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'unknown'  # default: absence is timed on the running AP

    flow = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'office', 'count_down_aps': True})
    await hass.async_block_till_done()
    assert result['type'] == 'abort' and entry.data['count_down_aps'] is True
    async_fire_mqtt_message(hass, TOPIC, payload_with_down_ap())
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'unavailable'  # a counted down AP blocks absence

    flow = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(flow['flow_id'], {'base_topic': 'test', 'sources': 'office'})
    await hass.async_block_till_done()
    assert entry.data['count_down_aps'] is True  # an omitted field keeps the current value
    flow = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'office', 'count_down_aps': False})
    await hass.async_block_till_done()
    assert entry.data['count_down_aps'] is False
    async_fire_mqtt_message(hass, TOPIC, payload_with_down_ap())
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == 'unknown'


async def test_rejections_recorded_per_source_and_logged_once(hass, mqtt_mock, caplog):
    entry = await setup(hass, mqtt_mock, sources=('office', 'cap'))
    coordinator = entry.runtime_data
    unsupported = payload().replace(b'"version": 1', b'"version": 2')
    for _ in range(3):
        async_fire_mqtt_message(hass, TOPIC, unsupported)
    async_fire_mqtt_message(hass, 'test/sources/cap', b'{"version": 1, "interval": 0}')
    await hass.async_block_till_done()
    assert coordinator.rejections['office']['reason'] == 'version is not 1' and coordinator.rejections['office']['count'] == 3
    assert coordinator.rejections['cap']['reason'] == 'interval is not an integer from 1 to 300'
    assert caplog.text.count('Snapshot from source office rejected: version is not 1') == 1  # not once per message
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    async_fire_mqtt_message(hass, TOPIC, unsupported)
    await hass.async_block_till_done()
    assert caplog.text.count('Snapshot from source office rejected: version is not 1') == 2  # logged again after an accepted one
    for _ in range(3):  # reasons that take turns are each logged once, not once per message
        async_fire_mqtt_message(hass, TOPIC, b'not json')
        async_fire_mqtt_message(hass, TOPIC, unsupported)
    await hass.async_block_till_done()
    assert caplog.text.count('Snapshot from source office rejected: not valid JSON') == 1
    assert caplog.text.count('Snapshot from source office rejected: version is not 1') == 2
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag['rejections']['office']['reason'] == 'version is not 1' and diag['rejections']['office']['count'] == 10
    assert set(diag['rejections']) == {'office', 'cap'}


async def test_engine_error_answers_400_without_logging_the_webhook_id(hass, mqtt_mock, hass_client_no_auth, caplog):
    entry = await setup(hass, mqtt_mock, devices={A: {'name': 'Phone A', 'away_delay': 600, 'sources': ['push'], 'ssids': []}},
                        sources=('office', 'push'), webhooks={'push': HOOK})
    client = await hass_client_no_auth()
    engine = entry.runtime_data.engine
    # The message quotes the id: the log must carry neither it nor the body.
    with patch.object(engine, 'snapshot', side_effect=RuntimeError(f'boom {HOOK} Телефон')):
        response = await client.post(f'/api/webhook/{HOOK}', data=payload(present=[A]))
        assert response.status == 400 and await response.text() == 'internal error\n'
        async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))  # the MQTT path does not raise either
        await hass.async_block_till_done()
    # Home Assistant itself names the id in DEBUG lines for every request; what matters is that no
    # warning or error does (its webhook wrapper logs the id with an exception that escapes), and
    # that this integration's own lines quote neither the id nor the exception message nor the body.
    loud = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    own = [r.getMessage() for r in caplog.records if r.name.startswith('custom_components.router_push_presence')]
    assert loud and not any(HOOK in text for text in loud)
    assert not any(secret in text for text in own for secret in (HOOK, 'boom', 'Телефон', 'android-a'))
    assert 'Snapshot from source push could not be processed: RuntimeError' in caplog.text
    with patch.object(engine, 'snapshot', side_effect=OSError('again')):  # another kind of failure is logged too
        for _ in range(2):
            assert (await client.post(f'/api/webhook/{HOOK}', data=payload(present=[A]))).status == 400
    assert caplog.text.count('Snapshot from source push could not be processed: OSError') == 1
    assert caplog.text.count('Snapshot from source push could not be processed: RuntimeError') == 1
    assert entry.runtime_data.rejections['push']['reason'] == 'internal error'
    assert entry.runtime_data.rejections['office']['reason'] == 'internal error'
    assert (await client.post(f'/api/webhook/{HOOK}', data=payload(present=[A]))).status == 200
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'home'


async def test_catalog_button_restarts_only_its_source_trackers(hass, mqtt_mock):
    devices = {A: device('Phone A'), B: dict(device('Phone B'), sources=['cap'])}
    entry = await setup(hass, mqtt_mock, devices=devices, sources=('office', 'cap'))
    for topic in (TOPIC, 'test/sources/cap'):
        async_fire_mqtt_message(hass, topic, payload())
    await hass.async_block_till_done()
    engine = entry.runtime_data.engine
    for key in (A, B):  # both have been absent longer than the away delay
        engine.absent[key] = time.monotonic() - 700
    entry.runtime_data.refresh()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'not_home'
    assert hass.states.get(tracker_id(hass, entry, B)).state == 'not_home'
    button = er.async_get(hass).async_get_entity_id('button', DOMAIN, f'{entry.entry_id}_refresh_catalog_cap')
    await hass.services.async_call('button', 'press', {'entity_id': button}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'not_home'  # other source: timer kept
    assert hass.states.get(tracker_id(hass, entry, B)).state == 'unknown'  # its source: timer restarted


async def open_device_form(hass, entry, key):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'edit'})
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'device': key})
    assert flow['step_id'] == 'device'
    return flow


def form_defaults(flow):
    return {k.schema: k.default() for k in flow['data_schema'].schema if callable(getattr(k, 'default', None))}


async def test_edit_device_ssid_filter(hass, mqtt_mock):
    devices = {A: dict(device('Phone A'), ssids=['Дом']), B: dict(device('Phone B'), ssids=['Дом'])}
    entry = await setup(hass, mqtt_mock, devices=devices)
    flow = await open_device_form(hass, entry, A)
    defaults = form_defaults(flow)
    assert defaults['ssids'] == ['Дом'] and defaults['all_ssids'] is False
    assert 'sources' not in defaults  # a single source needs no selector
    # Neither any SSID nor a specific one: the form asks again.
    result = await hass.config_entries.options.async_configure(
        flow['flow_id'], {'name': 'Phone A', 'away_delay': 900, 'all_ssids': False, 'ssids': []})
    assert result['errors'] == {'ssids': 'select_ssid'}
    result = await hass.config_entries.options.async_configure(
        flow['flow_id'], {'name': 'Phone A', 'away_delay': 900, 'all_ssids': False, 'ssids': ['Дом', 'Guest']})
    assert result['type'] == 'create_entry'
    await hass.async_block_till_done()
    saved = entry.options['devices']
    assert saved[A] == {'name': 'Phone A', 'away_delay': 900, 'sources': ['office'], 'ssids': ['Дом', 'Guest']}
    assert saved[B] == devices[B]  # editing one device leaves the others alone
    # Any SSID is stored as an empty selection, whatever was still ticked.
    flow = await open_device_form(hass, entry, A)
    result = await hass.config_entries.options.async_configure(
        flow['flow_id'], {'name': 'Phone A', 'away_delay': 900, 'all_ssids': True, 'ssids': ['Дом']})
    await hass.async_block_till_done()
    assert entry.options['devices'][A]['ssids'] == []
    assert form_defaults(await open_device_form(hass, entry, A))['all_ssids'] is True


async def test_edit_device_with_several_sources_keeps_unsent_fields(hass, mqtt_mock):
    devices = {A: dict(device('Phone A'), sources=['push'], away_delay=300, ssids=['Дом'])}
    entry = await setup(hass, mqtt_mock, devices=devices, sources=('office', 'push'))
    flow = await open_device_form(hass, entry, A)
    assert form_defaults(flow)['sources'] == ['push']
    result = await hass.config_entries.options.async_configure(flow['flow_id'], {'all_ssids': False, 'ssids': ['Дом']})
    assert result['type'] == 'create_entry'
    await hass.async_block_till_done()
    assert entry.options['devices'][A] == devices[A]


async def test_refresh_catalog_from_options(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock, sources=('office', 'push'))

    async def refresh(source):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        assert 'refresh_catalog' in flow['menu_options']
        flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'refresh_catalog'})
        return await hass.config_entries.options.async_configure(flow['flow_id'], {'source': source})

    assert (await refresh('office'))['errors'] == {'base': 'source_not_ready'}  # no snapshot yet
    async_fire_mqtt_message(hass, TOPIC, payload(present=[A]))
    await hass.async_block_till_done()
    catalog = entry.runtime_data.engine.catalog
    catalog['office']['gone'] = {'id': 'gone', 'ssid': 'Old'}  # an access point removed from the router
    result = await refresh('office')
    assert result['type'] == 'abort' and result['reason'] == 'catalog_refreshed'
    assert set(catalog['office']) == {'ap1'}
    assert (await refresh('push'))['errors'] == {'base': 'source_not_ready'}


async def test_webhook_only_entry_needs_no_mqtt(hass, hass_client_no_auth):
    # No mqtt_mock: the MQTT integration is not set up at all.
    entry = await setup(hass, None, devices={A: {'name': 'Phone A', 'away_delay': 600, 'sources': ['push'], 'ssids': []}},
                        sources=('push',), webhooks={'push': HOOK})
    assert entry.state is ConfigEntryState.LOADED
    assert 'mqtt' not in hass.config.components
    client = await hass_client_no_auth()
    response = await client.post(f'/api/webhook/{HOOK}', data=payload(present=[A]))
    assert response.status == 200
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'home'


async def test_mqtt_source_without_mqtt_retries_and_registers_nothing(hass, hass_client_no_auth):
    entry = MockConfigEntry(domain=DOMAIN, title='Router Push Presence', unique_id='test',
                            data={'base_topic': 'test', 'sources': ['office', 'push'], 'webhooks': {'push': HOOK}},
                            options={'devices': {A: dict(device('Phone A'), sources=['office', 'push'])}})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.reason == 'MQTT is not available, and this entry has sources that publish over MQTT. Set up the MQTT integration, or list every source as a webhook source'
    assert not hasattr(entry, 'runtime_data')
    assert tracker_id(hass, entry, A) is None
    assert HOOK not in hass.data.get('webhook', {})
    assert 'mqtt' not in hass.config.components
    # Following the error text, every source becomes a webhook source: the entry sets up at once,
    # without waiting for its next retry.
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': 'reconfigure', 'entry_id': entry.entry_id})
    result = await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'push', 'webhook_sources': 'push'})
    assert result['reason'] == 'reconfigure_successful'
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert HOOK in hass.data['webhook']
    client = await hass_client_no_auth()
    assert (await client.post(f'/api/webhook/{HOOK}', data=payload(present=[A]))).status == 200
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'home'


async def test_mqtt_entry_that_failed_to_set_up_retries_without_waiting(hass):
    MockConfigEntry(domain='mqtt', state=ConfigEntryState.SETUP_ERROR).add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, title='Router Push Presence', unique_id='test',
                            data={'base_topic': 'test', 'sources': ['office'], 'webhooks': {}},
                            options={'devices': {}})
    entry.add_to_hass(hass)
    with patch('homeassistant.components.mqtt.async_wait_for_mqtt_client') as wait:
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    wait.assert_not_called()


async def test_loaded_mqtt_is_not_waited_for(hass, mqtt_mock):
    # MQTT's client check reads the first MQTT entry, which can be an ignored discovery that never
    # reports the client as available. A loaded MQTT entry is enough.
    with patch('homeassistant.components.mqtt.async_wait_for_mqtt_client', return_value=False):
        entry = await setup(hass, mqtt_mock)
    assert entry.state is ConfigEntryState.LOADED


async def test_reconfigure_reloads_a_loaded_entry_once(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    io = storage._FileStoreIO
    write, load = io.async_write, io.async_load

    async def yielding_write(self, mode, data):
        await asyncio.sleep(0)  # the real write runs in the executor, so the reload pauses there
        return await write(self, mode, data)

    async def yielding_load(self):
        await asyncio.sleep(0)
        return await load(self)

    with patch.object(io, 'async_write', yielding_write), patch.object(io, 'async_load', yielding_load), \
         patch('custom_components.router_push_presence.async_setup_entry', wraps=async_setup_entry) as setups:
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={'source': 'reconfigure', 'entry_id': entry.entry_id})
        result = await hass.config_entries.flow.async_configure(
            flow['flow_id'], {'base_topic': 'test', 'sources': 'office,x', 'webhook_sources': ''})
        assert result['reason'] == 'reconfigure_successful'
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert setups.call_count == 1


async def test_ignored_mqtt_discovery_does_not_count_as_mqtt(hass):
    MockConfigEntry(domain='mqtt', source='ignore').add_to_hass(hass)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={'source': 'user'})
    result = await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'office', 'webhook_sources': ''})
    assert result['errors'] == {'base': 'mqtt_required'}


async def test_config_flow_requires_mqtt_only_for_mqtt_sources(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={'source': 'user'})
    result = await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'office,push', 'webhook_sources': 'push'})
    assert result['type'] == 'form' and result['errors'] == {'base': 'mqtt_required'}
    result = await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'push', 'webhook_sources': 'push'})
    assert result['type'] == 'create_entry'
    entry = result['result']
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    # Reconfigure: adding an MQTT source is refused while MQTT is not set up; nothing is written.
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': 'reconfigure', 'entry_id': entry.entry_id})
    result = await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'office,push', 'webhook_sources': 'push'})
    assert result['errors'] == {'base': 'mqtt_required'}
    assert entry.data['sources'] == ['push']


async def test_options_flow_while_waiting_for_mqtt(hass):
    # Not set up, so no runtime_data: steps that need the engine abort with a reason instead of
    # an AttributeError; removing a device and showing webhook addresses need only the settings.
    entry = MockConfigEntry(domain=DOMAIN, title='Router Push Presence', unique_id='test',
                            data={'base_topic': 'test', 'sources': ['office', 'push'], 'webhooks': {'push': HOOK}},
                            options={'devices': {A: device('Phone A'), B: device('Phone B')}})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY

    async def step(name):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        return await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': name})

    for name in ('edit', 'add', 'refresh_catalog'):
        result = await step(name)
        assert result['type'] == 'abort' and result['reason'] == 'not_running', name
    result = await step('webhooks')
    assert result['step_id'] == 'webhooks' and HOOK in result['description_placeholders']['addresses']
    result = await step('remove')
    result = await hass.config_entries.options.async_configure(result['flow_id'], {'device': B})
    assert result['step_id'] == 'confirm_remove'
    result = await hass.config_entries.options.async_configure(result['flow_id'], {})
    assert result['type'] == 'create_entry'
    assert list(entry.options['devices']) == [A]


async def test_device_form_submitted_after_unload_aborts(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'next_step_id': 'edit'})
    flow = await hass.config_entries.options.async_configure(flow['flow_id'], {'device': A})
    assert flow['step_id'] == 'device'
    assert await hass.config_entries.async_unload(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow['flow_id'], {'name': 'Phone A', 'away_delay': 600, 'all_ssids': True})
    assert result['type'] == 'abort' and result['reason'] == 'not_running'
    assert entry.options['devices'][A]['name'] == 'Phone A'
