"""Lógica de negocio de reservas.

Todas las entradas (formulario, chat, WhatsApp, voz) llaman aquí.
"""

from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from app.booking import repository
from app.booking.availability import Slot, compute_slots
from app.catalog.models import Service


def list_services(session: Session) -> list[Service]:
    """Servicios activos que ofrece la barbería."""
    return repository.list_services(session)


def get_availability(
    session: Session,
    *,
    service_id: int,
    date_from: date,
    date_to: date,
    staff_id: int | None = None,
    now: datetime | None = None,
) -> list[Slot]:
    """Huecos reales para un servicio entre dos fechas (inclusive).

    Con `staff_id=None` devuelve los huecos de todos los barberos que
    hacen el servicio ("cualquiera"); con `staff_id` solo de ese barbero.
    """
    service = repository.get_service(session, service_id)
    if service is None or not service.is_active:
        raise ValueError(f"Servicio {service_id} no disponible")

    staff_ids = repository.staff_ids_for_service(session, service_id, staff_id=staff_id)
    if not staff_ids:
        return []

    return compute_slots(
        staff_ids=staff_ids,
        hours=repository.get_hours(session, staff_ids),
        time_offs=repository.get_time_offs(session, staff_ids, date_from, date_to),
        appointments=repository.get_appointments(
            session, staff_ids, date_from, date_to
        ),
        date_from=date_from,
        date_to=date_to,
        duration_minutes=service.duration_minutes,
        slot_minutes=repository.get_slot_minutes(session),
        now=now or datetime.now(UTC),
    )
