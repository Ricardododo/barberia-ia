"""Pruebas de las métricas del Dueño (fase 8)."""

from datetime import date, datetime, time

from app.booking.metrics import get_metrics
from app.catalog.models import TimeOff
from app.core.time import to_utc
from tests.helpers import (
    add_appointment,
    create_customer,
    create_service,
    create_staff,
    ensure_settings,
    set_hours,
)

DAY = date(2027, 6, 7)  # lunes


def test_metrics_counts_revenue_channels_and_upcoming(session):
    ensure_settings(session)
    cut = create_service(session, name="Corte de pelo", duration=30, price=1800)
    beard = create_service(session, name="Barba", duration=20, price=1200)
    mateo = create_staff(session, name="Mateo Ruiz", services=(cut, beard))
    ivan = create_staff(session, name="Iván Gómez", services=(cut,))
    for person in (mateo, ivan):
        set_hours(session, person, 0, time(9, 0), time(13, 0))  # solo lunes
    ivan_off = TimeOff(
        staff_id=ivan.id,
        starts_at=to_utc(datetime(2027, 6, 7, 10, 0)),
        ends_at=to_utc(datetime(2027, 6, 7, 12, 0)),
        reason="Médico",
    )
    session.add(ivan_off)
    customer = create_customer(session, name="Lucía Fernández", phone="+34600111222")
    customer.email = "lucia@example.com"
    session.flush()

    add_appointment(
        session,
        staff=mateo,
        service=cut,
        starts_local=datetime(2027, 6, 7, 9, 0),
        status="completed",
        channel="web",
        customer=customer,
        code="M001",
    )
    add_appointment(
        session,
        staff=mateo,
        service=beard,
        starts_local=datetime(2027, 6, 7, 10, 0),
        status="booked",
        channel="chat",
        customer=customer,
        code="M002",
    )
    add_appointment(
        session,
        staff=ivan,
        service=cut,
        starts_local=datetime(2027, 6, 7, 11, 0),
        status="cancelled",
        channel="whatsapp",
        code="M003",
    )
    add_appointment(
        session,
        staff=ivan,
        service=cut,
        starts_local=datetime(2027, 6, 7, 12, 0),
        status="no_show",
        channel="phone",
        code="M004",
    )
    add_appointment(
        session,
        staff=ivan,
        service=cut,
        starts_local=datetime(2027, 6, 8, 9, 0),
        status="booked",
        channel="voice",
        code="M005",
    )
    session.commit()

    now = to_utc(datetime(2027, 6, 7, 8, 0))
    metrics = get_metrics(session, now=now, occupancy_days=1)

    assert metrics["total"] == 5
    assert metrics["counts"] == {
        "booked": 2,
        "cancelled": 1,
        "completed": 1,
        "no_show": 1,
    }
    channels = {row["channel"]: row["count"] for row in metrics["by_channel"]}
    assert channels == {
        "web": 1,
        "chat": 1,
        "whatsapp": 1,
        "voice": 1,
        "phone": 1,
    }
    assert metrics["revenue_completed_cents"] == 1800
    assert metrics["revenue_pending_cents"] == 1200 + 1800

    services = {row["name"]: row for row in metrics["services"]}
    assert services["Corte de pelo"]["active"] == 3  # M001, M004 y M005
    assert services["Corte de pelo"]["completed"] == 1
    assert services["Corte de pelo"]["cancelled"] == 1
    assert services["Corte de pelo"]["no_show"] == 1
    assert services["Corte de pelo"]["revenue_completed_cents"] == 1800
    assert services["Corte de pelo"]["revenue_pending_cents"] == 1800
    assert services["Barba"]["booked"] == 1
    assert services["Barba"]["revenue_pending_cents"] == 1200

    staff = {row["name"]: row for row in metrics["staff"]}
    assert staff["Mateo Ruiz"]["completed"] == 1
    assert staff["Mateo Ruiz"]["booked"] == 1
    assert staff["Iván Gómez"]["no_show"] == 1
    assert staff["Iván Gómez"]["cancelled"] == 1
    assert staff["Iván Gómez"]["booked"] == 1

    assert [appt.booking_code for appt in metrics["upcoming"]] == ["M002", "M005"]

    # Ocupación del lunes: 2 barberos x 4 h = 480 min; Iván tiene 2 h de
    # bloqueo (10:00-12:00) -> 360 min disponibles. Reservado no cancelado
    # dentro del día: 30 + 20 + 30 = 80 min -> 22.2 %.
    occupancy = metrics["occupancy"]
    assert occupancy["days"] == 1
    assert occupancy["capacity_minutes"] == 360
    assert occupancy["booked_minutes"] == 80
    assert occupancy["percent"] == 22.2


def test_metrics_without_data_are_zero(session):
    metrics = get_metrics(
        session, now=to_utc(datetime(2027, 6, 7, 8, 0)), occupancy_days=7
    )
    assert metrics["total"] == 0
    assert metrics["revenue_completed_cents"] == 0
    assert metrics["revenue_pending_cents"] == 0
    assert metrics["services"] == []
    assert metrics["staff"] == []
    assert metrics["upcoming"] == []
    assert metrics["occupancy"] == {
        "days": 7,
        "capacity_minutes": 0,
        "booked_minutes": 0,
        "percent": 0.0,
        "timezone": "Europe/Madrid",
    }
