"""Scrobble and cross-device deduplication logic for Music Tracker."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from homeassistant.helpers.event import async_call_later

from .const import (
    DEFAULT_DEDUP_COOLDOWN_SECONDS,
    DEFAULT_MIN_PLAY_SECONDS,
    DEFAULT_ONLY_MUSIC,
    DEFAULT_REQUIRE_ARTIST,
    DEFAULT_STRICT_CONTENT_TYPE,
    MIN_SHORT_TRACK_SECONDS,
    NON_MUSIC_CONTENT_TYPES,
    SESSION_RESET_TIMEOUT_SECONDS,
    SHORT_TRACK_RATIO,
)
from .normalizer import (
    NormalizedPlayback,
    compute_metadata_confidence,
    parse_artist_title_with_confidence,
    requires_artist_title_pattern,
    strip_redundant_artist_prefix,
)

if TYPE_CHECKING:
    from homeassistant.core import CALLBACK_TYPE, HomeAssistant
    pass

_LOGGER = logging.getLogger(__name__)

ScrobbleCallback = Callable[[NormalizedPlayback, datetime], Awaitable[None]]


@dataclass(slots=True)
class TrackerConfig:
    """Configuration options for the MusicTracker."""

    min_play_seconds: int = DEFAULT_MIN_PLAY_SECONDS
    dedup_cooldown_seconds: int = DEFAULT_DEDUP_COOLDOWN_SECONDS
    only_music: bool = DEFAULT_ONLY_MUSIC
    strict_content_type: bool = DEFAULT_STRICT_CONTENT_TYPE
    require_artist: bool = DEFAULT_REQUIRE_ARTIST
    ignored_sources: tuple[str, ...] = ()


@dataclass(slots=True)
class _EntitySession:
    """Active playback session for a single entity."""

    track_key: tuple[str, str]
    playback: NormalizedPlayback
    scrobbled: bool = False
    elapsed_sec: float = 0.0
    started_monotonic: float | None = None
    timer_cancel: CALLBACK_TYPE | None = None
    reset_timer_cancel: CALLBACK_TYPE | None = None


@dataclass(slots=True)
class MusicTracker:
    """Manages scrobble timers, pause/resume handling, and cross-device deduplication."""

    hass: HomeAssistant
    on_scrobble: ScrobbleCallback
    config: TrackerConfig = field(default_factory=TrackerConfig)
    on_duplicate: ScrobbleCallback | None = None
    _sessions: dict[str, _EntitySession] = field(default_factory=dict, init=False)
    _recent_scrobbles: dict[tuple[str, str], float] = field(
        default_factory=dict, init=False
    )

    def update_config(self, config: TrackerConfig) -> None:
        """Update tracker configuration."""
        self.config = config

    @staticmethod
    def normalize_track_key(artist: str | None, title: str) -> tuple[str, str]:
        """Build a normalized (artist, title) key for deduplication."""
        return ((artist or "").strip().lower(), title.strip().lower())

    @staticmethod
    def _resolve_playback(playback: NormalizedPlayback) -> NormalizedPlayback | None:
        """Apply source-specific filtering/parsing (e.g. YouTube 'Artist - Title')."""
        if requires_artist_title_pattern(playback):
            parsed = parse_artist_title_with_confidence(playback.title)
            if parsed is None:
                return None
            artist, title, confidence = parsed
            return replace(
                playback,
                artist=artist,
                title=title,
                parse_confidence=confidence,
            )
        if playback.title and playback.artist:
            cleaned_title = strip_redundant_artist_prefix(
                playback.artist, playback.title
            )
            meta_conf = compute_metadata_confidence(
                cleaned_title,
                playback.artist,
                album=playback.album,
                duration_sec=playback.duration_sec,
                source_app=playback.source_app,
            )
            if cleaned_title != playback.title or meta_conf < playback.parse_confidence:
                return replace(
                    playback,
                    title=cleaned_title,
                    parse_confidence=min(playback.parse_confidence, meta_conf),
                )
        return playback

    def _passes_filters(self, playback: NormalizedPlayback) -> bool:
        """Return True if a resolved playback passes all configured filters."""
        if not playback.title:
            return False

        if self.config.require_artist and not playback.artist:
            return False

        if (
            self.config.strict_content_type
            and playback.entity_id.startswith("media_player.")
            and playback.content_type != "music"
        ):
            return False

        if (
            self.config.only_music
            and playback.content_type is not None
            and playback.content_type in NON_MUSIC_CONTENT_TYPES
        ):
            return False

        if self.config.ignored_sources:
            ignored_lower = {
                src.strip().lower()
                for src in self.config.ignored_sources
                if src.strip()
            }
            candidates = {
                val.strip().lower()
                for val in (playback.source_app, playback.source_id)
                if val
            }
            if ignored_lower & candidates:
                return False

        return True

    def should_track(self, playback: NormalizedPlayback) -> bool:
        """Return True if the playback passes all configured filters."""
        resolved = self._resolve_playback(playback)
        if resolved is None:
            return False
        return self._passes_filters(resolved)

    def _compute_threshold_seconds(self, playback: NormalizedPlayback) -> float:
        """Compute required playback duration before scrobbling."""
        base = float(self.config.min_play_seconds)
        if playback.duration_sec is not None and playback.duration_sec > 0:
            short_limit = max(
                MIN_SHORT_TRACK_SECONDS, playback.duration_sec * SHORT_TRACK_RATIO
            )
            return min(base, short_limit)
        return base

    def _cancel_session_timers(self, session: _EntitySession) -> None:
        """Cancel any active scrobble or reset timers on a session."""
        if session.timer_cancel is not None:
            session.timer_cancel()
            session.timer_cancel = None
        if session.reset_timer_cancel is not None:
            session.reset_timer_cancel()
            session.reset_timer_cancel = None

    def _accumulate_elapsed(self, session: _EntitySession) -> None:
        """Update elapsed playback seconds when pausing or stopping."""
        if session.started_monotonic is not None:
            session.elapsed_sec += max(0.0, time.monotonic() - session.started_monotonic)
            session.started_monotonic = None

    def _schedule_scrobble_timer(self, entity_id: str, session: _EntitySession) -> None:
        """Schedule the delayed scrobble check for a session."""
        threshold = self._compute_threshold_seconds(session.playback)
        remaining = max(0.0, threshold - session.elapsed_sec)
        session.started_monotonic = time.monotonic()

        async def _timer_fired(_now: datetime) -> None:
            session.timer_cancel = None
            await self._handle_timer_fired(entity_id, session.track_key)

        session.timer_cancel = async_call_later(self.hass, remaining, _timer_fired)

    def _schedule_reset_timer(self, entity_id: str, session: _EntitySession) -> None:
        """Schedule session cleanup after prolonged idle/off/stopped state."""
        if session.reset_timer_cancel is not None:
            return

        async def _reset_fired(_now: datetime) -> None:
            session.reset_timer_cancel = None
            current = self._sessions.get(entity_id)
            if current is session:
                self._sessions.pop(entity_id, None)

        session.reset_timer_cancel = async_call_later(
            self.hass, SESSION_RESET_TIMEOUT_SECONDS, _reset_fired
        )

    def _is_duplicate_recent(self, track_key: tuple[str, str], now_mono: float) -> bool:
        """Check whether the same track was scrobbled recently across any entity."""
        # Prune expired entries
        cooldown = float(self.config.dedup_cooldown_seconds)
        expired = [
            key
            for key, ts in self._recent_scrobbles.items()
            if (now_mono - ts) >= cooldown
        ]
        for key in expired:
            del self._recent_scrobbles[key]

        last_ts = self._recent_scrobbles.get(track_key)
        return last_ts is not None and (now_mono - last_ts) < cooldown

    async def _handle_timer_fired(
        self, entity_id: str, expected_key: tuple[str, str]
    ) -> None:
        """Finalize scrobble when the minimum play timer completes."""
        session = self._sessions.get(entity_id)
        if session is None or session.track_key != expected_key or session.scrobbled:
            return

        self._accumulate_elapsed(session)
        session.scrobbled = True

        now_mono = time.monotonic()
        if self._is_duplicate_recent(session.track_key, now_mono):
            _LOGGER.debug(
                "Skipping duplicate scrobble for %s - %s from %s",
                session.playback.artist,
                session.playback.title,
                entity_id,
            )
            if self.on_duplicate is not None:
                await self.on_duplicate(session.playback, datetime.now(UTC))
            return

        self._recent_scrobbles[session.track_key] = now_mono
        await self.on_scrobble(session.playback, datetime.now(UTC))

    def _pause_or_stop_session(self, entity_id: str, state_raw: str) -> None:
        """Pause or schedule reset for an entity session."""
        existing = self._sessions.get(entity_id)
        if existing is None:
            return
        self._accumulate_elapsed(existing)
        if existing.timer_cancel is not None:
            existing.timer_cancel()
            existing.timer_cancel = None

        if state_raw != "paused":
            self._schedule_reset_timer(entity_id, existing)

    async def handle_playback(self, playback: NormalizedPlayback) -> None:
        """Process a normalized playback state update."""
        entity_id = playback.entity_id
        existing = self._sessions.get(entity_id)

        if not playback.is_playing:
            self._pause_or_stop_session(entity_id, playback.state_raw)
            if entity_id.endswith("_media_session"):
                paired_notif = f"{entity_id.removesuffix('_media_session')}_last_notification"
                notif_session = self._sessions.get(paired_notif)
                if notif_session is not None and not notif_session.scrobbled:
                    self._pause_or_stop_session(paired_notif, playback.state_raw)
            return

        resolved = self._resolve_playback(playback)
        if resolved is None or not resolved.title or not self._passes_filters(resolved):
            if existing is not None:
                self._cancel_session_timers(existing)
                self._sessions.pop(entity_id, None)
            return

        track_key = self.normalize_track_key(resolved.artist, resolved.title)
        playback = resolved

        if existing is not None and existing.track_key == track_key:
            # Cancel any pending idle-reset timer on resume
            if existing.reset_timer_cancel is not None:
                existing.reset_timer_cancel()
                existing.reset_timer_cancel = None
            existing.playback = playback

            if existing.scrobbled:
                return

            if existing.timer_cancel is None:
                self._schedule_scrobble_timer(entity_id, existing)
            return

        # New track on this entity
        if existing is not None:
            self._cancel_session_timers(existing)

        session = _EntitySession(track_key=track_key, playback=playback)
        self._sessions[entity_id] = session
        self._schedule_scrobble_timer(entity_id, session)

    def stop(self) -> None:
        """Cancel all active timers and clear session state."""
        for session in self._sessions.values():
            self._cancel_session_timers(session)
        self._sessions.clear()
