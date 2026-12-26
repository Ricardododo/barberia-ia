"""Esquemas de validación de los formularios web.

El teléfono se normaliza aquí (regla 5: es la credencial para ver, cambiar
o cancelar una cita) y el hueco viaja como "staff_id|fecha_hora_utc".
"""

import re
from datetime import datetime

from pydantic import BaseModel, field_validator

PHONE_RE = re.compile(r"^\+\d{9,15}$")
SLOT_RE = re.compile(r"^(\d+)\|(.+)$")


def normalize_phone(raw: str) -> str:
    """Quita espacios y símbolos; acepta 9 cifras españolas sin prefijo."""
    cleaned = re.sub(r"[\s.\-()]", "", raw or "")
    if cleaned.isdigit() and len(cleaned) == 9:
        cleaned = "+34" + cleaned
    return cleaned


def parse_slot(value: str) -> tuple[int, datetime]:
    """Interpreta un valor de formulario "staff_id|iso_utc"."""
    match = SLOT_RE.match(value or "")
    if match is None:
        raise ValueError("Hueco no válido")
    starts_at = datetime.fromisoformat(match.group(2))
    if starts_at.tzinfo is None:
        raise ValueError("Hueco sin zona horaria")
    return int(match.group(1)), starts_at


class BookingIn(BaseModel):
    """Datos del formulario de reserva (el hueco ya lleva el barbero)."""

    service_id: int
    slot: str
    name: str
    phone: str
    email: str | None = None

    @field_validator("name")
    @classmethod
    def name_not_empty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Falta el nombre")
        return value

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        phone = normalize_phone(value)
        if not PHONE_RE.match(phone):
            raise ValueError("Teléfono no válido")
        return phone

    @field_validator("email")
    @classmethod
    def empty_email_is_none(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None

    @field_validator("slot")
    @classmethod
    def valid_slot(cls, value: str) -> str:
        parse_slot(value)
        return value

    @property
    def slot_parts(self) -> tuple[int, datetime]:
        return parse_slot(self.slot)


class PhoneIn(BaseModel):
    """Teléfono de verificación para gestionar una cita."""

    phone: str

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        phone = normalize_phone(value)
        if not PHONE_RE.match(phone):
            raise ValueError("Teléfono no válido")
        return phone
