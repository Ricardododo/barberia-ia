"""Pruebas de zona horaria: guardamos en UTC, mostramos en Europe/Madrid.

Se comprueban los cambios de hora de España:
- Salto de primavera: 2026-03-29 y 2027-03-28 (Domingo)
- Salto de otoño: 2026-10-25 y 2027-10-31 (Domingo)
"""

from datetime import UTC, date, datetime, time, timedelta

from app.booking.availability import compute_slots
from app.core.time import to_local, to_utc


def test_summer_offset_is_utc_plus_2():
    assert to_utc(datetime(2026, 6, 15, 9, 0)) == datetime(
        2026, 6, 15, 7, 0, tzinfo=UTC
    )


def test_winter_offset_is_utc_plus_1():
    assert to_utc(datetime(2026, 1, 15, 9, 0)) == datetime(
        2026, 1, 15, 8, 0, tzinfo=UTC
    )


def test_round_trip_local_utc():
    local = datetime(2026, 7, 1, 10, 30)
    assert to_local(to_utc(local)) == local


def test_spring_forward_nonexistent_time():
    # 2026-03-29 02:30 no existe (03:00 -> 04:00): se usa la offset previa.
    assert to_utc(datetime(2026, 3, 29, 2, 30)) == datetime(
        2026, 3, 29, 1, 30, tzinfo=UTC
    )


def test_fall_back_ambiguous_time_uses_first_occurrence():
    # 2026-10-25 02:30 ocurre dos veces: se usa la primera (UTC+2, verano).
    assert to_utc(datetime(2026, 10, 25, 2, 30)) == datetime(
        2026, 10, 25, 0, 30, tzinfo=UTC
    )


def _monday_slots(day: date):
    return compute_slots(
        staff_ids=[1],
        hours={1: [(day.weekday(), time(9, 0), time(17, 0))]},
        time_offs={},
        appointments={},
        date_from=day,
        date_to=day,
        duration_minutes=30,
        slot_minutes=30,
        now=datetime(2027, 1, 1, tzinfo=UTC),
    )


def test_slots_after_spring_change_use_summer_offset():
    monday = date(2027, 3, 29)  # lunes tras el salto (domingo 2027-03-28)
    slots = _monday_slots(monday)
    assert len(slots) == 16
    assert slots[0].starts_at == datetime(2027, 3, 29, 7, 0, tzinfo=UTC)  # 09:00 CEST
    assert slots[-1].starts_at == datetime(
        2027, 3, 29, 14, 30, tzinfo=UTC
    )  # 16:30 CEST


def test_slots_after_autumn_change_use_winter_offset():
    monday = date(2027, 11, 1)  # lunes tras el salto (domingo 2027-10-31)
    slots = _monday_slots(monday)
    assert len(slots) == 16
    assert slots[0].starts_at == datetime(2027, 11, 1, 8, 0, tzinfo=UTC)  # 09:00 CET
    assert slots[-1].starts_at == datetime(2027, 11, 1, 15, 30, tzinfo=UTC)  # 16:30 CET


def test_slot_duration_is_real_time_across_dst():
    # Aunque la hora local "salte", una cita dura 30 minutos reales.
    for day in (date(2027, 3, 29), date(2027, 11, 1)):
        slots = _monday_slots(day)
        assert all(
            slot.ends_at - slot.starts_at == timedelta(minutes=30) for slot in slots
        )
