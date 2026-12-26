"""Cálculo de huecos disponibles.

Función pura: recibe horarios, bloqueos y citas ya consultados y devuelve
los huecos reales en UTC. No toca la base de datos.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.time import business_tz, to_utc


@dataclass(frozen=True, slots=True)
class Slot:
    """Un hueco disponible para un barbero concreto."""

    staff_id: int
    starts_at: datetime  # UTC aware
    ends_at: datetime  # UTC aware


def overlaps(
    a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime
) -> bool:
    """Intervalos semiabiertos: [inicio, fin). Se tocar no es solaparse."""
    return a_start < b_end and a_end > b_start


def merge_ranges(ranges: Sequence[tuple[time, time]]) -> list[tuple[time, time]]:
    """Une tramos solapados o pegados de un mismo día (turnos partidos)."""
    ordered = sorted(ranges, key=lambda r: (r[0], r[1]))
    merged: list[tuple[time, time]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def compute_slots(
    *,
    staff_ids: Sequence[int],
    hours: Mapping[
        int, Sequence[tuple[int, time, time]]
    ],  # staff -> (día, inicio, fin)
    time_offs: Mapping[int, Sequence[tuple[datetime, datetime]]],
    appointments: Mapping[int, Sequence[tuple[datetime, datetime]]],
    date_from: date,
    date_to: date,
    duration_minutes: int,
    slot_minutes: int,
    now: datetime,
    tz: ZoneInfo | None = None,
) -> list[Slot]:
    """Devuelve los huecos (en UTC) entre `date_from` y `date_to` inclusive.

    Reglas:
    - El servicio debe caber completo dentro del horario de trabajo.
    - Hueco por paso de `slot_minutes` en hora local.
    - Se excluye lo que se solape con citas, bloqueos o que ya haya pasado.
    """
    tz = tz or business_tz()
    duration = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=slot_minutes)

    slots: list[Slot] = []
    total_days = (date_to - date_from).days + 1
    for day_offset in range(total_days):
        current_day = date_from + timedelta(days=day_offset)
        weekday = current_day.weekday()

        for staff_id in staff_ids:
            day_ranges = merge_ranges(
                [
                    (start, end)
                    for (d, start, end) in hours.get(staff_id, ())
                    if d == weekday
                ]
            )
            if not day_ranges:
                continue

            busy = list(time_offs.get(staff_id, ())) + list(
                appointments.get(staff_id, ())
            )

            for range_start, range_end in day_ranges:
                cursor = datetime.combine(current_day, range_start)
                range_end_dt = datetime.combine(current_day, range_end)
                while cursor + duration <= range_end_dt:
                    starts_at = to_utc(cursor)
                    ends_at = starts_at + duration
                    if starts_at >= now and not any(
                        overlaps(starts_at, ends_at, busy_start, busy_end)
                        for busy_start, busy_end in busy
                    ):
                        slots.append(
                            Slot(
                                staff_id=staff_id, starts_at=starts_at, ends_at=ends_at
                            )
                        )
                    cursor += step

    slots.sort(key=lambda slot: (slot.starts_at, slot.staff_id))
    return slots


def group_by_start(slots: Sequence[Slot]) -> dict[datetime, list[int]]:
    """Agrupa los huecos por inicio: qué barberos están libres a esa hora."""
    grouped: dict[datetime, list[int]] = {}
    for slot in slots:
        grouped.setdefault(slot.starts_at, []).append(slot.staff_id)
    for staff_ids in grouped.values():
        staff_ids.sort()
    return grouped
