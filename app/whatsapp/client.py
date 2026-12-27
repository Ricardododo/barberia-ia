"""Envío de mensajes por la WhatsApp Cloud API (Graph API).

`send_text` solo se usa dentro de la ventana de atención de 24 h que abre
cada mensaje del cliente. Fuera de esa ventana Meta exige plantillas
aprobadas: `send_template` las usa para los recordatorios (fase 8).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import httpx

logger = logging.getLogger(__name__)

# Límite de un mensaje de texto de WhatsApp y tamaño de cada trozo.
MAX_TEXT = 4096
CHUNK = 4000


class WhatsAppClient:
    """Cliente mínimo para `POST /<phone_number_id>/messages`."""

    def __init__(
        self,
        *,
        access_token: str,
        phone_number_id: str,
        api_version: str = "v27.0",
        timeout: float = 10.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._access_token = access_token
        self._phone_number_id = phone_number_id
        self._api_version = api_version
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout)

    @property
    def url(self) -> str:
        return (
            f"https://graph.facebook.com/{self._api_version}/"
            f"{self._phone_number_id}/messages"
        )

    def send_text(self, to: str, body: str) -> str | None:
        """Envía un texto y devuelve el id del último mensaje aceptado."""
        last_id = None
        for chunk in _chunks(body):
            payload: dict = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "type": "text",
                "text": {"preview_url": False, "body": chunk},
            }
            _put_recipient(payload, to)
            last_id = self._send(payload) or last_id
        return last_id

    def send_template(
        self,
        to: str,
        *,
        name: str,
        language: str = "es",
        body_params: Sequence[str] = (),
    ) -> str | None:
        """Envía una plantilla aprobada (obligatoria fuera de la ventana 24 h)."""
        parameters = [{"type": "text", "text": str(value)} for value in body_params]
        template: dict = {"name": name, "language": {"code": language}}
        if parameters:
            template["components"] = [{"type": "body", "parameters": parameters}]
        payload: dict = {
            "messaging_product": "whatsapp",
            "type": "template",
            "template": template,
        }
        _put_recipient(payload, to)
        return self._send(payload)

    def _send(self, payload: dict) -> str | None:
        response = self._http.post(
            self.url,
            headers={"Authorization": f"Bearer {self._access_token}"},
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        messages = data.get("messages") or []
        if messages:
            return messages[0].get("id")
        return None

    def close(self) -> None:
        if self._owns_http:
            self._http.close()


def _put_recipient(payload: dict, to: str) -> None:
    """Meta identifica por BSUID a usuarios con nombre de usuario."""
    if _is_bsuid(to):
        payload["recipient"] = to
    else:
        payload["to"] = to


def _is_bsuid(value: str) -> bool:
    """Los BSUID tienen forma «US.123…» (dos letras mayúsculas y punto)."""
    prefix, _, _rest = value.partition(".")
    return len(prefix) == 2 and prefix.isalpha() and prefix.isupper()


def _chunks(body: str) -> list[str]:
    text = body.strip() or "(sin contenido)"
    if len(text) <= MAX_TEXT:
        return [text]
    return [text[i : i + CHUNK] for i in range(0, len(text), CHUNK)]
