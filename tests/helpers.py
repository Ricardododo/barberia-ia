"""Funciones auxiliares para crear datos de prueba."""

from datetime import datetime, time, timedelta
from uuid import uuid4

from sqlalchemy.orm import Session

from app.booking.models import Appointment, Customer, ShopSettings
from app.catalog.models import Service, Staff, WorkingHours
from app.core.time import to_utc


def ensure_settings(session: Session, slot_minutes: int = 30) -> ShopSettings:
    row = session.get(ShopSettings, 1)
    if row is None:
        row = ShopSettings(id=1, slot_minutes=slot_minutes)
        session.add(row)
        session.flush()
    return row


def create_service(
    session: Session,
    name: str = "Corte de pelo",
    duration: int = 30,
    price: int = 1800,
    active: bool = True,
    description: str | None = None,
) -> Service:
    service = Service(
        name=name,
        duration_minutes=duration,
        price_cents=price,
        is_active=active,
        description=description,
    )
    session.add(service)
    session.flush()
    return service


def create_staff(
    session: Session,
    name: str = "Barbero",
    active: bool = True,
    services: tuple[Service, ...] = (),
) -> Staff:
    person = Staff(name=name, is_active=active)
    session.add(person)
    for service in services:
        person.services.append(service)
    session.flush()
    return person


def set_hours(
    session: Session,
    person: Staff,
    day_of_week: int,
    start: time,
    end: time,
) -> WorkingHours:
    row = WorkingHours(
        staff_id=person.id, day_of_week=day_of_week, start_time=start, end_time=end
    )
    session.add(row)
    session.flush()
    return row


def set_business_hours(
    session: Session,
    person: Staff,
    days: range | tuple[int, ...] = range(5),
    start: time = time(9, 0),
    end: time = time(17, 0),
) -> None:
    for day_of_week in days:
        set_hours(session, person, day_of_week, start, end)


def create_customer(
    session: Session, name: str = "Cliente de prueba", phone: str = "+34600000000"
) -> Customer:
    customer = Customer(name=name, phone=phone)
    session.add(customer)
    session.flush()
    return customer


def add_appointment(
    session: Session,
    *,
    staff: Staff,
    service: Service,
    starts_local: datetime,
    status: str = "booked",
    channel: str = "web",
    code: str | None = None,
    customer: Customer | None = None,
) -> Appointment:
    """Añade una cita (hora local naive) sin hacer commit."""
    code = code or f"T{uuid4().hex[:8].upper()}"
    if customer is None:
        customer = create_customer(session, phone=f"+34600{uuid4().int % 10**9:09d}")
    starts_at = to_utc(starts_local)
    appointment = Appointment(
        customer_id=customer.id,
        staff_id=staff.id,
        service_id=service.id,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=service.duration_minutes),
        status=status,
        channel=channel,
        booking_code=code,
    )
    session.add(appointment)
    session.flush()
    return appointment
