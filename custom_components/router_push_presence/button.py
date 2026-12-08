"""Controls for accepting the current Wi-Fi topology of each source."""
import time

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import button_unique_id


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities([
        RefreshCatalogButton(coordinator, source)
        for source in coordinator.settings['sources']
    ])


class RefreshCatalogButton(CoordinatorEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_has_entity_name = True
    _attr_translation_key = 'refresh_catalog'
    _attr_icon = 'mdi:access-point-network'

    def __init__(self, coordinator, source):
        super().__init__(coordinator)
        self.source = source
        self._attr_unique_id = button_unique_id(coordinator.entry.entry_id, source)
        self._attr_translation_placeholders = {'source': source}

    @property
    def available(self):
        return self.coordinator.engine.can_refresh_catalog(self.source, time.monotonic())

    async def async_press(self):
        try:
            await self.coordinator.async_refresh_catalog(self.source)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
