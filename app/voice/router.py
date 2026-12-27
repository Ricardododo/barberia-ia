"""Rutas de voz (fases 6 y 7): página con botón de llamada y webhook de Vapi.

No hay lógica de negocio aquí: se valida el secreto del webhook y se delega
en el procesador, que ejecuta las herramientas de la IA con canal `voice`
(navegador) o `phone` (llamada entrante).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.voice import service as voice_service

logger = logging.getLogger(__name__)

router = APIRouter()

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

VOICE_NOT_CONFIGURED = (
    "La voz con IA no está configurada en esta demo (faltan VAPI_PUBLIC_KEY, "
    "VAPI_ASSISTANT_ID o VAPI_WEBHOOK_SECRET). Puedes reservar con el "
    "formulario web, el chat o WhatsApp."
)

_processor: voice_service.VapiProcessor | None = None


def get_processor() -> voice_service.VapiProcessor:
    """Dependencia de FastAPI: procesador único del proceso (demo)."""
    global _processor
    if _processor is None:
        settings = get_settings()
        _processor = voice_service.VapiProcessor(
            session_factory=SessionLocal,
            rate_limit=settings.vapi_rate_limit,
            rate_window=settings.vapi_rate_window,
            max_call_seconds=settings.vapi_max_call_seconds,
        )
    return _processor


def reset_processor() -> None:
    """Descarta el procesador guardado (pruebas o cambio de configuración)."""
    global _processor
    _processor = None


@router.get("/voz", response_class=HTMLResponse)
def voice_page(request: Request):
    """Página de llamada de voz; sin configuración se muestra desactivada."""
    settings = get_settings()
    configured = bool(
        settings.vapi_public_key
        and settings.vapi_assistant_id
        and settings.vapi_webhook_secret
    )
    max_minutes = max(1, settings.vapi_max_call_seconds // 60)
    return templates.TemplateResponse(
        request,
        "voz.html",
        {
            "configured": configured,
            "public_key": settings.vapi_public_key if configured else "",
            "assistant_id": settings.vapi_assistant_id if configured else "",
            "max_seconds": settings.vapi_max_call_seconds,
            "max_minutes": max_minutes,
            "notice": None if configured else VOICE_NOT_CONFIGURED,
        },
    )


@router.post("/webhooks/vapi")
async def receive_webhook(
    request: Request,
    processor: voice_service.VapiProcessor = Depends(get_processor),
) -> Response:
    """Recibe eventos de Vapi: valida el secreto y responde a `tool-calls`."""
    settings = get_settings()
    if not voice_service.verify_secret(
        settings.vapi_webhook_secret,
        request.headers.get("X-Vapi-Secret"),
        request.headers.get("Authorization"),
    ):
        return JSONResponse({"detail": "Secreto no válido"}, status_code=403)

    raw = await request.body()
    try:
        payload = json.loads(raw)
    except ValueError, UnicodeDecodeError:
        return JSONResponse({"detail": "JSON no válido"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"detail": "JSON no válido"}, status_code=400)

    message = payload.get("message")
    if not isinstance(message, dict):
        return JSONResponse({"detail": "Payload no válido"}, status_code=400)

    kind = str(message.get("type") or "")
    if kind != "tool-calls":
        # Vapi manda muchos eventos informativos; solo tool-calls espera datos.
        logger.info("Vapi: evento ignorado (%s)", kind or "sin tipo")
        return JSONResponse({"status": "ignored"})

    return JSONResponse(processor.handle_tool_calls(message))
