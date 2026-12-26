"""Prueba de concurrencia: dos reservas simultáneas en el mismo hueco."""

import threading
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.booking.models import Appointment
from app.core.time import to_utc
from tests.helpers import add_appointment, create_service, create_staff

START_LOCAL = datetime(2027, 6, 3, 10, 0)  # jueves


def test_concurrent_booking_rejects_the_second(engine, session):
    service = create_service(session)
    person = create_staff(session)
    session.commit()

    barrier = threading.Barrier(2)
    results: list[tuple[str, str | None]] = []

    def attempt(code: str) -> None:
        local_session = sessionmaker(bind=engine, expire_on_commit=False)()
        try:
            barrier.wait(timeout=10)
            add_appointment(
                session=local_session,
                staff=person,
                service=service,
                starts_local=START_LOCAL,
                code=code,
            )
            local_session.commit()
            results.append(("booked", None))
        except IntegrityError as exc:
            local_session.rollback()
            results.append(("rejected", exc.orig.sqlstate))
        finally:
            local_session.close()

    first = threading.Thread(target=attempt, args=("CONC0001",))
    second = threading.Thread(target=attempt, args=("CONC0002",))
    first.start()
    second.start()
    first.join(timeout=30)
    second.join(timeout=30)

    outcomes = sorted(outcome for outcome, _ in results)
    assert outcomes == ["booked", "rejected"]
    rejected_states = [state for outcome, state in results if outcome == "rejected"]
    assert rejected_states == ["23P01"]  # exclusion_violation

    # Solo queda una cita en la base de datos.
    total = session.execute(
        select(func.count())
        .select_from(Appointment)
        .where(Appointment.starts_at == to_utc(START_LOCAL))
    ).scalar()
    assert total == 1
