"""Motor de base de datos, sesiones y base declarativa de SQLAlchemy."""

from sqlalchemy import MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import get_settings

# Convención de nombres para que las migraciones y los modelos coincidan.
# Los CHECK se nombran siempre de forma explícita (sin convención automática,
# que con %(constraint_name)s duplicaría el prefijo).
naming_convention = {
    "pk": "pk_%(table_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
}

engine = create_engine(get_settings().database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=naming_convention)


def get_session():
    """Dependencia para FastAPI: una sesión por petición."""
    with SessionLocal() as session:
        yield session
