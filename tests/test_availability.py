"""Pruebas del cálculo puro de huecos."""

from datetime import UTC, date, datetime, time, timedelta

from app.booking.availability import (
    compute_slots,
    group_by_start,
    merge_ranges,
    overlaps,
)
from app.core.time import to_local, to_utc

# Jueves futuro para que los huecos nunca sean "del pasado".
DAY = date(2027, 6, 3)
WEEKDAY = DAY.weekday()
NEARLY_FUTURE = datetime(2027, 1, 1, tzinfo=UTC)


def _slots(**overrides):
    params = {
        "staff_ids": [1],
        "hours": {1: [(WEEKDAY, time(9, 0), time(17, 0))]},
        "time_offs": {},
        "appointments": {},
        "date_from": DAY,
        "date_to": DAY,
        "duration_minutes": 30,
        "slot_minutes": 30,
        "now": NEARLY_FUTURE,
    }
    params.update(overrides)
    return compute_slots(**params)


def test_slots_fit_working_hours():
    slots = _slots()
    assert len(slots) == 16  # 9:00 a 16:30 cada 30 min
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert local_starts[0] == datetime(2027, 6, 3, 9, 0)
    assert local_starts[-1] == datetime(2027, 6, 3, 16, 30)
    assert all(slot.ends_at - slot.starts_at == timedelta(minutes=30) for slot in slots)


def test_longer_service_reduces_last_slot():
    slots = _slots(duration_minutes=45)
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert local_starts[-1] == datetime(2027, 6, 3, 16, 0)
    assert len(slots) == 15


def test_closed_day_has_no_slots():
    closed_day_weekday = (WEEKDAY + 1) % 7
    slots = _slots(hours={1: [(closed_day_weekday, time(9, 0), time(17, 0))]})
    assert slots == []


def test_past_slots_are_excluded():
    # "Ahora" = mediodia local de ese dia (junio = UTC+2).
    now = datetime(2027, 6, 3, 10, 0, tzinfo=UTC)  # 12:00 local
    slots = _slots(now=now)
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert local_starts[0] == datetime(2027, 6, 3, 12, 0)
    assert len(slots) == 10  # 12:00 a 16:30


def test_appointment_blocks_its_slot_only():
    busy_start = to_utc(datetime(2027, 6, 3, 10, 0))
    slots = _slots(appointments={1: [(busy_start, busy_start + timedelta(minutes=30))]})
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert datetime(2027, 6, 3, 10, 0) not in local_starts
    assert datetime(2027, 6, 3, 10, 30) in local_starts  # el siguiente sigue libre
    assert len(slots) == 15


def test_time_off_blocks_the_whole_day():
    day_start = to_utc(datetime(2027, 6, 3, 0, 0))
    day_end = to_utc(datetime(2027, 6, 4, 0, 0))
    assert _slots(time_offs={1: [(day_start, day_end)]}) == []


def test_partial_time_off_blocks_only_its_range():
    off_start = to_utc(datetime(2027, 6, 3, 10, 0))
    off_end = to_utc(datetime(2027, 6, 3, 12, 0))
    slots = _slots(time_offs={1: [(off_start, off_end)]})
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert datetime(2027, 6, 3, 10, 0) not in local_starts
    assert datetime(2027, 6, 3, 11, 30) not in local_starts
    assert datetime(2027, 6, 3, 12, 0) in local_starts
    assert len(slots) == 12  # 16 - 4 bloqueados


def test_split_shifts_are_merged_without_gaps_or_duplicates():
    hours = {
        1: [
            (WEEKDAY, time(9, 0), time(14, 0)),  # manana
            (WEEKDAY, time(13, 0), time(17, 0)),  # tarde (solapa 13-14)
        ]
    }
    slots = _slots(hours=hours)
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert local_starts == sorted(set(local_starts))  # sin duplicados y ordenados
    assert local_starts[0] == datetime(2027, 6, 3, 9, 0)
    assert local_starts[-1] == datetime(2027, 6, 3, 16, 30)
    assert len(local_starts) == 16  # 9:00-17:00 continuo


def test_every_staff_gets_its_own_slots():
    slots = _slots(
        staff_ids=[1, 2],
        hours={
            1: [(WEEKDAY, time(9, 0), time(17, 0))],
            2: [(WEEKDAY, time(9, 0), time(17, 0))],
        },
    )
    grouped = group_by_start(slots)
    assert all(staff_ids == [1, 2] for staff_ids in grouped.values())
    assert len(grouped) == 16


def test_staff_without_hours_gets_no_slots():
    slots = _slots(staff_ids=[1, 2], hours={1: [(WEEKDAY, time(9, 0), time(17, 0))]})
    assert {slot.staff_id for slot in slots} == {1}


def test_overlaps_semantics():
    morning = (datetime(2027, 6, 3, 8, 0), datetime(2027, 6, 3, 8, 30))
    next_slot = (datetime(2027, 6, 3, 8, 30), datetime(2027, 6, 3, 9, 0))
    inside = (datetime(2027, 6, 3, 8, 10), datetime(2027, 6, 3, 8, 20))
    assert not overlaps(*morning, *next_slot)  # tocarse no es solaparse
    assert overlaps(*morning, *inside)
    assert overlaps(*morning, *morning)
    assert not overlaps(
        *morning, *(datetime(2027, 6, 3, 9, 0), datetime(2027, 6, 3, 9, 30))
    )


def test_merge_ranges():
    assert merge_ranges([(time(9, 0), time(14, 0)), (time(13, 0), time(17, 0))]) == [
        (time(9, 0), time(17, 0))
    ]
    assert merge_ranges([(time(9, 0), time(12, 0)), (time(14, 0), time(17, 0))]) == [
        (time(9, 0), time(12, 0)),
        (time(14, 0), time(17, 0)),
    ]
    assert merge_ranges([(time(9, 0), time(12, 0)), (time(12, 0), time(17, 0))]) == [
        (time(9, 0), time(17, 0))
    ]
