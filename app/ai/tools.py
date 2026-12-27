"""Las 6 herramientas del asistente: peticiones de la IA → capa de negocio.

Compartidas por chat, WhatsApp, voz web y teléfono. La IA no inventa datos
(regla 3): precios, disponibilidad y citas salen siempre de aquí. Las
operaciones que modifican datos exigen confirmación previa del cliente
(regla 4) y las de cambio/cancelación verifican identidad con código +
teléfono (regla 5), que ya hace `booking/service`.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.automation import notifications
from app.booking import repository
from app.booking import service as booking_service
from app.booking.schemas import PHONE_RE, normalize_phone
from app.core.time import to_local, to_utc

logger = logging.getLogger(__name__)

# Herramientas que solo se ejecutan si el cliente ha confirmado con un "sí".
CONFIRMATION_REQUIRED = frozenset(
    {"create_booking", "reschedule_booking", "cancel_booking"}
)

# Canales de entrada que pueden crear citas (coinciden con el CHECK de la BD).
CHANNELS = frozenset({"chat", "whatsapp", "voice", "phone"})

# Confirmación explícita: empieza por un sí, no es una pregunta.
_AFFIRMATIVE_RE = re.compile(
    r"^\s*(sí|si|vale|ok|okay|dale|claro|perfecto|confirmo|confirmado|"
    r"adelante|por supuesto|va|vamos|está bien|esta bien|ya|hecho|eso)\b",
    re.IGNORECASE,
)

CONFIRMATION_ERROR = (
    "El cliente todavía no ha confirmado la operación. Repite los datos "
    "completos (servicio, barbero, día, hora y teléfono; o código de reserva "
    "y teléfono) y pide un 'sí' explícito. No vuelvas a llamar a esta "
    "herramienta hasta que el cliente confirme."
)

TOOLS: list[dict] = [
    {
        "name": "list_services",
        "description": (
            "Lista los servicios activos de la barbería con su id, duración "
            "y precio real. Úsala siempre que necesites precios o nombres."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "check_availability",
        "description": (
            "Devuelve los huecos reales y libres para un servicio en un día "
            "concreto, con el id de cada barbero. Úsala antes de ofrecer "
            "horas y antes de reservar. Si no hay huecos, dilo y sugiere "
            "otro día."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "service_id": {"type": "integer", "description": "id del servicio"},
                "date": {
                    "type": "string",
                    "description": "Día en formato YYYY-MM-DD",
                },
                "staff_id": {
                    "type": "integer",
                    "description": "Opcional: solo ese barbero",
                },
            },
            "required": ["service_id", "date"],
        },
    },
    {
        "name": "create_booking",
        "description": (
            "Crea una cita. SOLO llama a esta herramienta cuando el cliente "
            "haya confirmado explícitamente con un 'sí' después de que "
            "repitieras todos los datos. Devuelve el código de reserva."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "service_id": {"type": "integer"},
                "staff_id": {
                    "type": "integer",
                    "description": "id del barbero (lo da check_availability)",
                },
                "date": {"type": "string", "description": "YYYY-MM-DD"},
                "time": {"type": "string", "description": "HH:MM en hora local"},
                "name": {"type": "string", "description": "Nombre del cliente"},
                "phone": {
                    "type": "string",
                    "description": "Teléfono del cliente (con prefijo +34)",
                },
                "email": {"type": "string", "description": "Opcional"},
            },
            "required": ["service_id", "staff_id", "date", "time", "name", "phone"],
        },
    },
    {
        "name": "reschedule_booking",
        "description": (
            "Cambia el hueco de una cita existente. Requiere el código de "
            "reserva y el teléfono del cliente (se verifica la identidad) y "
            "confirmación explícita con un 'sí' tras repetir los datos."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "booking_code": {"type": "string", "description": "6 caracteres"},
                "phone": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD nuevo"},
                "time": {"type": "string", "description": "HH:MM nuevo"},
                "staff_id": {"type": "integer", "description": "Opcional"},
            },
            "required": ["booking_code", "phone", "date", "time"],
        },
    },
    {
        "name": "cancel_booking",
        "description": (
            "Cancela una cita. Requiere el código de reserva y el teléfono "
            "del cliente (se verifica la identidad) y confirmación "
            "explícita con un 'sí' tras repetir los datos."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "booking_code": {"type": "string", "description": "6 caracteres"},
                "phone": {"type": "string"},
            },
            "required": ["booking_code", "phone"],
        },
    },
    {
        "name": "handoff_to_human",
        "description": (
            "Deja un recado para una persona de la barbería: cuando el "
            "cliente lo pida, no entiendas algo o haya un fallo. No crees "
            "ni cancele citas con esta herramienta."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "Motivo del recado"},
                "name": {"type": "string", "description": "Opcional"},
                "phone": {"type": "string", "description": "Opcional"},
            },
            "required": ["reason"],
        },
    },
]


def dispatch(
    name: str,
    args: dict,
    *,
    session: Session,
    last_user_text: str = "",
    channel: str = "chat",
    caller_phone: str = "",
) -> tuple[str, bool]:
    """Ejecuta una herramienta y devuelve (contenido, es_error).

    `caller_phone` es el número del llamante en llamadas telefónicas (solo
    como teléfono de contacto de una reserva nueva; nunca prueba de identidad).
    """
    if name not in {tool["name"] for tool in TOOLS}:
        return f"Herramienta desconocida: {name}", True

    if name in CONFIRMATION_REQUIRED and not is_confirmed(last_user_text):
        return CONFIRMATION_ERROR, True

    try:
        if name == "list_services":
            return _list_services(session), False
        if name == "check_availability":
            return _check_availability(session, args), False
        if name == "create_booking":
            return (
                _create_booking(session, args, channel, caller_phone=caller_phone),
                False,
            )
        if name == "reschedule_booking":
            return _reschedule(session, args), False
        if name == "cancel_booking":
            return _cancel(session, args), False
        return _handoff(args), False
    except KeyError as exc:
        missing = str(exc.args[0]) if exc.args else "desconocido"
        return f"Falta un dato obligatorio: {missing}. Pídeselo al cliente.", True
    except (booking_service.BookingError, ValueError, TypeError) as exc:
        # Error de negocio o de datos: la IA puede explicarlo y reintentar.
        return str(exc), True
    except Exception:  # noqa: BLE001 - el chat no debe caerse por una tool
        logger.exception("Error ejecutando la herramienta %s", name)
        return "Error interno al ejecutar la herramienta. Inténtalo otra vez.", True


def is_confirmed(last_user_text: str) -> bool:
    """Regla 4: el último mensaje del cliente debe ser una confirmación."""
    text = (last_user_text or "").strip()
    if not text or "?" in text:
        return False
    return bool(_AFFIRMATIVE_RE.match(text))


# --- Herramientas ----------------------------------------------------------


def _list_services(session: Session) -> str:
    services = booking_service.list_services(session)
    if not services:
        return "Ahora mismo no hay servicios activos."
    lines = [
        f"- id={service.id} · {service.name} · {service.duration_minutes} min · "
        f"{service.price_cents / 100:.2f} EUR"
        for service in services
    ]
    return "Servicios activos:\n" + "\n".join(lines)


def _check_availability(session: Session, args: dict) -> str:
    service_id = int(args["service_id"])
    day = _parse_day(args["date"])
    staff_id = int(args["staff_id"]) if args.get("staff_id") else None
    service = repository.get_service(session, service_id)
    slots = booking_service.get_availability(
        session,
        service_id=service_id,
        date_from=day,
        date_to=day,
        staff_id=staff_id,
    )
    if not slots:
        return f"No hay huecos libres el {day.isoformat()}. Prueba con otro día."

    names = {person.id: person.name for person in repository.list_staff(session)}
    title = service.name if service else f"servicio {service_id}"
    lines = [f"Huecos libres para «{title}» el {day.isoformat()}:"]
    for slot in slots[:40]:
        local = to_local(slot.starts_at)
        lines.append(
            f"- {local.strftime('%H:%M')} con {names.get(slot.staff_id, '?')} "
            f"(staff_id={slot.staff_id})"
        )
    if len(slots) > 40:
        lines.append(f"(y {len(slots) - 40} huecos más)")
    return "\n".join(lines)


def _create_booking(
    session: Session,
    args: dict,
    channel: str = "chat",
    *,
    caller_phone: str = "",
) -> str:
    if channel not in CHANNELS:
        raise ValueError(f"Canal no válido: {channel}")
    day = _parse_day(args["date"])
    starts_at = _local_start(day, str(args["time"]))
    raw_phone = str(args.get("phone") or "").strip()
    if not raw_phone and channel == "phone":
        # En una reserva nueva por teléfono vale el número del llamante;
        # para cambiar o cancelar nunca se usa como prueba de identidad.
        raw_phone = caller_phone
    phone = normalize_phone(raw_phone)
    if not PHONE_RE.match(phone):
        raise ValueError("Teléfono no válido: usa el formato +34600111222")

    appointment = booking_service.create_booking(
        session,
        name=str(args["name"]).strip(),
        phone=phone,
        email=(args.get("email") or None),
        service_id=int(args["service_id"]),
        staff_id=int(args["staff_id"]),
        starts_at=starts_at,
        channel=channel,
    )
    session.commit()
    notifications.notify_booking_event(appointment, "confirmation")
    return (
        f"Cita creada con éxito. Código de reserva: {appointment.booking_code}. "
        f"{appointment.service.name} con "
        f"{_staff_name(session, appointment.staff_id)} el "
        f"{to_local(appointment.starts_at).strftime('%d/%m/%Y %H:%M')} "
        f"(hora de la barbería). Teléfono {phone}."
    )


def _reschedule(session: Session, args: dict) -> str:
    day = _parse_day(args["date"])
    starts_at = _local_start(day, str(args["time"]))
    phone = normalize_phone(str(args["phone"]))
    appointment = booking_service.reschedule_booking(
        session,
        booking_code=str(args["booking_code"]).strip().upper(),
        phone=phone,
        starts_at=starts_at,
        staff_id=int(args["staff_id"]) if args.get("staff_id") else None,
    )
    session.commit()
    notifications.notify_booking_event(appointment, "reschedule")
    return (
        f"Cita {appointment.booking_code} cambiada a "
        f"{to_local(appointment.starts_at).strftime('%d/%m/%Y %H:%M')} "
        f"con {_staff_name(session, appointment.staff_id)}."
    )


def _cancel(session: Session, args: dict) -> str:
    phone = normalize_phone(str(args["phone"]))
    appointment = booking_service.cancel_booking(
        session,
        booking_code=str(args["booking_code"]).strip().upper(),
        phone=phone,
    )
    session.commit()
    notifications.notify_booking_event(appointment, "cancellation")
    return (
        f"Cita {appointment.booking_code} cancelada. El hueco ya está libre "
        "para otra persona."
    )


def _handoff(args: dict) -> str:
    detail = str(args.get("reason", "")).strip()
    logger.info("Chat: recado para una persona (%s)", detail)
    return (
        "Recado anotado: una persona de la barbería se pondrá en contacto "
        "contigo. Si lo prefieres, también puedes llamar al teléfono de la "
        "barbería."
    )


# --- Auxiliares ------------------------------------------------------------


def _staff_name(session: Session, staff_id: int) -> str:
    person = repository.get_staff(session, staff_id)
    return person.name if person else "barbero"


def _parse_day(value: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"Fecha no válida: {value} (usa YYYY-MM-DD)") from None


def _local_start(day: date, hhmm: str) -> datetime:
    """HH:MM en hora de la barbería → instante UTC."""
    try:
        hour, minute = (int(part) for part in str(hhmm).split(":"))
        local = datetime(day.year, day.month, day.day, hour, minute)
    except ValueError, TypeError:
        raise ValueError(f"Hora no válida: {hhmm} (usa HH:MM)") from None
    return to_utc(local)
