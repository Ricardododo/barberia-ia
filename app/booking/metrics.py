"""Métricas del negocio (fase 8) para el panel del Dueño.

Solo lectura: cuenta citas por estado y canal, ingresos realizados (citas
completadas) y pendientes (reservadas), ranking de servicios y barberos,
próximas citas y ocupación de los próximos días. Las horas se calculan en
hora local de la barbería y se guardan en UTC como el resto del sistema.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.booking.availability import merge_ranges
from app.booking.models import Appointment
from app.catalog.models import Staff, TimeOff, WorkingHours
from app.core.time import business_tz, to_local, to_utc

STATUSES = ("booked", "cancelled", "completed", "no_show")
CHANNELS = ("web", "chat", "whatsapp", "voice", "phone")
STATUS_LABELS = {
    "booked": "Reservadas",
    "cancelled": "Canceladas",
    "completed": "Completadas",
    "no_show": "No presentadas",
}
CHANNEL_LABELS = {
    "web": "Web",
    "chat": "Chat con IA",
    "whatsapp": "WhatsApp",
    "voice": "Voz (navegador)",
    "phone": "Teléfono",
}


def get_metrics(
    session: Session,
    *,
    now: datetime | None = None,
    occupancy_days: int = 7,
) -> dict:
    """Resumen completo para el panel de métricas del Dueño."""
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("`now` debe incluir zona horaria")

    appointments = list(
        session.scalars(
            select(Appointment).options(
                selectinload(Appointment.service),
                selectinload(Appointment.staff),
                selectinload(Appointment.customer),
            )
        )
    )
    staff_rows = list(session.scalars(select(Staff).order_by(Staff.name)))

    counts = {status: 0 for status in STATUSES}
    by_channel = {channel: 0 for channel in CHANNELS}
    revenue_completed_cents = 0
    revenue_pending_cents = 0
    service_stats: dict[int, dict] = {}
    staff_stats: dict[int, dict] = {}
    for person in staff_rows:
        staff_stats[person.id] = _empty_staff_stats(person.id, person.name)

    for appointment in appointments:
        price = appointment.service.price_cents
        counts[appointment.status] = counts.get(appointment.status, 0) + 1
        by_channel[appointment.channel] = by_channel.get(appointment.channel, 0) + 1

        service = service_stats.setdefault(
            appointment.service_id,
            {
                "service_id": appointment.service_id,
                "name": appointment.service.name,
                "active": 0,
                "booked": 0,
                "completed": 0,
                "cancelled": 0,
                "no_show": 0,
                "revenue_completed_cents": 0,
                "revenue_pending_cents": 0,
            },
        )
        person = staff_stats.setdefault(
            appointment.staff_id,
            _empty_staff_stats(appointment.staff_id, appointment.staff.name),
        )

        if appointment.status == "completed":
            revenue_completed_cents += price
            service["completed"] += 1
            service["revenue_completed_cents"] += price
            person["completed"] += 1
            person["revenue_completed_cents"] += price
        elif appointment.status == "booked":
            revenue_pending_cents += price
            service["booked"] += 1
            service["revenue_pending_cents"] += price
            person["booked"] += 1
            person["revenue_pending_cents"] += price
        elif appointment.status == "cancelled":
            service["cancelled"] += 1
            person["cancelled"] += 1
        elif appointment.status == "no_show":
            service["no_show"] += 1
            person["no_show"] += 1

        if appointment.status != "cancelled":
            service["active"] += 1
            person["active"] += 1

    services_ranked = sorted(
        service_stats.values(), key=lambda row: (-row["active"], row["name"])
    )
    staff_ranked = sorted(staff_stats.values(), key=lambda row: row["name"])

    upcoming = sorted(
        (
            appointment
            for appointment in appointments
            if appointment.status == "booked" and appointment.starts_at >= now
        ),
        key=lambda appointment: appointment.starts_at,
    )[:8]

    active_staff_ids = [person.id for person in staff_rows if person.is_active]
    occupancy = _occupancy(
        session,
        now=now,
        days=occupancy_days,
        staff_ids=active_staff_ids,
    )

    return {
        "generated_at": now,
        "total": len(appointments),
        "counts": counts,
        "status_labels": STATUS_LABELS,
        "channel_labels": CHANNEL_LABELS,
        "by_channel": [
            {
                "channel": channel,
                "label": CHANNEL_LABELS.get(channel, channel),
                "count": by_channel.get(channel, 0),
            }
            for channel in CHANNELS
        ],
        "revenue_completed_cents": revenue_completed_cents,
        "revenue_pending_cents": revenue_pending_cents,
        "services": services_ranked,
        "staff": staff_ranked,
        "upcoming": upcoming,
        "occupancy": occupancy,
    }


def _empty_staff_stats(staff_id: int, name: str) -> dict:
    return {
        "staff_id": staff_id,
        "name": name,
        "active": 0,
        "booked": 0,
        "completed": 0,
        "cancelled": 0,
        "no_show": 0,
        "revenue_completed_cents": 0,
        "revenue_pending_cents": 0,
    }


def _minutes(start: datetime, end: datetime) -> int:
    return max(0, int((end - start).total_seconds() // 60))


def _occupancy(
    session: Session,
    *,
    now: datetime,
    days: int,
    staff_ids: list[int],
) -> dict:
    """Ocupación de los próximos `days` días: minutos reservados / disponibles.

    Capacidad = horario semanal de los barberos activos menos bloqueos
    (`time_off`), calculado día a día en hora local. Reservado = citas no
    canceladas que caen en la ventana.
    """
    tz = business_tz()
    today = to_local(now).date()
    window_start = to_utc(datetime.combine(today, time.min))
    window_end = to_utc(datetime.combine(today + timedelta(days=days), time.min))

    capacity = 0
    if staff_ids and days > 0:
        hours = list(
            session.scalars(
                select(WorkingHours).where(WorkingHours.staff_id.in_(staff_ids))
            )
        )
        by_staff_day: dict[int, dict[int, list[tuple[time, time]]]] = {}
        for row in hours:
            by_staff_day.setdefault(row.staff_id, {}).setdefault(
                row.day_of_week, []
            ).append((row.start_time, row.end_time))

        time_offs = list(
            session.scalars(
                select(TimeOff).where(
                    TimeOff.staff_id.in_(staff_ids),
                    TimeOff.starts_at < window_end,
                    TimeOff.ends_at > window_start,
                )
            )
        )
        offs_by_staff: dict[int, list[tuple[datetime, datetime]]] = {}
        for row in time_offs:
            offs_by_staff.setdefault(row.staff_id, []).append(
                (row.starts_at, row.ends_at)
            )

        for offset in range(days):
            day: date = today + timedelta(days=offset)
            for staff_id in staff_ids:
                ranges = merge_ranges(
                    by_staff_day.get(staff_id, {}).get(day.weekday(), [])
                )
                staff_offs = offs_by_staff.get(staff_id, [])
                for start_time, end_time in ranges:
                    range_start = to_utc(datetime.combine(day, start_time))
                    range_end = to_utc(datetime.combine(day, end_time))
                    capacity += _available_minutes(range_start, range_end, staff_offs)

    booked = 0
    if staff_ids and days > 0:
        busy = session.scalars(
            select(Appointment).where(
                Appointment.staff_id.in_(staff_ids),
                Appointment.status != "cancelled",
                Appointment.starts_at < window_end,
                Appointment.ends_at > window_start,
            )
        )
        for appointment in busy:
            start = max(appointment.starts_at, window_start)
            end = min(appointment.ends_at, window_end)
            booked += _minutes(start, end)

    percent = round(min(booked / capacity * 100, 100.0), 1) if capacity > 0 else 0.0
    return {
        "days": days,
        "capacity_minutes": capacity,
        "booked_minutes": booked,
        "percent": percent,
        "timezone": getattr(tz, "key", str(tz)),
    }


def _available_minutes(
    start: datetime,
    end: datetime,
    offs: list[tuple[datetime, datetime]],
) -> int:
    """Minutos del tramo [start, end) que no caen dentro de ningún bloqueo."""
    cuts: list[tuple[datetime, datetime]] = []
    for off_start, off_end in offs:
        clipped_start = max(start, off_start)
        clipped_end = min(end, off_end)
        if clipped_end > clipped_start:
            cuts.append((clipped_start, clipped_end))
    cuts.sort()
    merged: list[tuple[datetime, datetime]] = []
    for cut_start, cut_end in cuts:
        if merged and cut_start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], cut_end))
        else:
            merged.append((cut_start, cut_end))
    blocked = sum(_minutes(cut_start, cut_end) for cut_start, cut_end in merged)
    return max(0, _minutes(start, end) - blocked)
