"""Datos de ejemplo de la Barbería Norte.

Todos los datos son ficticios. El script es idempotente: se puede ejecutar
varias veces sin duplicar nada.

Uso: python -m app.seed
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.booking.models import Appointment, Customer, ShopSettings
from app.catalog.models import Service, Staff, TimeOff, WorkingHours, staff_services
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.time import business_tz, to_utc

SERVICES = [
    (
        "Corte de pelo",
        30,
        1800,
        "Corte a tijera y máquina, lavado y peinado final adaptado a tu estilo.",
    ),
    (
        "Corte + barba",
        45,
        2600,
        "Corte completo y perfilado de barba con toalla caliente y acabado a navaja.",
    ),
    (
        "Barba",
        20,
        1200,
        "Perfilado, recorte y arreglo de contornos para dejar la barba limpia.",
    ),
    (
        "Afeitado clásico",
        30,
        2000,
        "Afeitado a navaja con espuma caliente, toalla y bálsamo calmante.",
    ),
    (
        "Corte infantil",
        20,
        1300,
        "Corte cómodo y rápido para los más pequeños de la casa.",
    ),
]

STAFF = ["Mateo Ruiz", "Iván Gómez", "Rubén Soto"]

CUSTOMERS = [
    ("Lucía Fernández", "+34600111222", "lucia@example.com"),
    ("Carlos Mendoza", "+34600333444", None),
    ("Marta López", "+34600555666", "marta@example.com"),
]

# Nombres del seed de fases anteriores (sin tildes): se normalizan antes de
# buscar o crear para que una base de datos existente no acabe con duplicados.
LEGACY_RENAMES = {
    Service: [("Afeitado clasico", "Afeitado clásico")],
    Staff: [("Ivan Gomez", "Iván Gómez"), ("Ruben Soto", "Rubén Soto")],
    Customer: [("Lucia Fernandez", "Lucía Fernández"), ("Marta Lopez", "Marta López")],
}

# Lunes a viernes: 9:00-14:00 y 17:00-21:00; sabados: 9:00-15:00.
WEEKDAY_HOURS = [
    (day_of_week, start, end)
    for day_of_week in range(5)  # 0 = lunes ... 4 = viernes
    for start, end in ((time(9, 0), time(14, 0)), (time(17, 0), time(21, 0)))
]
SATURDAY_HOURS = [(5, time(9, 0), time(15, 0))]


def _get_or_create(session: Session, model, key: dict, defaults: dict | None = None):
    instance = session.execute(select(model).filter_by(**key)).scalar_one_or_none()
    if instance is None:
        instance = model(**key, **(defaults or {}))
        session.add(instance)
        session.flush()
    return instance


def _next_business_day(start: date) -> date:
    """Primer dia laborable (lunes-sabado) despues de `start`."""
    current = start + timedelta(days=1)
    while current.weekday() == 6:  # domingo cerrado
        current += timedelta(days=1)
    return current


def _rename_legacy_seed_rows(session: Session) -> None:
    """Pasa los nombres antiguos del seed a los actuales sin duplicar filas."""
    for model, pairs in LEGACY_RENAMES.items():
        for old, new in pairs:
            row = session.execute(
                select(model).where(model.name == old)
            ).scalar_one_or_none()
            if row is None:
                continue
            exists = session.execute(select(model.id).where(model.name == new)).first()
            if exists is not None:
                continue
            row.name = new
            session.flush()


def run(session: Session | None = None) -> None:
    owns_session = session is None
    if owns_session:
        session = SessionLocal()
    try:
        _rename_legacy_seed_rows(session)
        _get_or_create(
            session,
            ShopSettings,
            {"id": 1},
            {"slot_minutes": get_settings().slot_minutes},
        )

        services = {}
        for name, duration, price, description in SERVICES:
            service = _get_or_create(
                session,
                Service,
                {"name": name},
                {
                    "duration_minutes": duration,
                    "price_cents": price,
                    "description": description,
                },
            )
            # Bases anteriores a la fase 10: completa la descripción sin
            # pisar una que el Dueño ya haya editado.
            if service.description is None:
                service.description = description
                session.flush()
            services[name] = service

        staff = {}
        for name in STAFF:
            staff[name] = _get_or_create(session, Staff, {"name": name})

        # Todos los barberos ofrecen todos los servicios.
        session.execute(
            pg_insert(staff_services)
            .values(
                [
                    {"staff_id": person.id, "service_id": service.id}
                    for person in staff.values()
                    for service in services.values()
                ]
            )
            .on_conflict_do_nothing()
        )

        for person in staff.values():
            for day_of_week, start, end in WEEKDAY_HOURS + SATURDAY_HOURS:
                _get_or_create(
                    session,
                    WorkingHours,
                    {
                        "staff_id": person.id,
                        "day_of_week": day_of_week,
                        "start_time": start,
                    },
                    {"end_time": end},
                )

        customers = {}
        for name, phone, email in CUSTOMERS:
            customers[phone] = _get_or_create(
                session, Customer, {"phone": phone}, {"name": name, "email": email}
            )

        tz = business_tz()
        today_local = datetime.now(tz).date()
        first_day = _next_business_day(today_local)
        second_day = _next_business_day(first_day)

        def local_instant(day: date, hour: int, minute: int) -> datetime:
            return to_utc(datetime.combine(day, time(hour, minute)))

        # Citas de ejemplo: sin solapes por barbero. Incluye todos los estados
        # y canales para que la demo y las métricas del panel luzcan.
        appointments = [
            (
                "SEED01",
                STAFF[0],
                "Corte de pelo",
                CUSTOMERS[0][1],
                first_day,
                10,
                0,
                "booked",
                "web",
            ),
            (
                "SEED02",
                STAFF[1],
                "Corte + barba",
                CUSTOMERS[1][1],
                first_day,
                11,
                0,
                "booked",
                "chat",
            ),
            (
                "SEED03",
                STAFF[2],
                "Afeitado clásico",
                CUSTOMERS[2][1],
                first_day,
                12,
                30,
                "booked",
                "chat",
            ),
            (
                "SEED04",
                STAFF[0],
                "Barba",
                CUSTOMERS[0][1],
                second_day,
                18,
                0,
                "cancelled",
                "whatsapp",
            ),
            (
                "SEED05",
                STAFF[1],
                "Corte de pelo",
                CUSTOMERS[1][1],
                second_day,
                10,
                0,
                "completed",
                "web",
            ),
            (
                "SEED06",
                STAFF[2],
                "Barba",
                CUSTOMERS[2][1],
                second_day,
                11,
                30,
                "no_show",
                "web",
            ),
            (
                "SEED07",
                STAFF[0],
                "Corte de pelo",
                CUSTOMERS[0][1],
                second_day,
                17,
                0,
                "booked",
                "whatsapp",
            ),
        ]
        for (
            code,
            staff_name,
            service_name,
            phone,
            day,
            hour,
            minute,
            status,
            channel,
        ) in appointments:
            person = staff[staff_name]
            service = services[service_name]
            starts_at = local_instant(day, hour, minute)
            ends_at = starts_at + timedelta(minutes=service.duration_minutes)
            _get_or_create(
                session,
                Appointment,
                {"booking_code": code},
                {
                    "customer_id": customers[phone].id,
                    "staff_id": person.id,
                    "service_id": service.id,
                    "starts_at": starts_at,
                    "ends_at": ends_at,
                    "status": status,
                    "channel": channel,
                },
            )

        # Bloqueo de ejemplo: vacaciones del tercer barbero.
        off_day = _next_business_day(second_day)
        _get_or_create(
            session,
            TimeOff,
            {"staff_id": staff[STAFF[2]].id, "starts_at": local_instant(off_day, 9, 0)},
            {
                "ends_at": local_instant(off_day + timedelta(days=2), 17, 0),
                "reason": "Vacaciones",
            },
        )

        session.commit()
    finally:
        if owns_session:
            session.close()


def main() -> None:
    run()
    print("Datos de ejemplo cargados (idempotente).")


if __name__ == "__main__":
    main()
