"""The Music Tracker integration."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import voluptuous as vol
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import (
    area_registry as ar,
)
from homeassistant.helpers import (
    config_validation as cv,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ALBUM,
    ATTR_ARTIST,
    ATTR_DURATION_SEC,
    ATTR_FEATURED,
    ATTR_LIMIT,
    ATTR_PERIOD,
    ATTR_PLAY_ID,
    ATTR_PLAYED_AT,
    ATTR_SOURCE_NAME,
    ATTR_TITLE,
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
    DB_FILENAME,
    DEFAULT_DEDUP_COOLDOWN_SECONDS,
    DEFAULT_ENABLE_MUSICBRAINZ,
    DEFAULT_MANUAL_SOURCE,
    DEFAULT_MIN_PLAY_SECONDS,
    DEFAULT_MUSICBRAINZ_CONTACT,
    DEFAULT_MUSICBRAINZ_MIN_SCORE,
    DEFAULT_ONLY_MUSIC,
    DEFAULT_REQUIRE_ARTIST,
    DEFAULT_STATISTICS_LIMIT,
    DEFAULT_STRICT_CONTENT_TYPE,
    DOMAIN,
    FRONTEND_URL_PATH,
    SERVICE_BACKFILL_MUSICBRAINZ,
    SERVICE_DELETE_PLAY,
    SERVICE_GET_STATISTICS,
    SERVICE_LOG_PLAY,
    SERVICE_UPDATE_PLAY,
    VALID_PERIODS,
    VERSION,
)
from .coordinator import (
    MusicTrackerConfigEntry,
    MusicTrackerCoordinator,
    MusicTrackerRuntimeData,
)
from .database import MusicTrackerDatabase
from .musicbrainz import MusicBrainzClient, MusicBrainzEnricher, build_user_agent
from .normalizer import NormalizedPlayback, normalize_state
from .tracker import MusicTracker, TrackerConfig
from .websocket import async_register_websocket_commands

if TYPE_CHECKING:
    from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

GET_STATISTICS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_PERIOD, default="month"): vol.In(VALID_PERIODS),
        vol.Optional(ATTR_LIMIT, default=DEFAULT_STATISTICS_LIMIT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=100)
        ),
    }
)

LOG_PLAY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TITLE): cv.string,
        vol.Optional(ATTR_ARTIST): vol.Any(cv.string, None),
        vol.Optional(ATTR_ALBUM): vol.Any(cv.string, None),
        vol.Optional(ATTR_DURATION_SEC): vol.Any(
            vol.All(vol.Coerce(float), vol.Range(min=1.0, max=86400.0)), None
        ),
        vol.Optional(ATTR_SOURCE_NAME, default=DEFAULT_MANUAL_SOURCE): cv.string,
        vol.Optional(ATTR_PLAYED_AT): vol.Any(datetime, cv.string, None),
    }
)

BACKFILL_MUSICBRAINZ_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_LIMIT, default=50): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=500)
        ),
    }
)

UPDATE_PLAY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PLAY_ID): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Required(ATTR_TITLE): cv.string,
        vol.Optional(ATTR_ARTIST): vol.Any(cv.string, None),
        vol.Optional(ATTR_FEATURED): vol.Any(cv.string, None),
        vol.Optional(ATTR_ALBUM): vol.Any(cv.string, None),
        vol.Optional(ATTR_DURATION_SEC): vol.Any(
            vol.All(vol.Coerce(float), vol.Range(min=1.0, max=86400.0)), None
        ),
        vol.Optional(ATTR_SOURCE_NAME): vol.Any(cv.string, None),
        vol.Optional(ATTR_PLAYED_AT): vol.Any(datetime, cv.string, None),
    }
)

BACKFILL_MUSICBRAINZ_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_LIMIT, default=50): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=500)
        ),
    }
)

DELETE_PLAY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PLAY_ID): vol.All(vol.Coerce(int), vol.Range(min=1)),
    }
)


def _parse_played_at_utc(raw_played_at: Any) -> datetime:
    """Parse a datetime or ISO string into a UTC datetime."""
    if isinstance(raw_played_at, datetime):
        return (
            raw_played_at.replace(tzinfo=dt_util.get_default_time_zone())
            if raw_played_at.tzinfo is None
            else raw_played_at
        ).astimezone(UTC)

    parsed = dt_util.parse_datetime(str(raw_played_at))
    if parsed is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_played_at",
        )
    return (
        parsed.replace(tzinfo=dt_util.get_default_time_zone())
        if parsed.tzinfo is None
        else parsed
    ).astimezone(UTC)


def _get_loaded_runtime(hass: HomeAssistant) -> MusicTrackerRuntimeData:
    """Return runtime data for the active loaded config entry."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data  # type: ignore[no-any-return]
    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="not_loaded",
    )


def _merged_config(entry: MusicTrackerConfigEntry) -> dict[str, Any]:
    """Merge entry data and options."""
    return {**entry.data, **entry.options}


def _build_tracker_config(entry: MusicTrackerConfigEntry) -> TrackerConfig:
    """Create TrackerConfig from config entry data/options."""
    cfg = _merged_config(entry)
    return TrackerConfig(
        min_play_seconds=int(cfg.get(CONF_MIN_PLAY_SECONDS, DEFAULT_MIN_PLAY_SECONDS)),
        dedup_cooldown_seconds=int(
            cfg.get(CONF_DEDUP_COOLDOWN_SECONDS, DEFAULT_DEDUP_COOLDOWN_SECONDS)
        ),
        only_music=bool(cfg.get(CONF_ONLY_MUSIC, DEFAULT_ONLY_MUSIC)),
        strict_content_type=bool(
            cfg.get(CONF_STRICT_CONTENT_TYPE, DEFAULT_STRICT_CONTENT_TYPE)
        ),
        require_artist=bool(cfg.get(CONF_REQUIRE_ARTIST, DEFAULT_REQUIRE_ARTIST)),
        ignored_sources=tuple(cfg.get(CONF_IGNORED_SOURCES, ())),
        ignored_artists=tuple(cfg.get(CONF_IGNORED_ARTISTS, ())),
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up global Music Tracker services, WebSocket API, and frontend card."""
    async_register_websocket_commands(hass)

    frontend_file = Path(__file__).parent / "frontend" / "music-tracker-card.js"
    if getattr(hass, "http", None) is not None and frontend_file.exists():
        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(
                    FRONTEND_URL_PATH,
                    str(frontend_file),
                    cache_headers=False,
                )
            ]
        )
    if "frontend" in hass.config.components:
        add_extra_js_url(hass, f"{FRONTEND_URL_PATH}?v={VERSION}")

    async def _handle_get_statistics(call: ServiceCall) -> ServiceResponse:
        runtime = _get_loaded_runtime(hass)
        period = str(call.data.get(ATTR_PERIOD, "month"))
        if period not in VALID_PERIODS:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_period",
                translation_placeholders={"period": period},
            )
        limit = int(call.data.get(ATTR_LIMIT, DEFAULT_STATISTICS_LIMIT))
        try:
            stats = await runtime.database.async_get_period_statistics(
                period, dt_util.now(), limit=limit
            )
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="database_error",
            ) from err

        return cast(
            "ServiceResponse",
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

    async def _handle_log_play(call: ServiceCall) -> None:
        runtime = _get_loaded_runtime(hass)
        title = str(call.data.get(ATTR_TITLE, "")).strip()
        if not title:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="missing_title",
            )

        raw_artist = call.data.get(ATTR_ARTIST)
        artist = str(raw_artist).strip() if raw_artist else None
        raw_album = call.data.get(ATTR_ALBUM)
        album = str(raw_album).strip() if raw_album else None
        raw_duration = call.data.get(ATTR_DURATION_SEC)
        duration_sec = float(raw_duration) if raw_duration is not None else None
        raw_source = call.data.get(ATTR_SOURCE_NAME)
        source_name = (
            str(raw_source).strip() if raw_source else DEFAULT_MANUAL_SOURCE
        ) or DEFAULT_MANUAL_SOURCE

        raw_played_at = call.data.get(ATTR_PLAYED_AT)
        played_at = (
            dt_util.utcnow()
            if raw_played_at is None
            else _parse_played_at_utc(raw_played_at)
        )

        try:
            play_id = await runtime.database.async_record_play(
                played_at=played_at,
                title=title,
                artist=artist or None,
                album=album or None,
                duration_sec=duration_sec,
                entity_id=f"manual:{source_name}",
                source_app=source_name,
                is_manual=True,
                device_name=source_name,
            )
            if runtime.enricher is not None:
                await runtime.enricher.async_enqueue_play(
                    play_id=play_id,
                    title=title,
                    artist=artist or None,
                    album=album or None,
                    duration_sec=duration_sec,
                )
            await runtime.coordinator.async_request_refresh()
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="database_error",
            ) from err

    async def _handle_update_play(call: ServiceCall) -> None:
        runtime = _get_loaded_runtime(hass)
        play_id = int(call.data[ATTR_PLAY_ID])
        title = str(call.data.get(ATTR_TITLE, "")).strip()
        if not title:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="missing_title",
            )

        raw_artist = call.data.get(ATTR_ARTIST)
        artist = str(raw_artist).strip() if raw_artist else None
        raw_album = call.data.get(ATTR_ALBUM)
        album = str(raw_album).strip() if raw_album else None
        raw_duration = call.data.get(ATTR_DURATION_SEC)
        duration_sec = float(raw_duration) if raw_duration is not None else None
        raw_source = call.data.get(ATTR_SOURCE_NAME)
        source_app = str(raw_source).strip() if raw_source else None
        raw_played_at = call.data.get(ATTR_PLAYED_AT)
        played_at = (
            _parse_played_at_utc(raw_played_at) if raw_played_at is not None else None
        )

        update_kwargs: dict[str, Any] = {
            "title": title,
            "artist": artist or None,
            "album": album or None,
            "duration_sec": duration_sec,
            "source_app": source_app or None,
            "played_at": played_at,
        }
        if ATTR_FEATURED in call.data:
            raw_featured = call.data.get(ATTR_FEATURED)
            update_kwargs["featured"] = (
                str(raw_featured).strip() if raw_featured else None
            )

        try:
            updated = await runtime.database.async_update_play(
                play_id,
                **update_kwargs,
            )
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="database_error",
            ) from err

        if not updated:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="play_not_found",
                translation_placeholders={"play_id": str(play_id)},
            )

        await runtime.coordinator.async_refresh()

    async def _handle_delete_play(call: ServiceCall) -> None:
        runtime = _get_loaded_runtime(hass)
        play_id = int(call.data[ATTR_PLAY_ID])

        try:
            deleted = await runtime.database.async_delete_play(play_id)
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="database_error",
            ) from err

        if not deleted:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="play_not_found",
                translation_placeholders={"play_id": str(play_id)},
            )

        await runtime.coordinator.async_refresh()

    async def _handle_backfill_musicbrainz(call: ServiceCall) -> ServiceResponse:
        runtime = _get_loaded_runtime(hass)
        limit = int(call.data.get(ATTR_LIMIT, 50))
        if runtime.enricher is None or not runtime.enricher.enabled:
            return {"queued": 0, "enabled": False}
        queued = await runtime.enricher.async_backfill(limit=limit)
        return {"queued": queued, "enabled": True}

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_STATISTICS,
        _handle_get_statistics,
        schema=GET_STATISTICS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_PLAY,
        _handle_log_play,
        schema=LOG_PLAY_SCHEMA,
        supports_response=SupportsResponse.NONE,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_PLAY,
        _handle_update_play,
        schema=UPDATE_PLAY_SCHEMA,
        supports_response=SupportsResponse.NONE,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DELETE_PLAY,
        _handle_delete_play,
        schema=DELETE_PLAY_SCHEMA,
        supports_response=SupportsResponse.NONE,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_BACKFILL_MUSICBRAINZ,
        _handle_backfill_musicbrainz,
        schema=BACKFILL_MUSICBRAINZ_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


def _resolve_device_and_area(
    hass: HomeAssistant, entity_id: str
) -> tuple[str | None, str | None]:
    """Resolve friendly device name and area name for a Home Assistant entity."""
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    area_reg = ar.async_get(hass)

    ent_entry = ent_reg.async_get(entity_id)
    device_name: str | None = None
    area_id: str | None = None

    if ent_entry is not None:
        area_id = ent_entry.area_id
        if ent_entry.device_id is not None:
            device = dev_reg.async_get(ent_entry.device_id)
            if device is not None:
                device_name = device.name_by_user or device.name
                if area_id is None:
                    area_id = device.area_id

    if device_name is None:
        state = hass.states.get(entity_id)
        if state is not None and state.name:
            device_name = state.name

    area_name: str | None = None
    if area_id is not None:
        area = area_reg.async_get_area(area_id)
        if area is not None:
            area_name = area.name

    return device_name, area_name


async def async_setup_entry(hass: HomeAssistant, entry: MusicTrackerConfigEntry) -> bool:
    """Set up Music Tracker from a config entry."""
    db_path = Path(hass.config.path(DB_FILENAME))
    database = MusicTrackerDatabase(db_path)
    try:
        await database.async_connect()
    except Exception as err:
        raise ConfigEntryNotReady(
            f"Unable to initialize Music Tracker database: {err}"
        ) from err

    coordinator = MusicTrackerCoordinator(hass, entry, database)
    merged = _merged_config(entry)
    mb_enabled = bool(merged.get(CONF_ENABLE_MUSICBRAINZ, DEFAULT_ENABLE_MUSICBRAINZ))
    mb_contact = str(merged.get(CONF_MUSICBRAINZ_CONTACT, DEFAULT_MUSICBRAINZ_CONTACT) or "")
    mb_min_score = int(merged.get(CONF_MUSICBRAINZ_MIN_SCORE, DEFAULT_MUSICBRAINZ_MIN_SCORE))
    mb_client = MusicBrainzClient(
        async_get_clientsession(hass),
        user_agent=build_user_agent(mb_contact),
    )
    enricher = MusicBrainzEnricher(
        database=database,
        client=mb_client,
        enabled=mb_enabled,
        min_score=mb_min_score,
    )

    async def _on_scrobble(playback: NormalizedPlayback, played_at: datetime) -> None:
        if not playback.title:
            return
        target_entity = playback.active_child_entity_id or playback.entity_id
        device_name, area_name = _resolve_device_and_area(hass, target_entity)
        play_id = await database.async_record_play(
            played_at=played_at,
            title=playback.title,
            artist=playback.artist,
            album=playback.album,
            duration_sec=playback.duration_sec,
            entity_id=playback.entity_id,
            source_app=playback.source_app,
            is_manual=False,
            device_name=device_name,
            area_name=area_name,
            content_id=playback.content_id,
            parse_confidence=playback.parse_confidence,
        )
        await enricher.async_enqueue_play(
            play_id=play_id,
            title=playback.title,
            artist=playback.artist,
            album=playback.album,
            duration_sec=playback.duration_sec,
        )
        await coordinator.async_request_refresh()

    async def _on_duplicate(playback: NormalizedPlayback, played_at: datetime) -> None:
        if not playback.title:
            return
        target_entity = playback.active_child_entity_id or playback.entity_id
        device_name, area_name = _resolve_device_and_area(hass, target_entity)
        cooldown_sec = _build_tracker_config(entry).dedup_cooldown_seconds
        since_utc = played_at - timedelta(seconds=max(cooldown_sec, 60))
        enriched = await database.async_enrich_recent_play(
            title=playback.title,
            artist=playback.artist,
            album=playback.album,
            duration_sec=playback.duration_sec,
            content_id=playback.content_id,
            device_name=device_name,
            area_name=area_name,
            since_utc=since_utc,
        )
        if enriched:
            await coordinator.async_request_refresh()

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        _build_tracker_config(entry),
        on_duplicate=_on_duplicate,
    )

    entry.runtime_data = MusicTrackerRuntimeData(
        database=database,
        tracker=tracker,
        coordinator=coordinator,
        enricher=enricher,
    )

    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await database.async_close()
        raise

    watched_entities: list[str] = list(_merged_config(entry).get(CONF_ENTITIES, []))

    async def _handle_state_change(event: Event[EventStateChangedData]) -> None:
        new_state = event.data.get("new_state")
        normalized = normalize_state(new_state)
        if normalized is not None:
            await tracker.handle_playback(normalized)

    if watched_entities:
        entry.async_on_unload(
            async_track_state_change_event(hass, watched_entities, _handle_state_change)
        )
        for entity_id in watched_entities:
            normalized = normalize_state(hass.states.get(entity_id))
            if normalized is not None and normalized.is_playing:
                await tracker.handle_playback(normalized)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: MusicTrackerConfigEntry
) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: MusicTrackerConfigEntry
) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    entry.runtime_data.tracker.stop()
    if entry.runtime_data.enricher is not None:
        await entry.runtime_data.enricher.stop()
    await entry.runtime_data.database.async_close()
    return unload_ok
