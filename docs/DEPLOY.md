# Despliegue

Dos formas de levantar Barbería Norte:

1. **Docker local (recomendada para la demo):** `docker compose up --build`
   arranca PostgreSQL 18, aplica las migraciones y sirve la app en el puerto
   8000. Los datos viven en el volumen `pgdata`.
2. **Producción gestionada (guía genérica):** cualquier hosting que ejecute
   un contenedor o un proceso Python 3.14 con PostgreSQL (por ejemplo Render,
   Railway, Fly.io o un VPS) y, si se quiere, PostgreSQL de **Supabase**
   como base de datos externa.

La demo completa sin coste (Ollama local, WhatsApp de prueba de Meta con
Cloudflare Quick Tunnel y Resend free) está paso a paso en
[`FREE_DEMO.md`](FREE_DEMO.md).

Claves y secretos van **siempre** en variables de entorno, nunca en el repo.

## 1. Docker local

```bash
# Copia la configuración de ejemplo y rellena al menos ADMIN_PASSWORD
cp .env.example .env

# Construye la imagen, arranca db + app, migra y sirve en http://127.0.0.1:8000
docker compose up --build -d

# Datos de ejemplo (idempotente; ejecútalo una vez tras el primer arranque)
docker compose exec app python -m app.seed

# Comprobaciones
curl http://127.0.0.1:8000/health
docker compose logs -f app
```

Notas:

- El servicio `app` sobrescribe `DATABASE_URL` con `db:5432` dentro de la red
  de Docker; el puerto `5433` del host sigue siendo para `uvicorn` local y
  para las pruebas (`TEST_DATABASE_URL`).
- **Ollama dentro de Docker:** si la app corre en el contenedor y Ollama está
  en tu máquina, pon `OLLAMA_BASE_URL=http://host.docker.internal:11434` en
  `.env`. En Docker Desktop funciona directamente; en Linux añade
  `extra_hosts: ["host.docker.internal:host-gateway"]` al servicio `app`. La
  forma más sencilla para la demo es dejar solo PostgreSQL en Docker y arrancar
  la app con `uvicorn` local usando `http://localhost:11434`.
- La imagen ejecuta `alembic upgrade head` al arrancar (idempotente) y luego
  `uvicorn` con **un solo worker**: el chat, la deduplicación de WhatsApp y
  el planificador de recordatorios viven en memoria del proceso.
- `REMINDER_SCHEDULER_ENABLED=true` activa APScheduler dentro de la app
  (pasada cada `REMINDER_INTERVAL_MINUTES`). Alternativa en un cron externo:
  `docker compose exec app python -m app.automation.reminders`.
- `RESEND_API_KEY` (emails) y `WHATSAPP_REMINDER_TEMPLATE` (plantilla
  aprobada de WhatsApp) son opcionales: sin ellos la app omite esos avisos y
  reservar/cambiar/cancelar sigue funcionando.
- Para volver a empezar con la base de datos local:
  `docker compose down -v && docker compose up --build -d`.

### Variables mínimas para la demo

| Variable | Para qué |
|---|---|
| `ADMIN_PASSWORD` | Entrar en `/admin` (usuario `dueno` por defecto) |
| `SESSION_SECRET` | Que las sesiones sobrevivan reinicios |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | Chat con IA y WhatsApp con Ollama local (sin claves de pago) |
| `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` | WhatsApp (opcional) |
| `RESEND_API_KEY`, `EMAIL_FROM` | Emails de confirmación, cambio, cancelación y recordatorio (opcional) |
| `WHATSAPP_REMINDER_TEMPLATE`, `WHATSAPP_REMINDER_LANG` | Plantilla aprobada para recordatorios por WhatsApp (opcional) |

`LLM_PROVIDER` es `ollama` por defecto. **Anthropic** queda como opción futura
desactivada: para usarla pon `LLM_PROVIDER=anthropic` y `ANTHROPIC_API_KEY`
(las variables están comentadas en `.env.example`; nunca subas la clave al
repo).

Todas las variables de la app están documentadas en `.env.example` y en la
tabla del `README.md`. Las credenciales de Meta (WhatsApp) y Resend se generan
en sus paneles.

## 2. Producción con PostgreSQL gestionado (Supabase opcional)

El procedimiento es el mismo para Supabase u otro PostgreSQL gestionado:

1. **Base de datos:** crea un proyecto PostgreSQL (por ejemplo Supabase →
   Project Settings → Database → Connection string → URI). Usa la cadena de
   conexión de **Session pooler** o conexión directa con SSL, por ejemplo:
   `postgresql+psycopg://postgres:<clave>@db.<ref>.supabase.co:5432/postgres?sslmode=require`
   (la app usa `psycopg` 3; el esquema necesita el privilegio `CREATE` para
   aplicar las migraciones, que crean `btree_gist` y la restricción de
   exclusión).
2. **Migraciones:** antes de arrancar, ejecuta una vez `alembic upgrade head`
   con `DATABASE_URL` apuntando a esa base de datos y `TIMEZONE_NAME` /
   `SESSION_SECRET` / `ADMIN_PASSWORD` definidos. No ejecutes `python -m
   app.seed` en producción salvo que quieras datos de demostración.
3. **Aplicación:** despliega la imagen del `Dockerfile` (o un proceso Python
   3.14 con `pip install .` y `uvicorn app.main:app --host 0.0.0.0 --port
   $PORT`) con **un solo worker** y las variables de entorno en el panel del
   hosting. Expón el puerto como HTTPS (la app no gestiona TLS).
4. **Webhook de WhatsApp:** apunta Meta a
   `https://<dominio>/webhooks/whatsapp` y configura
   `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ACCESS_TOKEN` y
   `WHATSAPP_PHONE_NUMBER_ID`. El webhook exige la firma `X-Hub-Signature-256`
   (fail closed sin app secret).
5. **Chat con IA:** Ollama debe ser accesible desde el proceso de la app
   (`OLLAMA_BASE_URL`). En un hosting gestionado no corre Ollama por defecto:
   despliega Ollama en una máquina/servicio alcanzable o activa la opción
   futura de Anthropic (`LLM_PROVIDER=anthropic` + `ANTHROPIC_API_KEY`).
6. **Emails:** verifica un dominio en Resend y usa un `EMAIL_FROM` de ese
   dominio (en pruebas se admite el remitente de onboarding de Resend, que
   solo llega al correo propietario de la cuenta).
7. **Recordatorios:** activa `REMINDER_SCHEDULER_ENABLED=true` (con un solo
   worker) o programa `python -m app.automation.reminders` cada 15 minutos
   en un cron/worker del hosting.
8. **Salud:** el healthcheck es `GET /health`.

Si Supabase u otro proveedor limita las conexiones, usa el pooler en modo
sesión y un solo proceso de app; para más tráfico, separa el planificador en
un job y mantén la app web sin «un solo worker» solo cuando el chat y la
deduplicación pasen a almacenamiento compartido.

## 3. Comprobaciones tras desplegar

- `GET /health` responde `200`.
- `GET /` lista los servicios activos y `GET /reservar` muestra huecos.
- `/admin/login` acepta `ADMIN_USER` / `ADMIN_PASSWORD` y `/admin/metricas`
  muestra datos reales.
- En `/admin/horarios` se pueden añadir tramos y bloqueos, y la granularidad
  de huecos cambia en `/admin/agenda`.
- Con Ollama arrancado, `/chat` responde y crea citas con canal `chat`
  (y WhatsApp con canal `whatsapp`); si Ollama no está accesible, el chat
  muestra un aviso sin romper la web.
- Una cita reservada por web, chat o WhatsApp queda con su estado y canal
  contados en `/admin/metricas`; marcarla como completada actualiza los
  ingresos.
- Con `RESEND_API_KEY` la cita con email recibe su confirmación y, dentro de
  las `REMINDER_HOURS_BEFORE` horas previas, un recordatorio (y solo uno).
- Con `WHATSAPP_REMINDER_TEMPLATE` definida, el recordatorio también se envía
  por WhatsApp con esa plantilla aprobada.
