"""Async SQLite database layer for Music Tracker."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from typing import TYPE_CHECKING, Any

import aiosqlite

from .const import (
    DEFAULT_STATISTICS_LIMIT,
    LOW_CONFIDENCE_THRESHOLD,
    VALID_PERIODS,
)
from .normalizer import compute_metadata_confidence, split_artists_with_confidence

if TYPE_CHECKING:
    from pathlib import Path


class _Unset(Enum):
    """Sentinel for omitted optional update arguments."""

    TOKEN = auto()


_UNSET = _Unset.TOKEN


@dataclass(frozen=True, slots=True)
class TrackMetadata:
    """Enriched MusicBrainz metadata for a track."""

    id: int
    lookup_key: str
    status: str
    recording_mbid: str | None = None
    release_mbid: str | None = None
    artist_mbid: str | None = None
    mb_title: str | None = None
    mb_artist: str | None = None
    mb_album: str | None = None
    release_year: int | None = None
    release_type: str | None = None
    artist_country: str | None = None
    artist_type: str | None = None
    isrc: str | None = None
    match_score: int | None = None
    disambiguation: str | None = None
    genres: tuple[str, ...] = ()
    fetched_at: str = ""


def build_metadata_lookup_key(artist: str | None, title: str) -> str:
    """Build a normalized lookup key for track metadata caching."""
    return f"{(artist or '').strip().lower()}:::{title.strip().lower()}"


@dataclass(frozen=True, slots=True)
class PlayEntry:
    """Single recorded play entry from the database."""

    id: int
    played_at: str
    title: str
    artist: str | None
    album: str | None
    duration_sec: float | None
    entity_id: str
    source_app: str | None
    is_manual: bool
    device_name: str | None = None
    area_name: str | None = None
    primary_artist: str | None = None
    featured: str | None = None
    parse_confidence: float = 1.0
    needs_review: bool = False
    metadata: TrackMetadata | None = None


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
    device_name: str | None = None
    area_name: str | None = None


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
    top_areas: list[dict[str, Any]]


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
        await conn.execute("PRAGMA foreign_keys=ON;")
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS track_metadata (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lookup_key TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL,
                recording_mbid TEXT,
                release_mbid TEXT,
                artist_mbid TEXT,
                mb_title TEXT,
                mb_artist TEXT,
                mb_album TEXT,
                release_year INTEGER,
                release_type TEXT,
                artist_country TEXT,
                artist_type TEXT,
                isrc TEXT,
                match_score INTEGER,
                disambiguation TEXT,
                fetched_at TEXT NOT NULL
            );
            """
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_track_metadata_status ON track_metadata(status);"
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS track_genres (
                metadata_id INTEGER NOT NULL,
                genre TEXT NOT NULL,
                vote_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (metadata_id, genre),
                FOREIGN KEY (metadata_id) REFERENCES track_metadata(id) ON DELETE CASCADE
            );
            """
        )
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
                is_manual INTEGER NOT NULL DEFAULT 0,
                device_name TEXT,
                area_name TEXT,
                content_id TEXT,
                parse_confidence REAL NOT NULL DEFAULT 1.0,
                needs_review INTEGER NOT NULL DEFAULT 0,
                user_verified INTEGER NOT NULL DEFAULT 0,
                metadata_id INTEGER REFERENCES track_metadata(id) ON DELETE SET NULL
            );
            """
        )
        # Migrate existing tables created before new columns
        async with conn.execute("PRAGMA table_info(plays);") as cursor:
            existing_cols = {str(row["name"]) async for row in cursor}
        for col_name, col_type in (
            ("device_name", "TEXT"),
            ("area_name", "TEXT"),
            ("content_id", "TEXT"),
            ("parse_confidence", "REAL NOT NULL DEFAULT 1.0"),
            ("needs_review", "INTEGER NOT NULL DEFAULT 0"),
            ("user_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("metadata_id", "INTEGER"),
        ):
            if col_name not in existing_cols:
                await conn.execute(
                    f"ALTER TABLE plays ADD COLUMN {col_name} {col_type};"
                )

        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plays_played_at ON plays(played_at);"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plays_artist_title ON plays(artist, title);"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plays_device_name ON plays(device_name);"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plays_needs_review ON plays(needs_review);"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plays_metadata_id ON plays(metadata_id);"
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS unsplit_artists (
                artist_lower TEXT PRIMARY KEY,
                artist TEXT NOT NULL
            );
            """
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS play_artists (
                play_id INTEGER NOT NULL,
                artist TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'primary',
                PRIMARY KEY (play_id, artist, role),
                FOREIGN KEY (play_id) REFERENCES plays(id) ON DELETE CASCADE
            );
            """
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_play_artists_artist ON play_artists(artist);"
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
        unsplit_exceptions = await self._async_get_unsplit_exceptions(conn)
        # Backfill play_artists for existing plays
        async with conn.execute(
            """
            SELECT id, artist, title
            FROM plays
            WHERE artist IS NOT NULL
              AND artist != ''
              AND NOT EXISTS (
                  SELECT 1 FROM play_artists pa WHERE pa.play_id = plays.id
              );
            """
        ) as cursor:
            rows_to_migrate = await cursor.fetchall()
        for row in rows_to_migrate:
            await self._async_sync_play_artists(
                conn,
                int(row["id"]),
                row["artist"],
                str(row["title"]),
                unsplit_exceptions=unsplit_exceptions,
            )

        async with conn.execute(
            """
            SELECT DISTINCT LOWER(pa.artist) AS artist_lower
            FROM play_artists pa
            JOIN plays p ON p.id = pa.play_id
            WHERE LOWER(TRIM(COALESCE(p.artist, ''))) = LOWER(pa.artist)
            """
        ) as cursor:
            standalone_artists = frozenset(
                {str(row["artist_lower"]) async for row in cursor}
            )
        async with conn.execute(
            """
            SELECT id, artist, title, album, duration_sec, source_app, parse_confidence
            FROM plays
            WHERE is_manual = 0
              AND user_verified = 0
              AND needs_review = 0
            """
        ) as cursor:
            review_rows = await cursor.fetchall()
        for row in review_rows:
            _, split_conf = split_artists_with_confidence(
                row["artist"],
                str(row["title"]),
                unsplit_exceptions=unsplit_exceptions,
                known_artists=standalone_artists,
            )
            meta_conf = compute_metadata_confidence(
                str(row["title"]),
                row["artist"],
                album=row["album"],
                duration_sec=row["duration_sec"],
                source_app=row["source_app"],
            )
            existing_conf = float(row["parse_confidence"])
            combined_conf = round(min(existing_conf, split_conf, meta_conf), 2)
            flagged = 1 if combined_conf < LOW_CONFIDENCE_THRESHOLD else 0
            if flagged or combined_conf < existing_conf:
                await conn.execute(
                    "UPDATE plays SET parse_confidence = ?, needs_review = ? WHERE id = ?",
                    (combined_conf, flagged, int(row["id"])),
                )
        await conn.commit()
        self._conn = conn

    @staticmethod
    async def _async_get_unsplit_exceptions(
        conn: aiosqlite.Connection,
    ) -> frozenset[str]:
        """Return lowercase artist names marked by the user as unsplit."""
        async with conn.execute("SELECT artist_lower FROM unsplit_artists") as cursor:
            return frozenset({str(row["artist_lower"]) async for row in cursor})

    @staticmethod
    async def _async_get_known_artists(
        conn: aiosqlite.Connection,
    ) -> frozenset[str]:
        """Return lowercase artist names from verified (non-flagged) plays."""
        async with conn.execute(
            """
            SELECT DISTINCT LOWER(pa.artist) AS artist_lower
            FROM play_artists pa
            JOIN plays p ON p.id = pa.play_id
            WHERE p.needs_review = 0
            """
        ) as cursor:
            return frozenset({str(row["artist_lower"]) async for row in cursor})

    @staticmethod
    async def _async_sync_play_artists(
        conn: aiosqlite.Connection,
        play_id: int,
        artist: str | None,
        title: str,
        *,
        featured_override: str | None | _Unset = _UNSET,
        unsplit_artist: bool = False,
        unsplit_exceptions: frozenset[str] | None = None,
        known_artists: frozenset[str] | None = None,
    ) -> float:
        """Replace play_artists rows for a single play entry and return split confidence."""
        await conn.execute("DELETE FROM play_artists WHERE play_id = ?", (play_id,))
        if unsplit_artist:
            entries: list[tuple[str, str]] = []
            seen_lower: set[str] = set()
            if artist and artist.strip():
                cleaned_artist = artist.strip()
                entries.append((cleaned_artist, "primary"))
                seen_lower.add(cleaned_artist.lower())
            if featured_override is not _UNSET and featured_override:
                feat_entries, _ = split_artists_with_confidence(
                    featured_override,
                    None,
                    unsplit_exceptions=unsplit_exceptions,
                    known_artists=known_artists,
                )
                for name, _role in feat_entries:
                    key = name.lower()
                    if key not in seen_lower:
                        seen_lower.add(key)
                        entries.append((name, "featured"))
            confidence = 1.0
        elif featured_override is _UNSET:
            entries, confidence = split_artists_with_confidence(
                artist,
                title,
                unsplit_exceptions=unsplit_exceptions,
                known_artists=known_artists,
            )
        else:
            entries = []
            seen_lower = set()
            prim_entries, confidence = split_artists_with_confidence(
                artist,
                None,
                unsplit_exceptions=unsplit_exceptions,
                known_artists=known_artists,
            )
            for name, role in prim_entries:
                key = name.lower()
                if key not in seen_lower:
                    seen_lower.add(key)
                    entries.append((name, role))
            if featured_override:
                feat_entries, _ = split_artists_with_confidence(
                    featured_override,
                    None,
                    unsplit_exceptions=unsplit_exceptions,
                    known_artists=known_artists,
                )
                for name, _role in feat_entries:
                    key = name.lower()
                    if key not in seen_lower:
                        seen_lower.add(key)
                        entries.append((name, "featured"))
        if entries:
            await conn.executemany(
                "INSERT OR IGNORE INTO play_artists (play_id, artist, role) VALUES (?, ?, ?)",
                [(play_id, name, role) for name, role in entries],
            )
        return confidence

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
        device_name: str | None = None,
        area_name: str | None = None,
        content_id: str | None = None,
        parse_confidence: float = 1.0,
    ) -> int:
        """Insert a single play event and return its row ID."""
        conn = self._require_conn()
        played_at_utc = (
            played_at.replace(tzinfo=UTC)
            if played_at.tzinfo is None
            else played_at.astimezone(UTC)
        )
        unsplit_exceptions = await self._async_get_unsplit_exceptions(conn)
        known_artists = await self._async_get_known_artists(conn)
        entries, split_conf = split_artists_with_confidence(
            artist,
            title,
            unsplit_exceptions=unsplit_exceptions,
            known_artists=known_artists,
        )
        if is_manual:
            final_confidence = 1.0
            needs_review = False
        else:
            meta_conf = compute_metadata_confidence(
                title,
                artist,
                album=album,
                duration_sec=duration_sec,
                source_app=source_app,
            )
            final_confidence = round(
                max(0.0, min(1.0, min(parse_confidence, split_conf, meta_conf))),
                2,
            )
            needs_review = final_confidence < LOW_CONFIDENCE_THRESHOLD

        cursor = await conn.execute(
            """
            INSERT INTO plays (
                played_at, title, artist, album, duration_sec,
                entity_id, source_app, is_manual, device_name, area_name,
                content_id, parse_confidence, needs_review
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                device_name,
                area_name,
                content_id,
                final_confidence,
                1 if needs_review else 0,
            ),
        )
        play_id = int(cursor.lastrowid or 0)
        if play_id and entries:
            await conn.executemany(
                "INSERT OR IGNORE INTO play_artists (play_id, artist, role) VALUES (?, ?, ?)",
                [(play_id, name, role) for name, role in entries],
            )
        await conn.commit()
        return play_id

    async def async_enrich_recent_play(
        self,
        *,
        title: str,
        artist: str | None,
        album: str | None,
        duration_sec: float | None,
        content_id: str | None,
        device_name: str | None,
        area_name: str | None,
        since_utc: datetime,
    ) -> bool:
        """Fill missing metadata on a recently scrobbled matching track."""
        if not any(
            val is not None
            for val in (album, duration_sec, content_id, device_name, area_name)
        ):
            return False

        conn = self._require_conn()
        since_iso = (
            since_utc.replace(tzinfo=UTC)
            if since_utc.tzinfo is None
            else since_utc.astimezone(UTC)
        ).isoformat()

        async with conn.execute(
            """
            SELECT id, duration_sec, album, content_id, device_name, area_name
            FROM plays
            WHERE LOWER(TRIM(COALESCE(artist, ''))) = ?
              AND LOWER(TRIM(title)) = ?
              AND played_at >= ?
            ORDER BY played_at DESC, id DESC
            LIMIT 1
            """,
            ((artist or "").strip().lower(), title.strip().lower(), since_iso),
        ) as cursor:
            row = await cursor.fetchone()

        if row is None:
            return False

        needs_update = (
            (row["duration_sec"] is None and duration_sec is not None)
            or (not row["album"] and album is not None)
            or (not row["content_id"] and content_id is not None)
            or (not row["device_name"] and device_name is not None)
            or (not row["area_name"] and area_name is not None)
        )
        if not needs_update:
            return False

        await conn.execute(
            """
            UPDATE plays
            SET duration_sec = COALESCE(duration_sec, ?),
                album = COALESCE(NULLIF(album, ''), ?),
                content_id = COALESCE(NULLIF(content_id, ''), ?),
                device_name = COALESCE(NULLIF(device_name, ''), ?),
                area_name = COALESCE(NULLIF(area_name, ''), ?)
            WHERE id = ?
            """,
            (
                duration_sec,
                album,
                content_id,
                device_name,
                area_name,
                int(row["id"]),
            ),
        )
        await conn.commit()
        return True

    async def async_get_last_played(self) -> LastPlayedTrack | None:
        """Return the most recently played track or None if empty."""
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT played_at, title, artist, album, duration_sec,
                   entity_id, source_app, is_manual, device_name, area_name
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
            device_name=row["device_name"],
            area_name=row["area_name"],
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
        where_clause = (
            "WHERE needs_review = 0 AND played_at >= ?"
            if start_iso is not None
            else "WHERE needs_review = 0"
        )
        base_params: tuple[Any, ...] = (start_iso,) if start_iso is not None else ()

        async with conn.execute(
            f"SELECT COUNT(*) AS cnt, COALESCE(SUM(duration_sec), 0.0) AS total_sec FROM plays {where_clause}",
            base_params,
        ) as cursor:
            summary_row = await cursor.fetchone()

        play_count = int(summary_row["cnt"]) if summary_row else 0
        total_sec = float(summary_row["total_sec"]) if summary_row else 0.0

        and_prefix = f"{where_clause} AND"

        p_where = (
            "WHERE p.needs_review = 0 AND p.played_at >= ?"
            if start_iso is not None
            else "WHERE p.needs_review = 0"
        )
        async with conn.execute(
            f"""
            SELECT MIN(pa.artist) AS artist,
                   COUNT(DISTINCT pa.play_id) AS plays,
                   COALESCE(SUM(p.duration_sec), 0.0) AS total_sec
            FROM play_artists pa
            JOIN plays p ON p.id = pa.play_id
            {p_where}
            GROUP BY LOWER(pa.artist)
            ORDER BY plays DESC, artist COLLATE NOCASE ASC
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
            SELECT COALESCE(NULLIF(device_name, ''), entity_id) AS device, COUNT(*) AS plays
            FROM plays
            {where_clause}
            GROUP BY device
            ORDER BY plays DESC, device ASC
            LIMIT ?
            """,
            (*base_params, limit),
        ) as cursor:
            top_devices = [
                {
                    "device": row["device"],
                    "plays": int(row["plays"]),
                }
                async for row in cursor
            ]

        async with conn.execute(
            f"""
            SELECT area_name, COUNT(*) AS plays
            FROM plays
            {and_prefix} area_name IS NOT NULL AND area_name != ''
            GROUP BY area_name
            ORDER BY plays DESC, area_name ASC
            LIMIT ?
            """,
            (*base_params, limit),
        ) as cursor:
            top_areas = [
                {
                    "area": row["area_name"],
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
            top_areas=top_areas,
        )

    async def async_get_catalog(self, artist: str | None = None) -> CatalogData:
        """Return known artists, albums, and tracks for frontend autocomplete."""
        conn = self._require_conn()

        async with conn.execute(
            """
            SELECT MIN(pa.artist) AS artist
            FROM play_artists pa
            JOIN plays p ON p.id = pa.play_id
            WHERE p.needs_review = 0
            GROUP BY LOWER(pa.artist)
            ORDER BY artist COLLATE NOCASE ASC
            """
        ) as cursor:
            artists = [str(row["artist"]) async for row in cursor]

        filter_clause = "WHERE needs_review = 0"
        params: tuple[Any, ...] = ()
        if artist and artist.strip():
            filter_clause = (
                "WHERE needs_review = 0 AND EXISTS ("
                "SELECT 1 FROM play_artists pa "
                "WHERE pa.play_id = plays.id AND LOWER(pa.artist) = LOWER(?)"
                ")"
            )
            params = (artist.strip(),)

        album_where = f"{filter_clause} AND album IS NOT NULL AND album != ''"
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

    async def async_get_review_count(self) -> int:
        """Return the number of plays flagged for review."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT COUNT(*) AS cnt FROM plays WHERE needs_review = 1"
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def async_get_plays(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
        needs_review_only: bool = False,
    ) -> tuple[list[PlayEntry], int]:
        """Return paginated play entries ordered newest-first, plus total count."""
        conn = self._require_conn()
        conditions: list[str] = []
        params: list[Any] = []
        if needs_review_only:
            conditions.append("needs_review = 1")
        if search and search.strip():
            pattern = f"%{search.strip()}%"
            conditions.append(
                "(title LIKE ? COLLATE NOCASE "
                "OR COALESCE(artist, '') LIKE ? COLLATE NOCASE "
                "OR COALESCE(album, '') LIKE ? COLLATE NOCASE "
                "OR COALESCE(source_app, '') LIKE ? COLLATE NOCASE "
                "OR COALESCE(device_name, '') LIKE ? COLLATE NOCASE)"
            )
            params.extend([pattern, pattern, pattern, pattern, pattern])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        query_params = tuple(params)

        async with conn.execute(
            f"SELECT COUNT(*) AS cnt FROM plays {where_clause}",
            query_params,
        ) as cursor:
            count_row = await cursor.fetchone()
        total = int(count_row["cnt"]) if count_row else 0

        async with conn.execute(
            f"""
            SELECT id, played_at, title, artist, album, duration_sec,
                   entity_id, source_app, is_manual, device_name, area_name,
                   parse_confidence, needs_review, metadata_id
            FROM plays
            {where_clause}
            ORDER BY played_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (*query_params, limit, offset),
        ) as cursor:
            raw_rows = await cursor.fetchall()

        artists_by_play: dict[int, tuple[list[str], list[str]]] = {}
        metadata_by_id: dict[int, TrackMetadata] = {}
        if raw_rows:
            play_ids = [int(row["id"]) for row in raw_rows]
            placeholders = ",".join("?" for _ in play_ids)
            async with conn.execute(
                f"""
                SELECT play_id, artist, role
                FROM play_artists
                WHERE play_id IN ({placeholders})
                ORDER BY rowid ASC
                """,
                tuple(play_ids),
            ) as pa_cursor:
                async for pa_row in pa_cursor:
                    pid = int(pa_row["play_id"])
                    prim, feat = artists_by_play.setdefault(pid, ([], []))
                    if pa_row["role"] == "featured":
                        feat.append(str(pa_row["artist"]))
                    else:
                        prim.append(str(pa_row["artist"]))

            metadata_ids = sorted(
                {int(row["metadata_id"]) for row in raw_rows if row["metadata_id"] is not None}
            )
            if metadata_ids:
                metadata_by_id = await self._async_get_metadata_by_ids(conn, metadata_ids)

        entries: list[PlayEntry] = []
        for row in raw_rows:
            pid = int(row["id"])
            prim_list, feat_list = artists_by_play.get(pid, ([], []))
            mid = row["metadata_id"]
            entries.append(
                PlayEntry(
                    id=pid,
                    played_at=str(row["played_at"]),
                    title=str(row["title"]),
                    artist=row["artist"],
                    album=row["album"],
                    duration_sec=row["duration_sec"],
                    entity_id=str(row["entity_id"]),
                    source_app=row["source_app"],
                    is_manual=bool(row["is_manual"]),
                    device_name=row["device_name"],
                    area_name=row["area_name"],
                    primary_artist=(
                        ", ".join(prim_list) if prim_list else row["artist"]
                    ),
                    featured=", ".join(feat_list) if feat_list else None,
                    parse_confidence=float(row["parse_confidence"]),
                    needs_review=bool(row["needs_review"]),
                    metadata=metadata_by_id.get(int(mid)) if mid is not None else None,
                )
            )

        return entries, total

    async def async_update_play(
        self,
        play_id: int,
        *,
        title: str,
        artist: str | None = None,
        featured: str | None | _Unset = _UNSET,
        album: str | None = None,
        duration_sec: float | None = None,
        source_app: str | None = None,
        played_at: datetime | None = None,
        unsplit_artist: bool = False,
    ) -> bool:
        """Update an existing play entry by ID. Return True if a row was updated."""
        conn = self._require_conn()
        if featured is _UNSET:
            stored_artist = artist
        else:
            cleaned_featured = (
                featured.strip()
                if isinstance(featured, str) and featured.strip()
                else None
            )
            if artist and cleaned_featured:
                stored_artist = f"{artist} feat. {cleaned_featured}"
            else:
                stored_artist = artist or cleaned_featured
            featured = cleaned_featured

        set_clauses = [
            "title = ?",
            "artist = ?",
            "album = ?",
            "duration_sec = ?",
            "source_app = ?",
            "parse_confidence = 1.0",
            "needs_review = 0",
            "user_verified = 1",
            "metadata_id = NULL",
        ]
        params: list[Any] = [title, stored_artist, album, duration_sec, source_app]

        if played_at is not None:
            played_at_utc = (
                played_at.replace(tzinfo=UTC)
                if played_at.tzinfo is None
                else played_at.astimezone(UTC)
            )
            set_clauses.append("played_at = ?")
            params.append(played_at_utc.isoformat())

        params.append(play_id)
        cursor = await conn.execute(
            f"UPDATE plays SET {', '.join(set_clauses)} WHERE id = ?",
            tuple(params),
        )
        if cursor.rowcount > 0:
            if unsplit_artist and artist and artist.strip():
                cleaned_artist = artist.strip()
                await conn.execute(
                    "INSERT OR REPLACE INTO unsplit_artists (artist_lower, artist) VALUES (?, ?)",
                    (cleaned_artist.lower(), cleaned_artist),
                )
            unsplit_exceptions = await self._async_get_unsplit_exceptions(conn)
            known_artists = await self._async_get_known_artists(conn)
            await self._async_sync_play_artists(
                conn,
                play_id,
                artist,
                title,
                featured_override=featured,
                unsplit_artist=unsplit_artist,
                unsplit_exceptions=unsplit_exceptions,
                known_artists=known_artists,
            )
        await conn.commit()
        return cursor.rowcount > 0

    async def async_verify_play(self, play_id: int) -> bool:
        """Mark an existing play entry as verified without modifying its metadata."""
        conn = self._require_conn()
        cursor = await conn.execute(
            """
            UPDATE plays
            SET parse_confidence = 1.0, needs_review = 0, user_verified = 1
            WHERE id = ?
            """,
            (play_id,),
        )
        await conn.commit()
        return cursor.rowcount > 0

    async def async_get_play_meta(
        self, play_id: int
    ) -> tuple[str | None, str | None] | None:
        """Return (source_app, artist) for a play entry, or None if not found."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT source_app, artist FROM plays WHERE id = ?", (play_id,)
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return row["source_app"], row["artist"]

    async def async_delete_play(self, play_id: int) -> bool:
        """Delete a play entry by ID. Return True if a row was deleted."""
        conn = self._require_conn()
        cursor = await conn.execute("DELETE FROM plays WHERE id = ?", (play_id,))
        await conn.commit()
        return cursor.rowcount > 0

    async def async_delete_flagged_plays(self) -> int:
        """Delete all play entries flagged for review and return deleted row count."""
        conn = self._require_conn()
        cursor = await conn.execute("DELETE FROM plays WHERE needs_review = 1")
        await conn.commit()
        return cursor.rowcount

    async def _async_get_metadata_by_ids(
        self, conn: aiosqlite.Connection, metadata_ids: list[int]
    ) -> dict[int, TrackMetadata]:
        """Batch-load TrackMetadata rows and their genres by IDs."""
        if not metadata_ids:
            return {}
        placeholders = ",".join("?" for _ in metadata_ids)
        genres_by_id: dict[int, list[str]] = {}
        async with conn.execute(
            f"""
            SELECT metadata_id, genre
            FROM track_genres
            WHERE metadata_id IN ({placeholders})
            ORDER BY vote_count DESC, genre ASC
            """,
            tuple(metadata_ids),
        ) as g_cursor:
            async for g_row in g_cursor:
                genres_by_id.setdefault(int(g_row["metadata_id"]), []).append(
                    str(g_row["genre"])
                )

        result: dict[int, TrackMetadata] = {}
        async with conn.execute(
            f"""
            SELECT id, lookup_key, status, recording_mbid, release_mbid, artist_mbid,
                   mb_title, mb_artist, mb_album, release_year, release_type,
                   artist_country, artist_type, isrc, match_score, disambiguation,
                   fetched_at
            FROM track_metadata
            WHERE id IN ({placeholders})
            """,
            tuple(metadata_ids),
        ) as m_cursor:
            async for row in m_cursor:
                mid = int(row["id"])
                result[mid] = TrackMetadata(
                    id=mid,
                    lookup_key=str(row["lookup_key"]),
                    status=str(row["status"]),
                    recording_mbid=row["recording_mbid"],
                    release_mbid=row["release_mbid"],
                    artist_mbid=row["artist_mbid"],
                    mb_title=row["mb_title"],
                    mb_artist=row["mb_artist"],
                    mb_album=row["mb_album"],
                    release_year=row["release_year"],
                    release_type=row["release_type"],
                    artist_country=row["artist_country"],
                    artist_type=row["artist_type"],
                    isrc=row["isrc"],
                    match_score=row["match_score"],
                    disambiguation=row["disambiguation"],
                    genres=tuple(genres_by_id.get(mid, [])),
                    fetched_at=str(row["fetched_at"]),
                )
        return result

    async def async_get_track_metadata(
        self, lookup_key: str
    ) -> TrackMetadata | None:
        """Fetch cached TrackMetadata by normalized lookup_key."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT id FROM track_metadata WHERE lookup_key = ?", (lookup_key,)
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        by_id = await self._async_get_metadata_by_ids(conn, [int(row["id"])])
        return by_id.get(int(row["id"]))

    async def async_upsert_track_metadata(
        self,
        *,
        lookup_key: str,
        status: str,
        recording_mbid: str | None = None,
        release_mbid: str | None = None,
        artist_mbid: str | None = None,
        mb_title: str | None = None,
        mb_artist: str | None = None,
        mb_album: str | None = None,
        release_year: int | None = None,
        release_type: str | None = None,
        artist_country: str | None = None,
        artist_type: str | None = None,
        isrc: str | None = None,
        match_score: int | None = None,
        disambiguation: str | None = None,
        genres: list[tuple[str, int]] | None = None,
        fetched_at: datetime | None = None,
    ) -> int:
        """Insert or update cached MusicBrainz metadata and return its row ID."""
        conn = self._require_conn()
        ts = (fetched_at or datetime.now(UTC)).astimezone(UTC).isoformat()
        await conn.execute(
            """
            INSERT INTO track_metadata (
                lookup_key, status, recording_mbid, release_mbid, artist_mbid,
                mb_title, mb_artist, mb_album, release_year, release_type,
                artist_country, artist_type, isrc, match_score, disambiguation,
                fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(lookup_key) DO UPDATE SET
                status = excluded.status,
                recording_mbid = excluded.recording_mbid,
                release_mbid = excluded.release_mbid,
                artist_mbid = excluded.artist_mbid,
                mb_title = excluded.mb_title,
                mb_artist = excluded.mb_artist,
                mb_album = excluded.mb_album,
                release_year = excluded.release_year,
                release_type = excluded.release_type,
                artist_country = excluded.artist_country,
                artist_type = excluded.artist_type,
                isrc = excluded.isrc,
                match_score = excluded.match_score,
                disambiguation = excluded.disambiguation,
                fetched_at = excluded.fetched_at
            """,
            (
                lookup_key,
                status,
                recording_mbid,
                release_mbid,
                artist_mbid,
                mb_title,
                mb_artist,
                mb_album,
                release_year,
                release_type,
                artist_country,
                artist_type,
                isrc,
                match_score,
                disambiguation,
                ts,
            ),
        )
        async with conn.execute(
            "SELECT id FROM track_metadata WHERE lookup_key = ?", (lookup_key,)
        ) as cursor:
            row = await cursor.fetchone()
        metadata_id = int(row["id"]) if row is not None else 0
        if metadata_id:
            await conn.execute(
                "DELETE FROM track_genres WHERE metadata_id = ?", (metadata_id,)
            )
            if genres:
                await conn.executemany(
                    "INSERT OR REPLACE INTO track_genres (metadata_id, genre, vote_count) VALUES (?, ?, ?)",
                    [(metadata_id, g, int(v)) for g, v in genres if g],
                )
        await conn.commit()
        return metadata_id

    async def async_link_play_metadata(
        self, play_id: int, metadata_id: int
    ) -> None:
        """Link a single play entry to a track_metadata row."""
        conn = self._require_conn()
        await conn.execute(
            "UPDATE plays SET metadata_id = ? WHERE id = ?",
            (metadata_id, play_id),
        )
        await conn.commit()

    async def async_link_matching_plays_metadata(
        self,
        *,
        artist: str | None,
        title: str,
        metadata_id: int,
    ) -> int:
        """Link all unlinked plays with matching normalized (artist, title) to metadata_id."""
        conn = self._require_conn()
        norm_title = title.strip().lower()
        norm_artist = (artist or "").strip().lower()
        cursor = await conn.execute(
            """
            UPDATE plays
            SET metadata_id = ?
            WHERE metadata_id IS NULL
              AND LOWER(TRIM(title)) = ?
              AND LOWER(TRIM(COALESCE(artist, ''))) = ?
            """,
            (metadata_id, norm_title, norm_artist),
        )
        await conn.commit()
        return cursor.rowcount

    async def async_get_plays_needing_metadata(
        self,
        *,
        limit: int = 50,
        include_errors: bool = True,
    ) -> list[dict[str, Any]]:
        """Return unique tracks from plays that have no MusicBrainz metadata yet."""
        conn = self._require_conn()
        if include_errors:
            condition = "(p.metadata_id IS NULL OR tm.status = 'error')"
        else:
            condition = "p.metadata_id IS NULL"

        async with conn.execute(
            f"""
            SELECT
                MAX(p.id) AS play_id,
                p.title AS title,
                p.artist AS artist,
                MAX(p.album) AS album,
                MAX(p.duration_sec) AS duration_sec,
                MAX(p.played_at) AS latest_played_at
            FROM plays p
            LEFT JOIN track_metadata tm ON tm.id = p.metadata_id
            WHERE {condition}
              AND TRIM(p.title) != ''
            GROUP BY LOWER(TRIM(COALESCE(p.artist, ''))), LOWER(TRIM(p.title))
            ORDER BY latest_played_at DESC, play_id DESC
            LIMIT ?
            """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()

        return [
            {
                "play_id": int(row["play_id"]),
                "title": str(row["title"]),
                "artist": row["artist"],
                "album": row["album"],
                "duration_sec": row["duration_sec"],
            }
            for row in rows
        ]
