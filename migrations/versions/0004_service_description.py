"""descripción editable en los servicios

Revision ID: 0004_descripcion_servicios
Revises: 0003_sin_voz_telefono
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_descripcion_servicios"
down_revision = "0003_sin_voz_telefono"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "services",
        sa.Column("description", sa.String(length=240), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("services", "description")
