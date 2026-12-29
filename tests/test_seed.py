"""Pruebas del seed de datos de ejemplo (idempotente)."""

from sqlalchemy import func, select

from app.booking.models import Appointment, Customer, ShopSettings
from app.catalog.models import Service, Staff, TimeOff, WorkingHours, staff_services
from app.seed import run


def _counts(session) -> dict[str, int]:
    def count(model):
        return session.execute(select(func.count()).select_from(model)).scalar()

    return {
        "services": count(Service),
        "staff": count(Staff),
        "customers": count(Customer),
        "appointments": count(Appointment),
        "working_hours": count(WorkingHours),
        "time_off": count(TimeOff),
    }


def test_seed_creates_expected_data(session):
    run(session)

    counts = _counts(session)
    assert counts["services"] == 5
    assert counts["staff"] == 3
    assert counts["customers"] == 3
    assert counts["appointments"] == 7
    assert counts["working_hours"] == 33  # 3 barberos x (5 dias x 2 tramos + sabado)
    assert counts["time_off"] == 1

    settings = session.get(ShopSettings, 1)
    assert settings is not None
    assert settings.slot_minutes == 30

    # Domingo cerrado y todos los servicios asignados a todos los barberos.
    assert (
        session.execute(
            select(func.count())
            .select_from(WorkingHours)
            .where(WorkingHours.day_of_week == 6)
        ).scalar()
        == 0
    )
    assert (
        session.execute(select(func.count()).select_from(staff_services)).scalar() == 15
    )  # 3 barberos x 5 servicios

    services = {item.name: item for item in session.scalars(select(Service))}
    assert all(item.description for item in services.values())
    assert "navaja" in services["Afeitado clásico"].description


def test_seed_is_idempotent(session):
    run(session)
    first = _counts(session)
    run(session)
    second = _counts(session)
    assert first == second


def test_seed_fills_missing_description_without_overwriting_owner_edit(session):
    existing = Service(name="Corte de pelo", duration_minutes=30, price_cents=1800)
    session.add(existing)
    session.flush()
    run(session)
    session.refresh(existing)
    assert existing.description

    existing.description = "Descripción editada por el Dueño"
    session.flush()
    run(session)
    session.refresh(existing)
    assert existing.description == "Descripción editada por el Dueño"


def test_seed_uses_fictitious_data(session):
    run(session)
    phones = list(session.scalars(select(Customer.phone)))
    assert all(phone.startswith("+34600") for phone in phones)
    # Ninguna cita queda en un domingo.
    from app.core.time import to_local

    for appointment in session.scalars(select(Appointment)):
        assert to_local(appointment.starts_at).weekday() != 6


def test_seed_covers_all_statuses_and_channels(session):
    run(session)
    appointments = list(session.scalars(select(Appointment)))
    assert {item.status for item in appointments} == {
        "booked",
        "cancelled",
        "completed",
        "no_show",
    }
    assert {item.channel for item in appointments} == {
        "web",
        "chat",
        "whatsapp",
    }
    assert all(item.reminder_sent_at is None for item in appointments)


def test_seed_normalizes_legacy_names_without_duplicates(session):
    """Una BD de fases anteriores (sin tildes) no acaba con filas duplicadas."""
    session.add(Service(name="Afeitado clasico", duration_minutes=30, price_cents=2000))
    session.add(Staff(name="Ivan Gomez"))
    session.add(Customer(name="Lucia Fernandez", phone="+34600111222"))
    session.flush()

    run(session)

    counts = _counts(session)
    assert counts["services"] == 5
    assert counts["staff"] == 3
    assert counts["customers"] == 3
    services = set(session.scalars(select(Service.name)))
    assert "Afeitado clásico" in services
    assert "Afeitado clasico" not in services
    staff = set(session.scalars(select(Staff.name)))
    assert {"Mateo Ruiz", "Iván Gómez", "Rubén Soto"} == staff
    assert session.scalars(select(Customer.name).order_by(Customer.id)).all() == [
        "Lucía Fernández",
        "Carlos Mendoza",
        "Marta López",
    ]
