"""Unit tests for the state normalizer."""

from __future__ import annotations

from homeassistant.core import State

from custom_components.music_tracker.normalizer import (
    clean_video_title,
    is_browser_source,
    is_last_notification_sensor,
    is_media_session_sensor,
    is_youtube_shorts_url,
    is_youtube_video_source,
    normalize_state,
    parse_artist_title,
    parse_artist_title_with_confidence,
    split_artists,
    split_artists_with_confidence,
    strip_redundant_artist_prefix,
)


def test_normalize_media_player_desktop_without_content_type() -> None:
    """Desktop media_player without media_content_type is normalized properly."""
    state = State(
        "media_player.buro_desktop_medien",
        "playing",
        {
            "media_title": "Bohemian Rhapsody",
            "media_artist": "Queen",
            "media_album_name": "A Night at the Opera",
            "media_duration": 354,
            "media_position": 42,
            "app_name": "Spotify",
        },
    )

    result = normalize_state(state)
    assert result is not None
    assert result.entity_id == "media_player.buro_desktop_medien"
    assert result.is_playing is True
    assert result.state_raw == "playing"
    assert result.title == "Bohemian Rhapsody"
    assert result.artist == "Queen"
    assert result.album == "A Night at the Opera"
    assert result.duration_sec == 354.0
    assert result.position_sec == 42.0
    assert result.content_type is None
    assert result.source_app == "Spotify"


def test_normalize_media_player_paused() -> None:
    """Paused media_player sets is_playing=False and state_raw='paused'."""
    state = State(
        "media_player.living_room",
        "paused",
        {
            "media_title": "Time",
            "media_artist": "Pink Floyd",
            "media_content_type": "music",
        },
    )

    result = normalize_state(state)
    assert result is not None
    assert result.is_playing is False
    assert result.state_raw == "paused"
    assert result.content_type == "music"


def test_normalize_android_media_session_playing() -> None:
    """Android media_session sensor converts ms to sec and maps package name."""
    state = State(
        "sensor.pixel_10_pro_xl_media_session",
        "Playing",
        {
            "total_media_session_count": 2,
            "playback_state_com.google.android.youtube": "Paused",
            "title_com.google.android.youtube": "Some Video",
            "playback_state_com.google.android.apps.youtube.music": "Playing",
            "title_com.google.android.apps.youtube.music": "Stairway to Heaven",
            "artist_com.google.android.apps.youtube.music": "Led Zeppelin",
            "album_com.google.android.apps.youtube.music": "Led Zeppelin IV",
            "duration_com.google.android.apps.youtube.music": 214784,
            "playback_position_com.google.android.apps.youtube.music": 15000,
        },
    )

    assert is_media_session_sensor(state) is True
    result = normalize_state(state)
    assert result is not None
    assert result.is_playing is True
    assert result.state_raw == "playing"
    assert result.title == "Stairway to Heaven"
    assert result.artist == "Led Zeppelin"
    assert result.album == "Led Zeppelin IV"
    assert result.duration_sec == 214.784
    assert result.position_sec == 15.0
    assert result.source_app == "YouTube Music"
    assert result.source_id == "com.google.android.apps.youtube.music"


def test_normalize_android_media_session_stopped() -> None:
    """Stopped Android media_session sensor returns is_playing=False."""
    state = State(
        "sensor.pixel_10_pro_xl_media_session",
        "Stopped",
        {
            "total_media_session_count": 0,
            "playback_state_com.spotify.music": "Stopped",
            "title_com.spotify.music": "Old Song",
        },
    )

    result = normalize_state(state)
    assert result is not None
    assert result.is_playing is False
    assert result.title is None


def test_normalize_regular_sensor_returns_none() -> None:
    """A regular sensor without media session attributes returns None."""
    state = State("sensor.living_room_temperature", "21.5", {"unit_of_measurement": "°C"})
    assert is_media_session_sensor(state) is False
    assert is_last_notification_sensor(state) is False
    assert normalize_state(state) is None


def test_normalize_android_last_notification_music_app() -> None:
    """Android last_notification from a music app normalizes title, artist, album."""
    state = State(
        "sensor.pixel_10_pro_xl_last_notification",
        "Led Zeppelin",
        {
            "package": "com.google.android.apps.youtube.music",
            "android.title": "Black Dog",
            "android.text": "Led Zeppelin",
            "android.subText": "Led Zeppelin IV",
            "category": "transport",
        },
    )

    assert is_last_notification_sensor(state) is True
    result = normalize_state(state)
    assert result is not None
    assert result.is_playing is True
    assert result.title == "Black Dog"
    assert result.artist == "Led Zeppelin"
    assert result.album == "Led Zeppelin IV"
    assert result.source_app == "YouTube Music"
    assert result.source_id == "com.google.android.apps.youtube.music"


def test_normalize_android_last_notification_ignores_chat_and_unknown() -> None:
    """Non-music notifications (e.g. WhatsApp) return None so active timers stay intact."""
    whatsapp = State(
        "sensor.pixel_10_pro_xl_last_notification",
        "Hey!",
        {
            "package": "com.whatsapp",
            "android.title": "Max",
            "android.text": "Hey!",
            "category": "msg",
        },
    )
    assert normalize_state(whatsapp) is None

    unknown_app = State(
        "sensor.pixel_10_pro_xl_last_notification",
        "Update ready",
        {
            "package": "com.android.vending",
            "android.title": "App updated",
            "android.text": "Update ready",
        },
    )
    assert normalize_state(unknown_app) is None


def test_normalize_ignores_null_and_unknown_placeholder_strings() -> None:
    """Literal 'null' or 'unknown' strings from Android are treated as None."""
    session_state = State(
        "sensor.pixel_10_pro_xl_media_session",
        "Playing",
        {
            "playback_state_com.google.android.apps.youtube.music": "Playing",
            "title_com.google.android.apps.youtube.music": "null",
            "artist_com.google.android.apps.youtube.music": "null",
            "album_com.google.android.apps.youtube.music": "unknown",
        },
    )
    result = normalize_state(session_state)
    assert result is not None
    assert result.title is None
    assert result.artist is None
    assert result.album is None

    notif_state = State(
        "sensor.pixel_10_pro_xl_last_notification",
        "null",
        {
            "package": "com.google.android.apps.youtube.music",
            "android.title": "null",
            "android.text": "null",
        },
    )
    assert normalize_state(notif_state) is None


def test_youtube_source_detection_and_title_parsing() -> None:
    """Detect normal YouTube vs YouTube Music and parse 'Artist - Title' titles."""
    assert is_youtube_video_source("YouTube", "YouTube") is True
    assert is_youtube_video_source("com.google.android.youtube", None) is True
    assert is_youtube_video_source(None, "233637DE") is True
    assert (
        is_youtube_video_source("YouTube Music", "com.google.android.apps.youtube.music")
        is False
    )
    assert is_youtube_video_source("Spotify", "com.spotify.music") is False

    assert parse_artist_title("Pink Floyd - Comfortably Numb") == (
        "Pink Floyd",
        "Comfortably Numb",
    )
    assert parse_artist_title("Daft Punk – Get Lucky (Official Audio)") == (
        "Daft Punk",
        "Get Lucky",
    )
    assert parse_artist_title("Audio88 - Wenn Du so klug bist (Offizielles Video)") == (
        "Audio88",
        "Wenn Du so klug bist",
    )
    assert clean_video_title("Money (Live at Pompeii)") == "Money (Live at Pompeii)"
    assert (
        strip_redundant_artist_prefix(
            "Audio88", "Audio88 - Wenn Du so klug bist (Offizielles Video)"
        )
        == "Wenn Du so klug bist"
    )
    assert parse_artist_title("Spider-Man Gameplay Part 1") is None
    assert parse_artist_title("Meine neue Küche | Vlog #12") is None
    assert parse_artist_title("null - Some Title") is None
    assert parse_artist_title("How to build a desk - YouTube") is None

    assert is_browser_source("chrome.exe", "chrome.exe") is True
    assert is_browser_source("Mozilla Firefox", None) is True
    assert is_browser_source("Spotify.exe", None) is False


def test_split_artists_handles_features_collabs_and_exceptions() -> None:
    """Split feat./und/&/, artists while preserving known band names."""
    assert split_artists("Sido feat. Apache 207") == [
        ("Sido", "primary"),
        ("Apache 207", "featured"),
    ]
    assert split_artists("Sido ft. Apache 207 & Shirin David") == [
        ("Sido", "primary"),
        ("Apache 207", "featured"),
        ("Shirin David", "featured"),
    ]
    assert split_artists("Sido und Apache 207") == [
        ("Sido", "primary"),
        ("Apache 207", "primary"),
    ]
    assert split_artists("Drake, 21 Savage") == [
        ("Drake", "primary"),
        ("21 Savage", "primary"),
    ]
    assert split_artists("Daft Punk", "Get Lucky (feat. Pharrell Williams)") == [
        ("Daft Punk", "primary"),
        ("Pharrell Williams", "featured"),
    ]
    assert split_artists("Simon & Garfunkel") == [("Simon & Garfunkel", "primary")]
    assert split_artists("Tyler, The Creator") == [("Tyler, The Creator", "primary")]
    assert split_artists("Nick Cave & The Bad Seeds") == [
        ("Nick Cave & The Bad Seeds", "primary")
    ]
    assert split_artists(None, "Instrumental") == []


def test_normalize_media_player_infers_source_and_ignores_automatic() -> None:
    """Generic 'Automatic' source is ignored and inferred from content_id or picture."""
    spotify_state = State(
        "media_player.living_room",
        "playing",
        {
            "media_title": "Time",
            "media_artist": "Pink Floyd",
            "source": "Automatic",
            "media_content_id": "spotify:track:12345",
        },
    )
    res_spotify = normalize_state(spotify_state)
    assert res_spotify is not None
    assert res_spotify.source_app == "Spotify"

    yt_music_state = State(
        "media_player.living_room",
        "playing",
        {
            "media_title": "Money",
            "media_artist": "Pink Floyd",
            "source": "Automatic",
            "media_content_id": "https://music.youtube.com/watch?v=abc",
        },
    )
    res_ytm = normalize_state(yt_music_state)
    assert res_ytm is not None
    assert res_ytm.source_app == "YouTube Music"

    yt_picture_state = State(
        "media_player.living_room",
        "playing",
        {
            "media_title": "Pink Floyd - Comfortably Numb",
            "source": "Automatic",
            "entity_picture": "https://i.ytimg.com/vi/xyz/hqdefault.jpg",
        },
    )
    res_yt = normalize_state(yt_picture_state)
    assert res_yt is not None
    assert res_yt.source_app == "YouTube"

    plain_auto = State(
        "media_player.living_room",
        "playing",
        {
            "media_title": "Unknown Stream",
            "source": "Automatic",
        },
    )
    res_auto = normalize_state(plain_auto)
    assert res_auto is not None
    assert res_auto.source_app is None

    browser_spotify = State(
        "media_player.desktop",
        "playing",
        {
            "media_title": "Time",
            "media_artist": "Pink Floyd",
            "app_name": "chrome.exe",
            "entity_picture": "https://i.scdn.co/image/xyz",
        },
    )
    res_browser = normalize_state(browser_spotify)
    assert res_browser is not None
    assert res_browser.source_app == "Spotify"

    desktop_chromium = State(
        "media_player.buro_desktop_medien",
        "playing",
        {
            "media_title": "The Laufey situation is crazy!",
            "media_artist": "Sybaris Central",
            "media_album_name": "",
            "source": "Automatic",
            "source_list": ["Automatic", "chromium"],
        },
    )
    res_chromium = normalize_state(desktop_chromium)
    assert res_chromium is not None
    assert res_chromium.source_app == "chromium"
    assert is_browser_source(res_chromium.source_app, res_chromium.source_id) is True

    ambiguous_source_list = State(
        "media_player.buro_desktop_medien",
        "playing",
        {
            "media_title": "Some Song",
            "source": "Automatic",
            "source_list": ["Automatic", "chromium", "spotify"],
        },
    )
    res_ambiguous = normalize_state(ambiguous_source_list)
    assert res_ambiguous is not None
    assert res_ambiguous.source_app is None


def test_is_youtube_shorts_url() -> None:
    """Detect YouTube Shorts URLs reliably without flagging regular videos."""
    assert is_youtube_shorts_url("https://www.youtube.com/shorts/abc123") is True
    assert is_youtube_shorts_url("https://m.youtube.com/shorts/abc123?feature=share") is True
    assert is_youtube_shorts_url("https://www.youtube.com/watch?v=abc123") is False
    assert is_youtube_shorts_url("https://example.com/shorts/abc123") is False
    assert is_youtube_shorts_url(None) is False


def test_split_artists_with_confidence() -> None:
    """Ambiguous '&' splits get low confidence unless known or excepted."""
    entries, conf = split_artists_with_confidence("Zeal & Ador")
    assert entries == [("Zeal", "primary"), ("Ador", "primary")]
    assert conf < 0.5

    entries_known_band, conf_known_band = split_artists_with_confidence("Zeal & Ardor")
    assert entries_known_band == [("Zeal & Ardor", "primary")]
    assert conf_known_band == 1.0

    entries_single, conf_single = split_artists_with_confidence("Pink Floyd")
    assert entries_single == [("Pink Floyd", "primary")]
    assert conf_single == 1.0

    entries_feat, conf_feat = split_artists_with_confidence("Sido feat. Apache 207")
    assert len(entries_feat) == 2
    assert conf_feat >= 0.9

    entries_known_collab, conf_known_collab = split_artists_with_confidence(
        "Sido & Apache 207",
        known_artists={"sido", "apache 207"},
    )
    assert entries_known_collab == [("Sido", "primary"), ("Apache 207", "primary")]
    assert conf_known_collab >= 0.8

    entries_exc, conf_exc = split_artists_with_confidence(
        "Zeal & Ador",
        unsplit_exceptions={"zeal & ador"},
    )
    assert entries_exc == [("Zeal & Ador", "primary")]
    assert conf_exc == 1.0


def test_parse_artist_title_with_confidence() -> None:
    """Ambiguous YouTube 'Artist - Title' strings receive lower confidence."""
    clean = parse_artist_title_with_confidence("Pink Floyd - Comfortably Numb")
    assert clean is not None
    assert clean[0] == "Pink Floyd"
    assert clean[1] == "Comfortably Numb"
    assert clean[2] >= 0.9

    multi_dash = parse_artist_title_with_confidence("A - B - C - Live")
    assert multi_dash is not None
    assert multi_dash[2] < 0.5

    long_prefix = parse_artist_title_with_confidence(
        "This Is A Very Long Video Title With Many Words - Clip"
    )
    assert long_prefix is not None
    assert long_prefix[2] < 0.5


def test_compute_metadata_confidence_flags_videos_and_podcasts() -> None:
    """Tightened metadata confidence flags YouTube videos, browser podcasts, and shorts."""
    from custom_components.music_tracker.normalizer import compute_metadata_confidence

    # Browser podcast with pipe, podcast hint, #295 artist, and long duration
    assert (
        compute_metadata_confidence(
            "Ich hasse mein Android Handy | Listen to the Podcast on Spotify",
            "#295",
            duration_sec=84 * 60 + 46,
            source_app="com.android.chrome",
        )
        < 0.5
    )

    # YouTube video with Artist - Title pattern, ALL-CAPS words in artist, and 60m duration
    assert (
        compute_metadata_confidence(
            "Der Mann, der Gott wurde",
            "Die GANZE Wahrheit über DOCTOR DOOM",
            duration_sec=60 * 60 + 12,
            source_app="com.google.android.youtube",
        )
        < 0.5
    )

    # Desktop short clip with emojis, hashtag, and <20s duration
    assert (
        compute_metadata_confidence(
            "PITBULL Terrier 🦊🐰❤️ #Zootopia",
            "Halcybella",
            duration_sec=14.0,
            source_app=None,
        )
        < 0.5
    )

    # Spotify podcast even with album metadata
    assert (
        compute_metadata_confidence(
            "Folge 42: Warum Android nervt",
            "Tech Podcast",
            album="Tech Podcast",
            duration_sec=50 * 60,
            source_app="Spotify",
        )
        < 0.5
    )

    # Legitimate music tracks remain above threshold
    assert (
        compute_metadata_confidence(
            "LIVIN' LAUGHIN' LOVIN'",
            "Bilmuri und Hastings",
            album="LIVIN' LAUGHIN' LOVIN'",
            duration_sec=167.0,
            source_app="YouTube Music",
        )
        >= 0.5
    )
    assert (
        compute_metadata_confidence(
            "Echoes",
            "Pink Floyd",
            album="Meddle",
            duration_sec=23 * 60 + 32,
            source_app="Spotify",
        )
        >= 0.5
    )
