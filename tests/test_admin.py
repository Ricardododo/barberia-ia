"""Pruebas del panel admin (fase 3): login, agenda por barbero y servicios."""

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.catalog.models import Service, TimeOff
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
        data={"name": "Macho rapado", "duration": "20", "price": "13.50"},
        follow_redirects=False,
    )
    assert created.status_code == 303

    service = session.scalars(select(Service)).one()
    assert service.name == "Macho rapado"
    assert service.duration_minutes == 20
    assert service.price_cents == 1350  # el formulario va en euros
    assert service.is_active

    page = client.get("/admin/servicios")
    assert "Macho rapado" in page.text

    updated = client.post(
        f"/admin/servicios/{service.id}",
        data={"name": "Macho", "duration": "25", "price": "12"},
        follow_redirects=False,
    )
    assert updated.status_code == 303

    session.refresh(service)
    assert service.name == "Macho"
    assert service.duration_minutes == 25
    assert service.price_cents == 1200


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
