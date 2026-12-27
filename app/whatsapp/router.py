"""Webhook de WhatsApp Cloud API (fase 5): verificación y mensajes entrantes.

No hay lógica de negocio aquí: se comprueba la firma de Meta, se encolan los
mensajes nuevos y el procesador reutiliza el agente de la fase 4.
"""

from __future__ import annotations

import hmac
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from app.ai import agent as chat_agent
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.whatsapp import service as whatsapp_service
from app.whatsapp.client import WhatsAppClient

logger = logging.getLogger(__name__)

router = APIRouter()

_processor: whatsapp_service.WhatsAppProcessor | None = None


def get_processor() -> whatsapp_service.WhatsAppProcessor:
    """Dependencia de FastAPI: procesador único del proceso (demo)."""
    global _processor
    if _processor is None:
        settings = get_settings()
        sender = None
        if settings.whatsapp_access_token and settings.whatsapp_phone_number_id:
            sender = WhatsAppClient(
                access_token=settings.whatsapp_access_token,
                phone_number_id=settings.whatsapp_phone_number_id,
                api_version=settings.whatsapp_api_version,
                timeout=settings.whatsapp_timeout,
            )
        _processor = whatsapp_service.WhatsAppProcessor(
            agent=chat_agent.build_agent(channel="whatsapp"),
            sender=sender,
            session_factory=SessionLocal,
            dedupe=whatsapp_service.MessageDeduplicator(
                ttl_seconds=settings.whatsapp_dedupe_ttl,
                max_items=settings.whatsapp_dedupe_max,
            ),
        )
    return _processor


def reset_processor() -> None:
    """Descarta el procesador guardado (pruebas o cambio de configuración)."""
    global _processor
    _processor = None


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
def verify_webhook(request: Request) -> Response:
    """Handshake de Meta: devuelve `hub.challenge` si el verify token coincide."""
    settings = get_settings()
    params = request.query_params
    mode = params.get("hub.mode")
    token = params.get("hub.verify_token") or ""
    challenge = params.get("hub.challenge") or ""
    expected = settings.whatsapp_verify_token
    if (
        mode == "subscribe"
        and expected
        and hmac.compare_digest(token.encode(), expected.encode())
    ):
        return PlainTextResponse(challenge, status_code=200)
    return PlainTextResponse("Verificación fallida", status_code=403)


@router.post("/webhooks/whatsapp")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    processor: whatsapp_service.WhatsAppProcessor = Depends(get_processor),
) -> Response:
    """Recibe eventos de Meta: valida la firma y responde 200 cuanto antes."""
    settings = get_settings()
    raw = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    if not whatsapp_service.verify_signature(
        settings.whatsapp_app_secret, raw, signature
    ):
        return JSONResponse({"detail": "Firma no válida"}, status_code=403)

    try:
        payload = json.loads(raw)
    except ValueError, UnicodeDecodeError:
        return JSONResponse({"detail": "JSON no válido"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"detail": "JSON no válido"}, status_code=400)

    for message in processor.accept(payload):
        background_tasks.add_task(processor.handle, message)
    # Meta exige un 200 rápido; los avisos de estado y objetos ajenos se ignoran.
    return JSONResponse({"status": "ok"})
