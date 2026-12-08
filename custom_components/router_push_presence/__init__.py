"""Router Push Presence: Wi-Fi presence from snapshots that routers push, in Home Assistant."""
import asyncio
import logging
import time
import traceback
from copy import deepcopy
from functools import partial
from datetime import timedelta
from aiohttp import web
from homeassistant.components import webhook
from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from .core import MAX_PAYLOAD, STORE_VERSION, Engine, split_key
DOMAIN='router_push_presence'
PLATFORMS=[Platform.DEVICE_TRACKER, Platform.BUTTON]
_LOGGER=logging.getLogger(__name__)
INVENTORY_RETENTION=timedelta(days=30)  # Clients no source reported, as a host or a station, for this long are forgotten.
SAVE_DELAY=30
READ_TIMEOUT=10  # Seconds to receive a webhook body; publishers send it all at once.


def tracker_unique_id(entry_id, key):
    return entry_id+'_'+key.replace(':','')


def storage_key(entry_id):
    return f'{DOMAIN}.{entry_id}'


def button_unique_id(entry_id, source):
    return f'{entry_id}_refresh_catalog_{source}'


def mqtt_sources(settings):
    """The sources delivered by MQTT: every source that is not a webhook source."""
    return [source for source in settings['sources'] if source not in settings.get('webhooks',{})]


def mqtt_entries(hass):
    """The MQTT integration entries that are set up or may be: an ignored discovery or a disabled
    entry does not count, as in MQTT's own check."""
    return hass.config_entries.async_entries('mqtt',include_ignore=False,include_disabled=False)


def mqtt_configured(hass):
    """Whether the MQTT integration is set up. MQTT is needed only for MQTT sources."""
    return bool(mqtt_entries(hass))


def device_key(device):
    """The tracker key (MAC, or MAC@source as core.new_key makes it) behind a device registry entry."""
    return next((value for domain, value in device.identifiers if domain == DOMAIN), None)


def without_devices(settings):
    return {key:value for key,value in settings.items() if key!='devices'}


def evidence(cfg):
    """The device fields that decide what counts as presence: all but the name and the away delay.
    Sources and SSIDs are compared as sets: the selector saves them in the order they were picked."""
    return {key:(frozenset(value) if key in ('sources','ssids') else value)
            for key,value in cfg.items() if key not in ('name','away_delay')}


class RetryingStore(Store):
    """Client list, catalog and last-seen times; a failed write is reported to the coordinator."""
    def __init__(self,*args,on_error,**kwargs):
        super().__init__(*args,**kwargs)
        self.on_error=on_error

    async def _async_write_data(self,data):
        try:
            await super()._async_write_data(data)
        except Exception:
            self.on_error()
            raise


class Coordinator(DataUpdateCoordinator):
    def __init__(self,hass,entry):
        super().__init__(hass,_LOGGER,name=DOMAIN,config_entry=entry)
        self.entry=entry; self.engine=Engine()
        self.engine.sources=set(self.settings['sources'])
        self.store=RetryingStore(hass,STORE_VERSION,storage_key(entry.entry_id),on_error=self.write_failed)
        self.save_pending=False
        # Per source: the latest rejection {'reason','count','time'} for diagnostics, and the reasons
        # written to the log since the last accepted snapshot, so a publisher that keeps failing logs
        # each reason once, even when its reasons take turns.
        self.rejections={}; self.logged={}
        self.applied=deepcopy(self.settings)
        # Filled by the device_tracker platform, so that a change of devices applies without a reload.
        self.trackers={}; self.add_trackers=None

    @property
    def settings(self): return dict(self.entry.data,**self.entry.options)

    @property
    def devices(self):
        """The devices as last applied. Evaluation uses these rather than the saved options, so a
        timer that an edit must restart is never used with the edited settings."""
        return self.applied.get('devices',{})

    async def start(self):
        saved=await self.store.async_load()
        if saved:
            self.engine.inventory=saved.get('inventory',{})
            self.engine.catalog=saved.get('catalog',{})
            self.engine.seen=saved.get('seen',{})
        self.prune_inventory()
        self.schedule_save()
        # Registered before the subscriptions, webhooks and timers: HA runs unload callbacks last-in
        # first-out, so this final save happens after intake has stopped. Otherwise a message
        # during the save re-arms this Store, whose delayed write would later overwrite the
        # data of the coordinator that replaces it on reload.
        self.entry.async_on_unload(self.async_save_now)
        base=self.settings['base_topic']
        hooks=self.settings.get('webhooks',{})
        for source in self.settings['sources']:
            if source in hooks:
                # A source is delivered by webhook or by MQTT, never both: two paths would
                # race for the same snapshots.
                # The id (entry.data['webhooks'][source]) is the only credential: local_only limits
                # it to local networks, and allowed_methods keeps other methods away from the handler.
                webhook.async_register(self.hass,DOMAIN,f'Router Push Presence {source}',hooks[source],
                                       self.webhook_handler(source),local_only=True,allowed_methods=['POST'])
                self.entry.async_on_unload(partial(webhook.async_unregister,self.hass,hooks[source]))
                continue
            # Imported here: MQTT is an after-dependency, needed only when some source uses it, and
            # async_setup_entry has already checked that its entry is loaded.
            from homeassistant.components import mqtt
            async def receive(msg,source=source):
                self.ingest(source,msg.payload,msg.retain)
            # Raw bytes: the engine decodes them, so one invalid UTF-8 byte cannot drop a snapshot.
            self.entry.async_on_unload(await mqtt.async_subscribe(self.hass,base+'/sources/'+source,receive,1,encoding=None))
        self.entry.async_on_unload(async_track_time_interval(self.hass,self.tick,timedelta(seconds=5)))
        self.entry.async_on_unload(async_track_time_interval(self.hass,self.hourly,timedelta(hours=1)))
        self.refresh()

    @callback
    def ingest(self,source,payload,retain=False):
        """Feed one snapshot to the engine; None when it was accepted, else the rejection reason.

        Never raises: on the webhook path Home Assistant would log the secret webhook id with the
        error and answer 200."""
        try:
            reason=self.engine.snapshot(source,payload,time.monotonic(),retain,time.time())
            if reason is None:
                self.logged.pop(source,None)
                self.schedule_save()
                self.refresh()
                return None
            self.reject(source,reason)
        except Exception as err:
            reason='internal error'
            self.reject(source,reason,err)
        return reason

    def reject(self,source,reason,err=None):
        """Record a rejection per source (protocol 8, rule 2); log by source name only, never body bytes."""
        old=self.rejections.get(source,{})
        self.rejections[source]={'reason':reason,'count':old.get('count',0)+1,'time':time.time()}
        # An internal error is keyed by its class too, so a second kind of failure is still logged.
        key=reason if err is None else (reason,type(err).__name__)
        logged=self.logged.setdefault(source,set())
        if key in logged:
            return
        logged.add(key)
        if err is None:
            _LOGGER.warning('Snapshot from source %s rejected: %s',source,reason)
        else:
            # Class and frames only: the message of an exception could quote snapshot text.
            _LOGGER.error('Snapshot from source %s could not be processed: %s\n%s',source,type(err).__name__,
                          ''.join(traceback.format_tb(err.__traceback__)))

    def webhook_handler(self,source):
        async def handle(hass,webhook_id,request):
            # Answers 200 for an accepted snapshot, 400 with the reason as plain text for an unreadable
            # body or an invalid snapshot, 413 over MAX_PAYLOAD. Other methods never reach this handler:
            # the core answers HEAD 200, OPTIONS 403 and the rest 405.
            # The caller holds the secret address, so honest status codes help it more than they help
            # a prober. The reason texts are fixed strings: never the id, the URL or body bytes.
            # OpenWrt's uclient-fetch sends every body chunked, without Content-Length, so the
            # body is read as a stream and its bytes are counted (protocol 4.2, 4.3).
            # The WebSocket command webhook/handle passes a MockRequest instead: no content_length,
            # and a stream with read() only, which is all this loop uses. Its content property builds
            # a new stream on every access, so the stream is taken once.
            # These failures are rejections too and are recorded per source (protocol 8, rule 2).
            chunks=[]; size=0; failed=None
            try:
                if (getattr(request,'content_length',None) or 0)>MAX_PAYLOAD:
                    failed=413
                else:
                    stream=request.content
                    async with asyncio.timeout(READ_TIMEOUT):
                        while chunk:=await stream.read(65536):
                            size+=len(chunk)
                            if size>MAX_PAYLOAD:
                                failed=413; break
                            chunks.append(chunk)
            except TimeoutError:
                # Home Assistant sets no limit: a stalled upload would hold the handler until the
                # client gives up, and a late body would be taken as current.
                failed='body not received in time'
            except Exception:
                # A broken upload must not raise: the core would log the secret id with the error.
                failed='body could not be read'
            if failed is not None:
                try:
                    self.reject(source,'snapshot over 1 MiB' if failed==413 else failed)
                except Exception:
                    pass  # Recording is best effort; the handler must never raise.
                return web.Response(status=413) if failed==413 else web.Response(status=400,text=failed+'\n')
            # Used only now, after the stream ended: a body cut short never reaches the engine.
            reason=self.ingest(source,b''.join(chunks))
            return web.Response(status=200) if reason is None else web.Response(status=400,text=reason+'\n')
        return handle

    def saved_data(self):
        self.save_pending=False
        self.engine.dirty=False
        return {'inventory':self.engine.inventory,'catalog':self.engine.catalog,'seen':self.engine.seen}

    @callback
    def schedule_save(self):
        """Write changes within SAVE_DELAY, however often routers publish.

        Store.async_delay_save postpones a pending write on every call, so calling it per
        snapshot (every 10 s over MQTT, 15 s by webhook) would never write before a reload or shutdown, and a crash
        would lose everything learned since. Schedule once per change instead.
        """
        if self.engine.dirty and not self.save_pending:
            self.save_pending=True
            self.store.async_delay_save(self.saved_data,SAVE_DELAY)

    @callback
    def write_failed(self):
        """Store logs and swallows write errors; keep the data dirty so it is written later."""
        self.engine.dirty=True
        self.save_pending=False
        self.hass.loop.call_soon(self.schedule_save)

    async def async_save_now(self):
        """Write immediately; also cancels a pending delayed save from this coordinator."""
        await self.store.async_save(self.saved_data())

    def prune_inventory(self):
        now=time.time()
        stale=self.engine.prune_inventory({split_key(key)[0] for key in self.devices},
                                          now-INVENTORY_RETENTION.total_seconds(),now)
        if stale:
            _LOGGER.debug('Forgot %d clients not reported for %s',len(stale),INVENTORY_RETENTION)
            self.schedule_save()

    async def hourly(self, now):
        self.prune_inventory()

    async def async_refresh_catalog(self, source):
        self.engine.refresh_catalog(source, time.monotonic(), self.devices)
        await self.async_save_now()
        self.refresh()

    @callback
    def apply_devices(self):
        """Apply a saved change of devices in place; False when other settings changed too, or when
        the tracker platform did not set up and cannot take a new tracker.

        A reload would restart the absence timer of every device, and a tracker that is not_home
        would turn unknown for its away delay. Here only an added device and an edited one whose
        sources or SSIDs changed start as new: a timer counted on other evidence does not apply to
        theirs. Nothing awaits, so two saves in a row are applied in order."""
        new=deepcopy(self.settings)
        if self.add_trackers is None or without_devices(new)!=without_devices(self.applied):
            return False
        old=self.devices; self.applied=new
        registry=dr.async_get(self.hass)
        for key in old.keys()-self.devices.keys():
            self.forget(key); self.trackers.pop(key,None)
        for key,cfg in self.devices.items():
            if key not in old:
                continue
            if cfg['name']!=old[key]['name']:
                # The tracker's name follows its device; a name given in Home Assistant still wins.
                device=registry.async_get_device_by_identifier((DOMAIN,key),self.entry.entry_id)
                if device:
                    registry.async_update_device(device.id,name=cfg['name'])
            if evidence(cfg)!=evidence(old[key]):
                self.forget(key)
                if key in self.trackers:
                    self.trackers[key].restart(cfg['sources'])
        # Before the refresh: a tracker still listening when its key is gone would turn unavailable.
        remove_stale_entries(self.hass,self.entry)
        self.prune_inventory()
        self.refresh()
        if added:={key:cfg for key,cfg in self.devices.items() if key not in old}:
            self.add_trackers(added)
        return True

    def forget(self,key):
        """Drop a device's absence timer and last state, so it is evaluated as a new one."""
        self.engine.absent.pop(key,None); self.engine.states.pop(key,None)

    @callback
    def refresh(self):
        self.async_set_updated_data(self.engine.evaluate(self.devices,time.monotonic(),
                                                          count_down=self.applied.get('count_down_aps',False)))

    async def tick(self, now):
        self.refresh()


@callback
def remove_stale_entries(hass, entry):
    """Drop registry entries for devices and sources that are no longer configured."""
    settings=dict(entry.data,**entry.options)
    keys=set(settings.get('devices',{}))
    expected={tracker_unique_id(entry.entry_id,key) for key in keys}
    expected|={button_unique_id(entry.entry_id,source) for source in settings['sources']}
    entities=er.async_get(hass)
    for item in er.async_entries_for_config_entry(entities,entry.entry_id):
        if item.unique_id not in expected:
            entities.async_remove(item.entity_id)
    devices=dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices,entry.entry_id):
        if device_key(device) not in keys:
            # Since HA 2026.10 a device belongs to exactly one config entry, so removal is safe.
            devices.async_remove_device(device.id)


async def async_setup_entry(hass,entry):
    settings=dict(entry.data,**entry.options)
    if mqtt_sources(settings):
        # Checked before anything is registered, so a retry leaves nothing behind; the mqtt module
        # is imported only once its entry is loaded. A loaded MQTT entry takes subscriptions even
        # while its broker is unreachable and sends them on connect, so its client is not waited
        # for: mqtt.async_wait_for_mqtt_client would wait up to 50 s, and it reads the first MQTT
        # entry even when that is an ignored discovery.
        if not any(e.state is ConfigEntryState.LOADED for e in mqtt_entries(hass)):
            raise ConfigEntryNotReady(translation_domain=DOMAIN,translation_key='mqtt_unavailable')
    coordinator=Coordinator(hass,entry)
    await coordinator.start()
    entry.runtime_data=coordinator
    try:
        remove_stale_entries(hass,entry)
        await hass.config_entries.async_forward_entry_setups(entry,PLATFORMS)
    except BaseException:
        # HA drops runtime_data only on a successful unload; a failed setup must not keep it.
        object.__delattr__(entry,'runtime_data')
        raise
    entry.async_on_unload(entry.add_update_listener(entry_updated))
    # A change saved while this setup awaited found no listener. Applied here, or the trackers built
    # from the old devices would disagree with the registry cleanup, which read the saved ones.
    # Not entry_updated: a reload must wait until this setup has released the entry's lock.
    if coordinator.settings!=coordinator.applied and not coordinator.apply_devices():
        hass.config_entries.async_schedule_reload(entry.entry_id)
    return True

async def entry_updated(hass,entry):
    """Devices changed in Configure apply in place; a change of the connection settings (entry data),
    as from Reconfigure, reloads. Other entry changes, such as a new title, need neither.

    Home Assistant starts this listener eagerly, so the change is applied before anything else runs.
    While an unload is under way the entry is reloaded, which reads the settings anew."""
    if entry.state is ConfigEntryState.LOADED and entry.runtime_data.apply_devices():
        return
    await hass.config_entries.async_reload(entry.entry_id)

async def async_unload_entry(hass,entry):
    # The final save runs as an unload callback; see Coordinator.start.
    return await hass.config_entries.async_unload_platforms(entry,PLATFORMS)


async def async_remove_entry(hass,entry):
    """Deleting the integration also deletes its stored client inventory (MACs, names, IPs) and access point catalog."""
    coordinator=getattr(entry,'runtime_data',None)
    if coordinator is not None:
        # Still running after a failed unload: its later saves must not recreate the file.
        coordinator.store.make_read_only()
    await Store(hass,STORE_VERSION,storage_key(entry.entry_id)).async_remove()


async def async_remove_config_entry_device(hass,entry,device):
    """Deleting a device in the UI stops tracking it; the update listener removes it in place."""
    key=device_key(device)
    devices=dict(entry.options.get('devices',{}))
    if key in devices:
        devices.pop(key)
        hass.config_entries.async_update_entry(entry,options=dict(entry.options,devices=devices))
    return True
