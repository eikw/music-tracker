"""Normalize Home Assistant media_player and media_session states."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .const import KNOWN_ANDROID_APPS

if TYPE_CHECKING:
    from homeassistant.core import State


@dataclass(frozen=True, slots=True)
class NormalizedPlayback:
    """Unified representation of a media playback state."""

    entity_id: str
    is_playing: bool
    state_raw: str
    title: str | None
    artist: str | None
    album: str | None
    duration_sec: float | None
    position_sec: float | None
    content_type: str | None
    source_app: str | None
    source_id: str | None = None


def _clean_str(value: Any) -> str | None:
    """Return a stripped non-empty string or None."""
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _to_float(value: Any) -> float | None:
    """Safely convert a value to float or None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_media_session_sensor(state: State) -> bool:
    """Return True if a sensor state looks like an Android Media Session sensor."""
    if state.domain != "sensor":
        return False
    return any(
        key.startswith(("playback_state_", "title_"))
        for key in state.attributes
    )


def _normalize_media_player(state: State) -> NormalizedPlayback:
    """Normalize a media_player entity state."""
    attrs = state.attributes
    state_lower = state.state.lower()
    duration = _to_float(attrs.get("media_duration"))
    position = _to_float(attrs.get("media_position"))
    content_type = _clean_str(attrs.get("media_content_type"))
    source_raw = _clean_str(
        attrs.get("app_name") or attrs.get("app_id") or attrs.get("source")
    )
    source_id = _clean_str(attrs.get("app_id") or attrs.get("source") or source_raw)

    return NormalizedPlayback(
        entity_id=state.entity_id,
        is_playing=state_lower == "playing",
        state_raw=state_lower,
        title=_clean_str(attrs.get("media_title")),
        artist=_clean_str(attrs.get("media_artist")),
        album=_clean_str(attrs.get("media_album_name")),
        duration_sec=duration if duration is not None and duration > 0 else None,
        position_sec=position if position is not None and position >= 0 else None,
        content_type=content_type.lower() if content_type else None,
        source_app=source_raw,
        source_id=source_id,
    )


def _extract_session_packages(attrs: dict[str, Any]) -> list[str]:
    """Extract unique package names from Android Media Session attributes."""
    packages: list[str] = []
    seen: set[str] = set()
    for prefix in ("playback_state_", "title_"):
        for key in attrs:
            if key.startswith(prefix):
                pkg = key[len(prefix) :]
                if pkg and pkg not in seen:
                    seen.add(pkg)
                    packages.append(pkg)
    return packages


def _pick_active_package(
    attrs: dict[str, Any], packages: list[str]
) -> tuple[str | None, str]:
    """Pick the most relevant active or paused package from media session attributes."""
    playing_candidates: list[str] = []
    paused_candidates: list[str] = []

    for pkg in packages:
        pkg_state = _clean_str(attrs.get(f"playback_state_{pkg}"))
        pkg_state_lower = pkg_state.lower() if pkg_state else ""
        has_title = _clean_str(attrs.get(f"title_{pkg}")) is not None

        if pkg_state_lower == "playing":
            if has_title:
                return pkg, "playing"
            playing_candidates.append(pkg)
        elif pkg_state_lower == "paused":
            if has_title:
                paused_candidates.insert(0, pkg)
            else:
                paused_candidates.append(pkg)

    if playing_candidates:
        return playing_candidates[0], "playing"
    if paused_candidates:
        return paused_candidates[0], "paused"
    return None, "stopped"


def _normalize_media_session(state: State) -> NormalizedPlayback:
    """Normalize an Android Companion App media_session sensor state."""
    attrs = dict(state.attributes)
    packages = _extract_session_packages(attrs)
    pkg, pkg_state_lower = _pick_active_package(attrs, packages)

    if pkg is None:
        return NormalizedPlayback(
            entity_id=state.entity_id,
            is_playing=False,
            state_raw=state.state.lower(),
            title=None,
            artist=None,
            album=None,
            duration_sec=None,
            position_sec=None,
            content_type=None,
            source_app=None,
            source_id=None,
        )

    duration_ms = _to_float(attrs.get(f"duration_{pkg}"))
    position_ms = _to_float(attrs.get(f"playback_position_{pkg}"))

    return NormalizedPlayback(
        entity_id=state.entity_id,
        is_playing=pkg_state_lower == "playing",
        state_raw=pkg_state_lower,
        title=_clean_str(attrs.get(f"title_{pkg}")),
        artist=_clean_str(attrs.get(f"artist_{pkg}")),
        album=_clean_str(attrs.get(f"album_{pkg}")),
        duration_sec=(
            duration_ms / 1000.0
            if duration_ms is not None and duration_ms > 0
            else None
        ),
        position_sec=(
            position_ms / 1000.0
            if position_ms is not None and position_ms >= 0
            else None
        ),
        content_type=None,
        source_app=KNOWN_ANDROID_APPS.get(pkg, pkg),
        source_id=pkg,
    )


def normalize_state(state: State | None) -> NormalizedPlayback | None:
    """Normalize a Home Assistant State object into a NormalizedPlayback instance."""
    if state is None:
        return None

    if state.domain == "media_player":
        return _normalize_media_player(state)

    if state.domain == "sensor" and is_media_session_sensor(state):
        return _normalize_media_session(state)

    return None
