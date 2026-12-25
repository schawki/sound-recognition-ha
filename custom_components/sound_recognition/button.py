"""Buttons: reconnect one audio source without restarting the service."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SoundRecConfigEntry
from .api import SoundRecError
from .entity import SoundRecSourceEntity


async def async_setup_entry(hass: HomeAssistant, entry: SoundRecConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coord = entry.runtime_data.coordinator
    async_add_entities(SoundRecReconnectButton(coord, s) for s in coord.service_config.get("sources", []) if s.get("enabled", True))


class SoundRecReconnectButton(SoundRecSourceEntity, ButtonEntity):
    """Cuts the connection of this source and opens a new one (the other sources are not touched)."""

    _attr_translation_key = "reconnect"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, source) -> None:
        super().__init__(coordinator, source)
        self._attr_unique_id = f"{self._entry_id}_{self._sid}_reconnect"

    async def async_press(self) -> None:
        try:
            await self.coordinator.client.restart_source(self._sid)
        except SoundRecError as err:                 # a service older than API level 15 does not have the route
            raise HomeAssistantError(f"The service could not reconnect this source ({err}). Update the service to 0.21.2 or later.") from err
        await self.coordinator.async_request_refresh()
