"""Bucle de conversación con tool use (SDK de Anthropic).

El modelo solo decide qué herramienta pedir; los datos y las escrituras
las ejecutan las herramientas de `app/ai/tools.py` contra `booking/service`.
La clave de la API va en `.env`; sin clave, el chat se muestra no disponible.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.ai import prompts, tools
from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Tope de idas y vueltas con el modelo por mensaje del cliente.
MAX_TOOL_ROUNDS = 6


class ChatError(Exception):
    """No se pudo obtener respuesta del modelo (el router lo cuenta amable)."""


@dataclass
class Conversation:
    """Historial de una conversación: formato API + transcripción visible."""

    messages: list[dict] = field(default_factory=list)
    transcript: list[dict] = field(default_factory=list)
    updated_at: float = field(default_factory=time.monotonic)


class ConversationStore:
    """Historiales en memoria por `chat_id` (demo: un solo proceso)."""

    def __init__(self, *, max_messages: int = 40, ttl_seconds: int = 3600):
        self._items: dict[str, Conversation] = {}
        self.max_messages = max_messages
        self.ttl_seconds = ttl_seconds

    def get(self, chat_id: str) -> Conversation:
        self._prune()
        conversation = self._items.get(chat_id)
        if conversation is None:
            conversation = Conversation()
            self._items[chat_id] = conversation
        return conversation

    def transcript(self, chat_id: str) -> list[dict]:
        return list(self.get(chat_id).transcript)

    def record(self, chat_id: str, *, user_text: str, reply: str) -> None:
        """Anota la transcripción y recorta el historial enviado al modelo."""
        conversation = self.get(chat_id)
        conversation.transcript.append({"role": "user", "text": user_text})
        conversation.transcript.append({"role": "assistant", "text": reply})
        del conversation.transcript[: -2 * self.max_messages]
        _trim_messages(conversation.messages, self.max_messages)
        conversation.updated_at = time.monotonic()

    def clear(self, chat_id: str) -> None:
        self._items.pop(chat_id, None)

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [
            chat_id
            for chat_id, conversation in self._items.items()
            if now - conversation.updated_at > self.ttl_seconds
        ]
        for chat_id in expired:
            del self._items[chat_id]


class RateLimiter:
    """Ventana deslizante por chat: máximo de mensajes en un tiempo."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, *, limit: int, window: int) -> bool:
        now = time.monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True

    def reset(self) -> None:
        self._hits.clear()


class ChatAgent:
    """Una vuelta completa: mensaje del cliente → tools → texto final."""

    def __init__(
        self,
        client,
        store: ConversationStore,
        *,
        model: str,
        max_tokens: int = 1024,
        channel: str = "chat",
    ) -> None:
        self._client = client
        self.store = store
        self.model = model
        self.max_tokens = max_tokens
        self.channel = channel

    def reply(self, *, chat_id: str, user_text: str, session: Session) -> str:
        conversation = self.store.get(chat_id)
        start = len(conversation.messages)
        first_turn = start == 0
        conversation.messages.append({"role": "user", "content": user_text})
        try:
            reply = self._run_turn(conversation, user_text=user_text, session=session)
        except ChatError:
            # No dejamos a medias la vuelta fallida en el historial.
            del conversation.messages[start:]
            raise
        if self.channel == "whatsapp" and first_turn:
            # En la web el aviso de IA está en la página; en WhatsApp no hay
            # página, así que lo anteponemos a la primera respuesta (regla 6).
            reply = (
                f"Hola, soy la asistente virtual de Barbería Norte (una IA).\n\n{reply}"
            )
        self.store.record(chat_id, user_text=user_text, reply=reply)
        return reply

    def _run_turn(
        self, conversation: Conversation, *, user_text: str, session: Session
    ) -> str:
        for _ in range(MAX_TOOL_ROUNDS):
            try:
                response = self._client.messages.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    system=prompts.SYSTEM_PROMPT,
                    tools=tools.TOOLS,
                    tool_choice={"type": "auto", "disable_parallel_tool_use": True},
                    messages=conversation.messages,
                )
            except Exception as exc:  # noqa: BLE001 - el chat no debe caerse
                logger.exception("Fallo llamando al modelo de Anthropic")
                raise ChatError(
                    "No he podido contactar con el asistente de IA. "
                    "Inténtalo de nuevo en unos segundos."
                ) from exc

            conversation.messages.append(
                {"role": "assistant", "content": response.content}
            )
            if getattr(response, "stop_reason", None) != "tool_use":
                return _text_of(response.content) or (
                    "Lo siento, no he podido preparar una respuesta."
                )

            results = []
            for block in response.content:
                if getattr(block, "type", None) != "tool_use":
                    continue
                content, is_error = tools.dispatch(
                    block.name,
                    block.input or {},
                    session=session,
                    last_user_text=user_text,
                    channel=self.channel,
                )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": content,
                        "is_error": is_error,
                    }
                )
            if not results:
                return _text_of(response.content) or (
                    "Lo siento, no he podido preparar una respuesta."
                )
            # Los tool_result van primero en un mensaje de usuario.
            conversation.messages.append({"role": "user", "content": results})

        return (
            "Me he quedado dando vueltas con este tema. ¿Puedes repetirme "
            "lo que necesitas con un poco más de detalle?"
        )


def _text_of(content) -> str:
    """Junta los bloques de texto de una respuesta."""
    parts = [
        block.text
        for block in content
        if getattr(block, "type", None) == "text" and getattr(block, "text", None)
    ]
    return "\n".join(parts).strip()


def _trim_messages(messages: list[dict], max_messages: int) -> None:
    """Recorta por delante sin romper parejas tool_use / tool_result.

    Solo se corta antes de un mensaje de usuario de texto plano: un
    `tool_result` siempre va pegado a su `tool_use`, así que cortar en un
    usuario de texto no deja huérfano ningún bloque.
    """
    while len(messages) > max_messages:
        cut = None
        for index, message in enumerate(messages[1:], start=1):
            if message.get("role") == "user" and isinstance(
                message.get("content"), str
            ):
                cut = index
                break
        if cut is None:
            break
        del messages[:cut]


# --- Montaje ----------------------------------------------------------------


_store: ConversationStore | None = None


def get_store() -> ConversationStore:
    global _store
    if _store is None:
        settings = get_settings()
        _store = ConversationStore(
            max_messages=settings.chat_max_messages,
            ttl_seconds=settings.chat_history_ttl,
        )
    return _store


def build_client():
    """Cliente de Anthropic o None si no hay clave configurada."""
    settings = get_settings()
    if not settings.anthropic_api_key:
        return None
    import anthropic

    return anthropic.Anthropic(
        api_key=settings.anthropic_api_key,
        timeout=settings.anthropic_timeout,
        max_retries=1,
    )


def build_agent(*, channel: str = "chat") -> ChatAgent | None:
    """Agente para un canal (web o WhatsApp), o None si falta la clave."""
    client = build_client()
    if client is None:
        return None
    settings = get_settings()
    return ChatAgent(
        client,
        get_store(),
        model=settings.anthropic_model,
        max_tokens=settings.anthropic_max_tokens,
        channel=channel,
    )


def get_agent() -> ChatAgent | None:
    """Dependencia de FastAPI: agente listo, o None si falta la clave."""
    return build_agent()
