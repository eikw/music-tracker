"""Constants for the Music Tracker integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "music_tracker"
NAME: Final = "Music Tracker"
VERSION: Final = "0.6.0"

DB_FILENAME: Final = "music_tracker.db"

# Configuration & Options keys
CONF_ENTITIES: Final = "entities"
CONF_MIN_PLAY_SECONDS: Final = "min_play_seconds"
CONF_DEDUP_COOLDOWN_SECONDS: Final = "dedup_cooldown_seconds"
CONF_ONLY_MUSIC: Final = "only_music"
CONF_STRICT_CONTENT_TYPE: Final = "strict_content_type"
CONF_REQUIRE_ARTIST: Final = "require_artist"
CONF_IGNORED_SOURCES: Final = "ignored_sources"
CONF_IGNORED_ARTISTS: Final = "ignored_artists"
CONF_ENABLE_MUSICBRAINZ: Final = "enable_musicbrainz"
CONF_MUSICBRAINZ_CONTACT: Final = "musicbrainz_contact"
CONF_MUSICBRAINZ_MIN_SCORE: Final = "musicbrainz_min_score"

# Defaults
DEFAULT_MIN_PLAY_SECONDS: Final = 30
DEFAULT_DEDUP_COOLDOWN_SECONDS: Final = 120
DEFAULT_ONLY_MUSIC: Final = True
DEFAULT_STRICT_CONTENT_TYPE: Final = False
DEFAULT_REQUIRE_ARTIST: Final = True
DEFAULT_IGNORED_SOURCES: Final[list[str]] = []
DEFAULT_IGNORED_ARTISTS: Final[list[str]] = []
DEFAULT_ENABLE_MUSICBRAINZ: Final = False
DEFAULT_MUSICBRAINZ_CONTACT: Final = ""
DEFAULT_MUSICBRAINZ_MIN_SCORE: Final = 85

# Short-track & session constants
SHORT_TRACK_RATIO: Final = 0.5
MIN_SHORT_TRACK_SECONDS: Final = 5.0
SESSION_RESET_TIMEOUT_SECONDS: Final = 300
MAX_COOLDOWN_SECONDS: Final = 300.0
COOLDOWN_DURATION_RATIO: Final = 0.8

# Non-music content types rejected when only_music is enabled
NON_MUSIC_CONTENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        "video",
        "tvshow",
        "movie",
        "episode",
        "channel",
        "trailer",
        "game",
    }
)

# Android package -> friendly display name mapping
KNOWN_ANDROID_APPS: Final[dict[str, str]] = {
    "com.google.android.apps.youtube.music": "YouTube Music",
    "com.spotify.music": "Spotify",
    "com.apple.android.music": "Apple Music",
    "com.aspiro.tidal": "TIDAL",
    "deezer.android.app": "Deezer",
    "com.soundcloud.android": "SoundCloud",
    "com.amazon.mp3": "Amazon Music",
    "org.videolan.vlc": "VLC",
    "com.plexapp.android": "Plex",
    "tv.plex.labs.plexamp": "Plexamp",
    "com.foobar2000.foobar2000": "foobar2000",
    "com.symfonium.music.player": "Symfonium",
    "com.qobuz.music": "Qobuz",
    "com.bandcamp.android": "Bandcamp",
    "com.maxmpz.audioplayer": "Poweramp",
    "com.pandora.android": "Pandora",
}

# Services
SERVICE_GET_STATISTICS: Final = "get_statistics"
SERVICE_LOG_PLAY: Final = "log_play"
SERVICE_UPDATE_PLAY: Final = "update_play"
SERVICE_DELETE_PLAY: Final = "delete_play"
SERVICE_BACKFILL_MUSICBRAINZ: Final = "backfill_musicbrainz"

ATTR_PERIOD: Final = "period"
ATTR_LIMIT: Final = "limit"
ATTR_PLAY_ID: Final = "play_id"
ATTR_TITLE: Final = "title"
ATTR_ARTIST: Final = "artist"
ATTR_FEATURED: Final = "featured"
ATTR_ALBUM: Final = "album"
ATTR_DURATION_SEC: Final = "duration_sec"
ATTR_SOURCE_NAME: Final = "source_name"
ATTR_PLAYED_AT: Final = "played_at"

DEFAULT_MANUAL_SOURCE: Final = "Manuell"
DEFAULT_STATISTICS_LIMIT: Final = 10
LOW_CONFIDENCE_THRESHOLD: Final = 0.5
VALID_PERIODS: Final[tuple[str, ...]] = ("today", "week", "month", "year", "all")

# Frontend
FRONTEND_URL_PATH: Final = "/music_tracker/music-tracker-card.js"
