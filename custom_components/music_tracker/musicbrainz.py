"""Async MusicBrainz API client, disambiguation logic, and background enricher."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import aiohttp

from .const import DEFAULT_MUSICBRAINZ_MIN_SCORE, VERSION
from .database import build_metadata_lookup_key

if TYPE_CHECKING:
    from .database import MusicTrackerDatabase

_LOGGER = logging.getLogger(__name__)

MUSICBRAINZ_API_BASE = "https://musicbrainz.org/ws/2"
DEFAULT_RATE_LIMIT_SECONDS = 1.1
REQUEST_TIMEOUT_SECONDS = 15

_LUCENE_SPECIAL_RE = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')
_YEAR_RE = re.compile(r"^(\d{4})")


def escape_lucene(value: str) -> str:
    """Escape Lucene special characters for MusicBrainz search queries."""
    cleaned = value.replace('"', " ").strip()
    return _LUCENE_SPECIAL_RE.sub(r"\\\1", cleaned)


def build_recording_query(
    title: str,
    artist: str | None,
    album: str | None = None,
) -> str:
    """Build a structured Lucene query for MusicBrainz recording search."""
    parts = [f'recording:"{escape_lucene(title)}"']
    if artist and artist.strip():
        parts.append(f'artist:"{escape_lucene(artist)}"')
    if album and album.strip():
        parts.append(f'release:"{escape_lucene(album)}"')
    return " AND ".join(parts)


def extract_release_year(date_str: str | None) -> int | None:
    """Extract a 4-digit year from a MusicBrainz partial date string."""
    if not date_str:
        return None
    match = _YEAR_RE.match(date_str.strip())
    if not match:
        return None
    year = int(match.group(1))
    return year if 1850 <= year <= 2100 else None


def _release_rank(release: dict[str, Any]) -> tuple[int, int, int, str]:
    """Return sort key preferring official Album/Single/EP with earliest date."""
    status = str(release.get("status") or "").lower()
    is_official = 0 if status == "official" else 1

    rg = release.get("release-group") or {}
    primary_type = str(rg.get("primary-type") or "").lower()
    secondary_types = {
        str(t).lower() for t in (rg.get("secondary-types") or [])
    }
    if primary_type == "album" and "compilation" not in secondary_types:
        type_rank = 0
    elif primary_type in ("single", "ep"):
        type_rank = 1
    elif primary_type == "album":
        type_rank = 2
    else:
        type_rank = 3

    date_str = str(
        rg.get("first-release-date") or release.get("date") or "9999-99-99"
    )
    has_date = 0 if extract_release_year(date_str) is not None else 1
    return (is_official, type_rank, has_date, date_str)


def pick_best_release(releases: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Select the most canonical release from a recording's releases list."""
    if not releases:
        return None
    return min(releases, key=_release_rank)


def score_candidate(
    recording: dict[str, Any],
    *,
    duration_sec: float | None,
    min_score: int,
) -> float | None:
    """Compute an adjusted disambiguation score for a MusicBrainz recording."""
    raw_score = int(recording.get("score") or 0)
    if raw_score < min_score:
        return None

    adjusted = float(raw_score)
    length_ms = recording.get("length")
    if duration_sec is not None and isinstance(length_ms, (int, float)) and length_ms > 0:
        diff = abs(duration_sec - (float(length_ms) / 1000.0))
        if diff <= 5.0:
            adjusted += 10.0
        elif diff <= 15.0:
            adjusted += 4.0
        elif diff > 30.0:
            adjusted -= 20.0

    releases = recording.get("releases") or []
    if any(str(r.get("status") or "").lower() == "official" for r in releases):
        adjusted += 5.0
    if any(
        str((r.get("release-group") or {}).get("primary-type") or "").lower()
        in ("album", "single", "ep")
        for r in releases
    ):
        adjusted += 5.0

    return adjusted


def _format_artist_credit(artist_credit: list[dict[str, Any]] | None) -> tuple[str | None, str | None, str | None, str | None]:
    """Extract (display_name, primary_artist_mbid, country, artist_type) from artist-credit."""
    if not artist_credit:
        return None, None, None, None

    parts: list[str] = []
    primary_mbid: str | None = None
    country: str | None = None
    artist_type: str | None = None

    for item in artist_credit:
        if not isinstance(item, dict):
            continue
        artist_obj = item.get("artist") or {}
        name = item.get("name") or artist_obj.get("name")
        if name:
            parts.append(str(name))
        joinphrase = item.get("joinphrase")
        if joinphrase:
            parts.append(str(joinphrase))
        if primary_mbid is None and artist_obj.get("id"):
            primary_mbid = str(artist_obj["id"])
            country = (
                str(artist_obj["country"])
                if artist_obj.get("country")
                else str((artist_obj.get("area") or {}).get("iso-3166-1-codes", [None])[0] or "")
                or None
            )
            artist_type = (
                str(artist_obj["type"]) if artist_obj.get("type") else None
            )

    display = "".join(parts).strip() or None
    return display, primary_mbid, country, artist_type


def _extract_genres(recording: dict[str, Any], limit: int = 5) -> list[tuple[str, int]]:
    """Extract top genres (or fallback tags) sorted by vote count descending."""
    raw_items = recording.get("genres") or recording.get("tags") or []
    counts: dict[str, int] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip().lower()
        if not name:
            continue
        count = int(item.get("count") or 0)
        if count < 0:
            continue
        counts[name] = max(counts.get(name, 0), count)

    sorted_items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return sorted_items[:limit]


@dataclass(frozen=True, slots=True)
class MusicBrainzResult:
    """Normalized lookup result from MusicBrainz."""

    status: str  # 'matched' | 'not_found' | 'ambiguous' | 'error'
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
    genres: list[tuple[str, int]] = field(default_factory=list)


def build_user_agent(contact: str | None) -> str:
    """Build a MusicBrainz-compliant User-Agent string."""
    cleaned = (contact or "").strip()
    if cleaned:
        return f"HomeAssistant-MusicTracker/{VERSION} ( {cleaned} )"
    return f"HomeAssistant-MusicTracker/{VERSION} ( https://github.com/home-assistant/core )"


class MusicBrainzClient:
    """Rate-limited async client for the MusicBrainz v2 JSON API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        user_agent: str,
        min_interval_sec: float = DEFAULT_RATE_LIMIT_SECONDS,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._user_agent = user_agent
        self._min_interval_sec = min_interval_sec
        self._rate_lock = asyncio.Lock()
        self._last_request_monotonic: float = 0.0

    def update_user_agent(self, user_agent: str) -> None:
        """Update the User-Agent header value."""
        self._user_agent = user_agent

    async def _get_json(
        self, path: str, params: dict[str, str]
    ) -> dict[str, Any] | None:
        """Perform a rate-limited GET request returning parsed JSON or None on error."""
        async with self._rate_lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            wait_sec = self._min_interval_sec - (now - self._last_request_monotonic)
            if wait_sec > 0 and self._last_request_monotonic > 0:
                await asyncio.sleep(wait_sec)

            url = f"{MUSICBRAINZ_API_BASE}{path}"
            headers = {
                "User-Agent": self._user_agent,
                "Accept": "application/json",
            }
            timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
            try:
                async with self._session.get(
                    url, params=params, headers=headers, timeout=timeout
                ) as resp:
                    self._last_request_monotonic = loop.time()
                    if resp.status == 404:
                        return None
                    if resp.status in (429, 503):
                        _LOGGER.debug(
                            "MusicBrainz rate limit/unavailable (%s) for %s",
                            resp.status,
                            path,
                        )
                        raise RuntimeError(f"HTTP {resp.status}")
                    if resp.status >= 400:
                        _LOGGER.debug(
                            "MusicBrainz HTTP %s for %s", resp.status, path
                        )
                        raise RuntimeError(f"HTTP {resp.status}")
                    data: dict[str, Any] = await resp.json()
                    return data
            except (aiohttp.ClientError, TimeoutError) as err:
                self._last_request_monotonic = loop.time()
                _LOGGER.debug("MusicBrainz request failed for %s: %s", path, err)
                raise RuntimeError(str(err)) from err

    async def async_lookup_track(
        self,
        *,
        title: str,
        artist: str | None,
        album: str | None = None,
        duration_sec: float | None = None,
        min_score: int = DEFAULT_MUSICBRAINZ_MIN_SCORE,
    ) -> MusicBrainzResult:
        """Search and enrich a track from MusicBrainz."""
        cleaned_title = title.strip()
        if not cleaned_title:
            return MusicBrainzResult(status="not_found")

        try:
            recordings = await self._search_recordings(
                cleaned_title, artist, album
            )
        except RuntimeError:
            return MusicBrainzResult(status="error")

        if not recordings:
            return MusicBrainzResult(status="not_found")

        scored: list[tuple[float, dict[str, Any]]] = []
        for rec in recordings:
            adj = score_candidate(
                rec, duration_sec=duration_sec, min_score=min_score
            )
            if adj is not None:
                scored.append((adj, rec))

        if not scored:
            return MusicBrainzResult(status="not_found")

        scored.sort(key=lambda item: item[0], reverse=True)
        best_adj, best_rec = scored[0]
        raw_score = int(best_rec.get("score") or 0)

        # If two distinct recordings tie closely below 90 without duration disambiguation,
        # flag as ambiguous rather than guessing.
        if (
            len(scored) > 1
            and duration_sec is None
            and raw_score < 90
            and abs(best_adj - scored[1][0]) < 2.0
            and best_rec.get("id") != scored[1][1].get("id")
        ):
            return MusicBrainzResult(
                status="ambiguous",
                match_score=raw_score,
            )

        recording_mbid = str(best_rec.get("id") or "").strip()
        if not recording_mbid:
            return MusicBrainzResult(status="not_found")

        detail: dict[str, Any] | None = None
        try:
            detail = await self._get_json(
                f"/recording/{recording_mbid}",
                {
                    "inc": "artists+releases+release-groups+genres+tags+isrcs",
                    "fmt": "json",
                },
            )
        except RuntimeError:
            # Fall back to search payload if detail lookup fails transiently
            detail = None

        source = detail if detail is not None else best_rec
        releases = source.get("releases") or best_rec.get("releases") or []
        best_release = pick_best_release(releases)

        mb_title = str(source.get("title") or best_rec.get("title") or "").strip() or None
        mb_artist, artist_mbid, artist_country, artist_type = _format_artist_credit(
            source.get("artist-credit") or best_rec.get("artist-credit")
        )
        disambiguation = (
            str(source.get("disambiguation") or "").strip() or None
        )

        release_mbid: str | None = None
        mb_album: str | None = None
        release_year: int | None = None
        release_type: str | None = None
        if best_release is not None:
            release_mbid = str(best_release.get("id") or "").strip() or None
            mb_album = str(best_release.get("title") or "").strip() or None
            rg = best_release.get("release-group") or {}
            release_type = str(rg.get("primary-type") or "").strip() or None
            release_year = extract_release_year(
                rg.get("first-release-date") or best_release.get("date")
            )

        if release_year is None and source.get("first-release-date"):
            release_year = extract_release_year(str(source["first-release-date"]))

        isrcs = source.get("isrcs") or []
        isrc = str(isrcs[0]).strip() if isrcs else None
        genres = _extract_genres(source)

        return MusicBrainzResult(
            status="matched",
            recording_mbid=recording_mbid,
            release_mbid=release_mbid,
            artist_mbid=artist_mbid,
            mb_title=mb_title,
            mb_artist=mb_artist,
            mb_album=mb_album,
            release_year=release_year,
            release_type=release_type,
            artist_country=artist_country,
            artist_type=artist_type,
            isrc=isrc,
            match_score=raw_score,
            disambiguation=disambiguation,
            genres=genres,
        )

    async def _search_recordings(
        self, title: str, artist: str | None, album: str | None
    ) -> list[dict[str, Any]]:
        """Query MusicBrainz recordings, falling back without album if needed."""
        query = build_recording_query(title, artist, album)
        data = await self._get_json(
            "/recording/",
            {"query": query, "fmt": "json", "limit": "5"},
        )
        recordings = list((data or {}).get("recordings") or [])
        if not recordings and album:
            fallback_query = build_recording_query(title, artist, None)
            data = await self._get_json(
                "/recording/",
                {"query": fallback_query, "fmt": "json", "limit": "5"},
            )
            recordings = list((data or {}).get("recordings") or [])
        return recordings


@dataclass(frozen=True, slots=True)
class _EnrichJob:
    """Queued enrichment job for a unique track."""

    play_id: int | None
    title: str
    artist: str | None
    album: str | None
    duration_sec: float | None
    lookup_key: str


class MusicBrainzEnricher:
    """Background worker that enriches plays with MusicBrainz metadata."""

    def __init__(
        self,
        *,
        database: MusicTrackerDatabase,
        client: MusicBrainzClient,
        enabled: bool = False,
        min_score: int = DEFAULT_MUSICBRAINZ_MIN_SCORE,
    ) -> None:
        """Initialize the enricher."""
        self._database = database
        self._client = client
        self.enabled = enabled
        self.min_score = min_score
        self._queue: asyncio.Queue[_EnrichJob] = asyncio.Queue()
        self._queued_keys: set[str] = set()
        self._worker_task: asyncio.Task[None] | None = None

    def update_config(
        self, *, enabled: bool, contact: str | None, min_score: int
    ) -> None:
        """Update enricher settings dynamically."""
        self.enabled = enabled
        self.min_score = min_score
        self._client.update_user_agent(build_user_agent(contact))

    def start(self) -> None:
        """Start the background worker task if not already running."""
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(
                self._worker_loop(), name="music_tracker_musicbrainz"
            )

    async def stop(self) -> None:
        """Stop the background worker task cleanly."""
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker_task
        self._worker_task = None

    async def async_enqueue_play(
        self,
        *,
        play_id: int,
        title: str,
        artist: str | None,
        album: str | None = None,
        duration_sec: float | None = None,
    ) -> None:
        """Link cached metadata immediately or queue a background lookup."""
        if not self.enabled or not title.strip():
            return

        lookup_key = build_metadata_lookup_key(artist, title)
        cached = await self._database.async_get_track_metadata(lookup_key)
        if cached is not None and cached.status != "error":
            await self._database.async_link_play_metadata(play_id, cached.id)
            return

        if lookup_key in self._queued_keys:
            return
        self._queued_keys.add(lookup_key)
        await self._queue.put(
            _EnrichJob(
                play_id=play_id,
                title=title,
                artist=artist,
                album=album,
                duration_sec=duration_sec,
                lookup_key=lookup_key,
            )
        )
        self.start()

    async def async_backfill(self, *, limit: int = 50) -> int:
        """Queue existing unenriched plays for MusicBrainz lookup."""
        if not self.enabled:
            return 0

        candidates = await self._database.async_get_plays_needing_metadata(
            limit=limit, include_errors=True
        )
        queued = 0
        for item in candidates:
            title = str(item["title"])
            artist = item["artist"]
            lookup_key = build_metadata_lookup_key(artist, title)
            cached = await self._database.async_get_track_metadata(lookup_key)
            if cached is not None and cached.status != "error":
                linked = await self._database.async_link_matching_plays_metadata(
                    artist=artist, title=title, metadata_id=cached.id
                )
                if linked > 0:
                    continue
            if lookup_key in self._queued_keys:
                continue
            self._queued_keys.add(lookup_key)
            await self._queue.put(
                _EnrichJob(
                    play_id=item["play_id"],
                    title=title,
                    artist=artist,
                    album=item["album"],
                    duration_sec=item["duration_sec"],
                    lookup_key=lookup_key,
                )
            )
            queued += 1

        if queued > 0:
            self.start()
        return queued

    async def _worker_loop(self) -> None:
        """Process queued MusicBrainz lookups sequentially."""
        while True:
            job = await self._queue.get()
            try:
                if not self.enabled:
                    continue
                result = await self._client.async_lookup_track(
                    title=job.title,
                    artist=job.artist,
                    album=job.album,
                    duration_sec=job.duration_sec,
                    min_score=self.min_score,
                )
                metadata_id = await self._database.async_upsert_track_metadata(
                    lookup_key=job.lookup_key,
                    status=result.status,
                    recording_mbid=result.recording_mbid,
                    release_mbid=result.release_mbid,
                    artist_mbid=result.artist_mbid,
                    mb_title=result.mb_title,
                    mb_artist=result.mb_artist,
                    mb_album=result.mb_album,
                    release_year=result.release_year,
                    release_type=result.release_type,
                    artist_country=result.artist_country,
                    artist_type=result.artist_type,
                    isrc=result.isrc,
                    match_score=result.match_score,
                    disambiguation=result.disambiguation,
                    genres=result.genres,
                )
                if metadata_id:
                    await self._database.async_link_matching_plays_metadata(
                        artist=job.artist,
                        title=job.title,
                        metadata_id=metadata_id,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug(
                    "Unexpected error enriching %s - %s: %s",
                    job.artist,
                    job.title,
                    err,
                )
            finally:
                self._queued_keys.discard(job.lookup_key)
                self._queue.task_done()
