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

    # WhatsApp Cloud API (fase 5): credenciales solo en .env, nunca en el repo.
    # Sin app secret no se acepta ningún webhook (fail closed); el verify
    # token es el que escribimos en el panel de Meta para el handshake.
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_api_version: str = "v27.0"
    whatsapp_timeout: float = 10.0
    # Deduplicación de mensajes entrantes (Meta reintenta hasta 7 días).
    whatsapp_dedupe_ttl: int = 86400  # 24 horas
    whatsapp_dedupe_max: int = 5000

    # Vapi (fases 6 y 7): voz desde el navegador y teléfono. La clave pública
    # y el id del asistente web van en el HTML; el secreto del webhook es
    # obligatorio para aceptar eventos (fail closed). Todo se configura por
    # .env, nunca en git.
    vapi_public_key: str = ""
    vapi_assistant_id: str = ""
    vapi_webhook_secret: str = ""
    # Límite de uso de la voz: duración máxima de llamada y peticiones.
    # Configura también maxDurationSeconds en el asistente de Vapi.
    vapi_max_call_seconds: int = 300  # 5 minutos
    vapi_rate_limit: int = 60
    vapi_rate_window: int = 600  # segundos (10 minutos)

    # Emails transaccionales con Resend (fase 8): la clave NUNCA va al repo.
    # Sin RESEND_API_KEY (o sin EMAIL_FROM) los emails se omiten sin romper.
    resend_api_key: str = ""
    email_from: str = "Barbería Norte <reservas@example.com>"
    email_timeout: float = 10.0

    # Recordatorios (fase 8): ventana antes de la cita y planificador.
    reminder_hours_before: int = 24
    reminder_scheduler_enabled: bool = False
    reminder_interval_minutes: int = 15

    # Plantilla aprobada de WhatsApp para recordatorios fuera de la ventana
    # de 24 h. Si está vacía, el recordatorio solo se intenta por email.
    whatsapp_reminder_template: str = ""
    whatsapp_reminder_lang: str = "es"


@lru_cache
def get_settings() -> Settings:
    return Settings()
