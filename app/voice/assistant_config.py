"""Configuración reproducible del asistente de voz de Vapi (fase 6).

Genera el JSON del asistente que se crea en Vapi: primer mensaje con el
aviso de IA, prompt con las reglas, las 6 herramientas (las mismas del chat
y WhatsApp) y el Server URL del webhook con su credencial.

Uso sin crear nada (imprime el JSON para copiarlo en el panel de Vapi):

    python -m app.voice.assistant_config \\
        --server-url https://<host>/webhooks/vapi --credential-id cred_xxx

Uso creando el asistente con la API de Vapi (necesita `VAPI_API_KEY` en el
entorno; es una clave privada de configuración y no la usa la app):

    python -m app.voice.assistant_config ... --create
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import httpx

from app.ai import prompts, tools
from app.core.config import get_settings

VAPI_ASSISTANT_URL = "https://api.vapi.ai/assistant"

# Primer mensaje: transparencia obligatoria (regla 6) antes de nada.
FIRST_MESSAGE = (
    "Hola, soy la asistente virtual de Barbería Norte. Te aviso de que soy "
    "una IA, no una persona. ¿Quieres reservar, cambiar o cancelar una cita?"
)

# Modelo rápido y barato; se puede cambiar luego en el panel de Vapi.
VOICE_MODEL = "gpt-6-luna"


def build_tools() -> list[dict[str, Any]]:
    """Las 6 herramientas de `ai/tools.py` en formato function tool de Vapi."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["input_schema"],
            },
        }
        for tool in tools.TOOLS
    ]


def build_assistant_config(
    *,
    server_url: str,
    credential_id: str,
    max_call_seconds: int | None = None,
) -> dict[str, Any]:
    """Payload para crear el asistente en Vapi (panel o API)."""
    url = (server_url or "").strip()
    credential = (credential_id or "").strip()
    if not url.startswith("https://"):
        raise ValueError(
            "server_url debe ser la URL HTTPS pública del webhook "
            "(https://<host>/webhooks/vapi)"
        )
    if not credential:
        raise ValueError(
            "credential_id es obligatorio: el webhook rechaza peticiones sin "
            "la credencial Bearer (VAPI_WEBHOOK_SECRET)"
        )
    seconds = (
        get_settings().vapi_max_call_seconds
        if max_call_seconds is None
        else max_call_seconds
    )
    return {
        "name": "Barbería Norte · Voz web",
        "firstMessage": FIRST_MESSAGE,
        "firstMessageInterruptionsEnabled": True,
        "maxDurationSeconds": seconds,
        "model": {
            "provider": "openai",
            "model": VOICE_MODEL,
            "reasoningEffort": "none",
            "messages": [{"role": "system", "content": prompts.VOICE_SYSTEM_PROMPT}],
            "tools": build_tools(),
        },
        # Solo interesan los tool-calls; el resto de eventos se ignoran.
        "serverMessages": ["tool-calls"],
        "server": {"url": url, "credentialId": credential},
    }


def create_assistant(
    config: dict[str, Any], *, api_key: str, client: Any = None
) -> dict[str, Any]:
    """Crea el asistente con la API de Vapi y devuelve su respuesta."""
    if not api_key.strip():
        raise ValueError("Falta VAPI_API_KEY para crear el asistente con la API")
    http = client or httpx
    response = http.post(
        VAPI_ASSISTANT_URL,
        headers={"Authorization": f"Bearer {api_key.strip()}"},
        json=config,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Genera (o crea) el asistente de voz de Barbería Norte en Vapi."
    )
    parser.add_argument(
        "--server-url",
        required=True,
        help="URL pública HTTPS del webhook: https://<host>/webhooks/vapi",
    )
    parser.add_argument(
        "--credential-id",
        required=True,
        help="Id de la credencial Bearer de Vapi (Server Configuration)",
    )
    parser.add_argument(
        "--max-call-seconds",
        type=int,
        default=None,
        help="Duración máxima de llamada (por defecto VAPI_MAX_CALL_SECONDS)",
    )
    parser.add_argument(
        "--create",
        action="store_true",
        help="Crea el asistente con VAPI_API_KEY en lugar de solo imprimir el JSON",
    )
    args = parser.parse_args(argv)

    try:
        config = build_assistant_config(
            server_url=args.server_url,
            credential_id=args.credential_id,
            max_call_seconds=args.max_call_seconds,
        )
    except ValueError as exc:
        parser.error(str(exc))

    if not args.create:
        print(json.dumps(config, ensure_ascii=False, indent=2))
        return 0

    api_key = os.environ.get("VAPI_API_KEY", "")
    if not api_key.strip():
        parser.error("Falta la variable de entorno VAPI_API_KEY para --create")
    try:
        created = create_assistant(config, api_key=api_key)
    except httpx.HTTPStatusError as exc:
        print(
            f"Vapi respondió {exc.response.status_code}: {exc.response.text}",
            file=sys.stderr,
        )
        return 1
    except httpx.HTTPError as exc:
        print(f"No se pudo contactar con Vapi: {exc}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {"id": created.get("id"), "name": created.get("name")},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
