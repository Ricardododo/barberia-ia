"""API y web de Barbería Norte (fase 2: reserva web)."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.booking.router import router as booking_router

app = FastAPI(title="Barbería Norte API", version="0.2.0")

app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
    name="static",
)
app.include_router(booking_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
