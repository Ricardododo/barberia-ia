"""Lógica del webhook de WhatsApp: firma, parseo, deduplicación y respuesta.

La IA no se llama aquí de forma distinta: se reutiliza `ai/agent.ChatAgent`
con las mismas herramientas de `ai/tools` y la misma agenda de
`booking/service`. El contexto se guarda por número (`wa:<número>`).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass

from sqlalchemy.orm import sessionmaker

from app.ai import agent as chat_agent
from app.ai.agent import ChatError
from app.core.config import get_settings

logger = logging.getLogger(__name__)

SIGNATURE_PREFIX = "sha256="

FALLBACK_NOT_CONFIGURED = (
    "Ahora mismo el asistente con IA no está disponible. "
    "Puedes reservar desde nuestra web o escribirnos más tarde."
)
FALLBACK_MODEL_ERROR = (
    "No he podido responder ahora mismo. Inténtalo de nuevo en unos minutos."
)
FALLBACK_NON_TEXT = (
    "Solo puedo leer mensajes de texto. Cuéntame qué servicio, día y hora "
    "necesitas y te ayudo con la cita."
)


@dataclass(frozen=True)
class InboundMessage:
    wa_id: str
    message_id: str
    kind: str
    text: str | None


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Comprueba `X-Hub-Signature-256` = HMAC-SHA256(cuerpo, app secret)."""
    if not app_secret or not header or not header.startswith(SIGNATURE_PREFIX):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    received = header[len(SIGNATURE_PREFIX) :].strip().lower()
    return hmac.compare_digest(expected, received)


def extract_messages(payload: dict) -> list[InboundMessage]:
    """Saca los mensajes entrantes del webhook `messages` de Meta.

    Los avisos de estado (`statuses`) y otros campos no traen `messages`, así
    que se ignoran solos. Si el usuario ocultó su teléfono, Meta manda
    `from_user_id` (BSUID) en lugar de `from`.
    """
    if not isinstance(payload, dict):
        return []
    if payload.get("object") != "whatsapp_business_account":
        return []

    found: list[InboundMessage] = []
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict):
                continue
            if change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            if not isinstance(value, dict):
                continue
            if value.get("messaging_product") != "whatsapp":
                continue
            for raw in value.get("messages") or []:
                if not isinstance(raw, dict):
                    continue
                wa_id = str(raw.get("from") or raw.get("from_user_id") or "").strip()
                if not wa_id:
                    continue
                kind = str(raw.get("type") or "unknown")
                message_id = str(raw.get("id") or "")
                text = None
                if kind == "text":
                    body = (raw.get("text") or {}).get("body")
                    if isinstance(body, str):
                        text = " ".join(body.split()) or None
                found.append(
                    InboundMessage(
                        wa_id=wa_id,
                        message_id=message_id,
                        kind=kind,
                        text=text,
                    )
                )
    return found


class MessageDeduplicator:
    """Recuerda los `wamid` ya procesados (Meta reintenta hasta 7 días).

    En memoria y acotado: suficiente para la demo de un solo proceso.
    """

    def __init__(self, *, ttl_seconds: int = 86400, max_items: int = 5000) -> None:
        self._seen: OrderedDict[str, float] = OrderedDict()
        self.ttl_seconds = ttl_seconds
        self.max_items = max_items

    def is_duplicate(self, message_id: str) -> bool:
        if not message_id:
            return False
        now = time.monotonic()
        self._prune(now)
        if message_id in self._seen:
            return True
        self._seen[message_id] = now
        while len(self._seen) > self.max_items:
            self._seen.popitem(last=False)
        return False

    def clear(self) -> None:
        self._seen.clear()

    def _prune(self, now: float) -> None:
        while self._seen:
            oldest_id, seen_at = next(iter(self._seen.items()))
            if now - seen_at <= self.ttl_seconds:
                break
            self._seen.popitem(last=False)
            logger.debug("Dedupe WhatsApp: caducado %s", oldest_id)


class WhatsAppProcessor:
    """Convierte mensajes entrantes en respuestas: dedupe, límite, IA y envío."""

    def __init__(
        self,
        *,
        agent: chat_agent.ChatAgent | None,
        sender,
        session_factory: sessionmaker,
        dedupe: MessageDeduplicator,
        rate_limiter: chat_agent.RateLimiter | None = None,
        rate_limit: int | None = None,
        rate_window: int | None = None,
    ) -> None:
        settings = get_settings()
        self.agent = agent
        self.sender = sender
        self._session_factory = session_factory
        self.dedupe = dedupe
        self.rate_limiter = rate_limiter or chat_agent.RateLimiter()
        self.rate_limit = settings.chat_rate_limit if rate_limit is None else rate_limit
        self.rate_window = (
            settings.chat_rate_window if rate_window is None else rate_window
        )

    def accept(self, payload: dict) -> list[InboundMessage]:
        """Mensajes nuevos del webhook (ignora duplicados y avisos de estado)."""
        fresh: list[InboundMessage] = []
        for message in extract_messages(payload):
            if self.dedupe.is_duplicate(message.message_id):
                logger.info(
                    "WhatsApp: mensaje duplicado ignorado (%s)", message.message_id
                )
                continue
            fresh.append(message)
        return fresh

    def handle(self, message: InboundMessage) -> None:
        """Procesa un mensaje ya aceptado: responde por WhatsApp."""
        if not self.rate_limiter.allow(
            f"wa:{message.wa_id}", limit=self.rate_limit, window=self.rate_window
        ):
            logger.warning("WhatsApp: límite de uso alcanzado para %s", message.wa_id)
            return

        if message.text is None:
            self._send(message.wa_id, FALLBACK_NON_TEXT)
            return

        if self.agent is None:
            self._send(message.wa_id, FALLBACK_NOT_CONFIGURED)
            return

        try:
            with self._session_factory() as session:
                reply = self.agent.reply(
                    chat_id=f"wa:{message.wa_id}",
                    user_text=message.text,
                    session=session,
                )
        except ChatError as exc:
            logger.warning("WhatsApp: fallo del modelo (%s)", exc)
            self._send(message.wa_id, FALLBACK_MODEL_ERROR)
            return
        except Exception:  # noqa: BLE001 - el webhook nunca debe caerse
            logger.exception("WhatsApp: error inesperado procesando un mensaje")
            self._send(message.wa_id, FALLBACK_MODEL_ERROR)
            return
        self._send(message.wa_id, reply)

    def _send(self, to: str, text: str) -> None:
        if self.sender is None:
            logger.warning(
                "WhatsApp: sin cliente de envío configurado; no se responde a %s", to
            )
            return
        try:
            self.sender.send_text(to, text)
        except Exception:  # noqa: BLE001 - un fallo al enviar no tumba el webhook
            logger.exception("WhatsApp: fallo enviando la respuesta a %s", to)
