"""Consultas de base de datos para reservas y disponibilidad."""

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.booking.models import Appointment, Customer, ShopSettings
from app.catalog.models import Service, Staff, TimeOff, WorkingHours, staff_services
from app.core.config import get_settings
from app.core.time import to_utc


def list_services(session: Session, *, only_active: bool = True) -> list[Service]:
    query = select(Service).order_by(Service.name)
    if only_active:
        query = query.where(Service.is_active.is_(True))
    return list(session.scalars(query))


def get_service(session: Session, service_id: int) -> Service | None:
    return session.get(Service, service_id)


def staff_ids_for_service(
    session: Session,
    service_id: int,
    *,
    staff_id: int | None = None,
    only_active: bool = True,
) -> list[int]:
    """Barberos que hacen un servicio (opcionalmente uno concreto)."""
    query = select(staff_services.c.staff_id).where(
        staff_services.c.service_id == service_id
    )
    if staff_id is not None:
        query = query.where(staff_services.c.staff_id == staff_id)
    ids = list(session.scalars(query))
    if only_active and ids:
        active = set(
            session.scalars(
                select(Staff.id).where(Staff.id.in_(ids), Staff.is_active.is_(True))
            )
        )
        ids = [i for i in ids if i in active]
    return ids


def get_hours(
    session: Session, staff_ids: Sequence[int]
) -> dict[int, list[tuple[int, time, time]]]:
    if not staff_ids:
        return {}
    rows = session.scalars(
        select(WorkingHours).where(WorkingHours.staff_id.in_(staff_ids))
    )
    hours: dict[int, list[tuple[int, time, time]]] = {}
    for row in rows:
        hours.setdefault(row.staff_id, []).append(
            (row.day_of_week, row.start_time, row.end_time)
        )
    return hours


def _range_bounds(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """Límites UTC de [date_from 00:00, date_to+1 00:00) en hora local."""
    range_start = to_utc(datetime.combine(date_from, time.min))
    range_end = to_utc(datetime.combine(date_to + timedelta(days=1), time.min))
    return range_start, range_end


def get_time_offs(
    session: Session, staff_ids: Sequence[int], date_from: date, date_to: date
) -> dict[int, list[tuple[datetime, datetime]]]:
    if not staff_ids:
        return {}
    range_start, range_end = _range_bounds(date_from, date_to)
    rows = session.scalars(
        select(TimeOff).where(
            TimeOff.staff_id.in_(staff_ids),
            TimeOff.starts_at < range_end,
            TimeOff.ends_at > range_start,
        )
    )
    busy: dict[int, list[tuple[datetime, datetime]]] = {}
    for row in rows:
        busy.setdefault(row.staff_id, []).append((row.starts_at, row.ends_at))
    return busy


def get_appointments(
    session: Session,
    staff_ids: Sequence[int],
    date_from: date,
    date_to: date,
    *,
    include_cancelled: bool = False,
) -> dict[int, list[tuple[datetime, datetime]]]:
    if not staff_ids:
        return {}
    range_start, range_end = _range_bounds(date_from, date_to)
    query = select(Appointment).where(
        Appointment.staff_id.in_(staff_ids),
        Appointment.starts_at < range_end,
        Appointment.ends_at > range_start,
    )
    if not include_cancelled:
        query = query.where(Appointment.status != "cancelled")
    busy: dict[int, list[tuple[datetime, datetime]]] = {}
    for row in session.scalars(query):
        busy.setdefault(row.staff_id, []).append((row.starts_at, row.ends_at))
    return busy


def get_appointment_by_code(session: Session, code: str) -> Appointment | None:
    query = select(Appointment).where(Appointment.booking_code == code)
    return session.scalars(query).first()


def get_customer_by_phone(session: Session, phone: str) -> Customer | None:
    query = select(Customer).where(Customer.phone == phone)
    return session.scalars(query).first()


def list_staff_for_service(session: Session, service_id: int) -> list[Staff]:
    """Barberos activos que hacen un servicio, ordenados por nombre."""
    query = (
        select(Staff)
        .join(staff_services, staff_services.c.staff_id == Staff.id)
        .where(
            staff_services.c.service_id == service_id,
            Staff.is_active.is_(True),
        )
        .order_by(Staff.name)
    )
    return list(session.scalars(query))


def get_appointments_range(
    session: Session,
    date_from: date,
    date_to: date,
    *,
    staff_id: int | None = None,
    include_cancelled: bool = True,
) -> list[Appointment]:
    """Citas que tocan el rango, ordenadas por inicio (la agenda del panel)."""
    range_start, range_end = _range_bounds(date_from, date_to)
    query = select(Appointment).where(
        Appointment.starts_at < range_end,
        Appointment.ends_at > range_start,
    )
    if staff_id is not None:
        query = query.where(Appointment.staff_id == staff_id)
    if not include_cancelled:
        query = query.where(Appointment.status != "cancelled")
    query = query.order_by(Appointment.starts_at)
    return list(session.scalars(query))


def list_staff(session: Session, *, only_active: bool = True) -> list[Staff]:
    query = select(Staff).order_by(Staff.name)
    if only_active:
        query = query.where(Staff.is_active.is_(True))
    return list(session.scalars(query))


def get_staff(session: Session, staff_id: int) -> Staff | None:
    return session.get(Staff, staff_id)


def get_slot_minutes(session: Session) -> int:
    """Granularidad de huecos: la gestiona el Dueño; si no hay fila, el inicial."""
    settings_row = session.get(ShopSettings, 1)
    if settings_row is not None:
        return settings_row.slot_minutes
    return get_settings().slot_minutes
