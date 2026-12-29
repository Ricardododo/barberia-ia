"""Pruebas del chat con IA (fase 4) con un proveedor falso del modelo.

Nunca se llama a la API real: se inyecta un `FakeProvider` en el `ChatAgent`
y se comprueba que las herramientas usan la agenda real y respetan las
reglas (confirmación, identidad, límite de uso).
"""

import json
from copy import deepcopy
from datetime import datetime, time
from itertools import count
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.ai import agent as chat_agent
from app.ai.router import _limiter
from app.booking.models import Appointment
from app.core.config import get_settings
from app.core.db import get_session
from app.core.time import to_local, to_utc
from app.main import app
from tests.helpers import (
    add_appointment,
    create_customer,
    create_service,
    create_staff,
    ensure_settings,
    set_business_hours,
)

DAY = "2027-06-03"  # jueves
TOOL_NAMES = {
    "list_services",
    "check_availability",
    "create_booking",
    "reschedule_booking",
    "cancel_booking",
    "handoff_to_human",
}

_ids = count(1)


# --- Proveedor falso del modelo ---------------------------------------------


def tool_use(tool_name: str, /, **args) -> chat_agent.ToolCall:
    return chat_agent.ToolCall(
        id=f"call_{next(_ids):04d}", name=tool_name, arguments=args
    )


def tool_turn(*calls, text: str | None = None) -> chat_agent.ModelReply:
    return chat_agent.ModelReply(text=text or "", tool_calls=list(calls))


def text_turn(text: str) -> chat_agent.ModelReply:
    return chat_agent.ModelReply(text=text)


class FakeProvider:
    """Guion de respuestas del modelo; registra las peticiones recibidas."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests: list[dict] = []

    def complete(self, *, messages, system, tools_spec):
        # Copia profunda: el agente sigue añadiendo mensajes después.
        self.requests.append(
            {
                "messages": deepcopy(messages),
                "system": system,
                "tools": deepcopy(tools_spec),
            }
        )
        if not self._responses:
            raise AssertionError("El agente pidió más respuestas de las guionizadas")
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def tool_results(request: dict) -> list[dict]:
    """Mensajes `tool` del final de la última petición enviada al modelo."""
    results = []
    for message in reversed(request["messages"]):
        if message.get("role") == "tool":
            results.insert(0, message)
        elif results:
            break
    return results


def install_agent(*responses) -> FakeProvider:
    fake = FakeProvider(responses)
    agent = chat_agent.ChatAgent(
        fake,
        chat_agent.ConversationStore(max_messages=40, ttl_seconds=3600),
    )
    app.dependency_overrides[chat_agent.get_agent] = lambda: agent
    return fake


# --- Fixtures ----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_limiter():
    _limiter.reset()
    yield
    _limiter.reset()


@pytest.fixture()
def client(engine):
    maker = sessionmaker(bind=engine, expire_on_commit=False)

    def override_get_session():
        with maker() as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _seed_agenda(session):
    """Servicio de 30 min, un barbero y horario de mañana el jueves."""
    ensure_settings(session, slot_minutes=30)
    cut = create_service(session, name="Corte de pelo", duration=30, price=1800)
    barber = create_staff(session, name="Mateo Ruiz", services=(cut,))
    set_business_hours(session, barber, days=(3,), start=time(9, 0), end=time(13, 0))
    session.commit()
    return cut, barber


# --- Página y configuración ---------------------------------------------------


def test_chat_page_advises_it_is_an_ai(client):
    install_agent()
    response = client.get("/chat")
    assert response.status_code == 200
    assert "una IA" in response.text  # transparencia (regla 6)
    assert "Aviso" in response.text
    assert 'hx-post="/chat"' in response.text


def test_chat_without_anthropic_key_is_unavailable(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    monkeypatch.setattr(settings, "anthropic_api_key", "")

    page = client.get("/chat")
    assert page.status_code == 200
    assert "no está configurado" in page.text
    assert "ANTHROPIC_API_KEY" in page.text
    assert 'hx-post="/chat"' not in page.text  # sin formulario activo

    sent = client.post("/chat", data={"message": "hola"})
    assert sent.status_code == 200
    assert "no está configurado" in sent.text


def test_chat_reply_is_saved_and_can_be_reset(client):
    install_agent(text_turn("Hola, soy una IA y puedo ayudarte."))

    sent = client.post("/chat", data={"message": "hola"})
    assert sent.status_code == 200
    assert "Hola, soy una IA y puedo ayudarte." in sent.text
    assert ">hola<" in sent.text

    page = client.get("/chat")
    assert "Hola, soy una IA y puedo ayudarte." in page.text

    reset = client.post("/chat/reset", follow_redirects=False)
    assert reset.status_code == 303
    assert "Hola, soy una IA y puedo ayudarte." not in client.get("/chat").text


def test_chat_empty_message_is_rejected(client):
    fake = install_agent()
    sent = client.post("/chat", data={"message": "   "})
    assert sent.status_code == 422
    assert "Escribe un mensaje" in sent.text
    assert fake.requests == []


def test_model_failure_is_friendly_and_not_kept_in_history(client):
    install_agent(RuntimeError("boom de red"))

    sent = client.post("/chat", data={"message": "quiero una cita"})
    assert sent.status_code == 200
    assert "No he podido contactar con el asistente" in sent.text
    assert "boom de red" not in sent.text

    page = client.get("/chat")
    assert "quiero una cita" not in page.text  # la vuelta fallida no queda


def test_chat_rate_limit_returns_429(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "chat_rate_limit", 2)
    fake = install_agent(text_turn("uno"), text_turn("dos"), text_turn("tres"))

    assert client.post("/chat", data={"message": "a"}).status_code == 200
    assert client.post("/chat", data={"message": "b"}).status_code == 200
    blocked = client.post("/chat", data={"message": "c"})
    assert blocked.status_code == 429
    assert "demasiados mensajes" in blocked.text
    assert len(fake.requests) == 2  # el tercero no llegó al modelo


# --- Herramientas contra datos reales ----------------------------------------


def test_tools_sent_to_model_and_disclaimer_in_system_prompt(client, session):
    _seed_agenda(session)
    fake = install_agent(text_turn("Hola."))

    client.post("/chat", data={"message": "hola"})

    request = fake.requests[0]
    assert {tool["name"] for tool in request["tools"]} == TOOL_NAMES
    assert all(tool["input_schema"]["type"] == "object" for tool in request["tools"])
    assert "No inventes NUNCA datos" in request["system"]
    assert "Confirmación" in request["system"]
    assert request["messages"][0] == {"role": "user", "content": "hola"}


def test_list_services_returns_real_prices(client, session):
    cut, _ = _seed_agenda(session)
    fake = install_agent(
        tool_turn(tool_use("list_services")),
        text_turn("El corte de pelo cuesta 18,00 €."),
    )

    sent = client.post("/chat", data={"message": "¿qué servicios tenéis?"})
    assert "18,00 €" in sent.text

    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is False
    assert f"id={cut.id}" in result["content"]
    assert "Corte de pelo · 30 min · 18.00 EUR" in result["content"]


def test_check_availability_returns_real_slots(client, session):
    cut, barber = _seed_agenda(session)
    fake = install_agent(
        tool_turn(tool_use("check_availability", service_id=cut.id, date=DAY)),
        text_turn("Tengo hueco a las 09:00 con Mateo Ruiz."),
    )

    client.post("/chat", data={"message": "¿hay hueco el jueves?"})

    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is False
    assert "09:00 con Mateo Ruiz (staff_id=" in result["content"]
    assert DAY in result["content"]


def test_check_availability_closed_day_reports_no_slots(client, session):
    cut, _ = _seed_agenda(session)
    fake = install_agent(
        tool_turn(tool_use("check_availability", service_id=cut.id, date="2027-06-06")),
        text_turn("El domingo cerramos."),
    )

    client.post("/chat", data={"message": "¿y el domingo?"})

    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is False
    assert "No hay huecos libres" in result["content"]


def test_booking_tool_without_confirmation_creates_nothing(client, session):
    cut, barber = _seed_agenda(session)
    fake = install_agent(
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

    client.post("/chat", data={"message": "Quiero un corte el jueves a las 10"})

    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is True
    assert "no ha confirmado" in result["content"]
    assert session.scalar(select(func.count()).select_from(Appointment)) == 0


def test_confirmed_booking_creates_appointment_with_chat_channel(client, session):
    cut, barber = _seed_agenda(session)
    fake = install_agent(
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

    sent = client.post("/chat", data={"message": "Sí"})
    assert sent.status_code == 200
    assert "Hecho, tu cita está reservada." in sent.text

    appointment = session.scalars(select(Appointment)).one()
    assert appointment.channel == "chat"
    assert appointment.status == "booked"
    assert appointment.customer.phone == "+34600111222"
    assert appointment.staff_id == barber.id
    assert to_local(appointment.starts_at) == datetime(2027, 6, 3, 10, 0)

    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is False
    assert f"Código de reserva: {appointment.booking_code}" in result["content"]


def test_booking_taken_slot_is_reported_as_business_error(client, session):
    cut, barber = _seed_agenda(session)
    add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="OCUPA1",
    )
    session.commit()
    fake = install_agent(
        tool_turn(
            tool_use(
                "create_booking",
                service_id=cut.id,
                staff_id=barber.id,
                date=DAY,
                time="10:00",
                name="Otra persona",
                phone="600 999 888",
            )
        ),
        text_turn("Ese hueco se acaba de ocupar, ¿quieres otro?"),
    )

    client.post("/chat", data={"message": "Sí"})

    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is True
    assert "ya no está disponible" in result["content"]
    assert session.scalar(select(func.count()).select_from(Appointment)) == 1


def test_cancel_checks_identity_before_cancelling(client, session):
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

    # Teléfono equivocado: la herramienta no cancela (regla 5).
    fake = install_agent(
        tool_turn(
            tool_use("cancel_booking", booking_code="ABC123", phone="600 000 000")
        ),
        text_turn("El teléfono no coincide con el de la cita."),
    )
    client.post(
        "/chat", data={"message": "Sí, cancela mi cita ABC123 con el 600 000 000"}
    )
    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is True
    assert "El teléfono no coincide" in result["content"]
    session.expire_all()
    assert session.get(Appointment, appointment_id).status == "booked"

    # Teléfono correcto (con espacios): se normaliza y cancela.
    fake = install_agent(
        tool_turn(
            tool_use("cancel_booking", booking_code="ABC123", phone="600 111 222")
        ),
        text_turn("Cancelada, hasta pronto."),
    )
    client.post("/chat", data={"message": "Sí, mi teléfono es el 600 111 222"})
    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is False
    assert "cancelada" in result["content"].lower()
    session.expire_all()
    assert session.get(Appointment, appointment_id).status == "cancelled"


def test_reschedule_after_confirmation_moves_the_appointment(client, session):
    cut, barber = _seed_agenda(session)
    customer = create_customer(session, name="Lucía", phone="+34600111222")
    appointment = add_appointment(
        session,
        staff=barber,
        service=cut,
        starts_local=datetime(2027, 6, 3, 10, 0),
        code="MUEVE1",
        customer=customer,
    )
    session.commit()
    appointment_id = appointment.id

    fake = install_agent(
        tool_turn(
            tool_use(
                "reschedule_booking",
                booking_code="MUEVE1",
                phone="600111222",
                date=DAY,
                time="11:00",
            )
        ),
        text_turn("Cambiada a las 11:00."),
    )
    client.post("/chat", data={"message": "Sí, cámbiala a las 11"})
    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is False
    assert "cambiada" in result["content"].lower()

    session.expire_all()
    moved = session.get(Appointment, appointment_id)
    assert to_local(moved.starts_at) == datetime(2027, 6, 3, 11, 0)
    assert moved.ends_at == to_utc(datetime(2027, 6, 3, 11, 30))


def test_handoff_to_human_takes_a_message(client, session):
    _seed_agenda(session)
    fake = install_agent(
        tool_turn(tool_use("handoff_to_human", reason="Quiere hablar con una persona")),
        text_turn("Le dejo un recado a una persona de la barbería."),
    )

    sent = client.post("/chat", data={"message": "Quiero hablar con alguien"})
    assert "recado" in sent.text.lower()

    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is False
    assert "Recado anotado" in result["content"]


def test_unknown_tool_is_rejected(client, session):
    _seed_agenda(session)
    fake = install_agent(
        tool_turn(tool_use("inventar_precio")),
        text_turn("No puedo hacer eso."),
    )
    client.post("/chat", data={"message": "inventa un precio"})
    result = tool_results(fake.requests[1])[0]
    assert result["is_error"] is True
    assert "Herramienta desconocida" in result["content"]


def test_conversation_keeps_tool_pairs_when_trimming():
    """Recortar el historial no deja tool_calls sin su mensaje tool."""
    conversation = chat_agent.Conversation()
    conversation.messages = [
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": "hola"},
        {"role": "user", "content": "quiero cita"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "t1", "name": "list_services", "arguments": {}}],
        },
        {
            "role": "tool",
            "tool_call_id": "t1",
            "name": "list_services",
            "content": "lista",
            "is_error": False,
        },
        {"role": "assistant", "content": "listo"},
        {"role": "user", "content": "gracias"},
        {"role": "assistant", "content": "de nada"},
    ]
    chat_agent._trim_messages(conversation.messages, 6)

    assert len(conversation.messages) == 6
    # Corta en el primer mensaje de usuario de texto: la pareja
    # assistant/tool_calls y tool sigue completa.
    assert conversation.messages[0] == {"role": "user", "content": "quiero cita"}
    assert conversation.messages[1]["tool_calls"][0]["id"] == "t1"
    assert conversation.messages[2]["tool_call_id"] == "t1"
    assert isinstance(conversation.messages[0]["content"], str)


# --- Proveedores: Ollama activo y Anthropic como opción futura ---------------


def test_ollama_provider_builds_payload_and_parses_tool_calls():
    """Ollama recibe /api/chat con stream=false y herramientas en formato function."""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "Voy a mirar los servicios.",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "list_services",
                                "arguments": {},
                            }
                        },
                        {
                            "function": {
                                "name": "check_availability",
                                "arguments": json.dumps(
                                    {"service_id": 1, "date": DAY, "staff_id": None}
                                ),
                            }
                        },
                    ],
                }
            },
        )

    provider = chat_agent.OllamaProvider(
        base_url="http://ollama.test:11434/",
        model="llama3.1:8b",
        timeout=15,
        num_ctx=4096,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    reply = provider.complete(
        messages=[{"role": "user", "content": "hola"}],
        system="Eres la asistente.",
        tools_spec=[
            {
                "name": "list_services",
                "description": "Lista servicios",
                "input_schema": {"type": "object", "properties": {}},
            }
        ],
    )

    assert captured["url"] == "http://ollama.test:11434/api/chat"
    body = captured["body"]
    assert body["model"] == "llama3.1:8b"
    assert body["stream"] is False
    assert body["options"] == {"num_ctx": 4096}
    assert body["messages"][0] == {"role": "system", "content": "Eres la asistente."}
    assert body["messages"][1] == {"role": "user", "content": "hola"}
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "list_services",
                "description": "Lista servicios",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]
    assert reply.text == "Voy a mirar los servicios."
    assert [call.name for call in reply.tool_calls] == [
        "list_services",
        "check_availability",
    ]
    assert reply.tool_calls[0].id.startswith("call_")
    assert reply.tool_calls[1].arguments == {
        "service_id": 1,
        "date": DAY,
        "staff_id": None,
    }


def test_ollama_messages_convert_tool_history():
    messages = [
        {"role": "user", "content": "quiero cita"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "name": "list_services", "arguments": {"x": 1}}
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "c1",
            "name": "list_services",
            "content": "Corte",
            "is_error": False,
        },
    ]

    converted = chat_agent._to_ollama_messages(messages)

    assert converted[0] == {"role": "user", "content": "quiero cita"}
    assert converted[1]["role"] == "assistant"
    assert converted[1]["tool_calls"][0]["function"]["name"] == "list_services"
    assert converted[1]["tool_calls"][0]["function"]["arguments"] == {"x": 1}
    assert converted[2] == {
        "role": "tool",
        "tool_name": "list_services",
        "content": "Corte",
    }


def test_ollama_unavailable_becomes_friendly_chat_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    provider = chat_agent.OllamaProvider(
        base_url="http://ollama.test:11434",
        model="llama3.1:8b",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    agent = chat_agent.ChatAgent(
        provider,
        chat_agent.ConversationStore(max_messages=40, ttl_seconds=3600),
    )
    with pytest.raises(chat_agent.ChatError, match="No he podido contactar"):
        agent.reply(chat_id="sin-ollama", user_text="hola", session=None)
    # La vuelta fallida no deja rastro en el historial.
    assert agent.store.transcript("sin-ollama") == []


def test_build_provider_selects_ollama_by_default(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "ollama_model", "llama3.1:8b")

    provider = chat_agent.build_provider()

    assert isinstance(provider, chat_agent.OllamaProvider)
    assert provider.model == "llama3.1:8b"
    assert provider.base_url == settings.ollama_base_url.rstrip("/")


def test_build_provider_anthropic_needs_key_and_builds_when_present(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    assert chat_agent.build_provider() is None

    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-test")
    monkeypatch.setattr(settings, "anthropic_model", "claude-test")
    provider = chat_agent.build_provider()
    assert isinstance(provider, chat_agent.AnthropicProvider)
    assert provider.model == "claude-test"


def test_anthropic_provider_converts_messages_and_parses_blocks():
    """La opción futura mantiene bloques tool_use/tool_result de Anthropic."""
    captured: dict = {}

    class FakeAnthropicClient:
        def __init__(self):
            self.messages = self

        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                content=[
                    SimpleNamespace(type="text", text="Listo."),
                    SimpleNamespace(
                        type="tool_use",
                        id="toolu_1",
                        name="list_services",
                        input={},
                    ),
                ]
            )

    provider = chat_agent.AnthropicProvider(
        FakeAnthropicClient(), model="claude-test", max_tokens=256
    )
    reply = provider.complete(
        messages=[
            {"role": "user", "content": "hola"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "t1", "name": "list_services", "arguments": {}}],
            },
            {
                "role": "tool",
                "tool_call_id": "t1",
                "name": "list_services",
                "content": "Corte",
                "is_error": False,
            },
        ],
        system="Eres la asistente.",
        tools_spec=[
            {
                "name": "list_services",
                "description": "Lista servicios",
                "input_schema": {"type": "object", "properties": {}},
            }
        ],
    )

    assert captured["model"] == "claude-test"
    assert captured["max_tokens"] == 256
    assert captured["system"] == "Eres la asistente."
    assert captured["messages"][1]["content"][0] == {
        "type": "tool_use",
        "id": "t1",
        "name": "list_services",
        "input": {},
    }
    assert captured["messages"][2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": "Corte",
        "is_error": False,
    }
    assert reply.text == "Listo."
    assert reply.tool_calls[0].name == "list_services"
