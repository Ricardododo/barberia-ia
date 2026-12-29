# Barbería Norte — Sistema de reservas con asistente de IA

**Sistema de reservas automatizado con asistente de IA por chat y WhatsApp.**

Barbería ficticia donde el cliente reserva, cambia o cancela citas por
formulario web, chat con IA o WhatsApp. Todas las entradas usan la misma agenda
y la misma lógica de negocio (`app/booking/service.py`).

El stack está pensado para probar la demo completa **sin claves de pago**:
Ollama local para el chat, WhatsApp Cloud API en entorno de prueba de Meta con
un túnel Cloudflare y Resend en plan gratuito. Anthropic queda como opción
futura desactivada.

## Demo

![Recorrido de la demo: inicio, reserva con huecos reales, agenda por barbero, horarios, barberos y métricas](docs/demo.gif)

Capturas reales de la app con los datos de ejemplo (inicio, reserva con huecos
reales, agenda por barbero, horarios y bloqueos, barberos y métricas).

La web, el chat, «Mi cita» y el panel admin comparten el sistema visual
**Norte Atelier** (espresso, crema y terracota; DM Serif Display + DM Sans).
Las imágenes son locales y gratuitas; créditos en [`docs/IMAGES.md`](docs/IMAGES.md).

## Stack

- **FastAPI + Pydantic** — API
- **SQLAlchemy 2 + Alembic** — ORM y migraciones
- **PostgreSQL 18** (Docker en local) — base de datos
- **Jinja2 + HTMX + Tailwind** — plantillas (fase 2)
- **Ollama local** (tool use vía `/api/chat`) — chat activo (fase 4)
- **Anthropic** (SDK y `LLM_PROVIDER=anthropic`) — opción futura, desactivada
  por defecto y comentada en `.env.example`
- **WhatsApp Cloud API** — webhook firmado y respuestas (fase 5)
- **pytest + Ruff** — pruebas y lint
- **APScheduler** — recordatorios de citas (fase 8)
- **Resend** — emails transaccionales (fase 8)
- **Docker** — `Dockerfile` de la app y `docker-compose.yml` con PostgreSQL (fase 8)

## Arquitectura

Todas las entradas (web, chat, WhatsApp y admin) usan la misma lógica de
negocio (`app/booking/service.py`) y la misma agenda; ninguna inventa datos ni
escribe citas por su cuenta.

```mermaid
flowchart LR
    WEB[Formulario web] --> ROUTER[booking/router]
    CHAT[Chat con IA] --> AGENT[ai/agent]
    WA[WhatsApp Meta] --> WHOOK[whatsapp/router]
    ADMIN[Panel del Dueño] --> AROUTER[admin/router]

    ROUTER --> SERVICE[booking/service]
    AGENT --> TOOLS[ai/tools]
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
- [Ollama](https://ollama.com/download) para el chat con IA, con un modelo que
  admita herramientas (por defecto `llama3.1:8b`)

## Puesta en marcha

```bash
# 1. Base de datos
docker compose up -d db

# 2. Entorno e instalación
python -m venv .venv
.venv\Scripts\activate        # en Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"

# 3. Chat local: arranca Ollama y descarga el modelo (una sola vez)
ollama serve
ollama pull llama3.1:8b

# 4. Migraciones y datos de ejemplo
alembic upgrade head
python -m app.seed

# 5. Servidor
uvicorn app.main:app --reload
```

La API responde en <http://127.0.0.1:8000/health>, la web de reservas en
<http://127.0.0.1:8000/>, el chat en <http://127.0.0.1:8000/chat> y el panel
del Dueño en <http://127.0.0.1:8000/admin/login>.

Si Ollama no está arrancado, la web sigue funcionando: el chat muestra un aviso
de que no está disponible y se puede reservar desde el formulario.

También se puede levantar todo con Docker (la imagen migra al arrancar):

```bash
cp .env.example .env          # rellena ADMIN_PASSWORD y lo que quieras activar
docker compose up --build -d
docker compose exec app python -m app.seed
```

Si la app corre dentro de Docker, Ollama está en tu máquina anfitriona: pon
`OLLAMA_BASE_URL=http://host.docker.internal:11434` en `.env` (en Docker
Desktop funciona directamente; en Linux añade
`extra_hosts: ["host.docker.internal:host-gateway"]` al servicio `app`). La
opción más sencilla para la demo es PostgreSQL en Docker y la app con
`uvicorn` local usando `http://localhost:11434`.

- Guía paso a paso de la demo 100 % gratuita (Ollama, WhatsApp de prueba,
  Cloudflare Quick Tunnel y Resend): [`docs/FREE_DEMO.md`](docs/FREE_DEMO.md).
- Guía de despliegue (Docker local, Supabase opcional y hosting genérico):
  [`docs/DEPLOY.md`](docs/DEPLOY.md).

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
13 €). Cada servicio tiene una descripción breve editable desde el panel
(`description`, máximo 240 caracteres) que se muestra en la portada.

Citas de ejemplo: `SEED01`–`SEED07`, con huecos libres, citas en los tres
canales (`web`, `chat` y `whatsapp`) y todos los estados (`booked`,
`cancelled`, `completed`, `no_show`). Para cambiar o cancelar una cita desde
`/cita` usa el código y el teléfono de su cliente; por ejemplo `SEED01` con
`+34600111222`.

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
| `GET/POST /admin/servicios` | Lista y crea servicios (nombre, descripción, duración, precio) |
| `POST /admin/servicios/<id>` | Editar servicio (incluida su descripción) |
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
antes de crear, cambiar o cancelar.

- **Proveedor activo: Ollama local.** `app/ai/agent.py` llama a
  `POST /api/chat` con `stream: false` y herramientas en formato `function`.
  Configurable con `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`,
  `OLLAMA_TIMEOUT` y `OLLAMA_NUM_CTX`. Si Ollama no responde, el chat avisa sin
  romper la web.
- **Opción futura: Anthropic.** El adaptador se conserva; para activarlo pon
  `LLM_PROVIDER=anthropic` y `ANTHROPIC_API_KEY` en `.env` (las variables están
  comentadas en `.env.example`). Si falta la clave, el chat se muestra como no
  disponible.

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
- Para probarlo con Meta: exponer la app por HTTPS público (por ejemplo con
  Cloudflare Quick Tunnel, gratis y sin cuenta), poner
  `https://<host>/webhooks/whatsapp` como Callback URL con el verify token y
  suscribirse al campo `messages`. Pasos detallados en
  [`docs/FREE_DEMO.md`](docs/FREE_DEMO.md). En pruebas locales se usa
  `TestClient` con firmas calculadas, sin llamar a Meta ni a Ollama.

### Emails y recordatorios (fase 8)

- **Emails transaccionales con Resend:** al crear, cambiar o cancelar una
  cita (por web, chat o WhatsApp) se envía un email al cliente si tiene email
  y `RESEND_API_KEY` está configurada. Es *best-effort*: un fallo o la falta
  de clave nunca rompen la reserva.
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
- **Resend en plan gratuito:** 3.000 emails/mes y 100/día. Sin dominio
  verificado solo se puede enviar al correo propietario de la cuenta usando
  `onboarding@resend.dev`; para enviar a cualquier cliente hay que verificar un
  dominio.

## Pruebas y calidad

```bash
ruff check .
ruff format --check .
pytest
```

Las pruebas usan una base de datos PostgreSQL real (`barberia_test`), que
pytest crea y migra sola, porque la restricción "sin dobles reservas" es una
feature de PostgreSQL. Ningún test llama a Ollama, Anthropic, Meta ni Resend:
se usan clientes falsos o `httpx.MockTransport`.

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
| `LLM_PROVIDER` | Proveedor de chat activo: `ollama` (por defecto) o `anthropic` (opción futura) |
| `OLLAMA_BASE_URL` | URL del servidor Ollama local (por defecto `http://localhost:11434`) |
| `OLLAMA_MODEL` | Modelo de Ollama con soporte de herramientas (por defecto `llama3.1:8b`) |
| `OLLAMA_TIMEOUT` | Timeout de cada petición a Ollama en segundos (60) |
| `OLLAMA_NUM_CTX` | Contexto máximo enviado a Ollama (8192) |
| `ANTHROPIC_API_KEY` | Opción futura: clave del SDK de Anthropic (comentada en `.env.example`; nunca en el repo) |
| `ANTHROPIC_MODEL` | Opción futura: modelo de Anthropic (por defecto `claude-haiku-5-5`) |
| `ANTHROPIC_MAX_TOKENS` / `ANTHROPIC_TIMEOUT` | Opción futura: tokens máximos (1024) y timeout (20 s) |
| `CHAT_RATE_LIMIT` / `CHAT_RATE_WINDOW` | Límite de uso del chat: mensajes por ventana de segundos (20 cada 10 min) |
| `WHATSAPP_VERIFY_TOKEN` | Verify token del webhook (el mismo que se escribe en el panel de Meta) |
| `WHATSAPP_APP_SECRET` | App secret de Meta para validar la firma `X-Hub-Signature-256` (obligatorio para aceptar webhooks) |
| `WHATSAPP_ACCESS_TOKEN` | Token de acceso de la WhatsApp Cloud API (nunca en el repo) |
| `WHATSAPP_PHONE_NUMBER_ID` | Id del número de WhatsApp Business desde el que se responde |
| `WHATSAPP_API_VERSION` | Versión de la Graph API (por defecto `v27.0`) |
| `WHATSAPP_PUBLIC_PHONE` | Número público (solo dígitos con prefijo) para los botones `wa.me`; vacío = sin botones de WhatsApp en la web |
| `RESEND_API_KEY` | Clave de Resend para emails (opcional; sin ella se omiten) |
| `EMAIL_FROM` | Remitente verificado en Resend |
| `EMAIL_TIMEOUT` | Timeout de la petición a Resend en segundos (10) |
| `REMINDER_HOURS_BEFORE` | Ventana de recordatorio antes de la cita en horas (24) |
| `REMINDER_SCHEDULER_ENABLED` | Arranca APScheduler dentro de la app (`true` en `.env.example`, desactivado por defecto en código y tests) |
| `REMINDER_INTERVAL_MINUTES` | Cada cuántos minutos pasa el planificador (15) |
| `WHATSAPP_REMINDER_TEMPLATE` | Nombre de la plantilla aprobada de Meta para recordatorios (vacío = solo email) |
| `WHATSAPP_REMINDER_LANG` | Idioma de la plantilla (`es`) |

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
  ai/                # chat con IA: agente (Ollama + Anthropic opcional),
                     # herramientas, prompts y router
  whatsapp/          # webhook de WhatsApp: firma, dedupe, cliente Graph API, router
  automation/        # emails Resend, recordatorios idempotentes y planificador
  core/templating.py # Jinja2 compartido, retratos de barberos y enlace wa.me
  templates/         # plantillas Jinja2 (base, index, reservar, cita, chat, admin…)
  static/            # CSS Norte Atelier, favicon e imágenes WebP locales
  seed.py            # datos de ejemplo idempotentes
migrations/          # Alembic (esquema inicial, restricción de exclusión y recordatorios)
tests/               # disponibilidad, solapamiento, concurrencia, DST, seed,
                     # API, reserva web, panel admin, chat con IA, WhatsApp,
                     # métricas y automatización
docs/                # guía gratuita, despliegue, créditos de imágenes y plantilla de WhatsApp
Dockerfile           # imagen de la app (migra al arrancar y sirve uvicorn)
docker-compose.yml   # PostgreSQL 18 + app
.github/workflows/   # CI: Ruff y pytest contra PostgreSQL
```

## Despliegue

- **Local con Docker:** `docker compose up --build -d` levanta PostgreSQL 18 y
  la app (migraciones incluidas) en <http://127.0.0.1:8000>. Si el chat usa
  Ollama local, apunta `OLLAMA_BASE_URL` al anfitrión.
- **Demo 100 % gratuita:** [`docs/FREE_DEMO.md`](docs/FREE_DEMO.md).
- **Producción:** guía paso a paso para un PostgreSQL gestionado (Supabase
  como ejemplo) y cualquier hosting genérico en
  [`docs/DEPLOY.md`](docs/DEPLOY.md).
- Claves y secretos solo en variables de entorno o en los paneles de Resend y
  Meta; nunca en el repositorio.

## Fases

- [x] **1. Base:** esqueleto, docker-compose, modelos, primera migración,
      datos de ejemplo y cálculo de huecos.
- [x] **2. Reserva web:** reservar, cambiar y cancelar con Jinja2, HTMX y
      Tailwind, con verificación por teléfono.
- [x] **3. Panel admin:** login con sesión firmada, agenda por barbero y
      gestión de servicios.
- [x] **4. Chat con IA:** agente con tool use sobre `booking/service` y las
      reglas de confirmación, identidad, transparencia y límite de uso. Ollama
      es el proveedor activo; Anthropic queda como opción futura.
- [x] **5. WhatsApp:** webhook con firma de Meta, deduplicación por `wamid` y
      contexto por número; reserva y cancelación con las mismas herramientas.
- [x] **6. Pulido:** gestión de barberos, horarios, bloqueos y
      granularidad por el Dueño, estados de cita, métricas reales, emails con
      Resend, recordatorios idempotentes (email y plantilla de WhatsApp con
      APScheduler), `Dockerfile` + compose con app, CI, guía de despliegue y
      seed ampliado.
- [x] **10. Diseño Norte Atelier:** rediseño visual completo con imágenes
      locales gratuitas, botonera web/chat/WhatsApp, panel de ayuda contextual
      y descripción editable en los servicios.

Las antiguas fases 6 (voz en navegador) y 7 (teléfono) se retiraron en la
versión 0.9.0 para que la demo sea 100 % gratuita; los canales `voice` y
`phone` ya no existen y las citas antiguas de esos canales se conservan como
`web` tras la migración `0003`.

## Reglas clave

1. **Sin dobles reservas:** restricción de exclusión en PostgreSQL
   (`btree_gist` + `tstzrange`) por barbero, solo para citas no canceladas,
   con test de concurrencia.
2. **Fechas:** se guardan en UTC y se muestran en `Europe/Madrid`, con pruebas
   de cambio de hora.
3. **La IA no inventa datos:** disponibilidad, precios y citas salen siempre
   de las 6 herramientas.
4. **Confirmación:** el asistente repite los datos y pide un "sí" antes de
   crear, cambiar o cancelar.
5. **Verificación:** no se cambia ni cancela una cita sin comprobar la
   identidad (código de reserva + teléfono).
6. **Transparencia:** el chat y WhatsApp avisan de que responden con una IA.
7. **Seguridad:** firma obligatoria del webhook de WhatsApp, panel admin
   protegido, límite de uso del chat y claves solo en `.env`.
8. **Datos:** solo datos ficticios en la demo.
