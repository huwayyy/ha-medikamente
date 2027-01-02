"""WebSocket-Schnittstelle für die Oberfläche."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, time
from functools import wraps
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import ActiveConnection
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import (
    DOMAIN,
    MEDICATIONS,
    PATIENTS,
    PLANS,
    RESET,
    SKIPPED,
    SNOOZE,
    TAKEN,
)
from .manager import MedicationManager, MedikamenteError, get_manager


def _date(value: Any) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as err:
        raise vol.Invalid("Ungültiges Datum") from err


def _time(value: Any) -> str:
    try:
        return time.fromisoformat(value).strftime("%H:%M")
    except (TypeError, ValueError) as err:
        raise vol.Invalid("Ungültige Uhrzeit") from err


NAME = vol.All(str, vol.Strip, vol.Length(min=1, max=100))
TEXT = vol.All(str, vol.Strip, vol.Length(max=1000))
NUMBER = vol.All(
    vol.Any(int, float), vol.Range(min=0, max=1_000_000), lambda v: round(v, 3)
)
AMOUNT = vol.All(NUMBER, vol.Range(min=0, min_included=False))
ID = vol.All(str, vol.Length(min=1, max=100))

PATIENT = vol.Schema(
    {
        vol.Optional("id"): ID,
        vol.Required("name"): NAME,
        vol.Required("type"): vol.In(["person", "animal"]),
        vol.Optional("species", default=""): TEXT,
        vol.Optional("note", default=""): TEXT,
        vol.Optional("private", default=False): bool,
    }
)

MEDICATION = vol.Schema(
    {
        vol.Optional("id"): ID,
        vol.Required("name"): NAME,
        vol.Optional("strength", default=""): TEXT,
        vol.Optional("unit", default=""): TEXT,
        vol.Optional("note", default=""): TEXT,
        # Ohne Zuordnung für alle auswählbar
        vol.Optional("patient_id", default=None): vol.Any(None, ID),
        vol.Optional("stock", default=None): vol.Any(None, NUMBER),
        vol.Optional("package_size", default=None): vol.Any(None, AMOUNT),
        vol.Optional("min_stock", default=None): vol.Any(None, NUMBER),
        vol.Optional("warn_days", default=None): vol.Any(
            None, vol.All(int, vol.Range(min=0, max=364))
        ),
        vol.Optional("expires", default=None): vol.Any(None, _date),
        vol.Optional("private", default=False): bool,
    }
)


def _check_item(item: dict[str, Any]) -> dict[str, Any]:
    times = [t["time"] for t in item["times"]]
    if len(times) != len(set(times)):
        raise vol.Invalid("Uhrzeit doppelt vergeben")
    if item["schedule"] != "after":
        item["after_item"] = item["after_time"] = None
    if item["schedule"] in ("as_needed", "after"):
        item["times"] = []
    elif not times:
        raise vol.Invalid("Mindestens eine Uhrzeit ist nötig")
    if item["schedule"] == "weekdays" and not item["weekdays"]:
        raise vol.Invalid("Mindestens ein Wochentag ist nötig")
    if item["end"] and item["end"] < item["start"]:
        raise vol.Invalid("Das Ende liegt vor dem Beginn")
    item["times"].sort(key=lambda t: t["time"])
    return item


ITEM = vol.All(
    vol.Schema(
        {
            vol.Optional("id"): ID,
            vol.Required("medication_id"): ID,
            vol.Required("schedule"): vol.In(
                ["daily", "weekdays", "interval", "cycle", "after", "as_needed"]
            ),
            vol.Optional("weekdays", default=list): [
                vol.All(int, vol.Range(min=0, max=6))
            ],
            vol.Optional("interval_days", default=2): vol.All(
                int, vol.Range(min=1, max=365)
            ),
            vol.Optional("days_on", default=21): vol.All(
                int, vol.Range(min=1, max=365)
            ),
            vol.Optional("days_off", default=7): vol.All(
                int, vol.Range(min=0, max=365)
            ),
            vol.Required("start"): _date,
            vol.Optional("end", default=None): vol.Any(None, _date),
            vol.Optional("times", default=list): [
                vol.Schema(
                    {vol.Required("time"): _time, vol.Required("amount"): AMOUNT}
                )
            ],
            # Gleiche Kategorie und Uhrzeit = eine gemeinsame Erinnerung
            vol.Optional("category", default=""): vol.All(
                str, vol.Strip, vol.Length(max=100)
            ),
            # Zeitlicher Abstand zu einer anderen Position desselben Plans
            vol.Optional("after_item", default=None): vol.Any(None, ID),
            vol.Optional("after_minutes", default=60): vol.All(
                int, vol.Range(min=1, max=2880)
            ),
            # Nur nach der Einnahme zu dieser Uhrzeit; None = nach jeder
            vol.Optional("after_time", default=None): vol.Any(None, _time),
            vol.Optional("after_every_days", default=1): vol.All(
                int, vol.Range(min=1, max=365)
            ),
            # Menge bei Bedarfs- und abhängiger Medikation
            vol.Optional("amount", default=1): AMOUNT,
            vol.Optional("note", default=""): TEXT,
        }
    ),
    _check_item,
)

PLAN = vol.Schema(
    {
        vol.Optional("id"): ID,
        vol.Required("name"): NAME,
        vol.Required("patient_id"): ID,
        vol.Optional("private", default=False): bool,
        vol.Optional("active", default=True): bool,
        vol.Required("items"): vol.All([ITEM], vol.Length(min=1, max=50)),
        vol.Optional("notify", default=list): [ID],
        vol.Optional("discreet", default=False): bool,
        vol.Optional("repeat_minutes", default=15): vol.All(
            int, vol.Range(min=0, max=1440)
        ),
        vol.Optional("snooze_minutes", default=30): vol.All(
            int, vol.Range(min=1, max=1440)
        ),
        # 0 = bleibt offen, bis jemand reagiert
        vol.Optional("missed_after", default=12): vol.All(
            int, vol.Range(min=0, max=168)
        ),
    }
)


def _validate(schema: vol.Schema, data: dict[str, Any]) -> dict[str, Any]:
    """Eingaben prüfen.

    Nicht über das Schema des Befehls, denn Home Assistant schreibt dessen
    Fehler mitsamt den Eingaben ins Log - auch die privater Pläne.
    """
    try:
        return schema(data)
    except vol.MultipleInvalid as err:
        first = err.errors[0]
        message = first.msg
        if type(first) is not vol.Invalid:  # Standardmeldungen sind englisch
            path = ".".join(str(p) for p in first.path)
            message = f"Ungültige Eingabe ({path}): {message}"
        raise MedikamenteError(message) from None


type Handler = Callable[
    [MedicationManager, ActiveConnection, dict[str, Any]], Awaitable[Any]
]


def _command(func: Handler) -> Callable[..., None]:
    """Ergebnis senden und Fehler lesbar an die Oberfläche geben."""

    @wraps(func)
    async def handler(
        hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
    ) -> None:
        try:
            result = await func(get_manager(hass), connection, msg)
        except HomeAssistantError as err:
            connection.send_error(msg["id"], "medikamente_error", str(err))
        else:
            connection.send_result(msg["id"], result)

    return websocket_api.async_response(handler)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Den für den Nutzer sichtbaren Zustand laufend übertragen."""
    try:
        manager = get_manager(hass)
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "medikamente_error", str(err))
        return
    last: dict[str, Any] | None = None

    @callback
    def push() -> None:
        nonlocal last
        # Nur senden, wenn sich für diesen Nutzer etwas geändert hat. So ist
        # auch nicht erkennbar, dass andere ihre privaten Daten ändern.
        if (current := manager.snapshot(connection.user.id)) != last:
            last = current
            connection.send_event(msg["id"], current)

    connection.subscriptions[msg["id"]] = manager.async_add_listener(push)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/history",
        vol.Optional("days", default=14): vol.All(int, vol.Range(min=1, max=400)),
    }
)
@_command
async def ws_history(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Verlauf."""
    return manager.history(connection.user.id, msg["days"])


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/patient/save", vol.Required("data"): dict}
)
@_command
async def ws_save_patient(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Person/Tier speichern."""
    return manager.async_save_patient(
        connection.user.id, _validate(PATIENT, msg["data"])
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/medication/save",
        vol.Required("data"): dict,
    }
)
@_command
async def ws_save_medication(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Medikament speichern."""
    return manager.async_save_medication(
        connection.user.id, _validate(MEDICATION, msg["data"])
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/plan/save", vol.Required("data"): dict}
)
@_command
async def ws_save_plan(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Plan speichern."""
    return manager.async_save_plan(connection.user.id, _validate(PLAN, msg["data"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/delete",
        vol.Required("kind"): vol.In([PATIENTS, MEDICATIONS, PLANS]),
        vol.Required("object_id"): ID,
    }
)
@_command
async def ws_delete(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Objekt löschen."""
    manager.async_delete(connection.user.id, msg["kind"], msg["object_id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/stock",
        vol.Required("medication_id"): ID,
        vol.Exclusive("delta", "change"): vol.Any(int, float),
        vol.Exclusive("value", "change"): vol.Any(None, NUMBER),
    }
)
@_command
async def ws_stock(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Bestand ändern."""
    manager.async_adjust_stock(
        connection.user.id,
        msg["medication_id"],
        delta=msg.get("delta"),
        value=msg.get("value"),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/dose",
        vol.Required("dose_id"): ID,
        vol.Required("action"): vol.In([TAKEN, SKIPPED, SNOOZE, RESET]),
        vol.Optional("minutes"): vol.All(int, vol.Range(min=1, max=1440)),
    }
)
@_command
async def ws_dose(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Einnahme bestätigen, auslassen, verschieben oder zurücksetzen."""
    await manager.async_dose_action(
        connection.user.id, msg["dose_id"], msg["action"], msg.get("minutes")
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/take_as_needed",
        vol.Required("plan_id"): ID,
        vol.Required("item_id"): ID,
        vol.Required("amount"): AMOUNT,
    }
)
@_command
async def ws_take_as_needed(
    manager: MedicationManager, connection: ActiveConnection, msg: dict[str, Any]
) -> Any:
    """Bedarfsmedikament erfassen."""
    await manager.async_take_as_needed(
        connection.user.id, msg["plan_id"], msg["item_id"], msg["amount"]
    )


@callback
def async_register(hass: HomeAssistant) -> None:
    """Befehle registrieren."""
    for command in (
        ws_subscribe,
        ws_history,
        ws_save_patient,
        ws_save_medication,
        ws_save_plan,
        ws_delete,
        ws_stock,
        ws_dose,
        ws_take_as_needed,
    ):
        websocket_api.async_register_command(hass, command)
