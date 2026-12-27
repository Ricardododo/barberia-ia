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

    # Panel admin (fase 3): la contraseña NUNCA se guarda en el repo, va en
    # .env (gitignorado). Si está vacía, el panel no deja entrar a nadie.
    admin_user: str = "dueno"
    admin_password: str = ""
    # Secreto de la cookie de sesión; si está vacío se genera uno por proceso
    # (en producción se fija en .env para que las sesiones sobrevivan reinicios).
    session_secret: str = ""
    session_max_age: int = 8 * 3600  # 8 horas

    # Chat con IA (fase 4): la clave NUNCA va al repo, va en .env.
    # Sin clave el chat se muestra como "no disponible" y no rompe.
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"  # rápido y barato (0,10 $/MTok)
    anthropic_max_tokens: int = 1024
    anthropic_timeout: float = 20.0
    # Límite de uso del chat (regla 7): mensajes por ventana de tiempo.
    chat_rate_limit: int = 20
    chat_rate_window: int = 600  # segundos (10 minutos)
    # Historial en memoria: tope de mensajes y caducidad sin usar.
    chat_max_messages: int = 40
    chat_history_ttl: int = 3600  # segundos (1 hora)


@lru_cache
def get_settings() -> Settings:
    return Settings()
