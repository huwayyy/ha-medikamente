"""Versand der Erinnerungen."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import slugify

from .const import PANEL_URL, SKIPPED, SNOOZE, TAKEN

if TYPE_CHECKING:
    from .manager import MedikamenteConfigEntry

_LOGGER = logging.getLogger(__name__)

ACTION_PREFIX = "MEDIKAMENTE"
ACTIONS = {"TAKEN": TAKEN, "SNOOZE": SNOOZE, "SKIPPED": SKIPPED}
MOBILE_PREFIX = "mobile_app_"
SINGULAR = {
    "Tabletten": "Tablette",
    "Kapseln": "Kapsel",
    "Hübe": "Hub",
    "Ampullen": "Ampulle",
}
# Sammel- und interne Dienste, die keine einzelnen Empfänger sind.
IGNORED_SERVICES = {"notify", "persistent_notification", "send_message"}


def format_amount(value: float) -> str:
    """Zahl in deutscher Schreibweise."""
    return f"{value:g}".replace(".", ",")


def format_unit(amount: float, unit: str) -> str:
    """Gängige Einheiten bei genau 1 in der Einzahl."""
    return SINGULAR.get(unit, unit) if amount == 1 else unit


def describe(dose: dict[str, Any]) -> str:
    """Z. B. "1,5 Tablette(n) Ibuprofen 400 mg"."""
    parts = (
        format_amount(dose["amount"]),
        format_unit(dose["amount"], dose["unit"]),
        dose["medication_name"],
        dose["strength"],
    )
    return " ".join(p for p in parts if p)


def parse_action(action: str) -> tuple[str, str, str] | None:
    """Aktion einer Benachrichtigung in (Aktion, Plan, Zeitpunkt) zerlegen."""
    parts = action.split("_")
    if len(parts) != 4 or parts[0] != ACTION_PREFIX or parts[1] not in ACTIONS:
        return None
    return ACTIONS[parts[1]], parts[2], parts[3]


class Notifier:
    """Sendet Erinnerungen an die im Plan gewählten Empfänger."""

    def __init__(self, hass: HomeAssistant, entry: MedikamenteConfigEntry) -> None:
        """Initialisieren."""
        self._hass = hass
        self._entry = entry
        # Erinnern und Entfernen müssen in der richtigen Reihenfolge ankommen.
        self._lock = asyncio.Lock()

    def targets(self, user_id: str) -> list[dict[str, Any]]:
        """Auswählbare notify-Dienste, eigene Geräte zuerst."""
        devices = {
            slugify(f"{MOBILE_PREFIX}{entry.data.get('device_name')}"): entry
            for entry in self._hass.config_entries.async_entries("mobile_app")
        }
        result = []
        for service in self._hass.services.async_services_for_domain("notify"):
            if service in IGNORED_SERVICES:
                continue
            entry = devices.get(service)
            result.append(
                {
                    "service": service,
                    "name": entry.data["device_name"] if entry else service,
                    "mine": bool(entry and entry.data.get("user_id") == user_id),
                }
            )
        return sorted(result, key=lambda t: (not t["mine"], t["name"].casefold()))

    @callback
    def remind(
        self,
        plan: dict[str, Any],
        patient: str,
        slot: str,
        doses: list[dict[str, Any]],
    ) -> None:
        """An offene Einnahmen erinnern."""
        when = doses[0]["time"]
        if plan["discreet"]:
            title = "Erinnerung"
            message = f"Offen seit {when} Uhr – bitte bestätigen."
        else:
            title = f"💊 {patient}: Medikamente um {when} Uhr"
            message = "\n".join(describe(d) for d in doses)
        ref = f"{plan['id']}_{slot}"
        data = {
            "actions": [
                {"action": f"{ACTION_PREFIX}_TAKEN_{ref}", "title": "Genommen"},
                {
                    "action": f"{ACTION_PREFIX}_SNOOZE_{ref}",
                    "title": f"Später ({plan['snooze_minutes']} Min.)",
                },
                {"action": f"{ACTION_PREFIX}_SKIPPED_{ref}", "title": "Auslassen"},
            ],
            # Android: sofort zustellen und nach Antippen stehen lassen
            "ttl": 0,
            "priority": "high",
            "importance": "high",
            "channel": "Medikamente",
            "sticky": "true",
            "push": {"interruption-level": "time-sensitive"},
        }
        self._run(self._send(plan, self._tag(plan, slot), title, message, data))

    @callback
    def low_stock(
        self, plan: dict[str, Any], med: dict[str, Any], days_left: int | None
    ) -> None:
        """An das Nachbestellen erinnern."""
        if plan["discreet"]:
            title = "Erinnerung"
            message = "Ein Vorrat geht zur Neige."
        else:
            title = f"📦 {med['name']} geht zur Neige"
            unit = format_unit(med["stock"], med["unit"])
            message = f"Noch {format_amount(med['stock'])} {unit}".strip()
            if days_left is not None:
                message += f", reicht für {days_left} Tag(e)"
            message += "."
        tag = self._tag(plan, f"low_{med['id']}")
        self._run(self._send(plan, tag, title, message, {}))

    @callback
    def clear(self, plan: dict[str, Any], slot: str) -> None:
        """Erledigte Erinnerung auf allen Geräten entfernen."""
        self._run(self._clear(list(plan["notify"]), self._tag(plan, slot)))

    @callback
    def clear_low_stock(self, plan: dict[str, Any], med_id: str) -> None:
        """Hinweis zum Nachbestellen entfernen."""
        self.clear(plan, f"low_{med_id}")

    @staticmethod
    def _tag(plan: dict[str, Any], slot: str) -> str:
        return f"medikamente_{plan['id']}_{slot}"

    def _run(self, coro: Coroutine[Any, Any, None]) -> None:
        self._entry.async_create_background_task(self._hass, coro, "medikamente_notify")

    async def _send(
        self,
        plan: dict[str, Any],
        tag: str,
        title: str,
        message: str,
        data: dict[str, Any],
    ) -> None:
        targets = list(plan["notify"])
        private = plan["private"]
        url = f"/{PANEL_URL}"
        async with self._lock:
            delivered = False
            for target in targets:
                payload: dict[str, Any] = {"title": title, "message": message}
                if target.startswith(MOBILE_PREFIX):
                    payload["data"] = {
                        **data,
                        "tag": tag,
                        "group": "medikamente",
                        "url": url,
                        "clickAction": url,
                    }
                delivered |= await self._call(target, payload)
            if delivered:
                return
            if private:
                # Benachrichtigungen in HA sieht jeder - für Private also tabu.
                _LOGGER.warning(
                    "Erinnerung eines privaten Plans konnte an kein Gerät "
                    "gesendet werden"
                )
                return
            persistent_notification.async_create(
                self._hass, f"{message}\n\n[Öffnen]({url})", title, tag
            )

    async def _clear(self, targets: list[str], tag: str) -> None:
        async with self._lock:
            persistent_notification.async_dismiss(self._hass, tag)
            for target in targets:
                if target.startswith(MOBILE_PREFIX):
                    await self._call(
                        target, {"message": "clear_notification", "data": {"tag": tag}}
                    )

    async def _call(self, target: str, payload: dict[str, Any]) -> bool:
        try:
            async with asyncio.timeout(30):
                await self._hass.services.async_call(
                    "notify", target, payload, blocking=True
                )
        except Exception as err:  # noqa: BLE001 - ein Gerät darf andere nicht blockieren
            # Ohne Inhalt der Nachricht, da das Log für andere lesbar ist.
            _LOGGER.warning(
                "Senden über notify.%s fehlgeschlagen: %s", target, type(err).__name__
            )
            return False
        return True
