"""Unit tests for the MusicTracker scrobble and deduplication logic."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.music_tracker.normalizer import NormalizedPlayback
from custom_components.music_tracker.tracker import MusicTracker, TrackerConfig

if TYPE_CHECKING:
    import pytest
    from homeassistant.core import HomeAssistant


def _make_playback(
    entity_id: str = "media_player.living_room",
    *,
    is_playing: bool = True,
    state_raw: str = "playing",
    title: str | None = "Money",
    artist: str | None = "Pink Floyd",
    album: str | None = "The Dark Side of the Moon",
    duration_sec: float | None = 382.0,
    position_sec: float | None = 0.0,
    content_type: str | None = "music",
    source_app: str | None = "Spotify",
    source_id: str | None = "com.spotify.music",
    content_id: str | None = None,
) -> NormalizedPlayback:
    """Create a NormalizedPlayback instance for testing."""
    return NormalizedPlayback(
        entity_id=entity_id,
        is_playing=is_playing,
        state_raw=state_raw,
        title=title,
        artist=artist,
        album=album,
        duration_sec=duration_sec,
        position_sec=position_sec,
        content_type=content_type,
        source_app=source_app,
        source_id=source_id,
        content_id=content_id,
    )


async def test_scrobble_after_min_play_seconds(hass: HomeAssistant) -> None:
    """Track is scrobbled only after min_play_seconds of continuous playback."""
    scrobbled: list[NormalizedPlayback] = []

    async def _on_scrobble(playback: NormalizedPlayback, _played_at: datetime) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        TrackerConfig(min_play_seconds=30),
    )

    await tracker.handle_playback(_make_playback())
    assert len(scrobbled) == 0

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=29))
    await hass.async_block_till_done()
    assert len(scrobbled) == 0

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1
    assert scrobbled[0].title == "Money"

    tracker.stop()


async def test_short_track_threshold(hass: HomeAssistant) -> None:
    """Short tracks scrobble at 50% of duration (minimum 5s)."""
    scrobbled: list[NormalizedPlayback] = []

    async def _on_scrobble(playback: NormalizedPlayback, _played_at: datetime) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(hass, _on_scrobble, TrackerConfig(min_play_seconds=30))

    # 40s track -> 20s threshold
    await tracker.handle_playback(_make_playback(duration_sec=40.0))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=21))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    tracker.stop()


async def test_pause_resume_does_not_double_scrobble(hass: HomeAssistant) -> None:
    """Pausing and resuming the same track does not trigger a second scrobble."""
    scrobbled: list[NormalizedPlayback] = []

    async def _on_scrobble(playback: NormalizedPlayback, _played_at: datetime) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        TrackerConfig(min_play_seconds=10, dedup_cooldown_seconds=0),
    )

    await tracker.handle_playback(_make_playback())
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    # Pause and resume
    await tracker.handle_playback(_make_playback(is_playing=False, state_raw="paused"))
    await tracker.handle_playback(_make_playback(is_playing=True, state_raw="playing"))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    tracker.stop()


async def test_cross_device_deduplication(hass: HomeAssistant) -> None:
    """Same track on another entity within cooldown is deduplicated."""
    scrobbled: list[NormalizedPlayback] = []

    async def _on_scrobble(playback: NormalizedPlayback, _played_at: datetime) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        TrackerConfig(min_play_seconds=5, dedup_cooldown_seconds=120),
    )

    await tracker.handle_playback(
        _make_playback(entity_id="sensor.pixel_10_pro_xl_media_session")
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    # Cast to Chromecast right after
    await tracker.handle_playback(
        _make_playback(entity_id="media_player.chromecast_living_room")
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=12))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    tracker.stop()


async def test_filters_content_type_and_ignored_sources(hass: HomeAssistant) -> None:
    """Filters allow missing content_type by default, block video and ignored apps."""
    async def _noop(_p: NormalizedPlayback, _d: datetime) -> None:
        return None

    tracker = MusicTracker(
        hass,
        _noop,
        TrackerConfig(
            only_music=True,
            strict_content_type=False,
            require_artist=True,
            ignored_sources=("com.google.android.youtube", "chromium"),
        ),
    )

    # Desktop player without content_type is allowed
    assert tracker.should_track(_make_playback(content_type=None)) is True

    # Video content_type is blocked
    assert tracker.should_track(_make_playback(content_type="video")) is False

    # Missing artist is blocked when require_artist=True
    assert tracker.should_track(_make_playback(artist=None)) is False

    # Ignored package is blocked, YouTube Music is NOT blocked
    assert (
        tracker.should_track(
            _make_playback(
                source_app="com.google.android.youtube",
                source_id="com.google.android.youtube",
            )
        )
        is False
    )
    assert (
        tracker.should_track(
            _make_playback(
                source_app="YouTube Music",
                source_id="com.google.android.apps.youtube.music",
            )
        )
        is True
    )

    # Strict mode blocks missing content_type on media_player
    tracker.update_config(TrackerConfig(strict_content_type=True))
    assert tracker.should_track(_make_playback(content_type=None)) is False


async def test_last_notification_deduplicated_with_media_session(
    hass: HomeAssistant,
) -> None:
    """Notification scrobble and delayed media_session update are deduplicated."""
    scrobbled: list[NormalizedPlayback] = []

    async def _on_scrobble(playback: NormalizedPlayback, _played_at: datetime) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        TrackerConfig(min_play_seconds=10, dedup_cooldown_seconds=120),
    )

    await tracker.handle_playback(
        _make_playback(
            entity_id="sensor.pixel_10_pro_xl_last_notification",
            title="Black Dog",
            artist="Led Zeppelin",
            duration_sec=None,
        )
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    # Delayed media_session catches up for the same song -> deduplicated
    await tracker.handle_playback(
        _make_playback(
            entity_id="sensor.pixel_10_pro_xl_media_session",
            title="Black Dog",
            artist="Led Zeppelin",
            duration_sec=296.0,
        )
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    tracker.stop()


async def test_media_session_stop_cancels_unscrobbled_notification(
    hass: HomeAssistant,
) -> None:
    """If media_session reports stopped before threshold, pending notification timer pauses."""
    scrobbled: list[NormalizedPlayback] = []

    async def _on_scrobble(playback: NormalizedPlayback, _played_at: datetime) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        TrackerConfig(min_play_seconds=20, dedup_cooldown_seconds=120),
    )

    await tracker.handle_playback(
        _make_playback(
            entity_id="sensor.pixel_10_pro_xl_last_notification",
            title="Skipped Song",
            artist="Artist",
            duration_sec=None,
        )
    )
    await tracker.handle_playback(
        _make_playback(
            entity_id="sensor.pixel_10_pro_xl_media_session",
            is_playing=False,
            state_raw="stopped",
            title=None,
            artist=None,
        )
    )

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
    await hass.async_block_till_done()
    assert len(scrobbled) == 0

    tracker.stop()


async def test_youtube_video_requires_artist_title_pattern(hass: HomeAssistant) -> None:
    """Normal YouTube videos are only tracked when title matches 'Artist - Title'."""
    scrobbled: list[NormalizedPlayback] = []

    async def _on_scrobble(playback: NormalizedPlayback, _played_at: datetime) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        TrackerConfig(min_play_seconds=5, dedup_cooldown_seconds=120, require_artist=True),
    )

    # Normal non-music YouTube video (even with channel name in artist) -> ignored
    non_music = _make_playback(
        entity_id="sensor.pixel_10_pro_xl_media_session",
        title="How to build a smart home dashboard",
        artist="Tech Channel",
        content_type=None,
        source_app="com.google.android.youtube",
        source_id="com.google.android.youtube",
    )
    assert tracker.should_track(non_music) is False
    await tracker.handle_playback(non_music)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
    await hass.async_block_till_done()
    assert len(scrobbled) == 0

    # Music video on YouTube with 'Artist - Title' -> tracked and parsed
    music_video = _make_playback(
        entity_id="media_player.living_room_tv",
        title="Daft Punk - Instant Crush",
        artist=None,
        content_type=None,
        source_app="YouTube",
        source_id="YouTube",
    )
    assert tracker.should_track(music_video) is True
    await tracker.handle_playback(music_video)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=17))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1
    assert scrobbled[0].artist == "Daft Punk"
    assert scrobbled[0].title == "Instant Crush"

    # YouTube Music tracks without 'Artist - Title' in title are still tracked normally
    yt_music = _make_playback(
        entity_id="sensor.pixel_10_pro_xl_media_session",
        title="Money",
        artist="Pink Floyd",
        content_type=None,
        source_app="YouTube Music",
        source_id="com.google.android.apps.youtube.music",
    )
    assert tracker.should_track(yt_music) is True

    # Desktop browser playing normal YouTube video (no album, no music content_type) -> ignored
    desktop_yt_video = _make_playback(
        entity_id="media_player.buro_desktop_medien",
        title="React Tutorial for Beginners",
        artist="Tech Channel",
        album=None,
        content_type=None,
        source_app="chrome.exe",
        source_id="chrome.exe",
    )
    assert tracker.should_track(desktop_yt_video) is False

    # Desktop browser playing YouTube video with '- YouTube' suffix -> ignored
    desktop_yt_suffix = _make_playback(
        entity_id="media_player.buro_desktop_medien",
        title="How to build a desk - YouTube",
        artist="DIY",
        album=None,
        content_type=None,
        source_app="Google Chrome",
        source_id="Google Chrome",
    )
    assert tracker.should_track(desktop_yt_suffix) is False

    # Desktop browser playing music video with 'Artist - Title' -> tracked
    desktop_yt_music_video = _make_playback(
        entity_id="media_player.buro_desktop_medien",
        title="Pink Floyd - Comfortably Numb",
        artist="PinkFloydVEVO",
        album=None,
        content_type=None,
        source_app="msedge.exe",
        source_id="msedge.exe",
    )
    assert tracker.should_track(desktop_yt_music_video) is True

    # Desktop browser playing normal YouTube video (no album, even if content_type=='music') -> ignored
    desktop_yt_music_ct = _make_playback(
        entity_id="media_player.buro_desktop_medien",
        title="UPDATE ZUR PAARTHERAPIE auf unserem Kanal",
        artist="eliasundmickaVOD",
        album=None,
        content_type="music",
        source_app="chrome.exe",
        source_id="chrome.exe",
    )
    assert tracker.should_track(desktop_yt_music_ct) is False

    # Desktop browser playing YouTube Music / Spotify Web (album present) -> tracked normally
    desktop_browser_album = _make_playback(
        entity_id="media_player.buro_desktop_medien",
        title="Time",
        artist="Pink Floyd",
        album="The Dark Side of the Moon",
        content_type=None,
        source_app="chrome.exe",
        source_id="chrome.exe",
    )
    assert tracker.should_track(desktop_browser_album) is True

    # YouTube Shorts URL is filtered out even if title matches 'Artist - Title'
    yt_short_url = _make_playback(
        entity_id="media_player.buro_desktop_medien",
        title="Billie Eilish - Birds of a Feather",
        artist="Billie Eilish",
        album=None,
        content_type=None,
        source_app="YouTube",
        source_id="YouTube",
        content_id="https://www.youtube.com/shorts/xyz789",
    )
    assert tracker.should_track(yt_short_url) is False

    # Unknown source where artist is set and title still includes 'Artist - Title (Offizielles Video)'
    redundant_prefix = _make_playback(
        entity_id="media_player.living_room",
        title="Audio88 - Wenn Du so klug bist (Offizielles Video)",
        artist="Audio88",
        album=None,
        content_type=None,
        source_app=None,
        source_id=None,
    )
    await tracker.handle_playback(redundant_prefix)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
    await hass.async_block_till_done()
    assert any(
        p.artist == "Audio88" and p.title == "Wenn Du so klug bist"
        for p in scrobbled
    )

    tracker.stop()


async def test_long_track_resume_deduplication(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resuming a long track mid-playback after cooldown is deduplicated, but restarting from 0 is not."""
    scrobbled: list[NormalizedPlayback] = []
    fake_mono = 1000.0
    monkeypatch.setattr("custom_components.music_tracker.tracker.time.monotonic", lambda: fake_mono)

    async def _on_scrobble(playback: NormalizedPlayback, _played_at) -> None:
        scrobbled.append(playback)

    tracker = MusicTracker(
        hass,
        _on_scrobble,
        TrackerConfig(min_play_seconds=5, dedup_cooldown_seconds=120, only_music=False),
    )

    # Start a 60-minute podcast/track and scrobble it
    part1 = _make_playback(
        entity_id="media_player.phone",
        title="Long Episode",
        artist="Host",
        duration_sec=3600.0,
        position_sec=100.0,
    )
    await tracker.handle_playback(part1)
    fake_mono += 6.0
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1

    # Simulate session reset (idle/stopped) and resuming 30 minutes later at position 1800s
    await tracker.handle_playback(_make_playback(entity_id="media_player.phone", is_playing=False, state_raw="idle"))
    tracker._sessions.clear()
    fake_mono += 1800.0

    resumed = _make_playback(
        entity_id="media_player.phone",
        title="Long Episode",
        artist="Host",
        duration_sec=3600.0,
        position_sec=1800.0,
    )
    await tracker.handle_playback(resumed)
    fake_mono += 6.0
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=12))
    await hass.async_block_till_done()
    assert len(scrobbled) == 1  # deduplicated as mid-track resume

    # Restarting from the beginning (position 2s) after cooldown scrobbles again
    tracker._sessions.clear()
    restarted = _make_playback(
        entity_id="media_player.phone",
        title="Long Episode",
        artist="Host",
        duration_sec=3600.0,
        position_sec=2.0,
    )
    await tracker.handle_playback(restarted)
    fake_mono += 6.0
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=18))
    await hass.async_block_till_done()
    assert len(scrobbled) == 2

    tracker.stop()


def test_ignored_artists_filter(hass: HomeAssistant) -> None:
    """Plays whose artist is in ignored_artists are rejected case-insensitively."""
    async def _noop(_p, _t) -> None:
        return None

    tracker = MusicTracker(
        hass,
        _noop,
        TrackerConfig(ignored_artists=("Halcybella", "eliasundmickaVOD")),
    )
    assert (
        tracker.should_track(
            _make_playback(title="Some Clip", artist="halcybella")
        )
        is False
    )
    assert (
        tracker.should_track(
            _make_playback(title="Money", artist="Pink Floyd")
        )
        is True
    )
