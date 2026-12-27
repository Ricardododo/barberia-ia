"""Planificador de recordatorios con APScheduler (fase 8).

Se arranca en el lifespan de FastAPI si `REMINDER_SCHEDULER_ENABLED=true`.
Para que no se solapen ejecuciones `max_instances=1` y `coalesce=True`; la
idempotencia real la da `reminder_sent_at` en la base de datos.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from app.automation.reminders import run_reminder_job
from app.core.config import get_settings

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def create_scheduler(interval_minutes: int) -> BackgroundScheduler:
    """Planificador con el job de recordatorios cada N minutos."""
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        run_reminder_job,
        "interval",
        minutes=max(1, interval_minutes),
        id="reminders",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        # Primera pasada pronto para que la demo no espere al primer intervalo.
        next_run_time=datetime.now(UTC) + timedelta(seconds=10),
    )
    return scheduler


def start_scheduler() -> BackgroundScheduler | None:
    """Arranca el planificador si está activado en la configuración."""
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    settings = get_settings()
    if not settings.reminder_scheduler_enabled:
        logger.info("Planificador de recordatorios desactivado")
        return None
    _scheduler = create_scheduler(settings.reminder_interval_minutes)
    _scheduler.start()
    logger.info(
        "Planificador de recordatorios iniciado (cada %d min)",
        max(1, settings.reminder_interval_minutes),
    )
    return _scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
