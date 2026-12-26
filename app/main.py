"""API mínima de Barbería Norte (fase 1: solo el esqueleto)."""

from fastapi import FastAPI

app = FastAPI(title="Barbería Norte API", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
