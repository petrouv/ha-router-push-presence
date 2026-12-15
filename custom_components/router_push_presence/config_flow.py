from copy import deepcopy
import re
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.components import webhook
from homeassistant.core import callback
from homeassistant.helpers.network import NoURLAvailableError
from homeassistant.helpers import selector
from . import DOMAIN, mqtt_configured, mqtt_sources
from .core import device_label, is_private_mac, new_key, normal_mac, split_key

def fields(data, typed=None):
    """The entry form, filled from the entry `data`, or from what the user `typed` before an error."""
    typed = typed or {}
    return vol.Schema({vol.Required('base_topic',default=typed.get('base_topic',data.get('base_topic','router-push-presence'))):str,
      vol.Required('sources',default=typed.get('sources',','.join(data.get('sources',[])))):str,
      # suggested_value, not default: the frontend omits an emptied optional field, and a default would bring the old value back.
      vol.Optional('webhook_sources',description={'suggested_value':typed.get('webhook_sources',','.join(data.get('webhooks',{})))}):str,
      vol.Required('count_down_aps',default=typed.get('count_down_aps',data.get('count_down_aps',False))):bool})

# Labels added to the choices of the options flow: a dropdown label is built at run time, so it
# cannot come from the translation files. The language is the one of the Home Assistant server.
MARKERS = {
    'en': {'private': 'private MAC', 'tracked': 'tracked', 'unseen': 'not currently observed'},
    'ru': {'private': 'приватный MAC', 'tracked': 'уже отслеживается', 'unseen': 'сейчас не наблюдается'},
}

def names(text):
    return list(dict.fromkeys(x.strip() for x in text.split(',') if x.strip()))

def parsed(data, current=None):
    """Validate the form; `webhooks` maps each webhook source to its id (kept when unchanged)."""
    result=dict(data)
    result['sources']=names(data['sources'])
    result['count_down_aps']=data.get('count_down_aps') is True
    if not result['sources'] or any(not re.fullmatch(r'[A-Za-z0-9_-]+',x) for x in result['sources']):raise ValueError
    hooked=names(result.pop('webhook_sources',''))
    if not set(hooked)<=set(result['sources']):raise ValueError
    old=(current or {}).get('webhooks',{})
    result['webhooks']={source:old.get(source) or webhook.async_generate_id() for source in hooked}
    if not re.fullmatch(r'[A-Za-z0-9_/-]+',result['base_topic']) or result['base_topic'].endswith('/'):raise ValueError
    return result

class Flow(config_entries.ConfigFlow,domain=DOMAIN):
    VERSION=1

    async def async_step_user(self,user_input=None):
        errors={}
        if user_input is not None:
            try: data=parsed(user_input)
            except ValueError:errors['base']='invalid_config'
            else:
                if mqtt_sources(data) and not mqtt_configured(self.hass):
                    errors['base']='mqtt_required'
                else:
                    await self.async_set_unique_id(data['base_topic'])
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title='Router Push Presence',data=data)
        return self.async_show_form(step_id='user',data_schema=fields({},user_input),errors=errors)
    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        current = dict(entry.data, **entry.options)
        errors = {}
        if user_input is not None:
            try:
                data = parsed(user_input, current)
            except ValueError:
                errors["base"] = "invalid_config"
            else:
                devices = deepcopy(current.get("devices", {}))
                if mqtt_sources(data) and not mqtt_configured(self.hass):
                    errors["base"] = "mqtt_required"
                elif any(other.entry_id != entry.entry_id and dict(other.data, **other.options).get("base_topic") == data["base_topic"]
                         for other in self.hass.config_entries.async_entries(DOMAIN)):
                    errors["base"] = "topic_in_use"
                else:
                    if any(not set(cfg['sources']) & set(data['sources']) for cfg in devices.values()):
                        return self.async_show_form(step_id='reconfigure', data_schema=fields(current, user_input), errors={'base':'source_in_use'})
                    for cfg in devices.values():
                        cfg['sources'] = [source for source in cfg['sources'] if source in data['sources']]
                    # The update listener of a set-up entry reloads it once after the atomic update.
                    # An entry that did not set up (waiting for MQTT) has no listener: it is reloaded
                    # here instead of at its next retry, which can be ten minutes away. Decided before
                    # the update, which starts the listener's reload at once.
                    reload = not entry.update_listeners and entry.state.recoverable
                    self.hass.config_entries.async_update_entry(
                        entry, data=data, options={"devices": devices}, unique_id=data["base_topic"])
                    if reload:
                        self.hass.config_entries.async_schedule_reload(entry.entry_id)
                    return self.async_abort(reason="reconfigure_successful")
        return self.async_show_form(step_id="reconfigure", data_schema=fields(current, user_input), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(entry):return Options()

class Options(config_entries.OptionsFlow):
    def engine(self):
        """The running engine, or None while the entry is not loaded (waiting for MQTT, failed or
        unloading): it then has no runtime_data. Steps that need the engine abort on None."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return None
        return self.config_entry.runtime_data.engine

    async def async_step_init(self, user_input=None):
        self.settings = deepcopy(dict(self.config_entry.data, **self.config_entry.options))
        menu = ["edit", "add", "remove", "refresh_catalog"]
        if self.settings.get('webhooks'):
            menu.append("webhooks")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_webhooks(self, user_input=None):
        """Show each webhook source's address. The id is a secret, and options flows are admin-only."""
        hooks = self.settings.get('webhooks', {})
        if user_input is not None:
            return self.async_abort(reason="webhooks_shown")
        lines = []
        for source, webhook_id in hooks.items():
            try:
                address = webhook.async_generate_url(self.hass, webhook_id, allow_external=False, allow_ip=True, prefer_external=False)
            except NoURLAvailableError:
                address = webhook.async_generate_path(webhook_id)
            lines.append(f"- {source}: `{address}`")
        return self.async_show_form(step_id="webhooks", data_schema=vol.Schema({}),
                                    description_placeholders={"addresses": "\n".join(lines)})

    async def async_step_refresh_catalog(self, user_input=None):
        sources = self.settings['sources']
        if self.engine() is None:
            return self.async_abort(reason='not_running')
        errors = {}
        if user_input is not None:
            try:
                await self.config_entry.runtime_data.async_refresh_catalog(user_input['source'])
            except ValueError:
                errors['base'] = 'source_not_ready'
            else:
                return self.async_abort(reason='catalog_refreshed')
        return self.async_show_form(
            step_id='refresh_catalog',
            data_schema=vol.Schema({vol.Required('source', default=sources[0]):self.picker({s:s for s in sources})}),
            errors=errors,
        )

    def marker(self, name):
        return MARKERS.get(self.hass.config.language, MARKERS['en'])[name]

    def device_choices(self, tracked=True):
        devices = self.settings.get("devices", {})
        many = len(self.settings['sources']) > 1
        if tracked:
            return {key: f"{cfg['name']} — {split_key(key)[0]}" + (' · ' + self.marker('private') if is_private_mac(split_key(key)[0]) else '')
                           + (' · ' + ', '.join(cfg['sources']) if many else '')
                    for key, cfg in devices.items()}
        # With several sources a MAC can be tracked again on sources no other tracker of it uses.
        taken = {split_key(key)[0] for key in devices}
        inventory = self.engine().inventory
        return {mac: f"{device_label(row) or mac} — {mac} ({row.get('ip', '')})"
                     + (' · ' + self.marker('private') if is_private_mac(mac) else '')
                     + (' · ' + self.marker('tracked') if mac in taken else '')
                for mac, row in inventory.items() if mac not in taken or self.free_sources(mac)}

    def free_sources(self, mac, skip=None):
        """Sources not used by another tracker of this MAC."""
        used = {source for key, cfg in self.settings.get('devices', {}).items()
                if split_key(key)[0] == mac and key != skip
                for source in cfg['sources']}
        return [source for source in self.settings['sources'] if source not in used]

    def picker(self, choices, custom=False):
        return selector.SelectSelector(selector.SelectSelectorConfig(
            options=[{"value": mac, "label": label} for mac, label in sorted(choices.items(), key=lambda item: item[1])],
            multiple=False, custom_value=custom, mode=selector.SelectSelectorMode.DROPDOWN))

    async def async_step_edit(self, user_input=None):
        if self.engine() is None:
            return self.async_abort(reason='not_running')
        choices = self.device_choices()
        if not choices:
            return self.async_abort(reason="no_tracked_devices")
        if user_input is not None:
            self.selected = user_input["device"]
            return await self.async_step_device()
        return self.async_show_form(step_id="edit", data_schema=vol.Schema({vol.Required("device"): self.picker(choices)}))

    async def async_step_add(self, user_input=None):
        if len(self.settings.get("devices", {})) >= 32:
            return self.async_abort(reason="device_limit")
        if self.engine() is None:
            return self.async_abort(reason='not_running')
        errors = {}
        if user_input is not None:
            mac = normal_mac(user_input["device"].strip())
            if mac is None:
                errors["device"] = "invalid_mac"
            elif not self.free_sources(mac):
                errors["device"] = "already_tracked"
            else:
                self.selected = None
                self.new_mac = mac
                return await self.async_step_device()
        return self.async_show_form(step_id="add", data_schema=vol.Schema({vol.Required("device"): self.picker(self.device_choices(False), True)}), errors=errors)

    async def async_step_remove(self, user_input=None):
        # Needs only the saved devices, so a device can be dropped while the entry is not loaded.
        choices = self.device_choices()
        if not choices:
            return self.async_abort(reason="no_tracked_devices")
        if user_input is not None:
            self.selected = user_input["device"]
            return await self.async_step_confirm_remove()
        return self.async_show_form(step_id="remove", data_schema=vol.Schema({vol.Required("device"): self.picker(choices)}))

    async def async_step_confirm_remove(self, user_input=None):
        name = self.settings["devices"][self.selected]["name"]
        if user_input is not None:
            self.settings["devices"].pop(self.selected)
            return self.async_create_entry(title="", data={"devices": self.settings["devices"]})
        return self.async_show_form(step_id="confirm_remove", data_schema=vol.Schema({}), description_placeholders={"name": name})

    async def async_step_device(self, user_input=None):
        key = self.selected  # None while adding: core.new_key picks it from the sources and the keys in use.
        mac = split_key(key)[0] if key else self.new_mac
        engine = self.engine()
        if engine is None:  # unloaded since the device was picked
            return self.async_abort(reason='not_running')
        inventory = engine.inventory
        old = self.settings.get('devices', {}).get(key, {})
        free = self.free_sources(mac, skip=key)
        first = not any(split_key(k)[0] == mac for k in self.settings.get('devices', {}))
        label = device_label(inventory.get(mac, {})) or mac
        default_sources = old.get('sources') or (list(self.settings['sources']) if first else free)
        errors = {}
        if user_input is not None:
            user_input = dict(user_input)
            if len(self.settings['sources']) == 1:
                user_input['sources'] = list(self.settings['sources'])
            if not user_input.get('all_ssids') and not user_input.get('ssids'):
                errors['ssids'] = 'select_ssid'
            elif not set(user_input['sources']) <= set(free):
                # Two trackers of one MAC on the same source would give two answers for one place.
                errors['sources'] = 'source_overlap'
            else:
                saved = dict(user_input)
                if saved.pop('all_ssids'):
                    saved['ssids'] = []
                if key is None:
                    key = new_key(mac, saved['sources'], self.settings.get('devices', {}))
                self.settings.setdefault('devices', {})[key] = saved
                return self.async_create_entry(title='', data={'devices': self.settings['devices']})
        values = user_input or old
        name = values.get('name', label if first else f"{label} ({', '.join(default_sources)})")
        known = engine.ssid_choices(self.settings['sources'])
        choices = sorted(set(known) | set(values.get('ssids', [])))
        schema = vol.Schema({
            vol.Required('name', default=name): vol.All(selector.TextSelector(), vol.Length(min=1)),
            vol.Required('away_delay', default=values.get('away_delay',600)): selector.NumberSelector(selector.NumberSelectorConfig(min=10,max=86400,step=1,mode=selector.NumberSelectorMode.BOX)),
            vol.Required('sources', default=values.get('sources',default_sources)): vol.All(
                selector.SelectSelector(selector.SelectSelectorConfig(options=self.settings['sources'],multiple=True,mode=selector.SelectSelectorMode.DROPDOWN)),vol.Length(min=1)),
            vol.Required('all_ssids', default=values.get('all_ssids',not old or not old['ssids'])):selector.BooleanSelector(),
            vol.Optional('ssids', default=values.get('ssids',[])):selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{'value':x,'label':x if x in known else f"{x} ({self.marker('unseen')})"} for x in choices],multiple=True,custom_value=True,mode=selector.SelectSelectorMode.DROPDOWN))})
        if len(self.settings['sources']) == 1:
            schema = vol.Schema({k: v for k, v in schema.schema.items() if k.schema != 'sources'})
        return self.async_show_form(step_id='device',data_schema=schema,errors=errors,description_placeholders={'name':name,'mac':mac,'sources':', '.join(values.get('sources',default_sources))})
