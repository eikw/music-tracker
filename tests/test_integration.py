"""Integration tests for Music Tracker setup, sensors, services, diagnostics, and WS."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.music_tracker.const import (
    ATTR_ALBUM,
    ATTR_ARTIST,
    ATTR_DURATION_SEC,
    ATTR_PERIOD,
    ATTR_PLAY_ID,
    ATTR_SOURCE_NAME,
    ATTR_TITLE,
    CONF_ENTITIES,
    DOMAIN,
    SERVICE_DELETE_PLAY,
    SERVICE_GET_STATISTICS,
    SERVICE_LOG_PLAY,
    SERVICE_UPDATE_PLAY,
)
from custom_components.music_tracker.diagnostics import async_get_config_entry_diagnostics

if TYPE_CHECKING:
    from pathlib import Path

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.typing import WebSocketGenerator


async def _setup_integration(hass: HomeAssistant, tmp_path: Path) -> MockConfigEntry:
    """Set up Music Tracker with a temporary database path."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={CONF_ENTITIES: ["media_player.living_room"]},
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.music_tracker.DB_FILENAME",
        str(tmp_path / "music_tracker.db"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    return entry


async def test_setup_services_sensors_and_unload(
    hass: HomeAssistant,
    tmp_path: Path,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test full lifecycle: setup, log_play, get_statistics, sensors, WS, diagnostics, unload."""
    entry = await _setup_integration(hass, tmp_path)

    # Initial sensors should be 0 / unknown
    state_today = hass.states.get("sensor.music_tracker_plays_today")
    assert state_today is not None
    assert state_today.state == "0"

    # Log a manual play (e.g., turntable)
    await hass.services.async_call(
        DOMAIN,
        SERVICE_LOG_PLAY,
        {
            ATTR_TITLE: "Wish You Were Here",
            ATTR_ARTIST: "Pink Floyd",
            ATTR_ALBUM: "Wish You Were Here",
            ATTR_DURATION_SEC: 334,
            ATTR_SOURCE_NAME: "Plattenspieler",
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    state_today = hass.states.get("sensor.music_tracker_plays_today")
    assert state_today is not None
    assert state_today.state == "1"

    state_last = hass.states.get("sensor.music_tracker_last_played")
    assert state_last is not None
    assert state_last.state == "Pink Floyd - Wish You Were Here"
    assert state_last.attributes["is_manual"] is True
    assert state_last.attributes["entity_id"] == "manual:Plattenspieler"

    # Validation error on empty title
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_LOG_PLAY,
            {ATTR_TITLE: "   "},
            blocking=True,
        )

    # Query statistics via service response
    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_STATISTICS,
        {ATTR_PERIOD: "today"},
        blocking=True,
        return_response=True,
    )
    assert response is not None
    assert response["play_count"] == 1
    assert response["top_artists"][0]["artist"] == "Pink Floyd"

    # Query catalog via WebSocket
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "music_tracker/catalog"})
    ws_msg = await client.receive_json()
    assert ws_msg["success"] is True
    assert ws_msg["result"]["artists"] == ["Pink Floyd"]
    assert ws_msg["result"]["albums"] == ["Wish You Were Here"]
    assert ws_msg["result"]["tracks"][0]["title"] == "Wish You Were Here"

    # List plays via WebSocket
    await client.send_json({"id": 2, "type": "music_tracker/plays", "limit": 10, "offset": 0})
    plays_msg = await client.receive_json()
    assert plays_msg["success"] is True
    assert plays_msg["result"]["total"] == 1
    play_id = plays_msg["result"]["plays"][0]["id"]

    # Update play via WebSocket (including featured artist)
    await client.send_json(
        {
            "id": 3,
            "type": "music_tracker/update_play",
            "play_id": play_id,
            "title": "Shine On You Crazy Diamond",
            "artist": "Pink Floyd",
            "featured": "Dick Parry",
            "album": "Wish You Were Here",
        }
    )
    upd_msg = await client.receive_json()
    assert upd_msg["success"] is True
    await hass.async_block_till_done()

    state_last = hass.states.get("sensor.music_tracker_last_played")
    assert state_last is not None
    assert state_last.state == "Pink Floyd feat. Dick Parry - Shine On You Crazy Diamond"

    # Update play via service
    await hass.services.async_call(
        DOMAIN,
        SERVICE_UPDATE_PLAY,
        {
            ATTR_PLAY_ID: play_id,
            ATTR_TITLE: "Have a Cigar",
            ATTR_ARTIST: "Pink Floyd",
        },
        blocking=True,
    )
    await hass.async_block_till_done()
    state_last = hass.states.get("sensor.music_tracker_last_played")
    assert state_last is not None
    assert state_last.state == "Pink Floyd - Have a Cigar"

    # Log a second play and delete it via WebSocket
    await hass.services.async_call(
        DOMAIN,
        SERVICE_LOG_PLAY,
        {
            ATTR_TITLE: "Wrong Entry",
            ATTR_ARTIST: "Unknown",
            ATTR_SOURCE_NAME: "YouTube",
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    await client.send_json({"id": 4, "type": "music_tracker/plays", "limit": 10, "offset": 0})
    plays_msg2 = await client.receive_json()
    assert plays_msg2["success"] is True
    assert plays_msg2["result"]["total"] == 2
    wrong_id = plays_msg2["result"]["plays"][0]["id"]

    # Delete play via WebSocket
    await client.send_json(
        {"id": 5, "type": "music_tracker/delete_play", "play_id": wrong_id}
    )
    del_msg = await client.receive_json()
    assert del_msg["success"] is True
    await hass.async_block_till_done()

    state_today = hass.states.get("sensor.music_tracker_plays_today")
    assert state_today is not None
    assert state_today.state == "1"

    # Deleting nonexistent play via service raises ServiceValidationError
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_DELETE_PLAY,
            {ATTR_PLAY_ID: wrong_id},
            blocking=True,
        )

    # Query statistics via WebSocket
    await client.send_json(
        {"id": 6, "type": "music_tracker/statistics", "period": "all", "limit": 5}
    )
    stats_msg = await client.receive_json()
    assert stats_msg["success"] is True
    assert stats_msg["result"]["play_count"] == 1
    assert stats_msg["result"]["top_devices"][0]["device"] == "Plattenspieler"

    # Diagnostics
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["database"]["total_plays"] == 1
    assert diag["database"]["connected"] is True

    # Unload cleanly
    db = entry.runtime_data.database
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert db.is_connected is False
