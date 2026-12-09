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

    state_review = hass.states.get("sensor.music_tracker_needs_review")
    assert state_review is not None
    assert state_review.state == "0"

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

    state_year = hass.states.get("sensor.music_tracker_plays_this_year")
    assert state_year is not None
    assert state_year.state == "1"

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

    state_year = hass.states.get("sensor.music_tracker_plays_this_year")
    assert state_year is not None
    assert state_year.state == "1"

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

    # Export plays as CSV and JSON via WebSocket
    await client.send_json({"id": 7, "type": "music_tracker/export_plays", "format": "csv"})
    csv_msg = await client.receive_json()
    assert csv_msg["success"] is True
    assert csv_msg["result"]["count"] == 1
    assert "Have a Cigar" in csv_msg["result"]["content"]

    await client.send_json({"id": 8, "type": "music_tracker/export_plays", "format": "json"})
    json_msg = await client.receive_json()
    assert json_msg["success"] is True
    assert json_msg["result"]["count"] == 1
    assert "Pink Floyd" in json_msg["result"]["content"]

    # Record a flagged entry, verify it via WS, and test delete_flagged_plays WS
    db = entry.runtime_data.database
    flagged_id = await db.async_record_play(
        played_at=entry.runtime_data.coordinator.data.last_played.played_at
        if isinstance(entry.runtime_data.coordinator.data.last_played.played_at, str) is False
        else __import__("datetime").datetime.now(__import__("datetime").UTC),
        title="Podcast | #99",
        artist="#99",
        album=None,
        duration_sec=4000.0,
        entity_id="media_player.phone",
        source_app="com.android.chrome",
    )
    await client.send_json({"id": 9, "type": "music_tracker/verify_play", "play_id": flagged_id})
    verify_msg = await client.receive_json()
    assert verify_msg["success"] is True

    await client.send_json({"id": 10, "type": "music_tracker/delete_flagged_plays"})
    del_flagged_msg = await client.receive_json()
    assert del_flagged_msg["success"] is True
    assert del_flagged_msg["result"]["deleted_count"] == 0

    # Delete with ignore_source=True and ignore_artist=True updates entry options
    with patch(
        "custom_components.music_tracker.DB_FILENAME",
        str(tmp_path / "music_tracker.db"),
    ):
        await client.send_json(
            {
                "id": 11,
                "type": "music_tracker/delete_play",
                "play_id": flagged_id,
                "ignore_source": True,
                "ignore_artist": True,
            }
        )
        del_ignore_msg = await client.receive_json()
        assert del_ignore_msg["success"] is True
        assert del_ignore_msg["result"]["ignored_source"] == "com.android.chrome"
        assert del_ignore_msg["result"]["ignored_artist"] == "#99"
        await hass.async_block_till_done()
    assert "com.android.chrome" in entry.options.get("ignored_sources", [])
    assert "#99" in entry.options.get("ignored_artists", [])

    # Diagnostics
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["database"]["total_plays"] == 1
    assert diag["database"]["connected"] is True

    # Unload cleanly
    db = entry.runtime_data.database
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert db.is_connected is False
