# Barbería Norte — Sistema de reservas con asistente de IA

**Sistema de reservas automatizado con asistente de IA por chat y voz.**

Barbería ficticia donde el cliente reserva, cambia o cancela citas por
formulario web, chat con IA, WhatsApp, voz desde el navegador o llamada
telefónica atendida por IA. Todas las entradas usan la misma agenda y la
misma lógica de negocio (`app/booking/service.py`).

## Demo

![Recorrido de la demo: inicio, reserva con huecos reales, agenda por barbero, horarios, barberos y métricas](docs/demo.gif)

Capturas reales de la app con los datos de ejemplo (inicio, reserva con huecos
reales, agenda por barbero, horarios y bloqueos, barberos y métricas).

## Stack

- **FastAPI + Pydantic** — API
- **SQLAlchemy 2 + Alembic** — ORM y migraciones
- **PostgreSQL 18** (Docker en local) — base de datos
- **Jinja2 + HTMX + Tailwind** — plantillas (fase 2)
- **SDK de Anthropic** (tool use) — chat (fase 4)
- **WhatsApp Cloud API** — webhook firmado y respuestas (fase 5)
- **Vapi** — voz desde el navegador (fase 6) y teléfono (fase 7)
- **pytest + Ruff** — pruebas y lint
- **APScheduler** — recordatorios de citas (fase 8)
- **Resend** — emails transaccionales (fase 8)
- **Docker** — `Dockerfile` de la app y `docker-compose.yml` con PostgreSQL (fase 8)

## Arquitectura

Todas las entradas (web, chat, voz, WhatsApp, teléfono y admin) usan la misma
lógica de negocio (`app/booking/service.py`) y la misma agenda; ninguna
inventa datos ni escribe citas por su cuenta.

```mermaid
flowchart LR
    WEB[Formulario web] --> ROUTER[booking/router]
    CHAT[Chat con IA] --> AGENT[ai/agent]
    VOICE[Voz / teléfono Vapi] --> VHOOK[voice/webhook]
    WA[WhatsApp Meta] --> WHOOK[whatsapp/router]
    ADMIN[Panel del Dueño] --> AROUTER[admin/router]

    ROUTER --> SERVICE[booking/service]
    AGENT --> TOOLS[ai/tools]
    VHOOK --> TOOLS
    WHOOK --> AGENT
    AROUTER --> SERVICE
    AROUTER --> CATALOG[catalog/service]
    TOOLS --> SERVICE

    SERVICE --> REPO[booking/repository] --> DB[(PostgreSQL 18)]
    CATALOG --> DB
    SERVICE --> AUTO[automation: emails Resend y recordatorios]
    AROUTER --> METRICS[booking/metrics] --> DB
    SCHED[APScheduler] --> AUTO
```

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

La API responde en <http://127.0.0.1:8000/health>, la web de reservas en
<http://127.0.0.1:8000/> y el panel del Dueño en
<http://127.0.0.1:8000/admin/login>.

También se puede levantar todo con Docker (la imagen migra al arrancar):

```bash
cp .env.example .env          # rellena ADMIN_PASSWORD y lo que quieras activar
docker compose up --build -d
docker compose exec app python -m app.seed
```

Guía completa de despliegue (Docker local, Supabase opcional y hosting
genérico): [`docs/DEPLOY.md`](docs/DEPLOY.md).

### Usuarios y datos de prueba

Los datos de ejemplo son ficticios y los crea `python -m app.seed` (es
idempotente):

| Rol | Acceso |
|---|---|
| Dueño (panel `/admin`) | Usuario `dueno` y la contraseña `ADMIN_PASSWORD` de tu `.env` (sin contraseña configurada nadie entra) |
| Cliente con email | Lucía Fernández · `+34600111222` · `lucia@example.com` |
| Cliente sin email | Carlos Mendoza · `+34600333444` |
| Cliente con email | Marta López · `+34600555666` · `marta@example.com` |
| Barberos | Mateo Ruiz, Iván Gómez y Rubén Soto |

Servicios: Corte de pelo (30 min, 18 €), Corte + barba (45 min, 26 €), Barba
(20 min, 12 €), Afeitado clásico (30 min, 20 €) y Corte infantil (20 min,
13 €).

Citas de ejemplo: `SEED01`–`SEED07`, con huecos libres, un cobro en cada
canal (`web`, `chat`, `whatsapp`, `voice` y `phone`) y todos los estados
(`booked`, `cancelled`, `completed`, `no_show`). Para cambiar o cancelar una
cita desde `/cita` usa el código y el teléfono de su cliente; por ejemplo
`SEED01` con `+34600111222`.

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

### Rutas del panel admin (fases 3 y 8, requieren login)

| Ruta | Qué hace |
|---|---|
| `GET/POST /admin/login` | Usuario y contraseña (cookie de sesión firmada, 8 h) |
| `POST /admin/logout` | Cierra la sesión |
| `GET /admin/agenda?fecha=&barbero=` | Agenda de día por barbero: citas, bloqueos y horas libres |
| `POST /admin/citas/<código>/estado` | Marca la cita como reservada, completada o no presentada |
| `GET/POST /admin/servicios` | Lista y crea servicios (nombre, duración, precio) |
| `POST /admin/servicios/<id>` | Editar servicio |
| `POST /admin/servicios/<id>/toggle` | Activar / desactivar |
| `GET/POST /admin/barberos` | Lista y crea barberos |
| `POST /admin/barberos/<id>` | Renombrar barbero |
| `POST /admin/barberos/<id>/toggle` | Activar / desactivar (los inactivos no salen en la web) |
| `POST /admin/barberos/<id>/servicios` | Servicios que realiza cada barbero |
| `GET /admin/horarios?barbero=` | Horario semanal, bloqueos/vacaciones y granularidad |
| `POST /admin/horarios` | Añadir tramo semanal (sin solapes) |
| `POST /admin/horarios/<id>/eliminar` | Eliminar tramo |
| `POST /admin/bloqueos` | Añadir bloqueo o vacaciones (fechas en hora local) |
| `POST /admin/bloqueos/<id>/eliminar` | Eliminar bloqueo |
| `POST /admin/ajustes/huecos` | Ajustar la granularidad de huecos (5–240 min) |
| `GET /admin/metricas` | Métricas reales: estados, canales, ingresos, ocupación y ranking |

Las citas completadas cuentan como ingresos realizados y las reservadas como
pendientes; la ocupación de los próximos 7 días se calcula con el horario
semanal de los barberos activos menos sus bloqueos. Las métricas solo leen la
agenda, no la modifican.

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

### Emails y recordatorios (fase 8)

- **Emails transaccionales con Resend:** al crear, cambiar o cancelar una
  cita (por web, chat, WhatsApp, voz o teléfono) se envía un email al cliente
  si tiene email y `RESEND_API_KEY` está configurada. Es *best-effort*: un
  fallo o la falta de clave nunca rompen la reserva.
- **Recordatorios idempotentes:** APScheduler ejecuta la pasada cada
  `REMINDER_INTERVAL_MINUTES` dentro de la app si
  `REMINDER_SCHEDULER_ENABLED=true` (desactivado por defecto en tests). También
  se puede lanzar manualmente o desde cron:
  `python -m app.automation.reminders`.
- La pasada busca citas en estado `booked` sin `reminder_sent_at` que empiezan
  en las próximas `REMINDER_HOURS_BEFORE` horas (24 por defecto), intenta email
  y/o WhatsApp y marca `reminder_sent_at` para no repetir avisos. Si ningún
  canal acepta el envío, la cita queda pendiente para la siguiente pasada.
- **WhatsApp fuera de la ventana de 24 h:** como Meta solo permite plantillas
  aprobadas, el recordatorio usa `WHATSAPP_REMINDER_TEMPLATE` (idioma
  `WHATSAPP_REMINDER_LANG`, `es` por defecto). Si la variable está vacía, solo
  se intenta por email. Guía para crear y aprobar la plantilla con los 5
  parámetros: [`docs/WHATSAPP_REMINDER_TEMPLATE.md`](docs/WHATSAPP_REMINDER_TEMPLATE.md).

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
| `RESEND_API_KEY` | Clave de Resend para emails (opcional; sin ella se omiten) |
| `EMAIL_FROM` | Remitente verificado en Resend |
| `EMAIL_TIMEOUT` | Timeout de la petición a Resend en segundos (10) |
| `REMINDER_HOURS_BEFORE` | Ventana de recordatorio antes de la cita en horas (24) |
| `REMINDER_SCHEDULER_ENABLED` | Arranca APScheduler dentro de la app (`true` en `.env.example`, desactivado por defecto en código y tests) |
| `REMINDER_INTERVAL_MINUTES` | Cada cuántos minutos pasa el planificador (15) |
| `WHATSAPP_REMINDER_TEMPLATE` | Nombre de la plantilla aprobada de Meta para recordatorios (vacío = solo email) |
| `WHATSAPP_REMINDER_LANG` | Idioma de la plantilla (`es`) |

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
                     # esquemas, métricas y router web
  catalog/           # servicios, barberos, horarios, bloqueos y su servicio
  admin/             # panel del Dueño: auth (sesión firmada) y router
  ai/                # chat con IA: agente (tool use), herramientas, prompts, router
  voice/             # voz y teléfono con Vapi: config de asistentes, webhook y página
  whatsapp/          # webhook de WhatsApp: firma, dedupe, cliente Graph API, router
  automation/        # emails Resend, recordatorios idempotentes y planificador
  templates/         # plantillas Jinja2 (base, index, reservar, cita, chat, voz, admin…)
  static/            # CSS propio y JS de voz (Tailwind y htmx van por CDN en la demo)
  seed.py            # datos de ejemplo idempotentes
migrations/          # Alembic (esquema inicial, restricción de exclusión y recordatorios)
tests/               # disponibilidad, solapamiento, concurrencia, DST, seed,
                     # API, reserva web, panel admin, chat con IA, WhatsApp,
                     # voz, métricas y automatización
docs/                # guía de despliegue y plantilla de WhatsApp
Dockerfile           # imagen de la app (migra al arrancar y sirve uvicorn)
docker-compose.yml   # PostgreSQL 18 + app
.github/workflows/   # CI: Ruff y pytest contra PostgreSQL
```

## Despliegue

- **Local con Docker:** `docker compose up --build -d` levanta PostgreSQL 18 y
  la app (migraciones incluidas) en <http://127.0.0.1:8000>.
- **Producción:** guía paso a paso para un PostgreSQL gestionado (Supabase
  como ejemplo) y cualquier hosting genérico en
  [`docs/DEPLOY.md`](docs/DEPLOY.md).
- Claves y secretos solo en variables de entorno o en los paneles de Resend,
  Meta, Vapi y Twilio; nunca en el repositorio.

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
- [x] **8. Pulido:** gestión de barberos, horarios, bloqueos y granularidad
      por el Dueño, estados de cita, métricas reales, emails con Resend,
      recordatorios idempotentes (email y plantilla de WhatsApp con
      APScheduler), `Dockerfile` + compose con app, CI, guía de despliegue y
      seed ampliado.

## Reglas clave

1. **Sin dobles reservas:** restricción de exclusión en PostgreSQL
   (`btree_gist` + `tstzrange`) por barbero, solo para citas no canceladas,
   con test de concurrencia.
2. **La IA no inventa datos:** disponibilidad, precios y citas salen siempre
   de herramientas.
3. **Confirmación e identificación** antes de crear, cambiar o cancelar.
4. **Transparencia:** chat y llamada avisan de que es una IA.
5. Solo datos ficticios en la demo.
