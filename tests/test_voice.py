"""Pruebas de la voz en el navegador (fase 6) con eventos Vapi simulados.

No se llama a Vapi ni a Anthropic: se firma con el secreto compartido de
prueba, se envían eventos `tool-calls` como los de Vapi y se comprueba que
las herramientas usan la agenda real y guardan la cita con canal `voice`.
"""

import json
from datetime import UTC, datetime, time, timedelta
from itertools import count

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.ai import tools
from app.booking.models import Appointment
from app.core.config import get_settings
from app.core.time import to_local
from app.main import app
from app.voice.assistant_config import (
    FIRST_MESSAGE,
    build_assistant_config,
    create_assistant,
)
from app.voice.router import get_processor, reset_processor
from app.voice.service import (
    FALLBACK_BAD_ARGS,
    FALLBACK_DURATION,
    FALLBACK_INTERNAL,
    FALLBACK_RATE,
    VapiProcessor,
    extract_tool_calls,
    last_user_text,
    verify_secret,
)
from tests.helpers import (
    add_appointment,
    create_customer,
    create_service,
    create_staff,
    ensure_settings,
    set_business_hours,
)

SECRET = "test-vapi-secret"
PUBLIC_KEY = "public-key-test"
ASSISTANT_ID = "assistant-test"
DAY = "2027-06-03"  # jueves

_ids = count(1)


# --- Ayudas -------------------------------------------------------------------


def tool_call(call_id: str, name: str, arguments=None) -> dict:
    """Construye un elemento de `toolCallList` como el que manda Vapi."""
    if isinstance(arguments, str):
        raw = arguments
    else:
        raw = json.dumps(arguments or {})
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": raw},
    }


def vapi_event(
    *calls: dict,
    call_id: str = "call-1",
    user_text: str | None = "Sí",
    started_at: str | None = None,
    extra_messages: list[dict] | None = None,
) -> dict:
    """Evento `tool-calls` de Vapi con llamada, herramienta y transcripción."""
    messages = list(extra_messages or [])
    if user_text is not None:
        messages.append({"role": "user", "message": user_text})
    return {
        "message": {
            "type": "tool-calls",
            "call": {
                "id": call_id,
                "type": "webCall",
                "startedAt": started_at or datetime.now(UTC).isoformat(),
            },
            "toolCallList": list(calls),
            "artifact": {"messages": messages},
        }
    }


def post(
    client: TestClient,
    payload: dict,
    *,
    secret: str | None = SECRET,
    authorization: str | None = None,
):
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if secret is not None:
        headers["X-Vapi-Secret"] = secret
    if authorization is not None:
        headers["Authorization"] = authorization
    return client.post("/webhooks/vapi", content=body, headers=headers)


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
def vapi_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "vapi_public_key", PUBLIC_KEY)
    monkeypatch.setattr(settings, "vapi_assistant_id", ASSISTANT_ID)
    monkeypatch.setattr(settings, "vapi_webhook_secret", SECRET)
    monkeypatch.setattr(settings, "vapi_max_call_seconds", 300)
    monkeypatch.setattr(settings, "vapi_rate_limit", 60)
    monkeypatch.setattr(settings, "vapi_rate_window", 600)
    return settings


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_processor, None)


@pytest.fixture()
def voice(engine, vapi_settings):
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    def _install(**kwargs) -> VapiProcessor:
        processor = VapiProcessor(session_factory=maker, **kwargs)
        app.dependency_overrides[get_processor] = lambda: processor
        return processor

    yield _install
    app.dependency_overrides.pop(get_processor, None)


# --- Página de voz ------------------------------------------------------------


def test_voice_page_advises_ai_and_shows_call_button(client, vapi_settings):
    page = client.get("/voz")
    assert page.status_code == 200
    assert "una IA" in page.text  # transparencia (regla 6)
    assert 'id="voice-toggle"' in page.text
    assert f'data-public-key="{PUBLIC_KEY}"' in page.text
    assert f'data-assistant-id="{ASSISTANT_ID}"' in page.text
    assert "/static/voice.js" in page.text
    assert SECRET not in page.text  # el secreto del webhook nunca va al HTML
    assert 'href="/voz"' in client.get("/").text  # enlace en la navegación


@pytest.mark.parametrize(
    "field", ["vapi_public_key", "vapi_assistant_id", "vapi_webhook_secret"]
)
def test_voice_page_is_disabled_when_config_is_missing(
    client, vapi_settings, monkeypatch, field
):
    monkeypatch.setattr(vapi_settings, field, "")
    page = client.get("/voz")
    assert page.status_code == 200
    assert "no está configurada" in page.text
    assert 'id="voice-toggle"' not in page.text
    assert "/static/voice.js" not in page.text
    assert PUBLIC_KEY not in page.text


# --- Secreto y eventos --------------------------------------------------------


def test_verify_secret_helper():
    assert verify_secret(SECRET, SECRET) is True
    assert verify_secret(SECRET, f"  {SECRET}  ") is True
    assert verify_secret(SECRET, None, f"Bearer {SECRET}") is True
    assert verify_secret(SECRET, "otro", f"Bearer {SECRET}") is True
    assert verify_secret(SECRET, "mal") is False
    assert verify_secret(SECRET, None, "Bearer mal") is False
    assert verify_secret(SECRET, None, "Basic abc") is False
    assert verify_secret(SECRET, None, "Bearer ") is False
    assert verify_secret(SECRET, "", None) is False
    assert verify_secret(SECRET, None, None) is False
    assert verify_secret("", SECRET) is False


def test_webhook_secret_is_required_fail_closed(
    client, voice, vapi_settings, monkeypatch
):
    voice()
    payload = vapi_event(tool_call("t1", "list_services"), user_text="Hola")

    assert post(client, payload, secret=None).status_code == 403
    assert post(client, payload, secret="otro").status_code == 403
    assert (
        post(client, payload, secret=None, authorization="Bearer otro").status_code
        == 403
    )
    assert (
        post(client, payload, secret=None, authorization="Basic abc").status_code == 403
    )

    monkeypatch.setattr(vapi_settings, "vapi_webhook_secret", "")
    assert post(client, payload, secret="").status_code == 403
    assert (
        post(client, payload, secret=None, authorization="Bearer ").status_code == 403
    )


def test_webhook_accepts_header_secret_and_bearer(client, voice, session):
    _seed_agenda(session)
    voice()

    first = post(
        client,
        vapi_event(
            tool_call("t1", "list_services"),
            call_id="call-header",
            user_text="¿Qué servicios tenéis?",
        ),
    )
    assert first.status_code == 200
    result = first.json()["results"][0]
    assert result["toolCallId"] == "t1"
    assert "Corte de pelo" in result["result"]
    assert "18.00 EUR" in result["result"]

    second = post(
        client,
        vapi_event(
            tool_call("t2", "list_services"),
            call_id="call-bearer",
            user_text="¿Qué servicios tenéis?",
        ),
        secret=None,
        authorization=f"Bearer {SECRET}",
    )
    assert second.status_code == 200
    assert second.json()["results"][0]["toolCallId"] == "t2"


def test_webhook_rejects_invalid_json_and_missing_message(client, voice):
    voice()
    headers = {"X-Vapi-Secret": SECRET, "Content-Type": "application/json"}

    assert (
        client.post("/webhooks/vapi", content=b"{no", headers=headers).status_code
        == 400
    )
    assert (
        client.post("/webhooks/vapi", content=b"[]", headers=headers).status_code == 400
    )
    assert post(client, {"message": "no-es-objeto"}).status_code == 400
    assert post(client, {"otro": 1}).status_code == 400


def test_webhook_ignores_informational_events(client, voice):
    voice()
    for message in (
        {"type": "status-update", "status": "ended"},
        {"type": "end-of-call-report", "call": {"id": "call-1"}},
        {"type": "assistant.started"},
    ):
        response = post(client, {"message": message})
        assert response.status_code == 200
        assert response.json() == {"status": "ignored"}

    empty = post(
        client,
        {"message": {"type": "tool-calls", "call": {"id": "c1"}, "toolCallList": []}},
    )
    assert empty.status_code == 200
    assert empty.json() == {"results": []}


# --- Herramientas -------------------------------------------------------------


def test_tool_calls_list_services_and_availability(client, voice, session):
    cut, barber = _seed_agenda(session)
    voice()
    payload = vapi_event(
        tool_call("t1", "list_services"),
        tool_call(
            "t2",
            "check_availability",
            {"service_id": cut.id, "date": DAY},
        ),
        user_text="¿Qué servicios y huecos tenéis?",
    )

    response = post(client, payload)

    assert response.status_code == 200
    results = response.json()["results"]
    assert [item["toolCallId"] for item in results] == ["t1", "t2"]
    assert "Corte de pelo" in results[0]["result"]
    assert "09:00 con Mateo Ruiz" in results[1]["result"]
    assert f"staff_id={barber.id}" in results[1]["result"]
    # Vapi pide resultados planos, sin saltos de línea.
    assert "\n" not in results[0]["result"]
    assert "\n" not in results[1]["result"]


def test_tool_call_bad_arguments_and_unknown_tool_are_errors_http_200(client, voice):
    voice()
    payload = vapi_event(
        tool_call("t1", "list_services", "{no es json"),
        tool_call("t2", "list_services", "[1, 2]"),
        tool_call("t3", "inventar_precio"),
        user_text="Haz algo",
    )

    response = post(client, payload)

    assert response.status_code == 200
    results = response.json()["results"]
    assert results[0] == {"toolCallId": "t1", "error": FALLBACK_BAD_ARGS}
    assert results[1] == {"toolCallId": "t2", "error": FALLBACK_BAD_ARGS}
    assert results[2]["toolCallId"] == "t3"
    assert "Herramienta desconocida" in results[2]["error"]
    assert "result" not in results[2]


# --- Reservar y cancelar por voz ----------------------------------------------


def test_voice_booking_needs_confirmation_then_saves_voice_channel(
    client, voice, session
):
    cut, barber = _seed_agenda(session)
    voice()

    availability = post(
        client,
        vapi_event(
            tool_call("t1", "check_availability", {"service_id": cut.id, "date": DAY}),
            user_text="Quiero un corte el jueves a las 10",
        ),
    )
    assert availability.status_code == 200
    assert "10:00 con Mateo Ruiz" in availability.json()["results"][0]["result"]

    booking_args = {
        "service_id": cut.id,
        "staff_id": barber.id,
        "date": DAY,
        "time": "10:00",
        "name": "Lucía Fernández",
        "phone": "600 111 222",
    }
    blocked = post(
        client,
        vapi_event(
            tool_call("t2", "create_booking", booking_args),
            user_text="Quiero un corte el jueves a las 10",
            extra_messages=[
                {"role": "user", "message": "Quiero un corte el jueves a las 10"},
                {"role": "bot", "message": "¿Te lo reservo a las 10:00?"},
            ],
        ),
    )
    assert blocked.status_code == 200
    blocked_result = blocked.json()["results"][0]
    assert "no ha confirmado" in blocked_result["error"]
    assert "result" not in blocked_result
    assert session.scalar(select(func.count()).select_from(Appointment)) == 0

    confirmed = post(
        client,
        vapi_event(
            tool_call("t3", "create_booking", booking_args),
            call_id="call-2",
            user_text="Sí, reserva a las 10:00",
            extra_messages=[
                {"role": "user", "message": "Quiero un corte el jueves a las 10"},
                {"role": "bot", "message": "¿Te lo reservo a las 10:00?"},
            ],
        ),
    )
    assert confirmed.status_code == 200
    confirmed_result = confirmed.json()["results"][0]
    assert confirmed_result["toolCallId"] == "t3"
    assert "result" in confirmed_result
    assert "Cita creada con éxito" in confirmed_result["result"]
    assert "\n" not in confirmed_result["result"]

    session.expire_all()
    assert session.scalar(select(func.count()).select_from(Appointment)) == 1
    appointment = session.scalars(select(Appointment)).one()
    assert (
        f"Código de reserva: {appointment.booking_code}" in confirmed_result["result"]
    )
    assert appointment.channel == "voice"
    assert appointment.status == "booked"
    assert appointment.customer.phone == "+34600111222"
    assert appointment.staff_id == barber.id
    assert to_local(appointment.starts_at) == datetime(2027, 6, 3, 10, 0)


def test_voice_cancel_checks_identity(client, voice, session):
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
    voice()

    wrong = post(
        client,
        vapi_event(
            tool_call(
                "t1",
                "cancel_booking",
                {"booking_code": "ABC123", "phone": "600 000 000"},
            ),
            user_text="Sí, cancela mi cita ABC123",
        ),
    )
    assert wrong.status_code == 200
    assert "El teléfono no coincide" in wrong.json()["results"][0]["error"]
    session.expire_all()
    assert session.get(Appointment, appointment_id).status == "booked"

    right = post(
        client,
        vapi_event(
            tool_call(
                "t2",
                "cancel_booking",
                {"booking_code": "ABC123", "phone": "600 111 222"},
            ),
            call_id="call-2",
            user_text="Sí, mi teléfono es el 600 111 222",
        ),
    )
    assert right.status_code == 200
    assert "cancelada" in right.json()["results"][0]["result"].lower()
    session.expire_all()
    assert session.get(Appointment, appointment_id).status == "cancelled"


# --- Límites de uso -----------------------------------------------------------


def test_voice_call_duration_limit(client, voice, session):
    cut, barber = _seed_agenda(session)
    voice(max_call_seconds=60)

    old_start = (datetime.now(UTC) - timedelta(seconds=120)).isoformat()
    late = post(
        client,
        vapi_event(
            tool_call(
                "t1",
                "create_booking",
                {
                    "service_id": cut.id,
                    "staff_id": barber.id,
                    "date": DAY,
                    "time": "10:00",
                    "name": "Lucía Fernández",
                    "phone": "600 111 222",
                },
            ),
            call_id="call-old",
            user_text="Sí",
            started_at=old_start,
        ),
    )
    assert late.status_code == 200
    assert late.json()["results"][0] == {
        "toolCallId": "t1",
        "error": FALLBACK_DURATION,
    }
    assert session.scalar(select(func.count()).select_from(Appointment)) == 0

    fresh = post(
        client,
        vapi_event(
            tool_call("t2", "list_services"),
            call_id="call-fresh",
            user_text="¿Qué servicios tenéis?",
        ),
    )
    assert fresh.status_code == 200
    assert "Corte de pelo" in fresh.json()["results"][0]["result"]


def test_voice_rate_limit_is_per_call(client, voice, session):
    _seed_agenda(session)
    voice(rate_limit=1, rate_window=600)

    first = post(
        client,
        vapi_event(tool_call("t1", "list_services"), call_id="call-a"),
    )
    assert "result" in first.json()["results"][0]

    blocked = post(
        client,
        vapi_event(tool_call("t2", "list_services"), call_id="call-a"),
    )
    assert blocked.status_code == 200
    assert blocked.json()["results"][0] == {
        "toolCallId": "t2",
        "error": FALLBACK_RATE,
    }

    other_call = post(
        client,
        vapi_event(tool_call("t3", "list_services"), call_id="call-b"),
    )
    assert "result" in other_call.json()["results"][0]


# --- Parseo y montaje ---------------------------------------------------------


def test_extract_tool_calls_accepts_objects_and_detects_bad_arguments():
    message = {
        "toolCallList": [
            {
                "id": "t1",
                "type": "function",
                "function": {
                    "name": "check_availability",
                    "arguments": {"service_id": 1, "date": DAY},
                },
            },
            {
                "id": "t2",
                "type": "function",
                "function": {
                    "name": "list_services",
                    "arguments": json.dumps({}),
                },
            },
            {
                "id": "t3",
                "type": "function",
                "function": {"name": "list_services", "arguments": "{roto"},
            },
            None,
        ]
    }

    calls = extract_tool_calls(message)

    assert [call.id for call in calls] == ["t1", "t2", "t3"]
    assert calls[0].arguments == {"service_id": 1, "date": DAY}
    assert calls[1].arguments == {}
    assert calls[1].invalid is False
    assert calls[2].invalid is True
    assert extract_tool_calls({}) == []
    assert extract_tool_calls({"toolCallList": "no-es-lista"}) == []


def test_last_user_text_reads_artifact_and_openai_fallback():
    message = {
        "artifact": {
            "messages": [
                {"role": "user", "message": "hola"},
                {"role": "bot", "message": "¿Te lo reservo?"},
                {"role": "user", "message": "  Sí,   reserva \n a las 10 "},
            ]
        }
    }
    assert last_user_text(message) == "Sí, reserva a las 10"
    assert (
        last_user_text({"artifact": {"messages": [{"role": "bot", "message": "x"}]}})
        == ""
    )
    assert (
        last_user_text(
            {
                "artifact": {
                    "messagesOpenAIFormatted": [
                        {"role": "user", "content": "Sí, confirmo"}
                    ]
                }
            }
        )
        == "Sí, confirmo"
    )
    assert last_user_text({}) == ""


def test_get_processor_reads_voice_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "vapi_max_call_seconds", 123)
    monkeypatch.setattr(settings, "vapi_rate_limit", 7)
    monkeypatch.setattr(settings, "vapi_rate_window", 45)
    reset_processor()
    try:
        processor = get_processor()
        assert isinstance(processor, VapiProcessor)
        assert processor.max_call_seconds == 123
        assert processor.rate_limit == 7
        assert processor.rate_window == 45
    finally:
        reset_processor()


# --- Configuración del asistente de Vapi --------------------------------------


def test_assistant_config_has_notice_rules_tools_and_webhook(monkeypatch):
    monkeypatch.setattr(get_settings(), "vapi_max_call_seconds", 240)
    config = build_assistant_config(
        server_url="https://demo.example/webhooks/vapi",
        credential_id="cred_test_123",
    )

    assert config["firstMessage"] == FIRST_MESSAGE
    assert "IA" in config["firstMessage"]  # transparencia desde el primer segundo
    assert config["firstMessageInterruptionsEnabled"] is True
    assert config["maxDurationSeconds"] == 240
    assert config["server"] == {
        "url": "https://demo.example/webhooks/vapi",
        "credentialId": "cred_test_123",
    }
    assert config["serverMessages"] == ["tool-calls"]

    system = config["model"]["messages"][0]
    assert system["role"] == "system"
    assert "llamada de voz" in system["content"]
    assert 'un "sí" explícito' in system["content"]
    assert "código de reserva" in system["content"]
    assert "handoff_to_human" in system["content"]
    assert "No inventes NUNCA datos" in system["content"]

    vapi_tools = config["model"]["tools"]
    assert [item["type"] for item in vapi_tools] == ["function"] * len(tools.TOOLS)
    assert [item["function"]["name"] for item in vapi_tools] == [
        tool["name"] for tool in tools.TOOLS
    ]
    for vapi_tool, source in zip(vapi_tools, tools.TOOLS, strict=True):
        assert vapi_tool["function"]["description"] == source["description"]
        assert vapi_tool["function"]["parameters"] == source["input_schema"]
    json.dumps(config)  # debe ser serializable tal cual para la API de Vapi


def test_assistant_config_rejects_unsecure_setup():
    with pytest.raises(ValueError, match="HTTPS"):
        build_assistant_config(
            server_url="http://localhost:8000/webhooks/vapi",
            credential_id="cred_test",
        )
    with pytest.raises(ValueError, match="credential_id"):
        build_assistant_config(
            server_url="https://demo.example/webhooks/vapi", credential_id=" "
        )
    with pytest.raises(ValueError, match="VAPI_API_KEY"):
        create_assistant({"name": "x"}, api_key=" ")


def test_create_assistant_posts_payload_with_api_key():
    captured: dict = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"id": "asst_123", "name": "Barbería Norte · Voz web"}

    class FakeHttp:
        def post(self, url, *, headers, json, timeout):
            captured.update(url=url, headers=headers, json=json, timeout=timeout)
            return FakeResponse()

    config = {"name": "Barbería Norte · Voz web"}
    created = create_assistant(config, api_key="vapi-private", client=FakeHttp())

    assert created["id"] == "asst_123"
    assert captured["url"] == "https://api.vapi.ai/assistant"
    assert captured["headers"] == {"Authorization": "Bearer vapi-private"}
    assert captured["json"] == config
    assert captured["timeout"] == 30


def test_webhook_returns_internal_error_as_tool_error_http_200(
    client, voice, session, monkeypatch
):
    _seed_agenda(session)
    voice()

    def broken_dispatch(*args, **kwargs):
        raise RuntimeError("fallo simulado")

    monkeypatch.setattr(tools, "dispatch", broken_dispatch)
    payload = vapi_event(
        tool_call("t1", "list_services"), tool_call("t2", "list_services")
    )

    response = post(client, payload)

    assert response.status_code == 200
    assert response.json() == {
        "results": [
            {"toolCallId": "t1", "error": FALLBACK_INTERNAL},
            {"toolCallId": "t2", "error": FALLBACK_INTERNAL},
        ]
    }
