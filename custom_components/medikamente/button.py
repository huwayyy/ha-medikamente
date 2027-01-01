"""Taster zum Bestätigen aller offenen Einnahmen eines Plans."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import PLANS, TAKEN
from .entity import PlanEntity, async_setup_dynamic
from .manager import MedikamenteConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MedikamenteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Taster einrichten."""
    async_setup_dynamic(entry, async_add_entities, {PLANS: [ConfirmButton]})


class ConfirmButton(PlanEntity, ButtonEntity):
    """Alle offenen Einnahmen als genommen bestätigen."""

    _attr_translation_key = "confirm"

    async def async_press(self) -> None:
        """Bestätigen."""
        user_id = self._context.user_id if self._context else None
        await self._manager.async_confirm_open(user_id, self._obj_id, TAKEN)
