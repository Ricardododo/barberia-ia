# Plantilla de WhatsApp para recordatorios

Fuera de la ventana de atención de 24 h (que abre cada mensaje del cliente)
la WhatsApp Cloud API de Meta no permite texto libre: solo **plantillas
aprobadas** en tu WhatsApp Manager. Barbería Norte envía los recordatorios
de citas por la plantilla que indiques en `WHATSAPP_REMINDER_TEMPLATE`.

## Crear la plantilla en Meta

1. WhatsApp Manager → Account tools → Message templates → Crear plantilla.
2. Categoría: **Utility** (aviso de servicio). Nombre sugerido:
   `recordatorio_cita` (solo minúsculas, números y `_`).
3. Idioma: Español (`es`), o el que configures en `WHATSAPP_REMINDER_LANG`.
4. Cuerpo con exactamente estos cinco parámetros en este orden:

   ```
   Hola {{1}}, te recordamos tu cita de {{2}} el {{3}} con {{4}} en Barbería Norte. Código: {{5}}.
   ```

   La app rellena:

   | Parámetro | Valor |
   |---|---|
   | `{{1}}` | Nombre del cliente |
   | `{{2}}` | Servicio |
   | `{{3}}` | Fecha y hora local (`dd/mm/aaaa HH:MM`, `Europe/Madrid`) |
   | `{{4}}` | Barbero |
   | `{{5}}` | Código de reserva |

5. Envía la plantilla a revisión. Meta suele responder en minutos u horas.
6. Cuando esté **aprobada**, pon su nombre en `.env`:

   ```env
   WHATSAPP_REMINDER_TEMPLATE=recordatorio_cita
   WHATSAPP_REMINDER_LANG=es
   ```

Si `WHATSAPP_REMINDER_TEMPLATE` está vacía, los recordatorios solo se intentan
por email (y si tampoco hay `RESEND_API_KEY`, no se envía nada y la cita queda
pendiente de recordatorio para la siguiente pasada).

## Detalles de implementación

- Cliente: `app/whatsapp/client.py` → `WhatsAppClient.send_template`.
- Envío e idempotencia: `app/automation/reminders.py` (`reminder_sent_at` en
  `appointments`, migración `0002_pulido`).
- El recordatorio se intenta una sola vez por cita en cuanto entra en la
  ventana `REMINDER_HOURS_BEFORE` (24 h por defecto) y solo para citas en
  estado `booked`. Si ambos canales existen y uno falla, el otro sigue; la
  cita se marca como recordada si al menos uno tuvo éxito.
- Las citas canceladas, completadas o no presentadas no reciben recordatorio.
