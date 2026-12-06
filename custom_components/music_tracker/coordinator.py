"""DataUpdateCoordinator and runtime data for Music Tracker."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.core import HomeAssistant

    from .database import LastPlayedTrack, MusicTrackerDatabase, PeriodStatistics
    from .tracker import MusicTracker

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MusicTrackerData:
    """Snapshot of Music Tracker statistics exposed to sensor entities."""

    today: PeriodStatistics
    week: PeriodStatistics
    month: PeriodStatistics
    last_played: LastPlayedTrack | None


@dataclass(slots=True)
class MusicTrackerRuntimeData:
    """Runtime objects stored on the ConfigEntry."""

    database: MusicTrackerDatabase
    tracker: MusicTracker
    coordinator: MusicTrackerCoordinator


type MusicTrackerConfigEntry = ConfigEntry[MusicTrackerRuntimeData]


class MusicTrackerCoordinator(DataUpdateCoordinator[MusicTrackerData]):
    """Coordinates statistics queries from the SQLite database."""

    config_entry: MusicTrackerConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: MusicTrackerConfigEntry,
        database: MusicTrackerDatabase,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
        )
        self.database = database

    async def _async_update_data(self) -> MusicTrackerData:
        """Fetch latest statistics from SQLite."""
        now_local: datetime = dt_util.now()
        try:
            today = await self.database.async_get_period_statistics("today", now_local)
            week = await self.database.async_get_period_statistics("week", now_local)
            month = await self.database.async_get_period_statistics("month", now_local)
            last_played = await self.database.async_get_last_played()
        except Exception as err:
            raise UpdateFailed(f"Error querying Music Tracker database: {err}") from err

        return MusicTrackerData(
            today=today,
            week=week,
            month=month,
            last_played=last_played,
        )
