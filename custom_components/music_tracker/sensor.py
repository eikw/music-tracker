"""Sensor platform for Music Tracker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)

from .entity import MusicTrackerEntity

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import (
        MusicTrackerConfigEntry,
        MusicTrackerCoordinator,
        MusicTrackerData,
    )

PARALLEL_UPDATES = 0


def _format_last_track_label(data: MusicTrackerData) -> str | None:
    """Format 'Artist - Title' for the last played track."""
    last = data.last_played
    if last is None:
        return None
    if last.artist:
        return f"{last.artist} - {last.title}"
    return last.title


@dataclass(frozen=True, kw_only=True)
class MusicTrackerSensorDescription(SensorEntityDescription):
    """Describes a Music Tracker sensor."""

    value_fn: Callable[[MusicTrackerData], int | str | None]
    attrs_fn: Callable[[MusicTrackerData], dict[str, Any]]


SENSOR_DESCRIPTIONS: tuple[MusicTrackerSensorDescription, ...] = (
    MusicTrackerSensorDescription(
        key="plays_today",
        translation_key="plays_today",
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="plays",
        value_fn=lambda data: data.today.play_count,
        attrs_fn=lambda data: {
            "total_minutes": data.today.total_minutes,
            "top_artists": data.today.top_artists,
            "top_tracks": data.today.top_tracks,
            "last_track": _format_last_track_label(data),
        },
    ),
    MusicTrackerSensorDescription(
        key="plays_week",
        translation_key="plays_week",
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="plays",
        value_fn=lambda data: data.week.play_count,
        attrs_fn=lambda data: {
            "total_minutes": data.week.total_minutes,
            "top_artists": data.week.top_artists,
            "top_tracks": data.week.top_tracks,
            "top_albums": data.week.top_albums,
            "top_devices": data.week.top_devices,
            "top_areas": data.week.top_areas,
        },
    ),
    MusicTrackerSensorDescription(
        key="plays_month",
        translation_key="plays_month",
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="plays",
        value_fn=lambda data: data.month.play_count,
        attrs_fn=lambda data: {
            "total_minutes": data.month.total_minutes,
            "top_artists": data.month.top_artists,
            "top_tracks": data.month.top_tracks,
            "top_albums": data.month.top_albums,
            "top_devices": data.month.top_devices,
            "top_areas": data.month.top_areas,
        },
    ),
    MusicTrackerSensorDescription(
        key="plays_year",
        translation_key="plays_year",
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="plays",
        value_fn=lambda data: data.year.play_count,
        attrs_fn=lambda data: {
            "total_minutes": data.year.total_minutes,
            "top_artists": data.year.top_artists,
            "top_tracks": data.year.top_tracks,
            "top_albums": data.year.top_albums,
            "top_devices": data.year.top_devices,
            "top_areas": data.year.top_areas,
        },
    ),
    MusicTrackerSensorDescription(
        key="last_played",
        translation_key="last_played",
        value_fn=_format_last_track_label,
        attrs_fn=lambda data: (
            {
                "title": data.last_played.title,
                "artist": data.last_played.artist,
                "album": data.last_played.album,
                "duration_sec": data.last_played.duration_sec,
                "entity_id": data.last_played.entity_id,
                "device_name": data.last_played.device_name,
                "area_name": data.last_played.area_name,
                "source_app": data.last_played.source_app,
                "played_at": data.last_played.played_at,
                "is_manual": data.last_played.is_manual,
            }
            if data.last_played is not None
            else {}
        ),
    ),
    MusicTrackerSensorDescription(
        key="needs_review",
        translation_key="needs_review",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:alert-circle-outline",
        value_fn=lambda data: data.review_count,
        attrs_fn=lambda _data: {},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MusicTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Music Tracker sensors from a config entry."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        MusicTrackerSensor(coordinator, entry, description)
        for description in SENSOR_DESCRIPTIONS
    )


class MusicTrackerSensor(MusicTrackerEntity, SensorEntity):
    """Representation of a Music Tracker statistics sensor."""

    entity_description: MusicTrackerSensorDescription

    def __init__(
        self,
        coordinator: MusicTrackerCoordinator,
        entry: MusicTrackerConfigEntry,
        description: MusicTrackerSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int | str | None:
        """Return the sensor state."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional statistics attributes."""
        return self.entity_description.attrs_fn(self.coordinator.data)
