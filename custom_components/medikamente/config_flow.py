"""Einrichtung über die Oberfläche."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class MedikamenteConfigFlow(ConfigFlow, domain=DOMAIN):
    """Einrichtung ohne weitere Angaben."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Bestätigung durch den Nutzer."""
        if user_input is not None:
            return self.async_create_entry(title="Medikamente", data={})
        return self.async_show_form(step_id="user")
