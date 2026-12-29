# Demo 100 % gratuita: Ollama, WhatsApp de prueba, túnel y Resend

Guía para probar Barbería Norte completa sin pagar por el chat, los emails ni
el webhook de WhatsApp. Todo lo que se usa en esta guía tiene plan gratuito:
Ollama local, PostgreSQL en Docker en tu máquina, Meta WhatsApp Cloud API en
entorno de prueba, Cloudflare Quick Tunnel y Resend free.

> **Opcional (futuro):** el chat también admite Anthropic con
> `LLM_PROVIDER=anthropic` y `ANTHROPIC_API_KEY`. Esa opción es de pago y está
> comentada en `.env.example`; no hace falta para esta demo.

## 1. Requisitos

- **Python 3.14+** y este repositorio.
- **Docker Desktop** con `docker compose` (solo para PostgreSQL).
- **Ollama** instalado: <https://ollama.com/download>. El modelo por defecto
  `llama3.1:8b` ocupa unos 5 GB descargado y va cómodo con 8 GB de RAM libres;
  en CPU funciona, aunque la primera respuesta puede tardar.
- **cloudflared** para el túnel: <https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/>
  (en Windows: `winget install --id Cloudflare.cloudflared`).
- Cuenta gratuita de **Meta for Developers** (para WhatsApp de prueba) y de
  **Resend** (para emails). Ninguna necesita tarjeta.

## 2. Base de datos local

```bash
docker compose up -d db
docker compose ps
```

PostgreSQL queda en `localhost:5433` (base `barberia`, usuario y contraseña
`barberia`), tal como espera `.env.example`.

## 3. Entorno y configuración

```bash
python -m venv .venv
.venv\Scripts\activate        # en Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

En `.env`, como mínimo para la demo:

```env
ADMIN_USER=dueno
ADMIN_PASSWORD=elige-una-contraseña
SESSION_SECRET=pega-aqui-64-caracteres-aleatorios
# LLM_PROVIDER=ollama ya viene por defecto
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1:8b
```

Genera `SESSION_SECRET` con:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Las claves de WhatsApp y Resend se añaden en los pasos 6 y 7.

## 4. Chat con Ollama

1. Arranca Ollama (la app de escritorio lo deja en marcha; si no, ejecuta
   `ollama serve` en una terminal).
2. Descarga el modelo una sola vez y comprueba que está:

   ```bash
   ollama pull llama3.1:8b
   ollama list
   curl http://localhost:11434/api/tags
   ```

3. Si tu equipo va lento en CPU, sube `OLLAMA_TIMEOUT` en `.env` (por ejemplo
   `120`). Si el modelo no aparece en `ollama list`, el chat responderá con un
   aviso amable en lugar de romperse.

La app llama a `POST http://localhost:11434/api/chat` con `stream: false` y
las herramientas de reservas en formato `function`. No hay que instalar
ninguna dependencia extra.

## 5. Migraciones, datos de ejemplo y arranque

```bash
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload
```

Comprobaciones rápidas:

- <http://127.0.0.1:8000/> — portada Norte Atelier con servicios, barberos y
  accesos a reserva web, chat con IA y WhatsApp (si hay número público).
- <http://127.0.0.1:8000/chat> — chat con aviso de IA; prueba «quiero un corte
  el jueves a las 10» y confirma con «sí».
- <http://127.0.0.1:8000/admin/login> — panel del Dueño con `ADMIN_USER` /
  `ADMIN_PASSWORD`.
- <http://127.0.0.1:8000/admin/metricas> — canales `Web`, `Chat con IA` y
  `WhatsApp`.

## 6. WhatsApp con número de prueba de Meta

### 6.1 App y credenciales

1. Entra en <https://developers.facebook.com/apps> → **Create App** → tipo
   **Business**.
2. Añade el producto **WhatsApp** y abre **WhatsApp → API Setup**.
3. Copia el **Phone number ID** del número de prueba a
   `WHATSAPP_PHONE_NUMBER_ID` en `.env`.
4. Copia el **temporary access token** a `WHATSAPP_ACCESS_TOKEN`
   (el temporal caduca; los tokens de sistema de un usuario pueden durar unos
   60 días y hay que renovarlos).
5. En **App Settings → Basic** copia el **App Secret** a
   `WHATSAPP_APP_SECRET`. Sin este valor la app rechaza todos los webhooks por
   seguridad.
6. Elige un texto cualquiera para el verify token y ponlo en
   `WHATSAPP_VERIFY_TOKEN` y en el panel de Meta.
7. Para que la portada y el flujo de reserva muestren los botones de WhatsApp
   (`https://wa.me/<número>`), pon en `WHATSAPP_PUBLIC_PHONE` el número al que
   quieres que escriba el cliente, solo con dígitos y prefijo de país (por
   ejemplo `34600111222`). Si lo dejas vacío, la web oculta esos botones.

En **WhatsApp → API Setup → To**, añade tu número de teléfono como
destinatario autorizado y verifica el código que te llega por WhatsApp. En la
cuenta de prueba solo se puede escribir a números autorizados.

### 6.2 Túnel HTTPS para el webhook

Meta necesita una URL pública HTTPS. Cloudflare Quick Tunnel es gratis y no
requiere cuenta:

```bash
cloudflared tunnel --url http://localhost:8000
```

Copia la URL que imprime, por ejemplo `https://algo-aleatorio.trycloudflare.com`.
Mientras el túnel esté abierto, el webhook será:

```text
https://algo-aleatorio.trycloudflare.com/webhooks/whatsapp
```

Si reinicias el túnel la URL cambia y tendrás que actualizarla en Meta. El
túnel es temporal y no está pensado para producción ni para SSE; la app
responde 200 al webhook de inmediato y procesa el mensaje en segundo plano,
así que encaja bien.

### 6.3 Configurar el webhook en Meta

1. En la app de Meta: **WhatsApp → Configuration → Webhook → Edit**.
2. **Callback URL:** `https://<tu-url>.trycloudflare.com/webhooks/whatsapp`.
3. **Verify token:** el mismo valor de `WHATSAPP_VERIFY_TOKEN`.
4. Pulsa **Verify and save** (la app debe estar arrancada y el túnel activo).
5. En **Webhook fields**, suscribe el campo **messages**.

### 6.4 Probar

1. Reinicia `uvicorn` si cambiaste `.env`.
2. Desde el teléfono autorizado, envía un WhatsApp al número de prueba con
   «Hola, quiero un corte».
3. La primera respuesta debe incluir el aviso de que es una IA. Completa una
   reserva confirmando con «sí» y comprueba que la cita aparece con canal
   `WhatsApp` en `/admin/metricas` y en la agenda.

Notas:

- Se responde con texto libre dentro de la ventana de 24 h desde el último
  mensaje del cliente. Fuera de esa ventana Meta solo permite plantillas
  aprobadas (afecta a los recordatorios; ver `WHATSAPP_REMINDER_TEMPLATE` y
  [`WHATSAPP_REMINDER_TEMPLATE.md`](WHATSAPP_REMINDER_TEMPLATE.md)).
- Los mensajes entrantes del cliente no se cobran; las plantillas de utilidad
  fuera de ventana pueden tener coste según Meta (en la cuenta de prueba suele
  requerirse método de pago para plantillas personalizadas).
- Los mensajes duplicados de Meta se ignoran por `wamid`.

## 7. Emails con Resend (plan gratuito)

1. Crea una cuenta en <https://resend.com> y genera una **API Key** en
   **API Keys** con permiso de envío. Ponla en `RESEND_API_KEY`.
2. Mientras no verifiques un dominio, Resend solo permite enviar al correo
   propietario de la cuenta con el remitente `onboarding@resend.dev`:

   ```env
   EMAIL_FROM=Barbería Norte <onboarding@resend.dev>
   ```

   Para enviar a cualquier cliente, verifica un dominio en Resend y usa un
   `EMAIL_FROM` de ese dominio.
3. Plan gratuito: 3.000 emails al mes y 100 al día.
4. Reinicia `uvicorn` y haz una reserva con una cita que tenga email (por
   ejemplo `lucia@example.com` si es el correo propietario de Resend, o un
   cliente con tu email real). Debe llegar la confirmación.
5. Para probar recordatorios: deja `REMINDER_SCHEDULER_ENABLED=true`, crea una
   cita que empiece dentro de `REMINDER_HOURS_BEFORE` horas (24 por defecto) y
   espera la pasada del planificador, o lánzala a mano:

   ```bash
   python -m app.automation.reminders
   ```

   La cita se marca con `reminder_sent_at` y no se repite. Si quieres volver a
   probar el mismo recordatorio, borra esa marca en la base de datos.

## 8. Lista de comprobación de la demo

- [ ] Ver los botones Reservar cita, Hablar con la IA y WhatsApp en la portada
      y la ayuda contextual en `/reservar`, `/cita`, confirmación y `/chat`.
- [ ] Reservar desde el formulario web y ver la cita en `/confirmacion/<código>`.
- [ ] Cambiar y cancelar desde `/cita` con código + teléfono.
- [ ] Reservar desde `/chat` confirmando con «sí»; cancelar otra cita con
      código + teléfono.
- [ ] Reservar y cancelar desde WhatsApp de prueba; ver el aviso de IA.
- [ ] Ver la cita con sus canales en `/admin/metricas` y en `/admin/agenda`.
- [ ] Recibir email de confirmación y recordatorio con Resend.
- [ ] Abrir `/voz` o `/webhooks/vapi` y comprobar que ya no existen (404).

## 9. Limitaciones gratuitas y solución de problemas

| Problema | Causa probable y solución |
|---|---|
| El chat dice que no está disponible | `LLM_PROVIDER` no es `ollama`/`anthropic`, o Anthropic sin clave. Revisa `.env` y reinicia. |
| El chat dice «No he podido contactar con el asistente» | Ollama no está arrancado o no responde en `OLLAMA_BASE_URL`. Prueba `curl http://localhost:11434/api/tags`. |
| Ollama va lento o corta por timeout | Primera carga del modelo o CPU lenta. Sube `OLLAMA_TIMEOUT` y vuelve a intentar. |
| `connection refused` en el puerto 5433 | PostgreSQL no está arrancado: `docker compose up -d db`. |
| Meta no verifica el webhook | El verify token no coincide, `uvicorn` no está activo o la URL del túnel es vieja. Reinicia el túnel y actualiza la URL en Meta. |
| WhatsApp devuelve 403 en el POST | `WHATSAPP_APP_SECRET` vacío o incorrecto (la firma es obligatoria). |
| WhatsApp no contesta | Número destinatario no autorizado, token caducado, `WHATSAPP_PHONE_NUMBER_ID` incorrecto o fuera de la ventana de 24 h. Mira los logs de `uvicorn`. |
| No aparecen los botones de WhatsApp en la web | `WHATSAPP_PUBLIC_PHONE` está vacío o no tiene dígitos con prefijo de país. Reinicia `uvicorn` tras cambiarlo. |
| Resend da error de dominio | Sin dominio verificado solo puedes enviar a tu correo propietario con `onboarding@resend.dev`. |
| No llegan recordatorios | `REMINDER_SCHEDULER_ENABLED=true`, un solo worker y la cita dentro de la ventana. Fuera de 24 h de WhatsApp hace falta plantilla aprobada. |
| App en Docker no llega a Ollama | Usa `OLLAMA_BASE_URL=http://host.docker.internal:11434` (en Linux añade `extra_hosts: ["host.docker.internal:host-gateway"]`). Lo más simple es PostgreSQL en Docker y la app con `uvicorn` local. |

Los datos de la demo son ficticios y las claves van solo en `.env`, nunca en
el repositorio.
