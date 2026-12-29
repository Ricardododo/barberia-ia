"""Plantillas Jinja2 compartidas y helpers de presentación.

Centraliza la configuración de Jinja para que la web pública y el panel admin
compartan filtros, rutas de imágenes y el enlace de WhatsApp.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path
from urllib.parse import quote

from fastapi.templating import Jinja2Templates

from app.core.config import get_settings
from app.core.time import to_local

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["to_local"] = to_local

# Retratos de demostración para los barberos ficticios del seed.
# Cualquier barbero nuevo sin foto usa sus iniciales como fallback.
_STAFF_PHOTOS = {
    "mateo ruiz": "/static/images/barbero-mateo.webp",
    "ivan gomez": "/static/images/barbero-ivan.webp",
    "ruben soto": "/static/images/barbero-ruben.webp",
}


def _plain(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    return (
        "".join(ch for ch in normalized if not unicodedata.combining(ch))
        .strip()
        .lower()
    )


def staff_photo(name: str) -> str | None:
    """Ruta local del retrato de demo, o None si no hay foto asignada."""
    return _STAFF_PHOTOS.get(_plain(name))


def staff_initials(name: str) -> str:
    """Iniciales para el avatar de reserva de un barbero sin retrato."""
    parts = [part for part in (name or "").split() if part]
    if not parts:
        return "BN"
    return "".join(part[0].upper() for part in parts[:2])


def whatsapp_url(message: str | None = None) -> str | None:
    """Enlace wa.me con mensaje precargado, o None si no hay número público."""
    raw = get_settings().whatsapp_public_phone or ""
    phone = "".join(ch for ch in raw if ch.isdigit())
    if not phone:
        return None
    text = message or "Hola, quiero reservar una cita en Barbería Norte."
    return f"https://wa.me/{phone}?text={quote(text)}"


templates.env.globals["staff_photo"] = staff_photo
templates.env.globals["staff_initials"] = staff_initials
templates.env.globals["whatsapp_url"] = whatsapp_url
