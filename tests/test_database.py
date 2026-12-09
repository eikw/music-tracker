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

    # Play 1: today (via last_notification without duration, then enriched by media_session)
    await db.async_record_play(
        played_at=now_local - timedelta(hours=1),
        title="Time",
        artist="Pink Floyd",
        album=None,
        duration_sec=None,
        entity_id="sensor.pixel_10_pro_xl_last_notification",
        source_app="YouTube Music",
        device_name="Pixel 10 Pro XL",
        area_name="Unterwegs",
    )
    enriched = await db.async_enrich_recent_play(
        title="Time",
        artist="Pink Floyd",
        album="The Dark Side of the Moon",
        duration_sec=420.0,
        content_id="ytm:time",
        device_name="Pixel 10 Pro XL",
        area_name="Unterwegs",
        since_utc=now_local - timedelta(hours=2),
    )
    assert enriched is True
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
        device_name="Plattenspieler",
        area_name="Wohnzimmer",
    )
    # Play 3: last month on the same Pixel device via media_session
    await db.async_record_play(
        played_at=datetime(2026, 11, 20, 18, 0, 0, tzinfo=berlin),
        title="Hysteria",
        artist="Muse",
        album="Absolution",
        duration_sec=227.0,
        entity_id="sensor.pixel_10_pro_xl_media_session",
        source_app="YouTube Music",
        device_name="Pixel 10 Pro XL",
        area_name="Büro",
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
    assert all_stats.top_devices[0] == {"device": "Pixel 10 Pro XL", "plays": 2}
    assert len(all_stats.top_areas) == 3

    last = await db.async_get_last_played()
    assert last is not None
    assert last.title == "Time"
    assert last.artist == "Pink Floyd"
    assert last.device_name == "Pixel 10 Pro XL"
    assert last.area_name == "Unterwegs"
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


async def test_database_list_update_and_delete_plays(tmp_path: Path) -> None:
    """Plays can be listed, searched, updated, and deleted."""
    db = MusicTrackerDatabase(tmp_path / "music_tracker.db")
    await db.async_connect()

    now = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)
    id1 = await db.async_record_play(
        played_at=now - timedelta(minutes=10),
        title="Wrong Title",
        artist="Wrong Artist",
        album=None,
        duration_sec=180.0,
        entity_id="media_player.living_room",
        source_app="YouTube",
    )
    id2 = await db.async_record_play(
        played_at=now,
        title="Time",
        artist="Pink Floyd",
        album="Dark Side",
        duration_sec=420.0,
        entity_id="media_player.living_room",
        source_app="Spotify",
    )

    entries, total = await db.async_get_plays(limit=10, offset=0)
    assert total == 2
    assert [e.id for e in entries] == [id2, id1]
    assert entries[1].primary_artist == "Wrong Artist"
    assert entries[1].featured is None

    filtered, filtered_total = await db.async_get_plays(search="Pink")
    assert filtered_total == 1
    assert filtered[0].id == id2

    updated = await db.async_update_play(
        id1,
        title="Fixed Title",
        artist="Fixed Artist",
        album="Fixed Album",
        duration_sec=200.0,
        source_app="Spotify",
        played_at=now + timedelta(minutes=5),
    )
    assert updated is True
    assert await db.async_update_play(9999, title="Nope") is False

    last = await db.async_get_last_played()
    assert last is not None
    assert last.title == "Fixed Title"
    assert last.artist == "Fixed Artist"

    assert await db.async_delete_play(id1) is True
    assert await db.async_delete_play(id1) is False
    assert await db.async_get_total_plays() == 1

    await db.async_close()


async def test_database_multi_artist_stats_catalog_and_migration(tmp_path: Path) -> None:
    """Featured and collab artists are counted individually and migrated on connect."""
    db_path = tmp_path / "multi_artist.db"
    db = MusicTrackerDatabase(db_path)
    await db.async_connect()

    now = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)
    play_id = await db.async_record_play(
        played_at=now,
        title="2002",
        artist="Sido feat. Apache 207",
        album="Ich & keine Maske",
        duration_sec=210.0,
        entity_id="media_player.living_room",
        source_app="Spotify",
    )
    await db.async_record_play(
        played_at=now + timedelta(minutes=5),
        title="Roller",
        artist="Apache 207",
        album="Treppenhaus",
        duration_sec=180.0,
        entity_id="media_player.living_room",
        source_app="Spotify",
    )

    stats = await db.async_get_period_statistics("all", now)
    assert stats.play_count == 2
    assert stats.top_artists == [
        {"artist": "Apache 207", "plays": 2, "minutes": 6.5},
        {"artist": "Sido", "plays": 1, "minutes": 3.5},
    ]

    catalog = await db.async_get_catalog(artist="Apache 207")
    assert len(catalog.tracks) == 2

    # async_get_plays returns separated primary_artist and featured
    entries, _ = await db.async_get_plays(limit=10, offset=0)
    play_entry = next(e for e in entries if e.id == play_id)
    assert play_entry.primary_artist == "Sido"
    assert play_entry.featured == "Apache 207"

    # Updating with explicit featured stores combined artist and splits roles
    await db.async_update_play(
        play_id,
        title="2002",
        artist="Sido",
        featured="Kool Savas",
        album="Ich & keine Maske",
        duration_sec=210.0,
        source_app="Spotify",
    )
    entries_upd, _ = await db.async_get_plays(limit=10, offset=0)
    play_upd = next(e for e in entries_upd if e.id == play_id)
    assert play_upd.artist == "Sido feat. Kool Savas"
    assert play_upd.primary_artist == "Sido"
    assert play_upd.featured == "Kool Savas"

    # Updating the play replaces its play_artists entries
    await db.async_update_play(
        play_id,
        title="2002",
        artist="Sido und Kool Savas",
        album="Ich & keine Maske",
        duration_sec=210.0,
        source_app="Spotify",
    )
    stats_after = await db.async_get_period_statistics("all", now)
    artists_map = {item["artist"]: item["plays"] for item in stats_after.top_artists}
    assert artists_map == {"Apache 207": 1, "Kool Savas": 1, "Sido": 1}

    # Simulate pre-migration DB by clearing play_artists and reconnecting
    conn = db._require_conn()
    await conn.execute("DELETE FROM play_artists;")
    await conn.commit()
    await db.async_close()

    await db.async_connect()
    stats_migrated = await db.async_get_period_statistics("all", now)
    assert {item["artist"]: item["plays"] for item in stats_migrated.top_artists} == {
        "Apache 207": 1,
        "Kool Savas": 1,
        "Sido": 1,
    }
    await db.async_close()


async def test_database_low_confidence_flag_statistics_and_manual_edit(
    tmp_path: Path,
) -> None:
    """Low-confidence entries are flagged, excluded from stats, and cleared on edit."""
    db = MusicTrackerDatabase(tmp_path / "flagged.db")
    await db.async_connect()

    now = datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC)
    flagged_id = await db.async_record_play(
        played_at=now,
        title="Devil Is Fine",
        artist="Zeal & Ador",
        album=None,
        duration_sec=190.0,
        entity_id="media_player.living_room",
        source_app="Spotify",
    )

    entries, total = await db.async_get_plays(limit=10, offset=0)
    assert total == 1
    assert entries[0].id == flagged_id
    assert entries[0].needs_review is True
    assert entries[0].parse_confidence < 0.5

    # Flagged entries must not be included in statistics or catalog
    stats_before = await db.async_get_period_statistics("all", now)
    assert stats_before.play_count == 0
    assert stats_before.total_minutes == 0.0
    assert stats_before.top_artists == []
    assert stats_before.top_tracks == []

    catalog_before = await db.async_get_catalog()
    assert catalog_before.artists == []
    assert catalog_before.tracks == []

    # Manual edit with unsplit_artist=True removes flag and preserves single artist
    updated = await db.async_update_play(
        flagged_id,
        title="Devil Is Fine",
        artist="Zeal & Ador",
        duration_sec=190.0,
        source_app="Spotify",
        unsplit_artist=True,
    )
    assert updated is True

    entries_after, _ = await db.async_get_plays(limit=10, offset=0)
    assert entries_after[0].needs_review is False
    assert entries_after[0].parse_confidence == 1.0
    assert entries_after[0].primary_artist == "Zeal & Ador"

    stats_after = await db.async_get_period_statistics("all", now)
    assert stats_after.play_count == 1
    assert stats_after.top_artists == [
        {"artist": "Zeal & Ador", "plays": 1, "minutes": 3.2}
    ]

    # Subsequent plays of "Zeal & Ador" are remembered as unsplit and not flagged
    second_id = await db.async_record_play(
        played_at=now + timedelta(minutes=5),
        title="Götterdämmerung",
        artist="Zeal & Ador",
        album=None,
        duration_sec=180.0,
        entity_id="media_player.living_room",
        source_app="Spotify",
    )
    entries_second, _ = await db.async_get_plays(limit=10, offset=0)
    second_entry = next(e for e in entries_second if e.id == second_id)
    assert second_entry.needs_review is False
    assert second_entry.primary_artist == "Zeal & Ador"

    # Unidentified desktop playback with YouTube-style video metadata is flagged
    yt_id_1 = await db.async_record_play(
        played_at=now + timedelta(minutes=10),
        title="REVED, AHHHHHH...",
        artist="Jay Jay Riddle",
        album=None,
        duration_sec=1339.0,
        entity_id="media_player.desktop",
        source_app=None,
    )
    yt_id_2 = await db.async_record_play(
        played_at=now + timedelta(minutes=15),
        title="UPDATE ZUR PAARTHERAPIE auf unserem Kanal",
        artist="eliasundmickaVOD",
        album=None,
        duration_sec=50.0,
        entity_id="media_player.desktop",
        source_app=None,
    )
    entries_yt, _ = await db.async_get_plays(limit=10, offset=0)
    by_id = {e.id: e for e in entries_yt}
    assert by_id[yt_id_1].needs_review is True
    assert by_id[yt_id_2].needs_review is True
    stats_with_yt = await db.async_get_period_statistics("all", now)
    assert stats_with_yt.play_count == 2  # only the 2 verified Zeal & Ador plays

    # YouTube / browser podcast entries are also flagged even when source_app is set
    yt_doom_id = await db.async_record_play(
        played_at=now + timedelta(minutes=20),
        title="Der Mann, der Gott wurde",
        artist="Die GANZE Wahrheit über DOCTOR DOOM",
        album=None,
        duration_sec=3612.0,
        entity_id="media_player.phone",
        source_app="com.google.android.youtube",
    )
    chrome_pod_id = await db.async_record_play(
        played_at=now + timedelta(minutes=25),
        title="Ich hasse mein Android Handy | Listen to the Podcast on Spotify",
        artist="#295",
        album=None,
        duration_sec=5086.0,
        entity_id="media_player.phone",
        source_app="com.android.chrome",
    )
    desktop_short_id = await db.async_record_play(
        played_at=now + timedelta(minutes=30),
        title="PITBULL Terrier 🦊🐰❤️ #Zootopia",
        artist="Halcybella",
        album=None,
        duration_sec=14.0,
        entity_id="media_player.desktop",
        source_app=None,
    )
    entries_extra, _ = await db.async_get_plays(limit=10, offset=0)
    by_id_extra = {e.id: e for e in entries_extra}
    assert by_id_extra[yt_doom_id].needs_review is True
    assert by_id_extra[chrome_pod_id].needs_review is True
    assert by_id_extra[desktop_short_id].needs_review is True

    # needs_review_only filter and review_count
    assert await db.async_get_review_count() == 5
    flagged_only, flagged_total = await db.async_get_plays(
        limit=10, offset=0, needs_review_only=True
    )
    assert flagged_total == 5
    assert all(e.needs_review for e in flagged_only)

    flagged_search, flagged_search_total = await db.async_get_plays(
        limit=10, offset=0, search="Podcast", needs_review_only=True
    )
    assert flagged_search_total == 1
    assert flagged_search[0].id == chrome_pod_id

    # Verify one flagged entry without editing its metadata
    assert await db.async_verify_play(desktop_short_id) is True
    assert await db.async_get_review_count() == 4

    # Batch-delete all remaining flagged entries
    deleted_flagged = await db.async_delete_flagged_plays()
    assert deleted_flagged == 4
    assert await db.async_get_review_count() == 0

    await db.async_close()
