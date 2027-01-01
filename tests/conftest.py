"""Gemeinsame Test-Hilfen."""

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockUser,
    async_mock_service,
)

DOMAIN = "medikamente"


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    """Eigene Integration in Tests laden."""


@pytest.fixture
async def anna(hass):
    return MockUser(id="anna", name="Anna", is_owner=True).add_to_hass(hass)


@pytest.fixture
async def ben(hass):
    return MockUser(id="ben", name="Ben").add_to_hass(hass)


@pytest.fixture
async def phone(hass):
    """Aufzeichnung der an das Handy gesendeten Nachrichten."""
    return async_mock_service(hass, "notify", "mobile_app_handy")


@pytest.fixture
async def entry(hass, freezer, anna, ben, phone):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-03-02 06:00:00+01:00")  # Montag
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def manager(entry):
    return entry.runtime_data


@pytest.fixture
def go(hass, freezer, manager):
    """Zeit setzen und einen Durchlauf auslösen."""

    async def _go(when):
        freezer.move_to(f"{when}+01:00")
        manager.async_tick()
        await hass.async_block_till_done(wait_background_tasks=True)

    return _go
