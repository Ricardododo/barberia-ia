"""Bucle de conversación con herramientas (Ollama activo; Anthropic opcional).

El modelo solo decide qué herramienta pedir; los datos y las escrituras las
ejecutan las herramientas de `app/ai/tools.py` contra `booking/service`.
Ollama es el proveedor activo por defecto; Anthropic queda como opción futura
con `LLM_PROVIDER=anthropic` y su clave en `.env`.

Formato interno de mensajes (independiente del proveedor):
- `user`: `{"role": "user", "content": "<texto>"}`
- `assistant`: `{"role": "assistant", "content": "<texto>", "tool_calls": [...]}`
  donde cada llamada es `{"id", "name", "arguments"}`.
- `tool`: `{"role": "tool", "tool_call_id", "name", "content", "is_error"}`.
"""

from __future__ import annotations

import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Protocol
from uuid import uuid4

import httpx
from sqlalchemy.orm import Session

from app.ai import prompts, tools
from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Tope de idas y vueltas con el modelo por mensaje del cliente.
MAX_TOOL_ROUNDS = 6


class ChatError(Exception):
    """No se pudo obtener respuesta del modelo (el router lo cuenta amable)."""


@dataclass
class ToolCall:
    """Una herramienta pedida por el modelo."""

    id: str
    name: str
    arguments: dict = field(default_factory=dict)


@dataclass
class ModelReply:
    """Respuesta normalizada del modelo: texto y/o llamadas a herramientas."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMProvider(Protocol):
    """Interfaz mínima común para Ollama y Anthropic."""

    def complete(
        self,
        *,
        messages: list[dict],
        system: str,
        tools_spec: list[dict],
    ) -> ModelReply: ...


@dataclass
class Conversation:
    """Historial de una conversación: formato interno + transcripción visible."""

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


# --- Proveedores ------------------------------------------------------------


class OllamaProvider:
    """Cliente de Ollama (`POST /api/chat`) con tool calling y `stream=false`."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        timeout: float = 60.0,
        num_ctx: int = 8192,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.num_ctx = num_ctx
        self._http = http_client

    def complete(
        self,
        *,
        messages: list[dict],
        system: str,
        tools_spec: list[dict],
    ) -> ModelReply:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                *_to_ollama_messages(messages),
            ],
            "tools": _ollama_tools(tools_spec),
            "stream": False,
            "options": {"num_ctx": self.num_ctx},
        }
        url = f"{self.base_url}/api/chat"
        if self._http is not None:
            response = self._http.post(url, json=payload)
        else:
            response = httpx.post(url, json=payload, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Ollama devolvió una respuesta no válida")
        message = data.get("message") or {}
        text = str(message.get("content") or "").strip()
        return ModelReply(
            text=text,
            tool_calls=_parse_ollama_tool_calls(message.get("tool_calls") or []),
        )


class AnthropicProvider:
    """Proveedor futuro (`LLM_PROVIDER=anthropic`) usando el SDK de Anthropic."""

    def __init__(
        self,
        client,
        *,
        model: str,
        max_tokens: int = 1024,
    ) -> None:
        self._client = client
        self.model = model
        self.max_tokens = max_tokens

    def complete(
        self,
        *,
        messages: list[dict],
        system: str,
        tools_spec: list[dict],
    ) -> ModelReply:
        response = self._client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            tools=tools_spec,
            tool_choice={"type": "auto", "disable_parallel_tool_use": True},
            messages=_to_anthropic_messages(messages),
        )
        texts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in getattr(response, "content", []) or []:
            kind = getattr(block, "type", None)
            if kind == "text":
                text = getattr(block, "text", None)
                if text:
                    texts.append(text)
            elif kind == "tool_use":
                arguments = getattr(block, "input", None) or {}
                tool_calls.append(
                    ToolCall(
                        id=str(getattr(block, "id", "")),
                        name=str(getattr(block, "name", "")),
                        arguments=(
                            dict(arguments) if isinstance(arguments, dict) else {}
                        ),
                    )
                )
        return ModelReply(text="\n".join(texts).strip(), tool_calls=tool_calls)


def _ollama_tools(tools_spec: list[dict]) -> list[dict]:
    """Convierte las herramientas internas al formato `function` de Ollama."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["input_schema"],
            },
        }
        for tool in tools_spec
    ]


def _to_ollama_messages(messages: list[dict]) -> list[dict]:
    converted: list[dict] = []
    for message in messages:
        role = message.get("role")
        if role == "user":
            converted.append({"role": "user", "content": message.get("content", "")})
        elif role == "assistant":
            item: dict = {
                "role": "assistant",
                "content": message.get("content") or "",
            }
            calls = message.get("tool_calls") or []
            if calls:
                item["tool_calls"] = [
                    {
                        "type": "function",
                        "function": {
                            "index": index,
                            "name": call["name"],
                            "arguments": call.get("arguments") or {},
                        },
                    }
                    for index, call in enumerate(calls)
                ]
            converted.append(item)
        elif role == "tool":
            converted.append(
                {
                    "role": "tool",
                    "tool_name": message.get("name", ""),
                    "content": message.get("content", ""),
                }
            )
    return converted


def _parse_ollama_tool_calls(raw_calls) -> list[ToolCall]:
    if not isinstance(raw_calls, list):
        return []
    calls: list[ToolCall] = []
    for item in raw_calls:
        if not isinstance(item, dict):
            continue
        function = item.get("function") or {}
        name = str(function.get("name") or "")
        raw_arguments = function.get("arguments")
        if isinstance(raw_arguments, str):
            try:
                arguments = json.loads(raw_arguments)
            except json.JSONDecodeError:
                arguments = {}
        elif isinstance(raw_arguments, dict):
            arguments = raw_arguments
        else:
            arguments = {}
        if not isinstance(arguments, dict):
            arguments = {}
        calls.append(
            ToolCall(
                id=str(item.get("id") or f"call_{uuid4().hex[:12]}"),
                name=name,
                arguments=arguments,
            )
        )
    return calls


def _to_anthropic_messages(messages: list[dict]) -> list[dict]:
    """Convierte el formato interno a bloques `tool_use`/`tool_result`."""
    converted: list[dict] = []
    for message in messages:
        role = message.get("role")
        if role == "user":
            converted.append({"role": "user", "content": message.get("content", "")})
        elif role == "assistant":
            blocks: list[dict] = []
            text = message.get("content")
            if text:
                blocks.append({"type": "text", "text": text})
            for call in message.get("tool_calls") or []:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call["id"],
                        "name": call["name"],
                        "input": call.get("arguments") or {},
                    }
                )
            if blocks:
                converted.append({"role": "assistant", "content": blocks})
        elif role == "tool":
            result = {
                "type": "tool_result",
                "tool_use_id": message.get("tool_call_id", ""),
                "content": message.get("content", ""),
                "is_error": bool(message.get("is_error")),
            }
            if (
                converted
                and converted[-1]["role"] == "user"
                and isinstance(converted[-1]["content"], list)
            ):
                converted[-1]["content"].append(result)
            else:
                converted.append({"role": "user", "content": [result]})
    return converted


# --- Agente -----------------------------------------------------------------


class ChatAgent:
    """Una vuelta completa: mensaje del cliente → tools → texto final."""

    def __init__(
        self,
        provider: LLMProvider,
        store: ConversationStore,
        *,
        channel: str = "chat",
    ) -> None:
        self._provider = provider
        self.store = store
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
                reply = self._provider.complete(
                    messages=conversation.messages,
                    system=prompts.SYSTEM_PROMPT,
                    tools_spec=tools.TOOLS,
                )
            except ChatError:
                raise
            except Exception as exc:  # noqa: BLE001 - el chat no debe caerse
                logger.exception("Fallo llamando al modelo de IA")
                raise ChatError(
                    "No he podido contactar con el asistente de IA. "
                    "Inténtalo de nuevo en unos segundos."
                ) from exc

            if not reply.tool_calls:
                final = reply.text.strip() or (
                    "Lo siento, no he podido preparar una respuesta."
                )
                conversation.messages.append({"role": "assistant", "content": final})
                return final

            conversation.messages.append(
                {
                    "role": "assistant",
                    "content": reply.text,
                    "tool_calls": [
                        {
                            "id": call.id,
                            "name": call.name,
                            "arguments": call.arguments,
                        }
                        for call in reply.tool_calls
                    ],
                }
            )
            for call in reply.tool_calls:
                content, is_error = tools.dispatch(
                    call.name,
                    call.arguments or {},
                    session=session,
                    last_user_text=user_text,
                    channel=self.channel,
                )
                conversation.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": content,
                        "is_error": is_error,
                    }
                )

        return (
            "Me he quedado dando vueltas con este tema. ¿Puedes repetirme "
            "lo que necesitas con un poco más de detalle?"
        )


def _trim_messages(messages: list[dict], max_messages: int) -> None:
    """Recorta por delante sin romper parejas assistant-tool_calls / tool.

    Solo se corta antes de un mensaje de usuario de texto plano: los mensajes
    `tool` siempre van pegados a su `assistant` con `tool_calls`, así que
    cortar en un usuario de texto no deja ningún resultado huérfano.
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


def build_provider() -> LLMProvider | None:
    """Proveedor activo según `LLM_PROVIDER`, o None si falta configuración."""
    settings = get_settings()
    provider = (settings.llm_provider or "").strip().lower()
    if provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            timeout=settings.ollama_timeout,
            num_ctx=settings.ollama_num_ctx,
        )
    if provider == "anthropic":
        if not settings.anthropic_api_key:
            return None
        import anthropic

        client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key,
            timeout=settings.anthropic_timeout,
            max_retries=1,
        )
        return AnthropicProvider(
            client,
            model=settings.anthropic_model,
            max_tokens=settings.anthropic_max_tokens,
        )
    logger.warning(
        "LLM_PROVIDER no válido: %r (usa 'ollama' o 'anthropic')",
        settings.llm_provider,
    )
    return None


def build_agent(*, channel: str = "chat") -> ChatAgent | None:
    """Agente para un canal (web o WhatsApp), o None si falta configuración."""
    provider = build_provider()
    if provider is None:
        return None
    return ChatAgent(provider, get_store(), channel=channel)


def get_agent() -> ChatAgent | None:
    """Dependencia de FastAPI: agente listo, o None si falta configuración."""
    return build_agent()
