"""Versand der Erinnerungen."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import slugify

from .const import PANEL_URL, PENDING, SKIPPED, SNOOZE, TAKEN

if TYPE_CHECKING:
    from .manager import MedikamenteConfigEntry

_LOGGER = logging.getLogger(__name__)

ACTION_PREFIX = "MEDIKAMENTE"
AMOUNT = "amount"
UNDO = "undo"
ACTIONS = {
    "TAKEN": TAKEN,
    "SNOOZE": SNOOZE,
    "SKIPPED": SKIPPED,
    "AMOUNT": AMOUNT,
    "UNDO": UNDO,
}
MOBILE_PREFIX = "mobile_app_"
# Android: sofort zustellen und nach Antippen stehen lassen; iOS: zeitkritisch
URGENT = {
    "ttl": 0,
    "priority": "high",
    "importance": "high",
    "channel": "Medikamente",
    "sticky": "true",
    "push": {"interruption-level": "time-sensitive"},
}
SINGULAR = {
    "Tabletten": "Tablette",
    "Kapseln": "Kapsel",
    "Hübe": "Hub",
    "Einheiten": "Einheit",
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


def parse_action(action: str) -> tuple[str, str] | None:
    """Aktion einer Benachrichtigung in (Aktion, Kennung) zerlegen."""
    parts = action.split("_")
    if len(parts) != 3 or parts[0] != ACTION_PREFIX or parts[1] not in ACTIONS:
        return None
    return ACTIONS[parts[1]], parts[2]


@dataclass(slots=True)
class Entry:
    """Eine offene Einnahme innerhalb einer Erinnerung."""

    plan: dict[str, Any]
    patient: str
    dose: dict[str, Any]
    triggered: bool


class Notifier:
    """Sendet Erinnerungen an die im Plan gewählten Empfänger."""

    def __init__(self, hass: HomeAssistant, entry: MedikamenteConfigEntry) -> None:
        """Initialisieren."""
        self._hass = hass
        self._entry = entry
        # Erinnern und Entfernen müssen in der richtigen Reihenfolge ankommen.
        self._lock = asyncio.Lock()
        # Kennung -> Empfänger, Tag und enthaltene Einnahmen. Eine Antwort
        # bestätigt dadurch genau das, was auf dem Gerät zu sehen war. Die
        # zufällige Kennung verhindert, dass andere fremde Einnahmen bestätigen.
        self.sent: dict[str, dict[str, Any]] = {}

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

    def own_devices(self, user_id: str | None) -> list[str]:
        """Dienste der Handys, auf denen der Nutzer in der App angemeldet ist."""
        if user_id is None:
            return []
        return [t["service"] for t in self.targets(user_id) if t["mine"]]

    async def async_push(
        self,
        targets: list[str],
        tag: str,
        title: str,
        message: str,
        *,
        actions: list[dict[str, str]] | None = None,
        path: str = f"/{PANEL_URL}",
    ) -> bool:
        """Nachricht direkt an Handys senden; True, wenn eines erreicht wurde."""
        data = {**URGENT, "timeout": 3600}
        if actions:
            data["actions"] = actions
        delivered = False
        async with self._lock:
            for target in targets:
                payload = self._payload(target, tag, title, message, data)
                payload["data"].update(url=path, clickAction=path)
                delivered |= await self._call(target, payload)
        return delivered

    @callback
    def remind(
        self,
        group: str,
        entries: list[Entry],
        doses: dict[str, dict[str, Any]],
    ) -> None:
        """An offene Einnahmen einer Gruppe erinnern.

        Jeder Empfänger bekommt eine Nachricht, die nur Einnahmen aus Plänen
        enthält, für die er ausgewählt ist.
        """
        first = entries[0].dose
        digest = hashlib.sha256(group.encode()).hexdigest()[:12]
        tag = f"medikamente_{first['slot']}_{digest}"
        jobs = []
        for target in dict.fromkeys(t for e in entries for t in e.plan["notify"]):
            own = [e for e in entries if target in e.plan["notify"]]
            if any(e.triggered for e in own):
                jobs.append((target, own, *self._register(target, tag, own)))
        self._run(self._remind(tag, entries, jobs, doses))

    def _register(
        self, target: str | None, tag: str, entries: list[Entry]
    ) -> tuple[str, bool]:
        """Inhalt einer Nachricht merken; liefert Kennung und ob sie neu ist."""
        token = next(
            (
                k
                for k, v in self.sent.items()
                if v["target"] == target and v["tag"] == tag
            ),
            None,
        )
        new = token is None
        token = token or uuid4().hex
        self.sent[token] = {
            "target": target,
            "tag": tag,
            "doses": [e.dose["id"] for e in entries],
            "cleared": False,
        }
        return token, new

    @staticmethod
    def _text(entries: list[Entry]) -> tuple[str, str]:
        """Titel und Text einer Erinnerung."""
        when = entries[0].dose["time"]
        category = entries[0].dose["category"]
        shown = [e for e in entries if not e.plan["discreet"]]
        if not shown:
            return "Erinnerung", f"Offen seit {when} Uhr – bitte bestätigen."
        # Eine Gruppe gehört immer zu genau einer Person oder einem Tier.
        title = f"💊 {shown[0].patient}: {category or 'Medikamente'} um {when} Uhr"
        lines = [describe(e.dose) for e in shown]
        if hidden := len(entries) - len(shown):
            lines.append(f"+ {hidden} weitere")
        return title, "\n".join(lines)

    async def _remind(
        self,
        tag: str,
        entries: list[Entry],
        jobs: list[tuple[str, list[Entry], str, bool]],
        doses: dict[str, dict[str, Any]],
    ) -> None:
        delivered: set[str] = set()
        async with self._lock:
            for target, own, token, new in jobs:
                title, message = self._text(own)
                snooze = {e.plan["snooze_minutes"] for e in own}
                later = (
                    f"Später ({snooze.pop()} Min.)" if len(snooze) == 1 else "Später"
                )
                data = {
                    "actions": [
                        {"action": f"{ACTION_PREFIX}_{key}_{token}", "title": label}
                        for key, label in (
                            ("TAKEN", "Genommen"),
                            ("SNOOZE", later),
                            ("SKIPPED", "Auslassen"),
                        )
                    ],
                    **URGENT,
                }
                if await self._call(
                    target, self._payload(target, tag, title, message, data)
                ):
                    delivered.update(e.plan["id"] for e in own)
                elif new:
                    self.sent.pop(token, None)

            missing = [
                e for e in entries if e.triggered and e.plan["id"] not in delivered
            ]
            if any(e.plan["private"] for e in missing):
                # Benachrichtigungen in HA sieht jeder - für Private also tabu.
                _LOGGER.warning(
                    "Erinnerung eines privaten Plans konnte an kein Gerät "
                    "gesendet werden"
                )
            if shared := [e for e in missing if not e.plan["private"]]:
                title, message = self._text(shared)
                self._register(None, tag, shared)
                self._persistent(tag, title, message)
        # Während des Versands könnte bereits bestätigt worden sein.
        self.sync(doses)

    @callback
    def sync(self, doses: dict[str, dict[str, Any]]) -> None:
        """Nachrichten entfernen, in denen nichts mehr ansteht."""
        for token, record in list(self.sent.items()):
            pending = [
                d
                for i in record["doses"]
                if (d := doses.get(i)) and d["status"] == PENDING
            ]
            if not record["cleared"] and all(d["snoozed"] for d in pending):
                record["cleared"] = True
                self._run(self._clear([record["target"]], record["tag"]))
            if not pending:
                # Verschobene bleiben bekannt, falls ein Gerät die Nachricht
                # trotzdem noch anzeigt und dort bestätigt wird.
                del self.sent[token]

    @callback
    def withdraw(self, dose_ids: set[str]) -> set[str]:
        """Nachrichten mit diesen Einnahmen zurückziehen; liefert alle betroffenen."""
        affected: set[str] = set()
        for token, record in list(self.sent.items()):
            if dose_ids.intersection(record["doses"]):
                affected.update(record["doses"])
                self._run(self._clear([record["target"]], record["tag"]))
                del self.sent[token]
        return affected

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
        self._run(self._send_low(plan, tag, title, message))

    @callback
    def clear(self, plan: dict[str, Any], slot: str) -> None:
        """Nachricht eines Plans auf allen Geräten entfernen."""
        self._run(self._clear([None, *plan["notify"]], self._tag(plan, slot)))

    @callback
    def clear_low_stock(self, plan: dict[str, Any], med_id: str) -> None:
        """Hinweis zum Nachbestellen entfernen."""
        self.clear(plan, f"low_{med_id}")

    @staticmethod
    def _tag(plan: dict[str, Any], slot: str) -> str:
        return f"medikamente_{plan['id']}_{slot}"

    def _run(self, coro: Coroutine[Any, Any, None]) -> None:
        self._entry.async_create_background_task(self._hass, coro, "medikamente_notify")

    @staticmethod
    def _payload(
        target: str, tag: str, title: str, message: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": title, "message": message}
        if target.startswith(MOBILE_PREFIX):
            url = f"/{PANEL_URL}"
            payload["data"] = {
                **data,
                "tag": tag,
                "group": "medikamente",
                "url": url,
                "clickAction": url,
            }
        return payload

    def _persistent(self, tag: str, title: str, message: str) -> None:
        persistent_notification.async_create(
            self._hass, f"{message}\n\n[Öffnen](/{PANEL_URL})", title, tag
        )

    async def _send_low(
        self, plan: dict[str, Any], tag: str, title: str, message: str
    ) -> None:
        private = plan["private"]
        async with self._lock:
            delivered = False
            for target in list(plan["notify"]):
                delivered |= await self._call(
                    target, self._payload(target, tag, title, message, {})
                )
            if not delivered and not private:
                self._persistent(tag, title, message)

    async def _clear(self, targets: list[str | None], tag: str) -> None:
        """Nachricht entfernen; None steht für die Benachrichtigung in HA."""
        async with self._lock:
            for target in targets:
                if target is None:
                    persistent_notification.async_dismiss(self._hass, tag)
                elif target.startswith(MOBILE_PREFIX):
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
