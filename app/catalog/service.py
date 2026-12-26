"""Capa de negocio del catálogo: servicios y barberos (la gestiona el Dueño).

Los formularios del panel admin llaman aquí; la web pública solo lee
servicios activos a través de `booking/service.py`.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalog.models import Service, Staff


class CatalogError(Exception):
    """Error de negocio del catálogo."""


class ServiceNotFound(CatalogError):
    """No existe el servicio indicado."""


class ServiceExists(CatalogError):
    """Ya hay un servicio con ese nombre."""


class InvalidService(CatalogError):
    """Datos del servicio no válidos."""


def list_services_all(session: Session) -> list[Service]:
    """Todos los servicios, activos y retirados (panel admin)."""
    query = select(Service).order_by(Service.name)
    return list(session.scalars(query))


def list_staff(session: Session) -> list[Staff]:
    """Barberos activos, ordenados por nombre."""
    query = select(Staff).where(Staff.is_active.is_(True)).order_by(Staff.name)
    return list(session.scalars(query))


def create_service(
    session: Session, *, name: str, duration_minutes: int, price_cents: int
) -> Service:
    name = _clean_name(name)
    _validate(duration_minutes, price_cents)
    if _name_exists(session, name):
        raise ServiceExists(f"Ya existe un servicio llamado «{name}»")
    service = Service(
        name=name, duration_minutes=duration_minutes, price_cents=price_cents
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
) -> Service:
    service = session.get(Service, service_id)
    if service is None:
        raise ServiceNotFound(f"Servicio {service_id} no encontrado")
    name = _clean_name(name)
    _validate(duration_minutes, price_cents)
    if _name_exists(session, name, exclude_id=service_id):
        raise ServiceExists(f"Ya existe un servicio llamado «{name}»")
    service.name = name
    service.duration_minutes = duration_minutes
    service.price_cents = price_cents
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
