"""Pruebas de la capa de servicio (la que usan web, chat y WhatsApp)."""

from datetime import date, datetime

import pytest

from app.booking import service
from app.core.time import to_local
from tests.helpers import (
    create_service,
    create_staff,
    ensure_settings,
    set_business_hours,
)

DAY = date(2027, 6, 3)  # jueves


def test_list_services_returns_only_active(session):
    create_service(session, name="Corte activo")
    create_service(session, name="Corte retirado", active=False)
    names = [item.name for item in service.list_services(session)]
    assert names == ["Corte activo"]


def test_availability_for_service_duration(session):
    ensure_settings(session, slot_minutes=30)
    person = create_staff(session)
    cut = create_service(session, name="Corte", duration=45)
    person.services.append(cut)
    set_business_hours(session, person)

    slots = service.get_availability(
        session, service_id=cut.id, date_from=DAY, date_to=DAY
    )
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert len(slots) == 15  # 9:00 a 16:00 con servicio de 45 min
    assert local_starts[-1] == datetime(2027, 6, 3, 16, 0)


def test_availability_only_for_staff_who_offer_the_service(session):
    ensure_settings(session)
    barber = create_staff(session, name="Barbero A")
    other = create_staff(session, name="Barbero B")  # no hace este servicio
    cut = create_service(session, name="Corte", duration=30)
    barber.services.append(cut)
    set_business_hours(session, barber)
    set_business_hours(session, other)

    slots = service.get_availability(
        session, service_id=cut.id, date_from=DAY, date_to=DAY
    )
    assert {slot.staff_id for slot in slots} == {barber.id}


def test_availability_filtered_by_one_staff(session):
    ensure_settings(session)
    barber = create_staff(session, name="Barbero A")
    other = create_staff(session, name="Barbero B")
    cut = create_service(session, name="Corte", duration=30)
    barber.services.append(cut)
    other.services.append(cut)
    set_business_hours(session, barber)
    set_business_hours(session, other)

    slots = service.get_availability(
        session, service_id=cut.id, date_from=DAY, date_to=DAY, staff_id=barber.id
    )
    assert {slot.staff_id for slot in slots} == {barber.id}

    # Un barbero que no hace el servicio no tiene huecos.
    stranger = create_staff(session, name="Barbero C")
    stranger_slots = service.get_availability(
        session, service_id=cut.id, date_from=DAY, date_to=DAY, staff_id=stranger.id
    )
    assert stranger_slots == []


def test_availability_rejects_unknown_or_inactive_service(session):
    with pytest.raises(ValueError):
        service.get_availability(session, service_id=999, date_from=DAY, date_to=DAY)

    inactive = create_service(session, name="Retirado", active=False)
    with pytest.raises(ValueError):
        service.get_availability(
            session, service_id=inactive.id, date_from=DAY, date_to=DAY
        )


def test_availability_excludes_existing_appointment(session):
    from tests.helpers import add_appointment

    ensure_settings(session)
    person = create_staff(session)
    cut = create_service(session, name="Corte", duration=30)
    person.services.append(cut)
    set_business_hours(session, person)
    add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="EXCL0001",
    )
    session.commit()

    slots = service.get_availability(
        session, service_id=cut.id, date_from=DAY, date_to=DAY
    )
    local_starts = [to_local(slot.starts_at) for slot in slots]
    assert datetime(2027, 6, 3, 10, 0) not in local_starts
    assert len(slots) == 15
