"""eliminar canales de voz y teléfono

Revision ID: 0003_sin_voz_telefono
Revises: 0002_pulido
Create Date: 2026-12-29
"""

from alembic import op

revision = "0003_sin_voz_telefono"
down_revision = "0002_pulido"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Las citas históricas de canales eliminados se conservan como citas web.
    op.execute(
        "UPDATE appointments SET channel = 'web' WHERE channel IN ('voice', 'phone')"
    )
    op.drop_constraint("ck_appointments_channel", "appointments", type_="check")
    op.create_check_constraint(
        "ck_appointments_channel",
        "appointments",
        "channel IN ('web', 'chat', 'whatsapp')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_appointments_channel", "appointments", type_="check")
    op.create_check_constraint(
        "ck_appointments_channel",
        "appointments",
        "channel IN ('web', 'chat', 'whatsapp', 'voice', 'phone')",
    )
