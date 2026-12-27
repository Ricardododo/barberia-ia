"""Pruebas de automatización (fase 8): emails, recordatorios y planificador."""

import json
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.ai import tools
from app.automation import emails, notifications, reminders, scheduler
from app.automation.emails import EmailClient
from app.booking.models import Appointment
from app.core.config import get_settings
from app.core.db import get_session
from app.core.time import to_utc
from app.main import app
from app.whatsapp.client import WhatsAppClient
from tests.helpers import (
    add_appointment,
    create_customer,
    create_service,
    create_staff,
    ensure_settings,
    set_business_hours,
)


class FakeEmailClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[dict] = []
        self.closed = False

    def send(self, *, to: str, subject: str, text: str) -> str:
        if self.fail:
            raise RuntimeError("fallo de email")
        self.sent.append({"to": to, "subject": subject, "text": text})
        return "re_fake"

    def close(self) -> None:
        self.closed = True


class FakeWhatsAppClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[dict] = []

    def send_template(
        self, to: str, *, name: str, language: str = "es", body_params=()
    ) -> str:
        if self.fail:
            raise RuntimeError("fallo de WhatsApp")
        self.calls.append(
            {
                "to": to,
                "name": name,
                "language": language,
                "body_params": list(body_params),
            }
        )
        return "wamid_fake"


def _shop(session):
    ensure_settings(session)
    cut = create_service(session, name="Corte de pelo", duration=30)
    person = create_staff(session, name="Mateo Ruiz", services=(cut,))
    return cut, person


def _customer(session, *, name="Lucía Fernández", phone="+34600111222", email=None):
    customer = create_customer(session, name=name, phone=phone)
    customer.email = email
    session.flush()
    return customer


# --- Emails con Resend -------------------------------------------------------


def test_email_client_calls_resend_api():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "re_123"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = EmailClient(
        api_key="re_test",
        sender="Barbería Norte <reservas@example.com>",
        http_client=http,
    )
    result = client.send(to="lucia@example.com", subject="Cita confirmada", text="Hola")
    http.close()

    assert result == "re_123"
    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["auth"] == "Bearer re_test"
    assert captured["body"] == {
        "from": "Barbería Norte <reservas@example.com>",
        "to": ["lucia@example.com"],
        "subject": "Cita confirmada",
        "text": "Hola",
    }


def test_build_email_client_requires_key(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "resend_api_key", "")
    assert emails.build_email_client() is None
    monkeypatch.setattr(settings, "resend_api_key", "re_test")
    client = emails.build_email_client()
    assert client is not None
    client.close()


def test_render_email_for_each_event(session):
    cut, person = _shop(session)
    customer = _customer(session, email="lucia@example.com")
    appt = add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="AUT001",
        customer=customer,
    )

    for kind, subject_part in [
        ("confirmation", "Cita confirmada"),
        ("reschedule", "Cita cambiada"),
        ("cancellation", "Cita cancelada"),
        ("reminder", "Recordatorio de tu cita"),
    ]:
        message = emails.render_email(kind, appt)
        assert subject_part in message.subject
        assert "AUT001" in message.subject
        assert "Hola Lucía:" in message.text
        assert "Servicio: Corte de pelo" in message.text
        assert "Barbero: Mateo Ruiz" in message.text
        assert "jueves 03/06/2027 a las 10:00" in message.text
        assert "Código de reserva: AUT001" in message.text

    assert "/cita" in emails.render_email("confirmation", appt).text
    assert "El hueco queda libre" in emails.render_email("cancellation", appt).text
    with pytest.raises(ValueError):
        emails.render_email("otro", appt)


def test_notify_booking_event_is_best_effort(session, monkeypatch):
    settings = get_settings()
    cut, person = _shop(session)
    customer = _customer(session, email="lucia@example.com")
    appt = add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="NOT001",
        customer=customer,
    )

    monkeypatch.setattr(settings, "resend_api_key", "")
    assert notifications.notify_booking_event(appt, "confirmation") is False

    fake = FakeEmailClient()
    monkeypatch.setattr(settings, "resend_api_key", "re_test")
    monkeypatch.setattr(emails, "build_email_client", lambda: fake)
    assert notifications.notify_booking_event(appt, "confirmation") is True
    assert len(fake.sent) == 1
    assert fake.sent[0]["to"] == "lucia@example.com"
    assert "NOT001" in fake.sent[0]["subject"]
    assert fake.closed is True

    failing = FakeEmailClient(fail=True)
    monkeypatch.setattr(emails, "build_email_client", lambda: failing)
    assert notifications.notify_booking_event(appt, "cancellation") is False
    assert failing.closed is True

    no_email = _customer(session, name="Sin Correo", phone="+34600999888", email=None)
    appt2 = add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 11, 0),
        code="NOT002",
        customer=no_email,
    )
    monkeypatch.setattr(emails, "build_email_client", lambda: fake)
    assert notifications.notify_booking_event(appt2, "confirmation") is False


def test_tools_create_booking_notifies_confirmation(session, monkeypatch):
    cut, person = _shop(session)
    set_business_hours(session, person)
    session.commit()
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        notifications,
        "notify_booking_event",
        lambda appt, kind: calls.append((appt.booking_code, kind)) or True,
    )

    content, is_error = tools.dispatch(
        "create_booking",
        {
            "service_id": cut.id,
            "staff_id": person.id,
            "date": "2027-06-03",
            "time": "10:00",
            "name": "Cliente Chat",
            "phone": "+34600111222",
            "email": "cliente@example.com",
        },
        session=session,
        last_user_text="sí",
        channel="chat",
    )

    assert is_error is False
    assert "Cita creada" in content
    assert len(calls) == 1
    assert calls[0][1] == "confirmation"


def test_web_reservation_notifies_confirmation(engine, session, monkeypatch):
    cut, person = _shop(session)
    set_business_hours(session, person)
    session.commit()
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        notifications,
        "notify_booking_event",
        lambda appt, kind: calls.append((appt.booking_code, kind)) or True,
    )
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_session():
        with maker() as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_get_session
    try:
        with TestClient(app) as client:
            response = client.post(
                "/reservar",
                data={
                    "service_id": str(cut.id),
                    "staff_id": str(person.id),
                    "day": "2027-06-03",
                    "slot": (
                        f"{person.id}|{to_utc(datetime(2027, 6, 3, 10, 0)).isoformat()}"
                    ),
                    "name": "Cliente Web",
                    "phone": "600 111 222",
                    "email": "web@example.com",
                },
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 303
    assert len(calls) == 1
    assert calls[0][1] == "confirmation"


# --- Recordatorios -----------------------------------------------------------


def test_process_reminders_sends_once(session, monkeypatch):
    monkeypatch.setattr(
        get_settings(), "whatsapp_reminder_template", "recordatorio_cita"
    )
    monkeypatch.setattr(get_settings(), "whatsapp_reminder_lang", "es")
    cut, person = _shop(session)
    customer = _customer(session, email="lucia@example.com")
    appt = add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="REM001",
        customer=customer,
    )
    session.commit()
    now = to_utc(datetime(2027, 6, 2, 12, 0))
    fake_email = FakeEmailClient()
    fake_wa = FakeWhatsAppClient()

    results = reminders.process_reminders(
        session, email_client=fake_email, whatsapp_client=fake_wa, now=now
    )
    session.commit()

    assert len(results) == 1
    assert results[0].booking_code == "REM001"
    assert results[0].email_sent is True
    assert results[0].whatsapp_sent is True
    assert fake_email.sent[0]["to"] == "lucia@example.com"
    assert "REM001" in fake_email.sent[0]["subject"]
    assert fake_wa.calls == [
        {
            "to": "+34600111222",
            "name": "recordatorio_cita",
            "language": "es",
            "body_params": [
                "Lucía Fernández",
                "Corte de pelo",
                "03/06/2027 10:00",
                "Mateo Ruiz",
                "REM001",
            ],
        }
    ]
    session.refresh(appt)
    assert appt.reminder_sent_at == now

    # Segunda pasada: ya está marcada, no se repite.
    assert (
        reminders.process_reminders(
            session,
            email_client=fake_email,
            whatsapp_client=fake_wa,
            now=now + timedelta(hours=1),
        )
        == []
    )
    assert len(fake_email.sent) == 1
    assert len(fake_wa.calls) == 1
    assert reminders.due_appointments(session, now=now, hours_before=24) == []


def test_process_reminders_skips_non_due_and_inactive(session, monkeypatch):
    monkeypatch.setattr(
        get_settings(), "whatsapp_reminder_template", "recordatorio_cita"
    )
    cut, person = _shop(session)
    now = to_utc(datetime(2027, 6, 3, 9, 30))
    quotes = [
        (datetime(2027, 6, 3, 8, 0), "SK001", "booked"),  # ya pasó
        (datetime(2027, 6, 3, 10, 0), "SK002", "cancelled"),
        (datetime(2027, 6, 3, 11, 0), "SK003", "completed"),
        (datetime(2027, 6, 3, 12, 0), "SK004", "no_show"),
        (datetime(2027, 6, 5, 10, 0), "SK005", "booked"),  # fuera de 24 h
    ]
    for starts_local, code, status in quotes:
        add_appointment(
            session,
            staff=person,
            service=cut,
            starts_local=starts_local,
            code=code,
            status=status,
        )
    session.commit()
    fake_email = FakeEmailClient()
    fake_wa = FakeWhatsAppClient()

    results = reminders.process_reminders(
        session, email_client=fake_email, whatsapp_client=fake_wa, now=now
    )

    assert results == []
    assert fake_email.sent == []
    assert fake_wa.calls == []
    assert all(
        appt.reminder_sent_at is None for appt in session.scalars(select(Appointment))
    )


def test_process_reminders_marks_when_one_channel_fails(session):
    cut, person = _shop(session)
    customer = _customer(session, email="c1@example.com")
    appt = add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 9, 0),
        code="CH001",
        customer=customer,
    )
    session.commit()
    now = to_utc(datetime(2027, 6, 2, 12, 0))
    fake_wa = FakeWhatsAppClient()

    results = reminders.process_reminders(
        session,
        email_client=FakeEmailClient(fail=True),
        whatsapp_client=fake_wa,
        now=now,
        template_name="recordatorio_cita",
    )
    session.commit()

    assert len(results) == 1
    assert results[0].email_sent is False
    assert results[0].whatsapp_sent is True
    assert len(fake_wa.calls) == 1
    session.refresh(appt)
    assert appt.reminder_sent_at == now


def test_process_reminders_does_not_mark_when_nothing_sent(session):
    cut, person = _shop(session)
    customer = _customer(session, email=None)
    appt = add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 9, 0),
        code="CH002",
        customer=customer,
    )
    session.commit()
    now = to_utc(datetime(2027, 6, 2, 12, 0))

    assert (
        reminders.process_reminders(
            session, email_client=None, whatsapp_client=None, now=now
        )
        == []
    )
    session.refresh(appt)
    assert appt.reminder_sent_at is None

    failing = FakeWhatsAppClient(fail=True)
    assert (
        reminders.process_reminders(
            session,
            email_client=None,
            whatsapp_client=failing,
            now=now,
            template_name="recordatorio_cita",
        )
        == []
    )
    session.refresh(appt)
    assert appt.reminder_sent_at is None

    # Sin plantilla aprobada no se intenta WhatsApp.
    fake_wa = FakeWhatsAppClient()
    assert (
        reminders.process_reminders(
            session,
            email_client=None,
            whatsapp_client=fake_wa,
            now=now,
            template_name="",
        )
        == []
    )
    assert fake_wa.calls == []
    session.refresh(appt)
    assert appt.reminder_sent_at is None


def test_process_reminders_without_template_only_email(session):
    cut, person = _shop(session)
    customer = _customer(session, email="lucia@example.com")
    add_appointment(
        session,
        staff=person,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="REM002",
        customer=customer,
    )
    session.commit()
    now = to_utc(datetime(2027, 6, 2, 12, 0))
    fake_email = FakeEmailClient()
    fake_wa = FakeWhatsAppClient()

    results = reminders.process_reminders(
        session,
        email_client=fake_email,
        whatsapp_client=fake_wa,
        now=now,
        template_name="",
    )

    assert len(results) == 1
    assert results[0].email_sent is True
    assert results[0].whatsapp_sent is False
    assert len(fake_email.sent) == 1
    assert fake_wa.calls == []


# --- Plantilla de WhatsApp ---------------------------------------------------


def test_whatsapp_client_send_template_payload():
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = WhatsAppClient(access_token="tok", phone_number_id="123", http_client=http)
    result = client.send_template(
        "+34600111222",
        name="recordatorio_cita",
        language="es",
        body_params=["Lucía", "Corte"],
    )
    assert result == "wamid.1"
    assert client.url == "https://graph.facebook.com/v27.0/123/messages"
    payload = captured[0]
    assert payload == {
        "messaging_product": "whatsapp",
        "to": "+34600111222",
        "type": "template",
        "template": {
            "name": "recordatorio_cita",
            "language": {"code": "es"},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": "Lucía"},
                        {"type": "text", "text": "Corte"},
                    ],
                }
            ],
        },
    }

    client.send_template("US.123", name="recordatorio_cita")
    assert captured[1]["recipient"] == "US.123"
    assert "to" not in captured[1]
    assert "components" not in captured[1]["template"]
    http.close()


# --- Planificador ------------------------------------------------------------


def test_create_scheduler_registers_job():
    sched = scheduler.create_scheduler(15)
    job = sched.get_job("reminders")
    assert job is not None
    assert job.trigger.interval == timedelta(minutes=15)
    sched.remove_all_jobs()


def test_start_scheduler_respects_flag_and_stops(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(scheduler, "_scheduler", None)
    monkeypatch.setattr(settings, "reminder_scheduler_enabled", False)
    assert scheduler.start_scheduler() is None
    assert scheduler._scheduler is None

    monkeypatch.setattr(settings, "reminder_scheduler_enabled", True)
    monkeypatch.setattr(settings, "reminder_interval_minutes", 30)
    sched = scheduler.start_scheduler()
    try:
        assert sched is not None
        assert sched.running
        assert sched.get_job("reminders") is not None
    finally:
        scheduler.stop_scheduler()
    assert scheduler._scheduler is None
