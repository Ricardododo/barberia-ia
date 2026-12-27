"""Rutas HTML de la reserva web (fase 2).

Sin lógica de negocio: leen formularios, llaman a `booking.service` y
devuelven páginas. Los errores de negocio se traducen a códigos HTTP.
"""

from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.automation import notifications
from app.booking import service
from app.booking.availability import group_by_start
from app.booking.schemas import BookingIn, PhoneIn, parse_slot
from app.core.db import get_session
from app.core.time import business_tz, to_local

router = APIRouter()

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
# Disponible en las plantillas: hora local del negocio (Europe/Madrid).
templates.env.globals["to_local"] = to_local


def _render(
    request: Request, name: str, *, status: int = 200, **context
) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context, status_code=status)


def _today() -> date:
    return datetime.now(business_tz()).date()


def _error_message(exc: Exception) -> str:
    return str(exc) or "No se pudo completar la operación"


def _slot_options(
    session: Session, *, service_id: int, day: date, staff_id: int | None
) -> list[dict]:
    """Opciones del desplegable de horas (parcial htmx de `/huecos`)."""
    slots = service.get_availability(
        session,
        service_id=service_id,
        date_from=day,
        date_to=day,
        staff_id=staff_id,
    )
    names = {p.id: p.name for p in service.list_staff_for_service(session, service_id)}

    options: list[dict] = []
    if staff_id is None:
        # "Cualquiera": una opción por hora, con el primer barbero libre.
        for starts_at, free_ids in group_by_start(slots).items():
            note = (
                names.get(free_ids[0], "")
                if len(free_ids) == 1
                else f"{len(free_ids)} barberos libres"
            )
            options.append(
                {
                    "value": f"{free_ids[0]}|{starts_at.isoformat()}",
                    "label": to_local(starts_at).strftime("%H:%M"),
                    "note": note,
                }
            )
    else:
        for slot in slots:
            options.append(
                {
                    "value": f"{slot.staff_id}|{slot.starts_at.isoformat()}",
                    "label": to_local(slot.starts_at).strftime("%H:%M"),
                    "note": names.get(slot.staff_id, ""),
                }
            )
    return options


def _render_reservar(
    request: Request,
    session: Session,
    *,
    service_id: int,
    error: str | None = None,
    status: int = 200,
) -> HTMLResponse:
    target = next(
        (s for s in service.list_services(session) if s.id == service_id), None
    )
    if target is None:
        return RedirectResponse("/", status_code=303)
    return _render(
        request,
        "reservar.html",
        status=status,
        service=target,
        staff=service.list_staff_for_service(session, service_id),
        today=_today(),
        error=error,
    )


def _render_cita(
    request: Request,
    session: Session,
    code: str,
    *,
    phone: str = "",
    error: str | None = None,
    status: int = 200,
) -> HTMLResponse:
    """Página de la cita con las acciones (solo tras verificar el teléfono)."""
    try:
        appointment = service.get_appointment(session, code)
    except service.AppointmentNotFound:
        return _render(
            request,
            "error.html",
            status=404,
            message="No existe ninguna cita con ese código.",
        )
    return _render(
        request,
        "cita.html",
        status=status,
        appointment=appointment,
        staff=service.list_staff_for_service(session, appointment.service_id),
        today=_today(),
        phone=phone,
        error=error,
    )


def _render_cita_form(
    request: Request, *, code: str = "", error: str | None = None, status: int = 200
) -> HTMLResponse:
    """Formulario de acceso a la cita (código + teléfono)."""
    return _render(
        request,
        "cita.html",
        status=status,
        appointment=None,
        code=code,
        error=error,
    )


@router.get("/", response_class=HTMLResponse)
def index(request: Request, session: Session = Depends(get_session)):
    return _render(request, "index.html", services=service.list_services(session))


@router.get("/reservar", response_class=HTMLResponse)
def reservar_form(
    request: Request,
    service_id: int,
    session: Session = Depends(get_session),
):
    return _render_reservar(request, session, service_id=service_id)


@router.get("/huecos", response_class=HTMLResponse)
def huecos(
    request: Request,
    service_id: int,
    day: date,
    staff_id: str | None = None,
    session: Session = Depends(get_session),
):
    """Parcial htmx: huecos de un día (lo carga el formulario al cambiar)."""
    try:
        staff = int(staff_id) if staff_id else None
    except ValueError:
        staff = None
    return _render(
        request,
        "partials/huecos.html",
        options=_slot_options(session, service_id=service_id, day=day, staff_id=staff),
    )


@router.post("/reservar", response_class=HTMLResponse)
def reservar_submit(
    request: Request,
    service_id: int = Form(...),
    staff_id: str = Form(""),
    slot: str = Form(...),
    name: str = Form(...),
    phone: str = Form(...),
    email: str = Form(""),
    session: Session = Depends(get_session),
):
    try:
        data = BookingIn(
            service_id=service_id,
            slot=slot,
            name=name,
            phone=phone,
            email=email,
        )
    except ValidationError as exc:
        message = "; ".join(
            err["msg"].removeprefix("Value error, ") for err in exc.errors()
        )
        return _render_reservar(
            request, session, service_id=service_id, error=message, status=422
        )

    starts_staff, starts_at = data.slot_parts
    try:
        appointment = service.create_booking(
            session,
            name=data.name,
            phone=data.phone,
            email=data.email,
            service_id=data.service_id,
            staff_id=starts_staff,
            starts_at=starts_at,
            channel="web",
        )
    except service.SlotUnavailable as exc:
        return _render_reservar(
            request,
            session,
            service_id=service_id,
            error=_error_message(exc),
            status=409,
        )
    except service.InvalidBooking as exc:
        return _render_reservar(
            request,
            session,
            service_id=service_id,
            error=_error_message(exc),
            status=422,
        )

    session.commit()
    notifications.notify_booking_event(appointment, "confirmation")
    return RedirectResponse(
        f"/confirmacion/{appointment.booking_code}", status_code=303
    )


@router.get("/confirmacion/{code}", response_class=HTMLResponse)
def confirmacion(request: Request, code: str, session: Session = Depends(get_session)):
    try:
        appointment = service.get_appointment(session, code)
    except service.AppointmentNotFound:
        return _render(
            request,
            "error.html",
            status=404,
            message="No existe ninguna cita con ese código.",
        )
    return _render(request, "confirmacion.html", appointment=appointment)


@router.get("/cita", response_class=HTMLResponse)
def cita_form(request: Request, code: str = ""):
    return _render_cita_form(request, code=code)


@router.post("/cita", response_class=HTMLResponse)
def cita_verify(
    request: Request,
    code: str = Form(...),
    phone: str = Form(...),
    session: Session = Depends(get_session),
):
    try:
        phone_v = PhoneIn(phone=phone).phone
        appointment = service.get_appointment(session, code)
        service.verify_identity(appointment, phone_v)
    except ValidationError:
        return _render_cita_form(
            request, code=code, error="Teléfono no válido", status=422
        )
    except service.IdentityMismatch as exc:
        return _render_cita_form(
            request, code=code, error=_error_message(exc), status=403
        )
    except service.AppointmentNotFound as exc:
        return _render_cita_form(
            request, code=code, error=_error_message(exc), status=404
        )
    return _render_cita(request, session, code, phone=phone_v)


@router.post("/cita/{code}/cambiar", response_class=HTMLResponse)
def cita_cambiar(
    request: Request,
    code: str,
    phone: str = Form(...),
    slot: str = Form(...),
    session: Session = Depends(get_session),
):
    try:
        phone_v = PhoneIn(phone=phone).phone
        starts_staff, starts_at = parse_slot(slot)
        appointment = service.reschedule_booking(
            session,
            booking_code=code,
            phone=phone_v,
            starts_at=starts_at,
            staff_id=starts_staff,
        )
    except ValidationError:
        return _render_cita_form(
            request, code=code, error="Teléfono no válido", status=422
        )
    except service.IdentityMismatch as exc:
        return _render_cita_form(
            request, code=code, error=_error_message(exc), status=403
        )
    except service.AppointmentNotFound as exc:
        return _render_cita_form(
            request, code=code, error=_error_message(exc), status=404
        )
    except (service.SlotUnavailable, service.InvalidBooking) as exc:
        return _render_cita(
            request, session, code, phone=phone_v, error=_error_message(exc), status=409
        )

    session.commit()
    notifications.notify_booking_event(appointment, "reschedule")
    return RedirectResponse(f"/confirmacion/{code}", status_code=303)


@router.post("/cita/{code}/cancelar", response_class=HTMLResponse)
def cita_cancelar(
    request: Request,
    code: str,
    phone: str = Form(...),
    session: Session = Depends(get_session),
):
    try:
        phone_v = PhoneIn(phone=phone).phone
        appointment = service.cancel_booking(session, booking_code=code, phone=phone_v)
    except ValidationError:
        return _render_cita_form(
            request, code=code, error="Teléfono no válido", status=422
        )
    except service.IdentityMismatch as exc:
        return _render_cita_form(
            request, code=code, error=_error_message(exc), status=403
        )
    except service.AppointmentNotFound as exc:
        return _render_cita_form(
            request, code=code, error=_error_message(exc), status=404
        )
    except service.InvalidBooking as exc:
        return _render_cita(
            request, session, code, phone=phone_v, error=_error_message(exc), status=409
        )

    session.commit()
    notifications.notify_booking_event(appointment, "cancellation")
    return RedirectResponse(f"/confirmacion/{code}", status_code=303)
