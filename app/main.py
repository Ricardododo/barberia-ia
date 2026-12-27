"""API y web de Barbería Norte (web, admin, chat con IA, WhatsApp y voz)."""

import secrets
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.admin.router import router as admin_router
from app.ai.router import router as ai_router
from app.booking.router import router as booking_router
from app.core.config import get_settings
from app.voice.router import router as voice_router
from app.whatsapp.router import router as whatsapp_router

settings = get_settings()

app = FastAPI(title="Barbería Norte API", version="0.7.0")

# Cookie de sesión firmada para el panel admin (8 h por defecto).
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret or secrets.token_hex(32),
    max_age=settings.session_max_age,
    same_site="lax",
)

app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
    name="static",
)
app.include_router(booking_router)
app.include_router(admin_router)
app.include_router(ai_router)
app.include_router(whatsapp_router)
app.include_router(voice_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
