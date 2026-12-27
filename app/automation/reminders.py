"""Recordatorios de citas (fase 8): email y plantilla de WhatsApp.

Idempotentes: se marca `appointments.reminder_sent_at` cuando al menos un
canal acepta el envío, así que repetir la pasada no duplica avisos. Solo se
avisa de citas `booked` cuya hora de inicio cae en las próximas
`REMINDER_HOURS_BEFORE` horas.

Fuera de la ventana de 24 h de WhatsApp el texto libre no está permitido:
los recordatorios usan una plantilla aprobada por Meta configurada en
`WHATSAPP_REMINDER_TEMPLATE` (más `WHATSAPP_REMINDER_LANG`). Si la variable
está vacía, el recordatorio solo se intenta por email.

Uso manual: `python -m app.automation.reminders`
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.automation import emails
from app.automation.emails import build_email_client
from app.booking.models import Appointment
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.time import to_local
from app.whatsapp.client import WhatsAppClient

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReminderResult:
    booking_code: str
    email_sent: bool
    whatsapp_sent: bool


def due_appointments(
    session: Session, *, now: datetime, hours_before: int
) -> list[Appointment]:
    """Citas reservadas sin recordatorio que empiezan dentro de la ventana."""
    window_end = now + timedelta(hours=hours_before)
    query = (
        select(Appointment)
        .options(
            selectinload(Appointment.customer),
            selectinload(Appointment.service),
            selectinload(Appointment.staff),
        )
        .where(
            Appointment.status == "booked",
            Appointment.reminder_sent_at.is_(None),
            Appointment.starts_at > now,
            Appointment.starts_at <= window_end,
        )
        .order_by(Appointment.starts_at)
    )
    return list(session.scalars(query))


def reminder_template_params(appointment: Appointment) -> list[str]:
    """Parámetros del cuerpo de la plantilla de WhatsApp (orden documentado).

    Plantilla esperada: «Hola {{1}}, te recordamos tu cita de {{2}} el {{3}}
    con {{4}} en Barbería Norte. Código: {{5}}.»
    """
    local = to_local(appointment.starts_at)
    return [
        appointment.customer.name,
        appointment.service.name,
        local.strftime("%d/%m/%Y %H:%M"),
        appointment.staff.name,
        appointment.booking_code,
    ]


def process_reminders(
    session: Session,
    *,
    email_client: emails.EmailClient | None,
    whatsapp_client: WhatsAppClient | None,
    now: datetime | None = None,
    hours_before: int | None = None,
    template_name: str | None = None,
    template_lang: str | None = None,
) -> list[ReminderResult]:
    """Envía los recordatorios pendientes y marca los que han salido.

    No hace commit: el llamante confirma la transacción (así la marca de
    `reminder_sent_at` y los envíos se gestionan juntos).
    """
    settings = get_settings()
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("`now` debe incluir zona horaria")
    hours = settings.reminder_hours_before if hours_before is None else hours_before
    template = (
        settings.whatsapp_reminder_template if template_name is None else template_name
    )
    lang = settings.whatsapp_reminder_lang if template_lang is None else template_lang

    results: list[ReminderResult] = []
    for appointment in due_appointments(session, now=now, hours_before=hours):
        customer = appointment.customer
        email_ok = False
        whatsapp_ok = False

        if email_client is not None and customer.email:
            try:
                message = emails.render_email("reminder", appointment)
                email_client.send(
                    to=customer.email, subject=message.subject, text=message.text
                )
                email_ok = True
            except Exception:  # noqa: BLE001 - un canal no bloquea al otro
                logger.exception(
                    "Recordatorio: fallo enviando email de %s",
                    appointment.booking_code,
                )

        if whatsapp_client is not None and template and customer.phone:
            try:
                whatsapp_client.send_template(
                    customer.phone,
                    name=template,
                    language=lang,
                    body_params=reminder_template_params(appointment),
                )
                whatsapp_ok = True
            except Exception:  # noqa: BLE001 - un canal no bloquea al otro
                logger.exception(
                    "Recordatorio: fallo enviando WhatsApp de %s",
                    appointment.booking_code,
                )

        if email_ok or whatsapp_ok:
            appointment.reminder_sent_at = now
            results.append(
                ReminderResult(appointment.booking_code, email_ok, whatsapp_ok)
            )
        else:
            logger.warning(
                "Recordatorio: sin envío para %s (se reintentará)",
                appointment.booking_code,
            )

    session.flush()
    return results


def build_whatsapp_client() -> WhatsAppClient | None:
    settings = get_settings()
    if not settings.whatsapp_access_token or not settings.whatsapp_phone_number_id:
        return None
    return WhatsAppClient(
        access_token=settings.whatsapp_access_token,
        phone_number_id=settings.whatsapp_phone_number_id,
        api_version=settings.whatsapp_api_version,
        timeout=settings.whatsapp_timeout,
    )


def run_reminder_job() -> int:
    """Una pasada completa (planificador o cron): envía y hace commit."""
    settings = get_settings()
    email_client = build_email_client()
    whatsapp_client = (
        build_whatsapp_client() if settings.whatsapp_reminder_template else None
    )
    if email_client is None and whatsapp_client is None:
        logger.debug("Recordatorios: no hay canales configurados")
        return 0
    try:
        with SessionLocal() as session:
            results = process_reminders(
                session,
                email_client=email_client,
                whatsapp_client=whatsapp_client,
            )
            session.commit()
        if results:
            logger.info("Recordatorios enviados: %d", len(results))
        return len(results)
    finally:
        if email_client is not None:
            email_client.close()
        if whatsapp_client is not None:
            whatsapp_client.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    sent = run_reminder_job()
    print(f"Recordatorios enviados: {sent}")


if __name__ == "__main__":
    main()
