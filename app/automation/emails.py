"""Emails transaccionales con Resend (fase 8).

`EmailClient` usa la API HTTP de Resend (`POST https://api.resend.com/emails`).
La clave va en `.env` (`RESEND_API_KEY`) y nunca en el repo; sin clave los
emails simplemente se omiten sin romper la reserva.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

import httpx

from app.booking.models import Appointment
from app.core.config import get_settings
from app.core.time import to_local

logger = logging.getLogger(__name__)

RESEND_API_URL = "https://api.resend.com/emails"

_WEEKDAYS_ES = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)

_KINDS = {
    "confirmation": (
        "Cita confirmada",
        "Tu cita en Barbería Norte está confirmada.",
    ),
    "reschedule": (
        "Cita cambiada",
        "Tu cita en Barbería Norte se ha cambiado.",
    ),
    "cancellation": (
        "Cita cancelada",
        "Tu cita en Barbería Norte ha sido cancelada.",
    ),
    "reminder": (
        "Recordatorio de tu cita",
        "Te recordamos tu próxima cita en Barbería Norte.",
    ),
}


@dataclass(frozen=True)
class EmailMessage:
    subject: str
    text: str


class EmailClient:
    """Cliente mínimo de la API HTTP de Resend."""

    def __init__(
        self,
        *,
        api_key: str,
        sender: str,
        timeout: float = 10.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._sender = sender
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout)

    def send(self, *, to: str, subject: str, text: str) -> str | None:
        """Envía un email y devuelve el id que asigna Resend."""
        payload = {
            "from": self._sender,
            "to": [to],
            "subject": subject,
            "text": text,
        }
        response = self._http.post(
            RESEND_API_URL,
            headers={"Authorization": f"Bearer {self._api_key}"},
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            return data.get("id")
        return None

    def close(self) -> None:
        if self._owns_http:
            self._http.close()


def build_email_client() -> EmailClient | None:
    """Cliente real si hay clave; `None` si faltan credenciales (se omite)."""
    settings = get_settings()
    if not settings.resend_api_key or not settings.email_from:
        return None
    return EmailClient(
        api_key=settings.resend_api_key,
        sender=settings.email_from,
        timeout=settings.email_timeout,
    )


def format_local(value: datetime) -> str:
    """Fecha UTC → texto legible en hora local de la barbería."""
    local = to_local(value)
    weekday = _WEEKDAYS_ES[local.weekday()]
    return f"{weekday} {local.strftime('%d/%m/%Y a las %H:%M')}"


def render_email(kind: str, appointment: Appointment) -> EmailMessage:
    """Asunto y texto del email según el tipo de aviso."""
    if kind not in _KINDS:
        raise ValueError(f"Tipo de email no válido: {kind}")
    headline, summary = _KINDS[kind]
    code = appointment.booking_code
    customer_name = appointment.customer.name.split()[0] if appointment.customer else ""
    greeting = f"Hola {customer_name}:" if customer_name else "Hola:"
    lines = [
        greeting,
        "",
        summary,
        "",
        f"Servicio: {appointment.service.name}",
        f"Barbero: {appointment.staff.name}",
        f"Fecha: {format_local(appointment.starts_at)} (hora de la barbería)",
        f"Código de reserva: {code}",
        "",
    ]
    if kind == "cancellation":
        lines.append(
            "El hueco queda libre. Si quieres pedir otra cita, entra en la web "
            "o reserva por chat o WhatsApp."
        )
    else:
        lines.append(
            "Para cambiar o cancelar la cita, entra en /cita con tu código de "
            "reserva y tu teléfono."
        )
    lines.extend(
        [
            "",
            "Este es un mensaje automático de Barbería Norte.",
        ]
    )
    return EmailMessage(
        subject=f"{headline} · Barbería Norte ({code})",
        text="\n".join(lines),
    )
