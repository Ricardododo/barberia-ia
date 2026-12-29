"""Pruebas del panel admin (fase 3 y pulido de la fase 8)."""

from datetime import date, datetime, time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.booking.models import Appointment, ShopSettings
from app.catalog.models import Service, Staff, TimeOff, WorkingHours
from app.core.config import get_settings
from app.core.db import get_session
from app.core.time import to_utc
from app.main import app
from tests.helpers import (
    add_appointment,
    create_service,
    create_staff,
    ensure_settings,
    set_business_hours,
)

DAY = date(2027, 6, 3)  # jueves
ADMIN_PASSWORD = "clave-secreta-demo"


@pytest.fixture()
def client(engine, session):
    """Cliente web con sesión propia por petición y contraseña de prueba."""
    settings = get_settings()
    original_password = settings.admin_password
    settings.admin_password = ADMIN_PASSWORD

    maker = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_session():
        with maker() as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    settings.admin_password = original_password


def _login(client: TestClient, *, next_url: str = "", password: str | None = None):
    return client.post(
        "/admin/login",
        data={
            "username": "dueno",
            "password": password or ADMIN_PASSWORD,
            "next": next_url,
        },
        follow_redirects=False,
    )


def _login_ok(client: TestClient) -> None:
    assert _login(client).status_code == 303


def _service_count(session) -> int:
    return session.execute(select(func.count()).select_from(Service)).scalar()


# --- Seguridad -------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/admin/agenda"),
        ("get", "/admin/agenda?fecha=2027-06-03&barbero=1"),
        ("get", "/admin/servicios"),
        ("post", "/admin/servicios"),
        ("post", "/admin/servicios/1"),
        ("post", "/admin/servicios/1/toggle"),
        ("post", "/admin/citas/ABC/estado"),
        ("get", "/admin/barberos"),
        ("post", "/admin/barberos"),
        ("post", "/admin/barberos/1"),
        ("post", "/admin/barberos/1/toggle"),
        ("post", "/admin/barberos/1/servicios"),
        ("get", "/admin/horarios"),
        ("post", "/admin/horarios"),
        ("post", "/admin/horarios/1/eliminar"),
        ("post", "/admin/bloqueos"),
        ("post", "/admin/bloqueos/1/eliminar"),
        ("post", "/admin/ajustes/huecos"),
        ("get", "/admin/metricas"),
    ],
)
def test_admin_routes_require_login(client, method, path):
    kwargs = {"follow_redirects": False}
    if method == "post":
        kwargs["data"] = {}
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/login?next=")


def test_admin_home_redirects_to_agenda_then_login(client):
    home = client.get("/admin", follow_redirects=False)
    assert home.status_code == 303
    assert home.headers["location"] == "/admin/agenda"
    agenda = client.get("/admin/agenda", follow_redirects=False)
    assert agenda.headers["location"].startswith("/admin/login")


def test_login_with_wrong_password_is_rejected(client):
    response = _login(client, password="otra-clave")
    assert response.status_code == 401
    assert "incorrectos" in response.text


def test_login_with_empty_password_is_rejected(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_password", "")
    response = _login(client)
    assert response.status_code == 401


def test_login_success_and_logout(client):
    response = _login(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/agenda"

    agenda = client.get("/admin/agenda")
    assert agenda.status_code == 200
    assert "Agenda" in agenda.text

    out = client.post("/admin/logout", follow_redirects=False)
    assert out.status_code == 303
    after = client.get("/admin/agenda", follow_redirects=False)
    assert after.headers["location"].startswith("/admin/login")


def test_login_redirects_to_requested_page(client):
    ok = _login(client, next_url="/admin/servicios")
    assert ok.headers["location"] == "/admin/servicios"

    # Una URL externa no se acepta (evita open redirect).
    evil = _login(client, next_url="https://evil.example.com")
    assert evil.headers["location"] == "/admin/agenda"


# --- Agenda ----------------------------------------------------------------


def test_agenda_shows_appointments_and_free_slots(client, session):
    ensure_settings(session, slot_minutes=30)
    cut = create_service(session, name="Corte de pelo", duration=30)
    barber = create_staff(session, name="Mateo Ruiz", services=(cut,))
    other = create_staff(session, name="Ivan Gomez", services=(cut,))
    set_business_hours(session, barber)
    set_business_hours(session, other)
    add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="ADM001",
    )
    session.commit()

    _login_ok(client)
    response = client.get("/admin/agenda", params={"fecha": DAY.isoformat()})
    assert response.status_code == 200
    assert "Mateo Ruiz" in response.text
    assert "Ivan Gomez" in response.text
    assert "Cliente de prueba" in response.text  # cita de las 10:00
    assert "Corte de pelo" in response.text
    assert "Libre" in response.text


def test_agenda_filters_by_staff(client, session):
    ensure_settings(session)
    barber = create_staff(session, name="Mateo Ruiz")
    other = create_staff(session, name="Ivan Gomez")
    set_business_hours(session, barber)
    set_business_hours(session, other)
    session.commit()

    _login_ok(client)
    filtered = client.get(
        "/admin/agenda",
        params={"fecha": DAY.isoformat(), "barbero": barber.id},
    )
    # Con filtro: una sola columna en la tabla (el nombre solo aparece en
    # el desplegable). Sin filtro: también en el encabezado.
    assert filtered.text.count("Ivan Gomez") == 1
    assert filtered.text.count("Mateo Ruiz") >= 2

    everything = client.get("/admin/agenda", params={"fecha": DAY.isoformat()})
    assert everything.text.count("Ivan Gomez") >= 2


def test_agenda_shows_time_off_block(client, session):
    ensure_settings(session)
    barber = create_staff(session, name="Ruben Soto")
    set_business_hours(session, barber)
    session.add(
        TimeOff(
            staff_id=barber.id,
            starts_at=to_utc(datetime(2027, 6, 3, 9, 0)),
            ends_at=to_utc(datetime(2027, 6, 3, 11, 0)),
            reason="Vacaciones",
        )
    )
    session.commit()

    _login_ok(client)
    response = client.get(
        "/admin/agenda", params={"fecha": "2027-06-03", "barbero": barber.id}
    )
    assert response.status_code == 200
    assert "Bloqueado" in response.text


def test_agenda_closed_day(client, session):
    ensure_settings(session)
    create_staff(session, name="Mateo Ruiz")
    session.commit()

    _login_ok(client)
    response = client.get("/admin/agenda", params={"fecha": "2027-06-06"})
    assert response.status_code == 200
    assert "No hay horario" in response.text


# --- Servicios -------------------------------------------------------------


def test_service_create_edit_flow(client, session):
    _login_ok(client)

    created = client.post(
        "/admin/servicios",
        data={
            "name": "Macho rapado",
            "description": "  Degradado y línea marcada.  ",
            "duration": "20",
            "price": "13.50",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303

    service = session.scalars(select(Service)).one()
    assert service.name == "Macho rapado"
    assert service.description == "Degradado y línea marcada."
    assert service.duration_minutes == 20
    assert service.price_cents == 1350  # el formulario va en euros
    assert service.is_active

    page = client.get("/admin/servicios")
    assert "Macho rapado" in page.text
    assert "Degradado y línea marcada." in page.text

    updated = client.post(
        f"/admin/servicios/{service.id}",
        data={
            "name": "Macho",
            "description": "Corte con máquina y acabado a navaja.",
            "duration": "25",
            "price": "12",
        },
        follow_redirects=False,
    )
    assert updated.status_code == 303

    session.refresh(service)
    assert service.name == "Macho"
    assert service.description == "Corte con máquina y acabado a navaja."
    assert service.duration_minutes == 25
    assert service.price_cents == 1200

    cleared = client.post(
        f"/admin/servicios/{service.id}",
        data={"name": "Macho", "description": "   ", "duration": "25", "price": "12"},
        follow_redirects=False,
    )
    assert cleared.status_code == 303
    session.refresh(service)
    assert service.description is None


def test_service_description_too_long_is_rejected(client, session):
    _login_ok(client)
    response = client.post(
        "/admin/servicios",
        data={
            "name": "Corte largo",
            "description": "x" * 241,
            "duration": "30",
            "price": "18",
        },
        follow_redirects=False,
    )
    assert response.status_code == 422
    assert "descripción" in response.text.lower()
    assert _service_count(session) == 0


def test_duplicate_service_name_is_rejected(client, session):
    create_service(session, name="Corte de pelo")
    session.commit()

    _login_ok(client)
    response = client.post(
        "/admin/servicios",
        data={"name": "corte de pelo", "duration": "30", "price": "10"},
        follow_redirects=False,
    )
    assert response.status_code == 422
    assert "Ya existe" in response.text
    assert _service_count(session) == 1


@pytest.mark.parametrize(
    "data",
    [
        {"name": "", "duration": "30", "price": "10"},
        {"name": "Sin nombre", "duration": "0", "price": "10"},
        {"name": "Sin nombre", "duration": "abc", "price": "10"},
        {"name": "Sin nombre", "duration": "30", "price": "gratis"},
        {"name": "Sin nombre", "duration": "30", "price": "-5"},
    ],
)
def test_invalid_service_data_is_rejected(client, session, data):
    _login_ok(client)
    response = client.post("/admin/servicios", data=data, follow_redirects=False)
    assert response.status_code == 422
    assert _service_count(session) == 0


def test_toggle_service_hides_it_from_public_site(client, session):
    cut = create_service(session, name="Corte de pelo")
    session.commit()
    assert "Corte de pelo" in client.get("/").text

    _login_ok(client)
    response = client.post(f"/admin/servicios/{cut.id}/toggle", follow_redirects=False)
    assert response.status_code == 303

    session.refresh(cut)
    assert cut.is_active is False
    assert "Corte de pelo" not in client.get("/").text


def test_toggle_unknown_service_shows_404(client, session):
    _login_ok(client)
    response = client.post("/admin/servicios/999/toggle", follow_redirects=False)
    assert response.status_code == 404


# --- Barberos ---------------------------------------------------------------


def test_staff_management_flow(client, session):
    _login_ok(client)

    created = client.post(
        "/admin/barberos", data={"name": "Nuevo Barbero"}, follow_redirects=False
    )
    assert created.status_code == 303
    person = session.scalars(select(Staff)).one()
    assert person.name == "Nuevo Barbero"
    assert person.is_active
    assert "Nuevo Barbero" in client.get("/admin/barberos").text

    updated = client.post(
        f"/admin/barberos/{person.id}",
        data={"name": "Otro Nombre"},
        follow_redirects=False,
    )
    assert updated.status_code == 303
    session.expire_all()
    assert session.get(Staff, person.id).name == "Otro Nombre"

    cut = create_service(session, name="Corte de pelo")
    beard = create_service(session, name="Barba")
    session.commit()
    assigned = client.post(
        f"/admin/barberos/{person.id}/servicios",
        data={"service_ids": [str(cut.id), str(beard.id)]},
        follow_redirects=False,
    )
    assert assigned.status_code == 303
    session.expire_all()
    assert {item.id for item in session.get(Staff, person.id).services} == {
        cut.id,
        beard.id,
    }

    cleared = client.post(
        f"/admin/barberos/{person.id}/servicios", data={}, follow_redirects=False
    )
    assert cleared.status_code == 303
    session.expire_all()
    assert session.get(Staff, person.id).services == []

    toggled = client.post(f"/admin/barberos/{person.id}/toggle", follow_redirects=False)
    assert toggled.status_code == 303
    session.expire_all()
    assert session.get(Staff, person.id).is_active is False
    assert "Inactivo" in client.get("/admin/barberos").text


@pytest.mark.parametrize("name", ["", "   ", "x" * 81])
def test_invalid_staff_name_is_rejected(client, session, name):
    _login_ok(client)
    response = client.post(
        "/admin/barberos", data={"name": name}, follow_redirects=False
    )
    assert response.status_code == 422
    assert session.execute(select(func.count()).select_from(Staff)).scalar() == 0


def test_duplicate_staff_name_is_rejected(client, session):
    create_staff(session, name="Mateo Ruiz")
    session.commit()
    _login_ok(client)
    response = client.post(
        "/admin/barberos", data={"name": "mateo ruiz"}, follow_redirects=False
    )
    assert response.status_code == 422
    assert "Ya existe" in response.text
    assert session.execute(select(func.count()).select_from(Staff)).scalar() == 1


def test_edit_unknown_staff_returns_404(client):
    _login_ok(client)
    response = client.post(
        "/admin/barberos/999", data={"name": "Nadie"}, follow_redirects=False
    )
    assert response.status_code == 404


# --- Horarios, bloqueos y granularidad --------------------------------------


def test_working_hours_add_and_delete(client, session):
    person = create_staff(session, name="Mateo Ruiz")
    session.commit()
    _login_ok(client)

    added = client.post(
        "/admin/horarios",
        data={
            "staff_id": str(person.id),
            "day_of_week": "0",
            "start": "09:00",
            "end": "14:00",
        },
        follow_redirects=False,
    )
    assert added.status_code == 303
    assert added.headers["location"] == f"/admin/horarios?barbero={person.id}"
    rows = list(session.scalars(select(WorkingHours)))
    assert len(rows) == 1
    assert rows[0].day_of_week == 0
    assert rows[0].start_time == time(9, 0)
    assert rows[0].end_time == time(14, 0)

    page = client.get("/admin/horarios", params={"barbero": person.id})
    assert "09:00" in page.text
    assert "Lunes" in page.text

    # Solapado, invertido o con hora inválida: 422 y no se guarda.
    for start, end in [("10:00", "12:00"), ("15:00", "14:00"), ("abc", "14:00")]:
        bad = client.post(
            "/admin/horarios",
            data={
                "staff_id": str(person.id),
                "day_of_week": "0",
                "start": start,
                "end": end,
            },
            follow_redirects=False,
        )
        assert bad.status_code == 422
    assert len(list(session.scalars(select(WorkingHours)))) == 1

    removed = client.post(
        f"/admin/horarios/{rows[0].id}/eliminar",
        data={"staff_id": str(person.id)},
        follow_redirects=False,
    )
    assert removed.status_code == 303
    assert list(session.scalars(select(WorkingHours))) == []


def test_working_hours_unknown_staff_returns_404(client):
    _login_ok(client)
    response = client.post(
        "/admin/horarios",
        data={
            "staff_id": "999",
            "day_of_week": "0",
            "start": "09:00",
            "end": "14:00",
        },
        follow_redirects=False,
    )
    assert response.status_code == 404


def test_time_off_add_and_delete(client, session):
    person = create_staff(session, name="Rubén Soto")
    session.commit()
    _login_ok(client)

    added = client.post(
        "/admin/bloqueos",
        data={
            "staff_id": str(person.id),
            "starts": "2027-06-03T09:00",
            "ends": "2027-06-04T17:00",
            "reason": "Vacaciones",
        },
        follow_redirects=False,
    )
    assert added.status_code == 303
    off = session.scalars(select(TimeOff)).one()
    assert off.starts_at == to_utc(datetime(2027, 6, 3, 9, 0))
    assert off.ends_at == to_utc(datetime(2027, 6, 4, 17, 0))
    assert off.reason == "Vacaciones"
    assert (
        "Vacaciones"
        in client.get("/admin/horarios", params={"barbero": person.id}).text
    )

    for starts, ends in [
        ("2027-06-04T09:00", "2027-06-03T09:00"),
        ("no-es-fecha", "2027-06-03T09:00"),
    ]:
        bad = client.post(
            "/admin/bloqueos",
            data={
                "staff_id": str(person.id),
                "starts": starts,
                "ends": ends,
                "reason": "x",
            },
            follow_redirects=False,
        )
        assert bad.status_code == 422
    assert len(list(session.scalars(select(TimeOff)))) == 1

    removed = client.post(
        f"/admin/bloqueos/{off.id}/eliminar",
        data={"staff_id": str(person.id)},
        follow_redirects=False,
    )
    assert removed.status_code == 303
    assert list(session.scalars(select(TimeOff))) == []


def test_slot_minutes_update_and_validation(client, session):
    ensure_settings(session, slot_minutes=30)
    session.commit()
    _login_ok(client)

    updated = client.post(
        "/admin/ajustes/huecos",
        data={"slot_minutes": "15"},
        follow_redirects=False,
    )
    assert updated.status_code == 303
    session.expire_all()
    assert session.get(ShopSettings, 1).slot_minutes == 15

    for bad_value in ("0", "999"):
        bad = client.post(
            "/admin/ajustes/huecos",
            data={"slot_minutes": bad_value},
            follow_redirects=False,
        )
        assert bad.status_code == 422
    session.expire_all()
    assert session.get(ShopSettings, 1).slot_minutes == 15


# --- Estados de cita y métricas ---------------------------------------------


def test_appointment_status_flow_and_agenda_page(client, session):
    ensure_settings(session)
    cut = create_service(session, name="Corte de pelo", duration=30)
    barber = create_staff(session, name="Mateo Ruiz", services=(cut,))
    set_business_hours(session, barber)
    add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="EST001",
    )
    add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 11, 0),
        code="EST002",
        status="cancelled",
    )
    session.commit()
    _login_ok(client)

    done = client.post(
        "/admin/citas/EST001/estado",
        data={"status": "completed"},
        follow_redirects=False,
    )
    assert done.status_code == 303
    assert done.headers["location"] == "/admin/agenda?fecha=2027-06-03"
    session.expire_all()
    assert (
        session.scalars(select(Appointment).where(Appointment.booking_code == "EST001"))
        .one()
        .status
        == "completed"
    )

    missed = client.post(
        "/admin/citas/EST001/estado",
        data={"status": "no_show"},
        follow_redirects=False,
    )
    assert missed.status_code == 303
    session.expire_all()
    assert (
        session.scalars(select(Appointment).where(Appointment.booking_code == "EST001"))
        .one()
        .status
        == "no_show"
    )

    back = client.post(
        "/admin/citas/EST001/estado",
        data={"status": "booked"},
        follow_redirects=False,
    )
    assert back.status_code == 303
    session.expire_all()
    assert (
        session.scalars(select(Appointment).where(Appointment.booking_code == "EST001"))
        .one()
        .status
        == "booked"
    )

    invalid = client.post(
        "/admin/citas/EST001/estado",
        data={"status": "inventado"},
        follow_redirects=False,
    )
    assert invalid.status_code == 422

    cancelled = client.post(
        "/admin/citas/EST002/estado",
        data={"status": "completed"},
        follow_redirects=False,
    )
    assert cancelled.status_code == 422

    missing = client.post(
        "/admin/citas/NOPE/estado",
        data={"status": "completed"},
        follow_redirects=False,
    )
    assert missing.status_code == 404

    page = client.get("/admin/agenda", params={"fecha": "2027-06-03"})
    assert page.status_code == 200
    assert "Citas del día" in page.text
    assert "EST001" in page.text
    assert "Cancelada" in page.text


def test_metrics_page_shows_real_data(client, session):
    ensure_settings(session)
    cut = create_service(session, name="Corte de pelo", duration=30, price=2500)
    barber = create_staff(session, name="Mateo Ruiz", services=(cut,))
    set_business_hours(session, barber)
    add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="MET001",
        status="completed",
        channel="chat",
    )
    add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 11, 0),
        code="MET002",
        status="booked",
        channel="whatsapp",
    )
    session.commit()
    _login_ok(client)

    page = client.get("/admin/metricas")
    assert page.status_code == 200
    assert "Métricas" in page.text
    assert "25.00" in page.text
    assert "Completadas" in page.text
    assert "Chat con IA" in page.text
    assert "WhatsApp" in page.text
    assert "Voz" not in page.text
    assert "Teléfono" not in page.text
    assert "MET002" in page.text
    assert "Ocupación" in page.text
