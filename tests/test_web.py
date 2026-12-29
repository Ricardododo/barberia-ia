"""Pruebas de la reserva web (fase 2): reservar, cambiar y cancelar."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.booking.models import Appointment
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
DAY_ISO = DAY.isoformat()


@pytest.fixture()
def client(engine, session):
    """Cliente web con sesión propia por petición (como en producción)."""
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_session():
        with maker() as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def shop(session):
    """Un servicio de 30 min con un barbero de 9:00 a 17:00 (L-V)."""
    ensure_settings(session, slot_minutes=30)
    cut = create_service(session, name="Corte de pelo", duration=30)
    barber = create_staff(session, name="Mateo Ruiz", services=(cut,))
    set_business_hours(session, barber)
    session.commit()
    return cut, barber


def _slot_value(staff_id: int, local_start: datetime) -> str:
    """Valor de radio como lo genera el formulario: staff|utc_iso."""
    return f"{staff_id}|{to_utc(local_start).isoformat()}"


def _booking_form(cut, barber, **overrides) -> dict:
    form = {
        "service_id": str(cut.id),
        "staff_id": str(barber.id),
        "day": DAY_ISO,
        "slot": _slot_value(barber.id, datetime(2027, 6, 3, 9, 0)),
        "name": "Cliente Web",
        "phone": "600 111 222",
        "email": "web@example.com",
    }
    form.update(overrides)
    return form


def _post(client, url, **kwargs):
    """POST sin seguir la redirección (queremos ver el 303)."""
    kwargs.setdefault("follow_redirects", False)
    return client.post(url, **kwargs)


def _appointments(session) -> list[Appointment]:
    return list(session.scalars(select(Appointment)))


# --- Páginas ---------------------------------------------------------------


def test_home_lists_services(client, shop, session):
    cut, _ = shop
    cut.description = "Corte a tijera con acabado natural."
    session.commit()
    response = client.get("/")
    assert response.status_code == 200
    assert "Corte de pelo" in response.text
    assert f"/reservar?service_id={cut.id}" in response.text
    assert "Corte a tijera con acabado natural." in response.text
    assert "Mateo Ruiz" in response.text
    assert "Reservar cita" in response.text
    assert "Hablar con la IA" in response.text


def test_home_shows_public_whatsapp_buttons_when_configured(client, shop, monkeypatch):
    monkeypatch.setattr(get_settings(), "whatsapp_public_phone", "34600111222")

    page = client.get("/")
    assert "https://wa.me/34600111222?text=" in page.text
    assert "WhatsApp" in page.text

    reservar = client.get(f"/reservar?service_id={shop[0].id}")
    assert "Escribir por WhatsApp" in reservar.text
    assert "Hablar con la IA" in reservar.text

    chat = client.get("/chat")
    assert "Escribir por WhatsApp" in chat.text


def test_whatsapp_buttons_are_hidden_without_public_phone(client, shop, monkeypatch):
    monkeypatch.setattr(get_settings(), "whatsapp_public_phone", "")

    assert "wa.me" not in client.get("/").text
    assert (
        "Escribir por WhatsApp"
        not in client.get(f"/reservar?service_id={shop[0].id}").text
    )


def test_reservar_form_shows_staff_and_slot_area(client, shop):
    _, barber = shop
    response = client.get(f"/reservar?service_id={shop[0].id}")
    assert response.status_code == 200
    assert "Mateo Ruiz" in response.text
    assert 'id="huecos"' in response.text


def test_unknown_service_redirects_home(client):
    response = client.get("/reservar?service_id=999", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_huecos_partial_returns_times(client, shop):
    cut, barber = shop
    response = client.get("/huecos", params={"service_id": cut.id, "day": DAY_ISO})
    assert response.status_code == 200
    assert "09:00" in response.text
    assert _slot_value(barber.id, datetime(2027, 6, 3, 9, 0)) in response.text


def test_huecos_partial_empty_when_closed(client, shop):
    cut, _ = shop
    response = client.get(
        "/huecos", params={"service_id": cut.id, "day": "2027-06-06"}
    )  # domingo
    assert response.status_code == 200
    assert "No hay huecos libres" in response.text


# --- Reservar --------------------------------------------------------------


def test_booking_flow_creates_appointment(client, shop, session):
    cut, barber = shop
    response = _post(client, "/reservar", data=_booking_form(cut, barber))
    assert response.status_code == 303

    location = response.headers["location"]
    assert location.startswith("/confirmacion/")

    page = client.get(location)
    assert page.status_code == 200
    assert "Cita reservada" in page.text

    appointments = _appointments(session)
    assert len(appointments) == 1
    appointment = appointments[0]
    assert appointment.status == "booked"
    assert appointment.channel == "web"
    assert appointment.booking_code in location
    assert appointment.customer.phone == "+34600111222"  # normalizado


def test_booking_twice_same_slot_is_rejected(client, shop, session):
    cut, barber = shop
    first = _post(client, "/reservar", data=_booking_form(cut, barber))
    assert first.status_code == 303

    second = _post(client, "/reservar", data=_booking_form(cut, barber))
    assert second.status_code == 409
    assert "ya no está disponible" in second.text
    assert len(_appointments(session)) == 1


def test_booking_occupied_slot_is_rejected(client, shop, session):
    cut, barber = shop
    add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 9, 0),
        code="WEBX01",
    )
    session.commit()

    response = _post(client, "/reservar", data=_booking_form(cut, barber))
    assert response.status_code == 409
    assert len(_appointments(session)) == 1


def test_booking_invalid_phone_is_rejected(client, shop, session):
    cut, barber = shop
    response = _post(
        client, "/reservar", data=_booking_form(cut, barber, phone="no-telefono")
    )
    assert response.status_code == 422
    assert _appointments(session) == []


def test_booking_past_or_unknown_slot_is_rejected(client, shop, session):
    cut, barber = shop
    response = _post(
        client,
        "/reservar",
        data=_booking_form(
            cut, barber, slot=_slot_value(barber.id, datetime(2027, 6, 3, 7, 0))
        ),
    )
    assert response.status_code == 409
    assert _appointments(session) == []


# --- Gestionar la cita -----------------------------------------------------


def test_manage_form_renders(client):
    response = client.get("/cita")
    assert response.status_code == 200
    assert "Gestionar mi cita" in response.text


def test_manage_requires_matching_phone(client, shop, session):
    cut, barber = shop
    created = _post(client, "/reservar", data=_booking_form(cut, barber))
    code = created.headers["location"].rsplit("/", 1)[1]

    wrong = _post(client, "/cita", data={"code": code, "phone": "+34600999888"})
    assert wrong.status_code == 403
    assert "no coincide" in wrong.text

    right = _post(client, "/cita", data={"code": code, "phone": "600 111 222"})
    assert right.status_code == 200
    assert "Cambiar de hora" in right.text


def test_unknown_code_shows_404(client):
    assert client.get("/confirmacion/ZZZZ99").status_code == 404
    response = _post(client, "/cita", data={"code": "ZZZZ99", "phone": "+34600111222"})
    assert response.status_code == 404


def test_reschedule_via_web(client, shop, session):
    cut, barber = shop
    created = _post(client, "/reservar", data=_booking_form(cut, barber))
    code = created.headers["location"].rsplit("/", 1)[1]

    response = _post(
        client,
        f"/cita/{code}/cambiar",
        data={
            "phone": "600 111 222",
            "slot": _slot_value(barber.id, datetime(2027, 6, 3, 12, 0)),
        },
    )
    assert response.status_code == 303

    appointment = session.scalars(select(Appointment)).one()
    assert to_utc(datetime(2027, 6, 3, 12, 0)) == appointment.starts_at


def test_reschedule_with_wrong_phone_is_rejected(client, shop, session):
    cut, barber = shop
    created = _post(client, "/reservar", data=_booking_form(cut, barber))
    code = created.headers["location"].rsplit("/", 1)[1]

    response = _post(
        client,
        f"/cita/{code}/cambiar",
        data={
            "phone": "+34600999888",
            "slot": _slot_value(barber.id, datetime(2027, 6, 3, 12, 0)),
        },
    )
    assert response.status_code == 403

    appointment = session.scalars(select(Appointment)).one()
    assert appointment.starts_at == to_utc(datetime(2027, 6, 3, 9, 0))


def test_cancel_via_web_frees_the_slot(client, shop, session):
    cut, barber = shop
    created = _post(client, "/reservar", data=_booking_form(cut, barber))
    code = created.headers["location"].rsplit("/", 1)[1]

    wrong = _post(client, f"/cita/{code}/cancelar", data={"phone": "+34600999888"})
    assert wrong.status_code == 403
    assert session.scalars(select(Appointment)).one().status == "booked"

    right = _post(client, f"/cita/{code}/cancelar", data={"phone": "600111222"})
    assert right.status_code == 303

    assert session.scalars(select(Appointment)).one().status == "cancelled"

    # El hueco cancelado vuelve a estar libre: se puede reservar otra vez.
    again = _post(
        client,
        "/reservar",
        data=_booking_form(cut, barber, phone="+34600777666"),
    )
    assert again.status_code == 303


def test_cancelled_cannot_be_cancelled_twice(client, shop, session):
    cut, barber = shop
    created = _post(client, "/reservar", data=_booking_form(cut, barber))
    code = created.headers["location"].rsplit("/", 1)[1]

    assert (
        _post(client, f"/cita/{code}/cancelar", data={"phone": "600111222"}).status_code
        == 303
    )
    second = _post(client, f"/cita/{code}/cancelar", data={"phone": "600111222"})
    assert second.status_code == 409


# --- Concurrencia por la vía web -------------------------------------------


def test_concurrent_posts_only_one_wins(client, shop, session):
    cut, barber = shop
    form = _booking_form(cut, barber)

    def post() -> int:
        with TestClient(app) as concurrent:
            return concurrent.post(
                "/reservar", data=form, follow_redirects=False
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: post(), range(2)))

    assert sorted(statuses) == [303, 409]
    assert len(_appointments(session)) == 1
