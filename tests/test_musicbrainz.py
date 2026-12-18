"""Tests for MusicBrainz client, disambiguation, database caching, and backfill."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

if TYPE_CHECKING:
    from pathlib import Path

from custom_components.music_tracker.database import (
    MusicTrackerDatabase,
    build_metadata_lookup_key,
)
from custom_components.music_tracker.musicbrainz import (
    MusicBrainzClient,
    MusicBrainzEnricher,
    build_recording_query,
    extract_release_year,
    pick_best_release,
    score_candidate,
)


def test_build_recording_query_and_year() -> None:
    """Lucene special characters are escaped and release years are parsed."""
    query = build_recording_query(
        'Hello (Live) / "Edit"',
        "Artist + Band",
        "Album: Vol. 1",
    )
    assert 'recording:"Hello \\(Live\\) \\/  Edit"' in query
    assert 'artist:"Artist \\+ Band"' in query
    assert 'release:"Album\\: Vol. 1"' in query

    assert extract_release_year("2013-05-17") == 2013
    assert extract_release_year("1999") == 1999
    assert extract_release_year("invalid") is None
    assert extract_release_year(None) is None


def test_score_candidate_disambiguates_duration_and_release() -> None:
    """Duration match and official album releases break ties cleanly."""
    radio_edit = {
        "id": "rec-radio",
        "score": 92,
        "length": 210_000,
        "releases": [
            {
                "status": "Official",
                "date": "2020-01-10",
                "release-group": {"primary-type": "Album"},
            }
        ],
    }
    live_version = {
        "id": "rec-live",
        "score": 95,
        "length": 360_000,
        "releases": [
            {
                "status": "Bootleg",
                "date": "2021-06-01",
                "release-group": {"primary-type": "Album"},
            }
        ],
    }

    radio_score = score_candidate(radio_edit, duration_sec=212.0, min_score=85)
    live_score = score_candidate(live_version, duration_sec=212.0, min_score=85)
    assert radio_score is not None
    assert live_score is not None
    assert radio_score > live_score

    below_min = score_candidate({"score": 70}, duration_sec=200.0, min_score=85)
    assert below_min is None


def test_pick_best_release_prefers_official_earliest_album() -> None:
    """Official studio album with earliest date wins over compilation/bootleg."""
    releases = [
        {
            "id": "rel-comp",
            "title": "Greatest Hits",
            "status": "Official",
            "date": "2022-01-01",
            "release-group": {
                "primary-type": "Album",
                "secondary-types": ["Compilation"],
                "first-release-date": "2022-01-01",
            },
        },
        {
            "id": "rel-boot",
            "title": "Bootleg Live",
            "status": "Bootleg",
            "date": "2010-01-01",
            "release-group": {
                "primary-type": "Album",
                "first-release-date": "2010-01-01",
            },
        },
        {
            "id": "rel-orig",
            "title": "Random Access Memories",
            "status": "Official",
            "date": "2013-05-17",
            "release-group": {
                "primary-type": "Album",
                "first-release-date": "2013-05-17",
            },
        },
    ]
    best = pick_best_release(releases)
    assert best is not None
    assert best["id"] == "rel-orig"


async def test_client_lookup_extracts_metadata() -> None:
    """Client performs search + detail lookup and extracts genres/artist/release info."""
    client = MusicBrainzClient(
        session=MagicMock(),
        user_agent="TestAgent/1.0",
        min_interval_sec=0.0,
    )

    search_payload: dict[str, Any] = {
        "recordings": [
            {
                "id": "mbid-rec-1",
                "score": 98,
                "title": "Get Lucky",
                "length": 248000,
                "artist-credit": [
                    {
                        "name": "Daft Punk",
                        "joinphrase": " feat. ",
                        "artist": {"id": "mbid-art-1", "name": "Daft Punk"},
                    },
                    {
                        "name": "Pharrell Williams",
                        "artist": {"id": "mbid-art-2", "name": "Pharrell Williams"},
                    },
                ],
                "releases": [
                    {
                        "id": "mbid-rel-1",
                        "title": "Random Access Memories",
                        "status": "Official",
                        "date": "2013-05-17",
                        "release-group": {
                            "primary-type": "Album",
                            "first-release-date": "2013-05-17",
                        },
                    }
                ],
            }
        ]
    }
    detail_payload: dict[str, Any] = {
        "id": "mbid-rec-1",
        "title": "Get Lucky",
        "disambiguation": "radio edit",
        "artist-credit": [
            {
                "name": "Daft Punk",
                "joinphrase": " feat. ",
                "artist": {
                    "id": "mbid-art-1",
                    "name": "Daft Punk",
                    "country": "FR",
                    "type": "Group",
                },
            },
            {
                "name": "Pharrell Williams",
                "artist": {
                    "id": "mbid-art-2",
                    "name": "Pharrell Williams",
                    "country": "US",
                    "type": "Person",
                },
            },
        ],
        "releases": search_payload["recordings"][0]["releases"],
        "genres": [
            {"name": "disco", "count": 12},
            {"name": "electronic", "count": 9},
        ],
        "isrcs": ["USQX91300108"],
    }

    client._get_json = AsyncMock(side_effect=[search_payload, detail_payload])  # type: ignore[method-assign]

    result = await client.async_lookup_track(
        title="Get Lucky",
        artist="Daft Punk",
        duration_sec=248.0,
    )

    assert result.status == "matched"
    assert result.recording_mbid == "mbid-rec-1"
    assert result.release_mbid == "mbid-rel-1"
    assert result.artist_mbid == "mbid-art-1"
    assert result.mb_artist == "Daft Punk feat. Pharrell Williams"
    assert result.mb_album == "Random Access Memories"
    assert result.release_year == 2013
    assert result.release_type == "Album"
    assert result.artist_country == "FR"
    assert result.artist_type == "Group"
    assert result.isrc == "USQX91300108"
    assert result.match_score == 98
    assert result.disambiguation == "radio edit"
    assert result.genres == [("disco", 12), ("electronic", 9)]


async def test_client_marks_low_confidence_tie_ambiguous() -> None:
    """Two distinct recordings tied closely below 90 without duration are ambiguous."""
    client = MusicBrainzClient(
        session=MagicMock(),
        user_agent="TestAgent/1.0",
        min_interval_sec=0.0,
    )
    client._get_json = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "recordings": [
                {"id": "rec-a", "score": 87, "releases": []},
                {"id": "rec-b", "score": 86, "releases": []},
            ]
        }
    )
    result = await client.async_lookup_track(
        title="Intro",
        artist="Unknown",
        duration_sec=None,
        min_score=85,
    )
    assert result.status == "ambiguous"


async def test_database_metadata_and_enricher_backfill(tmp_path: Path) -> None:
    """Database persists metadata, links matching plays, and enricher caches/backfills."""
    db = MusicTrackerDatabase(tmp_path / "test.db")
    await db.async_connect()
    try:
        now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
        play1 = await db.async_record_play(
            played_at=now,
            title="Get Lucky",
            artist="Daft Punk",
            album="Random Access Memories",
            duration_sec=248.0,
            entity_id="media_player.living_room",
            source_app="Spotify",
        )
        play2 = await db.async_record_play(
            played_at=now,
            title="Get Lucky",
            artist="Daft Punk",
            album="Random Access Memories",
            duration_sec=248.0,
            entity_id="media_player.kitchen",
            source_app="Spotify",
        )

        needing = await db.async_get_plays_needing_metadata(limit=10)
        assert len(needing) == 1  # Deduplicated by normalized (artist, title)

        client = MusicBrainzClient(
            session=MagicMock(),
            user_agent="TestAgent/1.0",
            min_interval_sec=0.0,
        )
        client._get_json = AsyncMock(  # type: ignore[method-assign]
            side_effect=[
                {
                    "recordings": [
                        {
                            "id": "mbid-rec-1",
                            "score": 99,
                            "title": "Get Lucky",
                            "length": 248000,
                            "artist-credit": [
                                {
                                    "name": "Daft Punk",
                                    "artist": {"id": "mbid-art-1", "name": "Daft Punk"},
                                }
                            ],
                            "releases": [
                                {
                                    "id": "mbid-rel-1",
                                    "title": "Random Access Memories",
                                    "status": "Official",
                                    "date": "2013-05-17",
                                    "release-group": {
                                        "primary-type": "Album",
                                        "first-release-date": "2013-05-17",
                                    },
                                }
                            ],
                        }
                    ]
                },
                {
                    "id": "mbid-rec-1",
                    "title": "Get Lucky",
                    "artist-credit": [
                        {
                            "name": "Daft Punk",
                            "artist": {
                                "id": "mbid-art-1",
                                "name": "Daft Punk",
                                "country": "FR",
                                "type": "Group",
                            },
                        }
                    ],
                    "releases": [
                        {
                            "id": "mbid-rel-1",
                            "title": "Random Access Memories",
                            "status": "Official",
                            "date": "2013-05-17",
                            "release-group": {
                                "primary-type": "Album",
                                "first-release-date": "2013-05-17",
                            },
                        }
                    ],
                    "genres": [{"name": "disco", "count": 10}],
                    "isrcs": ["USQX91300108"],
                },
            ]
        )

        enricher = MusicBrainzEnricher(
            database=db,
            client=client,
            enabled=True,
            min_score=85,
        )
        queued = await enricher.async_backfill(limit=10)
        assert queued == 1

        # Wait for worker to finish processing the queue
        await asyncio.wait_for(enricher._queue.join(), timeout=2.0)
        await enricher.stop()

        plays, total = await db.async_get_plays(limit=10)
        assert total == 2
        for entry in plays:
            assert entry.id in (play1, play2)
            assert entry.metadata is not None
            assert entry.metadata.status == "matched"
            assert entry.metadata.release_year == 2013
            assert entry.metadata.artist_country == "FR"
            assert entry.metadata.genres == ("disco",)

        # Subsequent play of the same track hits cache without calling API again
        play3 = await db.async_record_play(
            played_at=now,
            title="Get Lucky",
            artist="Daft Punk",
            album=None,
            duration_sec=248.0,
            entity_id="media_player.office",
            source_app="Spotify",
        )
        await enricher.async_enqueue_play(
            play_id=play3,
            title="Get Lucky",
            artist="Daft Punk",
        )
        assert client._get_json.call_count == 2  # Still only the initial search + detail

        cached = await db.async_get_track_metadata(
            build_metadata_lookup_key("Daft Punk", "Get Lucky")
        )
        assert cached is not None
        assert cached.recording_mbid == "mbid-rec-1"
    finally:
        await db.async_close()
