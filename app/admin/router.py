"""Rutas del panel admin: login, agenda, servicios, barberos, horarios y métricas.

Todas las rutas cuelgan de `auth.require_admin`: sin sesión válida → 303
al login. La lógica de negocio vive en `booking/service`, `booking/metrics`,
`catalog/service` y `automation`.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.admin import auth
from app.booking import metrics as booking_metrics
from app.booking import service as booking_service
from app.booking.availability import merge_ranges
from app.booking.service import DaySchedule
from app.catalog import service as catalog_service
from app.core.db import get_session
from app.core.time import business_tz, to_local, to_utc

router = APIRouter(prefix="/admin")

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["to_local"] = to_local


def _render(
    request: Request, name: str, *, status: int = 200, **context
) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context, status_code=status)


_WEEKDAYS_ES = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)
_MONTHS_ES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def _spanish_day(day: date) -> str:
    return (
        f"{_WEEKDAYS_ES[day.weekday()]} {day.day} "
        f"{_MONTHS_ES[day.month - 1]} {day.year}"
    )


def _today() -> date:
    return datetime.now(business_tz()).date()


# --- Login -----------------------------------------------------------------


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str | None = None):
    if auth.is_logged_in(request):
        return RedirectResponse("/admin/agenda", status_code=303)
    return _render(
        request, "admin/login.html", error=None, next=auth.safe_next(next, "")
    )


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form(""),
):
    if not auth.try_login(request, username, password):
        return _render(
            request,
            "admin/login.html",
            status=401,
            error="Usuario o contraseña incorrectos",
            next=auth.safe_next(next, ""),
            username=username,
        )
    return RedirectResponse(auth.safe_next(next), status_code=303)


@router.post("/logout")
def logout(request: Request):
    auth.logout(request)
    return RedirectResponse("/admin/login", status_code=303)


@router.get("", response_class=HTMLResponse)
@router.get("/")
def admin_home():
    return RedirectResponse("/admin/agenda", status_code=303)


# --- Agenda ----------------------------------------------------------------


@router.get("/agenda", response_class=HTMLResponse)
def agenda(
    request: Request,
    fecha: date | None = None,
    barbero: int | None = None,
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    day = fecha or _today()
    schedule = booking_service.get_day_schedule(session, day=day, staff_id=barbero)
    step = booking_service.get_slot_minutes(session)
    grid = _agenda_grid(schedule, step_minutes=step)
    message = request.session.pop("flash", None)
    return _render(
        request,
        "admin/agenda.html",
        grid=grid,
        day=day,
        day_label=_spanish_day(day),
        prev_day=(day - timedelta(days=1)).isoformat(),
        next_day=(day + timedelta(days=1)).isoformat(),
        staff=catalog_service.list_staff(session),
        selected_staff=barbero,
        appointments=schedule.appointments,
        status_labels=_STATUS_LABELS,
        message=message,
    )


_STATUS_LABELS = {
    "booked": "Reservada",
    "cancelled": "Cancelada",
    "completed": "Completada",
    "no_show": "No presentada",
}
_STATUS_FLASH = {
    "booked": "reservada",
    "completed": "completada",
    "no_show": "no presentada",
}


def _agenda_grid(schedule: DaySchedule, *, step_minutes: int) -> dict:
    """Filas = horas del día; columnas = barberos; celdas = estado."""
    day = schedule.day
    open_ranges: dict[int, list[tuple[time, time]]] = {}
    for person in schedule.staff:
        open_ranges[person.id] = merge_ranges(
            [
                (start, end)
                for (weekday, start, end) in schedule.hours.get(person.id, ())
                if weekday == day.weekday()
            ]
        )

    opens = [s for ranges in open_ranges.values() for s, _ in ranges]
    closes = [e for ranges in open_ranges.values() for _, e in ranges]
    if not opens:
        return {"times": [], "columns": []}

    step = timedelta(minutes=step_minutes)
    cursor = datetime.combine(day, min(opens))
    end = datetime.combine(day, max(closes))

    busy: dict[int, list[tuple[datetime, datetime, str, str]]] = {}
    for person in schedule.staff:
        items: list[tuple[datetime, datetime, str, str]] = []
        for appt in schedule.appointments:
            if appt.staff_id != person.id:
                continue
            items.append(
                (
                    to_local(appt.starts_at),
                    to_local(appt.ends_at),
                    f"{appt.service.name} · {appt.customer.name}",
                    appt.status,
                )
            )
        for off_start, off_end in schedule.time_offs.get(person.id, ()):
            items.append(
                (to_local(off_start), to_local(off_end), "Bloqueado", "blocked")
            )
        busy[person.id] = items

    times: list[str] = []
    columns: list[dict] = [
        {"name": person.name, "cells": []} for person in schedule.staff
    ]
    while cursor < end:
        times.append(cursor.strftime("%H:%M"))
        for index, person in enumerate(schedule.staff):
            columns[index]["cells"].append(
                _agenda_cell(person.id, cursor, open_ranges, busy)
            )
        cursor += step

    return {"times": times, "columns": columns}


def _agenda_cell(
    staff_id: int,
    cursor: datetime,
    open_ranges: dict[int, list[tuple[time, time]]],
    busy: dict[int, list[tuple[datetime, datetime, str, str]]],
) -> dict:
    in_hours = any(
        start <= cursor.time() < end for start, end in open_ranges.get(staff_id, ())
    )
    if not in_hours:
        return {"kind": "closed", "label": ""}
    for starts, ends, label, kind in busy.get(staff_id, ()):
        if starts <= cursor < ends:
            # La etiqueta solo en la primera fila de la ocupación.
            shown = label if starts == cursor else ""
            return {"kind": kind, "label": shown}
    return {"kind": "free", "label": "Libre"}


# --- Servicios -------------------------------------------------------------


def _render_servicios(
    request: Request,
    session: Session,
    *,
    error: str | None = None,
    message: str | None = None,
    status: int = 200,
) -> HTMLResponse:
    return _render(
        request,
        "admin/servicios.html",
        status=status,
        services=catalog_service.list_services_all(session),
        error=error,
        message=message,
    )


def _parse_duration_price(duration: str, price: str) -> tuple[int, int]:
    try:
        duration_minutes = int(duration)
    except ValueError:
        raise catalog_service.InvalidService("La duración debe ser un número") from None
    try:
        price_cents = int(Decimal(price.strip() or "0") * 100)
    except InvalidOperation, ValueError:
        raise catalog_service.InvalidService(
            "El precio no es un número válido"
        ) from None
    return duration_minutes, price_cents


@router.get("/servicios", response_class=HTMLResponse)
def servicios(
    request: Request,
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    message = request.session.pop("flash", None)
    return _render_servicios(request, session, message=message)


@router.post("/servicios", response_class=HTMLResponse)
def servicio_create(
    request: Request,
    name: str = Form(...),
    duration: str = Form(...),
    price: str = Form(...),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        duration_minutes, price_cents = _parse_duration_price(duration, price)
        catalog_service.create_service(
            session,
            name=name,
            duration_minutes=duration_minutes,
            price_cents=price_cents,
        )
        session.commit()
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_servicios(request, session, error=str(exc), status=422)
    request.session["flash"] = "Servicio creado."
    return RedirectResponse("/admin/servicios", status_code=303)


@router.post("/servicios/{service_id}", response_class=HTMLResponse)
def servicio_update(
    request: Request,
    service_id: int,
    name: str = Form(...),
    duration: str = Form(...),
    price: str = Form(...),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        duration_minutes, price_cents = _parse_duration_price(duration, price)
        catalog_service.update_service(
            session,
            service_id,
            name=name,
            duration_minutes=duration_minutes,
            price_cents=price_cents,
        )
        session.commit()
    except catalog_service.ServiceNotFound as exc:
        session.rollback()
        return _render_servicios(request, session, error=str(exc), status=404)
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_servicios(request, session, error=str(exc), status=422)
    request.session["flash"] = "Servicio actualizado."
    return RedirectResponse("/admin/servicios", status_code=303)


@router.post("/servicios/{service_id}/toggle", response_class=HTMLResponse)
def servicio_toggle(
    request: Request,
    service_id: int,
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        service = catalog_service.toggle_service(session, service_id)
    except catalog_service.ServiceNotFound as exc:
        session.rollback()
        return _render_servicios(request, session, error=str(exc), status=404)
    session.commit()
    state = "activado" if service.is_active else "desactivado"
    request.session["flash"] = f"Servicio {state}."
    return RedirectResponse("/admin/servicios", status_code=303)


# --- Agenda: estados de una cita -------------------------------------------


@router.post("/citas/{code}/estado")
def cita_estado(
    request: Request,
    code: str,
    status: str = Form(...),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    """Marca una cita como completada, no presentada o de nuevo reservada."""
    try:
        appointment = booking_service.update_appointment_status(session, code, status)
    except booking_service.AppointmentNotFound as exc:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except booking_service.InvalidBooking as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    day = to_local(appointment.starts_at).date().isoformat()
    session.commit()
    request.session["flash"] = (
        f"Cita {appointment.booking_code} marcada como {_STATUS_FLASH[status]}."
    )
    return RedirectResponse(f"/admin/agenda?fecha={day}", status_code=303)


# --- Barberos ----------------------------------------------------------------


def _render_barberos(
    request: Request,
    session: Session,
    *,
    error: str | None = None,
    message: str | None = None,
    status: int = 200,
) -> HTMLResponse:
    return _render(
        request,
        "admin/barberos.html",
        status=status,
        staff=catalog_service.list_staff_all(session),
        services=catalog_service.list_services_all(session),
        error=error,
        message=message,
    )


@router.get("/barberos", response_class=HTMLResponse)
def barberos(
    request: Request,
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    message = request.session.pop("flash", None)
    return _render_barberos(request, session, message=message)


@router.post("/barberos", response_class=HTMLResponse)
def barbero_create(
    request: Request,
    name: str = Form(...),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        catalog_service.create_staff(session, name=name)
        session.commit()
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_barberos(request, session, error=str(exc), status=422)
    request.session["flash"] = "Barbero creado."
    return RedirectResponse("/admin/barberos", status_code=303)


@router.post("/barberos/{staff_id}", response_class=HTMLResponse)
def barbero_update(
    request: Request,
    staff_id: int,
    name: str = Form(...),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        catalog_service.update_staff(session, staff_id, name=name)
        session.commit()
    except catalog_service.StaffNotFound as exc:
        session.rollback()
        return _render_barberos(request, session, error=str(exc), status=404)
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_barberos(request, session, error=str(exc), status=422)
    request.session["flash"] = "Barbero actualizado."
    return RedirectResponse("/admin/barberos", status_code=303)


@router.post("/barberos/{staff_id}/toggle", response_class=HTMLResponse)
def barbero_toggle(
    request: Request,
    staff_id: int,
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        person = catalog_service.toggle_staff(session, staff_id)
        session.commit()
    except catalog_service.StaffNotFound as exc:
        session.rollback()
        return _render_barberos(request, session, error=str(exc), status=404)
    state = "activado" if person.is_active else "desactivado"
    request.session["flash"] = f"Barbero {state}."
    return RedirectResponse("/admin/barberos", status_code=303)


@router.post("/barberos/{staff_id}/servicios", response_class=HTMLResponse)
def barbero_servicios(
    request: Request,
    staff_id: int,
    service_ids: list[int] | None = Form(None),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        catalog_service.set_staff_services(session, staff_id, service_ids or [])
        session.commit()
    except catalog_service.StaffNotFound as exc:
        session.rollback()
        return _render_barberos(request, session, error=str(exc), status=404)
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_barberos(request, session, error=str(exc), status=422)
    request.session["flash"] = "Servicios del barbero actualizados."
    return RedirectResponse("/admin/barberos", status_code=303)


# --- Horarios, bloqueos y granularidad --------------------------------------


def _parse_time(value: str) -> time:
    try:
        return time.fromisoformat(value.strip())
    except ValueError:
        raise catalog_service.InvalidStaff("Hora no válida (usa HH:MM)") from None


def _parse_local_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        raise catalog_service.InvalidStaff("Fecha y hora no válidas") from None
    return to_utc(parsed)


def _render_horarios(
    request: Request,
    session: Session,
    *,
    staff_id: int | None = None,
    error: str | None = None,
    message: str | None = None,
    status: int = 200,
) -> HTMLResponse:
    staff = catalog_service.list_staff_all(session)
    selected = next((person for person in staff if person.id == staff_id), None)
    if selected is None and staff:
        selected = staff[0]
    hours = catalog_service.list_working_hours(session, selected.id) if selected else []
    time_offs = catalog_service.list_time_offs(session, selected.id) if selected else []
    return _render(
        request,
        "admin/horarios.html",
        status=status,
        staff=staff,
        selected=selected,
        hours=hours,
        time_offs=time_offs,
        slot_minutes=booking_service.get_slot_minutes(session),
        weekdays=_WEEKDAYS_ES,
        error=error,
        message=message,
    )


@router.get("/horarios", response_class=HTMLResponse)
def horarios(
    request: Request,
    barbero: int | None = None,
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    message = request.session.pop("flash", None)
    return _render_horarios(request, session, staff_id=barbero, message=message)


@router.post("/horarios", response_class=HTMLResponse)
def horario_create(
    request: Request,
    staff_id: int = Form(...),
    day_of_week: int = Form(...),
    start: str = Form(...),
    end: str = Form(...),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        start_time = _parse_time(start)
        end_time = _parse_time(end)
        catalog_service.add_working_hours(
            session,
            staff_id,
            day_of_week=day_of_week,
            start_time=start_time,
            end_time=end_time,
        )
        session.commit()
    except catalog_service.StaffNotFound as exc:
        session.rollback()
        return _render_horarios(
            request, session, staff_id=staff_id, error=str(exc), status=404
        )
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_horarios(
            request, session, staff_id=staff_id, error=str(exc), status=422
        )
    request.session["flash"] = "Tramo de horario añadido."
    return RedirectResponse(f"/admin/horarios?barbero={staff_id}", status_code=303)


@router.post("/horarios/{hour_id}/eliminar")
def horario_delete(
    request: Request,
    hour_id: int,
    staff_id: int | None = Form(None),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        catalog_service.delete_working_hours(session, hour_id)
        session.commit()
    except catalog_service.CatalogError as exc:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    request.session["flash"] = "Tramo de horario eliminado."
    target = f"/admin/horarios?barbero={staff_id}" if staff_id else "/admin/horarios"
    return RedirectResponse(target, status_code=303)


@router.post("/bloqueos", response_class=HTMLResponse)
def bloqueo_create(
    request: Request,
    staff_id: int = Form(...),
    starts: str = Form(...),
    ends: str = Form(...),
    reason: str = Form(""),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        starts_at = _parse_local_datetime(starts)
        ends_at = _parse_local_datetime(ends)
        catalog_service.add_time_off(
            session,
            staff_id,
            starts_at=starts_at,
            ends_at=ends_at,
            reason=reason or None,
        )
        session.commit()
    except catalog_service.StaffNotFound as exc:
        session.rollback()
        return _render_horarios(
            request, session, staff_id=staff_id, error=str(exc), status=404
        )
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_horarios(
            request, session, staff_id=staff_id, error=str(exc), status=422
        )
    request.session["flash"] = "Bloqueo añadido."
    return RedirectResponse(f"/admin/horarios?barbero={staff_id}", status_code=303)


@router.post("/bloqueos/{time_off_id}/eliminar")
def bloqueo_delete(
    request: Request,
    time_off_id: int,
    staff_id: int | None = Form(None),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        catalog_service.delete_time_off(session, time_off_id)
        session.commit()
    except catalog_service.CatalogError as exc:
        session.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    request.session["flash"] = "Bloqueo eliminado."
    target = f"/admin/horarios?barbero={staff_id}" if staff_id else "/admin/horarios"
    return RedirectResponse(target, status_code=303)


@router.post("/ajustes/huecos", response_class=HTMLResponse)
def ajustes_huecos(
    request: Request,
    slot_minutes: int = Form(...),
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    try:
        catalog_service.set_slot_minutes(session, slot_minutes)
        session.commit()
    except catalog_service.CatalogError as exc:
        session.rollback()
        return _render_horarios(request, session, error=str(exc), status=422)
    request.session["flash"] = "Granularidad de huecos actualizada."
    return RedirectResponse("/admin/horarios", status_code=303)


# --- Métricas ----------------------------------------------------------------


@router.get("/metricas", response_class=HTMLResponse)
def metricas(
    request: Request,
    session: Session = Depends(get_session),
    _: None = Depends(auth.require_admin),
):
    data = booking_metrics.get_metrics(session)
    return _render(request, "admin/metricas.html", **data)
