"""Diagnostics support for Music Tracker."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import MusicTrackerConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: MusicTrackerConfigEntry,
) -> dict[str, Any]:
    """Return anonymized diagnostics for a config entry."""
    runtime = entry.runtime_data
    total_plays = await runtime.database.async_get_total_plays()
    db_size_bytes = (
        runtime.database.db_path.stat().st_size
        if runtime.database.db_path.exists()
        else 0
    )

    return {
        "entry": {
            "version": entry.version,
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
        "database": {
            "connected": runtime.database.is_connected,
            "size_bytes": db_size_bytes,
            "total_plays": total_plays,
        },
        "coordinator": {
            "last_update_success": runtime.coordinator.last_update_success,
        },
    }
