"""WebSocket API commands for Music Tracker."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import connection as ws_connection
from homeassistant.components.websocket_api import decorators as ws_decorators
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register Music Tracker WebSocket commands."""
    websocket_api.async_register_command(hass, ws_get_catalog)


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
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    if not entries:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    database = entries[0].runtime_data.database
    catalog = await database.async_get_catalog(artist=msg.get("artist"))
    connection.send_result(
        msg["id"],
        {
            "artists": catalog.artists,
            "albums": catalog.albums,
            "tracks": catalog.tracks,
        },
    )
