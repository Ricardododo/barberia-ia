# Barbería Norte — Sistema de reservas con asistente de IA

**Sistema de reservas automatizado con asistente de IA por chat y voz.**

Barbería ficticia donde el cliente reserva, cambia o cancela citas por
formulario web, chat con IA, WhatsApp, voz desde el navegador o llamada
telefónica atendida por IA. Todas las entradas usan la misma agenda y la
misma lógica de negocio (`app/booking/service.py`).

## Stack

- **FastAPI + Pydantic** — API
- **SQLAlchemy 2 + Alembic** — ORM y migraciones
- **PostgreSQL 18** (Docker en local) — base de datos
- **Jinja2 + HTMX + Tailwind** — plantillas (fase 2)
- **SDK de Anthropic** (tool use) — chat (fase 4)
- **WhatsApp Cloud API** — webhook firmado y respuestas (fase 5)
- **Vapi** — voz y teléfono (fases 6 y 7)
- **pytest + Ruff** — pruebas y lint

## Requisitos

- Python 3.14+
- Docker con `docker compose`

## Puesta en marcha

```bash
# 1. Base de datos
docker compose up -d db

# 2. Entorno e instalación
python -m venv .venv
.venv\Scripts\activate        # en Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"

# 3. Migraciones y datos de ejemplo
alembic upgrade head
python -m app.seed

# 4. Servidor
uvicorn app.main:app --reload
```

La API responde en <http://127.0.0.1:8000/health> y la web de reservas en
<http://127.0.0.1:8000/>.

### Rutas web (fase 2)

| Ruta | Qué hace |
|---|---|
| `GET /` | Servicios activos |
| `GET /reservar?service_id=N` | Formulario: barbero, día y huecos (htmx) |
| `GET /huecos?service_id&day[&staff_id]` | Parcial con las horas libres de un día |
| `POST /reservar` | Crea la cita → `/confirmacion/<código>` |
| `GET /confirmacion/<código>` | Resumen de la cita |
| `GET/POST /cita` | Acceso a la cita con código + teléfono (regla 5) |
| `POST /cita/<código>/cambiar` | Cambia de hueco tras verificar |
| `POST /cita/<código>/cancelar` | Cancela y libera el hueco |

### Rutas del panel admin (fase 3, requieren login)

| Ruta | Qué hace |
|---|---|
| `GET/POST /admin/login` | Usuario y contraseña (cookie de sesión firmada, 8 h) |
| `POST /admin/logout` | Cierra la sesión |
| `GET /admin/agenda?fecha=&barbero=` | Agenda de día por barbero: citas, bloqueos y horas libres |
| `GET/POST /admin/servicios` | Lista y crea servicios (nombre, duración, precio) |
| `POST /admin/servicios/<id>` | Editar servicio |
| `POST /admin/servicios/<id>/toggle` | Activar / desactivar |

### Rutas del chat con IA (fase 4)

| Ruta | Qué hace |
|---|---|
| `GET /chat` | Página del chat con el aviso de que es una IA |
| `POST /chat` | Envía un mensaje (htmx) → respuesta del asistente; 429 si se supera el límite |
| `POST /chat/reset` | Borra la conversación de la sesión |

La IA solo dispone de 6 herramientas (`list_services`, `check_availability`,
`create_booking`, `reschedule_booking`, `cancel_booking`, `handoff_to_human`)
que llaman a `booking/service.py`; no inventa datos y exige un "sí" explícito
antes de crear, cambiar o cancelar. Sin `ANTHROPIC_API_KEY` el chat se muestra
como no disponible.

### Rutas del webhook de WhatsApp (fase 5)

| Ruta | Qué hace |
|---|---|
| `GET /webhooks/whatsapp` | Handshake de Meta: devuelve `hub.challenge` si `hub.verify_token` coincide |
| `POST /webhooks/whatsapp` | Recibe eventos firmados con `X-Hub-Signature-256`, ignora duplicados y responde por la Graph API |

- Reutiliza el agente y las herramientas de la fase 4 con canal `whatsapp`
  (la cita se guarda con `channel="whatsapp"`); el contexto se guarda por
  número (`wa:<número>`).
- La firma HMAC-SHA256 del cuerpo crudo es obligatoria: sin `WHATSAPP_APP_SECRET`
  no se acepta ningún POST (fail closed). La respuesta 200 es inmediata y el
  mensaje se procesa después en segundo plano.
- Se deduplican los `wamid` en memoria (TTL 24 h) porque Meta reintenta hasta
  7 días; los avisos de estado (`statuses`) y objetos ajenos se ignoran sin
  responder. Solo se atienden mensajes de texto (los demás reciben un aviso
  amable) y hay límite de uso por número (`CHAT_RATE_LIMIT` / `CHAT_RATE_WINDOW`).
- Al responder a un mensaje entrante estamos dentro de la ventana de atención
  de 24 h, así que se puede usar texto libre. Fuera de esa ventana Meta solo
  admite plantillas aprobadas (afecta a los recordatorios de la fase 8).
- Para probarlo con Meta: exponer la app por HTTPS público (túnel de desarrollo),
  poner `https://<host>/webhooks/whatsapp` como Callback URL con el verify token
  y suscribirse al campo `messages`. En pruebas locales se usa `TestClient` con
  firmas calculadas, sin llamar a Meta ni a Anthropic.

## Pruebas y calidad

```bash
ruff check .
ruff format --check .
pytest
```

Las pruebas usan una base de datos PostgreSQL real (`barberia_test`), que
pytest crea y migra sola, porque la restricción "sin dobles reservas" es una
feature de PostgreSQL.

## Configuración

Copia `.env.example` a `.env` y ajusta si hace falta:

| Variable | Descripción |
|---|---|
| `DATABASE_URL` | Base de datos principal |
| `TEST_DATABASE_URL` | Base de datos de pruebas |
| `TIMEZONE_NAME` | Zona horaria del negocio (por defecto `Europe/Madrid`) |
| `SLOT_MINUTES` | Granularidad inicial de huecos (luego la ajusta el Dueño) |
| `ADMIN_USER` / `ADMIN_PASSWORD` | Acceso al panel `/admin` (si la contraseña está vacía, no deja entrar) |
| `SESSION_SECRET` | Secreto de la cookie de sesión del panel (8 h) |
| `ANTHROPIC_API_KEY` | Clave del SDK de Anthropic (nunca en el repo; sin ella el chat no está disponible) |
| `ANTHROPIC_MODEL` | Modelo del chat (por defecto `claude-haiku-5-5`, rápido y barato) |
| `CHAT_RATE_LIMIT` / `CHAT_RATE_WINDOW` | Límite de uso del chat: mensajes por ventana de segundos (20 cada 10 min) |
| `WHATSAPP_VERIFY_TOKEN` | Verify token del webhook (el mismo que se escribe en el panel de Meta) |
| `WHATSAPP_APP_SECRET` | App secret de Meta para validar la firma `X-Hub-Signature-256` (obligatorio para aceptar webhooks) |
| `WHATSAPP_ACCESS_TOKEN` | Token de acceso de la WhatsApp Cloud API (nunca en el repo) |
| `WHATSAPP_PHONE_NUMBER_ID` | Id del número de WhatsApp Business desde el que se responde |
| `WHATSAPP_API_VERSION` | Versión de la Graph API (por defecto `v27.0`) |

Se guarda siempre en **UTC** y se muestra en `Europe/Madrid`; el cálculo de
huecos comprueba los cambios de hora (salto de primavera y de otoño).

## Estructura

```
app/
  main.py            # arranque: API + web
  core/              # configuración, base de datos, utilidades de hora
  booking/           # modelos, disponibilidad, repositorio, servicio,
                     # esquemas y router web
  catalog/           # servicios, barberos, horarios, bloqueos y su servicio
  admin/             # panel del Dueño: auth (sesión firmada) y router
  ai/                # chat con IA: agente (tool use), herramientas, prompts, router
  whatsapp/          # webhook de WhatsApp: firma, dedupe, cliente Graph API, router
  templates/         # plantillas Jinja2 (base, index, reservar, cita, chat, admin…)
  static/            # CSS propio (Tailwind y htmx van por CDN en la demo)
  seed.py            # datos de ejemplo idempotentes
migrations/          # Alembic (primera migración + restricción de exclusión)
tests/               # disponibilidad, solapamiento, concurrencia, DST, seed,
                     # API, reserva web, panel admin, chat con IA y WhatsApp
docker-compose.yml
```

## Fases

- [x] **1. Base:** esqueleto, docker-compose, modelos, primera migración,
      datos de ejemplo y cálculo de huecos.
- [x] **2. Reserva web:** reservar, cambiar y cancelar con Jinja2, HTMX y
      Tailwind, con verificación por teléfono.
- [x] **3. Panel admin:** login con sesión firmada, agenda por barbero y
      gestión de servicios.
- [x] **4. Chat con IA:** agente con tool use sobre `booking/service` y las
      reglas de confirmación, identidad, transparencia y límite de uso.
- [x] **5. WhatsApp:** webhook con firma de Meta, deduplicación por `wamid` y
      contexto por número; reserva y cancelación con las mismas herramientas.
- [ ] 6. Voz en navegador
- [ ] 7. Teléfono
- [ ] 8. Pulido (recordatorios, métricas, despliegue)

## Reglas clave

1. **Sin dobles reservas:** restricción de exclusión en PostgreSQL
   (`btree_gist` + `tstzrange`) por barbero, solo para citas no canceladas,
   con test de concurrencia.
2. **La IA no inventa datos:** disponibilidad, precios y citas salen siempre
   de herramientas.
3. **Confirmación e identificación** antes de crear, cambiar o cancelar.
4. **Transparencia:** chat y llamada avisan de que es una IA.
5. Solo datos ficticios en la demo.
