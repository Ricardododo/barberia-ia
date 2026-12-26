"""Pruebas de solapamiento: lógica pura y restricción real de PostgreSQL."""

from datetime import datetime

import pytest
from sqlalchemy.exc import IntegrityError

from app.booking.availability import overlaps
from tests.helpers import add_appointment, create_service, create_staff

BASE_DAY = datetime(2027, 6, 3, 9, 0)  # jueves


def test_double_booking_is_rejected_by_postgres(session):
    service = create_service(session)
    person = create_staff(session)
    add_appointment(
        session, staff=person, service=service, starts_local=BASE_DAY, code="FIRST01"
    )
    session.commit()

    with pytest.raises(IntegrityError) as exc:
        add_appointment(
            session,
            staff=person,
            service=service,
            starts_local=BASE_DAY.replace(hour=9, minute=15),  # solapa con 9:00-9:30
            code="OVERLAP1",
        )
        session.commit()
    assert exc.value.orig.sqlstate == "23P01"  # exclusion_violation


def test_adjacent_appointments_are_allowed(session):
    service = create_service(session)
    person = create_staff(session)
    add_appointment(
        session, staff=person, service=service, starts_local=BASE_DAY, code="ADJ0001"
    )
    add_appointment(
        session,
        staff=person,
        service=service,
        starts_local=BASE_DAY.replace(hour=9, minute=30),
        code="ADJ0002",
    )
    session.commit()


def test_cancelled_appointment_does_not_block(session):
    service = create_service(session)
    person = create_staff(session)
    add_appointment(
        session,
        staff=person,
        service=service,
        starts_local=BASE_DAY,
        status="cancelled",
        code="CANC001",
    )
    # Otra cita cancelada no impide reservar encima.
    add_appointment(
        session, staff=person, service=service, starts_local=BASE_DAY, code="OK00001"
    )
    session.commit()


def test_same_time_for_different_staff_is_allowed(session):
    service = create_service(session)
    alice = create_staff(session, name="Alice")
    bob = create_staff(session, name="Bob")
    add_appointment(
        session, staff=alice, service=service, starts_local=BASE_DAY, code="SAME001"
    )
    add_appointment(
        session, staff=bob, service=service, starts_local=BASE_DAY, code="SAME002"
    )
    session.commit()


def test_invalid_range_is_rejected(session):
    from app.booking.models import Appointment
    from tests.helpers import create_customer

    service = create_service(session)
    person = create_staff(session)
    customer = create_customer(session)
    appointment = Appointment(
        customer_id=customer.id,
        staff_id=person.id,
        service_id=service.id,
        starts_at=BASE_DAY,
        ends_at=BASE_DAY.replace(hour=8),  # termina antes de empezar
        status="booked",
        channel="web",
        booking_code="BAD0001",
    )
    session.add(appointment)
    with pytest.raises(IntegrityError):
        session.commit()


def test_overlap_function_boundaries():
    start = datetime(2027, 6, 3, 10, 0)
    end = datetime(2027, 6, 3, 10, 30)
    assert overlaps(start, end, start, end)
    assert overlaps(
        start, end, datetime(2027, 6, 3, 10, 29), datetime(2027, 6, 3, 11, 0)
    )
    assert not overlaps(
        start, end, datetime(2027, 6, 3, 10, 30), datetime(2027, 6, 3, 11, 0)
    )
    assert not overlaps(
        start, end, datetime(2027, 6, 3, 9, 0), datetime(2027, 6, 3, 10, 0)
    )
