"""Shared pytest fixtures for Music Tracker tests."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL

if TYPE_CHECKING:
    from collections.abc import Generator

    from homeassistant.core import HomeAssistant


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations in all tests."""
    return


@pytest.fixture(autouse=True)
def mock_frontend_setup(hass: HomeAssistant) -> Generator[None]:
    """Mock frontend component setup since hass_frontend is not installed in test env."""
    hass.data.setdefault(DATA_EXTRA_MODULE_URL, set())
    with patch(
        "homeassistant.components.frontend.async_setup",
        return_value=True,
    ):
        yield
