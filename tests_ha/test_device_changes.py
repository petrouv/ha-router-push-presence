"""Devices added, edited or removed in Configure apply without a reload: other trackers keep their state."""
import time
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import async_capture_events, async_fire_mqtt_message

from custom_components.router_push_presence import DOMAIN, Coordinator, tracker_unique_id
from test_integration import A, B, C, device, open_device_form, payload, second_home_devices, setup, tracker_id


async def away_and_home(hass, mqtt_mock, devices, sources=('office',)):
    """A has been away past its delay, B is home, any other device unknown; then state changes are logged."""
    entry = await setup(hass, mqtt_mock, devices=devices, sources=sources)
    for source in sources:
        async_fire_mqtt_message(hass, f'test/sources/{source}', payload(present=[B] if source == 'office' else []))
    await hass.async_block_till_done()
    entry.runtime_data.engine.absent[A] = time.monotonic() - 700
    entry.runtime_data.refresh()
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'not_home'
    assert hass.states.get(tracker_id(hass, entry, B)).state == 'home'
    return entry, async_capture_events(hass, EVENT_STATE_CHANGED)


def written(events, entity_id):
    """The states written for an entity; None where its state was removed."""
    return [event.data['new_state'] and event.data['new_state'].state
            for event in events if event.data['entity_id'] == entity_id]


async def options(hass, entry, *steps):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    for step in steps:
        flow = await hass.config_entries.options.async_configure(flow['flow_id'], step)
    await hass.async_block_till_done()
    return flow


async def add(hass, entry, mac, name):
    result = await options(hass, entry, {'next_step_id': 'add'}, {'device': mac},
                           {'name': name, 'away_delay': 600, 'all_ssids': True, 'ssids': []})
    assert result['type'] == 'create_entry'


async def edit(hass, entry, key, **changes):
    """Save the device form; fields not given keep their values."""
    flow = await open_device_form(hass, entry, key)
    result = await hass.config_entries.options.async_configure(flow['flow_id'], {'all_ssids': True, 'ssids': [], **changes})
    assert result['type'] == 'create_entry'
    await hass.async_block_till_done()


def configured(hass, entry):
    """The tracker unique IDs and device names the entry has in the registries."""
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return (sorted(item.unique_id for item in entities if item.domain == 'device_tracker'),
            sorted(device.name for device in devices))


async def test_adding_a_device_keeps_the_other_trackers(hass, mqtt_mock):
    assert await async_setup_component(hass, 'zone', {})
    assert await async_setup_component(hass, 'person', {'person': [
        {'id': 'b', 'name': 'Boris', 'device_trackers': ['device_tracker.phone_b_presence']}]})
    entry, events = await away_and_home(hass, mqtt_mock, {A: device('Phone A'), B: device('Phone B')})
    coordinator = entry.runtime_data
    assert hass.states.get('zone.home').state == '1'
    await add(hass, entry, C, 'Phone C')
    assert entry.runtime_data is coordinator  # not reloaded
    c = tracker_id(hass, entry, C)
    assert written(events, c) == ['unknown']  # a new tracker: its absence is not confirmed yet
    # Nothing else changed: no tracker, person or zone.home went through unavailable or unknown.
    assert [event.data['entity_id'] for event in events if event.data['entity_id'] != c] == []


async def test_editing_the_name_or_away_delay_keeps_the_timer(hass, mqtt_mock):
    entry, events = await away_and_home(hass, mqtt_mock, {A: device('Phone A'), B: device('Phone B'), C: device('Phone C')})
    coordinator, engine = entry.runtime_data, entry.runtime_data.engine
    a, b, c = (tracker_id(hass, entry, key) for key in (A, B, C))
    engine.absent[C] = time.monotonic() - 300  # within its away delay of 600 s
    coordinator.refresh()
    assert hass.states.get(c).state == 'unknown'
    since = dict(engine.absent)
    await edit(hass, entry, A, name='Anna')
    assert dr.async_get(hass).async_get_device_by_identifier((DOMAIN, A), entry.entry_id).name == 'Anna'
    assert tracker_id(hass, entry, A) == a  # the entity ID is kept, as on a reload
    assert hass.states.get(a).attributes['friendly_name'] == 'Anna Presence'
    await edit(hass, entry, C, away_delay=200)
    assert entry.runtime_data is coordinator
    assert engine.absent == since  # both timers kept
    assert written(events, a) == ['not_home']  # only renamed
    assert written(events, c) == ['not_home']  # the shorter delay applies to the time already away
    assert written(events, b) == []


async def test_picking_the_same_sources_in_another_order_keeps_the_timer(hass, mqtt_mock):
    # The selector saves sources in the order they were picked: removed and picked again, they come last.
    devices = {A: dict(device('Phone A'), sources=['office', 'push']), B: device('Phone B')}
    entry, events = await away_and_home(hass, mqtt_mock, devices, sources=('office', 'push'))
    await edit(hass, entry, A, sources=['push', 'office'], name='Anna')
    assert entry.options['devices'][A]['sources'] == ['push', 'office']
    assert written(events, tracker_id(hass, entry, A)) == ['not_home']  # only renamed


async def test_editing_sources_or_ssids_restarts_only_that_tracker(hass, mqtt_mock):
    devices = {A: device('Phone A'), B: device('Phone B'), C: device('Phone C')}
    entry, events = await away_and_home(hass, mqtt_mock, devices, sources=('office', 'push'))
    coordinator, engine = entry.runtime_data, entry.runtime_data.engine
    a, b, c = (tracker_id(hass, entry, key) for key in (A, B, C))
    # Away on any SSID for 700 s does not mean away from one SSID for as long: the timer starts again.
    await edit(hass, entry, A, all_ssids=False, ssids=['Дом'])
    assert hass.states.get(a).state == 'unknown'
    assert time.monotonic() - engine.absent[A] < 60
    # B moves to the other router, where it is absent: its home of the office no longer holds,
    # and its Wi-Fi fields from the office go, as for a new tracker.
    assert hass.states.get(b).attributes['source'] == 'office'
    await edit(hass, entry, B, sources=['push'])
    state = hass.states.get(b)
    assert state.state == 'unknown'
    assert not {'ssid', 'interface', 'source'} & set(state.attributes)
    assert entry.runtime_data is coordinator
    assert written(events, a) == ['unknown']
    assert written(events, b) == ['unknown']
    assert written(events, c) == []


async def test_removing_a_device_keeps_the_other_trackers(hass, mqtt_mock):
    entry, events = await away_and_home(hass, mqtt_mock, {A: device('Phone A'), B: device('Phone B'), C: device('Phone C')})
    coordinator = entry.runtime_data
    a = tracker_id(hass, entry, A)
    result = await options(hass, entry, {'next_step_id': 'remove'}, {'device': A}, {})
    assert result['type'] == 'create_entry'
    assert entry.runtime_data is coordinator
    assert tracker_id(hass, entry, A) is None
    assert dr.async_get(hass).async_get_device_by_identifier((DOMAIN, A), entry.entry_id) is None
    assert written(events, a) == [None]  # removed, never written as unavailable
    assert [event.data['entity_id'] for event in events if event.data['entity_id'] != a] == []
    # Added again, it starts as new: its timer from before the removal does not count.
    await add(hass, entry, A, 'Phone A')
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'unknown'


async def test_a_new_tracker_of_a_tracked_mac_never_takes_a_key_in_use(hass, mqtt_mock):
    # An edited tracker keeps its key, so MAC@source can belong to a tracker that no longer uses
    # that source. A new tracker must not overwrite it, and the old key must not be renamed.
    entry = await setup(hass, mqtt_mock, devices=second_home_devices(), sources=('office', 'push', 'villa'))
    coordinator = entry.runtime_data
    pushed = tracker_id(hass, entry, f'{A}@push')
    await options(hass, entry, {'next_step_id': 'remove'}, {'device': A}, {})
    await edit(hass, entry, f'{A}@push', sources=['office'])

    async def add_on(sources, name):
        result = await options(hass, entry, {'next_step_id': 'add'}, {'device': A},
                               {'name': name, 'away_delay': 600, 'sources': sources, 'all_ssids': True, 'ssids': []})
        assert result['type'] == 'create_entry'

    await add_on(['push', 'villa'], 'Phone A Villa')  # A@push is taken: the next source's key
    assert set(entry.options['devices']) == {f'{A}@push', f'{A}@villa'}
    await edit(hass, entry, f'{A}@villa', sources=['villa'])
    await add_on(['push'], 'Phone A Garden')  # the key of its only source is taken: a number is added
    assert entry.runtime_data is coordinator
    devices = entry.options['devices']
    assert {key: (cfg['name'], cfg['sources']) for key, cfg in devices.items()} == {
        f'{A}@push': ('Phone A Push', ['office']), f'{A}@villa': ('Phone A Villa', ['villa']),
        f'{A}@push#2': ('Phone A Garden', ['push'])}
    assert tracker_id(hass, entry, f'{A}@push') == pushed
    assert configured(hass, entry) == (sorted(tracker_unique_id(entry.entry_id, key) for key in devices),
                                       ['Phone A Garden', 'Phone A Push', 'Phone A Villa'])


async def test_removing_a_device_forgets_its_old_client_row(hass, mqtt_mock):
    entry = await setup(hass, mqtt_mock)
    coordinator, engine = entry.runtime_data, entry.runtime_data.engine
    engine.inventory[B] = {'mac': B}
    engine.seen[B] = time.time() - 31 * 86400
    coordinator.prune_inventory()
    assert B in engine.inventory  # kept while tracked, however old
    await options(hass, entry, {'next_step_id': 'remove'}, {'device': B}, {})
    assert entry.runtime_data is coordinator
    # At once, not at the next hourly prune.
    assert B not in engine.inventory and B not in engine.seen


async def test_a_change_saved_during_setup_is_applied(hass, mqtt_mock, caplog):
    # Saved after the coordinator took its devices but before the update listener was added, so no
    # listener ran for it.
    start = Coordinator.start

    async def start_then_change(coordinator):
        await start(coordinator)
        hass.config_entries.async_update_entry(coordinator.entry, options={'devices': {A: device('Phone A'), C: device('Phone C')}})

    with patch.object(Coordinator, 'start', start_then_change):
        entry = await setup(hass, mqtt_mock)
    coordinator = entry.runtime_data
    assert entry.state is ConfigEntryState.LOADED
    assert coordinator.devices == entry.options['devices']
    assert configured(hass, entry) == (sorted(tracker_unique_id(entry.entry_id, key) for key in (A, C)), ['Phone A', 'Phone C'])
    assert tracker_id(hass, entry, B) is None
    async_fire_mqtt_message(hass, 'test/sources/office', payload(present=[C]))
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, C)).state == 'home'
    assert entry.runtime_data is coordinator
    assert 'does not generate unique IDs' not in caplog.text


async def test_a_connection_change_saved_during_setup_reloads(hass, mqtt_mock):
    start, coordinators = Coordinator.start, []

    async def start_then_change(coordinator):
        coordinators.append(coordinator)
        await start(coordinator)
        if len(coordinators) == 1:
            entry = coordinator.entry
            hass.config_entries.async_update_entry(entry, data=dict(entry.data, count_down_aps=True))

    with patch.object(Coordinator, 'start', start_then_change):
        entry = await setup(hass, mqtt_mock)
    assert entry.state is ConfigEntryState.LOADED
    assert len(coordinators) == 2 and entry.runtime_data is coordinators[1]
    assert entry.runtime_data.applied['count_down_aps'] is True


async def test_unload_and_setup_after_changes_in_place(hass, mqtt_mock, caplog):
    entry, events = await away_and_home(hass, mqtt_mock, {A: device('Phone A'), B: device('Phone B')})
    b = tracker_id(hass, entry, B)
    await add(hass, entry, C, 'Phone C')
    await options(hass, entry, {'next_step_id': 'remove'}, {'device': A}, {})
    await edit(hass, entry, B, name='Boris')
    expected = (sorted(tracker_unique_id(entry.entry_id, key) for key in (B, C)), ['Boris', 'Phone C'])
    assert configured(hass, entry) == expected
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert configured(hass, entry) == expected
    assert tracker_id(hass, entry, B) == b
    async_fire_mqtt_message(hass, 'test/sources/office', payload(present=[C]))
    await hass.async_block_till_done()
    assert hass.states.get(tracker_id(hass, entry, C)).state == 'home'
    assert hass.states.get(b).attributes['friendly_name'] == 'Boris Presence'
    assert 'does not generate unique IDs' not in caplog.text


async def test_deleting_a_device_on_its_page_keeps_the_other_trackers(hass, mqtt_mock, hass_ws_client):
    assert await async_setup_component(hass, 'config', {})
    entry, events = await away_and_home(hass, mqtt_mock, {A: device('Phone A'), B: device('Phone B'), C: device('Phone C')})
    coordinator = entry.runtime_data
    c = tracker_id(hass, entry, C)
    target = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, C), entry.entry_id)
    client = await hass_ws_client(hass)
    await client.send_json({'id': 1, 'type': 'config/device_registry/remove', 'device_id': target.id})
    assert (await client.receive_json())['success']
    await hass.async_block_till_done()
    assert set(entry.options['devices']) == {A, B}
    assert entry.runtime_data is coordinator
    assert dr.async_get(hass).async_get(target.id) is None
    assert tracker_id(hass, entry, C) is None
    assert written(events, c) == [None]
    assert [event.data['entity_id'] for event in events if event.data['entity_id'] != c] == []


async def test_changing_connection_settings_still_reloads(hass, mqtt_mock):
    entry, events = await away_and_home(hass, mqtt_mock, {A: device('Phone A'), B: device('Phone B')})
    coordinator = entry.runtime_data
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={'source': 'reconfigure', 'entry_id': entry.entry_id})
    result = await hass.config_entries.flow.async_configure(
        flow['flow_id'], {'base_topic': 'test', 'sources': 'office', 'webhook_sources': '', 'count_down_aps': True})
    assert result['reason'] == 'reconfigure_successful'
    await hass.async_block_till_done()
    assert entry.runtime_data is not coordinator
    # Every tracker starts again and waits for a snapshot.
    assert hass.states.get(tracker_id(hass, entry, A)).state == 'unavailable'
    assert hass.states.get(tracker_id(hass, entry, B)).state == 'unavailable'
