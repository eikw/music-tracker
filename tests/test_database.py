"""Unit tests for the async SQLite database layer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from custom_components.music_tracker.database import (
    MusicTrackerDatabase,
    period_start_utc_iso,
)

if TYPE_CHECKING:
    from pathlib import Path


async def test_database_record_and_statistics(tmp_path: Path) -> None:
    """Recording plays updates period statistics, last played, and catalog."""
    db = MusicTrackerDatabase(tmp_path / "music_tracker.db")
    await db.async_connect()

    berlin = ZoneInfo("Europe/Berlin")
    # Wednesday 2026-12-09 14:00:00+01:00
    now_local = datetime(2026, 12, 9, 14, 0, 0, tzinfo=berlin)

    # Play 1: today
    await db.async_record_play(
        played_at=now_local - timedelta(hours=1),
        title="Time",
        artist="Pink Floyd",
        album="The Dark Side of the Moon",
        duration_sec=420.0,
        entity_id="media_player.living_room",
        source_app="Spotify",
    )
    # Play 2: earlier this week (Monday)
    await db.async_record_play(
        played_at=now_local - timedelta(days=2),
        title="Money",
        artist="Pink Floyd",
        album="The Dark Side of the Moon",
        duration_sec=360.0,
        entity_id="manual:Plattenspieler",
        source_app="Plattenspieler",
        is_manual=True,
    )
    # Play 3: last month
    await db.async_record_play(
        played_at=datetime(2026, 11, 20, 18, 0, 0, tzinfo=berlin),
        title="Hysteria",
        artist="Muse",
        album="Absolution",
        duration_sec=227.0,
        entity_id="sensor.pixel_10_pro_xl_media_session",
        source_app="YouTube Music",
    )

    today_stats = await db.async_get_period_statistics("today", now_local)
    assert today_stats.play_count == 1
    assert today_stats.total_minutes == 7.0
    assert today_stats.top_artists == [{"artist": "Pink Floyd", "plays": 1, "minutes": 7.0}]

    week_stats = await db.async_get_period_statistics("week", now_local)
    assert week_stats.play_count == 2
    assert week_stats.total_minutes == 13.0

    all_stats = await db.async_get_period_statistics("all", now_local)
    assert all_stats.play_count == 3
    assert len(all_stats.top_artists) == 2
    assert all_stats.top_artists[0]["artist"] == "Pink Floyd"

    last = await db.async_get_last_played()
    assert last is not None
    assert last.title == "Time"
    assert last.artist == "Pink Floyd"
    assert last.is_manual is False

    catalog_all = await db.async_get_catalog()
    assert catalog_all.artists == ["Muse", "Pink Floyd"]
    assert len(catalog_all.tracks) == 3

    catalog_pink = await db.async_get_catalog(artist="pink floyd")
    assert len(catalog_pink.tracks) == 2
    assert catalog_pink.albums == ["The Dark Side of the Moon"]

    assert await db.async_get_total_plays() == 3
    await db.async_close()


def test_period_start_calendar_alignment() -> None:
    """Calendar boundaries align to local midnight, Monday, 1st of month, Jan 1."""
    berlin = ZoneInfo("Europe/Berlin")
    now_local = datetime(2026, 12, 9, 15, 30, 0, tzinfo=berlin)  # Wednesday

    today_utc = period_start_utc_iso("today", now_local)
    week_utc = period_start_utc_iso("week", now_local)
    month_utc = period_start_utc_iso("month", now_local)
    year_utc = period_start_utc_iso("year", now_local)
    all_utc = period_start_utc_iso("all", now_local)

    assert today_utc == datetime(2026, 12, 8, 23, 0, 0, tzinfo=UTC).isoformat()
    assert week_utc == datetime(2026, 12, 6, 23, 0, 0, tzinfo=UTC).isoformat()
    assert month_utc == datetime(2026, 11, 30, 23, 0, 0, tzinfo=UTC).isoformat()
    assert year_utc == datetime(2025, 12, 31, 23, 0, 0, tzinfo=UTC).isoformat()
    assert all_utc is None
