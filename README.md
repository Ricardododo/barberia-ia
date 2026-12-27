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
- **Vapi** — voz desde el navegador (fase 6) y teléfono (fase 7)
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

### Rutas y configuración de voz con Vapi (fases 6 y 7)

| Ruta | Qué hace |
|---|---|
| `GET /voz` | Página con aviso de IA y botón Llamar/Colgar (SDK web de Vapi) |
| `POST /webhooks/vapi` | Webhook de Vapi: valida el secreto, ejecuta `tool-calls` y responde `results` |

- La página solo recibe la clave **pública** de Vapi y el id del asistente; el
  SDK `@vapi-ai/web` se carga al pulsar «Llamar». Si faltan `VAPI_PUBLIC_KEY`,
  `VAPI_ASSISTANT_ID` o `VAPI_WEBHOOK_SECRET`, `/voz` se muestra desactivada.
- `POST /webhooks/vapi` exige el secreto compartido en `X-Vapi-Secret` o
  `Authorization: Bearer` (fail closed: sin `VAPI_WEBHOOK_SECRET` no acepta
  nada). En `tool-calls` ejecuta `ai/tools.dispatch` con las mismas 6
  herramientas y responde HTTP 200 con
  `{"results": [{"toolCallId", "result" | "error"}]}`; el resto de eventos se
  ignoran con 200.
- La confirmación ("sí") se comprueba en el servidor contra el último mensaje
  del cliente que Vapi envía en `artifact.messages`; la identidad (código +
  teléfono) la verifica `booking/service`.
- En llamadas desde el navegador (`webCall`) la cita se guarda con
  `channel="voice"`; en llamadas entrantes de teléfono (`inboundPhoneCall`),
  con `channel="phone"`. El mismo webhook atiende ambos canales.
- Límites: duración máxima por llamada (`VAPI_MAX_CALL_SECONDS`, y
  `maxDurationSeconds` en el asistente) y peticiones por llamada
  (`VAPI_RATE_LIMIT` / `VAPI_RATE_WINDOW`).

Para probar la voz web con Vapi (necesita HTTPS público):
1. Crea una credencial de servidor en Vapi: Dashboard → Integrations → Server
   Configuration → Add Custom Credential → Bearer Token (con prefijo Bearer)
   cuyo token sea el valor de `VAPI_WEBHOOK_SECRET`. Copia su id (`cred_...`).
2. Expón la app con un túnel HTTPS (`ngrok http 8000` u otro). La Server URL
   será `https://<host>/webhooks/vapi`.
3. Crea el asistente de voz web con el JSON reproducible (primer mensaje con
   aviso de IA, prompt de voz, las 6 herramientas y la Server URL):
   ```bash
   # imprime el JSON para copiarlo en el panel de Vapi
   python -m app.voice.assistant_config --server-url https://<host>/webhooks/vapi --credential-id cred_xxx
   # o lo crea directamente (VAPI_API_KEY solo en tu entorno, nunca en git)
   VAPI_API_KEY=... python -m app.voice.assistant_config --server-url https://<host>/webhooks/vapi --credential-id cred_xxx --create
   ```
   El asistente usa `openai` / `gpt-6-luna` y la voz por defecto de Vapi; se
   puede cambiar luego en el panel.
4. Rellena en `.env` `VAPI_PUBLIC_KEY` (Dashboard → API Keys, la clave pública),
   `VAPI_ASSISTANT_ID` (el id devuelto) y `VAPI_WEBHOOK_SECRET`. Reinicia
   `uvicorn`.
5. Abre `http://127.0.0.1:8000/voz`, pulsa «Llamar», permite el micrófono y
   completa una reserva hablada; la cita queda con canal `voice`.

Llamadas telefónicas entrantes (fase 7, solo entrantes):
- El número de Twilio se importa en Vapi; las credenciales de Twilio se
  introducen en el panel de Vapi y **nunca** se guardan en el repo. La IA
  saluda avisando de que es una IA, consulta servicios y huecos reales, pide
  nombre, confirma con un "sí" y crea la cita con canal `phone`.
- El número del llamante se lee de `customer.number` (o
  `call.customer.number`) y se normaliza. Solo se usa para reconocer al
  cliente y como teléfono de contacto de una reserva **nueva** si el asistente
  no pasa otro; si viene oculto, vacío o no es un teléfono válido, se pide el
  teléfono. Para cambiar o cancelar **nunca** basta el número del llamante:
  siguen siendo obligatorios el código de reserva y el teléfono, y la
  confirmación explícita.
- Si el hueco se ocupa durante la llamada, la herramienta responde que ya no
  está disponible y el prompt pide consultar `check_availability` otra vez y
  ofrecer alternativas reales. Si no entiende, hay un fallo o piden una
  persona, usa `handoff_to_human` para dejar recado (no inventa una
  transferencia en directo). La duración y las peticiones por llamada están
  limitadas igual que en la voz web.

Para probar una llamada real con Twilio y Vapi:
1. En Twilio Console → Account Info, copia el **Account SID** y el **Auth
   Token**.
2. En Vapi Dashboard → Phone Numbers → Create Phone Number → Import Twilio,
   introduce el número en formato E.164 (`+34...`) y las credenciales de
   Twilio. Copia el id del número.
3. Con la misma credencial Bearer del webhook y el túnel HTTPS, genera el
   asistente de teléfono (saludo con aviso de IA, prompt con
   `{{customer.number}}`, las 6 herramientas y la Server URL):
   ```bash
   python -m app.voice.assistant_config --server-url https://<host>/webhooks/vapi --credential-id cred_xxx --channel phone
   # o créalo con la API (VAPI_API_KEY solo en tu entorno)
   VAPI_API_KEY=... python -m app.voice.assistant_config --server-url https://<host>/webhooks/vapi --credential-id cred_xxx --channel phone --create
   ```
4. En Vapi Dashboard → Phone Numbers, asigna al número importado el asistente
   de teléfono creado. El `VAPI_ASSISTANT_ID` de `.env` sigue siendo el del
   asistente de voz web; el de teléfono se asigna al número en Vapi.
5. Llama al número desde otro teléfono y completa una reserva hablada: la
   cita queda con canal `phone`. Prueba también una llamada con número oculto
   (debe pedir el teléfono) y un cambio o cancelación (debe pedir código y
   teléfono).

En pruebas locales no se llama a Vapi ni a Twilio: `tests/test_voice.py` envía
eventos `tool-calls` simulados con el secreto de prueba y comprueba reserva,
confirmación, identidad, límites, errores, página, llamadas entrantes con
canal `phone`, caller ID oculto, alternativas si el hueco se ocupa y la
configuración de ambos asistentes (web y teléfono).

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
| `VAPI_PUBLIC_KEY` | Clave pública de Vapi para el navegador (no es secreta; restringe orígenes y asistentes en Vapi) |
| `VAPI_ASSISTANT_ID` | Id del asistente de voz web creado en Vapi (el de teléfono se asigna al número en Vapi) |
| `VAPI_WEBHOOK_SECRET` | Secreto del webhook de Vapi (mismo token de la credencial Bearer de Vapi; obligatorio) |
| `VAPI_MAX_CALL_SECONDS` | Duración máxima de cada llamada de voz en segundos (300; igual que `maxDurationSeconds` en Vapi) |
| `VAPI_RATE_LIMIT` / `VAPI_RATE_WINDOW` | Límite de peticiones de herramientas por llamada y ventana (60 cada 600 s) |

`VAPI_API_KEY` solo se usa al crear el asistente con
`python -m app.voice.assistant_config --create`; no hace falta para ejecutar la
app y nunca se sube al repo.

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
  voice/             # voz y teléfono con Vapi: config de asistentes, webhook y página
  whatsapp/          # webhook de WhatsApp: firma, dedupe, cliente Graph API, router
  templates/         # plantillas Jinja2 (base, index, reservar, cita, chat, voz, admin…)
  static/            # CSS propio y JS de voz (Tailwind y htmx van por CDN en la demo)
  seed.py            # datos de ejemplo idempotentes
migrations/          # Alembic (primera migración + restricción de exclusión)
tests/               # disponibilidad, solapamiento, concurrencia, DST, seed,
                     # API, reserva web, panel admin, chat con IA, WhatsApp y voz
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
- [x] **6. Voz en navegador:** webhook de Vapi con secreto, herramienta con
      canal `voice`, confirmación desde la transcripción, límites y página
      con el SDK web para completar una reserva hablada.
- [x] **7. Teléfono:** número de Twilio importado en Vapi, canal `phone`,
      caller ID solo para reservas nuevas, alternativas si el hueco se ocupa,
      recado con `handoff_to_human` y límite de duración por llamada.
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
