"""Datenhaltung und Geschäftslogik.

Jeder Zugriff von außen erfolgt mit der ID des handelnden Nutzers. Private
Objekte verhalten sich für alle anderen so, als gäbe es sie nicht.
"""

from __future__ import annotations

import hashlib
import logging
import re
from copy import deepcopy
from datetime import date, datetime, timedelta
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
from .notifier import (
    ACTION_PREFIX,
    MOBILE_PREFIX,
    Entry,
    Notifier,
    describe,
    format_unit,
)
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


# Eingabe wie "7", "7,5" oder "7 Einheiten"
AMOUNT_PATTERN = re.compile(r"\s*(\d{1,6}(?:[.,]\d{1,3})?)\s*[^\W\d_]*\.?\s*")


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
        self._replace_old_notifications = False
        self.patients: dict[str, dict[str, Any]] = {}
        self.medications: dict[str, dict[str, Any]] = {}
        self.plans: dict[str, dict[str, Any]] = {}
        self.doses: dict[str, dict[str, Any]] = {}
        # Kennung -> Abfrage einer Menge per Benachrichtigung
        self.asks: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ Laden

    async def async_load(self) -> None:
        """Gespeicherte Daten laden."""
        if data := await self._store.async_load():
            self.patients = data[PATIENTS]
            self.medications = data[MEDICATIONS]
            self.plans = data[PLANS]
            self.doses = data["doses"]
            self.asks = data.get("asks", {})
            self._upgrade(data)

    def _upgrade(self, data: dict[str, Any]) -> None:
        """Felder ergänzen, die es in älteren Versionen noch nicht gab."""
        for plan in self.plans.values():
            for item in plan["items"]:
                item.setdefault("after_every_days", 1)
                item.setdefault("after_time", None)
        if "sent" in data:
            self.notifier.sent = data["sent"]
            return
        for med in self.medications.values():
            med["patient_id"] = None
            med["patient_name"] = ""
        for plan in self.plans.values():
            for item in plan["items"]:
                item.update(category="", after_item=None, after_minutes=60)
        for dose in self.doses.values():
            dose.update(category="", after_dose=None, after_base=None, snoozed=False)
        # Die Knöpfe bereits gesendeter Nachrichten gelten nicht mehr.
        self._replace_old_notifications = True

    @callback
    def async_start(self) -> None:
        """Nach dem Start von Home Assistant; notify-Dienste stehen bereit."""
        if self._replace_old_notifications:
            self._replace_old_notifications = False
            for dose in self.doses.values():
                if dose["status"] == PENDING:
                    self.notifier.clear(self.plans[dose["plan_id"]], dose["slot"])
                    dose["next_reminder"] = dt_util.utcnow().isoformat()
        self.async_tick()

    def _data(self) -> dict[str, Any]:
        return {
            PATIENTS: self.patients,
            MEDICATIONS: self.medications,
            PLANS: self.plans,
            "doses": self.doses,
            "sent": self.notifier.sent,
            "asks": self.asks,
        }

    @callback
    def _save(self) -> None:
        """Ohne Verzögerung speichern.

        Sonst gingen die letzten Einnahmen verloren, wenn der Strom ausfällt
        oder Home Assistant noch während des Starts beendet wird.
        """
        self._store.async_delay_save(self._data, 0)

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
        self.notifier.sync(self.doses)
        self._save()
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

    def patient_name(self, obj: dict[str, Any]) -> str:
        """Name der Person oder des Tieres eines Plans oder Medikaments."""
        patient_id = obj["patient_id"]
        patient = self.patients.get(patient_id) or self.ha_persons().get(patient_id)
        # Beim Start sind die Personen evtl. noch nicht geladen.
        return patient["name"] if patient else obj["patient_name"]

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
        users = self._plans_using(key, new["id"])
        if key == "patient_id":
            users += self._medications_of(new["id"])
        if new["private"] and any(
            not (obj["private"] and obj["owner_id"] == new["owner_id"]) for obj in users
        ):
            raise MedikamenteError(
                "Kann nicht privat sein, da es an anderer Stelle nicht "
                "privat oder von anderen verwendet wird."
            )

    def _medications_of(self, patient_id: str) -> list[dict[str, Any]]:
        return [m for m in self.medications.values() if m["patient_id"] == patient_id]

    def _assign_patient(
        self, new: dict[str, Any], old: dict[str, Any] | None, user_id: str
    ) -> None:
        """Zugeordnete Person prüfen und ihren Namen festhalten."""
        patient_id = new["patient_id"]
        if patient_id.startswith(PERSON_PREFIX):
            if person := self.ha_persons().get(patient_id):
                new["patient_name"] = person["name"]
            elif old and old["patient_id"] == patient_id:
                new["patient_name"] = old["patient_name"]
            else:
                raise MedikamenteError("Person nicht gefunden.")
            return
        patient = self.get(PATIENTS, patient_id, user_id)
        if patient["private"] and not new["private"]:
            raise MedikamenteError(
                f"{patient['name']} ist privat und kann nur mit privaten "
                "Einträgen verwendet werden."
            )
        new["patient_name"] = patient["name"]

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
        new["patient_name"] = ""
        if new["patient_id"]:
            self._assign_patient(new, old, user_id)
            if any(
                p["patient_id"] != new["patient_id"]
                for p in self._plans_using("medication_id", new["id"])
            ):
                raise MedikamenteError(
                    "Das Medikament wird in einem Plan für jemand anderen verwendet."
                )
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
        self._assign_patient(new, old, user_id)
        if other := next(
            (m for m in refs if m["patient_id"] not in (None, new["patient_id"])), None
        ):
            raise MedikamenteError(
                f"{other['name']} ist {self.patient_name(other)} zugeordnet."
            )
        if not new["private"] and (hidden := [r["name"] for r in refs if r["private"]]):
            raise MedikamenteError(
                f"{', '.join(hidden)} ist privat und kann nur in einem "
                "privaten Plan verwendet werden."
            )

        now = dt_util.utcnow()
        old_items = {i["id"]: i for i in old["items"]} if old else {}
        resumed = bool(old) and new["active"] and not old["active"]
        # Neue Positionen bringen eine vorläufige ID mit, damit andere
        # Positionen sich schon auf sie beziehen können.
        ids: dict[str, str] = {}
        for item in new["items"]:
            given = item.get("id") or uuid4().hex
            if given in ids:
                raise MedikamenteError("Position doppelt vorhanden.")
            ids[given] = item["id"] = given if given in old_items else uuid4().hex
        for item in new["items"]:
            if item["schedule"] == "after":
                item["after_item"] = ids.get(item["after_item"])
        self._check_dependencies(new["items"])
        for item in new["items"]:
            old_item = old_items.get(item["id"])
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
        open_ids = {d["id"] for d in self._doses_of(new["id"], PENDING)}
        regroup = self._reconcile(new)
        moved = bool(old) and any(
            old[k] != new[k] for k in ("notify", "private", "discreet")
        )
        if moved:
            self._clear_low(old)
            new["low_notified"] = []
        if moved or regroup:
            # Alte Nachrichten könnten nun am falschen Ort stehen: entfernen
            # und offene Einnahmen beim nächsten Durchlauf neu melden.
            for dose_id in self.notifier.withdraw(open_ids) | open_ids:
                dose = self.doses.get(dose_id)
                if dose and dose["status"] == PENDING and not dose["snoozed"]:
                    dose["next_reminder"] = now.isoformat()
        self._changed()
        return new["id"]

    @staticmethod
    def _check_dependencies(items: list[dict[str, Any]]) -> None:
        """Abhängigkeiten müssen innerhalb des Plans zu einem Anfang führen."""
        by_id = {i["id"]: i for i in items}
        for item in items:
            current, seen = item, set()
            while current["schedule"] == "after":
                if current["id"] in seen:
                    raise MedikamenteError(
                        "Medikamente können nicht gegenseitig voneinander abhängen."
                    )
                seen.add(current["id"])
                after_time = current["after_time"]
                current = by_id.get(current["after_item"])
                if current is None:
                    raise MedikamenteError(
                        "Bitte auswählen, nach welchem Medikament eingenommen wird."
                    )
                if after_time and after_time not in {
                    t["time"] for t in current["times"]
                }:
                    raise MedikamenteError(
                        f"Das vorangehende Medikament hat keine Einnahme um "
                        f"{after_time} Uhr."
                    )

    def _reconcile(self, plan: dict[str, Any]) -> bool:
        """Offene Einnahmen an den geänderten Plan anpassen.

        Liefert True, wenn sich eine Kategorie geändert hat.
        """
        items = {i["id"]: i for i in plan["items"]}
        regroup = False
        for dose in self._doses_of(plan["id"], PENDING, UPCOMING):
            item = items.get(dose["item_id"])
            amount = None
            if item and plan["active"]:
                if dose["after_dose"]:
                    ref = self.doses.get(dose["after_dose"])
                    if ref and self._follows(item, ref):
                        amount = item["amount"]
                        base = datetime.fromisoformat(dose["after_base"])
                        self._set_due(dose, self._after_slot(item, ref, base))
                        if datetime.fromisoformat(dose["due"]) > dt_util.utcnow():
                            dose["status"] = UPCOMING
                else:
                    amount = next(
                        (
                            s.amount
                            for s in slots_on(item, date.fromisoformat(dose["date"]))
                            if s.dose_id == dose["id"]
                        ),
                        None,
                    )
            if amount is None:
                del self.doses[dose["id"]]
                continue
            dose["amount"] = amount
            dose["medication_id"] = item["medication_id"]
            regroup |= dose["category"] != item["category"]
            dose["category"] = item["category"]
            self._snapshot_medication(dose)
        return regroup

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
            if kind == PATIENTS and self._medications_of(obj_id):
                raise MedikamenteError(
                    "Kann nicht gelöscht werden, da noch Medikamente zugeordnet sind."
                )
            del self.collection(kind)[obj_id]
        self._changed()

    def _clear_low(self, plan: dict[str, Any]) -> None:
        for med_id in plan.get("low_notified", []):
            self.notifier.clear_low_stock(plan, med_id)

    def _delete_plan(self, plan: dict[str, Any]) -> None:
        self._clear_low(plan)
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
        plans = [p for p in self.visible(PLANS, user_id) if p["active"]]
        items = [
            (p, i)
            for p in plans
            for i in p["items"]
            if i["medication_id"] == med["id"]
            and self._root(p, i)["schedule"] != "as_needed"
        ]
        if not items:
            return None
        plan_ids = {p["id"] for p, _ in items}
        item_ids = {i["id"] for _, i in items}
        # Überfälliges und heute noch Ausstehendes
        expected = [
            d
            for d in self.doses.values()
            if d["plan_id"] in plan_ids and d["status"] in (PENDING, UPCOMING)
        ]
        for plan in plans:
            if plan["id"] in plan_ids:
                expected += self._expected_today(plan)
        need = sum(d["amount"] for d in expected if d["item_id"] in item_ids)
        if need > med["stock"] + 1e-6:
            return 0
        tomorrow = dt_util.now().date() + timedelta(days=1)
        for count, day in enumerate(days(tomorrow, FORECAST_DAYS - 1), start=1):
            for plan, item in items:
                if item["schedule"] == "after":
                    need += item["amount"] * self._count_on(plan, item, day)
                elif active_on(item, day):
                    need += sum(t["amount"] for t in item["times"])
            if need > med["stock"] + 1e-6:
                return count
        return FORECAST_DAYS

    def _count_on(self, plan: dict[str, Any], item: dict[str, Any], day: date) -> int:
        """Anzahl der Einnahmen an einem Tag."""
        if not active_on(item, day):
            return 0
        if item["schedule"] != "after":
            return len(item["times"])
        ref = next(i for i in plan["items"] if i["id"] == item["after_item"])
        count = self._count_on(plan, ref, day)
        return min(count, 1) if item["after_time"] else count

    @staticmethod
    def _root(plan: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        """Position mit eigenem Zeitplan, von der diese letztlich abhängt."""
        while item["schedule"] == "after":
            item = next(i for i in plan["items"] if i["id"] == item["after_item"])
        return item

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
                self._save()

    # ---------------------------------------------------------------- Einnahmen

    def _doses_of(self, plan_id: str, *status: str) -> list[dict[str, Any]]:
        return [
            d
            for d in self.doses.values()
            if d["plan_id"] == plan_id and (not status or d["status"] in status)
        ]

    def _snapshot_medication(self, dose: dict[str, Any]) -> None:
        """Bezeichnung festhalten, damit der Verlauf Änderungen übersteht."""
        med = self.medications[dose["medication_id"]]
        dose["medication_name"] = med["name"]
        dose["strength"] = med["strength"]
        dose["unit"] = med["unit"]

    @staticmethod
    def _set_due(dose: dict[str, Any], slot: Slot) -> None:
        # Datum und Uhrzeit aus dem Schlüssel statt aus "due", damit auch bei
        # der Zeitumstellung die geplante Uhrzeit erhalten bleibt.
        dose["slot"] = slot.key
        dose["due"] = slot.due.isoformat()
        dose["date"] = f"{slot.key[:4]}-{slot.key[4:6]}-{slot.key[6:8]}"
        dose["time"] = f"{slot.key[8:10]}:{slot.key[10:12]}"

    def _new_dose(
        self, plan: dict[str, Any], item: dict[str, Any], slot: Slot, status: str
    ) -> dict[str, Any]:
        dose = {
            "id": slot.dose_id,
            "plan_id": plan["id"],
            "item_id": item["id"],
            "medication_id": item["medication_id"],
            "amount": slot.amount,
            "category": item["category"],
            "as_needed": item["schedule"] == "as_needed",
            # Nur bei Abhängigkeit: vorangehende Einnahme und deren Bestätigung
            "after_dose": None,
            "after_base": None,
            "status": status,
            "next_reminder": None,
            "snoozed": False,
            "confirmed_at": None,
            "confirmed_by": None,
            "deducted": 0,
        }
        self._set_due(dose, slot)
        self._snapshot_medication(dose)
        return dose

    # ------------------------------------------------------------ Abhängigkeiten

    @staticmethod
    def _after_slot(item: dict[str, Any], ref: dict[str, Any], base: datetime) -> Slot:
        """Zeitpunkt einer abhängigen Einnahme ab der Bestätigung der vorigen."""
        due = (base + timedelta(minutes=item["after_minutes"])).replace(
            second=0, microsecond=0
        )
        dose_id = hashlib.sha256(f"{item['id']}:{ref['id']}".encode()).hexdigest()[:32]
        key = dt_util.as_local(due).strftime("%Y%m%d%H%M")
        return Slot(dose_id, key, due, item["amount"])

    @staticmethod
    def _follows(item: dict[str, Any], ref: dict[str, Any]) -> bool:
        """Prüfen, ob auf die Einnahme ref eine Einnahme von item folgt."""
        return (
            item["schedule"] == "after"
            and item["after_item"] == ref["item_id"]
            and item["after_time"] in (None, ref["time"])
            and active_on(item, date.fromisoformat(ref["date"]))
        )

    def _dependents(
        self, plan: dict[str, Any], ref: dict[str, Any], base: datetime, status: str
    ) -> list[dict[str, Any]]:
        """Noch nicht angelegte Einnahmen, die auf ref folgen."""
        result = []
        for item in plan["items"]:
            if not self._follows(item, ref):
                continue
            slot = self._after_slot(item, ref, base)
            if slot.dose_id in self.doses:
                continue
            dose = self._new_dose(plan, item, slot, status)
            dose["after_dose"] = ref["id"]
            result.append(dose)
        return result

    def _schedule_dependents(
        self, plan: dict[str, Any], ref: dict[str, Any], base: datetime
    ) -> None:
        """Folgende Einnahmen ab dem tatsächlichen Zeitpunkt einplanen.

        Auch nach "Auslassen", damit kein Medikament stillschweigend entfällt.
        """
        if not plan["active"]:
            return
        for dose in self._dependents(plan, ref, base, UPCOMING):
            dose["after_base"] = base.isoformat()
            self.doses[dose["id"]] = dose

    def _remove_dependents(self, ref: dict[str, Any]) -> None:
        """Folgende, noch nicht bestätigte Einnahmen verwerfen."""
        for dose in list(self.doses.values()):
            if dose["after_dose"] == ref["id"] and dose["status"] in (
                PENDING,
                UPCOMING,
            ):
                del self.doses[dose["id"]]

    def _expected_today(self, plan: dict[str, Any]) -> list[dict[str, Any]]:
        """Heute geplante, noch nicht angelegte Einnahmen."""
        if not plan["active"]:
            return []
        now = dt_util.utcnow()
        today = dt_util.now().date()
        result = [
            self._new_dose(plan, item, slot, UPCOMING)
            for item in plan["items"]
            for slot in slots_on(item, today)
            if slot.dose_id not in self.doses
        ]
        # Was auf noch nicht Bestätigtes folgt, hat nur eine geschätzte Uhrzeit.
        queue = result + self._doses_of(plan["id"], PENDING, UPCOMING)
        while queue:
            ref = queue.pop()
            base = max(datetime.fromisoformat(ref["due"]), now)
            following = self._dependents(plan, ref, base, UPCOMING)
            result = result + following
            queue.extend(following)
        return result

    # ----------------------------------------------------------------- Zeitablauf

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

            for dose in self._doses_of(plan["id"], UPCOMING):
                if datetime.fromisoformat(dose["due"]) <= now:
                    dose["status"] = PENDING
                    dose["next_reminder"] = now.isoformat()
                    self._fire(plan, dose)
                    changed = True

            if hours := plan["missed_after"]:
                for dose in self._doses_of(plan["id"], PENDING):
                    due = datetime.fromisoformat(dose["due"])
                    if now >= due + timedelta(hours=hours):
                        self._miss(plan, dose)
                        changed = True

        changed |= self._remind(now)

        oldest = (today - timedelta(days=HISTORY_DAYS)).isoformat()
        for dose in list(self.doses.values()):
            if dose["date"] < oldest:
                del self.doses[dose["id"]]
                changed = True

        if changed:
            self.notifier.sync(self.doses)
            self._save()
        # Auch ohne Änderung: Tageswechsel und "nächste Einnahme" wandern weiter.
        self.async_update_listeners()
        self._check_low_stock()

    def _miss(self, plan: dict[str, Any], dose: dict[str, Any]) -> None:
        """Als nicht bestätigt führen - samt allem, was darauf gefolgt wäre."""
        dose["status"] = MISSED
        dose["next_reminder"] = None
        self._fire(plan, dose)
        due = datetime.fromisoformat(dose["due"])
        for following in self._dependents(plan, dose, due, MISSED):
            self.doses[following["id"]] = following
            self._miss(plan, following)

    def _remind(self, now: datetime) -> bool:
        """Fällige Erinnerungen senden.

        Einnahmen einer Person zur selben Uhrzeit mit derselben Kategorie werden
        über ihre Pläne hinweg zusammengefasst, solche ohne Kategorie nur je Plan.
        """
        groups: dict[str, list[Entry]] = {}
        for dose in self.doses.values():
            if dose["status"] != PENDING:
                continue
            plan = self.plans[dose["plan_id"]]
            category = dose["category"].casefold()
            key = (
                f"category:{plan['patient_id']}:{category}"
                if category
                else f"plan:{plan['id']}"
            )
            due = dose["next_reminder"]
            groups.setdefault(f"{dose['slot']}:{key}", []).append(
                Entry(
                    plan,
                    self.patient_name(plan),
                    dose,
                    bool(due) and datetime.fromisoformat(due) <= now,
                )
            )

        changed = False
        for key, entries in groups.items():
            triggered = [e for e in entries if e.triggered]
            if not triggered:
                continue
            for entry in triggered:
                repeat = entry.plan["repeat_minutes"]
                entry.dose["snoozed"] = False
                entry.dose["next_reminder"] = (
                    (now + timedelta(minutes=repeat)).isoformat() if repeat else None
                )
            # Verschobenes nicht vorzeitig wieder anzeigen
            self.notifier.remind(
                key, [e for e in entries if not e.dose["snoozed"]], self.doses
            )
            changed = True
        return changed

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
        for plan in self.visible(PLANS, user_id):
            for dose in self._expected_today(plan):
                if dose["id"] == dose_id:
                    return plan, dose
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
        minutes: int | None = None,
    ) -> None:
        """Aktion auf alle offenen Einnahmen eines Plans anwenden."""
        self.get(PLANS, plan_id, user_id)
        await self._apply_all(
            user_id,
            {d["id"] for d in self._doses_of(plan_id, PENDING)},
            action,
            minutes,
        )

    async def async_confirm_sent(
        self, user_id: str | None, token: str, action: str
    ) -> None:
        """Antwort auf eine Benachrichtigung.

        Ohne Prüfung der Sichtbarkeit, da der Ersteller des Plans die Empfänger
        selbst ausgewählt hat und nur sie die Kennung kennen.
        """
        if record := self.notifier.sent.get(token):
            await self._apply_all(user_id, set(record["doses"]), action)

    async def _apply_all(
        self,
        user_id: str | None,
        dose_ids: set[str],
        action: str,
        minutes: int | None = None,
    ) -> None:
        name = await self._user_name(user_id)
        # Erst nach dem Warten nachsehen, was noch offen ist.
        for dose in [d for i in dose_ids if (d := self.doses.get(i))]:
            if dose["status"] == PENDING:
                self._apply(
                    self.plans[dose["plan_id"]],
                    dose,
                    action,
                    user_id=user_id,
                    name=name,
                    minutes=minutes,
                )
        self._changed()
        self._check_low_stock()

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
            dose["snoozed"] = True
            return
        if action == dose["status"]:
            return  # z. B. hat bereits jemand anderes bestätigt

        self._refund(dose)
        previous = dose["status"]
        if action == RESET:
            self._remove_dependents(dose)
            if dose["after_dose"]:
                self._reset_dependent(plan, dose)
                return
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
            # Nachträglich Bestätigtes löst keine Folgeerinnerungen mehr aus.
            if previous != MISSED:
                self._remove_dependents(dose)
                self._schedule_dependents(plan, dose, now)
        else:
            raise MedikamenteError("Unbekannte Aktion.")
        self._fire(plan, dose)

    def _reset_dependent(self, plan: dict[str, Any], dose: dict[str, Any]) -> None:
        """Abhängige Einnahme auf den Stand vor der Bestätigung bringen."""
        self.doses.pop(dose["id"], None)
        ref = self.doses.get(dose["after_dose"])
        if ref is None:
            return
        if ref["status"] == MISSED:
            dose["status"] = MISSED
            dose["confirmed_at"] = dose["confirmed_by"] = None
            self.doses[dose["id"]] = dose
        elif ref["confirmed_at"]:
            self._schedule_dependents(
                plan, ref, datetime.fromisoformat(ref["confirmed_at"])
            )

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

    def find_as_needed(
        self, user_id: str | None, medication: str, plan: str | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Bedarfsmedikament über Namen oder ID des Medikaments finden."""
        plans = (
            [self.find(PLANS, plan, user_id)] if plan else self.visible(PLANS, user_id)
        )
        ref = medication.casefold()
        matches = [
            (p, i)
            for p in plans
            if p["active"]
            for i in p["items"]
            if i["schedule"] == "as_needed"
            and ref
            in (
                i["medication_id"],
                self.medications[i["medication_id"]]["name"].casefold(),
            )
        ]
        if not matches:
            raise MedikamenteError("Bedarfsmedikament nicht gefunden.")
        if len(matches) > 1:
            raise MedikamenteError(
                "Das Medikament steht mehrfach als Bedarfsmedikament in Plänen. "
                "Bitte den Plan angeben."
            )
        return matches[0]

    async def async_take_as_needed(
        self, user_id: str | None, plan_id: str, item_id: str, amount: float
    ) -> dict[str, Any]:
        """Einnahme eines Bedarfsmedikaments erfassen."""
        name = await self._user_name(user_id)
        plan = self.get(PLANS, plan_id, user_id)
        item = next((i for i in plan["items"] if i["id"] == item_id), None)
        if item is None or item["schedule"] != "as_needed":
            raise MedikamenteError("Bedarfsmedikament nicht gefunden.")
        if float(amount).is_integer():
            amount = int(amount)
        now = dt_util.utcnow()
        slot = Slot(
            uuid4().hex, dt_util.as_local(now).strftime("%Y%m%d%H%M"), now, amount
        )
        dose = self._new_dose(plan, item, slot, UPCOMING)
        self._apply(plan, dose, TAKEN, user_id=user_id, name=name, minutes=None)
        self._changed()
        self._check_low_stock()
        return dose

    # --------------------------------------------- Menge per Benachrichtigung

    async def async_ask(
        self,
        user_id: str | None,
        plan: dict[str, Any],
        item: dict[str, Any],
        device: str | None,
    ) -> None:
        """Auf dem Handy nach der Menge fragen."""
        if device:
            targets = [device.removeprefix("notify.")]
            if not targets[0].startswith(
                MOBILE_PREFIX
            ) or not self.hass.services.has_service("notify", targets[0]):
                raise MedikamenteError("Das angegebene Handy wurde nicht gefunden.")
        elif not (targets := self.notifier.own_devices(user_id)):
            raise MedikamenteError(
                "Es wurde kein Handy gefunden, auf dem du in der "
                "Home-Assistant-App angemeldet bist."
            )

        now = dt_util.utcnow()
        oldest = (now - timedelta(days=1)).isoformat()
        # Eine neue Abfrage ersetzt die offene auf demselben Handy.
        tag = f"medikamente_ask_{item['id']}"
        self.asks = {
            k: a
            for k, a in self.asks.items()
            if a["created"] > oldest
            and not (a["tag"] == tag and not a["dose_id"] and a["targets"] == targets)
        }
        token = uuid4().hex
        self.asks[token] = {
            "created": now.isoformat(),
            "user_id": user_id,
            "plan_id": plan["id"],
            "item_id": item["id"],
            "targets": targets,
            "tag": tag,
            "dose_id": None,
        }
        self._save()
        if not await self._send_question(token):
            self.asks.pop(token, None)
            raise MedikamenteError("Die Abfrage konnte nicht gesendet werden.")

    async def _send_question(self, token: str, problem: str = "") -> bool:
        ask = self.asks[token]
        plan = self.plans[ask["plan_id"]]
        item = next(i for i in plan["items"] if i["id"] == ask["item_id"])
        med = self.medications[item["medication_id"]]
        unit = med["unit"] or "Menge"
        if plan["discreet"]:
            title, lines = "Erfassen", ["Menge eingeben"]
        else:
            title = f"💊 {med['name']} für {self.patient_name(plan)}"
            lines = [f"Wie viel wurde genommen? ({unit})"]
            today = dt_util.now().date().isoformat()
            taken = [
                d
                for d in self._doses_of(plan["id"], TAKEN)
                if d["item_id"] == item["id"] and d["date"] == today
            ]
            if taken:
                last = max(taken, key=lambda d: d["due"])
                lines.append(f"Heute zuletzt {last['time']} Uhr: {describe(last)}")
        if problem:
            lines.insert(0, problem)
        return await self.notifier.async_push(
            ask["targets"],
            ask["tag"],
            title,
            "\n".join(lines),
            actions=[
                {
                    "action": f"{ACTION_PREFIX}_AMOUNT_{token}",
                    "title": "Eingeben",
                    "behavior": "textInput",
                    "textInputButtonTitle": "Erfassen",
                    "textInputPlaceholder": "Menge"
                    if plan["discreet"]
                    else format_unit(2, unit),
                }
            ],
            path=f"/medikamente?erfassen={item['id']}",
        )

    def _find_ask(
        self, token: str, user_id: str | None
    ) -> tuple[dict[str, Any], str | None] | None:
        """Abfrage und handelnden Nutzer bestimmen.

        Wer antwortet, darf den Plan evtl. nicht selbst sehen (Handy vom
        Ersteller ausgewählt). Dann gilt, wer die Abfrage ausgelöst hat.
        """
        ask = self.asks.get(token)
        plan = ask and self.plans.get(ask["plan_id"])
        if (
            not plan
            or not plan["active"]
            or not any(
                i["id"] == ask["item_id"] and i["schedule"] == "as_needed"
                for i in plan["items"]
            )
        ):
            return None
        return ask, user_id if user_id and _visible(plan, user_id) else ask["user_id"]

    async def _push_lost(self, token: str, user_id: str | None) -> None:
        """Nie stillschweigend scheitern: Nutzer verlassen sich auf die Buchung."""
        ask = self.asks.get(token)
        await self.notifier.async_push(
            ask["targets"] if ask else self.notifier.own_devices(user_id),
            ask["tag"] if ask else "medikamente_ask",
            "⚠️ Nicht ausgeführt",
            "Die Abfrage ist nicht mehr gültig. Bitte in der Oberfläche prüfen.",
        )

    async def async_answer(self, user_id: str | None, token: str, text: str) -> None:
        """Eingegebene Menge erfassen."""
        if (found := self._find_ask(token, user_id)) is None:
            await self._push_lost(token, user_id)
            return
        ask, actor = found
        if ask["dose_id"]:
            return  # doppelt zugestellt oder schon auf einem anderen Handy erfasst
        match = AMOUNT_PATTERN.fullmatch(text)
        amount = float(match[1].replace(",", ".")) if match else 0
        if amount <= 0:
            await self._send_question(
                token,
                "⚠️ Nichts erfasst – bitte nur eine Zahl eingeben, z. B. 7 oder 7,5.",
            )
            return
        # Vor dem ersten await belegen, damit nichts doppelt gebucht wird.
        ask["dose_id"] = "pending"
        try:
            dose = await self.async_take_as_needed(
                actor, ask["plan_id"], ask["item_id"], amount
            )
        except MedikamenteError:
            ask["dose_id"] = None
            await self._push_lost(token, user_id)
            return
        ask["dose_id"] = dose["id"]
        discreet = self.plans[dose["plan_id"]]["discreet"]
        await self.notifier.async_push(
            ask["targets"],
            ask["tag"],
            "✅ Erfasst",
            f"Um {dose['time']} Uhr"
            if discreet
            else f"{describe(dose)} um {dose['time']} Uhr",
            actions=[
                {"action": f"{ACTION_PREFIX}_UNDO_{token}", "title": "Rückgängig"}
            ],
        )

    async def async_undo_answer(self, user_id: str | None, token: str) -> None:
        """Gerade erfasste Menge zurücknehmen."""
        found = self._find_ask(token, user_id)
        dose = self.doses.get(found[0]["dose_id"] or "") if found else None
        if dose is None:
            await self._push_lost(token, user_id)
            return
        ask, actor = found
        text = f"{describe(dose)} von {dose['time']} Uhr"
        await self.async_dose_action(actor, dose["id"], RESET)
        discreet = self.plans[ask["plan_id"]]["discreet"]
        await self.notifier.async_push(
            ask["targets"],
            ask["tag"],
            "↩️ Rückgängig gemacht",
            "Die Einnahme wurde entfernt." if discreet else text,
        )

    # ------------------------------------------------------------------ Ansichten

    def taken_shared(self, medication_id: str) -> list[dict[str, Any]]:
        """Bestätigte Einnahmen aus nicht privaten Plänen, älteste zuerst."""
        plan_ids = {p["id"] for p in self.visible(PLANS, None)}
        return sorted(
            (
                d
                for d in self.doses.values()
                if d["medication_id"] == medication_id
                and d["status"] == TAKEN
                and d["plan_id"] in plan_ids
            ),
            key=lambda d: d["confirmed_at"],
        )

    def open_doses(self, plan_id: str) -> list[dict[str, Any]]:
        """Offene Einnahmen eines Plans."""
        return sorted(self._doses_of(plan_id, PENDING), key=lambda d: d["due"])

    def next_due(self, plan: dict[str, Any]) -> datetime | None:
        """Nächster geplanter Zeitpunkt (ohne bereits Fälliges)."""
        if not plan["active"]:
            return None
        now = dt_util.utcnow()
        following = [
            datetime.fromisoformat(d["due"])
            for d in self._doses_of(plan["id"], UPCOMING)
        ]
        for day in days(dt_util.now().date(), FORECAST_DAYS):
            upcoming = [
                s.due
                for i in plan["items"]
                for s in slots_on(i, day)
                if s.due > now and s.dose_id not in self.doses
            ]
            if upcoming:
                return min(upcoming + following)
        return min(following, default=None)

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
                d["status"] in (PENDING, UPCOMING)
                or d["date"] == today.isoformat()
                or (d["status"] == MISSED and d["date"] == yesterday)
            )
        ]
        for plan in plans:
            doses += self._expected_today(plan)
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
                        "patient_name": self.patient_name(m) if m["patient_id"] else "",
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
                and d["status"] not in (PENDING, UPCOMING)
            ),
            key=lambda d: d["due"],
            reverse=True,
        )
