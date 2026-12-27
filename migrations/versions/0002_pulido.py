"""pulido (fase 8): recordatorio enviado en citas e índice de recordatorios

Revision ID: 0002_pulido
Revises: 0001_initial
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_pulido"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Marca de idempotencia: evita repetir un recordatorio ya enviado.
    op.add_column(
        "appointments",
        sa.Column("reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Búsqueda de citas próximas para recordatorios y métricas.
    op.create_index(
        "ix_appointments_status_starts_at", "appointments", ["status", "starts_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_appointments_status_starts_at", table_name="appointments")
    op.drop_column("appointments", "reminder_sent_at")
