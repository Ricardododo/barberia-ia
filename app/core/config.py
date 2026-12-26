"""Configuración de la aplicación desde variables de entorno (.env)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql+psycopg://barberia:barberia@localhost:5433/barberia"
    test_database_url: str = (
        "postgresql+psycopg://barberia:barberia@localhost:5433/barberia_test"
    )
    timezone_name: str = "Europe/Madrid"
    # Valor inicial de la granularidad; en la BD lo ajusta el Dueño (tabla settings).
    slot_minutes: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
