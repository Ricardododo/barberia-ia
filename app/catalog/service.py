"""Capa de negocio del catálogo: servicios y barberos (la gestiona el Dueño).

Los formularios del panel admin llaman aquí; la web pública solo lee
servicios activos a través de `booking/service.py`.
"""

from collections.abc import Sequence
from datetime import datetime, time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.booking.models import ShopSettings
from app.catalog.models import Service, Staff, TimeOff, WorkingHours


class CatalogError(Exception):
    """Error de negocio del catálogo."""


class ServiceNotFound(CatalogError):
    """No existe el servicio indicado."""


class ServiceExists(CatalogError):
    """Ya hay un servicio con ese nombre."""


class InvalidService(CatalogError):
    """Datos del servicio no válidos."""


class StaffNotFound(CatalogError):
    """No existe el barbero indicado."""


class StaffExists(CatalogError):
    """Ya hay un barbero con ese nombre."""


class InvalidStaff(CatalogError):
    """Datos del barbero, horario o bloqueo no válidos."""


def list_services_all(session: Session) -> list[Service]:
    """Todos los servicios, activos y retirados (panel admin)."""
    query = select(Service).order_by(Service.name)
    return list(session.scalars(query))


def list_staff(session: Session) -> list[Staff]:
    """Barberos activos, ordenados por nombre."""
    query = select(Staff).where(Staff.is_active.is_(True)).order_by(Staff.name)
    return list(session.scalars(query))


def list_staff_all(session: Session) -> list[Staff]:
    """Todos los barberos, activos e inactivos (panel admin)."""
    query = select(Staff).order_by(Staff.name)
    return list(session.scalars(query))


def create_service(
    session: Session,
    *,
    name: str,
    duration_minutes: int,
    price_cents: int,
    description: str | None = None,
) -> Service:
    name = _clean_name(name)
    description = _clean_description(description)
    _validate(duration_minutes, price_cents)
    if _name_exists(session, name):
        raise ServiceExists(f"Ya existe un servicio llamado «{name}»")
    service = Service(
        name=name,
        duration_minutes=duration_minutes,
        price_cents=price_cents,
        description=description,
    )
    session.add(service)
    session.flush()
    return service


def update_service(
    session: Session,
    service_id: int,
    *,
    name: str,
    duration_minutes: int,
    price_cents: int,
    description: str | None = None,
) -> Service:
    service = session.get(Service, service_id)
    if service is None:
        raise ServiceNotFound(f"Servicio {service_id} no encontrado")
    name = _clean_name(name)
    description = _clean_description(description)
    _validate(duration_minutes, price_cents)
    if _name_exists(session, name, exclude_id=service_id):
        raise ServiceExists(f"Ya existe un servicio llamado «{name}»")
    service.name = name
    service.duration_minutes = duration_minutes
    service.price_cents = price_cents
    service.description = description
    session.flush()
    return service


def toggle_service(session: Session, service_id: int) -> Service:
    """Activa o desactiva un servicio (los inactivos no se pueden reservar)."""
    service = session.get(Service, service_id)
    if service is None:
        raise ServiceNotFound(f"Servicio {service_id} no encontrado")
    service.is_active = not service.is_active
    session.flush()
    return service


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise InvalidService("El nombre no puede estar vacío")
    if len(name) > 80:
        raise InvalidService("El nombre es demasiado largo")
    return name


def _clean_description(description: str | None) -> str | None:
    text = (description or "").strip()
    if not text:
        return None
    if len(text) > 240:
        raise InvalidService(
            "La descripción es demasiado larga (máximo 240 caracteres)"
        )
    return text


def _validate(duration_minutes: int, price_cents: int) -> None:
    if not 1 <= duration_minutes <= 600:
        raise InvalidService("La duración debe estar entre 1 y 600 minutos")
    if price_cents < 0:
        raise InvalidService("El precio no puede ser negativo")


def _name_exists(session: Session, name: str, exclude_id: int | None = None) -> bool:
    # "Corte" y "corte" cuentan como el mismo servicio.
    query = select(Service.id).where(func.lower(Service.name) == name.lower())
    if exclude_id is not None:
        query = query.where(Service.id != exclude_id)
    return session.scalars(query).first() is not None


# --- Barberos ---------------------------------------------------------------


def get_staff(session: Session, staff_id: int) -> Staff:
    person = session.get(Staff, staff_id)
    if person is None:
        raise StaffNotFound(f"Barbero {staff_id} no encontrado")
    return person


def create_staff(session: Session, *, name: str) -> Staff:
    name = _clean_staff_name(name)
    if _staff_name_exists(session, name):
        raise StaffExists(f"Ya existe un barbero llamado «{name}»")
    person = Staff(name=name)
    session.add(person)
    session.flush()
    return person


def update_staff(session: Session, staff_id: int, *, name: str) -> Staff:
    person = get_staff(session, staff_id)
    name = _clean_staff_name(name)
    if _staff_name_exists(session, name, exclude_id=staff_id):
        raise StaffExists(f"Ya existe un barbero llamado «{name}»")
    person.name = name
    session.flush()
    return person


def toggle_staff(session: Session, staff_id: int) -> Staff:
    """Activa o desactiva un barbero (los inactivos no salen en la web)."""
    person = get_staff(session, staff_id)
    person.is_active = not person.is_active
    session.flush()
    return person


def set_staff_services(
    session: Session, staff_id: int, service_ids: Sequence[int]
) -> Staff:
    """Sustituye los servicios que hace un barbero."""
    person = get_staff(session, staff_id)
    wanted = sorted({int(service_id) for service_id in service_ids})
    services: list[Service] = []
    if wanted:
        services = list(
            session.scalars(
                select(Service).where(Service.id.in_(wanted)).order_by(Service.id)
            )
        )
        if len(services) != len(wanted):
            raise InvalidService("Algún servicio seleccionado no existe")
    person.services = services
    session.flush()
    return person


def _clean_staff_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise InvalidStaff("El nombre del barbero no puede estar vacío")
    if len(name) > 80:
        raise InvalidStaff("El nombre del barbero es demasiado largo")
    return name


def _staff_name_exists(
    session: Session, name: str, exclude_id: int | None = None
) -> bool:
    query = select(Staff.id).where(func.lower(Staff.name) == name.lower())
    if exclude_id is not None:
        query = query.where(Staff.id != exclude_id)
    return session.scalars(query).first() is not None


# --- Horarios y bloqueos ----------------------------------------------------


def list_working_hours(session: Session, staff_id: int) -> list[WorkingHours]:
    query = (
        select(WorkingHours)
        .where(WorkingHours.staff_id == staff_id)
        .order_by(WorkingHours.day_of_week, WorkingHours.start_time)
    )
    return list(session.scalars(query))


def add_working_hours(
    session: Session,
    staff_id: int,
    *,
    day_of_week: int,
    start_time: time,
    end_time: time,
) -> WorkingHours:
    get_staff(session, staff_id)
    if not 0 <= day_of_week <= 6:
        raise InvalidStaff("Día de la semana no válido")
    if end_time <= start_time:
        raise InvalidStaff("La hora de fin debe ser posterior a la de inicio")
    existing = list_working_hours(session, staff_id)
    for row in existing:
        if row.day_of_week != day_of_week:
            continue
        if start_time < row.end_time and end_time > row.start_time:
            raise InvalidStaff("Ese tramo se solapa con otro horario del mismo día")
    row = WorkingHours(
        staff_id=staff_id,
        day_of_week=day_of_week,
        start_time=start_time,
        end_time=end_time,
    )
    session.add(row)
    session.flush()
    return row


def delete_working_hours(session: Session, hour_id: int) -> None:
    row = session.get(WorkingHours, hour_id)
    if row is None:
        raise CatalogError("El tramo de horario no existe")
    session.delete(row)
    session.flush()


def list_time_offs(session: Session, staff_id: int) -> list[TimeOff]:
    query = (
        select(TimeOff).where(TimeOff.staff_id == staff_id).order_by(TimeOff.starts_at)
    )
    return list(session.scalars(query))


def add_time_off(
    session: Session,
    staff_id: int,
    *,
    starts_at: datetime,
    ends_at: datetime,
    reason: str | None = None,
) -> TimeOff:
    get_staff(session, staff_id)
    if starts_at.tzinfo is None or ends_at.tzinfo is None:
        raise InvalidStaff("Las fechas deben incluir zona horaria")
    if ends_at <= starts_at:
        raise InvalidStaff("El final del bloqueo debe ser posterior al inicio")
    reason = (reason or "").strip() or None
    if reason is not None and len(reason) > 120:
        raise InvalidStaff("El motivo del bloqueo es demasiado largo")
    row = TimeOff(
        staff_id=staff_id, starts_at=starts_at, ends_at=ends_at, reason=reason
    )
    session.add(row)
    session.flush()
    return row


def delete_time_off(session: Session, time_off_id: int) -> None:
    row = session.get(TimeOff, time_off_id)
    if row is None:
        raise CatalogError("El bloqueo no existe")
    session.delete(row)
    session.flush()


# --- Ajustes del negocio ----------------------------------------------------


def set_slot_minutes(session: Session, slot_minutes: int) -> ShopSettings:
    """Granularidad de los huecos (minutos), la ajusta el Dueño."""
    if not 5 <= slot_minutes <= 240:
        raise InvalidStaff("La granularidad debe estar entre 5 y 240 minutos")
    row = session.get(ShopSettings, 1)
    if row is None:
        row = ShopSettings(id=1, slot_minutes=slot_minutes)
        session.add(row)
    else:
        row.slot_minutes = slot_minutes
    session.flush()
    return row
