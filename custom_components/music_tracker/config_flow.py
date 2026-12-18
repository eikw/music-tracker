"""Config flow for Music Tracker."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_DEDUP_COOLDOWN_SECONDS,
    CONF_ENABLE_MUSICBRAINZ,
    CONF_ENTITIES,
    CONF_IGNORED_ARTISTS,
    CONF_IGNORED_SOURCES,
    CONF_MIN_PLAY_SECONDS,
    CONF_MUSICBRAINZ_CONTACT,
    CONF_MUSICBRAINZ_MIN_SCORE,
    CONF_ONLY_MUSIC,
    CONF_REQUIRE_ARTIST,
    CONF_STRICT_CONTENT_TYPE,
    DEFAULT_DEDUP_COOLDOWN_SECONDS,
    DEFAULT_ENABLE_MUSICBRAINZ,
    DEFAULT_IGNORED_ARTISTS,
    DEFAULT_IGNORED_SOURCES,
    DEFAULT_MIN_PLAY_SECONDS,
    DEFAULT_MUSICBRAINZ_CONTACT,
    DEFAULT_MUSICBRAINZ_MIN_SCORE,
    DEFAULT_ONLY_MUSIC,
    DEFAULT_REQUIRE_ARTIST,
    DEFAULT_STRICT_CONTENT_TYPE,
    DOMAIN,
    NAME,
)


def _build_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Build the shared user/options/reconfigure schema."""
    return vol.Schema(
        {
            vol.Required(
                CONF_ENTITIES,
                default=defaults.get(CONF_ENTITIES, []),
            ): EntitySelector(
                EntitySelectorConfig(
                    domain=["media_player", "sensor"],
                    multiple=True,
                )
            ),
            vol.Required(
                CONF_MIN_PLAY_SECONDS,
                default=defaults.get(CONF_MIN_PLAY_SECONDS, DEFAULT_MIN_PLAY_SECONDS),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=5,
                    max=300,
                    step=1,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_DEDUP_COOLDOWN_SECONDS,
                default=defaults.get(
                    CONF_DEDUP_COOLDOWN_SECONDS, DEFAULT_DEDUP_COOLDOWN_SECONDS
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=1800,
                    step=1,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_ONLY_MUSIC,
                default=defaults.get(CONF_ONLY_MUSIC, DEFAULT_ONLY_MUSIC),
            ): BooleanSelector(),
            vol.Required(
                CONF_STRICT_CONTENT_TYPE,
                default=defaults.get(
                    CONF_STRICT_CONTENT_TYPE, DEFAULT_STRICT_CONTENT_TYPE
                ),
            ): BooleanSelector(),
            vol.Required(
                CONF_REQUIRE_ARTIST,
                default=defaults.get(CONF_REQUIRE_ARTIST, DEFAULT_REQUIRE_ARTIST),
            ): BooleanSelector(),
            vol.Optional(
                CONF_IGNORED_SOURCES,
                default=defaults.get(CONF_IGNORED_SOURCES, DEFAULT_IGNORED_SOURCES),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[],
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_IGNORED_ARTISTS,
                default=defaults.get(CONF_IGNORED_ARTISTS, DEFAULT_IGNORED_ARTISTS),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[],
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_ENABLE_MUSICBRAINZ,
                default=defaults.get(
                    CONF_ENABLE_MUSICBRAINZ, DEFAULT_ENABLE_MUSICBRAINZ
                ),
            ): BooleanSelector(),
            vol.Optional(
                CONF_MUSICBRAINZ_CONTACT,
                default=defaults.get(
                    CONF_MUSICBRAINZ_CONTACT, DEFAULT_MUSICBRAINZ_CONTACT
                ),
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
            vol.Optional(
                CONF_MUSICBRAINZ_MIN_SCORE,
                default=defaults.get(
                    CONF_MUSICBRAINZ_MIN_SCORE, DEFAULT_MUSICBRAINZ_MIN_SCORE
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=50,
                    max=100,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
        }
    )


def _normalize_input(user_input: dict[str, Any]) -> dict[str, Any]:
    """Normalize selector values before storing in config entry."""
    return {
        CONF_ENTITIES: list(user_input.get(CONF_ENTITIES, [])),
        CONF_MIN_PLAY_SECONDS: int(
            user_input.get(CONF_MIN_PLAY_SECONDS, DEFAULT_MIN_PLAY_SECONDS)
        ),
        CONF_DEDUP_COOLDOWN_SECONDS: int(
            user_input.get(
                CONF_DEDUP_COOLDOWN_SECONDS, DEFAULT_DEDUP_COOLDOWN_SECONDS
            )
        ),
        CONF_ONLY_MUSIC: bool(user_input.get(CONF_ONLY_MUSIC, DEFAULT_ONLY_MUSIC)),
        CONF_STRICT_CONTENT_TYPE: bool(
            user_input.get(CONF_STRICT_CONTENT_TYPE, DEFAULT_STRICT_CONTENT_TYPE)
        ),
        CONF_REQUIRE_ARTIST: bool(
            user_input.get(CONF_REQUIRE_ARTIST, DEFAULT_REQUIRE_ARTIST)
        ),
        CONF_IGNORED_SOURCES: [
            str(item).strip()
            for item in user_input.get(CONF_IGNORED_SOURCES, [])
            if str(item).strip()
        ],
        CONF_IGNORED_ARTISTS: [
            str(item).strip()
            for item in user_input.get(CONF_IGNORED_ARTISTS, [])
            if str(item).strip()
        ],
        CONF_ENABLE_MUSICBRAINZ: bool(
            user_input.get(CONF_ENABLE_MUSICBRAINZ, DEFAULT_ENABLE_MUSICBRAINZ)
        ),
        CONF_MUSICBRAINZ_CONTACT: str(
            user_input.get(CONF_MUSICBRAINZ_CONTACT, DEFAULT_MUSICBRAINZ_CONTACT) or ""
        ).strip(),
        CONF_MUSICBRAINZ_MIN_SCORE: int(
            user_input.get(
                CONF_MUSICBRAINZ_MIN_SCORE, DEFAULT_MUSICBRAINZ_MIN_SCORE
            )
        ),
    }


class MusicTrackerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Music Tracker."""

    VERSION = 1

    def _validate_entities(self, entities: list[str]) -> dict[str, str]:
        """Validate that at least one valid entity is selected."""
        errors: dict[str, str] = {}
        if not entities:
            errors[CONF_ENTITIES] = "no_entities"
            return errors
        for entity_id in entities:
            if not entity_id.startswith(("media_player.", "sensor.")):
                errors[CONF_ENTITIES] = "invalid_entity"
                break
        return errors

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors: dict[str, str] = {}
        if user_input is not None:
            normalized = _normalize_input(user_input)
            errors = self._validate_entities(normalized[CONF_ENTITIES])
            if not errors:
                return self.async_create_entry(title=NAME, data=normalized)

        return self.async_show_form(
            step_id="user",
            data_schema=_build_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reconfiguration of an existing entry."""
        entry = self._get_reconfigure_entry()
        current = {**entry.data, **entry.options}
        errors: dict[str, str] = {}

        if user_input is not None:
            normalized = _normalize_input(user_input)
            errors = self._validate_entities(normalized[CONF_ENTITIES])
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    data=normalized,
                    options={},
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_build_schema(user_input or current),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return MusicTrackerOptionsFlow()


class MusicTrackerOptionsFlow(OptionsFlow):
    """Handle options for Music Tracker."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        current = {**self.config_entry.data, **self.config_entry.options}
        errors: dict[str, str] = {}

        if user_input is not None:
            normalized = _normalize_input(user_input)
            if not normalized[CONF_ENTITIES]:
                errors[CONF_ENTITIES] = "no_entities"
            else:
                return self.async_create_entry(title="", data=normalized)

        return self.async_show_form(
            step_id="init",
            data_schema=_build_schema(user_input or current),
            errors=errors,
        )
