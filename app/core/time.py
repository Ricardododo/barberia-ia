"""Utilidades de fecha y hora.

Se guarda siempre en UTC (`timestamptz`) y se trabaja en la zona horaria
del negocio (`Europe/Madrid` por defecto).

Conversión de horas de salto (DST):
- Salto de primavera (hora inexistente): se usa la offset anterior al salto.
- Salto de otoño (hora ambigua): se usa la primera ocurrencia (fold=0).
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.core.config import get_settings


def business_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone_name)


def to_utc(local_dt: datetime) -> datetime:
    """Convierte una fecha-hora local (naive) a UTC aware."""
    if local_dt.tzinfo is not None:
        return local_dt.astimezone(UTC)
    return local_dt.replace(tzinfo=business_tz()).astimezone(UTC)


def to_local(utc_dt: datetime) -> datetime:
    """Convierte UTC a fecha-hora local naive (para mostrar en pantalla)."""
    return utc_dt.astimezone(business_tz()).replace(tzinfo=None)
