"""Datenhaltung und Geschäftslogik.

Jeder Zugriff von außen erfolgt mit der ID des handelnden Nutzers. Private
Objekte verhalten sich für alle anderen so, als gäbe es sie nicht.
"""

from __future__ import annotations


from copy import deepcopy
from datetime import date, datetime, timedelta
import logging
from typing import Any
from uuid import uuid4

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    EVENT_DOSE,
    FORECAST_DAYS,
    HISTORY_DAYS,
    LOOKBACK_DAYS,
    MEDICATIONS,
    MISSED,
    PATIENTS,
    PENDING,
    PERSON_PREFIX,
    PLANS,
    RESET,
    SKIPPED,
    SNOOZE,
    STORAGE_KEY,
    STORAGE_VERSION,
    TAKEN,
    UPCOMING,
)
from .notifier import Notifier
from .schedule import Slot, active_on, days, slots_on

_LOGGER = logging.getLogger(__name__)

type MedikamenteConfigEntry = ConfigEntry[MedicationManager]

LABELS = {PATIENTS: "Person/Tier", MEDICATIONS: "Medikament", PLANS: "Plan"}
SCHEDULE_KEYS = (
    "schedule",
    "weekdays",
    "interval_days",
    "days_on",
    "days_off",
    "start",
)


class MedikamenteError(ServiceValidationError):
    """Fehler, dessen Text dem Nutzer angezeigt wird."""


def _visible(obj: dict[str, Any], user_id: str | None) -> bool:
    return not obj["private"] or (user_id is not None and obj["owner_id"] == user_id)


def get_manager(hass: HomeAssistant) -> MedicationManager:
    """Den Manager der geladenen Integration liefern."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise MedikamenteError("Die Integration Medikamente ist nicht geladen.")
    return entries[0].runtime_data


class MedicationManager:
    """Verwaltet Personen, Medikamente, Pläne und Einnahmen."""

    def __init__(self, hass: HomeAssistant, entry: MedikamenteConfigEntry) -> None:
        """Initialisieren."""
        self.hass = hass
        self.entry = entry
        self.notifier = Notifier(hass, entry)
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, STORAGE_KEY, private=True, atomic_writes=True
        )
        self._listeners: list[CALLBACK_TYPE] = []
        self.patients: dict[str, dict[str, Any]] = {}
        self.medications: dict[str, dict[str, Any]] = {}
        self.plans: dict[str, dict[str, Any]] = {}
        self.doses: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ Laden

    async def async_load(self) -> None:
        """Gespeicherte Daten laden."""
        if data := await self._store.async_load():
            self.patients = data[PATIENTS]
            self.medications = data[MEDICATIONS]
            self.plans = data[PLANS]
            self.doses = data["doses"]

    def _data(self) -> dict[str, Any]:
        return {
            PATIENTS: self.patients,
            MEDICATIONS: self.medications,
            PLANS: self.plans,
            "doses": self.doses,
        }

    async def async_save(self) -> None:
        """Sofort speichern."""
        await self._store.async_save(self._data())

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Über Änderungen informieren lassen."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _changed(self) -> None:
        self._store.async_delay_save(self._data, 1)
        self.async_update_listeners()

    @callback
    def async_update_listeners(self) -> None:
        """Alle Listener aufrufen."""
        for listener in list(self._listeners):
            listener()

    # -------------------------------------------------------------- Sichtbarkeit

    def collection(self, kind: str) -> dict[str, dict[str, Any]]:
        """Sammlung zu einer Objektart."""
        return {
            PATIENTS: self.patients,
            MEDICATIONS: self.medications,
            PLANS: self.plans,
        }[kind]

    def visible(self, kind: str, user_id: str | None) -> list[dict[str, Any]]:
        """Für den Nutzer sichtbare Objekte; ohne Nutzer nur die freigegebenen."""
        return [o for o in self.collection(kind).values() if _visible(o, user_id)]

    def get(self, kind: str, obj_id: str, user_id: str | None) -> dict[str, Any]:
        """Objekt holen; private Objekte anderer gelten als nicht vorhanden."""
        obj = self.collection(kind).get(obj_id)
        if obj is None or not _visible(obj, user_id):
            raise MedikamenteError(f"{LABELS[kind]} nicht gefunden.")
        return obj

    def find(self, kind: str, ref: str, user_id: str | None) -> dict[str, Any]:
        """Objekt über ID oder Namen finden."""
        matches = [
            o
            for o in self.visible(kind, user_id)
            if o["id"] == ref or o["name"].casefold() == ref.casefold()
        ]
        if not matches:
            raise MedikamenteError(f"{LABELS[kind]} nicht gefunden.")
        if len(matches) > 1:
            raise MedikamenteError(
                f"Der Name ist nicht eindeutig ({LABELS[kind]}). Bitte die ID verwenden."
            )
        return matches[0]

    # ----------------------------------------------------------------- Personen

    def ha_persons(self) -> dict[str, dict[str, Any]]:
        """Personen aus Home Assistant als Patienten."""
        return {
            f"{PERSON_PREFIX}{pid}": {
                "id": f"{PERSON_PREFIX}{pid}",
                "name": state.name,
                "type": "ha_person",
                "picture": state.attributes.get("entity_picture"),
                "user_id": state.attributes.get("user_id"),
            }
            for state in self.hass.states.async_all("person")
            if (pid := state.attributes.get("id"))
        }

    def patient_name(self, plan: dict[str, Any]) -> str:
        """Name der Person oder des Tieres eines Plans."""
        patient_id = plan["patient_id"]
        patient = self.patients.get(patient_id) or self.ha_persons().get(patient_id)
        # Beim Start sind die Personen evtl. noch nicht geladen.
        return patient["name"] if patient else plan["patient_name"]

    # ---------------------------------------------------------------- Bearbeiten

    def _prepare(
        self, kind: str, data: dict[str, Any], user_id: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Bestehendes Objekt (falls vorhanden) und neue Fassung liefern."""
        new = deepcopy(data)
        old = None
        if obj_id := new.get("id"):
            old = self.get(kind, obj_id, user_id)
            new["owner_id"] = old["owner_id"]
            if new["private"] != old["private"] and old["owner_id"] != user_id:
                raise MedikamenteError("Nur der Ersteller kann „Privat“ ändern.")
        else:
            new["id"] = uuid4().hex
            new["owner_id"] = user_id
        return old, new

    def _check_hideable(self, key: str, new: dict[str, Any]) -> None:
        """Privates darf nur in eigenen privaten Plänen verwendet werden."""
        if new["private"] and any(
            not (plan["private"] and plan["owner_id"] == new["owner_id"])
            for plan in self._plans_using(key, new["id"])
        ):
            raise MedikamenteError(
                "Kann nicht privat sein, da es in einem nicht privaten Plan "
                "oder von anderen verwendet wird."
            )

    def _plans_using(self, key: str, obj_id: str) -> list[dict[str, Any]]:
        if key == "patient_id":
            return [p for p in self.plans.values() if p["patient_id"] == obj_id]
        return [
            p
            for p in self.plans.values()
            if any(i["medication_id"] == obj_id for i in p["items"])
        ]

    @callback
    def async_save_patient(self, user_id: str, data: dict[str, Any]) -> str:
        """Manuelle Person oder Tier anlegen/ändern."""
        _, new = self._prepare(PATIENTS, data, user_id)
        self._check_hideable("patient_id", new)
        self.patients[new["id"]] = new
        self._changed()
        return new["id"]

    @callback
    def async_save_medication(self, user_id: str, data: dict[str, Any]) -> str:
        """Medikament anlegen/ändern.

        Der Bestand wird nur beim Anlegen übernommen. Danach ändert er sich
        ausschließlich über async_adjust_stock, damit ein offener Dialog keine
        zwischenzeitliche Entnahme überschreibt.
        """
        old, new = self._prepare(MEDICATIONS, data, user_id)
        if old:
            new["stock"] = old["stock"]
        self._check_hideable("medication_id", new)
        self.medications[new["id"]] = new
        for dose in self.doses.values():
            if dose["status"] == PENDING and dose["medication_id"] == new["id"]:
                self._snapshot_medication(dose)
        self._changed()
        return new["id"]

    @callback
    def async_save_plan(self, user_id: str, data: dict[str, Any]) -> str:
        """Plan anlegen/ändern."""
        old, new = self._prepare(PLANS, data, user_id)
        refs = [
            self.get(MEDICATIONS, item["medication_id"], user_id)
            for item in new["items"]
        ]
        if new["patient_id"].startswith(PERSON_PREFIX):
            patient = self.ha_persons().get(new["patient_id"])
            if patient is None and not (old and old["patient_id"] == new["patient_id"]):
                raise MedikamenteError("Person nicht gefunden.")
            new["patient_name"] = patient["name"] if patient else old["patient_name"]
        else:
            patient = self.get(PATIENTS, new["patient_id"], user_id)
            new["patient_name"] = patient["name"]
            refs.append(patient)
        if not new["private"] and (hidden := [r["name"] for r in refs if r["private"]]):
            raise MedikamenteError(
                f"{', '.join(hidden)} ist privat und kann nur in einem "
                "privaten Plan verwendet werden."
            )

        now = dt_util.utcnow()
        old_items = {i["id"]: i for i in old["items"]} if old else {}
        resumed = bool(old) and new["active"] and not old["active"]
        seen: set[str] = set()
        for item in new["items"]:
            old_item = old_items.get(item.get("id", ""))
            if old_item is None or item["id"] in seen:
                item["id"] = uuid4().hex
                old_item = None
            seen.add(item["id"])
            unchanged = (
                old_item is not None
                and not resumed
                and all(item.get(k) == old_item.get(k) for k in SCHEDULE_KEYS)
            )
            since = (
                {t["time"]: t["since"] for t in old_item["times"]} if unchanged else {}
            )
            for entry in item["times"]:
                entry["since"] = since.get(entry["time"], now.isoformat())

        new["low_notified"] = old.get("low_notified", []) if old else []
        self.plans[new["id"]] = new
        self._reconcile_pending(new)
        if old and any(old[k] != new[k] for k in ("notify", "private", "discreet")):
            # Alte Nachrichten könnten nun am falschen Ort stehen: entfernen
            # und offene Einnahmen beim nächsten Durchlauf neu melden.
            self._clear_all(old)
            new["low_notified"] = []
            for dose in self._doses_of(new["id"], PENDING):
                dose["next_reminder"] = now.isoformat()
        self._changed()
        return new["id"]

    def _reconcile_pending(self, plan: dict[str, Any]) -> None:
        """Offene Einnahmen an den geänderten Plan anpassen."""
        items = {i["id"]: i for i in plan["items"]}
        for dose in self._doses_of(plan["id"], PENDING):
            item = items.get(dose["item_id"])
            slot = None
            if item and plan["active"]:
                slot = next(
                    (
                        s
                        for s in slots_on(item, date.fromisoformat(dose["date"]))
                        if s.dose_id == dose["id"]
                    ),
                    None,
                )
            if slot is None:
                del self.doses[dose["id"]]
                self._clear_if_done(plan, dose["slot"])
            else:
                dose["amount"] = slot.amount
                dose["medication_id"] = item["medication_id"]
                self._snapshot_medication(dose)

    @callback
    def async_delete(self, user_id: str, kind: str, obj_id: str) -> None:
        """Objekt löschen."""
        obj = self.get(kind, obj_id, user_id)
        if kind == PLANS:
            self._delete_plan(obj)
        else:
            key = "patient_id" if kind == PATIENTS else "medication_id"
            if self._plans_using(key, obj_id):
                raise MedikamenteError(
                    "Kann nicht gelöscht werden, da es noch in einem Plan "
                    "verwendet wird."
                )
            del self.collection(kind)[obj_id]
        self._changed()

    def _clear_all(self, plan: dict[str, Any]) -> None:
        """Alle Benachrichtigungen eines Plans entfernen."""
        for slot in {d["slot"] for d in self._doses_of(plan["id"], PENDING)}:
            self.notifier.clear(plan, slot)
        for med_id in plan.get("low_notified", []):
            self.notifier.clear_low_stock(plan, med_id)

    def _delete_plan(self, plan: dict[str, Any]) -> None:
        self._clear_all(plan)
        for dose in self._doses_of(plan["id"]):
            del self.doses[dose["id"]]
        del self.plans[plan["id"]]

    @callback
    def async_user_removed(self, user_id: str) -> None:
        """Private Daten eines gelöschten Nutzers entfernen.

        Niemand könnte sie mehr sehen, die Erinnerungen liefen aber weiter.
        """
        for plan in list(self.plans.values()):
            if plan["private"] and plan["owner_id"] == user_id:
                self._delete_plan(plan)
        for collection in (self.medications, self.patients):
            for obj in list(collection.values()):
                if obj["private"] and obj["owner_id"] == user_id:
                    del collection[obj["id"]]
        self._changed()

    # ------------------------------------------------------------------ Bestand

    @callback
    def async_adjust_stock(
        self,
        user_id: str | None,
        medication_id: str,
        *,
        delta: float | None = None,
        value: float | None = None,
    ) -> None:
        """Bestand verändern (delta) oder setzen (value, None = nicht verfolgen)."""
        med = self.get(MEDICATIONS, medication_id, user_id)
        if delta is not None:
            value = max(0, (med["stock"] or 0) + delta)
        med["stock"] = None if value is None else round(value, 3)
        self._changed()

    def days_left(self, med: dict[str, Any], user_id: str | None) -> int | None:
        """Reichweite in Tagen.

        Berücksichtigt nur Pläne, die der Nutzer sehen darf - sonst ließe sich
        aus der Reichweite auf private Pläne anderer schließen.
        """
        if med["stock"] is None:
            return None
        items = [
            i
            for p in self.visible(PLANS, user_id)
            if p["active"]
            for i in p["items"]
            if i["medication_id"] == med["id"] and i["times"]
        ]
        if not items:
            return None
        item_ids = {i["id"] for i in items}
        today = dt_util.now().date()
        # Überfälliges und heute noch Ausstehendes
        need = sum(
            d["amount"]
            for d in self.doses.values()
            if d["status"] == PENDING and d["item_id"] in item_ids
        ) + sum(
            s.amount
            for i in items
            for s in slots_on(i, today)
            if s.dose_id not in self.doses
        )
        if need > med["stock"]:
            return 0
        for count, day in enumerate(
            days(today + timedelta(days=1), FORECAST_DAYS - 1), start=1
        ):
            need += sum(
                t["amount"] for i in items if active_on(i, day) for t in i["times"]
            )
            if need > med["stock"] + 1e-6:
                return count
        return FORECAST_DAYS

    def is_low(self, med: dict[str, Any], user_id: str | None) -> bool:
        """Prüfen, ob nachbestellt werden sollte."""
        if med["stock"] is None:
            return False
        if med["min_stock"] is not None and med["stock"] <= med["min_stock"]:
            return True
        left = self.days_left(med, user_id)
        return (
            med["warn_days"] is not None
            and left is not None
            and left <= med["warn_days"]
        )

    @callback
    def _check_low_stock(self) -> None:
        """Einmalig je Plan und Medikament an das Nachbestellen erinnern."""
        for plan in self.plans.values():
            if not plan["active"]:
                continue
            viewer = plan["owner_id"] if plan["private"] else None
            notified = plan.setdefault("low_notified", [])
            low = []
            for med_id in dict.fromkeys(i["medication_id"] for i in plan["items"]):
                med = self.medications[med_id]
                if not self.is_low(med, viewer):
                    continue
                low.append(med_id)
                if med_id not in notified:
                    self.notifier.low_stock(plan, med, self.days_left(med, viewer))
            for med_id in notified:
                if med_id not in low:
                    self.notifier.clear_low_stock(plan, med_id)
            if low != notified:
                plan["low_notified"] = low
                self._store.async_delay_save(self._data, 1)

    # ---------------------------------------------------------------- Einnahmen

    def _doses_of(
        self, plan_id: str, status: str | None = None
    ) -> list[dict[str, Any]]:
        return [
            d
            for d in self.doses.values()
            if d["plan_id"] == plan_id and status in (None, d["status"])
        ]

    def _snapshot_medication(self, dose: dict[str, Any]) -> None:
        """Bezeichnung festhalten, damit der Verlauf Änderungen übersteht."""
        med = self.medications[dose["medication_id"]]
        dose["medication_name"] = med["name"]
        dose["strength"] = med["strength"]
        dose["unit"] = med["unit"]

    def _new_dose(
        self, plan: dict[str, Any], item: dict[str, Any], slot: Slot, status: str
    ) -> dict[str, Any]:
        local = dt_util.as_local(slot.due)
        as_needed = item["schedule"] == "as_needed"
        dose = {
            "id": slot.dose_id,
            "plan_id": plan["id"],
            "item_id": item["id"],
            "medication_id": item["medication_id"],
            "slot": slot.key,
            "due": slot.due.isoformat(),
            # Aus dem Schlüssel statt aus "due", damit auch bei der
            # Zeitumstellung die geplante Uhrzeit erhalten bleibt.
            "date": local.date().isoformat()
            if as_needed
            else datetime.strptime(slot.key[:8], "%Y%m%d").date().isoformat(),
            "time": local.strftime("%H:%M")
            if as_needed
            else f"{slot.key[8:10]}:{slot.key[10:]}",
            "amount": slot.amount,
            "as_needed": as_needed,
            "status": status,
            "next_reminder": None,
            "confirmed_at": None,
            "confirmed_by": None,
            "deducted": 0,
        }
        self._snapshot_medication(dose)
        return dose

    @callback
    def async_tick(self, now: datetime | None = None) -> None:
        """Minütlich: fällige Einnahmen anlegen, erinnern, aufräumen."""
        now = now or dt_util.utcnow()
        today = dt_util.as_local(now).date()
        changed = False

        for plan in self.plans.values():
            if not plan["active"]:
                continue
            for item in plan["items"]:
                for day in days(
                    today - timedelta(days=LOOKBACK_DAYS), LOOKBACK_DAYS + 1
                ):
                    for slot in slots_on(item, day):
                        if slot.due > now or slot.dose_id in self.doses:
                            continue
                        dose = self._new_dose(plan, item, slot, PENDING)
                        dose["next_reminder"] = now.isoformat()
                        self.doses[dose["id"]] = dose
                        self._fire(plan, dose)
                        changed = True

            changed |= self._process_open(plan, now)

        oldest = (today - timedelta(days=HISTORY_DAYS)).isoformat()
        for dose in list(self.doses.values()):
            if dose["date"] < oldest:
                del self.doses[dose["id"]]
                changed = True

        if changed:
            self._store.async_delay_save(self._data, 1)
        # Auch ohne Änderung: Tageswechsel und "nächste Einnahme" wandern weiter.
        self.async_update_listeners()
        self._check_low_stock()

    def _process_open(self, plan: dict[str, Any], now: datetime) -> bool:
        """Verpasste Einnahmen markieren und fällige Erinnerungen senden."""
        changed = False
        groups: dict[str, list[dict[str, Any]]] = {}
        for dose in self._doses_of(plan["id"], PENDING):
            due = datetime.fromisoformat(dose["due"])
            if (hours := plan["missed_after"]) and now >= due + timedelta(hours=hours):
                dose["status"] = MISSED
                dose["next_reminder"] = None
                self._fire(plan, dose)
                self._clear_if_done(plan, dose["slot"])
                changed = True
            else:
                groups.setdefault(dose["slot"], []).append(dose)

        for slot, doses in groups.items():
            if not any(
                d["next_reminder"] and datetime.fromisoformat(d["next_reminder"]) <= now
                for d in doses
            ):
                continue
            self.notifier.remind(plan, self.patient_name(plan), slot, doses)
            repeat = plan["repeat_minutes"]
            following = (
                (now + timedelta(minutes=repeat)).isoformat() if repeat else None
            )
            for dose in doses:
                dose["next_reminder"] = following
            changed = True
        return changed

    def _clear_if_done(self, plan: dict[str, Any], slot: str) -> None:
        """Benachrichtigung entfernen, sobald nichts mehr offen ist."""
        if not any(d["slot"] == slot for d in self._doses_of(plan["id"], PENDING)):
            self.notifier.clear(plan, slot)

    def _fire(self, plan: dict[str, Any], dose: dict[str, Any]) -> None:
        """Ereignis für Automationen - nie für private Pläne."""
        if plan["private"]:
            return
        self.hass.bus.async_fire(
            EVENT_DOSE,
            {
                "status": dose["status"],
                "plan_id": plan["id"],
                "plan": plan["name"],
                "person": self.patient_name(plan),
                "medication_id": dose["medication_id"],
                "medication": dose["medication_name"],
                "amount": dose["amount"],
                "unit": dose["unit"],
                "due": dose["due"],
            },
        )

    def _find_dose(
        self, user_id: str | None, dose_id: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Plan und Einnahme holen; künftige Einnahmen von heute anlegen."""
        if dose := self.doses.get(dose_id):
            return self.get(PLANS, dose["plan_id"], user_id), dose
        today = dt_util.now().date()
        for plan in self.visible(PLANS, user_id):
            if not plan["active"]:
                continue
            for item in plan["items"]:
                for slot in slots_on(item, today):
                    if slot.dose_id == dose_id:
                        return plan, self._new_dose(plan, item, slot, UPCOMING)
        raise MedikamenteError("Einnahme nicht gefunden.")

    async def async_dose_action(
        self,
        user_id: str | None,
        dose_id: str,
        action: str,
        minutes: int | None = None,
    ) -> None:
        """Einnahme bestätigen, überspringen, verschieben oder zurücksetzen."""
        name = await self._user_name(user_id)
        plan, dose = self._find_dose(user_id, dose_id)
        self._apply(plan, dose, action, user_id=user_id, name=name, minutes=minutes)
        self._changed()
        self._check_low_stock()

    async def async_confirm_open(
        self,
        user_id: str | None,
        plan_id: str,
        action: str,
        *,
        slot: str | None = None,
        minutes: int | None = None,
        trusted: bool = False,
    ) -> int:
        """Aktion auf alle offenen Einnahmen eines Plans (bzw. Zeitpunkts).

        trusted: Antwort auf eine Benachrichtigung, deren Empfänger der
        Ersteller selbst ausgewählt hat - auch für private Pläne zulässig.
        """
        name = await self._user_name(user_id)
        plan = self.plans.get(plan_id) if trusted else self.get(PLANS, plan_id, user_id)
        if plan is None:
            return 0
        doses = [
            d for d in self._doses_of(plan_id, PENDING) if slot in (None, d["slot"])
        ]
        for dose in doses:
            self._apply(plan, dose, action, user_id=user_id, name=name, minutes=minutes)
        if doses:
            self._changed()
            self._check_low_stock()
        return len(doses)

    async def _user_name(self, user_id: str | None) -> str | None:
        if user_id is None:
            return None
        user = await self.hass.auth.async_get_user(user_id)
        return user.name if user else None

    def _apply(
        self,
        plan: dict[str, Any],
        dose: dict[str, Any],
        action: str,
        *,
        user_id: str | None,
        name: str | None,
        minutes: int | None,
    ) -> None:
        now = dt_util.utcnow()
        if action == SNOOZE:
            if dose["status"] != PENDING:
                raise MedikamenteError("Diese Einnahme ist nicht offen.")
            delay = timedelta(minutes=minutes or plan["snooze_minutes"])
            dose["next_reminder"] = (now + delay).isoformat()
            # Alle Geräte ruhig stellen, bis die Erinnerung erneut kommt.
            self.notifier.clear(plan, dose["slot"])
            return
        if action == dose["status"]:
            return  # z. B. hat bereits jemand anderes bestätigt

        self._refund(dose)
        if action == RESET:
            due = datetime.fromisoformat(dose["due"])
            if dose["as_needed"] or due > now:
                self.doses.pop(dose["id"], None)
                return
            dose["status"] = PENDING
            dose["confirmed_at"] = dose["confirmed_by"] = None
            repeat = plan["repeat_minutes"] or plan["snooze_minutes"]
            dose["next_reminder"] = (now + timedelta(minutes=repeat)).isoformat()
        elif action in (TAKEN, SKIPPED):
            dose["status"] = action
            dose["confirmed_at"] = now.isoformat()
            dose["confirmed_by"] = name
            dose["next_reminder"] = None
            if action == TAKEN:
                self._deduct(dose)
            self.doses[dose["id"]] = dose
            self._clear_if_done(plan, dose["slot"])
        else:
            raise MedikamenteError("Unbekannte Aktion.")
        self._fire(plan, dose)

    def _deduct(self, dose: dict[str, Any]) -> None:
        med = self.medications.get(dose["medication_id"])
        if med and med["stock"] is not None:
            dose["deducted"] = min(med["stock"], dose["amount"])
            med["stock"] = round(med["stock"] - dose["deducted"], 3)

    def _refund(self, dose: dict[str, Any]) -> None:
        med = self.medications.get(dose["medication_id"])
        if med and med["stock"] is not None:
            med["stock"] = round(med["stock"] + dose["deducted"], 3)
        dose["deducted"] = 0

    async def async_take_as_needed(
        self, user_id: str, plan_id: str, item_id: str, amount: float
    ) -> None:
        """Einnahme eines Bedarfsmedikaments erfassen."""
        name = await self._user_name(user_id)
        plan = self.get(PLANS, plan_id, user_id)
        item = next((i for i in plan["items"] if i["id"] == item_id), None)
        if item is None or item["schedule"] != "as_needed":
            raise MedikamenteError("Bedarfsmedikament nicht gefunden.")
        now = dt_util.utcnow()
        slot = Slot(uuid4().hex, now.strftime("%Y%m%d%H%M%S%f"), now, amount)
        dose = self._new_dose(plan, item, slot, UPCOMING)
        self._apply(plan, dose, TAKEN, user_id=user_id, name=name, minutes=None)
        self._changed()
        self._check_low_stock()

    # ------------------------------------------------------------------ Ansichten

    def open_doses(self, plan_id: str) -> list[dict[str, Any]]:
        """Offene Einnahmen eines Plans."""
        return sorted(self._doses_of(plan_id, PENDING), key=lambda d: d["due"])

    def next_due(self, plan: dict[str, Any]) -> datetime | None:
        """Nächster geplanter Zeitpunkt (ohne bereits Fälliges)."""
        if not plan["active"]:
            return None
        now = dt_util.utcnow()
        for day in days(dt_util.now().date(), FORECAST_DAYS):
            upcoming = [
                s.due
                for i in plan["items"]
                for s in slots_on(i, day)
                if s.due > now and s.dose_id not in self.doses
            ]
            if upcoming:
                return min(upcoming)
        return None

    def _export(self, obj: dict[str, Any], user_id: str) -> dict[str, Any]:
        result = {k: v for k, v in obj.items() if k not in ("owner_id", "low_notified")}
        result["mine"] = obj["owner_id"] == user_id
        return result

    def snapshot(self, user_id: str) -> dict[str, Any]:
        """Kompletter Zustand aus Sicht eines Nutzers."""
        today = dt_util.now().date()
        yesterday = (today - timedelta(days=1)).isoformat()
        plans = self.visible(PLANS, user_id)
        plan_ids = {p["id"] for p in plans}
        doses = [
            d
            for d in self.doses.values()
            if d["plan_id"] in plan_ids
            and (
                d["status"] == PENDING
                or d["date"] == today.isoformat()
                or (d["status"] == MISSED and d["date"] == yesterday)
            )
        ]
        doses += [
            self._new_dose(p, i, s, UPCOMING)
            for p in plans
            if p["active"]
            for i in p["items"]
            for s in slots_on(i, today)
            if s.dose_id not in self.doses
        ]
        persons = [
            {
                **{k: v for k, v in p.items() if k != "user_id"},
                "me": p["user_id"] == user_id,
            }
            for p in self.ha_persons().values()
        ]
        # Kopie, da der Aufrufer den Stand zum Vergleich aufbewahrt.
        return deepcopy(
            {
                "today": today.isoformat(),
                "persons": persons,
                PATIENTS: [
                    self._export(p, user_id) for p in self.visible(PATIENTS, user_id)
                ],
                MEDICATIONS: [
                    {
                        **self._export(m, user_id),
                        "days_left": self.days_left(m, user_id),
                        "low": self.is_low(m, user_id),
                    }
                    for m in self.visible(MEDICATIONS, user_id)
                ],
                PLANS: [
                    {**self._export(p, user_id), "patient_name": self.patient_name(p)}
                    for p in plans
                ],
                "doses": sorted(doses, key=lambda d: d["due"]),
                "notify_targets": self.notifier.targets(user_id),
            }
        )

    def history(self, user_id: str, count: int) -> list[dict[str, Any]]:
        """Abgeschlossene Einnahmen der letzten Tage, neueste zuerst."""
        first = (dt_util.now().date() - timedelta(days=count - 1)).isoformat()
        plan_ids = {p["id"] for p in self.visible(PLANS, user_id)}
        return sorted(
            (
                d
                for d in self.doses.values()
                if d["plan_id"] in plan_ids
                and d["date"] >= first
                and d["status"] != PENDING
            ),
            key=lambda d: d["due"],
            reverse=True,
        )
