"""add ownership transfers

Revision ID: 9748e13a436c
Revises: c91799d33f7d
Create Date: 2026-12-05 23:13:57.194219
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9748e13a436c"
down_revision: str | None = "c91799d33f7d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ownership_transfers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("from_user_id", sa.Integer(), nullable=True),
        sa.Column("to_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["from_user_id"],
            ["users.id"],
            name=op.f("fk_ownership_transfers_from_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_ownership_transfers_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["to_user_id"],
            ["users.id"],
            name=op.f("fk_ownership_transfers_to_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ownership_transfers")),
    )
    op.create_index(
        op.f("ix_ownership_transfers_organization_id"),
        "ownership_transfers",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ownership_transfers_to_user_id"),
        "ownership_transfers",
        ["to_user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_ownership_transfers_to_user_id"), table_name="ownership_transfers")
    op.drop_index(op.f("ix_ownership_transfers_organization_id"), table_name="ownership_transfers")
    op.drop_table("ownership_transfers")
