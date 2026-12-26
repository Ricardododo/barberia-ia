"""Autenticación del panel admin (regla 7: proteger el panel).

La contraseña vive en `.env` (gitignorado) y NUNCA en el repo. La sesión es
una cookie firmada por `SessionMiddleware` de Starlette (itsdangerous).
"""

import secrets
from urllib.parse import urlencode

from fastapi import HTTPException, Request

from app.core.config import get_settings

SESSION_KEY = "admin"


def verify_credentials(username: str, password: str) -> bool:
    """Compara con comparación segura; sin contraseña configurada, nadie entra."""
    settings = get_settings()
    if not settings.admin_password:
        return False
    user_ok = secrets.compare_digest(
        (username or "").strip().encode(), settings.admin_user.encode()
    )
    pass_ok = secrets.compare_digest(
        (password or "").encode(), settings.admin_password.encode()
    )
    return user_ok and pass_ok


def try_login(request: Request, username: str, password: str) -> bool:
    """Si las credenciales son válidas, abre la sesión y devuelve True."""
    if not verify_credentials(username, password):
        return False
    request.session[SESSION_KEY] = username.strip()
    return True


def logout(request: Request) -> None:
    request.session.pop(SESSION_KEY, None)


def is_logged_in(request: Request) -> bool:
    return bool(request.session.get(SESSION_KEY))


def safe_next(next_url: str | None, default: str = "/admin/agenda") -> str:
    """Solo rutas locales (evita abrir la puerta a redirecciones externas)."""
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return default


def require_admin(request: Request) -> None:
    """Dependencia de todas las rutas /admin/*: sin sesión → login."""
    if is_logged_in(request):
        return
    target = request.url.path
    if request.url.query:
        target += "?" + request.url.query
    raise HTTPException(
        status_code=303,
        headers={"Location": "/admin/login?" + urlencode({"next": target})},
    )
