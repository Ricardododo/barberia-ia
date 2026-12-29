"""Lógica de negocio de reservas.

Todas las entradas (formulario, chat, WhatsApp) llaman aquí.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from secrets import choice
from string import ascii_uppercase, digits

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.booking import repository
from app.booking.availability import Slot, compute_slots
from app.booking.models import Appointment, Customer
from app.catalog.models import Service, Staff
from app.core.time import to_local


class BookingError(Exception):
    """Error de negocio de reservas (cada entrada lo traduce a su formato)."""


class InvalidBooking(BookingError):
    """Los datos de la reserva no son válidos."""


class SlotUnavailable(BookingError):
    """El hueco pedido ya no está libre (puede haberse ocupado a la vez)."""


class AppointmentNotFound(BookingError):
    """No existe ninguna cita con ese código."""


class IdentityMismatch(BookingError):
    """El teléfono no coincide con el de la cita (regla de verificación)."""


# Alfabeto del código de reserva (legible, sin caracteres confusos).
_CODE_ALPHABET = "".join(c for c in ascii_uppercase + digits if c not in "IO01")


def list_services(session: Session) -> list[Service]:
    """Servicios activos que ofrece la barbería."""
    return repository.list_services(session)


def list_staff_for_service(session: Session, service_id: int):
    """Barberos activos que hacen un servicio."""
    return repository.list_staff_for_service(session, service_id)


def list_staff(session: Session):
    """Barberos activos que se muestran en la web pública."""
    return repository.list_staff(session)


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


def get_appointment(session: Session, booking_code: str) -> Appointment:
    """Cita por código de reserva o error (regla: nada sin código)."""
    appointment = repository.get_appointment_by_code(session, booking_code)
    if appointment is None:
        raise AppointmentNotFound("No existe ninguna cita con ese código")
    return appointment


def get_slot_minutes(session: Session) -> int:
    """Granularidad de huecos (la gestiona el Dueño en la tabla settings)."""
    return repository.get_slot_minutes(session)


@dataclass(frozen=True, slots=True)
class DaySchedule:
    """Todo lo de un día: la agenda que pinta el panel admin."""

    day: date
    staff: list[Staff]
    hours: dict[int, list[tuple[int, time, time]]]
    appointments: list[Appointment]
    time_offs: dict[int, list[tuple[datetime, datetime]]]


def get_day_schedule(
    session: Session, *, day: date, staff_id: int | None = None
) -> DaySchedule:
    """Datos de la agenda de un día (todas las citas, también canceladas)."""
    staff = repository.list_staff(session)
    if staff_id is not None:
        staff = [person for person in staff if person.id == staff_id]
    staff_ids = [person.id for person in staff]
    return DaySchedule(
        day=day,
        staff=staff,
        hours=repository.get_hours(session, staff_ids),
        appointments=repository.get_appointments_range(
            session, day, day, staff_id=staff_id
        ),
        time_offs=repository.get_time_offs(session, staff_ids, day, day),
    )


def verify_identity(appointment: Appointment, phone: str) -> None:
    """Regla 5: sin teléfono correcto no se puede ver, cambiar ni cancelar."""
    if appointment.customer.phone != phone:
        raise IdentityMismatch("El teléfono no coincide con el de la cita")


def create_booking(
    session: Session,
    *,
    name: str,
    phone: str,
    email: str | None,
    service_id: int,
    staff_id: int,
    starts_at: datetime,
    channel: str = "web",
) -> Appointment:
    """Crea una cita si el hueco sigue libre.

    La restricción de exclusión de PostgreSQL es la garantía final: si dos
    personas cogen el mismo hueco a la vez, la segunda recibe 23P01 y aquí
    se traduce en `SlotUnavailable`.
    """
    service = repository.get_service(session, service_id)
    if service is None or not service.is_active:
        raise InvalidBooking(f"Servicio {service_id} no disponible")
    if not repository.staff_ids_for_service(session, service_id, staff_id=staff_id):
        raise InvalidBooking("Ese barbero no hace este servicio")

    _ensure_slot_available(
        session, service=service, staff_id=staff_id, starts_at=starts_at
    )

    customer = _get_or_create_customer(session, name=name, phone=phone, email=email)
    appointment = Appointment(
        customer_id=customer.id,
        staff_id=staff_id,
        service_id=service.id,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=service.duration_minutes),
        status="booked",
        channel=channel,
        booking_code=_new_booking_code(session),
    )
    session.add(appointment)
    _flush_or_raise(session)
    return appointment


def reschedule_booking(
    session: Session,
    *,
    booking_code: str,
    phone: str,
    starts_at: datetime,
    staff_id: int | None = None,
) -> Appointment:
    """Cambia el hueco de una cita tras verificar identidad."""
    appointment = get_appointment(session, booking_code)
    verify_identity(appointment, phone)
    if appointment.status != "booked":
        raise InvalidBooking("La cita ya no está activa")

    staff_id = staff_id or appointment.staff_id
    if starts_at == appointment.starts_at and staff_id == appointment.staff_id:
        return appointment  # sin cambios

    service = repository.get_service(session, appointment.service_id)
    if service is None or not repository.staff_ids_for_service(
        session, service.id, staff_id=staff_id
    ):
        raise InvalidBooking("Ese barbero no hace este servicio")
    _ensure_slot_available(
        session, service=service, staff_id=staff_id, starts_at=starts_at
    )

    appointment.staff_id = staff_id
    appointment.starts_at = starts_at
    appointment.ends_at = starts_at + timedelta(minutes=service.duration_minutes)
    _flush_or_raise(session)
    return appointment


def cancel_booking(session: Session, *, booking_code: str, phone: str) -> Appointment:
    """Cancela una cita tras verificar identidad (libera el hueco)."""
    appointment = get_appointment(session, booking_code)
    verify_identity(appointment, phone)
    if appointment.status == "cancelled":
        raise InvalidBooking("La cita ya estaba cancelada")
    appointment.status = "cancelled"
    _flush_or_raise(session)
    return appointment


def update_appointment_status(
    session: Session, booking_code: str, status: str
) -> Appointment:
    """Marca una cita como completada, no presentada o de nuevo reservada.

    La usa el panel del Dueño para que las métricas reflejen la realidad.
    Una cita cancelada no se toca aquí (la cancelación verifica identidad).
    """
    if status not in ("booked", "completed", "no_show"):
        raise InvalidBooking("Estado de cita no válido")
    appointment = get_appointment(session, booking_code)
    if appointment.status == "cancelled":
        raise InvalidBooking("Una cita cancelada no se puede modificar")
    if appointment.status == status:
        return appointment
    appointment.status = status
    _flush_or_raise(session)
    return appointment


def _ensure_slot_available(
    session: Session, *, service: Service, staff_id: int, starts_at: datetime
) -> None:
    """Comprueba que el hueco concreto aparece como disponible ahora mismo."""
    day = to_local(starts_at).date()
    slots = get_availability(
        session,
        service_id=service.id,
        date_from=day,
        date_to=day,
        staff_id=staff_id,
    )
    if not any(s.staff_id == staff_id and s.starts_at == starts_at for s in slots):
        raise SlotUnavailable("Ese hueco ya no está disponible, elige otro")


def _get_or_create_customer(
    session: Session, *, name: str, phone: str, email: str | None
) -> Customer:
    customer = repository.get_customer_by_phone(session, phone)
    if customer is None:
        customer = Customer(name=name, phone=phone, email=email)
        session.add(customer)
        try:
            session.flush()  # autoflush está desactivado: necesitamos su id
        except IntegrityError as exc:
            # Otra persona creó el mismo cliente a la vez: lo reusamos.
            session.rollback()
            if getattr(exc.orig, "sqlstate", None) != "23505":
                raise
            customer = repository.get_customer_by_phone(session, phone)
            if customer is None:
                raise InvalidBooking("No se pudo crear el cliente") from exc
    elif email and not customer.email:
        customer.email = email
    return customer


def _new_booking_code(session: Session, length: int = 6) -> str:
    """Código corto y único (legible: sin I, O, 0 ni 1)."""
    for _ in range(20):
        code = "".join(choice(_CODE_ALPHABET) for _ in range(length))
        if repository.get_appointment_by_code(session, code) is None:
            return code
    raise InvalidBooking("No se pudo generar un código de reserva")


def _flush_or_raise(session: Session) -> None:
    """Traduce los errores de PostgreSQL a errores de negocio."""
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate == "23P01":  # exclusión: otro ganó la carrera
            raise SlotUnavailable("Ese hueco acaba de ocuparse, elige otro") from exc
        raise
