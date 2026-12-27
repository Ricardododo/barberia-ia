# Despliegue

Dos formas de levantar Barbería Norte:

1. **Docker local (recomendada para la demo):** `docker compose up --build`
   arranca PostgreSQL 18, aplica las migraciones y sirve la app en el puerto
   8000. Los datos viven en el volumen `pgdata`.
2. **Producción gestionada (guía genérica):** cualquier hosting que ejecute
   un contenedor o un proceso Python 3.14 con PostgreSQL (por ejemplo Render,
   Railway, Fly.io o un VPS) y, si se quiere, PostgreSQL de **Supabase**
   como base de datos externa.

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
| `ANTHROPIC_API_KEY` | Chat con IA y WhatsApp (opcional) |
| `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` | WhatsApp (opcional) |
| `VAPI_WEBHOOK_SECRET`, `VAPI_PUBLIC_KEY`, `VAPI_ASSISTANT_ID` | Voz web y teléfono con Vapi (opcional) |
| `RESEND_API_KEY`, `EMAIL_FROM` | Emails de confirmación, cambio, cancelación y recordatorio (opcional) |
| `WHATSAPP_REMINDER_TEMPLATE`, `WHATSAPP_REMINDER_LANG` | Plantilla aprobada para recordatorios por WhatsApp (opcional) |

Todas las variables de la app están documentadas en `.env.example` y en la
tabla del `README.md`. En Vapi y Meta (WhatsApp) las credenciales se
introducen en sus paneles; en Twilio solo se copian a Vapi al importar el
número.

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
4. **Webhooks:** apunta Meta (WhatsApp) y Vapi a
   `https://<dominio>/webhooks/whatsapp` y `https://<dominio>/webhooks/vapi`.
   Configura los secretos `WHATSAPP_APP_SECRET` y `VAPI_WEBHOOK_SECRET` con
   los valores que esperan esos paneles.
5. **Emails:** verifica un dominio en Resend y usa un `EMAIL_FROM` de ese
   dominio (en pruebas se admite el remitente de onboarding de Resend).
6. **Recordatorios:** activa `REMINDER_SCHEDULER_ENABLED=true` (con un solo
   worker) o programa `python -m app.automation.reminders` cada 15 minutos
   en un cron/worker del hosting.
7. **Salud:** el healthcheck es `GET /health`.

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
- Una cita reservada por web o chat queda con su estado y canal contados en
  `/admin/metricas`; marcarla como completada actualiza los ingresos.
- Con `RESEND_API_KEY` la cita con email recibe su confirmación y, dentro de
  las `REMINDER_HOURS_BEFORE` horas previas, un recordatorio (y solo uno).
- Con `WHATSAPP_REMINDER_TEMPLATE` definida, el recordatorio también se envía
  por WhatsApp con esa plantilla aprobada.
