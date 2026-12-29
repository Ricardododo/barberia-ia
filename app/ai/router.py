"""Rutas del chat con IA (fase 4): página y envío de mensajes por htmx.

No hay lógica de negocio aquí: el agente llama a las herramientas, que
llaman a `booking/service.py`.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.ai import agent as chat_agent
from app.core.config import get_settings
from app.core.db import get_session

router = APIRouter()

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

_limiter = chat_agent.RateLimiter()

TOO_MANY = (
    "Has enviado demasiados mensajes seguidos. Espera unos minutos o "
    "reserva desde el formulario web."
)


def _not_configured() -> str:
    """Aviso claro según el proveedor de IA configurado."""
    settings = get_settings()
    provider = (settings.llm_provider or "").strip().lower()
    if provider == "anthropic":
        reason = "falta ANTHROPIC_API_KEY con LLM_PROVIDER=anthropic"
    elif provider == "ollama":
        reason = "revisa OLLAMA_BASE_URL y que Ollama esté disponible"
    else:
        reason = f"LLM_PROVIDER no válido: {settings.llm_provider!r}"
    return (
        f"El chat con IA no está configurado en esta demo ({reason}). "
        "Puedes reservar con el formulario web o gestionar tu cita en «Mi cita»."
    )


def _chat_id(request: Request) -> str:
    """Identificador de conversación guardado en la cookie de sesión firmada."""
    chat_id = request.session.get("chat_id")
    if not chat_id:
        chat_id = uuid4().hex
        request.session["chat_id"] = chat_id
    return chat_id


def _exchange(request: Request, *, status: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "partials/chat_exchange.html", context, status_code=status
    )


@router.get("/chat", response_class=HTMLResponse)
def chat_page(
    request: Request,
    agent: chat_agent.ChatAgent | None = Depends(chat_agent.get_agent),
):
    chat_id = _chat_id(request)
    transcript = agent.store.transcript(chat_id) if agent is not None else []
    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            "configured": agent is not None,
            "transcript": transcript,
            "notice": None if agent is not None else _not_configured(),
        },
    )


@router.post("/chat", response_class=HTMLResponse)
def chat_send(
    request: Request,
    message: str = Form(...),
    session: Session = Depends(get_session),
    agent: chat_agent.ChatAgent | None = Depends(chat_agent.get_agent),
):
    chat_id = _chat_id(request)
    text = " ".join(message.split())

    if not text:
        return _exchange(
            request,
            status=422,
            user_text="",
            reply=None,
            error=None,
            notice="Escribe un mensaje.",
        )
    if agent is None:
        return _exchange(
            request, user_text=text, reply=None, error=None, notice=_not_configured()
        )

    settings = get_settings()
    if not _limiter.allow(
        chat_id, limit=settings.chat_rate_limit, window=settings.chat_rate_window
    ):
        return _exchange(
            request, status=429, user_text=text, reply=None, error=None, notice=TOO_MANY
        )

    try:
        reply = agent.reply(chat_id=chat_id, user_text=text, session=session)
    except chat_agent.ChatError as exc:
        session.rollback()
        return _exchange(
            request, user_text=text, reply=None, error=str(exc), notice=None
        )

    return _exchange(request, user_text=text, reply=reply, error=None, notice=None)


@router.post("/chat/reset", response_class=HTMLResponse)
def chat_reset(
    request: Request,
    agent: chat_agent.ChatAgent | None = Depends(chat_agent.get_agent),
):
    if agent is not None:
        agent.store.clear(_chat_id(request))
    return RedirectResponse("/chat", status_code=303)
