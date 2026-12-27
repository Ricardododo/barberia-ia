"""Configuración de pruebas.

Las pruebas usan una base de datos PostgreSQL real (`barberia_test`) porque
la restricción de exclusión sin dobles reservas es una feature de PostgreSQL.
pytest crea la si no existe, aplica las migraciones desde cero y vacía las
tablas entre pruebas.
"""

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.db import Base

# Aunque exista un .env local con claves reales, las pruebas nunca envían
# emails ni arrancan el planificador de recordatorios.
os.environ.setdefault("RESEND_API_KEY", "")
os.environ.setdefault("REMINDER_SCHEDULER_ENABLED", "false")
os.environ.setdefault("WHATSAPP_REMINDER_TEMPLATE", "")

ROOT = Path(__file__).resolve().parents[1]


def _admin_url(url: str) -> str:
    base, _, _ = url.rpartition("/")
    return base + "/postgres"


@pytest.fixture(scope="session")
def engine():
    settings = get_settings()
    test_url = settings.test_database_url
    test_db = test_url.rpartition("/")[2]

    # Crear la BD de pruebas si no existe (CREATE DATABASE no admite transacción).
    admin = create_engine(_admin_url(test_url))
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": test_db}
        ).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{test_db}"'))
    admin.dispose()

    engine = create_engine(test_url)
    # Esquema limpio + migraciones desde cero.
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    command.upgrade(cfg, "head")

    yield engine
    engine.dispose()


@pytest.fixture()
def session(engine):
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    with maker() as db_session:
        yield db_session
