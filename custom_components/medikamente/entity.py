"""Gemeinsame Basis der Entitäten.

Entitäten sind in Home Assistant für alle Nutzer sichtbar. Deshalb entstehen sie
ausschließlich für freigegebene (nicht private) Pläne und Medikamente.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, MEDICATIONS, PLANS
from .manager import MedicationManager, MedikamenteConfigEntry


class MedikamenteEntity(Entity):
    """Entität zu einem Plan oder Medikament."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _kind: str

    def __init__(self, manager: MedicationManager, obj_id: str) -> None:
        """Initialisieren."""
        self._manager = manager
        self._obj_id = obj_id
        self._attr_unique_id = f"{obj_id}_{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, obj_id)},
            name=self._obj["name"],
            model="Plan" if self._kind == PLANS else "Medikament",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def _obj(self) -> dict[str, Any]:
        return self._manager.collection(self._kind)[self._obj_id]

    async def async_added_to_hass(self) -> None:
        """Auf Änderungen hören."""
        self.async_on_remove(self._manager.async_add_listener(self._handle_change))

    @callback
    def _handle_change(self) -> None:
        obj = self._manager.collection(self._kind).get(self._obj_id)
        # Gelöschte und private Objekte werden über das Geräteregister entfernt.
        if obj is not None and not obj["private"]:
            self.async_write_ha_state()


class PlanEntity(MedikamenteEntity):
    """Entität eines Plans."""

    _kind = PLANS


class MedicationEntity(MedikamenteEntity):
    """Entität eines Medikaments."""

    _kind = MEDICATIONS


@callback
def async_setup_dynamic(
    entry: MedikamenteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factories: dict[str, list[Callable[[MedicationManager, str], Entity]]],
) -> None:
    """Entitäten anlegen, sobald Pläne oder Medikamente hinzukommen."""
    manager = entry.runtime_data
    known: set[str] = set()

    @callback
    def sync() -> None:
        new: list[Entity] = []
        current: set[str] = set()
        for kind, classes in factories.items():
            for obj in manager.visible(kind, None):
                current.add(obj["id"])
                if obj["id"] not in known:
                    new.extend(cls(manager, obj["id"]) for cls in classes)
        known.clear()
        known.update(current)
        if new:
            async_add_entities(new)

    entry.async_on_unload(manager.async_add_listener(sync))
    sync()
