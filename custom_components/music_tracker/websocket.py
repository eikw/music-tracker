"""WebSocket API commands for Music Tracker."""

from __future__ import annotations

import csv
import io
import json
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import connection as ws_connection
from homeassistant.components.websocket_api import decorators as ws_decorators
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import (
    CONF_IGNORED_ARTISTS,
    CONF_IGNORED_SOURCES,
    DEFAULT_STATISTICS_LIMIT,
    DOMAIN,
    VALID_PERIODS,
)

if TYPE_CHECKING:
    from .coordinator import MusicTrackerConfigEntry, MusicTrackerRuntimeData
    from .database import MusicTrackerDatabase


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register Music Tracker WebSocket commands."""
    websocket_api.async_register_command(hass, ws_get_catalog)
    websocket_api.async_register_command(hass, ws_get_statistics)
    websocket_api.async_register_command(hass, ws_get_plays)
    websocket_api.async_register_command(hass, ws_update_play)
    websocket_api.async_register_command(hass, ws_verify_play)
    websocket_api.async_register_command(hass, ws_delete_play)
    websocket_api.async_register_command(hass, ws_delete_flagged_plays)
    websocket_api.async_register_command(hass, ws_export_plays)
    websocket_api.async_register_command(hass, ws_backfill_musicbrainz)


def _serialize_metadata(metadata: Any) -> dict[str, Any] | None:
    """Serialize TrackMetadata for the log editor WebSocket response."""
    if metadata is None:
        return None
    return {
        "status": metadata.status,
        "recording_mbid": metadata.recording_mbid,
        "release_mbid": metadata.release_mbid,
        "artist_mbid": metadata.artist_mbid,
        "mb_title": metadata.mb_title,
        "mb_artist": metadata.mb_artist,
        "mb_album": metadata.mb_album,
        "release_year": metadata.release_year,
        "release_type": metadata.release_type,
        "artist_country": metadata.artist_country,
        "artist_type": metadata.artist_type,
        "isrc": metadata.isrc,
        "match_score": metadata.match_score,
        "disambiguation": metadata.disambiguation,
        "genres": list(metadata.genres),
    }


def _get_loaded_entry(hass: HomeAssistant) -> MusicTrackerConfigEntry | None:
    """Return the active loaded config entry, if any."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry
    return None


def _get_loaded_runtime(hass: HomeAssistant) -> MusicTrackerRuntimeData | None:
    """Return the runtime data of the active loaded config entry, if any."""
    entry = _get_loaded_entry(hass)
    if entry is not None:
        runtime: MusicTrackerRuntimeData = entry.runtime_data
        return runtime
    return None


def _append_unique_ignore(existing: list[str] | tuple[str, ...], value: str) -> tuple[list[str], bool]:
    """Append value to an ignore list if not already present (case-insensitive)."""
    cleaned = value.strip()
    if not cleaned:
        return list(existing), False
    items = [str(item).strip() for item in existing if str(item).strip()]
    if any(item.lower() == cleaned.lower() for item in items):
        return items, False
    items.append(cleaned)
    return items, True


def _get_loaded_database(hass: HomeAssistant) -> MusicTrackerDatabase | None:
    """Return the database of the active loaded config entry, if any."""
    runtime = _get_loaded_runtime(hass)
    return runtime.database if runtime is not None else None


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


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/plays",
        vol.Optional("limit", default=50): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=200)
        ),
        vol.Optional("offset", default=0): vol.All(
            vol.Coerce(int), vol.Range(min=0)
        ),
        vol.Optional("search"): vol.Any(str, None),
        vol.Optional("needs_review_only", default=False): bool,
    }
)
@ws_decorators.async_response
async def ws_get_plays(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return paginated play log entries."""
    runtime = _get_loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    database = runtime.database
    entries, total = await database.async_get_plays(
        limit=msg["limit"],
        offset=msg["offset"],
        search=msg.get("search"),
        needs_review_only=msg["needs_review_only"],
    )
    review_count = await database.async_get_review_count()
    connection.send_result(
        msg["id"],
        {
            "total": total,
            "review_count": review_count,
            "musicbrainz_enabled": bool(
                runtime.enricher is not None and runtime.enricher.enabled
            ),
            "plays": [
                {
                    "id": entry.id,
                    "played_at": entry.played_at,
                    "title": entry.title,
                    "artist": entry.artist,
                    "primary_artist": entry.primary_artist,
                    "featured": entry.featured,
                    "album": entry.album,
                    "duration_sec": entry.duration_sec,
                    "entity_id": entry.entity_id,
                    "source_app": entry.source_app,
                    "is_manual": entry.is_manual,
                    "device_name": entry.device_name,
                    "area_name": entry.area_name,
                    "parse_confidence": entry.parse_confidence,
                    "needs_review": entry.needs_review,
                    "musicbrainz": _serialize_metadata(entry.metadata),
                }
                for entry in entries
            ],
        },
    )


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/update_play",
        vol.Required("play_id"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Required("title"): str,
        vol.Optional("artist"): vol.Any(str, None),
        vol.Optional("featured"): vol.Any(str, None),
        vol.Optional("album"): vol.Any(str, None),
        vol.Optional("duration_sec"): vol.Any(
            vol.All(vol.Coerce(float), vol.Range(min=1.0, max=86400.0)), None
        ),
        vol.Optional("source_app"): vol.Any(str, None),
        vol.Optional("played_at"): vol.Any(str, None),
        vol.Optional("unsplit_artist", default=False): bool,
    }
)
@ws_decorators.async_response
async def ws_update_play(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Update an existing play entry and refresh sensors."""
    runtime = _get_loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    title = msg["title"].strip()
    if not title:
        connection.send_error(msg["id"], "invalid_title", "Title cannot be empty")
        return

    played_at = None
    raw_played_at = msg.get("played_at")
    if raw_played_at:
        played_at = dt_util.parse_datetime(str(raw_played_at))
        if played_at is None:
            connection.send_error(
                msg["id"], "invalid_played_at", "Invalid played_at timestamp"
            )
            return
        if played_at.tzinfo is None:
            played_at = played_at.replace(tzinfo=dt_util.get_default_time_zone())

    raw_artist = msg.get("artist")
    raw_album = msg.get("album")
    raw_source = msg.get("source_app")
    raw_duration = msg.get("duration_sec")

    update_kwargs: dict[str, Any] = {
        "title": title,
        "artist": raw_artist.strip()
        if isinstance(raw_artist, str) and raw_artist.strip()
        else None,
        "album": raw_album.strip()
        if isinstance(raw_album, str) and raw_album.strip()
        else None,
        "duration_sec": float(raw_duration) if raw_duration is not None else None,
        "source_app": raw_source.strip()
        if isinstance(raw_source, str) and raw_source.strip()
        else None,
        "played_at": played_at,
        "unsplit_artist": bool(msg.get("unsplit_artist", False)),
    }
    if "featured" in msg:
        raw_featured = msg.get("featured")
        update_kwargs["featured"] = (
            raw_featured.strip()
            if isinstance(raw_featured, str) and raw_featured.strip()
            else None
        )

    updated = await runtime.database.async_update_play(
        msg["play_id"],
        **update_kwargs,
    )
    if not updated:
        connection.send_error(msg["id"], "not_found", "Play entry not found")
        return

    if runtime.enricher is not None:
        await runtime.enricher.async_enqueue_play(
            play_id=msg["play_id"],
            title=title,
            artist=update_kwargs["artist"],
            album=update_kwargs["album"],
            duration_sec=update_kwargs["duration_sec"],
        )

    await runtime.coordinator.async_refresh()
    connection.send_result(msg["id"], {"updated": True})


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/delete_play",
        vol.Required("play_id"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional("ignore_source", default=False): bool,
        vol.Optional("ignore_artist", default=False): bool,
    }
)
@ws_decorators.async_response
async def ws_delete_play(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete a play entry by ID, optionally adding source/artist to ignore lists."""
    entry = _get_loaded_entry(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    runtime: MusicTrackerRuntimeData = entry.runtime_data
    ignore_source = bool(msg.get("ignore_source", False))
    ignore_artist = bool(msg.get("ignore_artist", False))

    source_app: str | None = None
    artist: str | None = None
    if ignore_source or ignore_artist:
        meta = await runtime.database.async_get_play_meta(msg["play_id"])
        if meta is None:
            connection.send_error(msg["id"], "not_found", "Play entry not found")
            return
        source_app, artist = meta

    deleted = await runtime.database.async_delete_play(msg["play_id"])
    if not deleted:
        connection.send_error(msg["id"], "not_found", "Play entry not found")
        return

    await runtime.coordinator.async_refresh()

    ignored_source_added: str | None = None
    ignored_artist_added: str | None = None
    if ignore_source or ignore_artist:
        new_options = dict(entry.options)
        changed = False
        if ignore_source and source_app:
            current_sources = new_options.get(
                CONF_IGNORED_SOURCES, entry.data.get(CONF_IGNORED_SOURCES, [])
            )
            updated_sources, added = _append_unique_ignore(current_sources, source_app)
            if added:
                new_options[CONF_IGNORED_SOURCES] = updated_sources
                ignored_source_added = source_app.strip()
                changed = True
        if ignore_artist and artist:
            current_artists = new_options.get(
                CONF_IGNORED_ARTISTS, entry.data.get(CONF_IGNORED_ARTISTS, [])
            )
            updated_artists, added = _append_unique_ignore(current_artists, artist)
            if added:
                new_options[CONF_IGNORED_ARTISTS] = updated_artists
                ignored_artist_added = artist.strip()
                changed = True
        if changed:
            hass.config_entries.async_update_entry(entry, options=new_options)

    connection.send_result(
        msg["id"],
        {
            "deleted": True,
            "ignored_source": ignored_source_added,
            "ignored_artist": ignored_artist_added,
        },
    )


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/verify_play",
        vol.Required("play_id"): vol.All(vol.Coerce(int), vol.Range(min=1)),
    }
)
@ws_decorators.async_response
async def ws_verify_play(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Mark a flagged play entry as verified and refresh sensors."""
    runtime = _get_loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    verified = await runtime.database.async_verify_play(msg["play_id"])
    if not verified:
        connection.send_error(msg["id"], "not_found", "Play entry not found")
        return

    await runtime.coordinator.async_refresh()
    connection.send_result(msg["id"], {"verified": True})


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/delete_flagged_plays",
    }
)
@ws_decorators.async_response
async def ws_delete_flagged_plays(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete all play entries flagged for review and refresh sensors."""
    runtime = _get_loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    deleted_count = await runtime.database.async_delete_flagged_plays()
    await runtime.coordinator.async_refresh()
    connection.send_result(msg["id"], {"deleted_count": deleted_count})


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/export_plays",
        vol.Optional("format", default="csv"): vol.In(["csv", "json"]),
        vol.Optional("search"): vol.Any(str, None),
        vol.Optional("needs_review_only", default=False): bool,
    }
)
@ws_decorators.async_response
async def ws_export_plays(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Export play log entries as CSV or JSON."""
    database = _get_loaded_database(hass)
    if database is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    entries, _ = await database.async_get_plays(
        limit=100_000,
        offset=0,
        search=msg.get("search"),
        needs_review_only=msg["needs_review_only"],
    )
    rows = [
        {
            "id": entry.id,
            "played_at": entry.played_at,
            "title": entry.title,
            "artist": entry.artist,
            "primary_artist": entry.primary_artist,
            "featured": entry.featured,
            "album": entry.album,
            "duration_sec": entry.duration_sec,
            "source_app": entry.source_app,
            "device_name": entry.device_name,
            "area_name": entry.area_name,
            "entity_id": entry.entity_id,
            "is_manual": entry.is_manual,
            "parse_confidence": entry.parse_confidence,
            "needs_review": entry.needs_review,
        }
        for entry in entries
    ]

    fmt: str = msg["format"]
    if fmt == "json":
        content = json.dumps(rows, ensure_ascii=False, indent=2)
    else:
        buf = io.StringIO()
        fieldnames = [
            "id",
            "played_at",
            "title",
            "artist",
            "primary_artist",
            "featured",
            "album",
            "duration_sec",
            "source_app",
            "device_name",
            "area_name",
            "entity_id",
            "is_manual",
            "parse_confidence",
            "needs_review",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        content = buf.getvalue()

    connection.send_result(
        msg["id"],
        {
            "format": fmt,
            "filename": f"music-tracker-export.{fmt}",
            "count": len(rows),
            "content": content,
        },
    )


@ws_decorators.websocket_command(
    {
        vol.Required("type"): "music_tracker/backfill_musicbrainz",
        vol.Optional("limit", default=50): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=500)
        ),
    }
)
@ws_decorators.async_response
async def ws_backfill_musicbrainz(
    hass: HomeAssistant,
    connection: ws_connection.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Queue existing unenriched plays for MusicBrainz metadata lookup."""
    runtime = _get_loaded_runtime(hass)
    if runtime is None:
        connection.send_error(msg["id"], "not_loaded", "Music Tracker is not loaded")
        return

    if runtime.enricher is None or not runtime.enricher.enabled:
        connection.send_result(msg["id"], {"queued": 0, "enabled": False})
        return

    queued = await runtime.enricher.async_backfill(limit=int(msg["limit"]))
    connection.send_result(msg["id"], {"queued": queued, "enabled": True})
