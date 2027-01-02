"""Berechnung der Einnahmezeitpunkte (ohne Abhängigkeit zum restlichen Code)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.util import dt as dt_util


@dataclass(frozen=True, slots=True)
class Slot:
    """Ein geplanter Einnahmezeitpunkt."""

    dose_id: str
    key: str
    due: datetime
    amount: float


def active_on(item: dict[str, Any], day: date) -> bool:
    """Prüfen, ob eine Position an einem Tag eingenommen wird."""
    start = date.fromisoformat(item["start"])
    if day < start:
        return False
    if item.get("end") and day > date.fromisoformat(item["end"]):
        return False
    offset = (day - start).days
    match item["schedule"]:
        case "daily":
            return True
        case "weekdays":
            return day.weekday() in item["weekdays"]
        case "interval":
            return offset % item["interval_days"] == 0
        case "after":
            # Nur der Tagesrhythmus; die Uhrzeit ergibt sich aus der Bestätigung
            # der vorangehenden Einnahme.
            return offset % item["after_every_days"] == 0
        case "cycle":
            return offset % (item["days_on"] + item["days_off"]) < item["days_on"]
    return False  # Bedarfsmedikation


def slots_on(item: dict[str, Any], day: date) -> Iterator[Slot]:
    """Alle Einnahmezeitpunkte einer Position an einem (lokalen) Tag."""
    if not active_on(item, day):
        return
    for entry in item["times"]:
        local = datetime.combine(
            day, time.fromisoformat(entry["time"]), dt_util.get_default_time_zone()
        )
        due = dt_util.as_utc(local)
        # Ein neu angelegter Zeitpunkt gilt nicht rückwirkend.
        if due <= datetime.fromisoformat(entry["since"]):
            continue
        key = f"{day:%Y%m%d}{entry['time'].replace(':', '')}"
        yield Slot(f"{item['id']}_{key}", key, due, entry["amount"])


def days(start: date, count: int) -> Iterator[date]:
    """Fortlaufende Tage ab start."""
    for offset in range(count):
        yield start + timedelta(days=offset)
