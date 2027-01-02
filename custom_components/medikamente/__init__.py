"""Medikamente: Pläne, Einnahmen und Lagerhaltung für Home Assistant."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import voluptuous as vol
from homeassistant.auth import EVENT_USER_REMOVED
from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from . import websocket_api
from .const import (
    DOMAIN,
    MEDICATIONS,
    PANEL_URL,
    PLANS,
    SKIPPED,
    SNOOZE,
    STATIC_URL,
    STORAGE_KEY,
    STORAGE_VERSION,
    TAKEN,
)
from .manager import MedicationManager, MedikamenteConfigEntry, get_manager
from .notifier import AMOUNT, UNDO, parse_action

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

CONFIRM_SCHEMA = vol.Schema(
    {
        vol.Required("plan"): cv.string,
        vol.Optional("action", default=TAKEN): vol.In([TAKEN, SKIPPED, SNOOZE]),
        vol.Optional("minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
    }
)
TAKE_SCHEMA = vol.Schema(
    {
        vol.Required("medication"): cv.string,
        vol.Optional("amount"): vol.All(
            vol.Coerce(float),
            vol.Range(min=0, min_included=False, max=1_000_000),
            lambda value: round(value, 3),
        ),
        vol.Optional("plan"): cv.string,
    }
)
ASK_SCHEMA = vol.Schema(
    {
        vol.Required("medication"): cv.string,
        vol.Optional("plan"): cv.string,
        vol.Optional("device"): cv.string,
    }
)
STOCK_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required("medication"): cv.string,
            vol.Exclusive("change", "stock"): vol.Coerce(float),
            vol.Exclusive("value", "stock"): vol.All(
                vol.Coerce(float), vol.Range(min=0)
            ),
        }
    ),
    cv.has_at_least_one_key("change", "value"),
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Schnittstellen registrieren, die das Neuladen überdauern."""
    websocket_api.async_register(hass)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)]
    )

    # Aufrufe aus Automationen haben keinen Nutzer und erreichen daher nur
    # freigegebene Pläne und Medikamente.
    async def confirm(call: ServiceCall) -> None:
        manager = get_manager(hass)
        user_id = call.context.user_id
        plan = manager.find(PLANS, call.data["plan"], user_id)
        await manager.async_confirm_open(
            user_id, plan["id"], call.data["action"], minutes=call.data.get("minutes")
        )

    async def take(call: ServiceCall) -> None:
        manager = get_manager(hass)
        user_id = call.context.user_id
        plan, item = manager.find_as_needed(
            user_id, call.data["medication"], call.data.get("plan")
        )
        await manager.async_take_as_needed(
            user_id, plan["id"], item["id"], call.data.get("amount", item["amount"])
        )

    async def ask(call: ServiceCall) -> None:
        manager = get_manager(hass)
        user_id = call.context.user_id
        plan, item = manager.find_as_needed(
            user_id, call.data["medication"], call.data.get("plan")
        )
        await manager.async_ask(user_id, plan, item, call.data.get("device"))

    async def adjust_stock(call: ServiceCall) -> None:
        manager = get_manager(hass)
        user_id = call.context.user_id
        med = manager.find(MEDICATIONS, call.data["medication"], user_id)
        manager.async_adjust_stock(
            user_id,
            med["id"],
            delta=call.data.get("change"),
            value=call.data.get("value"),
        )

    hass.services.async_register(DOMAIN, "confirm", confirm, CONFIRM_SCHEMA)
    hass.services.async_register(DOMAIN, "take", take, TAKE_SCHEMA)
    hass.services.async_register(DOMAIN, "ask", ask, ASK_SCHEMA)
    hass.services.async_register(DOMAIN, "adjust_stock", adjust_stock, STOCK_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MedikamenteConfigEntry) -> bool:
    """Integration starten."""
    manager = entry.runtime_data = MedicationManager(hass, entry)
    await manager.async_load()

    @callback
    def sync_devices() -> None:
        """Geräte gelöschter oder nun privater Objekte entfernen, Namen angleichen."""
        registry = dr.async_get(hass)
        shared = {
            (DOMAIN, o["id"]): o["name"]
            for kind in (PLANS, MEDICATIONS)
            for o in manager.visible(kind, None)
        }
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            name = next((shared[i] for i in device.identifiers if i in shared), None)
            if name is None:
                registry.async_remove_device(device.id)
            elif device.name != name:
                registry.async_update_device(device.id, name=name)

    sync_devices()
    entry.async_on_unload(manager.async_add_listener(sync_devices))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def on_notification_action(event: Event) -> None:
        if parsed := parse_action(str(event.data.get("action", ""))):
            action, token = parsed
            user_id = event.context.user_id
            if action == AMOUNT:
                text = str(event.data.get("reply_text") or "")
                await manager.async_answer(user_id, token, text)
            elif action == UNDO:
                await manager.async_undo_answer(user_id, token)
            else:
                await manager.async_confirm_sent(user_id, token, action)

    entry.async_on_unload(
        hass.bus.async_listen("mobile_app_notification_action", on_notification_action)
    )

    @callback
    def on_user_removed(event: Event) -> None:
        manager.async_user_removed(event.data["user_id"])

    entry.async_on_unload(hass.bus.async_listen(EVENT_USER_REMOVED, on_user_removed))

    @callback
    def started(_: HomeAssistant) -> None:
        """Erst jetzt stehen die notify-Dienste bereit."""

        @callback
        def tick(now: datetime) -> None:
            manager.async_tick(now)

        entry.async_on_unload(async_track_time_change(hass, tick, second=0))
        manager.async_start()

    entry.async_on_unload(async_at_started(hass, started))

    integration = await async_get_integration(hass, DOMAIN)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name="medikamente-panel",
        sidebar_title="Medikamente",
        sidebar_icon="mdi:pill",
        module_url=f"{STATIC_URL}/medikamente-panel.js?v={integration.version}",
        require_admin=False,
    )
    entry.async_on_unload(lambda: frontend.async_remove_panel(hass, PANEL_URL))
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: MedikamenteConfigEntry
) -> bool:
    """Integration beenden."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_save()
    return unloaded


async def async_remove_entry(
    hass: HomeAssistant, entry: MedikamenteConfigEntry
) -> None:
    """Beim Entfernen der Integration alle Gesundheitsdaten löschen."""
    await Store(hass, STORAGE_VERSION, STORAGE_KEY).async_remove()
