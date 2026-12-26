"""Pruebas del esquema: restricciones creadas por la primera migración."""

from sqlalchemy import text


def test_btree_gist_extension_is_installed(session):
    extension = session.execute(
        text("SELECT extname FROM pg_extension WHERE extname = 'btree_gist'")
    ).scalar()
    assert extension == "btree_gist"


def test_no_double_booking_constraint_exists(session):
    constraint = session.execute(
        text(
            "SELECT conname FROM pg_constraint "
            "WHERE conname = 'uq_appointments_no_overlap'"
        )
    ).scalar()
    assert constraint == "uq_appointments_no_overlap"


def test_checks_and_uniques_exist(session):
    names = set(
        session.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = 'appointments'::regclass"
            )
        ).scalars()
    )
    assert {
        "pk_appointments",
        "uq_appointments_booking_code",
        "ck_appointments_range",
        "ck_appointments_status",
        "ck_appointments_channel",
        "uq_appointments_no_overlap",
    } <= names


def test_tables_created_by_migration(session):
    tables = set(
        session.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' ORDER BY tablename"
            )
        ).scalars()
    )
    assert tables == {
        "alembic_version",
        "appointments",
        "customers",
        "services",
        "settings",
        "staff",
        "staff_services",
        "time_off",
        "working_hours",
    }
