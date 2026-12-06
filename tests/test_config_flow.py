"""Tests for the Music Tracker config, options, and reconfigure flows."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.music_tracker.const import (
    CONF_DEDUP_COOLDOWN_SECONDS,
    CONF_ENTITIES,
    CONF_IGNORED_SOURCES,
    CONF_MIN_PLAY_SECONDS,
    CONF_ONLY_MUSIC,
    CONF_REQUIRE_ARTIST,
    CONF_STRICT_CONTENT_TYPE,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def test_user_flow_success(hass: HomeAssistant) -> None:
    """Test successful user configuration flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    with patch(
        "custom_components.music_tracker.async_setup_entry", return_value=True
    ), patch(
        "custom_components.music_tracker.async_setup", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_ENTITIES: [
                    "media_player.living_room",
                    "sensor.pixel_10_pro_xl_media_session",
                ],
                CONF_MIN_PLAY_SECONDS: 25,
                CONF_DEDUP_COOLDOWN_SECONDS: 90,
                CONF_ONLY_MUSIC: True,
                CONF_STRICT_CONTENT_TYPE: False,
                CONF_REQUIRE_ARTIST: True,
                CONF_IGNORED_SOURCES: ["com.google.android.youtube"],
            },
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Music Tracker"
    assert result["data"][CONF_ENTITIES] == [
        "media_player.living_room",
        "sensor.pixel_10_pro_xl_media_session",
    ]
    assert result["data"][CONF_MIN_PLAY_SECONDS] == 25
    assert result["data"][CONF_IGNORED_SOURCES] == ["com.google.android.youtube"]


async def test_user_flow_requires_entities(hass: HomeAssistant) -> None:
    """Test validation error when no entities are selected."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_ENTITIES: [],
            CONF_MIN_PLAY_SECONDS: 30,
            CONF_DEDUP_COOLDOWN_SECONDS: 120,
            CONF_ONLY_MUSIC: True,
            CONF_STRICT_CONTENT_TYPE: False,
            CONF_REQUIRE_ARTIST: True,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ENTITIES: "no_entities"}


async def test_user_flow_single_instance(hass: HomeAssistant) -> None:
    """Test that a second config entry aborts with already_configured."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={CONF_ENTITIES: ["media_player.living_room"]},
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_and_reconfigure_flow(hass: HomeAssistant) -> None:
    """Test options flow and reconfigure flow update entry settings."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={
            CONF_ENTITIES: ["media_player.living_room"],
            CONF_MIN_PLAY_SECONDS: 30,
            CONF_DEDUP_COOLDOWN_SECONDS: 120,
            CONF_ONLY_MUSIC: True,
            CONF_STRICT_CONTENT_TYPE: False,
            CONF_REQUIRE_ARTIST: True,
            CONF_IGNORED_SOURCES: [],
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.music_tracker.async_setup_entry", return_value=True
    ), patch(
        "custom_components.music_tracker.async_setup", return_value=True
    ):
        opt_result = await hass.config_entries.options.async_init(entry.entry_id)
        assert opt_result["type"] is FlowResultType.FORM

        opt_result = await hass.config_entries.options.async_configure(
            opt_result["flow_id"],
            {
                CONF_ENTITIES: ["media_player.living_room"],
                CONF_MIN_PLAY_SECONDS: 45,
                CONF_DEDUP_COOLDOWN_SECONDS: 60,
                CONF_ONLY_MUSIC: True,
                CONF_STRICT_CONTENT_TYPE: True,
                CONF_REQUIRE_ARTIST: False,
                CONF_IGNORED_SOURCES: ["chromium"],
            },
        )
        assert opt_result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options[CONF_MIN_PLAY_SECONDS] == 45
        assert entry.options[CONF_IGNORED_SOURCES] == ["chromium"]

        reconf_result = await entry.start_reconfigure_flow(hass)
        assert reconf_result["type"] is FlowResultType.FORM
        reconf_result = await hass.config_entries.flow.async_configure(
            reconf_result["flow_id"],
            {
                CONF_ENTITIES: ["sensor.pixel_10_pro_xl_media_session"],
                CONF_MIN_PLAY_SECONDS: 20,
                CONF_DEDUP_COOLDOWN_SECONDS: 120,
                CONF_ONLY_MUSIC: True,
                CONF_STRICT_CONTENT_TYPE: False,
                CONF_REQUIRE_ARTIST: True,
                CONF_IGNORED_SOURCES: [],
            },
        )
        assert reconf_result["type"] is FlowResultType.ABORT
        assert reconf_result["reason"] == "reconfigure_successful"
        assert entry.data[CONF_ENTITIES] == ["sensor.pixel_10_pro_xl_media_session"]
        assert entry.data[CONF_MIN_PLAY_SECONDS] == 20
