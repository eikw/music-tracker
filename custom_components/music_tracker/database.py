"""Async SQLite database layer for Music Tracker."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import aiosqlite

from .const import DEFAULT_STATISTICS_LIMIT, VALID_PERIODS

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class LastPlayedTrack:
    """Most recently recorded track."""

    played_at: str
    title: str
    artist: str | None
    album: str | None
    duration_sec: float | None
    entity_id: str
    source_app: str | None
    is_manual: bool


@dataclass(frozen=True, slots=True)
class PeriodStatistics:
    """Aggregated playback statistics for a time period."""

    period: str
    play_count: int
    total_minutes: float
    top_artists: list[dict[str, Any]]
    top_tracks: list[dict[str, Any]]
    top_albums: list[dict[str, Any]]
    top_devices: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class CatalogData:
    """Autocomplete catalog for the manual entry card."""

    artists: list[str]
    albums: list[str]
    tracks: list[dict[str, Any]]


def period_start_utc_iso(period: str, now_local: datetime) -> str | None:
    """Compute the calendar-aligned UTC ISO start timestamp for a period."""
    if period not in VALID_PERIODS:
        raise ValueError(f"Invalid period: {period}")

    if period == "all":
        return None

    day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "today":
        start_local = day_start
    elif period == "week":
        start_local = day_start - timedelta(days=day_start.weekday())
    elif period == "month":
        start_local = day_start.replace(day=1)
    else:  # year
        start_local = day_start.replace(month=1, day=1)

    return start_local.astimezone(UTC).isoformat()


class MusicTrackerDatabase:
    """Manages SQLite persistence and analytics queries."""

    def __init__(self, db_path: Path) -> None:
        """Initialize the database wrapper."""
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    @property
    def is_connected(self) -> bool:
        """Return True if the database connection is open."""
        return self._conn is not None

    def _require_conn(self) -> aiosqlite.Connection:
        """Return active connection or raise RuntimeError."""
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def async_connect(self) -> None:
        """Open SQLite connection and ensure schema exists."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.db_path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("PRAGMA synchronous=NORMAL;")
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plays (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                played_at TEXT NOT NULL,
                title TEXT NOT NULL,
                artist TEXT,
                album TEXT,
                duration_sec REAL,
                entity_id TEXT NOT NULL,
                source_app TEXT,
                is_manual INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plays_played_at ON plays(played_at);"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plays_artist_title ON plays(artist, title);"
        )
        await conn.execute(
            """
            DELETE FROM plays
            WHERE LOWER(TRIM(title)) IN ('null', 'none', 'unknown', 'unavailable', '<unknown>')
              AND (
                artist IS NULL
                OR LOWER(TRIM(artist)) IN ('', 'null', 'none', 'unknown', 'unavailable', '<unknown>')
              );
            """
        )
        await conn.commit()
        self._conn = conn

    async def async_close(self) -> None:
        """Close the SQLite connection."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def async_record_play(
        self,
        *,
        played_at: datetime,
        title: str,
        artist: str | None,
        album: str | None,
        duration_sec: float | None,
        entity_id: str,
        source_app: str | None,
        is_manual: bool = False,
    ) -> int:
        """Insert a single play event and return its row ID."""
        conn = self._require_conn()
        played_at_utc = (
            played_at.replace(tzinfo=UTC)
            if played_at.tzinfo is None
            else played_at.astimezone(UTC)
        )
        cursor = await conn.execute(
            """
            INSERT INTO plays (
                played_at, title, artist, album, duration_sec, entity_id, source_app, is_manual
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                played_at_utc.isoformat(),
                title,
                artist,
                album,
                duration_sec,
                entity_id,
                source_app,
                1 if is_manual else 0,
            ),
        )
        await conn.commit()
        return int(cursor.lastrowid or 0)

    async def async_get_last_played(self) -> LastPlayedTrack | None:
        """Return the most recently played track or None if empty."""
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT played_at, title, artist, album, duration_sec, entity_id, source_app, is_manual
            FROM plays
            ORDER BY played_at DESC, id DESC
            LIMIT 1
            """
        ) as cursor:
            row = await cursor.fetchone()

        if row is None:
            return None

        return LastPlayedTrack(
            played_at=str(row["played_at"]),
            title=str(row["title"]),
            artist=row["artist"],
            album=row["album"],
            duration_sec=row["duration_sec"],
            entity_id=str(row["entity_id"]),
            source_app=row["source_app"],
            is_manual=bool(row["is_manual"]),
        )

    async def async_get_period_statistics(
        self,
        period: str,
        now_local: datetime,
        limit: int = DEFAULT_STATISTICS_LIMIT,
    ) -> PeriodStatistics:
        """Query counts, listening time, and top lists for a period."""
        conn = self._require_conn()
        start_iso = period_start_utc_iso(period, now_local)
        where_clause = "WHERE played_at >= ?" if start_iso is not None else ""
        base_params: tuple[Any, ...] = (start_iso,) if start_iso is not None else ()

        async with conn.execute(
            f"SELECT COUNT(*) AS cnt, COALESCE(SUM(duration_sec), 0.0) AS total_sec FROM plays {where_clause}",
            base_params,
        ) as cursor:
            summary_row = await cursor.fetchone()

        play_count = int(summary_row["cnt"]) if summary_row else 0
        total_sec = float(summary_row["total_sec"]) if summary_row else 0.0

        and_prefix = f"{where_clause} AND" if where_clause else "WHERE"

        async with conn.execute(
            f"""
            SELECT artist, COUNT(*) AS plays, COALESCE(SUM(duration_sec), 0.0) AS total_sec
            FROM plays
            {and_prefix} artist IS NOT NULL AND artist != ''
            GROUP BY artist
            ORDER BY plays DESC, artist ASC
            LIMIT ?
            """,
            (*base_params, limit),
        ) as cursor:
            top_artists = [
                {
                    "artist": row["artist"],
                    "plays": int(row["plays"]),
                    "minutes": round(float(row["total_sec"]) / 60.0, 1),
                }
                async for row in cursor
            ]

        async with conn.execute(
            f"""
            SELECT title, artist, COUNT(*) AS plays
            FROM plays
            {where_clause}
            GROUP BY artist, title
            ORDER BY plays DESC, title ASC
            LIMIT ?
            """,
            (*base_params, limit),
        ) as cursor:
            top_tracks = [
                {
                    "title": row["title"],
                    "artist": row["artist"],
                    "plays": int(row["plays"]),
                }
                async for row in cursor
            ]

        async with conn.execute(
            f"""
            SELECT album, artist, COUNT(*) AS plays
            FROM plays
            {and_prefix} album IS NOT NULL AND album != ''
            GROUP BY artist, album
            ORDER BY plays DESC, album ASC
            LIMIT ?
            """,
            (*base_params, limit),
        ) as cursor:
            top_albums = [
                {
                    "album": row["album"],
                    "artist": row["artist"],
                    "plays": int(row["plays"]),
                }
                async for row in cursor
            ]

        async with conn.execute(
            f"""
            SELECT entity_id, COUNT(*) AS plays
            FROM plays
            {where_clause}
            GROUP BY entity_id
            ORDER BY plays DESC, entity_id ASC
            LIMIT ?
            """,
            (*base_params, limit),
        ) as cursor:
            top_devices = [
                {
                    "entity_id": row["entity_id"],
                    "plays": int(row["plays"]),
                }
                async for row in cursor
            ]

        return PeriodStatistics(
            period=period,
            play_count=play_count,
            total_minutes=round(total_sec / 60.0, 1),
            top_artists=top_artists,
            top_tracks=top_tracks,
            top_albums=top_albums,
            top_devices=top_devices,
        )

    async def async_get_catalog(self, artist: str | None = None) -> CatalogData:
        """Return known artists, albums, and tracks for frontend autocomplete."""
        conn = self._require_conn()

        async with conn.execute(
            """
            SELECT DISTINCT artist
            FROM plays
            WHERE artist IS NOT NULL AND artist != ''
            ORDER BY artist COLLATE NOCASE ASC
            """
        ) as cursor:
            artists = [str(row["artist"]) async for row in cursor]

        filter_clause = ""
        params: tuple[Any, ...] = ()
        if artist and artist.strip():
            filter_clause = "WHERE LOWER(artist) = LOWER(?)"
            params = (artist.strip(),)

        album_where = (
            f"{filter_clause} AND album IS NOT NULL AND album != ''"
            if filter_clause
            else "WHERE album IS NOT NULL AND album != ''"
        )
        async with conn.execute(
            f"""
            SELECT DISTINCT album
            FROM plays
            {album_where}
            ORDER BY album COLLATE NOCASE ASC
            """,
            params,
        ) as cursor:
            albums = [str(row["album"]) async for row in cursor]

        async with conn.execute(
            f"""
            SELECT title, artist, MAX(album) AS album, MAX(duration_sec) AS duration_sec, COUNT(*) AS plays
            FROM plays
            {filter_clause}
            GROUP BY LOWER(COALESCE(artist, '')), LOWER(title)
            ORDER BY plays DESC, title COLLATE NOCASE ASC
            LIMIT 500
            """,
            params,
        ) as cursor:
            tracks = [
                {
                    "title": row["title"],
                    "artist": row["artist"],
                    "album": row["album"],
                    "duration_sec": row["duration_sec"],
                    "plays": int(row["plays"]),
                }
                async for row in cursor
            ]

        return CatalogData(artists=artists, albums=albums, tracks=tracks)

    async def async_get_total_plays(self) -> int:
        """Return total number of recorded plays."""
        conn = self._require_conn()
        async with conn.execute("SELECT COUNT(*) AS cnt FROM plays") as cursor:
            row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0
