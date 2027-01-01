"""Binärsensoren: offene Einnahme und niedriger Bestand."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MEDICATIONS, PLANS
from .entity import MedicationEntity, PlanEntity, async_setup_dynamic
from .manager import MedikamenteConfigEntry
from .notifier import describe


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MedikamenteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Binärsensoren einrichten."""
    async_setup_dynamic(
        entry,
        async_add_entities,
        {MEDICATIONS: [LowStockSensor], PLANS: [DoseOpenSensor]},
    )


class LowStockSensor(MedicationEntity, BinarySensorEntity):
    """An, wenn nachbestellt werden sollte."""

    _attr_translation_key = "low_stock"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        """Bestand niedrig."""
        return self._manager.is_low(self._obj, None)


class DoseOpenSensor(PlanEntity, BinarySensorEntity):
    """An, solange fällige Einnahmen nicht bestätigt sind."""

    _attr_translation_key = "dose_open"

    @property
    def is_on(self) -> bool:
        """Einnahme offen."""
        return bool(self._manager.open_doses(self._obj_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Offene Einnahmen."""
        return {
            "person": self._manager.patient_name(self._obj),
            "doses": [
                f"{d['time']} {describe(d)}"
                for d in self._manager.open_doses(self._obj_id)
            ],
        }
