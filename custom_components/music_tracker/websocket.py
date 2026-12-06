"""WebSocket API commands for Music Tracker."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import connection as ws_connection
from homeassistant.components.websocket_api import decorators as ws_decorators
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import DEFAULT_STATISTICS_LIMIT, DOMAIN, VALID_PERIODS

if TYPE_CHECKING:
    from .database import MusicTrackerDatabase


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register Music Tracker WebSocket commands."""
    websocket_api.async_register_command(hass, ws_get_catalog)
    websocket_api.async_register_command(hass, ws_get_statistics)


def _get_loaded_database(hass: HomeAssistant) -> MusicTrackerDatabase | None:
    """Return the database of the active loaded config entry, if any."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            db: MusicTrackerDatabase = entry.runtime_data.database
            return db
    return None


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/catalog",
        vol.Optional("artist"): vol.Any(str, None),
    }
)
@ws_decorators.async_response
async def ws_get_catalog(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return known artists, albums, and tracks for frontend autocomplete."""
    database = _get_loaded_database(hass)
    if database is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    catalog = await database.async_get_catalog(artist=msg.get("artist"))
    connection.send_result(
        msg["id"],
        {
            "artists": catalog.artists,
            "albums": catalog.albums,
            "tracks": catalog.tracks,
        },
    )


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/statistics",
        vol.Optional("period", default="month"): vol.In(VALID_PERIODS),
        vol.Optional("limit", default=DEFAULT_STATISTICS_LIMIT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=50)
        ),
    }
)
@ws_decorators.async_response
async def ws_get_statistics(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return aggregated playback statistics for the requested period."""
    database = _get_loaded_database(hass)
    if database is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    stats = await database.async_get_period_statistics(
        msg["period"], dt_util.now(), limit=msg["limit"]
    )
    connection.send_result(
        msg["id"],
        {
            "period": stats.period,
            "play_count": stats.play_count,
            "total_minutes": stats.total_minutes,
            "top_artists": stats.top_artists,
            "top_tracks": stats.top_tracks,
            "top_albums": stats.top_albums,
            "top_devices": stats.top_devices,
            "top_areas": stats.top_areas,
        },
    )
