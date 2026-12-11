"""Normalize Home Assistant media_player and media_session states."""

from __future__ import annotations

import re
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
    content_id: str | None = None
    active_child_entity_id: str | None = None
    parse_confidence: float = 1.0


_PLACEHOLDER_STRINGS: frozenset[str] = frozenset(
    {"null", "none", "unknown", "unavailable", "<unknown>"}
)
_GENERIC_SOURCE_PLACEHOLDERS: frozenset[str] = frozenset(
    {"automatic", "auto", "default", "standard", "none"}
)
_KNOWN_MEDIA_PLAYER_APPS: dict[str, str] = {
    **{k.lower(): v for k, v in KNOWN_ANDROID_APPS.items()},
    "com.google.android.youtube": "YouTube",
    "233637de": "YouTube",
    "spotify.exe": "Spotify",
    "spotify": "Spotify",
}
_ARTIST_TITLE_RE = re.compile(r"^(.+?)\s+[-–—]\s+(.+)$")
_YOUTUBE_CAST_APP_ID = "233637de"
_BROWSER_SOURCE_RE = re.compile(
    r"(?:^|[^a-z0-9])(chrome|chromium|firefox|msedge|microsoft\s+edge|edge|brave|opera|vivaldi|safari|waterfox|librewolf|zen|arc|floorp|thorium|browser)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_FEATURED_PAREN_RE = re.compile(
    r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring)\s+([^\)\]]+)[\)\]]",
    re.IGNORECASE,
)
_FEATURED_INLINE_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring)\s+(.+)$",
    re.IGNORECASE,
)
_COLLAB_SPLIT_RE = re.compile(
    r"\s*(?:,|&|\bund\b|\band\b|\bx\b|\bvs\.?\b)\s*",
    re.IGNORECASE,
)
_ARTICLE_PREFIX_RE = re.compile(r"^(?:the|die|der|das)\s+", re.IGNORECASE)
_VIDEO_NOISE_TAG_RE = re.compile(
    r"\s*[\(\[]\s*(?:"
    r"(?:official|offizielles?)\s+(?:music\s+|musik\s+|lyric\s+|4k\s+|hd\s+)?"
    r"(?:video|musikvideo|audio|visualizer)"
    r"|music\s+video|musikvideo|lyric\s+video|official\s+hd"
    r"|hd|4k|1080p"
    r")\s*[\)\]]\s*$",
    re.IGNORECASE,
)

DEFAULT_UNSPLIT_ARTISTS: frozenset[str] = frozenset(
    {
        "above & beyond",
        "angus & julia stone",
        "blood, sweat & tears",
        "bob marley & the wailers",
        "bruce springsteen & the e street band",
        "chase & status",
        "crosby, stills & nash",
        "crosby, stills, nash & young",
        "daryl hall & john oates",
        "earth, wind & fire",
        "emerson, lake & palmer",
        "florence + the machine",
        "hall & oates",
        "huey lewis & the news",
        "kool & the gang",
        "mumford & sons",
        "nick cave & the bad seeds",
        "of monsters and men",
        "peter, paul and mary",
        "simon & garfunkel",
        "sly & the family stone",
        "tegan and sara",
        "tom petty and the heartbreakers",
        "tyler, the creator",
        "zeal & ardor",
    }
)


def _split_collab_segment_with_confidence(
    segment: str,
    exceptions: frozenset[str],
    known_artists: frozenset[str] | None = None,
) -> tuple[list[str], float]:
    """Split a single artist segment on collaboration delimiters and return confidence."""
    cleaned = _clean_str(segment)
    if not cleaned:
        return [], 1.0
    if cleaned.lower() in exceptions:
        return [cleaned], 1.0

    parts: list[str] = []
    delims_used: list[str] = []
    skipped_article = False
    pos = 0
    for match in _COLLAB_SPLIT_RE.finditer(cleaned):
        delim = match.group(0).strip().lower()
        right_rest = cleaned[match.end() :].lstrip()
        # Do not split backing bands like "Nick Cave & The Bad Seeds"
        if delim in {"&", "and", "und"} and _ARTICLE_PREFIX_RE.match(right_rest):
            skipped_article = True
            continue
        left_part = _clean_str(cleaned[pos : match.start()])
        if left_part:
            parts.append(left_part)
            delims_used.append(delim)
        pos = match.end()

    tail = _clean_str(cleaned[pos:])
    if tail:
        parts.append(tail)

    if len(parts) <= 1:
        return parts or [cleaned], (0.95 if skipped_article else 1.0)

    if any(d in {"&", "and", "und"} for d in delims_used):
        conf = 0.45
    elif any(d == "x" for d in delims_used):
        conf = 0.70
    elif any(d in {"vs", "vs."} for d in delims_used):
        conf = 0.80
    else:
        conf = 0.85

    if known_artists:
        known_count = sum(1 for p in parts if p.lower() in known_artists)
        if known_count == len(parts):
            conf += 0.35
        elif known_count > 0:
            conf += 0.20

    single_word_all = all(len(p.split()) == 1 for p in parts)
    if any(d in {"&", "and", "und"} for d in delims_used) and single_word_all:
        conf -= 0.15
    if any(len(p) <= 2 for p in parts):
        conf -= 0.15
    if (
        len(parts) >= 3
        and any(d in {"&", "and", "und"} for d in delims_used)
        and single_word_all
    ):
        conf -= 0.15
    if any(len(p.split()) >= 2 and any(ch.isdigit() for ch in p) for p in parts):
        conf += 0.10

    return parts, round(max(0.0, min(1.0, conf)), 2)


def _split_collab_segment(
    segment: str,
    exceptions: frozenset[str],
) -> list[str]:
    """Split a single artist segment on collaboration delimiters unless excepted."""
    parts, _ = _split_collab_segment_with_confidence(segment, exceptions)
    return parts


def split_artists_with_confidence(
    raw_artist: str | None,
    raw_title: str | None = None,
    *,
    unsplit_exceptions: set[str] | frozenset[str] | None = None,
    known_artists: set[str] | frozenset[str] | None = None,
) -> tuple[list[tuple[str, str]], float]:
    """Split artist metadata into [(artist, role), ...] and return parse confidence."""
    exceptions = (
        DEFAULT_UNSPLIT_ARTISTS | {e.strip().lower() for e in unsplit_exceptions}
        if unsplit_exceptions
        else DEFAULT_UNSPLIT_ARTISTS
    )
    known_lower = (
        frozenset(k.strip().lower() for k in known_artists if k.strip())
        if known_artists
        else None
    )

    primary_raw = _clean_str(raw_artist)
    featured_segments: list[str] = []

    if primary_raw:
        # Extract "(feat. ...)" / "[feat. ...]" from artist string
        for m in _FEATURED_PAREN_RE.finditer(primary_raw):
            featured_segments.append(m.group(1))
        primary_without_parens = _clean_str(_FEATURED_PAREN_RE.sub("", primary_raw))

        # Extract trailing "feat. ..." / "ft. ..." / "featuring ..."
        if primary_without_parens:
            inline_match = _FEATURED_INLINE_RE.search(primary_without_parens)
            if inline_match:
                featured_segments.append(inline_match.group(1))
                primary_raw = _clean_str(
                    primary_without_parens[: inline_match.start()]
                )
            else:
                primary_raw = primary_without_parens
        else:
            primary_raw = None

    # Also extract featured artists from track title, e.g. "Song (feat. Guest)"
    cleaned_title = _clean_str(raw_title)
    if cleaned_title:
        for m in _FEATURED_PAREN_RE.finditer(cleaned_title):
            featured_segments.append(m.group(1))
        inline_title_match = _FEATURED_INLINE_RE.search(
            _FEATURED_PAREN_RE.sub("", cleaned_title)
        )
        if inline_title_match:
            featured_segments.append(inline_title_match.group(1))

    result: list[tuple[str, str]] = []
    seen_lower: set[str] = set()
    min_confidence = 1.0

    if primary_raw:
        prim_parts, prim_conf = _split_collab_segment_with_confidence(
            primary_raw, exceptions, known_lower
        )
        min_confidence = min(min_confidence, prim_conf)
        for artist_name in prim_parts:
            key = artist_name.lower()
            if key not in seen_lower:
                seen_lower.add(key)
                result.append((artist_name, "primary"))

    for seg in featured_segments:
        feat_parts, feat_conf = _split_collab_segment_with_confidence(
            seg, exceptions, known_lower
        )
        if len(feat_parts) > 1:
            min_confidence = min(min_confidence, feat_conf)
        for artist_name in feat_parts:
            key = artist_name.lower()
            if key not in seen_lower:
                seen_lower.add(key)
                result.append((artist_name, "featured"))

    return result, min_confidence


def split_artists(
    raw_artist: str | None,
    raw_title: str | None = None,
    *,
    unsplit_exceptions: set[str] | frozenset[str] | None = None,
) -> list[tuple[str, str]]:
    """Split artist metadata (and title feat. tags) into [(artist, role), ...]."""
    entries, _ = split_artists_with_confidence(
        raw_artist,
        raw_title,
        unsplit_exceptions=unsplit_exceptions,
    )
    return entries


def is_youtube_shorts_url(content_id: str | None) -> bool:
    """Return True if content_id is a YouTube Shorts URL."""
    if not content_id:
        return False
    cid_lower = content_id.strip().lower()
    return ("youtube.com" in cid_lower or "youtu.be" in cid_lower) and (
        "/shorts/" in cid_lower or cid_lower.endswith("/shorts")
    )


def is_youtube_video_source(
    source_app: str | None,
    source_id: str | None = None,
    content_id: str | None = None,
) -> bool:
    """Return True if the source is standard YouTube (excluding YouTube Music)."""
    if content_id:
        cid_lower = content_id.strip().lower()
        if (
            ("youtube.com" in cid_lower or "youtu.be" in cid_lower)
            and "music.youtube.com" not in cid_lower
        ):
            return True

    candidates = [
        val.strip().lower()
        for val in (source_app, source_id)
        if val and val.strip()
    ]
    if not candidates:
        return False

    for val in candidates:
        if any(
            token in val
            for token in ("youtube music", "youtube.music", "youtubemusic", "ytmusic")
        ):
            return False

    return any(
        "youtube" in val or val == _YOUTUBE_CAST_APP_ID for val in candidates
    )


def is_browser_source(
    source_app: str | None, source_id: str | None = None
) -> bool:
    """Return True if the source appears to be a desktop web browser."""
    return any(
        bool(val and _BROWSER_SOURCE_RE.search(val.strip()))
        for val in (source_app, source_id)
    )


def requires_artist_title_pattern(playback: NormalizedPlayback) -> bool:
    """Return True if playback comes from YouTube or an unlabelled browser tab."""
    if is_youtube_video_source(
        playback.source_app, playback.source_id, playback.content_id
    ):
        return True

    if is_browser_source(playback.source_app, playback.source_id):
        return not playback.album

    return False


_VIDEO_TITLE_HINT_RE = re.compile(
    r"(?:\b(?:kanal|vod|vlog|gameplay|reaction|livestream|podcast|folge|episode|unboxing|tutorial|let'?s\s+play|update\s+zur|ganze\s+wahrheit|making\s+of|behind\s+the\s+scenes|compilation)\b|\b(?:part|teil|staffel)\s*\d+\b|\bep\.?\s*\d+\b)",
    re.IGNORECASE,
)
_ALL_CAPS_WORDS_RE = re.compile(r"\b[A-ZÄÖÜ]{3,}(?:[\s,]+[A-ZÄÖÜ]{3,})+\b")
_CHANNEL_ARTIST_SUFFIX_RE = re.compile(
    r"(?:vod|tv|lp|gaming|channel|kanal|clips)$",
    re.IGNORECASE,
)
_HASHTAG_RE = re.compile(r"(?:^|\s)#\w{2,}")
_NUMERIC_ARTIST_RE = re.compile(r"^#?\d+$")
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_TRUSTED_MUSIC_APPS: frozenset[str] = frozenset(
    {
        "youtube music",
        "spotify",
        "apple music",
        "tidal",
        "deezer",
        "soundcloud",
        "amazon music",
        "plexamp",
        "foobar2000",
        "symfonium",
        "qobuz",
        "bandcamp",
        "poweramp",
        "pandora",
    }
)


def _is_trusted_music_app(source_app: str | None) -> bool:
    """Return True if source_app is a dedicated music streaming/player app."""
    if not source_app:
        return False
    return source_app.strip().lower() in _TRUSTED_MUSIC_APPS


def compute_metadata_confidence(
    title: str | None,
    artist: str | None,
    *,
    album: str | None = None,
    duration_sec: float | None = None,
    source_app: str | None = None,
) -> float:
    """Estimate confidence that a playback is an actual music track."""
    trusted_with_album = _is_trusted_music_app(source_app) and bool(album)
    untrusted_source = not _is_trusted_music_app(source_app)

    conf = 1.0
    if duration_sec is not None:
        if duration_sec > 2700:
            conf -= 0.60
        elif duration_sec > 900:
            conf -= 0.35 if trusted_with_album else 0.60
        elif duration_sec < 20 and (untrusted_source or not album):
            conf -= 0.25

    if title:
        stripped_title = title.strip()
        if _VIDEO_TITLE_HINT_RE.search(stripped_title):
            conf -= 0.55
        if _ALL_CAPS_WORDS_RE.search(stripped_title) or stripped_title.endswith(("...", "…")):
            conf -= 0.30 if trusted_with_album else 0.55
        if "|" in stripped_title:
            conf -= 0.55
        if _HASHTAG_RE.search(stripped_title):
            conf -= 0.55
        if _EMOJI_RE.search(stripped_title):
            conf -= 0.40

    if artist:
        stripped_artist = artist.strip()
        if _CHANNEL_ARTIST_SUFFIX_RE.search(stripped_artist) and (
            untrusted_source or not album
        ):
            conf -= 0.55
        if _NUMERIC_ARTIST_RE.match(stripped_artist):
            conf -= 0.60
        if _ALL_CAPS_WORDS_RE.search(stripped_artist):
            conf -= 0.30 if trusted_with_album else 0.55
        if _EMOJI_RE.search(stripped_artist):
            conf -= 0.40
        if (untrusted_source and not album) and (
            len(stripped_artist) > 50 or len(stripped_artist.split()) > 6
        ):
            conf -= 0.50

    return round(max(0.0, min(1.0, conf)), 2)


def clean_video_title(title: str) -> str:
    """Strip trailing YouTube video-noise tags like '(Offizielles Video)'."""
    cleaned = title.strip()
    while True:
        updated = _VIDEO_NOISE_TAG_RE.sub("", cleaned).strip()
        if updated == cleaned or not updated:
            break
        cleaned = updated
    return cleaned


def strip_redundant_artist_prefix(artist: str | None, title: str) -> str:
    """Strip a redundant 'Artist - ' prefix from title when it matches artist."""
    if not artist or not title:
        return title
    artist_clean = artist.strip()
    title_clean = title.strip()
    if not artist_clean or not title_clean:
        return title_clean
    pattern = re.compile(
        rf"^{re.escape(artist_clean)}\s+[-–—]\s+(.+)$",
        re.IGNORECASE,
    )
    match = pattern.match(title_clean)
    if match:
        stripped = _clean_str(match.group(1))
        if stripped:
            return clean_video_title(stripped)
    return title_clean


def parse_artist_title_with_confidence(
    raw_title: str | None,
) -> tuple[str, str, float] | None:
    """Parse an 'Artist - Title' string into (artist, title, confidence) or None."""
    if not raw_title:
        return None
    stripped = raw_title.strip()
    match = _ARTIST_TITLE_RE.match(stripped)
    if not match:
        return None
    artist = _clean_str(match.group(1))
    title = _clean_str(match.group(2))
    if not artist or not title:
        return None
    if artist.lower() == "youtube" or title.lower() == "youtube":
        return None
    cleaned_title = clean_video_title(title)
    if not cleaned_title:
        return None

    conf = 0.95
    sep_count = len(re.findall(r"\s+[-–—]\s+", stripped))
    if sep_count == 2:
        conf -= 0.25
    elif sep_count >= 3:
        conf -= 0.50

    artist_words = len(artist.split())
    if len(artist) > 50 or artist_words > 6:
        conf -= 0.50
    elif artist_words >= 5:
        conf -= 0.35
    if len(artist) <= 1 or len(cleaned_title) <= 1:
        conf -= 0.35
    if "|" in artist or "#" in artist or "|" in cleaned_title or _HASHTAG_RE.search(cleaned_title):
        conf -= 0.50

    return artist, cleaned_title, round(max(0.0, min(1.0, conf)), 2)


def parse_artist_title(raw_title: str | None) -> tuple[str, str] | None:
    """Parse an 'Artist - Title' string into (artist, title) or return None."""
    parsed = parse_artist_title_with_confidence(raw_title)
    if parsed is None:
        return None
    return parsed[0], parsed[1]


def _clean_str(value: Any) -> str | None:
    """Return a stripped non-empty string or None, ignoring sentinel placeholders."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in _PLACEHOLDER_STRINGS:
        return None
    return text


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


def is_last_notification_sensor(state: State) -> bool:
    """Return True if a sensor state looks like an Android Last Notification sensor."""
    if state.domain != "sensor":
        return False
    attrs = state.attributes
    return "package" in attrs and ("android.title" in attrs or "android.text" in attrs)


def _detect_service_from_hints(
    content_id: str | None,
    picture_url: str | None,
) -> str | None:
    """Infer streaming service from media_content_id or entity_picture URL."""
    for raw in (content_id, picture_url):
        if not raw:
            continue
        val = raw.strip().lower()
        if "spotify:" in val or "open.spotify.com" in val or "scdn.co" in val:
            return "Spotify"
        if "music.youtube.com" in val or "ytmusic:" in val:
            return "YouTube Music"
        if "youtube.com" in val or "youtu.be" in val or "i.ytimg.com" in val:
            return "YouTube"
        if "tidal:" in val or "tidal.com" in val:
            return "TIDAL"
        if "deezer:" in val or "deezer.com" in val or "dzcdn.net" in val:
            return "Deezer"
        if "soundcloud:" in val or "soundcloud.com" in val or "sndcdn.com" in val:
            return "SoundCloud"
        if "music.apple.com" in val or "apple_music:" in val or "mzstatic.com" in val:
            return "Apple Music"
    return None


def _resolve_media_player_source(
    attrs: dict[str, Any],
    content_id: str | None,
) -> tuple[str | None, str | None]:
    """Resolve friendly source_app and source_id for a media_player entity."""
    app_name = _clean_str(attrs.get("app_name"))
    app_id = _clean_str(attrs.get("app_id"))
    raw_source = _clean_str(attrs.get("source"))
    source_attr = (
        None
        if raw_source and raw_source.lower() in _GENERIC_SOURCE_PLACEHOLDERS
        else raw_source
    )
    picture_url = _clean_str(attrs.get("entity_picture") or attrs.get("media_image_url"))
    inferred = _detect_service_from_hints(content_id, picture_url)

    def _map_app(val: str | None) -> str | None:
        if not val:
            return None
        if val.lower() in _GENERIC_SOURCE_PLACEHOLDERS:
            return None
        return _KNOWN_MEDIA_PLAYER_APPS.get(val.lower(), val)

    mapped_app_name = _map_app(app_name)
    mapped_app_id = _map_app(app_id)
    source_app: str | None = None

    if mapped_app_name:
        if inferred and is_browser_source(mapped_app_name, mapped_app_id):
            source_app = inferred
        else:
            source_app = mapped_app_name
    elif mapped_app_id:
        source_app = (
            inferred
            if inferred and is_browser_source(mapped_app_id, None)
            else mapped_app_id
        )
    elif inferred:
        source_app = inferred
    else:
        source_app = _map_app(source_attr)
        if source_app is None and isinstance(attrs.get("source_list"), (list, tuple)):
            candidates = [
                mapped
                for raw in attrs["source_list"]
                if isinstance(raw, str)
                and (mapped := _map_app(_clean_str(raw))) is not None
            ]
            if len(candidates) == 1:
                source_app = candidates[0]

    source_id = app_id or source_attr or source_app
    return source_app, source_id


def _normalize_media_player(state: State) -> NormalizedPlayback:
    """Normalize a media_player entity state."""
    attrs = dict(state.attributes)
    state_lower = state.state.lower()
    duration = _to_float(attrs.get("media_duration"))
    position = _to_float(attrs.get("media_position"))
    content_type = _clean_str(attrs.get("media_content_type"))
    content_id = _clean_str(attrs.get("media_content_id"))
    source_app, source_id = _resolve_media_player_source(attrs, content_id)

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
        source_app=source_app,
        source_id=source_id,
        content_id=content_id,
        active_child_entity_id=_clean_str(attrs.get("active_child")),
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


def _normalize_last_notification(state: State) -> NormalizedPlayback | None:
    """Normalize an Android Companion App last_notification sensor state."""
    attrs = state.attributes
    pkg = _clean_str(attrs.get("package"))
    if not pkg:
        return None

    category = _clean_str(attrs.get("category"))
    category_lower = category.lower() if category else None
    if category_lower is not None and category_lower != "transport":
        return None

    if category_lower != "transport" and pkg not in KNOWN_ANDROID_APPS:
        return None

    title = _clean_str(attrs.get("android.title"))
    if not title:
        return None

    return NormalizedPlayback(
        entity_id=state.entity_id,
        is_playing=True,
        state_raw="playing",
        title=title,
        artist=_clean_str(attrs.get("android.text")),
        album=_clean_str(attrs.get("android.subText")),
        duration_sec=None,
        position_sec=None,
        content_type="music",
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

    if state.domain == "sensor" and is_last_notification_sensor(state):
        return _normalize_last_notification(state)

    return None
