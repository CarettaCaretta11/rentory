"""add reservation creation receipt

Revision ID: 8e2df949a8c4
Revises: 9d70ec48ecf3
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8e2df949a8c4"
down_revision: str | None = "9d70ec48ecf3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("reservations", sa.Column("creation_receipt", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("reservations", "creation_receipt")
