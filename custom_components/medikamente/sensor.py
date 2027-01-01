"""Sensoren: Bestand, Reichweite und nächste Einnahme."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MEDICATIONS, PLANS
from .entity import MedicationEntity, PlanEntity, async_setup_dynamic
from .manager import MedikamenteConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MedikamenteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Sensoren einrichten."""
    async_setup_dynamic(
        entry,
        async_add_entities,
        {MEDICATIONS: [StockSensor, DaysLeftSensor], PLANS: [NextDoseSensor]},
    )


class StockSensor(MedicationEntity, SensorEntity):
    """Aktueller Bestand."""

    _attr_translation_key = "stock"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Bestand."""
        return self._obj["stock"]

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Einheit, z. B. Tabletten."""
        return self._obj["unit"] or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Weitere Angaben."""
        return {"expires": self._obj["expires"], "min_stock": self._obj["min_stock"]}


class DaysLeftSensor(MedicationEntity, SensorEntity):
    """Reichweite laut freigegebener Pläne."""

    _attr_translation_key = "days_left"
    _attr_native_unit_of_measurement = UnitOfTime.DAYS

    @property
    def native_value(self) -> int | None:
        """Reichweite in Tagen."""
        return self._manager.days_left(self._obj, None)


class NextDoseSensor(PlanEntity, SensorEntity):
    """Nächste geplante Einnahme."""

    _attr_translation_key = "next_dose"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Zeitpunkt."""
        return self._manager.next_due(self._obj)
