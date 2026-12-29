"""Pruebas del webhook de WhatsApp (fase 5) con firma real y modelos falsos.

No se llama ni a Ollama ni a la Graph API de Meta: se inyecta un
`FakeProvider` en el agente, un `FakeSender` en el procesador y la firma
`X-Hub-Signature-256` se calcula de verdad con un app secret de prueba.
"""

import hashlib
import hmac
import json
from datetime import datetime, time
from itertools import count

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.ai import agent as chat_agent
from app.booking.models import Appointment
from app.core.config import get_settings
from app.core.time import to_local
from app.main import app
from app.whatsapp import service as whatsapp_service
from app.whatsapp.client import WhatsAppClient
from app.whatsapp.router import get_processor, reset_processor
from app.whatsapp.service import (
    FALLBACK_MODEL_ERROR,
    FALLBACK_NON_TEXT,
    FALLBACK_NOT_CONFIGURED,
    MessageDeduplicator,
    WhatsAppProcessor,
    extract_messages,
    verify_signature,
)
from tests.helpers import (
    add_appointment,
    create_customer,
    create_service,
    create_staff,
    ensure_settings,
    set_business_hours,
)
from tests.test_chat import (
    FakeProvider,
    text_turn,
    tool_results,
    tool_turn,
    tool_use,
)

SECRET = "test-app-secret"
VERIFY_TOKEN = "verify-me"
DAY = "2027-06-03"  # jueves
WA_ID = "34600111222"

_ids = count(1)


# --- Ayudas -------------------------------------------------------------------


class FakeSender:
    """Sustituto del cliente de envío: apunta destinatario y texto."""

    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def send_text(self, to: str, body: str) -> str:
        self.sent.append((to, body))
        return f"wamid.out.{len(self.sent)}"


class BrokenSender:
    def send_text(self, to: str, body: str) -> str:
        raise RuntimeError("Graph API caída")


def text_message(wa_id: str, text: str, *, message_id: str | None = None) -> dict:
    return {
        "from": wa_id,
        "id": message_id or f"wamid.in.{next(_ids)}",
        "timestamp": "1780000000",
        "type": "text",
        "text": {"body": text},
    }


def webhook(payload_message: dict | None = None, *, statuses=None) -> dict:
    value: dict = {
        "messaging_product": "whatsapp",
        "metadata": {
            "display_phone_number": "15550783881",
            "phone_number_id": "106540352242922",
        },
    }
    if payload_message is not None:
        wa_id = payload_message.get("from") or payload_message.get("from_user_id") or ""
        value["contacts"] = [{"profile": {"name": "Lucía"}, "wa_id": wa_id}]
        value["messages"] = [payload_message]
    if statuses is not None:
        value["statuses"] = statuses
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_ID",
                "changes": [{"field": "messages", "value": value}],
            }
        ],
    }


def sign(body: bytes, secret: str = SECRET) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def post(client: TestClient, payload: dict, *, signature: str | None = "auto"):
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if signature == "auto":
        headers["X-Hub-Signature-256"] = sign(body)
    elif signature is not None:
        headers["X-Hub-Signature-256"] = signature
    return client.post("/webhooks/whatsapp", content=body, headers=headers)


def _seed_agenda(session):
    """Servicio de 30 min, un barbero y horario de mañana el jueves."""
    ensure_settings(session, slot_minutes=30)
    cut = create_service(session, name="Corte de pelo", duration=30, price=1800)
    barber = create_staff(session, name="Mateo Ruiz", services=(cut,))
    set_business_hours(session, barber, days=(3,), start=time(9, 0), end=time(13, 0))
    session.commit()
    return cut, barber


# --- Fixtures -----------------------------------------------------------------


@pytest.fixture()
def whatsapp_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_app_secret", SECRET)
    monkeypatch.setattr(settings, "whatsapp_verify_token", VERIFY_TOKEN)
    return settings


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_processor, None)


@pytest.fixture()
def install(engine, whatsapp_settings):
    """Instala un procesador de WhatsApp con modelo y envío falsos."""
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    def _install(*responses, sender=None, agent_none=False, rate_limit=None):
        fake = FakeProvider(responses)
        agent = (
            None
            if agent_none
            else chat_agent.ChatAgent(
                fake,
                chat_agent.ConversationStore(max_messages=40, ttl_seconds=3600),
                channel="whatsapp",
            )
        )
        fake_sender = sender if sender is not None else FakeSender()
        processor = WhatsAppProcessor(
            agent=agent,
            sender=fake_sender,
            session_factory=maker,
            dedupe=MessageDeduplicator(ttl_seconds=3600, max_items=100),
            rate_limit=rate_limit,
            rate_window=600,
        )
        app.dependency_overrides[get_processor] = lambda: processor
        return fake, fake_sender, processor

    return _install


# --- Verificación del webhook (GET) ------------------------------------------


def test_webhook_verification_handshake(client, whatsapp_settings):
    ok = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "challenge-123",
        },
    )
    assert ok.status_code == 200
    assert ok.text == "challenge-123"

    bad_token = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "otro",
            "hub.challenge": "challenge-123",
        },
    )
    assert bad_token.status_code == 403

    bad_mode = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "unsubscribe",
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "x",
        },
    )
    assert bad_mode.status_code == 403

    whatsapp_settings.whatsapp_verify_token = ""
    unset = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "x"},
    )
    assert unset.status_code == 403


# --- Firma y cuerpo del webhook (POST) ---------------------------------------


def test_verify_signature_helper():
    body = b'{"hola":"mundo"}'
    valid = sign(body)
    assert verify_signature(SECRET, body, valid) is True
    assert verify_signature(SECRET, body, valid.upper()) is False
    assert verify_signature(SECRET, b"otro cuerpo", valid) is False
    assert verify_signature("otro-secreto", body, valid) is False
    assert verify_signature(SECRET, body, None) is False
    assert verify_signature(SECRET, body, "abc") is False
    assert verify_signature("", body, sign(body, "")) is False


def test_post_requires_valid_signature(client, install):
    fake, sender, _ = install()
    payload = webhook(text_message(WA_ID, "hola"))

    assert post(client, payload, signature=None).status_code == 403
    assert post(client, payload, signature="sha256=" + "0" * 64).status_code == 403
    assert post(client, payload, signature="sha1=abc").status_code == 403
    assert fake.requests == []
    assert sender.sent == []


def test_post_rejected_when_app_secret_not_configured(
    client, install, whatsapp_settings, monkeypatch
):
    fake, sender, _ = install()
    monkeypatch.setattr(whatsapp_settings, "whatsapp_app_secret", "")
    body = json.dumps(webhook(text_message(WA_ID, "hola"))).encode("utf-8")
    response = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sign(body, ""),
        },
    )
    assert response.status_code == 403
    assert fake.requests == []
    assert sender.sent == []


def test_post_rejects_invalid_json_with_valid_signature(client, install):
    install()
    body = b"{esto no es json"
    response = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sign(body),
        },
    )
    assert response.status_code == 400

    body = b"[]"
    response = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sign(body),
        },
    )
    assert response.status_code == 400


# --- Respuesta, deduplicación y contexto -------------------------------------


def test_signed_text_message_is_answered_with_ai_disclaimer(client, install):
    fake, sender, _ = install(text_turn("Puedo ayudarte con tu cita."))

    response = post(client, webhook(text_message(WA_ID, "Hola")))

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert len(sender.sent) == 1
    to, body = sender.sent[0]
    assert to == WA_ID
    assert body.startswith("Hola, soy la asistente virtual de Barbería Norte (una IA).")
    assert "Puedo ayudarte con tu cita." in body
    assert len(fake.requests) == 1


def test_duplicate_message_id_is_ignored(client, install):
    fake, sender, _ = install(text_turn("Hola."))
    payload = webhook(text_message(WA_ID, "hola", message_id="wamid.repetido"))

    assert post(client, payload).status_code == 200
    assert post(client, payload).status_code == 200  # reintento de Meta

    assert len(fake.requests) == 1
    assert len(sender.sent) == 1


def test_conversation_context_is_kept_per_number(client, install):
    fake, sender, _ = install(
        text_turn("Respuesta A1"),
        text_turn("Respuesta B1"),
        text_turn("Respuesta A2"),
    )

    post(client, webhook(text_message("34600000001", "hola A")))
    post(client, webhook(text_message("34600000002", "hola B")))
    post(client, webhook(text_message("34600000001", "otra vez A")))

    assert fake.requests[0]["messages"] == [{"role": "user", "content": "hola A"}]
    assert fake.requests[1]["messages"] == [{"role": "user", "content": "hola B"}]
    third = fake.requests[2]["messages"]
    assert [message["role"] for message in third] == ["user", "assistant", "user"]
    assert third[0]["content"] == "hola A"
    assert third[2]["content"] == "otra vez A"

    # El aviso de IA se antepone en el primer mensaje de cada número, no en el resto.
    assert "una IA" in sender.sent[0][1]
    assert "una IA" in sender.sent[1][1]
    assert sender.sent[2] == ("34600000001", "Respuesta A2")


# --- Reservar y cancelar desde WhatsApp ---------------------------------------


def test_booking_from_whatsapp_after_confirmation_has_whatsapp_channel(
    client, install, session
):
    cut, barber = _seed_agenda(session)
    fake, sender, _ = install(
        tool_turn(tool_use("check_availability", service_id=cut.id, date=DAY)),
        text_turn("Tengo hueco a las 10:00 con Mateo Ruiz. ¿Te lo reservo?"),
        tool_turn(
            tool_use(
                "create_booking",
                service_id=cut.id,
                staff_id=barber.id,
                date=DAY,
                time="10:00",
                name="Lucía Fernández",
                phone="600 111 222",
            )
        ),
        text_turn("Hecho, tu cita está reservada."),
    )

    first = post(
        client, webhook(text_message(WA_ID, "Quiero un corte el jueves a las 10"))
    )
    assert first.status_code == 200
    assert "una IA" in sender.sent[0][1]

    second = post(client, webhook(text_message(WA_ID, "Sí")))
    assert second.status_code == 200
    assert sender.sent[-1] == (WA_ID, "Hecho, tu cita está reservada.")

    availability = tool_results(fake.requests[1])[0]
    assert availability["is_error"] is False
    assert "10:00 con Mateo Ruiz" in availability["content"]

    assert session.scalar(select(func.count()).select_from(Appointment)) == 1
    appointment = session.scalars(select(Appointment)).one()
    assert appointment.channel == "whatsapp"
    assert appointment.status == "booked"
    assert appointment.customer.phone == "+34600111222"
    assert appointment.staff_id == barber.id
    assert to_local(appointment.starts_at) == datetime(2027, 6, 3, 10, 0)

    booking = tool_results(fake.requests[3])[0]
    assert booking["is_error"] is False
    assert f"Código de reserva: {appointment.booking_code}" in booking["content"]


def test_booking_without_confirmation_is_blocked_on_whatsapp(client, install, session):
    cut, barber = _seed_agenda(session)
    fake, sender, _ = install(
        tool_turn(
            tool_use(
                "create_booking",
                service_id=cut.id,
                staff_id=barber.id,
                date=DAY,
                time="10:00",
                name="Lucía Fernández",
                phone="600 111 222",
            )
        ),
        text_turn("¿Me confirmas la cita a las 10:00?"),
    )

    response = post(
        client, webhook(text_message(WA_ID, "Quiero un corte el jueves a las 10"))
    )

    assert response.status_code == 200
    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is True
    assert "no ha confirmado" in result["content"]
    assert session.scalar(select(func.count()).select_from(Appointment)) == 0
    assert sender.sent[-1][1].endswith("¿Me confirmas la cita a las 10:00?")


def test_cancel_from_whatsapp_checks_identity_then_cancels(client, install, session):
    cut, barber = _seed_agenda(session)
    customer = create_customer(session, name="Lucía", phone="+34600111222")
    appointment = add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="ABC123",
        customer=customer,
    )
    session.commit()
    appointment_id = appointment.id

    fake, sender, _ = install(
        tool_turn(
            tool_use("cancel_booking", booking_code="ABC123", phone="600 000 000")
        ),
        text_turn("Ese teléfono no coincide con el de la cita."),
        tool_turn(
            tool_use("cancel_booking", booking_code="ABC123", phone="600 111 222")
        ),
        text_turn("Cancelada, hasta pronto."),
    )

    post(
        client,
        webhook(text_message(WA_ID, "Sí, cancela mi cita ABC123 con el 600 000 000")),
    )
    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is True
    assert "El teléfono no coincide" in result["content"]
    session.expire_all()
    assert session.get(Appointment, appointment_id).status == "booked"

    post(client, webhook(text_message(WA_ID, "Sí, mi teléfono es el 600 111 222")))
    result = tool_results(fake.requests[3])[0]
    assert result["is_error"] is False
    assert "cancelada" in result["content"].lower()
    session.expire_all()
    assert session.get(Appointment, appointment_id).status == "cancelled"
    assert sender.sent[-1] == (WA_ID, "Cancelada, hasta pronto.")


# --- Casos límite -------------------------------------------------------------


def test_non_text_message_gets_friendly_reply_without_model(client, install):
    fake, sender, _ = install()
    image = {
        "from": WA_ID,
        "id": "wamid.img.1",
        "timestamp": "1780000000",
        "type": "image",
        "image": {"id": "media-1", "mime_type": "image/jpeg"},
    }

    response = post(client, webhook(image))

    assert response.status_code == 200
    assert fake.requests == []
    assert sender.sent == [(WA_ID, FALLBACK_NON_TEXT)]


def test_status_updates_and_other_objects_are_ignored(client, install):
    fake, sender, _ = install()
    status_payload = webhook(
        statuses=[
            {
                "id": "wamid.out.1",
                "status": "delivered",
                "timestamp": "1780000001",
                "recipient_id": WA_ID,
            }
        ]
    )

    assert post(client, status_payload).status_code == 200
    assert post(client, {"object": "page", "entry": []}).status_code == 200
    assert (
        post(client, {"object": "whatsapp_business_account", "entry": []}).status_code
        == 200
    )
    assert fake.requests == []
    assert sender.sent == []


def test_rate_limit_per_number_skips_extra_messages(client, install):
    fake, sender, _ = install(text_turn("uno"), text_turn("dos"), rate_limit=2)

    for text in ("uno", "dos", "tres"):
        assert post(client, webhook(text_message(WA_ID, text))).status_code == 200

    assert len(fake.requests) == 2
    assert len(sender.sent) == 2


def test_missing_api_key_sends_fallback_without_model(client, install):
    fake, sender, _ = install(agent_none=True)

    assert post(client, webhook(text_message(WA_ID, "hola"))).status_code == 200

    assert fake.requests == []
    assert sender.sent == [(WA_ID, FALLBACK_NOT_CONFIGURED)]


def test_model_failure_sends_fallback_and_keeps_history_clean(client, install):
    fake, sender, _ = install(RuntimeError("boom"), text_turn("Hola de nuevo."))

    post(client, webhook(text_message(WA_ID, "quiero una cita")))
    assert sender.sent[0] == (WA_ID, FALLBACK_MODEL_ERROR)
    assert "boom" not in sender.sent[0][1]

    post(client, webhook(text_message(WA_ID, "hola")))
    assert "Hola de nuevo." in sender.sent[1][1]
    assert fake.requests[1]["messages"] == [{"role": "user", "content": "hola"}]


def test_sender_failure_does_not_break_webhook(client, install):
    fake, _, _ = install(text_turn("Hola."), sender=BrokenSender())

    response = post(client, webhook(text_message(WA_ID, "hola")))

    assert response.status_code == 200
    assert len(fake.requests) == 1


def test_extract_messages_accepts_bsuid_and_ignores_malformed():
    bsuid_message = {
        "from_user_id": "US.13491208655302741918",
        "id": "wamid.b1",
        "timestamp": "1",
        "type": "text",
        "text": {"body": "  hola \n  mundo "},
    }
    messages = extract_messages(webhook(bsuid_message))
    assert len(messages) == 1
    assert messages[0].wa_id == "US.13491208655302741918"
    assert messages[0].text == "hola mundo"
    assert extract_messages({}) == []
    assert (
        extract_messages({"object": "whatsapp_business_account", "entry": [None, 3]})
        == []
    )
    weird = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [None, {"id": "sin-remitente"}],
                        },
                    },
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": WA_ID,
                                    "id": "m1",
                                    "type": "text",
                                    "text": {"body": "   "},
                                }
                            ],
                        },
                    },
                ]
            }
        ],
    }
    result = extract_messages(weird)
    assert len(result) == 1
    assert result[0].text is None  # texto en blanco: no se llama al modelo


def test_deduplicator_ttl_and_capacity(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(whatsapp_service.time, "monotonic", lambda: clock[0])
    dedupe = MessageDeduplicator(ttl_seconds=60, max_items=2)

    assert dedupe.is_duplicate("m1") is False
    assert dedupe.is_duplicate("m1") is True
    assert dedupe.is_duplicate("m2") is False
    assert dedupe.is_duplicate("m3") is False  # expulsa m1 (el más antiguo)
    assert dedupe.is_duplicate("m1") is False  # ya no lo recuerda
    assert dedupe.is_duplicate("") is False  # sin id no se deduplica

    clock[0] += 61
    assert dedupe.is_duplicate("m3") is False


# --- Cliente de envío y montaje -----------------------------------------------


def test_whatsapp_client_posts_text_message():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.out.1"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = WhatsAppClient(
        access_token="tok",
        phone_number_id="123456",
        api_version="v27.0",
        http_client=http,
    )

    assert client.send_text("34600111222", "Hola") == "wamid.out.1"
    assert captured["method"] == "POST"
    assert captured["url"] == ("https://graph.facebook.com/v27.0/123456/messages")
    assert captured["auth"] == "Bearer tok"
    assert captured["json"] == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "type": "text",
        "to": "34600111222",
        "text": {"preview_url": False, "body": "Hola"},
    }


def test_whatsapp_client_uses_recipient_for_bsuid():
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": "wamid.out.1"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = WhatsAppClient(
        access_token="tok", phone_number_id="123456", http_client=http
    )

    client.send_text("US.13491208655302741918", "Hola")

    assert captured[0]["recipient"] == "US.13491208655302741918"
    assert "to" not in captured[0]


def test_whatsapp_client_splits_long_messages_and_raises_on_http_error():
    bodies: list[str] = []
    status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        bodies.append(payload["text"]["body"])
        if status["code"] != 200:
            return httpx.Response(status["code"], json={"error": {"message": "x"}})
        return httpx.Response(200, json={"messages": [{"id": f"wamid.{len(bodies)}"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = WhatsAppClient(
        access_token="tok", phone_number_id="123456", http_client=http
    )

    assert client.send_text("34600111222", "a" * 5000) == "wamid.2"
    assert [len(body) for body in bodies] == [4000, 1000]

    status["code"] = 400
    with pytest.raises(httpx.HTTPStatusError):
        client.send_text("34600111222", "Hola")


def test_get_processor_without_credentials_is_inert(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "whatsapp_access_token", "")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "")
    reset_processor()
    try:
        processor = get_processor()
        assert processor.agent is None
        assert processor.sender is None
    finally:
        reset_processor()


def test_get_processor_builds_whatsapp_channel_agent_and_sender(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "whatsapp_access_token", "tok-test")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "1234567890")
    reset_processor()
    try:
        processor = get_processor()
        assert isinstance(processor.agent, chat_agent.ChatAgent)
        assert processor.agent.channel == "whatsapp"
        assert isinstance(processor.agent._provider, chat_agent.OllamaProvider)
        assert isinstance(processor.sender, WhatsAppClient)
        assert processor.sender.url == (
            "https://graph.facebook.com/v27.0/1234567890/messages"
        )
        processor.sender.close()
    finally:
        reset_processor()
