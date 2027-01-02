"""Tests der Integration."""

import json
import logging
from datetime import date, datetime

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import Context
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_mock_service,
)

from custom_components.medikamente.manager import MedikamenteError
from custom_components.medikamente.schedule import active_on, slots_on
from custom_components.medikamente.websocket_api import MEDICATION, PATIENT, PLAN


def add_med(manager, user="anna", **kw):
    data = {"name": "Ibuprofen", "unit": "Tabletten", "stock": 10, **kw}
    return manager.async_save_medication(user, MEDICATION(data))


def add_pet(manager, user="anna", **kw):
    return manager.async_save_patient(
        user, PATIENT({"name": "Bello", "type": "animal", **kw})
    )


def item(med, **kw):
    return {
        "medication_id": med,
        "schedule": "daily",
        "start": "2026-03-02",
        "times": [{"time": "08:00", "amount": 2}],
        **kw,
    }


def add_plan(manager, patient, items, user="anna", **kw):
    data = {
        "name": "Morgens",
        "patient_id": patient,
        "items": items,
        "notify": ["mobile_app_handy"],
        **kw,
    }
    return manager.async_save_plan(user, PLAN(data))


def doses(manager, user="anna"):
    return manager.snapshot(user)["doses"]


def reminders(phone):
    return [c.data for c in phone if c.data["message"] != "clear_notification"]


def cleared(phone):
    return [
        c.data["data"]["tag"]
        for c in phone
        if c.data["message"] == "clear_notification"
    ]


def has_device(hass, manager, obj_id):
    devices = dr.async_entries_for_config_entry(
        dr.async_get(hass), manager.entry.entry_id
    )
    return any(("medikamente", obj_id) in d.identifiers for d in devices)


async def test_config_flow(hass, entry):
    result = await hass.config_entries.flow.async_init(
        "medikamente", context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"schedule": "daily"}, [2, 3, 4, 5, 6, 7, 8, 9]),
        ({"schedule": "daily", "end": "2026-03-04"}, [2, 3, 4]),
        ({"schedule": "weekdays", "weekdays": [0, 2]}, [2, 4, 9]),
        ({"schedule": "interval", "interval_days": 3}, [2, 5, 8]),
        ({"schedule": "cycle", "days_on": 2, "days_off": 2}, [2, 3, 6, 7]),
        ({"schedule": "as_needed"}, []),
    ],
)
def test_schedules(extra, expected):
    entry = {"start": "2026-03-02", **extra}
    found = [d for d in range(1, 10) if active_on(entry, date(2026, 3, d))]
    assert found == expected


async def test_wall_clock_across_dst(hass, entry):
    it = {
        "id": "x",
        "schedule": "daily",
        "start": "2026-03-01",
        "times": [{"time": "08:00", "amount": 1, "since": "2026-01-01T00:00:00+00:00"}],
    }
    hours = [next(slots_on(it, date(2026, 3, d))).due.hour for d in (28, 29)]
    assert hours == [7, 6]


async def test_reminder_repeats_until_confirmed(hass, manager, phone, go):
    med = add_med(manager)
    add_plan(manager, add_pet(manager), [item(med)])
    await go("2026-03-02 07:59:00")
    assert not phone

    await go("2026-03-02 08:00:00")
    assert len(reminders(phone)) == 1
    first = reminders(phone)[0]
    assert "Bello" in first["title"]
    assert first["message"] == "2 Tabletten Ibuprofen"
    await go("2026-03-02 08:14:00")
    assert len(reminders(phone)) == 1
    await go("2026-03-02 08:15:00")
    assert len(reminders(phone)) == 2

    action = first["data"]["actions"][0]["action"]
    for _ in range(2):  # doppeltes Antippen zählt nur einmal
        hass.bus.async_fire(
            "mobile_app_notification_action",
            {"action": action},
            context=Context(user_id="ben"),
        )
        await hass.async_block_till_done(wait_background_tasks=True)
    (dose,) = doses(manager)
    assert (dose["status"], dose["confirmed_by"]) == ("taken", "Ben")
    assert manager.medications[med]["stock"] == 8
    assert cleared(phone) == [first["data"]["tag"]]

    await go("2026-03-02 09:00:00")
    assert len(reminders(phone)) == 2


async def test_snooze(hass, manager, phone, go):
    add_plan(manager, add_pet(manager), [item(add_med(manager))])
    await go("2026-03-02 08:00:00")
    await manager.async_dose_action("anna", doses(manager)[0]["id"], "snooze", 60)
    await go("2026-03-02 08:59:00")
    assert len(reminders(phone)) == 1
    await go("2026-03-02 09:00:00")
    assert len(reminders(phone)) == 2


async def test_missed_can_still_be_confirmed(hass, manager, phone, go):
    med = add_med(manager)
    add_plan(manager, add_pet(manager), [item(med)], missed_after=2)
    await go("2026-03-02 08:00:00")
    await go("2026-03-02 10:00:00")
    (dose,) = doses(manager)
    assert dose["status"] == "missed"
    assert len(reminders(phone)) == 1
    await manager.async_dose_action("anna", dose["id"], "taken")
    assert doses(manager)[0]["status"] == "taken"
    assert manager.medications[med]["stock"] == 8


async def test_undo_and_early_confirmation(hass, manager, go):
    med = add_med(manager, stock=1)
    add_plan(manager, add_pet(manager), [item(med)])
    (dose,) = doses(manager)
    assert dose["status"] == "upcoming"
    await manager.async_dose_action("anna", dose["id"], "taken")
    assert manager.medications[med]["stock"] == 0
    await manager.async_dose_action("anna", dose["id"], "reset")
    # Nur zurückbuchen, was tatsächlich entnommen wurde
    assert manager.medications[med]["stock"] == 1
    assert doses(manager)[0]["status"] == "upcoming"

    await manager.async_dose_action("anna", dose["id"], "taken")
    await go("2026-03-02 08:00:00")
    assert doses(manager)[0]["status"] == "taken"


async def test_plan_edit_keeps_open_dose(hass, manager, go):
    med = add_med(manager)
    pet = add_pet(manager)
    plan = add_plan(manager, pet, [item(med)])
    await go("2026-03-02 08:00:00")
    it = manager.plans[plan]["items"][0]
    times = [{"time": "08:00", "amount": 3}, {"time": "07:00", "amount": 1}]
    add_plan(manager, pet, [item(med, id=it["id"], times=times)], id=plan)
    await go("2026-03-02 08:01:00")
    # 08:00 bleibt offen (neue Menge), 07:00 gilt erst ab morgen
    assert [(d["time"], d["amount"], d["status"]) for d in doses(manager)] == [
        ("08:00", 3, "pending")
    ]
    add_plan(manager, pet, [item(med, id=it["id"])], id=plan, active=False)
    assert doses(manager) == []


async def test_catch_up_after_downtime(hass, manager, go):
    add_plan(manager, add_pet(manager), [item(add_med(manager))], missed_after=12)
    await go("2026-03-04 09:00:00")
    status = {d["date"]: d["status"] for d in manager.doses.values()}
    assert status == {
        "2026-03-02": "missed",
        "2026-03-03": "missed",
        "2026-03-04": "pending",
    }


async def test_as_needed(hass, manager):
    med = add_med(manager)
    plan = add_plan(
        manager, add_pet(manager), [item(med, schedule="as_needed", times=[])]
    )
    it = manager.plans[plan]["items"][0]["id"]
    await manager.async_take_as_needed("anna", plan, it, 1.5)
    assert manager.medications[med]["stock"] == 8.5
    (dose,) = doses(manager)
    await manager.async_dose_action("anna", dose["id"], "reset")
    assert manager.medications[med]["stock"] == 10
    assert doses(manager) == []


async def test_take_service(hass, manager):
    med = add_med(manager, name="Insulin", unit="Einheiten", stock=300)
    anna = add_pet(manager, name="Anna", type="person")
    needed = item(med, schedule="as_needed", times=[], amount=4)
    add_plan(manager, anna, [needed], name="Essen", private=True)

    async def take(user, **data):
        await hass.services.async_call(
            "medikamente",
            "take",
            {"medication": "insulin", **data},
            blocking=True,
            context=Context(user_id=user),
        )

    await take("anna", amount=7)
    await take("anna")
    assert manager.medications[med]["stock"] == 289
    assert [(d["amount"], d["confirmed_by"]) for d in doses(manager)] == [
        (7, "Anna"),
        (4, "Anna"),
    ]
    # Privater Plan: für andere und für Automationen nicht vorhanden
    for user in ("ben", None):
        with pytest.raises(MedikamenteError, match="nicht gefunden"):
            await take(user)
    add_plan(manager, anna, [needed], name="Zweiter")
    with pytest.raises(MedikamenteError, match="Plan angeben"):
        await take("anna")
    await take("anna", plan="Essen")
    assert manager.medications[med]["stock"] == 285


@pytest.fixture
async def insulin(hass, manager):
    """Insulin bei Bedarf; das Handy gehört Anna."""
    MockConfigEntry(
        domain="mobile_app", data={"device_name": "Handy", "user_id": "anna"}
    ).add_to_hass(hass)
    med = add_med(manager, name="Insulin", unit="Einheiten", stock=300)
    person = add_pet(manager, name="Anna", type="person")
    needed = item(med, schedule="as_needed", times=[])
    plan = add_plan(manager, person, [needed], name="Essen")
    return med, plan


async def ask(hass, user="anna", **data):
    await hass.services.async_call(
        "medikamente",
        "ask",
        {"medication": "Insulin", **data},
        blocking=True,
        context=Context(user_id=user),
    )


async def press(hass, message, text=None, user="anna"):
    data = {"action": message["data"]["actions"][0]["action"]}
    if text is not None:
        data["reply_text"] = text
    hass.bus.async_fire(
        "mobile_app_notification_action", data, context=Context(user_id=user)
    )
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_ask_amount_by_notification(hass, manager, phone, insulin):
    med, _ = insulin
    stock = manager.medications[med]
    await ask(hass)
    question = phone[-1].data
    assert question["title"] == "💊 Insulin für Anna"
    assert question["data"]["actions"][0]["behavior"] == "textInput"
    assert "erfassen=" in question["data"]["clickAction"]

    for wrong in ("", "abc", "0", "-5", "7 8", "1,2,3"):
        await press(hass, question, wrong)
        assert "Nichts erfasst" in phone[-1].data["message"]
    assert stock["stock"] == 300

    await press(hass, question, "7,5")
    assert phone[-1].data["message"] == "7,5 Einheiten Insulin um 06:00 Uhr"
    assert phone[-1].data["data"]["tag"] == question["data"]["tag"]
    count = len(phone)
    await press(hass, question, "7,5")  # doppelt zugestellt
    assert (stock["stock"], len(phone)) == (292.5, count)

    await press(hass, phone[-1].data)
    assert "Rückgängig" in phone[-1].data["title"]
    assert stock["stock"] == 300
    assert doses(manager) == []

    await ask(hass)
    await press(hass, phone[-1].data, "8 Einheiten")
    assert doses(manager)[0]["confirmed_by"] == "Anna"
    last = hass.states.get("sensor.insulin_last_taken")
    assert last.attributes["amount"] == 8
    assert last.attributes["count_today"] == 1
    assert last.attributes["total_today"] == 8


async def test_ask_never_fails_silently(hass, entry, manager, phone, insulin):
    with pytest.raises(MedikamenteError, match="kein Handy"):
        await ask(hass, user="ben")
    await ask(hass, user="ben", device="notify.mobile_app_handy")
    with pytest.raises(MedikamenteError, match="nicht gefunden"):
        await ask(hass, device="mobile_app_weg")

    # Übersteht einen Neustart
    await ask(hass)
    question = phone[-1].data
    assert await hass.config_entries.async_reload(entry.entry_id)
    await press(hass, question, "4")
    assert phone[-1].data["title"] == "✅ Erfasst"

    # Plan inzwischen gelöscht
    await ask(hass)
    question = phone[-1].data
    entry.runtime_data.async_delete("anna", "plans", insulin[1])
    await press(hass, question, "4")
    assert "Nicht ausgeführt" in phone[-1].data["title"]


async def test_ask_private_plan(hass, manager, phone, insulin):
    med, plan = insulin
    person = manager.plans[plan]["patient_id"]
    manager.async_delete("anna", "plans", plan)
    add_plan(
        manager,
        person,
        [item(med, schedule="as_needed", times=[])],
        name="Geheim",
        private=True,
        discreet=True,
    )
    with pytest.raises(MedikamenteError, match="nicht gefunden"):
        await ask(hass, user="ben")
    await ask(hass)
    assert "Insulin" not in str(phone[-1].data)
    await press(hass, phone[-1].data, "5")
    assert "Insulin" not in str(phone[-1].data)
    await hass.async_block_till_done()
    assert doses(manager)[0]["amount"] == 5
    # Der öffentliche Sensor verrät die private Einnahme nicht
    last = hass.states.get("sensor.insulin_last_taken")
    assert last.state == "unknown"
    assert last.attributes["count_today"] == 0


async def test_stock_forecast_and_warning(hass, manager, phone, go):
    med = add_med(manager, stock=7, warn_days=2)
    add_plan(manager, add_pet(manager), [item(med)])
    assert manager.days_left(manager.medications[med], None) == 3
    await go("2026-03-02 08:00:00")
    await manager.async_dose_action("anna", doses(manager)[0]["id"], "taken")
    await hass.async_block_till_done(wait_background_tasks=True)
    # Heute ist erledigt; 5 Tabletten reichen für die zwei folgenden Tage.
    await go("2026-03-03 08:00:00")
    await manager.async_dose_action("anna", doses(manager)[0]["id"], "taken")
    await go("2026-03-03 08:01:00")
    low = [r for r in reminders(phone) if "Neige" in r["title"]]
    assert len(low) == 1
    manager.async_adjust_stock("anna", med, delta=50)
    await go("2026-03-03 08:02:00")
    assert cleared(phone)[-1].endswith(f"low_{med}")


async def test_category_groups_across_plans(hass, manager, phone, go):
    tablet = async_mock_service(hass, "notify", "mobile_app_tablet")
    names = ("Ibuprofen", "Metformin", "Zink", "Apoquel")
    a, b, c, d = (add_med(manager, name=n) for n in names)
    anna = add_pet(manager, name="Anna", type="person")
    add_plan(
        manager,
        anna,
        [item(a, category="Zum Essen"), item(c, category="Nüchtern")],
        notify=["mobile_app_handy", "mobile_app_tablet"],
    )
    add_plan(manager, anna, [item(b, category="zum essen")], name="P", private=True)
    add_plan(manager, add_pet(manager), [item(d, category="Zum Essen")], name="Hund")
    await go("2026-03-02 08:00:00")

    sent = {r["title"]: r for r in reminders(phone)}
    # Gleiche Kategorie, aber je Person/Tier eine eigene Nachricht
    assert {t: r["message"] for t, r in sent.items()} == {
        "💊 Anna: Zum Essen um 08:00 Uhr": (
            "2 Tabletten Ibuprofen\n2 Tabletten Metformin"
        ),
        "💊 Anna: Nüchtern um 08:00 Uhr": "2 Tabletten Zink",
        "💊 Bello: Zum Essen um 08:00 Uhr": "2 Tabletten Apoquel",
    }
    assert len({r["data"]["tag"] for r in sent.values()}) == 3
    # Das Tablet ist für den privaten Plan nicht ausgewählt
    assert "Metformin" not in str([r["message"] for r in reminders(tablet)])

    together = sent["💊 Anna: Zum Essen um 08:00 Uhr"]
    action = together["data"]["actions"][0]["action"]
    hass.bus.async_fire("mobile_app_notification_action", {"action": action})
    await hass.async_block_till_done(wait_background_tasks=True)
    status = {d["medication_name"]: d["status"] for d in doses(manager)}
    assert status == {
        "Ibuprofen": "taken",
        "Metformin": "taken",
        "Zink": "pending",
        "Apoquel": "pending",
    }
    assert cleared(phone) == cleared(tablet) == [together["data"]["tag"]]


async def test_snoozed_dose_stays_out_of_group(hass, manager, phone, go):
    a, b = (add_med(manager, name=n) for n in ("A", "B"))
    add_plan(manager, add_pet(manager), [item(a), item(b)])
    await go("2026-03-02 08:00:00")
    first = next(d for d in doses(manager) if d["medication_name"] == "A")
    await manager.async_dose_action("anna", first["id"], "snooze", 60)
    await go("2026-03-02 08:15:00")
    assert reminders(phone)[-1]["message"] == "2 Tabletten B"
    await go("2026-03-02 09:00:00")
    assert "2 Tabletten A" in reminders(phone)[-1]["message"]


def chain(manager, **kw):
    """L-Thyroxin um 8 Uhr, Eisen eine Stunde danach."""
    thyroxin = add_med(manager, name="L-Thyroxin")
    iron = add_med(manager, name="Eisen")
    plan = add_plan(
        manager,
        add_pet(manager),
        [
            item(thyroxin, id="neu-1"),
            item(iron, id="neu-2", schedule="after", after_item="neu-1", amount=1),
        ],
        **kw,
    )
    return plan, iron


def by_name(manager, name):
    return next(d for d in doses(manager) if d["medication_name"] == name)


async def test_dependent_dose_follows_confirmation(hass, manager, phone, go):
    plan, iron = chain(manager)
    assert manager.days_left(manager.medications[iron], None) == 10
    assert by_name(manager, "Eisen")["time"] == "09:00"
    await go("2026-03-02 08:00:00")
    await go("2026-03-02 09:10:00")
    # Solange L-Thyroxin offen ist, wird an Eisen nicht erinnert
    assert not any("Eisen" in r["message"] for r in reminders(phone))
    assert by_name(manager, "Eisen")["status"] == "upcoming"

    first = by_name(manager, "L-Thyroxin")["id"]
    await manager.async_dose_action("anna", first, "taken")
    await go("2026-03-02 10:09:00")
    assert by_name(manager, "Eisen")["status"] == "upcoming"
    await go("2026-03-02 10:10:00")
    assert reminders(phone)[-1]["message"] == "1 Tablette Eisen"

    # Rückgängig: die Folgeeinnahme wartet wieder
    await manager.async_dose_action("anna", first, "reset")
    assert by_name(manager, "Eisen")["status"] == "upcoming"
    await manager.async_dose_action("anna", first, "taken")
    second = by_name(manager, "Eisen")
    assert second["time"] == "11:10"
    await manager.async_dose_action("anna", second["id"], "taken")
    assert manager.medications[iron]["stock"] == 9
    await manager.async_dose_action("anna", second["id"], "reset")
    assert by_name(manager, "Eisen")["time"] == "11:10"
    assert manager.medications[iron]["stock"] == 10

    # Geänderter Abstand gilt sofort
    items = [dict(i) for i in manager.plans[plan]["items"]]
    for i in items:
        i["times"] = [{"time": t["time"], "amount": t["amount"]} for t in i["times"]]
    items[1]["after_minutes"] = 120
    add_plan(manager, manager.plans[plan]["patient_id"], items, id=plan)
    assert by_name(manager, "Eisen")["time"] == "12:10"


async def test_dependent_dose_after_skip_and_miss(hass, manager, go):
    chain(manager, missed_after=2)
    await go("2026-03-02 08:00:00")
    await manager.async_dose_action(
        "anna", by_name(manager, "L-Thyroxin")["id"], "skipped"
    )
    await go("2026-03-02 09:00:00")
    assert by_name(manager, "Eisen")["status"] == "pending"
    await go("2026-03-03 08:00:00")
    await go("2026-03-03 10:00:00")
    today = [d for d in doses(manager) if d["date"] == "2026-03-03"]
    assert [d["status"] for d in today] == ["missed", "missed"]


async def test_dependent_dose_every_x_days(hass, manager, go):
    """Cardisure zweimal täglich, Novalgin alle 3 Tage nur nach der Morgengabe."""
    a = add_med(manager, name="Cardisure", stock=None)
    b = add_med(manager, name="Novalgin", stock=2)
    times = [{"time": "08:00", "amount": 1}, {"time": "18:00", "amount": 1}]
    after = {"schedule": "after", "after_item": "a", "after_every_days": 3, "amount": 1}
    pet = add_pet(manager)
    items = [item(a, id="a", times=times), item(b, after_time="08:00", **after)]
    add_plan(manager, pet, items)
    # Fällig am 2., 5. und 8.; zwei Tabletten reichen bis einschließlich 7.
    assert manager.days_left(manager.medications[b], None) == 6

    given = []
    for day in range(2, 9):
        for hour in ("08", "18"):
            await go(f"2026-03-0{day} {hour}:00:00")
            for dose in doses(manager):
                if dose["status"] == "pending":
                    await manager.async_dose_action("anna", dose["id"], "taken")
            await go(f"2026-03-0{day} {hour}:59:00")
            assert not [d for d in doses(manager) if d["status"] == "pending"]
            await go(f"2026-03-0{day} {int(hour) + 1:02}:00:00")
            for dose in doses(manager):
                if dose["status"] == "pending":
                    assert dose["medication_name"] == "Novalgin"
                    given.append((day, dose["time"]))
                    await manager.async_dose_action("anna", dose["id"], "taken")
    assert given == [(2, "09:00"), (5, "09:00"), (8, "09:00")]

    items[1]["after_time"] = "12:00"
    with pytest.raises(MedikamenteError, match="keine Einnahme um 12:00"):
        add_plan(manager, pet, items)


async def test_dependency_must_be_valid(hass, manager):
    med = add_med(manager)
    pet = add_pet(manager)
    with pytest.raises(MedikamenteError, match="auswählen"):
        add_plan(manager, pet, [item(med, schedule="after", after_item="x")])
    loop = [
        item(med, id="a", schedule="after", after_item="b"),
        item(med, id="b", schedule="after", after_item="a"),
    ]
    with pytest.raises(MedikamenteError, match="gegenseitig"):
        add_plan(manager, pet, loop)


async def test_medication_assigned_to_patient(hass, manager):
    bello, mia = add_pet(manager), add_pet(manager, name="Mia")
    secret = add_pet(manager, name="Geheim", private=True)
    med = add_med(manager, patient_id=bello)
    add_plan(manager, bello, [item(med)])
    with pytest.raises(MedikamenteError, match="Bello zugeordnet"):
        add_plan(manager, mia, [item(med)])
    with pytest.raises(MedikamenteError, match="jemand anderen"):
        add_med(manager, id=med, patient_id=mia)
    with pytest.raises(MedikamenteError, match="ist privat"):
        add_med(manager, patient_id=secret)
    other = add_med(manager, patient_id=mia)
    with pytest.raises(MedikamenteError, match="Medikamente zugeordnet"):
        manager.async_delete("anna", "patients", mia)
    with pytest.raises(MedikamenteError, match="nicht privat sein"):
        add_pet(manager, id=mia, name="Mia", private=True)
    meds = {m["id"]: m for m in manager.snapshot("ben")["medications"]}
    assert meds[other]["patient_name"] == "Mia"


async def test_upgrade_from_first_version(hass, entry, manager, phone, go):
    add_plan(manager, add_pet(manager), [item(add_med(manager))])
    await go("2026-03-02 08:00:00")
    data = json.loads(json.dumps(manager._data()))
    del data["sent"]
    for med in data["medications"].values():
        del med["patient_id"], med["patient_name"]
    for plan in data["plans"].values():
        for i in plan["items"]:
            del i["category"], i["after_item"], i["after_minutes"]
            del i["after_time"], i["after_every_days"]
    for dose in data["doses"].values():
        for key in ("category", "after_dose", "after_base", "snoozed"):
            del dose[key]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await Store(hass, 1, "medikamente").async_save(data)
    phone.clear()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    # Alte Nachricht (mit ungültigen Knöpfen) ersetzt
    plan = next(iter(data["plans"]))
    assert cleared(phone) == [f"medikamente_{plan}_202603020800"]
    assert len(reminders(phone)) == 1


async def test_private_is_invisible_to_others(hass, manager, phone, go, caplog):
    events = async_capture_events(hass, "medikamente_dose")
    med = add_med(manager, name="Geheimol", private=True, warn_days=300)
    pet = add_pet(manager, private=True, name="Geheimtier")
    plan = add_plan(
        manager, pet, [item(med)], private=True, notify=[], name="Geheimplan"
    )
    before = manager.snapshot("ben")
    await go("2026-03-02 08:00:00")
    assert len(doses(manager, "anna")) == 1

    assert manager.snapshot("ben") == before
    assert before["plans"] == before["medications"] == before["patients"] == []
    assert manager.history("ben", 14) == []
    dose = doses(manager, "anna")[0]["id"]
    for user in ("ben", None):
        with pytest.raises(MedikamenteError):
            await manager.async_dose_action(user, dose, "taken")
        with pytest.raises(MedikamenteError):
            await manager.async_confirm_open(user, plan, "taken")
        with pytest.raises(MedikamenteError):
            manager.async_adjust_stock(user, med, delta=1)
    for kind, oid in (("plans", plan), ("medications", med), ("patients", pet)):
        with pytest.raises(MedikamenteError):
            manager.async_delete("ben", kind, oid)

    # Nichts davon in Entitäten, Geräten, Ereignissen, Benachrichtigungen, Log
    assert not events
    assert not er.async_entries_for_config_entry(
        er.async_get(hass), manager.entry.entry_id
    )
    assert not dr.async_entries_for_config_entry(
        dr.async_get(hass), manager.entry.entry_id
    )
    assert not hass.data.get("persistent_notification")
    assert "geheim" not in caplog.text.lower()

    await manager.async_dose_action("anna", dose, "taken")
    assert not events


async def test_shared_plan_must_not_use_private_objects(hass, manager):
    secret = add_med(manager, private=True)
    shared = add_med(manager, name="Aspirin")
    pet = add_pet(manager)
    with pytest.raises(MedikamenteError, match="privat"):
        add_plan(manager, pet, [item(secret)])
    with pytest.raises(MedikamenteError, match="nicht gefunden"):
        add_plan(manager, pet, [item(secret)], user="ben", private=True)
    add_plan(manager, pet, [item(shared)])
    with pytest.raises(MedikamenteError, match="nicht privat sein"):
        add_med(manager, id=shared, name="Aspirin", private=True)
    with pytest.raises(MedikamenteError, match="Ersteller"):
        add_med(manager, user="ben", id=shared, name="Aspirin", private=True)


async def test_forecast_does_not_reveal_private_plans(hass, manager):
    med = add_med(manager, stock=10)
    pet = add_pet(manager)
    add_plan(manager, pet, [item(med)], private=True)
    assert manager.snapshot("anna")["medications"][0]["days_left"] == 5
    assert manager.snapshot("ben")["medications"][0]["days_left"] is None


async def test_making_plan_private_removes_traces(hass, manager, go):
    med = add_med(manager)
    pet = add_pet(manager)
    plan = add_plan(manager, pet, [item(med)], notify=[])
    await go("2026-03-02 08:00:00")
    await hass.async_block_till_done()
    assert has_device(hass, manager, plan)
    assert len(hass.data["persistent_notification"]) == 1
    assert hass.states.get("binary_sensor.morgens_dose_open").state == "on"

    it = manager.plans[plan]["items"][0]["id"]
    add_plan(manager, pet, [item(med, id=it)], id=plan, notify=[], private=True)
    await go("2026-03-02 08:01:00")
    assert not has_device(hass, manager, plan)
    assert has_device(hass, manager, med)
    assert hass.states.get("binary_sensor.morgens_dose_open") is None
    assert not hass.data["persistent_notification"]

    # Wieder freigegeben: Entitäten kommen zurück
    add_plan(manager, pet, [item(med, id=it)], id=plan, notify=[])
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.morgens_dose_open").state == "on"


async def test_entities_and_services(hass, manager, go):
    med = add_med(manager)
    add_plan(manager, add_pet(manager), [item(med)])
    await go("2026-03-02 08:00:00")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ibuprofen_stock").state == "10"
    next_due = datetime.fromisoformat(hass.states.get("sensor.morgens_next_dose").state)
    assert dt_util.as_local(next_due).isoformat() == "2026-03-03T08:00:00+01:00"
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.morgens_confirm_dose"},
        blocking=True,
        context=Context(user_id="anna"),
    )
    await hass.async_block_till_done()
    assert doses(manager)[0]["confirmed_by"] == "Anna"
    assert hass.states.get("sensor.ibuprofen_stock").state == "8"
    await hass.services.async_call(
        "medikamente",
        "adjust_stock",
        {"medication": "ibuprofen", "change": 5},
        blocking=True,
    )
    assert manager.medications[med]["stock"] == 13

    await go("2026-03-03 08:00:00")
    await hass.services.async_call(
        "medikamente",
        "confirm",
        {"plan": "Morgens", "action": "skipped"},
        blocking=True,
    )
    assert doses(manager)[-1]["status"] == "skipped"
    assert manager.medications[med]["stock"] == 13


async def test_ha_person(hass, manager):
    hass.states.async_set(
        "person.anna", "home", {"id": "p1", "user_id": "anna", "friendly_name": "Anna"}
    )
    plan = add_plan(manager, "person:p1", [item(add_med(manager))])
    assert manager.snapshot("anna")["plans"][0]["patient_name"] == "Anna"
    assert manager.snapshot("anna")["persons"][0]["me"]
    assert not manager.snapshot("ben")["persons"][0]["me"]
    hass.states.async_remove("person.anna")
    assert manager.patient_name(manager.plans[plan]) == "Anna"


async def test_user_removed(hass, manager):
    med = add_med(manager, private=True)
    add_plan(manager, add_pet(manager), [item(med)], private=True)
    hass.bus.async_fire("user_removed", {"user_id": "anna"})
    await hass.async_block_till_done()
    assert not manager.plans
    assert not manager.medications
    assert len(manager.patients) == 1


async def test_reload_keeps_data(hass, entry, manager, go):
    add_plan(manager, add_pet(manager), [item(add_med(manager))])
    await go("2026-03-02 08:00:00")
    before = manager._data()
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data is not manager
    assert entry.runtime_data._data() == before


async def test_websocket(hass, entry, hass_ws_client, caplog):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "medikamente/subscribe"})
    assert (await client.receive_json())["success"]
    assert (await client.receive_json())["event"]["plans"] == []
    await client.send_json_auto_id(
        {
            "type": "medikamente/medication/save",
            "data": {"name": "Aspirin", "private": True},
        }
    )
    messages = [await client.receive_json(), await client.receive_json()]
    event = next(m for m in messages if m["type"] == "event")["event"]
    assert event["medications"][0]["mine"]
    assert "owner_id" not in event["medications"][0]
    med = next(m for m in messages if m["type"] == "result")["result"]
    await client.send_json_auto_id(
        {
            "type": "medikamente/plan/save",
            "data": {
                "name": "Geheimplan",
                "patient_id": "person:x",
                "items": [item(med, times=[])],
            },
        }
    )
    error = (await client.receive_json())["error"]
    assert error["message"] == "Mindestens eine Uhrzeit ist nötig"
    # Auf DEBUG protokolliert Home Assistant ohnehin jede Nachricht.
    assert not [
        r
        for r in caplog.records
        if r.levelno > logging.DEBUG and "Geheimplan" in r.getMessage()
    ]
    await client.send_json_auto_id(
        {"type": "medikamente/medication/save", "data": {"name": "", "stock": -1}}
    )
    assert "Ungültige Eingabe" in (await client.receive_json())["error"]["message"]
