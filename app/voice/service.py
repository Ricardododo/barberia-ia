"""Lógica del webhook de Vapi (fases 6 y 7): secreto, herramientas y límites.

La IA de Vapi no toca la base de datos: cuando pide una herramienta llega un
evento `tool-calls` y aquí se ejecuta `ai/tools.dispatch` con el canal que
corresponda (`voice` en llamadas del navegador, `phone` en llamadas
entrantes), la misma agenda y las mismas reglas que el chat y WhatsApp. La
confirmación ("sí") se comprueba contra el último mensaje del usuario que
Vapi envía en `artifact.messages`.
"""

from __future__ import annotations

import hmac
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import sessionmaker

from app.ai import agent as chat_agent
from app.ai import tools
from app.booking.schemas import PHONE_RE, normalize_phone
from app.core.config import get_settings

logger = logging.getLogger(__name__)

VOICE_CHANNEL = "voice"
PHONE_CHANNEL = "phone"

FALLBACK_DURATION = (
    "La llamada ha superado la duración máxima permitida. "
    "Puedes reservar desde la web o volver a llamar más tarde."
)
FALLBACK_RATE = (
    "Demasiadas peticiones seguidas en esta llamada. "
    "Espera un momento y vuelve a intentarlo."
)
FALLBACK_BAD_ARGS = (
    "Los argumentos de la herramienta no son válidos (se esperaba un objeto JSON)."
)
FALLBACK_INTERNAL = "Error interno al ejecutar la herramienta. Inténtalo otra vez."


@dataclass(frozen=True)
class VapiToolCall:
    """Una llamada a herramienta pedida por el asistente de Vapi."""

    id: str
    name: str
    arguments: dict[str, Any]
    invalid: bool = False


def verify_secret(
    expected: str,
    header_secret: str | None,
    authorization: str | None = None,
) -> bool:
    """Valida el secreto compartido del webhook de Vapi (fail closed).

    Acepta la cabecera `X-Vapi-Secret` o `Authorization: Bearer <secreto>`,
    que son las dos formas de credencial de servidor que configura Vapi.
    """
    if not expected:
        return False
    candidates: list[str] = []
    if header_secret and header_secret.strip():
        candidates.append(header_secret.strip())
    if authorization:
        scheme, _, token = authorization.strip().partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            candidates.append(token.strip())
    if not candidates:
        return False
    expected_bytes = expected.encode("utf-8")
    valid = False
    for candidate in candidates:
        if hmac.compare_digest(candidate.encode("utf-8"), expected_bytes):
            valid = True
    return valid


def extract_tool_calls(message: dict) -> list[VapiToolCall]:
    """Saca las llamadas a herramientas del evento `tool-calls` de Vapi."""
    if not isinstance(message, dict):
        return []
    raw_list = message.get("toolCallList")
    if not isinstance(raw_list, list):
        return []

    calls: list[VapiToolCall] = []
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        call_id = str(raw.get("id") or "").strip()
        function = raw.get("function")
        if not isinstance(function, dict):
            function = {}
        name = str(function.get("name") or "").strip()
        raw_args = function.get("arguments")
        arguments: dict[str, Any] = {}
        invalid = False
        if isinstance(raw_args, dict):
            arguments = raw_args
        elif isinstance(raw_args, str):
            stripped = raw_args.strip()
            if stripped:
                try:
                    parsed = json.loads(stripped)
                except ValueError:
                    invalid = True
                else:
                    if isinstance(parsed, dict):
                        arguments = parsed
                    else:
                        invalid = True
        elif raw_args is not None:
            invalid = True
        calls.append(
            VapiToolCall(
                id=call_id,
                name=name,
                arguments=arguments,
                invalid=invalid,
            )
        )
    return calls


def channel_for_call(message: dict) -> str:
    """Canal de la cita según el tipo de llamada de Vapi (solo entrantes)."""
    if not isinstance(message, dict):
        return VOICE_CHANNEL
    call = message.get("call")
    if isinstance(call, dict) and call.get("type") == "inboundPhoneCall":
        return PHONE_CHANNEL
    return VOICE_CHANNEL


def caller_number(message: dict) -> str:
    """Número del llamante (caller ID) normalizado, o '' si va oculto/inválido.

    Vapi lo manda en `message.customer.number` (o `call.customer.number`).
    Valores como "anonymous", "Private" o vacío no son teléfonos válidos.
    """
    if not isinstance(message, dict):
        return ""
    customer = message.get("customer")
    if not isinstance(customer, dict):
        call = message.get("call")
        customer = call.get("customer") if isinstance(call, dict) else None
    if not isinstance(customer, dict):
        return ""
    raw = customer.get("number")
    if not isinstance(raw, str) or not raw.strip():
        return ""
    normalized = normalize_phone(raw.strip())
    return normalized if PHONE_RE.match(normalized) else ""


def last_user_text(message: dict) -> str:
    """Último mensaje del cliente en la llamada (para la regla del "sí")."""
    if not isinstance(message, dict):
        return ""
    artifact = message.get("artifact")
    if not isinstance(artifact, dict):
        return ""
    for item in reversed(artifact.get("messages") or []):
        if not isinstance(item, dict) or item.get("role") != "user":
            continue
        text = item.get("message")
        if not isinstance(text, str):
            text = item.get("content")
        if isinstance(text, str) and text.strip():
            return " ".join(text.split())
    for item in reversed(artifact.get("messagesOpenAIFormatted") or []):
        if not isinstance(item, dict) or item.get("role") != "user":
            continue
        content = item.get("content")
        if isinstance(content, str) and content.strip():
            return " ".join(content.split())
    return ""


def _flatten(text: str) -> str:
    """Vapi pide resultados de una sola línea (texto plano sin saltos)."""
    return " ".join(part.strip() for part in str(text).splitlines() if part.strip())


def _parse_started_at(call: dict) -> datetime | None:
    value = call.get("startedAt") or call.get("createdAt")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


class VapiProcessor:
    """Ejecuta los `tool-calls` de Vapi con límites por llamada."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker,
        rate_limiter: chat_agent.RateLimiter | None = None,
        rate_limit: int | None = None,
        rate_window: int | None = None,
        max_call_seconds: int | None = None,
    ) -> None:
        settings = get_settings()
        self._session_factory = session_factory
        self.rate_limiter = rate_limiter or chat_agent.RateLimiter()
        self.rate_limit = settings.vapi_rate_limit if rate_limit is None else rate_limit
        self.rate_window = (
            settings.vapi_rate_window if rate_window is None else rate_window
        )
        self.max_call_seconds = (
            settings.vapi_max_call_seconds
            if max_call_seconds is None
            else max_call_seconds
        )
        # Inicio aproximado para llamadas sin `startedAt` (tope de memoria).
        self._first_seen: OrderedDict[str, float] = OrderedDict()

    def handle_tool_calls(self, message: dict) -> dict:
        """Devuelve `{"results": [...]}` listo para responder a Vapi."""
        calls = extract_tool_calls(message)
        if not calls:
            return {"results": []}

        call = message.get("call")
        if not isinstance(call, dict):
            call = {}
        call_id = str(call.get("id") or "").strip()
        limiter_key = f"vapi:{call_id or 'sin-llamada'}"
        if not self.rate_limiter.allow(
            limiter_key, limit=self.rate_limit, window=self.rate_window
        ):
            logger.warning("Voz: límite de peticiones alcanzado (%s)", limiter_key)
            return self._all_errors(calls, FALLBACK_RATE)

        if self._duration_exceeded(call, call_id):
            logger.warning("Voz: duración máxima superada (%s)", limiter_key)
            return self._all_errors(calls, FALLBACK_DURATION)

        user_text = last_user_text(message)
        channel = channel_for_call(message)
        caller = caller_number(message)
        results: list[dict] = []
        try:
            with self._session_factory() as session:
                for call_item in calls:
                    results.append(
                        self._run_tool(
                            session,
                            call_item,
                            user_text,
                            channel=channel,
                            caller_phone=caller,
                        )
                    )
        except Exception:  # noqa: BLE001 - el webhook no debe caerse
            logger.exception("Voz: error inesperado procesando las herramientas")
            return self._all_errors(calls, FALLBACK_INTERNAL)
        return {"results": results}

    def _run_tool(
        self,
        session,
        item: VapiToolCall,
        user_text: str,
        *,
        channel: str = VOICE_CHANNEL,
        caller_phone: str = "",
    ) -> dict:
        if item.invalid:
            return {"toolCallId": item.id, "error": FALLBACK_BAD_ARGS}
        if not item.name:
            return {"toolCallId": item.id, "error": "Herramienta sin nombre."}
        content, is_error = tools.dispatch(
            item.name,
            item.arguments,
            session=session,
            last_user_text=user_text,
            channel=channel,
            caller_phone=caller_phone,
        )
        text = _flatten(content) or "Sin resultado."
        if is_error:
            return {"toolCallId": item.id, "error": text}
        return {"toolCallId": item.id, "result": text}

    def _duration_exceeded(self, call: dict, call_id: str) -> bool:
        started_at = _parse_started_at(call)
        if started_at is not None:
            elapsed = (datetime.now(UTC) - started_at).total_seconds()
        else:
            if not call_id:
                return False
            now = time.monotonic()
            first_seen = self._first_seen.setdefault(call_id, now)
            while len(self._first_seen) > 1000:
                self._first_seen.popitem(last=False)
            elapsed = now - first_seen
        return elapsed > self.max_call_seconds

    @staticmethod
    def _all_errors(calls: list[VapiToolCall], error: str) -> dict:
        return {"results": [{"toolCallId": item.id, "error": error} for item in calls]}
