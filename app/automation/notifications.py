"""Avisos por email tras reservar, cambiar o cancelar (fase 8).

Best-effort: un fallo de Resend, la falta de clave o que el cliente no tenga
email nunca rompen la operación ni afectan a la agenda.
"""

from __future__ import annotations

import logging

from app.automation import emails
from app.booking.models import Appointment
from app.core.config import get_settings

logger = logging.getLogger(__name__)


def notify_booking_event(appointment: Appointment, kind: str) -> bool:
    """Envía el email del evento (`confirmation`, `reschedule`, ...)."""
    settings = get_settings()
    email = appointment.customer.email if appointment.customer else None
    if not email:
        logger.debug(
            "Email %s omitido: la cita %s no tiene email",
            kind,
            appointment.booking_code,
        )
        return False
    if not settings.resend_api_key or not settings.email_from:
        logger.debug("Email %s omitido: Resend no está configurado", kind)
        return False
    try:
        message = emails.render_email(kind, appointment)
    except ValueError, AttributeError:
        logger.exception("Email %s: no se pudo preparar el mensaje", kind)
        return False

    client = emails.build_email_client()
    if client is None:
        return False
    try:
        client.send(to=email, subject=message.subject, text=message.text)
        logger.info("Email %s enviado para la cita %s", kind, appointment.booking_code)
        return True
    except Exception:  # noqa: BLE001 - un aviso no tumba la reserva
        logger.exception(
            "Email %s: fallo enviando el aviso de la cita %s",
            kind,
            appointment.booking_code,
        )
        return False
    finally:
        client.close()
