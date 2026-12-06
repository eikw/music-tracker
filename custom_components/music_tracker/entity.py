"""Base entity for Music Tracker."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME, VERSION
from .coordinator import MusicTrackerConfigEntry, MusicTrackerCoordinator


class MusicTrackerEntity(CoordinatorEntity[MusicTrackerCoordinator]):
    """Base entity shared by all Music Tracker sensors."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: MusicTrackerCoordinator,
        entry: MusicTrackerConfigEntry,
        key: str,
    ) -> None:
        """Initialize the base entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="Music Tracker",
            model="SQLite Scrobbler",
            sw_version=VERSION,
            entry_type=DeviceEntryType.SERVICE,
        )
